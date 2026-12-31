"""What search engines are told: the sitemap's pages and dates, and the answers at a removed product's address."""

import re
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from catalogue import pricing, sanity
from catalogue.housekeeping import prune_removed
from catalogue.models import (
    DailyLowestPrice, Listing, PreorderOpen, Product, ProductAlias, ProductSet, RemovedProduct, StockAlert,
)
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web.sitemaps import RECENT_DAYS, ProductSitemap, SetSitemap
from content.registry import OWNERS_SLOGAN

IN_STOCK, PREORDER, OUT = Listing.Availability.IN_STOCK, Listing.Availability.PREORDER, Listing.Availability.OUT_OF_STOCK


def sitemap_entries(client):
    """{location path: lastmod date string or None} from /sitemap.xml."""
    body = client.get("/sitemap.xml").content.decode()
    entries = {}
    for block in re.findall(r"<url>(.*?)</url>", body, re.S):
        loc = re.search(r"<loc>http://testserver([^<]*)</loc>", block).group(1)
        mod = re.search(r"<lastmod>([^<]*)</lastmod>", block)
        entries[loc] = mod.group(1) if mod else None
    return entries


def day(moment):
    return timezone.localtime(moment).date().isoformat()


IN_SEASON, OUT_OF_SEASON = date(2026, 11, 25), date(2026, 6, 1)   # Black Friday's season (web/black_friday.py)


class SitemapTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.game = make_game()
        cls.set = make_set(cls.game, release_date=timezone.localdate() - timedelta(days=200))
        cls.shop = make_retailer("Harbour Games")
        cls.other_shop = make_retailer("Northgate Cards")
        today = timezone.localdate()

        def product(name, **kwargs):
            return make_product(cls.set, name=name, slug=name.lower().replace(" ", "-"), **kwargs)

        cls.in_stock = product("In Stock Box")
        make_listing(cls.in_stock, cls.shop)
        cls.preorder = product("Preorder Box")
        make_listing(cls.preorder, cls.shop, availability=PREORDER)
        cls.coming = product("Coming Box", release_date=today + timedelta(days=20))
        cls.later_set = make_set(cls.game, name="Later Set", slug="later-set", release_date=today + timedelta(days=40))
        cls.in_later_set = make_product(cls.later_set, name="Later Set Booster Box", slug="later-box")
        cls.recently_sold_out = product("Recently Sold Out Box")
        make_listing(cls.recently_sold_out, cls.shop, availability=OUT)
        DailyLowestPrice.objects.create(product=cls.recently_sold_out, date=today - timedelta(days=RECENT_DAYS - 1),
                                        price="50.00")
        cls.long_gone = product("Long Gone Box")
        make_listing(cls.long_gone, cls.shop, availability=OUT)
        DailyLowestPrice.objects.create(product=cls.long_gone, date=today - timedelta(days=RECENT_DAYS + 1), price="50.00")
        cls.never_priced = product("Never Priced Box")
        make_listing(cls.never_priced, cls.shop, availability=OUT)
        cls.unlisted = product("Unlisted Box")
        cls.stale = product("Stale Box")
        make_listing(cls.stale, cls.shop, hours_ago=200)
        cls.kept_out = product("Kept Out Box")
        make_listing(cls.kept_out, cls.shop, sanity=Listing.Sanity.EXCLUDED)
        cls.hidden = product("Hidden Box", is_active=False)
        make_listing(cls.hidden, cls.shop)
        cls.hidden_listing = product("Hidden Listing Box")
        make_listing(cls.hidden_listing, cls.shop, is_active=False)
        # Sets edited before their edits were recorded.
        ProductSet.objects.update(updated_at=None)

    def setUp(self):
        cache.clear()

    def test_lists_products_worth_indexing_and_leaves_out_the_long_tail(self):
        entries = sitemap_entries(self.client)
        listed = {p.slug for p in Product.objects.all() if p.get_absolute_url() in entries}
        self.assertEqual(listed, {"in-stock-box", "preorder-box", "coming-box", "later-box", "recently-sold-out-box"})
        # The games, sets and fixed pages stay.
        for url in (self.game.get_absolute_url(), self.set.get_absolute_url(), self.later_set.get_absolute_url(),
                    "/", "/deals/", "/terms/"):
            self.assertIn(url, entries)

    def test_a_page_left_out_stays_reachable_and_indexable(self):
        url = self.never_priced.get_absolute_url()
        self.assertNotIn(url, sitemap_entries(self.client))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "noindex")
        # Its set page's out of stock tab links it, so a crawler still finds it.
        self.assertContains(self.client.get(self.set.get_absolute_url()), "?tab=out-of-stock")
        self.assertContains(self.client.get(self.set.get_absolute_url(), {"tab": "out-of-stock"}), url)

    def test_no_changefreq_or_priority(self):
        body = self.client.get("/sitemap.xml").content.decode()
        self.assertNotIn("<changefreq>", body)
        self.assertNotIn("<priority>", body)

    def test_lastmod_is_the_last_shown_change_not_the_last_check(self):
        now = timezone.now()
        Product.objects.filter(pk=self.in_stock.pk).update(updated_at=now - timedelta(days=40))
        listing = self.in_stock.listings.get()
        Listing.objects.filter(pk=listing.pk).update(changed_at=now - timedelta(days=12))
        url = self.in_stock.get_absolute_url()
        self.assertEqual(sitemap_entries(self.client)[url], day(now - timedelta(days=12)))

        # A check that finds the same price and stock moves nothing.
        listing.refresh_from_db()
        pricing.record_check(listing, price=listing.price, delivery_cost=listing.delivery_cost, availability=IN_STOCK)
        self.assertEqual(sitemap_entries(self.client)[url], day(now - timedelta(days=12)))

        # A new price does.
        listing.refresh_from_db()
        checked = now - timedelta(days=2)
        pricing.record_check(listing, price=Decimal("44.00"), delivery_cost=listing.delivery_cost,
                             availability=IN_STOCK, checked_at=checked)
        self.assertEqual(sitemap_entries(self.client)[url], day(checked))

    def test_lastmod_follows_the_products_own_edits_and_not_a_hidden_listings_checks(self):
        now = timezone.now()
        Product.objects.filter(pk=self.recently_sold_out.pk).update(updated_at=now - timedelta(days=9))
        self.recently_sold_out.listings.update(changed_at=now - timedelta(days=20))
        hidden = make_listing(self.recently_sold_out, self.other_shop, is_active=False)
        # A hidden listing's new price and stock are not on the page, so they are not a change.
        pricing.record_check(hidden, price=Decimal("41.00"), delivery_cost=Decimal("0.00"), availability=OUT)
        pricing.record_check(hidden, price=Decimal("0"), delivery_cost=None, availability=OUT)
        hidden.refresh_from_db()
        self.assertEqual((hidden.price, hidden.changed_at), (Decimal("41.00"), None))
        self.assertEqual(sitemap_entries(self.client)[self.recently_sold_out.get_absolute_url()],
                         day(now - timedelta(days=9)))

    def test_lastmod_falls_back_to_a_restock_before_changes_were_recorded(self):
        now = timezone.now()
        Product.objects.filter(pk=self.in_stock.pk).update(updated_at=now - timedelta(days=40))
        self.in_stock.listings.update(changed_at=None, back_in_stock_at=now - timedelta(days=6))
        item = next(p for p in ProductSitemap().items() if p.pk == self.in_stock.pk)
        self.assertEqual(ProductSitemap().lastmod(item), now - timedelta(days=6))

    def test_a_set_changes_when_one_of_its_products_does(self):
        now = timezone.now()
        Product.objects.filter(product_set=self.set).update(updated_at=now - timedelta(days=50))
        Listing.objects.filter(product__product_set=self.set).update(changed_at=now - timedelta(days=30))
        self.preorder.listings.update(changed_at=now - timedelta(days=3))
        entries = sitemap_entries(self.client)
        self.assertEqual(entries[self.set.get_absolute_url()], day(now - timedelta(days=3)))
        # A set whose products have no recorded change carries their latest edit.
        self.assertEqual(entries[self.later_set.get_absolute_url()], day(self.in_later_set.updated_at))
        # A set with no products carries when it was last edited, and nothing before edits were recorded.
        empty = make_set(self.game, name="Empty Set", slug="empty-set")
        item = next(s for s in SetSitemap().items() if s.pk == empty.pk)
        self.assertEqual(SetSitemap().lastmod(item), empty.updated_at)
        ProductSet.objects.filter(pk=empty.pk).update(updated_at=None)
        item = next(s for s in SetSitemap().items() if s.pk == empty.pk)
        self.assertIsNone(SetSitemap().lastmod(item))

    def test_two_queries_a_section_however_many_products(self):
        # A count and a page each for products, games and sets; the fixed pages need none. The UK prices pages
        # (web/price_list.py) need one to find the games with a list, and one for their kinds once a game has one: none
        # here. The games' pages of one kind
        # (web/type_pages.py): their kinds and the sets' addresses.
        # The Black Friday section's two: which shops the owner marked Caution, whose prices are never put forward
        # (offers.without_caution_lead), and which games have enough genuine price drops (web/black_friday.py).
        # The plans' one (web/scenarios.py): which of their games are here.
        # The weekly wraps' one (web/weekly.py), and the reports' one (web/reports.py). The last change of each game's
        # kinds, once for the games' and kinds' sections, which date their pages by it (web/sitemaps.py kind_changes).
        # Out of Black Friday's season its section asks nothing: no game's page is published then.
        with mock.patch("web.black_friday.local_today", return_value=IN_SEASON), self.assertNumQueries(16):
            self.client.get("/sitemap.xml")
        cache.clear()
        with mock.patch("web.black_friday.local_today", return_value=OUT_OF_SEASON), self.assertNumQueries(14):
            self.client.get("/sitemap.xml")
        for n in range(15):
            product = make_product(self.set, name=f"Extra Box {n}", slug=f"extra-{n}")
            make_listing(product, self.shop)
            make_listing(product, self.other_shop, availability=OUT)
        cache.delete("sitemap:kind-changes:v1")
        with mock.patch("web.black_friday.local_today", return_value=IN_SEASON), self.assertNumQueries(16):
            response = self.client.get("/sitemap.xml")
        self.assertContains(response, "/games/pokemon/elite-trainer-boxes/extra-14/</loc>")


