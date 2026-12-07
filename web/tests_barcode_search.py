"""Searching by a barcode or a shop's stock code, and the search boxes' scan button (catalogue/codes.py,
web/static/js/scan.js). The owner, 7 Dec 2026: "You should be able to search by barcode and sku. Also add a barcode scan
button to the search"."""

from decimal import Decimal

from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from catalogue import codes, importers
from catalogue.importers import Offer, apply_offers, feed_offers, product_offers
from catalogue.models import Listing, Product, Retailer, SiteLook
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from content.registry import REGISTRY

ETB = "0820650857836"     # an EAN-13 with a leading zero
ETB_UPC = "820650857836"  # the same barcode as a 12-digit UPC
TIN = "5012345678900"


def static_text(path):
    with open(finders.find(path), encoding="utf-8") as handle:
        return handle.read()


class CodeTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.shop = make_retailer("Harbour Games", source_type=Retailer.Source.SHOPIFY,
                                  source_url="https://harbour.example/")
        self.quay = make_retailer("Quay Cards")
        game = make_game()
        self.set = make_set(game)
        self.etb = make_product(self.set, ean=ETB)
        make_listing(self.etb, self.shop, price="52.00")
        # A product with no barcode of ours: one shop sells it under a barcode and a stock code.
        self.tin = make_product(self.set, name="Togepi Mini Tin", product_type="tin")
        listing = make_listing(self.tin, self.quay, price="9.99", shop_ean=TIN)
        Listing.objects.filter(pk=listing.pk).update(shop_sku="POK-85951", shop_sku_key="pok85951")

    def search(self, query, **more):
        return self.client.get(reverse("web:search"), {"q": query, **more})

    def listed(self, response):
        return [product.name for product, _summary in response.context["cards"]]


class BarcodeTests(CodeTestCase):
    def test_what_reads_as_a_barcode(self):
        self.assertEqual(codes.barcode(ETB), ETB)
        self.assertEqual(codes.barcode(" 5 012345 678900 "), TIN)
        self.assertEqual(codes.barcode("5012345-678900"), TIN)
        self.assertEqual(codes.barcode("12345678"), "12345678")
        for words in ("151", "123456789", "op10", "5012345678900 tin", "", "50123456789001234"):
            with self.subTest(words=words):
                self.assertEqual(codes.barcode(words), "")
        # A UPC and the EAN it is with a zero in front are one barcode.
        self.assertIn(ETB, codes.barcode_forms(ETB_UPC))
        self.assertIn(ETB_UPC, codes.barcode_forms(ETB))

    def test_our_barcode_opens_the_product(self):
        self.assertRedirects(self.search(ETB), self.etb.get_absolute_url(), fetch_redirect_response=False)
        self.assertRedirects(self.search(ETB_UPC), self.etb.get_absolute_url(), fetch_redirect_response=False)
        self.assertRedirects(self.search("0 820650 857836", via="box"), self.etb.get_absolute_url(),
                             fetch_redirect_response=False)

    def test_a_shops_barcode_opens_the_product_it_sells_under_it(self):
        self.assertEqual(self.tin.ean, "")
        self.assertRedirects(self.search(TIN), self.tin.get_absolute_url(), fetch_redirect_response=False)

    def test_a_hidden_offers_barcode_ties_nothing_to_a_product(self):
        Listing.objects.filter(product=self.tin).update(is_active=False)
        response = self.search(TIN)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.listed(response), [])

    def test_two_products_with_one_barcode_are_listed(self):
        twin = make_product(self.set, name="Prismatic Evolutions Elite Trainer Box (Damaged Box)", ean=ETB)
        make_listing(twin, self.quay, price="45.00")
        response = self.search(ETB)
        self.assertEqual(response.status_code, 200)
        self.assertCountEqual(self.listed(response), [self.etb.name, twin.name])

    def test_a_filter_chosen_keeps_the_list(self):
        response = self.search(ETB, in_stock="on")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.listed(response), [self.etb.name])

    def test_a_barcode_nobody_has_is_no_luck_and_never_a_question_for_rip(self):
        from web.views import plain_finds

        response = self.search("4006381333931")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["no_matches"])
        self.assertTrue(plain_finds("4006381333931"))
        box = self.client.get(reverse("web:voice_search"), {"q": "4006381333931", "via": "box"})
        self.assertRedirects(box, reverse("web:search") + "?q=4006381333931", fetch_redirect_response=False)

    def test_a_barcode_nobody_has_offers_a_photo_of_the_front(self):
        html = self.search("4006381333931").content.decode()
        self.assertIn(REGISTRY["browse.barcode.missed"].default, html)
        self.assertIn(f'<a class="button" href="{reverse("web:search_photo")}" rel="nofollow" data-photo-search="camera" '
                      'data-photo-working="Rip is looking">Take a photo of the front</a>', html)
        self.assertIn(f'<a class="button button--quiet" href="{reverse("web:search_photo")}" rel="nofollow">'
                      'Use a photo I have</a>', html)
        # Words that find nothing are not a barcode: no photo offer for them.
        self.assertNotIn(REGISTRY["browse.barcode.missed"].default, self.search("zzzzq").content.decode())

    def test_the_box_finds_it_as_it_is_typed(self):
        found = self.client.get(reverse("web:search_api"), {"q": TIN}).json()["results"]
        self.assertEqual([item["name"] for item in found], [self.tin.name])


