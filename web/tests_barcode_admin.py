"""Admin, Add a barcode (web/barcode_admin.py) and the owner's link to it from a search for a barcode no product has.
The owner, 7 Dec 2026, of a tin the scanner did not know: "Added barcode image. We must have a record of barcode"."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from catalogue.models import Product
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

    def test_a_product_with_a_different_barcode_keeps_it(self):
        Product.objects.filter(pk=self.tin.pk).update(ean=OTHER)
        response = self.save(TIN, self.tin)
        self.assertIn(OTHER, self.said(response))
        self.assertEqual(Product.objects.get(pk=self.tin.pk).ean, OTHER)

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
