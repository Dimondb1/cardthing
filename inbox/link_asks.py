"""
Ask every shop for a link, with one press (the owner, 28 Nov 2026: "Can we evolve this into a one button send thing",
and of the wording, "a really chilled out message could you list us on your site please").

The Ask every shop for a link page in Shop outreach shows how many shops the email goes to, one of them as it will be
sent, and one button. Pressing it starts run() in its own process, so the page returns at once: each shop in
outreach.link_queue gets the link request (outreach.LINK) through outreach.send_now, exactly as Send now sends it from
a shop's own page, PAUSE seconds apart. Each is recorded as sent, so no shop is asked twice and pressing the button
again reaches only shops added since.

It keeps to the Sending page's limit a day (sending.room_today): what does not fit today waits, and the page says how
many, for another press another day. A shop whose email is refused (an address that bounces at once, say) is
skipped and named; anything that stops every email (sending switched off, the limit reached) ends the run. Never in
tests: they call run() themselves.
"""

import logging
import time
from dataclasses import dataclass, field

from django.core.cache import cache
from django.utils import timezone

from . import outreach, sending

logger = logging.getLogger(__name__)

RUNNING_KEY = "link-asks-running"
STARTING_KEY = "link-asks-starting"
LAST_KEY = "link-asks-last"
RUNNING_FOR = 3 * 3600     # a run never holds the lock longer, even if its process dies
STARTING_FOR = 90
PAUSE = 5                  # seconds between two shops' emails


@dataclass
class Result:
    sent: list = field(default_factory=list)        # shop names
    skipped: list = field(default_factory=list)     # (shop name, why)
    stopped: str = ""                                # why the run ended early, or ""
    left: int = 0                                    # shops still to ask after this run

    def summary(self):
        words = f"{len(self.sent)} sent"
        if self.skipped:
            words += f", {len(self.skipped)} skipped"
        if self.left:
            words += f", {self.left} still to ask"
        return words + (f". Stopped: {self.stopped}" if self.stopped else ".")


def note(result, now, finished=False):
    """Keep how the run stands, for the page."""
    cache.set(LAST_KEY, {"at": now.isoformat(), "finished": finished, "sent": len(result.sent),
                         "sent_names": result.sent[-50:], "skipped": result.skipped[-50:], "stopped": result.stopped,
                         "left": result.left}, 30 * 24 * 3600)


def last():
    """How the last run stands: {"at", "finished", "sent", "sent_names", "skipped", "stopped", "left"}, or None."""
    found = cache.get(LAST_KEY)
    return found if isinstance(found, dict) else None


def run(now=None, pause=PAUSE, sleep=time.sleep, report=None):
    """Send the link request to every shop in the queue that today's limit has room for. Returns a Result, or None
    when another run is going."""
    report = report or (lambda line: None)
    now = now or timezone.now()
    if not cache.add(RUNNING_KEY, now.isoformat(), RUNNING_FOR):
        return None
    cache.delete(STARTING_KEY)
    result = Result()
    try:
        queue = list(outreach.link_queue())
        result.left = len(queue)
        why = sending.why_not()
        if why:
            result.stopped = why
            return result
        for at, contact in enumerate(queue):
            if not sending.room_today(now=timezone.now()):
                result.stopped = "today's limit is reached; the rest go with a press on another day"
                break
            if at:
                sleep(pause)
            try:
                outreach.send_now(contact, outreach.LINK)
            except sending.SendError as exc:
                result.skipped.append((contact.retailer.name, str(exc)[:200]))
                report(f"{contact.retailer.name}: not sent, {exc}")
                if not sending.ready():
                    result.stopped = str(exc)[:200]
                    break
            else:
                result.sent.append(contact.retailer.name)
                report(f"{contact.retailer.name}: sent to {contact.email}")
            result.left = len(queue) - at - 1
            note(result, now)
        result.left = outreach.link_queue().count()
        return result
    finally:
        note(result, now, finished=True)
        cache.delete(RUNNING_KEY)
        logger.info("Link requests: %s", result.summary())


def running():
    """Whether a run is going, or has just been asked for and is starting."""
    return cache.get(RUNNING_KEY) is not None or cache.get(STARTING_KEY) is not None


def start_now():
    """Start a run in its own process, so the page returns at once. Never in tests. False when one is already going
    or it could not start."""
    import subprocess
    import sys
    from pathlib import Path

    from django.conf import settings

    if getattr(settings, "TESTING", False) or running():
        return False
    try:
        subprocess.Popen(
            [sys.executable, str(Path(settings.BASE_DIR) / "manage.py"), "send_link_asks"], cwd=settings.BASE_DIR,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=None, start_new_session=True,
        )
    except OSError:
        logger.warning("Link requests: could not start the run.", exc_info=True)
        return False
    cache.set(STARTING_KEY, "1", STARTING_FOR)
    return True
