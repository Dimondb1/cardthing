"""Single cards a shop names by number, rarity and art, then the set they came from (classify.NOT_PRODUCT_PATTERN).
About twenty were product pages Google showed, read as the set's booster pack, collection or deck (the owner, 28 Nov
2026, from Search Console: "prb02-003-luckyroux-rare-alternative-art-foil-... is a single card, not a sealed
product")."""

from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase

from .classify import NOT_SEALED, classify
from .models import Product, RemovedProduct
from .testing import make_game, make_listing, make_retailer, make_set

SINGLES = [
    "PRB02-003 LuckyRoux (Rare) (Alternative Art) (Foil) - English One Piece TCG Card - PRB02 One Piece Card The Best "
    "Premium Booster Vol 2",
    "EB02-054 Sanji (Rare) (Alternative Art) - English One Piece TCG Card - EB02 Anime 25th Collection",
    "EB02-010 MonkeyDLuffy (Leader) - English One Piece TCG Card - EB02 Anime 25th Collection",
    "OP06-022 Yamato (Leader) - English One Piece TCG Card - ST28 Starter Deck Green/Yellow Yamato",
    "OP01-033 Izo Uncommon Alt Art 2 - English One Piece TCG Card - PRB01 One Piece Card The Best Premium Booster",
    "ST04-016 Blast Breath Common Textured Foil - English One Piece TCG Card - PRB01 Premium Booster",
    "EX1-066 Analog Youth (Rare) (Alternative Art) Digimon Card - BT21 Booster World Convergence BT21 Limited Card Pack",
    "LM-056 Image Training (Promo) Digimon Card - LM07 Limited Card Pack Another Knight",
    "RB1-033 Kiyoshiro Higashimitarai (Rare) (Box Topper) Digimon Card - RB01 Resurgence Booster",
]
SEALED = [
    "One Piece Card The Best Premium Booster Box PRB-01",
    "One Piece Card Game PRB02 Premium Booster Vol 2 Booster Box",
    "One Piece Card Game EB02 Anime 25th Collection Booster Box",
    "One Piece Card Game ST28 Starter Deck Green/Yellow Yamato",
    "One Piece Card Game OP-01 Romance Dawn Booster Box",
    "Digimon Card Game BT21 World Convergence Booster Box",
    "Pokemon TCG Mega Evolution Pitch Black Booster Box",
]


class TitleTests(SimpleTestCase):
    def test_a_single_card_is_never_a_product(self):
        for title in SINGLES:
            with self.subTest(title=title):
                self.assertTrue(NOT_SEALED.search(title))
                self.assertIsNone(classify(title, "", "", (), 3))

    def test_the_sealed_products_of_those_sets_still_are(self):
        for title in SEALED:
            with self.subTest(title=title):
                self.assertFalse(NOT_SEALED.search(title))
                self.assertIsNotNone(classify(title, "", "", (), 90))
        # A card file set is a product, whatever it says of TCG cards.
        self.assertFalse(NOT_SEALED.search("Pokemon TCG Card File Set"))


class HourlyTests(TestCase):
    def test_the_hourly_tidy_takes_such_a_page_down(self):
        game = make_game(name="One Piece Card Game", slug="one-piece")
        product = Product.objects.create(
            game=game, product_set=make_set(game, name="Premium Booster Vol 2", slug="prb02", code="PRB02"),
            name="PRB02 003 LuckyRoux (Rare) (Alternative Art) (Foil) English One Piece TCG Card PRB02 One Piece Card "
                 "The Best Premium Booster Vol 2",
            slug="prb02-003-luckyroux-rare-alternative-art-foil-english-one-piece-tcg-card", product_type="booster_pack")
        # A shop lists it, so it is taken down for what it is, not for having no shop.
        make_listing(product, make_retailer("Harbour Games"))
        out = StringIO()
        call_command("tidy_catalogue", stdout=out)
        self.assertIn("removed (not sealed)", out.getvalue())
        self.assertFalse(Product.objects.filter(pk=product.pk).exists())
        # Its address answers 410 Gone, so Google drops it.
        self.assertTrue(RemovedProduct.objects.filter(slug=product.slug).exists())
        self.assertEqual(self.client.get(f"/products/{product.slug}/").status_code, 410)
