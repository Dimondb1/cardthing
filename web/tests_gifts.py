"""Christmas gifts (web/gifts.py, includes/season/christmas_gifts.html). The owner's brief, 3 Dec 2026: three tabs, By
budget, Who's it for? and Gift ideas, four tiles in each, every tile opening "matching in-stock product results via the
site's existing browse and filter flow", the panels swiped between "one panel at a time"."""

import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from catalogue.models import Listing, Product, SiteLook
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from content.registry import REGISTRY
from web import design, gifts, seasons

CSS = (Path(settings.BASE_DIR) / "web" / "static" / "css" / "site.css").read_text(encoding="utf-8")
TOKENS = (Path(settings.BASE_DIR) / "web" / "static" / "css" / "tokens.css").read_text(encoding="utf-8")
SCRIPT = (Path(settings.BASE_DIR) / "web" / "static" / "js" / "site.js").read_text(encoding="utf-8")
CHRISTMAS = date(2026, 12, 5)
JANUARY = date(2027, 1, 9)

# The brief's table, in reading order: the tab, the tile's two lines and its picture.
BRIEF = [
    ("budget", "Under £10", "Stocking fillers", "budget-under-10.png"),
    ("budget", "£10 to £25", "Small gifts", "budget-10-to-25.png"),
    ("budget", "£25 to £50", "Main presents", "budget-25-to-50.png"),
    ("budget", "£50 to £100", "Big presents", "budget-50-to-100.png"),
    ("who", "New to cards", "Starter decks", "recipient-new-to-cards.png"),
    ("who", "Loves opening packs", "Boosters and bundles", "recipient-loves-opening-packs.png"),
    ("who", "Plays with friends", "Ready-to-play decks", "recipient-plays-with-friends.png"),
    ("who", "Already collects", "Collector boxes", "recipient-already-collects.png"),
    ("ideas", "Stocking fillers", "Small packs", "idea-stocking-fillers.png"),
    ("ideas", "Ready to wrap", "Boxed sets", "idea-ready-to-wrap.png"),
    ("ideas", "For two players", "Two-player sets", "idea-two-players.png"),
    ("ideas", "For the big day", "Premium boxes", "idea-big-day.png"),
]
TABS = [("budget", "By budget"), ("who", "Who's it for?"), ("ideas", "Gift ideas")]


def on_day(day):
    return mock.patch("web.seasons.timezone.localdate", return_value=day)


def lists_of(price, kind, name, game="pokemon"):
    """The keys of the gift lists a product is in, by the rule the tiles are counted with."""
    return [gift.key for gift in gifts.GIFTS if gift.holds(Decimal(price), kind, name, game)]


