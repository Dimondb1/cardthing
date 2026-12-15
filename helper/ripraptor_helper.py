"""
RipRaptor laptop helper: reads Shopify shops for RipRaptor, several shops at the same time, and sends the pages back
for RipRaptor to save (catalogue/helper.py on the server says what it is given and how each read goes).

Start it with "Start RipRaptor helper.bat" on Windows, or "python3 ripraptor_helper.py". The first time, it asks for
the helper key made in RipRaptor's Admin under Laptop helpers and keeps it on this computer only. Close the window,
or press Ctrl+C, to stop: the shops it was reading go back to the server.

Each shop is asked one page at a time, no faster than RipRaptor says (a second at least, or the shop's own wait), with
the same honest user agent RipRaptor uses, and backs off when a shop is busy. A shop that refuses (403, 429, or asks
to be left for longer than 30 seconds) is asked nothing more: RipRaptor is told and leaves it alone too. When any shop
says 429 ("too many requests") that shop is not asked again, every other shop in hand stops too, every shop waits
(the shop's own Retry-After when that is longer) and the pace is halved; it climbs back a little for each minute nobody
says it. It starts with a test: five shops, one at a time, and several at once only when none of them refused. Only
shops on the public internet are read, over https, and only the pages RipRaptor names.

Everything the window says is kept in "RipRaptor helper log.txt" beside this file too (never the key), and the window
says what it is doing at least once a minute: the shops in hand, or why RipRaptor has none for it.

One window a key. It tells RipRaptor which shops it has in hand each time it asks, so shops left by a window that was
closed go straight back, and a second window started with the same key takes over while the first is told to close.

Needs Python 3.9 or newer and nothing else.
"""

import argparse
import email.utils
import gzip
import http.client
import ipaddress
import json
import os
import random
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

VERSION = "1.6"
PROTOCOL = 1
SITE = "https://ripraptor.com"
SELF_AGENT = f"RipRaptor laptop helper/{VERSION}"
TIMEOUT = 30
RETRIES = 2
# A busy answer from a shop is asked again, after a wait. A 429 never is: the shop is asked nothing more, every other
# shop in hand stops too, and what was read is sent (Shop.fetch). Until version 1.6 a 429 was asked again up to
# RETRIES times, as the server's own reader does, and each shop in hand walked into a 429 of its own: the owner's log,
# 15 Dec 2026, shows ten shops refused inside a minute after the first.
RETRY_STATUSES = (500, 502, 503, 504)
REFUSED = (403, 429)
BACKOFF_FIRST = 2.0
BACKOFF_MOST = 60.0
INLINE_WAIT_MOST = 30.0
ERROR_BODY_BYTES = 64 * 1024
HOLD_AFTER_429 = 60.0         # every shop waits this long after any shop says 429: it is about this computer
HOLD_LONGEST = 600.0
# The pace finds its own level (Pace). Shopify counts what one internet address asks of all its shops together, and
# says 429 ("too many requests") when that is too fast, whichever shop is asked. The owner's laptop, 15 Dec 2026, at
# the four pages a second then set in Admin: some 80 shops said 429 in two hours, each on its first page. So it starts
# at START_RATE, goes up a STEP_UP for each CLEAN_FOR seconds nobody says 429, never past what RipRaptor allows, and
# on a 429 halves (never under LEAST_RATE) and holds every shop, twice as long each time in a row.
START_RATE = 1.0
LEAST_RATE = 0.25
STEP_UP = 0.25
CLEAN_FOR = 60.0
# A test before any full run: TEST_SHOPS shops are read first, one at a time, and several at once only when every one
# of them read with no refusal (Staged). A 429 at any time, in the test or after, starts the test again. The owner,
# 15 Dec 2026: "Test with 5 shops first, then full run only if clean."
TEST_SHOPS = 5
# A shop that cuts the connection off (Windows' error 10054, "connection reset") is asked once more after
# CUT_RETRY_WAIT, then left to the server: its read goes back, and the server gives it to this computer no more for six
# hours. Every other shop carries on; the pages a second set in Admin still cap the total. The owner's laptop, 14 Dec
# 2026: the same shops cut it off every time, the first two seconds after it started with one shop open, so slowing
# every shop down for them (halving the shops at once, version 1.1) only stalled it: "this is not doing anything now".
CUT_RETRY_WAIT = 15.0
# The window's lines are kept in LOG_NAME too, in the helper's own folder (beside the key when that cannot be written),
# so they can be sent when something looks wrong. Past LOG_MOST the file becomes LOG_OLDER and a new one starts. And
# the window is never silent for longer than STATUS_EVERY seconds. The owner, 15 Dec 2026, of a window that had said
# nothing since it started, because RipRaptor had no shop for it: "Does the new laptop helper not actually provide any
# logs anymore?"
LOG_NAME = "RipRaptor helper log.txt"
LOG_OLDER = "RipRaptor helper log (older).txt"
LOG_MOST = 2 * 1024 * 1024
STATUS_EVERY = 60.0
STATUS_NAMES = 6               # shops named in a status line; the rest are counted
CUT_OFF = ("10054", "forcibly closed", "connection reset", "reset by peer", "remote end closed connection")
PART_MARGIN = 1024 * 1024     # a part is sent once it comes this close to the server's limit
SHORT, EMPTY = "short", "empty"


