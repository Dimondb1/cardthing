"""A shop's advert round a product's name never makes it a page of its own. A brief the owner sent on 22 Dec 2026 led to
One Piece's The Time of Battle booster box on five pages: "The Time Of Battle OP16", "2026 Bandai One Piece The Time Of
Battle Booster Box", "Shop One Piece OP 16 Booster Box UK Best Choice 2026" and "Booster Box (OP-16)" beside its own."""

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from .classify import tidy_name
from .importers import Offer, apply_offers
from .matching import own_name_off
from .models import Product, ProductAlias
from .testing import make_game, make_listing, make_product, make_retailer, make_set


class NamesTests(SimpleTestCase):
    def test_the_advert_comes_off(self):
        for name, cleaned in (
                ("Shop One Piece OP 16 Booster Box UK Best Choice 2026", "One Piece OP 16 Booster Box"),
                ("Shop Riftbound Origins Booster Box UK 24 Packs New", "Riftbound Origins Booster Box"),
                ("Available Lorcana Fabled Booster Box For Sale 2026", "Lorcana Fabled Booster Box"),
                ("Destined Rivals Booster Box 2026", "Destined Rivals Booster Box"),
                ("LIMITED STOCK Pitch Black Booster Box", "Pitch Black Booster Box"),
                ("Pitch Black Booster Box (Limited Stock)", "Pitch Black Booster Box"),
                ("White Flare Booster Bundle Japanese 2026", "White Flare Booster Bundle Japanese"),
                ("2026 Bandai One Piece The Time Of Battle Booster Box", "One Piece The Time Of Battle Booster Box")):
            with self.subTest(name=name):
                self.assertEqual(tidy_name(name), cleaned)

    def test_a_year_or_word_that_says_which_product_stays(self):
        for name in ("Trick or Trade Booster Pack 2025", "Holiday Calendar 2025", "Core Set 2020 Booster Box",
                     "2024 World Championships Deck Sakuya Ota", "2024 Topps Finest Football Hobby Box",
                     "2023 Bandai Card Games Fest Premium Card Collection", "Vaporeon VMAX Premium Collection Box UK Version",
                     "Destined Rivals Booster Box 36 Packs", "The Best Vol 2 Booster Box PRB02"):
            with self.subTest(name=name):
                self.assertEqual(tidy_name(name), name)


class OnePageTests(TestCase):
    def setUp(self):
        self.battle = make_set(make_game("One Piece", "one-piece"), "The Time of Battle", "op16", code="OP16")
        self.box = self.product("The Time of Battle Booster Box", "148.25", "150.00")

    def product(self, name, *prices):
        made = make_product(self.battle, name, slug=f"p{Product.objects.count()}", product_type="booster_box")
        for number, price in enumerate(prices):
            make_listing(made, make_retailer(f"Shop {made.pk} {number}"), price=price)
        return made

    def tidy(self):
        for command in ("tidy_catalogue", "merge_duplicates"):
            call_command(command, stdout=StringIO())

    def shown(self):
        return set(Product.objects.filter(is_active=True).values_list("name", flat=True))

    def test_the_hourly_tidy_puts_them_on_the_sets_box(self):
        others = [self.product(name, "189.95") for name in (
            "The Time Of Battle OP16", "2026 Bandai One Piece The Time Of Battle Booster Box",
            "Shop One Piece OP 16 Booster Box UK Best Choice 2026", "Booster Box (OP-16)")]
        self.tidy()
        self.assertEqual(self.shown(), {"The Time of Battle Booster Box"})
        self.assertEqual(self.box.listings.count(), 6)
        # Every old address leads to the page that stays.
        for other in others:
            self.assertEqual(ProductAlias.objects.get(slug=other.slug).product, self.box)

    def test_a_name_with_no_kind_is_a_box_only_at_a_boxs_price_and_only_when_it_says_nothing_more(self):
        self.product("The Time Of Battle OP16", "4.99")
        self.product("Luffy OP16", "189.95")
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertEqual(self.shown(), {"The Time of Battle Booster Box", "The Time Of Battle OP16", "Luffy OP16"})

    def test_a_japanese_box_keeps_its_own_page(self):
        self.product("2026 Bandai One Piece The Time Of Battle Booster Box Japanese", "60.44")
        self.tidy()
        self.assertEqual(self.shown(), {"The Time of Battle Booster Box", "One Piece The Time Of Battle Booster Box Japanese"})


