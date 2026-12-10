"""A single pack priced on a booster box's page. The owner, 10 Dec 2026, with Dice and Dumplings' "The Hobbit™ Play
Booster | Magic: The Gathering" at £12 delivered on our Hobbit Play Booster Box beside 17 shops at about £180, and its
Reality Fracture pack on that box: "it consistently gets booster box and booster pack messed up, and then it's like,
oh, I've got a wrong price, and it's obviously not the same thing when you look at the picture or the fact that it just
says booster." A title was read as a pack only when "booster" was its last word, and every title of that shop ends
with the game's name."""

from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from . import matching
from .classify import classify, clean_name
from .importers import Offer, apply_offers
from .models import DailyLowestPrice, Listing, Product, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set

BOX = "Universes Beyond: The Hobbit Play Booster Box"
PACK_TITLE = "The Hobbit™ Play Booster | Magic: The Gathering"
BOX_TITLE = "The Hobbit™ Play Booster Box | Magic: The Gathering"
PACK_URL = "https://diceanddumplings.co.uk/products/mtg-hobbit-play-booster"
BOX_URL = "https://diceanddumplings.co.uk/products/mtg-hobbit-play-booster-display"


class UnitTests(SimpleTestCase):
    def test_a_title_that_ends_on_booster_is_a_pack_whatever_the_shop_writes_after_it(self):
        for title in (PACK_TITLE, "Reality Fracture Play Booster | Magic: The Gathering",
                      "Reality Fracture Play Booster - Magic the Gathering", "Reality Fracture Play Booster (English)",
                      "Reality Fracture Play Booster [Pre-Order]", "Reality Fracture Play Booster MTG",
                      "Surging Sparks Booster - Pokemon TCG", "One Piece OP-11 Booster | One Piece Card Game",
                      "Fabled Booster (Sealed) - EN", "Reality Fracture Play Booster"):
            with self.subTest(title=title):
                self.assertEqual(matching.units(matching.shop_title(title)), {"pack"})
                self.assertEqual(matching.sold_as_another_unit(BOX, title), "another unit of sale")
                # Refused whichever reason comes first: a pack of another game is "another game" before it is a pack.
                self.assertTrue(matching.contradiction(BOX, title, game="magic-the-gathering"))
        self.assertEqual(matching.contradiction(BOX, PACK_TITLE, game="magic-the-gathering"), "another unit of sale")

    def test_a_box_is_still_a_box_and_a_title_that_names_no_unit_still_names_none(self):
        for title in (BOX_TITLE, "Reality Fracture Play Booster Display MTG",
                      "The Hobbit Play Booster (30 Packs) | Magic: The Gathering", "The Hobbit Booster Box - Magic: The Gathering"):
            with self.subTest(title=title):
                self.assertIn("box", matching.units(matching.shop_title(title)))
                self.assertEqual(matching.sold_as_another_unit(BOX, title), "")
        # Thirty boosters are not one: a count or a plural after "booster" is not the end of a pack's title.
        for title in ("The Hobbit Play Booster x30 | Magic: The Gathering", "The Hobbit Play Boosters"):
            with self.subTest(title=title):
                self.assertEqual(matching.units(matching.shop_title(title)), frozenset())
                self.assertEqual(matching.sold_as_another_unit(BOX, title), "")

    def test_the_game_comes_off_a_titles_end_only_after_a_separator(self):
        self.assertEqual(matching.shop_title(PACK_TITLE), "The Hobbit™ Play Booster")
        self.assertEqual(matching.shop_title("Surging Sparks Booster Bundle - Pokemon TCG"), "Surging Sparks Booster Bundle")
        self.assertEqual(matching.shop_title("Fabled Booster Box (Disney Lorcana)"), "Fabled Booster Box")
        # A product's own words are kept: no separator, no game.
        self.assertEqual(matching.shop_title("Secrets of Magic Booster Box"), "Secrets of Magic Booster Box")
        self.assertEqual(matching.shop_title("World of One Piece Booster Box"), "World of One Piece Booster Box")
        # With the game off its end the shop's box is our box by name.
        self.assertEqual(matching.score("The Hobbit Play Booster Box", BOX_TITLE, game="magic-the-gathering"), 100)

    def test_a_new_products_name_carries_neither_the_game_nor_the_makers_marks(self):
        self.assertEqual(clean_name(PACK_TITLE, "magic-the-gathering"), "The Hobbit Play Booster")
        self.assertEqual(clean_name(BOX_TITLE, "magic-the-gathering"), "The Hobbit Play Booster Box")
        sealed = classify(PACK_TITLE, "Booster Pack", "Wizards of the Coast", ("format:Booster Pack",), Decimal("7.00"))
        self.assertEqual((sealed.product_type, sealed.name), ("booster_pack", "The Hobbit Play Booster"))


