"""A shop's extra words never make a second page. The owner, 26 Dec 2026, with 30th Celebration's Mew and Mewtwo figure
collections on eight pages: "Duplicates and stupid descriptions making new products again"."""

from decimal import Decimal

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from .classify import EITHER, classify, tidy_name
from .importers import Offer, apply_offers, title_says_preorder
from .management.commands.merge_duplicates import duplicate_pairs
from .matching import contradiction, match_key
from .models import Listing, Product, ProductAlias
from .testing import make_game, make_listing, make_product, make_retailer, make_set

MEW = "30th Celebration Figure Collection Mew"


class NameTests(SimpleTestCase):
    def test_the_words_shops_add_leave_one_key(self):
        for name in ("30th Celebration Mew Figure Collection (Standard box)", "Figure Collection Mew 30th Celebration (PRESALE)",
                     "30th Celebration Pokémon Premium Figure Collection: Mew"):
            with self.subTest(name=name):
                self.assertEqual(match_key(name, "pokemon"), match_key(MEW, "pokemon"))
        self.assertNotEqual(match_key(MEW + "two", "pokemon"), match_key(MEW, "pokemon"))
        # Premium still tells other collections apart, and standard a size of booster box.
        self.assertNotEqual(match_key("Charizard ex Premium Collection", "pokemon"), match_key("Charizard ex Collection", "pokemon"))
        self.assertIn("Standard", tidy_name("Gem Pack Vol 4 Booster Box (Standard Box)"))
        self.assertEqual(tidy_name("Figure Collection Mew 30th Celebration (PRESALE)"), "Figure Collection Mew 30th Celebration")

    def test_a_dented_box_is_not_the_sealed_product(self):
        for words in ("(Slightly Dented Box )", "Dented Box", "B Grade", "Minor Rip in Shrinkwrap", "Imperfect Shrink"):
            with self.subTest(words=words):
                self.assertIsNone(classify(f"Pokemon {MEW} {words}"))
                self.assertEqual(contradiction(MEW, f"{MEW} {words}", "pokemon"), "another condition")
        self.assertIsNotNone(classify(f"Pokemon {MEW}"))

    def test_either_of_two_products(self):
        self.assertTrue(EITHER.search("30th Mew or Mewtwo Figure box"))
        for name in ("Trick or Trade Booster Bundle", "Obsidian Flames 3 Pack Blister Eevee or Houndstone Random Design",
                     "Origins Booster Box", "Orzhov Commander Deck"):
            self.assertFalse(EITHER.search(name), name)

    def test_a_presale_is_a_pre_order(self):
        self.assertTrue(title_says_preorder(f"{MEW} (PRESALE)"))

    def test_sleeves_and_tools_that_say_pack_are_not_sealed(self):
        for name in ("Double Sleeving Pack Space Blue", "Double Sleeving Pack Darth Vader", "Movement Tools & Range Ruler Pack",
                     "Armada Dial Pack", "Night Time UPC Mat"):
            self.assertIsNone(classify(f"Star Wars Unlimited {name}"), name)
        # Products with cards in them stay: a gift set holding five packs, a Yu-Gi-Oh set named Spell Ruler.
        for title in ("Pokemon Special Series Colorful Pastorale Supply Gift Set", "Yu-Gi-Oh Spell Ruler Booster Pack"):
            self.assertIsNotNone(classify(title), title)

    def test_every_pokemon_center_edition_is_exclusive(self):
        self.assertEqual(match_key("Ascended Heroes Pokémon Center Elite Trainer Box (Exclusive)", "pokemon"),
                         match_key("Pokémon Center Ascended Heroes Elite Trainer Box", "pokemon"))


class CatalogueTests(TestCase):
    def setUp(self):
        self.game = make_game()
        self.set = make_set(self.game, name="30th Celebration", slug="30th-celebration")

    def page(self, name, price, shops=1):
        product = make_product(self.set, name=name, slug=f"p-{Product.objects.count()}", product_type="collection_box")
        for _ in range(shops):
            make_listing(product, make_retailer(f"Shop {Listing.objects.count()}"), price=price, title=name)
        return product

    def test_the_hourly_tidy_clears_the_pages_already_made(self):
        mew = self.page(MEW, "47.98", shops=3)
        mewtwo = self.page("Figure Collection Mewtwo 30th Celebration", "47.98", shops=3)
        same = [self.page(name, price) for name, price in (
            ("30th Celebration Mew Figure Collection (Standard box)", "48.98"),
            ("30th Celebration Pokémon Premium Figure Collection: Mew", "59.96"),
            ("Figure Collection Mew 30th Celebration (PRESALE)", "52.90"))]
        premium = self.page("30th Celebration Pokémon Premium Figure Collection: Mewtwo", "59.96")
        self.page("30th Celebration Mew Figure Collection (Slightly Dented Box )", "57.84")
        self.page("30th Mew or Mewtwo Figure box", "42.99")
        for command in ("tidy_catalogue", "merge_duplicates"):
            call_command(command, verbosity=0)
        self.assertEqual(set(Product.objects.filter(is_active=True)), {mew, mewtwo})
        self.assertEqual((mew.listings.count(), mewtwo.listings.count()), (6, 4))
        for product, kept in [(page, mew) for page in same] + [(premium, mewtwo)]:
            self.assertEqual(ProductAlias.objects.get(slug=product.slug).product, kept)

    def test_a_shops_read_makes_no_new_page(self):
        mew = self.page(MEW, "47.98")
        titles = ["30th Celebration Mew Figure Collection (Standard box)", "30th Celebration Pokemon Premium Figure Collection: Mew",
                  "Figure Collection Mew 30th Celebration (PRESALE)", "30th Celebration Mew Figure Collection (Slightly Dented Box )",
                  "30th Mew or Mewtwo Figure Collection box"]
        for n, title in enumerate(titles):
            shop = make_retailer(f"Reader {n}")
            apply_offers(shop, [Offer(title=f"Pokemon {title}", url=f"https://r{n}.example/p", price=Decimal("49.99"))],
                         complete=False)
        self.assertEqual(list(Product.objects.all()), [mew])
        self.assertEqual(mew.listings.count(), 4)

    def test_premium_alone_is_asked_about_and_never_merged(self):
        plain = self.page("30th Celebration Pikachu ex Collection", "30.00", shops=2)
        premium = self.page("30th Celebration Pikachu ex Premium Collection", "45.00")
        self.assertEqual(duplicate_pairs(), [(plain, premium)])
        call_command("merge_duplicates", verbosity=0)
        self.assertEqual(Product.objects.filter(is_active=True).count(), 2)