# Small helpers ---------------------------------------------------------------------------------------------------

class Journal:
    """The window's lines, kept in a file as well (LOG_NAME in the first of ``folders`` that can be written), and when
    the window last said anything. A file that cannot be written is given up quietly: the window still says it."""

    def __init__(self, folders=(), clock=time.monotonic):
        self.lock = threading.Lock()
        self.clock = clock
        self.said_at = clock()
        self.path = None
        for folder in folders:
            path = os.path.join(folder, LOG_NAME)
            try:
                os.makedirs(folder, exist_ok=True)
                with open(path, "a", encoding="utf-8"):
                    pass
            except (OSError, ValueError):
                continue
            self.path = path
            break

    def keep(self, line):
        with self.lock:
            self.said_at = self.clock()
            if not self.path:
                return
            try:
                if os.path.getsize(self.path) > LOG_MOST:
                    os.replace(self.path, os.path.join(os.path.dirname(self.path), LOG_OLDER))
                with open(self.path, "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                self.path = None

    def quiet_for(self):
        """Seconds since the window last said anything."""
        with self.lock:
            return self.clock() - self.said_at


JOURNAL = Journal()   # main() gives it its folders; until then, and in tests, nothing is written


def say(text):
    now = datetime.now()
    print(f"{now:%H:%M:%S}  {text}", flush=True)
    JOURNAL.keep(f"{now:%Y-%m-%d %H:%M:%S}  {text}")


def status_words(shops, pace, message=""):
    """What the helper is doing, for a window that has said nothing for STATUS_EVERY seconds: the shops in hand and
    how far each has got, or what RipRaptor last said about having none."""
    if shops:
        named = ", ".join(f"{shop.job['shop']} ({shop.pages_read} page{'' if shop.pages_read == 1 else 's'})"
                          for shop in shops[:STATUS_NAMES])
        more = f" and {len(shops) - STATUS_NAMES} more" if len(shops) > STATUS_NAMES else ""
        text = (f"Still reading {len(shops)} shop{'' if len(shops) == 1 else 's'}: {named}{more}. "
                f"Pace: {pace.rate:g} page{'' if pace.rate == 1 else 's'} a second.")
    else:
        text = message or "Nothing to read right now. Asking RipRaptor again every half minute."
    held = pace.held()
    if held:
        text += f" Every shop waits another {round(held)} seconds after a shop said 429."
    return text


def retry_after_seconds(headers):
    value = ((headers or {}).get("Retry-After") or "").strip()
    if not value:
        return None
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def backoff_delay(attempt, retry_after=None):
    if retry_after is not None:
        return retry_after
    return min(BACKOFF_MOST, BACKOFF_FIRST * 2 ** attempt) * random.uniform(0.5, 1.0)


def safe_url(url):
    """The address with the characters urllib refuses percent-encoded, as RipRaptor's own reader sends it."""
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(parts.query, safe="=&%:@!$'()*+,;/?-._~")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, ""))


