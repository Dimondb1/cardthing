"""The UK Sealed Fair-Price Index (catalogue/price_index.py). Cron runs it each morning: it chooses the basket by the
written rule when there is none, and publishes the month just ended when it is missing. --show prints a month's
figures without saving anything."""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from catalogue import price_index


class Command(BaseCommand):
    help = "Choose the Fair-Price Index basket if empty, and publish last month's report if it is missing."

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
            self.stdout.write(f"Published the Fair-Price Index for {last:%B %Y}: {top['index']}% of RRP, "
                              f"{top['fair']}% of days in stock at or below RRP, {top['products']} products.")
        elif report is not None:
            self.stdout.write(f"The Fair-Price Index for {last:%B %Y} is up already.")
        else:
            self.stdout.write(f"No Fair-Price Index for {last:%B %Y}: no basket product was recorded in it.")
