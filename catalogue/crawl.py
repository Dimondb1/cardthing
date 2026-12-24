"""
Pause all and what the Crawl health page shows.

Pause all is WorkerState.paused, a database row, so the web workers that flip
it, the background reader and the hourly cron all see the same thing, and a
deploy that empties the cache leaves it alone. Before the background reader
the switch was a file called crawl-paused in the cache folder; a file left
from then still counts as paused until Resume all removes it. A shop's own
pause is Retailer.reading_paused; this switch leaves those untouched, so
Resume all brings back exactly the shops that were reading before.
"""

import re
import traceback
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.db.models import BooleanField, ExpressionWrapper, Max, OuterRef, Q, Subquery
from django.utils import timezone

from .insights import clock
from .models import ClaudeJudge, CrawlerSettings, ImportRun, Retailer, WorkerState

FLAG_NAME = "crawl-paused"
# "HTTP Error 429: Too Many Requests" from a shop, "eBay API 429: ..." or "Amazon API 503: ..." from a marketplace,
# and "HTTP 403" as the laptop helper's notes and the logs write it.
STATUS_RE = re.compile(r"(?:HTTP(?: Error)?|API) (\d{3})\b")


def flag_path():
    """The file an earlier version used for Pause all. Still honoured, never written."""
    return Path(settings.RIPRAPTOR_CACHE_DIR) / FLAG_NAME


_UNREAD = object()


def all_paused(state=_UNREAD):
    """True while Pause all is on. ``state`` (the WorkerState row, or None) saves a query when the caller has it."""
    if state is _UNREAD:
        state = WorkerState.current()
    return bool(state and state.paused) or flag_path().exists()


def pause_all():
    """Turn Pause all on."""
    WorkerState.objects.update_or_create(pk=1, defaults={"paused": True})


def resume_all():
    """Turn Pause all off, and remove the old switch file if one is left."""
    WorkerState.objects.update_or_create(pk=1, defaults={"paused": False})
    try:
        flag_path().unlink(missing_ok=True)
    except OSError:
        pass


# A drop day: the choices the Crawl health page offers for how often every shop is read, and for how long. Never
# under ten minutes: a shop's own rate limit and the three-times-the-read-time floor (Retailer.cadence_for) hold.
FAST_MINUTES = (10, 15, 30)
FAST_HOURS = (6, 12, 24)


def ebay_usage(state=_UNREAD, now=None):
    """What eBay last said was left of the day's allowances, for the Crawl health page: {"searches", "lookups",
    "asked", "reset"} with the words for when, or None before eBay has been asked. ``state`` as for all_paused."""
    from datetime import datetime

    if state is _UNREAD:
        state = WorkerState.current()
    usage = (state.ebay_usage if state is not None else None) or {}
    if not usage.get("asked_at"):
        return None
    now = now or timezone.now()
    try:
        asked = clock(datetime.fromisoformat(usage["asked_at"]), now)
    except ValueError:
        asked = ""
    reset = ""
    try:
        reset = clock(datetime.fromisoformat(usage["reset"].replace("Z", "+00:00")), now) if usage.get("reset") else ""
    except ValueError:
        reset = ""
    return {"searches": usage.get("searches"), "lookups": usage.get("lookups"), "asked": asked, "reset": reset}


def fast_read(state=_UNREAD, now=None):
    """{"minutes", "until"} while a drop day is on, else None. ``state`` as for all_paused."""
    if state is _UNREAD:
        state = WorkerState.current()
    now = now or timezone.now()
    if state is None or state.fast_until is None or state.fast_until <= now:
        return None
    return {"minutes": state.fast_minutes, "until": clock(state.fast_until, now)}


def start_fast(minutes, hours, now=None):
    """Turn a drop day on: every shop read at least every ``minutes`` for ``hours``, and every shop due now, so the
    first round starts at once. The owner, 6 Nov 2026: "during a drop day we can refresh more frequently"."""
    now = now or timezone.now()
    WorkerState.objects.update_or_create(pk=1, defaults={"fast_minutes": minutes, "fast_until": now + timedelta(hours=hours)})
    return make_all_due(now)


def stop_fast():
    """Turn the drop day off: each shop is read on its own schedule from its next read."""
    WorkerState.objects.filter(pk=1).update(fast_until=None)


# Read now puts a shop first in line: its next read is set this far back, so it is the most overdue shop and the
# reader takes it next (after eBay's hourly search). Made due "now", it went behind every shop already overdue, and
# with many waiting it could be read hours later (the owner, 24 Nov 2026: "nothing feels like it works").
READ_NOW_AHEAD = timedelta(days=1)


def delete_shop(shop, by="", reason="", note=""):
    """Delete ``shop`` as the owner asked, from the delete page (Crawl health) or from Add shops. Its prices, reads,
    clicks and sales go with it; why is kept in its history (ShopNote), every update leaves it deleted (RemovedShop),
    and its row on Add shops remembers it was added and deleted, and why (ShopToAdd.remember_removed)."""
    from django.db import transaction

    from .models import RemovedShop, ShopNote
    from .signals import clear_list_caches

    chosen = reason if reason in ShopNote.ASIDE else ""
    note = (note or "").strip()[:200]
    said = ". ".join(part for part in (ShopNote.Reason(chosen).label if chosen else "", note.rstrip(".")) if part)
    with transaction.atomic():
        ShopNote.record(shop, ShopNote.Reason.DELETED, note, by, why_deleted=chosen)
        RemovedShop.record(shop, said)
        shop.delete()
    clear_list_caches(force=True)


