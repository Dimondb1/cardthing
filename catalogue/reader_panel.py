"""
The reader's slots, under the Crawler settings (CrawlerSettingsAdmin, admin/reader_panel.html): each job the background
reader may run at once and what is in it, how far a shop's read has got, why nothing more is starting, and the
processors against the settings' figures. The owner, 14 Dec 2026: "a gui the slots to show and the progress in
percentage so the 8 slots and who is being read, underneath all the configurable settings. And a reason why it's not
reading something. Should show processor and the acceptable ranges ... ensure that the crawls are good as can be".

Everything comes from what the reader already writes: its jobs as they start and end and its heartbeat (WorkerState,
Worker.note_jobs and every 30 seconds), its last plan with the front of its queue (worklog.last_plan, each minute) and
the server's last sample (ServerSample, each minute). The owner, 14 Dec 2026, also asked for "a list of sites that are
in the queue" and "a visual ... where I can see easily the last time a shop was updated": the reads and checks next in
line, and a bar for each shop of the time since its last good read, coloured as Crawl health colours it. A handful of
queries and nothing asked of the reader. A read's progress is an estimate from how long the shop's last good read took
(Retailer.last_read_seconds): the reader cannot know how many pages a shop has until it has read them all, so it says
"about" and never 100% until the read ends.
"""

from datetime import datetime

from django.conf import settings
from django.utils import timezone

from .insights import clock
from .models import CrawlerSettings, Retailer, ServerSample, WorkerState

OK, WARN, BAD, INFO = "ok", "warn", "bad", "info"
JUST_STARTED_SECONDS = 120   # a reader this new is still filling its slots after an update or a restart
BAR_HOURS = 6                # a shop's bar is full at this long since its last good read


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


def age_words(seconds):
    """A time since, in the fewest words: "12 minutes", "3 hours 10 minutes", "2 days"."""
    whole = max(0, int(round(seconds / 60)))
    if whole < 60:
        return minutes_words(seconds)
    hours, left = divmod(whole, 60)
    if hours < 48:
        return f"{hours} hour{'s' if hours != 1 else ''}" + (f" {minutes_words(left * 60)}" if left else "")
    days = hours // 24
    return f"{days} days"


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
    from . import crawl, crawl_gate
    from .worker import MAX_READS, MEMORY_SHARE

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
    gap = controls.job_gap_seconds
    started = state.started_at
    just_started = started is not None and (now - started).total_seconds() < JUST_STARTED_SECONDS
    if just_started:
        found.append((INFO, f"The reader started at {clock(started, now)} (an update or a restart) and is filling its "
                            "slots one job at a time" + (f", one every {gap} seconds (Wait between jobs)." if gap
                                                         else ", one each look.")))
    used, cap = state.memory_mb, state.memory_limit_mb
    memory_one = bool(used and cap and used > cap * controls.one_read_memory_percent / 100)
    if used and cap and used > cap * MEMORY_SHARE:
        found.append((WARN, f"The reader uses {used} MB of its {cap} MB: it starts no new job and restarts itself once "
                            "the jobs running finish, to hand the memory back."))
    elif memory_one:
        found.append((WARN, f"The reader uses {used} MB of its {cap} MB, over the {controls.one_read_memory_percent}% "
                            "in Crawler settings (One shop at a time above), so it reads one shop at a time "
                            "until it hands memory back."))
    elsewhere = crawl_gate.running_elsewhere()
    if elsewhere:
        found.append((INFO, f"{', '.join(elsewhere).capitalize()} {'is' if len(elsewhere) == 1 else 'are'} reading "
                            "shops outside the reader and takes a slot while it runs."))
    running = len(state.running or []) + len(elsewhere)
    reads = len(state.in_flight or [])
    most_reads = 1 if memory_one else max(1, min(MAX_READS, limit - 1))
    plan = plan or {}
    queue = plan.get("queue") or {}
    waiting = (queue.get("reads_with_room") or 0) + (queue.get("checks") or 0) + (queue.get("pulses") or 0)
    if running >= limit:
        found.append((INFO, f"All {limit} slots are in use: the next job starts as soon as one ends."))
    else:
        if reads >= most_reads:
            found.append((INFO, f"Shop reads are at their most at once ({most_reads}): the other slots are kept for "
                                "stock checks and pre-order looks, so a big read never holds every slot."))
        if gap and waiting and not just_started and not state.held_since:
            found.append((INFO, f"Free slots fill one at a time: a job starts at most every {gap} seconds after the "
                                "last one started (Wait between jobs). 0 fills them at the reader's next look."))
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


