"""robots.txt obeyed on every read (catalogue/robots.py). The owner, 21 Dec 2026, told that a shop which asked robots to
stay out after it joined was read on regardless, chose "Check every read"."""

import io
import json
import time
import urllib.error
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from . import crawl, finder, helper, importers, insights, pictures, probe, robots, shop_limits
from .models import Helper, HelperRead, ImportRun, Listing, Retailer, ShopPage
from .testing import make_game, make_listing, make_product, make_retailer, make_set

BASE = "https://card-shop.example"
FEED = f"{BASE}/products.json?limit=250&page=1"
ALL_CLOSED = b"User-agent: *\nDisallow: /\n"
# The rules Shopify's help pages name as every shop's own (help.shopify.com, Editing robots.txt.liquid, 21 Dec 2026).
SHOPIFY = """# we use Shopify as our ecommerce platform
User-agent: *
Allow: /
Disallow: /admin
Disallow: /cart/
Disallow: /checkout
Disallow: /checkouts/
Disallow: /account
Disallow: /orders
Disallow: /collections/*+*
Disallow: /collections/*sort_by*
"""


def allows(text, path):
    return robots.parse(text).allows(BASE + path)


class RulesTests(SimpleTestCase):
    def test_the_group_that_names_us_is_followed_and_the_one_for_everyone_only_without_it(self):
        text = "User-agent: *\nDisallow: /\n\nUser-agent: RipRaptor\nDisallow: /cart\n"
        self.assertTrue(allows(text, "/products.json"))
        self.assertFalse(allows(text, "/cart/add"))
        self.assertFalse(allows("User-agent: *\nAllow: /\n\nUser-agent: ripraptor price check\nDisallow: /\n", "/x"))
        # A group that names us and closes nothing lets us in, as does a shop's yes written that way.
        self.assertTrue(allows("User-agent: *\nDisallow: /\n\nUser-agent: RipRaptor\nDisallow:\n", "/products.json"))
        self.assertTrue(allows("User-agent: *\nDisallow: /\n\nUser-agent: RipRaptor\nAllow: /\n", "/products.json"))
        # Another robot's group is not ours, though its name starts or ends like ours.
        for name in ("RipRaptorBot2", "NotRipRaptor", "Googlebot", "AhrefsBot"):
            with self.subTest(name=name):
                self.assertTrue(allows(f"User-agent: {name}\nDisallow: /\n", "/products.json"))

    def test_groups_are_read_as_shops_write_them(self):
        # Several names over one set of rules, two groups for the same name, comments, a byte order mark, any case.
        self.assertFalse(allows("User-agent: Googlebot\nUser-agent: *\nDisallow: /a # not this\n", "/a"))
        two = "\ufeffUSER-AGENT: *\nDISALLOW: /a\n\nSitemap: https://x.example/s.xml\nuser-agent: *\ndisallow: /b\n"
        self.assertFalse(allows(two, "/a"))
        self.assertFalse(allows(two, "/b"))
        self.assertTrue(allows(two, "/c"))
        # A wait for everyone, then a bad robot shut out: the closing is the bad robot's alone.
        text = "User-agent: *\nCrawl-delay: 10\n\nUser-agent: BadBot\nDisallow: /\n"
        self.assertTrue(allows(text, "/products.json"))
        self.assertEqual(robots.parse(text).delay, 10.0)
        # What is no robots.txt at all (a home page sent in its place) closes nothing.
        for text in ("", "<!doctype html><title>Not found</title>", "Disallow: /\n"):
            self.assertTrue(allows(text, "/products.json"))

    def test_the_longest_rule_wins_and_allow_on_a_tie(self):
        text = "User-agent: *\nDisallow: /products\nAllow: /products.json\nDisallow: /p\n"
        self.assertTrue(allows(text, "/products.json?limit=250"))
        self.assertFalse(allows(text, "/products/etb.js"))
        self.assertTrue(allows("User-agent: *\nDisallow: /page\nAllow: /page\n", "/page"))
        self.assertTrue(allows("User-agent: *\nDisallow:\n", "/page"))

    def test_stars_and_dollars(self):
        for rule, path, shut in (
            ("/*.json", "/products.json?limit=250", True), ("/*.json$", "/products.json?limit=250", False),
            ("/*.json$", "/products.json", True), ("/collections/*sort_by*", "/collections/etbs?sort_by=price", True),
            ("/collections/*sort_by*", "/collections/etbs/products.json?limit=250", False),
            ("/a*b*c", "/a-b-c-d", True), ("/a*b*c", "/a-c-b", False), ("*/private", "/x/private/y", True),
            ("/$", "/", True), ("/$", "/products", False), ("/a*a$", "/a", False), ("/a*$", "/abc", True),
            ("products", "/products/etb", True), ("/caf%C3%A9", "/café/menu", True), ("/café", "/caf%c3%a9", True),
            ("/a%2Fb", "/a/b", False), ("/%7Ejo", "/~jo", True),
        ):
            with self.subTest(rule=rule, path=path):
                self.assertEqual(allows(f"User-agent: *\nDisallow: {rule}\n", path), not shut)

    def test_robots_txt_itself_is_always_open_and_no_rule_is_slow_to_try(self):
        self.assertTrue(allows("User-agent: *\nDisallow: /\n", "/robots.txt"))
        began = time.monotonic()
        allows("User-agent: *\n" + "Disallow: /" + "a*" * 240 + "b\n" * 1, "/" + "a" * 5000)
        self.assertLess(time.monotonic() - began, 1)
        self.assertEqual(len(robots.parse("User-agent: *\n" + "Disallow: /x\n" * 5000).rules), robots.RULES_MOST)

    def test_a_wait_is_kept_within_reason(self):
        for asked, waited in (("10", 10.0), ("0.5", 0.5), ("9999", robots.DELAY_MOST), ("0", None), ("-3", None),
                              ("nan", None), ("soon", None)):
            with self.subTest(asked=asked):
                self.assertEqual(robots.parse(f"User-agent: *\nCrawl-delay: {asked}\n").delay, waited)

    def test_shopifys_own_file_leaves_the_product_list_open(self):
        for path in ("/products.json?limit=250&page=1", "/meta.json", "/collections.json?limit=250",
                     "/collections/pokemon/products.json?limit=250&page=1", "/products/etb.js"):
            with self.subTest(path=path):
                self.assertTrue(allows(SHOPIFY, path))
        self.assertFalse(allows(SHOPIFY, "/cart/add.js"))


