"""
Server health: how busy the server's processors are, which program is using them, and its memory and disk, sampled
once a minute by the background reader (catalogue/worker.py) and kept for KEEP_DAYS. The owner, 25 Nov 2026: "the
server is running at 99% cpu how do we ensure that we monitor this from the ripraptor admin".

Everything is read from Linux's own files, so no package is added:

- /proc/stat: the time all the processors have spent busy and idle since the server started. The share of the time
  between two samples that was busy is how busy the processors are (cpu, in percent of all of them).
- /proc/<pid>/stat and /proc/<pid>/cmdline: each process's own processor time, added up by the program it belongs to
  (PROGRAMS: the website, the background reader, the scheduled jobs, the web server, everything else), as a percent of
  all the processors, the same scale as cpu.
- /proc/loadavg, /proc/meminfo and the database's disk.

Busy: the processors at or over BUSY_PERCENT in every sample of the last BUSY_FOR. Admin home says so under Needs you
until it calms down; the owner's email about a busy server is Server alerts' (catalogue/server_alerts.py), with its
own figure and time.

Holding back: the reader looks at the processors every few seconds (CpuMeter) and, from the hold figure in Crawler
settings (CrawlerSettings, 75% over 60 seconds unless changed), starts no new job until they are under the start-again
figure (55%), so the website keeps processor time for visitors (Worker.watch_processors). Each sample says whether it
was holding, how many jobs ran, how many requests went to shops, and how quickly the website served its pages
(catalogue/response_times.py), so the Server health page can show the three side by side. The reader also runs with
a low CPUWeight (deploy/ripraptor-worker.service): when both want the processors, the website gets them first.
"""

import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import timedelta

from django.utils import timezone

SAMPLE_EVERY = timedelta(seconds=60)
KEEP_DAYS = 7
PRUNE_EVERY = timedelta(hours=1)
BUSY_PERCENT = 90
BUSY_FOR = timedelta(minutes=15)
SERVER_PATH = "/admin/server/"

WEBSITE, READER, JOBS, WEB_SERVER, OTHER = "website", "reader", "jobs", "web_server", "other"
# In the order the page lists them, with the words it uses.
PROGRAMS = {
    WEBSITE: "Website (the pages visitors open)",
    READER: "Background reader (reading the shops)",
    JOBS: "Scheduled jobs (hourly and nightly tasks)",
    WEB_SERVER: "Web server (Caddy)",
    OTHER: "Everything else",
}


# A scheduled job's own share is kept beside the programs' in a sample's ``programs``, under this prefix and its
# command's name ("job:tidy_all"), so a busy spell put down to Scheduled jobs can be put down to one of them. The
# owner, 16 Dec 2026, with scheduled jobs at 47% of the processors and nothing saying which: "name scheduled job".
JOB_PREFIX = "job:"
JOB_LEAST = 0.5   # percent of all the processors in a sample: a job under it is not named


def job_for(args):
    """The command a scheduled job runs, from its command line ("tidy_all" of "python manage.py tidy_all"), or ""."""
    for index, part in enumerate(args[:-1]):
        if os.path.basename(part) == "manage.py":
            return args[index + 1] if args[index + 1].replace("_", "").isalnum() else ""
    return ""


def program_for(args):
    """Which of PROGRAMS a process belongs to, from its command line."""
    line = " ".join(args)
    if "gunicorn" in line:
        return WEBSITE
    if "run_worker" in line:
        return READER
    if "manage.py" in line:
        return JOBS
    if args and os.path.basename(args[0]) == "caddy":
        return WEB_SERVER
    return OTHER


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def cpu_times(stat_text):
    """(busy, total) processor time since the server started, from /proc/stat's first line. Idle and waiting for the
    disk are not busy; time the host gave to another server (steal) is, as the server could not use it."""
    for line in (stat_text or "").splitlines():
        if line.startswith("cpu "):
            values = [int(value) for value in line.split()[1:]]
            idle = values[3] + (values[4] if len(values) > 4 else 0)
            total = sum(values[:8])
            return total - idle, total
    return None


