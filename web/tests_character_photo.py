"""A photo of a character, not of a product: Rip searches for products named after it, and when there are none opens
its game's products, saying so (web/rip_list.py character_target). The owner, 7 Dec 2026, of a photo of a Charmander
figure that Rip answered with small talk: "I took a picture of a pokemon, or a character then look up. Products with
that character or at the very least Pokémon the game"."""

import json
from urllib.parse import parse_qs, urlsplit

from django.core.cache import cache
from django.urls import reverse

from catalogue.models import ClaudeAsk
from catalogue.testing import make_listing, make_product
from content.registry import REGISTRY
from web import rip_list

from .tests_ask_voice_photo import PHOTO_URL, VOICE_URL, photo
from .tests_rip_list import URL, ListCase

SEARCH = reverse("web:search")


def character(name, game="pokemon", **extra):
    """Rip's reply to a photo of one character and no product."""
    return json.dumps({"items": [{"search": name, "game": game, "quantity": 1}], "browse": None, "chat": "",
                       "watch": "", "watch_price": 0, "character": True, **extra})


class CharacterPhotoTests(ListCase):
    def search(self):
        return self.client.post(PHOTO_URL, {"photo": photo()}, REMOTE_ADDR="203.0.113.7")

    def test_rip_is_told_a_character_alone_is_a_search_and_says_so_in_his_reply(self):
        self.search()
        prompt = self.fake.sent[0]["system"][0]["text"]
        self.assertIn("but a Pokémon or another character from one of the games below (a figure, a toy, a plush, a "
                      "drawing, a single card, a picture on a screen), is a search for products with that character, "
                      "never small talk", prompt)
        self.assertIn('"character" is true when all they showed or named is one character and no product', prompt)
        self.assertIn("Any other photo with no products and no list in it has nothing to buy in it.", prompt)
        schema = self.fake.sent[0]["output_config"]["format"]["schema"]
        self.assertEqual(schema["properties"]["character"], {"type": "boolean"})
        self.assertIn("character", schema["required"])

    def test_a_character_products_are_named_after_is_a_search_for_it(self):
        make_listing(make_product(self.box.product_set, name="Pikachu ex Box", product_type="collection_box"),
                     self.harbour, price="21.99")
        self.fake.answer = character("Pikachu")
        location = self.search()["Location"]
        self.assertEqual(location, SEARCH + "?q=Pikachu&game=pokemon")
        page = self.client.get(location)
        self.assertContains(page, "Pikachu ex Box")
        self.assertNotContains(page, "No product is named after")

    def test_a_character_no_product_is_named_after_opens_its_games_products_and_says_so(self):
        self.fake.answer = character("Charmander")
        location = self.search()["Location"]
        self.assertEqual(location, SEARCH + "?game=pokemon&seen=Charmander")
        page = self.client.get(location)
        self.assertContains(page, "No product is named after ‘Charmander’ yet, so here is all of Pokémon.")
        self.assertContains(page, self.box.name)
        self.assertNotContains(page, "No luck")
        # It is one of the day's questions, as any photo is, and what Rip read is kept with it.
        self.assertContains(self.client.get(PHOTO_URL, REMOTE_ADDR="203.0.113.7"), "You can ask 4 more questions today.")
        self.assertIs(ClaudeAsk.objects.get().set_answer["character"], True)

    def test_a_character_of_no_game_here_is_only_its_search(self):
        self.fake.answer = character("Mickey Mouse", game="lorcana")   # not a game with products: read as none
        self.assertEqual(self.search()["Location"], SEARCH + "?q=Mickey+Mouse")

    def test_a_product_the_site_has_not_got_is_still_its_own_search(self):
        self.fake.answer = json.dumps({"items": [{"search": "Imaginary Set Booster Box", "game": "pokemon",
                                                  "quantity": 1}], "character": False})
        self.assertEqual(self.search()["Location"], SEARCH + "?q=Imaginary+Set+Booster+Box&game=pokemon&photo=1")

    def test_it_is_a_character_only_when_it_is_the_one_thing_named(self):
        games = {"pokemon": "Pokémon"}

        def read(answer):
            message = type("Message", (), {"stop_reason": "end_turn",
                                           "content": [type("Block", (), {"type": "text", "text": answer})()]})()
            return rip_list.read_reply(message, games)

        self.assertIs(read(character("Charmander"))["character"], True)
        two = json.dumps({"items": [{"search": "Charmander", "game": "pokemon", "quantity": 1},
                                    {"search": "Pikachu", "game": "pokemon", "quantity": 1}], "character": True})
        self.assertIs(read(two)["character"], False)
        self.assertIs(read(json.dumps({"items": [], "character": True}))["character"], False)
        self.assertIs(read(character("Charmander", watch="stock"))["character"], False)
        self.assertIs(read(json.dumps({"items": [{"search": "Charmander", "game": "pokemon", "quantity": 1}],
                                       "character": "yes"}))["character"], False)

    def test_said_or_typed_into_the_list_it_goes_the_same_way(self):
        self.fake.answer = character("Charmander")
        said = self.client.get(VOICE_URL, {"q": "charmander"}, REMOTE_ADDR="203.0.113.7")["Location"]
        self.assertEqual(parse_qs(urlsplit(said).query), {"game": ["pokemon"], "seen": ["Charmander"],
                                                          "said": ["charmander"]})
        page = self.client.get(said)
        self.assertContains(page, "You said ‘charmander’.")
        self.assertContains(page, "No product is named after ‘Charmander’ yet, so here is all of Pokémon.")
        # Typed to Rip from a search bar: the line that says Rip found these for it is left off.
        typed = self.client.get(VOICE_URL, {"q": "charmander please rip", "via": "box"},
                                REMOTE_ADDR="203.0.113.7")["Location"]
        self.assertEqual(typed, SEARCH + "?game=pokemon&seen=Charmander")
        built = self.client.post(URL, {"wants": "charmander"}, REMOTE_ADDR="203.0.113.7")["Location"]
        self.assertEqual(built, SEARCH + "?game=pokemon&seen=Charmander")


