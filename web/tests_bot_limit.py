"""What the bots may take of the server (web/bot_limit.py). The owner, 7 Dec 2026: "Can we not allocate a maximum
amount of resource for crawlers etc. Google is important as we need our new urls to be read but we can't break the
server it's too slow"."""

import shutil
import tempfile
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse

from catalogue import response_times
from catalogue.models import CrawlerSettings

from . import bot_limit
from .site_verification import YANDEX_PATH
from .tests import PageTestCase

GOOGLE = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
META = "meta-externalagent/1.1 (+https://developers.facebook.com/docs/sharing/webmasters/crawler)"
PERSON = "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"


class BotLimitTests(PageTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        bot_limit.forget()
        self.addCleanup(bot_limit.forget)
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, True)
        on = override_settings(RIPRAPTOR_BOT_LIMIT=True, RIPRAPTOR_CACHE_DIR=folder)
        on.enable()
        self.addCleanup(on.disable)
        self.load = 0.0
        patch = mock.patch.object(bot_limit, "busy", side_effect=lambda: self.load)
        patch.start()
        self.addCleanup(patch.stop)

    def get(self, url, agent):
        return self.client.get(url, HTTP_USER_AGENT=agent)

    def test_who_is_limited(self):
        self.assertEqual(bot_limit.group_of(GOOGLE), bot_limit.SEARCH)
        self.assertEqual(bot_limit.group_of("Mozilla/5.0 (compatible; bingbot/2.0)"), bot_limit.SEARCH)
        self.assertEqual(bot_limit.group_of(META), bot_limit.OTHER)
        self.assertEqual(bot_limit.group_of("facebookexternalhit/1.1"), bot_limit.OTHER)
        self.assertEqual(bot_limit.group_of("GPTBot/1.2"), bot_limit.OTHER)
        self.assertEqual(bot_limit.group_of("python-requests/2.32"), bot_limit.OTHER)
        self.assertEqual(bot_limit.group_of(""), bot_limit.OTHER)
        self.assertIsNone(bot_limit.group_of(PERSON))

    def test_a_quiet_server_answers_everyone(self):
        url = self.etb.get_absolute_url()
        for agent in (GOOGLE, META, PERSON):
            with self.subTest(agent=agent):
                self.assertEqual(self.get(url, agent).status_code, 200)

    def test_a_busy_server_asks_other_bots_first_then_search_engines_and_never_people(self):
        url = self.etb.get_absolute_url()
        self.load = 75.0   # over the other bots' 70%, under the search engines' 85%
        self.assertEqual(self.get(url, GOOGLE).status_code, 200)
        self.assertEqual(self.get(url, META).status_code, 503)
        self.assertEqual(self.get(url, PERSON).status_code, 200)
        self.load = 90.0
        away = self.get(url, GOOGLE)
        self.assertEqual(away.status_code, 503)
        self.assertEqual(away["Retry-After"], "120")
        self.assertEqual(away["Cache-Control"], "no-store")
        self.assertLess(len(away.content), 60)
        self.assertEqual(self.get(url, PERSON).status_code, 200)

    def test_robots_txt_verification_and_files_are_always_answered(self):
        self.load = 100.0
        robots = self.get("/robots.txt", GOOGLE)
        self.assertEqual(robots.status_code, 200)
        self.assertIn("Sitemap:", robots.content.decode())
        self.assertEqual(self.get(YANDEX_PATH, "Mozilla/5.0 (compatible; YandexBot/3.0)").status_code, 200)
        self.assertTrue(bot_limit.always_answered("/.well-known/assetlinks.json"))
        self.assertTrue(bot_limit.always_answered("/static/css/site.css"))
        self.assertTrue(bot_limit.always_answered("/google1234abcd.html"))
        self.assertFalse(bot_limit.always_answered("/sitemap.xml"))
        self.assertFalse(bot_limit.always_answered("/games/"))

    def test_each_group_has_its_own_share_of_the_processors(self):
        url = self.etb.get_absolute_url()
        cpus = 2
        with mock.patch.object(bot_limit.os, "cpu_count", return_value=cpus):
            # 10% of two processors over a minute is 12 seconds of processor time.
            self.assertEqual(bot_limit.allowance(10), 12.0)
            bot_limit.spend(bot_limit.OTHER, 12.0)
            self.assertEqual(self.get(url, META).status_code, 503)
            self.assertEqual(self.get(url, GOOGLE).status_code, 200)   # the search engines' share is their own
            bot_limit.spend(bot_limit.SEARCH, 30.0)                    # 25% of two processors
            self.assertEqual(self.get(url, GOOGLE).status_code, 503)
            self.assertEqual(self.get(url, PERSON).status_code, 200)

    def test_the_share_counts_the_last_minute_only(self):
        now = time.time()
        bot_limit.spend(bot_limit.SEARCH, 5.0, now=now - 120)
        bot_limit.spend(bot_limit.SEARCH, 2.0, now=now - 30)
        bot_limit.spend(bot_limit.SEARCH, 1.5, now=now)
        self.assertAlmostEqual(bot_limit.spent(bot_limit.SEARCH, now=now), 3.5)
        self.assertEqual(bot_limit.spent(bot_limit.OTHER, now=now), 0)
        # An old slot is dropped when the file is next written.
        self.assertEqual(len(bot_limit._read()[bot_limit.SEARCH]), 2)

    def test_a_bots_page_adds_its_processor_time(self):
        self.assertEqual(bot_limit.spent(bot_limit.SEARCH), 0)
        self.get(self.etb.get_absolute_url(), GOOGLE)
        self.assertGreater(bot_limit.spent(bot_limit.SEARCH), 0)
        self.assertEqual(bot_limit.spent(bot_limit.OTHER), 0)
        self.get(self.etb.get_absolute_url(), PERSON)   # people's pages are never counted against anyone
        self.assertEqual(bot_limit.spent(bot_limit.OTHER), 0)

    def test_a_count_that_cannot_be_written_never_fails_a_page(self):
        with mock.patch.object(bot_limit.Path, "write_text", side_effect=OSError("disk full")):
            self.assertEqual(self.get(self.etb.get_absolute_url(), GOOGLE).status_code, 200)

    def test_server_health_counts_the_bots_asked_to_come_back(self):
        self.load = 100.0
        with mock.patch.object(response_times, "CURRENT", response_times.Minute()) as minute:
            self.get(self.etb.get_absolute_url(), GOOGLE)
        self.assertEqual(set(minute.what), {"away"})
        self.assertEqual(set(minute.who), {"Google"})
        self.assertEqual(response_times.KINDS["away"],
                         "Bots asked to come back later (server busy, or over their share)")

    def test_the_limits_are_crawler_settings_and_a_save_works_at_once(self):
        url = self.etb.get_absolute_url()
        self.load = 60.0
        self.assertEqual(self.get(url, META).status_code, 200)
        row = CrawlerSettings.load()
        row.bots_other_busy = 50
        row.save()
        self.assertEqual(self.get(url, META).status_code, 503)
        self.assertIn("other bots up to 10%, waiting at 50%", row.summary())
        self.assertIn("search engines up to 25% of the processors, waiting at 85%", row.summary())

    def test_the_limits_add_no_query_once_read(self):
        url = self.etb.get_absolute_url()
        self.get(url, GOOGLE)
        with self.assertNumQueries(0):
            bot_limit.limits()
            bot_limit.verdict(bot_limit.SEARCH)

    def test_the_settings_are_on_the_crawler_settings_page(self):
        owner = get_user_model().objects.create_superuser("owner", "owner@example.com", "pw")
        self.client.force_login(owner)
        page = self.client.get(reverse("admin:catalogue_crawlersettings_change", args=[CrawlerSettings.load().pk]))
        self.assertContains(page, "Bots on the website")
        for name in ("bots_search_share", "bots_search_busy", "bots_other_share", "bots_other_busy"):
            self.assertContains(page, f'name="{name}"')

    @override_settings(RIPRAPTOR_BOT_LIMIT=False)
    def test_off_when_switched_off(self):
        self.load = 100.0
        self.assertEqual(self.get(self.etb.get_absolute_url(), GOOGLE).status_code, 200)


class BusyTests(PageTestCase):
    def test_the_load_is_averaged_and_an_old_look_is_dropped(self):
        stats = iter(["cpu  100 0 0 900 0 0 0 0\n", "cpu  200 0 0 900 0 0 0 0\n", "cpu  300 0 0 900 0 0 0 0\n"])
        clock = iter([0.0, 0.0, 20.0, 20.0, 100.0, 100.0])
        meter = bot_limit.CpuMeter(read=lambda _path: next(stats), clock=lambda: next(clock))
        with mock.patch.object(bot_limit, "_meter", meter):
            self.assertIsNone(bot_limit.busy())           # one look: nothing to average yet
            self.assertEqual(bot_limit.busy(), 100.0)     # 20 seconds of looks, all busy
            self.assertIsNone(bot_limit.busy())           # 80 seconds with no bot: start again