class PackOnTheBoxTests(TestCase):
    def setUp(self):
        magic = make_game("Magic: The Gathering", "magic-the-gathering")
        self.hobbit = make_set(magic, "The Hobbit", "the-hobbit")
        self.box = make_product(self.hobbit, BOX, slug="hobbit-play-booster-box", product_type="booster_box")
        self.shop = make_retailer("Dice and Dumplings", source_type=Retailer.Source.SHOPIFY,
                                  source_url="https://diceanddumplings.co.uk")

    def test_a_pack_page_linked_to_the_box_never_prices_it(self):
        make_listing(self.box, self.shop, url=PACK_URL, price="154.95", title=BOX_TITLE)
        found, updated, unmatched = apply_offers(self.shop, [Offer(title=PACK_TITLE, url=PACK_URL, price=Decimal("7.00"))],
                                                 complete=False)
        self.assertEqual(updated, 0)
        self.assertTrue(any(f"another unit of sale, not {BOX}" in line for line in unmatched), unmatched)
        self.assertEqual(Listing.objects.get(product=self.box).price, Decimal("154.95"))

    def test_the_hourly_tidy_takes_the_pack_off_the_box_and_the_next_read_gives_it_its_own_page(self):
        # As the live site held it: the box's listing at this shop carrying the pack's page, title and price.
        make_listing(self.box, self.shop, url=PACK_URL, price="7.00", delivery="5.00", title=PACK_TITLE)
        call_command("tidy_listings", stdout=StringIO())
        self.assertFalse(Listing.objects.filter(product=self.box).exists())
        apply_offers(self.shop, [Offer(title=PACK_TITLE, url=PACK_URL, price=Decimal("7.00"), shop_type="Booster Pack"),
                                 Offer(title=BOX_TITLE, url=BOX_URL, price=Decimal("154.95"), shop_type="Booster Box")],
                     complete=True)
        pack = Product.objects.get(name="The Hobbit Play Booster")
        self.assertEqual(pack.product_type, "booster_pack")
        self.assertEqual(Listing.objects.get(product=pack).price, Decimal("7.00"))
        # And the shop's own box page prices the box.
        box_listing = Listing.objects.get(product=self.box)
        self.assertEqual((box_listing.url, box_listing.price), (BOX_URL, Decimal("154.95")))

    def test_a_read_that_comes_before_the_tidy_ends_in_the_same_place(self):
        make_listing(self.box, self.shop, url=PACK_URL, price="7.00", delivery="5.00", title=PACK_TITLE)
        offers = [Offer(title=PACK_TITLE, url=PACK_URL, price=Decimal("7.00"), shop_type="Booster Pack"),
                  Offer(title=BOX_TITLE, url=BOX_URL, price=Decimal("154.95"), shop_type="Booster Box")]
        apply_offers(self.shop, offers, complete=True)
        call_command("tidy_listings", stdout=StringIO())
        apply_offers(self.shop, offers, complete=True)
        self.assertEqual(list(Listing.objects.filter(product=self.box).values_list("url", "price")),
                         [(BOX_URL, Decimal("154.95"))])
        pack = Product.objects.get(name="The Hobbit Play Booster")
        self.assertEqual(list(pack.listings.values_list("url", "price")), [(PACK_URL, Decimal("7.00"))])

    def test_the_days_the_pack_set_leave_the_boxs_price_history_and_the_days_it_was_the_box_stay(self):
        today = timezone.localdate()
        make_listing(self.box, make_retailer("Harbour Games"), price="180.00", title="The Hobbit Play Booster Box")
        # The shop's box listing was the cheapest at £159.95 delivered, then took its pack's page and price.
        wrong = make_listing(self.box, self.shop, url=PACK_URL, price="7.00", delivery="5.00", title=PACK_TITLE)
        for back, price in ((5, "159.95"), (4, "159.95"), (3, "10.50"), (2, "12.00"), (1, "12.00"), (0, "12.00")):
            DailyLowestPrice.objects.create(product=self.box, date=today - timedelta(days=back), price=Decimal(price),
                                            set_by=wrong.pk)
        # A run that only reports takes nothing out.
        call_command("tidy_listings", "--dry-run", stdout=StringIO())
        self.assertEqual((self.box.daily_prices.count(), Listing.objects.filter(pk=wrong.pk).count()), (6, 1))
        call_command("tidy_listings", stdout=StringIO())
        self.assertEqual(dict(self.box.daily_prices.values_list("date", "price")), {
            today - timedelta(days=5): Decimal("159.95"), today - timedelta(days=4): Decimal("159.95"),
            today: Decimal("180.00"),   # worked out again from the shops that still count
        })
