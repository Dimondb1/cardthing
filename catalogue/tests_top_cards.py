"""A set's top cards: its most valuable single cards by Cardmarket's trend price (catalogue/cardmarket.py top_cards),
on its product pages, its page and in Rip's facts. The owner, 2 Dec 2026, asked how to show odds and chase cards
"without making the product page messy", and chose the top cards by real market price, with no odds."""

import json
from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase, override_settings

from . import cardmarket
from .models import CardmarketMatch, CardmarketTopCards, ExchangeRate, Product, ProductSet
from .testing import make_game, make_listing, make_product, make_retailer, make_set

DAY = "2026-12-02T02:40:58+0100"
BLACK_BOLT, BLACK_BOLT_JP, PROMOS = 6134, 6130, 5335


def sealed(pk, name, expansion):
    return {"idProduct": pk, "name": name, "idCategory": 53, "categoryName": "Pokémon Display", "idExpansion": expansion,
            "idMetacard": 0, "dateAdded": "2025-07-01 10:00:00"}


def single(pk, name, expansion):
    return {"idProduct": pk, "name": name, "idCategory": 51, "categoryName": "Pokémon Single", "idExpansion": expansion,
            "idMetacard": pk, "dateAdded": "2025-07-01 10:00:00"}


def price(pk, trend, avg=None):
    return {"idProduct": pk, "idCategory": 51, "avg": avg, "low": 1, "trend": trend, "avg1": None, "avg7": None,
            "avg30": None, "avg-holo": None, "low-holo": None, "trend-holo": 3.93}


SEALED = [
    sealed(1, "Black Bolt Booster Box", BLACK_BOLT), sealed(2, "Black Bolt Elite Trainer Box", BLACK_BOLT),
    sealed(3, "Black Bolt Booster Bundle", BLACK_BOLT),
    # Japanese, and the mini tins filed under a set of promos: neither is the English set.
    sealed(4, "Black Bolt JP Booster Box", BLACK_BOLT_JP), sealed(5, "Black Bolt JP Booster", BLACK_BOLT_JP),
    sealed(6, "Black Bolt & White Flare: Unova Mini Tin", PROMOS), sealed(7, "Black Bolt & White Flare: Poster", PROMOS),
    sealed(8, "Black Bolt & White Flare: Victini Collection", PROMOS),
]
# 45 English cards, 45 Japanese, and a set of code cards only.
SINGLES = ([single(100 + n, f"Common {n} [Tackle]", BLACK_BOLT) for n in range(40)] + [
    single(200, "Zekrom ex [Voltage Burst]", BLACK_BOLT), single(201, "Zekrom ex [Bolt Strike]", BLACK_BOLT),
    single(202, "Victini [V-Force]", BLACK_BOLT), single(203, "Seismitoad (V.2)", BLACK_BOLT),
    single(204, "Live Code Card (Black Bolt Booster)", BLACK_BOLT),
] + [single(300 + n, f"Kanto {n}", BLACK_BOLT_JP) for n in range(44)] + [single(400, "Pikachu JP", BLACK_BOLT_JP)]
    + [single(500 + n, f"Live Code Card ({n})", PROMOS) for n in range(60)])
PRICES = ([price(100 + n, 0.10 + n / 100) for n in range(40)] + [
    price(200, 428.20), price(201, 30.00), price(202, 391.40), price(203, None, avg=131.25), price(204, 900.00),
] + [price(300 + n, 0.5) for n in range(44)] + [price(400, 88.00)] + [price(500 + n, 2.0) for n in range(60)])


def files(singles=SINGLES):
    def read(url):
        if "nonsingles" in url:
            return json.dumps({"version": 1, "createdAt": DAY, "products": SEALED}).encode()
        if "products_singles" in url:
            return json.dumps({"version": 1, "createdAt": DAY, "products": singles}).encode()
        if "priceGuide" in url:
            return json.dumps({"version": 1, "createdAt": DAY, "priceGuides": PRICES}, separators=(",", ":")).encode()
        raise cardmarket.CardmarketError("no such file")
    return read


class TopCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.pokemon = make_game()
        self.bolt = make_set(self.pokemon, name="Scarlet & Violet—Black Bolt", slug="black-bolt", code="BLK")
        self.box = make_product(self.bolt, name="Black Bolt Booster Box", slug="black-bolt-box",
                                product_type="booster_box")
        make_listing(self.box, make_retailer("Harbour Games"), price="150.00")
        ExchangeRate.objects.create(date=date(2026, 12, 2), gbp_per_eur=Decimal("0.85"))

    def run_import(self, read=None):
        return cardmarket.import_game(self.pokemon, read or files())


class ImportTests(TopCase):
    def test_a_sets_most_valuable_cards_are_kept_named_once_with_no_code_cards(self):
        result = self.run_import()
        self.assertEqual(result.top_sets, 1)   # the English set; the Japanese and the promos are not ours
        row = CardmarketTopCards.objects.get(pk=BLACK_BOLT)
        self.assertEqual(row.singles, 44)   # the code card is not a card to pull
        self.assertEqual(row.day, date(2026, 12, 2))
        names = [card["name"] for card in row.cards]
        # Zekrom ex at its dearer printing, its attacks and the version left off; a card with no trend at its average.
        self.assertEqual(names[:3], ["Zekrom ex", "Victini", "Seismitoad"])
        # With which of the set's printings of that name it is: the first of two (card_pictures picks its picture so),
        # and Cardmarket's own number for it, which a source that knows it finds the exact card by (card_sources).
        self.assertEqual(row.cards[0], {"name": "Zekrom ex", "trend": "428.20", "id": 200, "nth": 1, "of": 2})
        self.assertEqual(len(row.cards), cardmarket.TOP_CARDS)
        self.assertNotIn("Live Code Card (Black Bolt Booster)", names)

    def test_our_set_is_found_by_its_own_name_among_englishs_products(self):
        self.run_import()
        self.bolt.refresh_from_db()
        # Not the Japanese set (named JP), nor the promos' bucket of code cards: too few cards to be a set.
        self.assertEqual(self.bolt.cardmarket_expansion, BLACK_BOLT)
        self.assertEqual(cardmarket.set_phrase(self.bolt), "black bolt")
        self.assertEqual(cardmarket.set_phrase(ProductSet(name="Scarlet & Violet—151")), "")   # too short to trust

    def test_a_match_claude_made_outweighs_the_name(self):
        japanese = make_product(self.bolt, name="Black Bolt Booster Box (Japanese)", slug="bb-box-jp",
                                product_type="booster_box")
        self.run_import()   # the sealed catalogue in, so a match can name one of its products
        CardmarketMatch.objects.create(product=japanese, cardmarket_id=4, status=CardmarketMatch.Status.CONFIRMED)
        self.run_import()
        # The Japanese product keeps the set's English cards out: its own match names the Japanese set.
        self.assertTrue(CardmarketTopCards.objects.filter(pk=BLACK_BOLT_JP).exists())
        cards, _row = cardmarket.top_cards_for(Product.objects.get(pk=japanese.pk))
        self.assertEqual(cards[0]["name"], "Pikachu JP")
        cards, _row = cardmarket.top_cards_for(Product.objects.select_related("product_set").get(pk=self.box.pk))
        self.assertEqual(cards[0], {"name": "Zekrom ex", "price": Decimal("363.97"),   # €428.20 at 0.85
                                    "picture": "", "thumb": "", "number": "", "rarity": "", "english": False})

    def test_a_product_in_another_language_with_no_match_shows_none(self):
        self.run_import()
        Product.objects.filter(pk=self.box.pk).update(language="ja")
        self.assertEqual(cardmarket.top_cards_for(Product.objects.get(pk=self.box.pk)), ([], None))

    def test_singles_that_cannot_be_read_keep_the_sealed_prices(self):
        def broken(url):
            if "products_singles" in url:
                raise cardmarket.CardmarketError("down")
            return files()(url)

        with self.assertLogs("catalogue.cardmarket", "WARNING"):
            result = self.run_import(broken)
        self.assertEqual(result.products, len(SEALED))
        self.assertEqual(result.top_sets, 0)
        self.assertFalse(CardmarketTopCards.objects.exists())

    def test_a_set_cardmarket_cannot_place_has_none_and_a_lost_one_is_cleared(self):
        self.run_import()
        # Next day Cardmarket's English set is down to its code cards: too few to be a set, so ours points nowhere.
        self.run_import(files([card for card in SINGLES if card["idExpansion"] != BLACK_BOLT]))
        self.bolt.refresh_from_db()
        self.assertIsNone(self.bolt.cardmarket_expansion)
        self.assertEqual(cardmarket.top_cards_for_set(self.bolt), ([], None))


