"""
The background reader. systemd runs it as ripraptor-worker.service:

    python manage.py run_worker                  # for ever, RIPRAPTOR_WORKER_THREADS threads (6 unless set)
    python manage.py run_worker --max-threads 2  # this once; set RIPRAPTOR_WORKER_THREADS=2 in .env to keep it
    python manage.py run_worker --once           # one planning pass in this thread, then stop

See catalogue/worker.py for what it does and the README for how to stop and start it.
"""

import os
import sys

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from catalogue import server_health, worker, worklog


class Command(BaseCommand):
    help = "Read shops when their turn comes and check popular listings every ten minutes, all day."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Plan once, run every job due now in this thread, then stop.")
        parser.add_argument(
            "--max-threads", type=int, default=None,
            help="Jobs run at once (default RIPRAPTOR_WORKER_THREADS, which is 6 unless set).",
        )

    def handle(self, *args, once=False, max_threads=None, **options):
        if max_threads is None:
            max_threads = getattr(settings, "RIPRAPTOR_WORKER_THREADS", worker.THREADS)
        held = worker.hold_worker_lock()
        if held is None:
            raise CommandError("Another background reader is running.")
        # The lines worth reading are kept for the eBay health page's Log to copy (catalogue/worklog.py), from the
        # first to the last: the keeper comes off again when the reader stops.
        keeper = worklog.install()
        try:
            # Held to the service's MemoryMax: past three quarters of it the reader restarts itself between reads.
            # The processors measured every turn, for Crawler settings' hold (CrawlerSettings).
            reader = worker.Worker(threads=max_threads, warm=True, limit=worker.memory_limit(),
                                   sampler=server_health.Sampler(), meter=server_health.CpuMeter(),
                                   # In a process of its own, so what it takes goes back to the server when it ends.
                                   lists_command=None if once else [sys.executable, sys.argv[0], "warm_pages", "--due"])
            closed = reader.begin()
            if closed:
                self.stdout.write(f"Closed {closed} earlier runs that stopped before they finished.")
            if once:
                reader.run_once()
                self.stdout.write(f"{reader.jobs_done} jobs done.")
                return
            self.stdout.write(f"Background reader started with {reader.threads} threads.")
            worker.logger.info("Background reader started with %d threads", reader.threads)
            reader.run_forever()
        finally:
            worklog.remove(keeper)
            os.close(held)
