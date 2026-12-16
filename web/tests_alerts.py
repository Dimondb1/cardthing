import json
import datetime
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalogue import alerts, mail
from catalogue.models import DailyPageView, Listing, Retailer, StockAlert
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

MAIL = {"RIPRAPTOR_ZEPTOMAIL_TOKEN": "tok", "RIPRAPTOR_MAIL_FROM": "alerts@ripraptor.com",
        "RIPRAPTOR_SITE_URL": "https://ripraptor.com", "RIPRAPTOR_ZEPTOMAIL_URL": "https://api.zeptomail.eu/v1.1/email"}


class Outbox:
    def __init__(self):
        self.sent = []

    def __call__(self, to, subject, text, html, opener=None, unsubscribe=""):
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html, "unsubscribe": unsubscribe})
        return {}


@override_settings(**MAIL)
class StockAlertTests(TestCase):
    def setUp(self):
        self.product = make_product(make_set(make_game()), name="30th Celebration Booster Bundle", slug="30th-bundle", product_type="bundle")
        self.shop = make_retailer("Harbour Games")
        self.listing = make_listing(self.product, self.shop, price="29.99", delivery="3.00", availability="out_of_stock")
        self.outbox = Outbox()
        patcher = mock.patch.object(mail, "send", self.outbox)
        patcher.start()
        self.addCleanup(patcher.stop)
        cache.clear()   # the day's confirmations for each address are counted in the cache
        self.addCleanup(cache.clear)

    def ask(self, email="Ben@Example.com", **extra):
        return self.client.post(reverse("web:alert_ask", args=[self.product.slug]), {"email": email, **extra})

    def test_the_form_shows_only_when_no_shop_has_it(self):
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, "Email me when it is back in stock")
        self.assertContains(page, f'action="/alerts/{self.product.slug}/"')
        Listing.objects.filter(pk=self.listing.pk).update(availability="in_stock")
        self.assertNotContains(self.client.get(self.product.get_absolute_url()), "Email me when it is back in stock")
        # In stock only on eBay still counts as sold out at the shops.
        Listing.objects.filter(pk=self.listing.pk).update(availability="out_of_stock")
        make_listing(self.product, make_retailer("eBay", source_type=Retailer.Source.EBAY), price="45.00")
        self.assertContains(self.client.get(self.product.get_absolute_url()), "Email me when it is back in stock")

    def test_no_email_settings_no_form(self):
        with self.settings(RIPRAPTOR_ZEPTOMAIL_TOKEN=""):
            self.assertNotContains(self.client.get(self.product.get_absolute_url()), "Email me when it is back in stock")

    def test_one_connection_asks_only_so_often_whoever_it_names(self):
        # The fix list, 15 Dec 2026: "Alert and referral abuse rate limiting unverified, confirm double opt-in and
        # rate limits server side". Twenty different strangers named from one connection in an hour, and no more.
        from catalogue import alerts

        for n in range(alerts.ASKS_PER_ADDRESS_HOUR):
            self.assertIn("alert=sent", self.ask(f"stranger{n}@example.com")["Location"])
        refused = self.ask("one.more@example.com")
        self.assertIn("alert=failed", refused["Location"])
        self.assertEqual(len(self.outbox.sent), alerts.ASKS_PER_ADDRESS_HOUR)
        self.assertFalse(StockAlert.objects.filter(email="one.more@example.com").exists())
        # Another connection is not held back by the first.
        other = self.client.post(reverse("web:alert_ask", args=[self.product.slug]), {"email": "someone@example.com"},
                                 REMOTE_ADDR="203.0.113.99")
        self.assertIn("alert=sent", other["Location"])
        # Nothing is on the list until the link in the email is followed: every one of these is unconfirmed.
        self.assertFalse(StockAlert.objects.filter(confirmed_at__isnull=False).exists())

    def test_asking_stores_the_address_and_sends_a_confirmation_only(self):
        response = self.ask()
        self.assertRedirects(response, f"{self.product.get_absolute_url()}?alert=sent#alert", fetch_redirect_response=False)
        alert = StockAlert.objects.get()
        self.assertEqual((alert.email, alert.confirmed_at), ("ben@example.com", None))
        self.assertEqual(len(self.outbox.sent), 1)
        message = self.outbox.sent[0]
        self.assertEqual(message["subject"], "Confirm your alert for 30th Celebration Booster Bundle")
        self.assertIn(f"https://ripraptor.com/alerts/confirm/{alert.token}/", message["text"])
        self.assertIn(f"https://ripraptor.com/alerts/stop/{alert.token}/", message["html"])
        self.assertEqual(message["unsubscribe"], f"https://ripraptor.com/alerts/stop/{alert.token}/")
        self.assertIn(">Unsubscribe</a>", message["html"])
        self.assertIn('/static/img/logo.png" width="180" alt="RipRaptor"', message["html"])
        self.assertIn("#ff5a1f", message["html"])
        self.assertContains(self.client.get(self.product.get_absolute_url() + "?alert=sent"), "Check your inbox and confirm")
        # Asking again before confirming resends; after confirming it sends nothing, and says only what it says to
        # anyone, since whoever asks may not own the address.
        self.ask()
        self.assertEqual((StockAlert.objects.count(), len(self.outbox.sent)), (1, 2))
        alerts.confirm(alert.token)
        self.assertRedirects(self.ask(), f"{self.product.get_absolute_url()}?alert=sent#alert", fetch_redirect_response=False)
        self.assertEqual((StockAlert.objects.count(), len(self.outbox.sent)), (1, 2))

    def test_robots_and_bad_addresses_are_turned_away(self):
        self.ask(website="spam")
        self.assertRedirects(self.ask("not an email"), f"{self.product.get_absolute_url()}?alert=invalid#alert", fetch_redirect_response=False)
        self.assertEqual((StockAlert.objects.count(), self.outbox.sent), (0, []))

    def test_a_mail_failure_says_so_and_the_form_works_with_csrf(self):
        def fail(*args, **kwargs):
            raise mail.MailError("down")

        with mock.patch.object(mail, "send", fail):
            self.assertRedirects(self.ask(), f"{self.product.get_absolute_url()}?alert=failed#alert", fetch_redirect_response=False)
        from django.test import Client

        strict = Client(enforce_csrf_checks=True)
        page = strict.get(self.product.get_absolute_url())
        token = page.cookies["csrftoken"].value
        response = strict.post(reverse("web:alert_ask", args=[self.product.slug]), {"email": "a@b.co", "csrfmiddlewaretoken": token})
        self.assertEqual(response.status_code, 302)

    def test_confirmed_alerts_get_one_email_when_a_shop_restocks_then_the_address_is_gone(self):
        self.ask()
        alert = StockAlert.objects.get()
        self.assertContains(self.client.get(reverse("web:alert_confirm", args=[alert.token])), "Alert confirmed")
        self.outbox.sent.clear()
        self.assertEqual(alerts.send_due(), (0, 0))   # still sold out
        Listing.objects.filter(pk=self.listing.pk).update(availability="in_stock", last_checked=timezone.now())
        self.assertEqual(alerts.send_due(), (1, 0))
        message = self.outbox.sent[0]
        self.assertEqual((message["to"], message["subject"]), ("ben@example.com", "Back in stock: 30th Celebration Booster Bundle"))
        self.assertIn("£32.99 delivered at Harbour Games", message["text"])
        self.assertIn(">Unsubscribe</a>", message["html"])
        self.assertTrue(message["unsubscribe"].startswith("https://ripraptor.com/alerts/stop/"))
        self.assertIn("https://ripraptor.com/games/pokemon/booster-bundles/30th-bundle/", message["text"])
        self.assertFalse(StockAlert.objects.exists())
        self.assertEqual(alerts.send_due(), (0, 0))
        events = dict(DailyPageView.objects.filter(kind="alerts").values_list("key", "hits"))
        self.assertEqual(events, {"asked": 1, "confirmed": 1, "sent": 1})

    def test_unconfirmed_alerts_get_nothing_and_expire(self):
        self.ask()
        Listing.objects.filter(pk=self.listing.pk).update(availability="in_stock")
        self.outbox.sent.clear()
        self.assertEqual(alerts.send_due(), (0, 0))
        self.assertEqual(self.outbox.sent, [])
        StockAlert.objects.update(created_at=timezone.now() - timedelta(days=8))
        alerts.send_due()
        self.assertFalse(StockAlert.objects.exists())

    def test_the_stop_link_deletes_the_address(self):
        self.ask()
        token = StockAlert.objects.get().token
        self.assertContains(self.client.get(reverse("web:alert_stop", args=[token])), "Your alert and your email address have been deleted")
        self.assertFalse(StockAlert.objects.exists())
        self.assertContains(self.client.get(reverse("web:alert_confirm", args=[token])), "This link has expired")

    def other_product(self, n=0):
        other = make_product(self.product.product_set, name=f"30th Celebration Elite Trainer Box {n}", slug=f"30th-etb-{n}")
        make_listing(other, self.shop, availability="out_of_stock")
        return other

    def ask_for(self, product, email="ben@example.com"):
        return self.client.post(reverse("web:alert_ask", args=[product.slug]), {"email": email})

    def test_one_address_is_limited(self):
        with mock.patch.object(alerts, "MAX_PER_EMAIL", 1):
            self.ask()
            StockAlert.objects.update(confirmed_at=timezone.now())   # only confirmed alerts count
            response = self.ask_for(self.other_product())
        self.assertIn("alert=sent", response["Location"])
        self.assertEqual((StockAlert.objects.count(), len(self.outbox.sent)), (1, 1))

    def test_a_stranger_learns_nothing_about_an_address(self):
        # An address with a confirmed alert for the product, one at its limit and a new one get the same answer.
        with mock.patch.object(alerts, "MAX_PER_EMAIL", 1):
            self.ask("held@example.com")
            self.ask_for(self.other_product(1), "full@example.com")
            StockAlert.objects.update(confirmed_at=timezone.now())
            places = {email: self.ask(email)["Location"] for email in ("held@example.com", "full@example.com",
                                                                        "new@example.com")}
        self.assertEqual(len(set(places.values())), 1, places)
        self.assertIn("alert=sent", places["new@example.com"])
        # The page has no words for either case any more.
        for state in ("already", "limit"):
            page = self.client.get(self.product.get_absolute_url() + f"?alert={state}")
            self.assertNotContains(page, "You already have an alert for this product")
            self.assertNotContains(page, "waiting on 30 products already")

    def test_unconfirmed_alerts_made_by_a_stranger_do_not_fill_an_address(self):
        with mock.patch.object(alerts, "MAX_PER_EMAIL", 3):
            for n in range(3):
                self.ask_for(self.other_product(n))
            self.assertEqual(StockAlert.objects.filter(confirmed_at__isnull=True).count(), 3)
            # The owner's own request still makes an alert and sends its confirmation.
            self.ask()
        self.assertTrue(StockAlert.objects.filter(product=self.product, email="ben@example.com").exists())
        self.assertEqual(len(self.outbox.sent), 4)

    def test_a_confirm_link_past_the_limit_leaves_the_alert_unset_and_says_so(self):
        with mock.patch.object(alerts, "MAX_PER_EMAIL", 1):
            self.ask()
            self.ask_for(self.other_product())
            first, second = StockAlert.objects.order_by("pk")
            self.client.get(reverse("web:alert_confirm", args=[first.token]))
            page = self.client.get(reverse("web:alert_confirm", args=[second.token]))
            second.refresh_from_db()
            self.assertIsNone(second.confirmed_at)
            self.assertContains(page, "Alert not set")
            self.assertContains(page, "This address already has 1 alerts, the most we keep.")
            # Once one is stopped, the same link confirms it.
            self.client.get(reverse("web:alert_stop", args=[first.token]))
            self.assertContains(self.client.get(reverse("web:alert_confirm", args=[second.token])), "Alert confirmed")

    def test_an_address_gets_at_most_ten_confirmations_a_day(self):
        products = [self.other_product(n) for n in range(alerts.CONFIRMS_PER_EMAIL_DAY + 2)]
        for product in products:
            self.assertIn("alert=sent", self.ask_for(product)["Location"])
        self.assertEqual(len(self.outbox.sent), alerts.CONFIRMS_PER_EMAIL_DAY)
        self.assertEqual(StockAlert.objects.count(), alerts.CONFIRMS_PER_EMAIL_DAY)
        # Another address is not held back by it.
        self.ask_for(products[0], "someone@example.com")
        self.assertEqual(len(self.outbox.sent), alerts.CONFIRMS_PER_EMAIL_DAY + 1)

    def test_terms_explain_what_is_kept_and_robots_keep_alert_links_private(self):
        terms = self.client.get(reverse("web:terms"))
        # The service that sends the emails is described, never named (the owner, 9 Nov 2026).
        self.assertContains(terms, "sent for us by an email delivery service")
        self.assertNotContains(terms, "Zoho")
        self.assertContains(self.client.get("/robots.txt"), "Disallow: /alerts/")


