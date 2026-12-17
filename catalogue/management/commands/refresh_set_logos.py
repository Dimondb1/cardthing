"""
Download each set's logo that is waiting, due a retry or due its weekly check, from approved sources only, one
source's pause apart (catalogue/set_logos.py). The nightly cron runs it; it never reads a shop.

    python manage.py refresh_set_logos [--limit N]
"""

from django.core.management.base import BaseCommand

from catalogue import set_logos


class Command(BaseCommand):
    help = "Download set logos that are waiting or due a check, from approved logo sources only."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=set_logos.PER_RUN, help="Downloads to make at most.")

    def handle(self, *args, limit=set_logos.PER_RUN, **options):
        set_logos.ensure_sources()
        counts = set_logos.refresh_due(limit=limit)
        self.stdout.write(
            f"Set logos: {counts['kept']} kept, {counts['same']} unchanged, {counts['failed']} failed, "
            f"{counts['refused']} not on an approved source, {counts['left']} left for the next run.")
