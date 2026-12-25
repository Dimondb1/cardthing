"""The Boxing Day sales (web/black_friday.py serves them, at /boxing-day/ and a page for each game). The owner, 19 Dec
2026: "Can we add in a section for boxing day sales. Does it need to do anything different than say the Christmas one
currently?" It is a sale, not a gift finder, so he chose "Full page like Black Friday", running "26 Dec to 1 Jan": the
same genuine price drops, shops' own Boxing Day, January and New Year sales each checked against the price record, a
banner from Boxing Day in the place the Christmas gifts held to Christmas Day."""

from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.db import connection
from django.test import RequestFactory, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from catalogue import sale_days
from catalogue.importers import BOXING_WORDS, Offer, sale_handles, sale_words, says_sale
from catalogue.models import Listing
from catalogue.tests_deals import shop
from catalogue.tests_shop_sale import season as readers_day
from web import black_friday, seasons
from web.black_friday import BLACK_FRIDAY, BOXING_DAY

from .tests_black_friday import PageCase, steady

WEEK_BEFORE = date(2026, 12, 20)
BOXING = date(2026, 12, 26)
MIDWEEK = date(2026, 12, 29)
NEW_YEAR = date(2027, 1, 1)
AFTER = date(2027, 1, 2)
SUMMER = date(2026, 6, 1)


def on(day):
    """The day the sale pages think it is."""
    return mock.patch("web.black_friday.local_today", return_value=day)


class DaysTests(TestCase):
    def test_boxing_day_to_new_years_day_named_for_the_year_it_begins_in(self):
        self.assertEqual((sale_days.boxing_day(2026), sale_days.boxing_last(2026)), (BOXING, NEW_YEAR))
        self.assertEqual([sale_days.boxing_year(day) for day in (BOXING, date(2026, 12, 31), NEW_YEAR, AFTER)],
                         [2026, 2026, 2026, 2027])

    def test_shops_sales_are_looked_for_from_christmas_eve_to_new_years_day(self):
        for day, looked in ((date(2026, 12, 23), ""), (date(2026, 12, 24), sale_days.BOXING_DAY),
                            (BOXING, sale_days.BOXING_DAY), (NEW_YEAR, sale_days.BOXING_DAY), (AFTER, ""),
                            (SUMMER, ""), (date(2026, 11, 27), sale_days.BLACK_FRIDAY), (date(2026, 12, 1), "")):
            with self.subTest(day=day):
                self.assertEqual(sale_days.current(day), looked)
                self.assertEqual(sale_days.on(day), bool(looked))

    def test_the_pages_list_drops_a_week_before_and_the_banner_waits_for_christmas_day(self):
        cases = {date(2026, 12, 18): ("before", False, False), date(2026, 12, 19): ("soon", True, False),
                 date(2026, 12, 24): ("soon", True, False), date(2026, 12, 25): ("on", True, True), BOXING: ("on", True, True), NEW_YEAR: ("on", True, True),
                 AFTER: ("before", False, False), SUMMER: ("before", False, False)}
        for day, (state, showing, bannered) in cases.items():
            with self.subTest(day=day):
                when = black_friday.season(day, BOXING_DAY)
                self.assertEqual((when.state, when.showing, when.bannered), (state, showing, bannered))
        # New Year's Day is the last day of the sales that began the year before; the day after looks to the next.
        self.assertEqual((black_friday.season(NEW_YEAR, BOXING_DAY).year, black_friday.season(AFTER, BOXING_DAY).year),
                         (2026, 2027))
        self.assertEqual(black_friday.season(AFTER, BOXING_DAY).first, date(2027, 12, 26))
        self.assertFalse(black_friday.season(BOXING, BOXING_DAY).cyber)
        # Black Friday's own days are as they were.
        self.assertEqual(black_friday.season(BOXING).state, "after")
        self.assertEqual(black_friday.season(date(2026, 11, 20)).bannered, True)


