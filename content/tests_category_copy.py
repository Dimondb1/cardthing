"""The category copy the owner was given on 14 Dec 2026 (content/data/category_copy.json): loaded once into Category
text, in the house style, and never over the owner's own words."""

import json

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase

from catalogue.models import Game
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from content.management.commands.load_category_copy import FILE
from content.models import CategoryText


class CategoryCopyTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        product_set = make_set(self.game)
        shop = make_retailer("Harbour Games")
        for kind in ("booster_box", "booster_pack", "elite_trainer_box", "tin"):
            product = make_product(product_set, name=f"Delta Reign {kind}", slug=f"delta-{kind}", product_type=kind)
            make_listing(product, shop, price="20.00")

    def test_the_copy_is_in_the_house_style(self):
        from guides.text import style_problems

        pages = json.loads(FILE.read_text(encoding="utf-8"))["pages"]
        self.assertEqual(len(pages), 8)
        for page in pages:
            for words in [*page["text"], *(part for pair in page["questions"] for part in pair)]:
                self.assertEqual(style_problems(words, "Words"), [], words[:60])
            self.assertEqual(len(page["questions"]), 4)

    def test_it_is_added_once_with_links_and_never_over_the_owners_words(self):
        from content import category_text

        mine = CategoryText.objects.create(game=self.game, product_type="tin", text="My own words about tins.")
        call_command("load_category_copy", verbosity=0)
        boxes = CategoryText.objects.get(game=self.game, product_type="booster_box")
        self.assertTrue(boxes.text.startswith("A Pokémon booster box is a sealed display box"))
        self.assertIn("See also: [", boxes.text)
        self.assertEqual(category_text.bad_links(boxes.text), [])        # every link is a page of this site
        self.assertEqual(boxes.questions.count(), 4)
        mine.refresh_from_db()
        self.assertEqual((mine.text, mine.questions.count()), ("My own words about tins.", 0))
        # Games the site does not have are passed over, and a second run adds nothing.
        self.assertFalse(Game.objects.filter(slug="digimon").exists())
        count = CategoryText.objects.count()
        call_command("load_category_copy", verbosity=0)
        self.assertEqual(CategoryText.objects.count(), count)
        # The page shows it under the products, with its questions.
        page = self.client.get(boxes.get_absolute_url())
        self.assertContains(page, "A Pokémon booster box is a sealed display box")
        self.assertContains(page, "How many packs are in a Pokémon booster box?")
