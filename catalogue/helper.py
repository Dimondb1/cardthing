"""
Laptop helpers: a computer of the owner's reads Shopify shops for the background reader, several shops at once, and
sends their pages back; the reader saves them with the importer it uses for its own reads (importers.run_import), so
a read done on the laptop is saved exactly as one done here.

The owner, 14 Dec 2026: "is there any way if the server gets too busy if this laptop is available this laptop could
speed read the sites instead and feed ripraptor to help out", then "The idea is that a laptop could do way more shops
at the same time". A Shopify read spends most of its time waiting politely between pages, and the server has three
read slots to wait in. A helper waits for many shops at once; the server only saves what it sends.

What a helper is given (eligible): due Shopify shops that the reader reads well from their own pages. Never one that
needs a session, is read from an approved feed, is closed behind its password page, failed its last read, is
cooling down or waiting after errors (shop_limits, Retailer.backoff_until), or has never had a read that worked. A
shop that refused us is never asked from another address: it waits out its cooldown like any other.

A read goes in three steps, so that the helper asks a shop for exactly the pages the importer reads:

1. claim: the shop's first pages, its /meta.json and its collection list (job).
2. plan: the helper sends those back, and the importer's own functions say which collections, sections and single
   products come next (page_plan).
3. result: the helper sends the rest, in parts well under the web server's limit on a request (PART_BYTES), and
   the reader saves the read (apply), every page served from what was sent (Replay). A page the helper did not read
   is a page the read could not read: the products it would have shown keep their last state
   (importers.apply_offers), as for any page that fails.

A shop's robots.txt is obeyed as the server's own reads obey it (catalogue/robots.py). It is the server that reads the
file: a helper is given a shop only while its rules are kept here from the last day (readable), and only the pages they
allow (first_pages, page_plan). A shop whose rules are not known yet is the server's until its next request to it.

Each shop is asked one page at a time, no faster than one a second or its own wait (shop_limits.gap_for),
with the importer's backoff and Retry-After rules. A shop that refuses (403, 429, or a Retry-After longer than a
read waits) is asked nothing more: the helper sends what it has, and the shop cools down here (shop_limits.start)
exactly as if the server had been refused. A helper that cannot reach a shop at all hands the read back (hand_back)
so the server reads it, and is not given that shop again for UNREACHABLE_REST; a read not heard of for its lease
(LEASE) goes back on its own (expire).
"""

import gzip
import hashlib
import http
import io
import json
import logging
import re
import secrets
import shutil
import zlib
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone

from . import crawl, importers, robots, shop_limits
from .models import Helper, HelperRead, Retailer

logger = logging.getLogger(__name__)

PROTOCOL = 1
KEY_PREFIX = "rrh_"
# How long a read stays the helper's without word from it: each request it makes (it asks at least every minute)
# keeps its reads for this long again, so a laptop closed mid-read gives its shops back to the server within minutes.
LEASE = timedelta(minutes=10)
WAITING_LONGEST = timedelta(hours=2)     # pages sent but not saved by then are too old to save
# A helper with this many reads waiting to be saved is given no more until some are: it reads only as fast as the
# server saves. The owner's page, 16 Dec 2026: 146 of the laptop's reads waiting, the server saving a few an hour, so
# most were thrown away unsaved at WAITING_LONGEST and their shops read again ("the massive queue of laptop reads
# waiting to be saved was a problem ... the read if not saved will soon be out of date anyway"). Twelve is saved
# within minutes by a server keeping up, so a price is never old by the time it is on the site.
WAITING_MOST = 12
KEPT = timedelta(days=2)                 # finished reads are kept this long, for Admin and the reader panel
PART_BYTES = 9 * 1024 * 1024             # one request's body, compressed: well under Caddy's 25 MB
MOST_PARTS = 8
PAGE_BYTES = 16 * 1024 * 1024            # one page as read
LINE_BYTES = 2 * PAGE_BYTES + 64 * 1024  # one record as sent (a page written inside JSON grows)
READ_BYTES = 512 * 1024 * 1024           # every page of one read
LEAST_GAP = 1.0                          # seconds between two requests to one shop, at least
WAIT_IDLE = 30                           # seconds before a helper asks again when nothing was due
HEARD_FROM = timedelta(minutes=2)        # a helper heard from this lately is running (it asks every minute at least)
# Reads left behind. A helper's window closed with shops in hand leaves them down as being read. Every claim keeps
# the reads a helper holds for another LEASE, so a window started again inside ten minutes kept the last window's
# reads for ever, and they took its slots: with as many left as Shops at once, it was given nothing (the owner, 15 Dec
# 2026, of version 1.4 saying "Nothing to read right now" for minutes on end). From version 1.5 a helper says which
# reads it holds with every claim and the rest go back at once (LEFT_BEHIND). An older one cannot say, so a read of
# its still down as being read READ_LONGEST after it was taken goes back (LEFT_TOO_LONG).
READ_LONGEST = timedelta(minutes=30)
REST_MOST_ASKED = timedelta(hours=12)    # the longest Retry-After a helper's rest follows (shop_limits.COOLDOWN_MOST)
LEFT_BEHIND = "Left behind: the helper was closed or started again."
LEFT_TOO_LONG = "Left behind: not finished 30 minutes after it was taken."
# One window a key. A helper that says what it holds would take the reads of a second window with its key for left
# behind, and the two would undo each other's work. Each window names itself with every claim (when it started, and
# a random part); the one started last reads, and any other is told to close. The name is kept in the cache every
# process shares for RUN_KEPT seconds after its last claim (a helper asks every minute at least).
RUN_KEY = "helper-run-{}"
RUN_KEPT = 150
RUN_RE = re.compile(r"^(\d{10,16})-[0-9a-f]{4,32}$")
OTHER_WINDOW = ("A newer RipRaptor helper window is running with this key, so this one has stopped. Close this "
                "window. For a second computer, make another helper in Admin.")
