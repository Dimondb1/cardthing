"""Did you mean, on a search that found nothing (catalogue.search.suggestions, browse.html).

The owner, 4 Dec 2026: "I don't want it to come up with nothing. I want it to match that to something and make a
suggestion". A search already corrects a misspelt word and shows those results, and Rip helps where he can; what was
left ended on No luck. Now the closest searches that do find something are offered at once, with no script.

His own search was "egg", which the whole site finds. The box at the foot of a game's page keeps that game
(feed_dock.html), so on Pokemon's page it ended on "Nothing matches these filters" with nothing offered: there the
same words across the whole site are offered first (web.views.near_searches)."""

from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from catalogue.models import Product
from catalogue.search import SUGGEST_TRIES, SUGGESTIONS, apply_search, nearest, suggestions
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from content.registry import REGISTRY


class DidYouMeanTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        pokemon = make_game()
        one_piece = make_game(name="One Piece", slug="one-piece")
        shop = make_retailer("Harbour Games")
        mega = make_set(pokemon, name="Mega Evolution", slug="mega-evolution", code="MEG")
        crisis = make_set(one_piece, name="Egghead Crisis", slug="egghead-crisis", code="EB04")
        for product_set, name, kind in (
            (mega, "Mega Charizard X Tin", Product.Type.TIN),
            (mega, "Mega Evolution Booster Bundle", Product.Type.BUNDLE),
            (mega, "Togepi Mini Tin", Product.Type.TIN),
            (mega, "War and Peace Collection Box", Product.Type.COLLECTION_BOX),
            (crisis, "Egghead Crisis Booster Box", Product.Type.BOOSTER_BOX),
            (crisis, "Starter Deck Egghead", Product.Type.DECK),
            (crisis, "Romance Dawn Piece Booster Pack", Product.Type.BOOSTER_PACK),
        ):
            make_listing(make_product(product_set, name=name, product_type=kind), shop, price="20.00")
        self.base = Product.objects.for_lists()

    def page(self, words):
        return self.client.get(reverse("web:search"), {"q": words})

    def ends_on_nothing(self, words):
        return not apply_search(self.base, words)[0].exists() and not nearest(words, self.base)

    def test_a_word_left_out_is_offered_the_most_particular_first(self):
        self.assertTrue(self.ends_on_nothing("mega egg"))
        # "egg" finds the three products of Egghead Crisis and "mega" the four of Mega Evolution (a set's name is
        # searched with its products'): the fewer first.
        self.assertEqual(suggestions("mega egg", self.base), [("egg", 3), ("mega", 4)])
        page = self.page("mega egg")
        self.assertTrue(page.context["no_matches"])
        html = page.content.decode()
        self.assertIn('<span class="game-links__label">Did you mean</span>', html)
        self.assertIn('<a href="/search/?q=egg">egg (3 products)</a>', html)
        self.assertIn('<a href="/search/?q=mega">mega (4 products)</a>', html)
        # Each one finds what it says.
        self.assertEqual(self.page("egg").context["total"], 3)
        self.assertIn("browse.no_results.meant", REGISTRY)

    def test_a_real_word_that_was_the_wrong_word_is_respelt_and_only_respellings_are_offered(self):
        # "peace" is a word of a product, so the search's own correction leaves it alone.
        self.assertTrue(self.ends_on_nothing("dawn peace booster"))
        self.assertEqual(suggestions("dawn peace booster", self.base), [("dawn piece booster", 1)])
        html = self.page("dawn peace booster").content.decode()
        self.assertIn('<a href="/search/?q=dawn+piece+booster">dawn piece booster (1 product)</a>', html)

    def test_the_kind_of_product_is_left_out_before_a_name(self):
        self.assertTrue(self.ends_on_nothing("togepi zz collection"))
        found = suggestions("togepi zz collection", self.base)
        self.assertEqual(found[0][0], "togepi")
        self.assertLessEqual(len(found), SUGGESTIONS)

    def test_nothing_near_says_nothing_and_a_search_that_finds_something_has_none(self):
        self.assertEqual(suggestions("qzxvkw", self.base), [])
        nothing = self.page("qzxvkw")
        self.assertTrue(nothing.context["no_matches"])
        self.assertNotContains(nothing, "Did you mean")
        found = self.page("egghead")
        self.assertFalse(found.context["no_matches"])
        self.assertNotContains(found, "Did you mean")

    def test_it_costs_a_bounded_number_of_counts(self):
        with CaptureQueriesContext(connection) as queries:
            suggestions("mega egg togepi zz peace crisis charizard qq", self.base)
        self.assertLessEqual(len(queries), SUGGEST_TRIES + 2)   # the counts, and the words of the catalogue once

    def test_a_game_with_nothing_for_the_words_offers_them_across_the_whole_site(self):
        # "egg" from the box on Pokemon's page: nothing there, three products in One Piece.
        page = self.client.get(reverse("web:search"), {"q": "egg", "game": "pokemon"})
        self.assertFalse(page.context["no_matches"])      # the game is a filter, so this is not the No luck card
        self.assertEqual(page.context["total"], 0)
        html = page.content.decode()
        self.assertIn("Nothing matches these filters: Pokémon.", html)   # the game is the filter, and is named
        self.assertIn('<span class="game-links__label">Across the whole site</span>'
                      '<a href="/search/?q=egg">egg (3 products)</a>', html)
        self.assertNotIn("Did you mean", html)
        self.assertIn("browse.no_results.wider", REGISTRY)
        # A filter that empties it does the same.
        tins = self.client.get(reverse("web:search"), {"q": "egg", "type": "tin"})
        self.assertContains(tins, '<a href="/search/?q=egg">egg (3 products)</a>')
        # Words in this game find it as before, with nothing offered.
        found = self.client.get(reverse("web:search"), {"q": "egg", "game": "one-piece"})
        self.assertEqual(found.context["total"], 3)
        self.assertNotContains(found, "Across the whole site")

    def test_a_game_with_nothing_and_a_site_with_nothing_offers_the_closest_searches(self):
        page = self.client.get(reverse("web:search"), {"q": "dawn peace booster", "game": "pokemon"})
        html = page.content.decode()
        self.assertIn('<span class="game-links__label">Did you mean</span>'
                      '<a href="/search/?q=dawn+piece+booster">dawn piece booster (1 product)</a>', html)
        # No words, only filters that match nothing: nothing to offer.
        only_filters = self.client.get(reverse("web:search"), {"game": "pokemon", "compared": "on"})
        self.assertEqual(only_filters.context["total"], 0)
        self.assertNotContains(only_filters, "game-links__label")

    def test_a_games_own_page_offers_the_whole_site_too(self):
        pokemon = Product.objects.filter(game__slug="pokemon").first().game
        page = self.client.get(pokemon.get_absolute_url(), {"q": "egg"})
        self.assertContains(page, '<span class="game-links__label">Across the whole site</span>'
                                  '<a href="/search/?q=egg">egg (3 products)</a>')
        filtered = self.client.get(pokemon.get_absolute_url(), {"q": "egg", "compared": "on"})
        self.assertContains(filtered, '<a href="/search/?q=egg">egg (3 products)</a>')

    def test_the_number_offered_is_the_number_the_search_shows(self):
        # Words that name a type open on that type alone (a bundle built round the box is left out), so the link
        # says the boxes, not everything with the words.
        crisis = Product.objects.get(name="Egghead Crisis Booster Box").product_set
        make_listing(make_product(crisis, name="Egghead Crisis Booster Box and Sleeves", product_type=Product.Type.OTHER),
                     make_retailer("Quay Cards"), price="150.00")
        self.assertTrue(self.ends_on_nothing("egghead zz booster box"))
        self.assertEqual(suggestions("egghead zz booster box", self.base)[0], ("egghead booster box", 2))
        self.assertContains(self.page("egghead zz booster box"),
                            '<a href="/search/?q=egghead+booster+box">egghead booster box (1 product)</a>')
        self.assertEqual(self.page("egghead booster box").context["total"], 1)
