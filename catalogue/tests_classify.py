from decimal import Decimal
from django.test import TestCase

from .classify import GAMES, classify, clean_name, find_game, game_word, tidy_name


class ClassifyTests(TestCase):
    def test_shop_titles_become_clean_names(self):
        cases = {
            "Pokemon - Surging Sparks - Booster Box (36 Packs)": ("pokemon", "booster_box", "Surging Sparks Booster Box"),
            "Pokémon TCG: Surging Sparks Booster Box": ("pokemon", "booster_box", "Surging Sparks Booster Box"),
            "Pokemon TCG: 30th Celebration - Booster Bundle": ("pokemon", "bundle", "30th Celebration Booster Bundle"),
            "Pokemon - Mega Evolution - Pitch Black - Pokemon Center Elite Trainer Box": ("pokemon", "elite_trainer_box", "Mega Evolution Pitch Black Pokemon Center Elite Trainer Box"),
            "Magic the Gathering: Reality Fracture Play Booster Box": ("magic-the-gathering", "booster_box", "Reality Fracture Play Booster Box"),
            "Yu-Gi-Oh! - Immortal Phoenix - Booster Box (24 Packs)": ("yu-gi-oh", "booster_box", "Immortal Phoenix Booster Box"),
            "Disney Lorcana TCG: Hyperia City - Illumineer's Trove Set": ("lorcana", "collection_box", "Hyperia City Illumineer's Trove Set"),
            "Star Wars Unlimited  - Icons 2027 Edition - Booster Box (24 Packs)": ("star-wars-unlimited", "booster_box", "Icons 2027 Edition Booster Box"),
            "One Piece Card Game - Tin Pack Set (TS-03) - Shanks V.1": ("one-piece", "tin", "Tin Pack Set Shanks V.1"),
        }
        for title, expected in cases.items():
            with self.subTest(title=title):
                sealed = classify(title, vendor="", tags=(), price=10)
                self.assertIsNotNone(sealed, title)
                self.assertEqual((sealed.game, sealed.product_type, sealed.name), expected)

    def test_things_we_do_not_list(self):
        for title, kwargs in [
            ("Charizard 4 - ME 30th Celebration Classic Collection Holofoil", {"shop_type": "Pokemon Single"}),
            ("Pokemon - Prismatic Evolutions - Glaceon ex - 026/131 - Stamped Promo", {}),
            ("Pokémon - Mega Evolution: Delta Reign Pre-Release Event - Wednesday 6pm", {"shop_type": "Event"}),
            ("Ultra Pro Pokemon Playmat Pikachu", {}),
            ("Pokemon Surging Sparks Booster Box Case (6 boxes)", {}),
            ("Unlock! Short Adventures 15 - Assassin's Creed", {"shop_type": "Board Games"}),
            ("Pokemon Booster Pack x 10", {}),
            ("Eevee - M6a MEGA Expansion 30th Celebration Holofoil", {"price": 0}),
        ]:
            with self.subTest(title=title):
                kwargs.setdefault("price", 10)
                self.assertIsNone(classify(title, **kwargs), title)

    def test_cardfight_and_weiss_schwarz_are_games_with_the_kind_moved_last(self):
        from .classify import classify

        weiss = classify("Weiss Schwarz: Booster Box - Kaguya-Sama: Love Is War? (2023)", "Trading Card Games", price=70)
        self.assertEqual((weiss.game, weiss.product_type, weiss.name), ("weiss-schwarz", "booster_box", "Kaguya Sama: Love Is War? (2023) Booster Box"))
        trial = classify("Weiss Schwarz Trial Deck+ Hatsune Miku: Colorful Stage!", "Trading Card Games", price=20)
        self.assertEqual((trial.game, trial.product_type), ("weiss-schwarz", "deck"))
        cf = classify("Cardfight!! Vanguard: Booster Pack: Chasm of Lost Souls", "Trading Card Games", price=4)
        self.assertEqual((cf.game, cf.product_type, cf.name), ("cardfight-vanguard", "booster_pack", "Chasm of Lost Souls Booster Pack"))
        cf_box = classify("Cardfight!! Vanguard: overDress - Touken Ranbu Online - Booster Box", "Trading Card Games", price=80)
        self.assertEqual((cf_box.game, cf_box.product_type), ("cardfight-vanguard", "booster_box"))

    def test_game_from_vendor_or_tag(self):
        sealed = classify("Surging Sparks Booster Box", vendor="Pokemon", price=100)
        self.assertEqual(sealed.game, "pokemon")
        self.assertEqual(clean_name("Pokemon - Surging Sparks - Elite Trainer Box (EN)"), "Surging Sparks Elite Trainer Box")

    def test_each_game_has_a_word_that_names_it(self):
        # A shop that sells one game and leaves it out of its names is read with this word added (apply_offers).
        for slug, _name, _short, _words in GAMES:
            self.assertEqual(find_game(game_word(slug)), slug)
        self.assertEqual(game_word("no-such-game"), "")

    def test_clifford_tcgs_singles_and_top_loaders_are_not_sealed(self):
        # Clifford TCG, 27 Oct 2026: graded cards typed "Single" whose names, cut short by the shop, name a box.
        self.assertIsNone(classify("Vaporeon Ex Surprise Box Exclusive Pokemon Pre En-Prismatic Evolutions 023 NM PS",
                                   "Single", "Clifford TCG", ("PSA",), Decimal("25")))
        self.assertIsNone(classify("Rocket'S Wobbuffet Destined Rivals Etb Pokemon Svp En-Sv Black Star Promo 203 NM",
                                   "Single", "Clifford TCG", (), Decimal("25")))
        self.assertIsNone(classify("English Defendit Top Loaders 100 Pack", "", "Clifford TCG", ("Pokemon Sleeve",), Decimal("12")))
        # A blister holding one booster pack is sealed, whatever "single" says of a card elsewhere.
        sealed = classify("Pitch Black Single Pack Blister (Slowpoke)", "Booster Packs", "Clifford TCG", ("Pokemon",), Decimal("7.25"))
        self.assertEqual((sealed.game, sealed.name), ("pokemon", "Pitch Black Single Pack Blister (Slowpoke)"))
        self.assertIsNone(classify("Pokemon Charizard single card", price=Decimal("10")))


