"""What is inside a product, read from the shops' own descriptions (catalogue/contents.py)."""

from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from . import contents
from .models import Listing, Product, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set

# (a shop's description, the packs it says, the cards a pack it says). Written the way UK shops write them.
DESCRIPTIONS = [
 ("Pokemon TCG Surging Sparks Booster Box - 36 Booster Packs. Each booster pack contains 10 cards.", 36, 10),
 ("Each Pokémon TCG: Scarlet & Violet—Prismatic Evolutions Elite Trainer Box includes: 9 Pokémon TCG: Scarlet & Violet—Prismatic Evolutions booster packs 1 full-art foil promo card featuring Eevee 65 card sleeves 45 Pokémon TCG Energy cards", 9, None),
 ("The Pokémon TCG: Scarlet & Violet—151 Elite Trainer Box includes: 9 Pokémon TCG: Scarlet & Violet—151 booster packs, 1 etched foil promo card, 65 card sleeves", 9, None),
 ("Scarlet & Violet 151 Booster Bundle includes 6 booster packs.", 6, None),
 ("Japanese Booster Box. 30 packs per box, 5 cards per pack.", 30, 5),
 ("Each box contains 30 packs with 5 cards in each pack", 30, 5),
 ("Contains 30 Play Boosters. Each Play Booster contains 14 Magic: The Gathering cards.", 30, 14),
 ("Collector Booster Box contains 12 Collector Boosters. Each Collector Booster contains 15 cards", 12, 15),
 ("One Piece Card Game OP-11 booster box. 24 packs per box, 12 cards per pack.", 24, 12),
 ("Lorcana booster display of 24 booster packs, each with 12 cards.", 24, None),
 ("Case of 6 booster boxes. Each booster box contains 36 packs.", None, None),
 ("Pokemon 151 Ultra Premium Collection - 16 booster packs, 3 foil promo cards", 16, None),
 ("Includes 1 of 4 promo cards and 2 booster packs", 2, None),
 ("Contains 6 Surging Sparks booster packs and 2 Stellar Crown booster packs", None, None),
 ("A tin with 4 booster packs and a coin. £24.99 RRP. 4 booster packs inside.", 4, None),
 ("Sealed booster pack. Each pack contains 10 cards.", None, 10),
 ("3 Pack Blister: 3 booster packs and 1 promo card", 3, None),
 ("36 x Booster Packs", 36, None),
 ("36x booster packs per display", 36, None),
 ("Released in 2024, this box has 36 packs", 36, None),
 ("Mystery packs. You could pull 1 of 36 booster packs", None, None),
 ("Pokemon 151 Booster Bundle (6 Packs)", 6, None),
 ("Pack of 3 booster packs", 3, None),
 ("Booster box with 24 boosters of 10 cards.", 24, 10),
 ("1 booster box containing 36 booster packs", 36, None),
 ("2 booster boxes in this bundle", None, None),
 ("Yu-Gi-Oh! Phantom Revenge Booster Box. 24 packs per box. 9 cards per pack.", 24, 9),
 ("SV10 Destined Rivals Elite Trainer Box with 9 booster packs", 9, None),
 ("Price: £2.50 per pack", None, None),
 ("EB-02 Anime 25th Collection booster box, 24 packs", 24, None),
 ("Contents: 10 booster packs, 1 player's guide", 10, None),
 ("Booster Bundle: 6 booster packs", 6, None),
 ("Contains 8 booster packs, 1 Pokemon coin, 1 code card for the Pokemon TCG Live", 8, None),
 # Collectors Kingdom's sleeved art set, 31 Oct 2026: it was read as one card a pack, and "per pack" as one pack.
 ("An art set of four sealed Pitch Black sleeved booster packs, one of each sleeve artwork. It's an easy way to collect "
  "every design from the set while still having packs to open.\nWhat's inside\n4 Mega Evolution Pitch Black sleeved "
  "booster packs, 1 of each artwork\n10 cards, 1 Basic Energy and 1 Pokémon TCG Live code card per pack\nAbout Pitch "
  "Black\nFrom the Mega Evolution era, Pitch Black is built around Mega Darkrai ex.", 4, 10),
 ("Each pack has 1 code card", None, None),
 ("1 Pokémon TCG Live code card per pack", None, None),
 ("Sleeved booster pack: 10 cards and 1 code card per pack", None, 10),
 # The owner, 2 Nov 2026: "This is not a 30 pack booster". An ordinal is never a count.
 ("30th Celebration Booster Pack Simplified Chinese TCG. 6 cards per pack.", None, 6),
 ("Pokemon 25th Anniversary Celebrations Booster Pack", None, None),
 ("1st Edition booster pack", None, None),
 ("The 2nd booster pack of the year", None, None),
 # The owner, 10 Nov 2026: "not 7 packs". A number that names a release (a volume, a series, a season) is never a count.
 ("Gem Vol 7 Sealed Simplified Chinese Booster Pack (CBB7 C)", None, None),
 ("Pokemon Gem Pack Vol.7 Simplified Chinese booster pack", None, None),
 ("Scarlet & Violet Gym Promo Vol. 10 Japanese Booster Pack", None, None),
 ("Gem Pack Volume 3 Booster Pack. 4 cards per pack.", None, 4),
 ("Special Series 15 The Legendary Vanguards Booster Pack", None, None),
 ("Legendary Duelists Season 3 1st Edition Booster Pack", None, None),
 ("Kaiju No. 8 Booster Pack", None, None),
 ("Oshi no Ko Vol 3 Japanese Booster Box. 10 packs per box.", 10, None),
 ("Gem Pack Vol 5 Booster Pack Bundle: 10 booster packs", 10, None),
 ("Ascended Heroes Collection 2 Pack Blister", 2, None),
 # A carton, or several blisters or tins multiplied out, is not counted: "12 x 2 Pack Blisters" is not 12 packs. The
 # owner's screenshot of 28 Nov 2026 pictured a set by a carton labelled "2-PACK BLISTER ... QTY: 12 per Carton".
 ("Pokemon TCG 30th Celebration 2-Pack Blister. QTY: 12 per Carton", None, None),
 ("Carton of 12 x 2-Pack Blisters", None, None),
 ("12 x 2 Pack Blisters", None, None),
 ("24 Booster Packs (12 x 2 Pack Blisters)", None, None),
 ("Counter display of 12 two-pack blisters: 24 booster packs", None, None),
 ("Mini tin display of 10 tins, each with 2 booster packs", None, None),
 ("10 x Mini Tins, 2 booster packs each", None, None),
 # A single tin naming the others to collect keeps its own count.
 ("Each mini tin contains 2 booster packs. Collect all 5 mini tins.", 2, None),
 ("", None, None),
]


