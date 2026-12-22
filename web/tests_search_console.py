"""The owner's Search Console plan of 10 Dec 2026, for the parts the site's code does: old addresses sent on to a live
page (web/old_addresses.py), every internal link on the hub and kind pages answering, the kinds' own addresses in the
type tiles instead of "?type=" (closed to search engines by robots.txt), the money kinds in every page's footer, and
lastmod on the games' and kinds' sitemap entries."""

import html as html_
import json
import re

from django.core.cache import cache

from catalogue.models import Game

from .tests_compact import CompactCase

HUB = "/games/pokemon/"
KINDS = ("/games/pokemon/booster-boxes/", "/games/pokemon/booster-packs/", "/games/pokemon/elite-trainer-boxes/")


def links(html):
    """The internal addresses a page links to (href only: forms post elsewhere)."""
    found = set()
    for href in re.findall(r'<a\b[^>]*\bhref="([^"]+)"', html):
        href = href.replace("&amp;", "&")
        if href.startswith("/") and not href.startswith(("//", "/go/", "/static/", "/media/")):
            found.add(href.split("#")[0])
    return found


class InternalLinkTests(CompactCase):
    def test_every_internal_link_on_the_hub_and_kind_pages_answers(self):
        self.page("/")   # a list page keeps the games for the header's menu, as warm_pages does
        checked = set()
        for url in (HUB, *KINDS):
            for href in links(self.page(url)) - checked:
                checked.add(href)
                response = self.client.get(href)
                with self.subTest(page=url, link=href):
                    self.assertEqual(response.status_code, 200, f"{href} on {url}")
        self.assertTrue(any(href.startswith("/games/pokemon/booster-boxes/") and href.count("/") == 5 for href in checked))

    def test_every_product_link_on_every_kind_page_is_a_live_product_page(self):
        """The owner, 12 Dec 2026, of /games/pokemon/booster-boxes/: "some product links do not land on a product
        page ... Same check across the other category pages would be good". Every kind with a page, every game."""
        from catalogue.models import Product

        from . import type_pages

        self.page("/")
        kinds = Product.objects.active().exclude(product_type=Product.Type.OTHER).select_related("game")
        pages = {type_pages.url_for(product.game, product.product_type) for product in kinds}
        self.assertGreaterEqual(len(pages), 3)
        products = 0
        for url in sorted(pages):
            html = self.page(url)
            # The row of sets leads to each set's own page, never with "?type=" (closed by robots.txt): the owner,
            # 12 Dec 2026, of /games/pokemon/ascended-heroes/?type=booster_box on Pokémon's booster boxes page.
            with self.subTest(page=url, part="set row"):
                self.assertNotRegex(html, r'href="/games/[^"/]+/[^"/]+/\?type=')
            for href in links(html):
                parts = href.strip("/").split("/")
                if "?" in href or not (len(parts) == 4 and parts[0] == "games"):
                    continue   # not a product's own address
                products += 1
                response = self.client.get(href)
                with self.subTest(page=url, link=href):
                    self.assertEqual(response.status_code, 200, f"{href} on {url} answers {response.status_code}")
                    self.assertEqual(response.resolver_match.func.__name__, "product_detail", href)
        self.assertGreater(products, 0)

    def test_type_tiles_link_each_kinds_own_page_until_another_choice_is_made(self):
        html = self.page("/games/pokemon/booster-packs/")
        tiles = html[html.index("cx-types") if "cx-types" in html else 0:]
        self.assertIn('href="/games/pokemon/booster-boxes/"', tiles)
        self.assertIn('href="/games/pokemon/elite-trainer-boxes/"', tiles)
        self.assertNotIn('href="?type=booster_box"', html)
        # With In stock on, a tile keeps it after the kind's own page: never "?type=" (the owner, 12 Dec 2026).
        chosen = self.page("/games/pokemon/booster-packs/", in_stock="on")
        self.assertIn('href="/games/pokemon/booster-boxes/?in_stock=on"', chosen)
        self.assertNotIn("type=booster_box", chosen)

    def test_every_page_footer_links_the_money_kinds_in_the_words_people_search(self):
        self.page("/")
        html = self.page("/about/")
        for href, words in (("/games/pokemon/booster-boxes/", "Pokémon booster boxes"),
                            ("/games/pokemon/booster-packs/", "Pokémon booster packs"),
                            ("/games/pokemon/elite-trainer-boxes/", "Pokémon Elite Trainer Boxes"),
                            ("/games/pokemon/tins/", "Pokémon card tins")):
            self.assertIn(f'<a href="{href}">{words}</a>', html)


