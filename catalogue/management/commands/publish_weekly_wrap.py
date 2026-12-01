"""Publish this week's price wrap (web/weekly.py). Cron runs it each Monday at 7:14; an update runs it with --first,
which puts up the first wrap only when there is none."""

from django.core.management.base import BaseCommand

from web import weekly


class Command(BaseCommand):
    help = "Publish the weekly price wrap for today, unless today's is out already."

    def add_arguments(self, parser):
        parser.add_argument("--first", action="store_true", help="Only when no wrap has been published yet.")

    def handle(self, *args, **options):
        wrap, made = weekly.publish(first=options["first"])
        if wrap is None:
            self.stdout.write("A weekly wrap is up already: the next is published on Monday.")
        elif made:
            counts = wrap.facts.get("counts", {})
            self.stdout.write(f"Published the weekly wrap for {wrap.published_on:%d %b %Y}: {counts.get('drops', 0)} "
                              f"price drops, {counts.get('lows', 0)} lows, {counts.get('restocks', 0)} restocks.")
        else:
            self.stdout.write(f"Today's weekly wrap ({wrap.published_on:%d %b %Y}) is up already.")