class ReadingTests(TestCase):
    def test_each_description_gives_what_it_plainly_says_and_nothing_it_does_not(self):
        for text, packs, cards in DESCRIPTIONS:
            with self.subTest(text=text):
                self.assertEqual((contents.packs_in(text), contents.cards_in(text)), (packs, cards))

    def test_most_shops_must_agree(self):
        self.assertEqual(contents.agreed([36, 36, 30]), 36)
        self.assertEqual(contents.agreed([36, None, None]), 36)
        self.assertIsNone(contents.agreed([36, 30]))
        self.assertIsNone(contents.agreed([36, 30, 24]))
        self.assertIsNone(contents.agreed([None, None]))
        self.assertIsNone(contents.agreed([]))


class RefreshTests(TestCase):
    def setUp(self):
        self.box = make_product(make_set(make_game()), name="Surging Sparks Booster Box", product_type="booster_box")
        self.shops = [make_retailer(f"Shop {n}") for n in range(3)]

    def listing(self, shop, description, **kwargs):
        listing = make_listing(self.box, shop, **kwargs)
        type(listing).objects.filter(pk=listing.pk).update(description=description)
        return listing

    def refresh(self):
        changed = contents.refresh_contents()
        self.box.refresh_from_db()
        return changed

    def test_the_count_most_shops_give_is_kept_and_a_lone_dissent_is_outvoted(self):
        self.listing(self.shops[0], "36 booster packs. Each booster pack contains 10 cards.")
        self.listing(self.shops[1], "Contains 36 packs")
        self.listing(self.shops[2], "Booster box with 30 packs")
        self.assertEqual(self.refresh(), 1)
        self.assertEqual((self.box.packs_found, self.box.cards_found), (36, 10))
        self.assertEqual(self.refresh(), 0)   # written only when it changes

    def test_a_deck_and_a_box_of_a_few_packs_get_no_count_from_shops(self):
        """A test of the site, 24 Dec 2026: Commander decks "£50.24 a pack", a Japanese booster box £48.12."""
        for shop in self.shops:
            self.listing(shop, "Includes 2 booster packs of 10 cards.")
        self.refresh()
        self.assertEqual((self.box.packs_found, self.box.packs_inside), (None, None))
        Product.objects.filter(pk=self.box.pk).update(product_type="bundle")
        self.refresh()
        self.assertEqual(self.box.packs_found, 2)
        Product.objects.filter(pk=self.box.pk).update(product_type="deck")
        self.refresh()
        self.assertIsNone(self.box.packs_found)

    def test_a_display_of_tins_or_bundles_gets_no_count_from_a_single_units(self):
        """A Search Console review, 3 Dec 2026: "Verify pack counts before showing a cost per pack". "Ascended Heroes
        ME2.5 Mini Tin Display (10 Tins)" read "2 packs, £114.98 each", a single tin's count."""
        for name in ("Ascended Heroes ME2.5 Mini Tin Display (10 Tins)", "White Flare Booster Bundle Display Box",
                     "Scarlet & Violet Prismatic Evolutions 8 Tin Mini Display", "Delta Reign Build & Battle Display"):
            with self.subTest(name=name):
                Product.objects.filter(pk=self.box.pk).update(name=name, packs_found=2)
                Listing.objects.filter(product=self.box).delete()
                self.listing(self.shops[0], "Each tin contains 2 booster packs and a coin.")
                self.listing(self.shops[1], "Contains 2 booster packs")
                self.refresh()
                self.assertIsNone(self.box.packs_found)
        # A single mini tin keeps its count.
        Product.objects.filter(pk=self.box.pk).update(product_type="tin", name="Ascended Heroes Mini Tin Pikachu")
        self.refresh()
        self.assertEqual(self.box.packs_found, 2)


    def test_shops_that_disagree_evenly_give_nothing(self):
        self.listing(self.shops[0], "36 booster packs")
        self.listing(self.shops[1], "30 booster packs")
        self.refresh()
        self.assertIsNone(self.box.packs_found)

    def test_marketplaces_and_hidden_listings_are_never_read(self):
        ebay = make_retailer("eBay", source_type=Retailer.Source.EBAY)
        self.listing(ebay, "Contains 36 booster packs")
        self.listing(self.shops[0], "Contains 36 booster packs", is_active=False)
        self.refresh()
        self.assertIsNone(self.box.packs_found)

    def test_a_count_that_goes_is_taken_away(self):
        listing = self.listing(self.shops[0], "Contains 36 booster packs")
        self.refresh()
        self.assertEqual(self.box.packs_found, 36)
        type(listing).objects.filter(pk=listing.pk).update(description="A sealed box.")
        self.refresh()
        self.assertIsNone(self.box.packs_found)

    def test_the_owners_figures_win(self):
        self.listing(self.shops[0], "Contains 36 booster packs, 10 cards per pack")
        self.refresh()
        self.assertEqual((self.box.packs_inside, self.box.cards_inside), (36, 10))
        self.assertTrue(self.box.contents_from_shops)
        Product.objects.filter(pk=self.box.pk).update(packs=30, cards_per_pack=5)
        self.box.refresh_from_db()
        self.assertEqual((self.box.packs_inside, self.box.cards_inside), (30, 5))
        self.assertFalse(self.box.contents_from_shops)

    def test_a_booster_pack_is_one_pack_unless_its_name_counts_several(self):
        pack = make_product(self.box.product_set, name="Surging Sparks Booster Pack", product_type="booster_pack")
        three = make_product(self.box.product_set, name="Surging Sparks 3 Booster Packs", product_type="booster_pack")
        for product in (pack, three):
            for shop in self.shops[:2]:
                listing = make_listing(product, shop)
                type(listing).objects.filter(pk=listing.pk).update(
                    description="Each display contains 3 booster packs. 10 cards per pack.")
        contents.refresh_contents()
        pack.refresh_from_db()
        three.refresh_from_db()
        self.assertEqual((pack.packs_found, pack.cards_found), (None, 10))
        self.assertEqual((three.packs_found, three.cards_found), (3, 10))
        for name, packs, several in (("Booster Pack x3", 3, True), ("30th Celebration Booster Pack", 30, False),
                                     ("Surging Sparks 3 Booster Packs", 6, False), ("Booster Pack", 1, False),
                                     ("Gem Vol 7 Sealed Simplified Chinese Booster Pack (CBB7 C)", 7, False),
                                     ("Scarlet & Violet Gym Promo Vol 10 Japanese Booster Pack", 10, False)):
            self.assertEqual(contents.names_several_packs(name, packs), several, name)

    def test_a_volume_number_never_makes_a_pack_several(self):
        # The owner, 10 Nov 2026: "Gem Vol 7 ... Booster Pack" showed "7 packs, £0.73 a pack" because its name and its
        # shops' descriptions both said "Vol 7". It is one pack, and the price a pack and a card go with the count.
        gem = make_product(self.box.product_set, name="Gem Vol 7 Sealed Simplified Chinese Booster Pack (CBB7 C)",
                           product_type="booster_pack")
        for shop in self.shops[:2]:
            listing = make_listing(gem, shop)
            type(listing).objects.filter(pk=listing.pk).update(
                description="Pokemon Gem Pack Vol 7 Simplified Chinese booster pack. 4 cards per pack.")
        Product.objects.filter(pk=gem.pk).update(packs_found=7)   # as the live site had it
        contents.refresh_contents()
        gem.refresh_from_db()
        self.assertEqual((gem.packs_found, gem.cards_found), (None, 4))
        self.assertIsNone(gem.packs_inside)
        self.assertIsNone(contents.price_a_pack("5.08", gem.packs_inside))   # no "£0.73 a pack"

    def test_one_read_of_the_descriptions_and_one_write(self):
        for shop in self.shops:
            self.listing(shop, "Contains 36 booster packs")
        with self.assertNumQueries(3):   # the descriptions, the products, the write
            contents.refresh_contents()

    def test_the_command_and_the_hourly_tidy_run_it(self):
        self.listing(self.shops[0], "Contains 36 booster packs")
        out = StringIO()
        call_command("refresh_contents", dry_run=True, stdout=out)
        self.assertIn("1 products' packs and cards would change.", out.getvalue())
        self.box.refresh_from_db()
        self.assertIsNone(self.box.packs_found)
        call_command("refresh_contents", stdout=StringIO())
        self.box.refresh_from_db()
        self.assertEqual(self.box.packs_found, 36)
        from pathlib import Path

        from django.conf import settings

        tidy = (Path(settings.BASE_DIR) / "catalogue/management/commands/tidy_all.py").read_text()
        self.assertIn("refresh_contents(dry_run=dry_run)", tidy)
        install = (Path(settings.BASE_DIR) / "deploy/install.sh").read_text()
        self.assertIn("manage.py refresh_contents", install)