class SitemapDateTests(CompactCase):
    def test_games_and_kinds_carry_lastmod(self):
        # A kind's page is in the sitemap from type_pages.PAGE_LEAST products.
        self.item(self.older, "Surging Sparks Sleeved Booster Pack", "booster_pack", ["5.50"])
        cache.delete("sitemap:kind-changes:v1")
        xml = self.client.get("/sitemap.xml").content.decode()
        for path in (HUB, "/games/pokemon/booster-packs/"):
            entry = re.search(rf"<url><loc>[^<]*{re.escape(path)}</loc>(.*?)</url>", xml, re.S)
            self.assertIsNotNone(entry, path)
            self.assertIn("<lastmod>", entry.group(1), path)


class OldAddressTests(CompactCase):
    def gets(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 301, url)
        return response["Location"]

    def test_an_old_address_goes_to_the_product_its_words_name(self):
        self.assertEqual(self.gets("/products/pokemon-mega-evolution-delta-reign-booster-box/"), self.box.get_absolute_url())
        self.assertEqual(self.gets("/games/pokemon/booster-box/pokemon-tcg-mega-evolution-delta-reign-booster-box-uk/"),
                         self.box.get_absolute_url())

    def test_an_address_that_names_no_game_still_finds_its_product(self):
        self.assertEqual(self.gets("/products/surging-sparks-booster-pack-uk/"), self.sparks.get_absolute_url())

    def test_else_the_kind_it_names_then_the_game_then_the_games_page(self):
        # Each ends "#moved": the page then says, in one line, that it is only the closest page (old_addresses.MOVED).
        self.assertEqual(self.gets("/products/pokemon-shrouded-fable-booster-pack/"), "/games/pokemon/booster-packs/#moved")
        self.assertEqual(self.gets("/games/pokemon/booster-pack/no-such-pack/"), "/games/pokemon/booster-packs/#moved")
        self.assertEqual(self.gets("/products/pokemon-something-old/"), HUB + "#moved")
        self.assertEqual(self.gets("/products/cg-masters-sealed-display/"), "/games/#moved")
        # Never a page of another kind: a box address with no box of that name is not sent to the pack.
        self.assertNotEqual(self.gets("/products/pokemon-surging-sparks-booster-box/"), self.sparks.get_absolute_url())

    def test_a_removed_page_still_answers_gone_and_the_share_pictures_still_answer(self):
        from catalogue.models import RemovedProduct

        RemovedProduct.objects.create(slug="old-box", name="Old Box", game=Game.objects.get(slug="pokemon"))
        self.assertEqual(self.client.get("/products/old-box/").status_code, 410)
        self.assertEqual(self.client.get(f"/products/{self.box.slug}/story.png").status_code, 200)


class KindQuestionsTests(CompactCase):
    def test_a_kinds_page_answers_what_they_cost_from_live_prices(self):
        self.item(self.older, "Surging Sparks Booster Box", "booster_box", ["150.00"])
        page = self.page("/games/pokemon/booster-boxes/")
        text = html_.unescape(" ".join(re.sub(r"<[^>]+>", " ", page).split()))
        self.assertIn("Pokémon booster boxes: questions and answers", text)
        self.assertIn("How much do Pokémon booster boxes cost in the UK?", text)
        self.assertIn("Right now the cheapest in stock is Surging Sparks Booster Box at Harbour Games: £150.00 delivered", text)
        self.assertIn("Across the 2 Pokémon booster boxes in stock, delivered prices run from £150.00 to £180.00", text)
        self.assertIn("Which Pokémon booster boxes are in stock now?", text)
        # The same questions in its structured data.
        blocks = [json.loads(block) for block in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)]
        faqs = [item for block in blocks for item in (block if isinstance(block, list) else [block])
                if item.get("@type") == "FAQPage"]
        self.assertEqual(len(faqs), 1)
        self.assertIn("How much do Pokémon booster boxes cost in the UK?", [q["name"] for q in faqs[0]["mainEntity"]])

    def test_no_cost_question_with_nothing_in_stock_and_none_on_the_games_own_page(self):
        page = self.page("/games/pokemon/tins/")   # its one tin is a pre-order
        self.assertIn("card tins: questions and answers", html_.unescape(page))
        self.assertNotIn("How much do Pokémon card tins cost", html_.unescape(page))
        self.assertNotIn("browse.type.faq", page)
        self.assertNotIn("questions and answers</h2>", self.page("/games/pokemon/", sort="price"))