class LiveListTests(TestCase):
    """The pages a tester found on the site for one product each (23 Dec 2026), as they were named, and the ones beside
    them that are other products."""

    def tidied(self, game, slug, set_name, code, names, product_type="booster_box"):
        """The names still shown after the hourly tidy, ``names`` being (name, price, shops)."""
        in_set = make_set(make_game(game, slug), set_name, set_name.lower().replace(" ", "-"), code=code)
        for number, (name, price, shops) in enumerate(names):
            made = make_product(in_set, name, slug=f"{slug}-{number}", product_type=product_type)
            for shop in range(shops):
                make_listing(made, make_retailer(f"{slug} {number} {shop}"), price=price)
        for command in ("tidy_catalogue", "merge_duplicates"):
            call_command(command, stdout=StringIO())
        return {product.name: product.listings.count() for product in Product.objects.filter(is_active=True)}

    def test_riftbound_origins(self):
        shown = self.tidied("Riftbound", "riftbound", "Origins", "OGN", [
            ("Set One: Origins Booster Box", "148.84", 3), ("Origins (Set 1) Booster Box", "163.94", 1),
            ("Shop Riftbound Origins Booster Box UK 24 Packs NEW", "150.00", 1), ("Set One: Origins Booster", "122.76", 1),
            ("Origins Proving Grounds", "28.37", 2), ("Origins Proving Grounds Box Set", "29.99", 1),
            ("Set 1 Origins Booster Display (2nd Print)", "180.00", 1), ("Origins Korean Booster Box", "39.99", 1),
            ("Origins Korean Booster Box Sealed Box 24 Packs", "62.45", 1),
            ("League of Legends Origins Booster Box (Cosmetic Damage)", "119.95", 1)])
        self.assertEqual(shown["Origins Booster Box"], 6)
        self.assertEqual(shown["Origins Korean Booster Box"], 2)
        # A £28 starter box is never the £148 booster box said another way.
        self.assertIn("Origins Proving Grounds", shown)
        self.assertIn("Origins Booster Display (2nd Print)", shown)
        self.assertIn("League of Legends Origins Booster Box (Cosmetic Damage)", shown)

    def test_riftbound_spiritforged(self):
        self.assertEqual(self.tidied("Riftbound", "riftbound", "Spiritforged", "SFD", [
            ("Spiritforged Booster Box", "99.99", 3), ("Set 2 Spiritforged Booster Display", "99.95", 2),
            ("Spiritforged Booster Box Riftbound: League of Legends TCG G20", "180.00", 1),
            ("League of Legends Trading Card Game Spiritforged", "120.00", 1), ("Spiritforged SFD Booster Box", "124.95", 1),
            ("League of Legends Spiritforged Booster Box (released on 20th Feb)", "133.99", 1),
        ]), {"Spiritforged Booster Box": 9})

    def test_destined_rivals(self):
        self.assertEqual(self.tidied("Pokémon", "pokemon", "Destined Rivals", "SV10", [
            ("Scarlet & Violet 10 Destined Rivals Booster Box", "292.50", 3), ("Destined Rivals Booster Box G20", "305.00", 1),
            ("Destined Rivals Booster Box Limited to One Per Person", "284.00", 1),
            ("Scarlet & Violet Destined Rivals Booster Box 2026", "280.00", 1), ("Destined Rivals Half Booster Box", "129.42", 1),
            ("Scarlet & Violet Destined Rivals Booster Box (German)", "483.99", 1),
        ]), {"Scarlet & Violet 10 Destined Rivals Booster Box": 6, "Destined Rivals Half Booster Box": 1,
             "Scarlet & Violet Destined Rivals Booster Box (German)": 1})

    def test_ascended_heroes(self):
        self.assertEqual(self.tidied("Pokémon", "pokemon", "Ascended Heroes", "ME2.5", [
            ("Mega Evolution Ascended Heroes Elite Trainer Box", "102.88", 3),
            ("Shop Ascended Heroes Elite Trainer Box Pokémon Ascended Heroes Elite Trainer Box", "99.00", 1),
            ("Ascended Heroes Pokémon Center Elite Trainer Box English", "249.99", 2),
            ("Ascended Heroes Pokemon Center Elite Trainer Box (Exclusive)", "213.99", 1),
        ], "elite_trainer_box"), {"Mega Evolution Ascended Heroes Elite Trainer Box": 4,
                                  "Ascended Heroes Pokémon Center Elite Trainer Box": 3})

    def test_lorcana_fabled(self):
        self.assertEqual(self.tidied("Disney Lorcana", "lorcana", "Fabled", "", [
            ("Fabled Booster Box", "89.99", 2), ("Available Lorcana Fabled Booster Box For Sale 2026", "120.00", 1),
            ("Fabled Booster Pack Display (24) Set 9", "100.00", 1),
            ("Booster Pack Display (24pcs @ £4.99 each) Set 9 Fabled", "119.76", 1)]), {"Fabled Booster Box": 5})


