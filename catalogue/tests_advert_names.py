"""A shop's advert round a product's name never makes it a page of its own. A brief the owner sent on 22 Dec 2026 led to
One Piece's The Time of Battle booster box on five pages: "The Time Of Battle OP16", "2026 Bandai One Piece The Time Of
Battle Booster Box", "Shop One Piece OP 16 Booster Box UK Best Choice 2026" and "Booster Box (OP-16)" beside its own."""

from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from .classify import tidy_name
from .models import Product, ProductAlias
from .testing import make_game, make_listing, make_product, make_retailer, make_set


class NamesTests(SimpleTestCase):
    def test_the_advert_comes_off(self):
        for name, cleaned in (
                ("Shop One Piece OP 16 Booster Box UK Best Choice 2026", "One Piece OP 16 Booster Box"),
                ("Shop Riftbound Origins Booster Box UK 24 Packs New", "Riftbound Origins Booster Box"),
                ("Available Lorcana Fabled Booster Box For Sale 2026", "Lorcana Fabled Booster Box"),
                ("Destined Rivals Booster Box 2026", "Destined Rivals Booster Box"),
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
