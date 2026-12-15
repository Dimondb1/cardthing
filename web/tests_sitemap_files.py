"""The sitemaps built in the background and served from kept copies (web/sitemap_files.py). The owner's note, 14 Dec
2026: Google "could not fetch" /sitemap.xml; it took 8.7 seconds to download and a second request straight after was
answered 503 with Retry-After 120."""

import gzip
import tempfile
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings

from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import bot_limit, sitemap_files

GOOGLE = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


class KeptSitemapTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        kept = override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=300, RIPRAPTOR_CACHE_DIR=folder.name,
                                 RIPRAPTOR_SITE_URL="https://ripraptor.com")
        kept.enable()
        self.addCleanup(kept.disable)
        game = make_game()
        self.product = make_product(make_set(game))
        make_listing(self.product, make_retailer("Harbour Games"))

    def test_the_first_fetch_builds_and_the_next_is_a_file_read(self):
        response = self.client.get("/sitemap.xml", HTTP_ACCEPT_ENCODING="gzip, deflate, br", HTTP_USER_AGENT=GOOGLE)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/xml")
        self.assertEqual(response["Content-Encoding"], "gzip")
        self.assertEqual(response["Vary"], "Accept-Encoding")
        self.assertEqual(response["X-Robots-Tag"], "noindex, noodp, noarchive")
        self.assertTrue(response["Last-Modified"].endswith(" GMT"))
        xml = gzip.decompress(response.content).decode()
        self.assertTrue(xml.startswith('<?xml version="1.0" encoding="UTF-8"?>'))
        # Built away from any request, on the site's own address.
        self.assertIn(f"<loc>https://ripraptor.com{self.product.get_absolute_url()}</loc>", xml)
        with self.assertNumQueries(0):
            again = self.client.get("/sitemap.xml", HTTP_ACCEPT_ENCODING="gzip")
        self.assertEqual(again.content, response.content)

    def test_a_fetch_that_takes_no_gzip_gets_plain_xml(self):
        response = self.client.get("/sitemap.xml")
        self.assertFalse(response.has_header("Content-Encoding"))
        self.assertIn(f"https://ripraptor.com{self.product.get_absolute_url()}", response.content.decode())

    def test_the_index_and_each_part_are_kept_too(self):
        index = self.client.get("/sitemap-index.xml").content.decode()
        self.assertIn("<loc>https://ripraptor.com/sitemap-products.xml</loc>", index)
        products = self.client.get("/sitemap-products.xml").content.decode()
        self.assertIn(self.product.get_absolute_url(), products)
        self.assertNotIn("/games/</loc>", products)
        self.assertEqual(self.client.get("/sitemap-nothing-here.xml").status_code, 404)
        # A kind with nothing in it is not offered (the guides before one is published), as the index leaves it out.
        self.assertNotIn("sitemap-guides.xml", index)
        self.assertEqual(self.client.get("/sitemap-guides.xml").status_code, 404)

    def test_built_again_every_half_hour_by_warm_pages(self):
        self.assertTrue(sitemap_files.due())
        call_command("warm_pages", "--due", stdout=StringIO())
        self.assertFalse(sitemap_files.due())
        _data, built = sitemap_files.kept(sitemap_files.WHOLE)
        self.assertFalse(sitemap_files.due(now=built + 29 * 60))
        self.assertTrue(sitemap_files.due(now=built + 31 * 60))
        with mock.patch.object(sitemap_files, "build") as build:
            call_command("warm_pages", "--due", stdout=StringIO())
        build.assert_not_called()   # not due yet
        with mock.patch.object(sitemap_files, "build") as build:
            call_command("warm_pages", stdout=StringIO())
        build.assert_called_once()   # the installer's run builds them whatever their age

    def test_never_turned_away_by_the_bot_limit(self):
        for path in ("/sitemap.xml", "/sitemap-index.xml", "/sitemap-products.xml", "/robots.txt"):
            with self.subTest(path=path):
                self.assertTrue(bot_limit.always_answered(path))
        with override_settings(RIPRAPTOR_BOT_LIMIT=True), \
                mock.patch.object(bot_limit, "verdict", return_value=bot_limit.BUSY):
            response = self.client.get("/sitemap.xml", HTTP_USER_AGENT=GOOGLE)
        self.assertEqual(response.status_code, 200)


class LiveSitemapTests(TestCase):
    """While pages are not kept, each fetch is built from the request, as before."""

    def test_built_from_the_request(self):
        game = make_game()
        product = make_product(make_set(game))
        make_listing(product, make_retailer("Harbour Games"))
        html = self.client.get("/sitemap.xml").content.decode()
        self.assertIn(f"<loc>http://testserver{product.get_absolute_url()}</loc>", html)
        self.assertIn("<loc>http://testserver/sitemap-products.xml</loc>",
                      self.client.get("/sitemap-index.xml").content.decode())