class ClassifyLeakTests(TestCase):
    def test_star_wars_miniatures_are_not_star_wars_unlimited(self):
        # 365 Games, a wargaming shop, on 25 Oct 2026: its Shatterpoint packs read as Star Wars Unlimited boosters.
        for title in [
            "Star Wars: Shatterpoint: First Contact Mission Pack",
            "Star Wars: Shatterpoint We Don't Need Their Scum Squad Pack",
            "Star Wars X-Wing: T-65 Expansion Pack",
            "Star Wars: Armada - Starter Set",
            "Star Wars Legion: Clone Troopers Unit Expansion",
        ]:
            self.assertIsNone(classify(title, price=20), title)
        found = classify("Star Wars: Unlimited - Legends of the Force Booster Box", price=90)
        self.assertEqual((found.game, found.product_type), ("star-wars-unlimited", "booster_box"))

    def test_singles_and_multipacks_are_rejected(self):
        for title in [
            "Basic Metal Energy SM1S Collection Sun (Near Mint)",
            "Goliath Daydreamer (PPECL 143) Promo Pack: Lorwyn Eclipsed (Near Mint)",
            "Yu-Gi-Oh! The Crimson King Structure Deck x 3",
            "Pokemon Booster Pack x 10",
            "Power Pack Commander: Marvel Super Heroes (Near Mint)",
            "Caged Sun | Mystery Booster",
            "Snow-Covered Forest | Mystery Booster 2",
            "Ultra Pro MTG M15 Jace Standard Deck Protector 80",
            "Astral Radiance Gapejaw Bog (Prize Pack League Promo Non-Holo)",
            "Vivien's Jaguar (Planeswalker Deck Card) | Core Set 2019",
            "Blue, Loyal Raptor (Borderless Art) | Jurassic World Collection",
            "Generations Radiant Collection RC30 Gardevoir EX Full Art",
        ]:
            self.assertIsNone(classify(title, vendor="Pokemon", price=10), title)

    def test_loose_parts_generic_names_and_cheap_things_are_rejected(self):
        for title, price in [
            ("Challenger Deck 2020 Wolf Token / Wolf Token", 10),
            ("Pokemon GO App Online Tin Code Sheet", 10),
            ("Mega Evolution Lucario Elite Trainer Box Card Divider", 10),
            ("Star Wars Unlimited Deck Pod Red", 10),
            ("Gamegenic Star Wars Unlimited Soft Crate Mandalorian", 10),
            ("Difuzed Star Wars Chewbacca Beanie & Scarf Gift Set", 15),
            ("Battle Pack Blue Eyes White Dragon & Gate Guardian 3.75 Inch Figures", 15),
            ("One Piece Card Game: Booster Pack", 10),
            ("Digimon Card Game: Starter Deck", 10),
            ("Magic The Gathering Hyena Pack Amonkhet", Decimal("0.40")),
        ]:
            self.assertIsNone(classify(title, price=price), title)

    def test_repeated_set_name_after_a_bar_is_dropped(self):
        sealed = classify("Innistrad Booster Box | Innistrad", vendor="Magic The Gathering", price=100)
        self.assertEqual(sealed.name, "Innistrad Booster Box")
        sealed = classify("Ursula&#039;s Return Booster Box", vendor="Lorcana", price=100)
        self.assertEqual(sealed.name, "Ursula's Return Booster Box")
        sealed = classify("Pokemon Kyurem V Collection Box | Sword and Shield", price=80)
        self.assertEqual(sealed.name, "Kyurem V Collection Box Sword and Shield")
        sealed = classify("Magic The Gathering Mercadian Masques Booster Box Mercadian Masques", price=300)
        self.assertEqual(sealed.name, "Mercadian Masques Booster Box")
        self.assertEqual(classify("Pokemon V Heroes Tin Umbreon V", price=20).name, "V Heroes Tin Umbreon V")

    def test_a_listing_that_is_both_pack_and_box_is_a_variant_menu(self):
        for title in ["Pokemon Scarlet & Violet Booster Box / Pack", "Pokemon Journey Together Booster Box Pack",
                      "Yu-Gi-Oh Dimension Force Booster Pack Box", "One Piece Wings of the Captain Booster Pack / Booster Box"]:
            self.assertIsNone(classify(title, price=50), title)
        for title in ["Pokemon Surging Sparks Booster Box (36 Packs)", "Pokemon Surging Sparks Booster Box 36 Packs",
                      "Yu-Gi-Oh Legacy of Destruction 24-Pack Box", "Pokemon Surging Sparks Booster Pack Display Box", "Pokemon 151 Booster Bundle 6 Booster Packs"]:
            self.assertIsNotNone(classify(title, price=50), title)

    def test_a_box_that_says_how_many_packs_are_inside_is_not_a_multi_buy(self):
        # The Card Vault writes every box this way; the multi-buy rule used to refuse them all.
        cases = {
            "Pokemon TCG: Surging Sparks Booster Box (36x Packs)": ("booster_box", "Surging Sparks Booster Box"),
            "One Piece OP-10 Booster Box (24x Packs)": ("booster_box", "OP 10 Booster Box"),
            "Pokemon Prismatic Evolutions Elite Trainer Box (9x Booster Packs)": ("elite_trainer_box", "Prismatic Evolutions Elite Trainer Box"),
        }
        for title, (kind, name) in cases.items():
            sealed = classify(title, price=100)
            self.assertIsNotNone(sealed, title)
            self.assertEqual((sealed.product_type, sealed.name), (kind, name), title)
        # Multi-buys stay refused: no box word, a count outside a box's contents, or boxes counted.
        for title in ["Pokemon 3x Booster Pack Bundle", "Pokemon Mega Evolution 6x Booster Packs",
                      "Pokemon Surging Sparks Booster Box x2", "Pokemon Surging Sparks Booster Box 2x",
                      "Pokemon Surging Sparks 3x Booster Box", "Pokemon Surging Sparks Booster Pack x 36",
                      "Pokemon Surging Sparks Booster Box (4x Packs)", "Pokemon Surging Sparks Booster Box (48x Packs)",
                      # Only the count straight after the box is its contents; any other count is a multi-buy or a bundle.
                      "Pokemon TCG - Scarlet & Violet - Destined Rivals - Booster Box (36x Packs) + 6x Booster Packs",
                      "One Piece OP-10 Booster Box (24x Packs) + 12x Booster Packs", "Destined Rivals 2 Booster Boxes (36x Packs)",
                      "Pokemon TCG Mystery Box (10x Booster Packs)", "Pokemon Mystery Box (10 Booster Packs)",
                      "Destined Rivals 10x Booster Packs (Display Box)", "Lorcana Fabled 24x Booster Packs (without display box)",
                      "Pokemon 12x Booster Packs Gift Box", "Simplified Chinese Gem Pack Vol 3 Box (10x Packs)",
                      "2x Booster Box (36x Packs)", "Pokemon Destined Rivals Booster Box (36x Packs) x2",
                      # Without brackets the count could as well be packs added to the box.
                      "Pokemon Destined Rivals Booster Box - 10x Booster Packs", "Pokemon Destined Rivals Booster Box 6x Booster Packs"]:
            self.assertIsNone(classify(title, price=100), title)
        for title in ["Pokemon Surging Sparks Booster Pack Display (36x Packs)", "Disney Lorcana Fabled Sleeved Booster Display [24x Packs]",
                      "Japanese Pokemon Terastal Festival Booster Box (30x Packs)"]:
            self.assertEqual(classify(title, price=100).product_type, "booster_box", title)

    def test_a_variant_is_judged_against_its_own_page(self):
        from .classify import variant_differs

        page = "Pokemon TCG - Destined Rivals - Booster Box (36x Packs)"
        for label in ["1 Pack", "18 Packs", "Half Box", "Case (6 Boxes)", "Case", "Booster Pack x3", "Elite Trainer Box"]:
            self.assertTrue(variant_differs(page, label), label)
        for label in ["", "English", "Japanese", "36 Packs", "Booster Box", "Pre-Order"]:
            self.assertEqual(variant_differs(page, label), "", label)
        self.assertTrue(variant_differs("Magic Duskmourn Play Booster Box (36 Packs)", "Collector Booster Box"))

    def test_a_multi_buy_variant_never_prices_one(self):
        """The owner's test, 15 Dec 2026: "Buy 3+/6+ variants" among elite trainer boxes under £50, ranked as one."""
        from .classify import MULTI_BUY_VARIANT, multi_buy_label, variant_differs

        page = "Pokemon TCG - Destined Rivals - Elite Trainer Box"
        for label in ["Buy 3+", "3+", "6+", "Buy 6+", "Buy 2", "2 or more", "3+ boxes", "Buy 3+ (each)", "Buy 2 Get 1 Free"]:
            self.assertEqual(variant_differs(page, label), MULTI_BUY_VARIANT, label)
        for label in ["Buy 1", "1", "1+", "English", "151 + Binder", "Ages 6 and up", "Series 2", "2025", ""]:
            self.assertFalse(multi_buy_label(label), label)
            self.assertNotEqual(variant_differs(page, label), MULTI_BUY_VARIANT, label)
        from .classify import one_label

        for label in ["Buy 1", "1", "1+", "Single", "buy one", "1 unit"]:
            self.assertTrue(one_label(label), label)
        for label in ["1 Pack", "English", "Buy 3+", "10", "Artwork 1", ""]:
            self.assertFalse(one_label(label), label)

    def test_a_word_repeated_by_the_shop_appears_once(self):
        self.assertEqual(classify("Yu-Gi-Oh! Justice Hunters Booster Booster Pack", price=3).name, "Justice Hunters Booster Pack")

    def test_language_editions_keep_their_language(self):
        self.assertEqual(classify("Return to Ravnica Booster Pack [JAPANESE] | Return to Ravnica", vendor="Magic The Gathering", price=10).name,
                         "Return to Ravnica Booster Pack (Japanese)")
        self.assertEqual(classify("Pokemon Korean Sword Booster Box", price=50).name, "Korean Sword Booster Box")
        self.assertEqual(classify("Magic The Gathering Theros Booster Pack", price=5).name, "Theros Booster Pack")

    def test_codes_protectors_and_play_mats_are_not_sealed(self):
        for title in ["Relentless Flame Charizard Online Deck Code", "Acrylic Pokemon Booster Pack Protector Display Holder",
                      "Gamegenic - Magic The Gathering - Reality Fracture - Bastion 100+ XL - Charge the Sanctum",
                      "Ultra Pro Pokemon Charizard 9-Pocket Binder", "Dragon Shield Matte Sleeves Lorcana",
                      "RB1 031 Arcturusmon: Super Rare Foil: AD01: Advanced Booster Digimon Generation",
                      "P 108 Wisdom Training: Promo: AD01: Advanced Booster Digimon Generation",
                      "BT8 094 Digimon Emperor: Rare Foil: AD01: Advanced Booster",
                      "Pokemon Island Guardians GX Premium Collection Play Mat"]:
            self.assertIsNone(classify(title, price=10), title)

    def test_a_card_display_frame_is_an_accessory_but_a_box_that_comes_with_one_is_sealed(self):
        for title in ["Center Japan Pikachu Face Card Display Frame", "Center Japan Black Ver.2 Card Display Frame",
                      "Center Japan Snivy & Tepig Evolution Line Triple Display Frame", "Center Japan Gym Badge Display Frame",
                      "30th Celebration Coin Display Frame (Simplified Chinese)", "Pokemon Card Display Frames"]:
            self.assertIsNone(classify(title, price=18), title)
        for title in ["Pokemon Umbreon Display Frame Collection Box Simplified Chinese",
                      "Pokemon Umbreon cs4.5DF1 Simplified Chinese Display Frame Gift Box",
                      "Pokemon Terastal Grand Crystal Gathering Simplified Chinese Card Display Frame Set Blind Box"]:
            self.assertIsNotNone(classify(title, price=29), title)

    def test_a_card_game_the_site_does_not_cover_is_not_filed_under_a_shops_tag(self):
        # Clifford TCG files Kayou's My Little Pony packs with its Pokémon: the title names no game the catalogue knows,
        # so the shop's tag would decide. The owner, 5 Nov 2026: "my little pony isn't pokemon".
        self.assertIsNone(classify("My Little Pony Friendship Eternal Cards Sleeved Booster Pack", shop_type="Booster Packs",
                                   vendor="Kayou", tags=("Pokemon", "Pokémon TCG"), price=5.75))
        self.assertIsNone(classify("MLP Kayou Friendship Eternal Booster Box", vendor="Pokemon", price=40))

    def test_merchandise_makers_are_never_sealed(self):
        self.assertIsNone(classify("Pokemon - Pikachu Gift box", vendor="GB Posters", price=19.99))
        self.assertIsNone(classify("Pikachu Gift Box Set Pokemon", vendor="GB EYE", price=19.99))
        self.assertIsNotNone(classify("Pokemon - Pikachu Gift box", vendor="The Pokemon Company", price=19.99))

    def test_mystery_booster_packs_and_boxes_are_still_sealed(self):
        for title in ["Magic The Gathering Mystery Booster 2 Booster Box", "Magic The Gathering Mystery Booster Pack"]:
            self.assertIsNotNone(classify(title, price=10), title)

    def test_flesh_and_blood_prefix(self):
        sealed = classify("Flesh & Blood Armory Deck Malice", price=10)
        self.assertEqual((sealed.game, sealed.name), ("flesh-and-blood", "Armory Deck Malice"))


class FootballTests(TestCase):
    def test_match_attax_and_topps_products_are_football(self):
        sealed = classify("Topps Match Attax 2025/26 Booster Box (24 Packs)", "", "Topps", (), Decimal("45.00"))
        self.assertEqual((sealed.game, sealed.product_type), ("sports-cards", "booster_box"))
        sealed = classify("Match Attax 2025/26 Starter Pack", "", "Topps", (), Decimal("9.99"))
        self.assertEqual((sealed.game, sealed.product_type), ("sports-cards", "collection_box"))
        sealed = classify("Topps UEFA Champions League Chrome 2024/25 Hobby Box", "", "", (), Decimal("120.00"))
        self.assertEqual(sealed.game, "sports-cards")
        sealed = classify("Panini Premier League 2026 Adrenalyn XL Mega Tin", "", "Panini", (), Decimal("12.00"))
        self.assertEqual((sealed.game, sealed.product_type), ("sports-cards", "collection_box"))

    def test_card_vault_style_titles_are_football(self):
        sealed = classify("Panini - 2025/26 WLS Eternity Football (Soccer) - Hobby Box", "Booster Box", "Panini", (), Decimal("119.95"))
        self.assertEqual((sealed.game, sealed.product_type), ("sports-cards", "booster_box"))
        sealed = classify("Topps - 2026/27 Premier League Flagship Edition Football (Soccer) - Super Tin", "Super Tin", "Topps", (), Decimal("19.95"))
        self.assertEqual((sealed.game, sealed.product_type), ("sports-cards", "tin"))

    def test_a_shops_own_football_category_counts_and_formula_one_chrome_does_not(self):
        sealed = classify("Topps Premier League Debut Edition 2026 Golden Boot Tin", "football", "Topps", (), Decimal("29.99"))
        self.assertEqual((sealed.game, sealed.product_type), ("sports-cards", "tin"))
        self.assertIsNone(classify("Topps Chrome Formula 1 2026 Hobby Box", "f1", "Topps", (), Decimal("649.99")))

    def test_football_stickers_and_singles_stay_out(self):
        self.assertIsNone(classify("Panini Premier League 2026 Sticker Collection Packet", "", "Panini", (), Decimal("1.00")))
        self.assertIsNone(classify("Erling Haaland 100 Club Match Attax 2025/26 single card", "", "", (), Decimal("4.00")))


