"""Which pages are kept whole, for how long, and what each tells the browser (web/pagecache.py). A test of the
site (15 Dec 2026): "TTFB measured 0.72 to 0.80 seconds homepage, deals, search ... Cache public pages safely,
prices still fresh, explain cache strategy."""

from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings

from catalogue.models import SiteLook, WeeklyWrap
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import pagecache, warming

SITE = {"ALLOWED_HOSTS": ["ripraptor.com", "testserver"], "RIPRAPTOR_SITE_URL": "https://ripraptor.com"}
KEPT = {"RIPRAPTOR_PAGE_CACHE_SECONDS": 600, **SITE}
MINUTE = "private, max-age=60"


@override_settings(**KEPT)
class PageKeepingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        row = SiteLook.load()
        row.feed_home, row.compact = False, True   # the look the live site is in
        row.save()
        self.game = make_game()
        base = make_set(self.game)
        shop, other = make_retailer("Harbour Games"), make_retailer("Quay Cards")
        self.product = make_product(base, name="Surging Sparks Booster Box", product_type="booster_box")
        make_listing(self.product, shop, price="100.00")
        make_listing(self.product, other, price="120.00")
        WeeklyWrap.objects.create(published_on=date(2026, 12, 13), facts={"counts": {}})

    def get(self, url, data=None, **extra):
        return self.client.get(url, data, HTTP_HOST="ripraptor.com", secure=True, **extra)

    def test_the_pages_that_are_the_same_for_everyone_are_kept_and_say_a_minute(self):
        for url in ("/", "/deals/", "/games/", "/drops/", "/drops/?show=out", "/weekly/", "/weekly/2026-12-13/",
                    self.game.get_absolute_url()):
            with self.subTest(url=url):
                first = self.get(url)
                self.assertEqual(first.status_code, 200)
                self.assertNotIn(pagecache.HEADER, first)
                self.assertEqual(first["Cache-Control"], MINUTE)
                again = self.get(url)
                self.assertEqual(again[pagecache.HEADER], "cached")
                self.assertEqual(again["Cache-Control"], MINUTE)
                self.assertEqual(again.content, first.content.replace(
                    first.wsgi_request.csp_nonce.encode(), again.wsgi_request.csp_nonce.encode()))

    def test_a_kept_page_is_the_same_whatever_the_visitor_brings(self):
        """Nothing on a kept page is one visitor's: a watchlist, a consent choice and a return visit all get the
        copy, and the copy sets no cookie of its own."""
        self.get("/")
        self.client.cookies.load({"rr_list": f"{self.product.pk}.1", "rr_consent": "all", "rr_back": "1"})
        again = self.get("/")
        self.assertEqual(again[pagecache.HEADER], "cached")
        self.assertNotIn("Set-Cookie", dict(again.items()))

    def test_the_money_page_a_search_and_the_watchlist_are_never_kept(self):
        for url in (self.product.get_absolute_url(), "/search/?q=surging", "/watchlist/"):
            with self.subTest(url=url):
                self.get(url)
                again = self.get(url)
                self.assertEqual(again.status_code, 200)
                self.assertNotIn(pagecache.HEADER, again)
                self.assertNotIn("max-age", again.get("Cache-Control", ""))

    def test_a_price_beside_a_buy_button_is_kept_two_minutes_and_a_list_ten(self):
        kept = {}
        real = pagecache.cache.set

        def note(key, value, timeout=None, *args, **kwargs):
            if isinstance(value, dict) and "body" in value:
                kept[len(kept)] = timeout
            return real(key, value, timeout, *args, **kwargs)

        with mock.patch.object(pagecache.cache, "set", side_effect=note):
            for url in ("/", "/deals/", "/games/", "/drops/"):
                self.get(url)
        self.assertEqual(pagecache.MONEY_SECONDS, 120)
        self.assertEqual(list(kept.values()), [120, 120, 600, 600])

    @override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=45)
    def test_a_page_is_never_kept_longer_than_the_setting_says(self):
        with mock.patch.object(pagecache.cache, "set", wraps=pagecache.cache.set) as kept:
            self.get("/")
        self.assertEqual([call.args[2] for call in kept.call_args_list
                          if isinstance(call.args[1], dict) and "body" in call.args[1]], [45])

    @override_settings(RIPRAPTOR_BROWSER_CACHE_SECONDS=0)
    def test_the_browsers_minute_can_be_turned_off(self):
        self.get("/games/")
        again = self.get("/games/")
        self.assertEqual(again[pagecache.HEADER], "cached")
        self.assertNotIn("Cache-Control", again)

    @override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=0)
    def test_with_keeping_off_nothing_is_kept_or_said(self):
        self.get("/")
        again = self.get("/")
        self.assertNotIn(pagecache.HEADER, again)
        self.assertNotIn("Cache-Control", again)
        self.assertEqual(pagecache.site_paths(), [])

    def test_a_staff_preview_is_neither_kept_nor_told_to_the_browser(self):
        page = self.get("/", {"look": "classic"})
        self.assertNotIn(pagecache.HEADER, page)
        self.assertNotIn("Cache-Control", page)

    def test_games_and_drops_are_built_ahead_of_a_visit(self):
        self.assertEqual(pagecache.site_paths(), ["/games/", "/drops/"])
        paths = pagecache.warm_paths([self.game])
        self.assertIn("/games/", paths)
        self.assertIn("/drops/", paths)
        self.assertIn("page:/games/", warming.missing([self.game]))
        warming.warm_pages(only={"page:/games/", "page:/drops/"})
        self.assertTrue(pagecache.has("/games/"))
        self.assertTrue(pagecache.has("/drops/"))
        self.assertEqual(self.get("/games/")[pagecache.HEADER], "cached")
        self.assertEqual(self.get("/drops/")[pagecache.HEADER], "cached")


