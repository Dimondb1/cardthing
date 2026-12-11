"""The read timetable: busy shops and the ones people look at are read on their own setting, quiet ones less often.

The owner, 11 Dec 2026, with shops 4 hours behind because a round of every shop needed far more reading than the hour
had: busy shops every 45 to 60 minutes, quiet ones less often, never less than every 3 hours.
"""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from catalogue import crawl, insights
from catalogue.models import (
    CrawlerSettings, DailyPageView, Listing, OutboundClick, ReadPriority, Retailer, WorkerState,
)
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set


class QuietShopTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        game = make_game()
        self.product = make_product(make_set(game))
        self.shop = self.make_shop("Quiet Cards")

    def make_shop(self, name, changed_hours_ago=10, **kwargs):
        """A shop with one listing whose price or stock last changed ``changed_hours_ago``."""
        kwargs.setdefault("source_type", Retailer.Source.SHOPIFY)
        shop = make_retailer(name, **kwargs)
        listing = make_listing(self.product, shop)
        Listing.objects.filter(pk=listing.pk).update(changed_at=self.now - timedelta(hours=changed_hours_ago))
        return shop

    def next_after_a_read(self, shop):
        shop.read_ok(self.now, 30)
        shop.refresh_from_db()
        return round((shop.next_read_at - self.now).total_seconds() / 60), shop.read_quiet

    def test_a_shop_with_no_change_and_no_interest_is_read_every_three_hours(self):
        self.assertTrue(self.shop.is_quiet(self.now))
        self.assertEqual(self.shop.read_minutes(self.now), (180, True))
        self.assertEqual(self.next_after_a_read(self.shop), (180, True))
        self.assertEqual(CrawlerSettings.current().quiet_read_every_minutes, 180)

    def test_a_change_in_the_last_six_hours_keeps_it_on_its_own_setting(self):
        busy = self.make_shop("Busy Cards", changed_hours_ago=5, read_every_minutes=45)
        self.assertFalse(busy.is_quiet(self.now))
        self.assertEqual(self.next_after_a_read(busy), (45, False))

    def test_a_change_found_makes_a_quiet_shop_busy_again(self):
        self.assertEqual(self.next_after_a_read(self.shop), (180, True))
        Listing.objects.filter(retailer=self.shop).update(changed_at=self.now)
        self.assertEqual(self.next_after_a_read(self.shop), (60, False))

    def test_people_going_to_the_shop_or_seeing_its_price_first_keep_it_busy(self):
        clicked = self.make_shop("Clicked Cards")
        OutboundClick.objects.create(product=self.product, retailer=clicked, created_at=self.now - timedelta(days=1))
        self.assertFalse(clicked.is_quiet(self.now))
        # A click from a script is not a person's.
        scripted = self.make_shop("Scripted Cards")
        OutboundClick.objects.create(product=self.product, retailer=scripted, suspect=True, created_at=self.now)
        self.assertTrue(scripted.is_quiet(self.now))
        # Older than two days counts for nothing.
        OutboundClick.objects.create(product=self.product, retailer=self.shop, created_at=self.now - timedelta(days=3))
        self.assertTrue(self.shop.is_quiet(self.now))
        # Shown first on a product page someone opened (DailyPageView LEAD, keyed "shop id:product slug").
        DailyPageView.objects.create(date=self.now.date(), kind=DailyPageView.Kind.LEAD,
                                     key=f"{self.shop.pk}:{self.product.slug}", hits=1)
        self.assertFalse(self.shop.is_quiet(self.now))

    def test_another_shops_lead_does_not_count(self):
        # Shop 1's key must not match shop 12's.
        other = Retailer.objects.create(pk=self.shop.pk * 10 + 2, name="Other Cards", slug="other-cards",
                                        website="https://other.example/", source_type=Retailer.Source.SHOPIFY)
        DailyPageView.objects.create(date=self.now.date(), kind=DailyPageView.Kind.LEAD,
                                     key=f"{other.pk}:{self.product.slug}", hits=1)
        self.assertTrue(self.shop.is_quiet(self.now))

    def test_high_priority_shops_marketplaces_and_new_shops_are_never_quiet(self):
        high = self.make_shop("High Cards", read_priority=ReadPriority.HIGH)
        ebay = self.make_shop("eBay", source_type=Retailer.Source.EBAY)
        amazon = self.make_shop("Amazon", source_type=Retailer.Source.AMAZON)
        new = make_retailer("New Cards", source_type=Retailer.Source.SHOPIFY)
        for shop in (high, ebay, amazon, new):
            self.assertFalse(shop.is_quiet(self.now), shop.name)
            self.assertEqual(shop.read_minutes(self.now), (60, False), shop.name)

    def test_the_setting_turns_it_off_and_never_makes_a_shop_read_more_often(self):
        controls = CrawlerSettings.load()
        controls.quiet_read_every_minutes = 0
        controls.save()
        self.assertEqual(self.next_after_a_read(self.shop), (60, False))
        # A quiet interval shorter than the shop's own setting changes nothing.
        controls.quiet_read_every_minutes = 30
        controls.save()
        self.assertEqual(self.next_after_a_read(self.shop), (60, False))
        controls.quiet_read_every_minutes = 240
        controls.save()
        self.assertEqual(self.next_after_a_read(self.shop), (240, True))
        self.assertIn("quiet shops every 240;", controls.summary())

    def test_a_drop_day_reads_quiet_shops_fast_too(self):
        WorkerState.objects.create(pk=1, fast_until=self.now + timedelta(hours=2), fast_minutes=15)
        self.assertEqual(self.next_after_a_read(self.shop), (15, False))

    def test_a_slow_shop_still_waits_three_times_its_read(self):
        self.shop.read_ok(self.now, 90 * 60)
        self.shop.refresh_from_db()
        self.assertEqual(self.shop.next_read_at, self.now + timedelta(minutes=270))

    def test_working_it_out_takes_a_handful_of_small_queries(self):
        # The settings, the drop day, then the shop's listings, a change, a click and a lead.
        with CaptureQueriesContext(connection) as ctx:
            self.shop.read_minutes(self.now)
        self.assertLessEqual(len(ctx.captured_queries), 6)

    def test_the_shop_report_says_it_is_quiet(self):
        self.shop.read_ok(self.now, 30)
        self.assertTrue(insights.reading_state(self.shop, self.now)
                        .startswith("Quiet: no recent change or interest, so read less often, next "))