class PreorderAlertTests(TestCase):
    """Alerts asked for since RIPRAPTOR_PREORDER_ALERTS_FROM also hear, once, when a shop opens pre-orders."""

    def setUp(self):
        self.now = timezone.now()
        self.cutoff = self.now - timedelta(days=2)
        overrides = self.settings(RIPRAPTOR_PREORDER_ALERTS_FROM=self.cutoff, **MAIL)
        overrides.enable()
        self.addCleanup(overrides.disable)
        self.product = make_product(make_set(make_game()), name="Ascended Heroes Elite Trainer Box", slug="ascended-etb")
        self.shop = make_retailer("Harbour Games")
        self.listing = make_listing(self.product, self.shop, price="49.99", delivery="3.00", availability="out_of_stock")
        self.outbox = Outbox()
        patcher = mock.patch.object(mail, "send", self.outbox)
        patcher.start()
        self.addCleanup(patcher.stop)

    def alert(self, created_at, email="ben@example.com"):
        return StockAlert.objects.create(product=self.product, email=email, created_at=created_at, confirmed_at=created_at)

    def open_preorders(self, listing=None):
        Listing.objects.filter(pk=(listing or self.listing).pk).update(availability="preorder", last_checked=timezone.now())

    def test_an_alert_after_the_cut_off_hears_once_when_a_shop_opens_preorders(self):
        alert = self.alert(self.now - timedelta(hours=1))
        self.assertEqual(alerts.send_due(), (0, 0))   # nothing at any shop yet
        self.open_preorders()
        self.assertEqual(alerts.send_due(), (1, 0))
        message = self.outbox.sent[0]
        self.assertEqual(message["to"], "ben@example.com")
        self.assertEqual(message["subject"], "Pre-orders open: Ascended Heroes Elite Trainer Box, £52.99 at Harbour Games")
        self.assertEqual(message["unsubscribe"], f"https://ripraptor.com/alerts/stop/{alert.token}/")
        self.assertIn(f'href="https://ripraptor.com/alerts/stop/{alert.token}/"', message["html"])
        self.assertIn(">Unsubscribe</a>", message["html"])
        self.assertIn('/static/img/logo.png" width="180" alt="RipRaptor"', message["html"])
        self.assertIn("Cheapest pre-order now: £52.99 delivered at Harbour Games", message["text"])
        self.assertIn("https://ripraptor.com/games/pokemon/elite-trainer-boxes/ascended-etb/", message["text"])
        import re

        for body in (message["text"], re.sub(r"<[^>]*>", " ", message["html"])):
            self.assertNotIn("!", body)
            self.assertNotIn("\u2014", body)
        self.assertFalse(StockAlert.objects.exists())
        # One email: the address is gone, so stock arriving later sends nothing.
        Listing.objects.filter(pk=self.listing.pk).update(availability="in_stock")
        self.assertEqual(alerts.send_due(), (0, 0))
        self.assertEqual(len(self.outbox.sent), 1)

    def test_a_shop_in_stock_sends_back_in_stock_not_preorder(self):
        self.alert(self.now - timedelta(hours=1))
        self.open_preorders()
        make_listing(self.product, make_retailer("Dragon Vault"), price="60.00", availability="in_stock")
        self.assertEqual(alerts.send_due(), (1, 0))
        self.assertEqual(self.outbox.sent[0]["subject"], "Back in stock: Ascended Heroes Elite Trainer Box")
        self.assertIn("£60.00 delivered at Dragon Vault", self.outbox.sent[0]["text"])

    def test_an_alert_before_the_cut_off_waits_for_stock(self):
        self.alert(self.cutoff - timedelta(minutes=1))
        self.open_preorders()
        self.assertEqual(alerts.send_due(), (0, 0))
        self.assertTrue(StockAlert.objects.exists())
        Listing.objects.filter(pk=self.listing.pk).update(availability="in_stock")
        self.assertEqual(alerts.send_due(), (1, 0))
        self.assertEqual(self.outbox.sent[0]["subject"], "Back in stock: Ascended Heroes Elite Trainer Box")

    def test_without_the_setting_nobody_hears_about_preorders(self):
        self.alert(self.now - timedelta(hours=1))
        self.open_preorders()
        with self.settings(RIPRAPTOR_PREORDER_ALERTS_FROM=None):
            self.assertEqual(alerts.send_due(), (0, 0))
            self.assertFalse(alerts.preorder_alerts_on())
        self.assertEqual(self.outbox.sent, [])

    def test_marketplace_preorders_never_count(self):
        self.alert(self.now - timedelta(hours=1))
        make_listing(self.product, make_retailer("eBay", source_type=Retailer.Source.EBAY), price="45.00", availability="preorder")
        make_listing(self.product, make_retailer("Amazon", source_type=Retailer.Source.AMAZON), price="44.00", availability="preorder")
        self.assertEqual(alerts.shop_stock(self.product, allow_preorder=True), (None, None))
        self.assertEqual(alerts.send_due(), (0, 0))
        self.assertTrue(StockAlert.objects.exists())

    def test_shop_stock_prefers_stock_and_then_the_cheapest_preorder(self):
        dear = make_listing(self.product, make_retailer("Dragon Vault"), price="70.00", availability="preorder")
        self.open_preorders()
        self.assertEqual(alerts.shop_stock(self.product), (None, None))
        self.assertEqual(alerts.shop_stock(self.product, allow_preorder=True), (self.listing, "preorder"))
        Listing.objects.filter(pk=dear.pk).update(availability="in_stock")
        with self.assertNumQueries(1):
            self.assertEqual(alerts.shop_stock(self.product, allow_preorder=True), (dear, "in_stock"))

    def test_an_unknown_delivery_says_plus_delivery(self):
        Listing.objects.filter(pk=self.listing.pk).update(delivery_known=False)
        self.alert(self.now - timedelta(hours=1))
        self.open_preorders()
        alerts.send_due()
        self.assertEqual(self.outbox.sent[0]["subject"],
                         "Pre-orders open: Ascended Heroes Elite Trainer Box, £49.99 plus delivery at Harbour Games")

    def test_the_form_asks_about_preorders_and_hides_when_a_shop_has_them(self):
        url = self.product.get_absolute_url()
        page = self.client.get(url)
        self.assertContains(page, "Tell me when a shop has it or opens pre-orders")
        self.assertNotContains(page, "Email me when it is back in stock")
        self.assertContains(page, f'action="/alerts/{self.product.slug}/"')
        self.open_preorders()
        self.assertNotContains(self.client.get(url), 'id="alert"')
        # A pre-order on eBay alone is not a shop opening.
        Listing.objects.filter(pk=self.listing.pk).update(availability="out_of_stock")
        make_listing(self.product, make_retailer("eBay", source_type=Retailer.Source.EBAY), price="45.00", availability="preorder")
        self.assertContains(self.client.get(url), "Tell me when a shop has it or opens pre-orders")
        # A cut-off still to come keeps the old promise.
        with self.settings(RIPRAPTOR_PREORDER_ALERTS_FROM=self.now + timedelta(days=1)):
            self.assertContains(self.client.get(url), "Email me when it is back in stock")

    def test_the_confirmation_promises_what_will_be_sent(self):
        self.client.post(reverse("web:alert_ask", args=[self.product.slug]), {"email": "ben@example.com"})
        alert = StockAlert.objects.get()
        self.assertIn("is in stock or open for pre-order at a UK shop we check", self.outbox.sent[0]["text"])
        self.assertContains(self.client.get(reverse("web:alert_confirm", args=[alert.token])),
                            "is in stock or open for pre-order at a UK shop we check")
        StockAlert.objects.update(created_at=self.cutoff - timedelta(days=1), confirmed_at=None)
        self.assertContains(self.client.get(reverse("web:alert_confirm", args=[alert.token])), "is back in stock at a UK shop we check")

    def test_the_preorder_email_promises_nothing_the_site_will_not_do(self):
        # Amazon in stock does not stop a shop pre-order email, so the email must not say nobody has it in stock.
        make_listing(self.product, make_retailer("Amazon", source_type=Retailer.Source.AMAZON), price="44.00", availability="in_stock")
        self.alert(self.now - timedelta(hours=1))
        self.open_preorders()
        self.assertEqual(alerts.send_due(), (1, 0))
        message = self.outbox.sent[0]
        self.assertTrue(message["subject"].startswith("Pre-orders open:"))
        for body in (message["text"], message["html"]):
            self.assertNotIn("in stock yet", body)
            # The form is hidden while a shop has it on pre-order, so the email must not send them back to it.
            self.assertNotIn("Ask again", body)
            self.assertIn("The product page shows when a shop has it in stock.", body)
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, "Amazon")
        self.assertNotContains(page, 'id="alert"')

    def test_old_and_new_alerts_on_one_product_each_get_what_they_asked_for(self):
        # send_due caches the shop check per product and per promise; whichever alert comes first, the old one
        # (back in stock only) must not borrow the new one's pre-order answer, nor the other way round.
        for ordering in (["-created_at"], ["created_at"]):
            with self.subTest(ordering=ordering), mock.patch.object(StockAlert._meta, "ordering", ordering):
                StockAlert.objects.all().delete()
                self.outbox.sent.clear()
                Listing.objects.filter(pk=self.listing.pk).update(availability="out_of_stock")
                old = self.alert(self.cutoff - timedelta(days=1), email="old@example.com")
                self.alert(self.now - timedelta(hours=1), email="new@example.com")
                self.open_preorders()
                self.assertEqual(alerts.send_due(), (1, 0))
                self.assertEqual([(m["to"], m["subject"][:16]) for m in self.outbox.sent],
                                 [("new@example.com", "Pre-orders open:")])
                self.assertEqual(list(StockAlert.objects.all()), [old])

    def test_the_terms_still_describe_the_store(self):
        terms = self.client.get(reverse("web:terms"))
        for sentence in ("Nothing is sent until you confirm", "You get one email when a shop has the product (at or under your",
                         "A Track price request is also deleted when the", "Unconfirmed requests are deleted after a week",
                         "Every email has a link that deletes your"):
            self.assertContains(terms, sentence)
        self.assertContains(self.client.get("/robots.txt"), "Disallow: /alerts/")


