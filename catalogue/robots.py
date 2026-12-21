"""
What each shop's robots.txt asks of RipRaptor, obeyed on every read.

The owner, 21 Dec 2026, asking how the reader respects robots.txt: until then it was looked at when a shop was added,
before Claude opened a product page and before a shop's Trustpilot link was looked for, and never again. A shop that
asked robots to stay out after it joined was read on regardless. Told so, he chose "Check every read".

- **Where.** Every request a shop's own address is sent goes through importers.open_with_retries (whole reads, single
  stock checks, pre-order looks, the stockist finder, barcodes, delivery pages, the commands that try a shop). It asks
  check() first, and a page the shop closes to us is never sent for (importers.RobotsRefused). Pictures are looked at
  the same way (pictures.look, set_colours.fetch). A laptop helper is only given a shop whose rules are kept here, and
  only the pages they allow (helper.claim, helper.page_plan).
  The delivery check's test basket, which has an opener of its own, asks too (delivery.CartSession): most Shopify
  shops close their basket pages, so for those the charge comes from the shop's delivery page.
- **How often.** The file is read once a day for each address (KEEP), by the first request that needs it.
- **What it says.** As the standard has it (RFC 9309): the group naming RipRaptor, or else the one for every robot
  (*); the longest rule that matches wins, Allow on a tie; * and $ in a rule mean what they do there. A missing file
  (404, 410 and most other 4xx) allows everything. A 401 or 403 is the shop turning us away: nothing is read, and the
  read fails with that status, so a shop shut behind its password page is still known for one. One that cannot be read
  (a timeout, a 429, a 5xx) is asked again RETRY later: until then the last rules kept, up to OLD_MOST old, are used,
  and with none the shop is not read.
- **Crawl-delay** in our group is waited between requests like the shop's own wait (shop_limits.gap_for), up to
  DELAY_MOST.
- **What is not asked.** A product feed the shop approved for us, and a picture the owner or a visitor asks to share:
  neither is a robot looking round the shop (agreed). A shop that gave us permission in words is read whatever its
  file says, once who said so and when is written on it (Retailer.read_permission).

A shop that asked not to be on RipRaptor is refused before any of this, its robots.txt included (catalogue/opt_out.py).

Kept in the cache every process shares, so a request asks the database nothing, except for a permission, and only about
a page a shop closes. What each file said is also kept for good, one row for each change of answer (record,
models.RobotsRecord), so there is always an answer to "what did that shop's robots.txt say, and when did you look?".
"""

import contextlib
import contextvars
import hashlib
import logging
import re
import threading
import time
import urllib.parse

from django.core.cache import cache

logger = logging.getLogger(__name__)

AGENT_NAME = "RipRaptor"             # as it is written for a shop to put in its robots.txt (/for-shops/)
TOKEN = "ripraptor"                # the name a group is matched by: the first word of importers.USER_AGENT
KEEP = 24 * 3600                   # seconds before a shop's file is read again
OLD_MOST = 7 * 24 * 3600           # and how old the last rules may be while the file cannot be read
RETRY = 15 * 60                    # a file that could not be read is asked again after this long
READ_SECONDS = 15                  # one read of the file is given up after this long
CURRENT = KEEP + 3600              # rules this young are good enough to plan a laptop's read by (may_read)
DELAY_MOST = 30.0                  # the longest Crawl-delay waited; longer is waited as this
RULES_MOST = 2000                  # rules of one file that are kept,
PATH_MOST = 500                    # and characters of one rule
PERMISSION_FOR = 3600              # seconds a shop's permission, or its lack, is remembered (Read now asks again)
UNRESERVED = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
ESCAPED = re.compile(rb"%([0-9A-Fa-f]{2})")

_agreed = contextvars.ContextVar("robots_agreed", default=False)
_locks, _guard = {}, threading.Lock()


# The rules --------------------------------------------------------------------------------------------------------

def normal(path):
    """A path or a rule with its escapes written one way, so "/caf%c3%a9" and "/café" are the same: characters that
    never need escaping are not, and any other byte outside plain ASCII is."""
    raw = ESCAPED.sub(lambda found: _unescaped(int(found.group(1), 16)), path.encode("utf-8", "replace"))
    return "".join(chr(byte) if 0x21 <= byte < 0x7F else f"%{byte:02X}" for byte in raw)