class WordsTests(TestCase):
    def test_what_shops_call_their_boxing_day_sales(self):
        for title, tags in (("Boxing Day Sale: Surging Sparks Booster Box", ()), ("Box", ("boxing-day",)),
                            ("Box", ("BoxingDay2026",)), ("Box", ("Boxing Week Deals",)), ("Box", ("january-sale",)),
                            ("Box", ("Jan Sale",)), ("Box", ("January Sales",)), ("Box", ("New Year Sale",)),
                            ("Box", ("new-years-day-deals",)), ("Box", ("winter-sale",)), ("NEW YEAR SALE Box", None)):
            with self.subTest(title=title, tags=tags):
                self.assertTrue(says_sale(title, tags, sale_days.BOXING_DAY))
                self.assertFalse(says_sale(title, tags))             # never taken for a Black Friday sale

    def test_and_what_is_only_a_products_name(self):
        for title, tags in (("Lunar New Year 2027 Booster Box", ()), ("Winter Wonderland Tin", ("winter",)),
                            ("Box", ("sale", "pokemon")), ("Box", ("january-restock",)), ("Boxing Glove Deck Box", ()),
                            ("Black Friday Box", ("black-friday",)), ("", None), (None, ())):
            with self.subTest(title=title, tags=tags):
                self.assertFalse(says_sale(title, tags, sale_days.BOXING_DAY))

    def test_an_offer_is_marked_for_the_sale_of_the_day(self):
        with readers_day(BOXING):
            self.assertIs(sale_words(), BOXING_WORDS)
            self.assertEqual(Offer("Box", "https://shop.example/p/box", Decimal("90"), tags=("boxing-day",)).sale,
                             sale_days.BOXING_DAY)
            # Black Friday's words mean nothing in the Boxing Day sales.
            self.assertIsNone(Offer("Black Friday Box", "https://shop.example/p/box", Decimal("90")).sale)
        with readers_day(SUMMER):
            self.assertIsNone(sale_words())
            self.assertIsNone(Offer("Box", "https://shop.example/p/box", Decimal("90"), tags=("boxing-day",)).sale)

    def test_the_products_in_a_shops_boxing_day_collections(self):
        listed = [{"handle": "pokemon", "title": "Pokémon"}, {"handle": "boxing-day-sale", "title": "Boxing Day Sale"},
                  {"handle": "offers", "title": "January Sale"}, {"handle": "black-friday", "title": "Black Friday"}]
        members = {"boxing-day-sale": ["a", "b"], "offers": ["c"], "black-friday": ["x"], "pokemon": ["z"]}
        with readers_day(MIDWEEK):
            self.assertEqual(sale_handles("https://solent.example", listed, fetch=shop([], listed, members)),
                             {"a", "b", "c"})
        with readers_day(date(2026, 12, 10)):
            self.assertIsNone(sale_handles("https://solent.example", listed, fetch=shop([], listed, members)))


