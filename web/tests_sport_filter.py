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


class SportFilterTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        switch()
        self.game = make_game(sports.NAME, sports.GAME)
        self.line = make_set(self.game, name="Topps Chrome", slug="topps-chrome")
        self.shop = make_retailer("Harbour Games")
        self.football = self.box("Topps Match Attax 2025/26 Booster Box")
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

    def test_the_list_offers_the_sports_it_holds_in_the_shops_order(self):
        html = self.page(self.list_url)
        chips = CHIP.findall(html)
        self.assertEqual([label for *_rest, label in chips], ["Football", "Basketball", "Formula 1"])
        self.assertEqual([url for url, *_rest in chips],
                         [f"?game={sports.GAME}&amp;sport={code}" for code in ("football", "basketball", "formula-1")])
        self.assertTrue(all(in_place for _url, in_place, *_rest in chips))     # browse.js loads the list in place
        self.assertIn('<nav class="feed-filters" aria-label="Sport">', html)
        # Over the types and the switches.
        self.assertLess(html.index('class="feed-filters"'), html.index("cx-tools"))
        for box in (self.football, self.hoops, self.f1):
            self.assertIn(box.name, html)

    def test_a_sport_narrows_the_list_and_a_tap_on_it_clears_it(self):
        html = self.page(self.list_url + "&sport=basketball")
        self.assertIn(self.hoops.name, html)
        for other in (self.football, self.f1):
            self.assertNotIn(other.name, html)
        chosen = [chip for chip in CHIP.findall(html) if chip[2]]
        self.assertEqual([(url, label) for url, _in_place, _current, label in chosen],
                         [(f"?game={sports.GAME}", "Basketball")])
        self.assertIn('<span class="visually-hidden">, on, select to remove</span>', html)
        # The switches keep the sport.
        self.assertIn('<input type="hidden" name="sport" value="basketball">', html)
        # A sport that is not one is no filter at all.
        self.assertIn(self.football.name, self.page(self.list_url + "&sport=curling"))

    def test_the_games_own_page_links_each_sport_to_its_list(self):
        html = self.page(self.game.get_absolute_url())
        chips = CHIP.findall(html)
        self.assertEqual([(url, label) for url, _in_place, _current, label in chips],
                         [(f"/search/?game={sports.GAME}&amp;sport={code}", label)
                          for code, label in (("football", "Football"), ("basketball", "Basketball"),
                                              ("formula-1", "Formula 1"))])
        self.assertFalse(any(in_place for _url, in_place, *_rest in chips))
        # With a sport in its address the game's page is that list.
        html = self.page(self.game.get_absolute_url() + "?sport=formula-1")
        self.assertIn(self.f1.name, html)
        self.assertNotIn(self.hoops.name, html)

    def test_no_other_game_and_no_one_sport_list_has_the_chips(self):
        pokemon = make_game()
        make_listing(make_product(make_set(pokemon), name="Surging Sparks Booster Box", slug="ssp-box",
                                  product_type="booster_box"), self.shop, price="140.00")
        self.assertEqual(CHIP.findall(self.page(f"{reverse('web:search')}?game={pokemon.slug}")), [])
        self.assertEqual(CHIP.findall(self.page(reverse("web:search"))), [])
        Product.objects.filter(pk__in=[self.hoops.pk, self.f1.pk]).delete()
        cache.clear()
        self.assertEqual(CHIP.findall(self.page(self.list_url)), [])

    def test_the_chips_cost_one_query_and_only_on_the_sports_list(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from web.views import sport_chips

        request = self.client.get(self.list_url).wsgi_request
        with CaptureQueriesContext(connection) as asked:
            self.assertEqual(len(sport_chips(request, self.game, "")), 3)
        self.assertEqual(len(asked), 1)
        pokemon = make_game()
        with self.assertNumQueries(0):
            self.assertEqual(sport_chips(request, pokemon, ""), [])
            self.assertEqual(sport_chips(request, None, ""), [])
