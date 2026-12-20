"""What people asked Rip for, made findable (the owner's What Rip couldn't find, 20 Dec 2026, "can you offer any
improvements from what people want", then picking Search fixes and Cheapest over a budget, and adding: "If someone asks
for ETBs under £50 on Pokemon and Digimon, then filters should be able to match that.").

- Shops write the same word two ways and collectors use short names: "Pokémon Centre ETB" found 9 products and
  "Pokémon Center ETB" 65, and "lotr food" found nothing while the Food and Fellowship deck was on the site
  (catalogue.search.WRITTEN_ALSO).
- Rip's list offered nothing where the search page offers the closest products: "Gem Pack Vol.7 CBB7C Misty Psyduck"
  and "Marvel Super Heroes Commander Kit Wakanda Forever" were on the site (web.rip_list.closest_matches).
- A price limit was tried before the kind, game and stock were, so "ETBs under £50, in stock" ended on Nothing matches
  when the cheapest in stock was £60.84, and never offered the cheapest (web.views._browse).
- A request could name one game only (?games=, web.rip_list.read_browse).
"""

import json

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from catalogue import search
from catalogue.models import Product
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import rip_help, rip_list, rip_wants, views

from .tests_rip_list import ListCase, items
from .tests_rip_wants import asked, browse

SEARCH = reverse("web:search")
CLOSEST_NOTE = "No product has every word of this. These are the closest, so pick the right one."
OVER = "Nothing under £50 right now, so these are the cheapest."


class Catalogue(TestCase):
    """Products in three games, each in stock at one shop."""

    @classmethod
    def setUpTestData(cls):
        cls.shop = make_retailer("Harbour Games")
        cls.pokemon = make_game()
        cls.digimon = make_game("Digimon", "digimon", search_aliases="dtcg")
        cls.magic = make_game("Magic: The Gathering", "magic-the-gathering", search_aliases="mtg")
        rivals = make_set(cls.pokemon, name="Destined Rivals", slug="destined-rivals", code="DRI")
        sparks = make_set(cls.pokemon, name="Surging Sparks", slug="surging-sparks", code="SSP")
        gems = make_set(cls.pokemon, name="Gem Pack", slug="gem-pack", code="CBB")
        mew = make_set(cls.pokemon, name="151", slug="151", code="MEW")
        lotr = make_set(cls.magic, name="Tales of Middle-earth", slug="tales-of-middle-earth", code="LTR")
        heroes = make_set(cls.magic, name="Marvel Super Heroes", slug="marvel-super-heroes", code="MSH")
        fantasy = make_set(cls.magic, name="Final Fantasy", slug="final-fantasy", code="FIN")
        bt = make_set(cls.digimon, name="Release Special", slug="release-special", code="BT")

        def item(product_set, name, kind, price):
            product = make_product(product_set, name=name, product_type=kind)
            make_listing(product, cls.shop, price=price)
            return product

        cls.center = item(rivals, "Destined Rivals Pokémon Center Elite Trainer Box", "elite_trainer_box", "89.99")
        cls.centre = item(sparks, "Surging Sparks Elite Trainer Box (Pokémon Centre Edition)", "elite_trainer_box",
                          "79.99")
        cls.etb = item(sparks, "Surging Sparks Elite Trainer Box", "elite_trainer_box", "60.84")
        cls.pack = item(sparks, "Surging Sparks Booster Pack", "booster_pack", "4.50")
        cls.gem = item(gems, "CBB7 C Gem Pack Vol 7 Simplified Chinese", "booster_pack", "3.25")
        cls.upc = item(mew, "Scarlet & Violet 151 Ultra-Premium Collection", "collection_box", "139.95")
        cls.food = item(lotr, "The Lord of the Rings: Tales of Middle-earth Commander Deck: Food and Fellowship",
                        "deck", "45.00")
        cls.wakanda = item(heroes, "Marvel Super Heroes Wakanda Forever Commander Deck", "deck", "42.00")
        cls.limit = item(fantasy, "Final Fantasy Commander Deck: Limit Break", "deck", "39.99")
        cls.digi = item(bt, "Digimon Release Special Booster Box", "booster_box", "72.00")
        cls.digi_pack = item(bt, "Digimon Release Special Booster Pack", "booster_pack", "3.00")

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def found(self, words):
        return set(search.apply_search(Product.objects.all(), words)[0].values_list("pk", flat=True))