class TidyNameTests(TestCase):
    def test_shop_punctuation_and_stock_tails_go(self):
        self.assertEqual(tidy_name("! Duelist Nexus 1st Edition Booster Box"), "Duelist Nexus 1st Edition Booster Box")
        self.assertEqual(tidy_name("! Cyberse Link Structure Deck: Brand New And Sealed Box!"), "Cyberse Link Structure Deck")
        self.assertEqual(tidy_name("2020 Tin of Lost Memories 1st Edition: : Brand New and Sealed"), "2020 Tin of Lost Memories 1st Edition")
        self.assertEqual(tidy_name("Beyond The Brave Booster Display Box: Pre Order October 8, 2026"), "Beyond The Brave Booster Display Box")
        self.assertEqual(tidy_name("Reality Fracture Bundle: Pre-order 2 Oct"), "Reality Fracture Bundle")
        self.assertEqual(tidy_name("Mega Evolution Perfect Order Elite Trainer Box PRE ORDER"), "Mega Evolution Perfect Order Elite Trainer Box")
        self.assertEqual(tidy_name("PRE ORDER: Magic The Gathering Reality Fracture Secret Lair Bundle"), "Magic The Gathering Reality Fracture Secret Lair Bundle")
        self.assertEqual(tidy_name("PRE ORDER 7+ Day Delivery Time Pokémon TCG: JAPANESE 30th Celebration Booster Box"), "Pokémon TCG: JAPANESE 30th Celebration Booster Box")
        self.assertEqual(tidy_name("Detective Pikachu 1 Booster Pack Brand New And Sealed"), "Detective Pikachu 1 Booster Pack")
        self.assertEqual(tidy_name("Starter Deck: Dawn of the Xyz 1st Edition Brand New and Sealed Box"), "Starter Deck: Dawn of the Xyz 1st Edition")

    def test_a_long_dash_is_a_separator_and_never_kept(self):
        self.assertEqual(tidy_name("Pokémon Gem Pack Vol.5 Booster Box — Simplified Chinese (CBB5C)"),
                         "Pokémon Gem Pack Vol.5 Booster Box - Simplified Chinese (CBB5C)")
        self.assertEqual(clean_name("Pokémon Gem Pack Vol.5 Booster Box — Simplified Chinese (CBB5C)", "pokemon"),
                         "Gem Pack Vol.5 Booster Box Simplified Chinese (CBB5C)")
        self.assertEqual(clean_name("Pokémon—Surging Sparks―Booster Box", "pokemon"), "Surging Sparks Booster Box")
        # A hyphen inside a word is not a separator.
        self.assertEqual(tidy_name("Yu-Gi-Oh Rarity Collection"), "Yu-Gi-Oh Rarity Collection")

    def test_ordinary_names_are_left_alone(self):
        self.assertEqual(tidy_name("Scarlet & Violet 8: Surging Sparks Booster Box"), "Scarlet & Violet 8: Surging Sparks Booster Box")
        self.assertEqual(tidy_name("Yu-Gi-Oh! Rarity Collection"), "Yu-Gi-Oh Rarity Collection")


class TidyCatalogueTests(TestCase):
    def test_a_type_the_owner_set_survives_the_collector_retype(self):
        from io import StringIO

        from django.contrib.admin.models import CHANGE, LogEntry
        from django.contrib.auth import get_user_model
        from django.contrib.contenttypes.models import ContentType
        from django.core.management import call_command

        from catalogue.models import Product
        from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

        magic = make_set(make_game("Magic: The Gathering", "magic-the-gathering"), name="Foundations", slug="fdn")
        mine = make_product(magic, name="Foundations Collector Booster Box", slug="mine", product_type="booster_box")
        other = make_product(magic, name="Foundations Collector Booster Display", slug="other",
                             product_type="booster_box")
        shop = make_retailer("Shop A")
        for product in (mine, other):
            make_listing(product, shop, url=f"https://shop.example/{product.slug}")
        Product.objects.filter(pk__in=[mine.pk, other.pk]).update(image="")
        # The line Django Admin (and the owner's spreadsheet) writes when he sets a type.
        LogEntry.objects.create(
            user=get_user_model().objects.create_superuser("owner", "owner@example.com", "x"),
            content_type=ContentType.objects.get_for_model(Product), object_id=str(mine.pk), object_repr=mine.name,
            action_flag=CHANGE, change_message='[{"changed": {"fields": ["Product type"]}}]',
        )
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertEqual(Product.objects.get(pk=mine.pk).product_type, "booster_box")
        self.assertEqual(Product.objects.get(pk=other.pk).product_type, "collector_booster_box")

    def test_a_shops_random_design_and_english_notes_make_no_second_page(self):
        # The owner, 28 Oct 2026: "Ascended Heroes Mini Tin" and "Ascended Heroes Mini Tin (Random), English" were
        # two pages for one product.
        from io import StringIO

        from django.core.management import call_command

        from catalogue.importers import Offer, apply_offers
        from catalogue.matching import match_key
        from catalogue.models import Listing, Product
        from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

        for title, name in (("Ascended Heroes Mini Tin (Random), English", "Ascended Heroes Mini Tin"),
                            ("Poke Ball Tin (One at Random)", "Poke Ball Tin"),
                            ("Mega Moonlit Tin (Random Design)", "Mega Moonlit Tin"),
                            ("Booster Pack (Assorted Designs)", "Booster Pack"),
                            ("Prismatic Evolutions Elite Trainer Box (English)", "Prismatic Evolutions Elite Trainer Box"),
                            ("Surging Sparks Booster Box - English", "Surging Sparks Booster Box"),
                            # A design the shop names is another product; English inside a name is left alone.
                            ("Ascended Heroes Mini Tin (Pikachu)", "Ascended Heroes Mini Tin (Pikachu)"),
                            ("Paldean Fates English Booster Bundle", "Paldean Fates English Booster Bundle")):
            with self.subTest(title):
                self.assertEqual(tidy_name(title), name)
        self.assertEqual(match_key("Ascended Heroes Mini Tin Random", "pokemon"), match_key("Ascended Heroes Mini Tin", "pokemon"))
        self.assertNotEqual(match_key("Ascended Heroes Mini Tin Pikachu", "pokemon"), match_key("Ascended Heroes Mini Tin", "pokemon"))
        # The page made before this joins the other at the next hourly tidy, with its shop's listing.
        pset = make_set(make_game())
        plain = make_product(pset, name="Ascended Heroes Mini Tin", slug="mini-tin", product_type="tin")
        noisy = make_product(pset, name="Ascended Heroes Mini Tin (Random), English", slug="mini-tin-random", product_type="tin")
        hoc, winstons = make_retailer("HOC TCG"), make_retailer("Winston's Emporium")
        make_listing(plain, hoc, price="31.00")
        make_listing(noisy, winstons, price="27.00")
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertFalse(Product.objects.filter(pk=noisy.pk, is_active=True).exists())
        self.assertEqual(set(Listing.objects.filter(product=plain).values_list("retailer__name", flat=True)),
                         {"HOC TCG", "Winston's Emporium"})
        # And a shop's title with the notes finds the product rather than making a new one.
        other = make_retailer("Third Shop")
        apply_offers(other, [Offer(title="Pokemon Ascended Heroes Mini Tin (Random), English",
                                   url="https://third.example/products/mini-tin", price=Decimal("29.99"))])
        self.assertEqual(Listing.objects.get(retailer=other).product, plain)
        self.assertEqual(Product.objects.filter(is_active=True, name__icontains="Mini Tin").count(), 1)

    def test_tidy_removes_renames_and_merges(self):
        from decimal import Decimal
        from io import StringIO

        from django.core.management import call_command

        from catalogue.models import Listing, Product
        from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

        game = make_game()
        pset = make_set(game)
        shop_a, shop_b = make_retailer("Shop A"), make_retailer("Shop B")
        token = make_product(pset, name="Challenger Deck 2020 Wolf Token")
        generic = make_product(pset, name="Booster Pack")
        cheap = make_product(pset, name="Hyena Pack Amonkhet")
        make_listing(cheap, shop_a, price=Decimal("0.40"))
        dupe = make_product(pset, name="Innistrad Booster Box Innistrad")
        keep = make_product(pset, name="Innistrad Booster Box")
        make_listing(dupe, shop_b, price=Decimal("300"))
        entity = make_product(pset, name="Ursula&#039;s Return Booster Box")
        orphan = make_product(pset, name="Nobody Sells This Booster Box")
        for p in (token, generic, cheap, dupe, keep, entity, orphan):
            Product.objects.filter(pk=p.pk).update(image="")
        make_listing(keep, shop_a, price=Decimal("300"))
        make_listing(entity, shop_a, price=Decimal("100"))

        out = StringIO()
        call_command("tidy_catalogue", stdout=out)
        # A merged product is switched off, never deleted, so the merge can be undone (since 17 Nov 2026).
        self.assertFalse(Product.objects.get(pk=dupe.pk).is_active)
        names = set(Product.objects.filter(is_active=True).values_list("name", flat=True))
        self.assertNotIn("Challenger Deck 2020 Wolf Token", names)
        self.assertNotIn("Booster Pack", names)
        self.assertNotIn("Hyena Pack Amonkhet", names)
        self.assertIn("Ursula's Return Booster Box", names)
        self.assertNotIn("Innistrad Booster Box Innistrad", names)
        self.assertNotIn("Nobody Sells This Booster Box", names)
        self.assertTrue(Listing.objects.filter(product=keep, retailer=shop_b).exists())


class TidyAllTests(TestCase):
    def test_tidy_all_removes_a_merchandise_product_linked_before_the_rule_existed(self):
        from io import StringIO

        from django.core.management import call_command

        from catalogue.models import Product
        from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

        box = make_product(make_set(make_game()), name="Pikachu Gift Box", product_type="collection_box")
        Product.objects.filter(pk=box.pk).update(image="")
        make_listing(box, make_retailer("Shop", source_type="website"), url="https://shop.example/gb-posters-pokemon-pikachu-gift-box")
        call_command("tidy_all", stdout=StringIO())
        self.assertFalse(Product.objects.filter(pk=box.pk).exists())


class PlainTypeTests(TestCase):
    """A name that plainly says its type outranks the shop's category, so the type filter is exact."""

    def test_names_that_plainly_say_another_type(self):
        from .classify import plain_type

        for name, current, expected in [
            ("Disney Lorcana TCG Archazia's Island Booster Pack", "booster_box", "booster_pack"),
            ("30th Celebration Booster Pack (Korean)", "booster_box", "booster_pack"),
            ("Destined Rivals Booster Bundle", "booster_box", "bundle"),
            ("Paldean Fates 5 Booster Tin Shiny Charizard", "collection_box", "tin"),
            ("Mega Evolution Chaos Rising Boosters Display Box", "elite_trainer_box", "booster_box"),
            # A Double Pack Set is a bundle whatever the shop filed it under (the app's testers, 10 Dec 2026).
            ("Fusion World DP Double Pack Set", "booster_box", "bundle"),
            ("One Piece Card Game Adventure on Kami's Island DP-11 Double Pack Set", "booster_pack", "bundle"),
            ("One Piece Double Pack Set Vol.5 (DP-05)", "bundle", None),
            # The name says the stored type too, or is not plain: left alone.
            ("Surging Sparks Booster Box (36 Packs)", "booster_box", None),
            ("Disney Lorcana: Into the Inklands Booster Box (Set 3)", "booster_box", None),
            ("Mega Tin Charizard", "collection_box", None),
            ("Prismatic Evolutions Premium Checklane Blister", "bundle", None),
            ("Prismatic Evolutions Premium Checklane", "bundle", None),
            ("Korean Booster Mega Mystery Bundle 2 Booster Boxes", "booster_box", None),
            ("Topps SPFL Match Attax 2023 Starter Game Pack", "collection_box", None),
            ("Deluxe Battle Decks Meowscarada ex & Quaquaval ex Bundle", "deck", None),
            ("Surging Sparks Booster Pack x 3", "booster_box", None),
            ("Blazing Dominion Booster", "booster_box", None),
            ("Paldea Evolved Ultra Premium Collection", "booster_box", None),
        ]:
            with self.subTest(name=name):
                self.assertEqual(plain_type(name, current), expected)

    def test_a_shop_category_does_not_make_a_pack_a_box(self):
        sealed = classify("Disney Lorcana TCG: Archazia's Island Booster Pack", "Booster Boxes", price=5)
        self.assertEqual(sealed.product_type, "booster_pack")
        sealed = classify("Pokemon Destined Rivals Booster Bundle", "Booster Box", price=30)
        self.assertEqual(sealed.product_type, "bundle")
        sealed = classify("Pokemon Surging Sparks Booster Box (36 Packs)", "Booster Box", price=100)
        self.assertEqual(sealed.product_type, "booster_box")


