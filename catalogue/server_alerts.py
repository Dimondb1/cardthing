"""
Server alerts: every check on the server, the website and the shop reading in one place, each with the owner's
threshold and an Email me switch (catalogue.ServerAlert, Admin, Server alerts). The owner, 7 Dec 2026: "I want all
stuff about the functionality and the online, and the functionality and statuses of the server in one manageable
area, and whether or not it needs to send and then whether or not you can enable the sending of an email if these
things go wrong. And maybe we need to include like a threshold ... Crawler stops working, needs to send me an email
with the last 30 ... of log ... so we know why".

check_alerts runs every five minutes from cron (deploy/crontab), apart from the website and the background reader, so
it still runs when either has stopped. Each check (ALERTS) gives a state:

- OK: nothing wrong.
- WATCHING: something is wrong but not yet for as long as the alert waits ("For at least").
- PROBLEM: the owner is emailed (and pushed, when ntfy is set), if Email me is on; again every REMIND_EVERY while it
  lasts; and once more when it is back to normal.
- UNKNOWN: the check could not tell (a file the server keeps is missing, say). Nothing is sent.

These replace the emails the reader and check_worker sent on their own (the reader stopped, a shop failing, prices to
check, the server busy, the disk nearly full), so each can be switched and tuned here. A server that is switched off
cannot email anyone: that takes a check from outside (the Server alerts page says so). RIPRAPTOR_CRAWL_PUSHES=0 still
stops them all.
"""

import logging
import re
import socket
import ssl
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone as dt_timezone
from pathlib import Path
from typing import Callable

from django.conf import settings
from django.db import connection
from django.utils import timezone

from . import notify

logger = logging.getLogger(__name__)

REMIND_EVERY = timedelta(hours=24)
PAGE_PATH = "/admin/alerts/"
LOG_LINES = 30                     # lines of the reader's own log in its email
CHECK_AGENT = "RipRaptor server check"
UPDATES_FILE = "/var/lib/update-notifier/updates-available"
REBOOT_FILE = "/var/run/reboot-required"
SEARCH_ENGINES = {"Google", "Bing", "Yandex", "DuckDuckGo", "Apple"}   # as web.bot_limit names them
TOO_FEW_PAGES = 20                 # fewer pages than this in the window says nothing about speed
TOO_FEW_BOT_ASKS = 30              # nor fewer search engine requests about how many were turned away
SECTIONS = (("website", "The website"), ("server", "The server"), ("reading", "Shop reading"))

OK, WATCHING, PROBLEM, UNKNOWN = "ok", "watching", "problem", "unknown"


@dataclass
class Reading:
    state: str
    words: str
    detail: str = ""     # more for the email only: the reader's log, the shops failing


@dataclass(frozen=True)
class Alert:
    key: str
    section: str
    name: str
    what: str            # what it checks, with {threshold} and {minutes}
    unit: str            # what the threshold counts
    threshold: int
    minutes: int | None  # None: the alert has no "for at least"
    check: Callable
    fix: str             # what to do, in the email
    path: str = PAGE_PATH


def local(when):
    return f"{timezone.localtime(when):%H:%M on %d %b}"


def lasting(row, now, wrong, minutes, words, detail=""):
    """A problem once it has lasted ``minutes`` (from row.since, or now when it is new), else WATCHING."""
    if not wrong:
        return None
    since = row.since or now
    return Reading(PROBLEM if now - since >= timedelta(minutes=minutes or 0) else WATCHING, words, detail)


def database_folder():
    """The folder the database file is in, or None for a database in memory (the tests)."""
    name = connection.settings_dict.get("NAME")
    if connection.vendor != "sqlite" or not name or connection.is_in_memory_db():
        return None
    return Path(name).parent


# The checks. Each takes the alert's row (its threshold, minutes and since) and the time, and returns a Reading.

def check_reader(row, now):
    from . import worklog
    from .models import WorkerState

    state = WorkerState.current()
    beat = state.heartbeat_at if state is not None else None
    limit = timedelta(minutes=row.threshold)

    def log():
        lines = worklog.read_lines()[-LOG_LINES:]
        plan = worklog.last_plan()
        told = [f"The last {len(lines)} lines of the reader's own log:", *map(worklog.scrub, lines)] if lines else [
            "The reader's own log is empty."]
        if plan:
            told += ["", f"What it last planned: {worklog.scrub(str(plan))[:600]}"]
        return "\n".join(told)

    if beat is None:
        since = row.since or now
        return Reading(PROBLEM if now - since >= limit else WATCHING,
                       "The background reader has never sent a heartbeat.", log())
    age = now - beat
    if age >= limit:
        return Reading(PROBLEM, f"The background reader's last heartbeat was {int(age.total_seconds() // 60)} "
                                f"minutes ago, at {local(beat)}.", log())
    return Reading(OK, f"Running: last heartbeat {int(age.total_seconds())} seconds ago.")


