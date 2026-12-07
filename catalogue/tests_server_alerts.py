"""Server alerts (catalogue/server_alerts.py, web/server_alerts.py). The owner, 7 Dec 2026: "I want all stuff about
the functionality and the online, and the functionality and statuses of the server in one manageable area, and whether
or not it needs to send ... an email if these things go wrong. And maybe we need to include like a threshold ...
Crawler stops working, needs to send me an email with the last 30 ... of log"."""

import os
import tempfile
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import mail, notify, server_alerts
from .models import Retailer, ServerAlert, ServerSample
from .testing import make_retailer

OWNER = "owner@example.com"


def row(key, **values):
    alert = server_alerts.BY_KEY[key]
    return ServerAlert(key=key, threshold=values.pop("threshold", alert.threshold),
                       minutes=values.pop("minutes", alert.minutes), **values)


def sample(at, **values):
    defaults = {"cpu": 30, "memory_used_mb": 900, "memory_total_mb": 2000, "programs": {}}
    return ServerSample.objects.create(at=at, **{**defaults, **values})


@override_settings(RIPRAPTOR_INBOX_NOTIFY_EMAIL=OWNER, RIPRAPTOR_NTFY_TOPIC="", RIPRAPTOR_CRAWL_PUSHES=True)
class AlertTestCase(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.emails = []
        # The machine running the tests is not the server: its disk and its update list say nothing here.
        for patcher in (mock.patch.object(mail, "enabled", return_value=True),
                        mock.patch.object(mail, "send", lambda to, subject, text, html, **kw:
                                          self.emails.append((to, subject, text))),
                        mock.patch.object(notify, "disk_used", return_value=(40, 50 * 1024 ** 3)),
                        mock.patch.object(server_alerts, "read_file", return_value=None),
                        mock.patch.object(server_alerts, "REBOOT_FILE", "/no/such/file")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def subjects(self):
        return [subject for _to, subject, _text in self.emails]


class EngineTests(AlertTestCase):
    def test_every_alert_has_a_row_with_its_defaults_on_first_use(self):
        rows = server_alerts.rows()
        self.assertEqual(set(rows), {alert.key for alert in server_alerts.ALERTS})
        self.assertEqual((rows["busy"].threshold, rows["busy"].minutes, rows["busy"].email), (80, 15, True))
        self.assertEqual((rows["disk"].threshold, rows["disk"].minutes), (85, None))
        # Every alert's words fill in.
        for alert in server_alerts.ALERTS:
            with self.subTest(alert=alert.key):
                self.assertNotIn("{", server_alerts.described(alert, rows[alert.key]))

    def test_a_problem_emails_once_reminds_daily_and_says_when_it_is_over(self):
        self.prices = 11
        with mock.patch("catalogue.checks.doubtful_count", side_effect=lambda: self.prices):
            server_alerts.run(self.now, only={"prices"})
            server_alerts.run(self.now + timedelta(minutes=5), only={"prices"})
            self.assertEqual(self.subjects(), ["RipRaptor alert: Prices to check"])
            to, _subject, text = self.emails[0]
            self.assertEqual(to, OWNER)
            self.assertIn("11 doubtful prices are waiting", text)
            self.assertIn("This alert: More than 10 doubtful prices wait on Things to check.", text)
            self.assertIn("Server alerts in Admin switches this email off", text)
            server_alerts.run(self.now + timedelta(hours=24, minutes=1), only={"prices"})
            self.assertEqual(self.subjects()[-1], "RipRaptor alert (still): Prices to check")
            self.prices = 2
            server_alerts.run(self.now + timedelta(hours=25), only={"prices"})
            self.assertEqual(self.subjects()[-1], "RipRaptor: Prices to check is back to normal")
            self.assertIn("for about 25 hours 0 minutes", self.emails[-1][2])
            server_alerts.run(self.now + timedelta(hours=26), only={"prices"})
        self.assertEqual(len(self.emails), 3)
        saved = ServerAlert.objects.get(key="prices")
        self.assertEqual((saved.state, saved.since, saved.emailed_at), ("ok", None, None))

    def test_email_me_off_sends_nothing_but_still_shows_the_state(self):
        server_alerts.rows()
        ServerAlert.objects.filter(key="prices").update(email=False)
        with mock.patch("catalogue.checks.doubtful_count", return_value=50):
            server_alerts.run(self.now, only={"prices"})
        self.assertEqual(self.emails, [])
        self.assertEqual(ServerAlert.objects.get(key="prices").state, "problem")

    @override_settings(RIPRAPTOR_CRAWL_PUSHES=False)
    def test_the_servers_switch_stops_every_email(self):
        with mock.patch("catalogue.checks.doubtful_count", return_value=50):
            server_alerts.run(self.now, only={"prices"})
        self.assertEqual(self.emails, [])

    def test_watching_waits_for_the_owners_minutes(self):
        server_alerts.rows()
        ServerAlert.objects.filter(key="website_down").update(minutes=10)
        failing = mock.Mock(side_effect=OSError("Connection refused"))
        with override_settings(TESTING=False), mock.patch.object(server_alerts.urllib.request, "urlopen", failing):
            server_alerts.run(self.now, only={"website_down"})
            self.assertEqual(ServerAlert.objects.get(key="website_down").state, "watching")
            server_alerts.run(self.now + timedelta(minutes=5), only={"website_down"})
            self.assertEqual(self.emails, [])
            server_alerts.run(self.now + timedelta(minutes=10), only={"website_down"})
        self.assertEqual(self.subjects(), ["RipRaptor alert: Website not answering"])
        self.assertIn("Connection refused", self.emails[0][2])
        request = failing.call_args.args[0]
        self.assertEqual(request.full_url, "https://ripraptor.com/robots.txt")
        self.assertEqual(request.get_header("User-agent"), "RipRaptor server check")

    def test_a_check_that_breaks_never_stops_the_others(self):
        with mock.patch("catalogue.checks.doubtful_count", side_effect=RuntimeError("boom")):
            found = {alert.key: reading for alert, _row, reading in server_alerts.run(self.now,
                                                                                         only={"prices", "disk"})}
        self.assertEqual(found["prices"].state, "unknown")
        self.assertIn("boom", found["prices"].words)
        self.assertIn(found["disk"].state, ("ok", "problem"))

    def test_check_now_never_emails_and_never_loses_a_back_to_normal_email(self):
        with mock.patch("catalogue.checks.doubtful_count", return_value=50):
            server_alerts.run(self.now, only={"prices"})
        with mock.patch("catalogue.checks.doubtful_count", return_value=0):
            server_alerts.run(self.now + timedelta(minutes=1), tell=False, only={"prices"})
            self.assertEqual(len(self.emails), 1)
            server_alerts.run(self.now + timedelta(minutes=5), only={"prices"})
        self.assertEqual(self.subjects()[-1], "RipRaptor: Prices to check is back to normal")

    def test_the_command_says_each_alert(self):
        out = StringIO()
        with mock.patch("catalogue.checks.doubtful_count", return_value=0):
            call_command("check_alerts", stdout=out)
        self.assertIn("Prices to check: OK. 0 doubtful prices waiting.", out.getvalue())
        self.assertIn("Website not answering: Can't tell. Not checked on a development copy.", out.getvalue())


class CheckTests(AlertTestCase):
    def test_memory(self):
        for minute in range(10):
            sample(self.now - timedelta(minutes=minute), memory_used_mb=1900)
        self.assertEqual(server_alerts.check_memory(row("memory"), self.now).state, "problem")
        self.assertEqual(server_alerts.check_memory(row("memory", threshold=96), self.now).state, "ok")

    def test_slow_pages_need_enough_pages_to_judge(self):
        for minute in range(15):
            sample(self.now - timedelta(minutes=minute), pages=10, page_ms=1400)
        reading = server_alerts.check_slow(row("website_slow"), self.now)
        self.assertEqual(reading.state, "problem")
        self.assertIn("1400 ms on average", reading.words)
        ServerSample.objects.all().delete()
        sample(self.now, pages=3, page_ms=9000)
        self.assertEqual(server_alerts.check_slow(row("website_slow"), self.now).state, "ok")

    def test_search_engines_turned_away(self):
        sample(self.now, requests={"by": {"Google|product": [60, 9000], "Google|away": [40, 40], "Meta|away": [99, 9],
                                          "Bing|product": [10, 900]}})
        reading = server_alerts.check_bots_away(row("bots_away"), self.now)
        self.assertEqual(reading.state, "problem")
        self.assertIn("36% of search engine requests (40 of 110)", reading.words)
        self.assertEqual(server_alerts.check_bots_away(row("bots_away", threshold=50), self.now).state, "ok")

    def test_no_prices_read_and_pause_all(self):
        shop = make_retailer("Harbour Games")
        Retailer.objects.filter(pk=shop.pk).update(last_ok_at=self.now - timedelta(minutes=120))
        self.assertEqual(server_alerts.check_reading(row("reading"), self.now).state, "problem")
        self.assertEqual(server_alerts.check_reading(row("reading", threshold=180), self.now).state, "ok")
        with mock.patch("catalogue.crawl.all_paused", return_value=True):
            self.assertEqual(server_alerts.check_reading(row("reading"), self.now).state, "ok")

    def test_backups(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "backups").mkdir()
        database = folder / "db.sqlite3"
        with mock.patch.object(server_alerts, "database_folder", return_value=folder), \
                mock.patch.dict(server_alerts.connection.settings_dict, {"NAME": str(database)}):
            self.assertIn("no database backup", server_alerts.check_backup(row("backup"), self.now).words)
            copy = folder / "backups" / "db.sqlite3.20261207-004000.bak"
            copy.write_text("x")
            self.assertEqual(server_alerts.check_backup(row("backup"), self.now).state, "ok")
            old = (self.now - timedelta(hours=40)).timestamp()
            os.utime(copy, (old, old))
            self.assertEqual(server_alerts.check_backup(row("backup"), self.now).state, "problem")
        with mock.patch.object(server_alerts, "database_folder", return_value=None):
            self.assertEqual(server_alerts.check_backup(row("backup"), self.now).state, "unknown")

    def test_security_updates_read_from_ubuntus_own_list(self):
        listed = "\n12 updates can be applied immediately.\n4 of these updates are standard security updates.\n"
        self.assertEqual(server_alerts.security_waiting(listed), 4)
        self.assertEqual(server_alerts.security_waiting("1 of these updates is a standard security update."), 1)
        self.assertEqual(server_alerts.security_waiting("0 updates can be applied immediately."), 0)
        self.assertIsNone(server_alerts.security_waiting(None))
        updates = row("updates")
        with mock.patch.object(server_alerts, "read_file", return_value=listed), \
                mock.patch.object(server_alerts, "REBOOT_FILE", "/no/such/file"):
            self.assertEqual(server_alerts.check_updates(updates, self.now).state, "watching")
            updates.since = self.now - timedelta(days=3)
            self.assertEqual(server_alerts.check_updates(updates, self.now).state, "problem")
        with mock.patch.object(server_alerts, "read_file", return_value=None), \
                mock.patch.object(server_alerts, "REBOOT_FILE", "/no/such/file"):
            self.assertEqual(server_alerts.check_updates(row("updates"), self.now).state, "unknown")

    def test_certificate(self):
        with override_settings(TESTING=False), mock.patch.object(server_alerts, "certificate_days", return_value=9):
            reading = server_alerts.check_certificate(row("certificate"), self.now)
        self.assertEqual(reading.state, "problem")
        self.assertIn("ripraptor.com has 9 days left", reading.words)
        with override_settings(TESTING=False), mock.patch.object(server_alerts, "certificate_days", return_value=60):
            self.assertEqual(server_alerts.check_certificate(row("certificate"), self.now).state, "ok")

    def test_the_tests_never_look_at_the_live_site(self):
        with mock.patch.object(server_alerts.urllib.request, "urlopen") as opened, \
                mock.patch.object(server_alerts, "certificate_days") as asked:
            server_alerts.run(self.now, only={"website_down", "certificate"})
        opened.assert_not_called()
        asked.assert_not_called()


class PageTests(AlertTestCase):
    def setUp(self):
        super().setUp()
        owner = get_user_model().objects.create_superuser("owner", OWNER, "pw")
        self.client.force_login(owner)
        self.url = reverse("server_alerts")

    def form(self, **changes):
        fields = {}
        for alert in server_alerts.ALERTS:
            fields[f"{alert.key}-threshold"] = alert.threshold
            if alert.minutes is not None:
                fields[f"{alert.key}-minutes"] = alert.minutes
            fields[f"{alert.key}-email"] = "on"
        fields.update(changes)
        return {key: value for key, value in fields.items() if value is not None}

    def test_the_page_lists_every_alert_in_three_groups(self):
        page = self.client.get(self.url)
        self.assertContains(page, "<h2>The website</h2>")
        self.assertContains(page, "<h2>The server</h2>")
        self.assertContains(page, "<h2>Shop reading</h2>")
        for alert in server_alerts.ALERTS:
            self.assertContains(page, f"<h3>{alert.name}</h3>")
            self.assertContains(page, f'name="{alert.key}-threshold"')
        self.assertContains(page, "Not checked yet")
        self.assertContains(page, f"Emails go to <strong>{OWNER}</strong>")
        self.assertContains(page, "When the whole server is off")
        self.assertEqual(page["X-Robots-Tag"], "noindex, nofollow")

    def test_saving_sets_thresholds_minutes_and_email(self):
        response = self.client.post(self.url, self.form(**{"busy-threshold": "85", "busy-minutes": "20",
                                                           "disk-email": None, "action": "save"}), follow=True)
        self.assertContains(response, "Saved.")
        busy, disk = ServerAlert.objects.get(key="busy"), ServerAlert.objects.get(key="disk")
        self.assertEqual((busy.threshold, busy.minutes, busy.email), (85, 20, True))
        self.assertFalse(disk.email)
        self.assertContains(self.client.get(self.url), "at least 85% busy for 20 minutes")

    def test_a_number_that_cannot_be_used_is_refused_and_the_rest_saved(self):
        response = self.client.post(self.url, self.form(**{"busy-threshold": "150", "memory-threshold": "x",
                                                           "disk-threshold": "90", "action": "save"}), follow=True)
        self.assertContains(response, "Server busy: 150 is not a usable number of %.")
        self.assertContains(response, "Memory nearly full: type a whole number of %.")
        self.assertEqual(ServerAlert.objects.get(key="busy").threshold, 80)
        self.assertEqual(ServerAlert.objects.get(key="disk").threshold, 90)

    def test_check_now_looks_without_emailing(self):
        with mock.patch("catalogue.checks.doubtful_count", return_value=50):
            response = self.client.post(self.url, {"action": "check"}, follow=True)
        self.assertContains(response, "Checked just now.")
        self.assertContains(response, "50 doubtful prices are waiting on Things to check.")
        self.assertContains(response, "1 alert is wrong now</b>Prices to check.")
        self.assertEqual(self.emails, [])
        # Admin home says so under Needs you.
        home = self.client.get(reverse("admin:index"))
        self.assertContains(home, "<strong>Server alert: Prices to check.</strong>")

    def test_a_test_email(self):
        response = self.client.post(self.url, {"action": "test"}, follow=True)
        self.assertContains(response, "A test email has gone.")
        self.assertEqual(self.subjects(), ["RipRaptor test alert"])
        with override_settings(RIPRAPTOR_INBOX_NOTIFY_EMAIL=""):
            response = self.client.post(self.url, {"action": "test"}, follow=True)
            self.assertContains(response, "The test email could not be sent.")
            self.assertContains(self.client.get(self.url), "No email can be sent")

    def test_only_staff(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)


class NothingSecretTests(AlertTestCase):
    def test_the_push_names_nothing(self):
        pushes = []
        with override_settings(RIPRAPTOR_NTFY_TOPIC="rr-test"), \
                mock.patch.object(notify.urllib.request, "urlopen",
                                  lambda request, timeout=None: pushes.append(request) or mock.MagicMock()), \
                mock.patch("catalogue.checks.doubtful_count", return_value=50):
            server_alerts.run(self.now, only={"prices"})
        self.assertEqual([request.get_header("Title") for request in pushes], ["RipRaptor alert: Prices to check"])
        self.assertEqual(pushes[0].data, b"Open admin to read it.")
