"""The closest products to a search no product has every word of (catalogue.search.closest). The owner, 7 Dec 2026,
searched a shop's title, "[Chinese] Pokémon TCG Gem Pack Vol.7 CBB7C Featuring Misty & Psyduck", and got nothing while
Gem Pack Vol 7 was on the site: "Nothing related, there's some keywords in there. Surely something. Review the quality
of the search on ripraptor is it good enough?". Checked on the live site the same day: two more pasted titles failed
(a booster box found only a bundle, an Ultra-Premium Collection found nothing)."""

from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from catalogue import search
from catalogue.models import Product
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

OWNERS = "[Chinese] Pokémon TCG Gem Pack Vol.7 CBB7C Featuring Misty & Psyduck"
BOX = "Pokemon TCG: Scarlet & Violet - Surging Sparks Booster Display Box (36 Packs)"
UPC = "Pokémon Trading Card Game Scarlet & Violet 151 Ultra-Premium Collection Mew"
NOTE = "No product has every word you searched for. These are the closest, best match first."


class ClosestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.shop = make_retailer("Harbour Games")
        game = make_game()
        base = make_set(game)
        sparks = make_set(game, name="Surging Sparks", slug="surging-sparks", code="SSP")
        mew = make_set(game, name="151", slug="151", code="MEW")

        def item(name, kind, product_set=base, price="5.00"):
            product = make_product(product_set, name=name, product_type=kind)
            make_listing(product, cls.shop, price=price)
            return product

        cls.vol7 = item("CBB7 C Gem Pack Vol 7 Simplified Chinese", "booster_pack", price="3.25")
        cls.pack7 = item("Gem Pack 7 (Chinese) Booster Pack", "booster_pack", price="7.99")
        cls.vol3 = item("Gem Pack Vol. 3 CBB3 C Simplified Chinese Booster Pack", "booster_pack", price="4.31")
        cls.psyduck = item("Psyduck Sitting Cuties Tin", "tin")
        cls.box = item("Surging Sparks Booster Box", "booster_box", sparks, price="165.00")
        cls.bundle = item("Surging Sparks Booster Bundle Scarlet & Violet Pokémon TCG English", "bundle", sparks,
                          price="58.38")
        cls.upc = item("151 Ultra Premium Collection", "collection_box", mew, price="139.95")
        # Enough other products that a common word is common: a pack and a box of each of fifteen sets.
        for n in range(15):
            other = make_set(game, name=f"Tidal Dawn {n}", slug=f"tidal-dawn-{n}", code=f"TD{n}")
            item(f"Tidal Dawn {n} Booster Pack", "booster_pack", other)
            item(f"Tidal Dawn {n} Booster Box", "booster_box", other, price="120.00")

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def names(self, pks):
        named = dict(Product.objects.filter(pk__in=pks).values_list("pk", "name"))
        return [named[pk] for pk in pks]

    def page(self, query, **more):
        response = self.client.get(reverse("web:search"), {"q": query, **more})
        self.assertEqual(response.status_code, 200)
        return response

    def listed(self, response):
        return [product.name for product, _summary in response.context["cards"]]

    def test_the_owners_search_finds_the_pack_and_the_packs_like_it(self):
        found = self.names(search.closest(OWNERS, Product.objects.active()))
        self.assertEqual(found[0], self.vol7.name)
        self.assertIn(self.pack7.name, found)
        self.assertIn(self.vol3.name, found)
        self.assertFalse([name for name in found if name.startswith("Tidal Dawn")])
        self.assertNotIn(self.box.name, found)

    def test_the_page_lists_them_and_says_so(self):
        response = self.page(OWNERS)
        html = response.content.decode()
        listed = self.listed(response)
        self.assertEqual(listed[0], self.vol7.name)
        self.assertIn(self.pack7.name, listed)
        self.assertTrue(response.context["closest_shown"])
        self.assertIn(f'<p class="browse-head__fix" role="status">{NOTE}</p>', html)
        self.assertNotIn("No luck", html)
        self.assertFalse(response.context["no_matches"])

    def test_a_pasted_box_title_finds_the_box_not_the_bundle(self):
        # With eight words read, this found the bundle alone: the only product with "Scarlet & Violet" in its name.
        listed = self.listed(self.page(BOX))
        self.assertEqual(listed[0], self.box.name)
        self.assertNotIn(self.bundle.name, listed)   # the words name a booster box, so the list is booster boxes

    def test_what_a_number_counts_is_what_is_inside_not_the_type(self):
        self.assertEqual(search.understand(BOX)["type"], "booster_box")        # a box of 36 packs
        self.assertEqual(search.contents(search.terms_for(BOX)), {"pack"})
        self.assertEqual(search.contents(search.terms_for("booster bundle 6 booster packs")), {"booster", "pack"})
        # Only to settle two types named as fully: a search for packs is still for packs.
        self.assertEqual(search.understand("151 booster packs")["type"], "booster_pack")
        self.assertEqual(search.understand("surging sparks booster pack")["type"], "booster_pack")
        self.assertEqual(search.understand("booster box pack")["type"], "")    # no number: still neither

    def test_a_pasted_collection_title_finds_the_collection(self):
        self.assertEqual(self.listed(self.page(UPC))[0], self.upc.name)

    def test_a_search_that_finds_every_word_is_as_it_was(self):
        response = self.page("gem pack vol 7")
        self.assertEqual(self.listed(response), [self.vol7.name])
        self.assertFalse(response.context["closest_shown"])
        self.assertNotIn(NOTE, response.content.decode())

    def test_the_exact_search_still_means_every_word(self):
        response = self.page(OWNERS, exact="1")
        self.assertEqual(self.listed(response), [])
        self.assertFalse(response.context["closest_shown"])

    def test_nothing_close_is_still_no_luck(self):
        self.assertEqual(search.closest("zzzzq wwwwx vvvvk qqqqj ppppz", Product.objects.active()), [])
        self.assertEqual(search.closest("psyduck", Product.objects.active(), least=1), [])   # one word: nothing to weigh
        response = self.page("zzzzq wwwwx vvvvk qqqqj ppppz")
        self.assertTrue(response.context["no_matches"])
        self.assertFalse(response.context["closest_shown"])
        # A word every other product has gathers nothing on its own.
        self.assertEqual(search.closest("pokemon zzzzq", Product.objects.active(), least=2), [])

    def test_a_short_search_is_offered_did_you_mean_not_a_list_of_half_matches(self):
        # Two words of two different products: each on its own is the better answer (the owner, 4 Dec 2026).
        self.assertEqual(search.CLOSEST_FROM, 5)
        self.assertEqual(search.closest("psyduck gem", Product.objects.active()), [])
        response = self.page("psyduck gem")
        self.assertFalse(response.context["closest_shown"])
        self.assertTrue(response.context["no_matches"])
        self.assertContains(response, "Did you mean")

    def test_words_past_the_eighth_are_read(self):
        self.assertEqual(search.MAX_TERMS, 20)
        self.assertEqual(len(search.terms_for("a1 b2 c3 d4 e5 f6 g7 h8 i9 j10 k11 l12 m13")), 13)
        self.assertEqual(len(search.terms_for(" ".join(f"w{n}" for n in range(30)))), 20)
        long_name = "surging sparks booster bundle scarlet violet pokemon tcg english bundle"
        self.assertEqual(self.listed(self.page(long_name)), [self.bundle.name])
        # The ninth and tenth words count: a word the bundle lacks no longer slips through.
        found, _terms = search.apply_search(Product.objects.active(), long_name + " japanese")
        self.assertFalse(found.exists())

    def test_a_code_matches_with_or_without_its_space_and_a_number_is_a_whole_word(self):
        self.assertIn("cbb7 c ", search.forms_of("cbb7c"))
        self.assertEqual(search.forms_of("7"), ["7 "])
        self.assertEqual(search.forms_of("packs"), ["packs", "pack"])
        found = self.names(search.closest("cbb7c gem", Product.objects.active(), least=2))
        self.assertEqual(found[0], self.vol7.name)
        # "7" is a whole word: the two Gem Packs numbered 7 lead, and Vol. 3 is behind them.
        found = self.names(search.closest("gem 7", Product.objects.active(), least=2))
        self.assertEqual(set(found[:2]), {self.pack7.name, self.vol7.name})
        self.assertEqual(found[2], self.vol3.name)

    def test_the_closest_cost_two_queries_and_only_when_nothing_matched(self):
        with CaptureQueriesContext(connection) as queries:
            search.closest(OWNERS, Product.objects.active())
        self.assertEqual(len(queries), 2)
        with self.assertNumQueries(0):
            self.assertEqual(search.closest("psyduck gem pack", Product.objects.active()), [])   # too short to weigh
