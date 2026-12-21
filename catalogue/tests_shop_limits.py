"""How hard RipRaptor asks each shop (catalogue/shop_limits.py, importers.open_with_retries). The owner, 14 Dec 2026:
"implement retailer-specific rate limiting, exponential backoff and persistent cooldowns. Respect Retry-After
headers. Log the response headers and first 500 characters of sanitised error responses for HTTP 403 and 429 errors.
Never mark products as out of stock following an unsuccessful import. Support retailer-approved alternative product
feeds." No test reads anything from the internet: every answer is made here."""

import email.message
import email.utils
import io
import json
import urllib.error
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import crawl, finder, importers, robots, shop_limits
from .importers import CoolingDown, HttpRefused, ImportError_, run_import
from .models import Listing, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set

BUSY_URL = "https://busy-shop.example/products.json?limit=250&page=1"


def refusal(code, headers=None, body=b""):
    found = email.message.Message()
    for name, value in (headers or {}).items():
        found[name] = value
    return urllib.error.HTTPError(BUSY_URL, code, "Refused", found, io.BytesIO(body))


class Answer:
    """A stand-in for an HTTP answer, read whole."""

    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.body


class LimitsCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.shop = make_retailer("Busy Shop", source_type=Retailer.Source.SHOPIFY, source_url="https://busy-shop.example/")
        for host in ("busy-shop.example", "www.busy-shop.example"):
            robots.note(f"https://{host}/robots.txt", b"")      # looked at today, and closing nothing

    def answers(self, *steps):
        """Patch the opener to give ``steps`` in turn (an exception is raised); returns the list of requests."""
        asked, steps = [], list(steps)

        def open_public(request, timeout):
            asked.append(request.full_url)
            step = steps.pop(0)
            if isinstance(step, Exception):
                raise step
            return Answer(step)

        patcher = mock.patch.object(importers, "open_public", open_public)
        patcher.start()
        self.addCleanup(patcher.stop)
        return asked


