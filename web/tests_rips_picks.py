"""Rip's Picks, the row of large cards at the top of the home page (web/rips_picks.py; the owner, 28 Dec 2026)."""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from catalogue.models import DailyLowestPrice, DailyPageView, FeaturedSettings, Listing, OutboundClick, Product, Retailer
from catalogue.popularity import product_demand
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import look, rips_picks
from web.tests_compact import switch

KINDS = [Product.Type.BOOSTER_BOX, Product.Type.ELITE_TRAINER_BOX, Product.Type.BUNDLE, Product.Type.TIN]


class PicksCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.ebay = make_retailer("eBay", source_type=Retailer.Source.EBAY)
        self.amazon = make_retailer("Amazon", source_type=Retailer.Source.AMAZON)
        self.zatu = make_retailer("Zatu Games", slug=rips_picks.ZATU)
        self.harbour, self.northgate = make_retailer("Harbour Games"), make_retailer("Northgate Cards")
        self.games = [make_game(), make_game("Magic: The Gathering", "magic-the-gathering")]
        self.sets = [make_set(self.games[i % 2], name=f"Set {i}", slug=f"set-{i}") for i in range(6)]
        self.n = 0

    def item(self, shop, price="50.00", nexts=("56.00", "58.00"), **fields):
        """A product cheapest at ``shop``, with a picture, against the two other shops."""
        self.n += 1
        fields = {"image_url": f"https://cdn.example/{self.n}.jpg", **fields}
        product = make_product(self.sets[self.n % 6], name=f"Pick number {self.n} Box", slug=f"pick-{self.n}",
                               product_type=KINDS[self.n % 4], **fields)
        make_listing(product, shop, price=price)
        for other, cost in zip((self.harbour, self.northgate), nexts):
            make_listing(product, other, price=cost)
        return product

    def three(self):
        return [self.item(shop) for shop in (self.ebay, self.amazon, self.zatu)]

    def picks(self):
        cache.clear()
        return rips_picks.current()

    def shown(self):
        return [pick.product for pick in self.picks()]


