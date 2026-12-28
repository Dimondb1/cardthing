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

    def test_a_vault_bundle_is_never_the_booster_box(self):
        """A visitor's report, 28 Dec 2026: Riftbound Radiance's Booster Box at £45.24 from an eBay seller. "not a booster
        box, its a vault bundle"."""
        for title in ("Riftbound Radiance Booster Box Vault Bundle", "Riftbound Radiance Vault Bundle Box", "Riftbound Radiance Vault Box",
                      "Riftbound: Radiance Booster Vault"):
            self.assertTrue(contradiction("Radiance Booster Box", title, "riftbound"), title)
        self.assertEqual(contradiction("Radiance Booster Box", "Riftbound Radiance Booster Box (24 Packs)", "riftbound"), "")
        self.assertEqual(contradiction("Radiance Vault Bundle", "Riftbound Radiance Vault Bundle", "riftbound"), "")
        self.assertTrue(contradiction("Surging Sparks Booster Box", "Surging Sparks Booster Box and Booster Bundle", "pokemon"))
        self.assertEqual(contradiction("Surging Sparks Booster Bundle", "Surging Sparks Booster Bundle Box", "pokemon"), "")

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


TINS = {   # each design as shops name it (27 Dec 2026)
    "Greninja & Illumise": ("Greninja", "Night Greninja"), "Pikachu & Toxtricity": ("Pikachu (Night)", "Night Pikachu"),
    "Umbreon & Alolan Meowth": ("Umbreon", "Night Umbreon"), "Mewtwo & Scraggy": ("Mewtwo", "Night Mewtwo"),
    "Zapdos & Hisuian Zorua": ("Zapdos", "Night Zapdos"), "Espeon & Meowth": ("Espeon", "Day Espeon"),
    "Lapras, Drifloon & Maushold": ("Lapras", "Day Lapras"), "Mew & Alolan Exeggutor": ("Mew", "Day Mew"),
    "Moltres & Articuno": ("Moltres", "Day Moltres"), "Pikachu & Vivillon": ("Pikachu (Day)", "Vivillon"),
}


class MiniTinTests(TestCase):
    """The owner, 27 Dec 2026, of four pages for two Pikachu tins: "identify the correct one and then stop. It getting
    through"."""

    def setUp(self):
        self.game = make_game()
        self.set = make_set(self.game, name="30th Celebration", slug="30th-celebration")

    def tin(self, name, pset=None, shops=1, price="19.99"):
        product = make_product(pset or self.set, name=name, slug=f"t-{Product.objects.count()}", product_type="tin")
        for _ in range(shops):
            make_listing(product, make_retailer(f"Shop {Listing.objects.count()}"), price=price, title=name)
        return product

    def test_the_ten_tins_have_ten_keys(self):
        keys = {}
        for full, others in TINS.items():
            keys[full] = match_key(f"Mini Tins {full} 30th Celebration", "pokemon")
            for name in others:
                self.assertEqual(match_key(f"30th Celebration Mini Tin {name}", "pokemon"), keys[full], name)
        self.assertEqual(len(set(keys.values())), 10)
        # Pikachu alone could be either, and no design is any.
        for name in ("30th Celebration Mini Tin Pikachu", "30th Celebration Mini Tin", "30th Celebration Night Mini Tin"):
            self.assertNotIn(match_key(name, "pokemon"), keys.values())

    def test_the_tidy_joins_them_and_a_read_makes_no_more(self):
        night = self.tin("Mini Tins Pikachu & Toxtricity 30th Celebration", shops=2)
        day = self.tin("Mini Tins Pikachu & Vivillon 30th Celebration", shops=2)
        either = self.tin("30th Celebration Mini Tin Pikachu")
        self.tin("30th Celebration Mini Tin Pikachu (Night)")
        self.tin("30th Celebration Mini Tin Pikachu (Day)")
        call_command("merge_duplicates", verbosity=0)
        self.assertEqual(set(Product.objects.filter(is_active=True)), {night, day, either})
        self.assertEqual((night.listings.count(), day.listings.count()), (3, 3))
        shop = make_retailer("Reader")
        apply_offers(shop, [Offer(title=f"Pokemon 30th Celebration Mini Tin Pikachu ({scene})", price=Decimal("18.00"),
                                  url=f"https://r.example/{scene}") for scene in ("Night", "Day")], complete=False)
        self.assertEqual(Product.objects.filter(is_active=True).count(), 3)
        self.assertEqual(set(shop.listings.values_list("product", flat=True)), {night.pk, day.pk})

    def test_another_sets_tin_by_one_of_its_pokemon(self):
        heroes = make_set(self.game, name="Ascended Heroes", slug="ascended-heroes")
        riolu = self.tin("Ascended Heroes Mini Tin Riolu & Darumaka", heroes, shops=2)
        zorua = self.tin("Ascended Heroes Mini Tin Zorua & Cramorant", heroes)
        plain = self.tin("Ascended Heroes Mini Tin", heroes)
        self.tin("Ascended Heroes Mini Tin Riolu", heroes)
        call_command("merge_duplicates", verbosity=0)
        self.assertEqual(set(Product.objects.filter(is_active=True)), {riolu, zorua, plain})
        apply_offers(make_retailer("Reader"), [Offer(title="Pokemon Ascended Heroes Mini Tin Zorua", price=Decimal("12"),
                                                     url="https://r.example/z")], complete=False)
        self.assertEqual(Product.objects.filter(is_active=True).count(), 3)
        self.assertEqual(zorua.listings.count(), 2)

    def test_a_pokemon_on_two_tins_is_left_apart(self):
        heroes = make_set(self.game, name="Ascended Heroes", slug="ascended-heroes")
        for name in ("Pikachu & Tepig", "Pikachu & Riolu", "Pikachu"):
            self.tin(f"Ascended Heroes Mini Tin {name}", heroes)
        call_command("merge_duplicates", verbosity=0)
        self.assertEqual(Product.objects.filter(is_active=True).count(), 3)


