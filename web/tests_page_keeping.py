"""Which pages are kept whole, for how long, and what each tells the browser (web/pagecache.py). A test of the
site (15 Dec 2026): "TTFB measured 0.72 to 0.80 seconds homepage, deals, search ... Cache public pages safely,
prices still fresh, explain cache strategy."""

import re
from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings

from catalogue.models import SiteLook, WeeklyWrap
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import pagecache, warming

SITE = {"ALLOWED_HOSTS": ["ripraptor.com", "testserver"], "RIPRAPTOR_SITE_URL": "https://ripraptor.com"}
KEPT = {"RIPRAPTOR_PAGE_CACHE_SECONDS": 600, **SITE}
MINUTE = "private, max-age=60"


@override_settings(**KEPT)
class PageKeepingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        row = SiteLook.load()
        row.feed_home, row.compact = False, True   # the look the live site is in
        row.save()
        self.game = make_game()
        base = make_set(self.game)
        shop, other = make_retailer("Harbour Games"), make_retailer("Quay Cards")
        self.product = make_product(base, name="Surging Sparks Booster Box", product_type="booster_box")
        make_listing(self.product, shop, price="100.00")
        make_listing(self.product, other, price="120.00")
        WeeklyWrap.objects.create(published_on=date(2026, 12, 13), facts={"counts": {}})

    def get(self, url, data=None, **extra):
        return self.client.get(url, data, HTTP_HOST="ripraptor.com", secure=True, **extra)

    def test_the_pages_that_are_the_same_for_everyone_are_kept_and_say_a_minute(self):
        for url in ("/", "/deals/", "/games/", "/drops/", "/drops/?show=out", "/weekly/", "/weekly/2026-12-13/",
                    self.game.get_absolute_url()):
            with self.subTest(url=url):
                first = self.get(url)
                self.assertEqual(first.status_code, 200)
                self.assertNotIn(pagecache.HEADER, first)
                self.assertEqual(first["Cache-Control"], MINUTE)
                again = self.get(url)
                self.assertEqual(again[pagecache.HEADER], "cached")
                self.assertEqual(again["Cache-Control"], MINUTE)
                self.assertEqual(again.content, first.content.replace(
                    first.wsgi_request.csp_nonce.encode(), again.wsgi_request.csp_nonce.encode()))

    def test_a_kept_page_is_the_same_whatever_the_visitor_brings(self):
        """Nothing on a kept page is one visitor's: a watchlist, a consent choice and a return visit all get the
        copy, and the copy sets no cookie of its own."""
        self.get("/")
        self.client.cookies.load({"rr_list": f"{self.product.pk}.1", "rr_consent": "all", "rr_back": "1"})
        again = self.get("/")
        self.assertEqual(again[pagecache.HEADER], "cached")
        self.assertNotIn("Set-Cookie", dict(again.items()))

    def test_the_money_page_and_the_watchlist_are_never_kept(self):
        for url in (self.product.get_absolute_url(), "/watchlist/"):
            with self.subTest(url=url):
                self.get(url)
                again = self.get(url)
                self.assertEqual(again.status_code, 200)
                self.assertNotIn(pagecache.HEADER, again)
                self.assertNotIn("max-age", again.get("Cache-Control", ""))

    def test_a_price_beside_a_buy_button_is_kept_two_minutes_and_a_list_ten(self):
        kept = {}
        real = pagecache.cache.set

        def note(key, value, timeout=None, *args, **kwargs):
            if isinstance(value, dict) and "body" in value:
                kept[len(kept)] = timeout
            return real(key, value, timeout, *args, **kwargs)

        with mock.patch.object(pagecache.cache, "set", side_effect=note):
            for url in ("/", "/deals/", "/games/", "/drops/"):
                self.get(url)
        self.assertEqual(pagecache.MONEY_SECONDS, 120)
        self.assertEqual(list(kept.values()), [120, 120, 600, 600])

    @override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=45)
    def test_a_page_is_never_kept_longer_than_the_setting_says(self):
        with mock.patch.object(pagecache.cache, "set", wraps=pagecache.cache.set) as kept:
            self.get("/")
        self.assertEqual([call.args[2] for call in kept.call_args_list
                          if isinstance(call.args[1], dict) and "body" in call.args[1]], [45])

    @override_settings(RIPRAPTOR_BROWSER_CACHE_SECONDS=0)
    def test_the_browsers_minute_can_be_turned_off(self):
        self.get("/games/")
        again = self.get("/games/")
        self.assertEqual(again[pagecache.HEADER], "cached")
        self.assertNotIn("Cache-Control", again)

    @override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=0)
    def test_with_keeping_off_nothing_is_kept_or_said(self):
        self.get("/")
        again = self.get("/")
        self.assertNotIn(pagecache.HEADER, again)
        self.assertNotIn("Cache-Control", again)
        self.assertEqual(pagecache.site_paths(), [])

    def test_a_staff_preview_is_neither_kept_nor_told_to_the_browser(self):
        page = self.get("/", {"look": "classic"})
        self.assertNotIn(pagecache.HEADER, page)
        self.assertNotIn("Cache-Control", page)

    def test_games_and_drops_are_built_ahead_of_a_visit(self):
        # The home page and Deals too, since 21 Dec 2026: on the live server the home page took 0.4 to 1.1 seconds.
        self.assertEqual(pagecache.site_paths(), ["/", "/deals/", "/games/", "/drops/"])
        paths = pagecache.warm_paths([self.game])
        self.assertIn("/games/", paths)
        self.assertIn("/drops/", paths)
        self.assertIn("page:/games/", warming.missing([self.game]))
        warming.warm_pages(only={"page:/games/", "page:/drops/"})
        self.assertTrue(pagecache.has("/games/"))
        self.assertTrue(pagecache.has("/drops/"))
        self.assertEqual(self.get("/games/")[pagecache.HEADER], "cached")
        self.assertEqual(self.get("/drops/")[pagecache.HEADER], "cached")


