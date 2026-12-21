"""What a price is allowed to say of itself: a shop that has closed sells nothing, an old check says it is old, a price
nobody has confirmed says so, and not knowing is not sold out. The Geek Native brief, 21 Dec 2026: "clearly distinguish
stale or unverified listings from recently checked ones"."""

from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalogue import offers
from catalogue.models import Listing, Product, Retailer
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set


class HonestPriceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set = make_set(make_game())
        self.box = make_product(self.set, name="Surging Sparks Booster Box", slug="ss-box", product_type="booster_box")
        self.cheap = make_listing(self.box, make_retailer("Harbour Games"), price="80.00", delivery="0.00")
        self.dear = make_listing(self.box, make_retailer("Northgate Cards"), price="90.00", delivery="0.00")

    def page(self, url=None):
        cache.clear()
        return self.client.get(url or self.box.get_absolute_url()).content.decode()

    def checked(self, listing, **ago):
        Listing.objects.filter(pk=listing.pk).update(last_checked=timezone.now() - timedelta(**ago))

    def test_a_shop_closed_behind_its_password_page_never_leads_nor_is_counted(self):
        Retailer.objects.filter(pk=self.cheap.retailer_id).update(closed_since=timezone.now())
        response = self.client.get(self.box.get_absolute_url())
        self.assertEqual([row.pk for row in response.context["current"]], [self.dear.pk])
        html = response.content.decode()
        self.assertIn("£90.00 (opens in a new tab)", html)                    # Buy now is the open shop's
        row = html[html.index(f'data-listing="{self.cheap.pk}"'):]
        self.assertIn("Not checked since", row[:row.index("</li>")])
        self.assertFalse(Listing.objects.get(pk=self.cheap.pk).is_buyable)

    def test_a_price_checked_over_a_day_ago_says_so_wherever_it_is_shown(self):
        recent, old = "checked 2 days ago", "Price last checked at Harbour Games 2 days ago, so it may have changed."
        self.assertNotIn("price-age", self.page())
        self.checked(self.cheap, days=2)
        self.assertIn(old, self.page())
        for url in (self.set.get_absolute_url(), self.set.game.get_absolute_url()):
            html = self.page(url)
            self.assertIn('<span class="price-age">', html, url)
            self.assertIn(recent, html, url)
            # A hidden part would escape the rows that scroll sideways, and the whole page would scroll with it.
            note = html[html.index('<span class="price-age">'):]
            self.assertNotIn("visually-hidden", note[:note.index("</span>")])
        api = self.client.get(reverse("web:product_prices_api", args=[self.box.slug])).json()
        self.assertIn(old, [row["checked_line"] for row in api["listings"]])

    def test_a_price_checked_over_a_day_ago_is_not_put_forward_as_a_deal(self):
        def deal():
            cache.clear()
            product = Product.objects.for_lists().prefetch_related(offers.buyable_prefetch()).get(pk=self.box.pk)
            return offers.summarise(product).is_deal

        Listing.objects.filter(pk=self.dear.pk).update(price="110.00")
        self.assertTrue(deal())
        self.checked(self.cheap, hours=30)
        self.assertFalse(deal())                      # still listed and compared, and still the cheapest
        self.assertIn("£80.00 (opens in a new tab)", self.page())

    def test_not_knowing_is_not_sold_out(self):
        for listing in (self.cheap, self.dear):
            self.checked(listing, days=5)
        html = self.page()
        self.assertIn("No price we can confirm right now", html)
        self.assertNotIn("Out of stock at every retailer we check", html)
        # Sold out when last read is sold out.
        Listing.objects.update(availability=Listing.Availability.OUT_OF_STOCK)
        html = self.page()
        self.assertIn("Out of stock at every retailer we check", html)
        self.assertNotIn("No price we can confirm right now", html)

    def test_an_unusual_price_says_so_in_its_row_and_where_it_leads(self):
        said = "Unusual price: check it is the same item at the shop before you buy."
        self.assertNotIn(said, self.page())
        Listing.objects.filter(pk=self.cheap.pk).update(sanity=Listing.Sanity.DOUBTFUL)
        self.assertEqual(self.page().count(said), 2)
        Listing.objects.filter(pk=self.cheap.pk).update(sanity=Listing.Sanity.OK)
        Listing.objects.filter(pk=self.dear.pk).update(sanity=Listing.Sanity.DOUBTFUL)
        self.assertEqual(self.page().count(said), 1)

    def test_the_commission_line_is_under_buy_now(self):
        html = self.page()
        said = "Some shops pay us a commission when you buy through our links. It never changes the order of prices."
        self.assertEqual(html.count(said), 1)
        self.assertLess(html.index("data-buy-now"), html.index(said))
        self.assertLess(html.index(said), html.index('id="offers-title"'))
