"""The hourly tidy in two parts, so shops are read beside all but the first (tidy_all --part)."""

from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase

from .management.commands import tidy_all
from .testing import make_game, make_listing, make_product, make_retailer, make_set


class PartsTests(TestCase):
    def setUp(self):
        cache.delete(tidy_all.LAST_KEY)
        self.addCleanup(cache.delete, tidy_all.LAST_KEY)
        box = make_product(make_set(make_game()), name="Surging Sparks Booster Box", slug="box", product_type="booster_box")
        make_listing(box, make_retailer("Harbour Games"), price="140.00")

    def steps(self, *args):
        call_command("tidy_all", *args, stdout=(out := StringIO()))
        return [line[3:] for line in out.getvalue().splitlines() if line.startswith("== ")]

    def test_the_two_parts_are_the_whole_with_nothing_twice(self):
        products, rest = self.steps("--part", "products"), self.steps("--part", "rest")
        self.assertEqual(products + rest, self.steps())
        self.assertFalse(set(products) & set(rest))
        for name in ("tidy_listings", "merge_duplicates", "tidy_catalogue", "sets"):
            self.assertIn(name, products)          # what moves products waits for the reads
        for name in ("stock record", "price checks", "product accuracy", "catalogue quality", "page lists"):
            self.assertIn(name, rest)

    def test_its_figures_are_of_both_and_say_how_long_reads_waited(self):
        products = self.steps("--part", "products")
        waited = tidy_all.last_run()["seconds"]
        rest = self.steps("--part", "rest")
        kept = tidy_all.last_run()
        self.assertEqual([name for name, _seconds in kept["steps"]], products + rest)
        self.assertEqual(kept["locked"], waited)
