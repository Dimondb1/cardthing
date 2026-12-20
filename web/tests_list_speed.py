"""Lists that answer at once (the owner, 20 Dec 2026, with two phone screenshots of the type bubbles and switches above
a list: "Sliders take too long to respond and maybe the results should show that they are responding/loading somehow
until its search is complete. Can filters react quicker? Could types somehow show the count of product types inside
these bubbles"), then picking every option offered:

- a bar along the top of the screen while a list loads in place, and the list plainly faded (static/js/browse.js);
- lighter loads: browse.js asks for the list's parts alone (web/browse_part.py);
- each type bubble says how many of its kind the list holds, and shows one of them (views.kinds_in).
"""

from datetime import date
from pathlib import Path

from django.core.cache import cache
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from catalogue.models import Listing, Product, SiteLook
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import browse_part, look, views

STATIC = Path(__file__).resolve().parent / "static"
SEARCH = reverse("web:search")


def tile(html, label):
    """The type bubble named ``label`` on a list page."""
    at = html.index(f'<span class="feed-tile__label">{label}</span>')
    return html[html.rindex("<li", 0, at):html.index("</li>", at)]


class ShopCase(TestCase):
    """A Pokémon set's packs and box, an ETB of another set, and a Magic box cheaper than the Pokémon one, so the site's
    own picture for Booster boxes over every game is the Magic box."""

    @classmethod
    def setUpTestData(cls):
        shop, other = make_retailer("Harbour Games"), make_retailer("Kestrel Cards")
        pokemon, magic = make_game(), make_game("Magic: The Gathering", "magic-the-gathering", search_aliases="mtg")
        tides = make_set(pokemon, name="Tidal Echoes", slug="tidal-echoes", code="TEC")
        storms = make_set(pokemon, name="Storm Crown", slug="storm-crown", code="STC")
        forge = make_set(magic, name="Iron Forge", slug="iron-forge", code="IFG")

        def item(product_set, name, kind, price, picture=True, stocked=True, released=None, shops=(shop,)):
            product = make_product(product_set, name=name, product_type=kind, release_date=released,
                                   image_url=f"https://img.example/{name.lower().replace(' ', '-')}.jpg" if picture else "")
            for one in shops:
                make_listing(product, one, price=price, availability=Listing.Availability.IN_STOCK if stocked
                             else Listing.Availability.OUT_OF_STOCK)
            return product

        cls.pack = item(tides, "Tidal Echoes Booster Pack", "booster_pack", "4.50", released=date(2026, 11, 1))
        cls.blister = item(tides, "Tidal Echoes Blister Pack", "booster_pack", "5.50", picture=False)
        cls.sleeved = item(tides, "Tidal Echoes Sleeved Booster Pack", "booster_pack", "4.99", stocked=False)
        cls.box = item(tides, "Tidal Echoes Booster Box", "booster_box", "120.00", shops=(shop, other))
        cls.etb = item(storms, "Storm Crown Elite Trainer Box", "elite_trainer_box", "49.99", shops=(shop, other))
        cls.magic_box = item(forge, "Iron Forge Play Booster Box", "booster_box", "99.00", shops=(shop, other))

    def setUp(self):
        SiteLook.objects.update_or_create(pk=1, defaults={"compact": True, "feed_home": False})
        cache.clear()
        look.remember()
        self.addCleanup(cache.clear)

    def page(self, path=SEARCH, **query):
        response = self.client.get(path, query)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()


