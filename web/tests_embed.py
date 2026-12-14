"""A product's price box for other sites (web/embed.py). The owner's growth brief, 14 Dec 2026, asked for an embed
widget and the owner chose it: one plain text link under the frame, the box linking only to the product's page, every
price dated, cheap for the server."""

import re

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from catalogue.models import Listing
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

from . import botcheck
from .tests import CopyStyleTests

PRE = Listing.Availability.PREORDER


@override_settings(RIPRAPTOR_SITE_URL="https://ripraptor.com")
class EmbedTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        game = make_game()
        self.product = make_product(make_set(game), name="Delta Elite Trainer Box", slug="delta-etb")
        self.cheap = make_retailer("Harbour Games")
        self.dear = make_retailer("Kestrel Cards")
        make_listing(self.product, self.cheap, price="44.99")
        make_listing(self.product, self.dear, price="49.99")
        self.box_url = reverse("web:embed_box", args=[self.product.pk])

    def test_the_box_gives_the_cheapest_price_its_shop_and_when_it_was_checked(self):
        response = self.client.get(self.box_url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Delta Elite Trainer Box", html)
        self.assertIn('<span class="embed__price">£44.99</span>', html)
        self.assertIn("Cheapest delivered, at Harbour Games", html)
        self.assertIn("UK shops with it in stock: 2.", html)
        self.assertRegex(html, r"Checked \d+ \w+ \d{4} at \d\d:\d\d\.")
        # It links the product's page alone, in a new tab, and no shop.
        links = re.findall(r'<a [^>]*href="([^"]+)"', html)
        self.assertEqual(links, ["https://ripraptor.com" + self.product.get_absolute_url(), "https://ripraptor.com/terms/"])
        self.assertIn('target="_blank" rel="noopener"', html)
        self.assertNotIn("<script", html)
        for phrase in CopyStyleTests.BANNED:
            self.assertNotIn(phrase, html.lower())
        self.assertNotIn("!", re.sub(r"<!doctype html>", "", html, flags=re.I))

    def test_any_site_may_frame_it_and_it_is_kept(self):
        response = self.client.get(self.box_url)
        self.assertIn("frame-ancestors *", response["Content-Security-Policy"])
        self.assertNotIn("X-Frame-Options", response)
        self.assertEqual(response["Cache-Control"], "public, max-age=300")
        self.assertEqual(response["X-Robots-Tag"], "noindex")
        with self.assertNumQueries(0):
            again = self.client.get(self.box_url)
        self.assertEqual(again.content, response.content)
        self.assertTrue(botcheck.open_path(self.box_url))   # a frame cannot show the visitor check

    def test_a_pre_order_nothing_and_a_product_gone(self):
        Listing.objects.filter(product=self.product).update(availability=PRE)
        self.assertIn("Pre-order, delivered, at Harbour Games", self.client.get(self.box_url).content.decode())
        cache.clear()
        Listing.objects.filter(product=self.product).update(availability=Listing.Availability.OUT_OF_STOCK)
        self.assertIn("Not in stock at the UK shops we check right now.",
                      self.client.get(self.box_url).content.decode())
        gone = self.client.get(reverse("web:embed_box", args=[999999]))
        self.assertEqual(gone.status_code, 200)   # a box on someone's page says so rather than breaking
        self.assertIn("This product is no longer listed on RipRaptor.", gone.content.decode())

    def test_the_code_page_previews_the_box_and_gives_one_plain_link_in_the_products_name(self):
        response = self.client.get(reverse("web:embed", args=[self.product.pk]))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn(f'<iframe class="embed-preview" src="{self.box_url}"', html)
        self.assertIn("frame-src 'self'", response["Content-Security-Policy"])
        self.assertIn('<meta name="robots" content="noindex, follow">', html)
        self.assertEqual(response["X-Robots-Tag"], "noindex")
        code = re.search(r"<textarea[^>]*>(.*?)</textarea>", html, re.S).group(1)
        self.assertIn(f"&lt;iframe src=&quot;https://ripraptor.com{self.box_url}&quot;", code)
        self.assertIn(f"&lt;a href=&quot;https://ripraptor.com{self.product.get_absolute_url()}&quot;&gt;"
                      "Delta Elite Trainer Box&lt;/a&gt;: UK prices compared on RipRaptor", code)
        self.assertEqual(code.count("&lt;a "), 1)   # one link, never stuffed
        self.assertEqual(self.client.get(reverse("web:embed", args=[999999])).status_code, 404)

    def test_the_products_share_panel_links_it(self):
        html = self.client.get(self.product.get_absolute_url()).content.decode()
        self.assertIn(f'<a href="{reverse("web:embed", args=[self.product.pk])}" rel="nofollow">Put this price on your '
                      "site</a>", html)