BEHIND = {**KEPT, "RIPRAPTOR_PAGE_REFRESH_BEHIND": True}


def same(body, nonce):
    """A page's body without what differs between two builds a moment apart: its scripts' nonce, and the header's
    count of seconds to the next price refresh (refresh_dots.html)."""
    import re

    return re.sub(rb'<details class="pulse.*?</details>', b"", body.replace(nonce.encode(), b"N"), flags=re.S)


PERSON = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"


@override_settings(**BEHIND)
class NobodyWaitsTests(TestCase):
    """The owner's server log, 21 Dec 2026: the home page took 0.4 to 1.1 seconds on the live server, since its
    two-minute copy had nearly always run out when the next visitor came, and a list page 0.75. A copy past its time is
    now given at once and built again behind the visitor, never older than twelve minutes; the jobs replace a warmed
    page before it runs out."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        row = SiteLook.load()
        row.feed_home, row.compact = False, True
        row.save()
        self.game = make_game()
        self.base = make_set(self.game)
        self.shop = make_retailer("Harbour Games")
        self.product = make_product(self.base, name="Surging Sparks Booster Box", product_type="booster_box")
        make_listing(self.product, self.shop, price="100.00")
        WeeklyWrap.objects.create(published_on=date(2026, 12, 13), facts={"counts": {}})
        # The build behind a visitor runs in place here: the test's own thread holds the test's database.
        self.spawned = []
        patcher = mock.patch.object(pagecache, "spawn", side_effect=lambda work: (self.spawned.append(work), work()))
        patcher.start()
        self.addCleanup(patcher.stop)

    def get(self, url, agent=PERSON, **extra):
        return self.client.get(url, HTTP_HOST="ripraptor.com", secure=True, HTTP_USER_AGENT=agent, **extra)

    def later(self, seconds):
        """The clock moved on ``seconds`` from now, for the page cache alone."""
        at = pagecache.time.time() + seconds
        patcher = mock.patch.object(pagecache.time, "time", return_value=at)
        patcher.start()
        self.addCleanup(patcher.stop)
        return patcher

    def cheaper(self):
        make_listing(self.product, make_retailer("Quay Cards"), price="80.00")

    def test_the_times_a_copy_is_good_for(self):
        self.assertEqual((pagecache.kept_for(), pagecache.kept_for(pagecache.MONEY_SECONDS)), (600, 120))
        self.assertEqual((pagecache.refresh_at(), pagecache.refresh_at(pagecache.MONEY_SECONDS)), (300, 120))
        self.assertEqual(pagecache.oldest(), 720)
        with mock.patch.object(pagecache.cache, "set", wraps=pagecache.cache.set) as kept:
            self.get("/")
        self.assertEqual([call.args[2] for call in kept.call_args_list
                          if isinstance(call.args[1], dict) and "body" in call.args[1]], [720])

    def test_a_copy_past_its_time_is_given_at_once_and_built_again_behind_the_visitor(self):
        for url, fresh_for in (("/", 120), ("/deals/", 120), (self.game.get_absolute_url(), 300), ("/drops/", 300),
                               (self.base.get_absolute_url(), 300), ("/weekly/", 300)):
            with self.subTest(url=url):
                cache.clear()
                self.spawned.clear()
                first = self.get(url)
                self.assertEqual(first.status_code, 200)
                key = pagecache.page_key(url, "ripraptor.com", "https")
                first_at = cache.get(key)["at"]
                clock = self.later(fresh_for - 5)
                self.assertEqual(self.get(url)[pagecache.HEADER], "cached")
                self.assertEqual(self.spawned, [])                      # within its time: the copy and no more
                clock.stop()
                clock = self.later(fresh_for + 30)
                again = self.get(url)
                self.assertEqual(again[pagecache.HEADER], "cached")     # the visitor is not kept waiting
                self.assertEqual(len(self.spawned), 1)                  # and a fresh copy was built behind them
                clock.stop()
                # The copy built behind them is the page as a visit builds it, kept from then.
                built = cache.get(key)
                self.assertGreater(built["at"], first_at)
                cache.clear()
                afresh = self.get(url)
                self.assertEqual(same(built["body"], built["nonce"]),
                                 same(afresh.content, afresh.wsgi_request.csp_nonce))

    def test_the_next_visitor_sees_what_changed(self):
        def plain(response):
            return response.content.replace(response.wsgi_request.csp_nonce.encode(), b"N")

        url = self.base.get_absolute_url()
        first = plain(self.get(url))                   # kept with the one shop's price
        self.cheaper()                                 # a second shop, cheaper
        self.later(400)
        self.assertEqual(plain(self.get(url)), first)  # this visitor: the copy, at once
        self.assertEqual(len(self.spawned), 1)
        after = self.get(url)                          # the next: the page built behind the first
        self.assertEqual(after[pagecache.HEADER], "cached")
        self.assertNotEqual(plain(after), first)
        self.assertIn("2 shops", after.content.decode())
        self.assertEqual(len(self.spawned), 1)         # and it is fresh, so no build behind this one

    def test_a_copy_twelve_minutes_old_is_never_given(self):
        self.get("/")
        self.later(721)
        late = self.get("/")
        self.assertNotIn(pagecache.HEADER, late)       # built for this visitor, as before
        self.assertEqual(self.spawned, [])

    def test_only_a_persons_visit_starts_a_build(self):
        self.get("/")
        self.later(200)
        for agent in ("Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)", "curl/8.5.0", ""):
            with self.subTest(agent=agent):
                self.assertEqual(self.get("/", agent=agent)[pagecache.HEADER], "cached")
                self.assertEqual(self.spawned, [])
        self.assertEqual(self.get("/")[pagecache.HEADER], "cached")
        self.assertEqual(len(self.spawned), 1)

    def test_one_build_at_a_time_and_a_failure_leaves_the_copy(self):
        self.get("/")
        self.later(200)
        key = pagecache.page_key("/", "ripraptor.com", "https")
        cache.add(key + ":again", 1, 60)               # another process is building it
        self.assertEqual(self.get("/")[pagecache.HEADER], "cached")
        self.assertEqual(self.spawned, [])
        cache.delete(key + ":again")
        before = cache.get(key)["at"]
        with mock.patch("web.compact.home", side_effect=RuntimeError("boom")), self.assertLogs("web.pagecache", "ERROR"):
            self.assertEqual(self.get("/")[pagecache.HEADER], "cached")
        self.assertEqual(cache.get(key)["at"], before)                 # the copy is still there
        self.assertIsNone(cache.get(key + ":again"))                   # and the next visit may try again
        self.assertTrue(pagecache._building.acquire(blocking=False))
        pagecache._building.release()

    def test_the_jobs_replace_a_warmed_page_before_it_runs_out(self):
        warming.warm_pages(only={"page:/", "page:/deals/"})
        self.assertFalse(pagecache.due("/"))
        self.assertNotIn("page:/", warming.due([self.game]))
        first = cache.get(pagecache.page_key("/", "ripraptor.com", "https"))["at"]
        self.later(300)
        self.assertFalse(pagecache.due("/"))           # the run five minutes on leaves it
        self.later(490)
        self.assertTrue(pagecache.due("/"))            # the run after replaces it, with two minutes in hand
        self.assertIn("page:/", warming.due([self.game]))
        warming.warm_pages(only={"page:/"})
        self.assertGreater(cache.get(pagecache.page_key("/", "ripraptor.com", "https"))["at"], first)
        self.assertEqual(self.spawned, [])             # the jobs build in place, never behind themselves

    @override_settings(RIPRAPTOR_PAGE_REFRESH_BEHIND=False)
    def test_switched_off_a_page_is_built_in_the_visit_that_finds_it_run_out(self):
        with mock.patch.object(pagecache.cache, "set", wraps=pagecache.cache.set) as kept:
            self.get("/")
        self.assertEqual([call.args[2] for call in kept.call_args_list
                          if isinstance(call.args[1], dict) and "body" in call.args[1]], [120])
        self.later(100)
        self.assertEqual(self.get("/")[pagecache.HEADER], "cached")
        self.assertEqual(self.spawned, [])


class SearchCostTests(TestCase):
    """A search asks once whether anything matched, and counts its list bare (web.views.bare): the same test found
    the search page among the slow ones, and a quarter of a broad search's time was the count."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        game = make_game()
        base = make_set(game)
        shop = make_retailer("Harbour Games")
        for index in range(30):
            make_listing(make_product(base, name=f"Surging Sparks Booster Box {index}", product_type="booster_box"),
                         shop, price=Decimal("100.00") + index)

    def test_the_count_is_the_lists_own_in_every_order(self):
        for sort in ("best", "price", "newest", "saving", "card"):
            with self.subTest(sort=sort):
                page = self.client.get("/search/", {"q": "surging sparks", "sort": sort})
                self.assertEqual(page.context["page"].paginator.count, 30)
                self.assertEqual(len(page.context["page"].object_list), 24)

    def test_the_count_and_the_any_at_all_check_work_nothing_out(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.client.get("/search/", {"q": "surging sparks"})
        with CaptureQueriesContext(connection) as queries:
            self.client.get("/search/", {"q": "surging sparks"})
        counts = [q["sql"] for q in queries if q["sql"].startswith("SELECT COUNT(*) AS")]
        self.assertTrue(counts)
        # Neither the paginator's count nor "did anything match" is asked of the ordered list (a subquery of
        # every figure, grouped): each is a bare count or a yes or no of the products picked by id.
        self.assertFalse([q["sql"] for q in queries if q["sql"].startswith("SELECT COUNT(*) FROM (")])
        self.assertFalse([q["sql"] for q in queries if q["sql"].startswith("SELECT 1") and "GROUP BY" in q["sql"]
                          and "pack_band_low" in q["sql"]])

    def test_a_search_that_finds_nothing_still_says_so(self):
        page = self.client.get("/search/", {"q": "zzzzqqq"})
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.context["page"].paginator.count, 0)


