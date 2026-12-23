"""The reader's slots under the Crawler settings (catalogue/reader_panel.py). The owner, 14 Dec 2026: "a gui the slots
to show and the progress in percentage so the 8 slots and who is being read, underneath all the configurable settings.
And a reason why it's not reading something. Should show processor and the acceptable ranges"."""

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalogue import crawl, reader_panel, worklog
from catalogue.models import CrawlerSettings, ImportRun, Retailer, ServerSample, WorkerState
from catalogue.testing import make_retailer


@override_settings(RIPRAPTOR_WORKER_THREADS=8, RIPRAPTOR_TWO_STEP_REQUIRED=False)
class PanelTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.now = timezone.now()
        settings_row = CrawlerSettings.load()
        settings_row.max_jobs, settings_row.cpu_pause_percent, settings_row.cpu_resume_percent = 8, 85, 70
        settings_row.cpu_max_percent, settings_row.slow_seconds = 90, 2
        settings_row.save()
        self.big = make_retailer("Harbour Games", source_type=Retailer.Source.SHOPIFY, last_read_seconds=600)
        self.slow = make_retailer("Kestrel Cards", source_type=Retailer.Source.SHOPIFY, last_read_seconds=120)
        read_at, slow_at, check_at = (self.now - timedelta(minutes=4), self.now - timedelta(minutes=5),
                                      self.now - timedelta(minutes=1))
        WorkerState.objects.update_or_create(pk=1, defaults={
            "heartbeat_at": self.now, "cpu_now": 62.0, "requests_last_hour": 420, "errors_last_hour": 3,
            "memory_mb": 310, "memory_limit_mb": 900,
            "in_flight": [{"retailer": self.big.pk, "since": read_at.isoformat()},
                          {"retailer": self.slow.pk, "since": slow_at.isoformat()}],
            "running": [{"label": "Read Harbour Games", "since": read_at.isoformat(), "minutes": 4},
                        {"label": "Read Kestrel Cards", "since": slow_at.isoformat(), "minutes": 5},
                        {"label": "Check 12 listings at Moor Toys", "since": check_at.isoformat(), "minutes": 1}],
        })
        worklog.note_plan({"at": self.now.isoformat(), "queue": {"reads": 5, "reads_with_room": 1, "checks": 2,
                                                                 "pulses": 1}, "lock": {"refused": False}})
        ServerSample.objects.create(at=self.now, cpu=64.0, cpus=2, memory_used_mb=1000, memory_total_mb=1968,
                                    programs={"website": 30.0, "reader": 20.0})
        self.owner = get_user_model().objects.create_superuser("ben", "ben@example.com", "pw")
        self.client.force_login(self.owner)

    def test_every_slot_with_who_is_in_it_and_how_far_a_read_has_got(self):
        panel = reader_panel.build(self.now)
        self.assertEqual((panel["limit"], len(panel["slots"])), (8, 8))
        slow, big, check = panel["slots"][:3]   # oldest first
        self.assertEqual((big["label"], big["percent"], big["over"]), ("Read Harbour Games", 40, False))
        self.assertEqual(big["words"], "about 40%: 4 minutes of its usual 10 minutes")
        self.assertEqual((slow["percent"], slow["over"]), (99, True))
        self.assertEqual(slow["words"], "5 minutes so far, longer than its usual 2 minutes")
        self.assertEqual((check["kind"], check["percent"]), ("check", None))
        self.assertTrue(all(slot.get("free") for slot in panel["slots"][3:]))

    def test_why_it_is_not_reading_more(self):
        words = [text for _level, text in reader_panel.build(self.now)["reasons"]]
        self.assertFalse(any(text.startswith("Shop reads are at their most") for text in words))   # 2 of 4
        state = WorkerState.objects.get(pk=1)
        more = [make_retailer(name, source_type=Retailer.Source.SHOPIFY) for name in ("Moor Toys", "Fen Games")]
        state.in_flight = state.in_flight + [{"retailer": shop.pk, "since": self.now.isoformat()} for shop in more]
        state.save()
        words = [text for _level, text in reader_panel.build(self.now)["reasons"]]
        self.assertIn("Shop reads are at their most at once (4): the other slots are kept for stock checks and "
                      "pre-order looks, so a big read never holds every slot.", words)
        self.assertIn("5 shop reads are due: 1 can start now, the rest wait for a slot.", words)
        self.assertIn("3 stock checks and pre-order looks waiting for a free slot.", words)
        worklog.note_plan({"at": self.now.isoformat(), "queue": {"reads": 4, "reads_with_room": 0},
                           "lock": {"refused": False}})
        words = [text for _level, text in reader_panel.build(self.now)["reasons"]]
        self.assertIn("4 shop reads are due and wait for a free slot.", words)
        WorkerState.objects.filter(pk=1).update(held_since=self.now - timedelta(minutes=3), cpu_now=88.0)
        levels = dict((text[:16], level) for level, text in reader_panel.build(self.now)["reasons"])
        self.assertEqual(levels["New jobs held si"], reader_panel.WARN)
        WorkerState.objects.filter(pk=1).update(heartbeat_at=self.now - timedelta(hours=1))
        self.assertEqual(reader_panel.build(self.now)["reasons"][0][0], reader_panel.BAD)

    def test_the_processors_against_the_settings(self):
        p = reader_panel.build(self.now)["processors"]
        self.assertEqual([(band["left"], band["width"]) for band in p["bands"]], [(0, 70), (70, 15), (85, 15)])
        self.assertEqual((p["cpu"], p["slow"]), (62, 90))
        self.assertEqual(p["where"], f"62% now: new jobs start freely. Read at {timezone.localtime(self.now):%H:%M:%S}.")
        self.assertEqual(p["bands"][2]["words"], "The limit: only at 85% and over are new jobs held")

    def test_an_old_figure_is_never_called_now(self):
        """The owner, 23 Dec 2026: Crawl health said 85% while the processors were at about 60%."""
        WorkerState.objects.filter(pk=1).update(heartbeat_at=self.now - timedelta(minutes=2), cpu_now=85.0)
        with mock.patch("catalogue.server_health.measure", return_value=60.0):
            p = reader_panel.build(self.now)["processors"]
            self.assertEqual(p["cpu"], 60)
            # And with the reader not running at all, the processors are still read.
            WorkerState.objects.filter(pk=1).update(heartbeat_at=self.now - timedelta(hours=2))
            p = reader_panel.build(self.now)["processors"]
            self.assertTrue(p["where"].startswith("60% now. The reader is not running"))
            lines = crawl.processor_lines(WorkerState.current(), CrawlerSettings.current(), self.now)
            self.assertIn("processors: 60% busy, read at", lines[0])
            self.assertIn("only at 85% or over: not held now", lines[0])
            self.assertIn("Website (the pages visitors open) 30%", lines[1])

    def test_under_the_settings_with_the_allowed_ranges_and_refreshing_itself(self):
        page = self.client.get(reverse("admin:catalogue_crawlersettings_change", args=[1])).content.decode()
        form_end = page.index("</form>", page.index('id="crawlersettings_form"'))
        panel = page.index('id="reader-panel"')
        self.assertGreater(panel, form_end)   # underneath the settings, outside their form
        self.assertIn(f'data-panel="{reverse("admin:catalogue_crawlersettings_panel")}"', page)
        self.assertIn("reader-panel.js", page)
        self.assertIn("Allowed: 1 to 8.", page)        # Most jobs at once
        self.assertIn("Allowed: 10 to 100.", page)     # Hold new jobs at
        self.assertIn("Read Harbour Games", page[panel:])
        self.assertIn('style="width: 40%"', page[panel:])
        fragment = self.client.get(reverse("admin:catalogue_crawlersettings_panel"))
        self.assertIn("no-store", fragment["Cache-Control"])
        self.assertIn('id="reader-panel"', fragment.content.decode())
        self.assertNotIn("<html", fragment.content.decode())

    def test_the_queue_in_the_readers_order_and_a_bar_for_each_shop(self):
        # The owner, 14 Dec 2026: "show a list of sites that are in the queue. Also is there a visual you can build
        # where I can see easily the last time a shop was updated?"
        Retailer.objects.filter(pk=self.slow.pk).update(next_read_at=self.now - timedelta(minutes=40),
                                                        last_ok_at=self.now - timedelta(minutes=10))
        Retailer.objects.filter(pk=self.big.pk).update(last_ok_at=self.now - timedelta(hours=2))
        worklog.note_plan({"at": self.now.isoformat(), "queue": {"reads": 5, "reads_with_room": 1, "checks": 2,
                                                                 "pulses": 1}, "lock": {"refused": False},
                           "next_reads": [{"label": "Read Kestrel Cards", "retailer": self.slow.pk}],
                           "next_checks": ["Check 12 listings at Moor Toys"]})
        panel = reader_panel.build(self.now)
        line = panel["in_line"]
        self.assertEqual(line["reads"], [{"label": "Read Kestrel Cards", "words": "due 40 minutes ago"}])
        self.assertEqual((line["more_reads"], line["checks"], line["more_checks"]),
                         (4, ["Check 12 listings at Moor Toys"], 2))
        bars = {shop["name"]: shop for shop in panel["shops"]}
        names = [shop["name"] for shop in panel["shops"]]
        self.assertLess(names.index("Harbour Games"), names.index("Kestrel Cards"))   # the longest since first
        self.assertEqual((bars["Harbour Games"]["ago"], bars["Harbour Games"]["percent"], bars["Harbour Games"]["light"]),
                         ("2 hours ago", 33, "late"))
        self.assertEqual((bars["Kestrel Cards"]["ago"], bars["Kestrel Cards"]["light"]), ("10 minutes ago", "ok"))
        page = self.client.get(reverse("admin:catalogue_crawlersettings_panel")).content.decode()
        for words in ("Next in line", "Read Kestrel Cards", "due 40 minutes ago", "and 4 more",
                      "When each shop was last read", "2 hours ago · Late", 'style="width: 33%"'):
            self.assertIn(words, page)

    def test_top_of_queue_on_a_shop_puts_it_first_and_says_what_it_waits_for(self):
        # The owner, 16 Dec 2026: "the read now button on crawler health does nothing. Add a button crawler settings on
        # each shop that adds it to top of queue".
        from catalogue import crawl
        from catalogue.models import Helper, HelperRead

        waiting = make_retailer("Moor Toys", source_type=Retailer.Source.SHOPIFY,
                                last_ok_at=self.now - timedelta(hours=12), next_read_at=self.now + timedelta(hours=1))
        aside = make_retailer("Closed Cards", source_type=Retailer.Source.SHOPIFY, reading_paused=True,
                              aside_reason="away", last_ok_at=self.now - timedelta(days=3))
        ImportRun.objects.create(retailer=self.big, started_at=self.now)         # a whole read of it is open
        panel_url = reverse("admin:catalogue_crawlersettings_panel")
        page = self.client.get(panel_url).content.decode()
        self.assertIn(f'<input type="hidden" name="shop" value="{waiting.pk}"><button type="submit" class="button" '
                      'aria-label="Top of queue: Moor Toys">Top of queue</button>', page)
        self.assertNotIn(f'name="shop" value="{aside.pk}"', page)                # set aside: not read at all
        self.assertNotIn(f'name="shop" value="{self.big.pk}"', page)             # being read this minute
        url = reverse("admin:catalogue_crawlersettings_next")
        answer = self.client.post(url, {"shop": waiting.pk}, follow=True)
        self.assertContains(answer, "Moor Toys is at the top of the queue. It is read next, as soon as one of the 2 "
                                    "reads running now ends: a read in progress is never cut short.")
        waiting.refresh_from_db()
        self.assertTrue(crawl.asked_for(waiting, timezone.now()))
        page = self.client.get(panel_url).content.decode()
        self.assertIn("12 hours ago · Not going · top of the queue", page)
        self.assertNotIn(f'name="shop" value="{waiting.pk}"', page)              # asked already: no second button
        # With the laptop's read of it waiting, that is what is saved next.
        laptop = Helper.objects.create(name="Laptop", key_hash="x" * 64, max_shops=4)
        HelperRead.objects.create(helper=laptop, retailer=waiting, claimed_at=self.now, expires_at=self.now,
                                  status=HelperRead.Status.WAITING, uploaded_at=self.now)
        self.assertIn("What the laptop has read of it is saved next", crawl.asked_words(waiting))
        # Posted only, by a login that may change the settings, for a shop there is.
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertEqual(self.client.post(url, {"shop": "999999"}).status_code, 404)

    def test_a_new_reader_memory_and_the_wait_between_jobs_are_said(self):
        WorkerState.objects.filter(pk=1).update(started_at=self.now - timedelta(seconds=30))
        words = [text for _level, text in reader_panel.build(self.now)["reasons"]]
        self.assertTrue(any(text.startswith("The reader started at") and text.endswith(
            "is filling its slots one job at a time, one every 5 seconds (Wait between jobs).") for text in words))
        WorkerState.objects.filter(pk=1).update(started_at=self.now - timedelta(hours=1), memory_mb=600)
        words = [text for _level, text in reader_panel.build(self.now)["reasons"]]
        self.assertIn("The reader uses 600 MB of its 900 MB, over the 60% in Crawler settings (One shop at a time "
                      "above), so it reads one shop at a time until it hands memory back.", words)
        self.assertIn("Shop reads are at their most at once (1): the other slots are kept for stock checks and "
                      "pre-order looks, so a big read never holds every slot.", words)
        self.assertIn("Free slots fill one at a time: a job starts at most every 5 seconds after the last one "
                      "started (Wait between jobs). 0 fills them at the reader's next look.", words)

    def test_threads_fewer_than_the_setting_are_said(self):
        with override_settings(RIPRAPTOR_WORKER_THREADS=4):
            panel = reader_panel.build(self.now)
            self.assertEqual(len(panel["slots"]), 4)
            page = self.client.get(reverse("admin:catalogue_crawlersettings_panel")).content.decode()
            self.assertIn("Most jobs at once is set to 8, but the reader has 4 threads, so 4 run at once.", page)

    def test_only_staff(self):
        self.client.logout()
        response = self.client.get(reverse("admin:catalogue_crawlersettings_panel"))
        self.assertEqual(response.status_code, 302)