def asked_for(shop, now):
    """Whether the owner asked for this shop with Read now or Top of queue and it has not been read since: its next
    read stands READ_NOW_AHEAD in the past, which no schedule sets."""
    return shop.next_read_at is not None and now - shop.next_read_at >= READ_NOW_AHEAD - timedelta(hours=1)


def read_now(shop, now=None):
    """Read now: the shop first in line, its errors and wait forgotten, as the Crawl health page's button does."""
    now = now or timezone.now()
    shop.next_read_at = now - READ_NOW_AHEAD
    shop.backoff_until = None
    shop.error_streak = 0
    shop.save(update_fields=["next_read_at", "backoff_until", "error_streak"])
    # The owner's Read now ends a cooldown the shop was in after a 429 or 403 (catalogue/shop_limits.py), and its
    # robots.txt is read afresh, as the shop may just have changed it for us (catalogue/robots.py).
    from . import robots, shop_limits

    shop_limits.forget(shop)
    robots.forget(shop.source_url)


# The priority list: the shops of High reading priority. The owner, 16 Dec 2026: "Add zatu games to a priority list
# to be read hourly as they are way behind and an affiliate". A shop on it is read every PRIORITY_EVERY minutes,
# goes before every other shop when it is due (worker.line_key), has a laptop helper's read of it saved first, is never
# read as a quiet shop (Retailer.is_quiet), and shows Late on this page once it has gone longer than that unread.
PRIORITY_EVERY = 60


def on_priority(shop):
    from .models import ReadPriority

    return shop.read_priority == ReadPriority.HIGH


def set_priority(shop, on, by="", now=None):
    """Put ``shop`` on the priority list or take it off, noted in the shop's history (ShopNote). On: it is read every
    PRIORITY_EVERY minutes and is due now. A wait the shop itself asked for (a 429 or 403 cooldown) still stands:
    priority is our order, never a reason to ask a shop sooner than it said. Off: Normal priority, its own interval
    kept. Returns whether anything changed."""
    from .models import ReadPriority, ShopNote

    if on == on_priority(shop):
        if on and (shop.read_every_minutes or PRIORITY_EVERY) > PRIORITY_EVERY:
            # High priority set in Admin with a longer interval of its own: on the list it is read every hour.
            shop.read_every_minutes = PRIORITY_EVERY
            shop.save(update_fields=["read_every_minutes"])
        return False
    if on:
        shop.read_priority = ReadPriority.HIGH
        shop.read_every_minutes = min(shop.read_every_minutes or PRIORITY_EVERY, PRIORITY_EVERY)
        shop.next_read_at = now or timezone.now()
        shop.save(update_fields=["read_priority", "read_every_minutes", "next_read_at"])
    else:
        shop.read_priority = ReadPriority.NORMAL
        shop.save(update_fields=["read_priority"])
    ShopNote.record(shop, ShopNote.Reason.PRIORITY if on else ShopNote.Reason.PRIORITY_OFF, "", by)
    return True


def asked_words(shop, state=_UNREAD, now=None):
    """What to tell the owner after Read now or Top of queue on ``shop``: where it stands and what it waits for. He
    was told "first in line" and saw nothing for half an hour, every reading slot being in the middle of a long read
    (16 Dec 2026: "the read now button on crawl health does nothing")."""
    from .models import HelperRead

    now = now or timezone.now()
    if state is _UNREAD:
        state = WorkerState.current()
    if state is None or not state.alive(now):
        words = f"{shop.name} is at the top of the queue and will be read at the next hourly read: the background reader is not running."
    else:
        running = [str(job.get("label", "")) for job in (state.running or []) if isinstance(job, dict)]
        reads = [label for label in running if label.startswith(("Read ", "Save "))]
        waiting = HelperRead.objects.filter(retailer=shop, status=HelperRead.Status.WAITING).exists()
        what = "What the laptop has read of it is saved next" if waiting else "It is read next"
        if reads:
            words = (f"{shop.name} is at the top of the queue. {what}, as soon as one of the {len(reads)} "
                     f"read{'' if len(reads) == 1 else 's'} running now ends: a read in progress is never cut short.")
        else:
            words = f"{shop.name} is at the top of the queue. {what}, within a minute or two."
    if shop.reading_paused:
        words += " It is paused: tap Resume as well."
    elif all_paused(state):
        words += " Reading is paused for every shop: tap Resume all as well."
    return words


def make_all_due(now=None):
    """Read all: every shop read on a schedule and not paused is due now, its errors forgotten, as Read now does for
    one. Returns (shops made due, shops left paused)."""
    now = now or timezone.now()
    scheduled = Retailer.objects.filter(is_active=True).exclude(source_type=Retailer.Source.MANUAL)
    made_due = scheduled.filter(reading_paused=False).update(next_read_at=now, backoff_until=None, error_streak=0)
    return made_due, scheduled.filter(reading_paused=True).count()


def http_status(error):
    """The HTTP status a failed read's error names, or None. Being throttled counts as 429."""
    found = STATUS_RE.search(error or "")
    if found:
        return int(found.group(1))
    return 429 if "kept throttling us" in (error or "") else None


# Why a shop is late or not going, worked out from its state and its last error each time the page opens, so a shop
# moves between the groups by itself (the owner, 15 Dec 2026: "Can the crawler health page dynamically place shops into
# categories based on rejection error messages"). (key, the group's name, what it means and what to do about it), in
# the order the page lists them: what a shop said first, then what is ours.
SLOW_DOWN, BLOCKED, ROBOTS, SHUT, GONE, SHOP_ERROR, UNREACHABLE, TOO_LONG, OTHER, PAUSED, NEVER, IN_LINE = (
    "slow-down", "blocked", "robots", "shut", "gone", "shop-error", "unreachable", "too-long", "other", "paused", "never",
    "in-line")
