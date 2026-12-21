"""Page not found, kept ready (web/errors.py). The owner's server log, 21 Dec 2026: 14.7 requests a minute were for
addresses the site has never had, each building the whole page (116 ms on the live server, a ninth of the website's
time)."""

from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from catalogue.models import SiteLook
from catalogue.testing import make_game, make_product, make_set
from web import errors, pagecache

KEPT = {"RIPRAPTOR_PAGE_CACHE_SECONDS": 600, "ALLOWED_HOSTS": ["ripraptor.com", "testserver"],
        "RIPRAPTOR_SITE_URL": "https://ripraptor.com"}


@override_settings(**KEPT)
class NotFoundTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        row = SiteLook.load()
        row.feed_home, row.compact = False, True
        row.save()

    def get(self, url, **extra):
        return self.client.get(url, HTTP_HOST="ripraptor.com", secure=True, **extra)

    def test_an_address_the_site_never_had_is_answered_from_the_kept_page(self):
        first = self.get("/wp-login.php")
        self.assertEqual(first.status_code, 404)
        self.assertNotIn(pagecache.HEADER, first)
        self.assertIn("Page not found", first.content.decode())
        with CaptureQueriesContext(connection) as queries:
            again = self.get("/.env")
            head = self.client.head("/shop/products.json", HTTP_HOST="ripraptor.com", secure=True)
        asked = len(queries.captured_queries)
        self.assertEqual(asked, 0)
        self.assertEqual((again.status_code, again[pagecache.HEADER]), (404, "cached"))
        self.assertEqual((head.status_code, head[pagecache.HEADER]), (404, "cached"))
        # The same page, with this response's own nonce on its scripts, and nothing of the address asked for in it.
        self.assertEqual(again.content, first.content.replace(first.wsgi_request.csp_nonce.encode(),
                                                              again.wsgi_request.csp_nonce.encode()))
        self.assertNotIn(first.wsgi_request.csp_nonce.encode(), again.content)
        self.assertNotIn(b"wp-login", first.content)
        self.assertNotIn("Cache-Control", again)       # never kept by a browser: the address may exist tomorrow
        self.assertNotIn("Set-Cookie", dict(again.items()))

    def test_a_page_of_the_sites_own_that_says_not_found_is_built_as_before(self):
        make_product(make_set(make_game()), name="Surging Sparks Booster Box", product_type="booster_box")
        self.get("/wp-login.php")                      # the copy is there
        for gone in ("/games/no-such-game/", "/weekly/1999-01-04/"):
            with self.subTest(gone=gone):
                page = self.get(gone)
                self.assertEqual(page.status_code, 404)
                self.assertIsNotNone(page.wsgi_request.resolver_match)
                self.assertNotIn(pagecache.HEADER, page)

    def test_a_signed_in_visitor_and_a_preview_are_built_as_before(self):
        self.get("/wp-login.php")
        self.client.cookies[settings.SESSION_COOKIE_NAME] = "abc"
        self.assertNotIn(pagecache.HEADER, self.get("/wp-login.php"))
        self.client.cookies.clear()
        self.assertNotIn(pagecache.HEADER, self.get("/wp-login.php?look=classic"))
        self.assertNotIn(pagecache.HEADER, self.get("/wp-login.php?theme=easter"))
        self.assertNotIn(pagecache.HEADER, self.client.post("/wp-login.php", HTTP_HOST="ripraptor.com", secure=True))
        self.assertEqual(self.get("/wp-login.php")[pagecache.HEADER], "cached")

    def test_each_of_the_sites_hosts_has_its_own_copy_and_a_strange_host_none(self):
        self.get("/nope/")
        other = self.client.get("/nope/", HTTP_HOST="testserver", secure=True)
        self.assertNotIn(pagecache.HEADER, other)
        self.assertEqual(self.client.get("/nope/", HTTP_HOST="testserver", secure=True)[pagecache.HEADER], "cached")
        with override_settings(ALLOWED_HOSTS=["ripraptor.com", ".example.com"]):
            self.assertNotIn(pagecache.HEADER, self.client.get("/nope/", HTTP_HOST="evil.example.com", secure=True))
            self.assertNotIn(pagecache.HEADER, self.client.get("/nope/", HTTP_HOST="evil.example.com", secure=True))

    @override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=0)
    def test_with_keeping_off_it_is_built_every_time(self):
        self.get("/nope/")
        self.assertNotIn(pagecache.HEADER, self.get("/nope/"))
        self.assertFalse(errors.same_for_everyone(self.get("/nope/").wsgi_request))