class PreorderSettingTests(TestCase):
    def test_the_setting_reads_a_date_or_a_moment_and_refuses_a_typo(self):
        from zoneinfo import ZoneInfo

        from ripraptor.settings import preorder_alerts_from

        self.assertIsNone(preorder_alerts_from(""))
        self.assertEqual(preorder_alerts_from("2026-10-09T12:30:00+00:00"),
                         timezone.datetime(2026, 10, 9, 12, 30, tzinfo=datetime.timezone.utc))
        self.assertEqual(preorder_alerts_from("2026-10-09"),
                         timezone.datetime(2026, 10, 9, tzinfo=ZoneInfo("Europe/London")))
        with self.assertRaises(ValueError):
            preorder_alerts_from("9 Oct")

    def test_install_writes_the_install_moment_once(self):
        import re
        import subprocess
        import tempfile
        from pathlib import Path

        from django.conf import settings as django_settings

        from ripraptor.settings import preorder_alerts_from

        script = (Path(django_settings.BASE_DIR) / "deploy" / "install.sh").read_text()
        line = next(l for l in script.splitlines() if l.startswith("grep -q RIPRAPTOR_PREORDER_ALERTS_FROM .env ||"))
        # Before the service restarts, so the site reads it from its first request.
        self.assertLess(script.index(line), script.index("systemctl restart ripraptor"))
        folder = tempfile.mkdtemp()
        env = Path(folder) / ".env"
        env.write_text("DJANGO_DEBUG=0\n")
        for _ in range(2):
            subprocess.run(["bash", "-c", line], cwd=folder, check=True)
        found = re.findall(r"^RIPRAPTOR_PREORDER_ALERTS_FROM=(.+)$", env.read_text(), re.M)
        self.assertEqual(len(found), 1)
        moment = preorder_alerts_from(found[0])
        self.assertLess(abs((timezone.now() - moment).total_seconds()), 60)


