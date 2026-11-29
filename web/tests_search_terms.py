"""Searches the owner's dashboard showed finding nothing about seventy times a week (28 Nov 2026: "These search terms
should be considered"): "evolving skies bb", "destined rivals pokemon center etb", "30th celebration poster
collection"."""

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from catalogue.classify import NOT_SEALED, classify
from catalogue.languages import refresh_languages
from catalogue.models import Product
from catalogue.search import apply_search, nearest
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set


class Base(TestCase):
    def setUp(self):
        self.game = make_game()
        self.shop = make_retailer("Harbour Games")
        self.skies = make_set(self.game, name="Evolving Skies", slug="evolving-skies", code="EVS")
        self.rivals = make_set(self.game, name="Destined Rivals", slug="destined-rivals", code="DRI")
        self.box = make_product(self.skies, name="Evolving Skies Booster Box", slug="evs-box", product_type="booster_box")
        self.bundle = make_product(self.skies, name="Evolving Skies Booster Bundle", slug="evs-bundle",
                                   product_type="bundle")
        self.etb = make_product(self.skies, name="Evolving Skies Elite Trainer Box", slug="evs-etb")
        self.rivals_etb = make_product(self.rivals, name="Destined Rivals Elite Trainer Box", slug="dri-etb")
        for product in (self.box, self.bundle, self.etb, self.rivals_etb):
            make_listing(product, self.shop)

    def found(self, query):
        found, _terms = apply_search(Product.objects.active(), query)
        return set(found)


class BbTests(Base):
    def test_bb_finds_the_sets_booster_box_and_booster_bundle(self):
        self.assertEqual(self.found("evolving skies bb"), {self.box, self.bundle})
        self.assertEqual(self.found("evolving skies BB"), {self.box, self.bundle})
        self.assertEqual(self.found("destined rivals bb"), set())   # the set has neither listed

    def test_products_saved_before_the_rule_take_it_up_at_the_hourly_tidy(self):
        Product.objects.filter(pk=self.box.pk).update(search_text=" evolving skies booster box pokemon ")
        self.assertNotIn(self.box, self.found("evolving skies bb"))
        self.assertEqual(refresh_languages(), 0)   # no language changed, but the search text did
        self.assertIn(self.box, self.found("evolving skies bb"))


class CenterTests(Base):
    def test_a_pokemon_center_edition_not_listed_offers_the_sets_own_etb_and_says_so(self):
        self.assertEqual(self.found("destined rivals pokemon center etb"), set())
        self.assertEqual(nearest("destined rivals pokemon center etb", Product.objects.active()),
                         "destined rivals pokemon etb")
        page = self.client.get(reverse("web:search"), {"q": "destined rivals pokemon center etb"}).content.decode()
        self.assertIn("Destined Rivals Elite Trainer Box", page)
        self.assertIn('class="browse-head__fix"', page)   # it says what it searched for instead
        # A name is never dropped: "center" goes, the set stays.
        self.assertEqual(nearest("journey together pokemon center etb", Product.objects.active()), "")


class CollectionTitleTests(SimpleTestCase):
    def test_a_poster_or_figure_collection_is_a_sealed_product_and_merchandise_is_not(self):
        for title in ("Pokemon TCG 30th Celebration Poster Collection", "Pokemon TCG Ascended Heroes Premium Poster Collection",
                      "Pokemon TCG 30th Celebration Mewtwo Figure Collection", "Pokemon TCG Paldea Figure Collection"):
            with self.subTest(title=title):
                self.assertFalse(NOT_SEALED.search(title))
                self.assertEqual(classify(title, "", "", (), 40).product_type, "collection_box")
        for title in ("Pokemon Pikachu Poster A3", "Pokemon Charizard Figure", "Pokemon Wall Posters Set of 4"):
            with self.subTest(title=title):
                self.assertTrue(NOT_SEALED.search(title))