class ProductPageTests(TestCase):
    def setUp(self):
        self.box = make_product(make_set(make_game()), name="Surging Sparks Booster Box", product_type="booster_box")
        make_listing(self.box, make_retailer("Harbour Games"), price="87.00")

    def page(self):
        return self.client.get(self.box.get_absolute_url()).content.decode()

    def test_the_price_box_gives_the_price_a_pack_and_the_details_what_is_inside(self):
        Product.objects.filter(pk=self.box.pk).update(packs_found=36, cards_found=10)
        html = self.page()
        self.assertIn('<p class="buybox__packs">36 packs, £2.42 each<span aria-hidden="true"> · </span>', html)
        self.assertIn("<dt>Inside</dt><dd>36 packs of 10 cards <span class=\"muted\">(from the shops&#x27; descriptions)</span></dd>", html)
        self.assertLess(html.index("buybox__packs"), html.index('class="buy-now"'))
        # Not under the name as well: the price box says it (the owner, 12 Nov 2026, clearing clutter).
        facts = html[html.index('<p class="product-facts">'):html.index("</p>", html.index('<p class="product-facts">'))]
        self.assertNotIn("36 packs", facts)

    def test_with_no_price_the_packs_are_under_the_name(self):
        """So a set of several packs never reads as one, though no shop prices it now."""
        Product.objects.filter(pk=self.box.pk).update(packs_found=36)
        Listing.objects.filter(product=self.box).update(availability=Listing.Availability.OUT_OF_STOCK)
        html = self.page()
        self.assertNotIn("buybox__packs", html)
        self.assertRegex(html, r'<p class="product-facts">[^<]*<[^\n]*· 36 packs · English')

    def test_the_owners_figures_need_no_source(self):
        Product.objects.filter(pk=self.box.pk).update(packs=24, packs_found=36)
        html = self.page()
        self.assertIn("24 packs, £3.63 each", html)
        self.assertIn("<dt>Inside</dt><dd>24 packs</dd>", html)

    def test_one_pack_has_no_price_a_pack_and_nothing_known_shows_nothing(self):
        Product.objects.filter(pk=self.box.pk).update(packs_found=1, cards_found=10)
        html = self.page()
        # One pack: the price a card on the line, and no price a pack.
        line = html[html.index('class="buybox__packs"'):html.index("</p>", html.index('class="buybox__packs"'))]
        self.assertIn("10 cards inside", line)
        self.assertNotIn("each", line)
        self.assertIn("1 pack of 10 cards", html)
        Product.objects.filter(pk=self.box.pk).update(packs_found=None, cards_found=None)
        html = self.page()
        self.assertNotIn("buybox__packs", html)
        self.assertNotIn("<dt>Inside</dt>", html)

    def test_admin_shows_what_the_shops_say(self):
        from django.contrib.auth import get_user_model

        Product.objects.filter(pk=self.box.pk).update(packs_found=36, cards_found=10)
        self.client.force_login(get_user_model().objects.create_superuser("owner", "o@example.com", "pw"))
        html = self.client.get(reverse("admin:catalogue_product_change", args=[self.box.pk])).content.decode()
        self.assertIn("What is inside", html)
        self.assertIn("36 packs, 10 cards a pack", html)
        self.assertIn('name="packs"', html)
        self.assertIn('name="cards_per_pack"', html)


