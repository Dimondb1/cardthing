"""The Crawl health page: what each shop's reading is doing, with one-tap buttons to change it."""

import html
import re
import tempfile
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from catalogue import crawl
from catalogue.models import CrawlerSettings, ImportRun, Retailer, WorkerState
from catalogue.testing import make_retailer


class CrawlPageTests(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        moved = override_settings(RIPRAPTOR_CACHE_DIR=self.folder)
        moved.enable()
        self.addCleanup(moved.disable)
        self.now = timezone.now()
        self.shop = self.make_shop("Harbour Games")
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))
        self.url = reverse("crawl")

    def make_shop(self, name, **kwargs):
        kwargs.setdefault("source_type", Retailer.Source.SHOPIFY)
        kwargs.setdefault("source_url", f"https://{name.lower().replace(' ', '-')}.example/")
        return make_retailer(name, **kwargs)

    def run_due(self, *args, **options):
        """import_prices with a fake read. Returns the names read and what it printed."""
        read = []

        def fake_run(retailer, feed_path=None):
            read.append(retailer.name)
            return ImportRun.objects.create(retailer=retailer, finished_at=timezone.now())

        out = StringIO()
        with mock.patch("catalogue.management.commands.import_prices.run_import", fake_run):
            call_command("import_prices", *args, stdout=out, stderr=StringIO(), **options)
        return read, out.getvalue()

    def test_page_is_staff_only_and_linked_from_the_admin_index_and_insights(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Crawl health")
        self.assertContains(page, "Harbour Games")
        self.assertContains(page, 'id="shop-harbour-games"')
        self.assertContains(self.client.get(reverse("admin:index")), self.url)
        self.assertContains(self.client.get(reverse("insights")), f"{self.url}#shop-harbour-games")
        self.client.logout()
        page = self.client.get(self.url)
        self.assertEqual(page.status_code, 302)
        self.assertIn("/admin/login/", page["Location"])
        self.client.post(self.url, {"action": "pause", "shop": self.shop.pk})
        self.shop.refresh_from_db()
        self.assertFalse(self.shop.reading_paused)

    def test_the_page_says_the_readers_memory_against_its_limit(self):
        from catalogue.models import WorkerState

        WorkerState.objects.update_or_create(pk=1, defaults={
            "heartbeat_at": timezone.now(), "started_at": timezone.now(), "memory_mb": 312, "memory_limit_mb": 630,
            "note": "Restarted at 14:02 to free memory: it was using 480 MB of its 630 MB limit."})
        page = self.client.get(self.url).content.decode()
        self.assertIn('<p class="note" id="worker-memory">Memory: 312 MB of its 630 MB limit. Past 472 MB it finishes '
                      'its reads and restarts itself.</p>', page)
        self.assertIn("Last restart: Restarted at 14:02 to free memory", page)

    def test_read_now_clears_the_wait_and_pause_and_resume_set_the_shop(self):
        self.shop.next_read_at = self.now + timedelta(hours=3)
        self.shop.backoff_until = self.now + timedelta(hours=2)
        self.shop.error_streak = 5
        self.shop.save()
        page = self.client.post(self.url, {"action": "read_now", "shop": self.shop.pk}, follow=True)
        self.assertRedirects(page, self.url)
        self.assertContains(page, "Harbour Games is at the top of the queue and will be read at the next hourly read: "
                                  "the background reader is not running.")
        self.shop.refresh_from_db()
        # First in line: due longer than any shop already overdue (the owner, 24 Nov 2026: "nothing feels like it
        # works": made due now, it went behind every shop waiting).
        self.assertLessEqual(self.shop.next_read_at, timezone.now() - crawl.READ_NOW_AHEAD)
        self.assertGreaterEqual(self.shop.next_read_at, self.now - crawl.READ_NOW_AHEAD)
        self.assertEqual((self.shop.backoff_until, self.shop.error_streak), (None, 0))
        self.assertEqual(self.run_due(due=True)[0], ["Harbour Games"])

        page = self.client.post(self.url, {"action": "pause", "shop": self.shop.pk}, follow=True)
        self.assertRedirects(page, self.url)
        self.assertContains(page, "Harbour Games is paused.")
        self.shop.refresh_from_db()
        self.assertTrue(self.shop.reading_paused)
        self.assertContains(page, 'value="Resume"')
        # A second tap from a page loaded before the first keeps it paused.
        self.client.post(self.url, {"action": "pause", "shop": self.shop.pk})
        self.shop.refresh_from_db()
        self.assertTrue(self.shop.reading_paused)
        page = self.client.post(self.url, {"action": "read_now", "shop": self.shop.pk}, follow=True)
        self.assertContains(page, "It is paused: tap Resume as well.")

        page = self.client.post(self.url, {"action": "resume", "shop": self.shop.pk}, follow=True)
        self.assertRedirects(page, self.url)
        self.assertContains(page, "Harbour Games will be read on its schedule again.")
        self.shop.refresh_from_db()
        self.assertFalse(self.shop.reading_paused)

    def test_the_page_says_what_ebay_last_said_was_left_of_the_days_allowances(self):
        # The owner, 6 Nov 2026: "in the past we've always exhausted it".
        self.assertNotContains(self.client.get(self.url), "eBay today")
        WorkerState.objects.update_or_create(pk=1, defaults={"ebay_usage": {
            "searches": 3870, "lookups": 4610, "reset": "2026-11-07T08:00:00.000Z",
            "asked_at": (self.now - timedelta(minutes=12)).isoformat(),
        }})
        page = self.client.get(self.url)
        self.assertContains(page, "eBay today, as of ")
        self.assertContains(page, "3870 searches left, resetting ")
        self.assertContains(page, "The hourly search finds new products on eBay and keeps known listings fresh.")
        self.assertNotContains(page, "item lookups")
        WorkerState.objects.filter(pk=1).update(ebay_usage={"searches": None, "lookups": 200, "reset": "", "asked_at": self.now.isoformat()})
        self.assertContains(self.client.get(self.url), "searches left not counted.")

    def test_read_all_makes_every_scheduled_shop_due_now_and_leaves_paused_ones(self):
        # The owner, 6 Nov 2026: "a quick feature in admin Crawl health to read all".
        other = self.make_shop("Northgate Cards", next_read_at=self.now + timedelta(hours=2), error_streak=3,
                               backoff_until=self.now + timedelta(hours=1))
        paused = self.make_shop("Paused Cards", reading_paused=True, next_read_at=self.now + timedelta(hours=2))
        by_hand = make_retailer("By Hand", source_type=Retailer.Source.MANUAL, next_read_at=self.now + timedelta(hours=2))
        self.shop.next_read_at = self.now + timedelta(hours=3)
        self.shop.save()
        page = self.client.post(self.url, {"action": "read_all"}, follow=True)
        self.assertRedirects(page, self.url)
        self.assertContains(page, "2 shops will be read at the next hourly read. 1 paused shop stays paused: tap Resume to include it.")
        for shop in (self.shop, other):
            shop.refresh_from_db()
            self.assertLessEqual(shop.next_read_at, timezone.now())
            self.assertEqual((shop.backoff_until, shop.error_streak), (None, 0))
        for shop in (paused, by_hand):
            shop.refresh_from_db()
            self.assertEqual(shop.next_read_at, self.now + timedelta(hours=2))
        self.assertEqual(self.run_due(due=True)[0], ["Harbour Games", "Northgate Cards"])

    def test_a_drop_day_reads_every_shop_more_often_for_a_while(self):
        # The owner, 6 Nov 2026: "an interval override for drop days, so during a drop day we can refresh more
        # frequently".
        self.shop.read_every_minutes = 60
        self.shop.next_read_at = self.now + timedelta(hours=3)
        self.shop.save()
        page = self.client.get(self.url)
        self.assertContains(page, "Turn on faster reads")
        self.assertContains(page, '<select name="minutes"><option value="10">10</option><option value="15" selected>15</option>'
                                  '<option value="30">30</option></select>', html=False)
        page = self.client.post(self.url, {"action": "fast_on", "minutes": "15", "hours": "12"}, follow=True)
        self.assertRedirects(page, self.url)
        self.assertContains(page, "Faster reads are on for 12 hours: every shop is read at least every 15 minutes, and 1 shop "
                                  "will be read at the next hourly read.")
        self.assertContains(page, "The background reader is not running")
        self.assertContains(page, "Faster reads on until")
        self.assertContains(page, "Turn off faster reads")
        state = WorkerState.current()
        self.assertEqual(state.fast_minutes, 15)
        self.assertAlmostEqual(state.fast_until, self.now + timedelta(hours=12), delta=timedelta(minutes=1))
        self.shop.refresh_from_db()
        self.assertLessEqual(self.shop.next_read_at, timezone.now())
        # While it is on, a read that worked sets the next one by the faster interval; the slow-shop floor still holds.
        self.assertEqual(self.shop.cadence_for(self.now, 60), self.now + timedelta(minutes=15))
        self.assertEqual(self.shop.cadence_for(self.now, 10 * 60), self.now + timedelta(minutes=30))
        self.assertEqual(WorkerState.fast_read_minutes(self.now), 15)
        # A shop read every five minutes anyway keeps its own, faster, schedule.
        self.shop.read_every_minutes = 5
        self.assertEqual(self.shop.cadence_for(self.now, 0), self.now + timedelta(minutes=5))
        self.shop.read_every_minutes = 60
        # When the time is up, each shop's own schedule applies again, with nothing to tap.
        later = self.now + timedelta(hours=13)
        self.assertEqual(self.shop.cadence_for(later, 60), later + timedelta(minutes=60))
        self.assertEqual(WorkerState.fast_read_minutes(later), 0)
        self.assertIsNone(crawl.fast_read(now=later))
        # Turned off early.
        page = self.client.post(self.url, {"action": "fast_off"}, follow=True)
        self.assertContains(page, "Faster reads are off.")
        self.assertIsNone(WorkerState.current().fast_until)
        self.assertEqual(self.shop.cadence_for(self.now, 60), self.now + timedelta(minutes=60))
        # Only the choices offered.
        self.assertEqual(self.client.post(self.url, {"action": "fast_on", "minutes": "1", "hours": "12"}).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"action": "fast_on", "minutes": "15", "hours": "48"}).status_code, 404)

    def test_buttons_only_act_on_shops_read_on_a_schedule(self):
        by_hand = make_retailer("Hand Shop", source_type=Retailer.Source.MANUAL)
        self.assertEqual(self.client.post(self.url, {"action": "pause", "shop": by_hand.pk}).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"action": "pause", "shop": "nonsense"}).status_code, 404)
        self.assertRedirects(self.client.post(self.url, {"action": "something else"}), self.url)
        self.assertNotContains(self.client.get(self.url), "Hand Shop")

    def test_pause_all_stops_scheduled_reads_until_resume_all(self):
        page = self.client.post(self.url, {"action": "pause_all"}, follow=True)
        self.assertRedirects(page, self.url)
        self.assertContains(page, "Reading is paused for every shop.")
        self.assertContains(page, '<p class="verdict stopped" id="verdict"><b>Not reading</b>Pause all is on, so no shop '
                                  "is read.")
        self.assertContains(page, 'value="Resume all"')
        self.assertTrue(crawl.all_paused())
        read, said = self.run_due(due=True)
        self.assertEqual(read, [])
        self.assertIn("Reading is paused for every shop.", said)
        self.shop.refresh_from_db()
        self.assertIsNone(self.shop.next_read_at)
        # A shop named by hand is still read.
        self.assertEqual(self.run_due("harbour-games", due=True)[0], ["Harbour Games"])
        # Each shop's own pause is left alone.
        self.assertFalse(Retailer.objects.filter(reading_paused=True).exists())

        page = self.client.post(self.url, {"action": "resume_all"}, follow=True)
        self.assertRedirects(page, self.url)
        self.assertContains(page, "Reading has resumed.")
        self.assertContains(page, 'value="Pause all"')
        self.assertFalse(crawl.all_paused())
        # The read by hand set its next read an hour on; Read now brings it back.
        self.client.post(self.url, {"action": "read_now", "shop": self.shop.pk})
        self.assertEqual(self.run_due(due=True)[0], ["Harbour Games"])

    def test_clearing_the_shared_cache_keeps_pause_all(self):
        from django.core.cache.backends.filebased import FileBasedCache

        shared = FileBasedCache(self.folder, {})
        shared.set("home", "cached lists")
        crawl.pause_all()
        shared.clear()
        self.assertIsNone(shared.get("home"))
        self.assertTrue(crawl.all_paused())
        # Pause all is the background reader's row, which the reader and the cron both read.
        self.assertTrue(WorkerState.objects.get().paused)

    def test_a_pause_file_left_by_the_earlier_version_still_pauses_until_resume_all(self):
        from pathlib import Path

        (Path(self.folder) / crawl.FLAG_NAME).touch()
        self.assertTrue(crawl.all_paused())
        self.assertEqual(self.run_due(due=True)[0], [])
        self.client.post(self.url, {"action": "resume_all"})
        self.assertFalse((Path(self.folder) / crawl.FLAG_NAME).exists())
        self.assertFalse(crawl.all_paused())

    def test_a_busy_database_says_so(self):
        from django.db import OperationalError

        with mock.patch("catalogue.crawl.pause_all", side_effect=OperationalError("database is locked")):
            page = self.client.post(self.url, {"action": "pause_all"}, follow=True)
        self.assertContains(page, "The database was busy, so nothing changed.")
        self.assertFalse(crawl.all_paused())

    def test_each_shop_shows_its_state_and_what_went_wrong(self):
        ImportRun.objects.create(retailer=self.shop, started_at=self.now - timedelta(minutes=2))
        paused = self.make_shop("Paused Shop", reading_paused=True)
        ImportRun.objects.create(retailer=paused, started_at=self.now - timedelta(hours=2), finished_at=self.now)
        self.make_shop(
            "Waiting Shop", backoff_until=self.now + timedelta(minutes=20), error_streak=3,
            last_error="HTTP Error 503: Service Unavailable " + "x" * 300,
        )
        self.make_shop("Quiet Shop", last_ok_at=self.now, last_read_seconds=85, next_read_at=self.now + timedelta(minutes=40))
        # A run left open long ago and followed by one that finished does not count as reading.
        old = self.make_shop("Old Shop")
        ImportRun.objects.create(retailer=old, started_at=self.now - timedelta(days=2))
        ImportRun.objects.create(retailer=old, started_at=self.now - timedelta(hours=1), finished_at=self.now)
        rows = {row["retailer"].name: row for row in crawl.shops(self.now)}
        self.assertEqual(rows["Harbour Games"]["state"], "Reading")
        self.assertEqual(rows["Paused Shop"]["state"], "Paused")
        self.assertTrue(rows["Waiting Shop"]["state"].startswith("Backing off until "))
        self.assertEqual(len(rows["Waiting Shop"]["last_error"]), 160)
        self.assertEqual(rows["Quiet Shop"]["state"], "Idle")
        self.assertEqual(rows["Old Shop"]["state"], "Idle")
        self.assertEqual(rows["Harbour Games"]["next_read"], "due now")
        page = self.client.get(self.url)
        self.assertContains(page, "took 85 s")
        self.assertContains(page, "errors in a row: 3")
        self.assertContains(page, "HTTP Error 503: Service Unavailable")
        self.assertContains(page, "The last read finished at")

    def test_the_page_runs_in_a_fixed_number_of_queries(self):
        def count():
            with CaptureQueriesContext(connection) as queries:
                self.assertEqual(self.client.get(self.url).status_code, 200)
            return len(queries)

        few = count()
        for n in range(48):
            shop = self.make_shop(f"Shop {n:02d}", error_streak=n % 3, last_error="HTTP Error 500" if n % 3 else "",
                                  backoff_until=self.now + timedelta(minutes=n) if n % 3 else None,
                                  reading_paused=n % 7 == 0)
            ImportRun.objects.create(retailer=shop, finished_at=None if n % 5 else self.now)
        self.assertEqual(Retailer.objects.count(), 49)
        with self.assertNumQueries(few):
            page = self.client.get(self.url)
        self.assertContains(page, "Need a look (49)")
        # (And since 23 Dec 2026 the last sample of the server, for what is using the processors in the Log to copy.)
        # Session, user, the last finished read, the background reader's row, four for how hot each product
        # is and one for the release schedule's lines near their day, the shops, the last hour's reads for the log,
        # the crawler settings for the log, the shop history (catalogue.ShopNote), and three to renew the admin
        # sign-in (SESSION_SAVE_EVERY_REQUEST).
        # And since 24 Dec 2026 what became of the duplicates: two counts and Claude's settings.
        self.assertEqual(few, 20)

    def test_copy_has_no_em_dashes_or_exclamation_marks(self):
        self.make_shop("Waiting Shop", backoff_until=self.now + timedelta(minutes=20), error_streak=1, last_error="Timed out")
        self.make_shop("Paused Shop", reading_paused=True)
        pages = [self.client.get(self.url)]
        for action in ("read_now", "pause", "read_now", "resume"):
            pages.append(self.client.post(self.url, {"action": action, "shop": self.shop.pk}, follow=True))
        for action in ("pause_all", "resume_all"):
            pages.append(self.client.post(self.url, {"action": action}, follow=True))
        pages.append(self.client.get(reverse("admin:index")))
        for page in pages:
            text = page.content.decode()
            self.assertNotIn("\u2014", text)
            self.assertNotIn("&mdash;", text)
            # Admin's own scripts and comments are not copy; every visible word is.
            visible = re.sub(r"<script.*?</script>|<!--.*?-->", "", text.split("<body", 1)[1], flags=re.S)
            self.assertIn("Read now" if page.request["PATH_INFO"] == self.url else "Crawl health", visible)
            self.assertNotIn("!", visible)


    def alerts_line(self):
        page = self.client.get(self.url).content.decode()
        found = re.search(r'id="alerts-line">([^<]+)<', page)
        self.assertIsNotNone(found, "the page does not say how problems reach the owner")
        return found.group(1)

    @override_settings(RIPRAPTOR_NTFY_TOPIC="", RIPRAPTOR_INBOX_NOTIFY_EMAIL="", RIPRAPTOR_CRAWL_PUSHES=True)
    def test_the_page_says_when_nothing_reaches_the_owners_phone(self):
        self.assertIn("Nothing tells you about crawl problems yet", self.alerts_line())

    @override_settings(RIPRAPTOR_NTFY_TOPIC="a-long-topic", RIPRAPTOR_INBOX_NOTIFY_EMAIL="", RIPRAPTOR_CRAWL_PUSHES=True)
    def test_the_page_says_problems_are_pushed(self):
        self.assertIn("You are told by push when the reader stops", self.alerts_line())

    @override_settings(RIPRAPTOR_NTFY_TOPIC="a-long-topic", RIPRAPTOR_CRAWL_PUSHES=False)
    def test_the_page_says_when_problem_alerts_are_off(self):
        self.assertIn("turned off on the server", self.alerts_line())


