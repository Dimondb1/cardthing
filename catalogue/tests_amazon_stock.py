"""Amazon's offer on the product page (the owner, 29 Nov 2026, of an Attack on Titan trial deck: the page said "Out
of stock at every retailer we check" above Buy on Amazon, and Amazon had it: "Needs to show In stock on ripraptor if
it is on amazon")."""

import datetime
from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from . import amazon
from .importers import Offer, run_import
from .models import Listing, Product, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set
from .tests_amazon import KEYS, api_item


@override_settings(**KEYS)
class AmazonLikeAnyShopTests(TestCase):
    """The owner, 29 Nov 2026, of the same page showing the sold-out shops above Amazon in stock: "Let's just treat
    Amazon like everybody else, except it gets its own button. Like, let's stop making it weird"."""

    def setUp(self):
        self.deck = make_product(make_set(make_game()), name="Attack on Titan Final Season Trial Deck+",
                                 slug="aot-trial-deck")
        self.vault = make_retailer("The Card Vault")
        self.madhouse = make_retailer("Magic Madhouse")
        for shop, price in ((self.vault, "17.90"), (self.madhouse, "20.44")):
            listing = make_listing(self.deck, shop, price=price, delivery="0.00")
            Listing.objects.filter(pk=listing.pk).update(availability=Listing.Availability.OUT_OF_STOCK)
        self.amazon = Retailer.objects.create(name="Amazon", slug="amazon", website="https://www.amazon.co.uk/",
                                              source_type=Retailer.Source.AMAZON)
        self.on_amazon = make_listing(self.deck, self.amazon, price="23.66", delivery="0.00",
                                      url="https://www.amazon.co.uk/dp/B0AOT?tag=ripraptor-21")

    def page(self):
        page = self.client.get(self.deck.get_absolute_url())
        html = page.content.decode()
        return page, html, html[html.index('class="buybox'):html.index('class="compare-jump"')]

    def test_in_stock_at_amazon_alone_it_leads_the_page_with_its_own_button(self):
        page, html, box = self.page()
        self.assertEqual(page.context["cheapest"], self.on_amazon)
        self.assertNotIn("Out of stock at every retailer we check", box)
        self.assertIn("£23.66", box)
        self.assertIn('<span class="buy-now__label">Buy on Amazon</span>', box)
        self.assertIn("/go/%d/?b=buy_now" % self.on_amazon.pk, box)
        # Its time and Amazon's notice beside its price, and no second Amazon button.
        self.assertIn("Amazon&#x27;s price and stock at", box)
        self.assertIn("Product prices and availability are accurate as of the date/time indicated", box)
        self.assertNotIn('class="amazon-cta"', box)
        # Nor does the page offer other products because nobody has it in stock.
        self.assertEqual(page.context["instead"], [])

    def test_in_the_list_it_comes_first_above_the_sold_out_shops(self):
        page, html, box = self.page()
        self.assertEqual(page.context["current"], [self.on_amazon])
        self.assertEqual({row.retailer for row in page.context["unavailable"]}, {self.vault, self.madhouse})
        offers = html[html.index('<ul class="offers">'):]
        self.assertLess(offers.index("offer--amazon"), offers.index("The Card Vault"))
        row = offers[offers.index("offer--amazon"):]
        row = row[:row.index("</li>")]
        self.assertIn("offer--cheapest", offers[:offers.index("offer--amazon") + 60])
        self.assertIn("Buy on Amazon", row)
        self.assertIn("b=amazon_list", row)
        self.assertIn("Product prices and availability are accurate as of the date/time indicated", row)
        # No row for a price we do not have as well.
        self.assertNotContains(page, "Not compared: affiliate link")

    def test_a_cheaper_shop_in_stock_leads_and_amazon_follows_in_price_order(self):
        Listing.objects.filter(retailer=self.vault).update(availability=Listing.Availability.IN_STOCK)
        Listing.objects.filter(retailer=self.madhouse).update(availability=Listing.Availability.IN_STOCK)
        page, html, box = self.page()
        self.assertEqual([row.retailer for row in page.context["current"]], [self.vault, self.madhouse, self.amazon])
        self.assertIn('<span class="buy-now__label">Buy now</span>', box)
        # Amazon's own button stays under Compare prices.
        self.assertContains(page, '<span class="amazon-cta__label">Buy on Amazon</span>')

    def test_on_pre_order_at_amazon(self):
        Listing.objects.filter(pk=self.on_amazon.pk).update(availability=Listing.Availability.PREORDER)
        page, html, box = self.page()
        self.assertIn('<span class="buy-now__label">Pre-order on Amazon</span>', box)

    def test_by_invitation_or_a_day_old_it_is_not_offered(self):
        Listing.objects.filter(pk=self.on_amazon.pk).update(availability=Listing.Availability.OUT_OF_STOCK,
                                                             closed_why=Listing.Closed.INVITE)
        page, html, box = self.page()
        self.assertIsNone(page.context["cheapest"])
        self.assertIn("Request invite on Amazon", box)
        Listing.objects.filter(pk=self.on_amazon.pk).update(availability=Listing.Availability.IN_STOCK, closed_why="",
                                                             last_checked=timezone.now() - datetime.timedelta(hours=25))
        page, html, box = self.page()
        self.assertIsNone(page.context["cheapest"])
        self.assertIn("Out of stock at every retailer we check", box)
        self.assertNotIn("£23.66", html)

    def test_lists_the_record_and_alerts_still_leave_it_out(self):
        from . import pricing

        self.assertFalse(Listing.objects.current().filter(retailer=self.amazon).exists())
        self.assertIsNone(Product.objects.with_prices().get(pk=self.deck.pk).lowest_known)
        self.assertIsNone(pricing.update_daily_lowest(self.deck))