CAUSES = (
    (SLOW_DOWN, "Asked us to slow down (HTTP 429)",
     "The shop, or Shopify for every shop it hosts, said we were asking too fast. It rests, then is read again: nothing "
     "to do. Many shops here at once means one computer asked too fast, most often the laptop helper."),
    (BLOCKED, "Refuses our reader (HTTP 403)",
     "The shop's website turns our reader away, usually its bot protection. Ask the shop to allow RipRaptor, or set "
     "it aside. We never get round a refusal."),
    (ROBOTS, "Its robots.txt says no",
     "The shop's robots.txt asks robots not to read its products, so we do not. It is looked at again once a day. Ask the "
     "shop for a product feed, or for its permission: write who gave it on the shop in Retailers, then tap Read now."),
    (SHUT, "Closed behind a password (HTTP 401)",
     "The shop's own website is shut behind its password page. It is looked at once a day and comes back by itself."),
    (GONE, "Address not found (HTTP 404 or 410)",
     "The address we read the shop from is no longer there. Check its source address in Retailers."),
    (SHOP_ERROR, "The shop's website is failing (HTTP 5xx)",
     "The shop's own website answered with an error. It is tried again, waiting longer each time."),
    (UNREACHABLE, "Could not be reached",
     "No answer: it timed out, cut the connection or could not be found. Tried again, waiting longer each time."),
    (TOO_LONG, "Its read ran out of time",
     "The read went past its time limit and was stopped. It is tried again; a shop that is always here is too big to "
     "read in one go."),
    (OTHER, "Another error", "Its last read failed for a reason that fits no group above: open the shop to read it."),
    (PAUSED, "Paused", "You paused it, or Pause all is on. Tap Resume."),
    (NEVER, "Never read yet", "Added but not read yet: it is at the front of the line."),
    (IN_LINE, "Waiting its turn",
     "Nothing is wrong with the shop: the reader has not got to it yet. Many shops here means the reader is behind."),
)
CAUSE_NAMES = {key: name for key, name, _what in CAUSES}
NO_ANSWER = ("timed out", "timeout", "connection", "could not be reached", "name or service", "no answer",
             "unreachable", "urlopen error", "ssl", "reset by peer", "temporary failure")


def cause_of(retailer, light, now, everything_paused=False):
    """The group (CAUSES) a late or stopped shop is filed under, or "" for a shop that is up to date, closed, set
    aside or waiting for Amazon, which have sections of their own."""
    from .worker import STUCK

    if light not in (STOPPED, LATE):
        return ""
    if everything_paused or retailer.reading_paused:
        return PAUSED
    if is_robots(retailer):
        return ROBOTS
    waiting = retailer.backoff_until is not None and retailer.backoff_until > now
    if retailer.error_streak or waiting:
        error = retailer.last_error or ""
        status = http_status(error)
        if status == 429 or (waiting and not retailer.error_streak):
            return SLOW_DOWN   # a wait with no failed read is the rest a 429 asks for (shop_limits)
        if status == 403:
            return BLOCKED
        if status == 401:
            return SHUT
        if status in (404, 410):
            return GONE
        if status is not None and status >= 500:
            return SHOP_ERROR
        if STUCK in error or "time limit" in error:
            return TOO_LONG
        if any(words in error.lower() for words in NO_ANSWER):
            return UNREACHABLE
        return OTHER
    if retailer.last_ok_at is None:
        return NEVER
    return IN_LINE


def causes(rows):
    """[(key, name, what it means, how many shops)] for the groups with a shop in them, in CAUSES' order."""
    counts = {}
    for row in rows:
        if row.get("cause"):
            counts[row["cause"]] = counts.get(row["cause"], 0) + 1
    return [(key, name, what, counts[key]) for key, name, what in CAUSES if key in counts]


def finish_read(item, run, began, seconds, since=None, now=None):
    """Record how a scheduled read of ``item`` went, on the shop's own schedule. Returns whether it worked.

    ``began`` is when the read started: a marketplace already read today hands back an older run, which
    counts as a read that worked and took no time.
    """
    now = now or timezone.now()
    # The owner may have changed the cadence while the shop was being read.
    item.refresh_from_db(fields=["read_every_minutes", "error_streak", "failing_since"])
    if run.error:
        from .importers import ROBOTS_NO, SHOP_CLOSED

        if run.error.startswith(SHOP_CLOSED):
            item.closed_for_now(now, run.error)
        elif run.error.startswith(ROBOTS_NO):
            item.robots_refused(now, run.error)
        elif Retailer.NOT_ELIGIBLE in run.error and item.source_type == Retailer.Source.AMAZON:
            item.waiting_for_access(now, run.error)
        else:
            item.read_failed(now, http_status(run.error), run.error)
        return False
    # Amazon's wait for enough sales is over (Retailer.awaiting_access): the owner is emailed. Only for a read that
    # asked Amazon just now, never for an earlier run handed back.
    opened = item.awaiting_access and run.started_at >= began
    if run.started_at < began:
        item.read_ok(now, 0, ok_at=run.finished_at, since=since)
    else:
        item.read_ok(now, seconds, since=since)
    if opened:
        from . import notify

        notify.amazon_open(now)
    return True