class OldAddressTwinTests(CompactCase):
    """The owner, 12 Dec 2026: "Both should land on the exact product where it still exists, and the closest category
    only where the product is gone" (web/old_addresses.py twin)."""

    def setUp(self):
        super().setUp()
        from catalogue.models import Product
        from catalogue.testing import make_game, make_product, make_set

        cache.clear()
        T = Product.Type
        pokemon = Game.objects.get(slug="pokemon")
        journey = make_set(pokemon, name="Journey Together", slug="journey-together", code="JTG")
        self.half = make_product(journey, name="Scarlet & Violet Journey Together Half Booster Box",
                                 product_type=T.BOOSTER_BOX)
        make_product(journey, name="Scarlet & Violet Journey Together Booster Box", product_type=T.BOOSTER_BOX)
        prismatic = make_set(pokemon, name="Prismatic Evolutions", slug="prismatic-evolutions", code="PRE")
        make_product(prismatic, name="Prismatic Evolutions Booster Bundle", product_type=T.BUNDLE)
        magic = make_game(name="Magic: The Gathering", slug="magic-the-gathering")
        fantasy = make_set(magic, name="Final Fantasy", slug="final-fantasy", code="FIN")
        self.pack = make_product(fantasy, name="Magic The Gathering Final Fantasy Play Booster Pack",
                                 product_type=T.BOOSTER_PACK)
        make_product(fantasy, name="Final Fantasy Play Booster Box", product_type=T.BOOSTER_BOX)
        make_product(fantasy, name="Final Fantasy Collector Booster Pack", product_type=T.BOOSTER_PACK)
        make_product(fantasy, name="Final Fantasy Play Booster Pack Japanese", product_type=T.BOOSTER_PACK)
        make_product(make_set(magic, name="Double Masters", slug="double-masters", code="2XM"),
                     name="Double Masters Booster Box", product_type=T.BOOSTER_BOX)
        dragon = make_game(name="Dragon Ball Super Card Game", slug="dragon-ball")
        masters = make_set(dragon, name="Masters", slug="masters", code="")
        for name in ("CG Masters Ultra Bout 5 Booster Box DBS-B32", "CG Masters Three Glorious Fighters Booster Box B30"):
            make_product(masters, name=name, product_type=T.BOOSTER_BOX)

    def gets(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 301, url)
        return response["Location"]

    def test_the_exact_product_under_a_longer_name(self):
        self.assertEqual(self.gets("/games/magic-the-gathering/booster-pack/final-fantasy-play-booster-pack/"),
                         self.pack.get_absolute_url())
        self.assertEqual(self.gets("/games/pokemon/booster-boxes/journey-together-half-booster-box/"),
                         self.half.get_absolute_url())

    def test_the_closest_kind_where_the_product_is_gone(self):
        # Prismatic Evolutions never had a booster box: Pokémon's booster boxes, not its bundle.
        self.assertEqual(self.gets("/games/pokemon/booster-boxes/prismatic-evolutions-booster-box/"),
                         "/games/pokemon/booster-boxes/#moved")
        # Dragon Ball's CG Masters boxes, none of them named: their kind's page, not the Games page or Magic's.
        self.assertEqual(self.gets("/products/cg-masters-sealed-display/"), "/games/dragon-ball/booster-boxes/#moved")

    def test_the_closest_page_says_so_in_one_line_only_when_asked(self):
        # The fix list, 15 Dec 2026: "bad product URL silently redirects category with no notice". The line is on
        # every page and shown by its address alone (:target), so it needs no script and no page built for it.
        html = self.client.get("/games/pokemon/booster-boxes/").content.decode()
        # Drawn by the stylesheet, never text in the page: every page said it was gone to anything that reads the HTML,
        # and Google crawled the category pages and left them out (22 Dec 2026).
        self.assertEqual(html.count('<p id="moved" class="section-note moved-note" data-note="That product&#x27;s page is '
                                    'no longer here. This is the closest page we have."></p>'), 1)
        self.assertNotIn("no longer here", re.sub(r"<[^>]+>", " ", html))
        self.assertLess(html.index('id="moved"'), html.index("<h1"))
        from pathlib import Path

        from django.conf import settings
        css = (Path(settings.BASE_DIR) / "web/static/css/site.css").read_text()
        self.assertIn(".moved-note { display: none;", css)
        self.assertIn(".moved-note::before { content: attr(data-note); }", css)
        self.assertIn(".moved-note:target { display: block; scroll-margin-top: 100vh; }", css)

    def test_a_removed_box_goes_to_the_one_still_listed(self):
        from catalogue.models import RemovedProduct

        pokemon = Game.objects.get(slug="pokemon")
        RemovedProduct.objects.create(slug="delta-reign-booster-box", name="Delta Reign Booster Box", game=pokemon)
        self.assertEqual(self.gets("/games/pokemon/booster-boxes/delta-reign-booster-box/"),
                         self.box.get_absolute_url())
        # Its half box is another product, so a removed half box with none listed has gone.
        RemovedProduct.objects.create(slug="delta-reign-half-booster-box", name="Delta Reign Half Booster Box",
                                      game=pokemon)
        self.assertEqual(self.client.get("/games/pokemon/booster-boxes/delta-reign-half-booster-box/").status_code, 410)