def process_ticks(stat_text):
    """A process's own processor time (user and system), from its /proc/<pid>/stat. The name in brackets may hold
    spaces, so the fields are read after the last bracket."""
    if not stat_text or ")" not in stat_text:
        return None
    fields = stat_text.rsplit(")", 1)[1].split()
    try:
        return int(fields[11]) + int(fields[12])
    except (IndexError, ValueError):
        return None


def processes(proc="/proc"):
    """{pid: (program, processor ticks, the command of a scheduled job or "")} of every process that can be read."""
    found = {}
    try:
        names = os.listdir(proc)
    except OSError:
        return found
    for name in names:
        if not name.isdigit():
            continue
        ticks = process_ticks(read_text(f"{proc}/{name}/stat"))
        if ticks is None:
            continue
        args = [part for part in (read_text(f"{proc}/{name}/cmdline") or "").split("\0") if part]
        program = program_for(args)
        found[int(name)] = (program, ticks, job_for(args) if program == JOBS else "")
    return found


def memory_mb(meminfo_text):
    """(used, total) memory in MB, used being what programs hold (total less what is available)."""
    values = {}
    for line in (meminfo_text or "").splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if parts and parts[0].isdigit():
            values[name] = int(parts[0])
    total = values.get("MemTotal", 0)
    available = values.get("MemAvailable", values.get("MemFree", 0))
    return round((total - available) / 1024), round(total / 1024)


def load_average(loadavg_text):
    try:
        return float((loadavg_text or "").split()[0])
    except (IndexError, ValueError):
        return 0.0


@dataclass
class Reading:
    """One sample, before it is saved."""
    cpu: float
    cpus: int
    load: float
    memory_used_mb: int
    memory_total_mb: int
    disk_used_percent: int
    programs: dict = field(default_factory=dict)


class Sampler:
    """Takes a Reading each time it is asked, from the time since the last one. The first gives none: a share of busy
    time needs two looks. ``read`` and ``procs`` stand in for /proc in tests."""

    def __init__(self, read=None, procs=None, cpus=None, disk=None):
        self.read = read or read_text
        self.procs = procs or processes
        self.cpus = cpus or (lambda: os.cpu_count() or 1)
        self.disk = disk or default_disk
        self.last_cpu = None
        self.last_procs = {}

    def take(self):
        times = cpu_times(self.read("/proc/stat"))
        procs = self.procs()
        if times is None:
            return None
        last_cpu, last_procs = self.last_cpu, self.last_procs
        self.last_cpu, self.last_procs = times, procs
        if last_cpu is None:
            return None
        busy, total = times[0] - last_cpu[0], times[1] - last_cpu[1]
        if total <= 0:
            return None
        programs = dict.fromkeys(PROGRAMS, 0.0)
        jobs = {}
        for pid, (program, ticks, *named) in procs.items():
            before = last_procs.get(pid)
            # A process started since the last look counts all its time; one that was there, the time since.
            spent = ticks - before[1] if before is not None and before[0] == program else ticks
            if spent > 0:
                programs[program] += spent
                if named and named[0]:
                    jobs[named[0]] = jobs.get(named[0], 0.0) + spent
        # /proc/stat counts every processor; a process's ticks are on the same clock, so both are shares of all.
        shares = {name: round(min(100.0, ticks * 100 / total), 1) for name, ticks in programs.items()}
        for name, ticks in jobs.items():
            share = round(min(100.0, ticks * 100 / total), 1)
            if share >= JOB_LEAST:
                shares[JOB_PREFIX + name] = share
        used, memory_total = memory_mb(self.read("/proc/meminfo"))
        return Reading(
            cpu=round(max(0.0, min(100.0, busy * 100 / total)), 1), cpus=self.cpus(),
            load=load_average(self.read("/proc/loadavg")), memory_used_mb=used, memory_total_mb=memory_total,
            disk_used_percent=self.disk(), programs=shares,
        )


