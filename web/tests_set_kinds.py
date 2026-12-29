"""A set's page of one kind of product at a clean address, /games/<game>/<set>/<kind>/.

The owner, 12 Dec 2026: "Create a clean address for set plus product type, for example
/games/pokemon/ascended-heroes/booster-boxes/ instead of /games/pokemon/ascended-heroes/?type=booster_box", with seven
rules: only where the set has products of the type, its own title and heading, a self canonical, in the sitemap, the old
?type= address sent on with a 301, every internal link clean, and robots.txt not blocking it. Every game and type.
"""

import re

from django.core.cache import cache

from catalogue.models import Product

from . import type_pages
from .tests_compact import CompactCase
from .tests_search_console import links

BOXES = "/games/pokemon/delta-reign/booster-boxes/"


class SetKindPageTests(CompactCase):
    def tearDown(self):
        cache.clear()   # the look kept in the cache would follow into the next test file

    def test_the_clean_page_has_its_own_title_heading_and_canonical(self):
        html = self.page(BOXES)
        self.assertRegex(html, r"<title>Mega Evolution.Delta Reign Booster Boxes(, cheapest delivered prices in the UK|: "
                               r"UK prices)( \| RipRaptor)?</title>")
        self.assertRegex(html, r'<h1 class="cx-sethead__title">Mega Evolution.Delta Reign booster boxes</h1>')
        self.assertIn(f'<link rel="canonical" href="http://testserver{BOXES}">', html)
        self.assertEqual(html.count("<h1"), 1)
        # Only the set's booster boxes.
        self.assertIn(self.box.get_absolute_url(), html)
        self.assertNotIn(self.etb.get_absolute_url(), html)
        # Its structured data names the page and its trail ends at it.
        self.assertIn('"@type": "ItemList"', html)
        self.assertIn(f'"item": "http://testserver{BOXES}"', html)

    def test_the_full_title_where_it_fits(self):
        from .hubs import HubStats, Words, set_kind_meta

        class Shop:
            delivered_price = 99

        self.reign.name = "Ascended Heroes"
        stats = HubStats(products=2, in_stock=2, stock_shops=3)
        stats.cheapest = Shop()
        from django.test import RequestFactory

        from .views import text

        words = Words(text, RequestFactory().get("/"))
        title, heading, _description = set_kind_meta(words, self.reign, "booster boxes", stats)
        self.assertEqual((title, heading), ("Ascended Heroes Booster Boxes, cheapest delivered prices in the UK",
                                            "Ascended Heroes booster boxes"))
        stats.in_stock = 0
        self.assertEqual(set_kind_meta(words, self.reign, "booster boxes", stats)[0],
                         "Ascended Heroes Booster Boxes: UK prices and pre-orders")

    def test_no_empty_pages(self):
        # Delta Reign has no booster bundle: its address goes to the set's own page.
        response = self.client.get("/games/pokemon/delta-reign/booster-bundles/")
        self.assertEqual((response.status_code, response["Location"]), (301, "/games/pokemon/delta-reign/"))
        self.assertNotIn(("delta-reign", Product.Type.BUNDLE),
                         {(self.reign.slug, kind) for _set, kind in type_pages.set_kinds(product_set=self.reign)})
        # A product's address is still a product's.
        self.assertEqual(self.client.get(self.box.get_absolute_url()).status_code, 200)

    def test_the_old_type_address_moves_for_good_with_the_other_choices(self):
        for asked, target in ((f"?type={Product.Type.BOOSTER_BOX}", BOXES),
                              (f"?type={Product.Type.BOOSTER_BOX}&in_stock=on", f"{BOXES}?in_stock=on"),
                              ("?type=all", "/games/pokemon/delta-reign/"),
                              (f"?type={Product.Type.BUNDLE}", "/games/pokemon/delta-reign/")):
            response = self.client.get(f"/games/pokemon/delta-reign/{asked}")
            with self.subTest(asked=asked):
                self.assertEqual((response.status_code, response["Location"]), (301, target))
        # The game's own ?type= too: its page of the kind, or with a set the set's.
        for asked, target in ((f"?type={Product.Type.BOOSTER_BOX}", "/games/pokemon/booster-boxes/"),
                              (f"?type={Product.Type.BOOSTER_BOX}&set=delta-reign", BOXES),
                              (f"?type={Product.Type.ELITE_TRAINER_BOX}&set=delta-reign&sort=low",
                               "/games/pokemon/delta-reign/elite-trainer-boxes/?sort=low")):
            response = self.client.get(f"/games/pokemon/{asked}")
            with self.subTest(asked=asked):
                self.assertEqual((response.status_code, response["Location"]), (301, target))

    def test_in_the_sitemap_every_set_and_kind_with_three_products(self):
        """Every one with a product until 29 Dec 2026; a page of one or two is now kept out of search (tests_coverage)."""
        for n in (2, 3):
            self.item(self.reign, f"Mega Evolution Delta Reign Booster Box {n}", Product.Type.BOOSTER_BOX, ["180.00"])
        cache.clear()
        index = self.client.get("/sitemap-index.xml").content.decode()
        self.assertIn("/sitemap-set-types.xml", index)
        xml = self.client.get("/sitemap-set-types.xml").content.decode()
        found = set(re.findall(r"<loc>http://testserver([^<]+)</loc>", xml))
        self.assertIn(BOXES, found)
        self.assertNotIn("/games/pokemon/delta-reign/elite-trainer-boxes/", found)   # one product
        self.assertNotIn("/games/pokemon/delta-reign/booster-bundles/", found)
        self.assertIn("<lastmod>", xml)
        for url in found:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_robots_txt_does_not_block_the_clean_addresses(self):
        rules = [line.split(":", 1)[1].strip() for line in self.client.get("/robots.txt").content.decode().splitlines()
                 if line.lower().startswith("disallow:")]

        def blocked(path):
            for rule in rules:
                pattern = "^" + re.escape(rule).replace(r"\*", ".*").replace(r"\$", "$")
                if rule and re.match(pattern, path):
                    return True
            return False

        self.assertFalse(blocked(BOXES))
        self.assertTrue(blocked("/games/pokemon/delta-reign/?type=booster_box"))

    def test_a_set_whose_slug_is_a_kinds_has_no_such_page(self):
        from catalogue.testing import make_set

        clash = make_set(self.pokemon, name="Booster Boxes Promo", slug="booster-boxes", code="BBP")
        self.assertEqual(type_pages.set_kind_url(clash, Product.Type.BOOSTER_BOX), "")