def crash_read(item, began, exc):
    """A read that stopped on an error nobody foresaw: close its run and count it as a failed read.

    Returns the error text, with the traceback for the log.
    """
    from .signals import clear_list_caches

    from . import runlog

    error = f"The read stopped on an unexpected error: {type(exc).__name__}: {exc}"[:300]
    logged = f"{item}: {error}\n{traceback.format_exc()}"
    now = timezone.now()
    # The run it opened would otherwise show as running until close_abandoned_runs finds it.
    open_runs = ImportRun.objects.filter(retailer=item, finished_at__isnull=True, started_at__gte=began)
    runlog.add(open_runs, f"{timezone.localtime(now):%H:%M:%S} ERROR {logged}")
    open_runs.update(finished_at=now, error=error)
    # Whatever it wrote before it stopped should show.
    clear_list_caches(force=True)
    item.refresh_from_db(fields=["read_every_minutes", "error_streak", "failing_since"])
    item.read_failed(now, None, error)
    return logged


def last_finished():
    """When the latest shop read finished, or None."""
    return ImportRun.objects.filter(note="").aggregate(t=Max("finished_at"))["t"]


def next_read_for(retailer, now, everything_paused=False):
    """When a shop's next read comes, judged as Retailer.due judges it.

    A paused shop has none. A shop waiting after errors is not read before its wait ends, whatever
    its next read says.
    """
    if everything_paused or retailer.reading_paused:
        return "paused"
    moments = [m for m in (retailer.next_read_at, retailer.backoff_until) if m is not None]
    if not moments or max(moments) <= now:
        return "due now"
    return clock(max(moments), now)


# The Crawl health page's lights (the owner, 24 Nov 2026: "all stores must update at least every hour ... visually show
# the ones that aren't going"): Up to date when the last read that worked is this recent (an hour, with room for the
# read itself and its turn), Late until LATE_FOR, and Not going after that, or when the shop is paused, failing or
# has never been read. A shop read less often than hourly (a quiet one, Retailer.is_quiet) is judged by its own
# interval: up to date until that and TURN_ROOM have passed, late until twice that.
UP_TO_DATE_FOR = timedelta(minutes=75)
LATE_FOR = timedelta(hours=3)
TURN_ROOM = UP_TO_DATE_FOR - timedelta(minutes=60)
# Amazon waiting to open its price data to the account (Retailer.awaiting_access) is none of these: it is not counted
# as behind and is never red.
# A Shopify shop whose own website is behind its password page (importers.SHOP_CLOSED, Retailer.closed_for_now) is
# grey too, under Closed: its prices are off the site and it is looked at once a day, and nothing on our side is
# wrong. The owner, 11 Dec 2026, of two such shops in red: "What's this password message"; then "Just grey them".
# A shop the owner set aside with a reason (Retailer.aside_reason, models.ShopNote) is grey too, under Set aside: it is
# paused, so it is not read, counted as behind or alerted about, and it says why and since when. The owner, 14 Dec 2026:
# "we basically click a drop down which is like temporarily closed or whatever ... So we've got a reason and a
# timestamp".
OK, LATE, STOPPED, WAITING, CLOSED, ASIDE = "ok", "late", "stopped", "waiting", "closed", "aside"
WORDS = {OK: "Up to date", LATE: "Late", STOPPED: "Not going", WAITING: "Waiting for Amazon", CLOSED: "Closed",
         ASIDE: "Set aside"}


def aside_words(retailer):
    """Why and since when a shop is set aside: "Temporarily closed since 14 Dec 2026, 21:05: back in January"."""
    from .models import ShopNote

    try:
        label = ShopNote.Reason(retailer.aside_reason).label
    except ValueError:
        label = retailer.aside_reason
    since = f" since {timezone.localtime(retailer.aside_at):%-d %b %Y, %H:%M}" if retailer.aside_at else ""
    return f"{label}{since}" + (f": {retailer.aside_note}" if retailer.aside_note else "")


def ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def is_closed(retailer):
    """Whether the shop's last read found its website behind its own password page (importers.SHOP_CLOSED). The first
    read that works clears it (Retailer.read_ok)."""
    from .importers import SHOP_CLOSED

    return (retailer.last_error or "").startswith(SHOP_CLOSED)


def is_robots(retailer):
    """Whether the shop's last read was stopped by its own robots.txt (catalogue/robots.py). The first read that works
    clears it (Retailer.read_ok)."""
    from .importers import ROBOTS_NO

    return (retailer.last_error or "").startswith(ROBOTS_NO)


def spans(target=None):
    """(up to date for, late for) with the owner's target (Crawler settings, Read every shop at least every, in
    minutes): up to date until the target and TURN_ROOM have passed, late until twice the target. Never shorter than
    UP_TO_DATE_FOR and LATE_FOR, which an hour's target gives. The owner, 15 Dec 2026: "the aim of having all shops
    read no longer than 3 hours"; until then the page called a shop late after 75 minutes whatever the aim."""
    fresh, late = UP_TO_DATE_FOR, LATE_FOR
    if target and timedelta(minutes=target) + TURN_ROOM > fresh:
        fresh = timedelta(minutes=target) + TURN_ROOM
        late = max(late, 2 * timedelta(minutes=target))
    return fresh, late


def span_words(minutes):
    """"hour", "3 hours", "90 minutes": a target in words, after "the last" or "every"."""
    minutes = int(minutes)
    if minutes % 60:
        return f"{minutes} minutes"
    return "hour" if minutes == 60 else f"{minutes // 60} hours"


