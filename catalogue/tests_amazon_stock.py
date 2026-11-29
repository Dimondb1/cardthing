"""Amazon's stock on the product page (the owner, 29 Nov 2026, of an Attack on Titan trial deck: the page said "Out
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
class OnlyAmazonHasItTests(TestCase):
    def setUp(self):
        self.deck = make_product(make_set(make_game()), name="Attack on Titan Final Season Trial Deck+",
                                 slug="aot-trial-deck")
        self.shop = make_retailer("Harbour Games")
        self.sold_out = make_listing(self.deck, self.shop, price="15.00", delivery="0.00")
        Listing.objects.filter(pk=self.sold_out.pk).update(availability=Listing.Availability.OUT_OF_STOCK)
        self.amazon = Retailer.objects.create(name="Amazon", slug="amazon", website="https://www.amazon.co.uk/",
                                              source_type=Retailer.Source.AMAZON)
        self.on_amazon = make_listing(self.deck, self.amazon, price="18.67", delivery="0.00",
                                      url="https://www.amazon.co.uk/dp/B0AOT?tag=ripraptor-21")

    def box(self):
        page = self.client.get(self.deck.get_absolute_url())
        html = page.content.decode()
        return page, html[html.index('class="buybox'):html.index('class="compare-jump"')]

    def test_the_price_box_says_amazon_has_it_not_that_it_is_sold_out_everywhere(self):
        page, box = self.box()
        self.assertEqual(page.context["amazon_stock"], Listing.Availability.IN_STOCK)
        self.assertIn('<p class="buybox__none">In stock on Amazon</p>', box)
        self.assertNotIn("Out of stock at every retailer we check", box)
        self.assertIn("Sold out at every other shop we check. Amazon checked", box)
        self.assertIn("Buy on Amazon", box)
        # Amazon's stock is shown, so its time and disclaimer are beside it, and not the line about searches.
        self.assertIn("Amazon&#x27;s price and stock at", box)
        self.assertIn("Product prices and availability are accurate as of the date/time indicated", box)
        self.assertNotIn("The links open a search on each", box)
        # Its price is still never the cheapest, nor in the box: only on Amazon's own row.
        self.assertIsNone(page.context["cheapest"])
        self.assertNotIn("£18.67", box)
        # Nor does the page offer other products because nobody has it in stock.
        self.assertEqual(page.context["instead"], [])

    def test_on_pre_order_at_amazon(self):
        Listing.objects.filter(pk=self.on_amazon.pk).update(availability=Listing.Availability.PREORDER)
        page, box = self.box()
        self.assertIn('<p class="buybox__none">On pre-order at Amazon</p>', box)

    def test_sold_out_or_by_invitation_at_amazon_too_it_is_sold_out_everywhere(self):
        Listing.objects.filter(pk=self.on_amazon.pk).update(availability=Listing.Availability.OUT_OF_STOCK,
                                                             closed_why=Listing.Closed.INVITE)
        page, box = self.box()
        self.assertEqual(page.context["amazon_stock"], "")
        self.assertIn("Out of stock at every retailer we check", box)
        Listing.objects.filter(pk=self.on_amazon.pk).update(closed_why="")
        page, box = self.box()
        self.assertIn("Out of stock at every retailer we check", box)
        self.assertIn("The links open a search on each", box)

    def test_amazons_stock_a_day_old_is_not_shown(self):
        Listing.objects.filter(pk=self.on_amazon.pk).update(last_checked=timezone.now() - datetime.timedelta(hours=25))
        page, box = self.box()
        self.assertIn("Out of stock at every retailer we check", box)

    def test_a_shop_with_it_still_leads(self):
        Listing.objects.filter(pk=self.sold_out.pk).update(availability=Listing.Availability.IN_STOCK)
        page, box = self.box()
        self.assertEqual(page.context["cheapest"].retailer, self.shop)
        self.assertNotIn("In stock on Amazon", box)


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