@override_settings(**KEPT)
class KeptSearchTests(TestCase):
    """A search's page is kept like a game's (views.search_kept). The owner's server log, 21 Dec 2026: 4.1 searches
    a minute, most by scripts passing as browsers, each built from nothing at 1.3 seconds, a third of the website's
    time. Each visitor of the copy is still counted once, by a token of their own (pagecache.own_search)."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        game = make_game()
        base = make_set(game)
        shop = make_retailer("Harbour Games")
        for index in range(30):
            product = make_product(base, name=f"Surging Sparks Booster Box {index}", product_type="booster_box")
            make_listing(product, shop, price=Decimal("100.00") + index)
        self.first = product

    def get(self, url, **extra):
        extra.setdefault("HTTP_USER_AGENT", PERSON)
        return self.client.get(url, HTTP_HOST="ripraptor.com", secure=True, **extra)

    def token(self, page):
        found = re.search(r'data-note-search="([^"]+)"', page.content.decode())
        return found.group(1) if found else ""

    def report(self, token, **extra):
        extra.setdefault("HTTP_USER_AGENT", PERSON)
        return self.client.get("/api/note/", {"what": "here", "path": "/search/", "search": token},
                               HTTP_HOST="ripraptor.com", secure=True, **extra)

    def test_the_same_search_is_given_from_the_copy_without_asking_the_database_for_its_list(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        url = "/search/?q=surging+sparks"
        with CaptureQueriesContext(connection) as built:
            first = self.get(url)
        with CaptureQueriesContext(connection) as kept:
            again = self.get(url)
        self.assertNotIn(pagecache.HEADER, first)
        self.assertEqual(again[pagecache.HEADER], "cached")
        self.assertEqual(again["Cache-Control"], MINUTE)
        self.assertContains(again, "Surging Sparks Booster Box 29")
        self.assertFalse([q["sql"] for q in kept if "catalogue_product" in q["sql"]])
        self.assertLess(len(kept), len(built))
        # Other words, another order or the next page are pages of their own.
        for other in ("/search/?q=surging", url + "&sort=price", url + "&page=2"):
            with self.subTest(other=other):
                self.assertNotIn(pagecache.HEADER, self.get(other))
                self.assertEqual(self.get(other)[pagecache.HEADER], "cached")

    def test_each_person_given_the_copy_is_counted_once_with_a_token_of_their_own(self):
        from catalogue.models import DailySearch

        url = "/search/?q=surging+sparks"
        tokens = [self.token(self.get(url)) for _visit in range(3)]
        self.assertEqual(len(set(tokens)), 3)
        self.assertTrue(all(tokens))
        self.assertFalse(DailySearch.objects.exists())     # fetched, not yet shown
        for token in tokens:
            self.report(token)
            self.report(token)                              # a token counts once, however often it is sent
        row = DailySearch.objects.get()
        self.assertEqual((row.query, row.hits, row.results), ("surging sparks", 3, 30))

    def test_a_bot_is_handed_the_copy_as_it_is_and_holds_nothing_new(self):
        url = "/search/?q=surging+sparks"
        built = self.token(self.get(url))
        with mock.patch("catalogue.insights.hold_search") as held:
            for agent in ("Mozilla/5.0 (compatible; Googlebot/2.1)", "python-requests/2.32", ""):
                with self.subTest(agent=agent):
                    page = self.get(url, HTTP_USER_AGENT=agent)
                    self.assertEqual(page[pagecache.HEADER], "cached")
                    self.assertEqual(self.token(page), built)
        held.assert_not_called()

    def test_a_later_page_of_results_carries_no_token_kept_or_not(self):
        url = "/search/?q=surging+sparks&page=2"
        self.assertEqual(self.token(self.get(url)), "")
        again = self.get(url)
        self.assertEqual(again[pagecache.HEADER], "cached")
        self.assertEqual(self.token(again), "")

    def test_what_is_one_visitors_own_is_built_for_them_and_never_kept(self):
        from django.conf import settings

        url = "/search/?q=surging+sparks"
        # What Rip heard, was asked or saw, and a list he found for words that missed.
        for own in (url + "&said=surging+sparks", url + "&asked=boxes+of+surging+sparks",
                    url + "&asked=surging&missed=1", "/search/?seen=pikachu"):
            with self.subTest(own=own):
                self.get(own)
                self.assertNotIn(pagecache.HEADER, self.get(own))
        # A page the browser fetched ahead of a tap carries no token, so its copy would count nobody.
        self.assertEqual(self.token(self.get(url, HTTP_SEC_PURPOSE="prefetch")), "")
        self.assertTrue(self.token(self.get(url)))
        self.assertNotIn(pagecache.HEADER, self.get(url, HTTP_SEC_PURPOSE="prefetch"))
        # The owner, signed in to Admin, is built their own page, and it is not the one visitors are given.
        self.client.cookies[settings.SESSION_COOKIE_NAME] = "anything"
        self.assertNotIn(pagecache.HEADER, self.get(url))
        del self.client.cookies[settings.SESSION_COOKIE_NAME]
        self.assertEqual(self.get(url)[pagecache.HEADER], "cached")

    def test_a_barcode_that_opens_its_product_is_not_kept(self):
        from catalogue import codes

        with mock.patch.object(codes, "by_barcode", return_value=[self.first.pk]):
            for _visit in range(2):
                page = self.get("/search/?q=0820650859465")
                self.assertEqual(page.status_code, 302)
                self.assertEqual(page["Location"], self.first.get_absolute_url())
                self.assertNotIn(pagecache.HEADER, page)

    def test_a_search_that_finds_nothing_is_kept_and_still_counted(self):
        from catalogue.models import DailySearch

        url = "/search/?q=zzzzqqq"
        self.get(url)
        again = self.get(url)
        self.assertEqual(again[pagecache.HEADER], "cached")
        self.report(self.token(again))
        row = DailySearch.objects.get()
        self.assertEqual((row.query, row.hits, row.results), ("zzzzqqq", 1, 0))


@override_settings(**KEPT)
class HeadTests(TestCase):
    """A live check (16 Dec 2026): "HEAD security.txt returned 405, GET works in browser, check method handling."
    A HEAD asks for a page's headers without its body, as link checkers and uptime monitors do: every public page
    answers it as it answers a GET, while a link that does something (a confirm or stop link in an email) still
    takes a GET only."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        base = make_set(self.game)
        self.product = make_product(base, name="Surging Sparks Booster Box", product_type="booster_box")
        make_listing(self.product, make_retailer("Harbour Games"), price="100.00")

    def head(self, url):
        return self.client.head(url, HTTP_HOST="ripraptor.com", secure=True)

    def test_every_public_page_answers_a_head(self):
        for url in ("/", "/deals/", "/games/", "/drops/", "/terms/", "/about/",
                    "/robots.txt", "/.well-known/security.txt", "/weekly/", self.game.get_absolute_url(),
                    self.product.get_absolute_url()):
            with self.subTest(url=url):
                page = self.head(url)
                self.assertEqual(page.status_code, 200)
                self.assertEqual(page.content, b"")

    def test_a_head_is_served_the_kept_copy(self):
        self.client.get("/deals/", HTTP_HOST="ripraptor.com", secure=True)
        page = self.head("/deals/")
        self.assertEqual(page[pagecache.HEADER], "cached")
        self.assertEqual(page["Cache-Control"], MINUTE)

    def test_a_link_that_does_something_still_takes_a_get_only(self):
        for url in ("/alerts/confirm/x/", "/alerts/stop/x/", "/alerts/stop/drop/x/"):
            with self.subTest(url=url):
                self.assertEqual(self.head(url).status_code, 405)
