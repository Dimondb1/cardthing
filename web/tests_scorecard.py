"""A shop's scorecard (web/scorecard.py, catalogue.models.ShopEvidence). Ben's handover, 14 Dec 2026: dated, sourced
facts only, right of reply, the owner approves anything published about a named shop. He chose a page per shop, reached
from its label, and no page listing every shop."""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalogue.models import ImportRun, Retailer, ShopEvidence
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class ScorecardTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.shop = make_retailer("Harbour Games", trust=Retailer.Trust.CHECKED, trust_on=date(2026, 12, 1))
        self.url = reverse("web:shop_scorecard", args=[self.shop.slug])
        run = ImportRun.objects.create(retailer=self.shop)
        ImportRun.objects.filter(pk=run.pk).update(started_at=timezone.make_aware(timezone.datetime(2026, 10, 3, 9)))

    def evidence(self, approved=True, **kwargs):
        kwargs.setdefault("kind", ShopEvidence.Kind.REGISTRATION)
        kwargs.setdefault("statement", "Registered at Companies House as Harbour Games Ltd, company number 01234567.")
        kwargs.setdefault("source_url", "https://find-and-update.company-information.service.gov.uk/company/01234567")
        kwargs.setdefault("checked_on", date(2026, 12, 10))
        return ShopEvidence.objects.create(retailer=self.shop, approved=approved, **kwargs)

    def test_a_shop_with_a_label_has_a_page_out_of_search_engines(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn("Harbour Games: how we checked this shop", html)
        self.assertIn("Confirmed on 1 December 2026.", html)
        self.assertIn("We have compared Harbour Games&#x27;s prices since 3 October 2026.", html)
        self.assertIn("Last reviewed on 1 December 2026.", html)
        self.assertIn(f'<a href="{reverse("web:contact")}">Message us</a>', html)
        self.assertIn("noindex", response["X-Robots-Tag"])
        self.assertNotIn("style=", html)
        own = html[html.index('<div class="price-list">'):html.index("</main>")]
        for phrase in ("—", "!"):
            self.assertNotIn(phrase, own)

    def test_only_approved_facts_show_each_dated_and_sourced_with_the_shops_reply(self):
        self.evidence(approved=False, statement="Not yet approved.")
        self.evidence(kind=ShopEvidence.Kind.PREORDERS, statement="Takes payment for pre-orders when it orders.",
                      source_url="", source_note="The shop's pre-order terms page as saved on 12 Dec 2026",
                      checked_on=date(2026, 12, 12), shop_reply="We charge on dispatch.", reply_on=date(2026, 12, 13))
        self.evidence()
        html = self.client.get(self.url).content.decode()
        self.assertNotIn("Not yet approved.", html)
        self.assertIn("Registered at Companies House as Harbour Games Ltd", html)
        self.assertIn('href="https://find-and-update.company-information.service.gov.uk/company/01234567" '
                      'target="_blank" rel="nofollow noopener noreferrer">Check it here</a>, checked 10 December 2026.',
                      html)
        self.assertIn("Source: The shop&#x27;s pre-order terms page as saved on 12 Dec 2026, checked 12 December 2026.",
                      html)
        self.assertIn("Harbour Games replied on 13 December 2026: “We charge on dispatch.” We are checking it again.",
                      html)
        self.assertLess(html.index("Company registration"), html.index("Pre-order terms"))
        self.assertIn("Last reviewed on 12 December 2026.", html)

    def test_no_page_without_a_label_or_an_approved_fact_and_no_list_of_every_shop(self):
        quiet = make_retailer("Quiet Cards")
        self.assertEqual(self.client.get(reverse("web:shop_scorecard", args=[quiet.slug])).status_code, 404)
        ShopEvidence.objects.create(retailer=quiet, kind=ShopEvidence.Kind.OTHER, statement="Draft.",
                                    source_note="Note", checked_on=date(2026, 12, 1))
        self.assertEqual(self.client.get(reverse("web:shop_scorecard", args=[quiet.slug])).status_code, 404)
        ebay = make_retailer("eBay", source_type=Retailer.Source.EBAY, trust=Retailer.Trust.CHECKED)
        self.assertEqual(self.client.get(reverse("web:shop_scorecard", args=[ebay.slug])).status_code, 404)
        self.assertEqual(self.client.get("/shops/").status_code, 301)
        self.assertNotIn("/shops/", self.client.get("/sitemap.xml").content.decode())

    def test_the_label_under_buy_now_links_to_it(self):
        product = make_product(make_set(make_game()))
        make_listing(product, self.shop, price="40.00")
        make_listing(product, make_retailer("Kestrel Cards", trust=Retailer.Trust.CHECKED), price="45.00")
        html = self.client.get(product.get_absolute_url()).content.decode()
        self.assertEqual(html.count('>How we checked<span class="visually-hidden"> Harbour Games</span></a>'), 1)
        self.assertIn(f'<a href="{self.url}">How we checked', html)
        self.assertNotIn(reverse("web:shop_scorecard", args=["kestrel-cards"]), html)   # rows have no room for it

    def test_only_the_owner_approves_and_an_edit_takes_it_off_until_approved_again(self):
        staff = get_user_model().objects.create_user("taco", password="x", is_staff=True)
        staff.user_permissions.set(Permission.objects.filter(codename__in=[
            "add_shopevidence", "change_shopevidence", "view_shopevidence", "view_retailer"]))
        self.client.force_login(staff)
        add = reverse("admin:catalogue_shopevidence_add")
        self.client.post(add, {"retailer": self.shop.pk, "kind": "refunds", "statement": "Refunds within 14 days.",
                               "source_url": "https://harbour.example/refunds", "checked_on": "2026-12-14",
                               "approved": "on", "position": 0})
        made = ShopEvidence.objects.get(statement="Refunds within 14 days.")
        self.assertFalse(made.approved)
        owner = get_user_model().objects.create_superuser("ben", password="x")
        self.client.force_login(owner)
        self.client.post(reverse("admin:catalogue_shopevidence_changelist"),
                         {"action": "approve", "_selected_action": [made.pk]})
        made.refresh_from_db()
        self.assertTrue(made.approved)
        self.assertEqual(made.approved_on, timezone.localdate())
        self.client.force_login(staff)
        self.client.post(reverse("admin:catalogue_shopevidence_change", args=[made.pk]), {
            "retailer": self.shop.pk, "kind": "refunds", "statement": "Refunds within 30 days.",
            "source_url": "https://harbour.example/refunds", "checked_on": "2026-12-14", "position": 0})
        made.refresh_from_db()
        self.assertEqual(made.statement, "Refunds within 30 days.")
        self.assertFalse(made.approved)

    def test_a_fact_says_where_to_check_it(self):
        from django.core.exceptions import ValidationError

        item = ShopEvidence(retailer=self.shop, kind="other", statement="Something.", checked_on=date.today())
        with self.assertRaises(ValidationError):
            item.full_clean()
        item.shop_reply = "No."
        item.source_note = "A note."
        with self.assertRaises(ValidationError):
            item.full_clean()
        item.reply_on = date.today() - timedelta(days=1)
        item.full_clean()