def _unescaped(byte):
    return bytes([byte]) if byte in UNRESERVED else b"%%%02X" % byte


def matches(rule, path):
    """Whether ``rule`` (already normal) matches ``path`` from its start: * is any run of characters, a $ at the end
    is the end of the path. Walks the path once for each piece, so no rule can be slow to try."""
    ends = rule.endswith("$")
    pieces = (rule[:-1] if ends else rule).split("*")
    if not path.startswith(pieces[0]):
        return False
    at = len(pieces[0])
    if len(pieces) == 1:
        return not ends or at == len(path)
    for piece in pieces[1:-1]:
        found = path.find(piece, at)
        if found < 0:
            return False
        at = found + len(piece)
    last = pieces[-1]
    if ends:
        return len(path) - len(last) >= at and path.endswith(last)
    return path.find(last, at) >= 0


class Rules:
    """What a robots.txt asks of us: ``rules`` [(allowed, path)] and ``delay``, the seconds it asks between requests."""

    def __init__(self, rules=(), delay=None):
        self.rules, self.delay = [(bool(allow), path) for allow, path in rules], delay

    def allows(self, url):
        parts = urllib.parse.urlsplit(url)
        path = normal((parts.path or "/") + (f"?{parts.query}" if parts.query else ""))
        if path == "/robots.txt":
            return True
        best, allowed = -1, True
        for allow, rule in self.rules:
            if (len(rule) > best or (len(rule) == best and allow)) and matches(rule, path):
                best, allowed = len(rule), allow
        return allowed

    def can_fetch(self, _agent, url):
        """As urllib.robotparser asks it, for the callers written for that."""
        return self.allows(url)


def parse(text):
    """The Rules a robots.txt has for us (the module's notes)."""
    ours, everyone = [], []
    group_for, naming = [], False      # the lists the group being read is written to, and whether it is still named
    for line in text.lstrip("\ufeff").splitlines():
        field, colon, value = line.split("#", 1)[0].partition(":")
        if not colon:
            continue
        field, value = field.strip().lower(), value.strip()
        if field == "user-agent":
            if not naming:
                group_for, naming = [], True
            name = value.lower()
            if name == "*":
                group_for.append(everyone)
            elif re.match(rf"{TOKEN}\b", name):
                group_for.append(ours)
        elif field in ("allow", "disallow", "crawl-delay"):
            naming = False
            for group in group_for:
                group.append((field, value))
    # A group that names us is the whole of what we follow, even one with no rules in it.
    named = ours or (() if _names_us(text) else everyone)
    rules, delay = [], None
    for field, value in named:
        if field == "crawl-delay":
            delay = max(delay or 0.0, _seconds(value)) or None
        elif value and len(rules) < RULES_MOST:       # an empty Disallow closes nothing
            rule = normal(value[:PATH_MOST])
            rules.append((field == "allow", rule if rule.startswith(("/", "*")) else "/" + rule))
    return Rules(rules, delay)


def _names_us(text):
    return re.search(rf"^\s*user-agent\s*:\s*{TOKEN}\b", text, re.I | re.M) is not None


def _seconds(value):
    try:
        asked = float(value)
    except ValueError:
        return 0.0
    return min(asked, DELAY_MOST) if asked > 0 else 0.0      # never a "nan" or a minus


# Keeping them -----------------------------------------------------------------------------------------------------

def origin_of(url):
    """The address a robots.txt speaks for, https://shop.example, or "" for what is not a web page."""
    parts = urllib.parse.urlsplit(url or "")
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return ""
    return f"{parts.scheme.lower()}://{parts.netloc.rpartition('@')[2].lower()}"


def _key(origin):
    return "robots:" + hashlib.sha256(origin.encode()).hexdigest()[:40]


def _store(origin, rules, now=None):
    now = time.time() if now is None else now
    kept = {"rules": rules.rules, "delay": rules.delay, "at": now, "tried": now, "why": ""}
    cache.set(_key(origin), kept, OLD_MOST)
    return kept


def note(url, body=None, exc=None):
    """Keep what a request for a robots.txt came to: its ``body``, or the ImportError_ it raised. Called for every one
    sent (importers.open_with_retries), whatever it was sent for: a website shop's is also read for its sitemaps."""
    if urllib.parse.urlsplit(url).path == "/robots.txt":
        learn(origin_of(url), body, exc)