class QuietLightTests(TestCase):
    """Crawl health judges each shop against its own timetable: a quiet shop read two hours ago is on time."""

    def setUp(self):
        self.now = timezone.now()
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))

    def shop(self, name, hours_ago, **kwargs):
        kwargs.setdefault("source_type", Retailer.Source.SHOPIFY)
        return make_retailer(name, last_ok_at=self.now - timedelta(hours=hours_ago),
                             next_read_at=self.now + timedelta(minutes=30), **kwargs)

    def test_quiet_shops_are_up_to_date_for_their_three_hours(self):
        self.shop("Quiet Recent", 2, read_quiet=True, last_read_seconds=60)
        self.shop("Quiet Late", 4, read_quiet=True)
        self.shop("Quiet Gone", 7, read_quiet=True)
        self.shop("Busy Late", 2, last_read_seconds=60)
        rows = {row["retailer"].name: row for row in crawl.shops(self.now)}
        self.assertEqual({name: (row["light"], row["why"], row["every"]) for name, row in rows.items()}, {
            "Quiet Recent": ("ok", "Read 2\xa0hours ago, a quiet shop", 180),
            "Quiet Late": ("late", "Read 4\xa0hours ago, a quiet shop", 180),
            "Quiet Gone": ("stopped", "Not read for 7\xa0hours", 180),
            "Busy Late": ("late", "Read 2\xa0hours ago", 60),
        })
        # The copyable log says so, and how much reading an hour the timetable needs: a quiet shop's minute-long
        # read a third of a minute, a busy one's a whole minute.
        WorkerState.objects.update_or_create(pk=1, defaults={"heartbeat_at": timezone.now()})
        page = self.client.get(reverse("crawl")).content.decode()
        self.assertIn("| 180 min (quiet) |", page)
        self.assertIn("on each shop's own timetable the shops need about 1 minutes of reading an hour; 3 quiet shops "
                      "are read every 180 minutes", page.replace("&#x27;", "'"))

    def test_the_verdict_counts_quiet_shops_as_on_time(self):
        WorkerState.objects.update_or_create(pk=1, defaults={"heartbeat_at": timezone.now()})
        self.shop("Quiet Recent", 2, read_quiet=True)
        self.shop("Busy Recent", 0.5)
        page = self.client.get(reverse("crawl")).content.decode()
        self.assertIn("<b>All shops up to date</b>Every shop was read on time: the 1 quiet one every 180 minutes, "
                      "the rest in the last hour.", page)
        self.assertIn("A quiet shop, with no recent change or interest, is read every 180 minutes and judged by that: "
                      "up to date until then, late until twice that.", page)
        controls = CrawlerSettings.load()
        controls.quiet_read_every_minutes = 0
        controls.save()
        self.assertNotIn("A quiet shop", self.client.get(reverse("crawl")).content.decode())

    def test_the_light_without_an_interval_is_the_hourly_one(self):
        shop = self.shop("Plain", 2)
        self.assertEqual(crawl.light_for(shop, self.now, False)[0], crawl.LATE)
        self.assertEqual(crawl.light_for(shop, self.now, False, 60)[0], crawl.LATE)
        self.assertEqual(crawl.light_for(shop, self.now, False, 180)[0], crawl.OK)