class VaultTests(TestCase):
    def test_riftbounds_vault_is_one_product_of_its_own_type_however_a_shop_names_it(self):
        """The owner, 28 Dec 2026: "Maybe we need to have that category for that card type"."""
        from .types import type_label

        game = make_game("Riftbound", slug="riftbound")
        make_set(game, "Radiance")
        titles = ("Riftbound: League of Legends TCG - Radiance - Vault", "Riftbound Radiance Vault Bundle",
                  "Riftbound Radiance Vault Box", "Riftbound Radiance Booster Vault", "Riftbound Radiance Vault Bundle Box",
                  "Riftbound Radiance Booster Box")
        for n, title in enumerate(titles):
            apply_offers(make_retailer(f"Shop {n}"), [
                Offer(title=title, price=Decimal("45.00") if "Vault" in title else Decimal("110.00"),
                      url=f"https://shop{n}.example/products/x")], complete=False)
        self.assertEqual(sorted(Product.objects.filter(game=game).values_list("name", "product_type")),
                         [("Radiance Booster Box", "booster_box"), ("Radiance Vault Bundle", "bundle")])
        self.assertEqual(Listing.objects.filter(product__name="Radiance Vault Bundle").count(), 5)
        self.assertEqual(type_label("riftbound", "bundle"), "Vault bundle")
        self.assertIsNone(classify("Riftbound Radiance Vault Bundle Case (6 Vaults)"))
        # A page made before is named and filed the same way by the hourly tidy.
        old = make_product(make_set(game, "Unleashed", slug="unleashed", code="UNL"), name="Unleashed Booster Vault", slug="unl-vault", product_type="booster_pack")
        make_listing(old, make_retailer("Old Shop"), price="45.00")
        call_command("tidy_catalogue", verbosity=0)
        call_command("set_types", verbosity=0)
        old.refresh_from_db()
        self.assertEqual((old.name, old.product_type), ("Unleashed Vault Bundle", "bundle"))
        # Another game's shop or set with the word is left alone.
        self.assertEqual(classify("Pokemon Shiny Vault Booster Pack").product_type, "booster_pack")