class ShopNameSpeltAnotherWayTests(TestCase):
    """Trainer's Haven ends every title "- Trainer's Haven" and was added as "Trainershaven", so each of its products had
    a page of its own and its £269.99 Destined Rivals box was never on the box's page, which led with £292.50."""

    def setUp(self):
        self.set = make_set(make_game("Pokémon", "pokemon"), "Destined Rivals", "destined-rivals", code="SV10")
        self.box = make_product(self.set, "Scarlet & Violet 10 Destined Rivals Booster Box", slug="box",
                                product_type="booster_box")
        for number in range(3):
            make_listing(self.box, make_retailer(f"Shop {number}"), price=str(292 + number))

    def test_the_name_comes_off_however_either_of_us_spells_it(self):
        for shop, title in (("Trainershaven", "Destined Rivals Booster Box - Trainer's Haven"),
                            ("Trainer's Haven", "Destined Rivals Booster Box - Trainer’s Haven"),
                            ("Trainer's Haven", "Destined Rivals Booster Box | Trainershaven"),
                            ("Sleepyfoxcards", "Sleepy Fox Cards - Destined Rivals Booster Box")):
            with self.subTest(shop=shop, title=title):
                self.assertEqual(own_name_off(title, shop), "Destined Rivals Booster Box")
        for shop, title in (("Haven", "Destined Rivals Booster Box Trainers"),
                            ("Trainershaven", "Destined Rivals Elite Trainer Box"),
                            ("Ember Vault", "Vault of Embers Booster Box")):
            with self.subTest(shop=shop, title=title):
                self.assertEqual(own_name_off(title, shop), title)

    def test_its_price_goes_on_the_products_page(self):
        haven = make_retailer("Trainershaven", source_type="website", source_url="https://haven.example/")
        apply_offers(haven, [Offer(title="Pokemon Destined Rivals Booster Box - Trainer's Haven",
                                   url="https://haven.example/destined-rivals-booster-box/", price=Decimal("269.99"))],
                     complete=False)
        self.assertEqual(haven.listings.get().product, self.box)

    def test_a_page_made_before_joins_it(self):
        haven = make_retailer("Trainershaven")
        made = make_product(self.set, "Destined Rivals Booster Box Trainer's Haven", slug="haven", product_type="booster_box")
        make_listing(made, haven, price="269.99")
        for command in ("tidy_catalogue", "merge_duplicates"):
            call_command(command, stdout=StringIO())
        self.assertEqual(haven.listings.get().product, self.box)
        self.assertEqual(ProductAlias.objects.get(slug="haven").product, self.box)