class RememberedSetWordsTests(TestCase):
    """The hourly duplicate checks read each set's other sets once a walk, not once for every pair of boxes."""

    def test_one_query_a_set_within_a_walk(self):
        from catalogue.management.commands.merge_duplicates import other_set_words, sets_remembered

        game = make_game()
        first = make_set(game)
        make_set(game, name="Surging Sparks", slug="surging-sparks", code="SSP")
        with CaptureQueriesContext(connection) as ctx:
            for _ in range(5):
                other_set_words(first, game.slug)
        self.assertEqual(len(ctx.captured_queries), 5)
        with CaptureQueriesContext(connection) as ctx, sets_remembered():
            words = [other_set_words(first, game.slug) for _ in range(5)]
        self.assertEqual(len(ctx.captured_queries), 1)
        self.assertIn("surging", words[0])
        # Forgotten when the walk ends: a set added after it is seen.
        make_set(game, name="Stellar Crown", slug="stellar-crown", code="SCR")
        with sets_remembered():
            self.assertIn("stellar", other_set_words(first, game.slug))

    def test_duplicate_pairs_reads_each_set_once(self):
        from catalogue.management.commands.merge_duplicates import duplicate_pairs
        from catalogue.models import Product

        game = make_game()
        product_set = make_set(game, name="Delta Reign", slug="delta-reign", code="DRI")
        make_set(game, name="Surging Sparks", slug="surging-sparks", code="SSP")
        # Names shops give the set's one box, paired only through its place in the set (box_key).
        for name in ("Delta Reign Booster Box", "Delta Reign Booster Display CDU", "Delta Reign Booster Box Stock "
                     "Clearance", "Delta Reign 36 Count Booster Box Sealed"):
            make_product(product_set, name=name, product_type=Product.Type.BOOSTER_BOX)

        def set_reads(walk):
            with CaptureQueriesContext(connection) as ctx:
                self.assertEqual(len(walk()), 6)
            return sum(1 for query in ctx.captured_queries if '"catalogue_productset"."code" AS "code"' in query["sql"])

        self.assertEqual(set_reads(duplicate_pairs), 1)
        self.assertEqual(set_reads(duplicate_pairs.__wrapped__), 3)   # as it was: once for each pair it compared