class CardTests(TestCase):
    """Product cards in lists say how many packs and what one costs, so products can be weighed at a glance."""

    def setUp(self):
        self.game = make_game()
        self.set = make_set(self.game)
        self.box = make_product(self.set, name="Surging Sparks Booster Box", product_type="booster_box",
                                packs_found=36)
        make_listing(self.box, make_retailer("Harbour Games"), price="87.00")
        self.single = make_product(self.set, name="Surging Sparks Mini Tin", product_type="tin", packs_found=1)
        make_listing(self.single, make_retailer("Tollgate TCG"), price="4.50")

    def card(self, product):
        html = self.client.get(self.set.get_absolute_url()).content.decode()
        start = html.index(f'class="card__name"><a href="{product.get_absolute_url()}"')
        start = html.rindex('<li class="card', 0, start)
        return html[start:html.index("</li>", html.index('class="card__foot"', start))]

    def test_a_card_gives_the_packs_and_the_price_a_pack(self):
        card = self.card(self.box)
        self.assertIn('Booster box<span aria-hidden="true"> · </span><span class="visually-hidden">, </span>36 packs</p>', card)
        self.assertIn('<span class="card__each">£2.42 a pack</span>', card)

    def test_one_pack_or_an_unknown_count_says_nothing(self):
        card = self.card(self.single)
        self.assertNotIn("card__each", card)
        self.assertNotIn(" packs</p>", card)
        Product.objects.filter(pk=self.box.pk).update(packs_found=None)
        self.assertNotIn("card__each", self.card(self.box))

    def test_the_price_a_pack_rounds_to_the_penny(self):
        from decimal import Decimal

        self.assertEqual(contents.price_a_pack(Decimal("87.00"), 24), Decimal("3.63"))
        self.assertEqual(contents.price_a_pack(Decimal("49.48"), 9), Decimal("5.50"))
        self.assertIsNone(contents.price_a_pack(Decimal("4.50"), 1))
        self.assertIsNone(contents.price_a_pack(None, 36))
        self.assertIsNone(contents.price_a_pack(Decimal("87.00"), None))


