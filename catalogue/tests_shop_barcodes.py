"""Shopify shops' barcodes, read from each product's own data (catalogue/shop_barcodes.py). The owner, 8 Dec 2026:
"Barcodes appear on most tcg products they get printed on the box by the manufacturer. We need to find these they
must exist." Shopify's products.json carries no barcode key at all; /products/<handle>.js does."""

import json
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from . import barcodes, crawl, crawl_gate, shop_barcodes
from .importers import ImportError_, Offer, apply_offers
from .models import Listing, Product, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set

PACK = "820650859281"          # Zatu's Surging Sparks booster pack, 8 Dec 2026
BOX = "0820650851230"
OTHER = "5012345000015"


def js(*variants):
    """A /products/<handle>.js answer with these variants: (id, barcode) pairs."""
    return json.dumps({"title": "A product", "variants": [{"id": pk, "title": f"V{pk}", "price": 899,
                                                           "available": True, "barcode": code}
                                                          for pk, code in variants]}).encode()


class Clock:
    """A clock the reader's sleeps move on, so a run takes no real time."""

    def __init__(self):
        self.now = 1000.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(round(seconds, 3))
        self.now += seconds


class BarcodeInTests(TestCase):
    def test_the_listings_variant_or_the_pages_only_one(self):
        self.assertEqual(shop_barcodes.barcode_in(json.loads(js((1, PACK))), "https://s.example/products/p"), PACK)
        two = json.loads(js((1, PACK), (2, BOX)))
        self.assertEqual(shop_barcodes.barcode_in(two, "https://s.example/products/p?variant=2"), BOX)
        # Several variants and the address names none: no telling which is the listing's.
        self.assertEqual(shop_barcodes.barcode_in(two, "https://s.example/products/p"), "")
        # A variant the page no longer has, a malformed barcode, none at all.
        self.assertEqual(shop_barcodes.barcode_in(two, "https://s.example/products/p?variant=9"), "")
        for code in ("820650859282", "123", "", None):
            with self.subTest(code=code):
                self.assertEqual(shop_barcodes.barcode_in(json.loads(js((1, code))), "https://s.example/products/p"), "")
        self.assertEqual(shop_barcodes.barcode_in({"variants": "nonsense"}, "https://s.example/products/p"), "")


