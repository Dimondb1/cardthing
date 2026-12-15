import fcntl
import os
import time
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from catalogue import crawl
from catalogue.crawl import http_status
from catalogue.importers import close_abandoned_runs, run_import
from catalogue.models import Retailer, WorkerState

# The run on the hour also reads a shop whose next read falls within a quarter of an hour of the run's
# start. Next reads are counted from the start of the run before, and a run can start a few minutes late
# (Python starting, or the stock watch holding the lock for up to nine and a half minutes), so without it a
# shop read every 60 minutes would be read every other hour. It never shortens a wait after errors.
DUE_SLACK = timedelta(minutes=15)

# How often a run asking for the import lock itself (--lock) tries again.
LOCK_POLL_SECONDS = 2.0

__all__ = ["Command", "DUE_SLACK", "http_status"]


def take_import_lock(seconds, path=None, sleep=time.sleep, clock=time.monotonic):
    """The import lock's open file once this process holds it, or None when it is still held after ``seconds``. It asks
    again every LOCK_POLL_SECONDS rather than waiting in flock: the background reader sees a command waiting in flock
    and starts no read until it has had its turn (worker.ImportLock)."""
    from catalogue import worker

    fd = os.open(path or worker.IMPORT_LOCK, os.O_RDONLY | os.O_CREAT, 0o644)
    until = clock() + max(0, seconds)
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            if clock() >= until:
                os.close(fd)
                return None
            sleep(LOCK_POLL_SECONDS)


class Command(BaseCommand):
    help = (
        "Fetch current prices from every retailer with a price source, or one "
        "retailer by slug. With --due, only the shops whose next read has come. Run from cron every hour."
    )

    def add_arguments(self, parser):
        parser.add_argument("retailer", nargs="?", help="Retailer slug. Default: all.")
        parser.add_argument("--feed", help="Local CSV file to import instead of fetching.")
        parser.add_argument(
            "--due", action="store_true",
            help="Read only the shops whose next read has come, skipping paused shops and shops waiting after errors.",
        )
        parser.add_argument(
            "--if-worker-dead", type=int, metavar="MINUTES",
            help="Do nothing when the background reader's heartbeat is younger than this: it reads the shops itself.",
        )
        parser.add_argument(
            "--lock", type=int, metavar="SECONDS",
            help="Take the import lock before reading, waiting up to this long for it. Asked for only once the run "
                 "knows it has shops to read: cron's hourly run used to wait for the lock in flock before it looked "
                 "whether the background reader was alive, and the reader, seeing a command waiting, started no read "
                 "until every read in flight had ended, each hour, for a run that then did nothing.",
        )

    def handle(self, *args, retailer=None, feed=None, due=False, if_worker_dead=None, lock=None, **options):
        if if_worker_dead is not None and WorkerState.beating_within(if_worker_dead):
            self.stdout.write("The background reader is running, so it reads the shops instead.")
            return
        held = None
        if lock is not None:
            held = take_import_lock(lock)
            if held is None:
                self.stdout.write(f"Another command still held the import lock after {lock} seconds, so nothing was read.")
                return
        try:
            self.read_shops(retailer, feed, due)
        finally:
            if held is not None:
                fcntl.flock(held, fcntl.LOCK_UN)
                os.close(held)

    def read_shops(self, retailer, feed, due):
        retailers = Retailer.objects.filter(is_active=True).exclude(
            source_type=Retailer.Source.MANUAL
        )
        if retailer:
            # One shop by name is read now, whatever its schedule says.
            retailers = Retailer.objects.filter(slug=retailer)
            if not retailers.exists():
                raise CommandError(f"No retailer with slug '{retailer}'.")
            due = False
        if not retailers.exists():
            self.stdout.write("No retailers have a price source. Set one in admin.")
            return
        # Runs a deploy, a timeout or a crash cut short would otherwise show as running for ever. Closing
        # them reads nothing, so it is done even while Pause all is on, when a hung shop is most likely.
        closed = close_abandoned_runs()
        if closed:
            self.stdout.write(f"Closed {closed} earlier runs that stopped before they finished.")
        if due and crawl.all_paused():
            # The owner tapped Pause all on the Crawl health page. A shop named by hand is still read.
            self.say_paused()
            return
        if due:
            self.read_due(feed)
        else:
            # Marketplaces first: they have a daily allowance and take minutes, while one big shop
            # can take most of an hour. Then shops by name.
            first = (Retailer.Source.EBAY, Retailer.Source.AMAZON)
            ordered = sorted(retailers, key=lambda r: (r.source_type not in first, r.name.lower()))
            for item in ordered:
                self.read(item, feed)
        # Each read cleared the cached page lists; build them now rather than on a visitor's request.
        from web.warming import warm_quietly

        warm_quietly()

    def read_due(self, feed):
        """Read each due shop once, asking again after every read so a shop that comes due meanwhile is read too."""
        started = timezone.now()
        read = set()
        while True:
            if crawl.all_paused():
                # Pause all tapped while this run was reading: the shops still waiting are left for later.
                self.say_paused()
                return
            now = timezone.now()
            item = Retailer.due(now, next_by=max(now, started + DUE_SLACK)).exclude(pk__in=read).first()
            if item is None:
                break
            read.add(item.pk)
            # Stamped before the fetch: a read that crashes or hangs cannot be retried in a loop.
            item.next_read_at = started + timedelta(minutes=item.read_every_minutes)
            item.save(update_fields=["next_read_at"])
            began = timezone.now()
            try:
                self.read(item, feed, since=started)
            except Exception as exc:
                # One shop's read going wrong in a way nobody foresaw must not stop the others, nor the tidy
                # that follows on the cron line. It counts as a failed read, so the shop backs off.
                self.read_crashed(item, began, exc)
        if not read:
            self.stdout.write("No shops are due.")

    def say_paused(self):
        self.stdout.write("Reading is paused for every shop. Resume all on the Crawl health page starts it again.")

    def read_crashed(self, item, began, exc):
        self.stderr.write(crawl.crash_read(item, began, exc))

    def read(self, item, feed, since=None):
        began = timezone.now()
        started = time.monotonic()
        run = run_import(item, feed_path=feed)
        seconds = time.monotonic() - started
        if not crawl.finish_read(item, run, began, seconds, since=since):
            self.stderr.write(f"{item}: {run.error}")
            return
        line = f"{item}: {run.offers_found} offers, {run.listings_updated} listings updated"
        line += f" in {int(seconds)}s"
        if run.unmatched:
            line += f", {run.unmatched.count(chr(10)) + 1} unmatched (see admin)"
        self.stdout.write(line)
