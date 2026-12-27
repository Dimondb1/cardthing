"""
Let Claude answer the Things to check rows the autopilot leaves (catalogue/judge.py).

    python manage.py judge_checks            # run now if due: asked from the page, or an hour since the last run
    python manage.py judge_checks --dry-run  # what the answers already given would sort, the rows, what
                                             # would be sent and the most each could cost

Run by cron every five minutes, and at once when the owner taps Ask Claude now. A lock file in the cache
directory keeps two runs from overlapping. It does nothing until the owner saves a key and switches
Claude on in Things to check, and nothing while Pause all is on.
"""

import fcntl
import signal
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from catalogue import judge


class Stopped(BaseException):
    """The server asked the run to end (cron's time limit). Not an Exception, so nothing on the way takes it for a
    question that failed."""


def _stop(*_args):
    raise Stopped


class Command(BaseCommand):
    help = "Ask Claude about the Things to check rows the autopilot leaves, within the monthly limit."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Send nothing; list the rows and their evidence.")

    def handle(self, *args, dry_run=False, **options):
        if dry_run:
            return self.go(dry_run)
        folder = Path(settings.RIPRAPTOR_CACHE_DIR)
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / "judge.lock", "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return None   # a run is going already
            # The lock is ours, so a run still marked as going was stopped before it could say so.
            judge.interrupted("The server stopped the run")
            return self.go(dry_run)

    def go(self, dry_run):
        before = None
        try:
            if not dry_run:
                try:
                    before = signal.signal(signal.SIGTERM, _stop)
                except ValueError:
                    pass   # not the main thread (a test)
            result = judge.run(dry_run=dry_run, force=dry_run)
        except Stopped:
            judge.interrupted("The run was out of time")
            self.stdout.write("Claude: the run was out of time.")
            return None
        except Exception as error:
            # The page says so, rather than leave the owner waiting for a run that died.
            if not dry_run:
                judge.record_fault(error=error)
            raise
        finally:
            if before is not None:
                signal.signal(signal.SIGTERM, before)
        for line in result.lines:
            self.stdout.write(line)
        if result.asked or dry_run:
            self.stdout.write(f"Claude: asked {result.asked}, sorted {result.acted}, {result.suggested} suggested, "
                              f"{result.left} left, {judge.dollars(result.spent)} spent. {result.note}".strip())
        elif result.note and result.note not in ("Claude is off.", "Claude needs a key.", "Claude ran less than an hour ago.",
                                                 "Claude is looking already."):
            self.stdout.write(f"Claude: {result.note}")
        return None