class ReadTests(TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        patch = mock.patch.object(crawl_gate, "folder", return_value=folder)
        patch.start()
        self.addCleanup(patch.stop)
        self.set = make_set(make_game())
        self.zatu = make_retailer("Zatu", source_type=Retailer.Source.SHOPIFY, website="https://zatu.example/")
        self.kirton = make_retailer("Kirton Games", source_type=Retailer.Source.SHOPIFY, website="https://kirton.example/")
        self.pack = make_product(self.set, name="Surging Sparks Booster Pack", product_type="booster_pack")
        self.box = make_product(self.set, name="Surging Sparks Booster Box", product_type="booster_box", ean=BOX)
        self.pack_at_zatu = make_listing(self.pack, self.zatu, price="4.29",
                                         url="https://zatu.example/products/surging-sparks-booster-pack")
        self.box_at_zatu = make_listing(self.box, self.zatu, price="99.99",
                                        url="https://zatu.example/products/surging-sparks-booster-box")
        self.pack_at_kirton = make_listing(self.pack, self.kirton, price="4.49",
                                           url="https://kirton.example/products/ss-pack?variant=7")
        self.answers = {
            "https://zatu.example/products/surging-sparks-booster-pack.js": js((1, PACK)),
            "https://zatu.example/products/surging-sparks-booster-box.js": js((1, BOX)),
            "https://kirton.example/products/ss-pack.js": js((6, OTHER), (7, PACK)),
        }
        self.asked = []
        self.clock = Clock()

    def fetch(self, url):
        self.asked.append(url)
        answer = self.answers.get(url)
        if isinstance(answer, Exception):
            raise answer
        if answer is None:
            raise ImportError_(f"Could not fetch {url}: HTTP Error 404: Not Found")
        return answer

    def read(self, **more):
        return shop_barcodes.read(fetch=self.fetch, sleep=self.clock.sleep, clock=self.clock, **more)

    def test_each_page_gives_its_barcode_and_the_tidy_then_gives_the_product_its_own(self):
        run = self.read()
        self.assertEqual((run.asked, run.found, run.none, run.gone, run.failed), (3, 3, 0, 0, 0))
        self.assertEqual(Listing.objects.get(pk=self.pack_at_zatu.pk).shop_ean, PACK)
        self.assertEqual(Listing.objects.get(pk=self.pack_at_kirton.pk).shop_ean, PACK)   # its own variant's
        self.assertIsNotNone(Listing.objects.get(pk=self.pack_at_zatu.pk).barcode_read_at)
        self.assertEqual(barcodes.learn(), [(Product.objects.get(pk=self.pack.pk), PACK)])
        self.assertEqual(Product.objects.get(pk=self.pack.pk).ean, PACK)
        self.assertIn("3 product pages read for their barcode: 3 gave one", run.words())
        # Nothing left to read: a listing with a barcode is never asked again.
        self.assertEqual(self.read().asked, 0)

    def test_products_with_no_barcode_go_first_and_the_shops_take_turns(self):
        self.assertEqual([pk for pk, _url, _shop in shop_barcodes.due()],
                         [self.pack_at_zatu.pk, self.pack_at_kirton.pk, self.box_at_zatu.pk])
        self.read()
        self.assertEqual(self.asked, ["https://zatu.example/products/surging-sparks-booster-pack.js",
                                      "https://kirton.example/products/ss-pack.js",
                                      "https://zatu.example/products/surging-sparks-booster-box.js"])
        # Half a second between any two requests; a second between two to one shop.
        self.assertEqual(self.clock.slept, [0.5, 0.5])

    def test_a_page_with_none_is_asked_again_after_sixty_days(self):
        self.answers["https://zatu.example/products/surging-sparks-booster-pack.js"] = js((1, ""))
        self.assertEqual(self.read().none, 1)
        listing = Listing.objects.get(pk=self.pack_at_zatu.pk)
        self.assertIn(listing.shop_ean, (None, ""))
        self.assertIsNotNone(listing.barcode_read_at)
        self.assertNotIn(self.pack_at_zatu.pk, [pk for pk, *_rest in shop_barcodes.due()])
        later = timezone.now() + shop_barcodes.READ_AGAIN + timedelta(hours=1)
        self.assertIn(self.pack_at_zatu.pk, [pk for pk, *_rest in shop_barcodes.due(later)])

    def test_only_shopify_shops_read_now_are_asked(self):
        website = make_retailer("Solent Cards", source_type=Retailer.Source.WEBSITE)
        ebay = make_retailer("eBay", source_type=Retailer.Source.EBAY)
        make_listing(self.pack, website, price="4.10", url="https://solent.example/products/pack")
        make_listing(self.pack, ebay, price="3.90", url="https://www.ebay.co.uk/itm/1")
        paused = make_retailer("Paused Shop", source_type=Retailer.Source.SHOPIFY, reading_paused=True)
        waiting = make_retailer("Waiting Shop", source_type=Retailer.Source.SHOPIFY,
                                backoff_until=timezone.now() + timedelta(hours=1))
        off = make_retailer("Off Shop", source_type=Retailer.Source.SHOPIFY, is_active=False)
        for shop in (paused, waiting, off):
            make_listing(self.pack, shop, price="4.20", url=f"{shop.website}products/pack")
        hidden = make_product(self.set, name="Surging Sparks Mini Tin", product_type="tin", is_active=False)
        make_listing(hidden, self.zatu, price="9.99", url="https://zatu.example/products/tin")
        bundle = make_product(self.set, name="Surging Sparks Booster Bundle", product_type="bundle")
        make_listing(bundle, self.zatu, price="5.00", url="https://zatu.example/collections/all")   # not a product page
        self.assertEqual(len(shop_barcodes.due()), 3)

    def test_a_gone_page_is_not_marked_and_a_failing_shop_is_left_for_the_run(self):
        for number in range(4):
            listing = make_listing(make_product(self.set, name=f"Surging Sparks Sleeved Booster {number}",
                                                product_type="booster_pack"),
                                   self.kirton, price="5.00", url=f"https://kirton.example/products/sleeved-{number}")
            self.answers[f"https://kirton.example/products/sleeved-{number}.js"] = ImportError_(
                "Could not fetch: HTTP Error 429: Too Many Requests")
        self.answers["https://kirton.example/products/ss-pack.js"] = ImportError_("Could not fetch: HTTP Error 429: Too Many Requests")
        del self.answers["https://zatu.example/products/surging-sparks-booster-box.js"]   # 404
        run = self.read()
        self.assertEqual((run.found, run.gone, run.failed), (1, 1, 3))
        self.assertEqual(run.shops_left, {self.kirton.pk})
        self.assertEqual(len([url for url in self.asked if "kirton" in url]), 3)   # then left
        # Neither a gone page nor a failed one is marked: both are asked again next hour.
        self.assertIsNone(Listing.objects.get(pk=self.box_at_zatu.pk).barcode_read_at)
        self.assertIsNone(Listing.objects.get(pk=listing.pk).barcode_read_at)
        self.assertIsNone(Listing.objects.get(pk=self.pack_at_kirton.pk).barcode_read_at)
        # An answer that is not a product counts as a failure too.
        self.answers["https://zatu.example/products/surging-sparks-booster-box.js"] = b"<html>Busy</html>"
        self.assertEqual(self.read().failed, 4)

    def test_it_keeps_to_pause_all_and_to_its_time(self):
        crawl.pause_all()
        run = self.read()
        self.assertEqual((run.asked, run.stopped), (0, "Pause all is on: the rest are read next hour."))
        crawl.resume_all()
        with mock.patch.object(shop_barcodes, "BUDGET_SECONDS", 0.4):
            run = self.read()
        self.assertEqual(run.asked, 2)
        self.assertEqual(run.stopped, "Out of time: the rest are read next hour.")

    def test_a_dry_run_saves_nothing_and_the_reader_counts_it_as_a_job(self):
        seen = []
        real = crawl_gate.reading

        def reading(name, where=None):
            seen.append(name)
            return real(name, where)

        with mock.patch.object(crawl_gate, "reading", side_effect=reading):
            run = self.read(dry_run=True)
        self.assertEqual((run.asked, run.found), (3, 3))
        self.assertEqual(seen, ["barcode read"])
        self.assertFalse(Listing.objects.exclude(shop_ean__isnull=True).exclude(shop_ean="").exists())
        self.assertFalse(Listing.objects.filter(barcode_read_at__isnull=False).exists())

    def test_a_whole_shop_read_keeps_the_barcode_its_list_never_carries(self):
        self.read()
        # Shopify's products.json: the same page, no barcode key.
        apply_offers(self.zatu, [Offer(title="Surging Sparks Booster Pack", url=self.pack_at_zatu.url,
                                       price=Decimal("3.99"))], complete=False)
        listing = Listing.objects.get(pk=self.pack_at_zatu.pk)
        self.assertEqual((listing.price, listing.shop_ean), (Decimal("3.99"), PACK))
        # A read that does give one gives the one it gives.
        apply_offers(self.zatu, [Offer(title="Surging Sparks Booster Pack", url=self.pack_at_zatu.url,
                                       price=Decimal("3.99"), ean="0" + PACK)], complete=False)
        self.assertEqual(Listing.objects.get(pk=self.pack_at_zatu.pk).shop_ean, "0" + PACK)

    def test_a_page_whose_barcode_is_known_goes_to_that_product_whatever_the_shop_calls_it(self):
        # The owner, 8 Dec 2026, of a row of duplicate tins: "can't we at least do barcode or SKU or something that's a
        # unique identifier that Shopify has?" A shop's own SKU is its own; the maker's barcode is every shop's.
        tin = make_product(self.set, name="Mega Charizard X ex Tin", product_type="tin", ean="0196214146648")
        url = "https://kirton.example/products/mega-charizard-tin-artwork?variant=11"
        page = make_product(self.set, name="Mega Charizard Ex Tin ARTWORK 1", product_type="tin")
        make_listing(page, self.kirton, price="19.99", url=url, shop_ean="196214146648")
        # Shopify's products.json: the shop's own name for it, no barcode.
        apply_offers(self.kirton, [Offer(title="Mega Charizard Ex Tin (ARTWORK 1)", url=url, price=Decimal("18.99"),
                                         variant="ARTWORK 1")], complete=False)
        listing = Listing.objects.get(product=tin, retailer=self.kirton)
        self.assertEqual((listing.url, listing.price, listing.shop_ean), (url, Decimal("18.99"), "196214146648"))
        # A page that never gave one is matched as before, by its link.
        self.assertEqual(Listing.objects.get(pk=self.pack_at_kirton.pk).product_id, self.pack.pk)

    def test_the_command_says_what_it_read(self):
        out = StringIO()
        with mock.patch.object(shop_barcodes, "read", return_value=shop_barcodes.Run(asked=4, found=3, none=1)):
            call_command("read_barcodes", stdout=out)
        self.assertIn("4 product pages read for their barcode: 3 gave one, 1 gave none, 0 are gone", out.getvalue())
        out = StringIO()
        with mock.patch.object(shop_barcodes, "read", return_value=shop_barcodes.Run()):
            call_command("read_barcodes", stdout=out)
        self.assertIn("No product page is waiting to be read for its barcode.", out.getvalue())

    def test_the_barcodes_page_says_a_product_is_being_read_until_it_is(self):
        found = {row["pk"]: row["why"] for row in barcodes.gap()["missing"]}
        self.assertEqual(found[self.pack.pk], barcodes.UNREAD)
        self.answers["https://zatu.example/products/surging-sparks-booster-pack.js"] = js((1, ""))
        self.answers["https://kirton.example/products/ss-pack.js"] = js((7, ""))
        self.read()
        found = {row["pk"]: row["why"] for row in barcodes.gap()["missing"]}
        self.assertEqual(found[self.pack.pk], barcodes.NONE_GIVEN)