class SkuTests(CodeTestCase):
    def test_a_shops_stock_code_finds_its_product_however_it_is_written(self):
        for typed in ("POK-85951", "pok85951", "Pok 85951".replace(" ", "")):
            with self.subTest(typed=typed):
                self.assertEqual(self.listed(self.search(typed)), [self.tin.name])
        self.assertEqual(codes.sku_key(" POK-85951 "), "pok85951")
        found = self.client.get(reverse("web:search_api"), {"q": "pok-85951"}).json()["results"]
        self.assertEqual([item["name"] for item in found], [self.tin.name])

    def test_words_come_first_so_a_sets_code_is_still_its_set(self):
        # A shop whose stock code for the tin is the set's own code: the search is still the set's products.
        Listing.objects.filter(product=self.tin).update(shop_sku="PRE", shop_sku_key="pre")
        self.assertEqual(codes.by_sku("pre", Product.objects.active()), [])   # too short to be a code
        Listing.objects.filter(product=self.tin).update(shop_sku="Prismatic", shop_sku_key="prismatic")
        listed = self.listed(self.search("prismatic"))
        self.assertIn(self.etb.name, listed)

    def test_more_than_one_word_or_a_hidden_offer_is_no_stock_code(self):
        self.assertEqual(codes.by_sku("pok 85951", Product.objects.active()), [])
        Listing.objects.filter(product=self.tin).update(is_active=False)
        self.assertEqual(codes.by_sku("pok85951", Product.objects.active()), [])

    def test_a_typed_stock_code_goes_to_the_search_not_to_rip(self):
        box = self.client.get(reverse("web:voice_search"), {"q": "POK-85951", "via": "box"})
        self.assertRedirects(box, reverse("web:search") + "?q=POK-85951", fetch_redirect_response=False)


class SkuRecordingTests(CodeTestCase):
    def test_a_read_keeps_the_shops_stock_code_and_one_without_leaves_it(self):
        offer = Offer(title="Prismatic ETB", url="https://harbour.example/products/etb", price=Decimal("50"),
                      ean=ETB, sku="290-85951")
        apply_offers(self.shop, [offer])
        listing = Listing.objects.get(product=self.etb, retailer=self.shop)
        self.assertEqual((listing.shop_sku, listing.shop_sku_key), ("290-85951", "29085951"))
        self.assertEqual(self.listed(self.search("29085951")), [self.etb.name])
        # A read that gives none (a page read after a feed read) leaves the one it has.
        apply_offers(self.shop, [Offer(title="Prismatic ETB", url=listing.url, price=Decimal("51"), ean=ETB)])
        self.assertEqual(Listing.objects.get(pk=listing.pk).shop_sku, "290-85951")
        # A new one replaces it.
        apply_offers(self.shop, [Offer(title="Prismatic ETB", url=listing.url, price=Decimal("51"), ean=ETB,
                                       sku="POK85951")])
        self.assertEqual(Listing.objects.get(pk=listing.pk).shop_sku_key, "pok85951")

    def test_each_kind_of_feed_gives_it(self):
        shopify = {"title": "Prismatic ETB", "handle": "etb", "variants": [
            {"id": 1, "title": "Default Title", "price": "50.00", "available": True, "barcode": ETB, "sku": " POK85951 "}]}
        self.assertEqual([offer.sku for offer in product_offers("https://harbour.example", shopify)], ["POK85951"])
        csv = "title,link,price,gtin,sku\nPrismatic ETB,https://quay.example/etb,50.00,%s,QC-1001\n" % ETB
        self.assertEqual([offer.sku for offer in feed_offers(csv)], ["QC-1001"])
        self.assertEqual(importers.clean_sku("  A  B "), "A B")
        self.assertEqual(importers.clean_sku("x" * 61), "")
        self.assertEqual(importers.clean_sku(None), "")
        self.assertEqual(importers.scalar(["AB-1", "AB-2"]), "AB-1")
        self.assertEqual(importers.scalar(85951), "85951")
        self.assertEqual(importers.scalar({"@type": "x"}), "")