class TheTwelveListsTests(TestCase):
    def test_the_tiles_are_the_briefs_in_its_order_with_its_words_and_pictures(self):
        self.assertEqual([(gift.tab, REGISTRY[f"home.gifts.{gift.word}.title"].default,
                           REGISTRY[f"home.gifts.{gift.word}.note"].default, gift.art) for gift in gifts.GIFTS], BRIEF)
        self.assertEqual([(tab, REGISTRY[f"home.gifts.tab.{tab}"].default) for tab in gifts.TABS], TABS)
        self.assertEqual(len({gift.key for gift in gifts.GIFTS}), 12)
        for gift in gifts.GIFTS:
            # Each list page says what it holds, in a sentence the owner can change.
            self.assertTrue(REGISTRY[f"home.gifts.{gift.word}.holds"].default.endswith("."), gift.key)
            self.assertRegex(gift.key, r"^[a-z0-9-]+$")
        self.assertEqual(REGISTRY["home.gifts.title"].default, "Christmas gifts")

    @staticmethod
    def line_of(picture):
        """How thick a picture's lines are: the usual run of drawn pixels along its rows."""
        from statistics import median

        alpha = picture.getchannel("A").load()
        runs = []
        for y in range(0, picture.height, 4):
            run = 0
            for x in range(picture.width):
                if alpha[x, y] > 128:
                    run += 1
                elif run:
                    runs.append(run)
                    run = 0
        return median(runs)

    def test_each_picture_is_the_supplied_artwork_in_the_static_images(self):
        from PIL import Image

        for gift in gifts.GIFTS:
            with self.subTest(art=gift.art):
                found = finders.find(f"img/gifts/{gift.art}")
                self.assertTrue(found, gift.art)
                with Image.open(found) as picture:
                    self.assertEqual((picture.format, picture.size), ("PNG", (256, 256)))
                    # One colour, the outline's orange, on nothing: see-through wherever there is no line.
                    rgba = picture.convert("RGBA")
                    self.assertEqual({pixel[:3] for pixel in rgba.getdata() if pixel[3]}, {(255, 108, 54)})
                    self.assertEqual(rgba.getpixel((0, 0))[3], 0)
                    # Its lines are the heavier ones the owner chose on 3 Dec 2026, of the artwork as supplied at
                    # tile size ("The images are supposed to be orange outlined icons not like that"): about 15
                    # of the 256 pixels across, where the supplied lines were 9 or 10 and came out a hair thick.
                    self.assertGreaterEqual(self.line_of(rgba), 13)

    def test_each_budget_holds_exactly_its_range(self):
        """The brief: "Below £10", "£10 inclusive to £25 exclusive", "£25 inclusive to £50 exclusive", "£50 to £100
        inclusive"."""
        cases = {
            "under-10": (["0.01", "4.25", "9.99"], ["10.00", "10.01", "50.00"]),
            "10-to-25": (["10.00", "10.01", "24.99"], ["9.99", "25.00", "25.01"]),
            "25-to-50": (["25.00", "25.01", "49.99"], ["24.99", "50.00", "50.01"]),
            "50-to-100": (["50.00", "50.01", "99.99", "100.00"], ["49.99", "100.01", "250.00"]),
        }
        for key, (inside, outside) in cases.items():
            gift = gifts.get(key)
            for price in inside:
                self.assertTrue(gift.priced(Decimal(price)), (key, price))
            for price in outside:
                self.assertFalse(gift.priced(Decimal(price)), (key, price))
            self.assertFalse(gift.priced(None), key)
            self.assertEqual(gift.groups, ())   # a budget is every kind of product
        # Between them the four hold every price up to £100 once, and nothing over it.
        budgets = [gift for gift in gifts.GIFTS if gift.tab == gifts.BUDGET]
        for pence in (1, 999, 1000, 2499, 2500, 4999, 5000, 9999, 10000):
            self.assertEqual(sum(gift.priced(Decimal(pence) / 100) for gift in budgets), 1, pence)
        self.assertEqual(sum(gift.priced(Decimal("100.01")) for gift in budgets), 0)

    def test_the_lists_that_follow_a_type_hold_that_type(self):
        self.assertEqual(lists_of("4.50", "booster_pack", "Journey Together Booster Pack"),
                         ["under-10", "opening-packs", "stocking-fillers"])
        # A pack at £10 is no longer a stocking filler: the low-cost packs are the ones under £10.
        self.assertEqual(lists_of("10.00", "booster_pack", "Journey Together Sleeved Booster Pack"),
                         ["10-to-25", "opening-packs"])
        self.assertEqual(lists_of("8.00", "collector_booster_pack", "Foundations Collector Booster Pack", "magic-the-gathering"),
                         ["under-10", "opening-packs", "stocking-fillers"])
        self.assertEqual(lists_of("27.00", "bundle", "Surging Sparks Booster Bundle"), ["25-to-50", "opening-packs"])
        self.assertEqual(lists_of("54.00", "deck", "Final Fantasy Commander Deck: Revival Trance", "magic-the-gathering"),
                         ["50-to-100", "plays-with-friends"])
        self.assertEqual(lists_of("45.00", "elite_trainer_box", "Surging Sparks Elite Trainer Box"),
                         ["25-to-50", "ready-to-wrap"])
        self.assertEqual(lists_of("22.00", "tin", "Azure Legends Tin"), ["10-to-25", "ready-to-wrap"])
        self.assertEqual(lists_of("28.94", "gift_set", "Lilo Gift Set 7", "lorcana"), ["25-to-50", "ready-to-wrap"])
        self.assertEqual(lists_of("34.62", "collection_box", "Ascended Heroes Collection (Larry's Komala)"),
                         ["25-to-50", "already-collects"])
        self.assertEqual(lists_of("249.00", "collector_booster_box", "Final Fantasy Collector Booster Box", "magic-the-gathering"),
                         ["already-collects", "big-day"])

    def test_premium_boxes_are_boxes_from_one_hundred_pounds(self):
        """Nothing in the catalogue is filed as premium, and a name with the word is as often a £7 booster (the
        live site, 3 Dec 2026: "Premium Booster Lycoris Recoil", £7.78)."""
        self.assertEqual(lists_of("7.78", "booster_pack", "Premium Booster Lycoris Recoil", "weiss-schwarz"),
                         ["under-10", "opening-packs", "stocking-fillers"])
        self.assertNotIn("big-day", lists_of("99.99", "booster_box", "Surging Sparks Booster Box"))
        # £100.00 is the top of the last budget and the first of the premium boxes.
        self.assertEqual(lists_of("100.00", "booster_box", "Surging Sparks Booster Box"), ["50-to-100", "big-day"])
        self.assertEqual(lists_of("100.01", "booster_box", "Surging Sparks Booster Box"), ["big-day"])
        self.assertEqual(lists_of("147.99", "collection_box", "Winterspell Illumineer's Trove", "lorcana"),
                         ["already-collects", "big-day"])
        self.assertEqual(lists_of("120.00", "elite_trainer_box", "Prismatic Evolutions Elite Trainer Box"),
                         ["ready-to-wrap", "big-day"])
        # A deck or a pack is not a box, whatever it costs.
        self.assertNotIn("big-day", lists_of("429.95", "deck", "Star Trek Collector Commander Deck Set (4 Count)"))

    def test_starter_and_two_player_products_are_found_by_their_names(self):
        """No type says "for a beginner" or "for two": these are the names the site really has (read from its own
        search pages, 3 Dec 2026)."""
        new, two = "new-to-cards", "two-players"

        def both(price, kind, name, game):
            found = lists_of(price, kind, name, game)
            return new in found, two in found

        cases = [
            # (price, type, name, game): (new to cards, for two players)
            (("23.94", "deck", "Twilight of the Republic Two Player Starter", "star-wars-unlimited"), (True, True)),
            (("12.99", "deck", "2 Player Starter Set", "yu-gi-oh"), (True, True)),
            (("20.90", "deck", "Disney Lorcana TCG Hyperia City 2 Player Starter Set", "lorcana"), (True, True)),
            (("18.99", "deck", "Starter Deck Ace & Newgate", "one-piece"), (True, False)),
            (("23.44", "collection_box", "Marvel Super Heroes Beginner Box", "magic-the-gathering"), (True, False)),
            (("39.95", "collection_box", "Battle Academy", "pokemon"), (True, True)),
            (("23.98", "deck", "Sun & Moon Trainer Kit Lycanroc & Alolan Raichu", "pokemon"), (True, True)),
            (("12.50", "deck", "Dragapult ex Battle Deck", "pokemon"), (True, False)),
            (("16.95", "collection_box", "Final Fantasy Starter Kit", "magic-the-gathering"), (True, True)),
            # A starter kit is two decks in Magic alone: a football one is a starter, not a game for two.
            (("7.25", "collection_box", "Top Trumps World Football Stars Top 200 Starter Kit Card Game", "sports-cards"),
             (True, False)),
            (("30.00", "other", "Disney Lorcana Gateway", "lorcana"), (True, False)),
            (("30.00", "other", "Gateway to Chaos Box", "yu-gi-oh"), (False, False)),
            # Decks named one against another, a full stop after "vs" or not.
            (("16.00", "deck", "Vendetta Showdown Deck Zed Vs Shen", "riftbound"), (False, True)),
            (("38.38", "deck", "Duel Deck: Jace vs. Vraska Duel Decks: Jace vs. Vraska", "magic-the-gathering"), (False, True)),
            (("29.99", "deck", "V Battle Deck Lycanroc vs Corviknight", "pokemon"), (True, True)),
            (("49.14", "deck", "Fate Reforged Two Player Clash Pack", "magic-the-gathering"), (False, True)),
            # Not these: VSTAR is not "vs", a set named with "vs" is not a pair of decks, a display of starter decks
            # is a shop's box of them, and a commander deck is ready to play but not a beginner's.
            (("25.00", "deck", "Origin Forme Palkia VSTAR League Battle Deck", "pokemon"), (True, False)),
            (("12.00", "booster_pack", "Team Magma vs Team Aqua Double Crisis Booster Pack", "pokemon"), (False, False)),
            (("95.00", "booster_box", "Starter Deck Display (8 Decks)", "one-piece"), (False, False)),
            (("59.91", "deck", "Darkhold Destiny Commander Deck Gods of Asgard", "magic-the-gathering"), (False, False)),
            (("56.00", "deck", "Welcome to Rathe Hero Deck Bravo, Showstopper", "flesh-and-blood"), (False, False)),
        ]
        for product, expected in cases:
            with self.subTest(name=product[2]):
                self.assertEqual(both(*product), expected)

    def test_a_list_says_which_types_it_is_kept_to(self):
        self.assertEqual(gifts.get("opening-packs").types, ("booster_pack", "collector_booster_pack", "bundle"))
        self.assertEqual(gifts.get("plays-with-friends").types, ("deck",))
        self.assertEqual(gifts.get("under-10").types, ())
        # One found by its names is not kept to types, though some of its rules name one.
        for key in ("new-to-cards", "two-players"):
            self.assertEqual(gifts.get(key).types, ())
            self.assertTrue(gifts.get(key).by_name)
        self.assertFalse(gifts.get("big-day").by_name)
        self.assertIsNone(gifts.get("nothing"))
        self.assertIsNone(gifts.get(None))
        # Every type a list names is one the catalogue has.
        for gift in gifts.GIFTS:
            for group in gift.groups:
                self.assertLessEqual(set(group.types), set(Product.Type.values), gift.key)
                self.assertTrue(all(word == word.lower() and word.isascii() for word in group.words), gift.key)