class SearchCostTests(TestCase):
    """A search asks once whether anything matched, and counts its list bare (web.views.bare): the same test found
    the search page among the slow ones, and a quarter of a broad search's time was the count."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        game = make_game()
        base = make_set(game)
        shop = make_retailer("Harbour Games")
        for index in range(30):
            make_listing(make_product(base, name=f"Surging Sparks Booster Box {index}", product_type="booster_box"),
                         shop, price=Decimal("100.00") + index)

    def test_the_count_is_the_lists_own_in_every_order(self):
        for sort in ("best", "price", "newest", "saving", "card"):
            with self.subTest(sort=sort):
                page = self.client.get("/search/", {"q": "surging sparks", "sort": sort})
                self.assertEqual(page.context["page"].paginator.count, 30)
                self.assertEqual(len(page.context["page"].object_list), 24)

    def test_the_count_and_the_any_at_all_check_work_nothing_out(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.client.get("/search/", {"q": "surging sparks"})
        with CaptureQueriesContext(connection) as queries:
            self.client.get("/search/", {"q": "surging sparks"})
        counts = [q["sql"] for q in queries if q["sql"].startswith("SELECT COUNT(*) AS")]
        self.assertTrue(counts)
        # Neither the paginator's count nor "did anything match" is asked of the ordered list (a subquery of
        # every figure, grouped): each is a bare count or a yes or no of the products picked by id.
        self.assertFalse([q["sql"] for q in queries if q["sql"].startswith("SELECT COUNT(*) FROM (")])
        self.assertFalse([q["sql"] for q in queries if q["sql"].startswith("SELECT 1") and "GROUP BY" in q["sql"]
                          and "pack_band_low" in q["sql"]])

    def test_a_search_that_finds_nothing_still_says_so(self):
        page = self.client.get("/search/", {"q": "zzzzqqq"})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["page"].paginator.count, 0)


@override_settings(**KEPT)
class HeadTests(TestCase):
    """A live check (16 Dec 2026): "HEAD security.txt returned 405, GET works in browser, check method handling."
    A HEAD asks for a page's headers without its body, as link checkers and uptime monitors do: every public page
    answers it as it answers a GET, while a link that does something (a confirm or stop link in an email) still
    takes a GET only."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        base = make_set(self.game)
        self.product = make_product(base, name="Surging Sparks Booster Box", product_type="booster_box")
        make_listing(self.product, make_retailer("Harbour Games"), price="100.00")

    def head(self, url):
        return self.client.head(url, HTTP_HOST="ripraptor.com", secure=True)

    def test_every_public_page_answers_a_head(self):
        for url in ("/", "/deals/", "/games/", "/drops/", "/terms/", "/about/",
                    "/robots.txt", "/.well-known/security.txt", "/weekly/", self.game.get_absolute_url(),
                    self.product.get_absolute_url()):
            with self.subTest(url=url):
                page = self.head(url)
                self.assertEqual(page.status_code, 200)
                self.assertEqual(page.content, b"")

    def test_a_head_is_served_the_kept_copy(self):
        self.client.get("/deals/", HTTP_HOST="ripraptor.com", secure=True)
        page = self.head("/deals/")
        self.assertEqual(page[pagecache.HEADER], "cached")
        self.assertEqual(page["Cache-Control"], MINUTE)

    def test_a_link_that_does_something_still_takes_a_get_only(self):
        for url in ("/alerts/confirm/x/", "/alerts/stop/x/", "/alerts/stop/drop/x/"):
            with self.subTest(url=url):
                self.assertEqual(self.head(url).status_code, 405)