class ScanButtonTests(CodeTestCase):
    def test_both_search_boxes_carry_the_button_hidden_and_the_page_the_scanner(self):
        row = SiteLook.load()
        row.compact = True   # the look the live site is in, with the box at the foot of a phone
        row.save()
        html = self.client.get(reverse("web:home")).content.decode()
        label = REGISTRY["site.search.scan"].default
        self.assertEqual(label, "Scan a barcode")
        self.assertIn(f'<button class="search__tool" type="button" hidden data-scan aria-label="{label}">', html)
        self.assertIn(f'<button class="feed-search__mic" type="button" hidden data-scan aria-label="{label}">', html)
        self.assertIn('<symbol id="rr-barcode"', html)
        self.assertIn('<dialog class="share-dialog scan-sheet" aria-labelledby="scan-sheet-title" data-scan-sheet '
                      f'data-scan-search="{reverse("web:search")}">', html)
        self.assertIn(REGISTRY["site.scan.hint"].default.replace("'", "&#x27;"), html)
        self.assertIn("js/scan.js", html)
        self.assertNotIn("<dialog open", html)
        # The way on when the barcode will not read: the phone's camera, for Rip to find it from the front.
        self.assertIn(f'href="{reverse("web:search_photo")}" rel="nofollow" data-photo-search="camera" '
                      'data-photo-working="Rip is looking" data-scan-photo>Take a photo of the front</a>', html)
        self.assertIn(f'data-scan-slow="{REGISTRY["site.scan.slow"].default}"', html)

    def test_the_scanner_asks_for_a_sharp_picture_keeps_focusing_and_refocuses_on_a_tap(self):
        # The owner, 7 Dec 2026, after trying it on a tin: "it was hard to get it to do it. Maybe, is there a tap to
        # refresh camera?".
        script = static_text("js/scan.js")
        self.assertIn('width: { ideal: 1920 }, height: { ideal: 1080 }', script)
        self.assertIn('asked.focusMode = "continuous";', script)
        self.assertIn("if (can.zoom && can.zoom.max >= ZOOM)", script)
        self.assertIn('video.addEventListener("click", refocus);', script)
        self.assertIn('focusMode: "single-shot"', script)
        self.assertIn("status.dataset.scanSlow", script)
        self.assertIn('if (photo) photo.addEventListener("click", () => sheet.close());', script)

    def test_the_script_shows_it_only_where_the_browser_reads_barcodes_and_sends_only_the_number(self):
        script = static_text("js/scan.js")
        self.assertIn('if (!("BarcodeDetector" in window) || !navigator.mediaDevices', script)
        self.assertIn('const WANTED = ["ean_13", "ean_8", "upc_a", "upc_e"];', script)
        self.assertIn("button.hidden = false", script)
        for call in ("fetch(", "XMLHttpRequest", "sendBeacon", "toDataURL", "canvas"):
            self.assertNotIn(call, script)   # no picture is taken or sent
        self.assertIn("new URLSearchParams({ q: code })", script)
        self.assertIn("track.stop()", script)                # the camera is let go when the scanner closes
        self.assertIn('sheet.addEventListener("close", stop);', script)
        self.assertIn("status.dataset.scanDenied", script)

    def test_the_scanner_is_the_share_sheets_shape_and_sized_by_tokens(self):
        css = static_text("css/site.css")
        rule = css[css.index(".scan-sheet__view {"):]
        rule = rule[:rule.index("}")]
        self.assertIn("border-radius: var(--radius)", rule)
        self.assertNotRegex(rule, r"\d(px|rem)\b")


class ScanRoomTests(TestCase):
    """The owner's screenshots, 7 Dec 2026: with the scan button showing, the hint running past a search box ran under
    the microphone, since the box kept room for two buttons."""

    def test_a_search_box_keeps_room_for_three_buttons_where_the_scan_button_shows(self):
        self.assertIn(".search:has(.search__end > [data-scan]:not([hidden])) { --search-tools: var(--search-tools-scan); }",
                      static_text("css/site.css"))
        self.assertIn("--search-tools-scan: calc(3 * var(--search-tool) + 2 * var(--space-1));", static_text("css/tokens.css"))
