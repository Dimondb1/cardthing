"""Faults a crawl of a copy of the site found on 21 Dec 2026, for the owner's Search Console coverage brief (172 pages
"Duplicate, Google chose different canonical than user", 1,142 "Not found (404)").

- A set whose products are all of one kind had a page of that kind listing exactly what the set's own page lists, each
  naming itself as the page: 1,395 of the 3,333 set and kind pages in the sitemap. That kind's address is now the
  set's own page (web/type_pages.py one_kind_sets).
- A game with no product on the site linked to its page of every product, which answers not found.
"""

import json
import re

from django.core.cache import cache
from django.test import TestCase

from catalogue.models import Game, Product, SiteLook
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import type_pages
from web.sitemaps import SetKindSitemap

BOX, PACK, OTHER = Product.Type.BOOSTER_BOX, Product.Type.BOOSTER_PACK, Product.Type.OTHER
LD = re.compile(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', re.S)


def compact_on():
    row = SiteLook.load()
    row.compact = True
    row.save()


class OneKindSetTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        type_pages.forget_one_kind()
        compact_on()
        self.game = make_game()
        self.shop = make_retailer("Harbour Games")
        # Only booster boxes: its page of booster boxes is its own page.
        self.boxes = make_set(self.game, name="Pokemon Day", slug="pokemon-day", code="PD")
        self.first = self.item(self.boxes, "Pokemon Day Booster Box", BOX, "90.00")
        self.second = self.item(self.boxes, "Pokemon Day Booster Box Japanese", BOX, "80.00")
        # Boxes and packs: each kind's page is a page of its own.
        self.mixed = make_set(self.game, name="Delta Reign", slug="delta-reign", code="DLR")
        self.item(self.mixed, "Delta Reign Booster Box", BOX, "120.00")
        self.item(self.mixed, "Delta Reign Booster Pack", PACK, "5.00")

    def item(self, product_set, name, kind, price):
        product = make_product(product_set, name=name, slug=re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"),
                               product_type=kind)
        make_listing(product, self.shop, price=price)
        return product

    def html(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_a_kind_that_is_all_the_set_holds_is_the_sets_own_page(self):
        self.assertEqual(type_pages.set_kind_url(self.boxes, BOX), "/games/pokemon/pokemon-day/")
        self.assertEqual(type_pages.set_kind_url(self.mixed, BOX), "/games/pokemon/delta-reign/booster-boxes/")
        self.assertEqual(type_pages.set_kind_url(self.mixed, PACK), "/games/pokemon/delta-reign/booster-packs/")

    def test_its_kind_page_still_answers_and_names_the_set_page_as_canonical(self):
        html = self.html("/games/pokemon/pokemon-day/booster-boxes/")
        self.assertIn('<link rel="canonical" href="http://testserver/games/pokemon/pokemon-day/">', html)
        # Its breadcrumb ends at the set, as the set's own page's does.
        found = [json.loads(block) for block in LD.findall(html)]
        items = [item for data in found for item in (data if isinstance(data, list) else [data])]
        crumbs = next(item for item in items if item.get("@type") == "BreadcrumbList")
        self.assertEqual([item["item"] for item in crumbs["itemListElement"]],
                         ["http://testserver/games/pokemon/", "http://testserver/games/pokemon/pokemon-day/"])

    def test_a_kind_page_with_a_list_of_its_own_names_itself(self):
        html = self.html("/games/pokemon/delta-reign/booster-boxes/")
        self.assertIn('<link rel="canonical" href="http://testserver/games/pokemon/delta-reign/booster-boxes/">', html)

    def test_a_kind_page_with_a_product_or_two_is_kept_out_of_search_and_one_with_three_is_listed(self):
        """Search Console, 29 Dec 2026: Google dropped the main category pages while about 2,000 of these were listed."""
        url = "/games/pokemon/delta-reign/booster-boxes/"
        held = Product.objects.active().filter(product_set=self.mixed, product_type=BOX).count()
        self.assertLess(held, type_pages.PAGE_LEAST)
        self.assertIn('<meta name="robots" content="noindex, follow">', self.html(url))
        self.assertNotIn(url, [found for found, _at in SetKindSitemap().items()])
        self.assertNotIn('name="robots"', self.html("/games/pokemon/delta-reign/"))      # the set's own page is listed
        self.assertNotIn('name="robots"', self.html("/games/pokemon/pokemon-day/"))      # one kind: the set's page
        for n in range(type_pages.PAGE_LEAST - held):
            self.item(self.mixed, f"Delta Reign Booster Box {n + 2}", BOX, "120.00")
        cache.clear()
        self.assertNotIn('name="robots"', self.html(url))
        self.assertIn(url, [found for found, _at in SetKindSitemap().items()])

    def test_the_sitemap_lists_only_kind_pages_with_a_list_of_their_own(self):
        for n in (2, 3):   # enough of each kind for search engines to be offered its page (type_pages.PAGE_LEAST)
            self.item(self.mixed, f"Delta Reign Booster Box {n}", BOX, "120.00")
            self.item(self.mixed, f"Delta Reign Booster Pack {n}", PACK, "5.00")
        urls = [url for url, _at in SetKindSitemap().items()]
        self.assertEqual(sorted(urls), ["/games/pokemon/delta-reign/booster-boxes/",
                                        "/games/pokemon/delta-reign/booster-packs/"])

    def test_the_set_page_never_links_its_twin(self):
        html = self.html("/games/pokemon/pokemon-day/")
        self.assertNotIn('href="/games/pokemon/pokemon-day/booster-boxes/', html)
        mixed = self.html("/games/pokemon/delta-reign/")
        self.assertIn('href="/games/pokemon/delta-reign/booster-boxes/', mixed)

    def test_an_old_type_address_goes_to_the_set_page(self):
        response = self.client.get("/games/pokemon/pokemon-day/?type=booster_box")
        self.assertEqual((response.status_code, response["Location"]), (301, "/games/pokemon/pokemon-day/"))

    def test_a_set_with_products_of_no_kind_keeps_its_kind_page(self):
        # Its own page lists the Other product too, so the page of booster boxes is a shorter list of its own.
        self.item(self.boxes, "Pokemon Day Playmat Bundle", OTHER, "30.00")
        self.item(self.boxes, "Pokemon Day Booster Box Korean", BOX, "70.00")
        self.assertEqual(type_pages.set_kind_url(self.boxes, BOX), "/games/pokemon/pokemon-day/booster-boxes/")
        urls = [url for url, _at in SetKindSitemap().items()]
        self.assertIn("/games/pokemon/pokemon-day/booster-boxes/", urls)
        self.assertNotIn("/games/pokemon/pokemon-day/other/", urls)   # no kind, no page

    def test_a_new_kind_in_the_set_brings_its_kind_page_back(self):
        self.assertEqual(type_pages.set_kind_url(self.boxes, BOX), "/games/pokemon/pokemon-day/")
        self.item(self.boxes, "Pokemon Day Booster Pack", PACK, "4.00")   # a product saved: the sets are read again
        self.assertEqual(type_pages.set_kind_url(self.boxes, BOX), "/games/pokemon/pokemon-day/booster-boxes/")

    def test_a_product_off_the_site_does_not_count(self):
        pack = self.item(self.boxes, "Pokemon Day Booster Pack", PACK, "4.00")
        Product.objects.filter(pk=pack.pk).update(is_active=False)
        type_pages.forget_one_kind()
        self.assertEqual(type_pages.set_kind_url(self.boxes, BOX), "/games/pokemon/pokemon-day/")

    def test_the_sets_of_one_kind_cost_one_query_and_are_kept(self):
        type_pages.forget_one_kind()
        with self.assertNumQueries(1):
            self.assertEqual(type_pages.one_kind_sets(), {self.boxes.pk: BOX})
        boxes = type(self.boxes).objects.select_related("game").get(pk=self.boxes.pk)
        with self.assertNumQueries(0):
            type_pages.one_kind_sets()
            self.assertEqual(type_pages.set_kind_url(boxes, BOX), "/games/pokemon/pokemon-day/")


class EmptyGameTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        compact_on()
        self.game = make_game()
        shop = make_retailer("Harbour Games")
        product = make_product(make_set(self.game), name="Prismatic Evolutions Booster Box", product_type=BOX)
        make_listing(product, shop, price="200.00")
        self.empty = make_game(name="Weiss Schwarz", slug="weiss-schwarz")

    def test_a_game_with_no_product_links_no_page_of_every_product(self):
        self.assertEqual(self.client.get("/games/weiss-schwarz/all-products/").status_code, 404)
        response = self.client.get("/games/weiss-schwarz/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("/games/weiss-schwarz/all-products/", response.content.decode())

    def test_a_game_with_products_still_links_it(self):
        html = self.client.get("/games/pokemon/").content.decode()
        self.assertIn('href="/games/pokemon/all-products/"', html)
        self.assertEqual(self.client.get("/games/pokemon/all-products/").status_code, 200)

    def test_the_games_sitemap_still_leaves_it_out(self):
        from web.sitemaps import GameSitemap

        urls = [url for _game, url in GameSitemap().items()]
        self.assertIn("/games/weiss-schwarz/", urls)
        self.assertNotIn("/games/weiss-schwarz/all-products/", urls)
        self.assertIn("/games/pokemon/all-products/", urls)
        self.assertTrue(Game.objects.filter(slug="weiss-schwarz", is_active=True).exists())
