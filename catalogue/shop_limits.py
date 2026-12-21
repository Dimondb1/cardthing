"""
How hard RipRaptor may ask each shop, beyond the reader's own buckets for each kind of shop (worker.RATES).

- **A wait between requests of the shop's own** (Retailer.request_gap_seconds), for a shop that asked for one, or the
  Crawl-delay its robots.txt asks for (catalogue/robots.py), whichever is longer (gap_for): every request to it waits
  until that long after the last one started (wrap, around the fetch a read or check uses).
- **A cooldown** starts the moment a shop's own address (or its approved feed's) throttles a request (429), refuses
  one (403), or asks to be left longer than a read waits (Retry-After over importers.INLINE_WAIT_MOST): for its Retry-After when it gave one, else
  COOLDOWN for the status, doubled for each failed read in a row before it (Retailer.error_streak), between
  COOLDOWN_LEAST and COOLDOWN_MOST. It is kept in two places. In the cache every process shares, by the shop's web
  address, so a request to that address from anywhere (a read, a stock check, a pre-order look, the delivery check,
  the stockist finder) is stopped before it is sent (importers.CoolingDown). And on each shop at that address
  (Retailer.backoff_until), so no read, check or look is planned for it until then, across restarts; a failed read
  never shortens it (Retailer.read_failed). Read now on Crawl health ends it (forget).

The owner, 14 Dec 2026: "implement retailer-specific rate limiting, exponential backoff and persistent cooldowns.
Respect Retry-After headers."
"""

import logging
import threading
import time
import urllib.parse
from datetime import datetime, timedelta

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)

COOLDOWN = {429: timedelta(minutes=30), 403: timedelta(hours=1)}
COOLDOWN_LEAST = timedelta(minutes=1)
COOLDOWN_MOST = timedelta(hours=12)
KEY = "shop-cooldown:{}"

_lock = threading.Lock()
_next = {}   # retailer id -> time.monotonic() before which its next request may not start


def host_of(url):
    """The web address a cooldown is kept under: the host, lower case, without "www."."""
    host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    return host.removeprefix("www.")


def cooling(url, now=None):
    """{"until": datetime, "status": int} while ``url``'s shop is cooling down, else None. Reads the cache only."""
    host = host_of(url)
    if not host:
        return None
    found = cache.get(KEY.format(host))
    if not found:
        return None
    until = datetime.fromisoformat(found["until"])
    if until <= (now or timezone.now()):
        return None
    return {"until": until, "status": found.get("status")}


def shops_at(host):
    """The shops read from ``host`` (their own address's, or their approved feed's), by id. One query."""
    from .models import Retailer

    rows = Retailer.objects.filter(Q(source_url__icontains=host) | Q(feed_url__icontains=host)) \
        .values_list("pk", "source_url", "feed_url")
    return [pk for pk, url, feed in rows if host in (host_of(url), host_of(feed))]


def length(status, retry_after, streak):
    """How long a cooldown lasts: the shop's Retry-After, else COOLDOWN for the status doubled for each failed read in
    a row, at most four doublings; between COOLDOWN_LEAST and COOLDOWN_MOST."""
    if retry_after is not None:
        wait = timedelta(seconds=retry_after)
    else:
        wait = COOLDOWN.get(status, COOLDOWN_LEAST) * 2 ** min(streak, 4)
    return min(max(wait, COOLDOWN_LEAST), COOLDOWN_MOST)


def start(url, status, retry_after=None, now=None):
    """Start (or lengthen) the cooldown of ``url``'s shop. Returns when it ends. Never raises."""
    from .models import Retailer

    host = host_of(url)
    if not host:
        return None
    now = now or timezone.now()
    try:
        shops = shops_at(host)
        if not shops:
            # Not a shop's own address (a picture's CDN, a release source): logged, never cooled down, so one
            # missing picture on a CDN that answers 403 for it never stops every other picture there.
            return None
        streak = max(Retailer.objects.filter(pk__in=shops).values_list("error_streak", flat=True), default=0)
        wait = length(status, retry_after, streak)
        until = now + wait
        current = cooling(url, now)
        if current is not None and current["until"] > until:
            return current["until"]
        cache.set(KEY.format(host), {"until": until.isoformat(), "status": status},
                  int(wait.total_seconds()) + 60)
        Retailer.objects.filter(pk__in=shops).filter(Q(backoff_until__isnull=True) | Q(backoff_until__lt=until)) \
            .update(backoff_until=until)
    except Exception:  # noqa: BLE001 - a cooldown not kept must never turn into a different failure
        logger.exception("Could not keep the cooldown for %s", host)
        return None
    asked = ", as its Retry-After asked" if retry_after is not None else ""
    logger.warning("%s cools down for %d minutes, until %s, after HTTP %s%s: nothing is asked of it until then",
                   host, round(wait.total_seconds() / 60), timezone.localtime(until).strftime("%H:%M"), status, asked)
    return until


def forget(retailer):
    """End the cooldown of ``retailer``'s web address (the owner's Read now)."""
    host = host_of(retailer.source_url)
    if host:
        cache.delete(KEY.format(host))


def gap_for(retailer):
    """The seconds between two requests to the shop: its own wait, or the one its robots.txt asks for when longer."""
    from . import robots

    return max(float(getattr(retailer, "request_gap_seconds", 0) or 0), robots.delay_for(retailer.source_url))


def pace(retailer, sleep=time.sleep, clock=time.monotonic):
    """Wait until the shop's own gap since its last request has passed (gap_for). Requests from threads in this
    process queue in turn."""
    if retailer.pk is None:
        return
    gap = gap_for(retailer)
    if gap <= 0:
        return
    with _lock:
        now = clock()
        begin = max(now, _next.get(retailer.pk, now))
        _next[retailer.pk] = begin + gap
    if begin > now:
        sleep(begin - now)


def wrap(retailer, base, sleep=time.sleep, clock=time.monotonic):
    """``base`` (a fetch) with the shop's own wait between requests."""
    def paced_fetch(url, *args, **kwargs):
        pace(retailer, sleep, clock)
        return base(url, *args, **kwargs)

    return paced_fetch