class HiddenShopTests(TestCase):
    """Taking a shop off a page moves its lastmod forward, whether the listing is hidden or the shop switched off."""

    def setUp(self):
        cache.clear()
        self.set = make_set(make_game())
        ProductSet.objects.update(updated_at=None)
        self.product = make_product(self.set, slug="pe-etb")
        self.shop, self.other = make_retailer("Harbour Games"), make_retailer("Northgate Cards")
        self.a = make_listing(self.product, self.shop)
        self.b = make_listing(self.product, self.other, price="45.00")
        now = timezone.now()
        Product.objects.filter(pk=self.product.pk).update(updated_at=now - timedelta(days=60))
        Listing.objects.filter(pk=self.a.pk).update(changed_at=now - timedelta(days=20))
        Listing.objects.filter(pk=self.b.pk).update(changed_at=now - timedelta(days=10))
        self.url = self.product.get_absolute_url()
        self.assertEqual(sitemap_entries(self.client)[self.url], day(now - timedelta(days=10)))

    def test_hiding_a_listing_moves_lastmod_forward(self):
        from catalogue import autopilot

        autopilot.hide(Listing.objects.get(pk=self.b.pk))
        self.assertEqual(sitemap_entries(self.client)[self.url], day(timezone.now()))

    def test_switching_a_shop_off_or_on_moves_lastmod_forward(self):
        from django.contrib.admin import site

        from catalogue.models import Retailer

        admin = site._registry[Retailer]
        for active in (False, True):
            Listing.objects.filter(pk=self.b.pk).update(changed_at=timezone.now() - timedelta(days=10))
            self.other.is_active = active
            admin.save_model(None, self.other, SimpleNamespace(changed_data=["is_active"]), True)
            cache.clear()
            self.assertEqual(sitemap_entries(self.client)[self.url], day(timezone.now()))
        # Any other edit of the shop leaves its listings alone.
        Listing.objects.filter(pk=self.b.pk).update(changed_at=timezone.now() - timedelta(days=10))
        admin.save_model(None, self.other, SimpleNamespace(changed_data=["name"]), True)
        self.assertEqual(Listing.objects.get(pk=self.b.pk).changed_at.date(), (timezone.now() - timedelta(days=10)).date())

    def test_admin_stamps_a_hidden_listing_only_when_it_is_hidden_or_shown(self):
        from catalogue.admin import stamp_shown_change

        Listing.objects.filter(pk=self.b.pk).update(is_active=False, changed_at=None)
        hidden = Listing.objects.get(pk=self.b.pk)
        stamp_shown_change(SimpleNamespace(instance=hidden, changed_data=["price"]))
        self.assertIsNone(hidden.changed_at)
        hidden.is_active = True
        stamp_shown_change(SimpleNamespace(instance=hidden, changed_data=["is_active", "price"]))
        self.assertIsNotNone(hidden.changed_at)

    def test_a_read_leaves_a_hidden_listing_undated(self):
        from catalogue.importers import Offer, apply_offers
        from catalogue.models import Retailer

        shop = make_retailer("Reader", source_type=Retailer.Source.SHOPIFY, source_url="https://reader.example",
                             delivery_cost=Decimal("0"))
        hidden = make_listing(self.product, shop, price="50.00", url="https://reader.example/products/pe-etb",
                              is_active=False, hours_ago=100, deal_quantity=None)
        swept = make_listing(make_product(self.set, name="Prismatic Evolutions Booster Bundle", slug="pe-bundle"), shop,
                             url="https://reader.example/products/pe-bundle", is_active=False)
        # Back from out of date, a multi-buy, then a new price: none of it is on the page. The bundle is swept
        # out of stock by the same reads.
        apply_offers(shop, [Offer(title=self.product.name, url=hidden.url, price=Decimal("50.00"))])
        apply_offers(shop, [Offer(title=self.product.name, url=hidden.url, price=Decimal("50.00"),
                                  deal=(2, Decimal("90.00")))])
        apply_offers(shop, [Offer(title=self.product.name, url=hidden.url, price=Decimal("48.00"))])
        hidden.refresh_from_db()
        swept.refresh_from_db()
        self.assertEqual((hidden.price, hidden.deal_quantity, hidden.changed_at), (Decimal("48.00"), 2, None))
        self.assertEqual((swept.availability, swept.changed_at), (OUT, None))


