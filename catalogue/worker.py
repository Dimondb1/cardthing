"""
The background reader: one long-running process (manage.py run_worker) that keeps prices fresh all day.

It reads each shop when its turn comes (Retailer.due, the same rules as the hourly cron) and, between
reads, asks shops about single listings of the products people care about (catalogue/heat.py): HOT
ones every ten minutes, WARM ones every hour. A due read always starts before any other job when there
is room for it, since one read sees every listing a shop has. eBay's hourly search and then Amazon's hourly read go
before every shop's (READ_FIRST). Every 15 minutes it also looks at each Shopify shop's
collection list for new pre-orders (importers.poll_collections), every 5 minutes it looks for other
shops selling products that one shop sells, or none (catalogue/finder.py), and every 6 hours (Scryfall
every 24) it reads each release source for announced sets and dates (catalogue/releases.py), one source
at a time. There is no job table. Every minute plan() works out
what is due from the shops and listings themselves, so a crash or a deploy loses only the jobs that
were running.

The crawler controls (CrawlerSettings, edited in Admin and read again every SETTINGS_EVERY, so a change needs no
restart). The owner, 26 Nov 2026: the server ran at about 90% while the shops were read, 38% with reading paused, and
"website responsiveness must take priority over background scraping activity":
- at most "Most jobs at once" jobs of any kind run together (1 unless changed), a command reading shops outside the
  reader counting as one (crawl_gate.reading); the limits below then share those out;
- the processors are looked at every turn (server_health.CpuMeter) and averaged over the settings' window. At the hold
  figure or over, no new job starts and nothing is planned; the jobs running finish as usual. Under the start-again
  figure, the reader plans afresh and goes on;
- at the slow-down figure or over, every request of a running job waits a little longer (Politeness.extra);
- after a job starts or ends, the next waits the settings' gap;
- shops of High reading priority are read first and Low ones last; a product of High stock check priority is checked
  as the most popular are, and one of Low only by its shops' whole reads;
- with one job at a time, reads and the short jobs (checks, pre-order looks) take turns, so neither waits for hours.

Politeness, so a small shop never notices it:
- one job at a time per shop;
- each shop has a token bucket (Shopify 1 request a second with a burst of 3, website shops one every
  2 seconds, feeds one every 10 seconds) and every request also takes a token from a bucket of 2 a
  second for the whole process;
- at most 3 whole-shop reads run at once (and never all the jobs allowed, when more than one is), and at most 2 of
  website shops, so a slot is always free for probes (until 24 Nov 2026 2 and 1, which could not read every shop each
  hour: the owner, "all stores must update at least every hour");
- Shopify product pages are read 0.5 seconds apart on top of that.

Safety:
- the process holds /tmp/ripraptor-worker.lock for its whole life, so only one runs;
- it holds /tmp/ripraptor-import.lock only while a shop read is running, so a hand-run import_prices
  or the nightly snapshot under flock waits only for the reads in flight. After 20 minutes of holding
  it without a break it starts no new reads until the lock has been let go, so a command waiting for
  it always gets a turn, but only while one is waiting: a cron line waiting in flock shows in the
  kernel's list of locks (/proc/locks), and a command that waits by asking again (data_jobs) leaves a
  note beside the lock (ripraptor-import.wanted.<name>) for as long as it waits (lock_waiters). Until
  24 Nov 2026 the reader let it go every 20 minutes whatever, and a slot stood empty until the longest
  read in flight ended;
- every job has a deadline (shop read 20 minutes, website shop 45, marketplace 60, or twice the shop's
  last healthy read when that is longer; probe 60 seconds, with each probe request cut off after 10).
  A job past it marks its shop "Stuck, restarting" and backs it off like a failed read, closes its run,
  hands the other reads in flight back to be read again at once, and ends the process with code 1;
  systemd starts a fresh one;
- a shop that answers probes with 429, or fails three in a row, backs off like a failed read, so
  neither probes nor reads ask it again until its wait is over;
- a heartbeat goes to WorkerState and to systemd's watchdog every 30 seconds. When it stops, the
  hourly cron (import_prices --if-worker-dead 30, watch_stock --if-worker-dead 30) reads the shops.

The owner is told by email (Server alerts, catalogue/server_alerts.py, run by cron every five minutes) when a
shop has failed every read for a day, doubtful prices pile up, the server stays busy or the heartbeat stops.

Everything takes an injected clock, sleep and fetch, and run_once() does one planning pass in the
calling thread, so the tests need no threads and no waiting.
"""

import contextlib
import fcntl
import logging
import os
import socket
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import OperationalError, connections
from django.db.models import Q
from django.utils import timezone

from . import (crawl, crawl_gate, finder, heat, helper, importers, mistakes, probe, releases, response_times,
               server_health, shop_limits, worklog)
from .models import CrawlerSettings, HelperRead, ImportRun, Listing, ReadPriority, Retailer, WorkerState

logger = logging.getLogger(__name__)

WORKER_LOCK = "/tmp/ripraptor-worker.lock"
IMPORT_LOCK = "/tmp/ripraptor-import.lock"

THREADS = 6
TICK_SECONDS = 5
PLAN_EVERY = timedelta(seconds=60)
BEAT_EVERY = timedelta(seconds=30)
# Heartbeats in a row the database would not take before the reader restarts itself. Until 30 Nov 2026 it kept telling
# systemd's watchdog it was well while every write failed, so it was never restarted: Crawl health showed the last
# heartbeat at 21:57 the night before, and nothing was read. Six is three minutes, as long as the watchdog waits.
BEAT_FAILURES = 6
SETTINGS_EVERY = timedelta(seconds=15)   # the crawler settings are read again this often
# A shop's or a product's priority as a weight on its jobs' place in the queue.
PRIORITY_WEIGHTS = {ReadPriority.HIGH: 2.0, ReadPriority.NORMAL: 1.0, ReadPriority.LOW: 0.5}

SHOP_READ = "shop_read"
PROBE = "probe"
PULSE = "pulse"
FINDER = "finder"
RELEASE_SCAN = "release_scan"
# The finder asks many shops, so its job is held under this key instead of a shop's.
FINDER_KEY = 0
# Release sources are not shops: one is read at a time, held under this key.
RELEASE_KEY = -1
# Reads go before every other job (plan). Among reads, and among the rest, priority is weight times minutes
# overdue, so nothing waits for ever behind something heavier.
WEIGHTS = {SHOP_READ: 500, "hot": 1000, "warm": 100, "cold": 10, PULSE: 300, FINDER: 50, RELEASE_SCAN: 20}
# A shop never read before has no next read; it counts as an hour overdue.
NEVER_READ_MINUTES = 60

MAX_READS = 4
# eBay's and Amazon's hourly reads have a lane of their own, beside the shops' (Worker.dispatch): one at a time. Each
# is calls to an API with waits between them, light on the processor, and eBay's takes half of every hour: in a
# shops' lane it left the shops two of their three (the owner's log, 15 Dec 2026: 78 shops unread for 15 to 25 hours).
MAX_MARKETPLACE_READS = 1
NEXT_SHOWN = 12   # the reads and the checks next in line the plan note keeps (note_plan)
MAX_WEBSITE_READS = 2
# Longer than any healthy job, short enough that a wedged thread cannot hide behind a green heartbeat.
# A website read fetches up to 600 pages at one every 2 seconds, 20 minutes on its own, so it gets 45.
READ_DEADLINE = timedelta(minutes=20)
WEBSITE_READ_DEADLINE = timedelta(minutes=45)
MARKETPLACE_READ_DEADLINE = timedelta(minutes=60)
# A shop whose healthy read takes longer than its limit gets twice its last read time, up to this, which
# stays under the three hours after which a run counts as abandoned.
LONGEST_READ_DEADLINE = timedelta(hours=2)
PROBE_DEADLINE = timedelta(seconds=60)
# A pulse has the same minute, and starts no new request after PULSE_BUDGET so it ends inside it; a
# collection it had no time for is read at the next pulse.
PULSE_DEADLINE = timedelta(seconds=60)
PULSE_BUDGET = timedelta(seconds=40)
# A pulse this far past due goes before a probe of the same shop instead of after it.
PULSE_LATE = timedelta(minutes=15)
# Pulses of different shops start at least this far apart.
PULSE_GAP = 0.3
# A probe job starts no new request after this, so a slow shop cannot carry it past its deadline.
PROBE_BUDGET = timedelta(seconds=20)
# A batch of the stockist finder every 5 minutes, of this many products. It starts no new search after
# FINDER_BUDGET so it ends inside its deadline.
FINDER_EVERY = timedelta(minutes=5)
FINDER_BATCH = 30
FINDER_DEADLINE = timedelta(seconds=120)
FINDER_BUDGET = timedelta(seconds=90)
# A release source read, which starts no new request after RELEASE_BUDGET so it ends inside its deadline.
RELEASE_DEADLINE = timedelta(seconds=120)
RELEASE_BUDGET = timedelta(seconds=90)
# Each probe request is given up after this, however slowly the shop sends it: the socket timeout alone
# allows each read 30 seconds, so a shop sending a byte at a time could hold a request open for ever.
PROBE_FETCH_SECONDS = 10
# Probe requests failing in a row (not counting a listing the shop no longer has) before the shop backs off.
PROBE_ERRORS_IN_A_ROW = 3
GONE = (404, 410)
PROBE_BATCH = 30
# A listing checked this recently is not probed: a shop read or a probe has just seen it.
RECENTLY_CHECKED = timedelta(minutes=8)
# The reader looks for cached page lists that are due a build (web/warming.py) at least this often, and at
# once after a forced clear or when one is missing. Looking reads every list, so not on every five-second turn.
WARM_CHECK = timedelta(seconds=30)
# The lists are built in a thread of their own (Worker.keep_pages_warm). A build takes minutes when the processors are
# busy; one still going after this long is stuck, and the reader restarts, as it does for a job past its deadline.
LIST_BUILD_LIMIT = timedelta(minutes=30)
# On the server the lists are built outside this process (Worker.lists_command): building them took the reader from 55 MB
# to 235 MB and left it about 90 MB heavier each time, so within an hour it read one shop at a time, then restarted, part
# way through whatever it was reading (the owner's log, 24 Dec 2026). Cron builds what is due every five minutes; the
# reader starts a build only for what cannot wait, at most this often for a list that is missing.
LIST_MISSING_EVERY = timedelta(minutes=2)
# Every this often the reader marks today's automated visitors and clicks (catalogue/automated.py), and forgets the
# addresses of those who have gone (catalogue/online.py); who is online is counted once every five minutes of it.
VISITS_EVERY = timedelta(minutes=1)
# How often shops pasted on the Add shops page are looked for (catalogue/shop_adding.py).
SHOPS_EVERY = timedelta(seconds=30)
IMPORT_LOCK_HOLD_LIMIT = timedelta(minutes=20)
# While a command waits for the lock, a read may still start when it should end before the reads in flight do
# (Worker.ends_before_the_rest): each read is taken to last this many times what it took last, and to end this long
# before the longest one does.
HANDOVER_ROOM = 1.5
HANDOVER_MARGIN = timedelta(seconds=30)
# A command that waits for the import lock by asking again and again (data_jobs) leaves a file named this, plus its
# own name, beside the lock while it waits; a cron line waiting in flock shows in /proc/locks instead. A note older
# than LOCK_WANTED_FOR is left from a command that has given up.
LOCK_WANTED = "ripraptor-import.wanted."
LOCK_WANTED_FOR = timedelta(minutes=35)
PROC_LOCKS = "/proc/locks"
# Memory. On 18 Nov 2026 the reader passed its memory limit (MemoryMax in ripraptor-worker.service) four times and was
# killed each time, part way through its reads; the owner, 19 Nov: "look at the memory too". Each shop read builds an
# index of every product (about 30 MB for 10,000), up to three at once in separate threads, and a threaded Python
# process keeps much of what it frees. So after jobs it hands freed memory back (at most every FREE_EVERY), and past
# MEMORY_SHARE of its limit it starts no new job, lets those running finish (for MEMORY_DRAIN at most) and ends
# itself, for systemd to start a fresh one: a clean restart between reads instead of a kill in the middle of one.
MEMORY_SHARE = 0.75
# Past the share of its limit Crawler settings give (one_read_memory_percent), one whole-shop read at a time, so two big
# reads never peak together.
MEMORY_DRAIN = timedelta(minutes=15)
# A long read is waited for past MEMORY_DRAIN, to when it should end by its last time, while memory is under this share.
# Until 24 Dec 2026 it was ended at 15 minutes, handed back and begun again: Magic Madhouse takes 44, so it never ended,
# and every other shop waited behind it.
MEMORY_PATIENT = 0.9
MEMORY_CHECK = timedelta(seconds=30)
FREE_EVERY = timedelta(seconds=60)
# Reads kept waiting for the import lock this long are said in the log (worklog, the eBay health page's Log to copy),
# then again this often. A shorter wait is the lock's ordinary turn-taking and is not worth a line.
LOCK_WAIT_SAID_AFTER = timedelta(minutes=5)
LOCK_WAIT_SAID_EVERY = timedelta(minutes=10)