def check_reading(row, now):
    from . import crawl
    from .models import Retailer

    if crawl.all_paused():
        return Reading(OK, "Pause all is on, so no shop is read. Crawl health turns it off.")
    last = (Retailer.objects.filter(is_active=True, last_ok_at__isnull=False).order_by("-last_ok_at")
            .values_list("last_ok_at", flat=True).first())
    if last is None:
        return Reading(UNKNOWN, "No shop has been read yet.")
    age = int((now - last).total_seconds() // 60)
    if age >= row.threshold:
        return Reading(PROBLEM, f"No shop read has worked for {age} minutes, since {local(last)}.")
    return Reading(OK, f"The last shop read worked {age} minutes ago.")


def check_shops_failing(row, now):
    from . import crawl
    from .models import Retailer

    if crawl.all_paused():
        return Reading(OK, "Pause all is on.")
    failing = list(
        Retailer.objects.filter(
            is_active=True, reading_paused=False, error_streak__gt=0,
            failing_since__lte=now - timedelta(hours=row.threshold),
        ).exclude(source_type=Retailer.Source.MANUAL).order_by("name").values_list("name", "last_error")
    )
    if not failing:
        return Reading(OK, f"No shop has failed every read for {row.threshold} hours.")
    detail = "\n".join(f"{name}: {error or 'no error recorded'}" for name, error in failing)
    count = len(failing)
    return Reading(PROBLEM, f"{count} shop{'s have' if count != 1 else ' has'} failed every read for more than "
                            f"{row.threshold} hours.", f"The shops and their last errors:\n{detail}")


def check_prices(row, now):
    from . import checks

    count = checks.doubtful_count()
    if count > row.threshold:
        return Reading(PROBLEM, f"{count} doubtful prices are waiting on Things to check.")
    return Reading(OK, f"{count} doubtful price{'s' if count != 1 else ''} waiting.")


def samples(minutes, now):
    from .models import ServerSample

    return list(ServerSample.objects.filter(at__gt=now - timedelta(minutes=minutes), at__lte=now).order_by("at"))


def enough(found, minutes):
    """Most of the window's samples (one a minute) are there, so a reader that just started is not judged."""
    return len(found) >= max(1, int(minutes * 0.6))


def check_busy(row, now):
    found = samples(row.minutes, now)
    if not found:
        return Reading(UNKNOWN, "No processor readings in that time: the background reader takes them.")
    from .server_health import top_programs

    latest = found[-1].cpu
    if enough(found, row.minutes) and all(sample.cpu >= row.threshold for sample in found):
        using = ", ".join(f"{words.split(' (')[0].lower()} {share:.0f}%"
                          for words, share in top_programs(found[-1].programs)[:3])
        return Reading(PROBLEM, f"The processors have been at least {row.threshold}% busy for {row.minutes} minutes "
                                f"({latest:.0f}% now). Most of it: {using or 'nothing named'}.")
    return Reading(OK, f"{latest:.0f}% busy now.")


def check_memory(row, now):
    found = [sample for sample in samples(row.minutes, now) if sample.memory_total_mb]
    if not found:
        return Reading(UNKNOWN, "No memory readings in that time: the background reader takes them.")
    percent = [sample.memory_used_mb * 100 / sample.memory_total_mb for sample in found]
    if enough(found, row.minutes) and min(percent) >= row.threshold:
        return Reading(PROBLEM, f"Memory has been at least {row.threshold}% used for {row.minutes} minutes "
                                f"({found[-1].memory_used_mb} of {found[-1].memory_total_mb} MB now).")
    return Reading(OK, f"{percent[-1]:.0f}% used ({found[-1].memory_used_mb} of {found[-1].memory_total_mb} MB).")


def check_disk(row, now):
    folder = database_folder() or Path(settings.BASE_DIR)
    percent, free = notify.disk_used(folder)
    words = f"{percent}% full, {free / 1024 ** 3:.1f} GB free."
    if percent >= row.threshold:
        return Reading(PROBLEM, words, "When the disk is full the site stops saving prices and page counts, and pages "
                                       "show an error. Old database copies are in /var/lib/ripraptor/backups and can "
                                       "be deleted, keeping the newest.")
    return Reading(OK, words)


def development():
    """A development copy or the tests: the live site and its certificate are never looked at from here."""
    return settings.DEBUG or getattr(settings, "TESTING", False)


def check_website(row, now):
    if development():
        return Reading(UNKNOWN, "Not checked on a development copy.")
    address = f"{settings.RIPRAPTOR_SITE_URL}/robots.txt"
    request = urllib.request.Request(address, headers={"User-Agent": CHECK_AGENT})
    started = timezone.now()
    try:
        with urllib.request.urlopen(request, timeout=row.threshold) as response:
            status = response.status
    except Exception as exc:  # noqa: BLE001 - every way of not answering is the answer
        status, problem = None, str(exc)[:160]
    else:
        problem = "" if status == 200 else f"it answered {status}"
    if status == 200:
        seconds = (timezone.now() - started).total_seconds()
        return Reading(OK, f"Answered in {seconds:.1f} seconds.")
    return lasting(row, now, True, row.minutes,
                   f"The website did not answer within {row.threshold} seconds: {problem}.",
                   "The website is checked from the server itself, through the same address visitors use. Server "
                   "health shows whether the server is busy; the update command restarts everything.")


def check_slow(row, now):
    found = [sample for sample in samples(row.minutes, now) if sample.page_ms is not None and sample.pages]
    pages = sum(sample.pages for sample in found)
    if pages < TOO_FEW_PAGES:
        return Reading(OK, f"Too few pages in the last {row.minutes} minutes to tell.")
    average = sum(sample.page_ms * sample.pages for sample in found) / pages
    if average >= row.threshold:
        return Reading(PROBLEM, f"Pages took {average:.0f} ms on average over the last {row.minutes} minutes.")
    return Reading(OK, f"Pages took {average:.0f} ms on average over the last {row.minutes} minutes.")


def check_bots_away(row, now):
    from .response_times import BETWEEN

    asked = away = 0
    for sample in samples(row.minutes, now):
        for name, (requests, _ms) in ((sample.requests or {}).get("by") or {}).items():
            caller, _, kind = name.partition(BETWEEN)
            if caller in SEARCH_ENGINES:
                asked += requests
                away += requests if kind == "away" else 0
    if asked < TOO_FEW_BOT_ASKS:
        return Reading(OK, f"Too few search engine visits in the last {row.minutes} minutes to tell.")
    share = away * 100 / asked
    words = (f"{share:.0f}% of search engine requests ({away} of {asked}) were asked to come back later over the last "
             f"{row.minutes} minutes.")
    if share >= row.threshold:
        return Reading(PROBLEM, words, "A search engine is asked to come back while the server is busy or past its "
                                       "share (Crawler settings, Bots on the website). A few hours of it only slows "
                                       "its reading; days of it can hold back new pages.")
    return Reading(OK, words)


def check_backup(row, now):
    from .management.commands.backup_db import backups

    folder = database_folder()
    if folder is None:
        return Reading(UNKNOWN, "No database file here to back up.")
    found = backups(folder / "backups", Path(connection.settings_dict["NAME"]))
    if not found:
        return Reading(PROBLEM, "There is no database backup at all.")
    newest = datetime.fromtimestamp(found[-1].stat().st_mtime, tz=dt_timezone.utc)
    hours = int((now - newest).total_seconds() // 3600)
    if hours >= row.threshold:
        return Reading(PROBLEM, f"The newest database backup is {hours} hours old, from {local(newest)}.")
    return Reading(OK, f"The newest backup is from {local(newest)}.")


def security_waiting(text):
    """How many security updates the server's update list says are waiting, or None when it does not say."""
    if not text:
        return None
    found = re.search(r"(\d+) of these updates (?:is a|are)(?: standard)? security updates?", text)
    if found:
        return int(found.group(1))
    return 0 if re.search(r"(\d+) updates? can be applied", text) or "0 updates" in text else None


def read_file(name):
    try:
        return Path(name).read_text(errors="replace")
    except OSError:
        return None


def check_updates(row, now):
    days = timedelta(days=row.threshold)
    waiting = security_waiting(read_file(UPDATES_FILE))
    restart = Path(REBOOT_FILE)
    problems = []
    if restart.exists():
        since = datetime.fromtimestamp(restart.stat().st_mtime, tz=dt_timezone.utc)
        if now - since >= days:
            problems.append(f"A restart has been waiting since {local(since)}: the night's 02:40 restart did not "
                            "happen.")
    if waiting:
        problems.append(f"{waiting} security update{'s are' if waiting != 1 else ' is'} waiting.")
    if waiting is None and not restart.exists():
        return Reading(UNKNOWN, "The server's list of updates cannot be read here.")
    if not problems:
        return Reading(OK, "No security updates waiting.")
    detail = ("Security updates install themselves each night at 02:10, with a restart at 02:40 when one needs it. "
              "Updates waiting for days means that has stopped: the update command, run on the server, installs them.")
    if any("restart" in line for line in problems):
        return Reading(PROBLEM, " ".join(problems), detail)
    return lasting(row, now, True, row.threshold * 24 * 60, " ".join(problems), detail)


def certificate_days(host, timeout=10):
    """Days left on the site's security certificate."""
    context = ssl.create_default_context()
    with socket.create_connection((host, 443), timeout=timeout) as raw:
        with context.wrap_socket(raw, server_hostname=host) as secured:
            ends = ssl.cert_time_to_seconds(secured.getpeercert()["notAfter"])
    return int((ends - timezone.now().timestamp()) // 86400)


def check_certificate(row, now):
    if development():
        return Reading(UNKNOWN, "Not checked on a development copy.")
    from urllib.parse import urlsplit

    host = urlsplit(settings.RIPRAPTOR_SITE_URL).hostname
    days = certificate_days(host)
    words = f"The security certificate for {host} has {days} days left."
    if days <= row.threshold:
        return Reading(PROBLEM, words, "Caddy renews it on its own from 30 days before it ends, so this means the "
                                       "renewal is failing. The update command restarts Caddy.")
    return Reading(OK, words)


ALERTS = [
    Alert("website_down", "website", "Website not answering",
          "The website does not answer within {threshold} seconds, for at least {minutes} minutes.",
          "seconds", 10, 5, check_website,
          "Run the update command, which restarts the website. If that does not help, the diagnostic command says why."),
    Alert("website_slow", "website", "Website slow",
          "Pages take {threshold} ms or more on average, over the last {minutes} minutes.",
          "ms", 1000, 15, check_slow, "Server health shows what is using the processors."),
    Alert("bots_away", "website", "Search engines turned away",
          "{threshold}% or more of Google's and Bing's requests are asked to come back later, over the last {minutes} "
          "minutes.", "%", 25, 60, check_bots_away,
          "Crawler settings, Bots on the website: raise the search engines' share or their busy figure."),
    Alert("certificate", "website", "Security certificate ending",
          "The site's security certificate has {threshold} days or fewer left.",
          "days", 14, None, check_certificate, "Run the update command, which restarts Caddy so it renews it."),
    Alert("busy", "server", "Server busy",
          "The processors are at least {threshold}% busy for {minutes} minutes without a break.",
          "%", 80, 15, check_busy, "Server health shows what is using them."),
    Alert("memory", "server", "Memory nearly full",
          "At least {threshold}% of the memory is used for {minutes} minutes.",
          "%", 90, 10, check_memory, "Server health shows what is using it. The update command restarts everything."),
    Alert("disk", "server", "Disk nearly full",
          "The disk the database is on is {threshold}% full or more.",
          "%", 85, None, check_disk, "Delete old database copies in /var/lib/ripraptor/backups, keeping the newest."),
    Alert("backup", "server", "Nightly backup missing",
          "The newest database backup is {threshold} hours old or more.",
          "hours", 36, None, check_backup, "The backup runs at 00:40 each night; the cron log says why it failed."),
    Alert("updates", "server", "Security updates waiting",
          "Security updates, or a restart they need, have waited {threshold} days or more.",
          "days", 3, None, check_updates, "Run the update command on the server."),
    Alert("reader", "reading", "Background reader stopped",
          "The background reader has sent no heartbeat for {threshold} minutes. The email carries the end of its log.",
          "minutes", 10, None, check_reader,
          "The server restarts the reader on its own within five minutes. If this stays, run the update command, and "
          "send the log below to whoever looks after the site.", path="/admin/crawl/"),
    Alert("reading", "reading", "No prices read",
          "No shop read has worked for {threshold} minutes (never while Pause all is on).",
          "minutes", 90, None, check_reading, "Crawl health shows each shop and Crawler settings whether reading is "
                                              "held for a busy server.", path="/admin/crawl/"),
    Alert("shops_failing", "reading", "Shops failing",
          "A shop has failed every read for {threshold} hours or more.",
          "hours", 24, None, check_shops_failing, "Crawl health shows each shop's last error.", path="/admin/crawl/"),
    Alert("prices", "reading", "Prices to check",
          "More than {threshold} doubtful prices wait on Things to check.",
          "prices", 10, None, check_prices, "Things to check has a button for each.", path="/admin/checks/"),
]
BY_KEY = {alert.key: alert for alert in ALERTS}


def rows():
    """{key: ServerAlert} for every alert, made with its defaults on first use."""
    from .models import ServerAlert

    found = {row.key: row for row in ServerAlert.objects.all()}
    for alert in ALERTS:
        if alert.key not in found:
            found[alert.key] = ServerAlert.objects.create(key=alert.key, threshold=alert.threshold,
                                                          minutes=alert.minutes)
    return found


def described(alert, row):
    return alert.what.format(threshold=row.threshold, minutes=row.minutes or 0)


def can_send():
    return settings.RIPRAPTOR_CRAWL_PUSHES and (notify.can_email() or notify.can_push())


def send(subject, body, path):
    """Push and email; True when either went, so a failed one is tried again at the next check."""
    link = notify.link_for(path)
    pushed = notify.push(subject, link, tags="warning")
    return notify.email(subject, body, link, "Open the page") or pushed


def problem_email(alert, row, reading, now, again=False):
    lines = [reading.words, f"Since {local(row.since or now)}.", "", f"This alert: {described(alert, row)}",
             f"What to do: {alert.fix}"]
    if reading.detail:
        lines += ["", reading.detail]
    lines += ["", "Server alerts in Admin switches this email off or changes when it is sent."]
    subject = f"RipRaptor alert{' (still)' if again else ''}: {alert.name}"
    return send(subject, "\n".join(lines), alert.path)


def recovery_email(alert, row, reading, now):
    took = int((now - row.since).total_seconds() // 60) if row.since else 0
    lasted = f"{took // 60} hours {took % 60} minutes" if took >= 60 else f"{took} minutes"
    body = f"{reading.words}\n\nIt was wrong from {local(row.since or now)}, for about {lasted}."
    return send(f"RipRaptor: {alert.name} is back to normal", body, alert.path)


def run(now=None, tell=True, only=None):
    """Check every alert (or those keyed in ``only``), keep what each found, and email the owner where an alert says
    to. ``tell`` False only looks (the page's Check now). Returns [(alert, row, reading)]."""
    now = now or timezone.now()
    found = rows()
    results = []
    for alert in ALERTS:
        if only is not None and alert.key not in only:
            continue
        row = found[alert.key]
        try:
            reading = alert.check(row, now) or Reading(OK, "")
        except Exception as exc:  # noqa: BLE001 - one check that breaks never stops the others
            logger.exception("Server alert %s could not check", alert.key)
            reading = Reading(UNKNOWN, f"The check itself failed: {str(exc)[:160]}")
        was_wrong = row.since is not None
        if reading.state in (WATCHING, PROBLEM):
            row.since = row.since or now
        if tell and row.email and can_send():
            try:
                if reading.state == PROBLEM and (row.emailed_at is None or now - row.emailed_at >= REMIND_EVERY):
                    if problem_email(alert, row, reading, now, again=row.emailed_at is not None):
                        row.emailed_at = now
                elif reading.state == OK and was_wrong and row.emailed_at is not None:
                    recovery_email(alert, row, reading, now)
            except Exception:  # noqa: BLE001 - an email that fails never stops the checks
                logger.exception("Server alert %s could not be sent", alert.key)
        if reading.state == OK and tell:
            # Only the checks that may email close a spell, so Check now never loses a "back to normal" email.
            row.since = row.emailed_at = None
        row.state, row.words, row.checked_at = reading.state, reading.words[:300], now
        row.save(update_fields=["state", "words", "since", "checked_at", "emailed_at"])
        results.append((alert, row, reading))
    return results


def test_email():
    """A test email to the alerts' address. Returns whether it went."""
    return notify.email("RipRaptor test alert", "This is a test from Server alerts. Alerts reach you here.",
                        notify.link_for(PAGE_PATH), "Open Server alerts")