class RefreshTypesTests(TestCase):
    def setUp(self):
        from .testing import make_game, make_set

        self.set = make_set(make_game(name="Disney Lorcana", slug="lorcana"), name="Archazia's Island", slug="archazias-island")

    def test_products_saved_with_the_wrong_type_are_retyped_once(self):
        from django.urls import reverse

        from .models import Product
        from .testing import make_listing, make_product, make_retailer
        from .types import refresh_types

        pack = make_product(self.set, name="Archazia's Island Booster Pack", product_type="booster_box")
        box = make_product(self.set, name="Archazia's Island Booster Box", product_type="booster_box")
        shop = make_retailer()
        make_listing(pack, shop, price=Decimal("5.00"))
        make_listing(box, shop, price=Decimal("120.00"))
        self.assertEqual(refresh_types(dry_run=True), 1)
        self.assertEqual(Product.objects.get(pk=pack.pk).product_type, "booster_box")
        self.assertEqual(refresh_types(), 1)
        pack.refresh_from_db()
        self.assertEqual(pack.product_type, "booster_pack")
        self.assertIn(" booster pack ", pack.search_text)
        self.assertEqual(refresh_types(), 0)
        page = self.client.get(reverse("web:search"), {"type": "booster_pack", "q": "archazia"})
        self.assertContains(page, "Archazia&#x27;s Island Booster Pack")
        self.assertNotContains(page, "Archazia&#x27;s Island Booster Box")

    def test_a_type_the_owner_set_or_the_game_does_not_use_stays(self):
        from django.contrib.admin.models import CHANGE, LogEntry
        from django.contrib.admin.utils import construct_change_message
        from django.contrib.auth import get_user_model
        from django.contrib.contenttypes.models import ContentType
        from django.forms import modelform_factory

        from .models import Product
        from .testing import make_product
        from .types import refresh_types

        pack = make_product(self.set, name="Archazia's Island Booster Pack", product_type="booster_box")
        tin = make_product(self.set, name="Archazia's Island Tin", product_type="collection_box")
        # The owner sets the type in Django Admin: the change is logged as Admin logs it.
        form = modelform_factory(Product, fields=["product_type"])({"product_type": "booster_box"}, instance=pack)
        form.changed_data.append("product_type")
        owner = get_user_model().objects.create_superuser("owner", "owner@example.com", "x")
        LogEntry.objects.create(
            user=owner, content_type=ContentType.objects.get_for_model(Product), object_id=str(pack.pk),
            object_repr=pack.name, action_flag=CHANGE, change_message=construct_change_message(form, [], False),
        )
        self.assertEqual(refresh_types(), 0)
        self.assertEqual(Product.objects.get(pk=pack.pk).product_type, "booster_box")
        self.assertEqual(Product.objects.get(pk=tin.pk).product_type, "collection_box")   # Lorcana sells no tins


class CoverageRuleTests(TestCase):
    """Sealed products the rules used to leave out, found by the Insights list of items left out (13 Oct 2026)."""

    def kind(self, title, price="40"):
        sealed = classify(title, price=Decimal(price))
        return sealed and sealed.product_type

    def test_a_bracketed_pre_order_tag_does_not_swallow_the_name(self):
        sealed = classify("[Pre Order] Magic The Gathering Lorwyn Eclipsed Collector Booster Box", price=Decimal("300"))
        self.assertEqual((sealed.product_type, sealed.name), ("collector_booster_box", "Lorwyn Eclipsed Collector Booster Box"))
        self.assertEqual(classify("(Pre-Order) Pokemon Ascended Heroes Elite Trainer Box", price=Decimal("50")).name,
                         "Ascended Heroes Elite Trainer Box")
        self.assertEqual(tidy_name("Pokemon Surging Sparks Booster Box - Pre-Order"), "Pokemon Surging Sparks Booster Box")

    def test_a_plain_booster_pack_counts_under_two_pounds(self):
        self.assertEqual(self.kind("Pokemon Storm Emeralda m6 Korean Booster Pack", "1.79"), "booster_pack")
        self.assertEqual(self.kind("Yu-Gi-Oh! Legacy of Darkness LOD-KR Korean Booster Pack", "0.59"), "booster_pack")
        # Single cards and anything else under £2 stay out.
        self.assertIsNone(self.kind("Pikachu 025/165 Holo", "1.20"))
        self.assertIsNone(self.kind("Pokemon Surging Sparks Booster", "1.50"))
        self.assertIsNone(self.kind("Pokemon Storm Emeralda m6 Korean Booster Pack", "0.30"))

    def test_sealed_kinds_the_rules_did_not_know(self):
        for title, kind in [
            ("Magic: The Gathering: Lorwyn Eclipsed - Draft Night", "collection_box"),
            ("Magic: The Gathering: Avatar: The Last Airbender - The Black Sun Invasion Scene Box", "collection_box"),
            ("Pokemon TCG: Holiday Calendar 2025", "collection_box"),
            ("Yu-Gi-Oh! Magnificent Monsters Tuck Box", "collection_box"),
            ("Pokemon Scarlet & Violet Pokemon Center Hiroshima Japanese Special Box", "collection_box"),
            ("Disney Lorcana Illumineer's Quest: The Great Hunny Rescue", "collection_box"),
            ("2026 Topps Premier League Chrome Hanger Box", "booster_box"),
            ("Topps Flagship Premier League 2026/27 Full Box", "booster_box"),
            ("One Piece Starter Decks ST31-ST36 (Red Luffy (ST-31))", "deck"),
        ]:
            with self.subTest(title=title):
                self.assertEqual(self.kind(title), kind)
        # An Illustration Box's name is only its code, which names lose, so it stays out rather than merge.
        self.assertIsNone(self.kind("One Piece Card Game - Illustration Box (IB-06)"))

    def test_counter_means_an_accessory_only_in_its_own_phrases(self):
        self.assertEqual(self.kind("Magic: The Gathering: Universes Beyond Final Fantasy - Commander Deck Counter Blitz"), "deck")
        self.assertEqual(self.kind("Pokemon Surging Sparks Booster Pack Counter Display (24)"), "booster_box")
        self.assertIsNone(self.kind("Pokemon Spindown Life Counter"))
        self.assertIsNone(self.kind("Magic Damage Counters Set"))

    def test_a_promo_single_named_like_a_kind_stays_out(self):
        # "Iron Bundle" is a Pokemon; SVP 066 is its promo number. Zatu files it under Trading Card Games.
        self.assertIsNone(classify("Iron Bundle SVP 066 - Holo", "Trading Card Games", "The Pokemon Company", ("pokemon",), Decimal("3.50")))
        self.assertEqual(self.kind("Pokemon Sword & Shield SWSH12 Silver Tempest Booster Box"), "booster_box")
        self.assertEqual(self.kind("Pokemon Holo Collection Box"), "collection_box")


class ImpactLeagueRuleTests(TestCase):
    """What reading Impact League TCG (15 Oct 2026) showed the rules missed."""

    def test_an_all_nines_price_means_not_for_sale(self):
        for price in ("999", "999.00", "999.99", "9999.99"):
            with self.subTest(price=price):
                self.assertIsNone(classify("Pokemon Paldea Evolved Booster Box", price=Decimal(price)))
        for price in ("99.99", "1999.99", "515.00"):
            with self.subTest(price=price):
                self.assertIsNotNone(classify("Pokemon Paldea Evolved Booster Box", price=Decimal(price)))

    def test_second_hand_stock_is_left_out(self):
        for title in ("Pokémon TCG: Mega Charizard ex Tin (TRADE IN)", "Pre-Owned Evolving Skies Booster Box",
                      "Second Hand Lost Origin Elite Trainer Box", "Pokémon TCG: Poke Ball Tin (2025) (TRADE/IMPORT)",
                      "Pokemon Perfect Order Booster Pack (TRADE)"):
            with self.subTest(title=title):
                self.assertIsNone(classify(title, price=Decimal("40")))
        # A product named for trading is not second-hand.
        self.assertIsNotNone(classify("Pokemon Trick or Trade BOOster Bundle 2023", price=Decimal("40")))

    def test_shop_words_around_the_name_are_dropped(self):
        stock = classify("NEW SHOP STOCK Pokemon Gyarados ex Premium Collection", price=Decimal("70"))
        self.assertEqual(stock.name, "Gyarados ex Premium Collection")
        margin = classify("One Piece Card Game - OP-10 - Royal Blood - Booster Box (Margin)", price=Decimal("100"))
        self.assertTrue(margin.name.endswith("Booster Box"), margin.name)


class CardNumberRuleTests(TestCase):
    """The card-number rule took "Set 01", "OP 18" and "SV 151" for single cards, so the hourly tidy deleted
    every Riftbound booster and Champion Deck as not sealed."""

    def test_a_set_number_at_the_start_is_a_sealed_product(self):
        for title in ("Riftbound Set 01 Origins Booster Pack", "Riftbound Set 03 Unleashed Champion Deck Vex",
                      "One Piece OP 18 The Dominance of God Booster Pack", "One Piece OP 01 & OP 02 Booster Box",
                      "Pokemon SV 151 Booster Bundle",
                      "One Piece Double Pack Set DP 09 OP 14 Booster Bundle with DON Card"):
            with self.subTest(title=title):
                self.assertIsNotNone(classify(title, vendor="", tags=(), price=10), title)

    def test_a_card_number_at_the_start_is_still_a_single(self):
        for title in ("One Piece OP01-001 Roronoa Zoro Leader", "One Piece ST10-005 Trafalgar Law",
                      "Dragon Ball Super BT22-045 Son Goku SR", "Yu-Gi-Oh LOB-001 Blue-Eyes White Dragon",
                      "One Piece DON Card (Nami): DON Non Foil English One Piece TCG Card: PRB02"):
            with self.subTest(title=title):
                self.assertIsNone(classify(title, vendor="", tags=(), price=10), title)