class LoadingBarTests(TestCase):
    def test_the_loader_runs_a_bar_while_a_list_comes_and_fills_it_as_it_lands(self):
        script = (STATIC / "js/browse.js").read_text()
        self.assertIn('bar.className = "list-progress";', script)
        self.assertIn('bar.setAttribute("aria-hidden", "true");', script)
        self.assertIn('root.setAttribute("aria-busy", "true");\n    started();', script)
        self.assertIn("if (!leaving) stopped(true);", script)   # a full load keeps it going
        self.assertIn("if (reduce.matches) {\n      reach(1);", script)   # still, full width, under reduced motion
        self.assertIn('bar.style.setProperty("--list-done", String(value));', script)

    def test_the_bar_moves_only_by_transform_and_opacity_on_the_motion_tokens(self):
        css = (STATIC / "css/site.css").read_text()
        rule = css[css.index(".list-progress {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("transform: scaleX(var(--list-done, 0));", rule)
        self.assertIn("transition: transform var(--motion-slow) var(--ease-out), opacity var(--motion-normal) "
                      "var(--ease-standard);", rule)
        self.assertIn("height: var(--list-progress);", rule)
        self.assertIn("background: var(--color-brand);", rule)
        self.assertIn("--list-progress: 0.1875rem;", (STATIC / "css/tokens.css").read_text())


class LighterLoadTests(ShopCase):
    def test_the_loader_asks_for_the_lists_parts_alone(self):
        self.assertIn('headers: { "X-Browse-Part": "list" }', (STATIC / "js/browse.js").read_text())

    def test_a_list_page_answers_with_its_title_dock_and_list_alone(self):
        full = self.client.get(SEARCH, {"q": "tidal echoes"})
        part = self.client.get(SEARCH, {"q": "tidal echoes"}, HTTP_X_BROWSE_PART="list")
        self.assertEqual(part.status_code, 200)
        html = part.content.decode()
        self.assertTrue(html.startswith("<!doctype html><title>"))
        self.assertIn("<div data-browse>", html)
        self.assertIn('<div class="feed-dock', html)
        self.assertIn(self.pack.name, html)
        self.assertNotIn("<footer", html)
        self.assertNotIn("<header", html)
        self.assertLess(len(part.content), len(full.content) * 0.7)
        # The same address, both ways: no cache hands one for the other.
        self.assertIn("X-Browse-Part", part["Vary"])
        self.assertIn("X-Browse-Part", full["Vary"])

    def test_a_kept_list_is_cut_too_and_kept_whole(self):
        from web import gifts

        url = gifts.url(gifts.get("under-10"))
        first = self.client.get(url).content.decode()   # kept by the page cache
        part = self.client.get(url, HTTP_X_BROWSE_PART="list").content.decode()
        again = self.client.get(url).content.decode()
        self.assertIn("<footer", first)
        self.assertNotIn("<footer", part)
        self.assertIn("<div data-browse>", part)
        self.assertIn("<footer", again)

    def test_a_page_with_no_list_goes_as_it_is(self):
        response = self.client.get(self.pack.get_absolute_url(), HTTP_X_BROWSE_PART="list")
        self.assertEqual(response.status_code, 200)
        self.assertIn("<footer", response.content.decode())
        self.assertNotIn("X-Browse-Part", response.get("Vary", ""))

    def test_the_parts_are_cut_in_the_order_the_loader_finds_them(self):
        page = ("<html><head><title>Deals</title></head><body><header>x</header><!--rr-dock--><div class=\"feed-dock\">"
                "games</div><!--/rr-dock--><main><!--rr-browse--><div data-browse>list</div><!--/rr-browse-->"
                "<!--rr-also--><section id=\"bf-figures\" data-browse-also>figures</section><!--/rr-also--></main>"
                "<footer>y</footer></body></html>")
        self.assertEqual(browse_part.part_of(page),
                         "<!doctype html><title>Deals</title><!--rr-dock--><div class=\"feed-dock\">games</div>"
                         "<!--/rr-dock--><!--rr-browse--><div data-browse>list</div><!--/rr-browse--><!--rr-also-->"
                         "<section id=\"bf-figures\" data-browse-also>figures</section><!--/rr-also-->")
        self.assertIsNone(browse_part.part_of("<html><title>A product</title><main>no list</main></html>"))

    def test_black_fridays_figures_come_with_its_list(self):
        html = self.client.get("/black-friday/", HTTP_X_BROWSE_PART="list").content.decode()
        self.assertIn("<div data-browse>", html)
        self.assertIn('id="bf-figures"', html)


class TypeBubbleTests(ShopCase):
    def test_each_bubble_says_how_many_of_its_kind_the_list_holds(self):
        html = self.page(q="tidal echoes")
        self.assertIn('<span class="feed-tile__count">3</span>', tile(html, "Booster packs"))
        self.assertIn('<span class="feed-tile__count">1</span>', tile(html, "Booster boxes"))
        self.assertIn('<span class="feed-tile__count">4</span>', tile(html, "All"))
        # A kind the list holds none of stays in its place, faded.
        etbs = tile(html, "ETBs")
        self.assertIn('<span class="feed-tile__count">0</span>', etbs)
        self.assertTrue(etbs.startswith('<li class="feed-tile feed-tile--none">'))

    def test_the_counts_follow_the_switches(self):
        html = self.page(q="tidal echoes", in_stock="on")
        self.assertIn('<span class="feed-tile__count">2</span>', tile(html, "Booster packs"))   # one is sold out
        self.assertIn('<span class="feed-tile__count">3</span>', tile(html, "All"))
        self.assertIn('class="browse-head__count" role="status">3 products', html)

    def test_the_list_count_and_the_chosen_bubble_agree(self):
        html = self.page(q="tidal echoes", type="booster_pack")
        self.assertIn('<span class="feed-tile__count">3</span>', tile(html, "Booster packs"))
        self.assertIn('class="browse-head__count" role="status">3 products', html)
        # The other kinds still count what a tap on them would show.
        self.assertIn('<span class="feed-tile__count">1</span>', tile(html, "Booster boxes"))

    def test_a_bubble_shows_one_of_the_lists_own_products(self):
        boxes = tile(self.page(q="tidal echoes"), "Booster boxes")
        self.assertIn(f'alt="{self.box.name}"', boxes)
        self.assertNotIn(f'alt="{self.magic_box.name}"', boxes)
        # The newest with a picture first.
        self.assertIn(f'alt="{self.pack.name}"', tile(self.page(q="tidal echoes"), "Booster packs"))

    def test_counting_costs_no_more_queries_than_the_list_count_it_replaces(self):
        def queries():
            self.page(q="tidal echoes")   # the page's cached parts warm
            with CaptureQueriesContext(connection) as captured:
                self.page(q="tidal echoes")
            # Read at once: the next request empties the log the context reads from.
            return [query["sql"] for query in captured.captured_queries]

        counted = queries()
        SiteLook.objects.update_or_create(pk=1, defaults={"compact": False, "feed_home": False})
        cache.clear()
        look.remember()
        plain = queries()
        windows = [sql for sql in counted if "ROW_NUMBER() OVER" in sql]
        self.assertEqual(len(windows), 1)
        self.assertFalse(any("ROW_NUMBER() OVER" in sql for sql in plain))
        # The list's own count is the window's: no count of the list besides the quick filters' own.
        bare_counts = [sql for sql in counted if sql.startswith('SELECT COUNT(*) AS "__count" FROM "catalogue_product" '
                                                                'WHERE "catalogue_product"."id" IN')]
        self.assertEqual(bare_counts, [])

    def test_kinds_in_counts_and_pictures_in_one_query(self):
        with self.assertNumQueries(1):
            held = views.kinds_in(Product.objects.active().with_prices().filter(product_set__slug="tidal-echoes"))
        self.assertEqual(held.counts, {"booster_pack": 3, "booster_box": 1})
        self.assertEqual((held.count(), held.count("booster_pack"), held.count("tin")), (4, 3, 0))
        self.assertEqual(held.pictures["booster_pack"], self.pack)   # the newest with a picture


class SwitchesCarrySeveralGamesTests(ShopCase):
    def test_every_switch_keeps_the_games_asked_for(self):
        html = self.page(type="booster_box", games="pokemon,magic-the-gathering")
        tools = html[html.index('<div class="cx-tools">'):]
        tools = tools[:tools.index('<div class="cx-view"')]
        self.assertEqual(tools.count('<input type="hidden" name="games" value="pokemon,magic-the-gathering">'), 3)