WAIT_BUSY = 5
LOOK_PAST = 60    # due shops looked past for one whose robots.txt rules are known (readable)
SHORT, EMPTY = "short", "empty"          # a listing ends at a page of fewer than 250, or at an empty page
COLLECTION_PAGES = 20                    # importers.collection_handles' limit
JS_PRODUCT = re.compile(r"/products/([^/?#]+)\.js$")
# A shop a helper handed back because it could not reach it (its note says so, as the helper's script writes it) goes to
# the server, and is not given to that helper again for this long. The owner's laptop, 14 Dec 2026: shops that cut its
# connections were handed back, came due at once, and were taken by the laptop again before the server could read
# them, two and three times, so nobody read them.
UNREACHABLE = "could not reach the shop"
UNREACHABLE_REST = timedelta(hours=6)
# A shop that refused a helper outright (403, or a wait too long to sit out) is the server's for as long: its read
# fails with these words (Replay), and given back to the same helper it would only be refused again.
REFUSED = "the shop refused the helper"
# "Too many requests" (429) is about how fast the helper's own internet address is asking, of every shop on Shopify
# together, not about the one shop that says it. The owner's log, 15 Dec 2026: his laptop, asking four pages a second,
# was told 429 by some 80 shops in two hours, on the first page of each, and each counted as a failed read of the shop:
# 80 shops red on Crawl health, kept from the laptop (it only takes shops with no failed read) and added to the
# server's own line. Now the read is closed as THROTTLED with nothing saved and no failed read counted; the shop
# rests as after any 429 (shop_limits: nothing is asked of it from anywhere, so the refusal is never got round); and
# the helper itself rests and then reads slowly (throttled, Helper.rate_now).
THROTTLE_STATUS = 429
THROTTLED_NOTE = "A shop asked this computer to slow down (HTTP 429), so nothing was saved and the shop rests."


class BadUpload(Exception):
    """What a helper sent cannot be used. The message is safe to send back."""


# Keys ------------------------------------------------------------------------------------------------------------

def new_key():
    """(key, its hash): the key is shown to the owner once; only the hash is kept."""
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    return key, hash_key(key)


def hash_key(key):
    return hashlib.sha256(key.encode()).hexdigest()


def helper_for(header):
    """The helper whose key is in an Authorization header ("Bearer <key>"), or None. A helper switched off in Admin
    is still known, so it can be told to stop."""
    scheme, _, key = (header or "").partition(" ")
    key = key.strip()
    if scheme.lower() != "bearer" or not key.startswith(KEY_PREFIX) or len(key) > 200:
        return None
    return Helper.objects.filter(key_hash=hash_key(key)).first()


# Handing out reads -----------------------------------------------------------------------------------------------

def due_now(now):
    """The conditions of a due read (Retailer.due), for a guarded update."""
    return (Q(is_active=True, reading_paused=False)
            & (Q(next_read_at__isnull=True) | Q(next_read_at__lte=now))
            & (Q(backoff_until__isnull=True) | Q(backoff_until__lte=now)))


def barred(helper, now):
    """The shops ``helper`` is given no more for UNREACHABLE_REST, for the server to read: ones it could not reach, and
    ones that refused it (HTTP 403). Not one that said 429: that is about how fast this computer asked, not about the
    shop, and the helper rests for it (throttled). Until 15 Dec 2026 a 429 counted, so after an evening of them the
    laptop was kept from most Shopify shops for six hours."""
    return HelperRead.objects.filter(
        Q(status=HelperRead.Status.HANDED_BACK, note__contains=UNREACHABLE)
        | (Q(status=HelperRead.Status.FAILED, note__contains=REFUSED)
           & ~Q(note__contains="HTTP Error 429") & ~Q(note__contains="HTTP 429")),
        helper=helper, finished_at__gte=now - UNREACHABLE_REST).values_list("retailer_id", flat=True)