class WrittenAlsoTests(Catalogue):
    def test_centre_and_center_find_each_other(self):
        both = {self.center.pk, self.centre.pk}
        self.assertEqual(self.found("pokemon centre etb"), both)
        self.assertEqual(self.found("pokemon center etb"), both)
        self.assertEqual(self.found("pc etb"), both)

    def test_short_names_find_what_the_names_spell_out(self):
        self.assertEqual(self.found("lotr food"), {self.food.pk})
        self.assertEqual(self.found("151 upc"), {self.upc.pk})
        self.assertEqual(self.found("ff commander"), {self.limit.pk})
        self.assertEqual(self.found("upcs"), {self.upc.pk})   # the plural too

    def test_the_search_page_finds_them_and_never_respells_a_short_name(self):
        page = self.client.get(SEARCH, {"q": "lotr food"})
        self.assertContains(page, "Food and Fellowship")
        self.assertNotContains(page, "No luck")
        self.assertEqual(search.corrected("lotr deck", Product.objects.all()), "")

    def test_the_closest_products_read_them_too(self):
        pks = search.closest("Destined Rivals Elite Trainer Box Pokémon Centre Edition Reshiram",
                             Product.objects.all())
        self.assertEqual(pks[0], self.center.pk)


class RipClosestTests(Catalogue):
    def test_a_name_with_words_no_product_has_finds_the_closest(self):
        self.assertEqual(rip_list.matches("Pokemon Gem Pack Vol.7 CBB7C Misty Psyduck", "pokemon"), [])
        self.assertEqual(rip_list.closest_matches("Pokemon Gem Pack Vol.7 CBB7C Misty Psyduck", "pokemon")[0],
                         self.gem)
        near = rip_list.closest_matches("Marvel Super Heroes Commander Kit Wakanda Forever", "magic-the-gathering")
        self.assertEqual(near[0], self.wakanda)

    def test_a_name_is_never_respelt_into_another_product(self):
        # The search page reads "Pokémon Lego" as "Pokémon Legion": Rip offers no Lego, a toy and no card product.
        make_product(make_set(self.pokemon, name="Legion", slug="legion", code="LEG"), name="Legion Booster Box",
                     product_type="booster_box")
        self.assertEqual(rip_list.closest_matches("Pokémon Lego", "pokemon"), [])
        self.assertEqual(rip_list.closest_matches("Weedle", "pokemon"), [])

    def test_an_alert_takes_only_the_product_asked_for(self):
        found = {"items": [{"search": "Pokemon Gem Pack Vol.7 CBB7C Misty Psyduck", "game": "pokemon", "quantity": 1}],
                 "watch": "price", "watch_price": 3}
        self.assertEqual(rip_list.watch_target(found), "")

    def test_rip_stepping_in_offers_the_closest_too(self):
        shown = rip_help.products_for([{"search": "Pokemon Gem Pack Vol.7 CBB7C Misty Psyduck", "game": "pokemon"}])
        self.assertEqual(shown, [self.gem])