def public_host(host):
    """Whether every address ``host`` has is on the public internet: never this computer or the home network."""
    if not host:
        return False
    try:
        found = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        return False
    try:
        return bool(found) and all(ipaddress.ip_address(info[4][0].split("%")[0]).is_global for info in found)
    except ValueError:
        return False


def is_refusal(record):
    retry_after = record.get("retry_after")
    return record["status"] in REFUSED or (
        record["status"] >= 400 and retry_after is not None and retry_after > INLINE_WAIT_MOST)


class Answer:
    def __init__(self, status, body=b"", headers=None, error="", cut_off=False):
        self.status, self.body, self.headers, self.error = status, body, headers or {}, error
        self.cut_off = cut_off   # the other end cut the connection off


def cut_off(exc):
    """Whether a failed request was cut off by the other end, rather than not answered at all."""
    reason = getattr(exc, "reason", exc)
    if isinstance(exc, ConnectionResetError) or isinstance(reason, ConnectionResetError):
        return True
    return any(words in str(exc).lower() for words in CUT_OFF)


class SafeRedirects(urllib.request.HTTPRedirectHandler):
    """A shop may move a page to another address, but only to https on the public internet."""

    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urllib.parse.urlsplit(newurl)
        if parts.scheme != "https" or not public_host(parts.hostname or ""):
            raise urllib.error.HTTPError(newurl, code, "Moved somewhere this helper does not go", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


OPENER = urllib.request.build_opener(SafeRedirects)


def web_get(url, agent, page_bytes):
    """One request: an Answer with the status (0 when the shop could not be reached), the body and the headers."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not public_host(parts.hostname or ""):
        return Answer(0, error="not an https address on the public internet")
    request = urllib.request.Request(safe_url(url), headers={"User-Agent": agent, "Accept": "application/json"})
    try:
        with OPENER.open(request, timeout=TIMEOUT) as response:
            body = response.read(page_bytes + 1)
            if len(body) > page_bytes:
                return Answer(0, error="the page is too big")
            return Answer(response.status, body, dict(response.headers.items()))
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(ERROR_BODY_BYTES) if exc.fp is not None else b""
        except Exception:  # noqa: BLE001 - the answer's text is a help, never a reason to fail
            body = b""
        return Answer(exc.code, body, dict(exc.headers.items()) if exc.headers else {})
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
        return Answer(0, error=str(exc)[:300], cut_off=cut_off(exc))


# The pace -----------------------------------------------------------------------------------------------------

class Pace:
    """The pages a second across every shop, which finds its own level (START_RATE and the lines above it), and a hold
    on every shop after a 429. ``top`` is the most RipRaptor allows, told at each claim."""

    def __init__(self, top, clock=time.monotonic, wait=None):
        self.clock = clock
        self.wait = wait or (lambda seconds: time.sleep(seconds))
        self.lock = threading.Lock()
        self.top = max(LEAST_RATE, float(top))
        self.rate = min(START_RATE, self.top)
        self.next_at = 0.0
        self.held_until = 0.0
        self.clean_since = clock()
        self.in_a_row = 0          # 429s without CLEAN_FOR seconds between them
        self.episode = 0           # counts the 429s: a shop that started before the last one asks nothing more

    def allow(self, top):
        """RipRaptor's limit, as each claim tells it: the pace never goes past it."""
        with self.lock:
            self.top = max(LEAST_RATE, float(top or START_RATE))
            self.rate = min(self.rate, self.top)

    def turn(self):
        with self.lock:
            now = self.clock()
            if now - self.clean_since >= CLEAN_FOR and now >= self.held_until:
                # A clean minute: a little faster, and the count of 429s in a row starts again.
                self.rate = min(self.top, self.rate + STEP_UP)
                self.clean_since, self.in_a_row = now, 0
            start = max(now, self.next_at, self.held_until)
            self.next_at = start + 1.0 / self.rate
        if start > now:
            self.wait(start - now)

    def hold(self, seconds):
        """A shop said 429: half the pace, and no shop is asked anything for ``seconds``, doubled for each 429 in a
        row, HOLD_LONGEST at most. The answers already on their way when it came count as the same one. Returns the
        seconds every shop now waits, or 0 for one that counted as the same."""
        with self.lock:
            now = self.clock()
            if now < self.held_until:
                return 0
            self.in_a_row += 1
            self.episode += 1
            self.rate = max(LEAST_RATE, self.rate / 2)
            self.held_until = now + min(seconds * 2 ** (self.in_a_row - 1), HOLD_LONGEST)
            self.clean_since = self.held_until
            return self.held_until - now

    def held(self):
        """Seconds until any shop may be asked again; 0 when none is held."""
        with self.lock:
            return max(0.0, self.held_until - self.clock())


# Talking to RipRaptor --------------------------------------------------------------------------------------------

class ServerError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Server:
    def __init__(self, site, key, opener=None):
        self.site = site.rstrip("/")
        self.key = key
        self.opener = opener or urllib.request.build_opener()

    def post(self, path, body, content_type, query=""):
        url = f"{self.site}/api/helper/{path}" + (f"?{query}" if query else "")
        request = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": f"Bearer {self.key}", "Content-Type": content_type, "User-Agent": SELF_AGENT,
        })
        last = None
        for attempt in range(4):
            try:
                with self.opener.open(request, timeout=120) as response:
                    return json.loads(response.read() or b"{}")
            except urllib.error.HTTPError as exc:
                try:
                    message = json.loads(exc.read() or b"{}").get("error") or exc.reason
                except ValueError:
                    message = str(exc.reason)
                if exc.code in (502, 503, 504) and attempt < 3:
                    time.sleep(backoff_delay(attempt + 1, retry_after_seconds(exc.headers)))
                    continue
                raise ServerError(exc.code, message) from exc
            except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
                last = exc
                if attempt < 3:
                    time.sleep(backoff_delay(attempt + 1))
                    continue
        raise ServerError(0, f"RipRaptor could not be reached: {last}")

    def claim(self, want, holding=None, run=""):
        """Ask for ``want`` shops. ``holding``: the ids of the reads this window has in hand, so RipRaptor takes back
        any other it has this computer down for (a window closed with shops in hand left them, and they took its
        slots). ``run`` names this window: only the one started last reads for a key."""
        asked = {"want": want, "protocol": PROTOCOL, "version": VERSION}
        if holding is not None:
            asked["holding"] = sorted(holding)
        if run:
            asked["run"] = run
        return self.post("claim/", json.dumps(asked).encode(), "application/json")

    def plan(self, read_id, part):
        return self.post(f"{read_id}/plan/", part, "application/gzip")

    def pages(self, read_id, part, last=False, seconds=None):
        query = "last=1" + (f"&seconds={int(seconds)}" if seconds is not None else "") if last else ""
        return self.post(f"{read_id}/pages/", part, "application/gzip", query)

    def hand_back(self, read_id, note):
        return self.post(f"{read_id}/hand-back/", json.dumps({"note": note[:200]}).encode(), "application/json")