def window(helper, run):
    """Whether the window that names itself ``run`` may read for ``helper`` (RUN_KEY): the one started last may. A
    helper from before 1.5 names no window, and reads only while no newer one is running."""
    key = RUN_KEY.format(helper.pk)
    current = cache.get(key) or ""
    mine = RUN_RE.match(str(run or ""))
    if mine is None:
        return not current
    theirs = RUN_RE.match(current)
    if theirs is not None and current != run and int(theirs.group(1)) > int(mine.group(1)):
        return False
    cache.set(key, run, RUN_KEPT)
    return True


def eligible(now, helper=None):
    """Due shops a helper may read, High reading priority first, then the one unread longest. Not one ``helper``
    could not reach or was refused by in the last UNREACHABLE_REST (barred): the server reads that one."""
    found = (
        Retailer.due(now)
        .filter(source_type=Retailer.Source.SHOPIFY, session_url="", feed_url="", closed_since__isnull=True,
                error_streak=0, last_ok_at__isnull=False)
        .exclude(source_url="")
        .exclude(helper_reads__status__in=HelperRead.OPEN)
    )
    if helper is not None:
        found = found.exclude(pk__in=barred(helper, now))
    # The owner's Read now first, then by priority, then the shop unread longest, as the reader's own line goes
    # (worker.line_key).
    asked = Case(When(next_read_at__lte=now - (crawl.READ_NOW_AHEAD - timedelta(hours=1)), then=Value(0)),
                 default=Value(1), output_field=IntegerField())
    return found.annotate(asked=asked).order_by("asked", "-read_priority", "last_ok_at", "name")


def waiting_for(helper):
    """How many of ``helper``'s reads are sent and not yet saved (WAITING_MOST)."""
    return HelperRead.objects.filter(helper=helper, status__in=[HelperRead.Status.WAITING, HelperRead.Status.SAVING]).count()


def gap_for(shop):
    """Seconds between two requests to the shop: at least LEAST_GAP, or its own wait."""
    return max(LEAST_GAP, shop_limits.gap_for(shop))


def readable(shop):
    """Whether a helper may be given the shop, by the robots.txt rules kept here: they are known, and leave open its
    product list (or it is read by its sections, page_plan) and one of its first pages. Never asks the shop."""
    base = shop.source_url.rstrip("/")
    products = robots.may_read(f"{base}/products.json?limit=250&page=1")
    return products is not None and (products or bool(importers.section_handles(shop))) and bool(first_pages(shop))


def claim(helper, want, now=None, version="", holding=None):
    """Up to ``want`` due shops for ``helper``, within its Shops at once. Each one's next read moves on, as the
    reader's own does when it starts a read (worker.stamp_read), so the reader does not read it too. Every call keeps
    the reads the helper holds for another LEASE: it is still reading them. ``holding``: the ids of the reads the
    helper says it holds (from version 1.5); the others it is down for were left behind and go back (READ_LONGEST)."""
    now = now or timezone.now()
    expire(now)
    Helper.objects.filter(pk=helper.pk).update(last_seen_at=now, version=str(version or "")[:20])
    reading = HelperRead.objects.filter(helper=helper, status=HelperRead.Status.READING)
    if holding is not None:
        left, why = reading.exclude(pk__in=list(holding)), LEFT_BEHIND
    else:
        left, why = reading.filter(claimed_at__lt=now - READ_LONGEST), LEFT_TOO_LONG
    for read in list(left):
        finish(read, HelperRead.Status.TIMED_OUT, why, now)
    held = reading.update(expires_at=now + LEASE)
    if not helper.is_active or crawl.all_paused() or helper.resting(now):
        return []
    room = max(0, min(int(want or 0), helper.max_shops - held))
    if not room or waiting_for(helper) >= WAITING_MOST:
        return []
    taken = []
    for shop in eligible(now, helper)[:room * 3 + LOOK_PAST]:
        if len(taken) >= room:
            break
        if shop_limits.cooling(shop.source_url, now) is not None or not readable(shop):
            continue
        moved = Retailer.objects.filter(due_now(now), pk=shop.pk).update(
            next_read_at=now + timedelta(minutes=shop.every_minutes))
        if not moved:
            continue   # the reader started it a moment ago
        taken.append(HelperRead.objects.create(helper=helper, retailer=shop, claimed_at=now, expires_at=now + LEASE))
    return taken


def plural(n, one, many=None):
    return f"{n} {one if n == 1 else many or one + 's'}"


