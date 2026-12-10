"""One booster box page for each set, size and edition. The owner, 10 Dec 2026, of Delta Reign's Booster Box (33 shops)
beside "Booster Display (36 Packs Factory Sealed Box)", "Booster Display CDU" and "36 Count Booster Box", and a "18 Count
Half Booster Box" beside its Half Booster Box: "Stop making new pages for products that have a stupid name or description
how are these getting through? Honestly we cannot keep on allowing so many duplicates." Each name carried one shop word
the rules took for part of the product, so the read made a page of it and the hourly merge never even paired it."""

from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from . import matching
from .classify import clean_name, tidy_name
from .importers import Offer, apply_offers, set_box
from .classify import Sealed
from .management.commands import merge_duplicates as md
from .models import Listing, Product, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set

FULL = "Delta Reign Booster Box"
HALF = "Delta Reign Half Booster Box"


class NamesTests(SimpleTestCase):
    def test_a_boxs_shop_words_come_off_its_name(self):
        for name, cleaned in (("Delta Reign Booster Display (36 Packs Factory Sealed Box)", "Delta Reign Booster Display"),
                              ("Delta Reign Booster Display CDU", "Delta Reign Booster Display"),
                              ("Delta Reign 36 Count Booster Box", FULL),
                              ("Delta Reign 18 Count Half Booster Box", HALF),
                              ("Delta Reign Booster Box [Counter Display]", FULL),
                              ("Factory Sealed Delta Reign Booster Box", FULL)):
            with self.subTest(name=name):
                self.assertEqual(tidy_name(name), cleaned)
                self.assertEqual(clean_name(f"Pokemon TCG: {name}", "pokemon"), cleaned)

    def test_words_that_say_which_product_stay(self):
        # A display of sleeved packs is called a CDU and nothing else; a half box's count without "Half" is all that
        # says half.
        for name in ("Delta Reign Sleeved Booster CDU", "Delta Reign 18 Count Booster Box", "Delta Reign Booster Box Case"):
            with self.subTest(name=name):
                self.assertEqual(tidy_name(name), name)

    def test_the_keys_agree_so_a_shop_title_finds_the_page(self):
        full = matching.match_key(FULL, "pokemon")
        for title in ("Delta Reign Booster Display (36 Packs Factory Sealed Box)", "Delta Reign Booster Display CDU",
                      "Delta Reign 36 Count Booster Box", "Delta Reign 36-Count Booster Box"):
            with self.subTest(title=title):
                self.assertEqual(matching.match_key(title, "pokemon"), full)
                self.assertFalse(matching.numbers_differ(FULL, title, "pokemon"))
        self.assertEqual(matching.match_key("Delta Reign 18 Count Half Booster Box", "pokemon"), matching.match_key(HALF, "pokemon"))
        self.assertTrue(matching.numbers_differ(FULL, "Delta Reign 18 Count Booster Box", "pokemon"))


class OneBoxTests(SimpleTestCase):
    def test_a_sets_one_box_whatever_else_the_shop_calls_it(self):
        for game, ours, theirs in (("pokemon", "Booster Box", "Booster Display CDU"),
                                   ("pokemon", "Booster Box", "Booster Box Stock Clearance Item"),
                                   ("pokemon", "Half Booster Box", "18 Count Half Booster Box"),
                                   ("magic-the-gathering", "Play Booster Box", "Play Booster Display Wholesale")):
            with self.subTest(theirs=theirs):
                self.assertTrue(matching.one_box(ours, theirs, game))
                self.assertTrue(matching.one_box(theirs, ours, game))

    def test_another_size_edition_unit_or_kind_is_another_product(self):
        for game, ours, theirs in (("pokemon", "Booster Box", "Half Booster Box"),
                                   ("pokemon", "Booster Box", "Booster Box 18 Count"),
                                   ("pokemon", "Booster Box", "Booster Box Case"),
                                   ("pokemon", "Booster Box", "Enhanced Booster Box"),
                                   ("pokemon", "Booster Box", "Pokemon Center Booster Box"),
                                   ("pokemon", "Booster Box", "Booster Box (No Shrink)"),
                                   ("pokemon", "Booster Box", "Booster Box Damaged"),
                                   ("pokemon", "Booster Box", "Booster Box + Promo"),
                                   ("pokemon", "Booster Box", "2x Booster Box"),
                                   ("pokemon", "Booster Box", "Booster Box (Japanese)"),
                                   ("pokemon", "Booster Box", "Booster Pack"),
                                   ("pokemon", "Booster Box", "Booster Bundle"),
                                   ("flesh-and-blood", "Booster Box", "Booster Box (1st Edition)"),
                                   ("magic-the-gathering", "Play Booster Box", "Collector Booster Box")):
            with self.subTest(theirs=theirs):
                self.assertFalse(matching.one_box(ours, theirs, game))
                self.assertFalse(matching.one_box(theirs, ours, game))