def light_for(retailer, now, everything_paused, every=None, target=None):
    """(light, why) for one shop: OK, LATE or STOPPED, and the few words that say why. ``every``: the minutes it is
    read every (Retailer.shown_every), when longer than an hour. ``target``: the owner's target in minutes (spans)."""
    from django.utils.timesince import timesince

    fresh, late = spans(target)
    if every and timedelta(minutes=every) + TURN_ROOM > fresh:
        fresh = timedelta(minutes=every) + TURN_ROOM
        late = max(late, 2 * timedelta(minutes=every))

    ok_at = retailer.last_ok_at
    if retailer.reading_paused and retailer.aside_reason:
        return ASIDE, aside_words(retailer)
    if everything_paused:
        return STOPPED, "Pause all is on"
    if retailer.reading_paused:
        return STOPPED, "Paused"
    if retailer.awaiting_access:
        return WAITING, "Amazon will not share its prices with this account until it has more sales"
    if is_closed(retailer):
        return CLOSED, ("Its website is behind its own password page"
                        + (f"; last open {timezone.localtime(ok_at):%-d %b}" if ok_at else ""))
    if is_robots(retailer):
        return STOPPED, "Its robots.txt asks robots not to read it"
    resting = ""
    if retailer.backoff_until is not None and retailer.backoff_until > now:
        tries = retailer.error_streak
        if tries:
            return STOPPED, f"Failing: waiting after {tries} failed tr{'y' if tries == 1 else 'ies'}"
        # No failed read: the shop asked to be asked more slowly (shop_limits, often of the laptop helper), so nothing
        # is asked of it for a while. Its light is its last read's (the owner's log, 15 Dec 2026: 18 shops read minutes
        # before showed red "Not going, Waiting").
        resting = f", resting until {timezone.localtime(retailer.backoff_until):%H:%M} as the shop asked"
        if ok_at is None:
            return STOPPED, "Waiting" + resting
    if retailer.error_streak:
        return STOPPED, "Its last read failed"
    if ok_at is None:
        return STOPPED, "Never read"
    ago = timesince(ok_at, now, depth=1)
    quiet = ", a quiet shop" if retailer.read_quiet else ""
    if now - ok_at <= fresh:
        return OK, f"Read {ago} ago{quiet}{resting}"
    if now - ok_at <= late:
        return LATE, f"Read {ago} ago{quiet}{resting}"
    return STOPPED, f"Not read for {ago}{resting}"


def shops(now, state=_UNREAD):
    """One row per shop that is read on a schedule, for the Crawl health page, in one query.

    A shop is Reading while its latest run has not finished, then Paused, Backing off or Idle. Each has a light
    (light_for) and what it is doing now: reading, its place in line when due, or when it is next read. The shops that
    are not going come first, failing then paused, then the late ones, so a problem is at the top of a phone screen,
    not somewhere in a list of fifty.
    """
    latest_open = (
        # A pulse reads part of a shop (ImportRun.note); only whole reads say a shop is being read.
        ImportRun.objects.filter(retailer=OuterRef("pk"), note="")
        .order_by("-started_at", "-pk")
        .annotate(open=ExpressionWrapper(Q(finished_at__isnull=True), output_field=BooleanField()))
        .values("open")[:1]
    )
    latest_failed = ImportRun.objects.filter(retailer=OuterRef("pk")).exclude(error="").order_by("-started_at", "-pk")
    retailers = (
        Retailer.objects.filter(is_active=True)
        .exclude(source_type=Retailer.Source.MANUAL)
        .annotate(
            reading=Subquery(latest_open, output_field=BooleanField()),
            failed_run=Subquery(latest_failed.values("pk")[:1]),
        )
        .order_by("name")
    )
    everything_paused = all_paused(state)
    controls = CrawlerSettings.current()
    rows = []
    in_line = []
    for retailer in retailers:
        backing_off = retailer.backoff_until is not None and retailer.backoff_until > now
        if retailer.reading:
            state = "Reading"
        elif retailer.reading_paused:
            state = "Paused"
        elif backing_off:
            state = f"Backing off until {clock(retailer.backoff_until, now)}"
        else:
            state = "Idle"
        next_read = next_read_for(retailer, now, everything_paused)
        every = retailer.shown_every(controls)
        priority = on_priority(retailer)
        # A priority shop is judged against its hour, not the target every other shop has.
        target = controls.target_minutes()
        light, why = light_for(retailer, now, everything_paused, every,
                               min(target, PRIORITY_EVERY) if priority and target else target)
        row = {
            "retailer": retailer,
            "state": state,
            "priority": priority,
            "problem": backing_off and light not in (WAITING, CLOSED, ASIDE),
            "light": light, "word": WORDS[light], "why": why,
            "doing": "Reading now" if retailer.reading else "",
            "last_ok": clock(retailer.last_ok_at, now) if retailer.last_ok_at else "never",
            "next_read": next_read,
            "last_error": retailer.last_error[:160],
            "failed_run": retailer.failed_run,
            "every": every, "controls": controls,
            "cause": cause_of(retailer, light, now, everything_paused),
            "order": ({STOPPED: 0, LATE: 1, WAITING: 2, CLOSED: 3, ASIDE: 4, OK: 5}[light],
                      0 if backing_off or retailer.error_streak else 1 if retailer.reading_paused else 2,
                      retailer.name.lower()),
        }
        if not row["doing"]:
            if next_read == "due now":
                in_line.append(row)
            elif next_read != "paused":
                row["doing"] = (f"{'Asked again' if light == WAITING else 'Looked at again' if light == CLOSED else 'Next read'}"
                                f" {next_read}")
        rows.append(row)
    # Its place in line, as the reader takes them (worker.line_key): eBay's and Amazon's hourly reads, then by reading
    # priority, then the shop unread longest.
    from .worker import line_key

    in_line.sort(key=lambda row: line_key(row["retailer"], now))
    for place, row in enumerate(in_line, start=1):
        row["doing"] = f"{ordinal(place)} in line"
    for row in rows:
        row["cause_name"] = CAUSE_NAMES.get(row["cause"], "")
    rows.sort(key=lambda row: row["order"])
    return rows