class CpuMeter:
    """How busy the processors have been over a moving window, from /proc/stat looked at every few seconds: one small
    file, so it can be read each turn of the reader. ``read`` and ``clock`` stand in for /proc and the time in tests."""

    # Fewer seconds than this of looks (or than the window, when it is shorter) gives no average: a reader that has just
    # started is never held on its first few seconds.
    LEAST = 15

    def __init__(self, read=None, clock=None):
        self.read = read or read_text
        self.clock = clock or time.monotonic
        self.looks = deque()
        self.lock = threading.Lock()

    def look(self, window):
        """Look now, keeping the looks that span the last ``window`` seconds."""
        times = cpu_times(self.read("/proc/stat"))
        if times is None:
            return
        now = self.clock()
        with self.lock:
            if self.looks and now - self.looks[-1][0] > max(window, GAP_SECONDS):
                # Nothing was looked at for longer than the window: an average across the gap would give how busy the
                # processors were then, not now.
                self.looks.clear()
            self.looks.append((now, *times))
            # Keep one look at or before the window's start, so the average spans all of it.
            while len(self.looks) > 2 and self.looks[1][0] <= now - window:
                self.looks.popleft()

    def average(self, window):
        """The busy percent over the last ``window`` seconds, or None until the looks span enough of it."""
        with self.lock:
            if len(self.looks) < 2:
                return None
            first, last = self.looks[0], self.looks[-1]
        if self.clock() - last[0] > max(window, GAP_SECONDS):
            return None   # an old look says nothing of now
        if last[0] - first[0] < min(window, self.LEAST):
            return None
        busy, total = last[1] - first[1], last[2] - first[2]
        if total <= 0:
            return None
        return max(0.0, min(100.0, busy * 100 / total))

    def keep_looking(self, window, every=5, sleep=time.sleep):
        """Look every few seconds from a thread of its own, for as long as the reader runs, and keep the reading where
        the pages find it (keep_live). In the reader's own loop alone, a database busy for minutes stopped the
        looks too. The owner, 23 Dec 2026: "we need to make sure the processor usage is always being read".
        ``window`` gives the seconds to average over."""
        def go():
            while True:
                try:
                    self.look(window())
                    keep_live(self.average(window()))
                except Exception:  # noqa: BLE001 - a look is never worth stopping for: the next is seconds away
                    pass
                sleep(every)

        thread = threading.Thread(target=go, name="processors", daemon=True)
        thread.start()
        return thread


# Longer than this between looks, and the older ones are dropped rather than averaged across.
GAP_SECONDS = 60
# The reader's latest reading, in the shared cache so a busy database never keeps it from the pages: (time, percent).
LIVE_KEY = "processors:now:v1"
LIVE_FRESH = 60       # seconds a kept reading counts as now
_kept = {"at": 0.0}


def keep_live(cpu, every=20):
    """Keep the reading for the pages, at most once in ``every`` seconds."""
    now = time.time()
    if cpu is None or now - _kept["at"] < every:
        return
    from django.core.cache import cache

    _kept["at"] = now
    cache.set(LIVE_KEY, (now, round(cpu, 1)), 3600)


def measure(seconds=0.6, read=None, sleep=time.sleep):
    """How busy the processors are over the next moment, looked at here and now, or None where they cannot be read."""
    read = read or read_text
    first = cpu_times(read("/proc/stat"))
    if first is None:
        return None
    sleep(seconds)
    last = cpu_times(read("/proc/stat"))
    if last is None or last[1] <= first[1]:
        return None
    return max(0.0, min(100.0, (last[0] - first[0]) * 100 / (last[1] - first[1])))


def live(state, now):
    """(percent, when read) for a page: the reader's own latest reading, or its last heartbeat's, while under
    LIVE_FRESH old, else one taken now. Never an old figure: a page called one "now" long after the reader had stopped.
    (None, None) where the processors cannot be read."""
    from datetime import datetime, timezone as zones

    from django.core.cache import cache

    kept = cache.get(LIVE_KEY)
    if isinstance(kept, tuple) and 0 <= now.timestamp() - kept[0] <= LIVE_FRESH:
        return kept[1], datetime.fromtimestamp(kept[0], zones.utc)
    if state is not None and state.cpu_now is not None and state.heartbeat_at is not None \
            and (now - state.heartbeat_at).total_seconds() <= LIVE_FRESH:
        return state.cpu_now, state.heartbeat_at
    cpu = measure()
    return (None, None) if cpu is None else (cpu, now)