def processors(state, controls, sample, now=None):
    """The processors now (server_health.live: read within the last minute, or as the page opens) against the settings: the bar's bands (start, keep going, held) with the slow-down mark, where
    the processors are now, and what the last minute's sample says used them."""
    from .server_health import live, top_programs

    now = now or timezone.now()
    resume, pause, slow = controls.cpu_resume_percent, controls.cpu_pause_percent, controls.cpu_max_percent
    cpu, read_at = live(state, now)
    bands = [
        {"cls": "start", "left": 0, "width": resume, "words": f"Under {resume}%: new jobs start"},
        {"cls": "keep", "left": resume, "width": max(0, pause - resume),
         "words": f"{resume}% to {pause}%: jobs keep going as they were"},
        {"cls": "hold", "left": pause, "width": max(0, 100 - pause), "words": f"The limit: only at {pause}% and over are new jobs held"},
    ]
    if cpu is None:
        where = "The processors cannot be read here, so no job is held for them."
    elif state is None:
        where = f"{cpu:.0f}% now. The reader is not running, so the processors are not what stops it."
    elif state.held_since:
        where = f"{cpu:.0f}% now: new jobs are held."
    elif cpu >= pause:
        where = f"{cpu:.0f}% now: at the figure that holds new jobs, from the next look."
    elif cpu >= resume:
        where = f"{cpu:.0f}% now: in the band where jobs keep going as they were."
    else:
        where = f"{cpu:.0f}% now: new jobs start freely."
    if read_at is not None:
        where += f" Read at {timezone.localtime(read_at):%H:%M:%S}."
    return {
        "cpu": None if cpu is None else round(cpu), "bands": bands, "slow": slow, "where": where,
        "window": controls.cpu_window_seconds,
        "sample": sample, "programs": top_programs(sample.programs) if sample is not None else [],
    }


def in_line(plan, now):
    """The front of the reader's queue at its last plan, in the order it takes it: {"at", "reads": [{"label",
    "words"}], "more_reads", "checks", "more_checks"}. One query."""
    plan = plan or {}
    queue = plan.get("queue") or {}
    reads = plan.get("next_reads") or []
    due = dict(Retailer.objects.filter(pk__in=[item.get("retailer") for item in reads])
               .values_list("pk", "next_read_at")) if reads else {}
    rows = []
    for item in reads:
        when = due.get(item.get("retailer"))
        if when is None:
            words = "never read yet"
        elif when <= now:
            words = f"due {age_words((now - when).total_seconds())} ago"
        else:
            words = "due now"
        rows.append({"label": item.get("label", ""), "words": words})
    checks = plan.get("next_checks") or []
    waiting = (queue.get("checks") or 0) + (queue.get("pulses") or 0) + (queue.get("other") or 0)
    at = moment(plan.get("at")) if plan.get("at") else None
    return {"at": clock(at, now) if at else "", "reads": rows,
            "more_reads": max(0, (queue.get("reads") or 0) - len(rows)),
            "checks": checks, "more_checks": max(0, waiting - len(checks))}


def last_reads(state, now):
    """Every shop read on a schedule with the time since its last good read, as a bar full at BAR_HOURS, coloured by
    its Crawl health light: the longest since first, the grey ones (set aside, closed, waiting for Amazon) last. One
    query (crawl.shops)."""
    from . import crawl

    grey = (crawl.ASIDE, crawl.CLOSED, crawl.WAITING)
    found = []
    for row in crawl.shops(now, state):
        shop = row["retailer"]
        seconds = (now - shop.last_ok_at).total_seconds() if shop.last_ok_at else None
        found.append({
            "pk": shop.pk, "name": shop.name, "light": row["light"], "word": row["word"],
            "reading": row["doing"] == "Reading now",
            # Top of queue (crawl.read_now), for a shop that is read on a schedule now: not one set aside, closed or
            # waiting for Amazon, nor one being read this minute. One already asked for says so.
            "asked": crawl.asked_for(shop, now),
            "can_ask": row["light"] not in grey and row["doing"] != "Reading now" and not shop.reading_paused,
            "ago": "never read" if seconds is None else f"{age_words(seconds)} ago",
            "percent": 100 if seconds is None else max(1, min(100, int(seconds * 100 / (BAR_HOURS * 3600)))),
            "grey": row["light"] in grey, "seconds": float("inf") if seconds is None else seconds,
        })
    found.sort(key=lambda item: (item["grey"], -item["seconds"], item["name"].lower()))
    return found


def helpers(now):
    """The laptop helpers (catalogue/helper.py) with what each is doing, in words. Two queries."""
    from . import helper

    shown = []
    for row in helper.summary(now):
        seen = f"last heard from {age_words((now - row['seen']).total_seconds())} ago" if row["seen"] else "never heard from"
        resting = timezone.localtime(row["resting"]) if row.get("resting") else None
        shown.append({**row, "seen_words": seen, "resting": resting})
    return shown


def build(now=None):
    """Everything the panel shows."""
    now = now or timezone.now()
    controls = CrawlerSettings.current()
    state = WorkerState.current()
    threads = getattr(settings, "RIPRAPTOR_WORKER_THREADS", 6)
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
        "processors": processors(state if alive else None, controls, sample, now),
        "memory": ({"used": state.memory_mb, "limit": state.memory_limit_mb} if alive and state.memory_mb else None),
        "in_line": in_line(plan if alive else {}, now),
        "shops": last_reads(state, now), "bar_hours": BAR_HOURS,
        "helpers": helpers(now),
        "requests": state.requests_last_hour if alive else None, "errors": state.errors_last_hour if alive else None,
    }