class RetryTests(LimitsCase):
    def test_retry_after_in_seconds_or_as_a_date(self):
        now = datetime(2026, 12, 14, 12, 0, tzinfo=dt_timezone.utc)
        self.assertEqual(importers.retry_after_seconds({"Retry-After": "120"}), 120.0)
        when = email.utils.format_datetime(now + timedelta(seconds=90), usegmt=True)
        self.assertEqual(importers.retry_after_seconds({"Retry-After": when}, now=now), 90.0)
        self.assertIsNone(importers.retry_after_seconds({"Retry-After": "soon"}))
        self.assertIsNone(importers.retry_after_seconds({}))

    def test_the_wait_doubles_each_try_with_jitter_up_to_a_minute(self):
        for attempt, (low, high) in enumerate([(1, 2), (2, 4), (4, 8), (8, 16)]):
            for _ in range(20):
                self.assertTrue(low <= importers.backoff_delay(attempt) <= high)
        self.assertLessEqual(importers.backoff_delay(12), importers.BACKOFF_MOST)
        self.assertEqual(importers.backoff_delay(0, retry_after=7), 7)

    def test_a_short_retry_after_is_waited_out_and_the_request_tried_again(self):
        asked = self.answers(refusal(429, {"Retry-After": "5"}), b"ok")
        with mock.patch.object(importers.time, "sleep") as sleep, self.assertLogs("catalogue.importers", "WARNING"):
            self.assertEqual(importers.fetch(BUSY_URL), b"ok")
        sleep.assert_called_once_with(5.0)
        self.assertEqual(len(asked), 2)

    def test_a_busy_shop_without_retry_after_is_asked_again_after_longer_waits(self):
        self.answers(refusal(503), refusal(503), b"ok")
        with mock.patch.object(importers.time, "sleep") as sleep, mock.patch.object(importers.random, "uniform",
                                                                                    return_value=1.0):
            self.assertEqual(importers.fetch(BUSY_URL), b"ok")
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [2.0, 4.0])

    def test_a_403_is_never_asked_again_and_is_logged_sanitised(self):
        body = (b"<html><head><script>var key='abc'</script><style>p{}</style></head><body><h1>Access denied</h1>"
                b"<p>Your address 203.0.113.9 was blocked. Ray ID 7f1c2a9b3d4e5f60718293a4b5c6d7e8f9. Write to "
                b"help@shop.example.</p>" + b"x " * 600 + b"</body></html>")
        asked = self.answers(refusal(403, {"Server": "cloudflare", "Set-Cookie": "__cf_bm=secret", "CF-Ray": "7f1c"},
                                     body))
        with mock.patch.object(importers.time, "sleep") as sleep, \
                self.assertLogs("catalogue.importers", "WARNING") as logs:
            with self.assertRaises(HttpRefused) as caught:
                importers.fetch(BUSY_URL)
        self.assertEqual((caught.exception.status, len(asked)), (403, 1))
        sleep.assert_not_called()
        self.assertIn("HTTP Error 403", str(caught.exception))
        line = next(line for line in logs.output if "HTTP 403 from" in line)
        self.assertIn("Server: cloudflare", line)
        self.assertIn("CF-Ray: 7f1c", line)
        self.assertNotIn("Set-Cookie", line)
        self.assertNotIn("secret", line)
        self.assertNotIn("var key", line)
        self.assertIn("Access denied Your address [address] was blocked. Ray ID [token]. Write to [email].", line)
        answer = line.split("Answer (first 500 characters, sanitised): ", 1)[1]
        self.assertEqual(len(answer), 500)

    def test_a_long_retry_after_cools_the_shop_down_at_once_and_for_good(self):
        asked = self.answers(refusal(429, {"Retry-After": "600"}))
        before = timezone.now()
        with mock.patch.object(importers.time, "sleep") as sleep, self.assertLogs("catalogue", "WARNING") as logs:
            with self.assertRaises(HttpRefused) as caught:
                importers.fetch(BUSY_URL)
        sleep.assert_not_called()   # not waited out inside a read
        self.assertEqual((caught.exception.status, caught.exception.retry_after), (429, 600.0))
        self.assertIn("asked to wait 600 seconds", str(caught.exception))
        self.assertTrue(any("busy-shop.example cools down for 10 minutes" in line for line in logs.output))
        # Kept on the shop, so nothing is planned for it across a restart...
        self.shop.refresh_from_db()
        self.assertAlmostEqual((self.shop.backoff_until - before).total_seconds(), 600, delta=5)
        self.assertNotIn(self.shop, Retailer.due(before + timedelta(minutes=5)))
        # ...and in the cache, so no request to its address is sent from anywhere until it ends.
        with self.assertRaises(CoolingDown) as cooled:
            importers.fetch("https://www.busy-shop.example/products/etb.js")
        self.assertIn("HTTP Error 429", str(cooled.exception))
        self.assertEqual(len(asked), 1)
        # Read now on Crawl health ends it.
        crawl.read_now(self.shop)
        self.assertIsNone(shop_limits.cooling(BUSY_URL))