class PageTests(PageCase):
    def test_the_hub_is_black_fridays_page_in_boxing_days_words(self):
        with on(MIDWEEK):
            html = self.html("/boxing-day/")
        self.assertIn('<h1 class="browse-head__title">Boxing Day 2026 TCG deals in the UK</h1>', html)
        self.assertIn("<title>Boxing Day 2026 TCG deals UK: real price drops", html)
        self.assertIn('<link rel="canonical" href="http://testserver/boxing-day/">', html)
        self.assertIn('<p class="bf-banner__eyebrow">On now until New Year&#x27;s Day, 1 January</p>', html)
        self.assertIn("Real Boxing Day deals. Not inflated discounts.", html)
        self.assertIn("The Boxing Day sales are on now, until New Year&#x27;s Day, 1 January.", html)
        # The same genuine drops, by the same rules, as tiles with their badges.
        for product in (self.box, self.etb, self.bundle):
            self.assertIn(product.name, html)
        self.assertIn("genuine price drops", html)
        # Its game's page, and the questions in its own words with its own dates.
        self.assertIn('href="/boxing-day/pokemon/"', html)
        self.assertIn("Boxing Day questions", html)
        self.assertIn("When are the Boxing Day sales 2026?", html)
        self.assertIn("Boxing Day is Saturday 26 December 2026, and these pages list genuine price drops until New "
                      "Year&#x27;s Day, Friday 1 January 2027.", html)
        self.assertIn("Which UK TCG retailers have the best Boxing Day 2026 deals?", html)
        # Nothing of the other sale on it.
        for other in ("Cyber Monday", "/black-friday/", "Black Friday 2026", "Black Friday questions"):
            self.assertNotIn(other, html)
        self.assertNotIn("noindex", html)

    def test_a_games_page_and_its_way_back_to_the_hub(self):
        with on(MIDWEEK):
            html = self.html("/boxing-day/pokemon/")
        self.assertIn('<h1 class="browse-head__title">Boxing Day 2026 Pokémon deals in the UK</h1>', html)
        self.assertIn("<title>Pokémon Boxing Day 2026 deals UK", html)
        self.assertIn('<a href="/boxing-day/">Every Boxing Day 2026 deal</a>', html)
        self.assertIn("Where can I find the cheapest Pokémon cards in the Boxing Day sales?", html)
        self.assertIn("on our Pokémon Boxing Day page.", html)
        self.assertNotIn("noindex", html)
        with on(MIDWEEK):
            self.assertEqual(self.client.get("/boxing-day/no-such-game/").status_code, 404)

    def test_it_lists_discounts_only_and_says_what_each_is_under(self):
        """The owner, 25 Dec 2026: "Can the boxing day deals really focus on discounts"."""
        self.product("Small Fall Booster Box", "93.00", history=steady("100.00"))      # 7%
        self.product("Pennies Booster Pack", "4.00", history=steady("5.00"))           # 20%, a pound
        self.product("Real Discount Booster Box", "80.00", history=steady("100.00"))   # 20%, £20
        self.bands()
        with on(date(2026, 12, 25)):
            html = self.html("/boxing-day/")
            self.assertIn("On now until New Year&#x27;s Day, 1 January", html)
            self.assertIn("Real Discount Booster Box", html)
            self.assertIn("Save £20.00 on its £100.00 average", html)
            self.assertNotIn("Small Fall Booster Box", html)
            self.assertNotIn("Pennies Booster Pack", html)
            self.assertIn("at least 10% under", html)
            listed = len(black_friday.gathered(sale=BOXING_DAY)["every"])
            self.assertEqual(sum(black_friday.published_games(sale=BOXING_DAY).values()), listed)
        # Black Friday's rule is its own.
        self.assertIn("Small Fall Booster Box", {row.name for row in black_friday.gathered()["every"]})

    def test_new_years_day_is_still_the_sale_of_the_year_before(self):
        with on(NEW_YEAR):
            html = self.html("/boxing-day/")
        self.assertIn("Boxing Day 2026 TCG deals in the UK", html)
        self.assertIn(self.box.name, html)

    def test_the_week_before_it_lists_todays_drops_and_says_when_it_starts(self):
        with on(WEEK_BEFORE):
            html = self.html("/boxing-day/")
        self.assertIn('<p class="bf-banner__eyebrow">Starts Saturday 26 December</p>', html)
        self.assertIn("The Boxing Day sales start on Saturday 26 December and run to Friday 1 January.", html)
        self.assertIn(self.box.name, html)

    def test_the_rest_of_the_year_it_answers_and_lists_nothing(self):
        for day, starts in ((SUMMER, "Starts Saturday 26 December"), (AFTER, "Starts Sunday 26 December")):
            with self.subTest(day=day), on(day):
                cache.clear()
                html = self.html("/boxing-day/")
                self.assertIn(starts, html)
                self.assertNotIn(self.box.name, html)
                self.assertIn("This list comes back for the Boxing Day sales. Until then, price drops are on the "
                              'Deals page. <a href="/deals/">See today&#x27;s price drops</a>', html)
                self.assertNotIn("noindex", html)
                # A game's page with nothing on it asks not to be indexed, as Black Friday's does.
                self.assertIn('<meta name="robots" content="noindex, follow">', self.html("/boxing-day/pokemon/"))

    def test_it_costs_no_more_queries_than_black_fridays(self):
        with CaptureQueriesContext(connection) as friday:
            self.html("/black-friday/")
        cache.clear()
        with on(MIDWEEK), CaptureQueriesContext(connection) as boxing:
            self.html("/boxing-day/")
        self.assertEqual(len(boxing), len(friday))