class CardFromAPackSetTests(TestCase):
    """One card from a set whose own name has a word for a sealed product. The owner, 30 Nov 2026, with three cards
    from the Chinese Gem Pack sets on the site as booster packs, one of them graded: "please correct these cards
    that have made it on the site. Please prevent this"."""

    CARDS = (
        "Pokemon 2025 Gem Pack Captain Pikachu Gem Mint 10",                                   # Kenny's Kards
        "Pokemon Glaceon V (Simplified Chinese) #0813/14 Gem Pack 2",                          # RareTCG
        "Pokemon Gem Pack Vol 1 (Simplified Chinese) Choose Your Card (1701/04 Poké Ball)",    # Winston's Emporium
        "Pokemon Captain Pikachu #0705 Gem Pack Reverse Foil Master Ball",
        "Pokemon Pikachu Gem Pack Vol 2 BGS 9.5", "Pokemon Mewtwo Gem Pack Slab Mint 10",
        "Pokemon Glaceon V Gem Pack 2 (Simplified Chinese)", "Pokemon Charizard ex Gem Pack Vol 3",
        # Magic's Mystery Booster 2, filed as a booster pack and named as "a single pack" in the comparing guide.
        "Magic: The Gathering Iona, Shield of Emeria Mystery Booster 2 (Mythic) (English / Excellent / Normal)",
    )
    SEALED = (
        ("Pokemon Gem Pack Vol 2 Booster Box (Simplified Chinese)", "booster_box"),
        ("Pokemon Gem Pack Vol 1 (Simplified Chinese)", "booster_pack"),
        ("Pokemon Gem Pack Vol 3 Booster Pack Simplified Chinese", "booster_pack"),
        ("Pokemon Charizard ex Gem Pack Vol 3 Booster Box", "booster_box"),
        # A season is no card number, and a tin's own variant no card.
        ("Topps Match Attax 2025/26 Booster Pack", "booster_pack"),
        ("Panini Premier League 2025/26 Adrenalyn XL Booster Box", "booster_box"),
        ("Pokemon Poké Ball Tin 2024 (Poké Ball)", "tin"),
        ("Pokemon Base Set Booster Box 1999/2000 Sealed", "booster_box"),
    )

    def test_a_card_is_never_read_as_the_pack_its_set_is_named_after(self):
        for title in self.CARDS:
            with self.subTest(title=title):
                self.assertIsNone(classify(title, price=10), title)

    def test_the_sets_own_packs_and_boxes_and_a_season_still_are(self):
        for title, kind in self.SEALED:
            with self.subTest(title=title):
                sealed = classify(title, price=30)
                self.assertIsNotNone(sealed, title)
                self.assertEqual(sealed.product_type, kind, title)

    def test_the_hourly_tidy_takes_down_the_ones_already_on_the_site(self):
        from io import StringIO

        from django.core.management import call_command

        from catalogue.models import Product, RemovedProduct
        from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

        gem = make_set(make_game(), name="Gem Pack Vol 2", slug="gem-pack-vol-2")
        shop = make_retailer("Kenny's Kards", slug="kennys-kards")
        cards = [make_product(gem, name=name, slug=f"card-{n}", product_type="booster_pack") for n, name in enumerate((
            "2025 Gem Pack Captain Pikachu Gem Mint 10", "Glaceon V (Simplified Chinese) #0813/14 Gem Pack 2",
            "Gem Pack Vol 1 (Simplified Chinese) Choose Your Card (1701/04 Poké Ball)"))]
        box = make_product(gem, name="Gem Pack Vol 2 Booster Box (Simplified Chinese)", slug="gem-box",
                           product_type="booster_box")
        for product in (*cards, box):
            make_listing(product, shop, price="60.00", url=f"https://kennys.example/{product.slug}")
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertEqual(list(Product.objects.values_list("slug", flat=True)), ["gem-box"])
        # Each card's address says the page is gone, so search engines drop it.
        self.assertEqual(RemovedProduct.objects.count(), 3)
        self.assertEqual(self.client.get(cards[0].get_absolute_url()).status_code, 410)


class CardFromACollectionSetTests(TestCase):
    """One card from a set whose own name says collection, which made each a collection box. The owner, 3 Dec 2026,
    of "Pikachu RC29/RC32 Generations Radiant Collection Pokémon TCG English" at £92.90: "Cards are getting through
    again". The site had ten such pages that day: two Radiant Collection cards and eight First Partners promos."""

    CARDS = (
        "Pikachu RC29/RC32 Generations Radiant Collection Pokémon TCG English",
        "Generations Radiant Collection RC22 Diancie",
        "Bulbasaur 2026 Pokemon Mega Evolution First Partners Collection Promo 37 Ungraded One Size",
        "Rowlet 2026 Pokemon Mega Evolution First Partners Collection Promo 43 Ungraded One Size",
        # The other galleries numbered the same way, and a gallery's number in small letters.
        "Pokemon Charizard TG03/TG30 Brilliant Stars Trainer Gallery Collection",
        "Pokemon Pikachu VMAX GG30/GG70 Crown Zenith Galarian Gallery Collection",
        "Pokemon Charizard GX SV49/SV94 Hidden Fates Collection",
        "Pokemon Pikachu rc29/rc32 Generations Collection",
        "Pokemon Lost Origin Trainer Gallery Collection Pikachu",
    )
    SEALED = (
        # Two starter decks or two sets sold together are no gallery card: the same letters, but too few cards.
        ("One Piece Starter Deck Bundle ST12/ST13", "bundle"),
        ("Pokemon Battle Partners SV9/SV10 Booster Bundle", "bundle"),
        # A collection named after a card, a set's own code and a gallery set's own packs stay.
        ("Pokemon GO Radiant Charizard Collection", "collection_box"),
        ("Pokemon First Partner Illustration Collection Series 1", "collection_box"),
        ("Pokemon Generations Elite Trainer Box", "elite_trainer_box"),
        ("Pokemon Generations Radiant Collection Booster Pack", None),   # still sealed; its type is not this test's
        ("Pokemon Charizard ex Premium Collection Shiny Vault", "collection_box"),
    )

    def test_a_card_is_never_read_as_the_collection_its_set_is_named_after(self):
        for title in self.CARDS:
            with self.subTest(title=title):
                self.assertIsNone(classify(title, price=90), title)

    def test_collections_and_bundles_still_are(self):
        for title, kind in self.SEALED:
            with self.subTest(title=title):
                sealed = classify(title, price=40)
                self.assertIsNotNone(sealed, title)
                if kind:
                    self.assertEqual(sealed.product_type, kind, title)

    def test_an_ebay_title_with_a_gallery_number_or_ungraded_is_a_card_not_the_product(self):
        from catalogue.classify import SINGLE_CARD

        self.assertTrue(SINGLE_CARD.search("Pikachu RC29/RC32 Generations Radiant Collection Pokemon Card NM"))
        self.assertTrue(SINGLE_CARD.search("Charizard Promo 38 Ungraded First Partners Collection"))
        self.assertFalse(SINGLE_CARD.search("One Piece Starter Deck Bundle ST12/ST13"))

    def test_the_hourly_tidy_takes_down_the_ones_already_on_the_site(self):
        from io import StringIO

        from django.core.management import call_command

        from catalogue.models import Product, RemovedProduct
        from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

        generations = make_set(make_game(), name="Generations", slug="generations")
        shop = make_retailer("Harbour Games", slug="harbour-games")
        cards = [make_product(generations, name=name, slug=f"card-{n}", product_type="collection_box")
                 for n, name in enumerate(self.CARDS[:3])]
        box = make_product(generations, name="Generations Elite Trainer Box", slug="generations-etb",
                           product_type="elite_trainer_box")
        for product in (*cards, box):
            make_listing(product, shop, price="92.90", url=f"https://harbour.example/{product.slug}")
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertEqual(list(Product.objects.values_list("slug", flat=True)), ["generations-etb"])
        # Each card's address says the page is gone, so search engines drop it.
        self.assertEqual(RemovedProduct.objects.count(), 3)
        self.assertEqual(self.client.get(cards[0].get_absolute_url()).status_code, 410)


class ClubMerchandiseTests(TestCase):
    """A football club's own merchandise, which a shop's Football category made sports cards. The owner, 30 Nov
    2026, of Arsenal and Celtic gift sets among the sports cards: "gift sets are making it on"."""

    def test_a_clubs_gift_set_fan_bundle_or_figures_are_not_cards(self):
        for title in ("Arsenal FC Fan Bundle", "Arsenal FC Signature Gift Set", "Celtic FC Fan Bundle",
                      "Arsenal FC SoccerStarz Season 25 26 League Winners Team Pack", "Liverpool F.C. Gift Set",
                      "Sunderland AFC Supporter Bundle", "Chelsea FC Stadium Gift Set", "Rangers FC Mini Kit Set",
                      "Manchester City Fan Bundle"):
            with self.subTest(title=title):
                self.assertIsNone(classify(title, shop_type="Football", tags=("football",), price=25), title)

    def test_a_card_makers_club_set_is_still_cards(self):
        from .classify import NOT_SEALED

        # The rule itself leaves a card maker's club set alone (the classifier has no kind for a bare team set).
        self.assertIsNone(NOT_SEALED.search("Topps Arsenal FC Team Set 2025/26"))
        for title, kind in (("Topps Chrome FC Barcelona Team Set Hobby Box", "booster_box"),
                            ("Futera Unique Liverpool FC Collection Box", "collection_box"),
                            ("Panini Premier League 2025/26 Adrenalyn XL Gift Set", "gift_set"),
                            ("Topps Match Attax 2025/26 Booster Bundle", "bundle"),
                            ("Topps UFC Chrome 2025 Hobby Box", "booster_box")):
            with self.subTest(title=title):
                sealed = classify(title, shop_type="Football", price=25)
                self.assertIsNotNone(sealed, title)
                self.assertEqual(sealed.game, "sports-cards", title)


class SolentTitleTests(TestCase):
    """Solent Cards' titles, read on 15 Oct 2026."""

    def test_a_plush_tin_of_booster_packs_is_a_sealed_tin(self):
        sealed = classify("Pokemon Electric Plush Blind Box Tin(Simplified Chinese)", price=Decimal("27"))
        self.assertEqual((sealed.game, sealed.product_type, sealed.name),
                         ("pokemon", "tin", "Electric Plush Blind Box Tin (Simplified Chinese)"))
        # A plush alone is still a toy.
        self.assertIsNone(classify("Pokemon Pikachu Plush 20cm", price=Decimal("15")))
        self.assertIsNone(classify("Pokemon Center Eevee Plush", price=Decimal("25")))

    def test_the_hourly_tidy_keeps_the_plush_tins_listing(self):
        # Solent's address glues the tin to the next word: "...-blind-box-tinsimplified-chinese".
        from io import StringIO

        from django.core.management import call_command

        from .models import Listing, Product
        from .testing import make_game, make_listing, make_retailer

        tin = Product.objects.create(game=make_game(), name="Electric Plush Blind Box Tin (Simplified Chinese)",
                                     product_type="tin")
        listing = make_listing(tin, make_retailer("Solent Cards"),
                               url="https://solentcards.co.uk/products/pokemon-electric-plush-blind-box-tinsimplified-chinese")
        call_command("tidy_listings", stdout=StringIO())
        self.assertTrue(Listing.objects.filter(pk=listing.pk).exists())

    def test_a_bracketed_simplified_chinese_code_stays_in_the_name(self):
        sealed = classify("Pokémon Chasing Glory Together Simplified Chinese Slim Booster Box (csv10)", price=Decimal("27"))
        self.assertEqual(sealed.name, "Chasing Glory Together Simplified Chinese Slim Booster Box (csv10)")
        # Other bracketed codes still go.
        self.assertEqual(classify("One Piece Emperors in the New World Booster Box (OP-09)", price=Decimal("90")).name,
                         "Emperors in the New World Booster Box")