class NamedSetTests(TestCase):
    """A foreign product's Cardmarket set by its name alone. The owner, 25 Dec 2026: "Can we get chase card on foreign
    cards too?", of a Chinese box no match had been made for."""

    def setUp(self):
        from django.utils import timezone

        cache.clear()
        self.addCleanup(cache.clear)
        self.pokemon = make_game()
        names = {1: "CS3aC: Primordial Arts - Overgrow Booster Box", 2: "CS3bC: Primordial Arts - Torrent Booster",
                 3: "CSV10C: Chasing Glory Together Booster", 4: "CS4.5C: Final Flame Dance Booster",
                 5: "Eevee Heroes Booster Box", 6: "Black Bolt JP Booster Box", 7: "Black Bolt Booster Box",
                 8: "Dark Phantasma Booster", 9: "Twice Named Booster", 10: "Twice Named Booster Box"}
        rows = [cardmarket.CardmarketProduct(pk=pk, game=self.pokemon, name=name, expansion_id=pk * 10, category_id=1,
                                             category="", seen_at=timezone.now()) for pk, name in names.items()]
        rows.append(cardmarket.CardmarketProduct(pk=70, game=self.pokemon, name="Black Bolt Elite Trainer Box",
                                                 expansion_id=70, category_id=1, category="", seen_at=timezone.now()))
        cardmarket.CardmarketProduct.objects.bulk_create(rows)

    def test_a_chinese_set_by_the_code_on_its_box_and_a_japanese_one_by_its_name(self):
        for name, language, expansion in (
                ("Primordial Arts Venusaur cs3a C Simplified Chinese Jumbo Booster Box", "zh-hans", 10),
                ("Primordial Arts Blastoise CS3bC Slim Booster Pack", "zh", 20),
                ("Final Flame Dance CS45C Simplified Chinese Booster Box", "zh-hans", 40),
                ("Chasing Glory Together Simplified Chinese Jumbo Booster Pack", "zh-hans", 30),
                ("Primordial Arts Simplified Chinese Gift Box", "zh-hans", None),       # which of the two is not said
                ("Eevee Heroes (s6a) Japanese Booster Box", "ja", 50),
                ("Black Bolt Japanese Booster Box", "ja", 60),                          # never the English set
                ("Twice Named Japanese Booster Box", "ja", None),
                ("Eevee Heroes Figure", "de", None)):
            with self.subTest(name=name):
                self.assertEqual(cardmarket.named_set(name, language, self.pokemon), expansion)

    def test_a_traditional_chinese_box_shows_the_japanese_sets_cards_without_prices(self):
        CardmarketTopCards.objects.create(expansion_id=80, game=self.pokemon, day=date(2026, 12, 25),
                                          cards=[{"name": "Pikachu", "trend": "50.00"}])
        box = make_product(make_set(self.pokemon), name="Dark Phantasma (s10a F) Traditional Chinese Booster Box",
                           product_type="booster_box")
        self.assertEqual(box.language, "zh-hant")
        self.assertEqual(cardmarket.foreign_sets(self.pokemon), {80})   # so the morning's read keeps its cards
        cards, _row, priced = cardmarket.chase_cards_for(box)
        self.assertEqual(([(card["name"], card["price"]) for card in cards], priced), ([("Pikachu", None)], False))
        self.assertEqual(cardmarket.top_cards_for(box), ([], None))     # and Rip quotes no price for it
        make_listing(box, make_retailer("Harbour Games"), price="60.00")
        self.assertContains(self.client.get(box.get_absolute_url()),
                            "the same as the Japanese set&#x27;s. We have no prices for Traditional Chinese cards.")