@override_settings(**MAIL)
class ZeptoMailTests(TestCase):
    def test_the_request_zeptomail_receives(self):
        seen = {}

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"data": [{"code": "EM_104"}]}'

        def opener(request, timeout):
            seen["url"], seen["headers"], seen["body"] = request.full_url, dict(request.header_items()), json.loads(request.data)
            return Response()

        mail.send("ben@example.com", "Subject", "text", "<p>html</p>", opener=opener, unsubscribe="https://ripraptor.com/alerts/stop/x/")
        self.assertEqual(seen["url"], "https://api.zeptomail.eu/v1.1/email")
        self.assertEqual(seen["body"]["mime_headers"], {"List-Unsubscribe": "<https://ripraptor.com/alerts/stop/x/>"})
        self.assertEqual(seen["headers"]["Authorization"], "Zoho-enczapikey tok")
        self.assertEqual(seen["body"]["to"], [{"email_address": {"address": "ben@example.com"}}])
        self.assertEqual(seen["body"]["from"], {"address": "alerts@ripraptor.com", "name": "RipRaptor"})

    def test_the_test_command_and_no_settings(self):
        from io import StringIO

        with self.settings(RIPRAPTOR_ZEPTOMAIL_TOKEN=""):
            out = StringIO()
            call_command("send_stock_alerts", stdout=out)
            self.assertIn("Email is not set up", out.getvalue())
        outbox = Outbox()
        with mock.patch.object(mail, "send", outbox):
            out = StringIO()
            call_command("send_stock_alerts", "--test", "ben@example.com", stdout=out)
        self.assertEqual(outbox.sent[0]["to"], "ben@example.com")
        self.assertIn(">Unsubscribe</a>", outbox.sent[0]["html"])
        self.assertTrue(outbox.sent[0]["unsubscribe"])


