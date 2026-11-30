"""Price check: today's cheapest delivered price against the product's own daily record (fair_price.py)."""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from . import fair_price
from .models import DailyLowestPrice
from .testing import make_game, make_listing, make_product, make_retailer, make_set


def record(product, prices, today):
    """One DailyLowestPrice a day, the last of ``prices`` yesterday."""
    for back, price in enumerate(reversed(prices), start=1):
        DailyLowestPrice.objects.create(product=product, date=today - timedelta(days=back), price=Decimal(price))


class VerdictTests(TestCase):
    def setUp(self):
        self.today = date(2026, 10, 22)
        self.etb = make_product(make_set(make_game()), slug="pre-etb")

    def test_no_verdict_without_enough_days(self):
        record(self.etb, ["50.00"] * (fair_price.MIN_DAYS - 1), self.today)
        self.assertIsNone(fair_price.verdict(self.etb, Decimal("40.00"), self.today))
        # Today's own row is not history: it is the price being judged.
        DailyLowestPrice.objects.create(product=self.etb, date=self.today, price=Decimal("40.00"))
        self.assertIsNone(fair_price.verdict(self.etb, Decimal("40.00"), self.today))
        DailyLowestPrice.objects.create(product=self.etb, date=self.today - timedelta(days=fair_price.MIN_DAYS),
                                        price=Decimal("50.00"))
        self.assertIsNotNone(fair_price.verdict(self.etb, Decimal("40.00"), self.today))

    def test_days_older_than_the_window_do_not_count(self):
        for back in range(fair_price.WINDOW_DAYS + 1, fair_price.WINDOW_DAYS + 40):
            DailyLowestPrice.objects.create(product=self.etb, date=self.today - timedelta(days=back), price=Decimal("50"))
        self.assertIsNone(fair_price.verdict(self.etb, Decimal("40.00"), self.today))

    def test_every_game_not_only_pokemon(self):
        # A Pokémon trial first; switched on for every game at the owner's request.
        lorcana = make_product(make_set(make_game("Disney Lorcana", "lorcana"), name="The First Chapter", slug="tfc"),
                               name="The First Chapter Booster Box", slug="tfc-box")
        record(lorcana, ["100.00"] * 20, self.today)
        self.assertEqual(fair_price.verdict(lorcana, Decimal("80.00"), self.today).key, "lowest")
        self.assertIsNone(fair_price.verdict(self.etb, None, self.today))

    def test_bands_against_the_average_and_the_low(self):
        record(self.etb, ["46.00"] + ["50.00"] * 9 + ["52.00"] * 10, self.today)
        # Average 50.80, lowest 46.00: lowest yet only at or under both 46.00 and 48.26 (5% under the average).
        cases = [("46.00", "lowest"), ("45.50", "lowest"), ("46.01", "good"), ("48.26", "good"), ("48.27", "fair"),
                 ("50.80", "fair"), ("53.34", "fair"), ("53.35", "above"), ("58.42", "above"), ("58.43", "high")]
        for price, key in cases:
            with self.subTest(price=price):
                self.assertEqual(fair_price.verdict(self.etb, Decimal(price), self.today).key, key)

    def test_a_few_pence_over_the_lowest_and_well_under_the_average_is_a_good_price(self):
        # The owner's box, 12 Nov 2026: £36.99 against a lowest of £36.94 and an average of £38.86, 4.8% under it,
        # was called fair. Near the lowest (within 2%) and at least 2.5% under the average is good.
        record(self.etb, ["44.98"] * 4 + ["38.98"] * 4 + ["36.94"] + ["37.98"] * 13 + ["38.28"] * 20, self.today)
        verdict = fair_price.verdict(self.etb, Decimal("36.99"), self.today)
        self.assertEqual((verdict.average, verdict.low), (Decimal("38.86"), Decimal("36.94")))
        self.assertEqual((verdict.key, sum(verdict.signal)), ("good", 3))
        # "Lowest yet" still means at or under the lowest, never near it.
        self.assertEqual(fair_price.verdict(self.etb, Decimal("36.94"), self.today).key, "good")
        cases = [
            ("37.67", "good"),   # 1.98% over the lowest, 3.1% under the average
            ("37.69", "fair"),   # 2.03% over the lowest: no longer near it
        ]
        for price, key in cases:
            with self.subTest(price=price):
                self.assertEqual(fair_price.verdict(self.etb, Decimal(price), self.today).key, key)

    def test_a_price_that_barely_moves_stays_fair_at_its_own_lowest(self):
        # Near its lowest every day, but never clearly under its average: nothing to call good.
        record(self.etb, ["40.00"] * 10 + ["39.50"] * 10, self.today)
        for price in ("39.50", "39.00"):
            with self.subTest(price=price):
                self.assertEqual(fair_price.verdict(self.etb, Decimal(price), self.today).key, "fair")
        # Under its lowest and 2.6% under its average (39.75): good, though not the 5% under that "Lowest yet" needs.
        self.assertEqual(fair_price.verdict(self.etb, Decimal("38.70"), self.today).key, "good")

    def test_the_verdict_names_its_figures_in_three_queries(self):
        record(self.etb, ["45.00", "45.00"] + ["50.00"] * 16 + ["45.00", "55.00"], self.today)
        # Its Cardmarket match (none here), the summary of our record, and the day of the low.
        with self.assertNumQueries(3):
            verdict = fair_price.verdict(self.etb, Decimal("49.00"), self.today)
        self.assertEqual((verdict.days, verdict.average, verdict.low), (20, Decimal("49.50"), Decimal("45.00")))
        # The latest day at the low, and the first day recorded.
        self.assertEqual(verdict.low_date, self.today - timedelta(days=2))
        self.assertEqual(verdict.since, self.today - timedelta(days=20))
        self.assertEqual(verdict.signal, [True, True, False, False])

    def test_four_signal_bars_all_lit_for_the_lowest_yet_and_none_for_a_high_price(self):
        lit = {key: sum(fair_price.Verdict(band, Decimal("1")).signal) for band, key in fair_price.KEYS.items()}
        self.assertEqual(lit, {"lowest": 4, "good": 3, "fair": 2, "above": 1, "high": 0})
        # Shortest bar first, so the lit ones always rise from the left.
        self.assertEqual(fair_price.Verdict(fair_price.GOOD_PRICE, Decimal("1")).signal, [True, True, True, False])


class ProductPageTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.etb = make_product(make_set(make_game()), slug="pre-etb")
        self.harbour = make_retailer("Harbour Games")
        # A second shop, sold out: two UK shops list it, so its price has something to be compared with.
        make_listing(self.etb, make_retailer("Northgate Cards"), price="70.00", delivery="0.00",
                     availability="out_of_stock")

    def test_the_price_check_shows_beside_the_cheapest_price_and_opens_its_sheet(self):
        record(self.etb, ["50.00"] + ["60.00"] * 19, self.today)
        make_listing(self.etb, self.harbour, price="52.00", delivery="0.00")
        response = self.client.get(self.etb.get_absolute_url())
        self.assertEqual(response.context["fair"].key, "good")
        self.assertContains(response, 'class="fair fair--good"')
        # The owner's chip: four bars, three lit for a good price, then the tick and the words.
        chip = response.content.decode().split('class="fair fair--good"')[1].split("</a>")[0]
        self.assertEqual((chip.count('class="fair__bar is-on"'), chip.count('class="fair__bar"')), (3, 1))
        self.assertIn('<span class="fair__icon" aria-hidden="true"><svg viewBox="0 0 24 24" focusable="false"><path d="M4.5 12.5', chip)
        self.assertIn('<span class="fair__word" aria-hidden="true">Good price</span>', chip)
        # The chip sits beside the price, after the amount, so a narrow box drops "delivered" under the price
        # rather than the chip under both (the owner's annotated screenshot: no empty band above the delivery line).
        line = response.content.decode().split('<p class="buybox__price">')[1].split("</p>")[0]
        self.assertTrue(line.startswith('<span class="buybox__amount"><span class="money"'))
        self.assertLess(line.index("</span></span>"), line.index('<a class="fair'))
        from django.contrib.staticfiles import finders
        with open(finders.find("css/site.css"), encoding="utf-8") as handle:
            css = handle.read()
        self.assertIn(".buybox__amount { flex: 1 1 0; display: flex; flex-wrap: wrap;", css)
        self.assertContains(response, 'aria-label="Price check: Good price. Show price history"')
        self.assertContains(response, 'href="#history-title" data-fair-open')
        self.assertContains(response, "data-fair-sheet")
        # For anyone new to it: what the bars and colours mean.
        self.assertContains(response, '<p class="fair-sheet__how">More bars mean a better price. Green is a good price, '
                                      'grey is about usual, yellow is dearer than usual.</p>')
        self.assertContains(response, "Average of 20 days")
        self.assertContains(response, "From the cheapest delivered price we have recorded each day since")
        # The facts sit under the price history too, for anyone without the sheet.
        self.assertContains(response, 'class="fair-facts"', count=2)

    def test_no_price_check_without_the_days_or_a_known_delivery_cost(self):
        record(self.etb, ["60.00"] * 5, self.today)
        make_listing(self.etb, self.harbour, price="52.00", delivery="0.00")
        response = self.client.get(self.etb.get_absolute_url())
        self.assertIsNone(response.context["fair"])
        self.assertNotContains(response, "data-fair-open")
        self.assertNotContains(response, "fair-facts")

        record(self.etb, ["60.00"] * 20, self.today - timedelta(days=5))
        self.etb.listings.update(delivery_known=False)
        response = self.client.get(self.etb.get_absolute_url())
        self.assertIsNone(response.context["fair"])
        self.assertNotContains(response, "data-fair-open")