def lights(rows):
    """How many shops are OK, LATE and STOPPED."""
    counts = {OK: 0, LATE: 0, STOPPED: 0, WAITING: 0, CLOSED: 0, ASIDE: 0}
    for row in rows:
        counts[row["light"]] += 1
    return counts


def verdict(rows, worker, everything_paused):
    """("ok" | "behind" | "stopped", why) for the top of the Crawl health page."""
    if everything_paused:
        return "stopped", "Pause all is on, so no shop is read. Tap Resume all to start again."
    if not worker.get("alive"):
        return "stopped", ("The background reader has stopped. The hourly schedule reads the shops until it is "
                           "back, and the server starts it again within five minutes.")
    counts = lights(rows)
    behind = counts[LATE] + counts[STOPPED]
    held = (f" New jobs have been held since {worker['held']} because the server is busy (Crawler settings), so shops "
            "wait their turn.") if worker.get("held") else ""
    # The owner's target (Crawler settings): "the last hour", "the last 3 hours".
    within = span_words(rows[0]["controls"].target_minutes() if rows else CrawlerSettings.TARGET_UNSET)
    if not behind:
        quiet = [row for row in rows if row["retailer"].read_quiet and row["light"] == OK]
        slower = max((row["every"] for row in quiet), default=0)
        if quiet and slower > (rows[0]["controls"].target_minutes() if rows else 0):
            # Retailer.is_quiet: on time, though read less often than the target.
            return "ok", (f"Every shop was read on time: the {len(quiet)} quiet one{'s' if len(quiet) != 1 else ''} "
                          f"every {slower} minutes, the rest in the last {within}." + held)
        return "ok", f"Every shop was read in the last {within}." + held
    return "behind", (f"{behind} shop{'s were' if behind != 1 else ' was'} not read in the last {within}. They are at "
                      "the top of the list below." + held)


def hours_minutes(minutes):
    """"45 min", "2 h", "2 h 15 min"."""
    minutes = max(1, int(round(minutes)))
    hours, rest = divmod(minutes, 60)
    return f"{rest} min" if not hours else f"{hours} h" if not rest else f"{hours} h {rest} min"


def round_time(rows, state=None):
    """How long one round of every shop takes at best, against the owner's target, from how long each shop's last
    read took: {"need" (minutes of reading to read every shop once, eBay and Amazon apart: they have their own lane),
    "reads" (shop reads at once now), "best" (minutes a round takes with every lane busy), "target", "over", "words"},
    or None while no shop has been timed. Website shops have two of the lanes (worker.MAX_WEBSITE_READS), so a round
    is never shorter than theirs take between them."""
    from . import worker as reader

    controls = rows[0]["controls"] if rows else CrawlerSettings.current()
    timed = [row["retailer"] for row in rows
             if row["retailer"].last_read_seconds and row["retailer"].source_type not in reader.MARKETPLACES
             and not row["retailer"].reading_paused and row["light"] != CLOSED]
    if not timed:
        return None
    need = sum(shop.last_read_seconds for shop in timed) / 60
    website = sum(shop.last_read_seconds for shop in timed if shop.source_type == Retailer.Source.WEBSITE) / 60
    jobs = max(1, min(controls.max_jobs, settings.RIPRAPTOR_WORKER_THREADS))
    used, cap = (state.memory_mb, state.memory_limit_mb) if state is not None else (None, None)
    reads = reader.reads_at_once(jobs, used, cap, controls.one_read_memory_percent)
    best = max(need / reads, website / min(reads, reader.MAX_WEBSITE_READS))
    target = controls.target_minutes()
    over = best > target
    words = (f"Reading every shop once is about {hours_minutes(need)} of reading. With {reads} shop "
             f"read{'s' if reads != 1 else ''} at once that is a round every {hours_minutes(best)} when nothing holds "
             f"the reader up. Your target is every shop within {span_words(target) if target != 60 else '1 hour'}.")
    if over:
        words += (" That is longer than the target: allow more jobs at once in Crawler settings (Use the recommended "
                  "settings), or keep the laptop helper running.")
    return {"need": need, "reads": reads, "best": best, "target": target, "over": over, "words": words}


def worker_status(state, now):
    """What the Crawl health page and the admin home page say about the background reader."""
    from .worker import MEMORY_SHARE   # here: the reader imports this module

    if state is None or state.heartbeat_at is None:
        return {"known": False, "alive": False}
    return {
        "known": True,
        "alive": state.alive(now),
        "heartbeat": clock(state.heartbeat_at, now),
        "started": clock(state.started_at, now) if state.started_at else None,
        "jobs_done": state.jobs_done,
        "last_job": state.last_job,
        "requests": state.requests_last_hour,
        "errors": state.errors_last_hour,
        "note": state.note,
        # Since when new jobs have been held for busy processors (Crawler settings), while they are.
        "held": clock(state.held_since, now) if state.held_since else None,
        "memory": state.memory_mb, "memory_limit": state.memory_limit_mb,
        # Where it restarts itself to free memory (worker.MEMORY_SHARE).
        "memory_restart": round(state.memory_limit_mb * MEMORY_SHARE) if state.memory_limit_mb else None,
    }


