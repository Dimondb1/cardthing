"""The UK Sealed Fair-Price Index (catalogue/price_index.py). Cron runs it each morning, and an update runs it too: it
chooses the basket by the written rule when there is none, keeps the month just ended, then publishes this month so
far or brings it up to date. --show prints a month's figures without saving anything."""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from catalogue import price_index


class Command(BaseCommand):
    help = "Choose the Fair-Price Index basket if empty, keep last month and bring this month so far up to date."

    def add_arguments(self, parser):
        parser.add_argument("--show", metavar="YYYY-MM", help="Print a month's figures (to today) and save nothing.")

    def handle(self, *args, **options):
        if options["show"]:
            month = price_index.month_from(options["show"])
            if month is None:
                raise CommandError("Give the month as YYYY-MM.")
            facts = price_index.gather(month)
            top = facts["headline"]
            self.stdout.write(f"{options['show']}: {top['products']} products, {top['priced']} priced; index "
                              f"{top['index']}% of RRP, in stock at or below RRP {top['fair']}% of days, in stock "
                              f"{top['stock']}% of days; {facts['shops']} UK shops; days {facts['from']} to "
                              f"{facts['to']}.")
            return
        price_index.remember()   # the footer's link, after an update empties the cache
        chosen = price_index.choose_basket()
        if chosen:
            self.stdout.write(f"Chose the basket by the rule: {len(chosen)} products.")
        last = price_index.previous_month(price_index.month_of(timezone.localdate()))
        report, made = price_index.publish(last)
        if made:
            top = report.facts["headline"]
            self.stdout.write(f"Kept the Fair-Price Index for {last:%B %Y}: {top['index']}% of RRP, "
                              f"{top['fair']}% of days in stock at or below RRP, {top['products']} products.")
        elif report is not None:
            self.stdout.write(f"The Fair-Price Index for {last:%B %Y} is kept already.")
        else:
            self.stdout.write(f"No Fair-Price Index for {last:%B %Y}: no basket product was recorded in it.")
        report, first = price_index.publish_so_far()
        this = price_index.month_of(timezone.localdate())
        if report is None or not report.so_far:
            self.stdout.write(f"No Fair-Price Index for {this:%B %Y} so far: the basket has no day of stock in it yet.")
        else:
            top = report.facts["headline"]
            self.stdout.write(f"{'Published' if first else 'Brought up to date'} the Fair-Price Index for {this:%B %Y} "
                              f"so far, to {report.facts['to']}: {top['index']}% of RRP, {top['fair']}% of days in "
                              f"stock at or below RRP.")
