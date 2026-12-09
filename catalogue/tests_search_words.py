"""A game's search words. The owner, 9 Dec 2026, who had to cut Sports cards' words to save a new picture, as the box
took 200 characters and the site had stored more: "I fear I may have deleted games ... remove the character limit".
The words only ever fed search (which products are Sports cards, and their sets, come from classify.GAMES and
catalogue/sports.py), but search should never lose them: the box has no limit now, and the words the site files a
game's products by are always searched as well."""

from django.contrib.auth import get_user_model
from django.test import TestCase

from catalogue import classify
from catalogue.models import Game, Product
from catalogue.signals import refresh_search_words
from catalogue.testing import make_game, make_product, make_set


class SearchWordsTests(TestCase):
    def setUp(self):
        self.sports = make_game(name="Sports cards", slug="sports-cards", short_name="Sports", search_aliases="football")
        self.set = make_set(self.sports, name="Topps Chrome UEFA 2025-26", slug="chrome-uefa", code="")
        self.box = make_product(self.set, name="Topps Chrome UEFA 2025-26 Hobby Box",
                                product_type=Product.Type.BOOSTER_BOX)

    def test_the_filing_words_are_searched_whatever_the_box_holds(self):
        words = self.sports.search_words()
        self.assertEqual(words[0], "football")                     # the owner's own first
        for word in ("match attax", "adrenalyn", "panini prizm", "bundesliga", "world cup", "euro 20"):
            self.assertIn(word, words)
        self.assertEqual(len(words), len({word.lower() for word in words}))   # each once
        self.assertEqual(classify.filing_words("no-such-game"), ())
        text = Product.objects.get(pk=self.box.pk).search_text
        self.assertIn("bundesliga", text)
        self.assertIn("panini prizm", text)

    def test_the_box_takes_any_length(self):
        long = ", ".join(f"word {n}" for n in range(300))
        self.sports.search_aliases = long
        self.sports.full_clean()
        self.sports.save()
        self.assertEqual(Game.objects.get(pk=self.sports.pk).search_aliases, long)
        owner = get_user_model().objects.create_superuser("owner", "owner@example.com", "pw")
        self.client.force_login(owner)
        form = self.client.get(f"/admin/catalogue/game/{self.sports.pk}/change/").content.decode()
        self.assertIn('<textarea name="search_aliases"', form)
        self.assertNotIn('name="search_aliases" maxlength', form)
        self.assertIn("No limit on length", form)

    def test_products_are_rebuilt_once_when_a_games_words_change(self):
        # As the live site is on its first run after this change: built from the cut box alone.
        Game.objects.filter(pk=self.sports.pk).update(search_words_built="")
        Product.objects.filter(pk=self.box.pk).update(search_text="topps chrome uefa football")
        self.assertEqual(refresh_search_words(dry_run=True), Game.objects.count())
        self.assertNotIn("bundesliga", Product.objects.get(pk=self.box.pk).search_text)   # a dry run changes nothing
        self.assertEqual(refresh_search_words(), Game.objects.count())
        self.assertIn("bundesliga", Product.objects.get(pk=self.box.pk).search_text)
        self.assertEqual(refresh_search_words(), 0)                # nothing changed since

    def test_saving_a_game_records_what_its_products_were_built_from(self):
        self.sports.search_aliases = "football, footy"
        self.sports.save()
        game = Game.objects.get(pk=self.sports.pk)
        self.assertEqual(game.search_words_built, ", ".join(game.search_words()))
        self.assertEqual(refresh_search_words(), 0)
        self.assertIn("footy", Product.objects.get(pk=self.box.pk).search_text)