class ReadTests(TestCase):
    def setUp(self):
        self.pokemon = make_game("Pokémon", "pokemon")
        self.delta = make_set(self.pokemon, "Delta Reign", "delta-reign")
        self.box = make_product(self.delta, FULL, slug="delta-reign-booster-box", product_type="booster_box")
        self.half = make_product(self.delta, HALF, slug="delta-reign-half-booster-box", product_type="booster_box")
        make_listing(self.box, make_retailer("Harbour Games"), price="150.00")
        self.shop = make_retailer("Quay Cards", source_type=Retailer.Source.SHOPIFY, source_url="https://quay.example")

    def read(self, title, price="159.99"):
        url = f"https://quay.example/products/{len(title)}"
        apply_offers(self.shop, [Offer(title=title, url=url, price=Decimal(price), shop_type="Booster Box", vendor="Pokemon")],
                     complete=False)
        return Listing.objects.get(url=url).product

    def test_a_box_named_any_other_way_goes_on_the_sets_box_page(self):
        for title in ("Pokemon TCG: Mega Evolution Delta Reign Booster Display CDU",
                      "Delta Reign Booster Display (36 Packs Factory Sealed Box)",
                      "Pokémon Delta Reign 36 Count Booster Box",
                      "Pokemon Delta Reign Booster Display Box Stock Clearance Item"):
            with self.subTest(title=title):
                self.assertEqual(self.read(title), self.box)
        self.assertEqual(self.read("Pokemon Delta Reign 18 Count Half Booster Box", "99.99"), self.half)
        self.assertEqual(Product.objects.filter(product_set=self.delta).count(), 2)

    def test_another_edition_still_gets_its_own_page(self):
        enhanced = self.read("Pokemon Delta Reign Enhanced Booster Box", "180.00")
        self.assertNotIn(enhanced, (self.box, self.half))
        self.assertEqual(enhanced.name, "Delta Reign Enhanced Booster Box")

    def test_never_a_page_the_owner_said_this_is_not_and_never_without_a_set(self):
        sealed = Sealed(game="pokemon", product_type="booster_box", name="Delta Reign Booster Display CDU")
        self.assertEqual(set_box(sealed), self.box.pk)
        self.assertIsNone(set_box(sealed, refused=(self.box.pk,)))
        self.assertIsNone(set_box(Sealed(game="pokemon", product_type="booster_box", name="Unknown Set Booster Box")))
        # Not an Elite Trainer Box: a set can have two, told apart by the Pokémon on them.
        self.assertIsNone(set_box(Sealed(game="pokemon", product_type="elite_trainer_box", name="Delta Reign ETB CDU")))


class HourlyMergeTests(TestCase):
    def setUp(self):
        pokemon = make_game("Pokémon", "pokemon")
        self.delta = make_set(pokemon, "Delta Reign", "delta-reign")

    def product(self, name, shops=1, product_set=None):
        product = make_product(product_set or self.delta, name, slug=name.lower().replace(" ", "-").replace("(", "")
                               .replace(")", ""), product_type="booster_box")
        for n in range(shops):
            make_listing(product, make_retailer(f"{name} shop {n}"), price="150.00",
                         url=f"https://shop{n}.example/{product.slug}")
        return product

    def test_the_duplicates_already_live_merge_into_the_sets_box_and_the_others_stay(self):
        box = self.product(FULL, shops=3)
        half = self.product(HALF, shops=2)
        for name in ("Delta Reign Booster Display (36 Packs Factory Sealed Box)", "Delta Reign Booster Display CDU",
                     "Delta Reign 36 Count Booster Box", "Delta Reign Booster Display Stock Clearance Item"):
            self.product(name)
        self.product("Delta Reign 18 Count Half Booster Box")
        enhanced = self.product("Delta Reign Enhanced Booster Box")
        call_command("tidy_catalogue", stdout=StringIO())
        call_command("merge_duplicates", stdout=StringIO())
        shown = dict(Product.objects.filter(product_set=self.delta, is_active=True).values_list("pk", "name"))
        self.assertEqual(shown, {box.pk: FULL, half.pk: HALF, enhanced.pk: "Delta Reign Enhanced Booster Box"})
        self.assertEqual(box.listings.count(), 7)
        self.assertEqual(half.listings.count(), 3)

    def test_the_pair_is_offered_when_a_shop_in_the_way_keeps_it_from_merging(self):
        box = self.product(FULL)
        odd = self.product("Delta Reign Booster Display Stock Clearance Item")
        both = make_retailer("Lists Both")
        make_listing(box, both, price="150.00", url="https://both.example/a")
        make_listing(odd, both, price="140.00", url="https://both.example/b")
        pairs = {frozenset((keep.pk, other.pk)) for keep, other in md.duplicate_pairs()}
        self.assertIn(frozenset((box.pk, odd.pk)), pairs)

    def test_two_boxes_each_with_a_name_of_its_own_stay_two(self):
        # Without the set's plain box nothing meets, and with it the two named ones are never merged into each other.
        alpha = self.product("Delta Reign Kanto Booster Box")
        beta = self.product("Delta Reign Johto Booster Box")
        call_command("merge_duplicates", stdout=StringIO())
        self.assertEqual(set(Product.objects.filter(is_active=True).values_list("pk", flat=True)), {alpha.pk, beta.pk})
        self.assertTrue(md.box_names_differ(alpha, beta))

    def test_a_box_filed_under_the_wrong_set_never_joins_its_box(self):
        box = self.product(FULL, shops=2)
        wrong = self.product("Stellar Crown Booster Display")   # filed under Delta Reign by mistake
        call_command("merge_duplicates", stdout=StringIO())
        self.assertTrue(Product.objects.get(pk=wrong.pk).is_active)
        self.assertNotIn(frozenset((box.pk, wrong.pk)),
                         {frozenset((keep.pk, other.pk)) for keep, other in md.duplicate_pairs()})
        self.assertTrue(md.names_set("Mega Evolution Delta Reign Booster Box", self.delta))
        self.assertFalse(md.names_set("Stellar Crown Booster Display", self.delta))

    def test_not_a_chinese_box_or_one_of_another_set(self):
        other_set = make_set(self.delta.game, "Ascended Heroes", "ascended-heroes")
        self.product(FULL)
        self.product("Ascended Heroes Booster Display CDU", product_set=other_set)
        chinese = self.product("Delta Reign Booster Box (Simplified Chinese)")
        self.assertEqual(md.box_key(chinese, "zh-hans"), "")
        call_command("merge_duplicates", stdout=StringIO())
        self.assertEqual(Product.objects.filter(is_active=True).count(), 3)
