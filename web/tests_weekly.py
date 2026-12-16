"""The weekly price wrap (web/weekly.py): every Monday, what changed in UK prices over the week before, as a dated page
that stays up. The owner's brief, 1 Dec 2026: "add a weekly dated wrap page that links to that week's products ...
publish the weekly wrap every week on the same day ... and keep old weeks live on the site"."""

import json
import re
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from catalogue.models import DailyLowestPrice, Listing, Product, Restock, WeeklyWrap
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import weekly

A = Listing.Availability


def record(product, prices):
    """Daily lows for ``product``: ``prices`` is {days ago: price}."""
    today = timezone.localdate()
    DailyLowestPrice.objects.bulk_create([
        DailyLowestPrice(product=product, date=today - timedelta(days=ago), price=Decimal(str(price)))
        for ago, price in prices.items()])


class WrapCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game(name="Pokémon", slug="pokemon")
        self.sparks = make_set(self.game, name="Surging Sparks", slug="surging-sparks", code="SSP")
        self.harbour = make_retailer("Harbour Games")
        self.kestrel = make_retailer("Kestrel Cards")
        self.box = make_product(self.sparks, name="Surging Sparks Booster Box", slug="surging-sparks-booster-box",
                                product_type=Product.Type.BOOSTER_BOX)
        self.box_listing = make_listing(self.box, self.harbour, price="90.00")
        make_listing(self.box, self.kestrel, price="99.00")
        # £100 a week and more ago, £90 now: a price drop over the week.
        record(self.box, {ago: "100.00" for ago in range(8, 14)})

    def restock(self, product, retailer, days_ago, price="90.00", **kwargs):
        return Restock.objects.create(product=product, retailer=retailer, price=Decimal(price),
                                      at=timezone.now() - timedelta(days=days_ago), **kwargs)


class GatherTests(WrapCase):
    def test_a_price_drop_over_the_week_is_in_the_wrap(self):
        facts = weekly.gather()
        self.assertEqual(facts["counts"]["drops"], 1)
        (drop,) = facts["drops"]
        self.assertEqual(drop, {"pk": self.box.pk, "name": "Surging Sparks Booster Box", "was": "100.00",
                                "now": "90.00"})

    def test_a_price_that_did_not_move_is_not_a_drop(self):
        DailyLowestPrice.objects.all().delete()
        record(self.box, {ago: "90.00" for ago in range(8, 14)})
        self.assertEqual(weekly.gather()["drops"], [])

    def test_restocks_of_the_week_once_a_product_newest_first(self):
        tin = make_product(self.sparks, name="Surging Sparks Tin", slug="surging-sparks-tin",
                           product_type=Product.Type.TIN)
        make_listing(tin, self.kestrel, price="20.00")
        self.restock(self.box, self.harbour, 5)
        self.restock(self.box, self.kestrel, 2, price="99.00")
        self.restock(tin, self.kestrel, 3, price="20.00", delivery_known=False)
        self.restock(tin, self.kestrel, 9, price="20.00")            # the week before: left out
        facts = weekly.gather()
        self.assertEqual(facts["counts"]["restocks"], 2)
        self.assertEqual([(row["name"], row["shop"], row["price"], row["delivered"]) for row in facts["restocks"]],
                         [("Surging Sparks Booster Box", "Kestrel Cards", "99.00", True),
                          ("Surging Sparks Tin", "Kestrel Cards", "20.00", False)])

    def test_a_restock_of_a_hidden_product_or_listing_is_left_out(self):
        self.restock(self.box, self.harbour, 1, listing=self.box_listing)
        Listing.objects.filter(pk=self.box_listing.pk).update(sanity=Listing.Sanity.EXCLUDED)
        self.assertEqual(weekly.gather()["restocks"], [])

    def test_sets_out_this_week_and_due_next_week(self):
        today = timezone.localdate()
        self.sparks.release_date = today - timedelta(days=3)
        self.sparks.save()
        later = make_set(self.game, name="Ascended Heroes", slug="ascended-heroes", code="ASC",
                         release_date=today + timedelta(days=4))
        make_product(later, name="Ascended Heroes Elite Trainer Box", slug="ascended-heroes-etb")
        old = make_set(self.game, name="Stellar Crown", slug="stellar-crown", code="SCR",
                       release_date=today - timedelta(days=30))
        make_product(old, name="Stellar Crown Tin", slug="stellar-crown-tin", product_type=Product.Type.TIN)
        far = make_set(self.game, name="Far Future", slug="far-future", code="FAR",
                       release_date=today + timedelta(days=40))
        make_product(far, name="Far Future Booster Box", slug="far-future-box", product_type=Product.Type.BOOSTER_BOX)
        facts = weekly.gather()
        self.assertEqual([row["name"] for row in facts["out"]], ["Surging Sparks"])
        self.assertEqual([row["name"] for row in facts["coming"]], ["Ascended Heroes"])
        self.assertEqual(facts["coming"][0]["date"], (today + timedelta(days=4)).isoformat())

    def test_the_figures_are_the_sites_own_and_keep_as_json(self):
        facts = weekly.gather()
        self.assertEqual(facts["numbers"]["shops"], 2)
        self.assertEqual(facts["numbers"]["products"], 1)
        self.assertEqual(facts["end"], timezone.localdate().isoformat())
        self.assertEqual(facts["start"], (timezone.localdate() - timedelta(days=7)).isoformat())
        self.assertEqual(json.loads(json.dumps(facts)), facts)

    def test_a_section_shows_ten_and_counts_them_all(self):
        for number in range(12):
            product = make_product(self.sparks, name=f"Surging Sparks Pack {number}", slug=f"pack-{number}",
                                   product_type=Product.Type.BOOSTER_PACK)
            make_listing(product, self.harbour, price="4.00")
            self.restock(product, self.harbour, 1, price="4.00")
        facts = weekly.gather()
        self.assertEqual(facts["counts"]["restocks"], 12)
        self.assertEqual(len(facts["restocks"]), weekly.SHOWN)