class ChoosingTests(PicksCase):
    def test_only_products_where_one_of_the_three_is_cheapest(self):
        three = self.three()
        elsewhere = self.item(self.northgate, nexts=("70.00",))
        beaten = self.item(self.ebay, price="60.00")
        shown = self.shown()
        self.assertCountEqual(shown, three)
        self.assertNotIn(elsewhere, shown)
        self.assertNotIn(beaten, shown)

    def test_a_price_that_breaks_the_deal_rules_is_never_a_pick(self):
        three = self.three()
        self.item(self.ebay, price_band=1)                                    # High price
        self.item(self.ebay, image_url="")                                    # no picture to show
        self.item(self.ebay, nexts=())                                        # nobody to compare with
        old = self.item(self.ebay)
        Listing.objects.filter(product=old, retailer=self.ebay).update(last_checked=timezone.now() - timedelta(hours=30))
        unknown = self.item(self.ebay)
        Listing.objects.filter(product=unknown, retailer=self.ebay).update(delivery_known=False)
        doubtful = self.item(self.ebay)
        Listing.objects.filter(product=doubtful, retailer=self.ebay).update(sanity=Listing.Sanity.DOUBTFUL)
        ahead = self.item(self.ebay)
        Listing.objects.filter(product=ahead, retailer=self.harbour).update(
            availability=Listing.Availability.PREORDER, price=Decimal("40"), delivered_price=Decimal("40"))
        self.assertCountEqual(self.shown(), three)

    def test_a_shop_marked_caution_is_never_put_forward(self):
        self.three()
        self.item(self.ebay)
        Retailer.objects.filter(pk=self.zatu.pk).update(trust=Retailer.Trust.CAUTION)
        self.assertNotIn(self.zatu.pk, {pick.listing.retailer_id for pick in self.picks()})

    def test_fewer_than_three_is_no_row(self):
        self.item(self.ebay)
        self.item(self.zatu)
        self.assertEqual(self.picks(), [])

    def test_the_reasons_are_true_and_the_strongest_is_said(self):
        low = self.item(self.ebay, price="50.00")
        for back in range(1, 25):
            DailyLowestPrice.objects.create(product=low, date=timezone.localdate() - timedelta(days=back),
                                            price=Decimal("60.00"))
        saving = self.item(self.amazon)
        rrp = self.item(self.zatu, nexts=("50.50", "51.00"), rrp=Decimal("60.00"))
        good = self.item(self.ebay, nexts=("50.50", "51.00"), price_band=4)
        plain = self.item(self.amazon, nexts=("50.50", "51.00"))
        wrong_rrp = self.item(self.zatu, nexts=("50.50", "51.00"), rrp=Decimal("200.00"))
        two = self.item(self.ebay, nexts=("50.50",))      # cheapest of two, by pence: not worth saying
        found = {pick.product: pick for pick in self.picks()}
        self.assertEqual({product: found[product].why for product in (low, saving, rrp, good, plain, wrong_rrp)},
                         {low: "low", saving: "saving", rrp: "rrp", good: "good", plain: "cheapest", wrong_rrp: "cheapest"})
        self.assertEqual(found[low].percent, 17)
        self.assertEqual(found[saving].amount, Decimal("6.00"))
        self.assertEqual(found[rrp].amount, Decimal("10.00"))
        self.assertEqual(found[plain].shops, 3)
        self.assertNotIn(two, found)

    def test_the_ones_people_look_at_come_first(self):
        a, b, c = self.three()
        DailyPageView.objects.create(kind=DailyPageView.Kind.PRODUCT, key=c.slug, date=timezone.localdate(), hits=9)
        for _ in range(3):
            OutboundClick.objects.create(product=b, retailer=self.amazon)
        with self.assertNumQueries(2):
            demand = product_demand([a.pk, b.pk, c.pk])
        self.assertEqual(demand, {b.pk: 12, c.pk: 9})
        self.assertEqual(self.shown(), [b, c, a])

    def test_no_shop_takes_the_whole_row_and_it_holds_eight(self):
        for _ in range(12):
            self.item(self.ebay, nexts=("70.00", "71.00"))
        for _ in range(4):
            self.item(self.zatu)
        picks = self.picks()
        self.assertEqual(len(picks), rips_picks.SHOWN)
        self.assertGreaterEqual(sum(pick.listing.retailer_id == self.zatu.pk for pick in picks), 3)

    def test_the_build_costs_the_same_however_many_products(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        def cost():
            cache.clear()
            with CaptureQueriesContext(connection) as found:
                rips_picks.build()
            return len(found)

        self.three()
        few = cost()
        for _ in range(6):
            self.item(self.ebay)
        self.assertEqual(cost(), few)


class AmazonTests(PicksCase):
    """Amazon forbids an Associates site to track its prices: a pick at Amazon is its price now, with its notice."""

    def test_amazon_leads_only_with_a_current_confirmed_price(self):
        self.three()
        stale, unknown = self.item(self.amazon), self.item(self.amazon)
        Listing.objects.filter(product=stale, retailer=self.amazon).update(last_checked=timezone.now() - timedelta(hours=25))
        Listing.objects.filter(product=unknown, retailer=self.amazon).update(delivery_known=False)
        at_amazon = [pick for pick in self.picks() if pick.amazon]
        self.assertEqual([pick.listing.retailer for pick in at_amazon], [self.amazon])
        self.assertNotIn(at_amazon[0].product, (stale, unknown))
        self.assertTrue(at_amazon[0].notice)

    def test_nothing_from_our_record_is_said_of_amazons_price(self):
        self.three()
        product = self.item(self.amazon, nexts=("50.50", "51.00"), price_band=4)
        for back in range(1, 25):
            DailyLowestPrice.objects.create(product=product, date=timezone.localdate() - timedelta(days=back),
                                            price=Decimal("60.00"))
        self.assertEqual({pick.product: pick.why for pick in self.picks()}[product], "cheapest")

    def test_the_other_lists_still_never_see_it(self):
        from web import views

        product = self.item(self.amazon)
        self.three()
        candidates = views.shared_candidates()
        rips_picks.build(candidates)
        row = next(each for each in candidates() if each.pk == product.pk)
        self.assertNotIn(self.amazon, [offer.retailer for offer in row.offers])


class PageTests(PicksCase):
    def html(self, compact=True):
        if compact:
            switch()
        cache.clear()
        look.remember()
        return self.client.get("/").content.decode()

    def test_it_is_on_from_the_start_in_every_look_above_everything_else(self):
        self.three()
        self.assertFalse(FeaturedSettings.objects.exists())
        for compact in (False, True):
            html = self.html(compact)
            row = html[html.index('class="rips-picks"'):]
            row = row[:row.index("</section>")]
            self.assertEqual(row.count('class="pick-card"'), 3)
            self.assertIn("Where eBay, Amazon or Zatu Games is the cheapest delivered. They pay us a commission.", row)
            self.assertEqual(row.count('rel="sponsored nofollow noopener"'), 3)
            self.assertEqual(row.count("?b=rips_picks"), 3)
            self.assertIn("Save £6.00", row)
            self.assertIn("vs Harbour Games", row)
            self.assertIn("Checked ", row)
            self.assertIn("Buy at Zatu Games", row)
            self.assertEqual(row.count("Product prices and availability are accurate as of the date/time indicated"), 1)
            self.assertRegex(row, r"Checked \d+ \w+ \d{4} at \d\d:\d\d")   # Amazon asks for the time itself
            self.assertEqual(row.count('loading="eager"'), 2)
        self.assertLess(html.index('class="rips-picks"'), html.index('class="cx-strip"'))
        self.assertNotIn("raptor-lg.webp\" as=", html)   # the strip's raptor is no longer on the first screen

    def test_the_switch_in_admin_takes_it_off_at_once(self):
        self.three()
        self.assertIn('class="rips-picks"', self.html())
        owner = get_user_model().objects.create_superuser("owner", "owner@example.com", "pw-123456")
        self.client.force_login(owner)
        address = self.client.get("/admin/catalogue/featuredsettings/")["Location"]
        self.assertRegex(self.client.get(address).content.decode(), r'name="rips_picks"[^>]*checked')
        self.client.post(address, {})
        self.client.logout()
        self.assertNotIn('class="rips-picks"', self.client.get("/").content.decode())

    def test_the_terms_say_how_it_is_chosen(self):
        self.assertIn("come only from eBay, Amazon and Zatu Games, who pay us a commission",
                      self.client.get("/terms/").content.decode())

    def test_a_tap_and_a_click_are_counted(self):
        from catalogue.clicks import COMPARE_PLACES

        self.assertIn("rips_picks", COMPARE_PLACES)
        self.assertIn("rips_picks", OutboundClick.Button.values)

    def test_on_a_phone_a_whole_card_shows_with_its_picture_beside_the_price(self):
        """The owner, 28 Dec 2026, of a tall card whose price sat behind the search box: "Needs to fit properly. On all
        phones", "The price isn't showing"."""
        from pathlib import Path

        from django.conf import settings

        css = (Path(settings.BASE_DIR) / "web/static/css/site.css").read_text()
        self.assertRegex(css, r"\.rips-picks__row \{[^}]*grid-auto-columns: 100%")
        phone = css[css.index("  .pick-card { display: grid;"):]
        self.assertIn("grid-template-columns: 45% minmax(0, 1fr)", phone[:200])
