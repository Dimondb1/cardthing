"""Pages ready before the tap: whole game and set pages kept in the cache and warmed, pages rendered ahead of a
tap in Chrome without miscounting visits, and taps that answer at once."""

import json
import re
from unittest import mock

from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from catalogue.models import DailyPageView, DailySearch
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import pagecache, warming

BROWSER = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/130.0 Mobile Safari/537.36"


def static_text(path):
    with open(finders.find(path), encoding="utf-8") as handle:
        return handle.read()


@override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=300)
class PageCacheTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.game = make_game()
        cls.product_set = make_set(cls.game)
        cls.product = make_product(cls.product_set)
        make_listing(cls.product, make_retailer())

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_the_second_visitor_is_served_the_page_the_first_one_built(self):
        url = self.game.get_absolute_url()
        first = self.client.get(url)
        self.assertEqual(first.status_code, 200)
        self.assertNotIn(pagecache.HEADER, first)
        with self.assertNumQueries(0):
            second = self.client.get(url)
        self.assertEqual(second[pagecache.HEADER], "cached")
        # The same page but for the script nonce, which is each response's own (ripraptor/csp.py).
        strip = lambda body: re.sub(rb'nonce="[A-Za-z0-9_-]+"', b"", body)   # noqa: E731
        self.assertEqual(strip(second.content), strip(first.content))
        self.assertEqual(second["Content-Type"], first["Content-Type"])
        # Each tab's list and each set of filters is its own page.
        self.assertNotIn(pagecache.HEADER, self.client.get(url + "?tab=out-of-stock"))
        self.assertNotIn(pagecache.HEADER, self.client.get(url + "?type=booster_box"))
        pane = self.client.get(url + "?tab=out-of-stock&pane=1")
        self.assertEqual(self.client.get(url + "?tab=out-of-stock&pane=1")["X-Robots-Tag"], pane["X-Robots-Tag"])

    def test_set_pages_are_kept_too_and_product_pages_never(self):
        for url, kept in ((self.product_set.get_absolute_url(), True), (self.product.get_absolute_url(), False)):
            with self.subTest(url):
                self.client.get(url)
                self.assertEqual(self.client.get(url).get(pagecache.HEADER) == "cached", kept)

    def test_a_visitor_on_a_cached_page_still_counts(self):
        url = self.game.get_absolute_url()
        for _ in range(2):
            self.client.get(url, HTTP_USER_AGENT=BROWSER)
        self.assertEqual(DailyPageView.objects.get(kind="game", key=self.game.slug).hits, 2)

    @override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=0)
    def test_nothing_is_kept_when_turned_off(self):
        url = self.game.get_absolute_url()
        self.client.get(url)
        self.assertNotIn(pagecache.HEADER, self.client.get(url))
        self.assertEqual(pagecache.game_paths([self.game]), [])
        self.assertNotIn(f"page:{url}", warming.missing())

    def test_each_games_list_of_every_product_and_of_each_kind_is_kept_warm(self):
        # Where a game's All products link, a desktop's type tiles and a search engine send people: built when asked,
        # Pokémon's took up to two thirds of a second each (a speed review, 19 Dec 2026).
        from catalogue.models import Product
        from web import type_pages

        shop = make_retailer("Kestrel Cards")
        for n in range(type_pages.PAGE_LEAST):
            make_listing(make_product(self.product_set, name=f"Booster Box {n}", slug=f"booster-box-{n}",
                                      product_type=Product.Type.BOOSTER_BOX), shop)
        kind_url = type_pages.url_for(self.game, Product.Type.BOOSTER_BOX)
        all_url = type_pages.all_url(self.game)
        self.assertEqual(pagecache.type_paths(), [all_url, kind_url])
        self.assertIn(f"page:{kind_url}", warming.missing())
        took = warming.warm_pages(only={f"page:{all_url}", f"page:{kind_url}"})
        self.assertIn(f"page: {kind_url}", took)
        self.assertTrue(pagecache.has(all_url))
        self.assertTrue(pagecache.has(kind_url))
        self.assertNotIn(f"page:{kind_url}", warming.missing())
        host, scheme = pagecache.warm_host()
        with self.assertNumQueries(0):
            page = self.client.get(kind_url, HTTP_HOST=host, secure=scheme == "https")
        self.assertEqual(page[pagecache.HEADER], "cached")

    def test_a_page_kept_by_one_version_of_the_static_files_is_never_served_by_another(self):
        # A page names the stylesheet of the version that built it. On 20 Dec 2026 the web server was still the old
        # version while pages kept by the new code named the new stylesheet, which it could not send, and they showed
        # with no styles at all (the owner, of the Christmas gift tiles in the app: "help quick need this sorted").
        url = self.game.get_absolute_url()
        self.client.get(url)
        self.assertEqual(self.client.get(url)[pagecache.HEADER], "cached")
        self.assertEqual(pagecache.static_version(), "/static/css/site.css")
        with mock.patch.object(pagecache, "static_version", return_value="/static/css/site.0123456789ab.css"):
            self.assertNotIn(pagecache.HEADER, self.client.get(url))   # built again, by this version
            self.assertEqual(self.client.get(url)[pagecache.HEADER], "cached")
        self.assertEqual(self.client.get(url)[pagecache.HEADER], "cached")   # the other version's copy, still its own

    def test_the_owners_change_forgets_every_kept_page(self):
        from web import listcache

        url = self.game.get_absolute_url()
        self.client.get(url)
        self.assertEqual(self.client.get(url)[pagecache.HEADER], "cached")
        listcache.mark_stale(force=True, hard=True)
        self.assertNotIn(pagecache.HEADER, self.client.get(url))
        self.assertEqual(self.client.get(url)[pagecache.HEADER], "cached")

    def test_a_run_of_the_owners_edits_forgets_the_kept_pages_once(self):
        """Server health, 29 Dec 2026: duplicates merged one after another in Admin, the home page at 6,849 ms."""
        from django.test import override_settings

        from web import listcache

        url = self.game.get_absolute_url()
        with override_settings(RIPRAPTOR_HARD_CLEAR_SECONDS=300):
            listcache.mark_stale(hard=True, now=1000.0)
            first = listcache.state(None).marks()["hard_at"]
            self.client.get(url)
            self.assertEqual(self.client.get(url)[pagecache.HEADER], "cached")
            listcache.mark_stale(hard=True, now=1100.0)                       # a second edit, 100 seconds on
            self.assertEqual(self.client.get(url)[pagecache.HEADER], "cached")   # still kept for visitors
            marks = listcache.state(None).marks()
            self.assertEqual(marks["hard_at"], first)
            self.assertEqual(marks["forced_at"], 1100.0)                       # and the jobs are asked to build it again
            listcache.mark_stale(hard=True, now=1400.0)                       # five minutes after the first
            self.assertNotIn(pagecache.HEADER, self.client.get(url))

    def test_warming_builds_each_games_page_once(self):
        path = self.game.get_absolute_url()
        self.assertIn(f"page:{path}", warming.missing())
        self.assertIn(f"page:{path}", warming.due())
        took = warming.warm_pages()
        self.assertIn(f"page: {path}", took)
        self.assertTrue(pagecache.has(path))
        self.assertNotIn(f"page:{path}", warming.missing())
        self.assertNotIn(f"page:{path}", warming.due())
        self.assertNotIn(f"page: {path}", warming.warm_pages())   # kept: not built again
        self.assertIn(f"page: {path}", warming.warm_pages(fresh=True))
        host, scheme = pagecache.warm_host()   # kept for the site's own address (pagecache.keepable)
        with self.assertNumQueries(0):
            page = self.client.get(path, HTTP_HOST=host, secure=scheme == "https")
        self.assertEqual(page[pagecache.HEADER], "cached")
        # Built for the site's own address, so its links are the site's, and marked as the game page.
        from django.conf import settings

        html = page.content.decode()
        self.assertIn(f'<link rel="canonical" href="{settings.RIPRAPTOR_SITE_URL}/games/pokemon/">', html)
        self.assertIn('data-page="game"', html)
        self.assertNotIn("testserver:", html)


class AheadOfATapTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.game = make_game()
        cls.product = make_product(make_set(cls.game))
        make_listing(cls.product, make_retailer())

    def test_public_pages_say_which_pages_may_be_rendered_ahead(self):
        html = self.client.get(reverse("web:home")).content.decode()
        self.assertRegex(html, r'<script nonce="[A-Za-z0-9_-]+" type="speculationrules">')
        rules = json.loads(re.split(r'<script nonce="[^"]+" type="speculationrules">', html)[1].split("</script>")[0])
        rule = rules["prerender"][0]
        self.assertEqual(rule["eagerness"], "moderate")
        self.assertEqual(rule["where"]["and"][0], {"href_matches": "/*"})
        excluded = rule["where"]["and"][1]["not"]["href_matches"]
        for path in ("/go/*", "/admin/*", "/search/*", "/swipe/*", "/watchlist/*", "/alerts/*", "/contact/*",
                     "/refer/*", "/r/*", "/feeds/*", "/api/*", "/dashboard/*"):
            self.assertIn(path, excluded)

    def test_a_private_page_has_none(self):
        from inbox.models import Conversation

        thread = Conversation.objects.create()
        self.assertNotIn("speculationrules", self.client.get(thread.get_absolute_url()).content.decode())

    def test_a_page_fetched_ahead_is_not_a_view_until_it_is_shown(self):
        url = self.game.get_absolute_url()
        self.client.get(url, HTTP_USER_AGENT=BROWSER, HTTP_SEC_PURPOSE="prefetch;prerender")
        self.client.get(url + "?tab=out-of-stock&pane=1", HTTP_USER_AGENT=BROWSER)
        self.assertFalse(DailyPageView.objects.filter(kind="game").exists())
        note = reverse("web:note_api")
        self.assertEqual(self.client.get(note + f"?what=view&path={url}", HTTP_USER_AGENT=BROWSER).status_code, 204)
        self.assertEqual(DailyPageView.objects.get(kind="game", key=self.game.slug).hits, 1)
        self.client.get(note + f"?what=view&path={self.product.get_absolute_url()}", HTTP_USER_AGENT=BROWSER)
        self.assertEqual(DailyPageView.objects.get(kind="product", key=self.product.slug).hits, 1)
        # Not a robot's, not a path that is no page, and not a note sent ahead of a tap itself.
        self.client.get(note + f"?what=view&path={url}", HTTP_USER_AGENT="Googlebot/2.1")
        self.client.get(note + "?what=view&path=/no/such/page/", HTTP_USER_AGENT=BROWSER)
        self.client.get(note + "?what=view&path=/admin/", HTTP_USER_AGENT=BROWSER)
        self.client.get(note + f"?what=view&path={url}", HTTP_USER_AGENT=BROWSER, HTTP_SEC_PURPOSE="prefetch")
        self.assertEqual(DailyPageView.objects.get(kind="game", key=self.game.slug).hits, 1)
        # The product's view, the game's, and the shop the product's page led with when it was shown (Shop performance).
        self.assertEqual(DailyPageView.objects.exclude(kind="lead").count(), 2)
        self.assertLessEqual(DailyPageView.objects.filter(kind="lead").count(), 1)

    def test_a_search_fetched_ahead_is_not_recorded(self):
        ahead = self.client.get(reverse("web:search") + "?q=box", HTTP_USER_AGENT=BROWSER, HTTP_SEC_PURPOSE="prefetch")
        self.assertEqual(ahead.context["search_note"], "")   # no token to send back
        self.assertFalse(DailySearch.objects.exists())
        shown = self.client.get(reverse("web:search") + "?q=box", HTTP_USER_AGENT=BROWSER)
        self.assertFalse(DailySearch.objects.exists())      # counted once its page reports it was shown
        self.client.get(reverse("web:note_api"), {"what": "here", "path": "/search/",
                                                  "search": shown.context["search_note"]}, HTTP_USER_AGENT=BROWSER)
        self.assertTrue(DailySearch.objects.exists())

    def test_the_scripts_wait_until_the_page_is_shown(self):
        site = static_text("js/site.js")
        self.assertIn('document.prerendering || (entry && entry.deliveryType === "navigational-prefetch")', site)
        # A page shown after rendering ahead reports in as a view, so it is counted then (what=view); any other as here.
        self.assertIn('const what = ahead ? "view" : "here";', site)
        self.assertIn("what=${what}&path=", site)
        self.assertIn('document.addEventListener("prerenderingchange", report, { once: true })', site)
        for path, name in (("js/history.js", "remember"), ("js/install.js", "offer")):
            script = static_text(path)
            self.assertIn(f'if (document.prerendering) document.addEventListener("prerenderingchange", {name}, {{ once: true }});', script)
            self.assertIn(f"else {name}();", script)


class TapTests(TestCase):
    def test_lists_do_not_fade_their_cards_in(self):
        site = static_text("js/site.js")
        self.assertIn('document.querySelectorAll(".saving, .drop, .trending__item")', site)
        self.assertNotIn(".card,", site[site.index("One-time reveals"):site.index("One-time reveals") + 400])

    def test_a_tap_answers_at_once(self):
        self.assertIn("a, button, summary, select, input, label { touch-action: manipulation; }", static_text("css/site.css"))