class PauseAllReachesEveryReadTests(TestCase):
    """Pause all and a shop's own pause stop every request to the shops, not only the next hourly run."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        moved = override_settings(RIPRAPTOR_CACHE_DIR=folder.name)
        moved.enable()
        self.addCleanup(moved.disable)
        self.now = timezone.now()

    def make_shop(self, name, **kwargs):
        kwargs.setdefault("source_type", Retailer.Source.SHOPIFY)
        kwargs.setdefault("source_url", f"https://{name.lower().replace(' ', '-')}.example/")
        return make_retailer(name, **kwargs)

    def test_pause_all_tapped_during_a_run_stops_it_before_the_next_shop(self):
        for name in ("Aaa Shop", "Bbb Shop", "Ccc Shop"):
            self.make_shop(name)
        read = []

        def fake_run(retailer, feed_path=None):
            read.append(retailer.name)
            # The owner taps Pause all while the first shop is being read.
            crawl.pause_all()
            return ImportRun.objects.create(retailer=retailer, finished_at=timezone.now())

        out = StringIO()
        with mock.patch("catalogue.management.commands.import_prices.run_import", fake_run):
            call_command("import_prices", due=True, stdout=out, stderr=StringIO())
        self.assertEqual(read, ["Aaa Shop"])
        self.assertIn("Reading is paused for every shop.", out.getvalue())
        self.assertNotIn("No shops are due.", out.getvalue())
        # The shops left are still due once reading resumes.
        crawl.resume_all()
        self.assertEqual(list(Retailer.due(timezone.now()).values_list("name", flat=True)), ["Bbb Shop", "Ccc Shop"])

    def test_a_run_left_open_is_closed_while_pause_all_is_on(self):
        shop = self.make_shop("Hung Shop")
        run = ImportRun.objects.create(retailer=shop, started_at=self.now - timedelta(days=2))
        self.assertEqual(crawl.shops(self.now)[0]["state"], "Reading")
        crawl.pause_all()
        out = StringIO()
        with mock.patch("catalogue.management.commands.import_prices.run_import") as fake_run:
            call_command("import_prices", due=True, stdout=out, stderr=StringIO())
        fake_run.assert_not_called()
        self.assertIn("Closed 1 earlier runs", out.getvalue())
        self.assertIn("Reading is paused for every shop.", out.getvalue())
        run.refresh_from_db()
        self.assertIsNotNone(run.finished_at)
        self.assertEqual(crawl.shops(timezone.now())[0]["state"], "Idle")

    def test_next_read_never_claims_a_read_that_will_not_happen(self):
        self.make_shop("Backoff Shop", next_read_at=self.now - timedelta(minutes=5),
                       backoff_until=self.now + timedelta(hours=3), error_streak=4)
        self.make_shop("Late Shop", next_read_at=self.now + timedelta(hours=2),
                       backoff_until=self.now + timedelta(minutes=10), error_streak=1)
        self.make_shop("Paused Shop", reading_paused=True)
        self.make_shop("Due Shop", next_read_at=self.now - timedelta(minutes=1),
                       backoff_until=self.now - timedelta(minutes=1))
        self.make_shop("Waiting Shop", next_read_at=self.now + timedelta(minutes=40))
        rows = {row["retailer"].name: row["next_read"] for row in crawl.shops(self.now)}
        due = set(Retailer.due(self.now).values_list("name", flat=True))
        self.assertEqual(rows["Backoff Shop"], crawl.clock(self.now + timedelta(hours=3), self.now))
        self.assertEqual(rows["Late Shop"], crawl.clock(self.now + timedelta(hours=2), self.now))
        self.assertEqual(rows["Paused Shop"], "paused")
        self.assertEqual(rows["Due Shop"], "due now")
        self.assertEqual(rows["Waiting Shop"], crawl.clock(self.now + timedelta(minutes=40), self.now))
        # "due now" is said of exactly the shops a run would read now.
        self.assertEqual({name for name, said in rows.items() if said == "due now"}, due)
        crawl.pause_all()
        self.assertEqual({row["next_read"] for row in crawl.shops(self.now)}, {"paused"})

    def test_the_stock_watch_leaves_paused_shops_alone(self):
        from catalogue.testing import make_game, make_listing, make_product, make_set

        product = make_product(make_set(make_game()))
        reading = self.make_shop("Reading Shop")
        paused = self.make_shop("Paused Shop", reading_paused=True)
        make_listing(product, reading, availability="out_of_stock", url="https://reading-shop.example/products/etb", hours_ago=5)
        make_listing(product, paused, availability="out_of_stock", url="https://paused-shop.example/products/etb", hours_ago=5)
        asked = []

        def fetch(url):
            asked.append(url)
            return b'{"variants": [{"price": 4999, "available": false}]}'

        with mock.patch("catalogue.importers.fetch", fetch):
            call_command("watch_stock", "--pause", "0", stdout=StringIO())
            self.assertEqual(asked, ["https://reading-shop.example/products/etb.js"])
            asked.clear()
            crawl.pause_all()
            out = StringIO()
            call_command("watch_stock", "--pause", "0", stdout=out)
        self.assertEqual(asked, [])
        self.assertIn("Reading is paused for every shop.", out.getvalue())


class CrawlOrderTests(TestCase):
    def test_shops_with_errors_come_first_then_paused_then_the_rest_by_name(self):
        from catalogue.testing import make_retailer

        now = timezone.now()
        make_retailer("Aardvark Cards", source_type=Retailer.Source.SHOPIFY)
        make_retailer("Zebra Games", source_type=Retailer.Source.SHOPIFY, error_streak=2,
                      backoff_until=now + timedelta(minutes=20), last_error="HTTP Error 500")
        make_retailer("Middle Cards", source_type=Retailer.Source.SHOPIFY, reading_paused=True)
        make_retailer("Beta Cards", source_type=Retailer.Source.SHOPIFY, error_streak=1)
        names = [row["retailer"].name for row in crawl.shops(now)]
        self.assertEqual(names, ["Beta Cards", "Zebra Games", "Middle Cards", "Aardvark Cards"])


class LightTests(TestCase):
    """The owner, 24 Nov 2026: "Crawl health needs to be more simple as well all stores must update at least every
    hour ... And visually show the ones that aren't going"."""

    def setUp(self):
        self.now = timezone.now()
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))
        self.url = reverse("crawl")

    def shop(self, name, **kwargs):
        kwargs.setdefault("source_type", Retailer.Source.SHOPIFY)
        return make_retailer(name, **kwargs)

    def alive(self):
        WorkerState.objects.update_or_create(pk=1, defaults={"heartbeat_at": timezone.now()})

    def test_a_shop_resting_as_it_asked_keeps_its_last_reads_light(self):
        """The owner's log, 15 Dec 2026: 18 shops read minutes before showed red "Not going, Waiting": they had asked
        the laptop helper to slow down, so nothing was asked of them for half an hour."""
        from catalogue import crawl

        rest = self.now + timedelta(minutes=25)
        shop = self.shop("Resting Cards", last_ok_at=self.now - timedelta(minutes=10), backoff_until=rest)
        light, why = crawl.light_for(shop, self.now, False)
        self.assertEqual(light, crawl.OK)
        self.assertEqual(why, f"Read 10\xa0minutes ago, resting until {timezone.localtime(rest):%H:%M} as the shop asked")
        failing = self.shop("Failing Cards", last_ok_at=self.now - timedelta(minutes=10), backoff_until=rest,
                            error_streak=2)
        self.assertEqual(crawl.light_for(failing, self.now, False), (crawl.STOPPED, "Failing: waiting after 2 failed tries"))

    def test_the_status_is_read_however_the_error_writes_it(self):
        self.assertEqual(crawl.http_status("HTTP Error 429: Too Many Requests"), 429)
        self.assertEqual(crawl.http_status("Not saved: the shop refused the helper with HTTP 403."), 403)
        self.assertEqual(crawl.http_status("eBay API 503: try later"), 503)
        self.assertEqual(crawl.http_status("the shop kept throttling us"), 429)
        self.assertIsNone(crawl.http_status("HTTPS only: 3000 pages"))
        self.assertIsNone(crawl.http_status(""))

    def test_late_and_stopped_shops_are_grouped_by_why_from_their_state_and_last_error(self):
        """The owner, 15 Dec 2026: "Can the crawler health page dynamically place shops into categories based on
        rejection error messages"."""
        from catalogue import crawl

        self.alive()
        old = self.now - timedelta(hours=9)
        soon = self.now + timedelta(minutes=20)
        helper_429 = ("Not asked for https://a.example/products.json?limit=250&page=1: the shop refused the helper with "
                      "HTTP Error 429")
        made = {
            crawl.SLOW_DOWN: [self.shop("Throttled Laptop", last_ok_at=old, error_streak=1, last_error=helper_429),
                              self.shop("Throttled Us", last_ok_at=old, error_streak=2, backoff_until=soon,
                                        last_error="Could not fetch https://b.example/x: HTTP Error 429: Too Many Requests"),
                              self.shop("Resting", last_ok_at=old, backoff_until=soon)],
            crawl.BLOCKED: [self.shop("Blocked", last_ok_at=old, error_streak=3,
                                      last_error="Could not fetch https://c.example/products.json: HTTP Error 403: Forbidden")],
            crawl.ROBOTS: [self.shop("Says No", last_ok_at=old, backoff_until=self.now + timedelta(hours=20),
                                     last_error="The shop's robots.txt asks us not to read this page: "
                                                "https://n.example/products.json?limit=250&page=1")],
            crawl.SHUT: [self.shop("Shut", last_ok_at=old, error_streak=1,
                                   last_error="Checking single listings: Could not fetch https://d.example/p.js: HTTP Error 401: Unauthorized")],
            crawl.GONE: [self.shop("Gone", last_ok_at=old, error_streak=1,
                                   last_error="Could not fetch https://e.example/products.json: HTTP Error 404: Not Found")],
            crawl.SHOP_ERROR: [self.shop("Broken", last_ok_at=old, error_streak=1,
                                         last_error="Could not fetch https://f.example/: HTTP Error 503: Service Unavailable")],
            crawl.UNREACHABLE: [self.shop("Silent", last_ok_at=old, error_streak=1,
                                          last_error="Could not fetch https://g.example/: <urlopen error timed out>")],
            crawl.TOO_LONG: [self.shop("Huge", last_ok_at=old, error_streak=1, last_error="Stuck, restarting")],
            crawl.OTHER: [self.shop("Odd", last_ok_at=old, error_streak=1, last_error="KeyError: 'variants'")],
            crawl.PAUSED: [self.shop("Paused", last_ok_at=old, reading_paused=True)],
            crawl.NEVER: [self.shop("New", next_read_at=self.now)],
            crawl.IN_LINE: [self.shop("Waiting", last_ok_at=old, next_read_at=old)],
        }
        fresh = self.shop("Fresh", last_ok_at=self.now - timedelta(minutes=5))
        rows = {row["retailer"].pk: row for row in crawl.shops(self.now)}
        for cause, shops in made.items():
            for shop in shops:
                with self.subTest(shop=shop.name):
                    self.assertEqual(rows[shop.pk]["cause"], cause)
        self.assertEqual(rows[fresh.pk]["cause"], "")
        grouped = crawl.causes(rows.values())
        self.assertEqual([key for key, _name, _what, _count in grouped], [key for key, _name, _what in crawl.CAUSES])
        self.assertEqual(grouped[0][1:], ("Asked us to slow down (HTTP 429)", crawl.CAUSES[0][2], 3))
        # The page: a group a filter, with how many; the log: the same counts.
        page = self.client.get(self.url).content.decode()
        self.assertIn(f'<a href="{self.url}?why=slow-down#shops" title="{html.escape(crawl.CAUSES[0][2])}"><b>3</b> '
                      'Asked us to slow down (HTTP 429)</a>', page)
        self.assertIn('<span class="cause">Refuses our reader (HTTP 403)</span>', page)
        self.assertIn("LATE OR NOT GOING, BY CAUSE\nAsked us to slow down (HTTP 429): 3\nRefuses our reader (HTTP 403): 1",
                      html.unescape(page))
        only = self.client.get(self.url + "?why=slow-down").content.decode()
        self.assertIn("<h2>Asked us to slow down (HTTP 429) (3)</h2>", only)
        self.assertIn("Showing only: Asked us to slow down (HTTP 429).", only)
        self.assertNotIn('id="shop-blocked"', only)
        self.assertIn('id="shop-throttled-us"', only)
        self.assertIn('<input type="hidden" name="why" value="slow-down">', only)
        # A button on a shop keeps the group chosen.
        response = self.client.post(self.url, {"action": "read_now", "shop": made[crawl.SLOW_DOWN][1].pk,
                                               "why": "slow-down"})
        self.assertEqual(response["Location"], self.url + "?why=slow-down")

    def test_the_lights_follow_the_owners_target(self):
        """The owner, 15 Dec 2026: "the aim of having all shops read no longer than 3 hours"."""
        from catalogue import crawl

        self.alive()
        shop = self.shop("Two Hours", last_ok_at=self.now - timedelta(minutes=125), next_read_at=self.now)
        old = self.shop("Five Hours", last_ok_at=self.now - timedelta(hours=5), next_read_at=self.now)
        gone = self.shop("Seven Hours", last_ok_at=self.now - timedelta(hours=7), next_read_at=self.now)
        self.assertEqual(crawl.light_for(shop, self.now, False)[0], crawl.LATE)               # the hour it went by
        self.assertEqual(crawl.light_for(shop, self.now, False, target=180)[0], crawl.OK)
        self.assertEqual(crawl.light_for(old, self.now, False, target=180)[0], crawl.LATE)
        self.assertEqual(crawl.light_for(gone, self.now, False, target=180)[0], crawl.STOPPED)
        self.assertEqual(crawl.spans(180), (timedelta(minutes=195), timedelta(hours=6)))
        self.assertEqual(crawl.spans(60), (crawl.UP_TO_DATE_FOR, crawl.LATE_FOR))
        self.assertEqual([crawl.span_words(m) for m in (60, 180, 90)], ["hour", "3 hours", "90 minutes"])
        controls = CrawlerSettings.load()
        controls.read_at_least_every_minutes = 180
        controls.save()
        page = self.client.get(self.url).content.decode()
        self.assertIn("2 shops were not read in the last 3 hours.", page)
        self.assertIn("Up to date: read in the last 3 hours, your target in", page)
        self.assertIn("Late: read in the last 6 hours.", page)

    def test_how_long_a_round_takes_against_the_target(self):
        from catalogue import crawl

        for n in range(4):
            self.shop(f"Shop {n}", last_ok_at=self.now, last_read_seconds=1800)
        self.shop("Web A", source_type=Retailer.Source.WEBSITE, last_ok_at=self.now, last_read_seconds=3600)
        self.shop("Web B", source_type=Retailer.Source.WEBSITE, last_ok_at=self.now, last_read_seconds=3600)
        self.shop("eBay", source_type=Retailer.Source.EBAY, last_ok_at=self.now, last_read_seconds=1800)   # its own lane
        controls = CrawlerSettings.load()
        controls.max_jobs, controls.read_at_least_every_minutes = 5, 180
        controls.save()
        found = crawl.round_time(crawl.shops(self.now))
        self.assertEqual((found["need"], found["reads"], found["best"], found["over"]), (240.0, 4, 60.0, False))
        self.assertEqual(found["words"], "Reading every shop once is about 4 h of reading. With 4 shop reads at once "
                                         "that is a round every 1 h when nothing holds the reader up. Your target is "
                                         "every shop within 3 hours.")
        controls.max_jobs, controls.read_at_least_every_minutes = 1, 60
        controls.save()
        found = crawl.round_time(crawl.shops(self.now))
        self.assertEqual((found["reads"], found["best"], found["over"]), (1, 240.0, True))
        self.assertIn("That is longer than the target: allow more jobs at once", found["words"])
        self.assertIn("Your target is every shop within 1 hour.", found["words"])
        self.assertEqual([crawl.hours_minutes(m) for m in (45, 120, 135)], ["45 min", "2 h", "2 h 15 min"])

    def test_each_shop_is_up_to_date_late_or_not_going(self):
        self.shop("Fresh Cards", last_ok_at=self.now - timedelta(minutes=50),
                  next_read_at=self.now + timedelta(minutes=10))
        self.shop("Slow Cards", last_ok_at=self.now - timedelta(minutes=100), next_read_at=self.now - timedelta(minutes=40))
        self.shop("Old Cards", last_ok_at=self.now - timedelta(hours=5), next_read_at=self.now - timedelta(hours=4))
        self.shop("Broken Cards", last_ok_at=self.now - timedelta(minutes=20), error_streak=2,
                  backoff_until=self.now + timedelta(minutes=30), last_error="HTTP Error 503")
        self.shop("Held Cards", last_ok_at=self.now - timedelta(minutes=5), reading_paused=True)
        self.shop("New Cards")
        rows = {row["retailer"].name: row for row in crawl.shops(self.now)}
        self.assertEqual({name: (row["light"], row["why"]) for name, row in rows.items()}, {
            "Fresh Cards": ("ok", "Read 50\xa0minutes ago"),
            "Slow Cards": ("late", "Read 1\xa0hour ago"),
            "Old Cards": ("stopped", "Not read for 5\xa0hours"),
            "Broken Cards": ("stopped", "Failing: waiting after 2 failed tries"),
            "Held Cards": ("stopped", "Paused"),
            "New Cards": ("stopped", "Never read"),
        })
        self.assertEqual(crawl.lights(rows.values()), {"ok": 1, "late": 1, "stopped": 4, "waiting": 0,
                                                       "closed": 0, "aside": 0})
        # Not going first (failing, then paused, then the rest), then late, then up to date.
        self.assertEqual([row["retailer"].name for row in crawl.shops(self.now)],
                         ["Broken Cards", "Held Cards", "New Cards", "Old Cards", "Slow Cards", "Fresh Cards"])

    def test_a_shop_due_says_its_place_in_line_and_read_now_puts_it_first(self):
        self.alive()
        self.shop("Long Wait", last_ok_at=self.now - timedelta(hours=2), next_read_at=self.now - timedelta(hours=1))
        self.shop("Short Wait", last_ok_at=self.now - timedelta(hours=2), next_read_at=self.now - timedelta(minutes=5))
        later = self.shop("Later Cards", last_ok_at=self.now - timedelta(minutes=30),
                          next_read_at=self.now + timedelta(minutes=30))
        self.shop("eBay", source_type=Retailer.Source.EBAY, last_ok_at=self.now - timedelta(minutes=70),
                  next_read_at=self.now - timedelta(minutes=1))
        doing = {row["retailer"].name: row["doing"] for row in crawl.shops(self.now)}
        self.assertEqual((doing["eBay"], doing["Long Wait"], doing["Short Wait"]), ("1st in line", "2nd in line",
                                                                                  "3rd in line"))
        self.assertTrue(doing["Later Cards"].startswith("Next read "))
        page = self.client.post(self.url, {"action": "read_now", "shop": later.pk}, follow=True)
        self.assertContains(page, "Later Cards is at the top of the queue. It is read next, within a minute or two.")
        doing = {row["retailer"].name: row["doing"] for row in crawl.shops(timezone.now())}
        self.assertEqual((doing["eBay"], doing["Later Cards"], doing["Long Wait"]), ("1st in line", "2nd in line",
                                                                                   "3rd in line"))
        # The background reader takes it next after eBay's hourly search.
        self.assertEqual([shop.name for shop in Retailer.due(timezone.now())][:2], ["eBay", "Later Cards"])
        self.assertEqual(crawl.ordinal(11), "11th")
        self.assertEqual(crawl.ordinal(22), "22nd")

    def test_the_top_says_in_one_line_whether_every_shop_was_read_in_the_last_hour(self):
        self.alive()
        self.shop("Fresh Cards", last_ok_at=self.now - timedelta(minutes=10), next_read_at=self.now + timedelta(minutes=50))
        page = self.client.get(self.url).content.decode()
        self.assertIn('<p class="verdict ok" id="verdict"><b>All shops up to date</b>Every shop was read in the last '
                      "hour.</p>", page)
        self.assertIn('<li class="ok"><a href="/admin/crawl/?show=ok#shops"><b><i class="dot" aria-hidden="true"></i>1</b>'
                      '<span>up to date</span></a></li>', page)
        self.assertNotIn("Need a look", page)
        self.assertIn('<details id="up-to-date" open>', page)
        self.shop("Old Cards", last_ok_at=self.now - timedelta(hours=5))
        page = self.client.get(self.url).content.decode()
        self.assertIn("<b>Behind</b>1 shop was not read in the last hour.", page)
        self.assertIn("Need a look (1)", page)
        self.assertIn('<li class="item stopped" id="shop-old-cards">', page)
        self.assertLess(page.index('id="shop-old-cards"'), page.index('id="shop-fresh-cards"'))
        WorkerState.objects.filter(pk=1).update(heartbeat_at=timezone.now() - timedelta(hours=1))
        self.assertIn("<b>Not reading</b>The background reader has stopped.", self.client.get(self.url).content.decode())

    def test_amazon_waiting_for_sales_is_grey_not_red_and_not_counted_as_behind(self):
        self.alive()
        self.shop("Fresh Cards", last_ok_at=self.now - timedelta(minutes=10), next_read_at=self.now + timedelta(minutes=50))
        self.shop("Amazon", source_type=Retailer.Source.AMAZON, backoff_until=self.now + timedelta(hours=5),
                  next_read_at=self.now + timedelta(hours=5),
                  last_error="Amazon API 403 AccessDeniedException AssociateNotEligible: Your account does not "
                             "currently meet the eligibility requirements.")
        rows = crawl.shops(self.now)
        self.assertEqual(crawl.lights(rows), {"ok": 1, "late": 0, "stopped": 0, "waiting": 1, "closed": 0,
                                              "aside": 0})
        amazon_row = next(row for row in rows if row["retailer"].name == "Amazon")
        self.assertEqual((amazon_row["word"], amazon_row["problem"]), ("Waiting for Amazon", False))
        self.assertTrue(amazon_row["doing"].startswith("Asked again "))
        page = self.client.get(self.url).content.decode()
        self.assertIn("<b>All shops up to date</b>", page)
        self.assertIn("Waiting (1)", page)
        self.assertIn('<li class="item waiting" id="shop-amazon">', page)
        self.assertIn('id="waiting-line">Not counted above: Amazon', page)
        self.assertNotIn("AccessDeniedException", page[:page.index('<details id="log">')])
        from catalogue import insights

        self.assertTrue(insights.reading_state(amazon_row["retailer"], self.now)
                        .startswith("Waiting for Amazon to share its prices with this account, asked again "))

    def test_every_shop_is_read_at_least_every_hour_whatever_its_setting(self):
        shop = self.shop("Rare Cards", read_every_minutes=240)
        self.assertEqual(shop.every_minutes, 60)
        self.assertEqual(shop.cadence_for(self.now, 30), self.now + timedelta(minutes=60))
        quick = self.shop("Quick Cards", read_every_minutes=45)
        self.assertEqual(quick.every_minutes, 45)

    def test_the_log_to_copy_says_where_the_reading_time_goes(self):
        import html

        self.alive()
        self.shop("Fresh Cards", last_ok_at=self.now - timedelta(minutes=10), last_read_seconds=40)
        self.shop("Web Cards", source_type=Retailer.Source.WEBSITE, last_ok_at=self.now - timedelta(hours=2),
                  last_read_seconds=900, error_streak=1, last_error="HTTP Error 500")
        ImportRun.objects.create(retailer=Retailer.objects.get(name="Fresh Cards"), finished_at=self.now)
        page = self.client.get(self.url).content.decode()
        start = page.index('<textarea id="crawl-log"')
        text = html.unescape(page[page.index(">", start) + 1:page.index("</textarea>", start)])
        self.assertTrue(text.startswith("RipRaptor crawl log, "))
        self.assertIn("Verdict: behind. 1 shop was not read in the last hour.", text)
        self.assertIn("up to date 1, late 0, not going 1", text)
        # What the reader allows now: one job at a time (the settings' default) leaves one read.
        self.assertIn("limits: 1 whole-shop read at once now, 2 of website shops, 3 requests a second in all", text)
        self.assertNotIn("at most nothing jobs", text)   # the running jobs' words once took the count's name
        self.assertIn("waiting for the import lock now: ", text)
        self.assertIn("shopify: 1 shops, 1 timed, 40 s in all, slowest Fresh Cards 40 s", text)
        self.assertIn("website: 1 shops, 1 timed, 900 s in all, slowest Web Cards 900 s", text)
        # One job at a time (Crawler settings' default): an hour of reading an hour.
        self.assertIn("reading every shop once takes about 15 minutes of reading; the reader has 60 an hour (15 of "
                      "60 for website shops), with at most 1 job at once (Crawler settings: at most 1 job at once, one shop "
                      "read at a time over 60% of its memory;", text)
        self.assertIn("READS IN THE LAST HOUR\nstarted 1, finished 1, failed 0", text)
        self.assertIn("Web Cards | Not going | website | Its last read failed | ", text)
        self.assertIn("| 900 s | 60 min | 1 | HTTP Error 500", text)
        self.assertIn('data-copy-from="crawl-log"', page)
