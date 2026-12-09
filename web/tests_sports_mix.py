"""Sports cards' sets with their makers mixed (web/compact.py mixed_makers). The owner, 9 Dec 2026, of the first row on
Sports cards' page: "everything is topps on collections now". Every set was there, about 137 from seven makers, but
Topps had the most in stock, so eleven of the first twelve were Topps. He chose "Mix the makers": sets with stock
first, never more than two in a row from one maker."""

from django.core.cache import cache
from django.test import TestCase

from catalogue.models import Listing, Product
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import compact

from .tests_compact import switch


class MixedMakersTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.shops = [make_retailer(f"Shop {n}") for n in range(5)]

    def game_with(self, slug, sets):
        """A game whose sets are (name, how many of its products are in stock): with 0, one product, out of stock.
        No set has a release date, as Sports cards' sets have none, so they stand most in stock first."""
        game = make_game(name=slug.title(), slug=slug)
        for number, (name, stocked) in enumerate(sets):
            product_set = make_set(game, name=name, slug=f"set-{number}", code="", release_date=None)
            for item in range(max(stocked, 1)):
                product = make_product(product_set, name=f"{name} Hobby Box {item}", slug=f"{slug}-{number}-{item}",
                                       product_type=Product.Type.BOOSTER_BOX)
                make_listing(product, self.shops[0], price="50.00", availability=(
                    Listing.Availability.IN_STOCK if stocked else Listing.Availability.OUT_OF_STOCK))
        return game

    SETS = [("Topps Chrome", 5), ("Topps Merlin", 5), ("Topps Match Attax", 5), ("Topps Flagship", 4),
            ("Panini Prizm", 2), ("Futera Club Unique", 1), ("Panini Select", 0), ("Topps Finest", 0)]

    def test_sports_never_shows_three_in_a_row_from_one_maker_while_another_waits(self):
        game = self.game_with("sports-cards", self.SETS)
        names = [row["set"].name for row in compact.game_sets(game)]
        # Most in stock first, A to Z among equals: Chrome, Match Attax, Merlin, Flagship, Prizm, Club Unique. Panini
        # Prizm comes forward after two Topps sets, and Futera after the next two.
        self.assertEqual(names, ["Topps Chrome", "Topps Match Attax", "Panini Prizm", "Topps Merlin", "Topps Flagship",
                                 "Futera Club Unique",
                                 # Then those with nothing in stock, mixed the same way.
                                 "Panini Select", "Topps Finest"])

    def test_the_row_of_sets_follows_the_same_order(self):
        switch()
        game = self.game_with("sports-cards", self.SETS)
        row = compact.set_row(game)
        self.assertEqual([item["set"].name for item in row["items"]][:3], ["Topps Chrome", "Topps Match Attax", "Panini Prizm"])

    def test_other_games_keep_their_order(self):
        game = self.game_with("pokemon", [("Topps Chrome", 5), ("Topps Merlin", 4), ("Topps Flagship", 3),
                                          ("Panini Prizm", 2)])   # most in stock first, no mixing
        names = [row["set"].name for row in compact.game_sets(game)]
        self.assertEqual(names, ["Topps Chrome", "Topps Merlin", "Topps Flagship", "Panini Prizm"])

    def test_a_set_with_no_maker_in_its_name_is_never_held_back(self):
        rows = [{"set": type("S", (), {"pk": n, "name": name})(), "in_stock": 1, "preorder": 0}
                for n, name in enumerate(["Icons", "Legends", "Heroes", "Topps Chrome"])]
        self.assertEqual([row["set"].name for row in compact.mixed_makers(rows)],
                         ["Icons", "Legends", "Heroes", "Topps Chrome"])