def processor_lines(state, controls, now):
    """The processors now, whether they hold the reader back, and what used them in the last sample, for the log. The
    owner's log of 23 Dec 2026 said a reader was behind and nothing of the processors, which he took to be why."""
    from . import server_health
    from .models import ServerSample

    cpu, read_at = server_health.live(state, now)
    held = state is not None and state.held_since is not None and state.alive(now)
    out = ["processors: " + ("could not be read" if cpu is None else
                             f"{cpu:.0f}% busy, read at {timezone.localtime(read_at):%H:%M:%S}")
           + f"; new jobs are held only at {controls.cpu_pause_percent}% or over: "
           + (f"held since {clock(state.held_since, now)}" if held else "not held now")]
    sample = ServerSample.objects.order_by("-at").first()
    if sample is not None:
        used = [f"{name} {share:.0f}%" for name, share in server_health.top_programs(sample.programs)]
        jobs = [f"{name} {share:.0f}%" for name, share in server_health.top_jobs(sample.programs)]
        out.append(f"  by program at {clock(sample.at, now)}: {', '.join(used) or 'nothing much'}"
                   + (f"; scheduled jobs: {', '.join(jobs)}" if jobs else ""))
    from .management.commands.tidy_all import last_run

    tidy = last_run()
    if tidy is not None:
        out.append(f"  hourly tidy: last run noted {str(tidy.get('at', ''))[:16].replace('T', ' ')} UTC"
                   + (f", shop reads waited {tidy['locked'] / 60:.0f} min" if tidy.get("locked") is not None else "")
                   + (f", STOPPED at its time limit in {tidy['stopped']}" if tidy.get("stopped") else ", finished"))
    from . import judge

    report = judge.duplicate_report(now)
    waits = judge.pairs_waiting_reason(ClaudeJudge.current(), now)
    out.append("  duplicates: " + "; ".join(
        f"last {words} joined {part['rules']} by the rules, {part['claude']} by Claude, {part['you']} by you, kept apart "
        f"{part['apart']}, could not tell {part['unsure']}"
        for words, part in (("hour", report["hour"]), ("24 hours", report["day"])))
        + f"; Claude cannot tell about {report['unsure']} in all" + (f". {waits}" if waits else ""))
    return out


# The Log to copy on Crawl health (the owner, 24 Nov 2026, of eBay health first: "keep the log for you"): everything
# about the reading as plain text, for the owner to paste to Claude.
LOG_PROBLEMS = 40