class CooldownTests(LimitsCase):
    def test_a_throttled_shop_cools_down_longer_after_each_failed_read(self):
        self.assertEqual(shop_limits.length(429, None, 0), timedelta(minutes=30))
        self.assertEqual(shop_limits.length(429, None, 2), timedelta(hours=2))
        self.assertEqual(shop_limits.length(403, None, 0), timedelta(hours=1))
        self.assertEqual(shop_limits.length(403, None, 9), shop_limits.COOLDOWN_MOST)
        self.assertEqual(shop_limits.length(429, 5, 0), shop_limits.COOLDOWN_LEAST)
        self.assertEqual(shop_limits.length(429, 7200, 0), timedelta(hours=2))

    def test_a_failed_read_never_shortens_a_cooldown(self):
        now = timezone.now()
        self.shop.backoff_until = now + timedelta(hours=2)
        self.shop.save()
        self.shop.read_failed(now, 429, "HTTP Error 429")
        self.shop.refresh_from_db()
        self.assertEqual(self.shop.backoff_until, now + timedelta(hours=2))
        self.shop.backoff_until = None
        self.shop.save()
        self.shop.read_failed(now, 429, "HTTP Error 429")
        self.assertEqual(self.shop.backoff_until, now + Retailer.BACKOFF_TOO_MANY)

    def test_only_a_shops_own_address_cools_down(self):
        # A picture's CDN that answers 403 for a deleted file must not stop every other picture there.
        with self.assertNoLogs("catalogue.shop_limits", "WARNING"):
            self.assertIsNone(shop_limits.start("https://cdn.pictures.example/a.jpg", 403))
        self.assertIsNone(shop_limits.cooling("https://cdn.pictures.example/b.jpg"))
        feed = make_retailer("Feed Shop", source_url="https://feed-shop.example/",
                             feed_url="https://feeds.feed-shop.example/all.csv")
        with self.assertLogs("catalogue.shop_limits", "WARNING"):
            shop_limits.start("https://feeds.feed-shop.example/all.csv", 429)
        feed.refresh_from_db()
        self.assertIsNotNone(feed.backoff_until)

    def test_a_cooldown_is_never_shortened_by_a_later_one(self):
        now = timezone.now()
        long = shop_limits.start(BUSY_URL, 429, 3600, now=now)
        with self.assertNoLogs("catalogue.shop_limits", "WARNING"):
            self.assertEqual(shop_limits.start(BUSY_URL, 429, 60, now=now), long)


class PaceTests(LimitsCase):
    def test_each_shop_waits_its_own_gap_between_requests(self):
        self.shop.request_gap_seconds = Decimal("2.5")
        waits, now = [], [100.0]
        for _ in range(3):
            shop_limits.pace(self.shop, sleep=waits.append, clock=lambda: now[0])
        self.assertEqual(waits, [2.5, 5.0])
        other = make_retailer("Quick Shop")   # no gap of its own: never waits here
        shop_limits.pace(other, sleep=waits.append, clock=lambda: now[0])
        self.assertEqual(waits, [2.5, 5.0])
        # Nor a shop whose robots.txt asks for a wait of its own, when that is the longer (catalogue/robots.py).
        robots.note("https://busy-shop.example/robots.txt", b"User-agent: *\nCrawl-delay: 10\n")
        self.assertEqual(shop_limits.gap_for(self.shop), 10.0)
        robots.note("https://busy-shop.example/robots.txt", b"User-agent: *\nCrawl-delay: 1\n")
        self.assertEqual(shop_limits.gap_for(self.shop), 2.5)
        self.assertEqual(shop_limits.gap_for(other), 0)
        # The importer's own fetch for a shop is paced (retailer_fetch).
        with mock.patch.object(importers, "fetch", return_value=b"ok") as fetched, \
                mock.patch.object(shop_limits, "pace") as paced:
            self.assertEqual(importers.retailer_fetch(self.shop)(BUSY_URL), b"ok")
        self.assertEqual(paced.call_args.args[0], self.shop)
        fetched.assert_called_once_with(BUSY_URL)


def products(*items):
    return json.dumps({"products": list(items)}).encode()


def shop_product(handle, title, price="49.99"):
    return {"handle": handle, "title": title, "product_type": "Trading Card Games", "tags": [],
            "variants": [{"price": price, "available": True}]}


