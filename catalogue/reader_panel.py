"""
The reader's slots, under the Crawler settings (CrawlerSettingsAdmin, admin/reader_panel.html): each job the background
reader may run at once and what is in it, how far a shop's read has got, why nothing more is starting, and the
processors against the settings' figures. The owner, 14 Dec 2026: "a gui the slots to show and the progress in
percentage so the 8 slots and who is being read, underneath all the configurable settings. And a reason why it's not
reading something. Should show processor and the acceptable ranges ... ensure that the crawls are good as can be".

Everything comes from what the reader already writes: its heartbeat (WorkerState, every 30 seconds), its last plan
(worklog.last_plan, each minute) and the server's last sample (ServerSample, each minute). A handful of queries and
nothing asked of the reader. A read's progress is an estimate from how long the shop's last good read took
(Retailer.last_read_seconds): the reader cannot know how many pages a shop has until it has read them all, so it says
"about" and never 100% until the read ends.
"""

from datetime import datetime

from django.conf import settings
from django.utils import timezone

from .insights import clock
from .models import CrawlerSettings, Retailer, ServerSample, WorkerState

OK, WARN, BAD, INFO = "ok", "warn", "bad", "info"


def moment(text):
    try:
        found = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return found if timezone.is_aware(found) else timezone.make_aware(found)


def minutes_words(seconds):
    whole = max(0, int(round(seconds / 60)))
    if whole < 1:
        return "under a minute"
    return f"{whole} minute{'s' if whole != 1 else ''}"


def slots(state, limit, now):
    """[{"free"} or {"label", "kind", "since", "minutes", "percent", "words", "over"}] for each slot, the jobs first,
    oldest first. More jobs than slots (the settings were just lowered) are all shown. One query."""
    running = sorted(state.running or [], key=lambda job: job.get("since") or "")
    reads = {item.get("since"): item.get("retailer") for item in (state.in_flight or [])}
    shops = Retailer.objects.only("name", "last_read_seconds").in_bulk([pk for pk in reads.values() if pk])
    found = []
    for job in running:
        since = moment(job.get("since"))
        elapsed = (now - since).total_seconds() if since else job.get("minutes", 0) * 60
        shop = shops.get(reads.get(job.get("since")))
        row = {"label": job.get("label", ""), "since": clock(since, now) if since else "",
               "kind": "read" if shop is not None else "check", "percent": None, "over": False,
               "elapsed": minutes_words(elapsed)}
        if shop is not None and shop.last_read_seconds:
            usual = shop.last_read_seconds
            row["percent"] = max(1, min(99, int(elapsed * 100 / usual)))
            row["over"] = elapsed > usual
            row["words"] = (f"{minutes_words(elapsed)} so far, longer than its usual {minutes_words(usual)}"
                            if row["over"] else f"about {row['percent']}%: {minutes_words(elapsed)} of its usual "
                                                f"{minutes_words(usual)}")
        elif shop is not None:
            row["words"] = f"{minutes_words(elapsed)} so far; its first read, so no usual time yet"
        else:
            row["words"] = f"{minutes_words(elapsed)} so far"
        found.append(row)
    return found + [{"free": True}] * max(0, limit - len(found))


def next_due(now):
    """(shop name, when) of the next shop due to be read, or None. One query."""
    found = (Retailer.objects.filter(is_active=True, reading_paused=False, next_read_at__isnull=False)
             .exclude(source_type=Retailer.Source.MANUAL).order_by("next_read_at")
             .values_list("name", "next_read_at").first())
    return found


