"""The guards against a script that calls itself a browser. The owner, 13 Dec 2026, with Server health showing
"Browsers" reading 225 product pages a minute, the processors full and every shop read held: "What is killing the
processors is it bots?", then choosing both: one address held to a number of pages a minute (web/bot_limit.py), and
while the site is flooded the visitor check for UK visitors too (web/botcheck.py)."""

import re
import shutil
import tempfile
import time
from unittest import mock

from django.core.cache import cache
from django.test import override_settings

from catalogue import response_times
from catalogue.models import CrawlerSettings, VisitorCheck

from . import bot_limit, botcheck
from .tests import PageTestCase
from .tests_bot_limit import GOOGLE, PERSON
from .tests_botcheck import country_of, solve

UK, OTHER_UK, US = "81.2.69.160", "87.32.0.1", "203.0.113.5"


class FloodCase(PageTestCase):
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
        for patcher in (mock.patch.object(bot_limit, "busy", side_effect=lambda: self.load),
                        mock.patch("catalogue.geo.country_of", side_effect=country_of)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def get(self, url, ip=UK, agent=PERSON, **extra):
        return self.client.get(url, REMOTE_ADDR=ip, HTTP_USER_AGENT=agent, **extra)


class OneAddressTests(FloodCase):
    def limit(self, pages):
        row = CrawlerSettings.load()
        row.pages_per_address = pages
        row.save()   # the save puts the new limit in force (catalogue/signals.py)

    def test_an_address_past_its_pages_a_minute_is_asked_to_come_back_and_held(self):
        self.limit(3)
        url = self.etb.get_absolute_url()
        self.assertEqual([self.get(url).status_code for _ in range(3)], [200, 200, 200])
        held = self.get(url)
        self.assertEqual(held.status_code, 503)
        self.assertEqual(held["Retry-After"], str(bot_limit.RETRY_AFTER))
        self.assertEqual(held["Cache-Control"], "no-store")
        # Held for two minutes, whatever the minute: a new minute's count does not let it back in early.
        later = time.time() + bot_limit.MINUTE
        with mock.patch("web.bot_limit.time.time", return_value=later):
            self.assertEqual(self.get(url).status_code, 503)
        # Another address is not touched.
        self.assertEqual(self.get(url, ip=OTHER_UK).status_code, 200)

    def test_what_is_never_counted_and_who_keeps_their_own_rules(self):
        self.limit(2)
        for _ in range(5):
            # Every page's own script reports in through /api/, and robots.txt is always answered: neither counts.
            self.assertNotEqual(self.get("/api/note/?what=here&path=/").status_code, 503)
            self.assertNotEqual(self.get("/robots.txt").status_code, 503)
        self.assertEqual([self.get("/").status_code for _ in range(3)], [200, 200, 503])
        # A search engine is held to its share, never to the pages of one address.
        for _ in range(5):
            self.assertEqual(self.get(self.etb.get_absolute_url(), ip="66.249.66.1", agent=GOOGLE).status_code, 200)

    def test_no_limit_at_nought_and_none_while_the_bot_limit_is_off(self):
        self.limit(0)
        url = self.etb.get_absolute_url()
        self.assertTrue(all(self.get(url).status_code == 200 for _ in range(5)))
        self.limit(1)
        with override_settings(RIPRAPTOR_BOT_LIMIT=False):
            self.assertTrue(all(self.get(url).status_code == 200 for _ in range(5)))

    def test_the_address_is_kept_only_as_a_one_way_name(self):
        self.limit(1)
        self.get(self.etb.get_absolute_url())
        self.get(self.etb.get_absolute_url())
        name = bot_limit.address_hash(UK)
        self.assertNotIn(UK, name)
        self.assertTrue(cache.get(bot_limit.HELD_KEY + name))
        self.assertEqual(bot_limit.address_hash("2a00:23c6::1"), bot_limit.address_hash("2a00:23c6::ffff"))   # one /64

    def test_server_health_counts_them_apart_from_the_bots(self):
        self.limit(1)
        with mock.patch.object(response_times.CURRENT, "add") as add:
            self.get(self.etb.get_absolute_url())
            self.get(self.etb.get_absolute_url())
        kinds = [call.kwargs.get("kind") for call in add.call_args_list]
        self.assertEqual(kinds, ["product", "held"])
        self.assertEqual(response_times.KINDS["held"], "Addresses over the page limit, asked to come back later")

    def test_the_setting_is_in_crawler_settings(self):
        row = CrawlerSettings.current()
        self.assertEqual(row.pages_per_address, 60)
        self.assertIn("one address up to 60 pages a minute", row.summary())


class FloodCheckTests(FloodCase):
    def checked(self, response):
        return response.status_code == 200 and b"data-check " in response.content

    def test_a_quiet_site_never_checks_uk_visitors(self):
        self.load = 50.0
        self.assertFalse(self.checked(self.get("/")))

    def test_while_flooded_a_uk_visitor_with_no_pass_does_the_work_without_a_tap_and_comes_in(self):
        self.load = 90.0
        response = self.get("/")
        self.assertTrue(self.checked(response))
        html = response.content.decode()
        self.assertNotIn("data-check-go", html)   # no Continue to tap: the work, then straight on
        task = re.search(r'data-task="([^"]+)"', html).group(1)
        answer = self.client.get(botcheck.check_url(task, solve(task), "/"), REMOTE_ADDR=UK, HTTP_USER_AGENT=PERSON)
        self.assertEqual(answer.status_code, 302)
        self.assertIn(botcheck.COOKIE, answer.cookies)
        self.assertFalse(self.checked(self.get("/")))   # in, with the pass, while the flood goes on

    def test_it_stays_on_ten_minutes_after_the_processors_calm_down_then_stops(self):
        self.load = 90.0
        self.assertTrue(self.checked(self.get("/")))
        self.load = 10.0   # the flood now gets the small check page, so the processors calm down
        self.assertTrue(self.checked(self.get("/", ip=OTHER_UK)))
        later = time.time() + botcheck.FLOOD_SECONDS + 1
        with mock.patch("web.botcheck.time.time", return_value=later):
            self.assertFalse(self.checked(self.get("/", ip=OTHER_UK)))

    def test_search_engines_and_a_site_where_the_owner_set_nought_are_never_checked(self):
        self.load = 99.0
        with mock.patch.object(botcheck, "verified", return_value=True):
            self.assertFalse(self.checked(self.get("/", ip="66.249.66.1", agent=GOOGLE)))
        row = VisitorCheck.load()
        row.busy_percent = 0
        row.save()
        cache.delete(botcheck.FLOOD_KEY)
        self.assertFalse(self.checked(self.get("/")))

    def test_turned_away_is_only_ever_for_visitors_from_abroad(self):
        row = VisitorCheck.load()
        row.mode = VisitorCheck.Mode.AWAY
        row.save()
        self.load = 90.0
        response = self.get("/")
        self.assertTrue(self.checked(response))   # the work, never the page saying RipRaptor is for UK shoppers
        task = re.search(r'data-task="([^"]+)"', response.content.decode()).group(1)
        answer = self.client.get(botcheck.check_url(task, solve(task), "/"), REMOTE_ADDR=UK, HTTP_USER_AGENT=PERSON)
        self.assertIn(botcheck.COOKIE, answer.cookies)
        self.assertEqual(self.get("/", ip=US).status_code, 403)   # abroad, still turned away

    def test_the_setting_is_in_admin(self):
        self.assertEqual(VisitorCheck.load().busy_percent, 85)
        self.assertEqual(botcheck.current()["busy"], 85)
