"""The daily stock record (catalogue/stock_record.py) and the UK Sealed Fair-Price Index's figures
(catalogue/price_index.py). The owner's growth brief, 14 Dec 2026, choosing UK shops only."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from catalogue import price_index, stock_record
from catalogue.models import DailyStock, FairPriceReport, IndexProduct, Listing, Product, Restock, Retailer
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

BOX, ETB, PACK = Product.Type.BOOSTER_BOX, Product.Type.ELITE_TRAINER_BOX, Product.Type.BOOSTER_PACK
OUT, PRE = Listing.Availability.OUT_OF_STOCK, Listing.Availability.PREORDER
DEC = date(2026, 12, 1)


def at(day, hour=12):
    return timezone.make_aware(datetime(day.year, day.month, day.day, hour))


class IndexCase(TestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.addCleanup(cache.clear)   # a report published here leaves no footer link to the next test
        self.game = make_game()
        self.set = make_set(self.game)
        self.shops = [make_retailer(f"Shop {n}") for n in range(4)]
        self.ebay = make_retailer("eBay", source_type=Retailer.Source.EBAY)

    def product(self, name, kind=ETB, rrp="49.99", **fields):
        slug = name.lower().replace(" ", "-")
        return make_product(self.set, name=name, slug=slug, product_type=kind, rrp=Decimal(rrp) if rrp else None,
                            **fields)

    def days(self, product, start, figures):
        """DailyStock rows from ``start``: each (shops in stock, cheapest) a day."""
        for n, (stocked, cheapest) in enumerate(figures):
            DailyStock.objects.create(product=product, date=start + timedelta(days=n), in_stock_shops=stocked,
                                      cheapest=Decimal(cheapest) if cheapest else None, samples=1)


class StockRecordTests(IndexCase):
    def test_each_hour_keeps_the_most_shops_and_the_lowest_price_and_leaves_marketplaces_out(self):
        etb = self.product("Delta ETB")
        make_listing(etb, self.shops[0], price="55.00")
        make_listing(etb, self.shops[1], price="60.00", availability=PRE)
        make_listing(etb, self.shops[2], price="20.00", availability=OUT)
        make_listing(etb, self.ebay, price="30.00")   # a marketplace: never counted
        today = timezone.localdate()
        self.assertEqual(stock_record.sample(today), (1, 0))
        row = DailyStock.objects.get(product=etb, date=today)
        self.assertEqual((row.in_stock_shops, row.preorder_shops, row.cheapest, row.samples), (1, 1, Decimal("55.00"), 1))
        # Later the same day: a second shop has it cheaper, then the first sells out. The day keeps the best of both.
        make_listing(etb, self.shops[3], price="52.00")
        stock_record.sample(today)
        Listing.objects.filter(retailer__in=self.shops[:1] + self.shops[3:]).update(availability=OUT)
        self.assertEqual(stock_record.sample(today), (0, 1))
        row.refresh_from_db()
        self.assertEqual((row.in_stock_shops, row.cheapest, row.samples), (2, Decimal("52.00"), 3))
        self.assertEqual(stock_record.started(), today)

    def test_a_product_no_uk_shop_lists_now_has_no_row(self):
        etb = self.product("Delta ETB")
        make_listing(etb, self.ebay, price="30.00")
        self.assertEqual(stock_record.sample(), (0, 0))


class BasketTests(IndexCase):
    def listed(self, product, shops=3, price="50.00"):
        for shop in self.shops[:shops]:
            make_listing(product, shop, price=price)
        return product

    def test_the_rule_chooses_widely_listed_english_products_with_an_rrp(self):
        chosen = [self.listed(self.product(f"Box {n}", kind=BOX, rrp="150.00"), shops=3 + n % 2) for n in range(4)]
        self.listed(self.product("Japanese Box", kind=BOX, language="ja"))           # not English
        self.listed(self.product("No RRP Box", kind=BOX, rrp=None))                  # no RRP
        self.listed(self.product("Rare Box", kind=BOX), shops=2)                     # too few shops
        self.listed(self.product("A Tin", kind=Product.Type.TIN))                    # not a kind the basket holds
        picked = price_index.basket_by_rule()
        self.assertEqual(sorted(p.pk for p in picked), sorted(p.pk for p in chosen))
        self.assertEqual(picked[0].name, "Box 1")   # the most listed first
        # A game needs GAME_LEAST products to join.
        other = make_game("Lorcana", slug="lorcana")
        lorcana = make_set(other, name="First Chapter", slug="first-chapter", code="TFC")
        for n in range(price_index.GAME_LEAST - 1):
            self.listed(make_product(lorcana, name=f"Lorcana Box {n}", slug=f"lorcana-box-{n}", product_type=BOX,
                                     rrp=Decimal("100")))
        self.assertEqual(len(price_index.basket_by_rule()), 4)

    def test_it_is_chosen_once_and_kept(self):
        for n in range(4):
            self.listed(self.product(f"Box {n}", kind=BOX))
        self.assertEqual(len(price_index.choose_basket()), 4)
        self.assertTrue(all(entry.by_rule for entry in IndexProduct.objects.all()))
        self.listed(self.product("Box 9", kind=BOX), shops=4)
        self.assertEqual(price_index.choose_basket(), [])   # fixed: a new product does not join by itself
        self.assertEqual(IndexProduct.objects.count(), 4)

    def test_a_merge_carries_its_place_to_the_kept_product(self):
        from catalogue.management.commands.merge_duplicates import carry_index

        old, kept = self.product("Old ETB"), self.product("Kept ETB")
        IndexProduct.objects.create(product=old)
        self.days(old, DEC, [(1, "50.00")])
        self.assertTrue(carry_index(kept, old))
        self.assertTrue(IndexProduct.objects.filter(product=kept).exists())
        self.assertEqual(DailyStock.objects.get(date=DEC).product, kept)


class MonthCase(IndexCase):
    """Four products in the basket with six days of December each, a restock and today's prices: no tests of its own,
    so the pages' tests (web/tests_reports.py) can share it."""

    def setUp(self):
        super().setUp()
        self.etb = self.product("Delta ETB", rrp="50.00")
        self.box = self.product("Delta Box", kind=BOX, rrp="150.00")
        self.pack = self.product("Delta Pack", kind=PACK, rrp="5.00")
        self.gone = self.product("Gone ETB", rrp="50.00")
        for product in (self.etb, self.box, self.pack, self.gone):
            IndexProduct.objects.create(product=product, joined=DEC)
        self.days(self.etb, DEC, [(2, "45.00"), (1, "50.00"), (1, "60.00"), (0, None), (0, None), (1, "48.00")])
        self.days(self.box, DEC, [(1, "180.00"), (1, "180.00"), (2, "165.00"), (2, "165.00"), (1, "160.00"),
                                  (1, "160.00")])
        self.days(self.pack, DEC, [(3, "4.50")] * 6)
        self.days(self.gone, DEC, [(0, None)] * 6)
        Restock.objects.create(product=self.etb, retailer=self.shops[0], at=at(DEC + timedelta(days=5)),
                               price=Decimal("48.00"), out_since=at(DEC + timedelta(days=3)))
        for product, price in ((self.etb, "49.00"), (self.box, "158.00"), (self.pack, "4.40")):
            make_listing(product, self.shops[1], price=price)
        self.now = at(date(2027, 1, 1), 6)