def reasons(state, controls, plan, limit, now):
    """[(level, words)]: why more is not being read now, most important first."""
    from . import crawl
    from .worker import MAX_READS

    if state is None or not state.alive(now):
        return [(BAD, "The background reader is not running, so nothing is read. The server starts it again within "
                      "five minutes; Crawl health says why it stopped.")]
    found = []
    if crawl.all_paused(state):
        found.append((BAD, "Pause all is on: no shop is read or checked until you tap Resume all."))
    cpu = state.cpu_now
    if state.held_since:
        found.append((WARN, f"New jobs held since {clock(state.held_since, now)}: the processors are "
                            f"{cpu:.0f}% busy over {controls.cpu_window_seconds} seconds, at or over the "
                            f"{controls.cpu_pause_percent}% that holds them. They start again under "
                            f"{controls.cpu_resume_percent}%; the jobs running finish first."
                      if cpu is not None else f"New jobs held since {clock(state.held_since, now)}: the processors "
                                              "are busy."))
    if state.slowed:
        found.append((WARN, f"The processors are over {controls.cpu_max_percent}%, so each request of a running job "
                            f"waits {controls.slow_seconds} seconds more."))
    running = len(state.running or [])
    reads = len(state.in_flight or [])
    most_reads = max(1, min(MAX_READS, limit - 1))
    if running >= limit:
        found.append((INFO, f"All {limit} slots are in use: the next job starts as soon as one ends."))
    elif reads >= most_reads:
        found.append((INFO, f"Shop reads are at their most at once ({most_reads}): the other slots are kept for stock "
                            "checks and pre-order looks, so a big read never holds every slot."))
    plan = plan or {}
    queue = plan.get("queue") or {}
    lock = plan.get("lock") or {}
    if lock.get("refused"):
        since = moment(lock.get("refused_since"))
        found.append((WARN, "Another command is reading shops (it holds the import lock), so the reader's shop reads "
                            "wait for it" + (f" since {clock(since, now)}." if since else ".")))
    due = queue.get("reads")
    if due:
        room = queue.get("reads_with_room") or 0
        reads = f"{due} shop read{'s are' if due != 1 else ' is'} due"
        if not room:
            words = f"{reads} and {'wait' if due != 1 else 'waits'} for a free slot."
        elif room < due:
            words = f"{reads}: {room} can start now, the rest wait for a slot."
        else:
            words = f"{reads}: {'all' if due != 1 else 'it'} can start now."
        found.append((INFO, words))
    elif not found or all(level == INFO for level, _words in found):
        upcoming = next_due(now)
        if upcoming:
            name, when = upcoming
            found.append((OK, f"No shop is due: the next is {name} at {clock(when, now)}."
                          if when > now else f"{name} is due now and starts at the next plan, within a minute."))
    checks = (queue.get("checks") or 0) + (queue.get("pulses") or 0)
    if checks:
        found.append((INFO, f"{checks} stock check{'s' if checks != 1 else ''} and pre-order look"
                            f"{'s' if checks != 1 else ''} waiting for a free slot."))
    if not found:
        found.append((OK, "Nothing is held back: the reader starts each job as it falls due."))
    return found


def processors(state, controls, sample):
    """The processors now against the settings: the bar's bands (start, keep going, held) with the slow-down mark, where
    the processors are now, and what the last minute's sample says used them."""
    from .server_health import top_programs

    resume, pause, slow = controls.cpu_resume_percent, controls.cpu_pause_percent, controls.cpu_max_percent
    cpu = state.cpu_now if state is not None else None
    bands = [
        {"cls": "start", "left": 0, "width": resume, "words": f"Under {resume}%: new jobs start"},
        {"cls": "keep", "left": resume, "width": max(0, pause - resume),
         "words": f"{resume}% to {pause}%: jobs keep going as they were"},
        {"cls": "hold", "left": pause, "width": max(0, 100 - pause), "words": f"{pause}% and over: new jobs held"},
    ]
    if cpu is None:
        where = "Not measured yet: the reader measures the processors once it has run a minute."
    elif state.held_since:
        where = f"{cpu:.0f}% now: new jobs are held."
    elif cpu >= pause:
        where = f"{cpu:.0f}% now: at the figure that holds new jobs, from the next look."
    elif cpu >= resume:
        where = f"{cpu:.0f}% now: in the band where jobs keep going as they were."
    else:
        where = f"{cpu:.0f}% now: new jobs start freely."
    return {
        "cpu": None if cpu is None else round(cpu), "bands": bands, "slow": slow, "where": where,
        "window": controls.cpu_window_seconds,
        "sample": sample, "programs": top_programs(sample.programs) if sample is not None else [],
    }


def build(now=None):
    """Everything the panel shows."""
    now = now or timezone.now()
    controls = CrawlerSettings.current()
    state = WorkerState.current()
    threads = getattr(settings, "RIPRAPTOR_WORKER_THREADS", 4)
    limit = max(1, min(controls.max_jobs, threads))
    from . import worklog

    plan = worklog.last_plan()
    sample = ServerSample.objects.order_by("-at").first()
    alive = state is not None and state.alive(now)
    return {
        "alive": alive, "as_of": clock(state.heartbeat_at, now) if state is not None and state.heartbeat_at else "",
        "limit": limit, "set": controls.max_jobs, "threads": threads,
        "slots": slots(state, limit, now) if alive else [{"free": True}] * limit,
        "reasons": reasons(state, controls, plan, limit, now),
        "processors": processors(state if alive else None, controls, sample),
        "memory": ({"used": state.memory_mb, "limit": state.memory_limit_mb} if alive and state.memory_mb else None),
        "requests": state.requests_last_hour if alive else None, "errors": state.errors_last_hour if alive else None,
    }