class RipListClosestTests(ListCase):
    def setUp(self):
        super().setUp()
        gems = make_set(self.box.game, name="Gem Pack", slug="gem-pack", code="CBB")
        self.gem = make_product(gems, name="CBB7 C Gem Pack Vol 7 Simplified Chinese", product_type="booster_pack")
        make_listing(self.gem, self.harbour, price="3.25")

    def test_the_closest_are_offered_with_none_ticked(self):
        self.fake.answer = items(("Pokemon Gem Pack Vol.7 CBB7C Misty Psyduck", "pokemon", 1))
        token, _state = self.made(self.build("chinese gem pack vol 7 misty psyduck"))
        page = self.client.get(reverse("web:find_list"), {"made": token})
        self.assertContains(page, CLOSEST_NOTE)
        self.assertContains(page, f'name="pick_0" value="{self.gem.slug}">')   # offered, not ticked
        self.assertNotContains(page, "checked>")
        self.assertNotContains(page, "I couldn&#x27;t find this on RipRaptor.")

    def test_a_product_named_in_full_is_ticked_with_no_note(self):
        self.fake.answer = items(("Surging Sparks Booster Box", "pokemon", 1))
        token, _state = self.made(self.build("a surging sparks box"))
        page = self.client.get(reverse("web:find_list"), {"made": token})
        self.assertContains(page, f'value="{self.box.slug}" checked')
        self.assertNotContains(page, CLOSEST_NOTE)


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class OwnersPageTests(Catalogue):
    def test_a_missing_name_shows_the_closest_product_the_site_has(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", password="x"))
        asked("[Chinese] Pokémon TCG Gem Pack Vol.7 CBB7C Featuring Misty & Psyduck",
              items=[("Pokemon Gem Pack Vol.7 CBB7C Misty Psyduck", "pokemon")])
        asked("pokemon lego", items=[("Pokémon Lego", "pokemon")])
        html = self.client.get(reverse("rip_wants")).content.decode()
        part = html[html.index("<h2>Products the site does not have</h2>"):]
        part = part[:part.index("</section>")]
        # Still listed (Rip's words found nothing), with the product that is on the site under other words.
        self.assertIn("Pokemon Gem Pack Vol.7 CBB7C Misty Psyduck", part)
        self.assertIn(f'<a href="{self.gem.get_absolute_url()}">{self.gem.name}</a>', part)
        self.assertIn("Pokémon Lego", part)
        self.assertIn("Nothing near", part)


class OverBudgetTests(Catalogue):
    def page(self, **query):
        response = self.client.get(SEARCH, query)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_nothing_of_the_kind_under_the_limit_shows_its_cheapest_cheapest_first(self):
        # A pack is under £50: the limit used to be tried on it, and the ETBs then left nothing.
        html = self.page(type="elite_trainer_box", max="50", in_stock="1")
        self.assertIn(OVER, html)
        self.assertIn(self.etb.name, html)
        self.assertNotIn(self.pack.name, html)
        self.assertLess(html.index(self.etb.name), html.index(self.centre.name))
        self.assertLess(html.index(self.centre.name), html.index(self.center.name))
        self.assertIn('<option value="price" selected>', html)   # the Sort menu says so

    def test_a_kind_with_something_under_the_limit_shows_only_that(self):
        html = self.page(type="elite_trainer_box", max="65", in_stock="1")
        self.assertIn("Under £65.", html)
        self.assertNotIn("so these are the cheapest", html)
        self.assertIn(self.etb.name, html)
        self.assertNotIn(self.centre.name, html)

    def test_a_game_with_nothing_under_the_limit_shows_its_cheapest(self):
        html = self.page(game="magic-the-gathering", max="20")
        self.assertIn("Nothing under £20 right now, so these are the cheapest.", html)
        self.assertIn(self.limit.name, html)
        self.assertNotIn(self.pack.name, html)

    def test_a_sort_chosen_is_kept(self):
        html = self.page(type="elite_trainer_box", max="50", sort="newest")
        self.assertIn(OVER, html)
        self.assertIn('<option value="newest" selected>', html)


class SeveralGamesTests(Catalogue):
    def reply(self, **chosen):
        return {"wanted": True, "type": "", "game": "", "games": [], "set": "", "sort": "", "price": "",
                "max_price": 0, "language": "", "rip": False, "in_stock": True, **chosen}

    def test_rip_reads_several_games_and_opens_one_list_of_them(self):
        found_games = {"pokemon": "Pokémon", "digimon": "Digimon", "magic-the-gathering": "Magic"}
        read = rip_list.read_browse(self.reply(type="booster_box", games=["pokemon", "digimon", "pokemon", "nope"],
                                               max_price=50), found_games)
        self.assertEqual((read["game"], read["games"]), ("", ["pokemon", "digimon"]))
        url = rip_list.browse_url(read)
        self.assertIn("games=pokemon%2Cdigimon", url)
        self.assertNotIn("game=", url.replace("games=", ""))
        # One game named this way is the request's game; a reply from before has no games at all.
        one = rip_list.read_browse(self.reply(type="booster_box", games=["digimon"]), found_games)
        self.assertEqual((one["game"], one["games"]), ("digimon", []))
        old = self.reply(type="booster_box")
        del old["games"]
        self.assertEqual(rip_list.read_browse(old, found_games)["games"], [])
        self.assertIn("games", rip_list.BROWSE["required"])
        self.assertIn('"games"', rip_list.SYSTEM_PROMPT)

    def test_the_list_holds_those_games_only_and_keeps_them(self):
        response = self.client.get(SEARCH, {"type": "booster_pack", "games": "pokemon,digimon"})
        html = response.content.decode()
        self.assertIn("Pokémon and Digimon only.", html)
        self.assertIn(self.pack.name, html)
        self.assertIn(self.digi_pack.name, html)
        self.assertIn(self.gem.name, html)   # a Pokémon pack too
        self.assertIn('<input type="hidden" name="games" value="pokemon,digimon">', html)

    def test_another_game_is_left_out(self):
        html = self.client.get(SEARCH, {"type": "deck", "games": "pokemon,digimon"}).content.decode()
        self.assertNotIn(self.wakanda.name, html)
        both = self.client.get(SEARCH, {"type": "deck", "games": "digimon,magic-the-gathering"}).content.decode()
        self.assertIn(self.wakanda.name, both)

    def test_a_game_picked_in_the_menu_is_the_list_s_game(self):
        html = self.client.get(SEARCH, {"type": "booster_pack", "game": "digimon",
                                        "games": "pokemon,digimon"}).content.decode()
        self.assertIn(self.digi_pack.name, html)
        self.assertNotIn(self.pack.name, html)
        self.assertNotIn("Pokémon and Digimon only.", html)

    def test_the_rip_list_names_both_games_on_its_first_choice(self):
        html = self.client.get(SEARCH, {"type": "booster_pack", "games": "pokemon,digimon",
                                        "asked": "packs for pokemon and digimon"}).content.decode()
        self.assertIn("Pokémon and Digimon<span class=\"chip__count\">", html)
        self.assertNotIn("All games<span", html)

    def test_names_and_counts_on_the_owners_page(self):
        general = browse(type="booster_box", games=["pokemon", "digimon"], max_price=50)
        names = {"pokemon": "Pokémon", "digimon": "Digimon"}
        self.assertEqual(rip_wants.describe(general, names), "Booster box, Pokémon and Digimon, under £50")
        self.assertEqual(rip_wants.in_stock_for(browse(type="booster_box", games=["pokemon", "digimon"])), 1)

    def test_games_in_a_phrase(self):
        self.assertEqual(views.named_games([self.pokemon, self.digimon]), "Pokémon and Digimon")
        self.assertEqual(views.named_games([self.pokemon, self.digimon, self.magic]),
                         "Pokémon, Digimon and Magic: The Gathering")
        self.assertEqual(views.chosen_games("digimon, pokemon,nope,digimon"), [self.digimon, self.pokemon])


class SchemaTests(TestCase):
    def test_the_reply_shape_still_reads_as_json(self):
        json.dumps(rip_list.SCHEMA)
