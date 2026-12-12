"""A game's page of one kind of product (web/type_pages.py): /games/<game>/<kind>/. The owner's Search Console, 25 Nov
2026: most searches Google showed the site for were "<game> booster boxes" or "<game> booster packs", answered by the
game's own page at about position 70, because no page was about the kind searched for."""

import json
import re

from django.core.cache import cache
from django.test import TestCase

from catalogue.models import Listing, Product
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import type_pages
from content.registry import OWNERS_SLOGAN


class TypePageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        self.set = make_set(self.game)
        self.harbour, self.north = make_retailer("Harbour Games"), make_retailer("Northgate Cards")
        self.boxes = []
        for n, price in enumerate(("150.00", "139.00", "160.00")):
            box = make_product(self.set, name=f"Prismatic Evolutions Booster Box {n}", slug=f"pe-box-{n}",
                               product_type=Product.Type.BOOSTER_BOX)
            make_listing(box, self.harbour, price=price)
            self.boxes.append(box)
        make_listing(self.boxes[1], self.north, price="141.00")
        self.etb = make_product(self.set, slug="pe-etb")
        make_listing(self.etb, self.harbour, price="55.00")
        self.url = "/games/pokemon/booster-boxes/"

    def page(self, url=None, **params):
        response = self.client.get(url or self.url, params)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_the_page_is_about_the_kind_searched_for(self):
        html = self.page()
        # Led by what people search (a Search Console review, 3 Dec 2026: "Pokémon Booster Boxes UK: Compare
        # Delivered Prices").
        self.assertIn("<title>Pokémon booster boxes UK: compare delivered prices | RipRaptor</title>", html)
        self.assertIn('<link rel="canonical" href="http://testserver/games/pokemon/booster-boxes/">', html)
        self.assertIn('<h1 class="browse-head__title">Pokémon booster boxes</h1>', html)
        description = re.search(r'<meta name="description" content="([^"]+)"', html).group(1)
        self.assertTrue(description.startswith("3 Pokémon booster boxes in stock at 2 UK shops, from £139.00 delivered."),
                        description)
        # Only booster boxes, cheapest first in the list; the ETB is not on it.
        self.assertIn(self.boxes[1].get_absolute_url(), html)
        self.assertNotIn(self.etb.get_absolute_url(), html.split("<main", 1)[1].split("hub-about", 1)[0])
        # The line of figures links the cheapest in stock, and the About names what it compares.
        self.assertIn(f'<a href="{self.boxes[1].get_absolute_url()}">', html)
        self.assertIn("RipRaptor compares UK shops&#x27; prices for Pokémon booster boxes, with delivery included.", html)
        # Breadcrumbs: Games, the game, then this page.
        self.assertIn(f'<li><a href="{self.game.get_absolute_url()}">Pokémon</a></li>', html)
        blocks = []
        for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S):
            found = json.loads(block)
            blocks += found if isinstance(found, list) else [found]
        crumbs = next(block for block in blocks if block.get("@type") == "BreadcrumbList")
        self.assertEqual([item["name"] for item in crumbs["itemListElement"]], ["Pokémon", "Pokémon booster boxes"])
        self.assertTrue(any(block.get("@type") == "CollectionPage" for block in blocks))

    def test_the_line_under_the_heading_counts_the_kind_in_the_words_people_search(self):
        """The Search Console review, 3 Dec 2026: use the words people search naturally in the title, heading and
        intro."""
        html = self.page()
        self.assertIn("3 Pokémon booster boxes compared across 2 UK shops, 3 in stock now.", html)
        self.assertNotIn("3 sealed products compared", html)
        # The About paragraph at the foot counts them the same way.
        about = html[html.index("hub-about"):]
        self.assertIn("3 Pokémon booster boxes compared across 2 UK shops", about)

    def test_pokemon_tins_are_card_tins_on_their_page_and_the_address_stays(self):
        """The review: "pokemon card tin" has about 2,400 UK searches a month and found the tins page at about 15."""
        for n in range(3):
            tin = make_product(self.set, name=f"Prismatic Evolutions Tin {n}", slug=f"pe-tin-{n}",
                               product_type=Product.Type.TIN)
            make_listing(tin, self.harbour, price="25.00")
        self.assertEqual(type_pages.slug_for("pokemon", Product.Type.TIN), "tins")
        html = self.page("/games/pokemon/tins/")
        self.assertIn("<title>Pokémon card tins UK: compare delivered prices | RipRaptor</title>", html)
        self.assertIn('<h1 class="browse-head__title">Pokémon card tins</h1>', html)
        self.assertIn("3 Pokémon card tins compared across 1 UK shop", html)
        self.assertIn('<link rel="canonical" href="http://testserver/games/pokemon/tins/">', html)
        names = [item["name"] for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
                 for found in [json.loads(block)] for item in (found if isinstance(found, list) else [found])
                 if item.get("@type") == "BreadcrumbList" for item in item["itemListElement"]]
        self.assertEqual(names, ["Pokémon", "Pokémon card tins"])
        # Another game's tins keep their plain words.
        self.assertEqual(type_pages.search_words("one-piece", Product.Type.TIN), "tins")

    def test_the_games_page_links_each_kind_it_names_to_the_kinds_page(self):
        """The review: link the kinds' pages from the game's page, in words that say what they are."""
        html = self.page(self.game.get_absolute_url())
        about = html[html.index("hub-about"):]
        about = about[:about.index("</p>")]
        self.assertIn('<a href="/games/pokemon/booster-boxes/">booster boxes</a>', about)
        self.assertIn('<a href="/games/pokemon/elite-trainer-boxes/">ETBs</a>', about)
        self.assertNotIn("\x00", about)

    def test_the_games_list_of_one_kind_moves_to_the_kinds_page_for_good(self):
        # The owner, 12 Dec 2026: "Redirect the old ?type= address to the clean one with a 301".
        response = self.client.get(self.game.get_absolute_url(), {"type": "booster_box"})
        self.assertEqual((response.status_code, response["Location"]), (301, "/games/pokemon/booster-boxes/"))
        self.assertIn('<link rel="canonical" href="http://testserver/games/pokemon/booster-boxes/">', self.page())
        # The game's own page keeps its own; a set chosen with the kind moves to the set's page of the kind.
        self.assertIn('<link rel="canonical" href="http://testserver/games/pokemon/">', self.page(self.game.get_absolute_url()))
        response = self.client.get(self.game.get_absolute_url(), {"type": "booster_box", "set": self.set.slug})
        self.assertEqual(response["Location"], f"{self.set.get_absolute_url()}booster-boxes/")

    def test_addresses_are_the_kind_in_the_games_own_words(self):
        self.assertEqual(type_pages.slug_for("pokemon", Product.Type.ELITE_TRAINER_BOX), "elite-trainer-boxes")
        self.assertEqual(type_pages.slug_for("magic-the-gathering", Product.Type.DECK), "commander-decks")
        self.assertEqual(type_pages.slug_for("cardfight-vanguard", Product.Type.BOOSTER_PACK), "booster-packs")
        self.assertEqual(type_pages.slug_for("pokemon", Product.Type.OTHER), "")
        self.assertEqual(type_pages.code_for("pokemon", "elite-trainer-boxes"), Product.Type.ELITE_TRAINER_BOX)
        self.assertIsNone(type_pages.code_for("pokemon", "nothing-like-it"))
        self.assertIn("<h1 class=\"browse-head__title\">Pokémon ETBs</h1>", self.page("/games/pokemon/elite-trainer-boxes/"))

    def test_a_kind_with_nothing_or_an_unknown_address_is_not_found_and_a_set_of_the_same_name_wins(self):
        self.assertEqual(self.client.get("/games/pokemon/tins/").status_code, 404)
        self.assertEqual(self.client.get("/games/pokemon/nothing-like-it/").status_code, 404)
        self.assertEqual(self.client.get("/games/no-such-game/booster-boxes/").status_code, 404)
        clash = make_set(self.game, name="Booster Boxes", slug="booster-boxes")
        make_product(clash, name="Booster Boxes Collection", slug="clash-collection",
                     product_type=Product.Type.COLLECTION_BOX)
        self.assertIn("<h1 class=\"browse-head__title\">Booster Boxes</h1>", self.page())

    def test_nothing_in_stock_says_no_cheapest(self):
        Listing.objects.filter(product__product_type=Product.Type.BOOSTER_BOX).update(
            availability=Listing.Availability.OUT_OF_STOCK)
        html = self.page()
        self.assertIn("<title>Pokémon booster boxes: UK prices and pre-orders | RipRaptor</title>", html)
        self.assertNotIn("Cheapest Pokémon booster boxes", html)

    def test_a_long_title_takes_the_short_form(self):
        long_game = make_game(name="Cardfight!! Vanguard overDress Special Edition", slug="cardfight-vanguard")
        product_set = make_set(long_game, name="Long Set", slug="long-set")
        box = make_product(product_set, name="Long Set Booster Box", slug="long-box", product_type=Product.Type.BOOSTER_BOX)
        make_listing(box, self.harbour, price="80.00")
        html = self.page("/games/cardfight-vanguard/booster-boxes/")
        title = re.search(r"<title>([^<]+)</title>", html).group(1)
        self.assertTrue(title.startswith(f"{long_game.display_short} booster boxes: UK prices"), title)

    def test_the_sitemap_lists_each_kind_with_enough_products(self):
        xml = self.client.get("/sitemap.xml").content.decode()
        self.assertIn("/games/pokemon/booster-boxes/</loc>", xml)
        # One ETB: its kind's page is not offered. (The ETB's own page, under that kind's address, is.)
        self.assertNotIn("/games/pokemon/elite-trainer-boxes/</loc>", xml)

    def test_no_em_dashes_or_exclamation_marks(self):
        html = self.page()
        visible = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", "", html.split("<body", 1)[1], flags=re.S)
        self.assertNotIn("—", visible)
        self.assertNotIn("!", (visible).replace(OWNERS_SLOGAN, ""))   # the slogan under the logo is his
