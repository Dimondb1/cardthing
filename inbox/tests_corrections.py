"""Reports and corrections (inbox/corrections.py): a shopper's report and a shop's form both land in one queue, nothing
changes by itself, and what was done is written down. The Geek Native brief, 21 Dec 2026: a retailer can challenge a
label, report wrong information or send evidence, with "a manageable review process, audit trail"."""

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalogue import opt_out, shop_check
from catalogue.models import Retailer
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from inbox import corrections, shops
from inbox.models import Conversation, Correction, ShopRemoval

PAGE = "/for-shops/"
LINK = "https://uk.reviews.example/review/harbour.example"


@mock.patch("catalogue.notify.owner")
class ShopFormTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.shop = make_retailer("Harbour Games")
        Retailer.objects.filter(pk=self.shop.pk).update(website="https://www.harbour.example/")

    def send(self, **fields):
        return self.client.post(PAGE, {"kind": "label", "name": "Ada", "shop_url": "harbour.example",
                                       "email": "ada@harbour.example", "message": "The orders were refunded in June.",
                                       **fields})

    def test_the_page_gives_the_rules_the_code_uses_and_how_to_be_left_alone(self, owner):
        html = self.client.get(PAGE).content.decode()
        for words in ("Our reader says who it is: its name is RipRaptor", "at least once a day",
                      "<code>User-agent: RipRaptor</code><br><code>Disallow: /</code>",
                      "averaged 4 stars or more from at least 20 reviews", "an average under 3 stars from at least 5 reviews",
                      "It is not an endorsement, an accreditation or a guarantee", "at least every 6 months",
                      "We aim to answer within 5 working days", "within 2 working days of knowing the request is yours",
                      'href="/list-your-shop/remove/"'):
            self.assertIn(words, html)
        self.assertIn('href="/for-shops/">', self.client.get("/terms/").content.decode())   # the footer's link

    def test_a_shop_questions_its_label_and_nothing_changes_until_a_person_looks(self, owner):
        shop_check.confirm(self.shop, "caution", "Several reviews report orders not received.", LINK)
        response = self.send()
        self.assertRedirects(response, "/for-shops/thanks/")
        row = Correction.objects.get()
        self.assertEqual((row.kind, row.status, row.retailer, row.domain), ("label", "new", self.shop, "harbour.example"))
        owner.assert_called_once()
        self.assertIn("nothing has been sent to them", owner.call_args.kwargs["detail"])
        self.shop.refresh_from_db()
        self.assertEqual(self.shop.trust, "caution")
        card = reverse("web:shop_scorecard", args=[self.shop.slug])
        said = "Harbour Games has questioned this label, and we are checking it again."
        self.assertNotIn(said, self.client.get(card).content.decode())
        Correction.objects.update(status="looking")
        html = self.client.get(card).content.decode()
        self.assertIn(said, html)
        self.assertIn('<a href="/for-shops/?about=label#ask">', html)
        self.assertIn('<option value="label" selected>', self.client.get(PAGE + "?about=label").content.decode())

    def test_what_is_missing_is_said_and_nothing_is_stored(self, owner):
        for fields, said in (({"kind": ""}, "Choose what it is about."), ({"kind": "listing"}, "Choose what it is about."),
                             ({"message": ""}, "Tell us what is wrong."),
                             ({"email": "nope"}, "That email address does not look right."),
                             ({"shop_url": "javascript:alert(1)"}, "That website address does not look right.")):
            response = self.send(**fields)
            self.assertEqual(response.status_code, 200)
            self.assertIn(said, response.content.decode())
        self.send(website="http://spam.example")       # only ever filled by robots
        self.assertFalse(Correction.objects.exists())
        owner.assert_not_called()

    def test_the_same_thing_twice_is_kept_once_and_one_sender_cannot_flood_it(self, owner):
        self.send()
        self.send()
        self.assertEqual(Correction.objects.count(), 1)
        for n in range(shops.PER_ADDRESS_HOUR):
            response = self.send(message=f"Again {n}")
        self.assertIn("Try again in an hour", response.content.decode())
        self.assertLessEqual(Correction.objects.count(), shops.PER_ADDRESS_HOUR)

    def test_a_shop_not_on_ripraptor_can_write_too(self, owner):
        self.send(shop_url="elsewhere.example", kind="details")
        self.assertIsNone(Correction.objects.get().retailer)


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class QueueTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.user = get_user_model().objects.create_superuser("boss", password="x")
        self.client.force_login(self.user)
        self.shop = make_retailer("Harbour Games")
        self.box = make_product(make_set(make_game()), name="Surging Sparks Booster Box", slug="ss-box")
        self.listing = make_listing(self.box, self.shop, price="42.99", delivery="3.99")

    def report(self, **fields):
        with mock.patch("inbox.service.notify.owner"):
            return self.client.post(reverse("web:report_listing", args=[self.box.slug]),
                                    {"listing": self.listing.pk, "reason": "price", **fields})

    def test_a_shoppers_report_is_in_the_queue_with_what_the_site_showed(self):
        self.report(note="It is £52 at the till.")
        row = Correction.objects.get()
        self.assertEqual((row.kind, row.reason, row.product, row.listing, row.retailer, row.message, row.email),
                         ("listing", "price", self.box, self.listing, self.shop, "It is £52 at the till.", ""))
        self.assertIn("£46.98 delivered, in stock, checked", row.shown)
        self.assertIn(f"/admin/inbox/correction/{row.pk}/change/", Conversation.objects.get().messages.get().body)
        for url in (reverse("admin:index"), reverse("checks")):
            self.assertIn("1 report", self.client.get(url).content.decode())

    def test_the_page_itself_can_be_reported_from_the_price_box(self):
        html = self.client.get(self.box.get_absolute_url()).content.decode()
        self.assertIn('Something wrong? <a href="?report=page#report" rel="nofollow">Report a problem</a>', html)
        form = self.client.get(self.box.get_absolute_url() + "?report=page").content.decode()
        self.assertIn('<option value="page">This page, not one shop</option>', form)
        self.assertIn(f'<option value="{self.listing.pk}">Harbour Games</option>', form)
        self.assertEqual(self.report(listing="page")["Location"], f"{self.box.get_absolute_url()}?report_state=sent#report")
        row = Correction.objects.get()
        self.assertEqual((row.kind, row.product, row.listing, row.retailer), ("page", self.box, None, None))

    def test_one_person_cannot_use_up_everyone_elses_reports(self):
        from inbox import service

        reasons = list(service.REPORT_REASONS)
        for reason in reasons:
            last = self.report(reason=reason)
        self.assertIn("report_state=busy", last["Location"])
        self.assertEqual(Correction.objects.count(), service.REPORTS_PER_ADDRESS)
        cache.clear()   # someone else
        self.assertIn("report_state=sent", self.report(reason=reasons[-1])["Location"])

    def test_it_is_finished_only_with_what_was_done_and_by_whom(self):
        self.report()
        row = Correction.objects.get()
        url = reverse("admin:inbox_correction_change", args=[row.pk])
        self.assertIn("The shop&#x27;s price in Admin", self.client.get(url).content.decode())
        html = self.client.post(url, {"status": "corrected", "outcome": "", "retailer": self.shop.pk}).content.decode()
        self.assertIn("Write what you found and what you did", html)
        self.client.post(url, {"status": "corrected", "outcome": "The shop raised it. Read again.", "retailer": self.shop.pk})
        row.refresh_from_db()
        self.assertEqual((row.status, row.outcome, row.decided_by), ("corrected", "The shop raised it. Read again.", "boss"))
        self.assertIsNotNone(row.decided_at)
        self.assertEqual(corrections.waiting()["open"], 0)
        self.assertEqual(self.client.get(reverse("admin:inbox_correction_delete", args=[row.pk])).status_code, 403)

    def test_a_shop_kept_waiting_past_what_the_site_says_is_counted_late(self):
        now = timezone.now()
        for days in (2, 9):
            Correction.objects.create(kind="label", retailer=self.shop, created_at=now - timedelta(days=days))
        Correction.objects.create(kind="listing", created_at=now - timedelta(days=30))
        self.assertEqual(corrections.waiting(now), {"open": 3, "from_shops": 2, "oldest": 30, "late": 1})

    def test_the_record_outlives_the_persons_details(self):
        old = Correction.objects.create(kind="label", status="kept", outcome="Read again: it stands.", name="Ada",
                                        email="ada@harbour.example", message="Please look.", domain="harbour.example",
                                        decided_at=timezone.now() - timedelta(days=400))
        new = Correction.objects.create(kind="label", name="Bo", email="bo@harbour.example", message="Hi")
        self.assertEqual(corrections.purge(), 1)
        old.refresh_from_db()
        new.refresh_from_db()
        self.assertEqual((old.name, old.email, old.message, old.outcome, old.domain),
                         ("", "", "", "Read again: it stands.", "harbour.example"))
        self.assertEqual(new.name, "Bo")

    def test_how_many_shops_came_off_and_how_long_it_took_is_there_when_asked(self):
        now = timezone.now()
        opt_out.record("Harbour Games", "https://harbour.example/", how="form")
        ShopRemoval.objects.create(name="Ada", shop_url="https://harbour.example/", domain="harbour.example",
                                   email="ada@harbour.example", created_at=now - timedelta(days=3), removed_at=now)
        self.assertEqual(corrections.removal_facts(), {"asked": 1, "days": 3.0})
        html = self.client.get(reverse("admin:inbox_shopremoval_changelist")).content.decode()
        self.assertIn("1 shop kept off at its own request, in 3.0 days from asking as a rule.", html)
