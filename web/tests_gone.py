"""Addresses that were never RipRaptor's answer 410 Gone. Search Console, 18 Dec 2026, still listed the domain's earlier
site's Twitch video download pages under /en/ (for example /en/how-to-download-twitch-vods/), with impressions and a
few clicks: the site answered 404, and a 410 tells Google to drop them sooner. Never a redirect to the home page."""

from django.test import TestCase
from django.urls import reverse


class GoneTests(TestCase):
    OLD = ("/en/how-to-download-twitch-vods/", "/en/download-twitch-vod/", "/en/twitch-vod-downloader/", "/en", "/en/",
           "/en/some/deeper/page.html")

    def test_the_earlier_sites_addresses_are_gone_not_redirected(self):
        for path in self.OLD:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 410)
                self.assertNotIn("Location", response)
                self.assertEqual(response["X-Robots-Tag"], "noindex")
                # A person who follows one from a search sees the site's own not-found page and its search box.
                self.assertTemplateUsed(response, "404.html")
                self.assertContains(response, 'id="notfound-q"', status_code=410)

    def test_only_those_addresses(self):
        # Addresses that merely start with the same letters are untouched.
        self.assertEqual(self.client.get("/entries/").status_code, 404)
        self.assertEqual(self.client.get("/english/").status_code, 404)
        self.assertNotEqual(reverse("web:embed", args=[1])[:4], "/en/")

    def test_nothing_on_the_site_links_there(self):
        robots = self.client.get("/robots.txt").content.decode()
        self.assertNotIn("/en/", robots)
        home = self.client.get("/").content.decode()
        self.assertNotIn('href="/en', home)
        self.assertNotIn("twitch", home.lower())