class MonthTests(MonthCase):
    def test_the_figures_come_from_the_record_and_a_product_never_in_stock_has_none(self):
        facts = price_index.gather(DEC, self.now)
        rows = {row["name"]: row for row in facts["rows"]}
        etb = rows["Delta ETB"]
        self.assertEqual((etb["days"], etb["in_stock_days"], etb["typical"], etb["fair_days"]), (6, 4, "49.00", 3))
        self.assertEqual((etb["low"], etb["high"], etb["of_rrp"]), ("45.00", "60.00", "98.0"))
        self.assertEqual((etb["sold_out_spells"], etb["sold_out_days"], etb["came_back"]), (1, 2, 1))
        self.assertEqual(etb["restocks"], 1)
        self.assertEqual(rows["Delta Box"]["of_rrp"], "110.0")   # median 165.00 of 150.00
        self.assertEqual(rows["Delta Pack"]["of_rrp"], "90.0")
        self.assertIsNone(rows["Gone ETB"]["typical"])            # never in stock: no price, never one made up
        top = facts["headline"]
        self.assertEqual((top["products"], top["priced"], top["index"]), (4, 3, "98.0"))
        # Days in stock at or below RRP: 3 + 0 + 6 + 0 of 24.
        self.assertEqual((top["fair"], top["stock"]), ("37.5", "66.7"))
        self.assertEqual(facts["sold_out"], {"products": 1, "came_back": 1, "days_back": "2.0"})
        self.assertEqual(facts["restocks"], {"count": 1, "days_gone": "2.0"})
        self.assertEqual((facts["from"], facts["to"], facts["shops"]), ("2026-12-01", "2026-12-06", 1))
        self.assertIsNone(facts["before"])
        cheapest = {item["kind"]: (item["name"], item["price"], item["of_rrp"]) for item in facts["cheapest"]}
        self.assertEqual(cheapest[ETB], ("Delta ETB", "49.00", "98.0"))
        self.assertEqual(cheapest[BOX], ("Delta Box", "158.00", "105.3"))
        self.assertEqual(cheapest[PACK], ("Delta Pack", "4.40", "88.0"))

    def test_a_month_is_published_once_it_is_over_and_then_kept_as_it_was(self):
        report, made = price_index.publish(DEC, at(date(2026, 12, 31), 23))
        self.assertEqual((report, made), (None, False))   # not over yet
        report, made = price_index.publish(DEC, self.now)
        self.assertTrue(made)
        self.assertEqual(report.month, DEC)
        DailyStock.objects.all().delete()   # put right later: the published month does not change
        again, made = price_index.publish(DEC, self.now + timedelta(days=1))
        self.assertEqual((again.pk, made), (report.pk, False))
        self.assertEqual(again.facts["headline"]["index"], "98.0")
        self.assertTrue(price_index.live())

    def test_the_next_month_says_how_it_moved_and_which_products_rose_and_fell(self):
        price_index.publish(DEC, self.now)
        jan = date(2027, 1, 1)
        self.days(self.etb, jan, [(1, "55.00")] * 3)
        self.days(self.box, jan, [(1, "150.00")] * 3)
        self.days(self.pack, jan, [(1, "4.50")] * 3)
        facts = price_index.gather(jan, at(date(2027, 2, 1), 6))
        self.assertEqual(facts["before"]["month"], "2026-12-01")
        self.assertEqual(facts["change"]["index"], "2.0")   # 100.0 against 98.0
        self.assertEqual([(move["name"], move["was"], move["now"], move["change"]) for move in facts["rises"]],
                         [("Delta ETB", "49.00", "55.00", "12.2")])
        self.assertEqual([(move["name"], move["change"]) for move in facts["falls"]], [("Delta Box", "-9.1")])

    def test_a_product_that_left_the_basket_before_the_month_is_not_in_it(self):
        IndexProduct.objects.filter(product=self.pack).update(left=DEC)
        names = {row["name"] for row in price_index.gather(DEC, self.now)["rows"]}
        self.assertNotIn("Delta Pack", names)
        IndexProduct.objects.filter(product=self.pack).update(left=DEC + timedelta(days=3))
        self.assertIn("Delta Pack", {row["name"] for row in price_index.gather(DEC, self.now)["rows"]})

    def test_the_csv_has_a_row_a_product(self):
        facts = price_index.gather(DEC, self.now)
        rows = list(price_index.csv_rows(facts, "https://ripraptor.com"))
        self.assertEqual(len(rows), 4)
        etb = next(row for row in rows if row[2] == "Delta ETB")
        self.assertEqual(dict(zip(price_index.CSV_COLUMNS, etb)), {
            "month": "2026-12", "game": "Pokémon", "product": "Delta ETB", "kind": "Elite Trainer Box",
            "set": "Prismatic Evolutions", "rrp_gbp": "50.00", "days_recorded": 6, "days_in_stock": 4,
            "days_in_stock_at_or_below_rrp": 3, "median_cheapest_in_stock_gbp": "49.00", "percent_of_rrp": "98.0",
            "lowest_gbp": "45.00", "highest_gbp": "60.00", "days_sold_out_everywhere": 2, "restocks_at_uk_shops": 1,
            "url": "https://ripraptor.com" + self.etb.get_absolute_url(), "rrp_from": "entered by RipRaptor",
            "uk_shops_giving_that_rrp": "", "rrp_source": "", "days_with_a_price_before_delivery": 0,
            "median_cheapest_in_stock_before_delivery_gbp": "", "percent_of_rrp_before_delivery": ""})

    def test_the_morning_command_chooses_the_basket_and_publishes_last_month(self):
        out = StringIO()
        with mock.patch("django.utils.timezone.now", return_value=self.now):
            call_command("fair_price_index", stdout=out)
        self.assertIn("Kept the Fair-Price Index for December 2026: 98.0% of RRP", out.getvalue())
        self.assertIn("No Fair-Price Index for January 2027 so far: the basket has no day of stock in it yet.",
                      out.getvalue())
        self.assertTrue(FairPriceReport.objects.filter(month=DEC).exists())
        out = StringIO()
        call_command("fair_price_index", "--show", "2026-12", stdout=out)
        self.assertIn("2026-12: 4 products, 3 priced", out.getvalue())


