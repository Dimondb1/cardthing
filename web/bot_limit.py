"""
How much of the server the bots may take. The owner, 7 Dec 2026, with Server health showing Google reading product
pages at 73 a minute (its daily average was 11) and the processors at 86%: "Can we not allocate a maximum amount of
resource for crawlers etc. Google is important as we need our new urls to be read but we can't break the server".

A request whose User-Agent names a bot (catalogue.response_times.caller_of: anything but a browser's name) is held to
two rules, set in Crawler settings (catalogue.CrawlerSettings, "Bots on the website"):

- Its share. Search engines (SEARCH_ENGINES) together may use at most ``bots_search_share`` per cent of the processors'
  time over the last minute; every other bot and script together, ``bots_other_share``. Measured as the processor time
  each of their requests took in the website (time.thread_time), added up in a small file in the cache folder that
  both website processes write to under a lock (spend, spent).
- The server's load. While the processors are ``bots_search_busy`` per cent busy or more over the last 30 seconds,
  search engines wait; other bots wait from ``bots_other_busy``. Each website process looks at /proc/stat at most
  every LOOK_EVERY seconds, only when a bot asks (busy).

A bot over either is answered at once, before anything is looked up, with 503 and Retry-After: the answer Google
documents for slowing its crawl. It comes back later, and a short spell of them does not take pages out of its index.
A search engine asking for a page that is kept ready is given the copy however busy the server is (kept_ready), and
one asking for an address a page has moved from is told where it went (OLD_ADDRESS).
People are never limited, and robots.txt, the sitemaps, the search engines' verification files, the IndexNow key file and the site's
files are always answered: a robots.txt that fails stops Google reading the whole site, and a key file that fails has
Bing refuse the pages sent to it.

Server health counts the answers as "Bots asked to come back later", by who asked (response_times, kind "away").

One address. A script that calls itself Chrome has no bot's name, so neither rule touches it. The owner, 13 Dec 2026,
with Server health showing "Browsers" reading 225 product pages a minute, the processors full and the reader holding
every shop read: "What is killing the processors is it bots?". So a request with a browser's name is counted against
its address (the whole of an IPv4 one, the /64 of an IPv6 one, as web/botcheck.py binds a pass), and an address that
opens more than ``pages_per_address`` pages in a minute (Crawler settings) is asked to come back like a bot, and held
for RETRY_AFTER seconds: no person reads that fast. The site's own data feeds (/api/, which every page's script
calls), the admin and the check's answer are not counted. The address is kept only as a one-way hash in the shared
cache, for two minutes. Server health counts these answers as "Addresses over the page limit" (kind "held").

The site's own checks are not bots. The owner, 8 Dec 2026, a day after the limit went on, of Search visibility in
Admin saying "18 of 93 checks failed": every one was "answers 200 (GPTBot, ClaudeBot, PerplexityBot): status 503, 30
bytes", this limit's answer given to the page's own read of the site as each crawler, and "Key file: not served by the
site" was the same answer given to its read of the key file. Nothing was wrong with a page. So a read the checks make
of this machine's own copy (response_times.OWN_CHECK) is let through and its time is nobody's share, and the page says
in its own section what the limit is telling each group of bots now, and how often each crawler was asked to come back
in the last day (state; web/visibility.py).
"""

import fcntl
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse

from catalogue import response_times
from catalogue.insights import client_ip
from catalogue.server_health import CpuMeter

SEARCH, OTHER = "search", "other"
# Search engines that send people to the site. Everything else that names itself a bot is OTHER.
SEARCH_ENGINES = {"Google", "Bing", "Yandex", "DuckDuckGo", "Apple"}
BUSY, OVER = "busy", "over"            # why a bot was asked to come back
# Always answered, whoever asks. A laptop helper's reads (web/helper_api.py) carry its key and are the reader's own work.
# The sitemaps (/sitemap.xml, /sitemap-index.xml and its parts) are files kept ready (web/sitemap_files.py), and one
# refused told Google it "could not fetch" the sitemap (Search Console, 14 Dec 2026). A page's own note that it was
# shown (/api/note/, views.note_api) does nothing for a bot, so a bot is never refused it: PageSpeed's Lighthouse, a bot
# by its name, logged the refusal as a console error (the owner's PageSpeed brief, 21 Dec 2026: Best Practices 96).
ALWAYS = ("/robots.txt", "/sitemap", "/favicon.ico", "/.well-known/", "/static/", "/media/", "/BingSiteAuth.xml",
          "/api/helper/", "/api/note/")