class ListAndCountAgreeTests(TestCase):
    """A tile is shown when its list has something in stock, and the list is narrowed in the database: the two read
    one rule, and here they are held to it over a catalogue with a product at every edge."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.shop = make_retailer("Harbour Games")
        self.pokemon = make_game()
        self.magic = make_game(name="Magic: The Gathering", slug="magic-the-gathering")
        self.lorcana = make_game(name="Disney Lorcana", slug="lorcana")
        self.sets = {game.slug: make_set(game, name=f"{game.name} Set", slug=f"{game.slug}-set", code=game.slug[:3].upper())
                     for game in (self.pokemon, self.magic, self.lorcana)}
        rows = [
            ("pokemon", "Edge Booster Pack 9.99", "booster_pack", "9.99"),
            ("pokemon", "Edge Booster Pack 10.00", "booster_pack", "10.00"),
            ("pokemon", "Edge Tin 24.99", "tin", "24.99"),
            ("pokemon", "Edge Battle Academy 25.00", "collection_box", "25.00"),
            ("pokemon", "Edge Collection 49.99", "collection_box", "49.99"),
            ("pokemon", "Edge Elite Trainer Box 50.00", "elite_trainer_box", "50.00"),
            ("pokemon", "Edge Booster Box 100.00", "booster_box", "100.00"),
            ("pokemon", "Edge Booster Box 100.01", "booster_box", "100.01"),
            ("pokemon", "Charizard ex Battle Deck", "deck", "12.50"),
            ("pokemon", "V Battle Deck Lycanroc vs Corviknight", "deck", "29.99"),
            ("pokemon", "Team Magma vs Team Aqua Booster Pack", "booster_pack", "12.00"),
            ("magic-the-gathering", "Final Fantasy Starter Kit", "collection_box", "16.95"),
            ("magic-the-gathering", "Final Fantasy Collector Booster Box", "collector_booster_box", "249.00"),
            ("magic-the-gathering", "Duel Deck: Jace vs. Vraska", "deck", "38.38"),
            ("magic-the-gathering", "Foundations Collector Booster Pack", "collector_booster_pack", "8.00"),
            ("lorcana", "2 Player Starter Set", "deck", "20.90"),
            ("lorcana", "Disney Lorcana Gateway", "other", "30.00"),
            ("lorcana", "Lilo Gift Set 7", "gift_set", "28.94"),
            ("lorcana", "Archazia's Island Bundle", "bundle", "27.00"),
            ("lorcana", "TWO-PLAYER Starter (capitals)", "other", "19.00"),
        ]
        self.products = {}
        for slug, name, kind, price in rows:
            product = make_product(self.sets[slug], name=name, product_type=kind)
            make_listing(product, self.shop, price=price)
            self.products[name] = product
        # Not in stock: a pre-order is in no tile's count.
        self.ahead = make_product(self.sets["pokemon"], name="Next Set Elite Trainer Box", product_type="elite_trainer_box")
        make_listing(self.ahead, self.shop, price="45.00", availability=Listing.Availability.PREORDER)

    def test_the_database_and_the_count_hold_the_same_products_in_every_list(self):
        in_stock = Product.objects.for_lists().in_stock()
        slugs = {self.pokemon.pk: "pokemon", self.magic.pk: "magic-the-gathering", self.lorcana.pk: "lorcana"}
        for gift in gifts.GIFTS:
            with self.subTest(gift=gift.key):
                narrowed = set(gift.narrow(in_stock).values_list("name", flat=True))
                counted = {product.name for product in in_stock
                           if gift.holds(product.lowest_price, product.product_type, product.name, slugs[product.game_id])}
                self.assertEqual(narrowed, counted)
                self.assertTrue(narrowed, gift.key)   # the catalogue here has something for every tile

    def test_new_to_cards_leaves_out_the_anime_games_unless_one_is_chosen(self):
        """A test of the site, 24 Dec 2026: a parent's list of Shadowverse, Lycoris and Miku decks."""
        weiss = make_game(name="Weiss Schwarz", slug="weiss-schwarz")
        wide = make_set(weiss, name="Lycoris Recoil", slug="lycoris-recoil", code="LYC")
        for name in ("Lycoris Recoil Trial Deck", "Lycoris Recoil Trial Deck Display (6 Decks)"):
            make_listing(make_product(wide, name=name, product_type="deck"), self.shop, price="20.00")
        page = reverse("web:search")
        every = self.client.get(page, {"gift": "new-to-cards", "in_stock": "on", "sort": "fair"}).content.decode()
        self.assertIn("Charizard ex Battle Deck", every)
        self.assertNotIn("Lycoris Recoil Trial Deck", every)
        one = self.client.get(page, {"game": "weiss-schwarz", "gift": "new-to-cards", "in_stock": "on"}).content.decode()
        self.assertIn("Lycoris Recoil Trial Deck", one)
        self.assertNotIn("Display (6 Decks)", one)
        self.assertIn("new-to-cards", gifts.stocked()[weiss.pk])

    def test_each_price_edge_lands_in_the_list_the_brief_names(self):
        def names(key):
            return set(gifts.get(key).narrow(Product.objects.for_lists().in_stock())
                       .filter(name__startswith="Edge").values_list("name", flat=True))

        self.assertEqual(names("under-10"), {"Edge Booster Pack 9.99"})
        self.assertEqual(names("10-to-25"), {"Edge Booster Pack 10.00", "Edge Tin 24.99"})
        self.assertEqual(names("25-to-50"), {"Edge Battle Academy 25.00", "Edge Collection 49.99"})
        self.assertEqual(names("50-to-100"), {"Edge Elite Trainer Box 50.00", "Edge Booster Box 100.00"})
        self.assertEqual(names("big-day"), {"Edge Booster Box 100.00", "Edge Booster Box 100.01"})
        self.assertEqual(names("stocking-fillers"), {"Edge Booster Pack 9.99"})

    def test_the_lists_in_stock_are_counted_in_one_query_for_every_game(self):
        with CaptureQueriesContext(connection) as queries:
            found = gifts.stocked()
        self.assertEqual(len(queries), 1)
        every = [gift.key for gift in gifts.GIFTS]
        self.assertEqual(found[gifts.ALL_GAMES], every)
        self.assertEqual(found[self.lorcana.pk], ["10-to-25", "25-to-50", "new-to-cards", "opening-packs",
                                                  "plays-with-friends", "ready-to-wrap", "two-players"])
        self.assertNotIn("ready-to-wrap", found[self.magic.pk])
        # The tabs a page shows: only the lists it has, and no tab left empty.
        self.assertEqual([(tab, [gift.key for gift in listed]) for tab, listed in gifts.tabs(set(found[self.lorcana.pk]))], [
            ("budget", ["10-to-25", "25-to-50"]), ("who", ["new-to-cards", "opening-packs", "plays-with-friends"]),
            ("ideas", ["ready-to-wrap", "two-players"])])
        self.assertEqual([tab for tab, _listed in gifts.tabs({"big-day"})], ["ideas"])
        self.assertEqual([len(listed) for _tab, listed in gifts.tabs()], [4, 4, 4])


