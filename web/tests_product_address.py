"""A product's page lives at /games/<game>/<kind>/<product>/ (catalogue/product_urls.py), and the address it had
until 4 Dec 2026, /products/<product>/, sends on to it for good.

The owner, 4 Dec 2026, asked whether to move about 8,900 pages to an address that carries the game and the kind of
product (a competitor comparison's advice), and told it means Google learning them again: "Move them"."""

from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from catalogue import addresses, product_urls, response_times
from catalogue.models import Product, ProductAlias
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import botcheck
from web.context_processors import NO_REFER_CARD


class AddressTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        self.set = make_set(self.game, name="Delta Reign", slug="delta-reign", code="DLR")
        self.bundle = make_product(self.set, name="Delta Reign Booster Bundle", slug="delta-reign-booster-bundle",
                                   product_type=Product.Type.BUNDLE)
        self.shop = make_retailer("Harbour Games")
        make_listing(self.bundle, self.shop, price="29.00")
        self.url = "/games/pokemon/booster-bundles/delta-reign-booster-bundle/"

    def test_an_old_set_address_goes_to_the_set_or_its_game_and_an_unknown_one_is_not_found(self):
        """Search Console, 29 Dec 2026: /sets/lorcana-11-winterspell/ not found, its page at /games/lorcana/winterspell/."""
        for old, new in (("/sets/delta-reign/", "/games/pokemon/delta-reign/"),
                         ("/sets/pokemon-delta-reign/", "/games/pokemon/delta-reign/"),
                         ("/sets/pokemon-11-delta-reign/", "/games/pokemon/delta-reign/"),
                         ("/sets/pokemon-no-such-set/", "/games/pokemon/")):
            with self.subTest(old=old):
                answer = self.client.get(old)
                self.assertEqual((answer.status_code, answer["Location"]), (301, new))
        self.assertEqual(self.client.get("/sets/nothing-we-know/").status_code, 404)
        with self.assertNumQueries(3):
            self.client.get("/sets/pokemon-11-delta-reign/")

    def test_the_address_carries_the_game_and_the_kind_and_each_step_is_a_page(self):
        self.assertEqual(self.bundle.get_absolute_url(), self.url)
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, f'<link rel="canonical" href="http://testserver{self.url}">')
        for step in ("/games/pokemon/booster-bundles/", "/games/pokemon/", "/games/"):
            with self.subTest(step=step):
                self.assertEqual(self.client.get(step).status_code, 200)
        # The kind in the game's own words, and "other" for a product filed under no kind.
        magic = make_game("Magic: The Gathering", "magic-the-gathering")
        deck = make_product(make_set(magic, name="Final Fantasy", slug="final-fantasy", code="FIN"),
                            name="Final Fantasy Commander Deck", slug="ff-deck", product_type=Product.Type.DECK)
        self.assertEqual(deck.get_absolute_url(), "/games/magic-the-gathering/commander-decks/ff-deck/")
        poster = make_product(self.set, name="Delta Reign Poster", slug="dr-poster", product_type=Product.Type.OTHER)
        self.assertEqual(poster.get_absolute_url(), "/games/pokemon/other/dr-poster/")
        self.assertEqual(self.client.get(poster.get_absolute_url()).status_code, 200)

    def test_the_old_address_sends_on_for_good_and_keeps_what_follows_it(self):
        old = self.client.get("/products/delta-reign-booster-bundle/")
        self.assertEqual((old.status_code, old["Location"]), (301, self.url))
        asked = self.client.get("/products/delta-reign-booster-bundle/?utm_source=whatsapp&utm_medium=social")
        self.assertEqual((asked.status_code, asked["Location"]), (301, f"{self.url}?utm_source=whatsapp&utm_medium=social"))
        self.assertEqual(reverse("web:product_old", args=[self.bundle.slug]), "/products/delta-reign-booster-bundle/")
        self.assertEqual(product_urls.old_path(self.bundle.slug), "/products/delta-reign-booster-bundle/")
        # A product that never was, old or new: the closest page there is.
        # No record of it and no game in its words: the Games page, for good (web/old_addresses.py).
        never = self.client.get("/products/never-existed/")
        self.assertEqual((never.status_code, never["Location"]), (301, "/games/#moved"))
        unknown = self.client.get("/games/pokemon/booster-bundles/never-existed/")
        self.assertEqual((unknown.status_code, unknown["Location"]), (301, "/games/pokemon/booster-bundles/#moved"))

    def test_an_address_with_the_wrong_game_or_kind_sends_on_to_the_right_one(self):
        # A product retyped by the hourly tidy moves, and its last address follows it.
        for wrong in ("/games/pokemon/tins/delta-reign-booster-bundle/",
                      "/games/lorcana/booster-bundles/delta-reign-booster-bundle/"):
            with self.subTest(wrong=wrong):
                response = self.client.get(wrong)
                self.assertEqual((response.status_code, response["Location"]), (301, self.url))
        Product.objects.filter(pk=self.bundle.pk).update(product_type=Product.Type.TIN)
        moved = self.client.get(self.url)
        self.assertEqual((moved.status_code, moved["Location"]),
                         (301, "/games/pokemon/tins/delta-reign-booster-bundle/"))

    def test_an_old_name_of_a_product_leads_to_it_from_either_shape(self):
        ProductAlias.objects.create(slug="dr-bundle-old", product=self.bundle)
        for old in ("/products/dr-bundle-old/", "/games/pokemon/booster-bundles/dr-bundle-old/"):
            with self.subTest(old=old):
                response = self.client.get(old)
                self.assertEqual((response.status_code, response["Location"]), (301, self.url))

    def test_an_address_is_built_with_no_query(self):
        product_urls.forget_games()
        # With its game loaded, as every list loads it: nothing.
        loaded = Product.objects.select_related("game").get(pk=self.bundle.pk)
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(loaded.get_absolute_url(), self.url)
        self.assertEqual(len(queries), 0)
        # Without it: the games' slugs once, then from memory, however many products.
        bare = list(Product.objects.filter(pk=self.bundle.pk)) * 5
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual({product.get_absolute_url() for product in bare}, {self.url})
        self.assertEqual(len(queries), 1)
        with CaptureQueriesContext(connection) as queries:
            Product.objects.get(pk=self.bundle.pk).get_absolute_url()
        self.assertEqual(len(queries), 1)   # the product itself
        self.assertEqual(product_urls.paths_for([self.bundle.slug, "nonsense"]), {self.bundle.slug: self.url})
        # A game renamed in Admin is read afresh at once. (Its kinds then take the plain words, as its kind pages do.)
        self.game.slug = "pokemon-tcg"
        self.game.save()
        self.assertEqual(Product.objects.get(pk=self.bundle.pk).get_absolute_url(),
                         "/games/pokemon-tcg/bundles/delta-reign-booster-bundle/")

    def test_everything_that_reads_an_address_knows_both_shapes(self):
        # An address the owner pastes into Merge two products or the product form.
        for pasted in (self.url, f"https://ripraptor.com{self.url}", "/products/delta-reign-booster-bundle/",
                       "delta-reign-booster-bundle"):
            with self.subTest(pasted=pasted):
                self.assertEqual(addresses.slug_of(pasted), "delta-reign-booster-bundle")
        # Response times: a product page, with or without a query; a kind's page is still the game's.
        self.assertEqual(response_times.kind_of(self.url), "product")
        self.assertEqual(response_times.kind_of(self.url, "report=3"), "product_query")
        self.assertEqual(response_times.kind_of("/products/delta-reign-booster-bundle/"), "product")
        self.assertEqual(response_times.kind_of("/games/pokemon/booster-bundles/"), "game")
        # The refer a friend card never sits over the buy box, at either address; a kind's page may have it.
        self.assertTrue(NO_REFER_CARD.match(self.url))
        self.assertTrue(NO_REFER_CARD.match("/products/delta-reign-booster-bundle/"))
        self.assertFalse(NO_REFER_CARD.match("/games/pokemon/booster-bundles/"))
        # robots.txt keeps crawlers off anything after a "?" on both, and the sitemap's parts are open to them.
        robots = self.client.get("/robots.txt").content.decode()
        self.assertIn("Disallow: /games/*?", robots)
        self.assertIn("Disallow: /products/*?", robots)
        self.assertIn("/sitemap-", botcheck.OPEN_PREFIXES)

    def test_the_sitemap_and_the_pages_that_list_it_give_the_new_address(self):
        self.assertIn(f"<loc>http://testserver{self.url}</loc>", self.client.get("/sitemap.xml").content.decode())
        self.assertNotIn("/products/", self.client.get("/sitemap.xml").content.decode())
        for page in (self.set.get_absolute_url(), self.game.get_absolute_url(), "/search/?q=delta+reign"):
            with self.subTest(page=page):
                html = self.client.get(page).content.decode()
                self.assertIn(f'href="{self.url}"', html)
                self.assertNotIn('href="/products/', html)
        # Saving keeps the page's own address for the watchlist's script.
        self.assertIn(f'data-watch-url="{self.url}"', self.client.get(self.url).content.decode())

    def test_a_cards_share_sheet_asks_for_the_post_and_the_picture_where_they_live(self):
        # The sheet's script once added "post/" and "story.png" to the page's address, right while that was
        # /products/<product>/ and a 404 from the day the pages moved. They stay under /products/<product>/.
        script = open("web/static/js/share.js", encoding="utf-8").read()
        self.assertIn('const made = `/products/${page.pathname.split("/").filter(Boolean).pop()}/`;', script)
        self.assertIn('box.dataset.sharePost = made + "post/";', script)
        self.assertIn('link.href = made + "story.png";', script)
        self.assertNotIn('page.pathname.replace(/\\/?$/, "/") + "', script)
        self.assertEqual(self.client.get(f"/products/{self.bundle.slug}/post/").status_code, 200)
        self.assertEqual(self.client.get(f"{self.url}post/").status_code, 404)
