"""Laptop helpers (catalogue/helper.py, web/helper_api.py, helper/ripraptor_helper.py). The owner, 14 Dec 2026: "The idea
is that a laptop could do way more shops at the same time". Nothing here reads the internet: every shop is made here,
and the laptop's script talks to this site through the test client."""

import gzip
import importlib.util
import io
import json
import tempfile
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from web import bot_limit, botcheck

from . import helper, importers, reader_panel, robots, shop_limits, worker
from .models import Helper, HelperRead, ImportRun, Listing, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set


def load_laptop():
    spec = importlib.util.spec_from_file_location("ripraptor_helper", settings.BASE_DIR / "helper" / "ripraptor_helper.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


laptop = load_laptop()


def products(*items):
    return json.dumps({"products": list(items)}).encode()


def shop_product(handle, title, price="49.99", available=True):
    return {"handle": handle, "title": title, "product_type": "Trading Card Games", "vendor": "Pokemon", "tags": [],
            "variants": [{"id": 1, "price": price, "available": available}]}


def js(product):
    """A product's /products/<handle>.js answer: prices in pence."""
    return json.dumps(helper.as_js(product)).encode()


class FakeShop:
    """A Shopify shop made here: ``pages`` maps an address to bytes (200) or a laptop Answer. A listing page not given
    is an empty page, a collection list not given is empty, anything else is a 404."""

    def __init__(self, pages):
        self.pages = pages
        self.asked = []

    def answer(self, url):
        found = self.pages.get(url)
        if found is None and url.endswith("/collections.json?limit=250"):
            found = self.pages.get(url + "&page=1")
        if isinstance(found, laptop.Answer):
            return found
        if found is not None:
            return laptop.Answer(200, found)
        if "products.json?limit=250&page=" in url:
            return laptop.Answer(200, products())
        if "collections.json" in url:
            return laptop.Answer(200, b'{"collections": []}')
        return laptop.Answer(404, b"Not found")

    def get(self, url, agent, page_bytes):
        self.asked.append(url)
        return self.answer(url)

    def server_fetch(self, url, *args, **kwargs):
        """The same shop read by the server's own importer."""
        self.asked.append(url)
        found = self.answer(url)
        if found.status == 200:
            return found.body
        raise importers.HttpRefused(f"Could not fetch {url}: HTTP Error {found.status}: Refused", found.status, None)


class ClientServer(laptop.Server):
    """The laptop's link to RipRaptor, through the test client."""

    def __init__(self, client, key):
        super().__init__("https://testserver", key)
        self.client = client

    def post(self, path, body, content_type, query=""):
        response = self.client.post(f"/api/helper/{path}" + (f"?{query}" if query else ""), data=body,
                                    content_type=content_type, HTTP_AUTHORIZATION=f"Bearer {self.key}")
        data = response.json()
        if response.status_code != 200:
            raise laptop.ServerError(response.status_code, data.get("error", ""))
        return data


class NoPace:
    cuts = 0

    def turn(self):
        pass

    def hold(self, seconds):
        self.held = seconds

    def cut(self):
        self.cuts += 1


class HelperCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        moved = override_settings(RIPRAPTOR_HELPER_DIR=self.folder)
        moved.enable()
        self.addCleanup(moved.disable)
        self.now = timezone.now()
        self.key, key_hash = helper.new_key()
        self.helper = Helper.objects.create(name="Laptop", key_hash=key_hash, max_shops=4)
        self.pset = make_set(make_game())

    def shop(self, name="Card Shop", **kwargs):
        slug = name.lower().replace(" ", "-")
        kwargs.setdefault("source_type", Retailer.Source.SHOPIFY)
        kwargs.setdefault("source_url", f"https://{slug}.example/")
        kwargs.setdefault("last_ok_at", self.now - timedelta(hours=1))
        shop = make_retailer(name, **kwargs)
        # Its robots.txt, looked at by the server today, closes nothing (catalogue/robots.py; tests_robots has the rest).
        robots.note(f"{shop.source_url.rstrip('/')}/robots.txt", b"")
        return shop

    def laptop_shop(self, read, fake, part_bytes=helper.PART_BYTES):
        server = ClientServer(self.client, self.key)
        return laptop.Shop(helper.job(read), server, NoPace(), importers.USER_AGENT, part_bytes, helper.PAGE_BYTES,
                           get=fake.get, wait=lambda seconds: None)


class KeyTests(HelperCase):
    def test_only_the_hash_is_kept_and_only_a_bearer_key_is_known(self):
        self.assertNotIn(self.key, self.helper.key_hash)
        self.assertEqual(helper.helper_for(f"Bearer {self.key}"), self.helper)
        self.assertIsNone(helper.helper_for(f"Basic {self.key}"))
        self.assertIsNone(helper.helper_for("Bearer rrh_wrong"))
        self.assertIsNone(helper.helper_for(""))


class ClaimTests(HelperCase):
    def test_a_due_shop_is_handed_out_once_and_its_next_read_moves_on(self):
        shop = self.shop()
        reads = helper.claim(self.helper, 3, now=self.now)
        self.assertEqual([read.retailer for read in reads], [shop])
        shop.refresh_from_db()
        self.assertGreater(shop.next_read_at, self.now)
        self.assertFalse(Retailer.due(self.now).filter(pk=shop.pk).exists())
        self.assertEqual(helper.claim(self.helper, 3, now=self.now), [])

    def test_a_helper_is_given_no_more_while_a_dozen_of_its_reads_wait_to_be_saved(self):
        # The owner's page, 16 Dec 2026: 146 of the laptop's reads waiting, most thrown away unsaved two hours on, their
        # shops 12 hours unread ("the massive queue of laptop reads waiting to be saved was a problem").
        for n in range(helper.WAITING_MOST):
            done = self.shop(f"Read Shop {n}")
            HelperRead.objects.create(helper=self.helper, retailer=done, claimed_at=self.now, expires_at=self.now,
                                      status=HelperRead.Status.WAITING, uploaded_at=self.now)
        due = self.shop("Due Shop")
        self.assertEqual(helper.claim(self.helper, 3, now=self.now), [])
        self.assertEqual(helper.idle_words(self.helper, self.now),
                         "Nothing for this computer to read right now: 12 shops it has read are waiting for RipRaptor "
                         "to save them, and it is given no more until fewer than 12 wait, so no read goes out of date "
                         "unsaved.")
        # One saved, and it reads again.
        HelperRead.objects.filter(status=HelperRead.Status.WAITING).first().delete()
        self.assertIn(due, [read.retailer for read in helper.claim(self.helper, 3, now=self.now)])

    def test_the_owners_read_now_is_handed_out_first_then_priority_then_the_longest_unread(self):
        from catalogue import crawl
        from catalogue.models import ReadPriority

        longest = self.shop("Longest Unread", last_ok_at=self.now - timedelta(hours=12))
        priority = self.shop("Priority Shop", read_priority=ReadPriority.HIGH)
        asked = self.shop("Asked For", last_ok_at=self.now - timedelta(minutes=5))
        crawl.read_now(asked, self.now)
        self.assertEqual(list(helper.eligible(self.now, self.helper)), [asked, priority, longest])

    def test_shops_the_server_should_read_itself_are_never_handed_out(self):
        self.shop("Session Shop", session_url="https://session-shop.example/login")
        self.shop("Feed Shop", feed_url="https://feed-shop.example/feed.csv")
        self.shop("Closed Shop", closed_since=self.now)
        self.shop("Failing Shop", error_streak=1)
        self.shop("New Shop", last_ok_at=None)
        self.shop("Paused Shop", reading_paused=True)
        self.shop("Waiting Shop", backoff_until=self.now + timedelta(hours=1))
        self.shop("Website Shop", source_type=Retailer.Source.WEBSITE)
        self.shop("Later Shop", next_read_at=self.now + timedelta(minutes=30))
        cooling = self.shop("Cooling Shop")
        cache.set(shop_limits.KEY.format("cooling-shop.example"),
                  {"until": (self.now + timedelta(hours=1)).isoformat(), "status": 429}, 3600)
        self.assertEqual(helper.claim(self.helper, 20, now=self.now), [])
        cooling.refresh_from_db()
        self.assertIsNone(cooling.next_read_at)

    def test_shops_at_once_and_the_off_switch_and_pause_all_hold(self):
        for number in range(6):
            self.shop(f"Shop {number}")
        self.assertEqual(len(helper.claim(self.helper, 10, now=self.now)), 4)
        self.assertEqual(helper.claim(self.helper, 10, now=self.now), [])
        Helper.objects.filter(pk=self.helper.pk).update(is_active=False)
        self.helper.refresh_from_db()
        HelperRead.objects.all().delete()
        self.assertEqual(helper.claim(self.helper, 10, now=self.now), [])

    def test_asking_again_keeps_the_reads_it_holds(self):
        self.shop()
        read = helper.claim(self.helper, 1, now=self.now)[0]
        later = self.now + timedelta(minutes=8)
        helper.claim(self.helper, 0, now=later)
        read.refresh_from_db()
        self.assertEqual(read.expires_at, later + helper.LEASE)
        self.assertEqual(read.status, HelperRead.Status.READING)


class LeftBehindTests(HelperCase):
    """The owner, 15 Dec 2026, of version 1.4 saying "Nothing to read right now" minute after minute, and of a list of
    reads refused with HTTP 429: "why the 429 still?"."""

    def four_in_hand(self):
        for number in range(8):
            self.shop(f"Shop {number}")
        return helper.claim(self.helper, 4, now=self.now)

    def test_reads_left_by_a_closed_window_go_back_as_soon_as_the_helper_says_what_it_holds(self):
        left = self.four_in_hand()
        self.assertEqual(len(left), 4)
        later = self.now + timedelta(minutes=2)
        # The window was closed with four shops in hand and started again: it holds none, and says so.
        taken = helper.claim(self.helper, 4, now=later, holding=[])
        self.assertEqual(len(taken), 4)
        for read in left:
            read.refresh_from_db()
            self.assertEqual((read.status, read.note), (HelperRead.Status.TIMED_OUT, helper.LEFT_BEHIND))
        self.assertEqual(HelperRead.objects.filter(status=HelperRead.Status.READING).count(), 4)
        # One it still holds is kept, the others go back, and their shops are due for whoever reads next.
        kept = taken[0]
        again = helper.claim(self.helper, 0, now=later + timedelta(minutes=1), holding=[kept.pk])
        self.assertEqual(again, [])
        kept.refresh_from_db()
        self.assertEqual((kept.status, kept.expires_at), (HelperRead.Status.READING,
                                                          later + timedelta(minutes=1) + helper.LEASE))
        gone = HelperRead.objects.filter(pk__in=[read.pk for read in taken[1:]])
        self.assertEqual({read.status for read in gone}, {HelperRead.Status.TIMED_OUT})
        self.assertTrue(all(read.retailer.next_read_at <= later + timedelta(minutes=1) for read in gone))

    def test_an_older_helper_cannot_say_so_its_reads_go_back_half_an_hour_after_they_were_taken(self):
        left = self.four_in_hand()
        # It asks every minute, which kept a closed window's reads for ever and gave the next window nothing.
        for minutes in (8, 16, 24):
            self.assertEqual(helper.claim(self.helper, 1, now=self.now + timedelta(minutes=minutes)), [])
        self.assertEqual(HelperRead.objects.filter(status=HelperRead.Status.READING).count(), 4)
        taken = helper.claim(self.helper, 1, now=self.now + timedelta(minutes=31))
        self.assertEqual(len(taken), 1)
        for read in left:
            read.refresh_from_db()
            self.assertEqual((read.status, read.note), (HelperRead.Status.TIMED_OUT, helper.LEFT_TOO_LONG))

    def test_a_429_does_not_keep_the_laptop_from_a_shop_but_a_refusal_or_no_answer_does(self):
        ago = self.now - timedelta(hours=1)

        def closed(name, status, note):
            shop = self.shop(name)
            HelperRead.objects.create(helper=self.helper, retailer=shop, claimed_at=ago, expires_at=ago,
                                      finished_at=ago, status=status, note=note)

        failed = HelperRead.Status.FAILED
        page = "https://shop.example/products.json?limit=250&page=1"
        closed("Asked Too Fast Before", failed, f"Not asked for {page}: the shop refused the helper with HTTP Error 429")
        closed("Asked Too Fast", failed, "Not saved: the shop refused the helper with HTTP 429. "
               f"Not asked for {page}: the shop refused the helper with HTTP Error 429")
        closed("Refuses", failed, "Not saved: the shop refused the helper with HTTP 403. "
               f"Not asked for {page}: the shop refused the helper with HTTP Error 403")
        closed("No Answer", HelperRead.Status.HANDED_BACK, "Handed back by the helper: could not reach the shop: it "
               "cut the connection off")
        self.assertEqual([shop.name for shop in helper.eligible(self.now, self.helper)],
                         ["Asked Too Fast", "Asked Too Fast Before"])
        self.assertEqual(helper.idle_words(self.helper, self.now), "Nothing for this computer to read right now: 2 "
                         "are left to the server (resting after a 429 or an error, or not read yet); 2 are due and "
                         "will be given in a moment.")


class ExpireTests(HelperCase):
    def test_a_read_not_heard_of_goes_back_and_its_shop_is_due_at_once(self):
        shop = self.shop()
        read = helper.claim(self.helper, 1, now=self.now)[0]
        helper.folder(read).mkdir(parents=True)
        later = self.now + helper.LEASE + timedelta(seconds=1)
        helper.expire(later)
        read.refresh_from_db()
        shop.refresh_from_db()
        self.assertEqual(read.status, HelperRead.Status.TIMED_OUT)
        self.assertEqual(shop.next_read_at, later)
        self.assertFalse(helper.folder(read).exists())

    def test_finished_reads_are_forgotten_after_two_days(self):
        read = HelperRead.objects.create(helper=self.helper, retailer=self.shop(), claimed_at=self.now,
                                         expires_at=self.now, status=HelperRead.Status.SAVED, finished_at=self.now)
        helper.expire(self.now + helper.KEPT - timedelta(minutes=1))
        self.assertTrue(HelperRead.objects.filter(pk=read.pk).exists())
        helper.expire(self.now + helper.KEPT + timedelta(minutes=1))
        self.assertFalse(HelperRead.objects.filter(pk=read.pk).exists())


class PlanTests(HelperCase):
    def collections(self, *items):
        return json.dumps({"collections": list(items)}).encode()

    def plan_for(self, shop, pages):
        fake = FakeShop(pages)
        return helper.page_plan(shop, fake.server_fetch, now=self.now)

    def test_a_shop_read_by_its_sections_reads_them_the_newest_and_its_known_products(self):
        shop = self.shop(collection="cards", extra_products="tin")
        product = make_product(self.pset)
        make_listing(product, shop, url="https://card-shop.example/products/etb")
        base = "https://card-shop.example"
        steps = self.plan_for(shop, {
            f"{base}/collections.json?limit=250&page=1": self.collections(
                {"handle": "pokemon-pre-orders", "title": "Pokemon Pre-orders"},
                {"handle": "2-for-50", "title": "2 for £50"}),
        })
        listings = {(step["listing"], step["until"], step["seen"]) for step in steps["listings"]}
        self.assertIn((f"{base}/collections/pokemon-pre-orders/products.json", helper.SHORT, False), listings)
        self.assertIn((f"{base}/collections/2-for-50/products.json", helper.SHORT, False), listings)
        self.assertIn((f"{base}/collections/cards/products.json", helper.EMPTY, True), listings)
        self.assertIn((f"{base}/products.json", helper.EMPTY, True), listings)
        newest = next(step for step in steps["listings"] if step["listing"] == f"{base}/products.json")
        self.assertEqual(newest["most"], importers.NEWEST_PAGES)
        # The owner's own sections: the known listings outside them are not read one by one, only the extras.
        self.assertEqual(steps["extras"], [f"{base}/products/tin.js"])

    def test_a_shop_read_whole_reads_every_page_of_its_products(self):
        steps = self.plan_for(self.shop(), {})
        whole = [step for step in steps["listings"] if step["listing"] == "https://card-shop.example/products.json"]
        self.assertEqual(whole[0]["most"], importers.MAX_SHOPIFY_PAGES)
        self.assertEqual(whole[0]["until"], helper.EMPTY)
        self.assertEqual(steps["extras"], [])

    def test_a_shop_pricing_in_another_currency_reads_nothing_more(self):
        base = "https://card-shop.example"
        steps = self.plan_for(self.shop(), {f"{base}/meta.json": b'{"currency": "USD"}'})
        self.assertEqual(steps, {"listings": [], "extras": []})


class ReplayTests(HelperCase):
    base = "https://card-shop.example"

    def replay(self, *records):
        return helper.Replay(self.base, [helper.checked(record, self.base) for record in records])

    def test_the_collection_list_is_served_from_its_first_page(self):
        replay = self.replay({"url": f"{self.base}/collections.json?limit=250&page=1", "status": 200,
                              "body": '{"collections": []}'})
        self.assertEqual(replay(f"{self.base}/collections.json?limit=250"), b'{"collections": []}')

    def test_an_answer_the_shop_gave_raises_as_the_servers_own_fetch_does(self):
        replay = self.replay({"url": f"{self.base}/products/gone.js", "status": 404})
        with self.assertRaises(importers.HttpRefused) as raised:
            replay(f"{self.base}/products/gone.js")
        self.assertTrue(importers.gone(raised.exception))

    def test_a_page_not_read_fails_and_after_a_refusal_the_shop_is_cooling_down(self):
        replay = self.replay()
        with self.assertRaisesMessage(importers.ImportError_, "the helper did not read it"):
            replay(f"{self.base}/products/tin.js")
        refused = self.replay({"url": f"{self.base}/meta.json", "status": 429, "retry_after": 600})
        with self.assertRaises(importers.CoolingDown):
            refused(f"{self.base}/products/tin.js")

    def test_a_product_shown_among_the_newest_is_served_from_that_answer(self):
        product = shop_product("tin", "Pokemon Prismatic Evolutions Tin", "23.55")
        replay = self.replay({"url": f"{self.base}/products.json?limit=250&page=1", "status": 200,
                              "body": products(product).decode()})
        again = importers.js_product(json.loads(replay(f"{self.base}/products/tin.js")))
        self.assertEqual(again["variants"][0]["price"], "23.55")
        self.assertEqual(importers.ours(again), importers.ours(product))

    def test_a_record_off_the_shops_address_is_refused(self):
        with self.assertRaises(helper.BadUpload):
            helper.checked({"url": "https://elsewhere.example/meta.json", "status": 200}, self.base)


class LaptopReadTests(HelperCase):
    """The laptop's script reads a shop made here and RipRaptor saves it: the same listings as the server's own read."""

    def pages(self, base):
        box = shop_product("box", "Pokemon Prismatic Evolutions Booster Bundle", "39.99")
        etb = shop_product("etb", "Pokemon Prismatic Evolutions Elite Trainer Box", "59.99")
        tin = shop_product("tin", "Pokemon Prismatic Evolutions Mini Tin", "12.99")
        return {
            f"{base}/meta.json": b'{"currency": "GBP"}',
            f"{base}/collections.json?limit=250&page=1": json.dumps(
                {"collections": [{"handle": "pre-orders", "title": "Pre-orders"}]}).encode(),
            f"{base}/collections/pre-orders/products.json?limit=250&page=1": products(etb),
            f"{base}/collections/cards/products.json?limit=250&page=1": products(box, etb),
            f"{base}/products/tin.js": js(tin),
        }

    def setup_shop(self, name):
        shop = self.shop(name, collection="cards", extra_products="tin")
        base = shop.source_url.rstrip("/")
        return shop, base, FakeShop(self.pages(base))

    def listings(self, shop):
        return sorted((l.product_id, str(l.price), l.availability, l.url.split("/products/")[-1])
                      for l in Listing.objects.filter(retailer=shop, is_active=True))

    def test_a_laptop_read_saves_what_the_servers_own_read_saves(self):
        own, own_base, own_fake = self.setup_shop("Own Read Shop")
        run = importers.run_import(own, fetch=own_fake.server_fetch)
        self.assertEqual(run.error, "")
        own_asked = [url.replace(own_base, "").replace("/collections.json?limit=250", "/collections.json?limit=250&page=1")
                     for url in own_fake.asked]
        shop, base, fake = self.setup_shop("Helped Shop")
        read = helper.claim(self.helper, 1, now=self.now)
        read = [r for r in read if r.retailer_id == shop.pk][0]
        said = self.laptop_shop(read, fake).run()
        self.assertIn("pages read", said)
        read.refresh_from_db()
        self.assertEqual(read.status, HelperRead.Status.WAITING)
        # Exactly the pages the server's own read asks for, in the same order.
        self.assertEqual([url.replace(base, "") for url in fake.asked], own_asked)
        self.assertIn(f"{base}/products/tin.js", fake.asked)
        run = helper.apply(read)
        self.assertEqual(run.error, "")
        self.assertEqual(len(self.listings(shop)), 3)
        self.assertEqual([row[1:] for row in self.listings(shop)], [row[1:] for row in self.listings(own)])
        preorder = Listing.objects.get(retailer=shop, url__endswith="/products/etb")
        self.assertEqual(preorder.availability, Listing.Availability.PREORDER)
        read.refresh_from_db()
        self.assertEqual(read.status, HelperRead.Status.SAVED)
        self.assertEqual(read.run, run)
        self.assertFalse(helper.folder(read).exists())

    def asked_by_both(self, **kwargs):
        """The pages the server's own read and the laptop's read of the same shop ask for, without the address."""
        asked = []
        for name in ("Own Whole Shop", "Helped Whole Shop"):
            shop = self.shop(name, **kwargs)
            base = shop.source_url.rstrip("/")
            many = [shop_product(f"p{n}", f"Pokemon Prismatic Evolutions Booster Pack {n}", "4.99") for n in range(250)]
            fake = FakeShop({
                f"{base}/collections.json?limit=250&page=1": json.dumps({"collections": [
                    {"handle": "pokemon-booster-boxes", "title": "Pokemon Booster Boxes", "products_count": 9}]}).encode(),
                f"{base}/products.json?limit=250&page=1": products(*many),
                f"{base}/products.json?limit=250&page=2": products(*many[:2][::-1]),
            })
            if name.startswith("Own"):
                importers.run_import(shop, fetch=fake.server_fetch)
            else:
                read = HelperRead.objects.create(helper=self.helper, retailer=shop, claimed_at=self.now,
                                                 expires_at=self.now + helper.LEASE)
                self.laptop_shop(read, fake).run()
            asked.append([url.replace(base, "").replace("/collections.json?limit=250", "/collections.json?limit=250&page=1")
                          .replace("&page=1&page=1", "&page=1") for url in fake.asked])
        return asked

    def test_a_shop_read_whole_is_asked_for_the_same_pages(self):
        own, helped = self.asked_by_both()
        self.assertEqual(helped, own)
        self.assertIn("/products.json?limit=250&page=3", helped)

    def test_a_shop_whose_sections_are_picked_again_has_every_page_the_importer_wants(self):
        own, helped = self.asked_by_both(auto_collection="old-section")
        self.assertIn("/collections/pokemon-booster-boxes/products.json?limit=250&page=1", own)
        self.assertLessEqual(set(own), set(helped))

    def test_a_read_sent_in_several_parts_is_saved_whole(self):
        shop, _, fake = self.setup_shop("Parts Shop")
        read = helper.claim(self.helper, 1, now=self.now)[0]
        reader = self.laptop_shop(read, fake)
        reader.part_limit = 300   # every page in a part of its own
        reader.run()
        read.refresh_from_db()
        self.assertGreater(read.parts, 3)
        self.assertEqual(helper.apply(read).error, "")
        self.assertEqual(len(self.listings(shop)), 3)

    def test_a_shop_that_refuses_is_asked_nothing_more_cools_down_and_keeps_its_stock(self):
        shop, base, fake = self.setup_shop("Refusing Shop")
        tin = make_product(self.pset, name="Prismatic Evolutions Mini Tin", product_type="tin")
        kept = make_listing(tin, shop, price="12.99", url=f"{base}/products/tin")
        fake.pages[f"{base}/collections/cards/products.json?limit=250&page=1"] = laptop.Answer(
            403, b"<html>Go away, you@example.com</html>", {"Retry-After": "900", "Set-Cookie": "secret"})
        read = helper.claim(self.helper, 1, now=self.now)[0]
        with self.assertLogs("catalogue", "WARNING") as logged:
            said = self.laptop_shop(read, fake).run()
        self.assertIn("said stop", said)
        self.assertNotIn(f"{base}/products/tin.js", fake.asked)
        line = next(line for line in logged.output if "HTTP 403 from" in line)
        self.assertIn("read by a laptop helper", line)
        self.assertIn("Retry-After: 900", line)
        self.assertNotIn("you@example.com", line)
        self.assertNotIn("secret", line)
        self.assertIsNotNone(shop_limits.cooling(base))
        with self.assertLogs("catalogue", "ERROR"):
            run = helper.apply(HelperRead.objects.get(pk=read.pk))
        self.assertIn("HTTP Error 403", run.error)
        kept.refresh_from_db()
        self.assertEqual(kept.availability, Listing.Availability.IN_STOCK)
        closed = HelperRead.objects.get(pk=read.pk)
        self.assertEqual(closed.status, HelperRead.Status.FAILED)
        self.assertTrue(closed.note.startswith("Not saved: the shop refused the helper with HTTP 403. "))
        # The shop is the server's for six hours: given back to this helper it would only be refused again.
        Retailer.objects.filter(pk=shop.pk).update(error_streak=0, backoff_until=None, next_read_at=self.now)
        later = self.now + timedelta(hours=2)
        self.assertNotIn(shop, helper.eligible(later, self.helper))
        self.assertIn(shop, helper.eligible(later))
        self.assertIn(shop, helper.eligible(self.now + helper.UNREACHABLE_REST + timedelta(hours=1), self.helper))

    def throttled_read(self, name="Busy Shop", now=None):
        """A read whose first product page was answered 429, as the laptop sends it."""
        shop, base, fake = self.setup_shop(name)
        fake.pages[f"{base}/collections/cards/products.json?limit=250&page=1"] = laptop.Answer(
            429, b"Too many requests", {"Retry-After": "900"})
        read = helper.claim(self.helper, 1, now=now or self.now)[0]
        return shop, base, fake, read

    def test_a_429_is_about_the_laptop_so_the_shop_has_no_failed_read_and_both_rest(self):
        """The owner's log, 15 Dec 2026: some 80 shops "Its last read failed ... the shop refused the helper with
        HTTP Error 429" in two hours, each on its first page."""
        shop, base, fake, read = self.throttled_read()
        tin = make_product(self.pset, name="Prismatic Evolutions Mini Tin", product_type="tin")
        kept = make_listing(tin, shop, price="12.99", url=f"{base}/products/tin")
        before = shop.last_ok_at
        with self.assertLogs("catalogue", "WARNING") as logged:
            self.laptop_shop(read, fake).run()
        # The shop said to come back in 900 seconds: the helper's rest is never shorter than that.
        self.assertTrue(any("rests for 15 minutes" in line for line in logged.output))
        self.assertEqual(fake.asked.count(f"{base}/collections/cards/products.json?limit=250&page=1"), 1)   # asked once
        read.refresh_from_db()
        shop.refresh_from_db()
        self.assertEqual(read.status, HelperRead.Status.THROTTLED)
        self.assertEqual(read.note, helper.THROTTLED_NOTE)
        self.assertFalse(helper.folder(read).exists())           # nothing kept to save
        self.assertFalse(list(helper.waiting()))                 # and nothing for the reader to do
        # The shop: no failed read, its stock as it was, and nothing asked of it from anywhere until it has rested.
        self.assertEqual((shop.error_streak, shop.last_ok_at), (0, before))
        self.assertIsNotNone(shop_limits.cooling(base))
        self.assertGreater(shop.backoff_until, timezone.now())
        self.assertFalse(ImportRun.objects.filter(retailer=shop).exists())
        kept.refresh_from_db()
        self.assertEqual(kept.availability, Listing.Availability.IN_STOCK)
        from catalogue import crawl

        light, why = crawl.light_for(shop, timezone.now(), False)
        self.assertEqual(light, crawl.OK)
        self.assertIn("resting until", why)
        # The helper: no shop for as long as the shop asked, then one page a second for an hour.
        self.helper.refresh_from_db()
        now = timezone.now()
        self.assertIsNotNone(self.helper.resting(now))
        self.shop("Another Shop")
        self.assertEqual(helper.claim(self.helper, 1, now=now), [])
        self.assertIsNotNone(self.helper.resting(now + Helper.REST_FIRST + timedelta(seconds=5)))
        after = now + timedelta(seconds=905)
        self.assertIsNone(self.helper.resting(after))
        self.assertEqual(self.helper.rate_now(after), Helper.SLOW_RATE)
        self.assertEqual(self.helper.rate_now(after + Helper.REST_FORGET), 2)
        self.assertEqual(len(helper.claim(self.helper, 1, now=after)), 1)

    def test_each_time_in_a_row_the_laptop_rests_twice_as_long_and_reads_at_once_count_once(self):
        now = timezone.now()
        _shop, _base, _fake, first = self.throttled_read("First Shop", now)
        _shop, _base, _fake, second = self.throttled_read("Second Shop", now)
        with self.assertLogs("catalogue", "WARNING"):
            until = helper.throttled(first, now)
            self.assertEqual(helper.throttled(second, now + timedelta(seconds=20)), until)   # the same moment
        self.assertEqual(until, now + timedelta(minutes=5))
        self.helper.refresh_from_db()
        self.assertEqual(self.helper.throttled_streak, 1)
        again = now + timedelta(minutes=8)
        _shop, _base, _fake, third = self.throttled_read("Third Shop", again)
        with self.assertLogs("catalogue", "WARNING"):
            self.assertEqual(helper.throttled(third, again), again + timedelta(minutes=10))
        self.helper.refresh_from_db()
        # Two hours without one takes two off the count.
        self.assertEqual(self.helper.slowed(again + timedelta(hours=2, minutes=1)), 0)

    def test_what_the_laptop_still_sends_of_a_throttled_read_is_not_kept(self):
        _shop, _base, _fake, read = self.throttled_read()
        with self.assertLogs("catalogue", "WARNING"):
            helper.throttled(read)
        read.refresh_from_db()
        self.assertEqual(helper.receive(read, gzip.compress(b""), last=True), 0)
        self.assertEqual(helper.plan(read, gzip.compress(b"")), {"listings": [], "extras": []})
        read.refresh_from_db()
        self.assertEqual(read.status, HelperRead.Status.THROTTLED)

    def test_a_shop_the_laptop_cannot_reach_goes_back_to_the_server(self):
        shop, base, fake = self.setup_shop("Far Shop")
        fake.pages[f"{base}/meta.json"] = laptop.Answer(0, error="timed out")
        read = helper.claim(self.helper, 1, now=self.now)[0]
        said = self.laptop_shop(read, fake).run()
        self.assertIn("handed back", said)
        read.refresh_from_db()
        shop.refresh_from_db()
        self.assertEqual(read.status, HelperRead.Status.HANDED_BACK)
        self.assertLessEqual(shop.next_read_at, timezone.now())
        # Due again for the server, but not this laptop's for six hours: it went round in circles before (the
        # owner's laptop, 14 Dec 2026). Another helper may take it, and so may this one once the six hours are up.
        later = timezone.now() + timedelta(minutes=1)
        self.assertEqual(helper.claim(self.helper, 5, now=later), [])
        other_key, other_hash = helper.new_key()
        other = Helper.objects.create(name="Desktop", key_hash=other_hash)
        self.assertTrue(helper.eligible(later, other).filter(pk=shop.pk).exists())
        self.assertTrue(helper.eligible(later + helper.UNREACHABLE_REST, self.helper).filter(pk=shop.pk).exists())

    def test_a_read_handed_back_because_the_helper_closed_is_not_held_against_the_shop(self):
        shop = self.shop("Closing Shop")
        read = helper.claim(self.helper, 1, now=self.now)[0]
        helper.hand_back(read, "Handed back by the helper: the helper was closed")
        self.assertTrue(helper.eligible(timezone.now(), self.helper).filter(pk=shop.pk).exists())

    def test_a_product_the_laptop_did_not_read_keeps_its_stock(self):
        shop, base, fake = self.setup_shop("Short Shop")
        tin = make_product(self.pset, name="Prismatic Evolutions Mini Tin", product_type="tin")
        kept = make_listing(tin, shop, price="12.99", url=f"{base}/products/tin")
        read = helper.claim(self.helper, 1, now=self.now)[0]
        reader = self.laptop_shop(read, fake)
        reader.extras = lambda urls: None   # the single products are never read
        reader.run()
        with self.assertLogs("catalogue", "WARNING"):
            run = helper.apply(HelperRead.objects.get(pk=read.pk))
        self.assertEqual(run.error, "")
        self.assertIn("the helper did not read it", run.log)
        kept.refresh_from_db()
        self.assertEqual(kept.availability, Listing.Availability.IN_STOCK)


class ApiTests(HelperCase):
    def post(self, path, body=b"{}", key=None, content_type="application/json"):
        return self.client.post(path, data=body, content_type=content_type,
                                HTTP_AUTHORIZATION=f"Bearer {key or self.key}")

    def test_without_a_known_key_nothing_is_done(self):
        self.shop()
        response = self.client.post(reverse("web:helper_claim"), data=b'{"want": 1, "protocol": 1}',
                                    content_type="application/json")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.post(reverse("web:helper_claim"), key="rrh_nope").status_code, 401)
        self.assertFalse(HelperRead.objects.exists())

    def test_claim_gives_jobs_with_their_pace_and_first_pages(self):
        shop = self.shop(request_gap_seconds=3)
        response = self.post(reverse("web:helper_claim"), json.dumps({"want": 2, "protocol": 1}).encode())
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(len(data["jobs"]), 1)
        job = data["jobs"][0]
        self.assertEqual(job["base"], shop.source_url.rstrip("/"))
        self.assertEqual(job["gap"], 3.0)
        self.assertEqual(job["first"][0], {"url": f"{job['base']}/meta.json"})
        self.assertEqual(data["agent"], importers.USER_AGENT)
        self.assertEqual(data["shops"], 4)
        self.assertEqual(data["rate"], 2)
        self.helper.refresh_from_db()
        self.assertIsNotNone(self.helper.last_seen_at)

    def test_a_resting_helper_is_told_so_given_no_shop_and_slowed(self):
        self.shop()
        now = timezone.now()
        Helper.objects.filter(pk=self.helper.pk).update(
            rest_until=now + timedelta(minutes=4), throttled_streak=1, throttled_at=now - timedelta(minutes=1),
            requests_per_second=10)   # a figure set before the most was three
        data = self.post(reverse("web:helper_claim"), json.dumps({"want": 2, "protocol": 1}).encode()).json()
        self.assertEqual(data["jobs"], [])
        self.assertEqual(data["rate"], 1)
        self.assertEqual(data["wait"], 60)
        self.assertIn("asked this computer to slow down (HTTP 429), so it rests for another 4 minutes, until",
                      data["message"])
        Helper.objects.filter(pk=self.helper.pk).update(rest_until=None, throttled_streak=0)
        data = self.post(reverse("web:helper_claim"), json.dumps({"want": 2, "protocol": 1}).encode()).json()
        self.assertEqual((len(data["jobs"]), data["rate"], data["message"]), (1, Helper.MOST_RATE, ""))

    def claim_data(self, want=2):
        return self.post(reverse("web:helper_claim"), json.dumps({"want": want, "protocol": 1}).encode()).json()

    def test_a_helper_given_nothing_is_told_why(self):
        """The owner, 15 Dec 2026, of a window that had said nothing since it started: "Does the new laptop helper not
        actually provide any logs anymore? Because it used to." """
        now = timezone.now()
        self.shop("Read Lately", next_read_at=now + timedelta(minutes=11, seconds=30))
        self.shop("Read Before", next_read_at=now + timedelta(minutes=40))
        self.shop("Failed", next_read_at=now - timedelta(minutes=5), error_streak=1)
        self.shop("Cooling", next_read_at=now - timedelta(minutes=5), backoff_until=now + timedelta(minutes=20))
        self.shop("Never Read", next_read_at=None, last_ok_at=None)
        self.shop("Website", source_type=Retailer.Source.WEBSITE, next_read_at=now - timedelta(minutes=5))
        data = self.claim_data()
        self.assertEqual(data["jobs"], [])
        self.assertEqual(data["message"], "Nothing for this computer to read right now: 2 shops it reads are up to "
                         "date, the next due in 12 minutes; 3 are left to the server (resting after a 429 or an "
                         "error, or not read yet).")
        self.assertEqual(self.claim_data(want=0)["message"], "")   # it asked for none (every shop held after a 429)
        # Pause all, its reads not yet saved, the shops, the ones left to the server, the ones in hand.
        with self.assertNumQueries(5):
            helper.idle_words(self.helper, now)
        Retailer.objects.filter(source_type=Retailer.Source.SHOPIFY).delete()
        self.assertEqual(self.claim_data()["message"],
                         "Nothing for this computer to read: RipRaptor has no Shopify shop a helper can read.")

    def test_a_helper_with_shops_in_hand_is_not_told_there_is_nothing(self):
        self.shop("Due Now")
        self.shop("Read Lately", next_read_at=timezone.now() + timedelta(minutes=30))
        first = self.claim_data()
        self.assertEqual((len(first["jobs"]), first["message"]), (1, ""))
        read = HelperRead.objects.get()
        # One in hand, nothing more due. A helper that says what it holds says what it reads in its own lines.
        again = self.post(reverse("web:helper_claim"), json.dumps(
            {"want": 2, "protocol": 1, "holding": [read.pk], "run": "1765800000000-aaaaaaaa"}).encode()).json()
        self.assertEqual((again["jobs"], again["message"]), ([], ""))
        cache.clear()
        # An older one cannot say, so it is told what RipRaptor has it down for: a closed window's may be among them.
        self.assertEqual(self.claim_data()["message"], "RipRaptor has 1 shop down as being read by this computer and "
                         "no other shop is due for it. Any left behind by a window that was closed go back 30 minutes "
                         "after they were taken.")
        HelperRead.objects.filter(pk=read.pk).update(status=HelperRead.Status.WAITING)
        self.assertEqual(self.claim_data()["message"], "Nothing for this computer to read right now: 1 shop it reads "
                         "is up to date, the next due in 30 minutes; 1 already read is waiting to be saved.")

    def test_a_helper_switched_off_or_under_pause_all_is_told_so(self):
        from . import crawl

        self.shop()
        crawl.pause_all()
        self.addCleanup(crawl.resume_all)
        self.assertEqual(self.claim_data()["message"],
                         "Pause all is on in RipRaptor, so no shop is read until Resume all is tapped.")
        crawl.resume_all()
        Helper.objects.filter(pk=self.helper.pk).update(is_active=False)
        self.assertEqual(self.claim_data()["message"], "This helper is switched off in Admin.")

    def claim_as(self, **said):
        return self.post(reverse("web:helper_claim"), json.dumps({"want": 1, "protocol": 1, **said}).encode())

    def test_the_window_started_last_reads_and_any_other_is_told_to_close(self):
        first, older, newer = "1765800000000-aaaaaaaa", "1765700000000-bbbbbbbb", "1765900000000-cccccccc"
        self.assertEqual(self.claim_as(run=first).status_code, 200)
        self.assertEqual(self.claim_as(run=first).status_code, 200)        # the same window, asking again
        refused = self.claim_as(run=older)
        self.assertEqual((refused.status_code, refused.json()["error"]), (409, helper.OTHER_WINDOW))
        self.assertEqual(self.claim_as().status_code, 409)                 # a helper from before 1.5, still open
        self.assertEqual(self.claim_as(run="nonsense").status_code, 409)
        self.assertEqual(self.claim_as(run=newer).status_code, 200)        # started after: it takes over
        self.assertEqual(self.claim_as(run=first).status_code, 409)
        cache.clear()                                                      # no window heard from for RUN_KEPT seconds
        self.assertEqual(self.claim_as().status_code, 200)

    def test_a_helper_names_the_reads_it_holds_and_the_rest_go_back(self):
        for number in range(3):
            self.shop(f"Shop {number}")
        run = "1765800000000-aaaaaaaa"
        jobs = self.post(reverse("web:helper_claim"),
                         json.dumps({"want": 2, "protocol": 1, "run": run, "holding": []}).encode()).json()["jobs"]
        self.assertEqual(len(jobs), 2)
        data = self.claim_as(run=run, holding=[jobs[0]["id"]]).json()
        self.assertEqual(len(data["jobs"]), 1)
        self.assertEqual(HelperRead.objects.get(pk=jobs[1]["id"]).status, HelperRead.Status.TIMED_OUT)
        self.assertEqual(HelperRead.objects.get(pk=jobs[0]["id"]).status, HelperRead.Status.READING)
        # What is not a list of ids is taken as an older helper's silence: nothing goes back for it.
        self.claim_as(run=run, holding="all of them", want=0)
        self.assertEqual(HelperRead.objects.filter(status=HelperRead.Status.READING).count(), 2)

    def test_an_older_helper_down_for_every_slot_is_told_so(self):
        for number in range(6):
            self.shop(f"Shop {number}")
        self.assertEqual(len(self.claim_data(want=4)["jobs"]), 4)
        # Its window was closed and started again: it holds nothing, asks for a shop, and every slot is taken.
        data = self.claim_data(want=1)
        self.assertEqual(data["jobs"], [])
        self.assertEqual(data["message"], "RipRaptor has 4 shops down as being read by this computer, every slot it "
                         "has, so it is given no more. Any left behind by a window that was closed go back 30 minutes "
                         "after they were taken.")

    def test_an_old_helper_is_told_to_download_again(self):
        response = self.post(reverse("web:helper_claim"), json.dumps({"want": 1, "protocol": 0}).encode())
        self.assertEqual(response.status_code, 409)

    def test_a_read_is_only_its_own_helpers_and_a_bad_part_hands_it_back(self):
        self.shop()
        read = helper.claim(self.helper, 1, now=self.now)[0]
        other_key, other_hash = helper.new_key()
        Helper.objects.create(name="Desktop", key_hash=other_hash)
        url = reverse("web:helper_pages", args=[read.pk])
        self.assertEqual(self.post(url, gzip.compress(b""), key=other_key, content_type="application/gzip").status_code,
                         404)
        response = self.post(url, b"not gzip", content_type="application/gzip")
        self.assertEqual(response.status_code, 400)
        read.refresh_from_db()
        self.assertEqual(read.status, HelperRead.Status.HANDED_BACK)

    def test_a_part_over_the_limit_is_refused_unread(self):
        self.shop()
        read = helper.claim(self.helper, 1, now=self.now)[0]
        response = self.client.post(reverse("web:helper_pages", args=[read.pk]), data=b"x",
                                    content_type="application/gzip", HTTP_AUTHORIZATION=f"Bearer {self.key}",
                                    CONTENT_LENGTH=str(helper.PART_BYTES + 1))
        self.assertEqual(response.status_code, 413)

    def test_only_post(self):
        response = self.client.get(reverse("web:helper_claim"), HTTP_AUTHORIZATION=f"Bearer {self.key}")
        self.assertEqual(response.status_code, 405)

    def test_hand_back(self):
        shop = self.shop()
        read = helper.claim(self.helper, 1, now=self.now)[0]
        response = self.post(reverse("web:helper_hand_back", args=[read.pk]), b'{"note": "closing"}')
        self.assertEqual(response.status_code, 200)
        read.refresh_from_db()
        self.assertEqual(read.status, HelperRead.Status.HANDED_BACK)
        self.assertIn("closing", read.note)
        shop.refresh_from_db()
        self.assertTrue(Retailer.due(timezone.now()).filter(pk=shop.pk).exists())

    def test_the_helpers_addresses_skip_the_visitor_check_and_the_bot_limit(self):
        self.assertTrue(botcheck.open_path("/api/helper/claim/"))
        self.assertTrue(bot_limit.always_answered("/api/helper/12/pages/"))