class AtLowestTests(TestCase):
    """The Deals page's Lowest in 90 days: at the lowest of those days now, and well under their average."""

    def setUp(self):
        self.today = timezone.localdate()
        self.pokemon = make_set(make_game())
        self.harbour = make_retailer("Harbour Games")
        self.northgate = make_retailer("Northgate Cards")

    def product(self, slug, history, now, game_set=None, shops=2):
        product = make_product(game_set or self.pokemon, name=slug.replace("-", " ").title(), slug=slug)
        record(product, history, self.today)
        make_listing(product, self.harbour, price=now, delivery="0.00")
        if shops > 1:
            make_listing(product, self.northgate, price="999.00", delivery="0.00", availability="out_of_stock")
        return product

    def test_only_products_at_their_low_and_well_under_their_average(self):
        deep = self.product("deep", ["100.00"] * 19 + ["80.00"], "70.00")
        shallow = self.product("shallow", ["60.00"] * 19 + ["50.00"], "50.00")
        self.product("flat", ["40.00"] * 20, "40.00")              # never moved: not news
        self.product("above-low", ["90.00"] + ["100.00"] * 19, "92.00")   # under average but not at its low
        self.product("too-new", ["100.00"] * 5, "60.00")             # not enough days
        self.product("huge-fall", ["100.00"] * 20, "20.00")          # a wrong link, not a low
        lorcana = make_set(make_game("Disney Lorcana", "lorcana"), name="The First Chapter", slug="tfc", code="TFC")
        other_game = self.product("lorcana-box", ["100.00"] * 20, "80.00", game_set=lorcana)   # every game counts
        self.product("one-shop", ["100.00"] * 20, "80.00", shops=1)   # nothing to compare its price with
        with self.assertNumQueries(1):
            rows = fair_price.at_lowest(today=self.today)
        self.assertEqual(rows, [deep, other_game, shallow])
        self.assertEqual(rows[0].low_days, 20)
        self.assertEqual(round(rows[0].low_average, 2), Decimal("99.00"))

    def test_days_before_the_window_do_not_set_the_low(self):
        product = make_product(self.pokemon, slug="old-low")
        for back in range(fair_price.LOW_DAYS + 1, fair_price.LOW_DAYS + 5):
            DailyLowestPrice.objects.create(product=product, date=self.today - timedelta(days=back), price=Decimal("30"))
        record(product, ["100.00"] * 20, self.today)
        make_listing(product, self.harbour, price="80.00", delivery="0.00")
        make_listing(product, self.northgate, price="90.00", delivery="0.00")
        self.assertEqual(fair_price.at_lowest(today=self.today), [product])

    def test_the_deals_page_lists_them(self):
        self.product("deep", ["100.00"] * 19 + ["80.00"], "70.00")
        response = self.client.get("/deals/")
        self.assertContains(response, "Lowest in 90 days")
        self.assertContains(response, "Average £99.00")
        self.assertContains(response, "Deep")