class StarWarsGameTests(TestCase):
    """Cosmic Collectables titles say only "Star wars", and the shop tags them Pokemon."""

    def test_star_wars_alone_names_star_wars_unlimited(self):
        sealed = classify("Star wars Booster Pack Ashes of the Empire (16 Cards)", "Booster Pack", "Pokemon", ("pokemon",), 9)
        self.assertEqual(sealed.game, "star-wars-unlimited")

    def test_a_product_filed_under_the_wrong_game_moves_to_the_one_its_name_says(self):
        from .management.commands.tidy_listings import misfiled
        from .testing import make_game, make_set
        from .models import Product

        pokemon = make_game()
        make_game(name="Star Wars Unlimited", slug="star-wars-unlimited")
        product = Product.objects.create(game=pokemon, product_set=make_set(pokemon),
                                         name="Star wars Booster Pack Secrets of Power (16 Cards)", product_type="booster_pack")
        self.assertEqual({p.pk: g.slug for p, g in misfiled().items()}, {product.pk: "star-wars-unlimited"})


class ToyTests(TestCase):
    def test_building_toys_are_not_card_products(self):
        for title in ("Nanoblock Pokemon Character Pack Pikachu", "Pokemon Mega Construx Pikachu Building Set",
                      "Funko Pop Pokemon Charizard"):
            with self.subTest(title=title):
                self.assertIsNone(classify(title, "", "", (), 10), title)

    def test_fandrop_figure_boxes_are_not_booster_boxes(self):
        """FANDROP is Moose Toys' blind box figures. A shop's "FANDROP Star Wars ... Display" came in as a Star Wars
        Unlimited booster box and led Booster boxes at £13.98 (the owner, 15 Nov 2026: "Not good result")."""
        from .classify import NOT_SEALED

        for title in ("FANDROP Star Wars W1 Figure Display", "Fandrop Star Wars W2 Figure 2 Pack Display",
                      "FANDROP Star Wars Display"):
            with self.subTest(title=title):
                self.assertTrue(NOT_SEALED.search(title))
                self.assertIsNone(classify(title, price=Decimal("13.98")))
        for title in ("Star Wars Unlimited Spark of Rebellion Booster Display", "Star Wars Unlimited Booster Box"):
            with self.subTest(title=title):
                self.assertFalse(NOT_SEALED.search(title))

    def test_anime_figures_are_not_card_products(self):
        """The owner, 8 Dec 2026, of a Banpresto figure on the site and on his Christmas post as a One Piece collection
        box at £22.99: "Shouldn't have made it on". The shop filed it under One Piece, its line is called "Battle
        Record Collection", and its title never says figure."""
        from .classify import NOT_SEALED

        bonney = "Jewelry Bonney (Most Free Future Ver.) Battle Record Collection Banpresto"
        self.assertIsNone(classify(bonney, tags=("One Piece",), price=Decimal("22.99")))
        self.assertIsNone(classify(bonney, vendor="One Piece", price=Decimal("22.99")))
        for title in ("One Piece Monkey D. Luffy Gear 5 Battle Record Collection", "Banpresto One Piece DXF The Grandline Men",
                      "One Piece Nami Glitter & Glamours", "Pokemon Nendoroid Pikachu", "Dragon Ball Z S.H.Figuarts Goku",
                      "One Piece Portrait of Pirates Zoro", "One Piece Ichibansho Sanji", "Pokemon Pop Up Parade Gengar",
                      "Dragon Ball Super King of Artist Vegeta", "One Piece Grandista Shanks", "Pokemon figma Red",
                      "Naruto Vibration Stars Kakashi", "One Piece World Collectable Figure Vol.1", "Kotobukiya ARTFX J Luffy"):
            with self.subTest(title=title):
                self.assertTrue(NOT_SEALED.search(title), title)
                self.assertIsNone(classify(title, tags=("One Piece", "Pokemon", "Dragon Ball"), price=Decimal("25")))
        # Made by a figure maker, whatever the title says.
        self.assertIsNone(classify("One Piece Luffy Collection", vendor="Banpresto", price=Decimal("25")))
        self.assertIsNone(classify("Pokemon Pikachu Collection Box", vendor="Good Smile Company", price=Decimal("25")))
        # Card products, collections among them, are untouched.
        for title in ("One Piece Card Game Premium Card Collection Best Selection Vol.2",
                      "One Piece Card Game Memorial Collection Booster Box EB-01",
                      "Pokemon TCG Charizard ex Premium Collection", "Pokemon Mega Evolution First Partners Collection",
                      "Dragon Ball Super Card Game Fusion World Booster Box", "Bandai One Piece Card Game Starter Deck ST-21",
                      "Pokemon TCG Holiday Calendar 2026", "Pokemon TCG Pikachu ex Figure Collection"):
            with self.subTest(title=title):
                self.assertFalse(NOT_SEALED.search(title), title)
                self.assertIsNotNone(classify(title, price=Decimal("25")), title)
        self.assertIsNotNone(classify("One Piece Card Game Premium Booster Box", vendor="Bandai", price=Decimal("90")))

    def test_the_hourly_tidy_takes_a_figure_off(self):
        from io import StringIO

        from django.core.management import call_command

        from .models import Product, RemovedProduct
        from .testing import make_game, make_listing, make_product, make_retailer, make_set

        one_piece = make_set(make_game(name="One Piece", slug="one-piece"))
        figure = make_product(one_piece, name="Jewelry Bonney (Most Free Future Ver.) Battle Record Collection Banpresto",
                              slug="jewelry-bonney-battle-record-collection", product_type="collection_box")
        box = make_product(one_piece, name="Premium Card Collection Best Selection Vol.2",
                           slug="premium-card-collection-best-selection-vol-2", product_type="collection_box")
        shop = make_retailer("Anime Shop")
        for product in (figure, box):
            make_listing(product, shop, price="22.99")
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertFalse(Product.objects.filter(pk=figure.pk).exists())
        self.assertTrue(RemovedProduct.objects.filter(slug="jewelry-bonney-battle-record-collection").exists())
        self.assertTrue(Product.objects.filter(pk=box.pk).exists())

    def test_the_hourly_tidy_up_takes_fandrop_off(self):
        from io import StringIO

        from django.core.management import call_command

        from .models import Product, RemovedProduct
        from .testing import make_game, make_listing, make_product, make_retailer, make_set

        product_set = make_set(make_game())
        toy = make_product(product_set, name="FANDROP Star Wars W1 Figure Display", slug="fandrop-star-wars-w1-figure-display",
                           product_type="booster_box")
        box = make_product(product_set, name="Spark of Rebellion Booster Display", slug="spark-of-rebellion-booster-display",
                           product_type="booster_box")
        shop = make_retailer("Toy Shop")
        for product in (toy, box):
            make_listing(product, shop, price="13.98")
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertFalse(Product.objects.filter(pk=toy.pk).exists())
        self.assertTrue(RemovedProduct.objects.filter(slug="fandrop-star-wars-w1-figure-display").exists())
        self.assertTrue(Product.objects.filter(pk=box.pk).exists())


class PackNotesTests(TestCase):
    """A shop's note of what a pack or box holds is not part of the name: with it the shop's pack became a
    second product beside everyone else's (Titan Cards, Oct 2026)."""

    def test_cards_per_pack_and_pack_counts_after_a_bar_leave_the_name(self):
        cases = {
            "Pokémon TCG Nihil Zero M3 Japanese Booster Pack | 5 Cards Per Pack": "Nihil Zero M3 Japanese Booster Pack",
            "Pokemon TCG Mega Symphonia m1s Japanese Booster Pack (5 Cards)": "Mega Symphonia m1s Japanese Booster Pack",
            "Pokémon TCG Nihil Zero M3 Japanese Booster Box | 30 Packs | 5 Cards Per Pack": "Nihil Zero M3 Japanese Booster Box",
            "Triplet Beat SV1A Korean Booster Pack 5 Cards Per Pack": "Triplet Beat SV1A Korean Booster Pack",
            "Raging Surf SV3A Korean Booster Pack, 5 cards in each pack": "Raging Surf SV3A Korean Booster Pack",
        }
        for title, expected in cases.items():
            with self.subTest(title=title):
                self.assertEqual(clean_name(title, "pokemon"), expected)
                sealed = classify(title, shop_type="Pokemon", price=Decimal("2.15"))
                self.assertEqual(sealed.product_type, "booster_box" if "Box" in expected else "booster_pack")

    def test_a_count_that_is_part_of_the_name_stays(self):
        for title in ("Pokemon 151 Booster Bundle", "Terastal Festival SV8A Booster Pack 10 Cards Japanese High Class",
                      "Scarlet & Violet Journey Together Booster Pack Contains 10 Pokemon Cards"):
            with self.subTest(title=title):
                self.assertEqual(clean_name(title, "pokemon"), title.removeprefix("Pokemon "))

    def test_a_name_already_in_the_catalogue_is_tidied_the_same_way(self):
        self.assertEqual(tidy_name("Nihil Zero M3 Japanese Booster Pack 5 Cards Per Pack"), "Nihil Zero M3 Japanese Booster Pack")
        self.assertEqual(tidy_name("TCG Phantom Revenge Booster Box 24 Packs 7 Cards Per Pack"), "TCG Phantom Revenge Booster Box 24 Packs")


class TcgNoteTests(TestCase):
    """"TCG" in brackets or alone in front says only that it is a card game, and "TGC" is shops' slip for it
    (Pixel-Hub, the owner, 1 Nov 2026)."""

    def test_a_new_name_leaves_it_out(self):
        cases = {
            "Pokémon (TGC): Mega Evolution Delta Reign Elite Trainer Box": "Mega Evolution Delta Reign Elite Trainer Box",
            "Pokemon TGC: Delta Reign Booster Bundle": "Delta Reign Booster Bundle",
            "Pokémon (TCG) Prismatic Evolutions Booster Bundle": "Prismatic Evolutions Booster Bundle",
        }
        for title, expected in cases.items():
            with self.subTest(title=title):
                self.assertEqual(clean_name(title, "pokemon"), expected)

    def test_a_name_already_in_the_catalogue_is_tidied(self):
        self.assertEqual(tidy_name("(TGC): Mega Evolution Delta Reign Elite Trainer Box"),
                         "Mega Evolution Delta Reign Elite Trainer Box")
        self.assertEqual(tidy_name("TCG: Ascended Heroes Mini Tin"), "Ascended Heroes Mini Tin")
        # "TCG" that runs into the name is left for clean_name's own rules.
        self.assertEqual(tidy_name("TCG Phantom Revenge Booster Box"), "TCG Phantom Revenge Booster Box")