class PublishTests(WrapCase):
    def test_publish_makes_todays_wrap_once(self):
        wrap, made = weekly.publish()
        self.assertTrue(made)
        self.assertEqual(wrap.published_on, timezone.localdate())
        again, made = weekly.publish()
        self.assertFalse(made)
        self.assertEqual(again, wrap)
        self.assertEqual(WeeklyWrap.objects.count(), 1)

    def test_first_publishes_only_when_there_is_none(self):
        wrap, made = weekly.publish(first=True)
        self.assertTrue(made)
        later = timezone.now() + timedelta(days=2)
        self.assertEqual(weekly.publish(now=later, first=True), (None, False))
        self.assertEqual(WeeklyWrap.objects.count(), 1)

    def test_a_week_later_is_a_new_wrap_and_the_old_one_stays(self):
        first, _ = weekly.publish()
        second, made = weekly.publish(now=timezone.now() + timedelta(days=7))
        self.assertTrue(made)
        self.assertEqual(WeeklyWrap.objects.count(), 2)
        self.assertEqual(self.client.get(first.get_absolute_url()).status_code, 200)

    def test_the_command(self):
        out = StringIO()
        call_command("publish_weekly_wrap", stdout=out)
        self.assertIn("Published the weekly wrap", out.getvalue())
        self.assertIn("1 price drops", out.getvalue())
        out = StringIO()
        call_command("publish_weekly_wrap", stdout=out)
        self.assertIn("is up already", out.getvalue())
        out = StringIO()
        call_command("publish_weekly_wrap", "--first", stdout=out)
        self.assertIn("next is published on Monday", out.getvalue())