class BelievableTests(TestCase):
    """A price a pack is shown only where single booster packs' prices allow it (contents.believable). The owner's
    screenshot of 28 Nov 2026: a set under Sets people want now read "From £0.60 a pack" when its packs sell for about
    £4. Every product, shop and price here is fictional."""

    def setUp(self):
        from . import sanity

        self.game = make_game()
        self.set = make_set(self.game, name="30th Celebration", slug="30th-celebration", code="CEL")
        self.shop = make_retailer("Harbour Games")
        # Eight single packs make the set's band and the game's: the cheapest tenth is £4.00, so a price a pack under
        # £2.00 is not believed.
        for n in range(8):
            pack = make_product(self.set, name=f"30th Celebration Booster Pack {n}", slug=f"cel-pack-{n}",
                                product_type="booster_pack")
            make_listing(pack, self.shop, price=f"{4 + n / 4:.2f}")
        sanity.rebuild_bands()
        self.carton = make_product(self.set, name="30th Celebration 2-Pack Blister Carton", slug="cel-carton",
                                   product_type="bundle", packs_found=12, cards_found=10)
        self.box = make_product(self.set, name="30th Celebration Booster Box", slug="cel-box",
                                product_type="booster_box", packs_found=36, cards_found=10)

    def test_under_half_the_cheapest_tenth_of_single_packs_is_not_believed(self):
        from decimal import Decimal

        low = Decimal("4.00")
        self.assertIsNone(contents.believable(Decimal("0.60"), low))
        self.assertIsNone(contents.believable(Decimal("1.99"), low))
        self.assertEqual(contents.believable(Decimal("2.00"), low), Decimal("2.00"))
        self.assertEqual(contents.believable(Decimal("3.00"), low), Decimal("3.00"))
        self.assertEqual(contents.believable(Decimal("0.60"), None), Decimal("0.60"))   # no band, nothing against it
        self.assertIsNone(contents.believable(None, low))

    def test_every_price_a_pack_goes_through_it(self):
        from decimal import Decimal

        # A carton's count beside a single blister's price: £7.20 over 12 packs would be £0.60 a pack.
        self.assertIsNone(contents.product_price_a_pack(Decimal("7.20"), self.carton))
        self.assertIsNone(contents.product_pack_price(Decimal("7.20"), self.carton))
        self.assertIsNone(contents.pack_price(Decimal("7.20"), "bundle", 12, Decimal("4.00")))
        self.assertEqual(contents.product_price_a_pack(Decimal("108.00"), self.box), Decimal("3.00"))
        self.assertEqual(contents.product_pack_price(Decimal("108.00"), self.box), Decimal("3.00"))
        # A single pack's own price is weighed the same way.
        self.assertIsNone(contents.pack_price(Decimal("1.50"), "booster_pack", None, Decimal("4.00")))
        self.assertEqual(contents.pack_price(Decimal("4.50"), "booster_pack", None, Decimal("4.00")), Decimal("4.50"))

    def test_a_price_a_card_is_rounded_once(self):
        """£152.98 over 24 packs of 25 cards is 25.497p, so 25p: it read as 26p while it was rounded twice."""
        from decimal import Decimal

        from web.templatetags.ripraptor import per_card

        box = Product(name="Jumbo Booster Box", product_type="booster_box", packs=24, cards_per_pack=25)
        box.pack_band_low = None
        self.assertEqual(per_card(Decimal("152.98"), box), "25p")
        box.packs = 6
        self.assertEqual(per_card(Decimal("34.98"), box), "23p")

    def test_a_card_is_never_cheap_because_a_pack_is_wrongly_so(self):
        from decimal import Decimal

        self.assertIsNone(contents.price_a_card(Decimal("7.20"), self.carton))
        self.assertEqual(contents.price_a_card(Decimal("108.00"), self.box), Decimal("0.300"))

    def test_the_sets_band_first_else_the_games(self):
        from decimal import Decimal

        from .models import TypeBand

        self.assertEqual(contents.band_low(Product.objects.get(pk=self.box.pk)), Decimal("4.00"))
        TypeBand.objects.filter(product_set=self.set).update(p10=Decimal("6.00"))
        self.assertEqual(contents.band_low(Product.objects.get(pk=self.box.pk)), Decimal("6.00"))
        other = make_product(make_set(self.game, name="Ascended Heroes", slug="ascended-heroes", code="ASC"),
                             name="Ascended Heroes Booster Box", slug="asc-box", product_type="booster_box")
        self.assertEqual(contents.band_low(other), Decimal("4.00"))   # no band of its own set: the game's
        lorcana = make_product(make_set(make_game(name="Lorcana", slug="lorcana"), name="Archazia", slug="archazia",
                                        code="ARC"), name="Archazia Booster Box", slug="arc-box", product_type="booster_box")
        self.assertIsNone(contents.band_low(lorcana))

    def test_a_list_carries_the_band_and_a_lone_product_reads_it_once(self):
        from decimal import Decimal

        listed = Product.objects.for_lists().get(pk=self.carton.pk)
        with self.assertNumQueries(0):
            self.assertEqual(contents.band_low(listed), Decimal("4.00"))
        lone = Product.objects.get(pk=self.carton.pk)
        with self.assertNumQueries(1):
            contents.band_low(lone)
            contents.band_low(lone)
        # A product with no count costs no query at all.
        tin = make_product(self.set, name="30th Celebration Tin", slug="cel-tin", product_type="tin")
        with self.assertNumQueries(0):
            self.assertIsNone(contents.product_price_a_pack(Decimal("20.00"), tin))

    def test_cheapest_per_card_leaves_it_out(self):
        from .ordering import with_card_price

        make_listing(self.carton, self.shop, price="7.20")
        make_listing(self.box, self.shop, price="108.00")
        found = dict(with_card_price(Product.objects.for_lists().filter(pk__in=[self.carton.pk, self.box.pk]))
                     .values_list("pk", "price_per_card"))
        self.assertIsNone(found[self.carton.pk])
        self.assertAlmostEqual(found[self.box.pk], 0.3)
        # Without a band to weigh it against, it stands as before.
        from .models import TypeBand

        TypeBand.objects.all().delete()
        found = dict(with_card_price(Product.objects.active().with_prices().filter(pk=self.carton.pk))
                     .values_list("pk", "price_per_card"))
        self.assertAlmostEqual(found[self.carton.pk], 0.06)


