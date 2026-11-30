"""Sports cards filtered by sport (catalogue/sports.py sport_of, views.sport_chips). The owner, 30 Nov 2026: "Sport
cards need to filter by sport", offering a card shop's own categories."""

import re

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from catalogue import sports
from catalogue.models import Product
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

from .tests_compact import switch

CHIP = re.compile(r'<a class="chip" href="([^"]*)"( data-browse-link)?( aria-current="true")?>([^<]+)')
NAMES = {
    "football": ("Topps Match Attax 2025/26 Mega Tin", "Panini Prizm Premier League 2025 Hobby Box",
                 "Panini Adrenalyn XL FIFA World Cup 2026 Booster Box"),
    "basketball": ("Panini NBA Hoops 2025 Hobby Box", "Panini Donruss Optic WNBA Hobby Box"),
    "formula-1": ("Topps Chrome Formula 1 2025 Hobby Box", "Topps Turbo Attax 2025 Starter Pack",
                  "Topps Chrome McLaren F1 Team Box"),
    "american-football": ("Panini Prizm NFL 2025 Blaster Box", "Bowman University Football 2025 Hobby Box",
                          "Topps Chrome American Football Mega Box"),
    "ufc": ("Panini Prizm UFC 2025 Hobby Box",),
    "wwe": ("Topps Chrome WWE 2025 Hobby Box", "Topps Slam Attax 2025 Booster Pack"),
    "baseball": ("2026 Topps Series 2 Baseball Hobby Box", "Bowman Chrome 2025 Hobby Box"),
    "other": ("Upper Deck NHL Series 1 Hobby Box", "Topps Chrome Tennis 2025 Hobby Box", "Futera Multi Sport FX Box",
              "Upper Deck AEW 2025 Hobby Box"),
}


class SportOfTests(TestCase):
    def test_a_name_says_its_sport_and_football_is_what_names_no_other(self):
        for sport, names in NAMES.items():
            for name in names:
                with self.subTest(name=name):
                    self.assertEqual(sports.sport_of(name), sport)
        # The filter's sports are the card shop's, in its order.
        self.assertEqual([label for _code, label in sports.SPORT_KINDS],
                         ["Football", "Basketball", "Formula 1", "American Football", "UFC", "WWE", "Baseball",
                          "Other sports"])
        self.assertEqual({sport for sport, _pattern in sports.SPORT_WORDS} | {sports.FOOTBALL},
                         {code for code, _label in sports.SPORT_KINDS})

    def test_a_product_keeps_its_sport_and_only_sports_cards_have_one(self):
        game = make_game(sports.NAME, sports.GAME)
        box = make_product(make_set(game, name="Panini Prizm NBA", slug="prizm-nba"), name="Panini Prizm NBA Hobby Box",
                           slug="prizm-nba-box", product_type="booster_box")
        self.assertEqual(box.sport, "basketball")
        box.name = "Panini Prizm NFL Hobby Box"
        box.save(update_fields=["name"])
        self.assertEqual(Product.objects.get(pk=box.pk).sport, "american-football")
        pokemon = make_product(make_set(make_game()), name="Basketball Pikachu Collection Box", slug="pika")
        self.assertEqual(pokemon.sport, "")

    def test_products_saved_before_the_filter_are_filed_when_the_game_is_looked_over(self):
        game = make_game(sports.NAME, sports.GAME)
        line = make_set(game, name="Topps Chrome", slug="topps-chrome")
        boxes = [make_product(line, name=name, slug=f"box-{n}", product_type="booster_box")
                 for n, name in enumerate(("Topps Chrome UFC 2025 Hobby Box", "Topps Chrome Formula 1 2025 Hobby Box"))]
        Product.objects.filter(game=game).update(sport="")
        self.assertEqual(sports.attach(game), 0)     # none to file under a set, and each now has its sport
        self.assertEqual([Product.objects.get(pk=box.pk).sport for box in boxes], ["ufc", "formula-1"])
        with self.assertNumQueries(1):
            self.assertEqual(sports.refresh_sports(game), 0)


SPORT = re.compile(r'<a class="feed-game" href="([^"]*)"( data-browse-link)?( aria-current="page")?><span class="feed-game__pill">'
                   r'<svg class="feed-ic" aria-hidden="true" focusable="false"><use href="#rr-([a-z0-9-]+)"/></svg></span>'
                   r'<span class="feed-game__label">([^<]+)</span>')


def sports_row(html):
    """The sports buttons of the page (not the games' own, which are the same part)."""
    start = html.index('<nav class="feed-games feed-games--sports"')
    return SPORT.findall(html[start:html.index("</nav>", start)])