def log_text(now, state, rows, worker, everything_paused):
    """The Crawl health page's Log to copy: the verdict, the background reader and what it last planned, the import
    lock and who waits for it, how long each kind of shop takes to read against the time the reader has, the reads of
    the last hour, every shop worst first, and the reader's own warnings (catalogue/worklog.py). No key, token or
    address of a person is in it. Two queries."""
    from collections import defaultdict

    from django.db.models import Count, Q

    from . import worker as reader, worklog

    def at(moment):
        if moment is None:
            return "none"
        if isinstance(moment, str):
            from datetime import datetime

            try:
                moment = datetime.fromisoformat(moment)
            except ValueError:
                return moment
        minutes = int((now - moment).total_seconds() // 60)
        ago = f"{minutes} min ago" if 0 <= minutes < 120 else f"{minutes // 60} h ago" if minutes >= 0 else \
            f"in {-minutes} min" if minutes > -120 else f"in {-minutes // 60} h"
        return f"{timezone.localtime(moment):%d %b %H:%M} ({ago})"

    light, why = verdict(rows, worker, everything_paused)
    counts = lights(rows)
    out = [f"RipRaptor crawl log, {timezone.localtime(now):%a %d %b %Y %H:%M} UK time",
           f"Verdict: {light}. {why}",
           f"Shops read on a schedule: {len(rows)}; up to date {counts[OK]}, late {counts[LATE]}, "
           f"not going {counts[STOPPED]}, waiting for Amazon {counts[WAITING]}, closed {counts[CLOSED]}"]

    out += ["", "BACKGROUND READER"]
    if state is None:
        out.append("never started")
    else:
        out += [f"running: {'yes' if worker.get('alive') else 'NO'}, last sign of life {at(state.heartbeat_at)}, "
                f"started {at(state.started_at)}",
                f"pause all: {'ON' if everything_paused else 'off'}; drop day: "
                + (f"every {state.fast_minutes} min until {at(state.fast_until)}"
                   if state.fast_until and state.fast_until > now else "off"),
                f"jobs done since it started: {state.jobs_done}, last job: {state.last_job or 'none'}",
                f"requests to shops in the last hour: {state.requests_last_hour}, errors: {state.errors_last_hour}",
                f"memory: {state.memory_mb or '?'} MB of a {state.memory_limit_mb or '?'} MB limit"]
        if state.note:
            out.append(f"note: {state.note}")
    # What the reader allows now (worker.reads_at_once), not the most it ever could: "3 at once" hid that its memory had
    # held it to one shop at a time all morning (the owner's log, 15 Dec 2026).
    controls = rows[0]["controls"] if rows else CrawlerSettings.current()
    jobs = max(1, min(controls.max_jobs, settings.RIPRAPTOR_WORKER_THREADS))
    used, cap = (state.memory_mb, state.memory_limit_mb) if state is not None else (None, None)
    reads = reader.reads_at_once(jobs, used, cap, controls.one_read_memory_percent)
    held = reads == 1 and bool(used and cap and used > cap * controls.one_read_memory_percent / 100)
    out.append(f"limits: {reads} whole-shop read{'s' if reads != 1 else ''} at once now"
               + (f" (memory over the {controls.one_read_memory_percent}% in Crawler settings)" if held else "")
               + f", {reader.MAX_WEBSITE_READS} of website shops, {reader.GLOBAL_RATE[0]:g} requests a second in all")
    out += processor_lines(state, controls, now)
    plan = worklog.last_plan()
    if not plan:
        out.append("last plan: none noted")
    elif plan.get("paused"):
        out.append(f"last plan {at(plan.get('at'))}: nothing planned, Pause all is on")
    else:
        queue, lock = plan.get("queue", {}), plan.get("lock", {})
        running = ", ".join(f"{job['label']} ({job['minutes']} min)" for job in plan.get("running", [])) or "nothing"
        out += [f"last plan {at(plan.get('at'))}, {plan.get('threads')} threads",
                f"  running then: {running}",
                f"  due: {queue.get('reads', 0)} reads ({queue.get('reads_with_room', 0)} with room to start), "
                f"{queue.get('checks', 0)} shops to check, {queue.get('pulses', 0)} pulses, {queue.get('other', 0)} other",
                "  import lock: " + (f"held by the reader since {at(lock.get('held_since'))}"
                                     if lock.get("held_since") else "not held by the reader")
                + (f"; refused since {at(lock.get('refused_since'))}: {lock.get('refused')}"
                   if lock.get("refused_since") else "")]
    waiting = reader.lock_waiters()
    out.append(f"waiting for the import lock now: {', '.join(waiting) if waiting else 'nobody'}")

    out += ["", "READ TIME BY KIND OF SHOP (each shop's last read)"]
    kinds = defaultdict(list)
    for row in rows:
        kinds[row["retailer"].source_type].append(row["retailer"])
    need = website_need = 0
    # A shop read every 180 minutes needs a third of its read time an hour.
    hourly = sum(row["retailer"].last_read_seconds * 60 / row["every"] for row in rows
                 if row["retailer"].last_read_seconds and row["every"]
                 and row["retailer"].source_type != Retailer.Source.AMAZON)
    quiet = sum(1 for row in rows if row["retailer"].read_quiet)
    for kind, shops_of_kind in sorted(kinds.items()):
        timed = [shop for shop in shops_of_kind if shop.last_read_seconds is not None]
        total = sum(shop.last_read_seconds for shop in timed)
        slowest = max(timed, key=lambda shop: shop.last_read_seconds, default=None)
        out.append(f"{kind}: {len(shops_of_kind)} shops, {len(timed)} timed, {total:,} s in all"
                   + (f", slowest {slowest.name} {slowest.last_read_seconds:,} s" if slowest else ""))
        if kind not in (Retailer.Source.AMAZON,):
            need += total
            if kind == Retailer.Source.WEBSITE:
                website_need += total
    out.append(f"reading every shop once takes about {need // 60:,} minutes of reading; the reader has "
               f"{reads * 60} an hour ({website_need // 60:,} of {min(reads, reader.MAX_WEBSITE_READS) * 60} for "
               f"website shops), with at most {jobs} job{'s' if jobs != 1 else ''} at once (Crawler settings: "
               f"{controls.summary()})")
    quiet_line = (f"{quiet} quiet shop{'s are' if quiet != 1 else ' is'} read every "
                  f"{controls.quiet_read_every_minutes} minutes" if controls.quiet_read_every_minutes
                  else "no shop is read as quiet")
    out.append(f"on each shop's own timetable the shops need about {int(hourly) // 60:,} minutes of reading an hour; "
               f"{quiet_line}")
    around = round_time(rows, state)
    if around:
        out.append(around["words"])

    runs = ImportRun.objects.filter(note="", started_at__gte=now - timedelta(hours=1)).aggregate(
        started=Count("pk"), finished=Count("pk", filter=Q(finished_at__isnull=False)),
        failed=Count("pk", filter=~Q(error="")))
    out += ["", "READS IN THE LAST HOUR",
            f"started {runs['started']}, finished {runs['finished']}, failed {runs['failed']}"]

    grouped = causes(rows)
    if grouped:
        out += ["", "LATE OR NOT GOING, BY CAUSE"]
        out += [f"{name}: {count}" for _key, name, _what, count in grouped]

    out += ["", "SHOPS (worst first): name | light | kind | why | doing | last good read | took | every | errors | last error"]
    for row in rows:
        shop = row["retailer"]
        out.append(" | ".join([
            shop.name, row["word"], shop.source_type, row["why"], row["doing"] or "-",
            at(shop.last_ok_at), f"{shop.last_read_seconds} s" if shop.last_read_seconds is not None else "-",
            f"{row['every']} min{' (quiet)' if shop.read_quiet else ''}", str(shop.error_streak),
            (shop.last_error or "-")[:120],
        ]))

    kept = worklog.entries()
    problems = [lines for bad, lines in kept if bad][-LOG_PROBLEMS:]
    out += ["", f"READER LOG: WARNINGS AND ERRORS (the newest {LOG_PROBLEMS}, oldest first)"]
    out += [line for lines in problems for line in lines] or ["none kept"]
    return worklog.scrub("\n".join(out))