def rest_words(until, now):
    """What a resting helper is told. It names the minutes left, so the line changes each minute (idle_words)."""
    left = max(1, -(-int((until - now).total_seconds()) // 60))
    return (f"Shops asked this computer to slow down (HTTP 429), so it rests for another {plural(left, 'minute')}, "
            f"until {timezone.localtime(until):%H:%M}, and then reads more slowly for a while.")


def idle_words(helper, now=None):
    """Why ``helper`` is given no shop to read, in a sentence for its window and for Admin; "" when it is given some.

    The owner, 15 Dec 2026, of a window that had said nothing since it started: "Does the new laptop helper not
    actually provide any logs anymore? Because it used to." It said a line for each shop it took and each it sent, so
    with nothing to take it said nothing, and resting, switched off, caught up and broken all looked the same. Each
    sentence names minutes left, so a helper that prints what it is told when that changes prints a line a minute.
    Four small queries, and only while a helper waits."""
    now = now or timezone.now()
    if not helper.is_active:
        return "This helper is switched off in Admin."
    if crawl.all_paused():
        return "Pause all is on in RipRaptor, so no shop is read until Resume all is tapped."
    resting = helper.resting(now)
    if resting:
        return rest_words(resting, now)
    unsaved = waiting_for(helper)
    if unsaved >= WAITING_MOST:
        return (f"Nothing for this computer to read right now: {unsaved} shops it has read are waiting for RipRaptor "
                f"to save them, and it is given no more until fewer than {WAITING_MOST} wait, so no read goes out of "
                "date unsaved.")
    rows = (Retailer.objects.filter(is_active=True, reading_paused=False, source_type=Retailer.Source.SHOPIFY,
                                    session_url="", feed_url="", closed_since__isnull=True)
            .exclude(source_url="")
            .values_list("pk", "error_streak", "last_ok_at", "backoff_until", "next_read_at", "source_url"))
    kept_from = set(barred(helper, now))
    held = set(HelperRead.objects.filter(status__in=HelperRead.OPEN).values_list("retailer_id", flat=True))
    servers = saving = fresh = due = unknown = 0
    soonest = None
    for pk, streak, last_ok, backoff, next_read, address in rows:
        if pk in held:
            saving += 1
        elif streak or last_ok is None or (backoff is not None and backoff > now) or pk in kept_from:
            servers += 1
        elif next_read is not None and next_read > now:
            fresh += 1
            soonest = next_read if soonest is None else min(soonest, next_read)
        elif robots.may_read(f"{address.rstrip('/')}/products.json") is None:
            unknown += 1
        else:
            due += 1
    if not (servers or saving or fresh or due or unknown):
        return "Nothing for this computer to read: RipRaptor has no Shopify shop a helper can read."
    parts = []
    if fresh:
        left = max(1, -(-int((soonest - now).total_seconds()) // 60))
        parts.append(f"{plural(fresh, 'shop')} it reads {'is' if fresh == 1 else 'are'} up to date, the next due in "
                     f"{plural(left, 'minute')}")
    if saving:
        parts.append(f"{saving} already read {'is' if saving == 1 else 'are'} waiting to be saved")
    if servers:
        parts.append(f"{servers} {'is' if servers == 1 else 'are'} left to the server (resting after a 429 or an "
                     f"error, or not read yet)")
    if unknown:
        parts.append(f"{unknown} {'waits' if unknown == 1 else 'wait'} for the server to look at "
                     f"{'its' if unknown == 1 else 'their'} robots.txt first")
    if due:
        parts.append(f"{due} {'is' if due == 1 else 'are'} due and will be given in a moment")
    return "Nothing for this computer to read right now: " + "; ".join(parts) + "."


def in_hand_words(helper, count):
    """What a helper from before 1.5 is told when it asked for shops, was given none and is down as reading some: it
    cannot say which it holds, so a closed window's may be among them (READ_LONGEST)."""
    full = count >= helper.max_shops
    return (f"RipRaptor has {plural(count, 'shop')} down as being read by this computer"
            + (", every slot it has, so it is given no more" if full else " and no other shop is due for it")
            + ". Any left behind by a window that was closed go back 30 minutes after they were taken.")


def first_pages(shop):
    """The first pages of a read, those the shop's robots.txt leaves open."""
    base = shop.source_url.rstrip("/")
    # The importer asks for collections.json?limit=250 and, when it picks sealed sections, page by page: one listing
    # serves both (Replay).
    return open_to_us([page(f"{base}/meta.json"),
                       listing(f"{base}/collections.json", "collections", importers.SECTION_LIST_PAGES, SHORT)])


def open_to_us(asked):
    """``asked`` (page and listing entries) without those the shop's robots.txt closes."""
    urls = {id(entry): entry.get("url") or f"{entry['listing']}?limit=250&page=1" for entry in asked}
    shut = robots.closed(urls.values())
    return [entry for entry in asked if urls[id(entry)] not in shut]


def job(read):
    """What a helper needs to start a read: the shop, its pace, and its first pages."""
    shop = read.retailer
    base = shop.source_url.rstrip("/")
    return {
        "id": read.pk,
        "shop": shop.name,
        "base": base,
        "gap": gap_for(shop),
        "lease": int(LEASE.total_seconds()),
        "first": first_pages(shop),
    }


def page(url):
    return {"url": url}


def listing(url, key, most, until, seen=False):
    """A paged listing the helper reads as ``{url}?limit=250&page=N`` from 1 to ``most``, ending as ``until`` says or
    at a page that repeats the first. ``seen``: its products count as read for the single products (page_plan)."""
    return {"listing": url, "key": key, "most": most, "until": until, "seen": seen}


def repick_soon(shop, now):
    """Whether the importer may pick the shop's sealed sections again before the read is saved: it does so a week
    after it last picked (importers.AUTO_SECTIONS_EVERY)."""
    return shop.auto_collection_at is None or now + LEASE - shop.auto_collection_at >= importers.AUTO_SECTIONS_EVERY


def page_plan(shop, fetch, now=None):
    """Which listings and single products the importer will read after the shop's first pages (``fetch`` serves
    those), worked out with its own functions (importers.shopify_offers): {"listings": [...], "extras": [urls]}."""
    now = now or timezone.now()
    base = shop.source_url.rstrip("/")
    currency = importers.shop_currency(base, fetch=fetch)
    if currency and currency != "GBP":
        return {"listings": [], "extras": []}   # the read stops there, as the server's own would
    listed = importers.shop_collections(base, fetch=fetch)
    names = list(importers.preorder_collections(base, fetch=fetch, listed=listed if listed is not None else []))
    if listed is not None:
        names += [c.get("handle", "") for c in listed if importers.deal_terms(c) is not None]
        words = importers.sale_words()
        if words is not None:
            names += [c.get("handle", "") for c in listed
                      if words.search(f"{c.get('handle') or ''} {c.get('title') or ''}")]
    listings = [listing(f"{base}/collections/{name}/products.json", "products", COLLECTION_PAGES, SHORT)
                for name in dict.fromkeys(names)]
    own = bool((shop.collection or "").strip())
    sections = importers.section_handles(shop)
    if sections and not own and repick_soon(shop, now):
        sections = list(dict.fromkeys(sections + importers.sealed_sections(base, fetch=fetch)))
    if not sections:
        listings.append(listing(f"{base}/products.json", "products", importers.MAX_SHOPIFY_PAGES, EMPTY))
        return {"listings": open_to_us(listings), "extras": []}
    listings += [listing(f"{base}/collections/{name}/products.json", "products", importers.MAX_SHOPIFY_PAGES,
                         EMPTY, seen=True) for name in sections]
    listings.append(listing(f"{base}/products.json", "products", importers.NEWEST_PAGES, EMPTY, seen=True))
    kept = (shop.extra_products or "").split()
    if not own:
        kept = [h for h in importers.known_handles(shop) if h not in kept] + kept
    extras = list(dict.fromkeys(kept))[-importers.MAX_EXTRA_PRODUCTS:]
    extras = [f"{base}/products/{handle}.js" for handle in extras]
    shut = robots.closed(extras)
    return {"listings": open_to_us(listings), "extras": [url for url in extras if url not in shut]}


# What a helper sends ---------------------------------------------------------------------------------------------

def folder(read):
    return Path(settings.RIPRAPTOR_HELPER_DIR) / str(read.pk)


def discard(read):
    shutil.rmtree(folder(read), ignore_errors=True)


def checked(record, base):
    """One record a helper sent, checked and in the shape Replay reads: url, status, body, retry_after, headers,
    note. Raises BadUpload."""
    if not isinstance(record, dict):
        raise BadUpload("a record is not an object")
    url, status = record.get("url"), record.get("status")
    if not isinstance(url, str) or not url.startswith(f"{base}/") or len(url) > 2000:
        raise BadUpload("a page is not on the shop's own address")
    if not isinstance(status, int) or isinstance(status, bool) or not 0 <= status < 600:
        raise BadUpload("a page has no status")
    body = record.get("body") or ""
    if not isinstance(body, str):
        raise BadUpload("a page's text is not text")
    retry_after = record.get("retry_after")
    if retry_after is not None and (not isinstance(retry_after, (int, float)) or isinstance(retry_after, bool)
                                    or not 0 <= retry_after < 10 ** 7):
        retry_after = None
    headers = record.get("headers") or {}
    if not isinstance(headers, dict):
        headers = {}
    headers = {str(k)[:100]: str(v)[:500] for k, v in list(headers.items())[:60]}
    return {"url": url, "status": status, "body": body if status == 200 else body[:importers.ERROR_BODY_BYTES],
            "retry_after": float(retry_after) if retry_after is not None else None, "headers": headers,
            "note": str(record.get("note") or "")[:300]}


def records_in(raw, base, budget):
    """Each record in one part a helper sent (gzip of JSON lines), checked, one at a time. ``budget`` is a one-item
    list of the bytes still allowed. Raises BadUpload."""
    try:
        stream = gzip.GzipFile(fileobj=io.BytesIO(raw))
        while True:
            line = stream.readline(LINE_BYTES + 1)
            if not line:
                return
            if len(line) > LINE_BYTES:
                raise BadUpload("a page is too big")
            budget[0] -= len(line)
            if budget[0] < 0:
                raise BadUpload("the read is too big")
            if line.strip():
                yield checked(json.loads(line), base)
    except (OSError, EOFError, zlib.error, ValueError) as exc:
        raise BadUpload(f"what was sent could not be read ({type(exc).__name__})") from exc


def stored_records(read):
    """Every record the helper sent for ``read``, part by part."""
    base = read.retailer.source_url.rstrip("/")
    budget = [READ_BYTES]
    for path in sorted(folder(read).glob("*.gz")):
        yield from records_in(path.read_bytes(), base, budget)


def refusal(record):
    """Whether a record is the shop saying stop: a 403 or 429, or a wait longer than a read waits."""
    retry_after = record.get("retry_after")
    return record["status"] in importers.LOGGED_STATUSES or (
        record["status"] >= 400 and retry_after is not None and retry_after > importers.INLINE_WAIT_MOST)


def note_refusal(record):
    """Log a refusal the helper met, as importers.log_refusal does for the server's own, and cool the shop down."""
    logger.warning("HTTP %s from %s (read by a laptop helper). Headers: %s. Answer (first %d characters, "
                   "sanitised): %s", record["status"], record["url"],
                   importers.sanitised_headers(record["headers"]) or "none",
                   importers.ERROR_BODY_CHARS, importers.sanitised_text(record["body"]) or "empty")
    shop_limits.start(record["url"], record["status"], record["retry_after"])


def receive(read, raw, last=False, seconds=None, now=None):
    """Keep one part of what a helper read for ``read``. With ``last``, the read waits for the reader to save it.
    Returns the pages in this part. Raises BadUpload."""
    now = now or timezone.now()
    if read.status == HelperRead.Status.THROTTLED:
        return 0   # closed when the shop said 429: what the helper still sends of it is not kept
    if read.status != HelperRead.Status.READING:
        raise BadUpload("this read is no longer the helper's")
    if len(raw) > PART_BYTES:
        raise BadUpload("the part is too big")
    if read.parts >= MOST_PARTS:
        raise BadUpload("the read has too many parts")
    base = read.retailer.source_url.rstrip("/")
    budget = [READ_BYTES - read.bytes_read]
    pages = 0
    slow_down, asked_to_wait = False, 0
    for record in records_in(raw, base, budget):
        pages += 1
        if refusal(record):
            note_refusal(record)
            if record["status"] == THROTTLE_STATUS:
                slow_down = True
                asked_to_wait = max(asked_to_wait, record.get("retry_after") or 0)
    if slow_down:
        throttled(read, now, retry_after=asked_to_wait)
        return pages
    target = folder(read)
    target.mkdir(parents=True, exist_ok=True)
    (target / f"{read.parts + 1:02d}.gz").write_bytes(raw)
    read.parts += 1
    read.pages += pages
    read.bytes_sent += len(raw)
    read.bytes_read = READ_BYTES - budget[0]
    read.expires_at = now + LEASE
    fields = ["parts", "pages", "bytes_sent", "bytes_read", "expires_at"]
    if last:
        read.status, read.uploaded_at = HelperRead.Status.WAITING, now
        if isinstance(seconds, (int, float)) and not isinstance(seconds, bool):
            read.fetch_seconds = int(min(max(seconds, 0), LEASE.total_seconds() * 2))
        fields += ["status", "uploaded_at", "fetch_seconds"]
    HelperRead.objects.filter(pk=read.pk, status=HelperRead.Status.READING).update(
        **{name: getattr(read, name) for name in fields})
    return pages


def throttled(read, now=None, retry_after=0):
    """A shop told the helper 429: close ``read`` with nothing saved and no failed read counted for the shop (it rests
    already: note_refusal), and rest the helper: no shop for Helper.REST_FIRST, twice as long for each time in a row,
    and never less than the shop's own Retry-After (``retry_after``, in seconds, REST_MOST_ASKED at most). Reads of
    the same moment count once."""
    now = now or timezone.now()
    read.status = HelperRead.Status.THROTTLED
    finish(read, HelperRead.Status.THROTTLED, THROTTLED_NOTE, now)
    helper = Helper.objects.get(pk=read.helper_id)
    if helper.resting(now):
        return helper.rest_until
    streak = helper.slowed(now) + 1
    rest = min(Helper.REST_FIRST * 2 ** (streak - 1), Helper.REST_LONGEST)
    try:
        asked = timedelta(seconds=min(max(float(retry_after or 0), 0), REST_MOST_ASKED.total_seconds()))
    except (TypeError, ValueError):
        asked = timedelta(0)
    rest = max(rest, asked)   # what the shop asked for is honoured when it is the longer
    Helper.objects.filter(pk=helper.pk).update(rest_until=now + rest, throttled_streak=streak, throttled_at=now)
    logger.warning("Laptop helper %s rests for %d minutes, until %s: a shop asked it to slow down (HTTP 429), "
                   "%d time%s in a row", helper.name, round(rest.total_seconds() / 60),
                   timezone.localtime(now + rest).strftime("%H:%M"), streak, "" if streak == 1 else "s")
    return now + rest


def plan(read, raw, now=None):
    """Keep the shop's first pages (claim's job) and say what to read next (page_plan)."""
    receive(read, raw, now=now)
    if read.status == HelperRead.Status.THROTTLED:
        return {"listings": [], "extras": []}
    replay = Replay(read.retailer.source_url.rstrip("/"), stored_records(read))
    return page_plan(read.retailer, replay, now=now)


def finish(read, status, note="", now=None, run=None):
    """Close ``read``: its pages are deleted, and a read the server should do itself (handed back, timed out) makes the
    shop due now."""
    now = now or timezone.now()
    HelperRead.objects.filter(pk=read.pk).update(status=status, note=str(note or "")[:300], finished_at=now,
                                                 **({"run": run} if run is not None else {}))
    discard(read)
    if status in (HelperRead.Status.HANDED_BACK, HelperRead.Status.TIMED_OUT, HelperRead.Status.FAILED,
                  HelperRead.Status.THROTTLED) and run is None:
        Retailer.objects.filter(pk=read.retailer_id, next_read_at__gt=now).update(next_read_at=now)


def hand_back(read, note="", now=None):
    """The helper gives a read back unfinished: the server reads the shop itself."""
    if read.status == HelperRead.Status.READING:
        finish(read, HelperRead.Status.HANDED_BACK, note or "Handed back by the helper.", now)


def expire(now=None):
    """Reads not heard of for their lease go back to the server; pages sent but never saved go once too old; finished
    reads are forgotten after KEPT. One query when there is nothing to do."""
    now = now or timezone.now()
    found = HelperRead.objects.filter(
        Q(status=HelperRead.Status.READING, expires_at__lt=now)
        | Q(status=HelperRead.Status.WAITING, uploaded_at__lt=now - WAITING_LONGEST)
        | (Q(finished_at__lt=now - KEPT) & ~Q(status__in=HelperRead.OPEN))
    )
    for read in found:
        if read.status == HelperRead.Status.READING:
            finish(read, HelperRead.Status.TIMED_OUT, "The helper did not finish in time.", now)
        elif read.status == HelperRead.Status.WAITING:
            finish(read, HelperRead.Status.TIMED_OUT, "Not saved in time.", now)
        else:
            discard(read)
            read.delete()


def waiting():
    """Reads whose pages are all in, waiting for the reader to save them, oldest first."""
    return HelperRead.objects.filter(status=HelperRead.Status.WAITING).select_related("retailer", "helper") \
        .order_by("uploaded_at")


def take_for_saving(read_id):
    """Mark a waiting read as being saved. False when it is no longer waiting."""
    return bool(HelperRead.objects.filter(pk=read_id, status=HelperRead.Status.WAITING)
                .update(status=HelperRead.Status.SAVING))


def restarted(now=None):
    """Reads the reader was saving when it stopped: failed, and their shops read again by the server."""
    now = now or timezone.now()
    for read in HelperRead.objects.filter(status=HelperRead.Status.SAVING):
        finish(read, HelperRead.Status.FAILED, "The reader restarted while saving it.", now)


def apply(read, now=None):
    """Save a read whose pages are all in, with the importer (importers.run_import), and return its run."""
    shop = read.retailer
    try:
        replay = Replay(shop.source_url.rstrip("/"), stored_records(read))
        run = importers.run_import(shop, fetch=replay)
    except Exception as exc:
        finish(read, HelperRead.Status.FAILED, f"Could not be saved: {type(exc).__name__}: {exc}", now)
        raise
    note = run.error
    if run.error and replay.refused is not None:
        # Said on the read, so the shop is not given to this helper again for a while (eligible).
        note = f"Not saved: {REFUSED} with HTTP {replay.refused['status']}. {run.error}"
    finish(read, HelperRead.Status.FAILED if run.error else HelperRead.Status.SAVED, note, now, run=run)
    return run


# Serving the pages to the importer -------------------------------------------------------------------------------

def as_js(product):
    """A products.json entry in the /products/<handle>.js shape (importers.js_product reads it back): the same
    product, from the same read."""
    def pence(value):
        amount = importers.money(value)
        return int(amount * 100) if amount is not None else None

    return {
        "handle": product.get("handle", ""), "title": product.get("title", ""),
        "type": product.get("product_type", ""), "vendor": product.get("vendor", ""), "tags": product.get("tags") or [],
        "published_at": product.get("published_at"),
        "description": product.get("body_html") or "",
        "images": [image.get("src") for image in product.get("images") or [] if isinstance(image, dict)],
        "variants": [
            {"id": v.get("id"), "title": v.get("title"), "available": bool(v.get("available")),
             "barcode": v.get("barcode"), "price": pence(v.get("price")),
             "compare_at_price": pence(v.get("compare_at_price")),
             "featured_image": {"src": (v.get("featured_image") or {}).get("src")}}
            for v in product.get("variants") or [] if isinstance(v, dict)
        ],
    }


def failure(url, record):
    """The error the server's own fetch raises for an answer like ``record``'s (importers.open_with_retries)."""
    status = record["status"]
    if status == 0:
        return importers.ImportError_(f"Could not fetch {url}: {record['note'] or 'no answer'}")
    try:
        reason = http.HTTPStatus(status).phrase
    except ValueError:
        reason = ""
    retry_after = record["retry_after"]
    said = f"; asked to wait {int(round(retry_after))} seconds" if retry_after is not None else ""
    return importers.HttpRefused(f"Could not fetch {url}: HTTP Error {status}: {reason}{said}", status, retry_after)


class Replay:
    """A fetch that serves the importer the pages a helper read, kept compressed one by one so a big shop's read
    never sits in memory whole.

    - A page asked for as ``collections.json?limit=250`` is served from page 1 of the collection list (job).
    - A single product (``products/<handle>.js``) the helper did not ask for, because the shop's newest products
      showed it, is served from that same answer (as_js): the importer asks for it only when it is not one of ours.
    - A page the helper did not read raises as a page that could not be read; after the shop refused the helper,
      as a shop cooling down (importers.CoolingDown). One it was not given, as the shop's robots.txt closes it, raises
      as the server's own request for it would (importers.RobotsRefused)."""

    def __init__(self, base, records):
        self.base = base
        self.pages, self.failed, self.newest = {}, {}, {}
        self.refused = None
        newest = {f"{base}/products.json?limit=250&page={n}" for n in range(1, importers.NEWEST_PAGES + 1)}
        for record in records:
            url = record["url"]
            if record["status"] != 200:
                self.failed[url] = record
                if self.refused is None and refusal(record):
                    self.refused = record
                continue
            body = record["body"].encode()
            self.pages[url] = zlib.compress(body, 1)
            if url in newest:
                self.keep_newest(body)

    def keep_newest(self, body):
        try:
            products = json.loads(body).get("products") or []
        except (ValueError, AttributeError):
            return
        for product in products:
            if isinstance(product, dict) and product.get("handle"):
                self.newest.setdefault(product["handle"], product)

    def __call__(self, url, *args, **kwargs):
        if url.endswith("/collections.json?limit=250"):
            url += "&page=1"
        if url in self.pages:
            return zlib.decompress(self.pages[url])
        if url in self.failed:
            raise failure(url, self.failed[url])
        found = JS_PRODUCT.search(url)
        if found and url.startswith(f"{self.base}/products/") and found.group(1) in self.newest:
            return json.dumps(as_js(self.newest[found.group(1)])).encode()
        if self.refused is not None:
            raise importers.CoolingDown(f"Not asked for {url}: {REFUSED} with HTTP Error "
                                        f"{self.refused['status']}")
        if robots.closed([url]):
            raise importers.RobotsRefused(url)
        raise importers.ImportError_(f"Could not fetch {url}: the helper did not read it")


# For the reader panel and Admin ----------------------------------------------------------------------------------

def summary(now=None):
    """Each helper with what it is doing: [{"name", "on", "seen", "reading", "waiting", "saved", "failed",
    "handed_back"}], the last three over the last 24 hours. Two queries, and four more for each helper that is
    running with nothing to read (idle_words)."""
    from django.db.models import Count

    now = now or timezone.now()
    day = now - timedelta(hours=24)
    counts = {}
    rows = (HelperRead.objects.filter(Q(status__in=HelperRead.OPEN) | Q(finished_at__gte=day))
            .values("helper_id", "status").annotate(n=Count("pk")))
    for row in rows:
        counts.setdefault(row["helper_id"], {})[row["status"]] = row["n"]
    shown = []
    for helper in Helper.objects.all():
        mine = counts.get(helper.pk, {})
        shown.append({
            "name": helper.name, "on": helper.is_active, "seen": helper.last_seen_at,
            "reading": mine.get(HelperRead.Status.READING, 0),
            "waiting": mine.get(HelperRead.Status.WAITING, 0) + mine.get(HelperRead.Status.SAVING, 0),
            "saved": mine.get(HelperRead.Status.SAVED, 0), "failed": mine.get(HelperRead.Status.FAILED, 0),
            "handed_back": mine.get(HelperRead.Status.HANDED_BACK, 0) + mine.get(HelperRead.Status.TIMED_OUT, 0),
            "throttled": mine.get(HelperRead.Status.THROTTLED, 0),
            "resting": helper.resting(now), "rate": helper.rate_now(now), "slowed": helper.slowed(now),
            # Why a helper that is running has nothing to read (idle_words); its rest has a line of its own.
            "idle": idle_words(helper, now) if (
                helper.is_active and helper.last_seen_at and now - helper.last_seen_at <= HEARD_FROM
                and not mine.get(HelperRead.Status.READING, 0) and not helper.resting(now)) else "",
        })
    return shown
