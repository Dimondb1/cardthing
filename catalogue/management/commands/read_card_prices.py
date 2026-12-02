"""
Read the card prices that are due (catalogue/card_prices.py): Cardmarket's sealed prices and each set's chase cards
once a morning or when Crawler settings' Read card prices now was tapped, and the chase cards' pictures still waiting,
each hour. Cron runs it every five minutes on its own lock; it says nothing when nothing is due.

    python manage.py read_card_prices          # what is due (what cron runs)
    python manage.py read_card_prices --now    # the prices and the pictures now, due or not
"""

from django.core.management.base import BaseCommand

from catalogue import card_prices


class Command(BaseCommand):
    help = "Read the card prices and chase card pictures that are due."

    def add_arguments(self, parser):
        parser.add_argument("--now", action="store_true", help="Read everything now, due or not.")

    def handle(self, *args, now=False, **options):
        for line in card_prices.run(force=now):
            self.stdout.write(line)