class OneShopTests(TestCase):
    """The owner's case: Ultra Shiny GX at £1,199.99, listed by one UK shop, its price never moved. Nothing on the
    page may call that a good price: not the Price check, not a badge."""

    def setUp(self):
        self.today = timezone.localdate()
        self.box = make_product(make_set(make_game(), name="Ultra Shiny GX", slug="sm8b", code="SM8B"),
                                name="Ultra Shiny GX sm8b Japanese Booster Box", slug="sm8b-box",
                                product_type="booster_box")
        record(self.box, ["1199.99"] * 30, self.today)
        self.japan = make_listing(self.box, make_retailer("Japan2UK"), price="1199.99", delivery="0.00")

    def test_one_shop_gets_no_price_check_and_no_badge(self):
        response = self.client.get(self.box.get_absolute_url())
        self.assertIsNone(response.context["fair"])
        self.assertIsNone(response.context["summary"].badge)
        for words in ("Lowest in 30 days", "Lowest yet", "Best in 7 days", "Lowest today", "data-fair-open"):
            self.assertNotContains(response, words)
        self.assertIsNone(fair_price.verdict(self.box, Decimal("1199.99"), self.today, shops=1))

    def test_a_second_shop_lets_the_price_be_judged_and_a_flat_price_is_only_fair(self):
        make_listing(self.box, make_retailer("Harbour Games"), price="1250.00", delivery="0.00",
                     availability="out_of_stock")
        response = self.client.get(self.box.get_absolute_url())
        # Its own lowest every day, because it never moved: a fair price, never "Lowest yet" or a 30-day low.
        self.assertEqual(response.context["fair"].key, "fair")
        self.assertNotEqual(response.context["summary"].badge, "low_30")
        self.assertNotContains(response, "Lowest in 30 days")
        self.assertNotContains(response, "Lowest yet")