class PageEditTests(TestCase):
    """What the hourly tidy and the owner change on a product or set page moves its lastmod."""

    def setUp(self):
        cache.clear()
        self.game = make_game()
        self.set = make_set(self.game, release_date=timezone.localdate() - timedelta(days=100))
        self.shop = make_retailer("Harbour Games")
        self.old = timezone.now() - timedelta(days=60)

    def freeze(self, *products):
        Product.objects.filter(pk__in=[p.pk for p in products]).update(updated_at=self.old)
        ProductSet.objects.update(updated_at=None)
        Listing.objects.update(changed_at=None, back_in_stock_at=None)
        return sitemap_entries(self.client)

    def test_a_retype_moves_the_products_lastmod(self):
        from catalogue.types import refresh_types

        product = make_product(self.set, name="Prismatic Evolutions Booster Bundle", slug="pe-bundle",
                               product_type=Product.Type.ELITE_TRAINER_BOX)
        make_listing(product, self.shop)
        url = product.get_absolute_url()
        self.assertEqual(self.freeze(product)[url], day(self.old))
        self.assertEqual(refresh_types(), 1)
        # Its kind is in its address (catalogue/product_urls.py), so the page moves and the old address follows it.
        product.refresh_from_db()
        moved = product.get_absolute_url()
        self.assertEqual((url, moved), ("/games/pokemon/elite-trainer-boxes/pe-bundle/",
                                        "/games/pokemon/booster-bundles/pe-bundle/"))
        entries = sitemap_entries(self.client)
        self.assertEqual(entries[moved], day(timezone.now()))
        self.assertNotIn(url, entries)
        response = self.client.get(url)
        self.assertEqual((response.status_code, response["Location"]), (301, moved))

    def test_filing_a_product_under_a_set_moves_both_lastmods(self):
        from catalogue.releases import attach_sets

        product = Product.objects.create(game=self.game, name="Prismatic Evolutions Elite Trainer Box", slug="pe-etb",
                                         product_type=Product.Type.ELITE_TRAINER_BOX)
        make_listing(product, self.shop)
        before = self.freeze(product)
        self.assertEqual((before[product.get_absolute_url()], before[self.set.get_absolute_url()]), (day(self.old), None))
        self.assertEqual(attach_sets(self.game), 1)
        after = sitemap_entries(self.client)
        today = day(timezone.now())
        self.assertEqual((after[product.get_absolute_url()], after[self.set.get_absolute_url()]), (today, today))

    def test_a_set_edit_moves_the_set_and_its_products(self):
        from catalogue import releases

        product = make_product(self.set, slug="pe-etb")
        make_listing(product, self.shop)
        product_url, set_url = product.get_absolute_url(), self.set.get_absolute_url()
        ProductSet.objects.filter(pk=self.set.pk).update(release_date_source="tcgdex_sets")
        self.assertEqual(self.freeze(product)[set_url], day(self.old))
        # The publisher repeating the date a community source gave only notes where it came from.
        self.set.refresh_from_db()
        self.assertTrue(releases.write_date(self.set, self.set.release_date, "pokemon_uk_news"))
        self.set.refresh_from_db()
        self.assertEqual((self.set.release_date_source, self.set.updated_at), ("pokemon_uk_news", None))
        self.set.name = "Prismatic Evolutions (SV8.5)"
        self.set.save(update_fields=["name"])
        today = day(timezone.now())
        entries = sitemap_entries(self.client)
        self.assertEqual((entries[product_url], entries[set_url]), (today, today))
        # A new date from a source does too, and so does the owner's edit or a new set.
        ProductSet.objects.update(updated_at=None)
        self.assertTrue(releases.write_date(self.set, timezone.localdate() - timedelta(days=90), "pokemon_uk_news"))
        self.set.refresh_from_db()
        self.assertIsNotNone(self.set.updated_at)
        self.assertIsNotNone(make_set(self.game, name="Journey Together", slug="journey-together").updated_at)

    def test_the_sitemap_still_costs_two_queries_a_section(self):
        product = make_product(self.set, slug="pe-etb")
        make_listing(product, self.shop)
        # The Black Friday section's two: the shops marked Caution, and which games have enough genuine price drops
        # (web/black_friday.py). The weekly wraps' one (web/weekly.py), the reports' one (web/reports.py). The games'
        # kinds' last changes (kind_changes).
        with mock.patch("web.black_friday.local_today", return_value=IN_SEASON), self.assertNumQueries(16):
            self.client.get("/sitemap.xml")