# Google's and Yandex's files, and the IndexNow key file (catalogue/indexnow.py key: 32 hex characters).
VERIFICATION = re.compile(r"^/(?:(?:google[0-9a-f]+|yandex_[0-9a-f]+)\.html|[0-9a-f]{32}\.txt)$")

# Where product pages were until 4 Dec 2026, /products/<product>/, and set pages before them, /sets/<set>/. Each is
# answered with where the page went (views.product_detail, old_addresses.old_set): a lookup and a redirect, no page
# built. A search engine is never asked to come back for one: Search Console's crawl report, 29 Dec 2026, listed the
# old product addresses Google asked for on 27 and 28 Dec as server errors, so it could not learn where the pages had
# moved, three weeks after the move and while the pages it knew were dropping out of its index.
OLD_ADDRESS = re.compile(r"^/(?:products|sets)/[-\w]+/$")

RETRY_AFTER = 120       # seconds, in the answer
MINUTE = 60             # the share is over this many seconds
SLOT = 5                # added up in slots of this many seconds
BUSY_WINDOW = 30        # the processors' load is averaged over this many seconds
LOOK_EVERY = 2          # and looked at no more often than this
SETTINGS_KEY = "bot-limits:v2"
SETTINGS_SECONDS = 300  # the settings are read from the database at most this often (and at once after a save)
REMEMBER = 15           # and from the cache at most this often in each process
FILE = "bot-time.json"
PAGES = "pages"         # the settings' key for the pages one address may open in a minute
PAGES_KEY = "pages-a-minute:"
HELD_KEY = "pages-held:"
# Never counted against an address: what every page's own script asks for, the admin and the check's answer.
UNCOUNTED = ("/api/", "/admin/", "/dashboard/", "/check/")

_lock = threading.Lock()
_meter = CpuMeter()
_remembered = None      # (when, limits) in this process


def group_of(agent):
    """SEARCH, OTHER, or None for a browser's name, which is never limited."""
    caller = response_times.caller_of(agent)
    if caller == response_times.BROWSER:
        return None
    return SEARCH if caller in SEARCH_ENGINES else OTHER


def always_answered(request_path):
    return request_path.startswith(ALWAYS) or bool(VERIFICATION.match(request_path))


def limits():
    """{"search": (share, busy), "other": (share, busy)} from Crawler settings, through the cache."""
    global _remembered
    now = time.monotonic()
    if _remembered is not None and now - _remembered[0] < REMEMBER:
        return _remembered[1]
    found = cache.get(SETTINGS_KEY)
    if found is None:
        from catalogue.models import CrawlerSettings

        row = CrawlerSettings.current()
        found = {SEARCH: (row.bots_search_share, row.bots_search_busy),
                 OTHER: (row.bots_other_share, row.bots_other_busy), PAGES: row.pages_per_address}
        cache.set(SETTINGS_KEY, found, SETTINGS_SECONDS)
    _remembered = (now, found)
    return found


def forget():
    """Read the settings again at the next bot (a save in Admin)."""
    global _remembered
    _remembered = None
    cache.delete(SETTINGS_KEY)


def busy():
    """How busy the processors have been over the last BUSY_WINDOW seconds, or None until this process has looked
    for long enough. A gap with no bot starts the looks again, so an old look never stands for now."""
    with _lock:
        now = _meter.clock()
        if _meter.looks and now - _meter.looks[-1][0] > BUSY_WINDOW:
            _meter.looks.clear()
        if not _meter.looks or now - _meter.looks[-1][0] >= LOOK_EVERY:
            _meter.look(BUSY_WINDOW)
        return _meter.average(BUSY_WINDOW)


def _path():
    return Path(settings.RIPRAPTOR_CACHE_DIR) / FILE


def _read():
    try:
        return json.loads(_path().read_text())
    except (OSError, ValueError):
        return {}