class MethodTwoTests(MonthCase):
    """The Geek Native brief, 21 Dec 2026: "Assess a supplementary price-only metric excluding postage. Do not silently
    change historical calculations. Any methodological changes must be documented and versioned." """

    def item_prices(self, product, prices):
        for row, price in zip(DailyStock.objects.filter(product=product).order_by("date"), prices):
            DailyStock.objects.filter(pk=row.pk).update(cheapest_item=Decimal(price))

    def test_the_index_is_the_same_with_and_without_the_price_before_delivery(self):
        before = price_index.gather(DEC, self.now)
        self.assertEqual(before["price_only"], {"index": None, "priced": 0, "from": None})
        self.days(self.pack, DEC + timedelta(days=6), [(3, "4.50")] * 4)
        plain = price_index.gather(DEC, self.now)
        self.item_prices(self.pack, ["0.90"] * 10)
        found = price_index.gather(DEC, self.now)
        self.assertEqual(found["headline"], plain["headline"])
        self.assertEqual(found["method"], price_index.METHOD)
        # Delivered it is 90% of its RRP, before delivery 18%: a pack is where postage tells.
        self.assertEqual(found["price_only"], {"index": "18.0", "priced": 1, "from": "2026-12-01"})
        pack = next(row for row in found["rows"] if row["name"] == "Delta Pack")
        self.assertEqual((pack["of_rrp"], pack["item_typical"], pack["item_of_rrp"]), ("90.0", "0.90", "18.0"))

    def test_a_product_with_too_few_days_of_it_has_no_price_before_delivery(self):
        self.item_prices(self.pack, ["0.90"] * 6)            # ITEM_LEAST_DAYS is seven
        found = price_index.gather(DEC, self.now)
        self.assertEqual(found["price_only"], {"index": None, "priced": 0, "from": "2026-12-01"})

    def test_the_record_keeps_the_cheapest_shelf_price_even_where_delivery_is_not_known(self):
        tin = self.product("Delta Tin")
        make_listing(tin, self.shops[0], price="20.00", delivery="4.00")
        make_listing(tin, self.shops[1], price="18.00", delivery_known=False)
        make_listing(tin, self.ebay, price="5.00")           # a marketplace: never counted
        make_listing(tin, self.shops[2], price="1.00", sanity=Listing.Sanity.EXCLUDED)   # cannot be right: left out
        today = timezone.localdate()
        stock_record.sample(today)
        row = DailyStock.objects.get(product=tin, date=today)
        # Two shops have it in stock; the one whose charge is not known gives no delivered price, only a shelf price.
        self.assertEqual((row.in_stock_shops, row.cheapest, row.cheapest_item), (2, Decimal("24.00"), Decimal("18.00")))

    def test_each_rrp_says_where_it_is_from(self):
        cases = [({"rrp": Decimal("5"), "rrp_note": "Price list"}, ("owner", None, "Price list")),
                 ({"rrp": None, "shop_rrp": Decimal("5"), "shop_rrp_shops": 4}, ("shops", 4, "")),
                 ({"rrp": None, "found_rrp": Decimal("5"), "found_rrp_source": "Pokémon",
                   "found_rrp_url": "https://www.pokemon.com/uk/x"}, ("publisher", None, "Pokémon")),
                 ({"rrp": None, "found_rrp": Decimal("5"), "found_rrp_source": "Harbour Games",
                   "found_rrp_url": "https://notpokemon.com/x"}, ("shop", None, "Harbour Games")),
                 ({"rrp": None}, ("", None, ""))]
        for fields, expected in cases:
            found = price_index.rrp_from(Product(**fields))
            self.assertEqual((found["rrp_from"], found["rrp_shops"], found["rrp_note"]), expected)

    def test_a_kept_month_is_never_worked_out_again_by_a_newer_method(self):
        report, _made = price_index.publish(DEC, self.now)
        kept = dict(report.facts)
        self.item_prices(self.pack, ["0.90"] * 6)
        with mock.patch.object(price_index, "METHOD", 3):
            price_index.publish(DEC, self.now + timedelta(days=2))
        report.refresh_from_db()
        self.assertEqual(report.facts, kept)


