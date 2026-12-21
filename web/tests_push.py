"""Push notifications for alerts (catalogue/push.py, web/push_views.py). The owner, 30 Nov 2026, trying the Android
app: "could it send push notifications for all alerts?", and of the ways offered he chose email and push together.
No test sends anything to a push service: a fake one stands in."""

import json
from io import StringIO
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalogue import alerts, mail, push
from catalogue.models import PushDevice, StockAlert
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

from .tests_alerts import MAIL, Outbox

FCM = "https://fcm.googleapis.com/fcm/send/abc123"
# The keys of the device in RFC 8291's own example.
P256DH = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"


class Service:
    """A push service that answers each POST with the next of ``statuses`` (201 when there are no more)."""

    def __init__(self, *statuses):
        self.statuses, self.asked = list(statuses), []

    def __call__(self, request, timeout=None):
        self.asked.append(request)
        status = self.statuses.pop(0) if self.statuses else 201
        if status >= 400:
            import urllib.error

            raise urllib.error.HTTPError(request.full_url, status, "refused", {}, None)
        return mock.MagicMock(__enter__=lambda s: mock.Mock(status=status), __exit__=lambda *a: False)


class EncryptionTests(TestCase):
    def test_a_message_is_sealed_exactly_as_the_standard_does_in_its_own_example(self):
        # RFC 8291, Appendix A: with its keys and salt the bytes must be its bytes.
        sender = ec.derive_private_key(
            int.from_bytes(push.unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
        sealed = push.encrypt(b"When I grow up, I want to be a watermelon", push.unb64(P256DH), push.unb64(AUTH),
                              salt=push.unb64("DGv6ra1nlYgDCS1FRnbzlw"), sender=sender)
        self.assertEqual(push.b64(sealed), (
            "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3"
            "jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"))
        # A fresh salt and key each time otherwise: the same message never reads the same twice.
        again = [push.encrypt(b"news", push.unb64(P256DH), push.unb64(AUTH)) for _ in range(2)]
        self.assertNotEqual(*again)

    def test_a_push_is_signed_as_the_sites_with_a_key_that_never_changes(self):
        self.assertEqual(push.public_key(), push.public_key())
        self.assertEqual(len(push.unb64(push.public_key())), 65)
        with self.settings(SECRET_KEY="another"):
            self.assertNotEqual(push.public_key(), push.b64(push.point(push.vapid_key().public_key())) + "x")
            other = push.public_key()
        self.assertNotEqual(other, push.public_key())
        header = push.signed_as_ours(FCM, now=1_800_000_000)
        token, key = header.removeprefix("vapid t=").split(", k=")
        self.assertEqual(key, push.public_key())
        head, claims, signature = token.split(".")
        self.assertEqual(json.loads(push.unb64(head)), {"typ": "JWT", "alg": "ES256"})
        self.assertEqual(json.loads(push.unb64(claims)), {
            "aud": "https://fcm.googleapis.com", "exp": 1_800_000_000 + 12 * 3600, "sub": settings.RIPRAPTOR_SITE_URL})
        raw = push.unb64(signature)
        self.assertEqual(len(raw), 64)
        # The signature is the site's key's: its public half checks it.
        push.vapid_key().public_key().verify(
            encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
            f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))


class DeviceTests(TestCase):
    def test_only_an_address_at_a_push_service_the_site_knows_is_ever_called(self):
        for good in (FCM, "https://updates.push.services.mozilla.com/wpush/v2/x", "https://web.push.apple.com/Qx",
                     "https://wns2-par02p.notify.windows.com/w/?token=x"):
            self.assertTrue(push.service_of(good), good)
        for bad in ("http://fcm.googleapis.com/x", "https://evil.example/x", "https://fcm.googleapis.com.evil.example/x",
                    "https://fcm.googleapis.com:8443/x", "https://user@fcm.googleapis.com/x", "https://127.0.0.1/x",
                    "https://localhost/x", "file:///etc/passwd", "", "https://fcm.googleapis.com/" + "x" * 600):
            self.assertEqual(push.service_of(bad), "", bad)
            with self.assertRaises(push.Refused):
                push.add("ben@example.com", bad, P256DH, AUTH)
        for key, secret in (("short", AUTH), (P256DH, "short"), ("", ""), (P256DH[:-4] + "!!!!", AUTH)):
            with self.assertRaises(push.Refused):
                push.add("ben@example.com", FCM, key, secret)
        self.assertEqual(PushDevice.objects.count(), 0)

    def test_a_device_is_kept_once_and_an_address_keeps_five(self):
        push.add("Ben@Example.com ", FCM, P256DH, AUTH)
        push.add("ben@example.com", FCM, P256DH, AUTH)
        device = PushDevice.objects.get()
        self.assertEqual((device.email, device.service), ("ben@example.com", "fcm.googleapis.com"))
        # The same phone confirming another address's alert is that address's now.
        push.add("other@example.com", FCM, P256DH, AUTH)
        self.assertEqual(PushDevice.objects.get().email, "other@example.com")
        for n in range(7):
            push.add("ben@example.com", f"{FCM}{n}", P256DH, AUTH)
        self.assertEqual(PushDevice.objects.filter(email="ben@example.com").count(), push.DEVICES_PER_EMAIL)
        self.assertEqual(push.remove(f"{FCM}6"), 1)
        self.assertEqual(push.remove("https://fcm.googleapis.com/never"), 0)

    def test_the_token_names_its_address_for_an_hour_and_cannot_be_made_up(self):
        token = push.link_token("Ben@Example.com")
        self.assertEqual(push.link_email(token), "ben@example.com")
        self.assertIsNone(push.link_email(token[:-2] + "xx"))
        self.assertIsNone(push.link_email(""))
        with mock.patch("django.core.signing.time.time", return_value=timezone.now().timestamp() + push.LINK_SECONDS + 5):
            self.assertIsNone(push.link_email(token))


class SendingTests(TestCase):
    def setUp(self):
        self.device = push.add("ben@example.com", FCM, P256DH, AUTH)

    def test_an_alert_goes_to_each_of_the_addresss_devices_sealed_and_signed(self):
        push.add("ben@example.com", FCM + "2", P256DH, AUTH)
        push.add("someone@example.com", FCM + "3", P256DH, AUTH)
        service = Service()
        sent = push.alert("Ben@Example.com", "Back in stock: Surging Sparks Booster Bundle",
                          "https://ripraptor.com/products/ssp-bundle/", "£29.99 at Harbour Games.", opener=service)
        self.assertEqual(sent, 2)
        self.assertEqual(sorted(request.full_url for request in service.asked), [FCM, FCM + "2"])
        request = service.asked[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-encoding"), "aes128gcm")
        self.assertEqual(request.get_header("Ttl"), str(push.TTL))
        self.assertTrue(request.get_header("Authorization").startswith("vapid t="))
        # Sealed: none of its words can be read on the way.
        self.assertNotIn(b"Surging", request.data)
        self.assertIsNotNone(PushDevice.objects.get(pk=self.device.pk).last_sent_at)

    def test_what_is_sent_is_the_news_and_its_page_marked_as_a_notification(self):
        made = json.loads(push.message("Back in stock: " + "x" * 300, push.tagged("https://ripraptor.com/drops/#drop-4"),
                                       "y" * 500))
        self.assertEqual((len(made["title"]), len(made["body"])), (120, 240))
        self.assertEqual(made["url"], "https://ripraptor.com/drops/?utm_source=push&utm_medium=notification"
                                      "&utm_campaign=alert#drop-4")
        self.assertEqual(push.tagged("https://ripraptor.com/search/?game=pokemon"),
                         "https://ripraptor.com/search/?game=pokemon&utm_source=push&utm_medium=notification"
                         "&utm_campaign=alert")

    def test_a_device_the_service_says_is_gone_is_forgotten_and_one_that_keeps_failing_too(self):
        self.assertEqual(push.alert("ben@example.com", "News", "https://ripraptor.com/", opener=Service(410)), 0)
        self.assertEqual(PushDevice.objects.count(), 0)
        device = push.add("ben@example.com", FCM, P256DH, AUTH)
        for n in range(1, push.FAILURES):
            push.alert("ben@example.com", "News", "https://ripraptor.com/", opener=Service(500))
            self.assertEqual(PushDevice.objects.get(pk=device.pk).failures, n)
        push.alert("ben@example.com", "News", "https://ripraptor.com/", opener=Service(500))
        self.assertEqual(PushDevice.objects.count(), 0)
        # One that works again starts afresh.
        device = push.add("ben@example.com", FCM, P256DH, AUTH)
        push.alert("ben@example.com", "News", "https://ripraptor.com/", opener=Service(503))
        push.alert("ben@example.com", "News", "https://ripraptor.com/", opener=Service(201))
        self.assertEqual(PushDevice.objects.get(pk=device.pk).failures, 0)

    def test_a_push_that_breaks_never_stops_the_alerts(self):
        def broken(request, timeout=None):
            raise RuntimeError("the push service fell over")

        with self.assertLogs("catalogue.push", level="ERROR"):
            self.assertEqual(push.alert("ben@example.com", "News", "https://ripraptor.com/", opener=broken), 0)
        # No device, no call at all.
        self.assertEqual(push.alert("nobody@example.com", "News", "https://ripraptor.com/", opener=broken), 0)


@override_settings(**MAIL)
class AlertPushTests(TestCase):
    """The pages an alert's own link opens offer Notify this device too, and a sent alert reaches the device."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.product = make_product(make_set(make_game()), name="30th Celebration Booster Bundle", slug="30th-bundle",
                                    product_type="bundle")
        self.shop = make_retailer("Harbour Games")
        self.listing = make_listing(self.product, self.shop, price="29.99", delivery="3.00", availability="out_of_stock")
        self.outbox = Outbox()
        patcher = mock.patch.object(mail, "send", self.outbox)
        patcher.start()
        self.addCleanup(patcher.stop)

    def confirmed(self, email="ben@example.com"):
        self.client.post(reverse("web:alert_ask", args=[self.product.slug]), {"email": email})
        alert = StockAlert.objects.get(email=email)
        return alert, self.client.get(reverse("web:alert_confirm", args=[alert.token]))

    def token_on(self, page):
        import re

        return re.search(r'data-push-token="([^"]+)"', page.content.decode()).group(1)

    def test_the_confirmation_page_offers_it_with_the_sites_key_and_a_token_for_its_address(self):
        _alert, page = self.confirmed()
        self.assertContains(page, '<h2 class="guide-box__title">Notify this device too</h2>')
        self.assertContains(page, f'data-push-key="{push.public_key()}"')
        self.assertContains(page, 'data-push-url="/alerts/push/on/" data-push-off-url="/alerts/push/off/" data-worker="/sw.js"')
        self.assertContains(page, '<button class="button" type="button" data-push-on>Turn on notifications</button>')
        self.assertContains(page, "js/push.js")
        # Hidden until the script finds the browser can do it: the alert works by email without it.
        self.assertContains(page, '<div class="guide-box" hidden data-push ')
        self.assertEqual(push.link_email(self.token_on(page)), "ben@example.com")
        self.assertEqual(page.content.decode().count("<h1"), 1)

    def test_a_link_that_confirms_nothing_offers_nothing(self):
        gone = self.client.get(reverse("web:alert_confirm", args=["no-such-token"]))
        self.assertNotContains(gone, "data-push")
        alert, _page = self.confirmed()
        self.assertNotContains(self.client.get(reverse("web:alert_stop", args=[alert.token])), "data-push")
        # And nowhere when the server cannot send one.
        with mock.patch.object(push, "ready", return_value=False):
            _alert, page = self.confirmed("other@example.com")
            self.assertNotContains(page, "data-push")

    def test_turning_it_on_keeps_the_device_for_that_address_only(self):
        _alert, page = self.confirmed()
        fields = {"token": self.token_on(page), "endpoint": FCM, "p256dh": P256DH, "auth": AUTH}
        self.assertEqual(self.client.post(reverse("web:push_on"), fields).status_code, 204)
        self.assertEqual(PushDevice.objects.get().email, "ben@example.com")
        # No token, a made-up one, or an address the site does not send to: refused, and nothing is kept.
        PushDevice.objects.all().delete()
        for wrong in ({"token": ""}, {"token": "made.up.token"}, {"endpoint": "https://evil.example/hook"},
                      {"p256dh": "nonsense"}):
            self.assertEqual(self.client.post(reverse("web:push_on"), {**fields, **wrong}).status_code, 400, wrong)
        self.assertEqual(PushDevice.objects.count(), 0)
        self.assertEqual(self.client.get(reverse("web:push_on")).status_code, 405)
        # It is the site's own form: a post from elsewhere, with no CSRF token, is turned away.
        self.assertEqual(Client(enforce_csrf_checks=True).post(reverse("web:push_on"), fields).status_code, 403)

    def test_turning_it_off_forgets_the_device(self):
        push.add("ben@example.com", FCM, P256DH, AUTH)
        self.assertEqual(self.client.post(reverse("web:push_off"), {"endpoint": FCM}).status_code, 204)
        self.assertEqual(PushDevice.objects.count(), 0)
        self.assertEqual(self.client.post(reverse("web:push_off"), {"endpoint": FCM}).status_code, 204)

    def test_one_connection_cannot_hammer_it(self):
        from web import push_views

        for _ in range(push_views.ASKS_PER_ADDRESS_HOUR):
            self.client.post(reverse("web:push_off"), {"endpoint": FCM})
        self.assertEqual(self.client.post(reverse("web:push_off"), {"endpoint": FCM}).status_code, 429)
        self.assertEqual(self.client.post(reverse("web:push_on"), {}).status_code, 429)

    def test_a_restock_is_emailed_and_then_pushed_with_the_same_words_and_page(self):
        self.confirmed()
        push.add("ben@example.com", FCM, P256DH, AUTH)
        type(self.listing).objects.filter(pk=self.listing.pk).update(availability="in_stock")
        with mock.patch.object(push, "alert") as pushed:
            self.assertEqual(alerts.send_due(), (1, 0))
        email = self.outbox.sent[-1]
        pushed.assert_called_once()
        to, title, url, body = pushed.call_args.args
        self.assertEqual((to, title), ("ben@example.com", email["subject"]))
        self.assertEqual(title, "Back in stock: 30th Celebration Booster Bundle")
        self.assertEqual(url, "https://ripraptor.com/games/pokemon/booster-bundles/30th-bundle/")
        # When the shop was really read, in the email and the push alike: it said "checked just now" of any price.
        self.assertIn("at Harbour Games, checked 1 hour ago.", body)
        self.assertIn("checked 1 hour ago", email["text"])

    def test_no_email_no_push(self):
        self.confirmed()
        type(self.listing).objects.filter(pk=self.listing.pk).update(availability="in_stock")

        def refuse(*args, **kwargs):
            raise mail.MailError("the mail service is down")

        with mock.patch.object(mail, "send", refuse), mock.patch.object(push, "alert") as pushed:
            self.assertEqual(alerts.send_due(), (0, 1))
        pushed.assert_not_called()

    def test_a_device_whose_address_has_no_alert_left_is_forgotten_with_the_alert_emails(self):
        self.confirmed()
        push.add("ben@example.com", FCM, P256DH, AUTH)
        push.add("gone@example.com", FCM + "2", P256DH, AUTH)
        out = StringIO()
        call_command("send_stock_alerts", stdout=out)
        self.assertEqual(list(PushDevice.objects.values_list("email", flat=True)), ["ben@example.com"])
        self.assertIn("1 notification device with no alert left forgotten.", out.getvalue())

    def test_your_alerts_offers_it_too(self):
        from catalogue import manage_alerts

        self.confirmed()
        page = self.client.get(reverse("web:alerts_manage", args=[manage_alerts.token_for("ben@example.com")]))
        self.assertContains(page, "Notify this device too")
        self.assertEqual(push.link_email(self.token_on(page)), "ben@example.com")
        self.assertEqual(page["Cache-Control"], "no-store")


class WorkerAndTermsTests(TestCase):
    def test_the_service_worker_shows_a_push_and_opens_only_the_sites_own_pages(self):
        script = self.client.get("/sw.js").content.decode()
        self.assertIn('self.addEventListener("push", (event) => {', script)
        self.assertIn('self.registration.showNotification(news.title || "RipRaptor", {', script)
        self.assertIn('icon: "/static/img/app-icon-512.png"', script)
        self.assertIn('self.addEventListener("notificationclick", (event) => {', script)
        self.assertIn("if (url.origin !== self.location.origin) return;", script)
        self.assertIn("event.waitUntil(self.clients.openWindow(url.href));", script)

    def test_the_script_asks_first_and_sends_only_to_the_site(self):
        script = Path(finders.find("js/push.js")).read_text()
        self.assertIn('if ((await Notification.requestPermission()) !== "granted") {', script)
        self.assertIn("userVisibleOnly: true", script)
        self.assertIn('"X-CSRFToken": csrf', script)
        self.assertEqual(script.count("fetch("), 1)
        self.assertNotIn("http", script.replace("https://", "", 0).split("fetch(")[1].split(")")[0])

    def test_the_terms_say_what_is_kept_and_name_no_supplier(self):
        cache.clear()
        page = self.client.get(reverse("web:terms"))
        self.assertContains(page, "your browser gives us a notification address for that phone or computer")
        self.assertContains(page, "deleted when you turn notifications off, when your alerts end, or when it stops working")
        from content.registry import REGISTRY

        words = " ".join(REGISTRY[key].default for key in REGISTRY if key.startswith(("alerts.push", "terms.data.push")))
        for name in ("Google", "Firebase", "FCM", "Mozilla", "Apple", "—", "!"):
            self.assertNotIn(name, words)

    def test_the_app_is_built_to_show_them(self):
        app = json.loads((Path(settings.BASE_DIR) / "android" / "twa-manifest.json").read_text())
        self.assertTrue(app["enableNotifications"])
        self.assertIn("cryptography", (Path(settings.BASE_DIR) / "requirements.txt").read_text())
