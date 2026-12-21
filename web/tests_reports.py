"""The reports' pages (web/reports.py): the UK Sealed Fair-Price Index, its months and their CSV. The owner's growth
brief, 14 Dec 2026: "one archived page per month", a CSV, a methodology and a "Cite this report" box, in the sitemap,
with clean titles and the headline figure in the description."""

import csv
import io
import json
import re
from datetime import date

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings

from catalogue import price_index
from catalogue import tests_price_index as base
from catalogue.models import FairPriceReport, IndexProduct

DEC, at = base.DEC, base.at

MONTH = "/reports/sealed-fair-price-index/2026-12/"


class ReportPageTests(base.MonthCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

    def staff(self):
        user = get_user_model().objects.create_user("owner", password="pw", is_staff=True)
        self.client.force_login(user)

    def test_nothing_is_public_before_the_first_report(self):
        for url in ("/reports/", "/reports/sealed-fair-price-index/", MONTH, MONTH + "data.csv"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotIn("/reports/", self.client.get("/").content.decode())
        self.assertNotIn("/reports/", self.client.get("/sitemap-reports.xml").content.decode())

    @override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
    def test_staff_see_the_month_so_far_as_a_draft_never_indexed_or_kept(self):
        self.staff()
        response = self.client.get(f"/reports/sealed-fair-price-index/{date.today():%Y-%m}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["X-Robots-Tag"], "noindex")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertIn("Draft, seen only by staff", response.content.decode())
        self.assertEqual(self.client.get("/reports/sealed-fair-price-index/").status_code, 200)
        self.client.logout()
        self.assertEqual(self.client.get(f"/reports/sealed-fair-price-index/{date.today():%Y-%m}/").status_code, 404)

    def test_a_published_month_has_its_figures_title_data_and_citation(self):
        price_index.publish(DEC, self.now)
        response = self.client.get(MONTH)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("<title>UK Sealed Fair-Price Index, December 2026 | RipRaptor</title>", html)
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn('<h1 class="page-title">UK Sealed Fair-Price Index, December 2026</h1>', html)
        self.assertIn(f'<link rel="canonical" href="http://testserver{MONTH}">', html)
        description = re.search(r'<meta name="description" content="([^"]+)"', html).group(1)
        self.assertIn("98% of their RRP", description)   # the headline figure
        self.assertNotIn("noindex", html)
        # Every product of the basket, linked; the figures; the CSV; how it is worked out; the citation.
        for product in (self.etb, self.box, self.pack, self.gone):
            self.assertIn(f'href="{product.get_absolute_url()}"', html)
        self.assertIn("37.5%", html)
        self.assertIn("This is the first report", html)
        self.assertIn(f'href="{MONTH}data.csv"', html)
        self.assertIn("How the index is worked out", html)
        self.assertIn("RipRaptor (2027). UK Sealed Fair-Price Index, December 2026. http://testserver" + MONTH, html)
        data = [json.loads(block) for block in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>',
                                                          html, re.S)]
        kinds = {item["@type"] for found in data for item in (found if isinstance(found, list) else [found])}
        self.assertTrue({"Article", "Dataset", "BreadcrumbList"} <= kinds)
        dataset = next(item for found in data for item in (found if isinstance(found, list) else [found])
                       if item["@type"] == "Dataset")
        self.assertEqual(dataset["temporalCoverage"], "2026-12-01/2026-12-31")
        self.assertEqual(dataset["distribution"][0]["contentUrl"], f"http://testserver{MONTH}data.csv")

    def test_a_month_whose_records_began_late_says_how_many_days_it_rests_on(self):
        # A test of the site, 15 Dec 2026: "December index based on 14 to 15 Dec presented as December so far with
        # percent of days from two days. Label sample days clearly."
        from django.test import RequestFactory

        from web import reports

        request = RequestFactory().get(MONTH)
        late = {"from": "2026-12-14", "to": "2026-12-15", "days": 2}
        self.assertEqual(reports.sample_days(request, late, DEC), "2 days")
        # A report kept before the days were counted is counted from its first and last day.
        self.assertEqual(reports.sample_days(request, {"from": "2026-12-14", "to": "2026-12-16"}, DEC), "3 days")
        # Records from the month's first day are the whole month so far: nothing more to say.
        self.assertEqual(reports.sample_days(request, {"from": "2026-12-01", "to": "2026-12-15", "days": 15}, DEC), "")
        self.assertEqual(reports.sample_days(request, {}, DEC), "")
        price_index.publish_so_far(at(date(2026, 12, 6), 7))
        html = self.client.get(MONTH).content.decode()
        self.assertNotIn("not the whole month", html)   # this month's records start on its first day
        self.assertIn("Each is the lowest price of its kind, not the furthest under its RRP", html)

    @override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
    def test_the_month_so_far_is_public_named_dated_and_cited_with_its_date(self):
        price_index.publish_so_far(at(date(2026, 12, 6), 7))
        response = self.client.get(MONTH)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("X-Robots-Tag", response)
        html = response.content.decode()
        self.assertNotIn("noindex", html)
        self.assertIn("<title>UK Sealed Fair-Price Index, December 2026 so far | RipRaptor</title>", html)
        self.assertIn('<h1 class="page-title">UK Sealed Fair-Price Index, December 2026 so far</h1>', html)
        self.assertIn("This month is not over. These figures run to 6 December 2026 and are worked out again each "
                      "morning; from 1 January 2027 the whole month is kept as it is.", html)
        self.assertIn("In December 2026 so far, popular sealed products cost 98% of their RRP", html)
        self.assertIn("RipRaptor (2026). UK Sealed Fair-Price Index, December 2026 so far, figures to 6 December 2026. "
                      "http://testserver" + MONTH, html)
        data = [json.loads(block) for block in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>',
                                                          html, re.S)]
        dataset = next(item for found in data for item in (found if isinstance(found, list) else [found])
                       if item["@type"] == "Dataset")
        self.assertEqual(dataset["temporalCoverage"], "2026-12-01/2026-12-06")
        csv_response = self.client.get(MONTH + "data.csv")
        self.assertIn('filename="ripraptor-fair-price-index-2026-12-so-far-to-2026-12-06.csv"',
                      csv_response["Content-Disposition"])
        self.assertIn(f'<a href="{MONTH}">December 2026 so far</a>',
                      self.client.get("/reports/sealed-fair-price-index/").content.decode())
        self.assertIn("Latest: December 2026 so far", self.client.get("/reports/").content.decode())
        self.assertIn('<a href="/reports/">Fair-Price Index</a>', self.client.get("/").content.decode())
        self.assertIn(f"<loc>http://testserver{MONTH}</loc>",
                      self.client.get("/sitemap-reports.xml").content.decode())
        price_index.publish(DEC, self.now)   # the month is over: kept, and named as a whole month
        html = self.client.get(MONTH).content.decode()
        self.assertIn('<h1 class="page-title">UK Sealed Fair-Price Index, December 2026</h1>', html)
        self.assertNotIn("This month is not over", html)
        self.assertIn("RipRaptor (2027). UK Sealed Fair-Price Index, December 2026. http://testserver" + MONTH, html)

    def test_the_csv_and_the_index_page_and_the_hub(self):
        price_index.publish(DEC, self.now)
        response = self.client.get(MONTH + "data.csv")
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn('filename="ripraptor-fair-price-index-2026-12.csv"', response["Content-Disposition"])
        rows = list(csv.reader(io.StringIO(response.content.decode())))
        self.assertEqual(tuple(rows[0]), price_index.CSV_COLUMNS)
        self.assertEqual(len(rows), 5)
        index = self.client.get("/reports/sealed-fair-price-index/").content.decode()
        self.assertIn(f'<a href="{MONTH}">December 2026</a>', index)
        self.assertIn('<link rel="canonical" href="http://testserver/reports/sealed-fair-price-index/">', index)
        hub = self.client.get("/reports/").content.decode()
        self.assertIn('href="/reports/sealed-fair-price-index/"', hub)
        self.assertIn("Latest: December 2026", hub)

    def test_the_index_figures_themselves_download_one_row_a_month(self):
        """Ben's handover, 14 Dec 2026: "Confirm the CSV holds the index figures themselves, not only the underlying
        price record. Both is fine, labelled clearly"."""
        self.assertEqual(self.client.get("/reports/sealed-fair-price-index/index.csv").status_code, 404)
        price_index.publish(DEC, self.now)
        response = self.client.get("/reports/sealed-fair-price-index/index.csv")
        self.assertIn('filename="ripraptor-fair-price-index-by-month.csv"', response["Content-Disposition"])
        rows = list(csv.reader(io.StringIO(response.content.decode())))
        self.assertEqual(tuple(rows[0]), price_index.INDEX_COLUMNS)
        [december] = rows[1:]
        top = FairPriceReport.objects.get().facts["headline"]
        self.assertEqual(december[0], "2026-12")
        self.assertEqual(december[1], "yes")
        self.assertTrue(december[11].endswith(MONTH))
        self.assertEqual(december[12], str(price_index.METHOD))
        self.assertEqual(december[5], str(top["index"]))
        page = self.client.get(MONTH).content.decode()
        self.assertIn('href="/reports/sealed-fair-price-index/index.csv">Download the index by month (CSV)</a>', page)
        self.assertIn("Download this month&#x27;s products (CSV)", page)
        self.assertIn('href="/reports/sealed-fair-price-index/index.csv"',
                      self.client.get("/reports/sealed-fair-price-index/").content.decode())

    def test_the_page_says_how_it_is_worked_out_what_it_means_and_what_changed(self):
        """The Geek Native brief, 21 Dec 2026: postage and selection bias explained, dated basket changes, why
        marketplaces are left out, where each RRP comes from, and a version for the method."""
        self.box.rrp, self.box.shop_rrp, self.box.shop_rrp_shops = None, "150.00", 7
        self.box.save()
        self.etb.rrp_note = "The publisher's price list, 2026"
        self.etb.save()
        price_index.publish(DEC, self.now)
        html = self.client.get(MONTH).content.decode()
        for words in ("The index is not what people spent, nor the average price in shops.",
                      "packs look dearer against RRP than boxes", "So the basket may lean towards products that are good value",
                      "Amazon and eBay are left out of the index.", "a game needs at least 4 to join",
                      "Whether a shop pays us a commission plays no part.", "its price is not used",
                      "Few publishers give a UK price", "Worked out with version 2 of the method.",
                      '<span class="price-table__set">7 UK shops agree</span>',
                      '<span class="price-table__set">The publisher&#x27;s price list, 2026</span>',
                      '<span class="price-table__set">Entered by RipRaptor</span>'):
            self.assertIn(words, html)
        index = self.client.get("/reports/sealed-fair-price-index/").content.decode()
        for words in ("The basket was chosen on 1 December 2026, with 4 products.",
                      "Nothing has been added or taken out since.", "Version 2 (21 December 2026): the same three figures",
                      "Version 1 (14 December 2026):", "Amazon and eBay are left out of the index."):
            self.assertIn(words, index)
        late = self.product("Late ETB")
        IndexProduct.objects.create(product=late, joined=date(2026, 12, 20), why="A new set.")
        IndexProduct.objects.filter(product=self.pack).update(left=date(2026, 12, 22), why="No longer printed.")
        cache.clear()
        index = self.client.get("/reports/sealed-fair-price-index/").content.decode()
        self.assertLess(index.index("22 December 2026: Delta Pack left. No longer printed."),
                        index.index("20 December 2026: Late ETB joined. A new set."))
        self.assertIn("with 4 products", index)

    def test_a_report_kept_before_the_new_figures_still_shows(self):
        report, _made = price_index.publish(DEC, self.now)
        facts = report.facts
        for name in ("method", "price_only", "rrps"):
            facts.pop(name)
        for row in facts["rows"]:
            for name in ("rrp_from", "rrp_shops", "rrp_note", "rrp_url", "item_days", "item_typical", "item_of_rrp"):
                row.pop(name)
        report.save()
        html = self.client.get(MONTH).content.decode()
        self.assertIn("Worked out with version 1 of the method.", html)
        self.assertNotIn("before delivery, against RRP", html)
        for name in ("data.csv", "price-record.csv"):
            self.assertEqual(self.client.get(MONTH + name).status_code, 200)
        self.assertEqual(self.client.get("/reports/sealed-fair-price-index/index.csv").status_code, 200)

    def test_the_citation_comes_as_a_link_to_paste_and_the_method_names_the_basket(self):
        price_index.publish(DEC, self.now)
        page = self.client.get(MONTH).content.decode()
        snippet = (f'&lt;a href=&quot;http://testserver{MONTH}&quot;&gt;UK Sealed Fair-Price Index, December 2026 '
                   '(RipRaptor)&lt;/a&gt;')
        self.assertIn(f"<code>{snippet}</code>", page)
        self.assertIn(f'data-copy-code="{snippet}"', page)
        self.assertIn("This month&#x27;s basket is the", page)
        self.assertIn('<a href="#rows-title">See every product in the basket</a>', page)

    def test_in_the_sitemap_and_the_footer_and_open_to_search_engines(self):
        price_index.publish(DEC, self.now)
        xml = self.client.get("/sitemap-reports.xml").content.decode()
        for path in ("/reports/", "/reports/sealed-fair-price-index/", MONTH):
            self.assertIn(f"<loc>http://testserver{path}</loc>", xml)
        self.assertIn("/sitemap-reports.xml", self.client.get("/sitemap-index.xml").content.decode())
        self.assertIn('<a href="/reports/">Fair-Price Index</a>', self.client.get("/").content.decode())
        rules = [line.split(":", 1)[1].strip() for line in self.client.get("/robots.txt").content.decode().splitlines()
                 if line.lower().startswith("disallow:")]
        for rule in rules:
            pattern = "^" + re.escape(rule).replace(r"\*", ".*").replace(r"\$", "$")
            self.assertFalse(rule and re.match(pattern, MONTH), rule)

    def test_months_link_to_each_other_and_a_month_says_how_it_moved(self):
        price_index.publish(DEC, self.now)
        jan = date(2027, 1, 1)
        self.days(self.etb, jan, [(1, "55.00")] * 3)
        self.days(self.box, jan, [(1, "150.00")] * 3)
        self.days(self.pack, jan, [(1, "4.50")] * 3)
        price_index.publish(jan, at(date(2027, 2, 1), 6))
        html = self.client.get("/reports/sealed-fair-price-index/2027-01/").content.decode()
        self.assertIn("2 points higher than December 2026", html)
        self.assertIn('class="price-table__up" data-label="Change">Up 12.2%', html)
        self.assertIn('class="price-table__down" data-label="Change">Down 9.1%', html)
        self.assertIn(f'<a href="{MONTH}" rel="prev">Previous: December 2026</a>', html)
        self.assertIn('rel="next">Next: January 2027</a>', self.client.get(MONTH).content.decode())

    def test_an_address_that_is_not_a_month_is_not_found(self):
        price_index.publish(DEC, self.now)
        for bad in ("2026-13", "2026-1", "december", "2026-12-01", "2027-03"):
            with self.subTest(bad=bad):
                self.assertEqual(self.client.get(f"/reports/sealed-fair-price-index/{bad}/").status_code, 404)

    def test_a_renamed_product_keeps_its_link(self):
        price_index.publish(DEC, self.now)
        self.etb.slug = "delta-etb-renamed"
        self.etb.save()
        self.assertIn(f'href="{self.etb.get_absolute_url()}"', self.client.get(MONTH).content.decode())

    def test_the_basket_and_reports_are_in_admin(self):
        admin = get_user_model().objects.create_superuser("boss", "boss@example.com", "pw")
        with override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False):
            self.client.force_login(admin)
            price_index.publish(DEC, self.now)
            self.assertContains(self.client.get("/admin/catalogue/indexproduct/"), "Delta ETB")
            self.assertContains(self.client.get("/admin/catalogue/fairpricereport/"), "December 2026")
            self.assertContains(self.client.get("/admin/"), "Fair-Price Index")
        self.assertEqual(IndexProduct.objects.count(), 4)

    def test_the_pages_keep_the_house_style(self):
        from .tests import CopyStyleTests

        price_index.publish(DEC, self.now)
        for url in ("/reports/", "/reports/sealed-fair-price-index/", MONTH):
            html = self.client.get(url).content.decode()
            text = re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", html, flags=re.S).lower()
            with self.subTest(url=url):
                for phrase in CopyStyleTests.BANNED:
                    self.assertNotIn(phrase, text)
                self.assertNotIn("!", text.replace("ripping packs, not rip-offs!", ""))

    def test_days_and_restocks_read_as_words(self):
        from django.test import RequestFactory

        from .reports import days_words

        request = RequestFactory().get("/")
        self.assertEqual((days_words(request, "1.0"), days_words(request, "2.5"), days_words(request, None)),
                         ("1 day", "2.5 days", ""))
        price_index.publish(DEC, self.now)
        html = self.client.get(MONTH).content.decode()
        self.assertIn("UK shops restocked one of the basket&#x27;s products once this month.", html)
        self.assertIn("gone for 2 days in the middle case", html)


class BackSeriesPageTests(base.BackSeriesTests):
    def test_every_month_since_tracking_began_is_shown_apart_and_downloadable(self):
        cache.clear()
        price_index.publish(DEC, self.now)
        html = self.client.get(MONTH).content.decode()
        self.assertIn("Since tracking began", html)
        self.assertIn("goes back to 1 November 2026. It counts eBay sellers and pre-orders", html)
        self.assertIn("On that record, the basket cost 101.4% of its RRP in December 2026, against 98.7% in "
                      "November 2026.", html)
        self.assertIn(f'href="{MONTH}price-record.csv"', html)
        index = self.client.get("/reports/sealed-fair-price-index/").content.decode()
        self.assertIn("Since tracking began", index)
        self.assertIn(f'href="{MONTH}price-record.csv"', index)
        response = self.client.get(MONTH + "price-record.csv")
        self.assertIn('filename="ripraptor-price-record-to-2026-12.csv"', response["Content-Disposition"])
        rows = list(csv.reader(io.StringIO(response.content.decode())))
        self.assertEqual(tuple(rows[0]), price_index.BACK_COLUMNS)
        self.assertEqual(len(rows), 5)
        cache.clear()

    test_every_month_of_the_record_for_the_same_basket = None