class SeveralAtOnceTests(TestCase):
    """verdicts() gives several products at once what verdict() gives each alone, for a guide's price cards, and
    why() names the one comparison that settles a verdict. The owner, 30 Nov 2026, of a £39.98 bundle marked High
    price with nothing saying why: "Don't just bang a high price label on it ... annotate the price"."""

    def setUp(self):
        self.today = date(2026, 11, 30)
        self.set = make_set(make_game())
        self.shops = [make_retailer("Harbour Games"), make_retailer("Quay Cards")]

    def product(self, name, days=("50.00",) * 20, shops=2, **fields):
        product = make_product(self.set, name=name, slug=name.lower().replace(" ", "-"), **fields)
        for shop in self.shops[:shops]:
            make_listing(product, shop, price="45.00")
        record(product, list(days), self.today)
        return product

    def test_each_is_what_verdict_gives_it_alone(self):
        cases = [
            (self.product("Good Box", ["50.00"] * 19 + ["44.00"]), "45.00", "45.00", 2),
            (self.product("Dear Box"), "60.00", "56.01", 2),
            (self.product("Lowest Box"), "40.00", "40.00", 2),
            (self.product("Capped Box", rrp=Decimal("30.00")), "49.00", "44.00", 2),      # fair by its record, held by its RRP
            (self.product("RRP Only Box", days=(), rrp=Decimal("44.00")), "45.00", "45.00", 2),
            (self.product("One Shop Box", shops=1), "45.00", "45.00", 1),                # its record does not count
            (self.product("New Box", days=("50.00",) * 5), "45.00", "45.00", 2),         # too few days
        ]
        prices = {product.pk: (Decimal(price), Decimal(item)) for product, price, item, _shops in cases}
        found = fair_price.verdicts([product for product, *_ in cases], prices, self.today)
        for product, price, item, shops in cases:
            with self.subTest(product.name):
                alone = fair_price.verdict(product, Decimal(price), self.today, shops=shops, item_price=Decimal(item))
                together = found.get(product.pk)
                if alone is None:
                    self.assertIsNone(together)
                    continue
                for name in ("band", "price", "average", "low", "days", "since", "rrp", "rrp_shops"):
                    self.assertEqual(getattr(together, name), getattr(alone, name), name)
        self.assertEqual({product.name: found[product.pk].key for product, *_ in cases if product.pk in found},
                         {"Good Box": "good", "Dear Box": "high", "Lowest Box": "lowest", "Capped Box": "above",
                          "RRP Only Box": "fair"})

    def test_it_costs_the_same_however_many_products(self):
        boxes = [self.product(f"Box {n}") for n in range(6)]
        prices = {box.pk: (Decimal("45.00"), Decimal("45.00")) for box in boxes}
        with self.assertNumQueries(3):    # the shops, the record, the Cardmarket matches (none, so no more)
            fair_price.verdicts(boxes[:1], prices, self.today)
        with self.assertNumQueries(3):
            self.assertEqual(len(fair_price.verdicts(boxes, prices, self.today)), 6)
        with self.assertNumQueries(0):
            self.assertEqual(fair_price.verdicts(boxes, {}, self.today), {})

    def why(self, band, price, item=None, **figures):
        said = fair_price.why(fair_price.Verdict(band=band, price=Decimal(price), **figures),
                              Decimal(item) if item else None)
        return (said.basis, said.side, said.price, said.against, said.gap, said.percent) if said else None

    def test_why_names_the_comparison_that_settles_it(self):
        money = Decimal
        usual = {"average": money("50.00"), "low": money("44.00")}
        self.assertEqual(self.why(fair_price.GOOD_PRICE, "45.00", **usual),
                         ("record", "under", money("45.00"), money("50.00"), money("5.00"), 10))
        self.assertEqual(self.why(fair_price.LOWEST, "44.00", **usual)[:2], ("record", "lowest"))
        self.assertEqual(self.why(fair_price.FAIR, "51.00", **usual)[:2], ("record", "at"))
        self.assertEqual(self.why(fair_price.HIGH_PRICE, "60.00", **usual),
                         ("record", "over", money("60.00"), money("50.00"), money("10.00"), 20))
        # Fair by its record, held to Above average by its RRP: the RRP is why, set against the price before delivery.
        self.assertEqual(self.why(fair_price.ABOVE, "51.00", item="48.00", rrp=money("35.00"), **usual),
                         ("rrp", "over", money("48.00"), money("35.00"), money("13.00"), 37))
        # Only the RRP measures it.
        self.assertEqual(self.why(fair_price.FAIR, "30.00", item="27.00", rrp=money("29.99"))[:2], ("rrp", "at"))
        # Good by its record, fair by the European market: the market is why it is no better than fair.
        market = fair_price.Market(gbp=money("42.00"), eur=money("49.00"), date=self.today)
        self.assertEqual(self.why(fair_price.FAIR, "45.00", market=market, **usual),
                         ("market", "at", money("45.00"), money("42.00"), money("3.00"), 7))
        self.assertEqual(self.why(fair_price.HIGH_PRICE, "60.00", market=market)[:2], ("market", "over"))
        # Nothing to say it by.
        self.assertIsNone(self.why(fair_price.FAIR, "45.00"))
