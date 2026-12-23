"""A pre-order tag a shop left on a product that is out. On 23 Dec 2026 a tester found Neo's Hobbit Bundle in stock at
£39.99, shown as a pre-order under a £44.99 lead: the shop's page said "Release date: 14 August 2026" and "In stock"."""

import json
from datetime import date
from decimal import Decimal

from django.test import TestCase

from . import probe
from .importers import apply_offers, product_offers, released_already, says_preorder
from .models import Listing, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set

TODAY = date(2026, 12, 23)
OUT = "<ul><li>Set: The Hobbit</li><li>Release date: 14 August 2026</li></ul>"
URL = "https://neo.example/products/hobbit-bundle"


def page(body=OUT, tags=("Bundle", "Pre-Order"), title="Magic: The Gathering: The Hobbit Bundle"):
    return {"handle": "hobbit-bundle", "title": title, "tags": list(tags), "images": [], "body_html": body,
            "variants": [{"id": 1, "title": "Default Title", "price": "39.99", "available": True, "barcode": ""}]}


class WordsTests(TestCase):
    def test_a_day_that_has_come_ends_the_tag(self):
        self.assertFalse(says_preorder(page(), TODAY))
        self.assertTrue(released_already("Release date: 23/12/2026", TODAY))

    def test_any_other_sign_keeps_the_pre_order(self):
        for body in ("", "A box of Play Boosters.", "Release date: 14 February 2027", "Release date: 14 August",
                     OUT + "<p>Reprint expected in January.</p>", OUT + "<p>Pre-order now.</p>",
                     OUT + "<p>Second wave out on 30 January 2027</p>"):
            with self.subTest(body=body):
                self.assertTrue(says_preorder(page(body), TODAY))
        self.assertTrue(says_preorder(page(title="The Hobbit Bundle (Pre-Order)"), TODAY))
        # The shop lists it with its pre-orders now.
        self.assertEqual(next(product_offers("https://neo.example", page(), preorder=True)).availability,
                         Listing.Availability.PREORDER)


class ReadTests(TestCase):
    def setUp(self):
        hobbit = make_set(make_game("Magic: The Gathering", "magic-the-gathering"), "The Hobbit", "the-hobbit",
                          release_date=date(2026, 8, 14))
        self.bundle = make_product(hobbit, "The Hobbit Bundle", slug="the-hobbit-bundle", product_type="bundle")
        self.neo = make_retailer("Neo", source_type=Retailer.Source.SHOPIFY, source_url="https://neo.example/",
                                 delivery_cost=Decimal("3.49"), free_delivery_over=Decimal("30"))
        self.listing = make_listing(self.bundle, self.neo, price="39.99", url=URL,
                                    availability=Listing.Availability.PREORDER)
        make_listing(self.bundle, make_retailer("Harbour Games"), price="44.99")

    def test_the_next_read_puts_it_in_stock_and_the_page_leads_with_it(self):
        apply_offers(self.neo, product_offers("https://neo.example", page()), complete=False)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.availability, Listing.Availability.IN_STOCK)
        self.assertEqual(self.client.get(self.bundle.get_absolute_url()).context["cheapest"], self.listing)

    def test_a_single_check_says_the_same(self):
        data = {"title": "The Hobbit Bundle", "tags": ["Pre-Order"], "description": OUT,
                "variants": [{"id": 1, "price": 3999, "available": True}]}
        self.assertEqual(probe.ask(self.listing, fetch=lambda url: json.dumps(data).encode(), today=TODAY),
                         (Decimal("39.99"), Listing.Availability.IN_STOCK))