class ForeignBoxTests(ListCase):
    """The owner, 25 Dec 2026, with a Simplified Chinese box marked CS3aC: "Searching by photo didn't find it, but
    barcode scan did"."""

    def setUp(self):
        super().setUp()
        self.chinese = make_product(self.box.product_set, product_type="booster_box", ean="6975272831666",
                                    name="Primordial Arts Venusaur cs3a C Simplified Chinese Jumbo Booster Box")
        make_listing(self.chinese, self.harbour, price="31.99")

    def sent_to(self, **said):
        self.fake.answer = json.dumps({"items": [{"search": "Simplified Chinese Primeval Contest Booster Box",
                                                  "game": "pokemon", "quantity": 1, "code": "", "plain": "", **said}],
                                       "character": False})
        cache.clear()   # the same photo again would be answered from the last reply
        return self.client.post(PHOTO_URL, {"photo": photo()}, REMOTE_ADDR="203.0.113.7")["Location"]

    def test_the_code_printed_on_it_finds_it_when_its_name_does_not(self):
        location = self.sent_to(code="CS3aC", plain="Venusaur Simplified Chinese Booster Box")
        self.assertEqual(parse_qs(urlsplit(location).query)["q"], ["CS3aC Booster box"])
        page = self.client.get(location)
        self.assertContains(page, self.chinese.name)
        self.assertContains(page, "Not the one in your photo? Scan its barcode")

    def test_what_is_pictured_on_it_finds_it_when_neither_does(self):
        location = self.sent_to(code="XX9", plain="Venusaur Simplified Chinese Booster Box")
        self.assertEqual(parse_qs(urlsplit(location).query)["q"], ["Venusaur Simplified Chinese Booster Box"])

    def test_a_barcode_read_off_the_photo_opens_the_product_itself(self):
        location = self.sent_to(code="6 975272 831666")
        self.assertEqual(location, SEARCH + "?q=6975272831666")
        self.assertRedirects(self.client.get(location), self.chinese.get_absolute_url())
        # One no product has is no set code to search for.
        self.assertEqual(parse_qs(urlsplit(self.sent_to(code="5012345678900")).query)["q"],
                         ["Simplified Chinese Primeval Contest Booster Box"])

    def test_the_name_is_kept_when_it_finds_products_and_when_nothing_does(self):
        named = "Primordial Arts Booster Box"
        self.assertEqual(rip_list.best_words({"search": named, "game": "pokemon", "code": "SSP", "plain": ""}), named)
        self.assertEqual(rip_list.best_words({"search": "No Such Box", "game": "", "code": "ZZ1", "plain": "Nobody"}),
                         "No Such Box")

    def test_rip_is_told_what_to_read_off_a_foreign_box(self):
        self.sent_to()
        prompt = self.fake.sent[0]["system"][0]["text"]
        self.assertIn('"code" is what identifies it exactly', prompt)
        self.assertIn("never the foreign words", prompt)

    def test_a_code_typed_without_its_space_is_found(self):
        for words in ("CS3aC", "cs3ac booster box", "cs3a C"):
            with self.subTest(words=words):
                self.assertContains(self.client.get(SEARCH, {"q": words}), self.chinese.name)


class SeenLineTests(ListCase):
    """The search page's line for a character (?seen=): only on a game's list, never with a search, and only words."""

    def test_the_line_is_in_the_registry_with_both_names(self):
        entry = REGISTRY["browse.rip.seen"]
        self.assertEqual(entry.placeholders, ("seen", "game"))

    def test_it_shows_on_a_games_list_only(self):
        self.assertContains(self.client.get(SEARCH, {"game": "pokemon", "seen": "Charmander"}), "No product is named after")
        for query in ({"seen": "Charmander"}, {"q": "surging", "game": "pokemon", "seen": "Charmander"},
                      {"game": "pokemon"}, {"game": "pokemon", "seen": "   "}):
            with self.subTest(query=query):
                self.assertNotContains(self.client.get(SEARCH, query), "No product is named after")

    def test_what_is_put_in_the_address_is_shown_as_words_and_cut_short(self):
        page = self.client.get(SEARCH, {"game": "pokemon", "seen": "<script>alert(1)</script>" + "x" * 200})
        self.assertNotContains(page, "<script>alert(1)</script>")
        self.assertContains(page, "&lt;script&gt;alert(1)&lt;/script&gt;" + "x" * (rip_list.SEEN_MAX - 25) + "’ yet")