class ChangedAtTests(TestCase):
    """Listing.changed_at moves when what the page shows for a shop changes, and only then."""

    def setUp(self):
        self.set = make_set(make_game())
        ProductSet.objects.update(updated_at=None)
        self.product = make_product(self.set, name="Surging Sparks Booster Box", product_type="booster_box")
        self.shop = make_retailer("Shop", delivery_cost=Decimal("0"))
        self.listing = make_listing(self.product, self.shop, price="100.00")

    def check(self, price, availability=IN_STOCK, at=None):
        self.listing.refresh_from_db()
        pricing.record_check(self.listing, price=Decimal(price), delivery_cost=Decimal("0.00"),
                             availability=availability, checked_at=at)
        self.listing.refresh_from_db()
        return self.listing.changed_at

    def test_a_check_stamps_only_a_change(self):
        first = timezone.now() - timedelta(hours=5)
        self.assertIsNone(self.check("100.00", at=first))
        self.assertEqual(self.check("95.00", at=first), first)
        later = first + timedelta(hours=2)
        self.assertEqual(self.check("95.00", at=later), first)
        self.assertEqual(self.check("95.00", availability=OUT, at=later), later)
        latest = later + timedelta(hours=1)
        # No price, out of stock as it already was: nothing new.
        self.assertEqual(self.check("0", availability=OUT, at=latest), later)

    def test_a_shop_read_stamps_what_it_changed_and_nothing_else(self):
        from catalogue.importers import Offer, apply_offers
        from catalogue.models import Retailer

        shop = make_retailer("Reader", source_type=Retailer.Source.SHOPIFY, source_url="https://reader.example",
                             delivery_cost=Decimal("0"))
        same = make_listing(self.product, shop, price="50.00", url="https://reader.example/products/same")
        other = make_product(self.set, name="Surging Sparks Elite Trainer Box", slug="ss-etb")
        swept = make_listing(other, shop, price="40.00", url="https://reader.example/products/gone")
        apply_offers(shop, [Offer(title="Surging Sparks Booster Box", url=same.url, price=Decimal("50.00"))])
        same.refresh_from_db()
        swept.refresh_from_db()
        self.assertIsNone(same.changed_at)
        self.assertGreater(same.last_checked, timezone.now() - timedelta(minutes=1))
        self.assertEqual(swept.availability, OUT)
        self.assertEqual(swept.changed_at, swept.last_checked)

    def test_a_listing_back_from_out_of_date_stamps_though_its_price_is_the_same(self):
        from catalogue.importers import Offer, apply_offers
        from catalogue.models import Retailer

        cache.clear()
        shop = make_retailer("Reader", source_type=Retailer.Source.SHOPIFY, source_url="https://reader.example",
                             delivery_cost=Decimal("0"))
        product = make_product(self.set, name="Surging Sparks Elite Trainer Box", slug="ss-etb")
        listing = make_listing(product, shop, price="50.00", url="https://reader.example/products/ss-etb", hours_ago=100)
        Product.objects.filter(pk=product.pk).update(updated_at=timezone.now() - timedelta(days=60))
        url = product.get_absolute_url()
        # Out of date: no buy button, and not in the sitemap.
        self.assertNotContains(self.client.get(url), "Buy now")
        self.assertNotIn(url, sitemap_entries(self.client))
        at = timezone.now() - timedelta(minutes=5)
        apply_offers(shop, [Offer(title=product.name, url=listing.url, price=Decimal("50.00"))], checked_at=at)
        listing.refresh_from_db()
        self.assertEqual(listing.changed_at, at)
        cache.clear()
        self.assertContains(self.client.get(url), "Buy now")
        self.assertEqual(sitemap_entries(self.client)[url], day(at))

        # The same through a single check, and only for a listing a visitor can buy.
        for availability, stamped in ((IN_STOCK, True), (OUT, False)):
            Listing.objects.filter(pk=self.listing.pk).update(
                availability=availability, last_checked=timezone.now() - timedelta(hours=100), changed_at=None)
            self.assertEqual(self.check("100.00", availability=availability, at=at), at if stamped else None)

    def test_a_new_multi_buy_or_shop_page_stamps_and_a_new_title_does_not(self):
        from catalogue.importers import Offer, apply_offers
        from catalogue.models import Retailer

        cache.clear()
        shop = make_retailer("Reader", source_type=Retailer.Source.SHOPIFY, source_url="https://reader.example",
                             delivery_cost=Decimal("0"))
        page = "https://reader.example/products/ssbb"
        listing = make_listing(self.product, shop, price="50.00", url=page, title=self.product.name)
        Product.objects.filter(pk=self.product.pk).update(updated_at=timezone.now() - timedelta(days=60))
        start = timezone.now() - timedelta(days=5)

        def read(days, url=page, title=self.product.name, **kwargs):
            at = start + timedelta(days=days)
            apply_offers(shop, [Offer(title=title, url=url, price=Decimal("50.00"), **kwargs)], checked_at=at)
            listing.refresh_from_db()
            return at

        at = read(0, deal=(2, Decimal("90.00")))
        self.assertEqual((listing.deal_quantity, listing.changed_at), (2, at))
        self.assertContains(self.client.get(self.product.get_absolute_url()), 'class="offer__deal"')
        self.assertEqual(sitemap_entries(self.client)[self.product.get_absolute_url()], day(at))
        # The same multi-buy, a read that did not look for one, another variant of the same page or a new title:
        # the page looks the same.
        read(1, deal=(2, Decimal("90.00")))
        read(2)
        read(3, url=page + "?variant=7", title="Surging Sparks Booster Box (sealed)")
        self.assertEqual((listing.deal_quantity, listing.title, listing.changed_at),
                         (2, "Surging Sparks Booster Box (sealed)", at))
        # The multi-buy gone, then the buy link moved to another of the shop's pages.
        at = read(4, deal=(None, None))
        self.assertEqual((listing.deal_quantity, listing.changed_at), (None, at))
        at = read(5, url="https://reader.example/products/ssbb-uk")
        self.assertEqual(listing.changed_at, at)

    def test_a_price_lost_to_out_of_stock_stamps(self):
        at = timezone.now() - timedelta(minutes=5)
        self.assertEqual(self.check("0", availability=OUT, at=at), at)

    def test_a_price_kept_out_of_the_comparison_stamps(self):
        for n, price in enumerate(("120", "125", "130")):
            make_listing(self.product, make_retailer(f"Peer {n}", delivery_cost=Decimal("0")), price=price)
        Listing.objects.filter(pk=self.listing.pk).update(price=Decimal("9.99"))
        at = timezone.now() - timedelta(minutes=1)
        sanity.judge_product(self.product.pk, now=at)
        self.listing.refresh_from_db()
        self.assertEqual((self.listing.sanity, self.listing.changed_at), (Listing.Sanity.EXCLUDED, at))
        # The peers' verdicts did not change, so neither did their dates.
        self.assertFalse(Listing.objects.exclude(pk=self.listing.pk).filter(changed_at__isnull=False).exists())

    def test_new_delivery_rules_stamp_the_listings_they_change(self):
        hidden = make_listing(make_product(self.set, name="Surging Sparks Elite Trainer Box", slug="ss-etb"), self.shop,
                              is_active=False)
        self.shop.delivery_cost = Decimal("3.99")
        self.shop.save()
        pricing.apply_delivery_rules(self.shop)
        self.listing.refresh_from_db()
        hidden.refresh_from_db()
        self.assertIsNotNone(self.listing.changed_at)
        # Not on its page: its new delivery is not a change there.
        self.assertEqual((hidden.delivery_cost, hidden.changed_at), (Decimal("3.99"), None))

    def test_moving_a_listing_stamps_only_a_shown_one(self):
        from catalogue.owner_edits import move_listing

        target = make_product(self.set, name="Surging Sparks Elite Trainer Box", slug="ss-etb")
        hidden = make_listing(make_product(self.set, name="Surging Sparks Booster Bundle", slug="ss-bundle"),
                              make_retailer("Other"), is_active=False)
        move_listing(self.listing, target)
        move_listing(hidden, target)
        self.listing.refresh_from_db()
        hidden.refresh_from_db()
        self.assertEqual((self.listing.changed_at is not None, hidden.changed_at), (True, None))

    def test_a_product_save_moves_updated_at_only_for_what_the_page_shows(self):
        before = timezone.now() - timedelta(days=3)
        Product.objects.filter(pk=self.product.pk).update(updated_at=before)
        self.product.refresh_from_db()
        self.product.finder_checked_at = timezone.now()
        self.product.save(update_fields=["finder_checked_at"])
        self.product.refresh_from_db()
        self.assertEqual(self.product.updated_at, before)
        self.product.image_url = "https://img.example/box.jpg"
        self.product.save(update_fields=["image_url"])
        self.product.refresh_from_db()
        self.assertGreater(self.product.updated_at, before)


class RemovedProductTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.game = make_game()
        cls.set = make_set(cls.game)
        cls.shop = make_retailer("Shop A")
        cls.other_shop = make_retailer("Shop B")

    def setUp(self):
        cache.clear()

    def orphan(self, name="Nobody Sells This Booster Box", slug="orphan", **kwargs):
        product = make_product(self.set, name=name, slug=slug, **kwargs)
        Product.objects.filter(pk=product.pk).update(image="")
        return product

    def test_a_product_tidy_removes_answers_410_with_its_set_and_game(self):
        product = self.orphan()
        ProductAlias.objects.create(slug="orphan-old-address", product=product)
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertFalse(Product.objects.filter(pk=product.pk).exists())
        for slug in ("orphan", "orphan-old-address"):
            response = self.client.get(f"/products/{slug}/")
            self.assertEqual(response.status_code, 410, slug)
            self.assertContains(response, "Nobody Sells This Booster Box is no longer listed", status_code=410)
            self.assertContains(response, f'href="{self.set.get_absolute_url()}"', status_code=410)
            self.assertContains(response, "Prismatic Evolutions products", status_code=410)
            self.assertContains(response, f'href="{self.game.get_absolute_url()}"', status_code=410)
            self.assertContains(response, "All Pokémon products", status_code=410)
            self.assertContains(response, '<meta name="robots" content="noindex, follow">', status_code=410)

    def test_an_unknown_address_goes_to_the_games_page(self):
        # No record of it and no game in its words: the Games page, for good (web/old_addresses.py).
        never = self.client.get("/products/never-existed/")
        self.assertEqual((never.status_code, never["Location"]), (301, "/games/#moved"))

    def test_a_product_address_still_answers_only_get(self):
        RemovedProduct.objects.create(slug="gone", name="Gone Booster Box", game=self.game)
        self.assertEqual(self.client.post("/products/gone/").status_code, 405)

    def test_the_410_page_keeps_the_house_style(self):
        from web.tests import CopyStyleTests

        RemovedProduct.objects.create(slug="gone", name="Gone Booster Box", game=self.game, product_set=self.set)
        html = self.client.get("/products/gone/").content.decode()
        visible = re.sub(r"<[^>]*>", " ", html)
        self.assertNotIn("!", (visible).replace(OWNERS_SLOGAN, ""))   # the slogan under the logo is his
        for phrase in CopyStyleTests.BANNED:
            self.assertNotIn(phrase, html.lower())

    def test_a_removed_product_of_a_hidden_game_or_without_a_set_still_answers_410(self):
        def text(response):
            return re.search(r'<div class="prose">(.*?)</div>', response.content.decode(), re.S).group(1)

        RemovedProduct.objects.create(slug="setless", name="Setless Box", game=self.game)
        response = self.client.get("/products/setless/")
        self.assertContains(response, f'href="{self.game.get_absolute_url()}"', status_code=410)
        self.assertNotContains(response, "Prismatic Evolutions products", status_code=410)
        # The text never points to a set or game link that may not be there, only to the search box.
        self.assertNotRegex(text(response), r"(?i)\b(set|game)s?\b")
        self.assertIn("Search for what we compare now", text(response))
        type(self.game).objects.filter(pk=self.game.pk).update(is_active=False)
        response = self.client.get("/products/setless/")
        self.assertEqual(response.status_code, 410)
        self.assertNotContains(response, "All Pokémon products", status_code=410)
        self.assertNotRegex(text(response), r"(?i)\b(set|game)s?\b")
        self.assertContains(response, 'id="gone-q"', status_code=410)

    def test_a_live_product_or_an_old_address_wins_over_a_removal(self):
        RemovedProduct.objects.create(slug="back-again", name="Back Again Box", game=self.game)
        RemovedProduct.objects.create(slug="merged-away", name="Merged Box", game=self.game)
        back = make_product(self.set, name="Back Again Box", slug="back-again")
        ProductAlias.objects.create(slug="merged-away", product=back)
        self.assertEqual(self.client.get(back.get_absolute_url()).status_code, 200)
        response = self.client.get("/products/merged-away/")
        self.assertEqual((response.status_code, response["Location"]), (301, back.get_absolute_url()))
        # Housekeeping forgets both: the address answers for itself again.
        self.assertEqual(prune_removed(), 2)

    def test_removals_are_forgotten_after_a_year(self):
        now = timezone.now()
        RemovedProduct.objects.create(slug="old", name="Old Box", game=self.game, removed_at=now - timedelta(days=366))
        RemovedProduct.objects.create(slug="recent", name="Recent Box", game=self.game, removed_at=now - timedelta(days=300))
        out = StringIO()
        call_command("tidy_all", stdout=out)
        self.assertIn("1 removed product addresses forgotten.", out.getvalue())
        self.assertEqual(list(RemovedProduct.objects.values_list("slug", flat=True)), ["recent"])
        # Forgotten, it is an address with no record: sent on like any other (web/old_addresses.py).
        self.assertEqual(self.client.get("/products/old/").status_code, 301)

    def test_a_dry_run_records_nothing(self):
        self.orphan()
        call_command("tidy_catalogue", "--dry-run", stdout=StringIO())
        self.assertFalse(RemovedProduct.objects.exists())

    def test_a_rename_onto_another_product_merges_and_leaves_a_301(self):
        spaced = self.orphan(name="Alpha  Booster Box", slug="alpha-1", product_type="booster_box")
        make_listing(spaced, self.shop, url="https://a.example/alpha")
        today = timezone.localdate()
        DailyLowestPrice.objects.create(product=spaced, date=today - timedelta(days=3), price="90.00")
        StockAlert.objects.create(product=spaced, email="someone@example.com")
        PreorderOpen.objects.create(product=spaced, retailer=self.shop, price="95.00")
        target = self.orphan(name="Alpha Booster Box", slug="alpha-2", product_type="booster_box")
        make_listing(target, self.other_shop, url="https://b.example/alpha")
        out = StringIO()
        call_command("tidy_catalogue", stdout=out)
        self.assertIn("merged: Alpha  Booster Box -> Alpha Booster Box", out.getvalue())
        response = self.client.get("/products/alpha-1/")
        self.assertEqual((response.status_code, response["Location"]), (301, target.get_absolute_url()))
        self.assertEqual(target.listings.count(), 2)
        self.assertTrue(DailyLowestPrice.objects.filter(product=target, date=today - timedelta(days=3)).exists())
        self.assertTrue(StockAlert.objects.filter(product=target, email="someone@example.com").exists())
        self.assertTrue(PreorderOpen.objects.filter(product=target).exists())
        self.assertFalse(RemovedProduct.objects.exists())
        # The kept page gained a shop, so the sitemap says it changed.
        self.assertIsNotNone(target.listings.get(retailer=self.shop).changed_at)

    def test_a_rename_never_merges_another_type_or_a_hidden_product(self):
        collector = self.orphan(name="Beta  Booster Box", slug="beta-1", product_type="collector_booster_box")
        make_listing(collector, self.shop, url="https://a.example/beta")
        plain = self.orphan(name="Beta Booster Box", slug="beta-2", product_type="booster_box")
        make_listing(plain, self.other_shop, url="https://b.example/beta")
        shown = self.orphan(name="Gamma  Booster Box", slug="gamma-1", product_type="booster_box")
        make_listing(shown, self.shop, url="https://a.example/gamma")
        hidden = self.orphan(name="Gamma Booster Box", slug="gamma-2", product_type="booster_box", is_active=False)
        make_listing(hidden, self.other_shop, url="https://b.example/gamma")
        call_command("tidy_catalogue", stdout=StringIO())
        for product in (collector, plain, shown, hidden):
            self.assertTrue(Product.objects.filter(pk=product.pk).exists(), product.slug)
        # Renamed in place: the address stays.
        collector.refresh_from_db()
        self.assertEqual((collector.name, collector.slug), ("Beta Booster Box", "beta-1"))
        self.assertEqual(self.client.get("/products/beta-1/", follow=True).status_code, 200)
        self.assertEqual(self.client.get("/products/gamma-1/", follow=True).status_code, 200)

    def test_changing_an_address_in_admin_keeps_the_old_one(self):
        from django.contrib.admin.sites import site

        product = make_product(self.set, name="Delta Booster Box", slug="delta")
        product.slug = "delta-booster-box"
        site._registry[Product].save_model(None, product, SimpleNamespace(initial={"slug": "delta"}, changed_data=["slug"]),
                                           True)
        response = self.client.get("/products/delta/")
        self.assertEqual((response.status_code, response["Location"]), (301, product.get_absolute_url()))
        self.assertTrue(product.get_absolute_url().endswith("/delta-booster-box/"))
        # And back again: the address in use is never also an old address.
        product.slug = "delta"
        site._registry[Product].save_model(
            None, product, SimpleNamespace(initial={"slug": "delta-booster-box"}, changed_data=["slug"]), True)
        self.assertEqual(self.client.get("/products/delta/", follow=True).status_code, 200)
        self.assertEqual(list(ProductAlias.objects.values_list("slug", flat=True)), ["delta-booster-box"])


class CanonicalTests(TestCase):
    """Every page in the sitemap names its own address as canonical, so a copy reached another way (www., a stray
    query) folds into it. Search Console, 28 Nov 2026: /games/ was the one fixed page that declared none."""

    @classmethod
    def setUpTestData(cls):
        cls.game = make_game()
        cls.set = make_set(cls.game)
        make_listing(make_product(cls.set), make_retailer("Harbour Games"))

    def test_every_page_in_the_sitemap_declares_itself_canonical(self):
        for path in sitemap_entries(self.client):
            with self.subTest(path=path):
                html = self.client.get(path).content.decode()
                found = re.search(r'<link rel="canonical" href="([^"]*)">', html)
                self.assertIsNotNone(found, "no canonical")
                self.assertEqual(found.group(1).replace("&amp;", "&"), f"http://testserver{path}")