# What the reader's own processor time went on (Worker.spent), by kind of work, in the order Server health lists
# them. The owner, 28 Nov 2026, of a server with a second processor: "here we are cpu sitting at 99 percent again".
# Measured then on a full-size copy, over four fifths of the reader's processor time was building page lists, which
# no page could show: the server's samples only said "the background reader".
READS, CHECKS, LISTS, PLANNING, UPKEEP = "reads", "checks", "page_lists", "planning", "upkeep"
WORK = {
    READS: "Reading shops",
    CHECKS: "Stock checks, pre-order looks and other short jobs",
    LISTS: "Building the page lists",
    PLANNING: "Planning what to read",
    UPKEEP: "Upkeep (heartbeat, samples, dashboard, visits)",
}

MARKETPLACES = (Retailer.Source.EBAY, Retailer.Source.AMAZON)
# The reads that go before every shop's when due, in this order (Worker.plan): each is short, comes once an hour and
# spends a share of a day's allowance that is lost when its hour passes.
READ_FIRST = {Retailer.Source.EBAY: 0, Retailer.Source.AMAZON: 1}
# (requests a second, burst) per shop, by how the shop is read. Marketplaces have their own allowance code.
RATES = {
    Retailer.Source.SHOPIFY: (1.0, 3),
    Retailer.Source.WEBSITE: (0.5, 1),
    Retailer.Source.FEED: (0.1, 1),
}
GLOBAL_RATE = (3.0, 3)
STUCK = "Stuck, restarting"
# The owner hears about a shop that has failed every read for this long, and about doubtful prices once
# there are more than this many: enough to act on, never a stream.


def minutes(delta):
    return delta.total_seconds() / 60


def probe_deadline():
    """When a probe request starting now must be over, on the clock importers.fetch reads."""
    return time.monotonic() + PROBE_FETCH_SECONDS