def learn(origin, body=None, exc=None):
    """Keep what ``origin``'s robots.txt says, in the cache and in the record. Returns what is kept now."""
    from . import importers
    from .models import RobotsRecord

    outcomes = RobotsRecord.Outcome
    now = time.time()
    if exc is None:
        rules = parse(bytes(body[:importers.ROBOTS_BYTES]).decode("utf-8", "replace"))
        record(origin, None, rules)
        return _store(origin, rules, now)
    status = importers.status_of(exc)
    if status is not None and 400 <= status < 500 and status not in (401, 403, 408, 429):
        record(origin, outcomes.NONE)
        return _store(origin, Rules(), now)
    record(origin, outcomes.REFUSED if status in (401, 403) else outcomes.UNREADABLE)
    kept = cache.get(_key(origin))
    if kept is None or status in (401, 403) or now - kept["at"] >= OLD_MOST:
        kept = {"rules": [], "delay": None, "at": 0}
    kept = {**kept, "tried": now, "why": str(exc)[:300]}
    cache.set(_key(origin), kept, OLD_MOST)
    return kept


def forget(url):
    """Read the shop's file, and its permission, afresh next time (the owner's Read now)."""
    origin = origin_of(url)
    if origin:
        cache.delete_many([_key(origin), _permission_key(origin)])


def _lock(origin):
    with _guard:
        return _locks.setdefault(origin, threading.Lock())


def _usable(kept, now):
    """Whether what is kept can be used without asking the shop: a day's rules, or a file just found unreadable."""
    return kept is not None and (now - kept["at"] < KEEP or now - kept["tried"] < RETRY)


def _read(origin, now):
    """Read ``origin``'s robots.txt. Returns what is kept of it now. A shop cooling down, or an address not on the
    public internet, raises as any request to it does."""
    from . import importers

    body = failed = None
    try:
        body = importers.fetch(f"{origin}/robots.txt", retries=1, deadline=time.monotonic() + READ_SECONDS)
    except (importers.CoolingDown, importers.NotPublic):
        raise
    except importers.ImportError_ as exc:
        failed = exc
    kept = cache.get(_key(origin))
    return kept if kept is not None and kept["tried"] >= now else learn(origin, body, failed)


def check(url):
    """Raise unless we may ask for ``url``: importers.OptedOut when the shop asked not to be here, RobotsRefused when
    its robots.txt says no, HttpRefused when that cannot be read and nothing it said before is kept. Returns the seconds spent reading the file (0 on nearly
    every request), so a request with a deadline is not charged for it."""
    from . import importers, opt_out

    if opt_out.covers(url):
        raise importers.OptedOut(url)
    origin = origin_of(url)
    if not origin or _agreed.get() or urllib.parse.urlsplit(url).path == "/robots.txt":
        return 0.0
    began = time.monotonic()
    kept = cache.get(_key(origin))
    if not _usable(kept, time.time()):
        with _lock(origin):
            kept = cache.get(_key(origin))      # another thread may have read it while this one waited
            now = time.time()
            if not _usable(kept, now):
                kept = _read(origin, now)
    if not kept["at"]:
        said = f"Not asked for {url}: the shop's robots.txt could not be read. {kept['why']}"
        raise importers.HttpRefused(said, importers.status_of(kept["why"]))
    if not Rules(kept["rules"]).allows(url) and not permitted(origin):
        raise importers.RobotsRefused(url)
    return time.monotonic() - began


def may_read(url):
    """True or False from the rules kept for ``url``, or None when none are kept from the last day. Never asks the
    shop, so a page being served (a laptop asking for work) never waits on one."""
    kept = cache.get(_key(origin_of(url)))
    if kept is None or time.time() - kept["at"] >= CURRENT:
        return None
    return Rules(kept["rules"]).allows(url) or permitted(origin_of(url))


def closed(urls):
    """The set of ``urls`` that the rules kept, however old, close to us. Never asks a shop, and looks each address's
    rules up once however many pages it is asked about."""
    known, found = {}, set()
    for url in urls:
        origin = origin_of(url)
        if origin not in known:
            kept = cache.get(_key(origin))
            known[origin] = Rules(kept["rules"]) if kept and kept["at"] and kept["rules"] else None
        rules = known[origin]
        if rules is not None and not rules.allows(url):
            if permitted(origin):
                known[origin] = None
            else:
                found.add(url)
    return found


