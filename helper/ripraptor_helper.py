"""
RipRaptor laptop helper: reads Shopify shops for RipRaptor, several shops at the same time, and sends the pages back
for RipRaptor to save (catalogue/helper.py on the server says what it is given and how each read goes).

Start it with "Start RipRaptor helper.bat" on Windows, or "python3 ripraptor_helper.py". The first time, it asks for
the helper key made in RipRaptor's Admin under Laptop helpers and keeps it on this computer only. Close the window,
or press Ctrl+C, to stop: the shops it was reading go back to the server.

Each shop is asked one page at a time, no faster than RipRaptor says (a second at least, or the shop's own wait), with
the same honest user agent RipRaptor uses, and backs off when a shop is busy. A shop that refuses (403, 429, or asks
to be left for longer than 30 seconds) is asked nothing more: RipRaptor is told and leaves it alone too. Only shops on
the public internet are read, over https, and only the pages RipRaptor names.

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

VERSION = "1.1"
PROTOCOL = 1
SITE = "https://ripraptor.com"
SELF_AGENT = f"RipRaptor laptop helper/{VERSION}"
TIMEOUT = 30
RETRIES = 2
RETRY_STATUSES = (429, 500, 502, 503, 504)
REFUSED = (403, 429)
BACKOFF_FIRST = 2.0
BACKOFF_MOST = 60.0
INLINE_WAIT_MOST = 30.0
ERROR_BODY_BYTES = 64 * 1024
HOLD_AFTER_429 = 60.0         # every shop waits this long after any shop says 429: it may be about this computer
HOLD_LONGEST = 600.0
# A connection the other end cuts off (Windows' error 10054, "connection reset") is read as "too much at once": every
# shop waits HOLD_AFTER_CUT, the shops read at once are halved (at most once a HOLD_AFTER_CUT), and one more is
# added back each RECOVER_EVERY without another. The owner's laptop, 14 Dec 2026, at 20 shops at once: about four
# reads in ten cut off.
HOLD_AFTER_CUT = 60.0
RECOVER_EVERY = 120.0
CUT_OFF = ("10054", "forcibly closed", "connection reset", "reset by peer", "remote end closed connection")
PART_MARGIN = 1024 * 1024     # a part is sent once it comes this close to the server's limit
SHORT, EMPTY = "short", "empty"


# Small helpers ---------------------------------------------------------------------------------------------------

def say(text):
    print(f"{datetime.now():%H:%M:%S}  {text}", flush=True)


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
    """The most pages a second across every shop, a hold on all of them after a 429 or a cut-off connection, and how
    many shops are read at once (fewer for a while after a cut-off)."""

    def __init__(self, rate, clock=time.monotonic, wait=None):
        self.rate = max(1, rate)
        self.clock = clock
        self.wait = wait or (lambda seconds: time.sleep(seconds))
        self.lock = threading.Lock()
        self.next_at = 0.0
        self.held_until = 0.0
        self.wanted = 1          # Shops at once, as set in Admin
        self.limit = None        # fewer than that after a cut-off, or None
        self.changed_at = 0.0

    def cut(self):
        """A connection was cut off: every shop waits, and fewer are read at once. Returns the new number of shops at
        once when it was lowered just now, else None."""
        with self.lock:
            now = self.clock()
            self.held_until = max(self.held_until, now + HOLD_AFTER_CUT)
            if self.limit is not None and now - self.changed_at < HOLD_AFTER_CUT:
                return None   # the others cut off together count once
            self.limit = max(1, (self.limit or self.wanted) // 2)
            self.changed_at = now
            return self.limit

    def shops_now(self, wanted):
        """How many shops to read at once now: ``wanted``, or fewer after a cut-off, one more each RECOVER_EVERY."""
        with self.lock:
            self.wanted = max(1, wanted)
            if self.limit is None:
                return self.wanted
            now = self.clock()
            if now - self.changed_at >= RECOVER_EVERY:
                self.limit += 1
                self.changed_at = now
            if self.limit >= self.wanted:
                self.limit = None
                return self.wanted
            return self.limit

    def turn(self):
        with self.lock:
            now = self.clock()
            start = max(now, self.next_at, self.held_until)
            self.next_at = start + 1.0 / self.rate
        if start > now:
            self.wait(start - now)

    def hold(self, seconds):
        with self.lock:
            self.held_until = max(self.held_until, self.clock() + min(seconds, HOLD_LONGEST))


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

    def claim(self, want):
        body = json.dumps({"want": want, "protocol": PROTOCOL, "version": VERSION}).encode()
        return self.post("claim/", body, "application/json")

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

    # Asking --------------------------------------------------------------------------------------------------

    def done(self):
        return self.refused is not None or bool(self.unreachable)

    def polite_turn(self):
        if self.stopping.is_set():
            raise Stopped
        if self.last_start is not None:
            left = self.last_start + self.gap - self.clock()
            if left > 0:
                self.wait(left)
        self.pace.turn()
        if self.stopping.is_set():
            raise Stopped
        self.last_start = self.clock()

    def fetch(self, url):
        """The record of one page, tried again as RipRaptor's own reader does (importers.open_with_retries)."""
        for attempt in range(RETRIES + 1):
            self.polite_turn()
            answer = self.get(url, self.agent, self.page_bytes)
            if answer.status == 200:
                return {"url": url, "status": 200, "body": answer.body.decode("utf-8", "replace")}
            if answer.status == 0:
                if answer.cut_off:
                    lowered = self.pace.cut()
                    if lowered is not None:
                        say(f"A shop cut the connection off: every shop waits a minute, then {lowered} at once")
                if attempt < RETRIES:
                    self.wait(backoff_delay(attempt))
                    continue
                return {"url": url, "status": 0, "note": answer.error}
            retry_after = retry_after_seconds(answer.headers)
            if answer.status == 429:
                self.pace.hold(max(HOLD_AFTER_429, retry_after or 0))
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
        except ServerError as exc:
            if exc.status in (400, 404, 409, 413):
                return f"{name}: RipRaptor did not take it ({exc})"
            return self.give_back(f"RipRaptor could not take it: {exc}")
        minutes = (self.clock() - began) / 60
        if self.refused is not None:
            return (f"{name}: the shop said stop (HTTP {self.refused['status']}), so it is left alone; "
                    f"sent the {self.pages_read} pages read")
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
    parser = argparse.ArgumentParser(description="Read shops for RipRaptor, several at once.")
    parser.add_argument("--site", default=SITE, help="RipRaptor's address")
    parser.add_argument("--new-key", action="store_true", help="ask for the key again")
    args = parser.parse_args(argv)
    path = key_file()
    server = Server(args.site, load_key(path, forget=args.new_key))
    stopping = threading.Event()
    say(f"RipRaptor helper {VERSION} started. Close this window or press Ctrl+C to stop.")
    pace = Pace(1, wait=stopping.wait)
    lock = threading.Lock()
    executor = ThreadPoolExecutor(max_workers=20)
    state = {"shops": 1, "active": {}, "next_claim": 0.0, "message": None}

    def finished(read_id, future):
        with lock:
            state["active"].pop(read_id, None)
            state["next_claim"] = 0.0   # a slot is free: ask for another shop now
        try:
            say(future.result())
        except Exception as exc:  # noqa: BLE001 - one shop going wrong never stops the others
            say(f"A read stopped on an error: {exc}")

    try:
        while True:
            now = time.monotonic()
            with lock:
                free = pace.shops_now(state["shops"]) - len(state["active"])
                due = now >= state["next_claim"]
            if due:
                # Asked at least every minute even when every slot is busy: RipRaptor then knows this computer is
                # still reading, and keeps the shops it has.
                try:
                    answer = server.claim(max(free, 0))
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
                pace.rate = max(1, int(answer.get("rate") or 1))
                if answer.get("message") and answer["message"] != state["message"]:
                    say(answer["message"])
                jobs = answer.get("jobs") or []
                with lock:
                    state["shops"] = max(1, int(answer.get("shops") or 1))
                    state["message"] = answer.get("message")
                    wait = max(2, int(answer.get("wait") or 30))
                    state["next_claim"] = now + (min(wait, 60) if free - len(jobs) > 0 else 60)
                for job in jobs:
                    shop = Shop(job, server, pace, answer.get("agent") or SELF_AGENT, int(answer["part_bytes"]),
                                int(answer["page_bytes"]), stopping=stopping)
                    with lock:
                        state["active"][job["id"]] = shop
                    say(f"Reading {job['shop']}")
                    future = executor.submit(shop.run)
                    future.add_done_callback(lambda done, read_id=job["id"]: finished(read_id, done))
            time.sleep(1)
    except KeyboardInterrupt:
        say("Stopping: the shops being read go back to RipRaptor.")
    finally:
        stopping.set()
        executor.shutdown(wait=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
