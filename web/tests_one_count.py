"""A game's list gives one count of what is in stock (an audit of the site, 26 Dec 2026: "362 in stock in one place and
361 in another, same fetch")."""

import re

from django.core.cache import cache
from django.test import TestCase, override_settings

from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set


@override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=300)
class OneCountTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set = make_set(make_game())
        self.shop = make_retailer("Harbour Games")
        for n in range(3):
            self.box(n)

    def box(self, n):
        make_listing(make_product(self.set, name=f"Set {n} Booster Box", slug=f"b{n}", product_type="booster_box"), self.shop)

    def counts(self, query):
        page = self.client.get(f"/games/pokemon/booster-boxes/{query}")
        heading = re.search(r"(\d+) in stock now", page.content.decode()).group(1)
        return int(heading), next(tab["count"] for tab in page.context["stock_tabs"] if tab["key"] == "in-stock")

    def test_a_sorted_page_built_later_counts_what_its_heading_says(self):
        self.assertEqual(self.counts(""), (3, 3))
        self.box(3)
        self.assertEqual(self.counts("?sort=price"), (3, 3))
        cache.clear()
        self.assertEqual(self.counts("?sort=price"), (4, 4))