def spent(group, now=None):
    """Seconds of processor time ``group`` took in the website over the last minute, across its processes."""
    now = time.time() if now is None else now
    oldest = int((now - MINUTE) // SLOT)
    return sum(seconds for slot, seconds in _read().get(group, {}).items() if int(slot) > oldest)


def spend(group, seconds, now=None):
    """Add a request's processor time. Never fails a page: a count that cannot be written is skipped."""
    if seconds <= 0:
        return
    now = time.time() if now is None else now
    path = _path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path.with_name(FILE + ".lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            oldest = int((now - MINUTE) // SLOT)
            data = {name: {slot: value for slot, value in slots.items() if int(slot) > oldest}
                    for name, slots in _read().items()}
            slots = data.setdefault(group, {})
            slot = str(int(now // SLOT))
            slots[slot] = round(slots.get(slot, 0) + seconds, 4)
            fresh = path.with_name(f"{FILE}.{os.getpid()}")
            fresh.write_text(json.dumps(data))
            os.replace(fresh, path)   # read whole or not at all by the other process
    except OSError:
        pass


def allowance(share):
    """Seconds of processor time a minute that ``share`` per cent of all the processors comes to."""
    return share / 100 * MINUTE * (os.cpu_count() or 1)


def judged(group, load):
    """BUSY, OVER, or None when the bot may be answered, with the processors ``load`` per cent busy (None: not
    measured yet, which holds nobody)."""
    share, wait_at = limits()[group]
    if load is not None and load >= wait_at:
        return BUSY
    if spent(group) >= allowance(share):
        return OVER
    return None


def verdict(group):
    """BUSY, OVER, or None when the bot may be answered."""
    return judged(group, busy())


def state():
    """What the limit would tell each group this moment, and the figures it goes by, for Search visibility:
    {"on", "load" (per cent busy over BUSY_WINDOW seconds, None until this process has measured it), "window",
    "groups": [{"group", "reason" (BUSY, OVER or None), "share", "wait_at", "spent", "allowance"}]}, search engines
    first. Nothing is counted or changed."""
    on = bool(getattr(settings, "RIPRAPTOR_BOT_LIMIT", False))
    load = busy() if on else None
    groups = []
    for group in (SEARCH, OTHER):
        share, wait_at = limits()[group]
        groups.append({"group": group, "reason": judged(group, load) if on else None, "share": share,
                       "wait_at": wait_at, "spent": spent(group), "allowance": allowance(share)})
    return {"on": on, "load": load, "window": BUSY_WINDOW, "groups": groups}


def address_hash(ip):
    """A one-way name for an address, bound as a visitor check pass is (botcheck.address_key)."""
    from .botcheck import address_key   # botcheck asks this module how busy the processors are

    return hashlib.sha256(f"{settings.SECRET_KEY}|pages|{address_key(ip)}".encode()).hexdigest()[:24]


def over_pages(ip, limit, now=None):
    """Count a page for ``ip`` and say whether it is over ``limit`` pages this minute, or still held for having been.
    Best effort: two website processes counting at once may lose one."""
    name = address_hash(ip)
    if cache.get(HELD_KEY + name):
        return True
    now = time.time() if now is None else now
    counter = f"{PAGES_KEY}{name}:{int(now // MINUTE)}"
    if cache.add(counter, 1, 2 * MINUTE):
        count = 1
    else:
        try:
            count = cache.incr(counter)
        except ValueError:   # gone between the two
            cache.set(counter, 1, 2 * MINUTE)
            count = 1
    if count > limit:
        cache.set(HELD_KEY + name, 1, RETRY_AFTER)
        return True
    return False


def kept_ready(request):
    """Whether a search engine's page is kept ready (web/pagecache.py): a game's, a set's or a kind's list, the home
    page, Deals. Giving it the copy takes no work worth saving, and Search Console's live test of
    /games/pokemon/booster-boxes/ was told 5xx on 23 Dec 2026 while the processors were busy."""
    from . import pagecache   # it reads settings this module is imported before

    return pagecache.ready(request)


def come_back_later():
    response = HttpResponse("Busy. Please come back later.\n", status=503, content_type="text/plain; charset=utf-8")
    response["Retry-After"] = str(RETRY_AFTER)
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex"
    return response


class BotLimitMiddleware:
    """Right after the page timer (web.middleware.ResponseTimeMiddleware), so a bot asked to come back is counted
    and nothing else is done for it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (not getattr(settings, "RIPRAPTOR_BOT_LIMIT", False) or always_answered(request.path)
                or response_times.own_check(request)):
            return self.get_response(request)
        group = group_of(request.headers.get("User-Agent", ""))
        if group is None:
            limit = limits().get(PAGES)
            if limit and not request.path.startswith(UNCOUNTED) and over_pages(client_ip(request), limit):
                request.address_held = True
                return come_back_later()
            return self.get_response(request)
        reason = verdict(group)
        if reason is not None and not (group == SEARCH and (OLD_ADDRESS.match(request.path) or kept_ready(request))):
            request.bot_turned_away = reason
            return come_back_later()
        # This thread's own processor time: a page being built again behind a visitor (web/pagecache.py), in another
        # thread of this process, is not the bot's.
        started = time.thread_time()
        try:
            return self.get_response(request)
        finally:
            spend(group, time.thread_time() - started)