class SeveralUnitsTests(TestCase):
    """A display of several tins shows a price a pack only from a total the owner gave. The owner, 3 Dec 2026, of "Mega
    Evolution Ascended Heroes Mini Tins Assorted Display CDU 10" at "2 packs, £139.98 each" on the tins page: "hide the
    per-pack price on multi-tin displays unless the total pack count is verified"."""

    SEVERAL = (
        ("Mega Evolution Ascended Heroes Mini Tins Assorted Display CDU 10", 10),
        ("Ascended Heroes ME2.5 Mini Tin Display (10 Tins)", 10),
        ("Mega Evolution - Ascended Heroes Mini Tin Sealed Display", None),
        ("Lumiose City Mini Tins Assorted Display", None),
        ("Scarlet & Violet Prismatic Evolutions 8 Tin Mini Display", None),
        ("Celebrations Mini Tin Sealed Display (8 Tins)", 8),
        ("Mega Forces Tin Set of 3", 3),
        ("Scarlet & Violet 151 5 Pack Mini Tins Bundle (Electabuzz, Scyther, Magneton, Dragonite, Gengar)", 5),
        ("Costco Prismatic Evolutions 8 Pack Mini Tins", 8),
        ("Azure Legends Kyogre Dialga Xerneas Tin Bundle", None),
        ("Bandai One Piece Card Game Mini Tin Pack Set Vol.3 Sealed Box 6 Tins", 6),
        ("Tin Pack Set Vol.2 (TS02) Display Box", None),
        ("White Flare Booster Bundle Display Box", None),
        ("Final Fantasy Commander Deck Set of 4", 4),
    )
    ONE = ("Mini Tins Assorted Display 30th Celebration 1 At Random", "Ascended Heroes Mini Tin Pikachu",
           "Mega Charizard X ex Tin", "Prismatic Evolutions Booster Bundle", "Surging Sparks Booster Box",
           "Topps UCC Match Attax 2026/27 Booster Tins", "Ascended Heroes 2 Pack Mini Tin")

    def test_names_that_hold_several_units_and_names_that_hold_one(self):
        for name, units in self.SEVERAL:
            with self.subTest(name=name):
                self.assertEqual(contents.holds_several(name), (True, units))
        for name in self.ONE:
            with self.subTest(name=name):
                self.assertEqual(contents.holds_several(name), (False, None))

    def test_only_the_owners_total_counts_and_never_under_a_pack_a_unit(self):
        display = "Mega Evolution Ascended Heroes Mini Tins Assorted Display CDU 10"
        self.assertIsNone(contents.verified_packs(display, None, 2))       # a single tin's, from the shops
        self.assertEqual(contents.verified_packs(display, 20, 2), 20)      # the owner's total
        self.assertIsNone(contents.verified_packs(display, 2, None))       # fewer packs than the tins it names
        self.assertEqual(contents.verified_packs("Lumiose City Mini Tins Assorted Display", 20, None), 20)
        self.assertEqual(contents.verified_packs("Ascended Heroes Mini Tin Pikachu", None, 2), 2)

    def test_the_tins_list_and_the_product_page_show_no_price_a_pack_until_the_owner_gives_the_total(self):
        from django.core.cache import cache

        cache.clear()
        self.addCleanup(cache.clear)
        game = make_game()
        tin_set = make_set(game, name="Ascended Heroes", slug="ascended-heroes")
        display = make_product(tin_set, name="Mega Evolution Ascended Heroes Mini Tins Assorted Display CDU 10",
                               slug="ah-cdu-10", product_type="tin")
        tin = make_product(tin_set, name="Ascended Heroes Mini Tin Pikachu", slug="ah-pikachu", product_type="tin")
        shop = make_retailer("Harbour Games")
        make_listing(display, shop, price="279.96")
        make_listing(tin, shop, price="19.00")
        # The shops' count is still kept, as it was before the hourly refresh: the page must not use it.
        Product.objects.filter(pk__in=[display.pk, tin.pk]).update(packs_found=2)
        from web.tests_compact import switch

        for compact, single in ((False, "£9.50 a pack"), (True, "2 packs, £9.50 each")):   # both looks
            with self.subTest(compact=compact):
                cache.clear()
                switch(on=compact)   # kept in the cache: set after clearing it
                html = self.client.get("/games/pokemon/tins/").content.decode()
                self.assertNotIn("£139.98", html)
                self.assertIn(single, html)   # the single tin keeps its own
        page = self.client.get(display.get_absolute_url()).content.decode()
        self.assertNotIn("buybox__packs", page)
        self.assertNotIn("£139.98", page)
        # Once the owner gives the total, it shows.
        Product.objects.filter(pk=display.pk).update(packs=20)
        cache.clear()
        page = self.client.get(display.get_absolute_url()).content.decode()
        self.assertIn('<p class="buybox__packs">20 packs, £14.00 each', page)