# One shop's read ----------------------------------------------------------------------------------------------

class Stopped(Exception):
    """The helper is closing: the read goes back to the server."""


class AskedToSlowDown(Exception):
    """Another shop said 429 since this read began: it is about this computer, so this shop is asked nothing more."""


class Staged:
    """The test before the full run (TEST_SHOPS): one shop at a time until ``need`` of them have read with no refusal,
    then as many at once as RipRaptor allows. A 429 starts the test again."""

    def __init__(self, need=TEST_SHOPS):
        self.need = need
        self.clean = 0

    def testing(self):
        return self.clean < self.need

    def want(self, free, in_hand):
        """How many shops to ask RipRaptor for, with ``free`` slots and ``in_hand`` shops being read."""
        if self.testing():
            return 0 if in_hand else min(1, max(free, 0))
        return max(free, 0)

    def read_clean(self, shops_at_once):
        """A shop read with no refusal. The line to say, or None once the full run is on."""
        if not self.testing():
            return None
        self.clean += 1
        if self.testing():
            return f"Test: {self.clean} of {self.need} shops read with no refusal."
        return (f"Test passed: {self.need} shops read with no refusal. Starting the full run, up to "
                f"{shops_at_once} shop{'' if shops_at_once == 1 else 's'} at once.")

    def refused(self):
        """A shop said 429. The line to say."""
        was_testing, self.clean = self.testing(), 0
        return (f"Test stopped: a shop said HTTP 429. The full run is not started. The next {self.need} shops are "
                "read one at a time again." if was_testing else
                f"Full run stopped: a shop said HTTP 429. The next {self.need} shops are read one at a time as a "
                "test before any full run.")


