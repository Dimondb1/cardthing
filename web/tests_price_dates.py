"""The Price check and the price history name the same days. A review, 13 Nov 2026: "The page gives two different
dates for the £99.99 low: 12 Nov in the price check and 13 Nov in the price history. The chart also starts on 16 Aug,
while the text says the record began on 20 Oct"."""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from catalogue.models import DailyLowestPrice
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

from .charts import price_chart


class ChartStartTests(TestCase):
    def test_the_chart_starts_on_the_first_day_recorded_not_the_windows(self):
        today = date(2026, 11, 13)
        points = [(date(2026, 10, 20), Decimal("110.00")), (date(2026, 11, 1), Decimal("105.00")),
                  (today, Decimal("99.99"))]
        chart = price_chart(points, 90, today)
        self.assertEqual((chart["start"], chart["end"]), (date(2026, 10, 20), today))
        # The first point sits at the left edge.
        self.assertTrue(chart["path"].startswith("M0.0,"))

    def test_a_record_longer_than_the_window_starts_at_the_window(self):
        today = date(2026, 11, 13)
        points = [(today - timedelta(days=200), Decimal("110.00")), (today, Decimal("99.99"))]
        self.assertEqual(price_chart(points, 90, today)["start"], today - timedelta(days=89))


class LowestDateTests(TestCase):
    def test_today_at_the_lowest_is_named_by_both(self):
        today = timezone.localdate()
        box = make_product(make_set(make_game()), name="Surging Sparks Booster Box", slug="surging-box")
        make_listing(box, make_retailer("Harbour Games"), price="99.99", delivery="0.00")
        make_listing(box, make_retailer("Kestrel Cards"), price="120.00", delivery="0.00")
        for back in range(1, 21):
            DailyLowestPrice.objects.create(product=box, date=today - timedelta(days=back),
                                            price=Decimal("99.99") if back == 1 else Decimal("110.00"))
        DailyLowestPrice.objects.create(product=box, date=today, price=Decimal("99.99"))
        page = self.client.get(box.get_absolute_url())
        fair = page.context["fair"]
        self.assertEqual((fair.low, fair.low_date), (Decimal("99.99"), today))
        self.assertEqual(page.context["chart"]["low_date"], today)


class ChartReadingTests(TestCase):
    """A test of the site, 15 Dec 2026: "Price history no range controls, tooltip, axis dates, data table. Add
    30/90/all, hover values, keyboard alternative." """

    def test_the_chart_gives_the_days_the_price_changed_and_a_middle_date(self):
        today = date(2026, 12, 15)
        points = [(today - timedelta(days=back), Decimal("110.00")) for back in range(40, 20, -1)]
        points += [(today - timedelta(days=back), Decimal("99.99")) for back in range(20, 10, -1)]
        points += [(today - timedelta(days=back), Decimal("105.00")) for back in range(5, -1, -1)]   # five days unsold
        chart = price_chart(points, 90, today)
        self.assertEqual(chart["changes"], [
            (today - timedelta(days=40), Decimal("110.00")), (today - timedelta(days=20), Decimal("99.99")),
            (today - timedelta(days=10), None), (today - timedelta(days=5), Decimal("105.00")),
        ])
        self.assertEqual(chart["steps_json"], '[[0,"£110.00"],[20,"£99.99"],[30,null],[35,"£105.00"]]')
        self.assertEqual((chart["middle"], chart["span_days"]), (today - timedelta(days=20), 40))
        # A short record has no room for a third date; a record that stopped says so.
        short = price_chart(points[-4:-2], 90, today)
        self.assertIsNone(short["middle"])
        self.assertEqual(short["changes"][-1], (today - timedelta(days=1), None))
        # Yesterday's price with today's not recorded yet is not a day without one.
        self.assertEqual(len(price_chart(points[:-1], 90, today)["changes"]), 4)

    def test_a_thin_record_says_how_many_days_it_rests_on(self):
        """A live check (16 Dec 2026): "Price history sparse sample, chart gap. Data sparsity label if few
        points"."""
        today = date(2026, 12, 16)
        # Five days, today's not in yet: five of five days.
        short = price_chart([(today - timedelta(days=back), Decimal("99.99")) for back in range(5, 0, -1)], 90, today)
        self.assertTrue(short["sparse"])
        self.assertEqual((short["recorded_days"], short["shown_days"]), (5, 5))
        # Forty days with twenty missing: a gap that big is said too.
        gappy = [(today - timedelta(days=back), Decimal("99.99")) for back in range(40, 0, -2)]
        chart = price_chart(gappy, 90, today)
        self.assertTrue(chart["sparse"])
        self.assertEqual((chart["recorded_days"], chart["shown_days"]), (20, 40))
        # Thirty days with one missing is not.
        full = [(today - timedelta(days=back), Decimal("99.99")) for back in range(30, -1, -1) if back != 12]
        self.assertFalse(price_chart(full, 90, today)["sparse"])

    def test_a_thin_record_is_labelled_on_the_page(self):
        today = timezone.localdate()
        box = make_product(make_set(make_game()), name="Surging Sparks Booster Box", slug="surging-box")
        make_listing(box, make_retailer("Harbour Games"), price="99.99", delivery="0.00")
        for back in (1, 2, 3, 6):
            DailyLowestPrice.objects.create(product=box, date=today - timedelta(days=back), price=Decimal("99.99"))
        self.assertContains(self.client.get(box.get_absolute_url()), "Prices recorded on 4 of these 6 days.")

    def test_the_page_offers_three_spans_a_table_and_the_readout_without_script(self):
        today = timezone.localdate()
        box = make_product(make_set(make_game()), name="Surging Sparks Booster Box", slug="surging-box")
        make_listing(box, make_retailer("Harbour Games"), price="99.99", delivery="0.00")
        for back in range(1, 61):
            DailyLowestPrice.objects.create(product=box, date=today - timedelta(days=back),
                                            price=Decimal("120.00") if back > 40 else Decimal("99.99"))
        url = box.get_absolute_url()
        html = self.client.get(url).content.decode()
        self.assertIn("Cheapest delivered price each day for the last 90 days.", html)
        self.assertIn(f'<a class="chip" href="{url}?history=30#history-title" rel="nofollow">30 days</a>', html)
        self.assertIn(f'<a class="chip" href="{url}#history-title" rel="nofollow" aria-current="true">90 days</a>', html)
        self.assertIn(f'<a class="chip" href="{url}?history=all#history-title" rel="nofollow">All</a>', html)
        self.assertIn("Show these prices as a table", html)
        table = html[html.index('<details class="chart__table">'):html.index("</details>", html.index('<details class="chart__table">'))]
        self.assertEqual(table.count("<tr>"), 3)   # the heading, the day it began and the day it fell
        self.assertIn("£120.00", table)
        self.assertIn('data-chart="[[0,&quot;£120.00&quot;],[20,&quot;£99.99&quot;]]"', html)
        self.assertIn("data-chart-tip", html)
        month = self.client.get(url, {"history": "30"}).content.decode()
        self.assertIn("for the last 30 days.", month)
        self.assertIn(f'href="{url}?history=30#history-title" rel="nofollow" aria-current="true">30 days</a>', month)
        self.assertNotIn("£120.00", month[month.index('<details class="chart__table">'):])
        every = self.client.get(url, {"history": "all"}).content.decode()
        self.assertIn("since our record of it began.", every)
        self.assertEqual(self.client.get(url, {"history": "nonsense"}).status_code, 200)
        self.assertIn(f'<link rel="canonical" href="http://testserver{url}">', month)
