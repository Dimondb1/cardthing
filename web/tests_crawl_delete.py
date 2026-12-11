"""Delete a shop from Crawl health. The owner, 11 Dec 2026, of shops that no longer answer: "Can we put the option here
to delete them entirely"."""

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalogue.models import AffiliateSale, ImportRun, Listing, OutboundClick, Product, RemovedShop, Retailer
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set


class DeleteShopTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_superuser("ben", "ben@example.com", "pw")
        self.client.force_login(self.owner)
        game = make_game()
        product_set = make_set(game)
        self.product = make_product(product_set)
        self.other = make_product(product_set, name="Prismatic Evolutions Booster Bundle")
        self.shop = make_retailer("Crack The Pack", source_type=Retailer.Source.SHOPIFY, error_streak=3,
                                  reading_paused=True, last_error="Could not fetch: Name or service not known",
                                  website="https://crackthepack.example/")
        make_listing(self.product, self.shop)
        make_listing(self.other, self.shop)
        self.kept = make_retailer("Harbour Games", source_type=Retailer.Source.SHOPIFY)
        make_listing(self.product, self.kept)
        ImportRun.objects.create(retailer=self.shop, finished_at=timezone.now(), error="Could not fetch")
        OutboundClick.objects.create(product=self.product, retailer=self.shop)
        self.url = reverse("crawl_delete", args=[self.shop.pk])

    def test_each_shop_on_crawl_health_has_delete_shop(self):
        page = self.client.get(reverse("crawl")).content.decode()
        self.assertIn(f'<a class="delete" href="{self.url}">Delete shop</a>', page)

    def test_the_confirm_page_says_what_goes_and_deletes_nothing(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Delete Crack The Pack")
        self.assertContains(page, "Its last read said: Could not fetch: Name or service not known")
        self.assertContains(page, "2 prices on 2 products. The products stay on the site with the other shops' prices.")
        self.assertContains(page, "Its 1 read on Crawl health.")
        self.assertContains(page, "1 click to it, which leaves your click counts.")
        self.assertNotContains(page, "earnings figures")
        self.assertContains(page, '<input type="submit" class="danger" value="Delete Crack The Pack">', html=False)
        self.assertContains(page, f'<a href="{reverse("crawl")}#shop-crack-the-pack">Keep it</a>')
        text = page.content.decode()
        self.assertNotIn("—", text)
        self.assertNotIn("!", text[text.index('id="delete-shop"'):text.index("<!-- END Content")])
        self.assertTrue(Retailer.objects.filter(pk=self.shop.pk).exists())

    def test_sales_are_named_before_they_go(self):
        AffiliateSale.objects.create(retailer=self.shop, ordered_on=timezone.localdate(), commission=Decimal("4.20"))
        self.assertContains(self.client.get(self.url), "1 sale earning &pound;4.20, which leaves your earnings figures.")

    def test_deleting_takes_its_prices_and_keeps_it_from_coming_back(self):
        page = self.client.post(self.url, follow=True)
        self.assertRedirects(page, reverse("crawl"))
        self.assertContains(page, "Crack The Pack is deleted, with its 2 prices. Updates will not add it back; adding it "
                                  "under Retailers brings it back.")
        self.assertFalse(Retailer.objects.filter(pk=self.shop.pk).exists())
        self.assertFalse(Listing.objects.filter(retailer_id=self.shop.pk).exists())
        self.assertTrue(RemovedShop.covers("crack-the-pack", "https://crackthepack.example/"))
        # The products and the other shop's price stay.
        self.assertEqual(Product.objects.filter(pk__in=[self.product.pk, self.other.pk]).count(), 2)
        self.assertTrue(Listing.objects.filter(retailer=self.kept).exists())

    def test_a_shop_being_read_is_not_deleted(self):
        ImportRun.objects.create(retailer=self.shop, started_at=timezone.now() - timedelta(minutes=5))
        self.assertContains(self.client.get(self.url), "It is being read now. Tap Pause, then delete it once the read ends.")
        self.assertNotContains(self.client.get(self.url), 'class="danger"')
        page = self.client.post(self.url, follow=True)
        self.assertContains(page, "Crack The Pack is being read now, so it was not deleted.")
        self.assertTrue(Retailer.objects.filter(pk=self.shop.pk).exists())

    def test_a_read_left_open_by_a_stopped_reader_does_not_hold_it(self):
        ImportRun.objects.create(retailer=self.shop, started_at=timezone.now() - timedelta(hours=3))
        self.client.post(self.url)
        self.assertFalse(Retailer.objects.filter(pk=self.shop.pk).exists())

    def test_only_a_login_that_may_delete_shops(self):
        staff = get_user_model().objects.create_user("helper", password="pw", is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename="view_retailer"))
        self.client.force_login(staff)
        self.assertNotContains(self.client.get(reverse("crawl")), "Delete shop")
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url).status_code, 403)
        self.assertTrue(Retailer.objects.filter(pk=self.shop.pk).exists())
        self.client.logout()
        self.assertEqual(self.client.post(self.url).status_code, 302)
        self.assertTrue(Retailer.objects.filter(pk=self.shop.pk).exists())

    def test_ebay_and_amazon_are_never_deleted_from_here(self):
        for kind in (Retailer.Source.EBAY, Retailer.Source.AMAZON):
            market = make_retailer(f"Market {kind}", source_type=kind)
            card = self.client.get(reverse("crawl")).content.decode()
            card = card[card.index(f'id="shop-{market.slug}"'):]
            self.assertNotIn("Delete shop", card[:card.index("</li>")])
            self.assertEqual(self.client.get(reverse("crawl_delete", args=[market.pk])).status_code, 404)
            self.assertEqual(self.client.post(reverse("crawl_delete", args=[market.pk])).status_code, 404)
            self.assertTrue(Retailer.objects.filter(pk=market.pk).exists())

    def test_a_shop_priced_by_hand_is_not_on_the_page(self):
        by_hand = make_retailer("Hand Shop", source_type=Retailer.Source.MANUAL)
        self.assertEqual(self.client.post(reverse("crawl_delete", args=[by_hand.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("crawl_delete", args=[999999])).status_code, 404)