class ShopSaleTests(PageCase):
    def mark(self, product, retailer, sale):
        Listing.objects.filter(product=product, retailer=retailer).update(shop_sale=sale, shop_sale_at=timezone.now())

    def test_a_shops_boxing_day_sale_is_listed_on_the_boxing_day_pages_each_one_checked(self):
        self.mark(self.box, self.harbour, Listing.Sale.BOXING_DAY)
        self.mark(self.etb, self.kestrel, Listing.Sale.BOXING_DAY)      # Kestrel's £55; Harbour has it for £44
        with on(MIDWEEK):
            items = black_friday.sale_items(None, self.deals(), sale=BOXING_DAY)[0]
            html = self.html("/boxing-day/")
        self.assertEqual({item.product: item.verdict for item in items},
                         {self.box: black_friday.REAL, self.etb: black_friday.ELSEWHERE})
        section = html[html.index('id="bf-sales"'):]
        self.assertIn("In shops&#x27; own Boxing Day sales</h2>", section)
        self.assertIn("Products a shop has put in its own Boxing Day, January or New Year sale, each checked against "
                      "our price record. A sale label alone is not a saving.", section)
        self.assertIn("A real drop, in the sale at Harbour Games", section)
        self.assertIn("The sale price at Kestrel Cards is £55.00 delivered", section)
        self.assertIn("In a shop&#x27;s sale now: 2. Confirmed as a real drop by our price record: 1.", section)

    def test_each_sales_pages_list_only_their_own(self):
        self.mark(self.box, self.harbour, Listing.Sale.BLACK_FRIDAY)
        with on(MIDWEEK):
            self.assertEqual(black_friday.sale_items(None, self.deals(), sale=BOXING_DAY), ([], 0))
            self.assertNotIn('id="bf-sales"', self.html("/boxing-day/"))
        self.mark(self.box, self.harbour, Listing.Sale.BOXING_DAY)
        self.assertEqual(black_friday.sale_items(None, self.deals(), sale=BLACK_FRIDAY), ([], 0))
        self.assertEqual(len(black_friday.sale_items(None, self.deals(), sale=BOXING_DAY)[0]), 1)