class Answer(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ShopCase(TestCase):
    """A shop answered from ``pages`` ({path: bytes, or an HTTP status}) through the real fetch; ``asked`` is what it was
    sent for."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.pages, self.asked = {}, []
        for patcher in (mock.patch.object(importers, "open_public", self.open), mock.patch.object(importers.time, "sleep")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def open(self, request, timeout=None):
        path = request.full_url.split("://", 1)[1].partition("/")[2]
        self.asked.append("/" + path)
        found = self.pages.get("/" + path, 404)
        if isinstance(found, Exception):
            raise found
        if isinstance(found, int):
            raise urllib.error.HTTPError(request.full_url, found, "no", {}, None)
        return Answer(found)

    def shop(self, name="Card Shop", source=Retailer.Source.SHOPIFY, **kwargs):
        return make_retailer(name, source_type=source, source_url=BASE + "/", **kwargs)

    def later(self, seconds):
        """The clock the kept rules are judged by, ``seconds`` from now."""
        now = time.time() + seconds
        return mock.patch.object(robots, "time", mock.Mock(time=lambda: now, monotonic=time.monotonic))


class CheckTests(ShopCase):
    def test_a_closed_page_is_never_sent_for_and_the_file_is_read_once_a_day(self):
        self.pages = {"/robots.txt": b"User-agent: *\nDisallow: /products/\n", "/a": b"a", "/products/etb.js": b"{}"}
        with self.assertRaisesMessage(importers.RobotsRefused, importers.ROBOTS_NO):
            importers.fetch(f"{BASE}/products/etb.js")
        self.assertEqual(importers.fetch(f"{BASE}/a"), b"a")
        self.assertEqual(importers.fetch(f"{BASE}/a"), b"a")
        self.assertEqual(self.asked, ["/robots.txt", "/a", "/a"])
        # The shop opens the page; it is seen a day later, not before.
        self.pages["/robots.txt"] = b"User-agent: *\nDisallow:\n"
        with self.later(robots.KEEP - 60), self.assertRaises(importers.RobotsRefused):
            importers.fetch(f"{BASE}/products/etb.js")
        with self.later(robots.KEEP + 60):
            self.assertEqual(importers.fetch(f"{BASE}/products/etb.js"), b"{}")
        self.assertEqual(self.asked[3:], ["/robots.txt", "/products/etb.js"])

    def test_an_open_page_costs_no_query(self):
        self.pages = {"/robots.txt": ALL_CLOSED.replace(b"/", b"/x"), "/a": b"a"}
        importers.fetch(f"{BASE}/a")      # the day's look at the file, kept in its record, and the shops that opted out
        with self.assertNumQueries(0):
            importers.fetch(f"{BASE}/a")

    def test_a_missing_file_lets_us_in(self):
        for status in (404, 410, 400):
            with self.subTest(status=status):
                cache.clear()
                self.pages = {"/robots.txt": status, "/a": b"a"}
                self.assertEqual(importers.fetch(f"{BASE}/a"), b"a")

    def test_a_shop_that_turns_us_away_from_the_file_is_not_read_and_its_status_is_said(self):
        for status in (401, 403):
            with self.subTest(status=status):
                cache.clear()
                self.asked.clear()
                self.pages = {"/robots.txt": status, "/a": b"a"}
                with self.assertRaises(importers.HttpRefused) as raised:
                    importers.fetch(f"{BASE}/a")
                self.assertEqual((raised.exception.status, crawl.http_status(str(raised.exception))), (status, status))
                self.assertNotIn("/a", self.asked)
        # So a Shopify shop shut behind its password page is still known for one (its prices come off the site).
        self.pages = {"/robots.txt": 401}
        cache.clear()
        run = importers.run_import(self.shop())
        self.assertTrue(run.error.startswith(importers.SHOP_CLOSED), run.error)

    def test_a_file_that_cannot_be_read_stops_us_unless_an_earlier_one_is_kept(self):
        self.pages = {"/robots.txt": 503, "/a": b"a", "/b": b"b"}
        with self.assertRaisesMessage(importers.HttpRefused, "robots.txt could not be read"):
            importers.fetch(f"{BASE}/a")
        tried = len(self.asked)
        with self.assertRaises(importers.HttpRefused):      # not asked again at once
            importers.fetch(f"{BASE}/a")
        self.assertEqual(len(self.asked), tried)
        self.pages["/robots.txt"] = b"User-agent: *\nDisallow: /b\n"
        with self.later(robots.RETRY + 60):
            self.assertEqual(importers.fetch(f"{BASE}/a"), b"a")
        # It fails again two days on: what it said last still stands, and it is tried again later, not at each request.
        self.pages["/robots.txt"] = urllib.error.URLError("timed out")
        with self.later(2 * robots.KEEP):
            self.assertEqual(importers.fetch(f"{BASE}/a"), b"a")
            with self.assertRaises(importers.RobotsRefused):
                importers.fetch(f"{BASE}/b")
            self.asked.clear()
            importers.fetch(f"{BASE}/a")
        self.assertEqual(self.asked, ["/a"])

    def test_a_shop_cooling_down_is_not_asked_even_for_its_robots_txt(self):
        self.shop()
        with self.assertLogs("catalogue.shop_limits", "WARNING"):
            shop_limits.start(f"{BASE}/a", 429, 600)
        with self.assertRaises(importers.CoolingDown):
            importers.fetch(f"{BASE}/a")
        self.assertEqual(self.asked, [])

    def test_a_check_with_a_deadline_is_not_charged_for_reading_the_file(self):
        self.pages = {"/a": b"a"}
        deadline = time.monotonic() + 5
        with mock.patch.object(robots, "check", return_value=30.0), \
                mock.patch.object(importers, "socket_timeout", return_value=5) as wait:
            importers.fetch(f"{BASE}/a", retries=0, deadline=deadline)
        wait.assert_called_once_with(deadline + 30.0)

    def test_a_shop_whose_pounds_link_is_closed_is_not_read_in_another_currency(self):
        self.pages = {"/robots.txt": b"User-agent: *\nDisallow: /changecurrency\n", "/a": b"a"}
        opener = mock.Mock(open=self.open)
        with mock.patch.object(importers, "public_opener", return_value=opener):
            fetch = importers.session_fetch(f"{BASE}/changecurrency/3")
            for _ in range(2):
                with self.assertRaises(importers.RobotsRefused):
                    fetch(f"{BASE}/a")
        self.assertEqual(self.asked, ["/robots.txt"])


class ShopReadTests(ShopCase):
    def setUp(self):
        super().setUp()
        self.product = make_product(make_set(make_game()), name="Prismatic Evolutions Elite Trainer Box")

    def products(self, price="49.99"):
        return json.dumps({"products": [{"handle": "etb", "title": "Pokemon Prismatic Evolutions Elite Trainer Box",
                                         "product_type": "Trading Card Games", "tags": [],
                                         "variants": [{"price": price, "available": True}]}]}).encode()

    def finished(self, shop, run):
        now = timezone.now()
        crawl.finish_read(shop, run, now, 1, now=now)
        shop.refresh_from_db()
        return now

    def test_a_shopify_shop_that_says_no_is_not_read_keeps_its_stock_and_is_looked_at_again_tomorrow(self):
        shop = self.shop(error_streak=3, failing_since=timezone.now(), last_ok_at=timezone.now() - timedelta(hours=3))
        listing = make_listing(self.product, shop, price="49.99", url=f"{BASE}/products/etb")
        self.pages = {"/robots.txt": ALL_CLOSED, "/products.json?limit=250&page=1": self.products("1.00")}
        with self.assertNoLogs("catalogue.importers", "ERROR"):
            run = importers.run_import(shop)
        self.assertEqual(self.asked, ["/robots.txt"])
        self.assertTrue(run.error.startswith(importers.ROBOTS_NO), run.error)
        now = self.finished(shop, run)
        self.assertEqual((shop.backoff_until, shop.next_read_at), (now + shop.ROBOTS_WAIT,) * 2)
        self.assertEqual((shop.error_streak, shop.failing_since), (0, None))      # nothing is broken
        listing.refresh_from_db()
        self.assertEqual((str(listing.price), listing.availability), ("49.99", Listing.Availability.IN_STOCK))
        # Crawl health says why, in a group of its own, and Insights in a line.
        light, why = crawl.light_for(shop, now, False)
        self.assertEqual((light, why), (crawl.STOPPED, "Its robots.txt asks robots not to read it"))
        self.assertEqual(crawl.cause_of(shop, light, now), crawl.ROBOTS)
        self.assertIn("its robots.txt asks robots not to", insights.reading_state(shop, now))
        # Read now looks at the file afresh, not at what was kept; a read that works clears it all.
        self.pages["/robots.txt"] = SHOPIFY.encode()
        crawl.read_now(shop)
        run = importers.run_import(shop)
        self.assertEqual(run.error, "")
        self.finished(shop, run)
        self.assertEqual((shop.last_error, crawl.is_robots(shop)), ("", False))

    def test_a_shop_that_gave_its_permission_is_read(self):
        shop = self.shop()
        self.pages = {"/robots.txt": ALL_CLOSED, "/products.json?limit=250&page=1": self.products()}
        self.assertTrue(importers.run_import(shop).error)
        shop.read_permission = "Sam at Card Shop, by email, 22 Dec 2026"
        shop.save()
        crawl.read_now(shop)
        self.assertEqual(importers.run_import(shop).error, "")
        # Another shop's permission, or one at an address that only contains this one's, is not this shop's.
        cache.clear()
        Retailer.objects.filter(pk=shop.pk).update(source_url="https://not-card-shop.example/")
        self.assertFalse(robots.permitted(BASE))

    def test_a_website_shops_closed_pages_are_left_out_and_the_rest_read(self):
        shop = self.shop(source=Retailer.Source.WEBSITE)
        sitemap = "".join(f"<url><loc>{BASE}{path}</loc></url>" for path in ("/product/open-box", "/trade/product/shut-box"))
        self.pages = {"/robots.txt": b"User-agent: *\nDisallow: /trade/\n", "/sitemap.xml": sitemap.encode(),
                      "/product/open-box": b"<html></html>", "/trade/product/shut-box": b"<html></html>"}
        self.assertEqual(importers.run_import(shop).error, "")
        self.assertIn("/product/open-box", self.asked)
        self.assertNotIn("/trade/product/shut-box", self.asked)
        self.assertEqual(self.asked.count("/robots.txt"), 1)      # read for its sitemaps and its rules at once
        self.assertEqual(list(ShopPage.objects.filter(retailer=shop).values_list("url", flat=True)),
                         [f"{BASE}/product/open-box"])

    def test_a_website_shop_that_says_no_is_not_taken_for_an_empty_one(self):
        shop = self.shop(source=Retailer.Source.WEBSITE)
        self.pages = {"/robots.txt": ALL_CLOSED, "/sitemap.xml": b"<url><loc>https://card-shop.example/product/a</loc></url>"}
        self.assertTrue(importers.run_import(shop).error.startswith(importers.ROBOTS_NO))
        self.assertEqual(self.asked, ["/robots.txt"])
        # Nor is one that opens its sitemap and closes every page in it.
        cache.clear()
        self.pages["/robots.txt"] = b"User-agent: *\nDisallow: /product\n"
        self.assertTrue(importers.run_import(shop).error.startswith(importers.ROBOTS_NO))

    def test_a_website_shop_that_asks_for_a_long_wait_has_fewer_pages_read_at_a_time(self):
        shop = self.shop(source=Retailer.Source.WEBSITE)
        robots.note(f"{BASE}/robots.txt", b"User-agent: *\nCrawl-delay: 20\n")
        with mock.patch.object(importers, "sitemap_pages", return_value=[(f"{BASE}/product/{n}", None) for n in range(90)]):
            asked = []
            list(importers.website_offers(shop, fetch=lambda url: asked.append(url) or b"", pause=0))
        self.assertEqual(len(asked), importers.READ_SECONDS // 20)

    def test_a_feed_the_shop_approved_is_read_whatever_its_robots_txt_says(self):
        shop = self.shop(feed_url=f"{BASE}/ripraptor.csv")
        self.pages = {"/robots.txt": ALL_CLOSED, "/ripraptor.csv": b"title,price,url\n"}
        importers.run_import(shop)
        self.assertEqual(self.asked, ["/ripraptor.csv"])

    def test_a_pre_order_look_at_a_closed_list_is_not_tried_every_few_minutes(self):
        shop = self.shop()
        self.pages = {"/robots.txt": b"User-agent: *\nDisallow: /collections\n"}
        pulse = importers.poll_collections(shop)
        self.assertTrue(pulse.no_list)
        self.assertIs(Retailer.objects.get(pk=shop.pk).collections_ok, False)
        self.assertEqual(self.asked, ["/robots.txt"])

    def test_a_stock_check_of_a_closed_page_leaves_the_listing_as_it_was(self):
        shop = self.shop()
        listing = make_listing(self.product, shop, price="49.99", url=f"{BASE}/products/etb")
        self.pages = {"/robots.txt": b"User-agent: *\nDisallow: /products/\n"}
        with self.assertRaises(importers.RobotsRefused):
            probe.ask(listing)
        self.assertIsNone(probe.probe_listing(listing))
        self.assertEqual(self.asked, ["/robots.txt"])

    def test_the_reader_does_not_count_a_closed_page_as_the_shop_failing(self):
        from . import worker

        shop = self.shop()
        listings = [make_listing(make_product(self.product.product_set, name=f"Box {n}", slug=f"box-{n}"), shop, price="49.99",
                                 url=f"{BASE}/products/box-{n}") for n in range(6)]
        Listing.objects.update(last_checked=timezone.now() - timedelta(days=1))
        robots.note(f"{BASE}/robots.txt", b"User-agent: *\nDisallow: /products/\n")
        reader = worker.Worker(sleep=lambda seconds: None, page_pause=0)
        job = mock.Mock(started=reader.clock(), task=mock.Mock(listings=[row.pk for row in listings], retailer_id=shop.pk))
        self.assertTrue(reader.probe_shop(job))
        shop.refresh_from_db()
        self.assertEqual((shop.error_streak, shop.backoff_until, self.asked), (0, None, []))
        self.assertEqual(len(reader.probe_failed), 6)      # each waits before it is looked at again

    def test_a_search_the_shop_closes_is_not_tried_by_the_stockist_finder_for_a_week(self):
        shop = self.shop()
        robots.note(f"{BASE}/robots.txt", b"User-agent: *\nDisallow: /search\n")
        search = finder.Finder(sleep=lambda seconds: None, budget=mock.Mock(take=lambda pk, now: 0),
                               fetch_for=lambda shop: importers.fetch)
        with mock.patch.object(search, "suggest_failed") as stopped:
            search.search(self.product, shop)
        stopped.assert_called_once_with(shop)
        self.assertEqual((search.errors, search.blocked, self.asked), ({}, set(), []))

    def test_a_picture_someone_shares_is_not_a_robots_visit(self):
        from web import share

        self.product.image, self.product.image_url = "", f"{BASE}/etb.png"
        self.pages = {"/robots.txt": ALL_CLOSED, "/etb.png": b"picture"}
        self.assertEqual(share.photo_bytes(self.product), b"picture")
        self.assertEqual(self.asked, ["/etb.png"])
        # The hourly check of every picture is one.
        self.assertEqual(pictures.look(f"{BASE}/etb.png"), pictures.UNKNOWN)


class LaptopTests(ShopCase):
    """A laptop helper is only given what the shop's robots.txt leaves open, and never makes the server ask for it."""

    def setUp(self):
        super().setUp()
        self.helper = Helper.objects.create(name="Laptop", key_hash="x" * 64, max_shops=4)
        self.store = self.shop(last_ok_at=timezone.now() - timedelta(hours=9))

    def note(self, text):
        robots.note(f"{BASE}/robots.txt", text.encode())

    def test_a_shop_is_the_servers_until_its_rules_are_known_and_while_they_close_its_products(self):
        self.assertEqual(helper.claim(self.helper, 4), [])
        self.assertIn("1 waits for the server to look at its robots.txt first", helper.idle_words(self.helper))
        self.note("User-agent: *\nDisallow: /products.json\n")
        self.assertEqual(helper.claim(self.helper, 4), [])
        self.assertEqual(self.asked, [])
        self.note(SHOPIFY)
        with self.later(robots.CURRENT + 60):      # looked at too long ago
            self.assertEqual(helper.claim(self.helper, 4), [])
        [read] = helper.claim(self.helper, 4)
        self.assertEqual(read.retailer, self.store)
        self.assertEqual(self.asked, [])           # nothing was asked of the shop here

    def test_only_open_pages_are_handed_out_at_the_pace_the_shop_asks(self):
        self.note("User-agent: *\nCrawl-delay: 5\nDisallow: /meta.json\nDisallow: /collections/sale\nDisallow: /products/shut\n")
        read = HelperRead.objects.create(helper=self.helper, retailer=self.store, claimed_at=timezone.now(),
                                         expires_at=timezone.now())
        job = helper.job(read)
        self.assertEqual(job["gap"], 5.0)
        self.assertEqual([entry.get("url") or entry["listing"] for entry in job["first"]], [f"{BASE}/collections.json"])
        self.store.collection, self.store.extra_products = "cards sale", "open shut"
        answers = helper.Replay(BASE, [])
        plan = helper.page_plan(self.store, answers)
        listed = [entry["listing"] for entry in plan["listings"]]
        self.assertIn(f"{BASE}/collections/cards/products.json", listed)
        self.assertNotIn(f"{BASE}/collections/sale/products.json", listed)
        self.assertEqual(plan["extras"], [f"{BASE}/products/open.js"])
        # The importer, asking for a page the laptop was not given, hears what the server's own request would.
        with self.assertRaises(importers.RobotsRefused):
            answers(f"{BASE}/products/shut.js")
        with self.assertRaisesMessage(importers.ImportError_, "the helper did not read it"):
            answers(f"{BASE}/products/open.js")


class RunsTests(ShopCase):
    def test_a_refused_read_is_kept_on_the_shops_record_of_runs(self):
        self.pages = {"/robots.txt": ALL_CLOSED}
        shop = self.shop()
        importers.run_import(shop)
        run = ImportRun.objects.get(retailer=shop)
        self.assertIsNotNone(run.finished_at)
        self.assertIn("looked at again tomorrow", run.log)