@override_settings(**MAIL)
class TrackPriceTests(TestCase):
    """Track price: a price alert from a product page a shop has in stock, for a time the visitor picks."""

    def setUp(self):
        self.product = make_product(make_set(make_game()), name="30th Celebration Booster Pack", slug="30th-pack", product_type="booster_pack")
        self.shop = make_retailer("Harbour Games")
        self.listing = make_listing(self.product, self.shop, price="4.99", delivery="2.99", availability="in_stock")
        self.outbox = Outbox()
        patcher = mock.patch.object(mail, "send", self.outbox)
        patcher.start()
        self.addCleanup(patcher.stop)

    def track(self, price="6.50", email="Ben@Example.com", **extra):
        return self.client.post(reverse("web:alert_ask", args=[self.product.slug]),
                                {"track": "1", "price": price, "for": "30", "email": email, **extra})

    def confirmed(self, **extra):
        self.track(**extra)
        alert = StockAlert.objects.get()
        self.client.get(reverse("web:alert_confirm", args=[alert.token]))
        self.outbox.sent.clear()
        alert.refresh_from_db()
        return alert

    def test_track_price_sits_next_to_save_and_its_form_works_without_script(self):
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, 'href="#track" aria-controls="track" data-panel-open><svg class="icon-tool"')
        self.assertContains(page, 'id="track"')
        self.assertContains(page, "It is £7.98 delivered now.")
        self.assertContains(page, '<option value="30" selected>1 month</option>', html=False)
        self.assertNotContains(page, "Email me when it is back in stock")
        # Sold out at every shop: the back-in-stock form instead, and no Track price.
        Listing.objects.filter(pk=self.listing.pk).update(availability="out_of_stock")
        page = self.client.get(self.product.get_absolute_url())
        self.assertNotContains(page, 'href="#track"')
        self.assertContains(page, "Email me when it is back in stock")
        # The owner's case: only eBay has it. Track price follows eBay's price, beside the back-in-stock form.
        ebay = make_listing(self.product, make_retailer("eBay", source_type=Retailer.Source.EBAY), price="10.48",
                            delivery="2.70")
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, 'href="#track" aria-controls="track" data-panel-open><svg class="icon-tool"')
        self.assertContains(page, "It is £13.18 delivered now.")
        self.assertContains(page, "Email me when it is back in stock")
        # Only Amazon: never a price alert on Amazon's price (its Associates rules).
        Listing.objects.filter(pk=ebay.pk).update(retailer=make_retailer("Amazon", source_type=Retailer.Source.AMAZON))
        self.assertNotContains(self.client.get(self.product.get_absolute_url()), 'href="#track"')
        Listing.objects.filter(pk=ebay.pk).delete()
        with self.settings(RIPRAPTOR_ZEPTOMAIL_TOKEN=""):
            Listing.objects.filter(pk=self.listing.pk).update(availability="in_stock")
            self.assertNotContains(self.client.get(self.product.get_absolute_url()), 'href="#track"')

    def test_asking_keeps_the_price_and_time_and_the_confirmation_says_both(self):
        response = self.track(price="£6.50")
        self.assertRedirects(response, f"{self.product.get_absolute_url()}?track=sent#track", fetch_redirect_response=False)
        alert = StockAlert.objects.get()
        self.assertEqual((alert.email, str(alert.max_price), alert.watch_days), ("ben@example.com", "6.50", 30))
        message = self.outbox.sent[0]
        self.assertIn("is in stock for £6.50 or less delivered at a UK shop we check. We will look for 1 month", message["text"])
        page = self.client.get(self.product.get_absolute_url() + "?track=sent")
        self.assertContains(page, "Check your inbox and confirm, then we will start looking.")
        self.assertContains(page, 'class="alert-box buybox-panel track-box is-open"')
        # Asked again before confirming: the newest price and time count.
        self.track(price="5.00", **{"for": "7"})
        alert.refresh_from_db()
        self.assertEqual((str(alert.max_price), alert.watch_days), ("5.00", 7))
        confirm = self.client.get(reverse("web:alert_confirm", args=[alert.token]))
        # Seven days on from now in UK time, so right across the clocks changing too.
        ends = timezone.localtime(timezone.now() + timedelta(days=7)).date()
        self.assertContains(confirm, f"We will look until {ends.day} {ends:%b}")
        self.assertContains(confirm, "for £5.00 or less, delivered")

    def test_a_price_not_below_the_cheapest_now_or_not_a_price_is_turned_back(self):
        self.assertRedirects(self.track(price="7.98"), f"{self.product.get_absolute_url()}?track=under#track",
                             fetch_redirect_response=False)
        self.assertRedirects(self.track(price="cheap"), f"{self.product.get_absolute_url()}?track=price#track",
                             fetch_redirect_response=False)
        self.assertRedirects(self.track(price="0.10"), f"{self.product.get_absolute_url()}?track=price#track",
                             fetch_redirect_response=False)
        self.assertRedirects(self.track(email="nope"), f"{self.product.get_absolute_url()}?track=invalid#track",
                             fetch_redirect_response=False)
        self.assertEqual((StockAlert.objects.count(), self.outbox.sent), (0, []))
        self.assertContains(self.client.get(self.product.get_absolute_url() + "?track=under"),
                            "It is already at or under that price.")
        # A time the form does not offer is the usual month.
        self.track(**{"for": "9999"})
        self.assertEqual(StockAlert.objects.get().watch_days, 30)

    def test_one_email_when_a_shop_has_it_at_or_under_the_price_without_naming_the_shop(self):
        alert = self.confirmed()
        self.assertEqual(alerts.send_due(), (0, 0))   # £7.98, over £6.50
        # Under the price but delivery not known, or only on Amazon: not yet.
        dear = make_retailer("Mystery Shop")
        unknown = make_listing(self.product, dear, price="3.00", availability="in_stock")
        Listing.objects.filter(pk=unknown.pk).update(delivery_known=False, delivered_price="3.00")
        make_listing(self.product, make_retailer("Amazon", source_type=Retailer.Source.AMAZON), price="2.00", delivery="0.00")
        self.assertEqual(alerts.send_due(), (0, 0))
        Listing.objects.filter(pk=self.listing.pk).update(price="3.50", delivered_price="6.49", last_checked=timezone.now())
        self.assertEqual(alerts.send_due(), (1, 0))
        message = self.outbox.sent[0]
        self.assertEqual(message["subject"], "Under your price: 30th Celebration Booster Pack, £6.49 delivered")
        self.assertIn("at or under your £6.50", message["text"])
        self.assertIn("https://ripraptor.com/games/pokemon/booster-packs/30th-pack/", message["text"])
        for part in ("text", "html", "subject"):
            self.assertNotIn("Harbour Games", message[part])
        self.assertFalse(StockAlert.objects.filter(pk=alert.pk).exists())

    def test_ebay_at_or_under_the_price_sends_it_without_naming_ebay(self):
        # The owner: "I track the price of that even when it's on eBay".
        self.confirmed(price="6.50")
        make_listing(self.product, make_retailer("eBay", source_type=Retailer.Source.EBAY), price="6.50", delivery="0.00")
        self.assertEqual(alerts.send_due(), (1, 0))
        message = self.outbox.sent[0]
        self.assertEqual(message["subject"], "Under your price: 30th Celebration Booster Pack, £6.50 delivered")
        for part in ("text", "html", "subject"):
            self.assertNotIn("eBay", message[part])
        # And a price already met on eBay is turned back, as at a shop.
        self.assertRedirects(self.track(price="7.00"), f"{self.product.get_absolute_url()}?track=under#track",
                             fetch_redirect_response=False)

    def test_the_alert_is_deleted_unsent_when_its_time_is_up(self):
        alert = self.confirmed(**{"for": "7"})
        StockAlert.objects.filter(pk=alert.pk).update(confirmed_at=timezone.now() - timedelta(days=7, minutes=1))
        Listing.objects.filter(pk=self.listing.pk).update(delivered_price="5.00")
        self.assertEqual(alerts.send_due(), (0, 0))
        self.assertFalse(StockAlert.objects.exists())
        self.assertEqual(self.outbox.sent, [])

    def test_a_back_in_stock_alert_keeps_working_as_before(self):
        StockAlert.objects.create(product=self.product, email="old@example.com", confirmed_at=timezone.now() - timedelta(days=40))
        self.assertEqual(alerts.send_due(), (1, 0))
        self.assertEqual(self.outbox.sent[0]["subject"], "Back in stock: 30th Celebration Booster Pack")
