"""Lists grouped by the product's id alone (catalogue/by_id.py) hold the same products, prices and order."""

from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from catalogue.by_id import by_id
from catalogue.models import Listing, Product
from catalogue.ordering import SORTS, best_match_lead, order_products
from catalogue.search import apply_search
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import views


class ByIdTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        game = make_game("Pokémon", slug="pokemon")
        cls.set = make_set(game, "Tidal Echoes")
        shops = [make_retailer(name) for name in ("Alpha", "Beta", "Gamma")]
        for number in range(8):
            product = make_product(cls.set, name=f"Tidal Echoes Booster Box {number}")
            for place, shop in enumerate(shops[:number % 4]):
                make_listing(product, shop, price=f"{90 + number * 3 - place * 5}.00",
                             url=f"https://{shop.slug}.example/{number}",
                             availability=Listing.Availability.PREORDER if number == 5 else
                             Listing.Availability.IN_STOCK)

    def setUp(self):
        cache.clear()

    def lists(self):
        found, _terms = apply_search(Product.objects.for_lists(), "tidal echoes")
        for sort, _label in SORTS:
            yield sort, order_products(found, sort)
        products, lead = best_match_lead(found)
        yield "best", order_products(products, "best", first=lead)

    def test_every_order_is_the_same_grouped_by_the_id(self):
        for sort, products in self.lists():
            with self.subTest(sort=sort):
                figures = [(p.pk, p.lowest_price, p.in_stock_count, p.listing_count) for p in products]
                self.assertEqual(len(figures), 8)
                self.assertEqual([(p.pk, p.lowest_price, p.in_stock_count, p.listing_count)
                                  for p in by_id(products)], figures)
                self.assertEqual(list(by_id(products.values_list("pk", flat=True))), [row[0] for row in figures])

    def test_a_page_is_its_part_of_the_list_in_order(self):
        from django.core.paginator import Paginator

        for sort, products in self.lists():
            with self.subTest(sort=sort):
                pager = Paginator(products, 3)
                shown = [product.pk for number in pager.page_range
                         for product in views.page_of(products, pager.page(number))]
                self.assertEqual(shown, [product.pk for product in products])

    def test_an_empty_list_has_an_empty_page(self):
        from django.core.paginator import Paginator

        none = order_products(Product.objects.for_lists().filter(name="nothing"), "price")
        self.assertEqual(views.page_of(none, Paginator(none, 3).page(1)), [])

    def test_the_group_is_the_id_and_nothing_else(self):
        _sort, products = list(self.lists())[-1]
        with CaptureQueriesContext(connection) as asked:
            list(by_id(products.values_list("pk", flat=True))[:3])
        group = asked[0]["sql"].split(" GROUP BY ")[1].split(" ORDER BY ")[0]
        self.assertEqual(group, '"catalogue_product"."id"')

    def test_a_query_with_no_counts_has_no_groups(self):
        products = by_id(Product.objects.filter(product_set=self.set))
        self.assertNotIn("GROUP BY", str(products.query))
        self.assertEqual(products.count(), 8)