class NoTypeLinksTests(CompactCase):
    """Rule 6: nothing on the site links a game's or set's page with ?type=."""

    def tearDown(self):
        cache.clear()

    def test_no_page_links_a_type_address(self):
        self.page("/")
        pages = ["/", "/games/pokemon/", "/games/pokemon/booster-boxes/", "/games/pokemon/booster-packs/",
                 "/games/pokemon/delta-reign/", BOXES, "/games/pokemon/surging-sparks/", self.box.get_absolute_url(),
                 "/games/pokemon/delta-reign/?in_stock=on"]
        for url in pages:
            response = self.client.get(url, follow=True)
            html = response.content.decode()
            hrefs = [href.replace("&amp;", "&") for href in re.findall(r'\bhref="([^"]+)"', html)]
            bad = [href for href in hrefs if re.search(r"[?&]type=", href)
                   and (href.startswith("?") or href.startswith("/games/") or href.startswith("http"))]
            with self.subTest(page=url):
                self.assertEqual(bad, [])
            for href in links(html):
                self.assertNotRegex(href, r"^/games/.*[?&]type=", f"{href} on {url}")

    def test_the_set_tiles_link_the_clean_pages_and_keep_the_other_choices(self):
        html = self.page("/games/pokemon/delta-reign/")
        self.assertIn(f'href="{BOXES}"', html)
        self.assertIn('href="/games/pokemon/delta-reign/elite-trainer-boxes/"', html)
        on = self.page("/games/pokemon/delta-reign/", in_stock="on")
        self.assertIn(f'href="{BOXES}?in_stock=on"', on.replace("&amp;", "&"))
        # On the page of one kind, its tile leads back to the whole set.
        chosen = self.page(BOXES)
        tiles = chosen[chosen.index("cx-tiles"):]
        self.assertIn('href="/games/pokemon/delta-reign/" data-browse-link aria-current="page"', tiles)


