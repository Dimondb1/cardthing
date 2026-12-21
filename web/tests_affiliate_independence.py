"""Whether a shop pays RipRaptor changes nothing about where its prices come or which deals are chosen, but for the one
row that says it does (Rip's Deals). The Geek Native brief, 21 Dec 2026: "Add automated tests demonstrating that
changing a retailer's affiliate status does not change its organic ranking or eligibility for independently selected
deals."

Each page is drawn with no shop paying, with each shop paying alone, and with all of them paying, and must come out the
same, word for word, once Rip's Deals is taken out of it. So a new way for a commission to reach an order, a badge or a
choice fails here, whichever page it is on."""

import re
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalogue import alerts, offers, price_index
from catalogue.models import DailyLowestPrice, IndexProduct, Listing, Product, Retailer
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import look, shopping, weekly

PAYS = "https://network.example/click?to={url}"
# Rip's Deals, on the home page and as a row of the compact feed: the one row that favours a shop that pays, and says so.
RIPS_DEALS = re.compile(r'<section class="(?:home-section|feed__rail)" aria-labelledby="(?:featured|feed-deals)-title">.*?</section>',
                        re.S)
# What differs between two visits to one page, whoever pays: the security codes and a search's own number.
VARIES = re.compile(r'nonce="[^"]*"|name="csrfmiddlewaretoken" value="[^"]*"|search="[\w-]{16,20}"')


class IndependenceTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        self.set = make_set(self.game)
        # Names that sort one way and prices that sort others, so an order taken from who pays would show.
        self.shops = [make_retailer(name) for name in ("Northgate Cards", "Harbour Games", "Aster Cards")]
        kinds = [("Booster Box", "booster_box"), ("Elite Trainer Box", "etb"), ("Booster Bundle", "bundle"),
                 ("Collection Box", "collection"), ("Tin", "tin"), ("Booster Pack", "booster_pack")]
        today = timezone.localdate()
        for n, (name, kind) in enumerate(kinds):
            product = make_product(self.set, name=f"Surging Sparks {name}", slug=f"surging-{kind}", product_type=kind,
                                   rrp=Decimal(40 + n))
            for i, shop in enumerate(self.shops):
                # Every third product is a tie between two shops, delivery included.
                price = Decimal(30 + n) + (0 if n % 3 == 0 and i < 2 else Decimal((i + n) % 3) * 4)
                make_listing(product, shop, price=str(price), delivery="0.00")
            for back in range(1, 45):
                DailyLowestPrice.objects.create(product=product, date=today - timedelta(days=back), price=Decimal(38 + n))
        self.products = list(Product.objects.order_by("pk"))
        # The clock stands still, so "checked 1 hour ago" and the countdown to the next read are the same each time.
        clock = mock.patch("django.utils.timezone.now", return_value=timezone.now())
        clock.start()
        self.addCleanup(clock.stop)

    def statuses(self):
        """No shop paying, each alone, then all of them."""
        for paying in ([], *[[shop] for shop in self.shops], self.shops):
            Retailer.objects.update(affiliate_url_template="")
            Retailer.objects.filter(pk__in=[shop.pk for shop in paying]).update(affiliate_url_template=PAYS)
            cache.clear()
            look.remember()
            yield ", ".join(shop.name for shop in paying) or "none"

    def same_for_all(self, what):
        found = {status: what() for status in self.statuses()}
        first = found["none"]
        for status, answer in found.items():
            self.assertEqual(answer, first, f"paying: {status}")
        return first

    def page(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, url)
        return VARIES.sub("", RIPS_DEALS.sub("", response.content.decode()))

    def test_no_page_is_different_whoever_pays(self):
        game, box = self.game.get_absolute_url(), self.products[0].get_absolute_url()
        urls = [box, self.products[3].get_absolute_url(), game, self.set.get_absolute_url(), reverse("web:home"),
                reverse("web:deals"), reverse("web:per_card"), reverse("web:prices"), reverse("web:search") + "?q=surging",
                reverse("web:deck_api"), reverse("web:drops")]
        urls += [f"{game}?sort={sort}" for sort in ("low", "high", "new", "popular", "saving")]
        for url in urls:
            with self.subTest(url):
                html = self.same_for_all(lambda: self.page(url))
                if url not in (reverse("web:drops"), reverse("web:prices"), reverse("web:per_card")):
                    self.assertIn("Surging Sparks", html)

    def test_the_price_list_is_cheapest_first_and_a_tie_goes_by_name(self):
        def rows():
            html = self.page(self.products[0].get_absolute_url())
            return re.findall(r'<span class="offer__name">([^<]+)</span>', html)

        self.assertEqual(self.same_for_all(rows)[:3], ["Harbour Games", "Northgate Cards", "Aster Cards"])

    def test_the_best_offer_its_saving_and_whether_it_is_a_deal(self):
        def summaries():
            loaded = Product.objects.for_lists().prefetch_related(offers.buyable_prefetch()).order_by("pk")
            lows = offers.week_low_map([product.pk for product in loaded])
            return [(s.best.pk, s.second.pk, s.saving, s.percent, s.is_deal, bool(s.low_deal), s.held_back)
                    for s in (offers.summarise(product, lows) for product in loaded)]

        self.assertTrue(any(row[4] for row in self.same_for_all(summaries)))   # there are deals to choose between

    def test_the_shopping_list_the_weekly_figures_the_index_basket_and_the_alerts(self):
        IndexProduct.objects.all().delete()
        listings = Listing.objects.select_related("retailer").order_by("pk")
        self.same_for_all(lambda: [row.pk for row in shopping.usable_offers(
            list(listings.filter(product=self.products[0])))])
        self.same_for_all(lambda: str(weekly.gather()))
        self.same_for_all(lambda: [getattr(row, "pk", row) for row in price_index.basket_by_rule()])
        # A price alert names the cheapest shop's price, whichever it is.
        self.same_for_all(lambda: [getattr(alerts.price_listing(product), "delivered_price", None)
                                   for product in self.products])

    def test_rips_deals_is_the_one_row_that_favours_a_shop_that_pays_and_it_says_so(self):
        Retailer.objects.filter(pk=self.shops[0].pk).update(affiliate_url_template=PAYS)
        cache.clear()
        # The best prices row above it would take these few deals first (web.views.BEST_ON_HOME).
        above = mock.patch("web.views.BEST_ON_HOME", 0)
        above.start()
        self.addCleanup(above.stop)
        html = self.client.get(reverse("web:home")).content.decode()
        row = RIPS_DEALS.search(html)
        self.assertIsNotNone(row)
        self.assertRegex(row.group(0), r"Rip&#x27;s Deals (favour|come only from) shops that pay us a commission")
        # Only its cards say which side a shop is on, and only it is sorted with the sides kept.
        self.assertNotIn("data-side=", RIPS_DEALS.sub("", html))
        self.assertNotIn("data-interest-sides data-interest-show", RIPS_DEALS.sub("", html))
        self.assertIn("data-interest-sides data-interest-show", row.group(0))