class SoFarTests(MonthCase):
    """The owner, 14 Dec 2026: "a December-so-far report published now, clearly dated, would be far more useful" than
    nothing public until 1 January."""

    def test_the_month_so_far_is_published_brought_up_to_date_each_morning_then_kept(self):
        report, made = price_index.publish_so_far(at(date(2026, 12, 6), 7))
        self.assertTrue(made)
        self.assertTrue(report.so_far)
        self.assertEqual((report.month, report.facts["to"]), (DEC, "2026-12-06"))
        self.assertTrue(price_index.live())
        self.assertEqual(str(report), "Fair-Price Index December 2026 so far")
        self.days(self.etb, DEC + timedelta(days=6), [(1, "40.00")])
        again, made = price_index.publish_so_far(at(date(2026, 12, 7), 7))
        self.assertEqual((again.pk, made, again.facts["to"]), (report.pk, False, "2026-12-07"))
        self.assertEqual(again.published_at, at(date(2026, 12, 6), 7))   # first published then; its figures newer
        self.assertEqual(again.figures_at, at(date(2026, 12, 7), 7))
        self.assertEqual(price_index.publish(DEC, at(date(2026, 12, 31), 23)), (None, False))   # not over yet
        kept, made = price_index.publish(DEC, self.now)
        self.assertEqual((kept.pk, made, kept.so_far, kept.published_at), (report.pk, True, False, self.now))
        DailyStock.objects.all().delete()   # put right later: the kept month does not change
        self.assertEqual(price_index.publish(DEC, self.now + timedelta(days=1)), (kept, False))
        self.assertEqual(price_index.publish_so_far(at(date(2026, 12, 31), 23))[0].facts["to"], "2026-12-07")

    def test_nothing_so_far_until_the_basket_has_a_day_of_stock(self):
        DailyStock.objects.all().delete()
        self.assertEqual(price_index.publish_so_far(at(date(2026, 12, 6), 7)), (None, False))
        self.assertFalse(FairPriceReport.objects.exists())
        self.assertFalse(price_index.live())


