"""The hourly tidy in two parts, so shops are read beside all but the first (tidy_all --part)."""

import os
import signal
import time
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase

from .management.commands import tidy_all
from .models import Listing, Product
from .testing import make_game, make_listing, make_product, make_retailer, make_set


class PartsTests(TestCase):
    def setUp(self):
        cache.delete(tidy_all.LAST_KEY)
        cache.delete(tidy_all.PRODUCTS_KEY)
        self.addCleanup(cache.delete, tidy_all.PRODUCTS_KEY)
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

    def test_listings_are_judged_ahead_and_nothing_is_changed(self):
        from .management.commands import tidy_listings

        cache.delete(tidy_listings.Judged.KEY)
        self.addCleanup(cache.delete, tidy_listings.Judged.KEY)
        self.assertEqual(self.steps("--part", "ready"), [])
        self.assertIsNone(tidy_all.last_run())
        with mock.patch.object(tidy_listings, "fits") as fits:
            self.steps("--part", "products")
        fits.assert_not_called()

    def test_a_run_stopped_part_way_is_gone_on_with(self):
        """23 Dec 2026: stopped at 25 minutes each hour with nothing kept, it began again and never joined a duplicate."""
        from .management.commands import tidy_listings

        cache.delete(tidy_listings.Judged.KEY)
        self.addCleanup(cache.delete, tidy_listings.Judged.KEY)
        product = Listing.objects.get().product
        for number in range(4):
            make_listing(product, make_retailer(f"Shop {number}"), price="150.00")
        judged = []

        def slow(listing):
            if len(judged) == 3:
                os.kill(os.getpid(), signal.SIGTERM)
            judged.append(listing.pk)
            return True

        before = signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, before)
        with mock.patch.object(tidy_listings, "fits", side_effect=slow), \
                mock.patch.object(tidy_listings.Judged, "KEEP_EVERY", 0), self.assertRaises(SystemExit):
            self.steps("--part", "products")
        self.assertEqual(tidy_all.last_run()["stopped"], "tidy_listings")
        with mock.patch.object(tidy_listings, "fits", return_value=True) as fits:
            self.steps("--part", "products")
        self.assertEqual(fits.call_count, 2)       # the two not judged yet
        self.assertEqual(tidy_all.last_run()["stopped"], "")

    def test_a_mended_name_meets_its_duplicate_the_same_hour(self):
        product_set = Listing.objects.get().product.product_set
        advert = make_product(product_set, name="Shop Surging Sparks Booster Box UK Best Choice 2026", slug="advert",
                              product_type="booster_box")
        make_listing(advert, make_retailer("Quay Cards"), price="150.00")
        self.steps("--part", "products")
        self.assertEqual(Product.objects.filter(is_active=True).count(), 1)


class ProductsEveryThreeHoursTests(TestCase):
    """The products part keeps every shop read waiting, so it runs every three hours (the owner's log, 24 Dec 2026)."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_the_first_part_fails_until_three_hours_after_the_products_were_done(self):
        now = time.time()
        self.assertTrue(tidy_all.products_due(now))
        with mock.patch.object(tidy_all.Command, "tidy"):
            call_command("tidy_all", part="products", stdout=StringIO())
        self.assertFalse(tidy_all.products_due(now + 2 * 3600))
        self.assertTrue(tidy_all.products_due(now + 3 * 3600))
        with self.assertRaises(SystemExit) as ended, mock.patch.object(tidy_all, "call_command") as judged:
            call_command("tidy_all", part="ready", stdout=StringIO())
        self.assertEqual(ended.exception.code, tidy_all.NOT_DUE)
        judged.assert_not_called()

    def test_a_products_part_stopped_at_its_limit_is_due_again_the_next_hour(self):
        with mock.patch.object(tidy_all.Command, "tidy", side_effect=tidy_all.OutOfTime), self.assertRaises(SystemExit):
            call_command("tidy_all", part="products", stdout=StringIO())
        self.assertTrue(tidy_all.products_due())