class PageTests(WrapCase):
    def publish(self, days_ago=0):
        wrap, _ = weekly.publish(now=timezone.now() - timedelta(days=days_ago))
        return wrap

    def test_the_wrap_links_to_its_products_with_the_prices_of_its_week(self):
        self.restock(self.box, self.harbour, 1)
        wrap = self.publish()
        response = self.client.get(wrap.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        day = f"{wrap.published_on.day} {wrap.published_on:%B %Y}"
        self.assertContains(response, f'<h1 class="page-title">Weekly price wrap: {day}</h1>', html=True)
        self.assertContains(response, f"<title>UK TCG price wrap: week to {day}")
        self.assertContains(response, "1 product fell in price")
        self.assertContains(response, "1 came back in stock")
        self.assertContains(response, f'href="{self.box.get_absolute_url()}"')
        self.assertContains(response, "was £100.00")
        self.assertContains(response, "none reached its lowest price in 90 days")
        self.assertContains(response, "Biggest price drops")
        self.assertContains(response, "Back in stock")
        self.assertContains(response, "at 2 UK shops")

    def test_an_old_week_reads_as_it_was_published(self):
        wrap = self.publish()
        Listing.objects.filter(pk=self.box_listing.pk).update(price=Decimal("70.00"))
        Product.objects.filter(pk=self.box.pk).update(name="Surging Sparks Booster Box (36 packs)")
        response = self.client.get(wrap.get_absolute_url())
        self.assertContains(response, "£90.00")
        self.assertNotContains(response, "£70.00")
        self.assertContains(response, "Surging Sparks Booster Box<")

    def test_a_product_gone_since_keeps_its_name_without_a_link(self):
        wrap = self.publish()
        Product.objects.filter(pk=self.box.pk).update(is_active=False)
        response = self.client.get(wrap.get_absolute_url())
        self.assertContains(response, "Surging Sparks Booster Box")
        self.assertNotContains(response, f'href="{self.box.get_absolute_url()}"')

    def test_the_wraps_link_to_each_other_and_the_list(self):
        older = self.publish(days_ago=7)
        newer = self.publish()
        response = self.client.get(older.get_absolute_url())
        self.assertContains(response, f'href="{newer.get_absolute_url()}" rel="next"')
        self.assertNotContains(response, 'rel="prev"')
        response = self.client.get(newer.get_absolute_url())
        self.assertContains(response, f'href="{older.get_absolute_url()}" rel="prev"')
        self.assertContains(response, f'href="{reverse("web:weekly")}"')
        self.assertContains(response, f'href="{reverse("web:deals")}"')

    def test_its_data_is_a_dated_article(self):
        wrap = self.publish()
        html = self.client.get(wrap.get_absolute_url()).content.decode()
        blocks = [json.loads(block) for block in
                  re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)]
        data = [item for block in blocks for item in (block if isinstance(block, list) else [block])]
        (article,) = [item for item in data if item.get("@type") == "Article"]
        self.assertEqual(article["datePublished"], wrap.published_at.isoformat())
        self.assertTrue(article["headline"].startswith("Weekly price wrap: "))
        self.assertEqual(article["mainEntityOfPage"], f"http://testserver{wrap.get_absolute_url()}")
        self.assertIn(f'<link rel="canonical" href="http://testserver{wrap.get_absolute_url()}">', html)

    def test_the_list_of_wraps_newest_first(self):
        older = self.publish(days_ago=7)
        newer = self.publish()
        response = self.client.get(reverse("web:weekly"))
        html = response.content.decode()
        self.assertContains(response, '<h1 class="page-title">Weekly price wraps</h1>', html=True)
        self.assertLess(html.index(newer.get_absolute_url()), html.index(older.get_absolute_url()))
        self.assertContains(response, "fell in price")

    def test_a_count_that_reached_the_most_a_wrap_counts_is_over_a_thousand(self):
        # A test of the site, 15 Dec 2026: "Weekly wrap Every Monday includes Tuesday 1 Dec, 1,000 products moved cap
        # looks fake, explain or fix."
        from django.test import RequestFactory

        from web import weekly_views

        request = RequestFactory().get("/weekly/")
        self.assertEqual(weekly_views.counted(request, "weekly.count.drops", 1000), "over 1,000 products fell in price")
        self.assertEqual(weekly_views.counted(request, "weekly.count.drops", 999), "999 products fell in price")
        self.assertEqual(weekly_views.counted(request, "weekly.count.lows", 1), "1 reached its lowest price in 90 days")
        self.assertEqual(weekly_views.counted(request, "weekly.count.restocks", 0), "none came back in stock")

    def test_a_wrap_not_published_on_a_monday_says_so_in_the_list(self):
        from datetime import date

        from catalogue.models import WeeklyWrap

        WeeklyWrap.objects.create(published_on=date(2026, 12, 1), facts={"counts": {}})   # a Tuesday: the first wrap
        WeeklyWrap.objects.create(published_on=date(2026, 12, 7), facts={"counts": {}})
        html = self.client.get("/weekly/").content.decode()
        self.assertEqual(html.count("Published on a Tuesday, not a Monday."), 1)
        self.assertNotIn("Published on a Monday", html)

    def test_no_wraps_yet(self):
        response = self.client.get(reverse("web:weekly"))
        self.assertContains(response, "The first weekly wrap is published on Monday.")

    def test_a_date_without_a_wrap_or_not_a_date_is_not_found(self):
        self.publish()
        for day in ("2020-01-06", "2026-13-01", "monday", "2026-1-5"):
            with self.subTest(day=day):
                self.assertEqual(self.client.get(f"/weekly/{day}/").status_code, 404)

    def test_the_footer_links_to_the_wraps(self):
        self.assertContains(self.client.get(reverse("web:about")), f'href="{reverse("web:weekly")}"')

    def test_a_wrap_page_costs_the_same_queries_however_many_rows(self):
        wrap = self.publish()
        self.client.get(wrap.get_absolute_url())
        with CaptureQueriesContext(connection) as few:
            self.client.get(wrap.get_absolute_url())
        for number in range(8):
            product = make_product(self.sparks, name=f"Surging Sparks Pack {number}", slug=f"pack-{number}",
                                   product_type=Product.Type.BOOSTER_PACK)
            make_listing(product, self.harbour, price="4.00")
            self.restock(product, self.harbour, 1, price="4.00")
        WeeklyWrap.objects.all().delete()
        wrap = self.publish()
        cache.clear()
        self.client.get(wrap.get_absolute_url())
        with CaptureQueriesContext(connection) as many:
            self.client.get(wrap.get_absolute_url())
        self.assertEqual(len(many), len(few))
        self.assertContains(self.client.get(wrap.get_absolute_url()), "Surging Sparks Pack 7")

    def test_the_list_costs_the_same_queries_however_many_wraps(self):
        self.publish(days_ago=7)
        self.client.get(reverse("web:weekly"))
        with CaptureQueriesContext(connection) as few:
            self.client.get(reverse("web:weekly"))
        for weeks in range(2, 6):
            self.publish(days_ago=7 * weeks)
        with CaptureQueriesContext(connection) as many:
            self.client.get(reverse("web:weekly"))
        self.assertEqual(len(many), len(few))


class SitemapTests(WrapCase):
    def test_the_wraps_are_in_the_sitemap_dated(self):
        self.assertNotIn("/weekly/", self.client.get("/sitemap.xml").content.decode())
        wrap, _ = weekly.publish()
        sitemap = self.client.get("/sitemap.xml").content.decode()
        self.assertIn("<loc>http://testserver/weekly/</loc>", sitemap)
        self.assertIn(f"<loc>http://testserver{wrap.get_absolute_url()}</loc><lastmod>"
                      f"{wrap.published_at.astimezone(timezone.get_current_timezone()):%Y-%m-%d}", sitemap)


class ScheduleTests(TestCase):
    def test_cron_publishes_a_wrap_every_monday(self):
        root = Path(settings.BASE_DIR) / "deploy"
        for name in ("crontab", "install.sh"):
            with self.subTest(file=name):
                lines = [line for line in (root / name).read_text().splitlines()
                         if "manage.py publish_weekly_wrap >>" in line]
                self.assertEqual(len(lines), 1)
                self.assertTrue(lines[0].startswith("14 7 * * 1 "))
        self.assertIn("manage.py publish_weekly_wrap --first", (root / "install.sh").read_text())