class BackSeriesTests(MonthCase):
    """The owner, 14 Dec 2026: "we've been tracking prices for more than a month now. Why are you only saying 1
    month?" The daily lowest price record gives the price figure for every month before the stock record."""

    def lows(self, product, start, days, price):
        from catalogue.models import DailyLowestPrice

        for n in range(days):
            DailyLowestPrice.objects.create(product=product, date=start + timedelta(days=n), price=Decimal(price))

    def setUp(self):
        super().setUp()
        nov = date(2026, 11, 1)
        self.lows(self.etb, nov, 7, "52.00")     # 104.0% of 50.00
        self.lows(self.box, nov, 7, "140.00")    # 93.3% of 150.00
        self.lows(self.pack, nov, 6, "4.00")     # too few days to count
        self.lows(self.etb, DEC, 8, "48.00")     # 96.0%
        self.lows(self.box, DEC, 8, "160.00")    # 106.7%

    def test_every_month_of_the_record_for_the_same_basket(self):
        back = price_index.gather(DEC, self.now)["back"]
        self.assertEqual(back["started"], "2026-11-01")
        self.assertEqual(back["months"], [{"month": "2026-11-01", "index": "98.7", "priced": 2},
                                          {"month": "2026-12-01", "index": "101.4", "priced": 2}])
        self.assertEqual({(row["month"], row["name"], row["days"], row["of_rrp"]) for row in back["rows"]},
                         {("2026-11", "Delta ETB", 7, "104.0"), ("2026-11", "Delta Box", 7, "93.3"),
                          ("2026-12", "Delta ETB", 8, "96.0"), ("2026-12", "Delta Box", 8, "106.7")})
        rows = list(price_index.back_rows(price_index.gather(DEC, self.now), "https://ripraptor.com"))
        self.assertEqual(len(rows), 4)
        self.assertEqual(len(rows[0]), len(price_index.BACK_COLUMNS))