class Shop:
    """Reads one shop as a job from RipRaptor says, and sends its pages back."""

    def __init__(self, job, server, pace, agent, part_bytes, page_bytes, get=None, wait=None, stopping=None,
                 clock=time.monotonic):
        self.job, self.server, self.pace, self.agent = job, server, pace, agent
        self.base = job["base"]
        self.gap = max(1.0, float(job.get("gap") or 1.0))
        self.part_limit = max(64 * 1024, part_bytes - PART_MARGIN)
        self.page_bytes = page_bytes
        self.get = get or web_get
        self.stopping = stopping or threading.Event()
        self.wait = wait or (lambda seconds: self.stopping.wait(seconds))
        self.clock = clock
        self.last_start = None
        self.pages_info = {}       # url -> {"status", "count", "first", "handles"} of each listing page read
        self.handles = set()       # products seen in the listings that count (job's "seen")
        self.members, self.part_size = [], 0
        self.refused = None        # the record of the shop saying stop
        self.unreachable = ""      # why the shop could not be reached at all
        self.pages_read = 0
        self.episode = getattr(pace, "episode", 0)   # the 429s so far: one more and this read asks nothing more
        self.clean = False         # read to the end and sent, with no refusal (Staged)

    # Asking --------------------------------------------------------------------------------------------------

    def done(self):
        return self.refused is not None or bool(self.unreachable)

    def polite_turn(self):
        if self.stopping.is_set():
            raise Stopped
        if getattr(self.pace, "episode", 0) != self.episode:
            raise AskedToSlowDown
        if self.last_start is not None:
            left = self.last_start + self.gap - self.clock()
            if left > 0:
                self.wait(left)
        self.pace.turn()
        if self.stopping.is_set():
            raise Stopped
        if getattr(self.pace, "episode", 0) != self.episode:
            raise AskedToSlowDown   # a shop said 429 while this one waited its turn: it does not ask after all
        self.last_start = self.clock()

    def refusal_line(self, status, url, retry_after):
        """The code, the shop and the page of an answer that was not the page (say adds the time)."""
        parts = urllib.parse.urlsplit(url)
        page = parts.path + (f"?{parts.query}" if parts.query else "")
        wait = "" if retry_after is None else f" (Retry-After: {round(retry_after)} seconds)"
        return f"HTTP {status} from {self.job['shop']} at {page}{wait}."

    def fetch(self, url):
        """The record of one page, tried again as RipRaptor's own reader does (importers.open_with_retries)."""
        for attempt in range(RETRIES + 1):
            self.polite_turn()
            answer = self.get(url, self.agent, self.page_bytes)
            if answer.status == 200:
                return {"url": url, "status": 200, "body": answer.body.decode("utf-8", "replace")}
            if answer.status == 0:
                if answer.cut_off:
                    # This shop refused this computer: once more after a short wait, then it is the server's.
                    if attempt == 0:
                        self.wait(CUT_RETRY_WAIT)
                        continue
                    return {"url": url, "status": 0, "note": f"it cut the connection off ({answer.error})"}
                if attempt < RETRIES:
                    self.wait(backoff_delay(attempt))
                    continue
                return {"url": url, "status": 0, "note": answer.error}
            retry_after = retry_after_seconds(answer.headers)
            if answer.status == 429:
                # Never asked again, and no other shop in hand is asked anything more (polite_turn): the wait is the
                # shop's own Retry-After when it is longer than ours.
                held = self.pace.hold(max(HOLD_AFTER_429, retry_after or 0))
                self.episode = getattr(self.pace, "episode", self.episode)   # its own 429: it still sends what it read
                say(self.refusal_line(answer.status, url, retry_after)
                    + (f" Nothing is asked of any shop for {round(held)} seconds, and the pace is now "
                       f"{self.pace.rate:g} page{'' if self.pace.rate == 1 else 's'} a second." if held else ""))
            elif answer.status in REFUSED or (answer.status >= 500 and attempt >= RETRIES):
                say(self.refusal_line(answer.status, url, retry_after))
            delay = backoff_delay(attempt, retry_after)
            if answer.status in RETRY_STATUSES and attempt < RETRIES and delay <= INLINE_WAIT_MOST:
                self.wait(delay)
                continue
            record = {"url": url, "status": answer.status, "retry_after": retry_after}
            if answer.status in REFUSED:
                record["headers"] = answer.headers
                record["body"] = answer.body[:ERROR_BODY_BYTES].decode("utf-8", "replace")
            return record

    def read(self, url):
        """Read one page and keep its record, unless the read is over. The record, or None."""
        if self.done():
            return None
        record = self.fetch(url)
        if record["status"] == 0:
            self.unreachable = record.get("note") or "no answer"
            return None
        if is_refusal(record):
            self.refused = record
        self.keep(record)
        self.pages_read += 1
        return record

    def listing(self, step):
        """Read a paged listing as RipRaptor's importer does: page 1 on, ending at an empty page (EMPTY, or at a page
        that repeats the first), at a page of fewer than 250 (SHORT), or at a page that cannot be read."""
        first = None
        for number in range(1, int(step["most"]) + 1):
            url = f"{step['listing']}?limit=250&page={number}"
            info = self.pages_info.get(url)
            if info is None:
                record = self.read(url)
                if record is None:
                    return
                info = self.page_info(record, step["key"])
                self.pages_info[url] = info
            if info["status"] != 200 or info["count"] is None or not info["count"]:
                return
            if step["until"] == EMPTY:
                if number == 1:
                    first = info["first"]
                elif info["first"] == first:
                    return
            if step.get("seen"):
                self.handles.update(info["handles"])
            if step["until"] == SHORT and info["count"] < 250:
                return

    @staticmethod
    def page_info(record, key):
        info = {"status": record["status"], "count": None, "first": None, "handles": []}
        if record["status"] != 200:
            return info
        try:
            items = json.loads(record["body"]).get(key, [])
        except (ValueError, AttributeError):
            return info
        if not isinstance(items, list):
            return info
        handles = [item.get("handle") for item in items if isinstance(item, dict)]
        info.update(count=len(items), first=items[0].get("handle") if items and isinstance(items[0], dict) else None,
                    handles=[h for h in handles if isinstance(h, str)])
        return info

    def steps(self, steps):
        for step in steps:
            if self.done():
                return
            if "listing" in step:
                self.listing(step)
            else:
                self.read(step["url"])

    def extras(self, urls):
        for url in urls:
            if self.done():
                return
            handle = urllib.parse.unquote(url.rsplit("/products/", 1)[-1].removesuffix(".js"))
            if handle in self.handles:
                continue   # its listing showed it already
            self.read(url)

    # Sending -------------------------------------------------------------------------------------------------

    def keep(self, record):
        member = gzip.compress((json.dumps(record, ensure_ascii=False) + "\n").encode())
        if len(member) > self.part_limit:
            self.unreachable = "a page is too big to send"
            return
        if self.members and self.part_size + len(member) > self.part_limit and self.sending:
            self.send(last=False)
        self.members.append(member)
        self.part_size += len(member)

    sending = False   # pages go back in parts only once the plan is in

    def part(self):
        raw = b"".join(self.members) or gzip.compress(b"")
        self.members, self.part_size = [], 0
        return raw

    def send(self, last, seconds=None):
        return self.server.pages(self.job["id"], self.part(), last=last, seconds=seconds)

    # The whole read ------------------------------------------------------------------------------------------

    def run(self):
        """Read the shop and send it. Returns a line for the window."""
        began = self.clock()
        name = self.job["shop"]
        try:
            self.steps(self.job["first"])
            if self.unreachable:
                return self.give_back(f"could not reach the shop: {self.unreachable}")
            plan = self.server.plan(self.job["id"], self.part())
            self.sending = True
            if self.refused is None:
                self.steps(plan.get("listings") or [])
                self.extras(plan.get("extras") or [])
            if self.unreachable:
                return self.give_back(f"could not reach the shop: {self.unreachable}")
            self.send(last=True, seconds=self.clock() - began)
        except Stopped:
            return self.give_back("the helper was closed")
        except AskedToSlowDown:
            return self.give_back("another shop said HTTP 429, so this computer asked this one nothing more")
        except ServerError as exc:
            if exc.status in (400, 404, 409, 413):
                return f"{name}: RipRaptor did not take it ({exc})"
            return self.give_back(f"RipRaptor could not take it: {exc}")
        minutes = (self.clock() - began) / 60
        if self.refused is not None:
            return (f"{name}: the shop said stop (HTTP {self.refused['status']}), so it is left alone; "
                    f"sent the {self.pages_read} pages read")
        self.clean = True
        return f"{name}: {self.pages_read} pages read in {minutes:.1f} minutes and sent"

    def give_back(self, why):
        try:
            self.server.hand_back(self.job["id"], why)
        except ServerError:
            pass   # RipRaptor gives it back on its own after the lease
        return f"{self.job['shop']}: handed back to RipRaptor ({why})"