class PageTests(TopCase):
    def setUp(self):
        super().setUp()
        self.run_import()

    def test_the_product_page_names_three_in_its_details_and_the_rest_behind_see_all(self):
        html = self.client.get(self.box.get_absolute_url()).content.decode()
        details = html[html.index('class="details"'):]
        self.assertIn("<dt>Chase cards</dt>", details)
        self.assertIn('<span class="top-cards__line">Zekrom ex £363.97<span aria-hidden="true"> · </span><span '
                      'class="visually-hidden">, </span>Victini £332.69', details)
        self.assertIn('<summary class="top-cards__more">See all 10</summary>', details)
        self.assertIn("What each card sells for on its own on Cardmarket in Europe, in pounds, 2 Dec 2026. No pack is "
                      "sure to hold any of them.", details)
        # Never coloured as a price we compare.
        part = details[details.index("<dt>Chase cards</dt>"):details.index("</dd>", details.index("<dt>Chase cards</dt>"))]
        self.assertNotIn("price--", part)
        self.assertNotIn("green", part)

    def test_no_top_cards_no_row(self):
        CardmarketTopCards.objects.all().delete()
        self.assertNotIn("Chase cards", self.client.get(self.box.get_absolute_url()).content.decode())

    @override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=0)
    def test_the_set_page_lists_all_ten_after_its_products(self):
        from web import look

        from .models import SiteLook

        SiteLook.objects.update_or_create(pk=1, defaults={"compact": True})   # the look the live site is in
        cache.clear()
        look.remember()
        html = self.client.get(self.bolt.get_absolute_url()).content.decode()
        self.assertIn('class="crows"', html)
        self.assertIn('<h2 id="top-cards-title" class="cx-section__title">Chase cards in this set</h2>', html)
        self.assertLess(html.index('class="crows"'), html.index("top-cards-title"))
        self.assertEqual(html.count('class="top-cards__card"'), 10)

    def test_rip_is_given_them_to_answer_what_is_worth_pulling(self):
        from web import askrip

        found, amounts, _checked = askrip.facts(Product.objects.select_related("game", "product_set").get(pk=self.box.pk))
        top = found["top_cards_in_this_set"]
        self.assertEqual(top["cards"][0], {"card": "Zekrom ex", "price": "£363.97"})
        self.assertEqual(len(top["cards"]), 5)
        self.assertIn("Cardmarket in Europe", top["prices_are"])
        self.assertIn(Decimal("363.97"), amounts)   # a price Rip may name
        self.assertIn('name up to three from the set\'s top cards ("top_cards_in_this_set")', askrip.SYSTEM_PROMPT)
        self.assertIn("the odds of any card", askrip.SYSTEM_PROMPT)   # still never the odds


class DesignTests(TestCase):
    def test_it_is_a_shared_part_named_in_the_layout_rules(self):
        from pathlib import Path

        from django.conf import settings

        from web import design

        self.assertIn("top-cards", design.CARD_PARTS)
        templates = Path(settings.BASE_DIR) / "web" / "templates"
        using = sorted(str(path.relative_to(templates)) for path in templates.rglob("*.html")
                       if "top-cards__" in path.read_text())
        self.assertEqual(using, ["web/includes/top_cards.html"])
