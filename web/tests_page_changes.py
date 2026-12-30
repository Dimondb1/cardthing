"""A game's page of one kind is built again by the jobs only when what it shows has changed (web/page_changes.py). The
owner, 30 Dec 2026: "lets make the background jobs lighter"."""

import time
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.core.management.base import BaseCommand
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

import manage
from catalogue.models import Listing, Product, SiteLook
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import listcache, page_changes, pagecache, warming

BOXES, PACKS = "/games/pokemon/booster-boxes/", "/games/pokemon/booster-packs/"
EVERY = "/games/pokemon/all-products/"
BESIDE = page_changes.beside      # the tests stand in for it (setUp)


@override_settings(ALLOWED_HOSTS=["ripraptor.com", "testserver"], RIPRAPTOR_SITE_URL="https://ripraptor.com",
                   RIPRAPTOR_PAGE_CACHE_SECONDS=600, RIPRAPTOR_PAGE_REFRESH_BEHIND=True,
                   RIPRAPTOR_PAGE_UNCHANGED_SECONDS=1800)
class PageChangesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        row = SiteLook.load()
        row.feed_home, row.compact = False, True   # the look the live site is in
        row.save()
        self.game = make_game()
        base = make_set(self.game)
        self.shop = make_retailer("Harbour Games")
        other = make_retailer("Quay Cards")
        self.listings = {}
        for kind, name in (("booster_box", "Booster Box"), ("booster_pack", "Booster Pack")):
            for index in range(4):
                product = make_product(base, name=f"Surging Sparks {name} {index}", product_type=kind)
                self.listings[kind, index] = make_listing(product, self.shop, price=Decimal("100.00") + index)
                make_listing(product, other, price=Decimal("150.00") + index)
        self.now = time.time()
        clock = mock.patch("web.pagecache.time.time", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        # The deals beside the lists stay as they are but in the test of them: any price here would be one.
        self.beside = self.enterContext(mock.patch.object(page_changes, "beside", return_value=("a top deal",)))
        warming.warm_pages()

    def run_later(self, seconds=600):
        """The addresses of the pages of one kind the jobs build ``seconds`` on."""
        self.now += seconds
        took = warming.warm_pages()
        return {name[6:] for name in took if name[6:] in pagecache.type_paths()}

    def reprice(self, listing, price):
        Listing.objects.filter(pk=listing.pk).update(
            price=price, delivered_price=Decimal(price) + listing.delivery_cost, changed_at=timezone.now())

    def page(self, url):
        return self.client.get(url, HTTP_HOST="ripraptor.com", secure=True)

    def test_a_page_with_nothing_new_is_kept_on_and_still_served(self):
        self.assertLessEqual({BOXES, PACKS, EVERY}, set(pagecache.type_paths()))
        self.assertEqual(self.run_later(), set())
        self.assertFalse(pagecache.due(BOXES))
        self.now += 700       # past what the first copy would have lasted
        self.assertEqual(self.page(BOXES)[pagecache.HEADER], "cached")

    def test_a_changed_price_builds_the_pages_that_show_it_and_no_others(self):
        self.reprice(self.listings["booster_box", 0], "61.00")
        self.assertEqual(self.run_later(), {BOXES, EVERY})
        page = self.page(BOXES)
        self.assertEqual(page[pagecache.HEADER], "cached")
        self.assertContains(page, "£61.00")
        self.assertEqual(self.run_later(), set())

    def test_the_figures_a_page_shares_with_others_are_worked_out_again_with_it(self):
        """They are kept ten minutes: an old count must not go onto a page then kept for half an hour."""
        cache.set(pagecache.key_for(f"game-shared/tabs{BOXES}"), {"in_stock": 7654, "pre_orders": 0, "out_of_stock": 0}, 6000)
        self.reprice(self.listings["booster_box", 0], "61.00")
        self.run_later()
        self.assertNotContains(self.page(BOXES), "7654")
        self.assertNotContains(self.page(BOXES), "7,654")

    def test_stock_a_price_past_the_stale_rule_and_a_product_taken_off_each_count_as_a_change(self):
        box, pack = self.listings["booster_box", 1], self.listings["booster_pack", 1]
        Listing.objects.filter(pk=box.pk).update(availability="out_of_stock", changed_at=timezone.now())
        self.assertEqual(self.run_later(), {BOXES, EVERY})
        Listing.objects.filter(pk=pack.pk).update(last_checked=timezone.now() - timezone.timedelta(days=30))
        self.assertEqual(self.run_later(), {PACKS, EVERY})
        # The tiles over every list say how many products each kind has, so a product gone changes them all.
        Product.objects.filter(pk=box.product_id).update(is_active=False)
        self.assertLessEqual({BOXES, PACKS, EVERY}, self.run_later())

    def test_an_unchanged_page_is_built_again_after_half_an_hour(self):
        self.assertEqual([self.run_later() for _ in range(2)], [set(), set()])
        self.assertLessEqual({BOXES, PACKS, EVERY}, self.run_later())
        self.assertEqual(self.run_later(), set())

    def test_the_owners_edit_builds_them_all_again_in_a_run_of_edits_too(self):
        listcache.mark_stale(hard=True)
        self.assertLessEqual({BOXES, PACKS, EVERY}, self.run_later(1))
        with override_settings(RIPRAPTOR_HARD_CLEAR_SECONDS=300):
            listcache.mark_stale(hard=True)       # one of a run: the copies are served meanwhile, then built again
        self.assertEqual(self.page(BOXES)[pagecache.HEADER], "cached")
        self.assertLessEqual({BOXES, PACKS, EVERY}, self.run_later())

    def test_a_price_beside_the_list_counts(self):
        self.beside.return_value = ("another top deal",)
        self.assertLessEqual({BOXES, PACKS, EVERY}, self.run_later())

    def test_what_stands_beside_a_list_names_the_deals_and_their_prices(self):
        before = BESIDE(self.game.pk)
        self.assertEqual(before[0][2], Decimal("100.00"))
        # A smaller saving, so another product leads (a bigger one would be too cheap to believe, and no deal).
        self.reprice(Listing.objects.get(product_id=before[0][0], retailer=self.shop), "120.00")
        warming.warm_pages(fresh=True)
        after = BESIDE(self.game.pk)
        self.assertNotEqual(after[0], before[0])
        self.assertEqual(after[0][2], Listing.objects.get(product_id=after[0][0], retailer=self.shop).price)

    @override_settings(RIPRAPTOR_PAGE_UNCHANGED_SECONDS=0)
    def test_nought_builds_every_page_every_time(self):
        self.assertLessEqual({BOXES, PACKS, EVERY}, self.run_later())

    def test_a_copy_built_behind_a_visitor_is_built_again_by_the_jobs(self):
        """It carries no mark, so nothing says what it showed."""
        host, scheme = pagecache.warm_host()
        key = pagecache.page_key(BOXES, host, scheme)
        cache.set(key, {name: value for name, value in cache.get(key).items() if name != "mark"}, 6000)
        self.assertEqual(self.run_later(), {BOXES})

    def test_marks_take_two_queries_however_many_pages(self):
        pagecache.type_pages_kept()
        with self.assertNumQueries(2):
            self.assertEqual(set(page_changes.marks()), set(pagecache.type_paths()))

    def test_tiles_counted_once_for_a_run_are_the_same_as_counted_for_each_page(self):
        pagecache.warm(PACKS)
        alone = self.page(PACKS).content.count(b"compact-tile")
        shared = {}
        for path in (BOXES, PACKS):
            pagecache.warm(path, shared=shared)
        self.assertEqual(list(shared), [("kinds", self.game.pk)])
        self.assertEqual(self.page(PACKS).content.count(b"compact-tile"), alone)


class SkipChecksTests(SimpleTestCase):
    def test_a_scheduled_job_starts_without_djangos_checks_and_any_other_with_them(self):
        before = BaseCommand.requires_system_checks
        with mock.patch.object(BaseCommand, "requires_system_checks", before):
            for environ in ({}, {"RIPRAPTOR_NICE": ""}):
                self.assertFalse(manage.skip_checks(environ))
                self.assertEqual(BaseCommand.requires_system_checks, before)
            for nice in ("0", "10"):      # the hourly tidy's own setting, and every other job's
                self.assertTrue(manage.skip_checks({"RIPRAPTOR_NICE": nice}))
                self.assertEqual(BaseCommand.requires_system_checks, [])
        self.assertEqual(before, "__all__")
