"""A tap on a Christmas gift tile, and the switches on the list it opens. The owner, 4 Dec 2026, with a video of a tap
on Under £10: "When I tap a button it slow to react and the switches go funny".

Slow: a tile opens the list page (web.views.search), which, unlike a game's page, was built afresh for every tap,
every product on the site sorted best value first for 24 rows: three and a half seconds on the live site. A gift list
is the same for everyone, so it is now kept whole in the page cache and the home page's are built before a tap.

Funny: in the compact look each switch shares its row with a Show results button kept for phones without script, and
until site.js hid the buttons the switches' labels were drawn over them."""

import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from catalogue.models import Product, SiteLook
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import gifts, pagecache, seasons, warming

SITE = {"ALLOWED_HOSTS": ["ripraptor.com", "testserver"], "RIPRAPTOR_SITE_URL": "https://ripraptor.com",
        "RIPRAPTOR_PAGE_CACHE_SECONDS": 300}
CHRISTMAS, JANUARY = date(2026, 12, 5), date(2027, 1, 9)
CSS = (Path(settings.BASE_DIR) / "web" / "static" / "css" / "site.css").read_text(encoding="utf-8")


def on_day(day):
    return mock.patch("web.seasons.timezone.localdate", return_value=day)


@override_settings(**SITE)
class GiftListCacheTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        row = SiteLook.load()
        row.feed_home, row.compact = False, True   # the look the live site is in
        row.save()
        game = make_game()
        base = make_set(game)
        shop = make_retailer("Harbour Games")
        for name, kind, price in (("Journey Together Booster Pack", "booster_pack", "4.25"),
                                  ("Surging Sparks Booster Box", "booster_box", "100.00")):
            make_listing(make_product(base, name=name, product_type=kind), shop, price=price)
        self.game = game
        self.under_10 = gifts.url(gifts.get("under-10"))

    def get(self, url):
        return self.client.get(url, HTTP_HOST="ripraptor.com", secure=True)

    def test_a_gift_list_is_kept_whole_and_served_from_the_cache(self):
        self.assertEqual(self.under_10, "/search/?gift=under-10&in_stock=on&sort=fair")
        first = self.get(self.under_10)
        self.assertEqual(first.status_code, 200)
        self.assertNotIn(pagecache.HEADER, first)
        again = self.get(self.under_10)
        self.assertEqual(again[pagecache.HEADER], "cached")
        self.assertIn("Journey Together Booster Pack", again.content.decode())
        self.assertNotIn("Surging Sparks Booster Box", again.content.decode())
        # Each switch flicked on it is its own address, kept the same way.
        flicked = f"{self.under_10}&great=on"
        self.get(flicked)
        self.assertEqual(self.get(flicked)[pagecache.HEADER], "cached")

    def test_what_rip_heard_or_was_asked_is_never_kept(self):
        for url in (f"{self.under_10}&said=packs", f"{self.under_10}&asked=packs+for+my+son"):
            with self.subTest(url=url):
                self.get(url)
                self.assertNotIn(pagecache.HEADER, self.get(url))

    def test_words_searched_and_a_type_on_its_own_are_kept_like_a_gift_list(self):
        # Since 21 Dec 2026 (views.search_kept): until then only a gift list's page was kept, and every search was
        # built for its visitor, a third of the website's time on the owner's server log of that day.
        self.assertIsNone(gifts.get("nonsense"))
        for url in ("/search/?q=journey", "/search/?q=journey&gift=under-10", "/search/?type=booster_pack",
                    "/search/?gift=nonsense"):
            with self.subTest(url=url):
                self.assertNotIn(pagecache.HEADER, self.get(url))
                self.assertEqual(self.get(url)[pagecache.HEADER], "cached")

    def test_the_home_pages_tiles_are_built_before_a_tap_while_christmas_shows(self):
        with on_day(CHRISTMAS):
            seasons.remember()
            paths = pagecache.gift_paths()
            self.assertIn(self.under_10, paths)
            self.assertTrue(all(path.startswith("/search/?gift=") and "game=" not in path for path in paths))
            # Only the lists with something in stock have a tile, and only those are built.
            self.assertEqual(paths, [gifts.url(gift) for _tab, listed in seasons.gift_tabs() for gift in listed])
            self.assertIn(f"page:{self.under_10}", warming.missing())
            warming.warm_pages()
            self.assertTrue(all(pagecache.has(path) for path in paths))
            self.assertNotIn(f"page:{self.under_10}", warming.missing())
            self.assertEqual(self.get(self.under_10)[pagecache.HEADER], "cached")
            # The tiles on the home page open exactly the addresses kept.
            home = self.get(reverse("web:home")).content.decode()
            self.assertIn('href="/search/?gift=under-10&amp;in_stock=on&amp;sort=fair"', home)
        with on_day(JANUARY):
            seasons.remember()
            self.assertEqual(pagecache.gift_paths(), [])
        with override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=0), on_day(CHRISTMAS):
            seasons.remember()
            self.assertEqual(pagecache.gift_paths(), [])

    def test_a_games_tiles_open_its_own_list_kept_once_opened(self):
        url = gifts.url(gifts.get("under-10"), self.game)
        self.assertEqual(url, "/search/?game=pokemon&gift=under-10&in_stock=on&sort=fair")
        self.get(url)
        self.assertEqual(self.get(url)[pagecache.HEADER], "cached")


class SwitchesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        row = SiteLook.load()
        row.feed_home, row.compact = False, True
        row.save()
        make_listing(make_product(make_set(make_game()), name="Journey Together Booster Pack",
                                  product_type=Product.Type.BOOSTER_PACK), make_retailer("Harbour Games"),
                     price=str(Decimal("4.25")))

    def test_the_show_buttons_are_never_drawn_where_script_runs_and_stay_for_phones_without_it(self):
        html = self.client.get("/search/?gift=under-10&in_stock=on&sort=fair").content.decode()
        head = html[:html.index("</head>")]
        # Marked before the first paint, in the head, before any style or script below it can draw the page.
        self.assertRegex(head, r'<script nonce="[^"]+">document\.documentElement\.classList\.add\("has-js"\);</script>')
        self.assertLess(head.index('classList.add("has-js")'), head.index("css/site.css"))
        # The buttons are still on the page for a phone without script, each beside its switch.
        tools = html[html.index('<div class="cx-tools">'):]
        self.assertEqual(len(re.findall(r'<button class="button button--quiet button--small" type="submit" '
                                        r'data-autosubmit-hide>Show results</button>', tools[:tools.index("</div>")])), 3)
        self.assertIn(".has-js [data-autosubmit-hide] { display: none; }", CSS)
        # Without script each form is one part of the row, its button under its switch, not a part of its own.
        self.assertIn("html:not(.has-js) .cx-tools > form { display: grid;", CSS)
