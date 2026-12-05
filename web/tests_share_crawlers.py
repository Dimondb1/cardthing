"""Crawlers are kept off the share pictures and the other addresses under /products/<product>/ that are no page.

The morning after product pages moved to /games/<game>/<kind>/<product>/ (5 Dec 2026), OpenAI's and Anthropic's
crawlers read every product at its new address and followed the Story link on each. A share picture is drawn when
asked for, about two seconds of a processor: they were 41% of the website's processor time, the processors sat at 95%
for an hour and the reader was held from reading a single shop. The owner, sent "high at 90 for a long time" by the
server, was offered the fix and chose it: "Block share pictures"."""

from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from catalogue.models import Product
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

PHONE = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 "
         "Mobile Safari/537.36")
CRAWLERS = ("Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; GPTBot/1.2; +https://openai.com/gptbot)",
            "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko; compatible; ClaudeBot/1.0; +claudebot@anthropic.com)",
            "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
            "meta-externalagent/1.1 (+https://developers.facebook.com/docs/sharing/webmasters/crawler)",
            "python-requests/2.32.3")


class ShareCrawlerTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.box = make_product(make_set(make_game()), name="Surging Sparks Booster Box", slug="surging-box",
                                product_type=Product.Type.BOOSTER_BOX)
        make_listing(self.box, make_retailer("Harbour Games"), price="120.00")
        self.addresses = [reverse(name, args=[self.box.slug]) for name in
                          ("web:product_story_image", "web:product_post_image", "web:product_post", "web:ask_rip_card")]

    def test_robots_asks_crawlers_to_stay_off_them_and_leaves_the_product_open(self):
        robots = self.client.get("/robots.txt").content.decode()
        for line in ("Disallow: /products/*/post", "Disallow: /products/*/story.png", "Disallow: /products/*/rip.png",
                     "Disallow: /products/*/ask/", "Disallow: /products/*/report/"):
            # In the general section and in each named crawler's own.
            self.assertGreater(robots.count(line + "\n"), 2, line)
        # The address a product had before it moved stays open, so a crawler can follow it to the page.
        self.assertNotIn("Disallow: /products/\n", robots)
        self.assertEqual(self.client.get(f"/products/{self.box.slug}/", HTTP_USER_AGENT=CRAWLERS[0]).status_code, 301)
        self.assertEqual(self.client.get(self.box.get_absolute_url(), HTTP_USER_AGENT=CRAWLERS[0]).status_code, 200)

    def test_a_crawler_that_asks_anyway_is_refused_before_anything_is_drawn(self):
        with mock.patch("web.share.story_image") as story, mock.patch("web.share.post_image") as post, \
                mock.patch("web.views.post_product") as looked_up:
            for agent in CRAWLERS:
                for address in self.addresses:
                    with self.subTest(agent=agent[:30], address=address):
                        response = self.client.get(address, HTTP_USER_AGENT=agent)
                        self.assertEqual(response.status_code, 403)
                        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
            story.assert_not_called()
            post.assert_not_called()
            looked_up.assert_not_called()   # not one query for the product

    def test_a_person_still_gets_the_picture_and_the_words(self):
        story, post, words, _card = self.addresses
        with mock.patch("web.share.story_image", return_value=b"png") as drawn:
            response = self.client.get(story, HTTP_USER_AGENT=PHONE)
            self.assertEqual((response.status_code, response["Content-Type"]), (200, "image/png"))
            drawn.assert_called_once()
        with mock.patch("web.share.post_image", return_value=b"png"):
            self.assertEqual(self.client.get(post, HTTP_USER_AGENT=PHONE).status_code, 200)
        self.assertIn("caption", self.client.get(words, HTTP_USER_AGENT=PHONE).json())

    def test_the_links_to_them_tell_crawlers_not_to_follow(self):
        html = self.client.get(self.box.get_absolute_url(), HTTP_USER_AGENT=PHONE).content.decode()
        self.assertIn(f'<a class="share-box__item" rel="nofollow" href="/products/{self.box.slug}/story.png"', html)