class GiftListPageTests(TestCase):
    """What a tile opens: the search page, narrowed to the list, saying what it is."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        row = SiteLook.load()
        row.feed_home, row.compact = False, True   # the look the live site is in
        row.save()
        self.shop = make_retailer("Harbour Games")
        self.pokemon = make_game()
        self.lorcana = make_game(name="Disney Lorcana", slug="lorcana")
        base = make_set(self.pokemon)
        other = make_set(self.lorcana, name="Hyperia City", slug="hyperia-city", code="HYP")
        self.academy = self.item(base, "Battle Academy", "collection_box", "39.95")
        self.pack = self.item(base, "Journey Together Booster Pack", "booster_pack", "4.25")
        self.box = self.item(base, "Surging Sparks Booster Box", "booster_box", "100.00")
        self.dear = self.item(base, "Prismatic Evolutions Booster Box", "booster_box", "100.01")
        self.starter = self.item(other, "Hyperia City 2 Player Starter Set", "deck", "20.90")
        self.sold = self.item(base, "Shrouded Fable Booster Pack", "booster_pack", "4.00",
                              availability=Listing.Availability.OUT_OF_STOCK)

    def item(self, product_set, name, kind, price, **listing):
        product = make_product(product_set, name=name, product_type=kind)
        make_listing(product, self.shop, price=price, **listing)
        return product

    def page(self, **params):
        response = self.client.get(reverse("web:search"), params)
        self.assertEqual(response.status_code, 200)
        return response

    def names(self, response):
        return [product.name for product, _summary in response.context["cards"]]

    def test_a_tiles_list_is_headed_by_its_name_and_says_what_it_holds(self):
        response = self.page(gift="two-players", in_stock="on", sort="fair")
        html = response.content.decode()
        self.assertEqual(re.findall(r"<h1[^>]*>([^<]*)</h1>", html), ["For two players"])
        self.assertIn('<p class="browse-head__intro">Sets with what two players need to play each other.</p>', html)
        self.assertCountEqual(self.names(response), ["Battle Academy", "Hyperia City 2 Player Starter Set"])
        self.assertIn('<meta name="robots" content="noindex', html)
        self.assertTrue(response.context["filters_active"])
        self.assertIs(response.context["gift_list"], gifts.get("two-players"))
        # Every one of the twelve opens, headed by its tile's name.
        for gift in gifts.GIFTS:
            with self.subTest(gift=gift.key):
                found = self.page(gift=gift.key, in_stock="on", sort="fair")
                self.assertEqual(found.context["heading"], REGISTRY[f"home.gifts.{gift.word}.title"].default)
                self.assertEqual(found.context["intro"], REGISTRY[f"home.gifts.{gift.word}.holds"].default)

    def test_the_top_budget_holds_one_hundred_pounds_and_the_page_shows_only_what_is_in_stock(self):
        self.assertEqual(self.names(self.page(gift="50-to-100", in_stock="on", sort="fair")), ["Surging Sparks Booster Box"])
        self.assertCountEqual(self.names(self.page(gift="big-day", in_stock="on", sort="fair")),
                              ["Surging Sparks Booster Box", "Prismatic Evolutions Booster Box"])
        # The site's own £50 to £100 band stops a penny short, which is why the tiles do not use it.
        self.assertEqual(self.names(self.page(price="50-100", in_stock="on")), [])
        # In stock only: the pack nobody has is not a stocking filler today.
        self.assertEqual(self.names(self.page(gift="stocking-fillers", in_stock="on", sort="fair")),
                         ["Journey Together Booster Pack"])

    def test_the_game_stays_chosen_and_all_searches_every_game(self):
        every = self.page(gift="new-to-cards", in_stock="on", sort="fair")
        self.assertCountEqual(self.names(every), ["Battle Academy", "Hyperia City 2 Player Starter Set"])
        self.assertIsNone(every.context["dock"]["game"])
        one = self.page(game="lorcana", gift="new-to-cards", in_stock="on", sort="fair")
        self.assertEqual(self.names(one), ["Hyperia City 2 Player Starter Set"])
        self.assertEqual(one.context["dock"]["game"], self.lorcana)

    def test_the_list_stays_the_list_while_it_is_switched_sorted_and_paged(self):
        response = self.page(gift="two-players", in_stock="on", sort="fair")
        html = response.content.decode()
        self.assertIn(("gift", "two-players"), response.context["compact_keep"])
        # Each of the switches' forms and the Sort and filter form carries it.
        forms = re.findall(r"<form[^>]*data-autosubmit>.*?</form>", html, re.S)
        self.assertGreaterEqual(len(forms), 3)
        for form in forms:
            self.assertIn('<input type="hidden" name="gift" value="two-players">', form)
        # A sort chosen in it keeps the list.
        self.assertCountEqual(self.names(self.page(gift="two-players", in_stock="on", sort="price")),
                              ["Battle Academy", "Hyperia City 2 Player Starter Set"])
        # No hints for a list somebody chose, and a list found by its names offers no row of types.
        self.assertFalse(response.context["list_hints"])
        self.assertEqual(response.context["compact_tiles"], [])
        # A list of types offers only those types, so no tile leads to an empty list.
        boxes = self.page(gift="big-day", in_stock="on", sort="fair")
        self.assertLessEqual({tile.code for tile in boxes.context["compact_tiles"]} - {"all"},
                             set(gifts.get("big-day").types))

    def test_a_word_that_is_no_list_is_the_usual_page_and_an_address_kept_opens_in_january(self):
        plain = self.page(gift="nonsense")
        self.assertIsNone(plain.context["gift_list"])
        self.assertNotIn('name="gift"', plain.content.decode())
        self.assertEqual(len(self.names(plain)), Product.objects.count())
        with on_day(JANUARY):
            seasons.remember()
            kept = self.page(gift="two-players", in_stock="on", sort="fair")
        self.assertCountEqual(self.names(kept), ["Battle Academy", "Hyperia City 2 Player Starter Set"])
        # With words searched for, the page is the search's, still kept to the list.
        searched = self.page(q="academy", gift="two-players")
        self.assertEqual(self.names(searched), ["Battle Academy"])
        self.assertNotEqual(searched.context["heading"], "For two players")


class TabsTests(TestCase):
    """The section on the page: three tabs over three panels, plain links and lists that work without script."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        row = SiteLook.load()
        row.feed_home, row.compact = False, True
        row.save()
        self.game = make_game()
        product = make_product(make_set(self.game), name="Surging Sparks Booster Box", product_type="booster_box")
        make_listing(product, make_retailer("Harbour Games"), price="87.00")

    def home(self, counted=False):
        with on_day(CHRISTMAS):
            seasons.remember()
            if not counted:
                cache.delete(seasons.GIFTS_KEY)   # every tile, as on the live site, where every list has stock
            return self.client.get(reverse("web:home")).content.decode()

    def test_three_tabs_of_four_tiles_in_the_briefs_order(self):
        html = self.home()
        section = html[html.index('<section class="home-section gifts"'):]
        section = section[:section.index("</section>")]
        self.assertEqual(re.findall(r'<a class="gifts__tab" id="gifts-tab-(\w+)" href="#gifts-(\w+)"( data-first)?>'
                                    r'<span class="gifts__tab-label">([^<]+)</span></a>', section),
                         [("budget", "budget", " data-first", "By budget"), ("who", "who", "", "Who&#x27;s it for?"),
                          ("ideas", "ideas", "", "Gift ideas")])
        panels = re.findall(r'<div class="gifts__panel" id="gifts-(\w+)">(.*?)</ul>', section, re.S)
        self.assertEqual([key for key, _body in panels], ["budget", "who", "ideas"])
        tile = (r'<li><a class="gifts__tile" href="/search/\?gift=([a-z0-9-]+)&amp;in_stock=on&amp;sort=fair">'
                r'<span class="gifts__band">([^<]+)</span><span class="gifts__suits">([^<]+)</span>'
                r'<img class="gifts__art" src="[^"]*img/gifts/([a-z0-9-]+\.png)" srcset="[^"]*img/gifts/sized/[a-z0-9-]+-64\.png '
                r'64w, [^"]*img/gifts/sized/[a-z0-9-]+-128\.png 128w" sizes="2\.375rem" alt="" width="38" height="38" '
                r'loading="lazy" decoding="async"></a></li>')
        shown = [(key, title, note, art) for key, body in panels for _gift, title, note, art in re.findall(tile, body)]
        self.assertEqual(shown, BRIEF)
        # Each picture offered at the sizes it is drawn (make_sized_pictures; the owner's PageSpeed brief, 21 Dec 2026).
        for art, small, large in re.findall(r'img/gifts/([a-z0-9-]+)\.png" srcset="[^"]*img/gifts/sized/([a-z0-9-]+)-64\.png '
                                            r'64w, [^"]*img/gifts/sized/([a-z0-9-]+)-128\.png 128w"', section):
            self.assertEqual((small, large), (art, art))
        self.assertEqual([len(re.findall(tile, body)) for _key, body in panels], [4, 4, 4])
        # Its links are the lists, in the order of the tiles.
        self.assertEqual(re.findall(r'href="/search/\?gift=([a-z0-9-]+)&', section), [gift.key for gift in gifts.GIFTS])
        # The row is named for a screen reader; the roles are the script's to add, as without it these are links.
        self.assertIn('<div class="gifts__tabs" aria-label="Ways to choose a gift" data-gifts-tabs>', section)
        self.assertNotIn("role=", section)
        self.assertNotIn("style=", section)
        # Above the deals, under the status line, with Royal Mail's day after the tiles.
        self.assertLess(html.index("cx-status"), html.index('id="gifts-title"'))
        self.assertLess(section.index("gifts__panels"), section.index("Royal Mail"))
        template = (Path(settings.BASE_DIR) / "web/templates/web/compact/home.html").read_text(encoding="utf-8")
        self.assertLess(template.index("season/christmas_gifts.html"), template.index("compact_strip.html"))
        # It is one of the parts the layout rules name.
        self.assertEqual(design.LIST_PARTS, {"gifts"})
        self.assertEqual(html.count('class="home-section gifts"'), 1)

    def test_the_heading_is_a_banner_with_the_present_between_two_sparks(self):
        """The owner, 3 Dec 2026, of the plain heading: "The Christmas gifts header looks sad, can you do this", with
        a picture: the heading on a band, and at its right a present between two sparks."""
        html = self.home()
        head = html[html.index('<section class="home-section gifts"'):html.index('<div class="gifts__swipe"')]
        self.assertRegex(head, r'<div class="section-head"><h2 id="gifts-title" class="section-head__title">Christmas '
                               r'gifts</h2><span class="gifts__cheer" aria-hidden="true"><img class="gifts__art" '
                               r'src="[^"]*img/gifts/idea-ready-to-wrap\.png" srcset="[^"]*img/gifts/sized/idea-ready-to-wrap-64\.png '
                               r'64w, [^"]*img/gifts/sized/idea-ready-to-wrap-128\.png 128w" sizes="2\.375rem" alt="" '
                               r'width="38" height="38" decoding="async"></span></div>')
        # Still the page's one heading for the section, and nothing in it for a screen reader but its words.
        self.assertEqual(html.count('id="gifts-title"'), 1)
        block = CSS[CSS.index("/* Their heading is a banner"):CSS.index(".gifts__tabs {")]
        self.assertIn(".gifts > .section-head { margin-inline: calc(-1 * var(--space-2)); padding: var(--space-2) "
                      "calc(2 * var(--space-2)); border-radius: var(--radius); background: var(--gift-band); }", block)
        self.assertIn(".gifts > .section-head > .section-head__title { font-size: var(--text-section); }", block)
        self.assertIn('.gifts__cheer::before, .gifts__cheer::after { content: "✦"; font-size: var(--feed-spark); '
                      "line-height: 1; }", block)
        self.assertNotRegex(block.split("*/", 1)[1], r"#[0-9a-fA-F]{3,8}\b|rgba?\(|\d+px|\d+rem|animation|transition")
        # The band's colour is his picture's in the dark and a warm blush in the light, both held as one token.
        self.assertIn("  --gift-band: #fde6df;", TOKENS)
        self.assertIn("    --gift-band: light-dark(#fde6df, #3a1e24);", TOKENS)
        # No snow under it: the band and the present are the decoration.
        self.assertIn('.gifts > .section-head > .section-head__title::after { content: none; }', CSS)

    def test_a_tab_with_nothing_in_stock_is_not_there(self):
        html = self.home(counted=True)   # one box at 87.00: a budget, and nothing else
        self.assertEqual(re.findall(r'id="gifts-tab-(\w+)"', html), ["budget"])
        self.assertEqual(re.findall(r'href="/search/\?gift=([a-z0-9-]+)&', html), ["50-to-100"])

    def test_the_panels_move_by_the_browsers_own_scrolling(self):
        block = CSS[CSS.index("/* Christmas gifts (a home page"):CSS.index("/* Snow (Christmas;")]
        for rule in (
            ".gifts__panels { display: flex; overflow: auto hidden; margin-inline: calc(-1 * var(--space-1)); "
            "scroll-snap-type: x mandatory; overscroll-behavior-x: contain; scrollbar-width: none; }",
            ".gifts__panel { flex: 0 0 100%; min-width: 0; padding: var(--space-1); scroll-snap-align: start; "
            "scroll-snap-stop: always; }",
            # A tap's glide only for those who have not asked for less motion.
            "@media (prefers-reduced-motion: no-preference) { .gifts__panels { scroll-behavior: smooth; } }",
            ".gifts__art { grid-area: 1 / 2; width: var(--gift-art); height: var(--gift-art); }",
        ):
            self.assertIn(rule, block)
        self.assertEqual(len(re.findall(r"(?<![a-z-])scroll-behavior", block)), 1)
        # The tab in view: the page's ink, and the brand's line under its words.
        self.assertIn('.gifts__tab[aria-selected="true"] .gifts__tab-label,', block)
        self.assertIn("{ box-shadow: inset 0 calc(-1 * var(--tab-bar)) 0 var(--color-brand); }", block)
        # Tokens only, nothing animated, and the only things eased are a tile's lift and its line.
        plain = re.sub(r"@media \([^)]*\)", "", block.split("*/", 1)[1])   # a breakpoint is not a size of its own
        self.assertNotRegex(plain, r"#[0-9a-fA-F]{3,8}\b|rgba?\(|\d+px|\d+rem|\d+ms")
        self.assertNotIn("animation", block)
        self.assertEqual(re.findall(r"transition: ([^;]+);", block),
                         ["transform var(--motion-normal) var(--ease-out), border-color var(--motion-normal)"])
        for token in ("--gift-art", "--gift-title", "--gift-note"):
            self.assertIn(f"  {token}:", TOKENS)
            self.assertIn(f"var({token})", block)

    def test_the_script_makes_them_tabs_and_moves_nothing_itself(self):
        block = SCRIPT[SCRIPT.index("// Christmas gifts (season/christmas_gifts.html"):SCRIPT.index("// A shop's discount code")]
        for line in ('row.setAttribute("role", "tablist");', 'tab.setAttribute("role", "tab");',
                     'panels[index].setAttribute("role", "tabpanel");', 'tab.setAttribute("aria-controls", panels[index].id);',
                     'panels[index].setAttribute("aria-labelledby", tab.id);',
                     'tab.setAttribute("aria-selected", i === index ? "true" : "false");',
                     "tab.tabIndex = i === index ? 0 : -1;", "panels[i].inert = i !== index;",
                     # A tap's move is at once for those who ask for less motion.
                     'behavior: still.matches ? "instant" : "smooth"',
                     # The keys stop at the first and the last tab.
                     "index = Math.max(0, Math.min(tabs.length - 1, index));",
                     "ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: tabs.length - 1"):
            self.assertIn(line, block)
        # Nothing runs as a finger moves, no timer turns the tabs by itself, and no style is written from here.
        code = "\n".join(line for line in block.splitlines() if not line.startswith("//"))
        for word in ("pointermove", "touchmove", "setInterval", "setTimeout", "requestAnimationFrame", ".style."):
            self.assertNotIn(word, code)
        self.assertIn('track.addEventListener("scroll", () => {', code)
        self.assertIn("{ passive: true }", code)
        # Set up again where a game's list is swapped back in.
        self.assertIn('document.addEventListener("ripraptor:content", (event) => giftTabs(', code)

    def test_the_search_box_and_the_games_stand_apart_at_the_foot_of_a_phone(self):
        """The brief: "Keep the search field and game tabs visually distinct within the bottom controls. Use the
        existing comparable theme colours"."""
        self.assertRegex(CSS, r"\.feed-search \{[^}]*background: var\(--color-raised\);")
        phone = CSS[CSS.index("/* At the foot of a phone the search box and the games are told apart"):]
        phone = phone[:phone.index("\n}\n") + 3]
        self.assertIn("@media (max-width: 47.99rem) {", phone)
        self.assertIn(".feed-dock .feed-games { margin-top: var(--space-2); padding-bottom: calc(var(--space-1) + "
                      "env(safe-area-inset-bottom)); background: var(--color-shelf); }", phone)
        self.assertIn(".feed-dock__in { padding-bottom: 0; }", phone)
        # Both colours are the theme's own, light and dark.
        self.assertIn("--color-raised: light-dark(#ffffff, #252a35);", TOKENS)
        self.assertIn("--color-shelf: light-dark(#f6f6f8, #1d2028);", TOKENS)


