"""
Download Cardmarket's sealed product catalogue and today's price guide, and the ECB's euro to pound rate, and
keep them (catalogue/cardmarket.py), with each set's chase cards; then the Pokémon chase cards' pictures
(catalogue/card_pictures.py). The reader runs it each morning and from Crawler settings (worker.keep_cards).

    python manage.py import_cardmarket                 # every game Cardmarket has (what cron runs daily)
    python manage.py import_cardmarket --game pokemon  # one game
"""

from django.core.management.base import BaseCommand

from catalogue import card_pictures, cardmarket


class Command(BaseCommand):
    help = "Download Cardmarket's sealed catalogue and price guide, and the ECB rate."

    def add_arguments(self, parser):
        parser.add_argument("--game", action="append", choices=sorted(cardmarket.GAMES),
                            help="Only this game (may be given more than once).")

    def handle(self, *args, game=None, **options):
        rate, done, errors = cardmarket.run(game)
        if rate is not None:
            self.stdout.write(f"Rate for {rate.date}: £{rate.gbp_per_eur} to €1.")
        for row in done:
            self.stdout.write(f"{row.game}: {row.products} sealed products ({row.new} new), {row.prices} prices for {row.day}.")
        for error in errors:
            self.stdout.write(f"Not read: {error}")
        if game is None or "pokemon" in game:
            try:
                pictures = card_pictures.run()
            except Exception as exc:  # noqa: BLE001 - the prices are kept whatever happens to the pictures
                cardmarket.logger.exception("Chase card pictures failed")
                pictures = None
                self.stdout.write(f"Chase card pictures not read: {exc.__class__.__name__}")
            if pictures is not None:
                for error in pictures.errors[:3]:
                    self.stdout.write(f"Not read: {error}")
                self.stdout.write(pictures.line())
        sets = sum(row.top_sets or 0 for row in done)
        self.stdout.write(f"Done: {len(done)} games read, {sum(row.prices for row in done):,} sealed prices, chase cards "
                          f"for {sets} sets.")