def delay_for(url):
    """The seconds the shop's robots.txt asks between requests, from the rules kept, or 0. Never asks the shop."""
    kept = cache.get(_key(origin_of(url)))
    return float((kept or {}).get("delay") or 0)


# The record -------------------------------------------------------------------------------------------------------

# The pages RipRaptor asks a shop for, one of each kind, to say in the record which of them its robots.txt closes. The
# first is the shop's product list: a shop that closes it is not read.
SHOPIFY_PAGES = (("product list", "/products.json?limit=250&page=1"), ("collections", "/collections/new/products.json"),
                 ("single products", "/products/box.js"), ("search", "/search/suggest.json?q=box"),
                 ("basket", "/cart/add.js"), ("delivery page", "/policies/shipping-policy"))
WEBSITE_PAGES = (("whole site", "/"), ("sitemap", "/sitemap.xml"), ("delivery page", "/delivery"))


def record(origin, outcome, rules=None):
    """Write what a robots.txt came to in the record: a new row when the answer is not the last one's, else the last
    row's day and count moved on. Never raises: a record that cannot be written never stops a shop being read."""
    from django.db import transaction
    from django.utils import timezone

    from .models import Retailer, RobotsRecord
    from .shop_limits import host_of

    try:
        with transaction.atomic():
            host = host_of(origin)
            near = Retailer.objects.filter(source_url__icontains=host).only("pk", "source_url", "source_type")
            shop = next((row for row in near if host_of(row.source_url) == host), None)
            pages = WEBSITE_PAGES if shop is not None and shop.source_type == Retailer.Source.WEBSITE else SHOPIFY_PAGES
            closes = [name for name, path in pages if rules is not None and not rules.allows(origin + path)]
            if outcome is None:
                outcome = RobotsRecord.Outcome.CLOSED if pages[0][0] in closes else RobotsRecord.Outcome.OPEN
            lines = [f"{'Allow' if allow else 'Disallow'}: {path}" for allow, path in rules.rules] if rules else []
            now = timezone.now()
            values = {"outcome": outcome, "closes": ", ".join(closes), "said": "\n".join(lines)[:4000],
                      "delay": round(rules.delay, 1) if rules is not None and rules.delay else None}
            last = RobotsRecord.objects.filter(origin=origin).order_by("-last_at", "-pk").first()
            if last is not None and all((float(kept) if name == "delay" and kept is not None else kept) == values[name]
                                        for name in values for kept in [getattr(last, name)]):
                RobotsRecord.objects.filter(pk=last.pk).update(
                    last_at=now, checks=last.checks + 1, retailer_id=shop.pk if shop else last.retailer_id)
            else:
                RobotsRecord.objects.create(origin=origin[:250], retailer=shop, first_at=now, last_at=now, **values)
    except Exception:  # noqa: BLE001 - see above
        logger.exception("Could not keep the record of %s's robots.txt", origin)


# What is not asked ------------------------------------------------------------------------------------------------

@contextlib.contextmanager
def agreed():
    """Requests made inside are not a robot looking round a shop (a feed it approved for us, a picture being shared),
    so no robots.txt is asked about them."""
    before = _agreed.set(True)
    try:
        yield
    finally:
        _agreed.reset(before)


def _permission_key(origin):
    from .shop_limits import host_of

    return "robots-permission:" + hashlib.sha256(host_of(origin).encode()).hexdigest()[:40]


def prepare(url):
    """Look up the shop's permission now, when the rules kept for it close anything, for a caller about to ask for its
    pages from several threads: each would ask the database on a connection of its own (importers.sitemap_pages)."""
    kept = cache.get(_key(origin_of(url)))
    if kept is not None and not all(allow for allow, _path in kept["rules"]):
        permitted(origin_of(url))


def permitted(origin):
    """Whether a shop read from ``origin`` gave its permission in words (Retailer.read_permission). One query, and
    only for a page its robots.txt closes; remembered for PERMISSION_FOR."""
    key = _permission_key(origin)
    found = cache.get(key)
    if found is None:
        from .models import Retailer
        from .shop_limits import host_of

        host = host_of(origin)
        rows = (Retailer.objects.filter(source_url__icontains=host).exclude(read_permission="")
                .values_list("source_url", flat=True))
        found = any(host_of(source) == host for source in rows)
        cache.set(key, found, PERMISSION_FOR)
    return found