class GiftClearFiltersTests(TestCase):
    """Clear filters on a gift list. The owner, 7 Dec 2026, on Under £10 with Booster boxes chosen and nothing to show:
    "I then tap clear filters, and it doesn't, and it needs to"."""

    # The same shop and products as the page tests, without running those tests again.
    setUp, item, page, names = (GiftListPageTests.setUp, GiftListPageTests.item, GiftListPageTests.page,
                                GiftListPageTests.names)

    def clear_links(self, response):
        return re.findall(r'<a class="filters__clear[^"]*" href="([^"]*)"', response.content.decode())

    def test_clear_filters_goes_back_to_the_list_as_its_tile_opened_it(self):
        response = self.page(game="pokemon", gift="under-10", in_stock="on", sort="fair", type="booster_box")
        self.assertEqual(self.names(response), [])
        opened = gifts.url(gifts.get("under-10"), self.pokemon)
        self.assertEqual(response.context["clear_url"], opened)
        self.assertTrue(self.clear_links(response))
        for href in self.clear_links(response):
            self.assertEqual(href, opened.replace("&", "&amp;"))
        # The empty list's own link too.
        self.assertIn(f'<p><a href="{opened.replace("&", "&amp;")}">Clear filters</a></p>', response.content.decode())
        # Following it shows the list again: the pack under £10, of the same game.
        back = self.client.get(opened)
        self.assertEqual(back.context["heading"], "Under £10")
        self.assertEqual(self.names(back), ["Journey Together Booster Pack"])
        self.assertEqual(back.context["dock"]["game"], self.pokemon)

    def test_nothing_to_clear_on_the_list_as_opened(self):
        response = self.page(game="pokemon", gift="under-10", in_stock="on", sort="fair")
        self.assertFalse(response.context["show_clear"])
        self.assertEqual(self.clear_links(response), [])
        self.assertNotIn("Clear filters", response.content.decode())
        # Any change from it can be cleared: a switch turned off, another sort, a second page is not a change.
        for changed in ({"in_stock": ""}, {"sort": "price"}, {"great": "on"}):
            with self.subTest(changed=changed):
                params = {"game": "pokemon", "gift": "under-10", "in_stock": "on", "sort": "fair", **changed}
                self.assertTrue(self.page(**params).context["show_clear"])
        self.assertFalse(self.page(game="pokemon", gift="under-10", in_stock="on", sort="fair",
                                   page="1").context["show_clear"])

    def test_every_game_list_clears_to_every_game(self):
        response = self.page(gift="under-10", in_stock="on", sort="fair", type="booster_box")
        self.assertEqual(response.context["clear_url"], gifts.url(gifts.get("under-10")))