# Running -------------------------------------------------------------------------------------------------------

def key_file():
    folder = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(folder, "RipRaptor", "helper-key.txt")


def new_run(clock=time.time):
    """This window's name, sent with every claim: when it started, in milliseconds, and a random part. RipRaptor lets
    the window started last read for a key and tells any other to close."""
    return f"{int(clock() * 1000)}-{random.getrandbits(32):08x}"


def log_folders(key_path):
    """Where the log is kept: the helper's own folder, where the owner will look, else the key's."""
    return [os.path.dirname(os.path.abspath(__file__)), os.path.dirname(key_path)]


def load_key(path, forget=False):
    if not forget and os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            key = handle.read().strip()
        if key:
            return key
    print("Paste the helper key from RipRaptor (Admin, Laptop helpers). It starts with rrh_ and is kept on this "
          "computer only.")
    key = input("Key: ").strip()
    if not key.startswith("rrh_"):
        raise SystemExit("That is not a helper key. Make one in RipRaptor's Admin under Laptop helpers.")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(key)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return key


def main(argv=None):
    global JOURNAL
    parser = argparse.ArgumentParser(description="Read shops for RipRaptor, several at once.")
    parser.add_argument("--site", default=SITE, help="RipRaptor's address")
    parser.add_argument("--new-key", action="store_true", help="ask for the key again")
    args = parser.parse_args(argv)
    path = key_file()
    server = Server(args.site, load_key(path, forget=args.new_key))
    stopping = threading.Event()
    JOURNAL = Journal(log_folders(path))
    say(f"RipRaptor helper {VERSION} started. Close this window or press Ctrl+C to stop.")
    if JOURNAL.path:
        say(f"Everything this window says is also kept in {JOURNAL.path}")
    pace = Pace(START_RATE, wait=stopping.wait)
    run = new_run()
    lock = threading.Lock()
    executor = ThreadPoolExecutor(max_workers=20)
    state = {"shops": 1, "active": {}, "next_claim": 0.0, "message": None, "episode": 0}
    staged = Staged()
    say(f"Test first: {staged.need} shops are read one at a time. The full run starts only if none refuses.")

    def finished(read_id, future):
        with lock:
            shop = state["active"].pop(read_id, None)
            state["next_claim"] = 0.0   # a slot is free: ask for another shop now
        try:
            say(future.result())
        except Exception as exc:  # noqa: BLE001 - one shop going wrong never stops the others
            say(f"A read stopped on an error: {exc}")
        with lock:
            line = None
            if pace.episode != state["episode"]:
                # A shop said 429 since the last read ended: the test starts again, said once.
                state["episode"] = pace.episode
                line = staged.refused()
            elif shop is not None and shop.clean:
                line = staged.read_clean(state["shops"])
        if line:
            say(line)

    try:
        while True:
            now = time.monotonic()
            with lock:
                free = state["shops"] - len(state["active"])
                due = now >= state["next_claim"]
                holding = list(state["active"])
            if due:
                # Asked at least every minute even when every slot is busy: RipRaptor then knows this computer is
                # still reading, and keeps the shops it has.
                try:
                    # While every shop is held after a 429, no new shop is taken: the claim still goes, so RipRaptor
                    # keeps the shops in hand for this computer.
                    answer = server.claim(0 if pace.held() else staged.want(free, len(holding)), holding, run)
                except ServerError as exc:
                    if exc.status in (401, 409):
                        say(str(exc))
                        if exc.status == 401:
                            # A key replaced in Admin: the saved one is forgotten, so the next start asks for the new one.
                            try:
                                os.remove(path)
                            except OSError:
                                pass
                            say("That key no longer works. Start the helper again and paste the new key from Admin.")
                        break
                    say(f"{exc}; trying again in a minute")
                    with lock:
                        state["next_claim"] = now + 60
                    continue
                pace.allow(answer.get("rate") or 1)
                if answer.get("message") and answer["message"] != state["message"]:
                    say(answer["message"])
                jobs = answer.get("jobs") or []
                with lock:
                    state["shops"] = max(1, int(answer.get("shops") or 1))
                    state["message"] = answer.get("message")
                    wait = max(2, int(answer.get("wait") or 30))
                    # In the test a slot is always "free", so ask again soon only when nothing is in hand.
                    more = free - len(jobs) > 0 and not (staged.testing() and (holding or jobs))
                    state["next_claim"] = now + (min(wait, 60) if more else 60)
                for job in jobs:
                    shop = Shop(job, server, pace, answer.get("agent") or SELF_AGENT, int(answer["part_bytes"]),
                                int(answer["page_bytes"]), stopping=stopping)
                    with lock:
                        state["active"][job["id"]] = shop
                    say(f"Reading {job['shop']}")
                    future = executor.submit(shop.run)
                    future.add_done_callback(lambda done, read_id=job["id"]: finished(read_id, done))
            if JOURNAL.quiet_for() >= STATUS_EVERY:
                # Never silent for long: the shops in hand, or why RipRaptor has none for this computer.
                with lock:
                    shops, message = list(state["active"].values()), state["message"]
                say(status_words(shops, pace, message))
            time.sleep(1)
    except KeyboardInterrupt:
        say("Stopping: the shops being read go back to RipRaptor.")
    except Exception as exc:  # noqa: BLE001 - said, so it is in the log, then raised for the window to show
        say(f"The helper stopped on an error: {type(exc).__name__}: {exc}")
        raise
    finally:
        stopping.set()
        executor.shutdown(wait=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