def sd_notify(message):
    """Tell systemd ``message`` (READY=1, WATCHDOG=1, STOPPING=1) when it started us. Returns whether it was sent."""
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return False
    if address.startswith("@"):
        address = "\0" + address[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.connect(address)
            sock.sendall(message.encode())
        return True
    except OSError:
        return False


class TokenBucket:
    """``rate`` tokens a second, holding at most ``burst``. Thread safe; ``clock`` returns seconds."""

    def __init__(self, rate, burst, clock):
        self.rate, self.burst, self.clock = rate, burst, clock
        self.tokens = float(burst)
        self.at = None
        self.lock = threading.Lock()

    def take(self):
        """Take a token and return 0, or return how many seconds until one is free."""
        with self.lock:
            now = self.clock()
            if self.at is not None:
                self.tokens = min(float(self.burst), self.tokens + (now - self.at) * self.rate)
            self.at = now
            if self.tokens >= 1:
                self.tokens -= 1
                return 0.0
            # At least a millisecond: a wait shorter than a clock can count (three a second leaves a token a hair short
            # of whole) would never let the clock move on, and the caller would ask again for ever.
            return max((1 - self.tokens) / self.rate, 0.001)


# When the worker last asked each shop (wall-clock seconds), in the shared cache, so the Claude judge's
# page reads (catalogue/shop_pages.py) in another process leave a shop alone while the worker asks it
# and never add to the worker's pace. Written at most once a NOTE_EVERY_SECONDS per shop.
ASKED_KEY = "worker-asked:{}"
ASKED_KEPT_SECONDS = 600
NOTE_EVERY_SECONDS = 1.0


def note_asked(retailer_id, at=None):
    """Record that the worker is asking the shop now."""
    cache.set(ASKED_KEY.format(retailer_id), time.time() if at is None else at, ASKED_KEPT_SECONDS)


def last_asked(retailer_id):
    """When the worker last asked the shop (time.time() seconds), or None when not in the last while."""
    return cache.get(ASKED_KEY.format(retailer_id))


class Politeness:
    """The buckets, and the fetch wrapper every request of the worker goes through."""

    def __init__(self, clock, sleep, extra=None):
        self.clock, self.sleep = clock, sleep
        # Seconds more each request waits now (Worker.slow_down: the processors over the crawler settings' limit).
        self.extra = extra
        self.everyone = TokenBucket(*GLOBAL_RATE, clock)
        self.shops = {}
        self.noted = {}
        self.lock = threading.Lock()
        self.requests = deque()

    def bucket_for(self, retailer):
        rate = RATES.get(retailer.source_type)
        if rate is None:
            return None
        with self.lock:
            if retailer.pk not in self.shops:
                self.shops[retailer.pk] = TokenBucket(*rate, self.clock)
            return self.shops[retailer.pk]

    def wait_turn(self, retailer):
        for bucket in (self.bucket_for(retailer), self.everyone):
            if bucket is None:
                continue
            while True:
                wait = bucket.take()
                if not wait:
                    break
                self.sleep(wait)
        extra = self.extra() if self.extra else 0
        if extra > 0:
            self.sleep(extra)
        with self.lock:
            self.requests.append(self.clock())
            now = time.monotonic()
            note = retailer.pk is not None and now - self.noted.get(retailer.pk, -NOTE_EVERY_SECONDS) >= NOTE_EVERY_SECONDS
            if note:
                self.noted[retailer.pk] = now
        if note:
            note_asked(retailer.pk)

    def wrap(self, retailer, base):
        def polite_fetch(url, *args, **kwargs):
            self.wait_turn(retailer)
            return base(url, *args, **kwargs)

        return polite_fetch

    def requests_last_hour(self):
        with self.lock:
            since = self.clock() - 3600
            while self.requests and self.requests[0] < since:
                self.requests.popleft()
            return len(self.requests)

    def requests_since(self, seconds):
        """Requests made in the last ``seconds``."""
        with self.lock:
            since = self.clock() - seconds
            return sum(1 for at in self.requests if at >= since)


def unread_minutes(shop, now):
    """Minutes since the shop's last read that worked; NEVER_READ_MINUTES for one never read."""
    return minutes(now - shop.last_ok_at) if shop.last_ok_at else NEVER_READ_MINUTES


def line_key(shop, now):
    """Where a due shop stands in line, least first: eBay's and Amazon's hourly reads (READ_FIRST), then a shop the
    owner asked for with Read now or Top of queue (crawl.read_now), then by reading priority, then one never read,
    then the shop whose last good read is oldest. A laptop helper's reads waiting to be saved stand in the same line
    (Worker.plan). The owner's own tap goes before the standing priority (16 Dec 2026: "the read now button on crawl
    health does nothing ... adds it to top of queue").

    Until 15 Dec 2026 the line went by how long a shop had been due (its next read's time). Anything that made a shop
    due afresh sent it to the back: the laptop helper handing it back, a read that failed, Read all. With more reads
    due than the reader could do, the same shops were sent back again and again and went a day unread while others
    were read every hour (the owner: "we never catch up on some of the quiet shops but keep up on the busy ones").
    How long since it was last read is the thing itself, and nothing but a read moves it."""
    return (READ_FIRST.get(shop.source_type, len(READ_FIRST)), not crawl.asked_for(shop, now), -shop.read_priority,
            shop.last_ok_at is not None, shop.last_ok_at or now, shop.name.lower())


def take_turns(helped, own):
    """The reads in the order to start them: a laptop helper's read to save, then the server's own most overdue read,
    and so on, turn about, then the rest of whichever is longer. Before, every helper read to save went first, and the
    laptop sent a steady stream of small shops, so the reader's slots were nearly always saving those while the big
    shops it cannot read waited 15 to 22 hours (the owner's log, 15 Dec 2026: "we never catch up on some of the quiet
    shops but keep up on the busy ones"). A save is short and a big read long, so over an hour the slots settle at
    about one saving and the rest reading the shops waiting longest."""
    turns = []
    for pair in zip(helped, own):
        turns.extend(pair)
    shorter = min(len(helped), len(own))
    return turns + helped[shorter:] + own[shorter:]


def reads_at_once(jobs, used, limit, percent):
    """How many whole-shop reads (a laptop helper's saves among them) may run at once: one less than ``jobs`` (a slot is
    kept for checks), at most MAX_READS, and one while ``used`` memory is over ``percent`` of ``limit`` (Crawler
    settings). The reader and the crawl log both ask this, so the log says what the reader does."""
    if limit and used and used > limit * percent / 100:
        return 1
    return max(1, min(MAX_READS, jobs - 1))


class ImportLock:
    """The import lock the cron lines take with flock, held while any shop read is running."""

    def __init__(self, path):
        self.path = path
        self.count = 0
        self.fd = None
        self.held_since = None
        self.refused = ""   # why the last acquire was refused, in words for the log; empty once one works
        self.lock = threading.Lock()

    def acquire(self, now, fits=False):
        """Take the lock (or another hold on it). False when someone else has it, when it has been held
        so long without a break that a waiting command should go first, or when its file cannot be opened
        (``refused`` says which). ``fits``: the read will have ended before the reads in flight have, so it does not
        keep the waiting command waiting any longer and may start all the same."""
        with self.lock:
            if self.count == 0:
                try:
                    fd = os.open(self.path, os.O_RDONLY | os.O_CREAT, 0o644)
                except OSError as exc:
                    # Raised from here, this stopped every job being started, checks too, with only a traceback in
                    # the server's log to say so. Reads wait; the reader's log says why.
                    self.refused = f"its file cannot be opened: {exc}"
                    return False
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    os.close(fd)
                    self.refused = "another command holds it"
                    return False
                self.fd, self.held_since = fd, now
            elif not fits and now - self.held_since >= IMPORT_LOCK_HOLD_LIMIT and self.wanted():
                self.refused = (f"this reader has held it since {timezone.localtime(self.held_since):%H:%M} and lets a "
                                f"waiting command go first ({', '.join(self.wanted())})")
                return False
            self.count += 1
            self.refused = ""
            return True

    def wanted(self):
        """Who is waiting for the lock now (lock_waiters)."""
        return lock_waiters(self.path)

    def release(self):
        with self.lock:
            self.count = max(0, self.count - 1)
            if self.count == 0 and self.fd is not None:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
                os.close(self.fd)
                self.fd, self.held_since = None, None

    @property
    def held(self):
        return self.count > 0


def lock_waiters(path=None, now=None, proc_locks=PROC_LOCKS):
    """Who is waiting for the import lock at ``path``, in words: "a command in flock" for each process the kernel
    lists as blocked on it (/proc/locks: a line with "->" naming the lock file's inode), and the name on each note a
    command leaves beside it while it asks again and again (want_lock), left out once older than LOCK_WANTED_FOR."""
    path = path or IMPORT_LOCK
    found = []
    try:
        inode = os.stat(path).st_ino
        with open(proc_locks) as table:
            for line in table:
                parts = line.split()
                # "12: -> FLOCK  ADVISORY  WRITE 4321 fd:01:262145 0 EOF": the process waits; its file is the last
                # number of the major:minor:inode field.
                if len(parts) > 6 and parts[1] == "->" and parts[2] == "FLOCK" and \
                        parts[6].rsplit(":", 1)[-1] == str(inode):
                    found.append("a command in flock")
    except (OSError, ValueError):
        pass
    folder = os.path.dirname(path) or "."
    cutoff = (now or time.time()) - LOCK_WANTED_FOR.total_seconds()
    try:
        names = sorted(name for name in os.listdir(folder) if name.startswith(LOCK_WANTED))
    except OSError:
        names = []
    for name in names:
        try:
            if os.stat(os.path.join(folder, name)).st_mtime >= cutoff:
                found.append(name[len(LOCK_WANTED):])
        except OSError:
            continue
    return found


def want_lock(name, path=None, waiting=True):
    """Leave (or, with ``waiting`` False, take away) the note that ``name`` waits for the import lock at ``path``."""
    note = os.path.join(os.path.dirname(path or IMPORT_LOCK) or ".", LOCK_WANTED + name)
    try:
        if waiting:
            with open(note, "a"):
                os.utime(note)
        else:
            os.unlink(note)
    except OSError:
        pass


def hold_worker_lock(path=None):
    """Take the lock that keeps a second worker from starting. Returns the open descriptor, or None."""
    fd = os.open(path or WORKER_LOCK, os.O_RDONLY | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


class InlineExecutor:
    """Runs each job at once in the calling thread: run_once and the tests."""

    threaded = False

    def submit(self, fn, *args):
        fn(*args)




def check_shops():
    """The Add shops checks, then the shops the Shop check page asked to be looked at for a link to their reviews
    (catalogue/shop_lookup.py), in their own thread, which closes its database connection when done."""
    from . import shop_adding, shop_lookup

    try:
        shop_adding.check_waiting()
    except Exception:  # noqa: BLE001 - the shops wait for the next turn
        logger.exception("Could not check the shops to add")
    try:
        shop_lookup.look_waiting()
    except Exception:  # noqa: BLE001 - the shops wait for the next turn
        logger.exception("Could not look at the shops to check")
    finally:
        connections.close_all()

@dataclass
class Task:
    kind: str
    retailer_id: int
    source_type: str
    priority: float
    label: str
    tier: str = ""
    listings: list = field(default_factory=list)
    last_read_seconds: int | None = None   # how long the shop's last healthy read took
    late: bool = False   # a pulse past PULSE_LATE, which goes before a probe of the same shop
    source: str = ""   # the release source a release scan reads
    rank: int = ReadPriority.NORMAL   # a read's shop's reading priority: High ones go first
    helped: int | None = None   # a read a laptop helper did (HelperRead id): the reader only saves its pages
    line: tuple = ()   # a read's place in line, least first (line_key)


@dataclass
class Job:
    task: Task
    started: datetime
    deadline: datetime
    read_began: datetime | None = None   # the database clock when a shop read opened its run

    @property
    def runs_from(self):
        """Runs this job opened started at or after this."""
        return self.read_began or self.started


# A start this long after the last heartbeat follows an outage, which Crawl health then says. A restart of the
# reader's own (a stuck read, memory) is back within seconds and keeps the note that says why.
DOWN_NOTE = timedelta(minutes=10)
# New jobs are never held on a reading older than this: when the processors cannot be read, the reader reads shops.
CPU_OLD = timedelta(minutes=2)


def down_for(delta):
    """How long, to the minute: "45 minutes", "13 hours 50 minutes", "2 days 3 hours"."""
    total = max(1, int(delta.total_seconds() // 60))
    days, hours, mins = total // 1440, (total % 1440) // 60, total % 60
    parts = [(days, "day"), (hours, "hour")] if days else [(hours, "hour"), (mins, "minute")]
    return " ".join(f"{number} {unit}{'' if number == 1 else 's'}" for number, unit in parts if number)


def deadline_for(task):
    if task.kind == PROBE:
        return PROBE_DEADLINE
    if task.kind == FINDER:
        return FINDER_DEADLINE
    if task.kind == RELEASE_SCAN:
        return RELEASE_DEADLINE
    if task.kind == PULSE:
        return PULSE_DEADLINE
    if task.source_type in MARKETPLACES:
        limit = MARKETPLACE_READ_DEADLINE
    elif task.source_type == Retailer.Source.WEBSITE:
        limit = WEBSITE_READ_DEADLINE
    else:
        limit = READ_DEADLINE
    # Longer than any healthy read: a big shop whose reads take 15 minutes is not killed at 20.
    usual = timedelta(seconds=2 * (task.last_read_seconds or 0))
    return max(limit, min(usual, LONGEST_READ_DEADLINE))


def memory_used(statm="/proc/self/statm"):
    """This process's resident memory in bytes, or None where the system does not say (anything but Linux)."""
    try:
        with open(statm) as handle:
            return int(handle.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return None


def memory_limit(cgroup="/proc/self/cgroup", root="/sys/fs/cgroup"):
    """The memory limit systemd holds this process to (the service's MemoryMax, cgroup v2), in bytes, or None
    without one."""
    try:
        with open(cgroup) as handle:
            path = next(line.split("::", 1)[1].strip() for line in handle if line.startswith("0::"))
        with open(os.path.join(root, path.lstrip("/"), "memory.max")) as handle:
            value = handle.read().strip()
    except (OSError, StopIteration, IndexError):
        return None
    return int(value) if value.isdigit() else None


_LIBC = []


def free_memory():
    """Hand back the memory finished jobs let go of: Python's reference cycles collected, then the free space in
    every thread's heap returned to the system (glibc's malloc_trim). Without glibc it only collects."""
    import ctypes
    import gc

    gc.collect()
    if not _LIBC:
        try:
            _LIBC.append(ctypes.CDLL("libc.so.6").malloc_trim)
        except (OSError, AttributeError):
            _LIBC.append(None)
    if _LIBC[0] is not None:
        _LIBC[0](0)


def megabytes(size):
    return round(size / 1048576) if size else None


class Worker:
    def __init__(self, clock=None, fetch=None, sleep=None, threads=THREADS, executor=None, import_lock=None,
                 page_pause=None, release_fetch=None, warm=False, memory=None, limit=None,
                 free=None, exit=None, sampler=None, meter=None, lists_command=None):
        self.clock = clock or timezone.now
        self.sleep = sleep or time.sleep
        self.fetch = fetch
        self.release_fetch = release_fetch
        self.threads = max(1, threads)
        self.executor = executor
        self.page_pause = importers.PAGE_PAUSE if page_pause is None else page_pause
        self.politeness = Politeness(lambda: self.clock().timestamp(), self.sleep, extra=self.slow_down)
        self.import_lock = ImportLock(import_lock or IMPORT_LOCK)
        self.lock = threading.Lock()
        self.running = {}   # retailer id -> Job
        self.queue = []     # tasks planned and not yet started
        self.errors = deque()
        self.probe_failed = {}  # listing id -> when a probe of it last failed
        self.probe_errors = {}  # retailer id -> probe requests failed in a row, across jobs
        self.jobs_done = 0
        self.last_job = ""
        self.last_pulse = None  # clock seconds when the last pulse began
        self.last_finder = None  # when the last finder batch began
        self.last_plan = None
        self.last_beat = None
        self.beat_failures = 0   # heartbeats in a row the database would not take (beat)
        self.lock_refused_since = None   # when reads began waiting for the import lock, when one was last refused,
        self.lock_refused_last = None    # and when the log last said so
        self.lock_refused_said = None
        # Whether this reader keeps the cached page lists built (run_worker turns it on), and when it last
        # built them all.
        self.warm = warm
        self.last_dashboard = None
        self.last_visits = None
        self.last_shops = None
        self.shop_thread = None
        self.last_warm = None
        self.warm_forced = None
        # The page lists are built in a thread of their own while the reader runs for good (run_forever turns
        # ``lists_aside`` on), so the main loop goes on starting jobs meanwhile; run_once and the tests build them in
        # the calling thread. The thread building them now, and when it began.
        self.lists_aside = False
        self.list_thread = None
        self.list_started = None
        # The command that builds the lists in a process of its own (run_worker), and that process while it runs.
        self.lists_command = lists_command
        self.list_process = None
        # Memory (MEMORY_SHARE): what this process uses and is held to (run_worker passes memory_limit(); without
        # one it never restarts for memory), how it hands memory back and ends itself.
        self.memory = memory or memory_used
        self.limit = limit or None
        self.free = free or free_memory
        self.exit = exit or os._exit
        self.memory_now = None
        self.last_memory = None
        self.last_free = None
        self.freed_after = 0       # jobs done at the last hand back
        self.draining_since = None  # when it stopped starting jobs to restart
        # Server health (catalogue/server_health.py): a sample of the processors, memory and disk a minute, kept for
        # the Admin page. run_worker passes a Sampler.
        self.sampler = sampler
        self.last_sample = None
        self.last_prune = None
        # The crawler controls (CrawlerSettings, read again every SETTINGS_EVERY): the processors looked at every turn
        # by ``meter`` (run_worker passes a server_health.CpuMeter; without one they are never measured, so nothing is
        # held or slowed), their average over the settings' window, since when new jobs are held, whether running jobs
        # are slowed, and when the last job started, for the gap between jobs (too_soon).
        self.meter = meter
        self.cpu_read_at = None   # when the processors were last read (watch_processors)
        self.controls = None
        self.controls_at = None
        self.cpu = None
        self.held_since = None
        self.slowed = False
        self.last_start = None
        self.last_kind = ""
        self.noted_jobs = None   # the jobs note_jobs last wrote, so it writes only a change
        # Seconds of this process's own processor time by kind of work (WORK) since the last sample took them.
        self.work = dict.fromkeys(WORK, 0.0)

    # What the processor time went on ----------------------------------------------------------

    @contextlib.contextmanager
    def spent(self, kind):
        """Count the calling thread's processor time inside the block under ``kind`` (WORK). The time a thread
        waits (for a shop to answer, for its turn) is not processor time and is not counted."""
        started = time.thread_time()
        try:
            yield
        finally:
            used = time.thread_time() - started
            with self.lock:
                self.work[kind] = self.work.get(kind, 0.0) + used

    def take_work(self):
        """{kind: seconds of processor time} since the last take, the kinds that used none left out; then start
        counting afresh."""
        with self.lock:
            taken, self.work = self.work, dict.fromkeys(WORK, 0.0)
        return {kind: round(seconds, 2) for kind, seconds in taken.items() if seconds >= 0.005}

    # Planning ---------------------------------------------------------------------------------

    def settings_now(self, now=None):
        """The crawler settings, read again from the database every SETTINGS_EVERY. A change is logged. A database
        that cannot be read keeps the settings read last (the defaults before any)."""
        now = now or self.clock()
        if self.controls is not None and self.controls_at is not None and timedelta(0) <= now - self.controls_at < SETTINGS_EVERY:
            return self.controls
        try:
            fresh = CrawlerSettings.current()
        except Exception:  # noqa: BLE001 - the settings read last still hold
            logger.exception("Could not read the crawler settings")
            fresh = self.controls or CrawlerSettings()
        if self.controls is not None and fresh.summary() != self.controls.summary():
            logger.info("Crawler settings changed: %s", fresh.summary())
        self.controls, self.controls_at = fresh, now
        return fresh

    def job_limit(self):
        """The most jobs running at once: the settings' figure, never more than the reader's threads."""
        return max(1, min(self.settings_now().max_jobs, self.threads))

    def max_reads(self):
        return reads_at_once(self.job_limit(), self.memory_now, self.limit,
                             self.settings_now().one_read_memory_percent)

    def slow_down(self):
        """Seconds more each request waits now: the settings' slow-down while the processors are over its figure."""
        return self.controls.slow_seconds if self.slowed and self.controls is not None else 0

    def plan(self, now):
        """Every job due now: the due reads, then the rest highest priority first. A shop whose read has room
        to start is neither probed nor pulsed. Reads nothing from any shop."""
        if crawl.all_paused():
            worklog.note_plan({"at": now.isoformat(), "paused": True})
            return []
        if self.held_since is not None:
            worklog.note_plan({"at": now.isoformat(), "held": True, "cpu": self.cpu})
            return []
        with self.lock:
            busy = {pk: job.task for pk, job in self.running.items()}
            running = [(job.task, job.started) for job in self.running.values()]
        reads_free = self.max_reads() - sum(1 for t in busy.values() if t.kind == SHOP_READ
                                            and t.source_type not in MARKETPLACES)
        market_free = MAX_MARKETPLACE_READS - sum(1 for t in busy.values() if t.kind == SHOP_READ
                                                  and t.source_type in MARKETPLACES)
        website_free = MAX_WEBSITE_READS - sum(
            1 for t in busy.values() if t.kind == SHOP_READ and t.source_type == Retailer.Source.WEBSITE
        )
        # A laptop helper's reads whose pages are all in (catalogue/helper.py) are saved before any read starts: the
        # pages are read already, and they only get older. Each counts as a read, so the limits above hold.
        helper.expire(now)
        helped = []
        for read in helper.waiting():
            if read.retailer_id in busy or any(t.retailer_id == read.retailer_id for t in helped):
                continue
            helped.append(Task(SHOP_READ, read.retailer_id, read.retailer.source_type, WEIGHTS[SHOP_READ],
                               f"Save {read.retailer.name} (read by {read.helper.name})"[:120],
                               last_read_seconds=read.retailer.last_read_seconds, rank=read.retailer.read_priority,
                               helped=read.pk, line=line_key(read.retailer, now)))
        reads = []
        for shop in Retailer.due(now):
            if shop.pk in busy or any(t.retailer_id == shop.pk for t in helped):
                continue
            reads.append(Task(SHOP_READ, shop.pk, shop.source_type, WEIGHTS[SHOP_READ] * max(1.0, unread_minutes(shop, now)),
                              f"Read {shop.name}"[:120], last_read_seconds=shop.last_read_seconds,
                              rank=shop.read_priority, line=line_key(shop, now)))
        # eBay's hourly search goes first: one read of a few minutes an hour, and with eBay refusing its item lookup,
        # the only way an eBay price is kept fresh. Behind shops long overdue it waited about four hours at a time (the
        # owner's eBay log, 23 Nov 2026: 1,663 of 2,076 eBay items in stock older than a day). Amazon's hourly read
        # goes next, for the same reason: a couple of minutes that spend an hour's share of its day's calls, about 80
        # products looked up, and an hour it is not read is a share never spent. Behind the shops it was read every
        # seven hours or so (the owner, 28 Nov 2026, the day Amazon opened to us: "Why does amazon only show 18
        # products?"). Then the shops of High reading priority, then Normal, then Low (Crawler settings), the one
        # unread longest first in each (line_key).
        reads.sort(key=lambda t: t.line)
        # The laptop's reads are saved in the same order: the owner's Read now, then a priority shop, then the shop
        # unread longest. Until 16 Dec 2026 they were saved in the order they came in, and one not saved within
        # helper.WAITING_LONGEST is thrown away: with more waiting than could be saved, which shop lost its read was
        # chance, and the same shops lost it again and again (the owner's page: a dozen shops 11 to 13 hours unread
        # while others were saved twice, "Why isn't doing these instead of one's that have already been done").
        helped.sort(key=lambda t: t.line)
        reads = take_turns(helped, reads)
        # The reads there is room for now.
        chosen = []
        for task in reads:
            if task.source_type in MARKETPLACES:
                if market_free > 0:
                    market_free -= 1
                    chosen.append(task)
                continue
            if reads_free <= 0:
                continue
            if task.source_type == Retailer.Source.WEBSITE:
                if website_free <= 0:
                    continue
                website_free -= 1
            reads_free -= 1
            chosen.append(task)
        # A shop being read, or about to be, is neither probed nor pulsed: the read sees every listing. Not eBay about
        # to be read: its read is the daily search, handed back the rest of the day, and never sees every listing, and
        # its checks have their own allowance. A read of it that could not start (another command holding the import
        # lock) kept every eBay check waiting with it, so no eBay price counted (the owner, 16 Nov 2026: "something
        # is wrong"). While eBay is being read its checks wait, as any shop's do: one job per shop.
        skip = set(busy) | {t.retailer_id for t in chosen if t.source_type != Retailer.Source.EBAY}
        # One job per shop. A shop with listings to check this minute is pulsed at the next plan, unless its
        # pulse is late (PULSE_LATE): then the pulse goes first and the probe waits a minute, so a shop with
        # so many listings due that it has a probe every minute is still looked at for pre-orders.
        pulses = self.plan_pulses(now, skip)
        late = [t for t in pulses if t.late]
        probes = self.plan_probes(now, skip | {t.retailer_id for t in late})
        probed = {t.retailer_id for t in probes}
        pulses = late + [t for t in pulses if not t.late and t.retailer_id not in probed]
        extra = self.plan_finder(now, busy) + self.plan_releases(now, busy)
        # Every due read goes before every other job. One read sees all of a shop's listings, where a probe
        # sees one a request, and probes of listings an hour or more old outweigh any read by priority, so
        # reads queued among them waited for hours. The reads with no room yet are queued too: dispatch keeps
        # to the read limits and fills a slot at the next turn after a read ends, not at the next plan.
        self.note_plan(now, running, reads, chosen, probes, pulses, extra)
        return reads + sorted(probes + pulses + extra, key=lambda t: -t.priority)

    def note_plan(self, now, running, reads, chosen, probes, pulses, extra):
        """What was planned just now, for the eBay health page's Log to copy (worklog.note_plan): the jobs running,
        the queue, what eBay is due and whether the import lock is free. The reader's own view, which no page can
        work out from the database."""
        market = Retailer.Source.EBAY
        ebay_running = next((task for task, _started in running if task.source_type == market), None)
        ebay_read = next((task for task in reads if task.source_type == market), None)
        with self.lock:
            waiting = len(self.probe_failed)
        worklog.note_plan({
            "at": now.isoformat(),
            "threads": self.threads,
            "running": [{"label": task.label, "minutes": int(minutes(now - started))} for task, started in running],
            "queue": {"reads": len(reads), "reads_with_room": len(chosen), "checks": len(probes), "pulses": len(pulses),
                      "other": len(extra)},
            # The front of the queue in the order the reader takes it (the owner, 14 Dec 2026: "show a list of sites
            # that are in the queue"), for the reader's slots under the Crawler settings.
            "next_reads": [{"label": task.label, "retailer": task.retailer_id} for task in reads[:NEXT_SHOWN]],
            "next_checks": [task.label for task in sorted(probes + pulses + extra, key=lambda t: -t.priority)[:NEXT_SHOWN]],
            "ebay": {
                "running": ebay_running.label if ebay_running else "",
                "read": "" if ebay_read is None else ("due, with room to start" if ebay_read in chosen
                                                      else "due, no reading slot free"),
            },
            "checks_waiting_after_a_failed_try": waiting,
            "lock": {
                "held_since": self.import_lock.held_since.isoformat() if self.import_lock.held_since else "",
                "refused": self.import_lock.refused,
                "refused_since": self.lock_refused_since.isoformat() if self.lock_refused_since else "",
            },
        })

    def plan_releases(self, now, busy):
        """The most overdue release source, one at a time (releases.due_sources, one query)."""
        if not settings.RIPRAPTOR_RELEASES or RELEASE_KEY in busy:
            return []
        due = releases.due_sources(now)
        if not due:
            return []
        name, overdue = due[0]
        label = releases.BY_NAME[name].label
        return [Task(RELEASE_SCAN, RELEASE_KEY, "", WEIGHTS[RELEASE_SCAN] * max(1.0, overdue),
                     f"Release source {label}"[:120], source=name)]

    def plan_finder(self, now, busy):
        """A finder batch every FINDER_EVERY, one at a time. It asks no shop another job is asking."""
        if not settings.RIPRAPTOR_FINDER or FINDER_KEY in busy:
            return []
        with self.lock:
            last = self.last_finder
        if last is not None and now - last < FINDER_EVERY:
            return []
        overdue = minutes(now - last - FINDER_EVERY) if last is not None else 1.0
        return [Task(FINDER, FINDER_KEY, "", WEIGHTS[FINDER] * max(1.0, overdue), "Look for other shops")]

    def plan_pulses(self, now, skip):
        """A look at the collection list of each Shopify shop due one (Retailer.pulse_due), in one query."""
        tasks = []
        for pk, name, polled, has_list, rank in Retailer.pulse_due(now).values_list(
            "pk", "name", "collections_polled_at", "collections_ok", "read_priority",
        ):
            if pk in skip:
                continue
            overdue = minutes(now - polled - Retailer.PULSE_EVERY) if polled else NEVER_READ_MINUTES
            # A shop without a collection list is due weekly, so it is never late in this sense.
            late = polled is None or (has_list is not False and now - polled - Retailer.PULSE_EVERY >= PULSE_LATE)
            tasks.append(Task(PULSE, pk, Retailer.Source.SHOPIFY,
                              WEIGHTS[PULSE] * max(1.0, overdue) * PRIORITY_WEIGHTS.get(rank, 1.0),
                              f"Pre-order pulse {name}"[:120], late=late))
        return tasks

    def plan_probes(self, now, skip):
        scores = heat.heat_scores(now)
        with self.lock:
            self.probe_failed = {pk: at for pk, at in self.probe_failed.items() if now - at < heat.COLD_EVERY}
            failed_at = dict(self.probe_failed)
        rows = (
            Listing.objects.filter(
                is_active=True, retailer__is_active=True, retailer__reading_paused=False,
                last_checked__lt=now - RECENTLY_CHECKED,
            )
            .exclude(retailer__source_type__in=probe.NEVER_CHECKED)
            # A shop read from the feed it approved is not checked page by page (importers.reads_feed).
            .filter(retailer__feed_url="")
            .exclude(retailer_id__in=skip)
            .filter(Q(retailer__backoff_until__isnull=True) | Q(retailer__backoff_until__lte=now))
            .exclude(product__check_priority=ReadPriority.LOW)
            .values_list("pk", "product_id", "retailer_id", "retailer__source_type", "retailer__name", "last_checked", "url",
                         "availability", "product__check_priority", "retailer__read_priority")
        )
        hot, warm, cold, ranks = [], [], [], {}
        for row in rows:
            ranks[row[2]] = row[9]
            # A product of High stock check priority is checked as the most popular are, whatever its heat.
            high = row[8] == ReadPriority.HIGH
            points = max(scores.get(row[1], 0), heat.HOT) if high else scores.get(row[1], 0)
            if points >= heat.HOT:
                hot.append((points, row))
            elif points >= heat.WARM:
                warm.append((points, row))
            elif row[3] == Retailer.Source.WEBSITE and row[7] in Listing.BUYABLE:
                cold.append((points, row))
        hot.sort(key=lambda item: (item[1][8] != ReadPriority.HIGH, -item[0], item[1][5]))
        warm += hot[heat.HOT_CAP:]
        hot = hot[:heat.HOT_CAP]
        by_shop = {}
        for tier, every, items in (("hot", heat.HOT_EVERY, hot), ("warm", heat.WARM_EVERY, warm),
                                   ("cold", heat.COLD_EVERY, cold)):
            for _points, (pk, _product, retailer_id, source_type, name, checked, *_rest) in items:
                wait = every
                overdue = now - checked - wait
                if overdue < timedelta(0):
                    continue
                failed = failed_at.get(pk)
                if failed is not None and now - failed < wait:
                    continue
                by_shop.setdefault(retailer_id, (source_type, name, []))[2].append((tier, checked, overdue, pk))
        tasks = []
        for retailer_id, (source_type, name, items) in by_shop.items():
            items.sort(key=lambda item: (("hot", "warm", "cold").index(item[0]), item[1]))
            items = items[:PROBE_BATCH]
            tier = items[0][0]
            worst = max(overdue for t, _c, overdue, _pk in items if t == tier)
            tasks.append(Task(
                PROBE, retailer_id, source_type,
                WEIGHTS[tier] * max(1.0, minutes(worst)) * PRIORITY_WEIGHTS.get(ranks.get(retailer_id), 1.0),
                f"Check {len(items)} at {name}"[:120], tier=tier, listings=[pk for *_rest, pk in items],
            ))
        return tasks

    def notice_problems(self, now):
        """Look for shop prices that read as mistakes. Never while Pause all is on. A shop failing for a day, doubtful
        prices piling up and the server busy are Server alerts' (catalogue/server_alerts.py, run by cron), so the
        owner switches and tunes them in one place."""
        if crawl.all_paused():
            return
        # A shop's price that looks like a mistake (catalogue/mistakes.py): looked for every few minutes, since a
        # shop puts one right within hours.
        last = getattr(self, "last_mistakes", None)
        if last is None or now - last >= mistakes.LOOK_EVERY:
            self.last_mistakes = now
            mistakes.tell(now)

    # Dispatch ---------------------------------------------------------------------------------

    def in_turn(self):
        """The queue in the order to try it. With one job at a time, a read is followed by a short job (a check, a
        pre-order look) when one is waiting, so neither kind waits for hours behind the other."""
        if self.job_limit() == 1 and self.last_kind == SHOP_READ:
            return [t for t in self.queue if t.kind != SHOP_READ] + [t for t in self.queue if t.kind == SHOP_READ]
        return list(self.queue)

    def too_soon(self, now):
        """True while the settings' gap since the last job started has not passed. A job ending does not start it
        again: with it, every quick check that ended put the next start off, so free slots stayed empty while reads
        were due (the owner, 14 Dec 2026, of four slots and one job running: "Only allowing one slot to be used")."""
        gap = timedelta(seconds=self.settings_now(now).job_gap_seconds)
        return bool(gap) and self.last_start is not None and now - self.last_start < gap

    def dispatch(self, now, spaced=True):
        """Start every queued job there is room for: none while new jobs are held for the processors, no more than
        the settings allow at once, and with ``spaced`` (not in run_once), one at most each gap. Returns how many
        started."""
        if not self.queue:
            return 0
        if self.draining_since is not None and not self.patient():
            return 0
        if crawl.all_paused():
            self.queue = []
            return 0
        if self.held_since is not None:
            return 0
        limit = self.job_limit()
        # A command reading shops outside the reader (the delivery check) is a job running too.
        elsewhere = len(crawl_gate.running_elsewhere())
        started = 0
        for task in self.in_turn():
            market_read = task.kind == SHOP_READ and task.source_type in MARKETPLACES
            if self.draining_since is not None and task.kind not in (PROBE, PULSE):
                continue   # about to restart: only a check, over within a minute, while a read is waited for
            with self.lock:
                if len(self.running) >= self.threads:
                    break   # every thread is busy
                every = [j.task for j in self.running.values() if j.task.kind == SHOP_READ]
                market = [t for t in every if t.source_type in MARKETPLACES]
                reads = [t for t in every if t.source_type not in MARKETPLACES]
                # A marketplace's read is in its own lane: it is not one of the jobs the settings count.
                running = len(self.running) - len(market) + elsewhere
                if task.retailer_id in self.running:
                    continue
            if market_read:
                if len(market) >= MAX_MARKETPLACE_READS:
                    continue
            elif running >= limit:
                continue
            if spaced and self.too_soon(now):
                break
            if task.kind in (FINDER, RELEASE_SCAN) and limit > 1 and running >= limit - 1:
                # One slot is always left for probes and pulses.
                continue
            if task.kind == SHOP_READ:
                if not market_read and len(reads) >= self.max_reads():
                    continue
                if task.source_type == Retailer.Source.WEBSITE and sum(
                    1 for t in reads if t.source_type == Retailer.Source.WEBSITE
                ) >= MAX_WEBSITE_READS:
                    continue
                if not self.import_lock.acquire(now, fits=self.ends_before_the_rest(task, now)):
                    self.lock_refused(now, task)
                    continue
                self.lock_taken(now)
                try:
                    due = self.stamp_read(task, now)
                except Exception:
                    self.import_lock.release()
                    raise
                if not due:
                    self.import_lock.release()
                    self.queue.remove(task)
                    continue
            self.queue.remove(task)
            self.start(task, now)
            started += 1
        return started

    def ends_before_the_rest(self, task, now):
        """Whether a read should be over before the longest read in flight is, going by how long each took last time
        (half as long again, to be safe). While a command waits for the import lock (the hourly tidy) the reader starts
        no read, so the lock comes free once the reads in flight end; that left every other slot empty for as long as
        one long website read took, each hour. A read that ends sooner than that one keeps nobody waiting."""
        if not task.last_read_seconds:
            return False
        with self.lock:
            ends = [job.started + timedelta(seconds=job.task.last_read_seconds * HANDOVER_ROOM)
                    for job in self.running.values() if job.task.kind == SHOP_READ and job.task.last_read_seconds]
        if not ends:
            return False
        return now + timedelta(seconds=task.last_read_seconds * HANDOVER_ROOM) + HANDOVER_MARGIN <= max(ends)

    def lock_refused(self, now, task):
        """A read could not start for want of the import lock. Said in the log once the wait is past the lock's
        ordinary turn-taking, then every LOCK_WAIT_SAID_EVERY, with why and which read is next in line."""
        # A wait is one run of refusals: a refusal long after the last one starts a new wait.
        if self.lock_refused_since is None or now - self.lock_refused_last > LOCK_WAIT_SAID_AFTER:
            self.lock_refused_since, self.lock_refused_said = now, None
        self.lock_refused_last = now
        waited = now - self.lock_refused_since
        if waited < LOCK_WAIT_SAID_AFTER:
            return
        if self.lock_refused_said is None or now - self.lock_refused_said >= LOCK_WAIT_SAID_EVERY:
            self.lock_refused_said = now
            logger.warning("Reads have waited %d minutes for the import lock: %s. Next in line: %s",
                           int(minutes(waited)), self.import_lock.refused, task.label)

    def lock_taken(self, now):
        if self.lock_refused_said is not None:
            logger.info("The import lock is free again after %d minutes: reads go on",
                        int(minutes(now - self.lock_refused_since)))
        self.lock_refused_since = self.lock_refused_said = None

    def stamp_read(self, task, now):
        """Move the shop's next read on before the fetch, so a read that crashes or hangs is not retried in a
        loop, and note the read so a restart can close the run it leaves open. False when it is no longer due.

        A laptop helper's read is not due: its shop's next read moved on when the helper took it (helper.claim). It is
        marked as being saved, and False when it is no longer waiting."""
        if task.helped is not None:
            if not helper.take_for_saving(task.helped):
                return False
        else:
            shop = Retailer.due(now).filter(pk=task.retailer_id).first()
            if shop is None:
                return False
            shop.next_read_at = now + timedelta(minutes=shop.every_minutes)
            shop.save(update_fields=["next_read_at"])
        reads = [{"retailer": task.retailer_id, "since": now.isoformat()}]
        with self.lock:
            reads += [
                {"retailer": pk, "since": job.started.isoformat()}
                for pk, job in self.running.items() if job.task.kind == SHOP_READ
            ]
        WorkerState.objects.update_or_create(pk=1, defaults={"in_flight": reads})
        return True

    def start(self, task, now):
        job = Job(task, now, now + deadline_for(task))
        with self.lock:
            self.running[task.retailer_id] = job
            self.last_start, self.last_kind = now, task.kind
            if task.kind == FINDER:
                self.last_finder = now
        self.executor.submit(self.run_job, job)

    # Jobs (in a pool thread, or inline) --------------------------------------------------------

    def run_job(self, job):
        task = job.task
        try:
            with self.spent(READS if task.kind == SHOP_READ else CHECKS):
                if task.kind == SHOP_READ:
                    ok = self.read_shop(job)
                elif task.kind == PULSE:
                    ok = self.pulse_shop(job)
                elif task.kind == FINDER:
                    ok = self.find_stockists(job)
                elif task.kind == RELEASE_SCAN:
                    ok = self.scan_release(job)
                else:
                    ok = self.probe_shop(job)
            if not ok:
                self.note_error()
        except Exception as exc:  # noqa: BLE001 - one job going wrong must not stop the worker
            logger.exception("%s failed", task.label)
            self.note_error()
            if task.kind == SHOP_READ:
                try:
                    logger.error(crawl.crash_read(Retailer.objects.get(pk=task.retailer_id), job.runs_from, exc))
                except Exception:  # noqa: BLE001
                    logger.exception("Could not record the failed read of %s", task.label)
        finally:
            with self.lock:
                self.running.pop(task.retailer_id, None)
                self.jobs_done += 1
                self.last_job = task.label[:120]
            if task.kind == SHOP_READ:
                self.import_lock.release()
                if self.limit:
                    # In the reader's own log (worklog keeps lines about memory): which shops' reads are the heavy ones.
                    logger.info("Memory after %s: %s MB of its %s MB limit", task.label,
                                megabytes(self.memory()), megabytes(self.limit))
            if getattr(self.executor, "threaded", True):
                # Each pool thread has its own database connection; it is closed with the job.
                connections.close_all()

    def fetch_for(self, retailer, probing=False):
        """The fetch a job uses for this shop: the injected one, or the real one, behind the shop's buckets and its own
        wait between requests (shop_limits.wrap). A shop cooling down is refused inside the real one
        (importers.open_with_retries)."""
        if self.fetch is not None:
            base = self.fetch
        elif retailer.session_url:
            session = importers.session_fetch(retailer.session_url)
            base = (lambda url: session(url, retries=0, deadline=probe_deadline())) if probing else session
        elif probing:
            # One try, cut off after PROBE_FETCH_SECONDS: a probe must finish inside its minute.
            def base(url):
                return importers.fetch(url, retries=0, deadline=probe_deadline())
        else:
            def base(url, *args, **kwargs):
                return importers.fetch(url, *args, **kwargs)
        return self.politeness.wrap(retailer, shop_limits.wrap(retailer, base, sleep=self.sleep))

    def read_shop(self, job):
        if job.task.helped is not None:
            return self.save_helped(job)
        shop = Retailer.objects.filter(pk=job.task.retailer_id).first()
        if shop is None:
            # Deleted in Admin since the read was planned: nothing to read.
            return True
        # The run's own start is stamped by the database's clock, so it is compared with that clock: an
        # earlier run handed back means a marketplace already read today.
        began = job.read_began = timezone.now()
        run = importers.run_import(shop, fetch=self.fetch_for(shop), page_pause=self.page_pause)
        now = self.clock()
        seconds = max(0.0, (now - job.started).total_seconds())
        ok = crawl.finish_read(shop, run, began, seconds, since=job.started, now=now)
        if not ok and run.error.startswith(importers.SHOP_CLOSED):
            logger.warning("%s: %s; looked at again tomorrow", shop, importers.SHOP_CLOSED)
        elif not ok and run.error.startswith(importers.ROBOTS_NO):
            logger.warning("%s: %s", shop, run.error)
        elif not ok and shop.awaiting_access:
            logger.info("Amazon: not sharing its prices with this account yet (%s); asked again in %d hours",
                        Retailer.NOT_ELIGIBLE, Retailer.ACCESS_WAIT.total_seconds() // 3600)
        elif not ok:
            logger.error("%s: %s", shop, run.error)
        elif shop.source_type == Retailer.Source.EBAY:
            logger.info("eBay: this hour's search finished in %d minutes: %d products searched, %d listings updated",
                        int(seconds // 60), run.offers_found, run.listings_updated)
        return ok

    def save_helped(self, job):
        """Save the pages a laptop helper read (catalogue/helper.py) through the importer, and record the read on the
        shop's own schedule as the reader's own reads are: it took the helper's reading time, from when it took it."""
        read = HelperRead.objects.select_related("retailer", "helper").filter(pk=job.task.helped).first()
        if read is None:
            return True
        shop = read.retailer
        began = job.read_began = timezone.now()
        run = helper.apply(read)
        now = self.clock()
        ok = crawl.finish_read(shop, run, began, read.fetch_seconds or 0, since=read.claimed_at, now=now)
        if not ok and not run.error.startswith((importers.SHOP_CLOSED, importers.ROBOTS_NO)):
            logger.error("%s (read by %s): %s", shop, read.helper, run.error)
        return ok

    def probe_shop(self, job):
        from .signals import clear_list_caches

        listings = Listing.objects.select_related("retailer", "product__product_set").in_bulk(job.task.listings)
        if not listings:
            return True
        fetch = self.fetch_for(next(iter(listings.values())).retailer, probing=True)
        retailer_id = job.task.retailer_id
        with self.lock:
            in_a_row = self.probe_errors.get(retailer_id, 0)
        failures, restocked = 0, False
        for pk in job.task.listings:
            now = self.clock()
            if now - job.started >= PROBE_BUDGET:
                break
            listing = listings.get(pk)
            if listing is None or listing.last_checked >= now - RECENTLY_CHECKED:
                continue
            status = None
            try:
                result = probe.ask(listing, fetch=fetch)
            except importers.RobotsRefused:
                # Nothing was asked, as the shop's robots.txt wants: its listing keeps its last state, and the next
                # listing is tried.
                with self.lock:
                    self.probe_failed[pk] = now
                continue
            except importers.ImportError_ as exc:
                result, status = None, crawl.http_status(str(exc))
                in_a_row = 0 if status in GONE else in_a_row + 1
                if status == 429 or in_a_row >= PROBE_ERRORS_IN_A_ROW:
                    # The shop is throttling us or not answering: it waits like a failed read, and the
                    # plan leaves a shop that is waiting out of the probes too.
                    self.back_off(retailer_id, self.clock(), status, f"Checking single listings: {exc}")
                    in_a_row, failures = 0, failures + 1
                    break
            else:
                in_a_row = 0
            outcome = probe.record_probe(listing, result)
            if outcome is None:
                # Not saved, so its check time did not move: wait before asking about it again.
                with self.lock:
                    self.probe_failed[pk] = now
                failures += result is None
            restocked = restocked or outcome == "restocked"
        with self.lock:
            self.probe_errors[retailer_id] = in_a_row
        if restocked:
            clear_list_caches(force=True)
        return failures == 0

    def pulse_shop(self, job):
        """Look at one Shopify shop's collection list and read the pre-order collections that changed.

        Pulses of different shops start at least PULSE_GAP apart. A shop that throttles the pulse (429)
        waits like a failed read, so nothing asks it again until its wait is over; any other failure is
        tried again at the next pulse.
        """
        with self.lock:
            now = self.clock().timestamp()
            wait = 0.0 if self.last_pulse is None else self.last_pulse + PULSE_GAP - now
            self.last_pulse = max(now, now + wait)
        if wait > 0:
            self.sleep(wait)
        shop = Retailer.objects.filter(pk=job.task.retailer_id).first()
        if shop is None:
            return True
        result = importers.poll_collections(
            shop, fetch=self.fetch_for(shop, probing=True), now=self.clock(), pause=self.page_pause,
            stop=lambda: self.clock() - job.started >= PULSE_BUDGET,
        )
        # A shop without a collection list is not a failure: it is looked at weekly from now on.
        if not result.error or result.no_list:
            return True
        if result.status == 429:
            self.back_off(shop.pk, self.clock(), 429, f"Looking for pre-orders: {result.error}")
        else:
            logger.warning("%s: %s", shop, result.error)
        return False

    def find_stockists(self, job):
        """One batch of the stockist finder, through this process's buckets, at a fifth of its requests."""
        def busy():
            with self.lock:
                return {pk for pk in self.running if pk != FINDER_KEY}

        result = finder.find(
            FINDER_BATCH, fetch_for=lambda shop: self.fetch_for(shop, probing=True), clock=self.clock,
            sleep=self.sleep, busy=busy, stop=lambda: self.clock() - job.started >= FINDER_BUDGET,
            worker_requests=self.politeness.requests_last_hour,
        )
        if result.products:
            logger.info("Stockist finder: %s", result)
        return True

    def scan_release(self, job):
        """Read one release source. A source that fails keeps its error on the Insights page and is read
        again at its next turn; it never backs off a shop."""
        result = releases.scan(
            job.task.source, fetch=self.release_fetch, now=self.clock(), sleep=self.sleep,
            stop=lambda: self.clock() - job.started >= RELEASE_BUDGET,
        )
        logger.info("%s", result)
        return result.ok

    def back_off(self, retailer_id, now, status, error):
        shop = Retailer.objects.get(pk=retailer_id)
        shop.read_failed(now, status, error)
        logger.warning("%s: %s", shop, error)

    def note_error(self):
        with self.lock:
            self.errors.append(self.clock())

    def errors_last_hour(self, now):
        with self.lock:
            while self.errors and now - self.errors[0] > timedelta(hours=1):
                self.errors.popleft()
            return len(self.errors)

    # Health -----------------------------------------------------------------------------------

    def jobs_now(self, now):
        """(the shop reads in flight, the jobs running) as the heartbeat writes them, oldest first."""
        with self.lock:
            jobs = sorted(self.running.items(), key=lambda item: item[1].started)
        reads = [{"retailer": pk, "since": job.started.isoformat()} for pk, job in jobs if job.task.kind == SHOP_READ]
        running = [{"label": job.task.label, "since": job.started.isoformat(),
                    "minutes": int(minutes(now - job.started))} for _pk, job in jobs]
        return reads, running

    def note_jobs(self, now):
        """Write the jobs running as soon as they change, a job started or ended, so the reader's slots under the
        Crawler settings (catalogue/reader_panel.py) are never a heartbeat behind. One small write a change; none
        while nothing changes. Never stops the loop."""
        reads, running = self.jobs_now(now)
        mark = [(job["label"], job["since"]) for job in running]
        if mark == self.noted_jobs:
            return
        try:
            WorkerState.objects.filter(pk=1).update(in_flight=reads, running=running)
            self.noted_jobs = mark
        except Exception:  # noqa: BLE001 - the heartbeat writes them anyway
            logger.exception("Could not note the jobs running")

    def beat(self, now):
        """Heartbeat: the row the Crawl health page reads, then systemd's watchdog. A heartbeat the database will not
        take closes this thread's connection, so the next one starts clean; BEAT_FAILURES in a row and the reader
        ends for systemd to start it afresh, rather than look well to the watchdog while it writes nothing."""
        reads, running = self.jobs_now(now)
        with self.lock:
            done, last = self.jobs_done, self.last_job
        try:
            WorkerState.objects.update_or_create(pk=1, defaults={
                "heartbeat_at": now, "jobs_done": done, "last_job": last, "in_flight": reads,
                "requests_last_hour": self.politeness.requests_last_hour(),
                "errors_last_hour": self.errors_last_hour(now),
                "memory_mb": megabytes(self.memory_now), "memory_limit_mb": megabytes(self.limit),
                "held_since": self.held_since, "cpu_now": None if self.cpu is None else round(self.cpu, 1),
                "slowed": self.slowed, "running": running,
            })
        except Exception:  # noqa: BLE001 - a busy database must not stop the watchdog
            logger.exception("Could not write the heartbeat")
            self.beat_failures += 1
            from django.db import connection

            try:
                # A connection left in a broken state (a failed transaction, a lost file handle) fails every query
                # after it: a new one is opened at the next.
                connection.close()
            except Exception:  # noqa: BLE001 - closing is only a chance to recover
                logger.exception("Could not close the database connection")
            if self.beat_failures >= BEAT_FAILURES:
                logger.error("The heartbeat could not be written %d times in a row, so the reader restarts.",
                             self.beat_failures)
                os._exit(1)
        else:
            self.beat_failures = 0
        self.last_beat = now
        sd_notify("WATCHDOG=1")

    def alive(self):
        """Between the steps of long work on the main loop (the page lists when it builds them itself, in run_once:
        warming.warm_pages): tell systemd the loop
        is still moving, so a build of many lists on busy processors is not taken for a hang. Only the watchdog's ping:
        the heartbeat in the database waits for the next turn. A single step that hangs for WatchdogSec still has the
        reader restarted."""
        sd_notify("WATCHDOG=1")

    def check_deadlines(self, now):
        with self.lock:
            late = [job for job in self.running.values() if now > job.deadline]
        if late:
            self.stuck(late[0], now)

    def stuck(self, job, now):
        """A job ran past its deadline: say so, close what it left open and end the process for systemd."""
        task = job.task
        note = f"{task.label} ran past its {int(minutes(deadline_for(task)))} minute limit at {crawl.clock(now, now)}, so the reader restarted."
        logger.error(note)
        try:
            WorkerState.objects.update_or_create(pk=1, defaults={"note": note[:300]})
            if task.kind in (FINDER, RELEASE_SCAN):
                # The finder and a release scan hold no shop and leave no run open: only the other reads need
                # handing back.
                with self.lock:
                    others = [j for j in self.running.values() if j is not job and j.task.kind == SHOP_READ]
                self.hand_back(others, now)
                os._exit(1)
            shop = Retailer.objects.get(pk=task.retailer_id)
            if task.kind in (SHOP_READ, PULSE):
                from . import runlog

                cut = ImportRun.objects.filter(retailer=shop, finished_at__isnull=True, started_at__gte=job.runs_from)
                runlog.add(cut, f"{timezone.localtime(now):%H:%M:%S} ERROR {note}")
                cut.update(finished_at=now, error=importers.STOPPED)
            # A stuck probe backs its shop off too, so the fresh process does not pick the same shop
            # straight away and restart again every few seconds with a heartbeat that looks healthy.
            shop.read_failed(now, None, STUCK)
            with self.lock:
                others = [j for j in self.running.values() if j is not job and j.task.kind == SHOP_READ]
            # The other reads did nothing wrong: they are closed and read again as soon as the process is back.
            self.hand_back(others, now)
        except Exception:  # noqa: BLE001 - the restart matters more than the bookkeeping
            logger.exception("Could not record the stuck job")
        os._exit(1)

    def hand_back(self, reads, now):
        """Close the runs of reads cut short by a restart and make their shops due again at once."""
        for job in reads:
            ImportRun.objects.filter(
                retailer_id=job.task.retailer_id, finished_at__isnull=True, started_at__gte=job.runs_from
            ).update(finished_at=now, error=importers.STOPPED)
            Retailer.objects.filter(pk=job.task.retailer_id).update(next_read_at=now)
        WorkerState.objects.filter(pk=1).update(in_flight=[])

    # Life -------------------------------------------------------------------------------------

    def begin(self):
        """Close the runs the last process left open, then say the worker is up."""
        now = self.clock()
        state = WorkerState.load()
        closed = 0
        for entry in state.in_flight or []:
            try:
                since = datetime.fromisoformat(entry["since"])
                cut = ImportRun.objects.filter(
                    retailer_id=entry["retailer"], finished_at__isnull=True, started_at__gte=since
                ).update(finished_at=now, error=importers.STOPPED)
            except (KeyError, TypeError, ValueError):
                continue
            if cut:
                # A read the last process could not hand back as it stopped (stop): its shop is read first.
                Retailer.objects.filter(pk=entry["retailer"]).update(next_read_at=now)
            closed += cut
        closed += importers.close_abandoned_runs(now=now)
        # A laptop helper's read being saved when the last process stopped: its shop is read again by the server.
        helper.restarted(now)
        # The last process's jobs, processors and hold go too: the slots under the Crawler settings showed its jobs as
        # running until this one's first heartbeat (the owner, 14 Dec 2026, just after an update).
        fields = {"in_flight": [], "running": [], "started_at": now, "heartbeat_at": now, "jobs_done": 0,
                  "held_since": None, "cpu_now": None, "slowed": False}
        last = state.heartbeat_at
        if last is not None and now - last >= DOWN_NOTE:
            # Stopped and left stopped (an update cut short), or the server was off: say for how long, on Crawl health
            # and in the log, so an outage that mended itself is still seen.
            note = (f"Started at {crawl.clock(now, now)} after {down_for(now - last)} not running, "
                    f"since {crawl.clock(last, now)}.")
            fields["note"] = note[:300]
            logger.warning("Background reader: %s", note)
        WorkerState.objects.filter(pk=1).update(**fields)
        self.last_beat = now
        sd_notify("READY=1")
        return closed

    def tick(self, now):
        """One turn of the main loop: heartbeat, deadlines, then planning and starting jobs.

        The heartbeat and the deadlines come first, so a planning pass that fails (a busy database, a bad
        row) neither silences the watchdog nor lets a stuck job hide.
        """
        with self.spent(UPKEEP):
            if self.last_beat is None or now - self.last_beat >= BEAT_EVERY:
                self.beat(now)
            self.check_deadlines(now)
            self.keep_memory_down(now)
            self.watch_processors(now)
            self.keep_server_sampled(now)
        try:
            with self.spent(PLANNING):
                if self.held_since is None and (self.last_plan is None or now - self.last_plan >= PLAN_EVERY):
                    self.last_plan = now
                    self.queue = self.plan(now)
                    planned = True
                else:
                    planned = False
                self.dispatch(now)
        except Exception:  # noqa: BLE001 - tried again on the next turn
            logger.exception("The planning pass failed")
            return
        with self.spent(UPKEEP):
            self.note_jobs(now)
        if planned:
            self.notify_safely(now)
        self.keep_pages_warm(now)   # counted as building the page lists (LISTS), inside
        with self.spent(UPKEEP):
            self.keep_dashboard_warm(now)
            self.keep_visits_tidy(now)
            self.keep_shops_checked(now)

    def watch_processors(self, now):
        """Every turn: how busy the processors are over the settings' window (the meter), whether new jobs are held
        (from the hold figure until under the start-again figure; the jobs running finish as usual) and whether
        running jobs are slowed. Never stops the loop."""
        if self.meter is None:
            return
        controls = self.settings_now(now)
        try:
            self.meter.look(controls.cpu_window_seconds)
            cpu = self.meter.average(controls.cpu_window_seconds)
        except Exception:  # noqa: BLE001 - a look is never worth stopping the reader for
            logger.exception("Could not look at the processors")
            return
        if cpu is None:
            if self.cpu_read_at is None or now - self.cpu_read_at >= CPU_OLD:
                self.cpu, self.slowed = None, False
                if self.held_since is not None:
                    logger.warning("The processors have not been read for %d minutes: jobs start again",
                                   int(minutes(CPU_OLD)))
                    self.held_since = self.last_plan = None
            return
        self.cpu, self.cpu_read_at = cpu, now
        if self.held_since is None and cpu >= controls.cpu_pause_percent:
            self.held_since = now
            with self.lock:
                running = len(self.running)
            logger.warning("Processors %d%% busy over %d seconds: no new jobs until under %d%%; the %d running finish "
                           "first", round(cpu), controls.cpu_window_seconds, controls.cpu_resume_percent, running)
        elif self.held_since is not None and cpu < controls.cpu_resume_percent:
            logger.info("Processors %d%% busy: jobs start again after %d minutes held", round(cpu),
                        int(minutes(now - self.held_since)))
            self.held_since = None
            self.last_plan = None   # what was due may have changed while held: plan afresh at once
        slowed = cpu >= controls.cpu_max_percent and controls.slow_seconds > 0
        if slowed != self.slowed:
            logger.info("Processors %d%% busy: running jobs %s", round(cpu),
                        f"slowed by {controls.slow_seconds} seconds a request" if slowed else "at their usual pace")
        self.slowed = slowed

    def keep_server_sampled(self, now):
        """Once a minute, a sample of the server (server_health.Sampler) for the Server health page, with what the
        reader was doing and how quickly the website served its pages (response_times); and, when the processors have
        been busy for long, a notice to the owner. Old samples go hourly. Never stops the loop."""
        if self.sampler is None or (self.last_sample is not None and now - self.last_sample < server_health.SAMPLE_EVERY):
            return
        self.last_sample = now
        try:
            reading = self.sampler.take()
            if reading is None:
                return
            with self.lock:
                jobs = len(self.running)
            server_health.save(reading, now, held=self.held_since is not None, jobs=jobs,
                               shop_requests=self.politeness.requests_since(server_health.SAMPLE_EVERY.total_seconds()),
                               pages=response_times.collect(), reader_work=self.take_work())
            if self.last_prune is None or now - self.last_prune >= server_health.PRUNE_EVERY:
                self.last_prune = now
                server_health.prune(now)
        except Exception:  # noqa: BLE001 - a sample is never worth stopping the reader for
            logger.exception("Could not sample the server")

    def keep_memory_down(self, now):
        """After jobs, hand freed memory back (FREE_EVERY); look at what the process uses (MEMORY_CHECK); past
        MEMORY_SHARE of its limit, start no new job and, once those running finish or MEMORY_DRAIN passes, end
        itself for systemd to start afresh (restart_for_memory)."""
        with self.lock:
            done, busy = self.jobs_done, bool(self.running)
        if done != self.freed_after and (self.last_free is None or now - self.last_free >= FREE_EVERY):
            self.freed_after, self.last_free = done, now
            try:
                self.free()
            except Exception:  # noqa: BLE001 - only a saving
                logger.exception("Could not hand memory back")
            self.last_memory = None   # look again now it is freed
        if self.last_memory is None or now - self.last_memory >= MEMORY_CHECK:
            self.last_memory = now
            self.memory_now = self.memory()
        if self.draining_since is None:
            if self.limit and self.memory_now and self.memory_now > self.limit * MEMORY_SHARE:
                self.draining_since = now
                logger.warning("Using %s MB of its %s MB limit: no new jobs, and a restart once those running finish",
                               megabytes(self.memory_now), megabytes(self.limit))
            return
        if not busy or now >= self.drain_until():
            self.restart_for_memory(now)

    def patient(self):
        """Whether a restart for memory waits for a long read: one is running and memory is under MEMORY_PATIENT."""
        with self.lock:
            reading = any(job.task.kind == SHOP_READ for job in self.running.values())
        return reading and (self.memory_now or 0) < (self.limit or 0) * MEMORY_PATIENT

    def drain_until(self):
        """When a restart for memory waits no longer: MEMORY_DRAIN after it was wanted, or, while memory allows
        (patient), when the longest read running should be over, half as long again as it took last time."""
        until = self.draining_since + MEMORY_DRAIN
        if not self.patient():
            return until
        with self.lock:
            ends = [job.started + timedelta(seconds=job.task.last_read_seconds * HANDOVER_ROOM)
                    for job in self.running.values() if job.task.kind == SHOP_READ and job.task.last_read_seconds]
        return max([until, *ends])

    def restart_for_memory(self, now):
        """End the process for systemd to start a fresh one (Restart=always), saying why on Crawl health. Reads still
        running after MEMORY_DRAIN are closed and read again as soon as it is back."""
        note = (f"Restarted at {crawl.clock(now, now)} to free memory: it was using {megabytes(self.memory_now)} MB "
                f"of its {megabytes(self.limit)} MB limit.")
        logger.warning(note)
        try:
            WorkerState.objects.update_or_create(pk=1, defaults={"note": note[:300]})
            with self.lock:
                reads = [job for job in self.running.values() if job.task.kind == SHOP_READ]
            self.hand_back(reads, now)
        except Exception:  # noqa: BLE001 - the restart matters more than the bookkeeping
            logger.exception("Could not record the restart")
        sd_notify("STOPPING=1")
        self.exit(0)

    def keep_dashboard_warm(self, now):
        """Build again the dashboard's parts over a minute old while it is in use (web.dashboard.warm), so the owner's
        page serves them at once. Looks every WARM_CHECK; a failure waits for the next turn."""
        if not self.warm or (self.last_dashboard is not None and now - self.last_dashboard < WARM_CHECK):
            return
        self.last_dashboard = now
        from web import dashboard

        try:
            dashboard.warm(progress=self.alive)
        except Exception:  # noqa: BLE001 - the owner's page builds what it lacks
            logger.exception("Could not build the dashboard")

    def keep_visits_tidy(self, now):
        """Every VISITS_EVERY: today's automated visitors and clicks marked, who is online counted and the addresses
        of those gone forgotten. A failure waits for the next turn; tidy_all does the same hourly."""
        if not self.warm or (self.last_visits is not None and now - self.last_visits < VISITS_EVERY):
            return
        self.last_visits = now
        from . import automated, online

        try:
            automated.classify(days=1)
            online.sample()
        except Exception:  # noqa: BLE001
            logger.exception("Could not tidy the visit counts")

    def keep_shops_checked(self, now):
        """Every SHOPS_EVERY: shops pasted on the Add shops page are checked and the good ones added
        (catalogue/shop_adding.py), and shops asked about on the Shop check page are looked at for a link to their
        reviews (catalogue/shop_lookup.py), in a thread of their own so a slow shop never holds up the main loop."""
        if not self.warm or (self.last_shops is not None and now - self.last_shops < SHOPS_EVERY):
            return
        self.last_shops = now
        if self.shop_thread is not None and self.shop_thread.is_alive():
            return
        from . import shop_lookup
        from .models import ShopToAdd

        try:
            waiting = ShopToAdd.objects.filter(status=ShopToAdd.Status.WAITING).exists() or shop_lookup.waiting()
        except Exception:  # noqa: BLE001 - looked at again on the next turn
            logger.exception("Could not look for shops to add")
            return
        if waiting:
            self.shop_thread = threading.Thread(target=check_shops, name="shop-checks", daemon=True)
            self.shop_thread.start()

    def keep_pages_warm(self, now):
        """Build the cached page lists that are due and replace them in place, so visitors are served a copy while
        the new one is built. Building them all is seconds of processor time, the heaviest thing the reader does, so
        it is done on a budget: it looks every WARM_CHECK; a list background work changed is due once its copy is
        RIPRAPTOR_LIST_REBUILD_SECONDS old, however many jobs finished meanwhile (web.listcache.entry_due); and while
        new jobs are held for the processors it builds only what cannot wait (``patient``). The owner's own edit and
        a missing list are built at the next turn.

        They are built in a thread of their own (``lists_aside``), one build at a time, never in a reading thread and
        never on the main loop. Until 1 Dec 2026 the main loop built them itself, and it starts one job a turn: on the
        live server, with the reader held to half a processor, a build took three or four minutes, the lists were due
        again two minutes after, and so the reader started about one shop read every four minutes. The owner, 1 Dec
        2026, of prices 6 to 11 hours old: "Is the crawler not working still?" His Server health page had one job
        running of the four allowed and 59% of the reader's processor time on the lists. A failure only waits for
        the next turn: visitors are served the copy they have meanwhile, and build one themselves only when there is
        none or it passed RIPRAPTOR_LIST_MAX_STALE_SECONDS."""
        if not self.warm:
            return
        from web import listcache, warming

        if self.lists_command:
            self.ask_for_lists(now)
            return

        if self.list_thread is not None:
            if self.list_thread.is_alive():
                if now - self.list_started >= LIST_BUILD_LIMIT:
                    self.lists_stuck(now)
                return
            self.list_thread = None
        try:
            hard = listcache.cleared().get("hard_at")   # the owner's own edit: built at once
            looked_lately = self.last_warm is not None and now - self.last_warm < WARM_CHECK
            if looked_lately and hard == self.warm_forced and not warming.missing():
                return
        except Exception:  # noqa: BLE001 - looked at again on the next turn
            logger.exception("Could not look at the cached page lists")
            return
        patient = self.held_since is not None
        if not self.lists_aside:
            # In the calling thread, which is the one that tells systemd the reader is alive: a long build says so
            # after each list (alive).
            self.build_lists(now, hard, patient, progress=self.alive)
            return
        self.list_started = now
        self.list_thread = threading.Thread(target=self.build_lists_aside, args=(now, hard, patient),
                                            name="page-lists", daemon=True)
        self.list_thread.start()

    def ask_for_lists(self, now):
        """Start a build of the lists in a process of its own (lists_command) when the owner's edit cleared one or one
        is missing; cron builds the rest every five minutes. One at a time, and never one past LIST_BUILD_LIMIT."""
        from web import listcache, warming

        if self.list_process is not None:
            if self.list_process.poll() is None:
                if now - self.list_started >= LIST_BUILD_LIMIT:
                    logger.error("The page lists had been building for %d minutes: that build was stopped",
                                 int(minutes(LIST_BUILD_LIMIT)))
                    self.list_process.kill()
                return
            self.list_process = None
        try:
            hard = listcache.cleared().get("hard_at")
            if self.last_warm is not None and now - self.last_warm < WARM_CHECK:
                return
            if hard == self.warm_forced:
                if self.last_warm is not None and now - self.last_warm < LIST_MISSING_EVERY:
                    return
                if not warming.missing():
                    self.last_warm = now
                    return
            self.last_warm, self.warm_forced = now, hard
            self.list_started = now
            self.list_process = subprocess.Popen(self.lists_command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        except Exception:  # noqa: BLE001 - asked for again at a later turn, and cron builds them meanwhile
            logger.exception("Could not start a build of the page lists")

    def build_lists(self, now, hard, patient, progress=None):
        """One build of what is due, counted as building the page lists (LISTS) on the thread that runs it. ``now``
        and ``hard`` are the look that asked for it: kept once it is built, so a build that fails is asked for again
        at the next turn."""
        from web import warming

        try:
            with self.spent(LISTS):
                warming.warm_pages(patient=patient, progress=progress)
            self.last_warm, self.warm_forced = now, hard
        except Exception:  # noqa: BLE001 - tried again on the next turn
            logger.exception("Could not build the cached page lists")

    def build_lists_aside(self, now, hard, patient):
        """build_lists in the lists' own thread, which closes its database connection when done. It never tells
        systemd the reader is alive: the main loop does, and is free to."""
        try:
            self.build_lists(now, hard, patient)
        finally:
            connections.close_all()

    def lists_stuck(self, now):
        """The page lists have been building for LIST_BUILD_LIMIT: say so and end the process for systemd, as for a
        job past its deadline. Nothing else ends a thread, and while it holds a list's build lock no other process
        builds that list. The reads running are handed back, to be read again as soon as the process is back."""
        note = (f"The page lists had been building since {crawl.clock(self.list_started, now)}, past their "
                f"{int(minutes(LIST_BUILD_LIMIT))} minute limit, so the reader restarted.")
        logger.error(note)
        try:
            WorkerState.objects.update_or_create(pk=1, defaults={"note": note[:300]})
            with self.lock:
                reads = [job for job in self.running.values() if job.task.kind == SHOP_READ]
            self.hand_back(reads, now)
        except Exception:  # noqa: BLE001 - the restart matters more than the bookkeeping
            logger.exception("Could not record the stuck page lists")
        self.exit(1)

    def notify_safely(self, now):
        """A notice that cannot be sent or noted waits for the next planning pass; it never stops the reader."""
        try:
            self.notice_problems(now)
        except Exception:  # noqa: BLE001
            logger.exception("Could not tell the owner about a problem")

    def run_once(self):
        """One planning pass, every job run to the end in this thread, one after another without the settings' gap,
        then a heartbeat. For tests and checks."""
        if self.executor is None:
            self.executor = InlineExecutor()
        now = self.clock()
        self.last_plan = now
        self.queue = self.plan(now)
        while self.dispatch(self.clock(), spaced=False):
            pass
        self.notify_safely(self.clock())
        self.beat(self.clock())

    def run_forever(self):
        from concurrent.futures import ThreadPoolExecutor

        if self.executor is None:
            self.executor = ThreadPoolExecutor(self.threads, thread_name_prefix="reader")
        if self.meter is not None:
            # The settings read last, never the database: this thread goes on looking while the database is busy.
            self.meter.keep_looking(lambda: (self.controls or CrawlerSettings()).cpu_window_seconds)
        self.lists_aside = True   # the page lists in their own thread, so this loop goes on starting jobs
        try:
            while True:
                self.tick(self.clock())
                self.sleep(TICK_SECONDS)
        except KeyboardInterrupt:
            self.stop()

    def stop(self):
        """Stopped on purpose (a deploy, systemctl stop): close the runs in flight and read those shops again soon."""
        sd_notify("STOPPING=1")
        now = self.clock()
        with self.lock:
            reads = [job for job in self.running.values() if job.task.kind == SHOP_READ]
        try:
            self.hand_back(reads, now)
        except OperationalError as exc:
            # A read still writing holds the database (an update stopped the reader mid-read): the next start closes
            # these runs and reads their shops first (begin), so nothing is lost. The owner's log, 23 Nov 2026,
            # showed this as a red "database is locked" after each update.
            logger.warning("The runs in flight are left for the next start to close (%s)", exc)
        except Exception:  # noqa: BLE001
            logger.exception("Could not close the runs in flight")
        # The pool's threads may be in the middle of a long read; they are not waited for.
        os._exit(0)