def default_disk():
    from django.conf import settings

    from .notify import disk_used

    path = os.path.dirname(str(settings.DATABASES["default"]["NAME"])) or "/"
    try:
        return disk_used(path)[0]
    except OSError:
        return 0


def save(reading, now, held=False, jobs=0, shop_requests=0, pages=None, reader_work=None):
    """Save a sample, with what the reader was doing, ``pages`` (response_times.collect) and ``reader_work``, the
    seconds of processor time the reader spent on each kind of its work since the last sample (Worker.take_work)."""
    from .models import ServerSample

    pages = pages or {}
    return ServerSample.objects.create(
        at=now, cpu=reading.cpu, cpus=reading.cpus, load=reading.load, memory_used_mb=reading.memory_used_mb,
        memory_total_mb=reading.memory_total_mb, disk_used_percent=reading.disk_used_percent,
        programs=reading.programs, held=held, jobs=jobs, shop_requests=shop_requests, reader_work=reader_work or {},
        pages=pages.get("pages", 0), page_ms=pages.get("average"), page_ms_slowest=pages.get("slowest"),
        pages_slow=pages.get("slow", 0),
        requests=({part: pages.get(part) or {} for part in ("who", "what", "by", "other")}
                  if pages.get("who") else {}),
    )


def prune(now):
    from .models import ServerSample

    return ServerSample.objects.filter(at__lt=now - timedelta(days=KEEP_DAYS)).delete()[0]


@dataclass
class Busy:
    """How long the processors have been at or over BUSY_PERCENT without a break, up to now."""
    since: object        # the first sample of the run
    minutes: int
    cpu: float           # the latest sample's
    programs: dict       # the latest sample's


def busy_now(now=None):
    """Busy (see the module's notes) when every sample of the last BUSY_FOR, and at least most of them, are at or
    over BUSY_PERCENT, else None. Three queries."""
    from .models import ServerSample

    now = now or timezone.now()
    recent = list(ServerSample.objects.filter(at__gte=now - BUSY_FOR, at__lte=now).order_by("at")
                  .values_list("at", "cpu", "programs"))
    # A sample a minute: most of the window must be there, so a reader that just started is not taken as busy.
    if len(recent) < BUSY_FOR / SAMPLE_EVERY * 0.6 or any(cpu < BUSY_PERCENT for _at, cpu, _programs in recent):
        return None
    calm = (ServerSample.objects.filter(at__lt=recent[0][0], cpu__lt=BUSY_PERCENT).order_by("-at")
            .values_list("at", flat=True).first())
    first = (ServerSample.objects.filter(at__gt=calm) if calm else ServerSample.objects).order_by("at").values_list(
        "at", flat=True).first()
    first = first or recent[0][0]
    return Busy(first, int((now - first).total_seconds() // 60), recent[-1][1], recent[-1][2])


def top_programs(programs, least=1.0):
    """[(words, percent)] of the programs using the processors, most first, leaving out those under ``least``."""
    found = [(PROGRAMS.get(name, name), share) for name, share in (programs or {}).items()
             if share >= least and not name.startswith(JOB_PREFIX)]
    return sorted(found, key=lambda item: -item[1])


def top_jobs(programs, least=JOB_LEAST):
    """[(command, percent)] of the scheduled jobs using the processors, most first, from a sample's ``programs`` or an
    average of several, leaving out those under ``least``."""
    found = [(name[len(JOB_PREFIX):], share) for name, share in (programs or {}).items()
             if name.startswith(JOB_PREFIX) and share >= least]
    return sorted(found, key=lambda item: (-item[1], item[0]))


