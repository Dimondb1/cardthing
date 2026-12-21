"""A product we still have but that is off the site for now (views.product_held): waiting for Claude's check or the
owner's, or its game switched off. It answers not found, as before, so search engines leave it out, and the page says
why and offers the closest products shops have in stock. The owner, 21 Dec 2026, of two products a list had shown
that said a bare "Page not found" when tapped: "Why? Just randomly looking how many are like this"."""

from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from catalogue.models import Game, NewPage, Product, RemovedProduct
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

# What a held page costs: the product view's own lookups, the closest products (one query for them, their offers and
# the week's lows) and the page around them. Measured at 11 when written; a little room, never a query a product.
HELD_QUERIES_MOST = 14


class HeldPageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        self.set = make_set(self.game, name="Delta Reign", slug="delta-reign", code="DLR")
        self.shop = make_retailer("Harbour Games")
        self.held = make_product(self.set, name="Delta Reign Booster Bundle", slug="delta-reign-booster-bundle",
                                 product_type=Product.Type.BUNDLE, is_active=False)
        self.page = NewPage.objects.create(product=self.held, status=NewPage.Status.WAITING)
        self.box = make_product(self.set, name="Delta Reign Booster Box", slug="delta-reign-booster-box",
                                product_type=Product.Type.BOOSTER_BOX)
        make_listing(self.box, self.shop, price="120.00")
        self.url = "/games/pokemon/booster-bundles/delta-reign-booster-bundle/"

    def get(self, url=None):
        response = self.client.get(url or self.url)
        return response, response.content.decode()

    def test_a_page_waiting_for_a_check_says_so_and_offers_what_is_in_stock(self):
        response, html = self.get()
        self.assertEqual(response.status_code, 404)   # search engines still leave it out
        self.assertIn('<h1 class="page-title">Delta Reign Booster Bundle is not on the site right now</h1>', html)
        self.assertIn("We are checking this page, so it is off the site for now.", html)
        self.assertNotIn("Page not found", html)
        self.assertIn('<meta name="robots" content="noindex, follow">', html)
        # The closest product in stock, through the row a sold-out product's page shows them in.
        self.assertIn("In stock instead", html)
        self.assertIn('class="trending__link" href="/games/pokemon/booster-boxes/delta-reign-booster-box/"', html)
        # Its set and game, and the search box.
        self.assertIn('<a href="/games/pokemon/delta-reign/">Delta Reign products</a>', html)
        self.assertIn('<a href="/games/pokemon/">All Pokémon products</a>', html)
        self.assertIn('id="held-q"', html)

    def test_a_page_waiting_for_the_owner_says_the_same(self):
        NewPage.objects.filter(pk=self.page.pk).update(status=NewPage.Status.UNSURE)
        response, html = self.get()
        self.assertEqual(response.status_code, 404)
        self.assertIn("We are checking this page, so it is off the site for now.", html)

    def test_the_old_address_finds_it_too(self):
        response, html = self.get("/products/delta-reign-booster-bundle/")
        self.assertEqual(response.status_code, 404)
        self.assertIn("Delta Reign Booster Bundle is not on the site right now", html)

    def test_a_product_whose_game_is_off_says_so_and_leads_nowhere_inside_it(self):
        Product.objects.filter(pk=self.held.pk).update(is_active=True)
        self.page.delete()
        Game.objects.filter(pk=self.game.pk).update(is_active=False)
        response, html = self.get()
        self.assertEqual(response.status_code, 404)
        self.assertIn("Delta Reign Booster Bundle is not on the site right now", html)
        self.assertIn("Its game is off the site for now, so its page is too.", html)
        self.assertNotIn("We are checking this page", html)
        self.assertNotIn("In stock instead", html)   # its game's products are off too
        self.assertNotIn("Delta Reign products", html)
        self.assertNotIn("All Pokémon products", html)
        self.assertIn('id="held-q"', html)

    def test_with_nothing_close_in_stock_there_is_no_empty_row(self):
        Product.objects.filter(pk=self.box.pk).update(is_active=False)
        response, html = self.get()
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("In stock instead", html)
        self.assertNotIn('class="trending"', html)
        self.assertIn("We are checking this page, so it is off the site for now.", html)

    def test_a_page_claude_took_down_still_says_it_has_gone(self):
        # Not a product (NOT_SEALED): gone for good, 410, as before.
        NewPage.objects.filter(pk=self.page.pk).update(status=NewPage.Status.NOT_SEALED)
        response, html = self.get()
        self.assertEqual(response.status_code, 410)
        self.assertIn("Delta Reign Booster Bundle is no longer listed", html)
        self.assertNotIn("is not on the site right now", html)

    def test_a_removed_product_still_says_it_has_gone(self):
        RemovedProduct.objects.create(slug="delta-reign-booster-bundle", name="Delta Reign Booster Bundle",
                                      game=self.game, product_set=self.set)
        response, _html = self.get()
        self.assertEqual(response.status_code, 410)

    def test_an_address_with_no_product_still_goes_to_the_closest_page(self):
        response = self.client.get("/games/pokemon/booster-bundles/no-such-bundle/")
        self.assertEqual(response.status_code, 301)
        self.assertTrue(response["Location"].endswith("#moved"))

    def test_a_held_page_costs_a_few_queries_whatever_is_in_stock(self):
        for n in range(6):
            other = make_product(self.set, name=f"Delta Reign Tin {n}", slug=f"delta-reign-tin-{n}",
                                 product_type=Product.Type.TIN)
            make_listing(other, self.shop, price=f"{20 + n}.00")
        self.client.get(self.url)   # the site's settings and games, read once and kept
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.url)
        count = len(queries.captured_queries)
        self.assertEqual(response.status_code, 404)
        self.assertLessEqual(count, HELD_QUERIES_MOST)