class ReaderTests(HelperCase):
    def setUp(self):
        super().setUp()
        from .models import CrawlerSettings

        CrawlerSettings.objects.create(pk=1, max_jobs=4, job_gap_seconds=0)
        lock = override_settings(RIPRAPTOR_CACHE_DIR=str(self.folder))
        lock.enable()
        self.addCleanup(lock.disable)
        self.import_lock = str(self.folder / "import.lock")

    def waiting_read(self, name="Saved Shop"):
        shop = self.shop(name, collection="cards")
        base = shop.source_url.rstrip("/")
        fake = FakeShop({f"{base}/collections/cards/products.json?limit=250&page=1": products(
            shop_product("box", "Pokemon Prismatic Evolutions Booster Bundle", "39.99"))})
        read = helper.claim(self.helper, 1, now=self.now)[0]
        self.laptop_shop(read, fake).run()
        return shop, HelperRead.objects.get(pk=read.pk)

    def test_the_reader_saves_a_helpers_read_first_and_never_asks_the_shop(self):
        from unittest import mock

        shop, read = self.waiting_read()
        self.shop("Due Shop")

        def no_network(url, *args, **kwargs):
            raise AssertionError(f"asked {url}")

        with mock.patch.object(worker, "IMPORT_LOCK", self.import_lock):
            reader = worker.Worker(fetch=None, page_pause=0)
            queue = reader.plan(timezone.now())
            self.assertEqual(queue[0].helped, read.pk)
            self.assertIn("read by Laptop", queue[0].label)
            with mock.patch.object(importers, "fetch", no_network):
                reader.queue = [queue[0]]
                reader.executor = worker.InlineExecutor()
                reader.dispatch(timezone.now(), spaced=False)
        read.refresh_from_db()
        shop.refresh_from_db()
        self.assertEqual(read.status, HelperRead.Status.SAVED)
        self.assertEqual(shop.error_streak, 0)
        self.assertGreater(shop.last_ok_at, self.now)
        self.assertEqual(Listing.objects.filter(retailer=shop).count(), 1)
        self.assertTrue(ImportRun.objects.filter(retailer=shop, error="").exists())

    def test_a_save_cut_short_by_a_restart_fails_and_the_shop_is_read_again(self):
        shop, read = self.waiting_read()
        helper.take_for_saving(read.pk)
        helper.restarted()
        read.refresh_from_db()
        shop.refresh_from_db()
        self.assertEqual(read.status, HelperRead.Status.FAILED)
        self.assertLessEqual(shop.next_read_at, timezone.now())

    def test_the_reader_panel_shows_each_helper(self):
        self.waiting_read()
        shown = reader_panel.build()["helpers"]
        self.assertEqual(shown[0]["name"], "Laptop")
        self.assertEqual(shown[0]["waiting"], 1)
        self.assertIn("last heard from", shown[0]["seen_words"])
        self.assertEqual(shown[0]["idle"], "Nothing for this computer to read right now: 1 already read is waiting "
                         "to be saved.")

    def test_the_reader_panel_says_why_a_running_helper_has_nothing(self):
        self.shop("Read Lately", next_read_at=self.now + timedelta(minutes=30))
        Helper.objects.filter(pk=self.helper.pk).update(last_seen_at=self.now)
        [shown] = reader_panel.build(self.now)["helpers"]
        self.assertEqual(shown["idle"], "Nothing for this computer to read right now: 1 shop it reads is up to date, "
                         "the next due in 30 minutes.")
        Helper.objects.filter(pk=self.helper.pk).update(last_seen_at=self.now - timedelta(minutes=5))
        self.assertEqual(reader_panel.build(self.now)["helpers"][0]["idle"], "")   # closed: last heard from says so
        Helper.objects.filter(pk=self.helper.pk).update(last_seen_at=self.now,
                                                        rest_until=self.now + timedelta(minutes=5))
        self.assertEqual(reader_panel.build(self.now)["helpers"][0]["idle"], "")   # resting has a line of its own