class BannerTests(PageCase):
    def test_the_banner_leads_to_the_sale_that_is_on(self):
        self.assertIsNone(black_friday.banner(today=date(2026, 12, 24)))
        self.assertEqual(black_friday.banner(today=date(2026, 12, 25))["url"], "/boxing-day/")
        self.assertIsNone(black_friday.banner(today=AFTER))
        found = black_friday.banner(today=BOXING)
        self.assertEqual((found["sale"], found["url"], found["last"]), ("boxing_day", "/boxing-day/", "1 January"))
        self.assertEqual(black_friday.banner(self.pokemon, today=NEW_YEAR)["url"], "/boxing-day/pokemon/")
        friday = black_friday.banner(today=date(2026, 11, 20))
        self.assertEqual((friday["sale"], friday["url"]), ("black_friday", "/black-friday/"))

    def test_it_shows_on_the_home_deals_and_game_pages_from_christmas_day(self):
        with on(MIDWEEK):
            for url, link in (("/", "/boxing-day/"), ("/deals/", "/boxing-day/"),
                              (self.pokemon.get_absolute_url(), "/boxing-day/pokemon/")):
                with self.subTest(url=url):
                    cache.clear()
                    html = self.html(url)
                    self.assertIn('<p class="bf-banner__eyebrow">Boxing Day sales 2026</p>', html)
                    self.assertIn('class="bf-banner__title">Real Boxing Day deals. Not inflated discounts.</h2>', html)
                    self.assertIn("Every deal is 10% or more under its own 30-day average at a UK shop. On now until "
                                  "New Year&#x27;s Day, 1 January.", html)
                    self.assertIn(f'<a class="button bf-banner__button" href="{link}">', html)
                    self.assertNotIn("Black Friday 2026", html)
        self.assertIn("See Pokémon Boxing Day deals", html)
        for day in (date(2026, 12, 24), AFTER):
            with self.subTest(day=day), on(day):
                cache.clear()
                self.assertNotIn("bf-banner", self.html("/"))

    def test_the_deals_page_links_it_plainly_in_the_week_before(self):
        link = '<a href="/boxing-day/">Boxing Day deals</a>'
        with on(WEEK_BEFORE):
            self.assertEqual(black_friday.soon_link(), "/boxing-day/")
            self.assertIn(link, self.html("/deals/"))
        for day in (MIDWEEK, SUMMER):
            with self.subTest(day=day), on(day):
                cache.clear()
                self.assertIsNone(black_friday.soon_link())
                self.assertNotIn(link, self.html("/deals/"))

    def test_the_sitemap_and_the_warm_pages_know_it(self):
        from web import pagecache

        with on(MIDWEEK):
            self.assertEqual(black_friday.sitemap_paths(), ["/black-friday/", "/boxing-day/", "/boxing-day/pokemon/"])
            self.assertEqual(black_friday.published_games(sale=BOXING_DAY), {"pokemon": 3})
            with override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=300):
                self.assertEqual(pagecache.event_paths(), ["/boxing-day/"])
        with on(SUMMER):
            self.assertEqual(black_friday.sitemap_paths(), ["/black-friday/", "/boxing-day/"])


class GiftsTests(TestCase):
    """The Christmas gifts are a gift finder, of no use once Christmas Day has come: they come down, the wrap stays
    for Boxing Day, and the sale's banner has their place."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        cache.set(seasons.KEY, True, None)
        self.request = RequestFactory().get("/")

    def test_the_gifts_show_to_christmas_eve_and_the_theme_to_boxing_day(self):
        for day, theme, gifts in ((date(2026, 11, 30), None, False), (date(2026, 12, 1), "christmas", True),
                                  (date(2026, 12, 24), "christmas", True),
                                  (date(2026, 12, 25), "christmas", False), (date(2026, 12, 26), "christmas", False),
                                  (date(2026, 12, 27), None, False)):
            with self.subTest(day=day):
                found = seasons.current(day)
                self.assertEqual(found.key if found else None, theme)
                self.assertEqual(seasons.gifts_showing(self.request, day), gifts)

    def test_the_pages_take_the_gifts_down_on_christmas_day(self):
        from catalogue.testing import make_game

        game = make_game(name="Pokémon", slug="pokemon")
        for day, shown in ((date(2026, 12, 24), True), (date(2026, 12, 25), False)):
            with self.subTest(day=day), mock.patch("web.seasons.timezone.localdate", return_value=day):
                for url in ("/", game.get_absolute_url()):
                    html = self.client.get(url).content.decode()
                    self.assertEqual('id="gifts-title"' in html, shown, url)
                    self.assertIn('data-season="christmas"', html)       # the wrap and the hat stay

    def test_staff_previewing_christmas_see_the_gifts_on_any_day(self):
        from django.contrib.auth import get_user_model

        staff = get_user_model().objects.create_user("owner", password="pw", is_staff=True)
        request = RequestFactory().get("/", {"theme": "christmas"})
        request.user = staff
        self.assertTrue(seasons.gifts_showing(request, SUMMER))
        request = RequestFactory().get("/", {"theme": "halloween"})
        request.user = staff
        self.assertFalse(seasons.gifts_showing(request, date(2026, 12, 10)))