class LiveRipTests(TestCase):
    """Live rips and breaks are not sealed products (classify.LIVE_RIP). The owner, 9 Nov 2026, after "Vivian's
    Collectible's YouTube Live Rips" showed among Delta Reign's products: "catch the live rip listings automatically"."""

    RIPS = [
        "Vivian's Collectible's YouTube Live Rips - Mega Evolution Delta Reign",
        "Pokemon TCG: Delta Reign Booster Box LIVE RIP",
        "Pokemon Live Break - Surging Sparks Booster Pack",
        "Prismatic Evolutions Elite Trainer Box Rip & Ship",
        "Rip n Ship: Surging Sparks Booster Pack",
        "Rip 'n' Ship Pokemon 151 Booster Bundle",
        "Pokemon Box Break Slot - Journey Together Booster Box",
        "One Piece OP-10 Booster Box Case Break",
        "Random Pack Break: Paldea Evolved Booster Pack",
        "Live Opening - Pokemon 151 Booster Bundle",
        "Twitch Rip - Pokemon Delta Reign Booster Pack",
        "Whatnot Pack - Pokemon Destined Rivals Booster Pack",
        "Pokemon Surging Sparks Booster Pack - Opened Live For You",
        "Pokemon Surging Sparks Booster Pack - we open it on stream",
        "TikTok Live Pack: Pokemon Journey Together Booster Pack",
        "Pokemon Pack Opening - Journey Together Booster Pack",
    ]
    SEALED = [
        "Pokémon TCG: Mega Evolution Delta Reign Booster Box",
        "Magic: The Gathering Outlaws of Thunder Junction Breaking News Collector Booster",
        "Pokemon Live Grand Prix Booster Box",
        "Digimon Card Game Breakthrough Booster Box",
        "Pokemon Ripple Booster Pack",
        "Star Wars Unlimited Spark of Rebellion Booster Box",
        "Pokemon Journey Together Booster Bundle",
    ]

    def test_a_live_rip_or_break_is_never_listed(self):
        from .classify import LIVE_RIP

        for title in self.RIPS:
            with self.subTest(title=title):
                self.assertIsNone(classify(title, price=Decimal("10.00")))
                self.assertTrue(LIVE_RIP.search(title))
        for title in self.SEALED:
            with self.subTest(title=title):
                self.assertIsNotNone(classify(title, price=Decimal("100.00")))
                self.assertFalse(LIVE_RIP.search(title))

    def test_the_hourly_tidy_up_takes_one_already_listed_off(self):
        from io import StringIO

        from django.core.management import call_command

        from .models import Product, RemovedProduct
        from .testing import make_game, make_listing, make_product, make_retailer, make_set

        reign = make_set(make_game(), name="Mega Evolution - Delta Reign", slug="delta-reign")
        shop = make_retailer("Famous Grail")
        rip = make_product(reign, name="Vivian's Collectible's YouTube Live Rips", slug="vivians-live-rips",
                           product_type="booster_pack")
        box = make_product(reign, name="Mega Evolution Delta Reign Booster Box", slug="delta-reign-box",
                           product_type="booster_box")
        make_listing(rip, shop, price="9.98")
        make_listing(box, shop, price="150.00")
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertFalse(Product.objects.filter(pk=rip.pk).exists())
        self.assertTrue(RemovedProduct.objects.filter(slug="vivians-live-rips").exists())   # its page answers 410 Gone
        self.assertTrue(Product.objects.filter(pk=box.pk).exists())

    def test_ebay_refuses_a_live_rip_that_names_the_product(self):
        from . import ebay
        from .testing import make_game, make_product, make_set

        box = make_product(make_set(make_game(), name="Surging Sparks", slug="surging-sparks", code="SSP"),
                           name="Surging Sparks Booster Box", slug="ssp-box", product_type="booster_box")
        self.assertTrue(ebay.junk(box, "Pokemon Surging Sparks Booster Box LIVE BREAK slot"))
        self.assertTrue(ebay.junk(box, "Surging Sparks Booster Box Rip and Ship"))
        self.assertFalse(ebay.junk(box, "Pokemon Surging Sparks Booster Box 36 Packs Sealed"))


class FootwearTests(TestCase):
    """Football boots and trainers a sports shop names "... World Cup Pack ... UK 10" are not cards: 330 pages on
    9 Nov 2026, one for each shoe size (classify.NOT_SEALED)."""

    SHOES = [
        "adidas F50 Hyperfast Elite Laceless FG Chaos vs Control World Cup Pack UK 10",
        "adidas Samba BAPE World Cup Pack White Forest UK 9",
        "A Bathing Ape BAPE STA KidSuper World Cup Pack England UK 7",
        "New Balance FuelCell Ohtani 1 TF Shohei Ohtani International Baseball Pack Navy UK 8",
        "2015 Nike Basketball Class of 97 Pack UK 7.5 US 8.5 EU 42",
        "Nike SB Zoom Tennis Classic World Cup Pack Hyper Pink UK 6 EU 39",
    ]
    CARDS = [
        "Topps Chrome UEFA Champions League Hobby Box",
        "2024 Panini Prizm FIFA World Cup Hobby Box",
        "2025-26 Topps UK Edition Football Hobby Box",
        "Mega Evolution Delta Reign Elite Trainer Box",
    ]

    def test_boots_and_trainers_are_never_listed_and_card_boxes_are(self):
        from .classify import NOT_SEALED

        for title in self.SHOES:
            with self.subTest(title=title):
                self.assertTrue(NOT_SEALED.search(title))
                self.assertIsNone(classify(title, price=Decimal("180.00")))
        for title in self.CARDS:
            with self.subTest(title=title):
                self.assertFalse(NOT_SEALED.search(title))

    def test_the_hourly_tidy_up_takes_the_boots_already_listed_off(self):
        from io import StringIO

        from django.core.management import call_command

        from .models import Product, RemovedProduct
        from .testing import make_game, make_listing, make_product, make_retailer, make_set

        cards = make_set(make_game("Sports Cards", slug="sports-cards"), name="Topps", slug="topps")
        boot = make_product(cards, name=self.SHOES[0], slug="adidas-f50-world-cup-pack-uk-10",
                            product_type="booster_pack")
        make_listing(boot, make_retailer("Kit Room"), price="249.99")
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertFalse(Product.objects.filter(pk=boot.pk).exists())
        self.assertTrue(RemovedProduct.objects.filter(slug="adidas-f50-world-cup-pack-uk-10").exists())


class ShopMarkTests(TestCase):
    """Marks some shops add to every name make no second page (matching.shop_marks_off). The owner, 9 Nov 2026,
    with "Delta Reign Booster Pack (MARKET)" at Impact beside "Delta Reign Booster Pack" at eight shops: "Other
    duplicates are getting through probably"."""

    def test_new_names_come_without_the_marks(self):
        for title, name in [
            ("Delta Reign Booster Pack (MARKET)", "Delta Reign Booster Pack"),
            ("Hidden Fates Elite Trainer Box - TCGShopUK.co.uk", "Hidden Fates Elite Trainer Box"),
            ("Hidden Fates Elite Trainer Box | tcgshopuk.co.uk", "Hidden Fates Elite Trainer Box"),
            ("2026 Pokemon Mega Evolution Pitch Black Elite Trainer Box One Size",
             "Mega Evolution Pitch Black Elite Trainer Box"),
            ("Winterspell Booster Box - One Size", "Winterspell Booster Box"),
        ]:
            with self.subTest(title=title):
                self.assertEqual(tidy_name(title), name)
        # A year with no till's mark, and a word that only contains "market", stay.
        self.assertEqual(tidy_name("2024 Pokemon Holiday Calendar"), "2024 Pokemon Holiday Calendar")
        self.assertIn("Aftermarket", tidy_name("Aftermarket World Championships Deck"))

    def test_names_that_differ_only_by_the_marks_or_a_series_name_share_a_key(self):
        from .management.commands.merge_duplicates import merge_key

        same = [
            ("Delta Reign Booster Pack (MARKET)", "Delta Reign Booster Pack", "pokemon"),
            ("Adventures in the Forgotten Realms Collector Booster Box - tcgshopuk.co.uk",
             "Adventures in the Forgotten Realms Collector Booster Box", "magic-the-gathering"),
            ("2026 Disney Lorcana Ravensburger Wilds Unknown Illumineers Trove One Size",
             "Wilds Unknown Illumineers Trove", "lorcana"),
            ("Mega Evolution Base Set Booster Box", "Mega Evolution Booster Box", "pokemon"),
            ("Scarlet & Violet Base Set Booster Pack", "Scarlet & Violet Booster Pack", "pokemon"),
            ("Star Wars Booster Box Shadows of the Galaxy", "Shadows of the Galaxy Booster Box", "star-wars-unlimited"),
            ("DivineZ Envoys of the Crimson Moon Booster Box", "Envoys of the Crimson Moon Booster Box",
             "cardfight-vanguard"),
        ]
        apart = [
            ("2024 Pokemon Holiday Calendar", "2025 Pokemon Holiday Calendar", "pokemon"),
            ("Base Set Booster Pack", "Base Set 2 Booster Pack", "pokemon"),
            ("Delta Reign 3 Pack Blister Seel", "Delta Reign 3 Pack Blister", "pokemon"),
            ("Aftermarket World Championships Deck", "World Championships Deck", "magic-the-gathering"),
        ]
        for a, b, game in same:
            with self.subTest(a=a):
                self.assertEqual(merge_key(a, game), merge_key(b, game))
        for a, b, game in apart:
            with self.subTest(a=a):
                self.assertNotEqual(merge_key(a, game), merge_key(b, game))

    def test_the_hourly_tidy_up_folds_a_marked_page_into_its_twin(self):
        from io import StringIO

        from django.core.management import call_command

        from .models import Product, ProductAlias
        from .testing import make_game, make_listing, make_product, make_retailer, make_set

        reign = make_set(make_game(), name="Mega Evolution - Delta Reign", slug="delta-reign")
        pack = make_product(reign, name="Delta Reign Booster Pack", slug="delta-reign-booster-pack",
                            product_type="booster_pack")
        market = make_product(reign, name="Delta Reign Booster Pack (MARKET)", slug="delta-reign-booster-pack-market",
                              product_type="booster_pack")
        for n, shop in enumerate(("Harbour Games", "Kestrel Cards")):
            make_listing(pack, make_retailer(shop), price=f"5.{49 + n}")
        impact = make_listing(market, make_retailer("Impact"), price="6.49", delivery="5.99")
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertFalse(Product.objects.filter(pk=market.pk, is_active=True).exists())
        impact.refresh_from_db()
        self.assertEqual(impact.product_id, pack.pk)
        self.assertEqual(pack.listings.count(), 3)
        # The old address leads to the one page.
        self.assertTrue(ProductAlias.objects.filter(slug="delta-reign-booster-pack-market", product=pack).exists())
        self.assertRedirects(self.client.get("/products/delta-reign-booster-pack-market/"), pack.get_absolute_url(),
                             status_code=301, fetch_redirect_response=False)


class AcrylicDisplayTests(TestCase):
    """A clear plastic case to stand a box in is an accessory: "Acrylic Booster Box Display Japanese Pokémon Booster
    Box" led the Booster boxes list at £19.98 on 9 Nov 2026."""

    def test_a_case_for_a_box_is_not_a_box(self):
        from .classify import NOT_SEALED

        for title in ("Acrylic Booster Box Display Japanese Pokémon Booster Box", "Acrylic Display Case for Booster Boxes",
                      "Acrylic ETB Case"):
            with self.subTest(title=title):
                self.assertTrue(NOT_SEALED.search(title))
                self.assertIsNone(classify(title, price=Decimal("19.98")))
        for title in ("Mega Evolution Delta Reign Booster Box", "Brilliant Illusions csv8 C Simplified Chinese Slim Booster Box"):
            with self.subTest(title=title):
                self.assertFalse(NOT_SEALED.search(title))