class AdminTests(HelperCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", "owner@example.com", "pw")
        self.client.force_login(self.owner)

    def test_adding_a_helper_shows_its_key_once(self):
        response = self.client.post(reverse("admin:catalogue_helper_add"), {
            "name": "Desktop", "is_active": "on", "max_shops": "8", "requests_per_second": "2"}, follow=True)
        made = Helper.objects.get(name="Desktop")
        shown = [str(message) for message in response.context["messages"]]
        self.assertEqual(len(shown), 2)
        key = shown[0].split("<code>")[1].split("</code>")[0]
        self.assertEqual(helper.hash_key(key), made.key_hash)
        again = self.client.get(reverse("admin:catalogue_helper_change", args=[made.pk]))
        self.assertNotContains(again, key)

    def test_the_download_is_set_to_this_site(self):
        response = self.client.get(reverse("admin:catalogue_helper_download"))
        self.assertEqual(response["Content-Type"], "application/zip")
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        names = archive.namelist()
        self.assertIn("RipRaptor helper/Start RipRaptor helper.bat", names)
        script = archive.read("RipRaptor helper/ripraptor_helper.py").decode()
        self.assertIn(f'SITE = "{settings.RIPRAPTOR_SITE_URL}"', script)


class LaptopScriptTests(TestCase):
    def test_a_listing_ends_as_the_importer_ends_it(self):
        base = "https://card-shop.example"
        many = [shop_product(f"p{n}", f"Pokemon Product {n}") for n in range(250)]
        fake = FakeShop({f"{base}/collections/x/products.json?limit=250&page=1": products(*many),
                         f"{base}/collections/x/products.json?limit=250&page=2": products(*many[100:103])})
        reader = laptop.Shop({"id": 1, "shop": "S", "base": base, "first": []}, None, NoPace(), "agent",
                             helper.PART_BYTES, helper.PAGE_BYTES, get=fake.get, wait=lambda s: None)
        reader.listing({"listing": f"{base}/collections/x/products.json", "key": "products", "most": 20,
                        "until": helper.SHORT})
        self.assertEqual(len(fake.asked), 2)   # page 2 has fewer than 250: the end
        fake.asked.clear()
        reader.listing({"listing": f"{base}/collections/x/products.json", "key": "products", "most": 400,
                        "until": helper.EMPTY, "seen": True})
        self.assertEqual(fake.asked, [f"{base}/collections/x/products.json?limit=250&page=3"])   # 1 and 2 kept
        self.assertIn("p0", reader.handles)

    def test_a_busy_shop_is_asked_again_and_a_429_holds_every_shop(self):
        base = "https://card-shop.example"
        answers = [laptop.Answer(503, b"", {}), laptop.Answer(429, b"", {"Retry-After": "5"}), laptop.Answer(200, b"{}")]
        waits = []
        pace = NoPace()
        reader = laptop.Shop({"id": 1, "shop": "S", "base": base, "first": []}, None, pace, "agent",
                             helper.PART_BYTES, helper.PAGE_BYTES, get=lambda *a: answers.pop(0), wait=waits.append)
        with mock.patch("builtins.print"):
            record = reader.fetch(f"{base}/meta.json")
        # The busy answer (503) is asked again after a wait. The 429 never is: the page that would have answered is
        # not asked for (the owner, 15 Dec 2026: "stop shop on 429 no retry loop").
        self.assertEqual((record["status"], record["retry_after"]), (429, 5.0))
        self.assertEqual(len(answers), 1)
        self.assertNotIn(5.0, waits)                     # no wait to ask the same page again
        self.assertEqual(pace.held, laptop.HOLD_AFTER_429)
        self.assertNotIn(429, laptop.RETRY_STATUSES)

    def test_the_pace_starts_gently_climbs_while_all_is_well_and_halves_on_a_429(self):
        clock = [1000.0]
        waits = []

        def wait(seconds):
            waits.append(seconds)
            clock[0] += seconds

        pace = laptop.Pace(laptop.START_RATE, clock=lambda: clock[0], wait=wait)
        pace.allow(3)
        self.assertEqual(pace.rate, 1.0)                 # never straight to what RipRaptor allows
        for _ in range(3):
            clock[0] += laptop.CLEAN_FOR
            pace.turn()
        self.assertEqual(pace.rate, 1.75)                # a quarter more for each clean minute
        for _ in range(20):
            clock[0] += laptop.CLEAN_FOR
            pace.turn()
        self.assertEqual(pace.rate, 3.0)                 # and never past the allowance
        pace.hold(60)
        self.assertEqual((pace.rate, pace.held()), (1.5, 60.0))
        pace.hold(60)                                    # the answers already on their way: the same 429
        self.assertEqual((pace.rate, pace.held()), (1.5, 60.0))
        waits.clear()
        pace.turn()
        self.assertEqual(waits, [60.0])                  # nobody is asked anything until the hold is over
        pace.hold(60)                                    # again straight after: twice as long, half the pace again
        self.assertEqual((pace.rate, pace.held()), (0.75, 120.0))
        for _ in range(6):
            pace.hold(60)
            clock[0] += pace.held()
        self.assertEqual(pace.rate, laptop.LEAST_RATE)
        self.assertLessEqual(pace.held(), laptop.HOLD_LONGEST)
        pace.allow(1)
        self.assertEqual(pace.top, 1.0)

    def test_what_the_window_says_is_kept_in_a_file_and_never_the_key(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        clock = [100.0]
        blocker = Path(folder.name) / "a file, not a folder"
        blocker.write_text("")
        logs = Path(folder.name) / "logs"
        journal = laptop.Journal([str(blocker / "inside"), str(logs)], clock=lambda: clock[0])
        path = logs / laptop.LOG_NAME
        self.assertEqual(journal.path, str(path))       # the first folder that can be written
        kept, laptop.JOURNAL = laptop.JOURNAL, journal
        self.addCleanup(setattr, laptop, "JOURNAL", kept)
        clock[0] += 75
        self.assertEqual(journal.quiet_for(), 75)
        with mock.patch("builtins.print") as shown:
            laptop.say("Reading Card Shop")
        self.assertRegex(shown.call_args[0][0], r"^\d\d:\d\d:\d\d  Reading Card Shop$")
        self.assertEqual(journal.quiet_for(), 0)
        self.assertRegex(path.read_text(), r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d  Reading Card Shop\n$")
        path.write_text("x" * (laptop.LOG_MOST + 1))    # a big file is put aside and a new one started
        with mock.patch("builtins.print"):
            laptop.say("Still here")
        self.assertEqual(len(path.read_text().splitlines()), 1)
        self.assertEqual((logs / laptop.LOG_OLDER).stat().st_size, laptop.LOG_MOST + 1)
        script = (settings.BASE_DIR / "helper" / "ripraptor_helper.py").read_text()
        self.assertNotIn("say(key", script)
        self.assertNotIn("say(f\"{key", script)
        nowhere = laptop.Journal([str(blocker / "inside")])
        self.assertIsNone(nowhere.path)
        nowhere.keep("said to the window only")         # no file: never an error

    def test_the_window_is_never_silent_for_long(self):
        class Reading:
            def __init__(self, name, pages):
                self.job, self.pages_read = {"shop": name}, pages

        clock = [1000.0]
        pace = laptop.Pace(laptop.START_RATE, clock=lambda: clock[0], wait=lambda seconds: None)
        self.assertEqual(laptop.status_words([Reading("Card Shop", 12), Reading("Box Shop", 1)], pace),
                         "Still reading 2 shops: Card Shop (12 pages), Box Shop (1 page). Pace: 1 page a second.")
        many = [Reading(f"Shop {n}", 3) for n in range(8)]
        self.assertIn("Shop 5 (3 pages) and 2 more. Pace:", laptop.status_words(many, pace))
        told = "Nothing for this computer to read right now: 4 shops it reads are up to date."
        self.assertEqual(laptop.status_words([], pace, told), told)
        self.assertEqual(laptop.status_words([], pace),
                         "Nothing to read right now. Asking RipRaptor again every half minute.")
        self.assertEqual(pace.hold(60), 60)
        self.assertEqual(pace.hold(60), 0)                # the same 429: nothing new to say
        self.assertEqual(laptop.status_words([], pace, told),
                         told + " Every shop waits another 60 seconds after a shop said 429.")

    def test_a_429_is_said_in_the_window_once(self):
        base = "https://card-shop.example"
        clock = [1000.0]
        pace = laptop.Pace(laptop.START_RATE, clock=lambda: clock[0], wait=lambda seconds: None)
        answers = [laptop.Answer(429, b"", {"Retry-After": "120"}), laptop.Answer(200, b"{}")]
        reader = laptop.Shop({"id": 1, "shop": "Card Shop", "base": base, "first": []}, None, pace, "agent",
                             helper.PART_BYTES, helper.PAGE_BYTES, get=lambda *a: answers.pop(0),
                             wait=lambda seconds: None)
        with mock.patch("builtins.print") as shown:
            reader.fetch(f"{base}/collections/cards/products.json?limit=250&page=1")
        lines = [call[0][0] for call in shown.call_args_list]
        self.assertEqual(len(lines), 1)
        # The code, the shop, the page and what the shop asked for; the window and the log add the time.
        self.assertRegex(lines[0], r"^\d\d:\d\d:\d\d  HTTP 429 from Card Shop at "
                         r"/collections/cards/products\.json\?limit=250&page=1 \(Retry-After: 120 seconds\)\. Nothing is "
                         r"asked of any shop for 120 seconds, and the pace is now 0\.5 pages a second\.$")
        self.assertEqual(len(answers), 1)                 # not asked again
        self.assertEqual(pace.held(), 120.0)              # the shop's own Retry-After, longer than ours

    def test_one_429_stops_every_shop_in_hand_without_another_request(self):
        """The owner's log, 15 Dec 2026: ten shops "said stop (HTTP 429)" inside a minute, each after walking into a
        429 of its own."""
        clock = [1000.0]
        pace = laptop.Pace(laptop.START_RATE, clock=lambda: clock[0], wait=lambda seconds: None)
        asked, handed_back = [], []

        class Listening:
            def hand_back(self, read_id, note):
                handed_back.append((read_id, note))

        def get(url, agent, page_bytes):
            asked.append(url)
            return laptop.Answer(200, b"{}")

        other = laptop.Shop({"id": 2, "shop": "Other Shop", "base": "https://other-shop.example",
                             "first": [{"url": "https://other-shop.example/meta.json"}]}, Listening(), pace, "agent",
                            helper.PART_BYTES, helper.PAGE_BYTES, get=get, wait=lambda seconds: None)
        self.assertEqual(pace.hold(60), 60)               # another shop is told 429 while this one is in hand
        self.assertEqual(other.run(), "Other Shop: handed back to RipRaptor (another shop said HTTP 429, so this "
                         "computer asked this one nothing more)")
        self.assertEqual(asked, [])
        self.assertEqual(handed_back[0][0], 2)
        self.assertFalse(other.clean)
        # A shop taken after that 429 reads as usual.
        later = laptop.Shop({"id": 3, "shop": "Later Shop", "base": "https://later-shop.example", "first": []},
                            Listening(), pace, "agent", helper.PART_BYTES, helper.PAGE_BYTES, get=get,
                            wait=lambda seconds: None)
        later.polite_turn()

    def test_five_shops_are_read_one_at_a_time_before_any_full_run(self):
        """The owner, 15 Dec 2026: "Test with 5 shops first, then full run only if clean." """
        staged = laptop.Staged()
        self.assertEqual(laptop.TEST_SHOPS, 5)
        self.assertTrue(staged.testing())
        self.assertEqual((staged.want(8, 0), staged.want(8, 1), staged.want(0, 0)), (1, 0, 0))   # one at a time
        for number in range(1, 5):
            self.assertEqual(staged.read_clean(8), f"Test: {number} of 5 shops read with no refusal.")
        self.assertEqual(staged.read_clean(8), "Test passed: 5 shops read with no refusal. Starting the full run, up to "
                         "8 shops at once.")
        self.assertFalse(staged.testing())
        self.assertEqual((staged.want(8, 0), staged.want(5, 3), staged.want(-1, 9)), (8, 5, 0))
        self.assertIsNone(staged.read_clean(8))
        self.assertIn("Full run stopped: a shop said HTTP 429.", staged.refused())
        self.assertTrue(staged.testing())                 # and the test starts again
        self.assertEqual(staged.want(8, 0), 1)
        staged.read_clean(8)
        self.assertIn("Test stopped: a shop said HTTP 429. The full run is not started.", staged.refused())
        self.assertEqual(staged.clean, 0)

    def test_the_helper_names_its_window_and_the_reads_it_holds_with_every_claim(self):
        sent = []

        class Listening(laptop.Server):
            def post(self, path, body, content_type, query=""):
                sent.append(json.loads(body))
                return {}

        server = Listening("https://testserver", "rrh_key")
        server.claim(2, [9, 4], "1765800000000-aaaaaaaa")
        server.claim(1)
        self.assertEqual(sent[0], {"want": 2, "protocol": 1, "version": laptop.VERSION, "holding": [4, 9],
                                   "run": "1765800000000-aaaaaaaa"})
        self.assertEqual(sent[1], {"want": 1, "protocol": 1, "version": laptop.VERSION})
        run = laptop.new_run(clock=lambda: 1765800000.5)
        self.assertRegex(run, r"^1765800000500-[0-9a-f]{8}$")
        self.assertIsNotNone(helper.RUN_RE.match(run))
        self.assertIsNotNone(helper.RUN_RE.match(laptop.new_run()))

    def test_a_window_just_started_says_it_holds_nothing(self):
        asked = []

        class Closing:
            def __init__(self, *args, **kwargs):
                pass

            def claim(self, want, holding=None, run=""):
                asked.append((want, holding, run))
                raise KeyboardInterrupt

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(setattr, laptop, "JOURNAL", laptop.JOURNAL)
        with mock.patch.object(laptop, "Server", Closing), mock.patch.object(laptop, "log_folders", lambda key: [folder.name]), \
                mock.patch.object(laptop, "load_key", lambda path, forget=False: "rrh_key"), mock.patch("builtins.print"):
            self.assertEqual(laptop.main([]), 0)
        [(want, holding, run)] = asked
        self.assertEqual((want, holding), (1, []))
        self.assertIsNotNone(helper.RUN_RE.match(run))
        self.assertIn("Stopping", (Path(folder.name) / laptop.LOG_NAME).read_text())

    def test_a_reset_connection_is_told_from_a_shop_that_does_not_answer(self):
        import urllib.error

        reset = urllib.error.URLError(ConnectionResetError(10054, "An existing connection was forcibly closed by the "
                                                                   "remote host"))
        self.assertTrue(laptop.cut_off(reset))
        self.assertFalse(laptop.cut_off(urllib.error.URLError(TimeoutError("timed out"))))
        # Asked once more after a short wait; cut off again, the shop is left to the server. Nothing waits but it.
        pace = NoPace()
        waits = []
        answers = [laptop.Answer(0, error="reset", cut_off=True), laptop.Answer(0, error="reset", cut_off=True),
                   laptop.Answer(200, b"{}")]
        reader = laptop.Shop({"id": 1, "shop": "S", "base": "https://card-shop.example", "first": []}, None, pace,
                             "agent", helper.PART_BYTES, helper.PAGE_BYTES, get=lambda *a: answers.pop(0),
                             wait=waits.append)
        record = reader.fetch("https://card-shop.example/meta.json")
        self.assertEqual(record["status"], 0)
        self.assertIn("cut the connection off", record["note"])
        self.assertEqual(waits[0], laptop.CUT_RETRY_WAIT)   # then only the shop's own second between requests
        self.assertFalse(hasattr(pace, "held"))
        self.assertEqual(len(answers), 1)   # never asked a third time
        answers[:] = [laptop.Answer(0, error="reset", cut_off=True), laptop.Answer(200, b"{}")]
        self.assertEqual(reader.fetch("https://card-shop.example/meta.json")["status"], 200)

    def test_only_public_https_addresses_are_read(self):
        answer = laptop.web_get("http://card-shop.example/meta.json", "agent", 100)
        self.assertEqual(answer.status, 0)
        self.assertFalse(laptop.public_host("localhost"))
        self.assertFalse(laptop.public_host("127.0.0.1"))