class AllProductsTests(CompactCase):
    """The owner, 12 Dec 2026, of the All types button: "make sure that full list is crawlable content on a clean
    address and not only loaded after a click. Google needs to see those product links in the page HTML"."""

    ALL = "/games/pokemon/all-products/"

    def tearDown(self):
        cache.clear()

    def test_every_product_of_the_game_in_the_page_itself(self):
        response = self.client.get(self.ALL)   # a plain request: no script, no tap
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("<title>All Pokémon products: compare UK prices", html)
        self.assertIn('<h1 class="browse-head__title">All Pokémon products</h1>', html)
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn(f'<link rel="canonical" href="http://testserver{self.ALL}">', html)
        self.assertNotIn("noindex", html)
        # Every product, of every kind and set, linked in the HTML as served.
        for product in (self.box, self.etb, self.tin, self.gone, self.sparks):
            with self.subTest(product=product.name):
                self.assertIn(f'href="{product.get_absolute_url()}"', html)

    def test_the_all_buttons_open_it_and_the_old_address_moves_there(self):
        hub = self.page("/games/pokemon/")
        self.assertIn(f'href="{self.ALL}"', hub)   # All Pokémon products, and the desktop's All tile
        self.assertNotIn('href="/search/?game=pokemon"', hub)
        kind_page = self.page("/games/pokemon/booster-boxes/")
        tiles = kind_page[kind_page.index("cx-tiles"):]
        self.assertIn(f'href="{self.ALL}" data-browse-link', tiles)
        moved = self.client.get("/games/pokemon/", {"type": "all"})
        self.assertEqual((moved.status_code, moved["Location"]), (301, self.ALL))

    def test_every_page_of_it_at_a_clean_address_in_stock_first(self):
        from django.test import override_settings

        with override_settings(RIPRAPTOR_PAGE_SIZE=2):   # five products: three pages
            first = self.page(self.ALL)
            self.assertIn(f'href="{self.ALL}2/" rel="next"', first)
            second = self.page(f"{self.ALL}2/")
            self.assertIn("<title>All Pokémon products, page 2: UK prices", second)
            self.assertIn(f'<link rel="canonical" href="http://testserver{self.ALL}2/">', second)
            self.assertIn(f'href="{self.ALL}" rel="prev"', second)
            self.assertIn(f'href="{self.ALL}3/" rel="next"', second)
            self.assertIn('"@type": "ItemList"', second)   # its own address: it describes its own products
            third = self.page(f"{self.ALL}3/")
            self.assertNotIn('rel="next"', third)
            self.assertEqual(self.client.get(f"{self.ALL}4/").status_code, 404)
            # Every product once, those in stock first, then the pre-order, then the one sold out.
            # Each page's ItemList names exactly the products listed on it, in order.
            shown = []
            for html in (first, second, third):
                shown += re.findall(r'"@type": "ListItem", "position": \d+, "url": "http://testserver([^"]+)"', html)
            everything = (self.box, self.etb, self.sparks, self.tin, self.gone)
            self.assertEqual(sorted(shown), sorted(product.get_absolute_url() for product in everything))
            self.assertEqual(shown[-2:], [self.tin.get_absolute_url(), self.gone.get_absolute_url()])
            for product in everything:   # and each is a link in the page as served
                with self.subTest(product=product.name):
                    self.assertTrue(any(f'href="{product.get_absolute_url()}"' in html for html in (first, second, third)))
            # The other ways to a page lead to its one address.
            for asked, target in ((f"{self.ALL}?page=2", f"{self.ALL}2/"), (f"{self.ALL}?page=1", self.ALL),
                                  (f"{self.ALL}1/", self.ALL), (f"{self.ALL}2/?sort=low", f"{self.ALL}?sort=low"),
                                  (f"{self.ALL}2/?in_stock=on", f"{self.ALL}?in_stock=on")):
                response = self.client.get(asked)
                with self.subTest(asked=asked):
                    self.assertEqual((response.status_code, response["Location"]), (301, target))
            # A choice made keeps the usual page links.
            chosen = self.page(self.ALL, sort="price")
            self.assertIn('href="?sort=price&amp;page=2" rel="next"', chosen)

    def test_in_the_sitemap_and_open_to_search_engines(self):
        xml = self.client.get("/sitemap-games.xml").content.decode()
        self.assertIn(f"<loc>http://testserver{self.ALL}</loc>", xml)
        rules = [line.split(":", 1)[1].strip() for line in self.client.get("/robots.txt").content.decode().splitlines()
                 if line.lower().startswith("disallow:")]
        for rule in rules:
            pattern = "^" + re.escape(rule).replace(r"\*", ".*").replace(r"\$", "$")
            for path in (self.ALL, f"{self.ALL}2/"):
                self.assertFalse(rule and re.match(pattern, path), (rule, path))


class SetKindViewCountTests(CompactCase):
    """A set's page of one kind has a product page's shape of address: its views count as its set's, never as a
    product's."""

    def tearDown(self):
        cache.clear()

    def test_its_views_count_as_its_sets(self):
        from catalogue.models import DailyPageView

        self.client.get(BOXES, HTTP_USER_AGENT="Mozilla/5.0 (Linux; Android 14) Chrome/120 Mobile")
        views = set(DailyPageView.objects.values_list("kind", "key"))
        self.assertIn((DailyPageView.Kind.SET, "delta-reign"), views)
        self.assertFalse([key for kind, key in views if kind in (DailyPageView.Kind.PRODUCT, DailyPageView.Kind.LEAD)])
        from .middleware import kind_and_key, set_kind_address
        from django.urls import resolve

        self.assertTrue(set_kind_address(resolve(BOXES)))
        self.assertFalse(set_kind_address(resolve(self.box.get_absolute_url())))
        self.assertEqual(kind_and_key(resolve(self.box.get_absolute_url()))[0], DailyPageView.Kind.PRODUCT)