class StockKeptTests(LimitsCase):
    """A read that could not ask about a product leaves it as it was."""

    def setUp(self):
        super().setUp()
        self.shop.collection = "cards"
        self.shop.extra_products = "tin"
        self.shop.save()
        pset = make_set(make_game())
        self.tin = make_product(pset, name="Topps Chrome Premier League Tin 2026", product_type="tin")
        self.listing = make_listing(self.tin, self.shop, price="23.55", url="https://busy-shop.example/products/tin")
        self.box = shop_product("box", "Topps Chrome Premier League Hobby Box 2026", "199.99")

    def fetch(self, tin_error=None, newest_error=None):
        def answer(url):
            if url.endswith("/meta.json"):
                return b'{"currency": "GBP"}'
            if "/collections/cards/products.json" in url:
                return products(self.box) if url.endswith("page=1") else products()
            if "/products.json" in url:
                if newest_error:
                    raise newest_error
                return products()
            if url.endswith("/products/tin.js"):
                raise tin_error
            raise ImportError_(f"Could not fetch {url}: HTTP Error 404: Not Found")

        return answer

    def test_a_product_the_shop_throttled_keeps_its_stock(self):
        busy = ImportError_("Could not fetch https://busy-shop.example/products/tin.js: HTTP Error 429: Too Many")
        with self.assertLogs("catalogue", "WARNING"):
            run = run_import(self.shop, fetch=self.fetch(tin_error=busy))
        self.assertEqual(run.error, "")
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.availability, Listing.Availability.IN_STOCK)
        self.assertIn("products/tin.js was not read", run.log)
        self.assertIn("so they keep their last state", run.log)

    def test_a_shop_cooling_down_part_way_stops_and_keeps_its_stock(self):
        cooling = CoolingDown("Not asked for https://busy-shop.example/products/tin.js: the shop is cooling down until "
                              "12:00 after HTTP Error 429")
        with self.assertLogs("catalogue", "WARNING"):
            run_import(self.shop, fetch=self.fetch(tin_error=cooling))
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.availability, Listing.Availability.IN_STOCK)

    def test_the_newest_products_not_read_keep_their_stock(self):
        newest = ImportError_("Could not fetch https://busy-shop.example/products.json: HTTP Error 503")
        self.shop.extra_products = ""
        self.shop.save()
        with self.assertLogs("catalogue", "WARNING"):
            run_import(self.shop, fetch=self.fetch(newest_error=newest))
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.availability, Listing.Availability.IN_STOCK)


FEED = """title,link,price,availability,gtin
Prismatic Evolutions Elite Trainer Box,https://feed-shop.example/products/pe-etb,49.99 GBP,in stock,0820650851230
"""


class ApprovedFeedTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.shop = make_retailer("Feed Shop", source_type=Retailer.Source.SHOPIFY, source_url="https://feed-shop.example/",
                                  feed_url="https://feeds.feed-shop.example/ripraptor.csv",
                                  feed_note="Approved by the shop's owner by email, 14 Dec 2026")
        pset = make_set(make_game())
        self.etb = make_product(pset, ean="0820650851230")
        self.gone = make_product(pset, name="Destined Rivals Booster Box", ean="0820650851999")
        make_listing(self.gone, self.shop, price="150.00", url="https://feed-shop.example/products/dr-box")

    def test_the_shop_is_read_from_its_feed_alone(self):
        asked = []

        def fetch(url):
            asked.append(url)
            return FEED.encode()

        run = run_import(self.shop, fetch=fetch)
        self.assertEqual(run.error, "")
        self.assertEqual(asked, ["https://feeds.feed-shop.example/ripraptor.csv"])
        listing = Listing.objects.get(product=self.etb, retailer=self.shop)
        self.assertEqual((listing.price, listing.availability), (Decimal("49.99"), Listing.Availability.IN_STOCK))
        # A feed is the shop's whole range: what it leaves out is no longer stocked.
        self.assertEqual(Listing.objects.get(product=self.gone).availability, Listing.Availability.OUT_OF_STOCK)

    def test_an_empty_feed_takes_nothing_out_of_stock(self):
        run_import(self.shop, fetch=lambda url: b"title,link,price\n")
        self.assertEqual(Listing.objects.get(product=self.gone).availability, Listing.Availability.IN_STOCK)

    def test_its_pages_are_never_checked_one_by_one(self):
        self.assertTrue(importers.reads_feed(self.shop))
        self.assertNotIn(self.shop, Retailer.pulse_due())
        self.assertNotIn(self.shop, finder.searchable_shops())
        plain = make_retailer("Plain Shop", source_type=Retailer.Source.SHOPIFY, source_url="https://plain.example/")
        self.assertFalse(importers.reads_feed(plain))

    @override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
    def test_in_admin(self):
        owner = get_user_model().objects.create_superuser("ben", "ben@example.com", "pw")
        self.client.force_login(owner)
        page = self.client.get(reverse("admin:catalogue_retailer_change", args=[self.shop.pk])).content.decode()
        for words in ("Approved product feed", "Feed approved by", "Wait between requests (seconds)"):
            self.assertIn(words, page)