class StationeryAndModelTests(TestCase):
    """Things a card shop sells that are not cards: "Center Japan Pikachu Desktop File" (Japan2UK, filed under "Storage
    File Display") came in as a booster box on 10 Nov 2026, beside Pokémon Center notebooks, a plate collection and
    One Piece model ships."""

    def test_stationery_homeware_and_model_kits_are_not_sealed(self):
        from .classify import NOT_SEALED

        for title in ("Pokemon Center Japan - Pikachu Desktop File", "Pokemon Center Japan Clear File Set",
                      "Center Japan Mix Fruit Campus Notebook (A 5 Book Pack)", "A5 Notebook Star Wars BB-8",
                      "Center Japan What's Your Charm Point Plate Collection",
                      "Bandai One Piece Grand Ship Collection Going Merry Classic Display Stand MK57427",
                      "Grand Ship Collection Red Force Model Kit", "Plastic Model Collection Quick 14 Tepig"):
            with self.subTest(title=title):
                self.assertTrue(NOT_SEALED.search(title))
                self.assertIsNone(classify(title, price=Decimal("24.99")))

    def test_sealed_products_with_near_words_stay(self):
        from .classify import NOT_SEALED

        for title in ("Pokemon Sword & Shield Pokemon GO Japanese Card File Set", "Scarlet & Violet N Korean Collection File Set",
                      "The Hobbit Scene Box: Crack the Plates", "Umbreon Display Frame Collection Box",
                      "One Piece OP-11 Booster Display"):
            with self.subTest(title=title):
                self.assertFalse(NOT_SEALED.search(title))

    def test_a_shop_category_of_storage_or_stationery_is_not_cards(self):
        self.assertIsNone(classify("Pokemon Center Japan - Pikachu Desktop", shop_type="Storage File Display",
                                   vendor="Pokemon Center", price=Decimal("24.99")))
        for category in ("Card Storage", "Stationery", "Pokemon Accessories", "Merchandise"):
            with self.subTest(category=category):
                self.assertIsNone(classify("Pokemon Pikachu Booster Box", shop_type=category, price=Decimal("50")))

    def test_display_alone_names_booster_boxes_but_not_inside_a_longer_category(self):
        from .classify import find_type

        for category in ("Display", "Displays", "Booster Display", "Booster Displays", "Display Box"):
            with self.subTest(category=category):
                self.assertEqual(find_type("Pokemon Stellar Crown", category), "booster_box")
        for category in ("Storage File Display", "Card Display Frames"):
            with self.subTest(category=category):
                self.assertIsNone(find_type("Pokemon Pikachu", category))
        # The title still decides when it names the kind.
        self.assertEqual(find_type("Stellar Crown Booster Box", "Card Display Frames"), "booster_box")

    def test_the_hourly_tidy_up_takes_them_off(self):
        from io import StringIO

        from django.core.management import call_command

        from .models import Product, RemovedProduct
        from .testing import make_game, make_listing, make_product, make_retailer, make_set

        product_set = make_set(make_game())
        desk = make_product(product_set, name="Center Japan Pikachu Desktop File", slug="center-japan-pikachu-desktop-file",
                            product_type="booster_box")
        box = make_product(product_set, name="Prismatic Evolutions Booster Box", slug="prismatic-evolutions-booster-box",
                           product_type="booster_box")
        shop = make_retailer("Japan2UK")
        for product in (desk, box):
            make_listing(product, shop, price="24.99")
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertFalse(Product.objects.filter(pk=desk.pk).exists())
        self.assertTrue(RemovedProduct.objects.filter(slug="center-japan-pikachu-desktop-file").exists())
        self.assertTrue(Product.objects.filter(pk=box.pk).exists())


class SettledKindTests(TestCase):
    """Names that settle their own kind (classify.SETTLED_KINDS). The owner, 11 Nov 2026, with the Pokémon page: a mini
    tin was a Booster box and a single pack blister a Booster bundle."""

    def test_a_mini_tin_from_a_display_is_a_tin(self):
        from .classify import find_type, plain_type

        for title in ("Mini Tins Assorted Display 30th Celebration 1 At Random", "Paldean Fates Mini Tin Display",
                      "Ascended Heroes Mini Tin (Pikachu)"):
            with self.subTest(title=title):
                self.assertEqual(find_type(title, "Booster Display"), "tin")
                self.assertEqual(classify(title, "", "", ("Pokemon",), Decimal("12")).product_type, "tin")
        self.assertEqual(plain_type("Mini Tins Assorted Display 30th Celebration 1 At Random", "booster_box"), "tin")
        # A booster display, and a Mega Tin (a collection box), keep theirs.
        self.assertEqual(find_type("Surging Sparks Booster Display"), "booster_box")
        self.assertEqual(find_type("Mega Tin Collection"), "collection_box")

    def test_a_single_pack_blister_is_a_pack_and_three_packs_a_bundle(self):
        from .classify import find_type, plain_type

        for title in ("Pitch Black Single Pack Blister (Slowpoke)", "Delta Reign 1 Pack Blister", "Single Booster Pack Blister"):
            with self.subTest(title=title):
                self.assertEqual(find_type(title), "booster_pack")
        sealed = classify("Pitch Black Single Pack Blister (Slowpoke)", "Booster Packs", "Clifford TCG", ("Pokemon",),
                          Decimal("7.25"))
        self.assertEqual(sealed.product_type, "booster_pack")
        self.assertEqual(plain_type("Pitch Black Single Pack Blister (Slowpoke)", "bundle"), "booster_pack")
        self.assertIsNone(plain_type("Pitch Black Single Pack Blister (Slowpoke)", "booster_pack"))
        self.assertEqual(find_type("Pitch Black 3 Pack Blister (Binacle)"), "bundle")

    def test_a_display_named_after_another_kind_holds_that_kind_not_booster_packs(self):
        """A Search Console review, 3 Dec 2026, found the Pokémon booster boxes page unindexed and its summary calling
        "CSGC Charizard Display Set Blind Box" at £20 the cheapest booster box. These were booster boxes that day."""
        from .classify import plain_type

        for title, kind in (
            ("CSGC Charizard Display Set Blind Box", "collection_box"),
            ("Charizard Simplified Chinese Display Set Gift Blind Box (csMC)", "collection_box"),
            ("Chinese: Original Partner Display Set Charmander, Bulbasaur and Squirtle (Charmander)", "collection_box"),
            ("Simplified Chinese Pokemon: Terastal Grand Gathering Display Charm Box", "collection_box"),
            ("Delta Reign Build & Battle Display Double Sleeved", "collection_box"),
            ("Obsidian Flames English Build & Battle Box", "collection_box"),
            ("Obsidian Flames Build and Battle Stadium", "collection_box"),
            ("Black Bolt Booster Bundle Display (10 Bundles)", "bundle"),
            ("White Flare Booster Bundle Display Box", "bundle"),
            ("Paradox Rift SV4 Checklane Blister Display 12 Blisters", "bundle"),
            ("Scarlet & Violet Prismatic Evolutions 8 Tin Mini Display", "tin"),
            ("Terastal Grand Crystal Gathering Simplified Chinese Card Display Frame Set Blind Box", "collection_box"),
            ("Destined Rivals Premium Checklane Display", "bundle"),
        ):
            with self.subTest(title=title):
                self.assertEqual(classify(f"Pokemon {title}", price=Decimal("30")).product_type, kind)
                self.assertEqual(plain_type(title, "booster_box"), kind)
        # Booster boxes, a booster display numbered as a set, and a Build & Battle box keep theirs.
        for title, kind in (("Surging Sparks Booster Box", "booster_box"), ("Delta Reign Half Booster Box", "booster_box"),
                            ("Destined Rivals Booster Display Box", "booster_box"),
                            ("Paradox Veil csv6 C Simplified Chinese Slim Booster Box", "booster_box"),
                            ("A Lawless Time Booster Display Set 7 (24)", "booster_box"),
                            ("Delta Reign Build & Battle Box", "collection_box"),
                            ("Gem Pack Vol 4 Simplified Chinese Blind Box Booster Box", "booster_box"),
                            ("Gem Pack Vol 4 Simplified Chinese Booster Box Blind Box", "booster_box"),
                            ("Electric Plush Blind Box Tin", "tin")):
            with self.subTest(title=title):
                self.assertEqual(classify(f"Pokemon {title}", price=Decimal("30")).product_type, kind)

    def test_a_figure_makers_box_and_lorcanas_starter_game_never_lead_a_kind_of_box(self):
        """A test of the site, 24 Dec 2026."""
        from .classify import plain_type

        self.assertIsNone(classify("One Piece Mighty Jaxx Blind Box Premium Collection", price=Decimal("15.99")))
        self.assertEqual(plain_type("Shimmering Skies Gateway", "collection_box"), "deck")
        self.assertIsNone(plain_type("Shimmering Skies Illumineer's Trove", "collection_box"))

    def test_a_box_of_a_set_named_a_collection_is_refiled_as_a_booster_box(self):
        """A test of the site, 24 Dec 2026: "Rarity Collection 5 Booster Box" stood among Collector's sets."""
        from .classify import plain_type

        for name, kind in (("Rarity Collection 5 Booster Box", "booster_box"),
                           ("Rarity Collection V 1st Edition Booster Display Box", "booster_box"),
                           ("25th Anniversary Rarity Collection II Premium Booster Pack", "booster_pack"),
                           ("Pikachu Collection with 4 Booster Packs", None),
                           ("Pikachu Premium Collection Booster Box", None),
                           ("25th Anniversary Rarity Collection Booster", None)):
            with self.subTest(name=name):
                self.assertEqual(plain_type(name, "collection_box"), kind)

    def test_a_game_the_site_does_not_cover_never_takes_a_shops_category(self):
        """A test of the site, 24 Dec 2026: two Gundam sets were labelled Dragon Ball on the Deals page."""
        for title in ("Gundam Premium Card Collection Gundam Assemble Iron Blooded Orphans",
                      "Future Card Buddyfight Booster Pack"):
            self.assertIsNone(classify(title, shop_type="Dragon Ball Super", price=Decimal("30")), title)
        self.assertIsNotNone(classify("Weiss Schwarz Gundam The Witch from Mercury Booster Box", price=Decimal("60")))

    def test_riftbounds_champion_deck_displays_and_starter_box_are_not_booster_boxes(self):
        from .classify import plain_type

        self.assertEqual(plain_type("Riftbound Champion Deck Jinx Display", "booster_box"), "deck")
        self.assertEqual(plain_type("Origins Proving Grounds", "booster_box"), "collection_box")
        self.assertEqual(plain_type("Origins Proving Grounds Box Set", "other"), "collection_box")
        self.assertEqual(classify("Riftbound Champion Deck Jinx Display (6)", price=Decimal("90")).product_type, "deck")

    def test_the_ones_already_on_the_site_are_retyped_at_the_next_update(self):
        from io import StringIO

        from django.core.management import call_command

        from .models import Product
        from .testing import make_game, make_product, make_set

        pset = make_set(make_game())
        tin = make_product(pset, name="Mini Tins Assorted Display 30th Celebration 1 At Random", slug="mini-tins",
                           product_type="booster_box")
        blister = make_product(pset, name="Pitch Black Single Pack Blister (Slowpoke)", slug="slowpoke-blister",
                               product_type="bundle")
        blind = make_product(pset, name="CSGC Charizard Display Set Blind Box", slug="csgc-blind", product_type="booster_box")
        bundles = make_product(pset, name="Black Bolt Booster Bundle Display (10 Bundles)", slug="bb-display",
                               product_type="booster_box")
        call_command("set_types", stdout=StringIO())
        self.assertEqual(Product.objects.get(pk=tin.pk).product_type, "tin")
        self.assertEqual(Product.objects.get(pk=blister.pk).product_type, "booster_pack")
        self.assertEqual(Product.objects.get(pk=blind.pk).product_type, "collection_box")
        self.assertEqual(Product.objects.get(pk=bundles.pk).product_type, "bundle")
