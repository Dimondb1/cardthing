"""Yandex Webmaster's proof the site is ours (web/site_verification.py). The owner, 5 Dec 2026: "Create a file named
yandex_1f5dec984aba9d65.html in the root folder of the site, copy the code from the field below into it, and save"."""

from unittest import mock

from django.core.cache import cache
from django.test import RequestFactory, TestCase

from . import botcheck

GIVEN = """<html>
    <head>
        <meta http-equiv="Content-Type" content="text/html; charset=UTF-8">
    </head>
    <body>Verification: 1f5dec984aba9d65</body>
</html>
"""


class YandexVerificationTests(TestCase):
    def test_the_file_is_at_the_top_of_the_site_word_for_word(self):
        response = self.client.get("/yandex_1f5dec984aba9d65.html")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode(), GIVEN)
        self.assertEqual(response["Content-Type"], "text/html; charset=UTF-8")
        self.assertEqual(response["X-Robots-Tag"], "noindex")
        self.assertEqual(self.client.head("/yandex_1f5dec984aba9d65.html").status_code, 200)

    def test_only_that_file(self):
        for other in ("/yandex_0000000000000000.html", "/yandex_1f5dec984aba9d65.htm"):
            self.assertEqual(self.client.get(other).status_code, 404, other)
        self.assertEqual(self.client.post("/yandex_1f5dec984aba9d65.html").status_code, 405)

    def test_yandex_reads_it_from_abroad_without_the_visitor_check(self):
        """Yandex's servers are in Russia, where the visitor check would stop them; the file is never checked."""
        cache.clear()
        self.addCleanup(cache.clear)
        yandex = {"REMOTE_ADDR": "77.88.5.1",
                  "HTTP_USER_AGENT": "Mozilla/5.0 (compatible; YandexWebmaster/2.0; +http://yandex.com/bots)"}
        with mock.patch("catalogue.geo.country_of", return_value="RU"):
            self.assertTrue(botcheck.needs_check(RequestFactory().get("/deals/", **yandex)))
            self.assertFalse(botcheck.needs_check(RequestFactory().get("/yandex_1f5dec984aba9d65.html", **yandex)))
            response = self.client.get("/yandex_1f5dec984aba9d65.html", **yandex)
        self.assertEqual(response.content.decode(), GIVEN)
        self.assertFalse(botcheck.open_path("/yandex_0000000000000000.html"))