@override_settings(**KEYS)
class HourlyReadTests(TestCase):
    """An hourly read asks Amazon about a share of the known products. One left for a later hour kept its last state:
    before 29 Nov 2026 it was marked out of stock, so the page could say sold out while Amazon had it."""

    def setUp(self):
        self.set = make_set(make_game())
        self.amazon = Retailer.objects.create(name="Amazon", slug="amazon", website="https://www.amazon.co.uk/",
                                              source_type=Retailer.Source.AMAZON)
        self.decks = []
        for n in range(12):
            deck = make_product(self.set, name=f"Trial Deck Number {n}", slug=f"trial-deck-{n}")
            Product.objects.filter(pk=deck.pk).update(amazon_asin=f"B0D{n:03d}")
            # The first ten were refreshed longest ago, so this hour asks about them.
            Listing.objects.create(product=deck, retailer=self.amazon, url=f"https://www.amazon.co.uk/dp/B0D{n:03d}",
                                   price=Decimal("18.67"), availability=Listing.Availability.IN_STOCK,
                                   last_checked=timezone.now() - datetime.timedelta(minutes=50 - n))
            self.decks.append(deck)

    def test_only_the_products_asked_about_can_go_out_of_stock(self):
        # Amazon answers for the first nine; the tenth has no offer Amazon sells (another seller, or none).
        items = [api_item(f"B0D{n:03d}", f"Trial Deck Number {n}", price="18.67", ean="") for n in range(9)]

        def answer(operation, payload, *args):
            return {"itemsResult": {"items": items}} if operation == "getItems" else {}

        with mock.patch.object(amazon, "call", side_effect=answer), mock.patch.object(amazon, "PAUSE", 0), \
                override_settings(RIPRAPTOR_AMAZON_DAILY_LIMIT=24 * 2):
            run = run_import(self.amazon)
        self.assertEqual(run.error, "")
        state = dict(Listing.objects.filter(retailer=self.amazon).values_list("product__slug", "availability"))
        self.assertEqual(state["trial-deck-0"], Listing.Availability.IN_STOCK)
        self.assertEqual(state["trial-deck-9"], Listing.Availability.OUT_OF_STOCK)
        # The two left for a later hour keep what Amazon last said.
        self.assertEqual(state["trial-deck-10"], Listing.Availability.IN_STOCK)
        self.assertEqual(state["trial-deck-11"], Listing.Availability.IN_STOCK)

    def test_amazon_global_store_counts_as_amazon_selling_it(self):
        # The seller on the owner's screenshot: Amazon's own import store.
        offer = amazon.item_offer(api_item("B0D000", "Trial Deck Number 0", seller="Amazon Global Store"), Offer)
        self.assertEqual(offer.availability, Listing.Availability.IN_STOCK)