class DescribedTests(TestCase):
    """Who made it and what it is sold as, the Sports list's other filters: the owner, 30 Nov 2026, with a card shop's
    Manufacturer and Product type filters, "We need better filters for sport cards"."""

    def test_a_name_says_its_maker_and_what_it_is_sold_as(self):
        for name, maker, sold in (
            ("Topps Match Attax 2025/26 Mega Tin", "Topps", "tin"),
            ("Topps Match Attax 2025/26 Mega Pack", "Topps", "multipack"),
            ("Match Attax Extra 2025 Booster Pack", "Topps", "pack"),
            ("Panini Prizm Premier League 2025 Hobby Box", "Panini", "hobby"),
            ("Adrenalyn XL FIFA World Cup 2026 Booster Box", "Panini", "booster-box"),
            ("2026 Topps Series 2 Baseball Mega Box", "Topps", "mega-box"),
            ("Panini Prizm NFL 2025 Blaster Box", "Panini", "blaster"),
            ("Panini NBA Hoops 2025 Hanger Box", "Panini", "hanger"),
            ("Topps Chrome Formula 1 2025 Breakers Delight", "Topps", "breakers-delight"),
            ("Topps Turbo Attax 2025 Starter Pack", "Topps", "starter"),
            ("Bowman Chrome 2025 Jumbo Box", "Topps", "jumbo"),
            ("Upper Deck NHL Series 1 Hobby Box", "Upper Deck", "hobby"),
            ("Topps Match Attax 2025/26 Eco Pack", "Topps", "eco"),
            ("Topps Arsenal FC Team Set 2025/26", "Topps", "team-set"),
            ("Topps Match Attax Advent Calendar 2025", "Topps", "advent"),
            ("Daka Football Hobby Box", "Daka", "hobby"),
            ("Topps Chrome UEFA 2024/25 Retail Box", "Topps", "retail"),
            ("Panini Donruss Optic NBA Fat Pack", "Panini", "value"),
            ("Futera Unique 2025", "Futera", ""),
            ("Football Card Collector's Album", "", ""),
        ):
            with self.subTest(name=name):
                self.assertEqual((sports.maker_of(name), sports.format_of(name)), (maker, sold))

    def test_a_product_keeps_all_three_and_they_are_brought_up_to_date(self):
        game = make_game(sports.NAME, sports.GAME)
        line = make_set(game, name="Topps Chrome", slug="topps-chrome")
        box = make_product(line, name="Topps Chrome Formula 1 2025 Hobby Box", slug="f1-hobby",
                           product_type="booster_box")
        self.assertEqual((box.sport, box.maker, box.sports_format), ("formula-1", "Topps", "hobby"))
        Product.objects.filter(pk=box.pk).update(sport="", maker="", sports_format="")
        self.assertEqual(sports.refresh_sports(game), 1)
        box.refresh_from_db()
        self.assertEqual((box.sport, box.maker, box.sports_format), ("formula-1", "Topps", "hobby"))


class SportFilterTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        switch()
        self.game = make_game(sports.NAME, sports.GAME)
        self.line = make_set(self.game, name="Topps Chrome", slug="topps-chrome")
        self.shop = make_retailer("Harbour Games")
        self.football = self.box("Topps Match Attax 2025/26 Mega Tin")
        self.prizm = self.box("Panini Prizm Premier League 2025 Hobby Box")
        self.hoops = self.box("Panini NBA Hoops 2025 Hobby Box")
        self.f1 = self.box("Topps Chrome Formula 1 2025 Hobby Box")
        self.list_url = f"{reverse('web:search')}?game={sports.GAME}"

    def box(self, name, product_set=None):
        box = make_product(product_set or self.line, name=name, slug=re.sub(r"[^a-z0-9]+", "-", name.lower()),
                           product_type="booster_box")
        make_listing(box, self.shop, price="60.00")
        return box

    def page(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def chips(self, html, label):
        start = html.index(f'<nav class="feed-filters feed-filters--sports" aria-label="{label}">')
        return CHIP.findall(html[start:html.index("</nav>", start)])

    def test_the_sports_are_the_games_own_buttons_with_an_icon_each(self):
        html = self.page(self.list_url)
        found = sports_row(html)
        self.assertEqual([(icon, label) for _url, _in_place, _current, icon, label in found], [
            ("game-all", "All sports"), ("sport-football", "Football"), ("sport-basketball", "Basketball"),
            ("sport-formula-1", "Formula 1")])
        self.assertEqual([bool(current) for *_head, current, _icon, _label in found], [True, False, False, False])
        self.assertEqual(found[1][0], f"?game={sports.GAME}&amp;sport=football")
        self.assertTrue(all(in_place for _url, in_place, *_rest in found))
        self.assertIn('<nav class="feed-games feed-games--sports" aria-label="Sport">', html)
        self.assertIn('<p class="cx-step cx-step--sports" aria-hidden="true">Choose a sport</p>', html)
        # Every icon is drawn in the sprite the page carries.
        for _url, _in_place, _current, icon, _label in found:
            self.assertIn(f'<symbol id="rr-{icon}"', html)
        # Then who made it and what it is sold as, the most products first.
        self.assertEqual([label for *_rest, label in self.chips(html, "Maker")], ["Panini", "Topps"])
        self.assertEqual([label for *_rest, label in self.chips(html, "Sold as")], ["Hobby box", "Tin"])
        self.assertLess(html.index("feed-games--sports"), html.index("cx-tools"))

    def test_each_row_narrows_the_list_and_offers_only_what_is_left(self):
        html = self.page(self.list_url + "&sport=football")
        for box in (self.football, self.prizm):
            self.assertIn(box.name, html)
        for box in (self.hoops, self.f1):
            self.assertNotIn(box.name, html)
        self.assertEqual([label for *_rest, label in self.chips(html, "Maker")], ["Panini", "Topps"])
        html = self.page(self.list_url + "&sport=football&maker=Topps")
        self.assertIn(self.football.name, html)
        self.assertNotIn(self.prizm.name, html)
        # One maker left with one format: no row of one, but the chosen maker stays to be cleared.
        made = self.chips(html, "Maker")
        self.assertEqual([(url, label) for url, _in_place, current, label in made if current],
                         [(f"?game={sports.GAME}&amp;sport=football", "Topps")])
        self.assertNotIn('aria-label="Sold as"', html)
        html = self.page(self.list_url + "&sold=hobby")
        self.assertIn(self.hoops.name, html)
        self.assertNotIn(self.football.name, html)
        # The switches keep every choice.
        html = self.page(self.list_url + "&sport=basketball&maker=Panini&sold=hobby")
        for name, value in (("sport", "basketball"), ("maker", "Panini"), ("sold", "hobby")):
            self.assertIn(f'<input type="hidden" name="{name}" value="{value}">', html)

    def test_a_new_sport_leaves_the_maker_and_format_behind(self):
        html = self.page(self.list_url + "&sport=football&maker=Topps&sold=tin")
        f1 = next(url for url, _in_place, _current, icon, _label in sports_row(html) if icon == "sport-formula-1")
        self.assertEqual(f1, f"?game={sports.GAME}&amp;sport=formula-1")
        # A sport that is not one is no filter at all.
        self.assertIn(self.hoops.name, self.page(self.list_url + "&sport=curling"))

    def test_the_games_own_page_links_each_sport_to_its_list(self):
        html = self.page(self.game.get_absolute_url())
        found = sports_row(html)
        self.assertEqual([url for url, *_rest in found][1:],
                         [f"/search/?game={sports.GAME}&amp;sport={code}" for code in ("football", "basketball",
                                                                                     "formula-1")])
        self.assertFalse(any(in_place for _url, in_place, *_rest in found))
        self.assertNotIn('aria-label="Maker"', html)
        # With a sport in its address the game's page is that list.
        html = self.page(self.game.get_absolute_url() + "?sport=formula-1")
        self.assertIn(self.f1.name, html)
        self.assertNotIn(self.hoops.name, html)

    def test_no_other_game_and_no_one_sport_list_has_them(self):
        pokemon = make_game()
        make_listing(make_product(make_set(pokemon), name="Surging Sparks Booster Box", slug="ssp-box",
                                  product_type="booster_box"), self.shop, price="140.00")
        self.assertNotIn("feed-games--sports", self.page(f"{reverse('web:search')}?game={pokemon.slug}"))
        self.assertNotIn("feed-games--sports", self.page(reverse("web:search")))
        Product.objects.filter(pk__in=[self.hoops.pk, self.f1.pk]).delete()
        cache.clear()
        self.assertNotIn("feed-games--sports", self.page(self.list_url))

    def test_they_cost_one_query_and_only_on_the_sports_list(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from web.views import sports_filter

        request = self.client.get(self.list_url).wsgi_request
        with CaptureQueriesContext(connection) as asked:
            found = sports_filter(request, self.game, {"sport": "football"})
        self.assertEqual(len(asked), 1)
        self.assertEqual(len(found["sports"]), 4)
        pokemon = make_game()
        with self.assertNumQueries(0):
            self.assertIsNone(sports_filter(request, pokemon))
            self.assertIsNone(sports_filter(request, None))

    def test_the_row_of_sets_shows_only_the_chosen_sports(self):
        from web import compact

        nba = make_set(self.game, name="Panini NBA", slug="panini-nba")
        self.box("Panini NBA Prizm 2025 Blaster Box", product_set=nba)
        row = compact.set_row(self.game, sport="basketball")
        self.assertEqual({item["set"].pk for item in row["items"]}, {nba.pk, self.line.pk})
        row = compact.set_row(self.game, sport="formula-1")
        self.assertEqual([item["set"].pk for item in row["items"]], [self.line.pk])
