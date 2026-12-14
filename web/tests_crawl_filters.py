"""Crawl health: shops closed behind their own password page are grey, and the count boxes filter the shops.

The owner, 11 Dec 2026, of two shops in red with "Closed for now: the shop's website is behind its password page":
"What's this password message"; then "Just grey them". And: "Can we also filter by not going going and behind".
"""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalogue import crawl
from catalogue.importers import SHOP_CLOSED
from catalogue.models import Retailer, WorkerState
from catalogue.testing import make_retailer


class CrawlFilterTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))
        self.url = reverse("crawl")
        WorkerState.objects.update_or_create(pk=1, defaults={"heartbeat_at": timezone.now()})
        self.shop("Fresh Cards", last_ok_at=self.now - timedelta(minutes=20), next_read_at=self.now + timedelta(minutes=40))
        self.shop("Slow Cards", last_ok_at=self.now - timedelta(minutes=100), next_read_at=self.now - timedelta(minutes=40))
        self.shop("Broken Cards", last_ok_at=self.now - timedelta(hours=5), error_streak=2,
                  backoff_until=self.now + timedelta(minutes=30), last_error="HTTP Error 503")
        self.closed = self.shop("Zen Cards", last_ok_at=timezone.make_aware(timezone.datetime(2026, 12, 9, 14, 0)),
                                backoff_until=self.now + timedelta(hours=20), next_read_at=self.now + timedelta(hours=20),
                                last_error=f"{SHOP_CLOSED} (Could not fetch https://zen.example/products.json: HTTP "
                                           "Error 401: Unauthorized)")

    def shop(self, name, **kwargs):
        kwargs.setdefault("source_type", Retailer.Source.SHOPIFY)
        return make_retailer(name, **kwargs)

    def names(self, html, heading):
        """The shop names listed under ``heading`` on the page."""
        start = html.index(heading)
        end = html.index("</ul>", start)
        return [name for name in ("Fresh Cards", "Slow Cards", "Broken Cards", "Zen Cards") if name in html[start:end]]

    def test_a_closed_shop_is_grey_and_not_counted(self):
        rows = {row["retailer"].name: row for row in crawl.shops(self.now)}
        self.assertEqual((rows["Zen Cards"]["light"], rows["Zen Cards"]["why"]),
                         ("closed", "Its website is behind its own password page; last open 9 Dec"))
        self.assertFalse(rows["Zen Cards"]["problem"])
        self.assertTrue(rows["Zen Cards"]["doing"].startswith("Looked at again "))
        self.assertEqual(crawl.lights(rows.values()), {"ok": 1, "late": 1, "stopped": 1, "waiting": 0, "closed": 1,
                                                        "aside": 0})
        html = self.client.get(self.url).content.decode()
        self.assertEqual(self.names(html, "Need a look (2)"), ["Slow Cards", "Broken Cards"])
        self.assertEqual(self.names(html, "Closed (1)"), ["Zen Cards"])
        self.assertIn("Not counted above: shops whose own website is behind its password page.", html)
        # Grey, with no red error under it.
        card = html[html.index('id="shop-zen-cards"'):]
        card = card[:card.index("</li>")]
        self.assertIn('class="item closed"', html)
        self.assertNotIn('class="error"', card)
        self.assertIn("Delete shop", card)

    def test_a_read_that_works_opens_it_again(self):
        self.closed.read_ok(self.now, 30)
        self.assertEqual(crawl.light_for(self.closed, self.now, False)[0], crawl.OK)

    def test_the_boxes_filter_the_shops(self):
        html = self.client.get(self.url).content.decode()
        for light in ("ok", "late", "stopped"):
            self.assertIn(f'<a href="{self.url}?show={light}#shops">', html)
        self.assertNotIn('id="showing"', html)

        html = self.client.get(self.url, {"show": "stopped"}).content.decode()
        self.assertIn('<li class="stopped chosen"><a href="/admin/crawl/?show=stopped#shops" aria-current="true">', html)
        self.assertIn("Showing only the shops not going. Tap a box above for another kind. "
                      f'<a href="{self.url}#shops">Show all shops</a>', html)
        self.assertEqual(self.names(html, "Not going (1)"), ["Broken Cards"])
        self.assertNotIn("Closed (", html)
        self.assertNotIn('id="up-to-date"', html)

        html = self.client.get(self.url, {"show": "late"}).content.decode()
        self.assertEqual(self.names(html, "Late (1)"), ["Slow Cards"])
        self.assertNotIn("Broken Cards", html[html.index('id="shops"'):html.index('id="log"')])

        html = self.client.get(self.url, {"show": "ok"}).content.decode()
        self.assertIn('<details id="up-to-date" open>', html)
        self.assertNotIn("Need a look", html)
        self.assertEqual(self.names(html, 'id="up-to-date"'), ["Fresh Cards"])
        # Anything else shows every shop.
        self.assertIn("Need a look (2)", self.client.get(self.url, {"show": "everything"}).content.decode())

    def test_an_empty_filter_says_so(self):
        Retailer.objects.filter(name="Broken Cards").delete()
        self.assertContains(self.client.get(self.url, {"show": "stopped"}), "Every shop is going.")
        Retailer.objects.filter(name="Slow Cards").delete()
        self.assertContains(self.client.get(self.url, {"show": "late"}), "No shop is late now.")

    def test_a_button_on_a_shop_keeps_the_filter(self):
        html = self.client.get(self.url, {"show": "stopped"}).content.decode()
        self.assertIn('<input type="hidden" name="show" value="stopped">', html)
        broken = Retailer.objects.get(name="Broken Cards")
        response = self.client.post(self.url, {"action": "pause", "shop": broken.pk, "show": "stopped"})
        self.assertRedirects(response, f"{self.url}?show=stopped")
        response = self.client.post(self.url, {"action": "resume", "shop": broken.pk, "show": "nonsense"})
        self.assertRedirects(response, self.url)
