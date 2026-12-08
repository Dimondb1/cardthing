"""Admin, Add a barcode (web/barcode_admin.py) and the owner's link to it from a search for a barcode no product has.
The owner, 7 Dec 2026, of a tin the scanner did not know: "Added barcode image. We must have a record of barcode"."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from catalogue.models import Product, Retailer
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from content.registry import REGISTRY
from guides.apps import EDITORS

TIN = "0196214146648"      # the barcode on the owner's tin
TIN_UPC = "196214146648"   # as a phone reads it: the same barcode without the zero
WRONG = "0196214146649"    # one digit out
OTHER = "5012345678900"


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class AddBarcodeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set = make_set(make_game())
        self.tin = make_product(self.set, name="30th Celebration Mini Tin Mewtwo", product_type="tin")
        self.pikachu = make_product(self.set, name="30th Celebration Mini Tin Pikachu", product_type="tin")
        make_listing(self.tin, make_retailer("Harbour Games"), price="9.99")
        self.url = reverse("add_barcode")
        self.boss = get_user_model().objects.create_superuser("boss", password="x")
        self.client.force_login(self.boss)

    def find(self, code, words):
        return self.client.get(self.url, {"code": code, "q": words})

    def save(self, code, product, words="mewtwo"):
        return self.client.post(self.url, {"code": code, "q": words, "product": product.pk if product else ""},
                                follow=True)

    def said(self, response):
        return " ".join(str(message) for message in response.context["messages"])

    def test_the_page_finds_the_product_and_one_tap_saves_its_barcode(self):
        response = self.find(TIN, "mini tin mewtwo")
        self.assertEqual([product.name for product in response.context["found"]], [self.tin.name])
        self.assertContains(response, "This one")
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        saved = self.save(TIN, self.tin)
        self.assertIn("Saved", self.said(saved))
        self.assertEqual(Product.objects.get(pk=self.tin.pk).ean, TIN)

    def test_a_search_for_the_barcode_then_opens_the_product(self):
        self.save(TIN, self.tin)
        self.client.logout()
        for scanned in (TIN, TIN_UPC):
            with self.subTest(scanned=scanned):
                response = self.client.get(reverse("web:search"), {"q": scanned})
                self.assertRedirects(response, self.tin.get_absolute_url(), fetch_redirect_response=False)

    def test_a_barcode_with_a_wrong_digit_is_not_saved(self):
        for typed in (WRONG, "12345", ""):
            with self.subTest(typed=typed):
                response = self.save(typed, self.tin)
                self.assertIn("not a whole barcode", self.said(response))
                self.assertEqual(Product.objects.get(pk=self.tin.pk).ean, "")

    def test_a_barcode_another_product_has_is_refused_naming_it(self):
        Product.objects.filter(pk=self.pikachu.pk).update(ean=TIN_UPC)
        response = self.save(TIN, self.tin)
        self.assertIn(self.pikachu.name, self.said(response))
        self.assertIn("Merge two products", self.said(response))
        self.assertEqual(Product.objects.get(pk=self.tin.pk).ean, "")
        self.assertContains(self.find(TIN, "mewtwo"), "Already on record")

    def test_a_product_with_a_different_barcode_keeps_it_and_takes_the_new_one_beside_it(self):
        # Makers give one product a barcode for each market (the owner, 8 Dec 2026, of the Delta Reign pack's UK and
        # US barcodes: "We need to be able to handle this as well").
        Product.objects.filter(pk=self.tin.pk).update(ean=OTHER)
        response = self.save(TIN, self.tin)
        self.assertIn(f"{TIN} is now another barcode of {self.tin.name}, beside {OTHER}: one for each market",
                      self.said(response))
        self.assertEqual(Product.objects.get(pk=self.tin.pk).ean, OTHER)
        self.assertEqual(list(self.tin.other_barcodes.values_list("code", "refused")), [(TIN, False)])
        self.client.logout()
        for scanned in (TIN, OTHER):
            with self.subTest(scanned=scanned):
                self.assertRedirects(self.client.get(reverse("web:search"), {"q": scanned}), self.tin.get_absolute_url(),
                                     fetch_redirect_response=False)

    def test_the_same_barcode_again_is_fine_and_no_product_is_an_error(self):
        self.save(TIN, self.tin)
        self.assertIn("Saved", self.said(self.save(TIN_UPC, self.tin)))
        self.assertIn("Choose the product", self.said(self.save(OTHER, None)))

    def test_the_page_is_for_staff_who_are_not_editors(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        editor = get_user_model().objects.create_user("writer", password="x", is_staff=True)
        editor.groups.add(Group.objects.get_or_create(name=EDITORS)[0])
        self.client.force_login(editor)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"code": TIN, "product": self.tin.pk}).status_code, 403)
        self.assertEqual(Product.objects.get(pk=self.tin.pk).ean, "")

    def test_the_page_costs_a_few_queries(self):
        for number in range(12):
            make_product(self.set, name=f"30th Celebration Mini Tin Mewtwo {number}", product_type="tin")
        # The session and its user, the products found (one query, their games with them), the barcode's holders,
        # and the session kept alive (three): the same however many products match.
        with self.assertNumQueries(7):
            response = self.find(TIN, "mini tin mewtwo")
        self.assertEqual(len(response.context["found"]), 13)

    def test_admin_home_links_to_it(self):
        self.assertContains(self.client.get(reverse("admin:index")), f'href="{self.url}"')


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class BarcodesPageTests(TestCase):
    """Admin, Barcodes: how many products have one and why the rest do not. The owner, 8 Dec 2026: "Do we have a
    barcode for everything now? If not why not. And please explain how we will. Do. It." """

    A, B, C = "5012345000015", "5012345000022", "5012345000039"   # well-formed barcodes

    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone

        from catalogue.models import DailyPageView, Retailer

        cache.clear()
        self.addCleanup(cache.clear)
        self.set = make_set(make_game())
        harbour, kestrel = make_retailer("Harbour Games"), make_retailer("Kestrel Cards")
        ebay = make_retailer("eBay", source_type=Retailer.Source.EBAY)

        def tin(name, **more):
            return make_product(self.set, name=f"30th Celebration Mini Tin {name}", product_type="tin", **more)

        self.has = tin("Mewtwo", ean=TIN)
        self.waiting = tin("Pikachu")        # its one shop gives a barcode nobody else has
        make_listing(self.waiting, harbour, price="9.99", shop_ean=self.A)
        self.held = tin("Eevee")             # its shop gives the barcode Mewtwo has
        make_listing(self.held, harbour, price="9.99", shop_ean=TIN_UPC)
        self.disagree = tin("Gengar")        # two shops, two barcodes
        make_listing(self.disagree, harbour, price="9.99", shop_ean=self.B)
        make_listing(self.disagree, kestrel, price="10.49", shop_ean=self.C)
        self.none = tin("Snorlax")           # a shop sells it and gives none (a malformed one counts for nothing)
        make_listing(self.none, harbour, price="9.99")
        make_listing(self.none, kestrel, price="9.99", shop_ean=WRONG)
        self.markets = tin("Lucario")        # only eBay has it
        make_listing(self.markets, ebay, price="12.00", shop_ean=self.A)
        self.unpriced = tin("Dragonite")     # nobody has it
        hidden = tin("Togepi", is_active=False)   # not shown on the site: not counted at all
        make_listing(hidden, harbour, price="9.99")
        today = timezone.localdate()
        for product, day, hits in ((self.none, 1, 40), (self.none, 5, 2), (self.disagree, 2, 7), (self.unpriced, 3, 3),
                                   (self.waiting, 45, 900)):   # 45 days ago: too long ago to count
            DailyPageView.objects.create(date=today - timedelta(days=day), kind=DailyPageView.Kind.PRODUCT,
                                         key=product.slug, hits=hits)
        self.url = reverse("barcodes")
        self.boss = get_user_model().objects.create_superuser("boss", password="x")
        self.client.force_login(self.boss)

    def text(self, response):
        import html
        import re

        return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", response.content.decode())).split())

    def said(self, response):
        return " ".join(str(message) for message in response.context["messages"])

    def test_gap_says_why_each_product_without_a_barcode_has_none(self):
        from catalogue import barcodes

        # Every product shown, its shops' barcodes and its other barcodes (plan, three); every product shown with its
        # address and game; who sells those without one.
        with self.assertNumQueries(5):
            found = barcodes.gap()
        self.assertEqual((found["shown"], found["have"], len(found["missing"])), (7, 1, 6))
        why = {row["pk"]: row["why"] for row in found["missing"]}
        self.assertEqual(why, {self.waiting.pk: barcodes.WAITING, self.held.pk: barcodes.HELD,
                               self.disagree.pk: barcodes.DISAGREE, self.none.pk: barcodes.NONE_GIVEN,
                               self.markets.pk: barcodes.MARKETS, self.unpriced.pk: barcodes.NO_PRICE})
        rows = {row["pk"]: row for row in found["missing"]}
        self.assertEqual(rows[self.disagree.pk]["given"], [self.B, self.C])
        self.assertEqual(rows[self.held.pk]["others"], [self.has.pk])
        self.assertEqual(rows[self.none.pk]["given"], [])
        # Waiting is exactly what the hourly tidy takes.
        self.assertEqual([(product.pk, code) for product, code in barcodes.learn(dry_run=True)],
                         [(self.waiting.pk, self.A)])
        barcodes.learn()
        self.assertEqual(barcodes.gap()["have"], 2)

    def test_the_page_counts_them_and_gives_each_reason_its_number(self):
        response = self.client.get(self.url)
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        text = self.text(response)
        self.assertIn("1 of 7 products have a barcode (14%)", text)
        self.assertIn("6 do not. A barcode only comes from a shop that gives it, or from you", text)
        for heading in ("Waiting for the next hourly tidy", "Another product has the same barcode",
                        "Their shops disagree", "No shop gives one", "Only on eBay or Amazon",
                        "No price at the moment"):
            with self.subTest(heading=heading):
                self.assertIn(f"{heading} : 1 ", text)
        self.assertContains(response, f'href="{self.url}?why=none#list"')
        # Every product without one, the most looked at in the last 30 days first, then by name.
        self.assertEqual([row["pk"] for row in response.context["rows"]],
                         [self.none.pk, self.disagree.pk, self.unpriced.pk, self.held.pk, self.markets.pk,
                          self.waiting.pk])
        self.assertIn("Snorlax Pokémon · opened 42 times · No shop gives one", text)
        self.assertIn("Dragonite Pokémon · opened 3 times · No price at the moment", text)
        # Mewtwo has one, so it is no row of its own: it is named only beside Eevee, whose shop gives its barcode.
        self.assertNotIn(self.has.pk, [row["pk"] for row in response.context["rows"]])
        self.assertIn(f"{self.has.name} has the same barcode", text)
        self.assertNotContains(response, "Togepi")

    def test_a_reason_lists_only_its_products_with_what_their_shops_give(self):
        response = self.client.get(self.url, {"why": "disagree"})
        self.assertEqual([row["pk"] for row in response.context["rows"]], [self.disagree.pk])
        text = self.text(response)
        self.assertIn(f"Its shops give: {self.B} (Harbour Games) Use {self.B} {self.C} (Kestrel Cards) Use {self.C}", text)
        self.assertIn("Tap the one on the box.", text)
        held = self.client.get(self.url, {"why": "held"})
        text = self.text(held)
        self.assertIn(f"{self.has.name} has the same barcode. Merge two products if they are one.", text)
        self.assertContains(held, f'href="{reverse("merge_products")}"')
        self.assertNotIn(f"Use {TIN_UPC}", text)   # it would only be refused
        self.assertEqual(self.client.get(self.url, {"why": "nonsense"}).context["why"], "")

    def test_use_saves_the_barcode_its_shops_give_and_the_box_saves_one_typed(self):
        response = self.client.post(self.url, {"why": "disagree", "page": "1", "product": self.disagree.pk,
                                               "code": self.C}, follow=True)
        self.assertRedirects(response, f"{self.url}?why=disagree")
        self.assertIn(f"Saved: {self.C} is the barcode of {self.disagree.name}", self.said(response))
        self.assertEqual(Product.objects.get(pk=self.disagree.pk).ean, self.C)
        self.assertEqual(response.context["rows"], [])
        typed = self.client.post(self.url, {"product": self.unpriced.pk, "code": " 5012345678900 "}, follow=True)
        self.assertRedirects(typed, self.url)
        self.assertEqual(Product.objects.get(pk=self.unpriced.pk).ean, OTHER)
        self.assertIn("3 of 7 products have a barcode (43%)", self.text(typed))
        # A search for it now opens the product.
        self.client.logout()
        self.assertRedirects(self.client.get(reverse("web:search"), {"q": OTHER}), self.unpriced.get_absolute_url(),
                             fetch_redirect_response=False)

    def test_a_wrong_number_or_another_products_barcode_is_refused(self):
        for typed, words in ((WRONG, "not a whole barcode"), ("", "not a whole barcode"), (TIN, self.has.name)):
            with self.subTest(typed=typed):
                response = self.client.post(self.url, {"why": "none", "product": self.none.pk, "code": typed},
                                            follow=True)
                self.assertIn(words, self.said(response))
                self.assertEqual(Product.objects.get(pk=self.none.pk).ean, "")
        self.assertIn("Choose the product", self.said(self.client.post(self.url, {"code": OTHER}, follow=True)))

    def test_use_all_saves_every_barcode_its_shops_give_one_for_each_market(self):
        response = self.client.post(self.url, {"action": "all", "why": "disagree", "product": self.disagree.pk,
                                               "code": [self.B, self.C]}, follow=True)
        self.assertIn(f"Saved: {self.B}, {self.C} are all barcodes of {self.disagree.name}, one for each market",
                      self.said(response))
        product = Product.objects.get(pk=self.disagree.pk)
        self.assertEqual(product.ean, self.B)
        self.assertEqual(list(product.other_barcodes.values_list("code", flat=True)), [self.C])
        self.assertContains(self.client.get(self.url, {"why": "disagree"}), "Use all, one for each market", count=0)

    def test_a_barcode_its_shops_give_beside_its_own_is_asked_about_once(self):
        from catalogue.models import ProductBarcode

        # Mewtwo has its own; one shop sells it under another.
        make_listing(self.has, Retailer.objects.get(slug="kestrel-cards"), price="10.49", shop_ean=self.C)
        page = self.client.get(self.url)
        text = self.text(page)
        self.assertIn("1 more barcode to confirm", text)
        self.assertIn("Barcodes to confirm", text)
        self.assertIn(f"{self.has.name} Pokémon · its barcode {TIN}", text)
        self.assertIn(f"{self.C} (Kestrel Cards", text)
        also = self.client.post(self.url, {"action": "also", "product": self.has.pk, "code": self.C}, follow=True)
        self.assertRedirects(also, self.url + "#confirm")
        self.assertIn(f"{self.C} is now another barcode of {self.has.name}, beside {TIN}", self.said(also))
        self.assertNotIn("Barcodes to confirm", self.text(also))
        self.assertEqual(list(self.has.other_barcodes.values_list("code", "refused")), [(self.C, False)])
        # Or not its: then never asked again, nor learned.
        ProductBarcode.objects.all().delete()
        no = self.client.post(self.url, {"action": "not", "product": self.has.pk, "code": self.C}, follow=True)
        self.assertIn(f"Noted: {self.C} is not {self.has.name}'s. It is not asked about again.", self.said(no))
        self.assertNotIn("Barcodes to confirm", self.text(no))
        self.assertEqual(list(self.has.other_barcodes.values_list("code", "refused")), [(self.C, True)])
        from catalogue import barcodes

        self.assertEqual(barcodes.learn(), [(Product.objects.get(pk=self.waiting.pk), self.A)])

    def test_fifty_to_a_page(self):
        for number in range(55):
            make_product(self.set, name=f"30th Celebration Booster Bundle {number:02d}", product_type="bundle")
        first = self.client.get(self.url, {"why": "unpriced"})
        self.assertEqual(len(first.context["rows"]), 50)
        self.assertContains(first, f'href="{self.url}?why=unpriced&amp;page=2#list"')
        self.assertIn("Page 1 of 2", self.text(first))
        second = self.client.get(self.url, {"why": "unpriced", "page": "2"})
        self.assertEqual(len(second.context["rows"]), 6)
        saved = self.client.post(self.url, {"why": "unpriced", "page": "2", "product": self.unpriced.pk, "code": OTHER})
        self.assertRedirects(saved, f"{self.url}?why=unpriced&page=2", fetch_redirect_response=False)

    def test_the_page_costs_the_same_however_many_products_there_are(self):
        # The session and its user; the plan, the products and who sells them (gap, five); the page views; the page's
        # products with their games; the shops that give each barcode; the session kept alive (three).
        with self.assertNumQueries(13):
            self.client.get(self.url)
        for number in range(30):
            extra = make_product(self.set, name=f"30th Celebration Booster Bundle {number:02d}", product_type="bundle")
            make_listing(extra, Retailer.objects.get(slug="harbour-games"), price="20.00",
                         shop_ean=self.B if number % 2 else "")
        with self.assertNumQueries(13):
            response = self.client.get(self.url)
        self.assertEqual(len(response.context["rows"]), 36)

    def test_all_with_a_barcode_and_no_products_at_all_say_so(self):
        Product.objects.filter(is_active=True).update(ean=OTHER)
        text = self.text(self.client.get(self.url))
        self.assertIn("7 of 7 products have a barcode (100%) Every product shown on the site has one.", text)
        self.assertNotIn("Why the rest have none", text)
        Product.objects.update(is_active=False)
        self.assertIn("No products are shown on the site yet", self.text(self.client.get(self.url)))

    def test_the_page_is_for_staff_who_are_not_editors_and_admin_home_links_it(self):
        self.assertContains(self.client.get(reverse("admin:index")), f'href="{self.url}"')
        self.assertContains(self.client.get(reverse("add_barcode")), f'href="{self.url}"')
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        editor = get_user_model().objects.create_user("writer", password="x", is_staff=True)
        editor.groups.add(Group.objects.get_or_create(name=EDITORS)[0])
        self.client.force_login(editor)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"product": self.none.pk, "code": OTHER}).status_code, 403)
        self.assertEqual(Product.objects.get(pk=self.none.pk).ean, "")


class OwnerLinkTests(TestCase):
    """A search for a barcode no product has: the owner's browser is offered the page, a visitor's is not."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        make_listing(make_product(make_set(make_game())), make_retailer("Harbour Games"), price="9.99")
        self.words = REGISTRY["browse.barcode.owner"].default

    def missed(self):
        return self.client.get(reverse("web:search"), {"q": TIN})

    def test_a_visitor_is_not_shown_the_link(self):
        response = self.missed()
        self.assertContains(response, REGISTRY["browse.barcode.missed"].default)
        self.assertNotContains(response, self.words)
        self.assertNotContains(response, reverse("add_barcode"))
        self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)

    def test_the_owner_signed_in_is_shown_it_with_the_barcode_filled_in(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", password="x"))
        response = self.missed()
        self.assertContains(response, self.words)
        self.assertContains(response, f'{reverse("add_barcode")}?code={TIN}')

    def test_a_barcode_that_is_found_offers_nothing(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", password="x"))
        Product.objects.update(ean=TIN)
        response = self.client.get(reverse("web:search"), {"q": TIN})
        self.assertEqual(response.status_code, 302)
