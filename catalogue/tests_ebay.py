import datetime
import sys
import urllib.parse
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from . import ebay
from .importers import Offer, run_import
from .models import ImportRun, Listing, OutboundClick, Product, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set

KEYS = {
    "RIPRAPTOR_EBAY_APP_ID": "RipRapto-RipRapto-PRD-abc",
    "RIPRAPTOR_EBAY_CERT_ID": "PRD-secret",
    "RIPRAPTOR_EBAY_CAMPAIGN_ID": "5339012345",
}


def item(title, price="79.99", postage="0.00", item_id="v1|123|0", feedback="99.5", currency="GBP", postage_known=True):
    row = {
        "itemId": item_id,
        "title": title,
        "price": {"value": price, "currency": currency},
        "itemWebUrl": f"https://www.ebay.co.uk/itm/{item_id.split('|')[1]}",
        "itemAffiliateWebUrl": f"https://www.ebay.co.uk/itm/{item_id.split('|')[1]}?mkevt=1&campid=5339012345",
        "image": {"imageUrl": "https://i.ebayimg.com/x.jpg"},
        "seller": {"username": "cardshop", "feedbackPercentage": feedback},
        "condition": "New",
    }
    if postage_known:
        row["shippingOptions"] = [{"shippingCost": {"value": postage, "currency": "GBP"}}]
    return row


def limits(searches=4900, bulk=5000):
    return {"rateLimits": [{"resources": [
        {"name": "buy.browse", "rates": [{"remaining": searches, "limit": 5000, "reset": "2026-10-02T07:00:00.000Z"}]},
        {"name": "buy.browse.item.bulk", "rates": [{"remaining": bulk, "limit": 5000, "reset": "2026-10-02T07:00:00.000Z"}]},
    ]}]}


class FakeApi:
    def __init__(self, results, items=None, searches_left=4900, fail_after=None):
        self.results = results
        self.items = items or []
        self.searches_left = searches_left
        self.fail_after = fail_after
        self.calls = []

    def __call__(self, url, headers, data=None):
        self.calls.append((url, headers, data))
        if url == ebay.TOKEN_URL:
            return {"access_token": "tok", "expires_in": 7200}
        if url.startswith(ebay.LIMITS_URL):
            return limits(self.searches_left)
        if "item_ids=" in url:
            raise AssertionError("eBay's twenty-at-once lookup is refused to this application and never asked")
        if url.startswith(ebay.ITEM_URL):
            wanted = urllib.parse.unquote(url[len(ebay.ITEM_URL):])
            found = [row for row in self.items if row.get("itemId") == wanted]
            if not found:
                raise ebay.EbayError('eBay API 404: {"errors":[{"errorId":11001,"message":"The item does not exist"}]}')
            return found[0]
        searches = sum(1 for u, _, _ in self.calls if u.startswith(ebay.SEARCH_URL))
        if self.fail_after is not None and searches > self.fail_after:
            raise ebay.EbayError("eBay API 429: Too many requests.")
        return {"itemSummaries": self.results}

    def searches(self):
        return [u for u, _, _ in self.calls if u.startswith(ebay.SEARCH_URL)]


class TokenTests(TestCase):
    def test_token_request_uses_basic_auth_and_client_credentials(self):
        api = FakeApi([])
        self.assertEqual(ebay.access_token("app", "cert", request=api), "tok")
        url, headers, data = api.calls[0]
        self.assertEqual(url, ebay.TOKEN_URL)
        self.assertEqual(headers["Authorization"], "Basic YXBwOmNlcnQ=")
        self.assertIn(b"grant_type=client_credentials", data)

    def test_no_token_is_a_clear_error(self):
        with self.assertRaises(ebay.EbayError):
            ebay.access_token("app", "cert", request=lambda *a, **k: {"error": "invalid_client"})

    def test_missing_keys_are_a_clear_error(self):
        with self.assertRaises(ebay.EbayError):
            ebay.credentials()


class ItemTests(TestCase):
    def setUp(self):
        self.product = make_product(make_set(make_game()), ean="0820650853500")

    def test_result_becomes_an_offer_with_postage_and_affiliate_link(self):
        offer = ebay.item_offer(item("Pokemon Prismatic Evolutions Elite Trainer Box", postage="3.49"), self.product, Offer)
        self.assertEqual(offer.price, Decimal("79.99"))
        self.assertEqual(offer.delivery, Decimal("3.49"))
        self.assertEqual(offer.product_pk, self.product.pk)
        self.assertIn("campid=5339012345", offer.url)

    def test_unknown_postage_low_feedback_and_other_currency_are_skipped(self):
        self.assertIsNone(ebay.item_offer(item("Box", postage_known=False), self.product, Offer))
        self.assertIsNone(ebay.item_offer(item("Box", feedback="80.0"), self.product, Offer))
        self.assertIsNone(ebay.item_offer(item("Box", currency="EUR"), self.product, Offer))

    def test_search_uses_barcode_when_we_have_one_and_name_otherwise(self):
        self.assertIn("gtin=0820650853500", ebay.search_url(self.product))
        self.product.ean = ""
        self.assertIn("q=Pokemon+Prismatic+Evolutions+Elite+Trainer+Box", ebay.search_url(self.product))
        self.assertIn("conditions%3A%7BNEW%7D", ebay.search_url(self.product))


@override_settings(**KEYS)
class LookupTests(TestCase):
    def setUp(self):
        self.set = make_set(make_game())
        self.etb = make_product(self.set, name="Prismatic Evolutions Elite Trainer Box", ean="0820650853500")
        self.bundle = make_product(self.set, name="Prismatic Evolutions Booster Bundle", slug="pev-bundle")
        self.retailer = Retailer.objects.create(
            name="eBay", slug="ebay", website="https://www.ebay.co.uk/", source_type=Retailer.Source.EBAY
        )

    def test_cheapest_matching_result_wins_and_singles_are_skipped(self):
        api = FakeApi([
            item("Prismatic Evolutions Umbreon ex 161/131 single card", price="40.00", item_id="v1|1|0"),
            item("Pokemon TCG Prismatic Evolutions Elite Trainer Box sealed", price="79.99", item_id="v1|2|0"),
            item("Pokemon TCG Prismatic Evolutions Elite Trainer Box", price="85.00", item_id="v1|3|0"),
        ])
        offers = ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0].price, Decimal("79.99"))
        self.assertEqual(offers[0].product_pk, self.etb.pk)
        search_url = api.searches()[0]
        headers = api.calls[-1][1]
        self.assertIn("gtin=0820650853500", search_url)
        self.assertEqual(headers["X-EBAY-C-MARKETPLACE-ID"], "EBAY_GB")
        self.assertIn("affiliateCampaignId=5339012345", headers["X-EBAY-C-ENDUSERCTX"])
        self.etb.refresh_from_db()
        self.assertIsNotNone(self.etb.ebay_checked_at)

    def test_the_cheapest_delivered_match_wins_even_when_listed_later(self):
        api = FakeApi([
            item("Pokemon TCG Prismatic Evolutions Elite Trainer Box", price="80.00", postage="4.99", item_id="v1|2|0"),
            item("Pokemon TCG Prismatic Evolutions Elite Trainer Box sealed", price="82.00", postage="0.00", item_id="v1|3|0"),
        ])
        offers = ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertEqual(offers[0].price + offers[0].delivery, Decimal("82.00"))

    def test_name_search_needs_a_full_match(self):
        self.etb.delete()
        api = FakeApi([item("Prismatic Evolutions Booster Bundle x2 bundles", price="30.00")])
        self.assertEqual(ebay.ebay_offers(self.retailer, limit=5, request=api, pause=0), [])
        api = FakeApi([item("Pokemon Prismatic Evolutions Booster Bundle", price="30.00")])
        offers = ebay.ebay_offers(self.retailer, limit=5, request=api, pause=0)
        self.assertEqual([o.product_pk for o in offers], [self.bundle.pk])

    def test_widely_stocked_products_are_looked_up_first(self):
        from .testing import make_retailer

        make_listing(self.bundle, make_retailer("Shop A"), price="30.00")
        make_listing(self.bundle, make_retailer("Shop B"), price="31.00")
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("Booster+Bundle", api.searches()[0])

    def test_a_clicked_product_is_looked_up_before_an_unclicked_one(self):
        from .testing import make_retailer

        # Without interest the barcode puts the Elite Trainer Box first.
        cache.clear()
        self.addCleanup(cache.clear)
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("gtin=0820650853500", api.searches()[0])
        Product.objects.update(ebay_checked_at=None)
        # A click on the bundle moves it ahead, even of a product never tried.
        OutboundClick.objects.create(product=self.bundle, retailer=make_retailer("Shop A"))
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("Booster+Bundle", api.searches()[0])
        # Searched today and still wanted, the bundle waits behind the box, never searched.
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("gtin=0820650853500", api.searches()[0])
        # Three days on, its clicks put it first again.
        Product.objects.update(ebay_checked_at=timezone.now() - datetime.timedelta(days=3, minutes=1))
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("Booster+Bundle", api.searches()[0])

    def test_a_new_or_pre_order_product_searched_lately_does_not_go_before_one_never_searched(self):
        from .testing import make_retailer

        cache.clear()
        self.addCleanup(cache.clear)
        # An old box never searched, and a bundle added today, on pre-order and searched an hour ago.
        Product.objects.filter(pk=self.etb.pk).update(created_at=timezone.now() - datetime.timedelta(days=60))
        make_listing(self.bundle, make_retailer("Shop A"), availability=Listing.Availability.PREORDER)
        Product.objects.filter(pk=self.bundle.pk).update(ebay_checked_at=timezone.now() - datetime.timedelta(hours=1))
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("gtin=0820650853500", api.searches()[0])
        # Then the one searched longest ago, as before.
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("Booster+Bundle", api.searches()[0])

    def test_equal_interest_keeps_the_existing_order(self):
        from .testing import make_retailer

        cache.clear()
        self.addCleanup(cache.clear)
        shop = make_retailer("Shop A")
        for product in (self.etb, self.bundle):
            OutboundClick.objects.create(product=product, retailer=shop)
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("gtin=0820650853500", api.searches()[0])
        # The box was tried and found nothing, so the bundle, never tried, goes first next time.
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("Booster+Bundle", api.searches()[0])

    def test_search_other_shops_now_also_moves_a_product_up_the_ebay_queue(self):
        from . import finder

        cache.clear()
        self.addCleanup(cache.clear)
        finder.boost(self.bundle.pk)
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("Booster+Bundle", api.searches()[0])

    def test_a_duplicate_catalogue_entry_does_not_steal_the_match(self):
        twin = make_product(self.set, name="Pokemon Prismatic Evolutions Elite Trainer Box", slug="pev-etb-twin")
        api = FakeApi([item("Pokemon Prismatic Evolutions Elite Trainer Box", price="79.99")])
        offers = ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertEqual([o.product_pk for o in offers], [self.etb.pk])
        self.assertIsNotNone(twin.pk)

    def test_the_search_that_found_a_product_last_time_is_tried_first(self):
        """Barcode first, then the words, until one finds it: two or three searches a product. Remembered, the next
        search of it costs one, which is what lets eBay be searched every hour on the same daily allowance."""
        self.etb.refresh_from_db()
        self.assertEqual([tag for tag, _url in ebay.search_order(self.etb)][0], "gtin")
        found = item("Pokemon TCG Prismatic Evolutions Elite Trainer Box", price="79.99")

        def api(url, headers, data=None):
            if url.startswith(ebay.SEARCH_URL) and "gtin=" in url:
                fake.calls.append((url, headers, data))
                return {"itemSummaries": []}
            return fake(url, headers, data)

        fake = FakeApi([found])
        ebay.ebay_offers(self.retailer, limit=10, request=api, pause=0)
        self.etb.refresh_from_db()
        self.assertEqual(self.etb.ebay_query, "Pokemon Prismatic Evolutions Elite Trainer Box")
        self.assertEqual([tag for tag, _url in ebay.search_order(self.etb)][0], self.etb.ebay_query)
        Product.objects.filter(pk=self.etb.pk).update(ebay_checked_at=None)
        fake = FakeApi([found])
        ebay.ebay_offers(self.retailer, limit=10, request=api, pause=0)
        etb_searches = [url for url in fake.searches() if "Elite" in url or "gtin=" in url]
        self.assertEqual(len(etb_searches), 1)   # one search, the words that found it

    def test_products_visitors_look_at_are_searched_first_and_more_often(self):
        now = timezone.now()
        quiet = make_product(self.set, name="Quiet Booster Box", slug="quiet-box")
        wanted = make_product(self.set, name="Wanted Booster Box", slug="wanted-box")
        fresh = make_product(self.set, name="Fresh Booster Box", slug="fresh-box")
        Product.objects.filter(pk=quiet.pk).update(ebay_checked_at=now - datetime.timedelta(hours=21))
        Product.objects.filter(pk=wanted.pk).update(ebay_checked_at=now - datetime.timedelta(hours=5))
        Product.objects.filter(pk=fresh.pk).update(ebay_checked_at=now - datetime.timedelta(hours=1))
        products = Product.objects.filter(pk__in=[quiet.pk, wanted.pk, fresh.pk])
        self.assertEqual([p.pk for p in ebay.due_known(products, {}, now)], [quiet.pk])
        # Looked at and due after four hours, but after every product due after twenty, so none of those passes the
        # day its price counts for; looked at an hour ago: not due yet.
        self.assertEqual([p.pk for p in ebay.due_known(products, {wanted.pk: 9, fresh.pk: 30}, now)],
                         [quiet.pk, wanted.pk])

    def test_the_longest_unchecked_go_first_even_before_the_most_looked_at(self):
        """The owner's eBay health page, 24 Nov 2026: 282 eBay items hidden, one unchecked for ten days, while the
        products visitors look at were searched every four hours ahead of them."""
        now = timezone.now()
        old = make_product(self.set, name="Old Booster Box", slug="old-box")
        older = make_product(self.set, name="Older Booster Box", slug="older-box")
        popular = make_product(self.set, name="Popular Booster Box", slug="popular-box")
        Product.objects.filter(pk=old.pk).update(ebay_checked_at=now - datetime.timedelta(hours=22))
        Product.objects.filter(pk=older.pk).update(ebay_checked_at=now - datetime.timedelta(days=10))
        Product.objects.filter(pk=popular.pk).update(ebay_checked_at=now - datetime.timedelta(hours=23))
        products = Product.objects.filter(pk__in=[old.pk, older.pk, popular.pk])
        self.assertEqual([p.pk for p in ebay.due_known(products, {popular.pk: 50}, now)],
                         [older.pk, popular.pk, old.pk])

    def test_story_deals_go_first_every_two_hours_with_a_quarter_of_the_searches(self):
        """The owner, 24 Nov 2026, of Story deals: "the products offered are. Sometimes really old"."""
        now = timezone.now()

        def box(slug, hours):
            product = make_product(self.set, name=slug.replace("-", " ").title(), slug=slug)
            Product.objects.filter(pk=product.pk).update(ebay_checked_at=now - datetime.timedelta(hours=hours))
            return product

        overdue = box("overdue-box", 30)
        deal = box("deal-box", 2.5)
        older_deal = box("older-deal-box", 5)
        just_seen = box("just-seen-box", 1)          # a deal searched an hour ago is not due
        spare = box("spare-deal-box", 3)             # past the hour's quarter: waits its turn
        products = Product.objects.filter(pk__in=[overdue.pk, deal.pk, older_deal.pk, just_seen.pk, spare.pk])
        deals = {deal.pk, older_deal.pk, just_seen.pk, spare.pk}
        self.assertEqual([p.pk for p in ebay.due_known(products, {}, now, deals=deals, deal_most=2)],
                         [older_deal.pk, spare.pk, overdue.pk])
        self.assertEqual([p.pk for p in ebay.due_known(products, {}, now, deals=deals, deal_most=3)],
                         [older_deal.pk, spare.pk, deal.pk, overdue.pk])
        # Without deals, the order is as before.
        self.assertEqual([p.pk for p in ebay.due_known(products, {}, now)], [overdue.pk])

    def test_a_deal_is_cheapest_at_an_ebay_seller_with_a_good_price_or_better(self):
        from catalogue import fair_price

        shop = make_retailer("Harbour Games")
        make_listing(self.bundle, self.retailer, price="30.00", url="https://www.ebay.co.uk/itm/9?campid=1")
        make_listing(self.bundle, shop, price="40.00")
        Product.objects.filter(pk=self.bundle.pk).update(price_band=fair_price.GOOD_PRICE)
        self.assertEqual(ebay.deal_ids(), {self.bundle.pk})
        Product.objects.filter(pk=self.bundle.pk).update(price_band=fair_price.FAIR)
        self.assertEqual(ebay.deal_ids(), set())
        Product.objects.filter(pk=self.bundle.pk).update(price_band=fair_price.LOWEST)
        Listing.objects.filter(retailer=shop).update(price=Decimal("20.00"))
        self.assertEqual(ebay.deal_ids(), set())   # a shop is cheapest: not eBay's deal

    def test_the_hourly_search_asks_about_a_story_deal_first(self):
        from catalogue import fair_price

        now = timezone.now()
        make_listing(self.bundle, self.retailer, price="30.00", url="https://www.ebay.co.uk/itm/9?campid=1")
        other = make_product(self.set, name="Pokemon Surging Sparks Booster Box", slug="surging-box")
        make_listing(other, self.retailer, price="90.00", url="https://www.ebay.co.uk/itm/8?campid=1")
        Product.objects.filter(pk=self.bundle.pk).update(price_band=fair_price.LOWEST,
                                                         ebay_checked_at=now - datetime.timedelta(hours=3))
        Product.objects.filter(pk=other.pk).update(ebay_checked_at=now - datetime.timedelta(hours=30))
        api = FakeApi([item("Pokemon Prismatic Evolutions Booster Bundle", price="28.50", item_id="v1|9|0")])
        ebay.ebay_offers(self.retailer, limit=4, request=api, pause=0)
        self.assertIn("q=Pokemon+Prismatic+Evolutions+Booster+Bundle", api.searches()[0])

    def test_known_listings_are_kept_fresh_by_searching_never_the_twenty_at_once_lookup(self):
        make_listing(self.bundle, self.retailer, price="30.00", url="https://www.ebay.co.uk/itm/9?campid=1")
        fresh = item("Pokemon Prismatic Evolutions Booster Bundle", price="28.50", item_id="v1|9|0")
        api = FakeApi([fresh])
        offers = ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("q=Pokemon+Prismatic+Evolutions+Booster+Bundle", api.searches()[0])
        self.assertFalse([url for url, _, _ in api.calls if url.startswith(ebay.ITEM_URL)])
        self.assertEqual([(o.product_pk, o.price) for o in offers], [(self.bundle.pk, Decimal("28.50"))])

    def test_a_known_listing_the_search_no_longer_finds_is_marked_sold_out(self):
        make_listing(self.bundle, self.retailer, price="30.00", url="https://www.ebay.co.uk/itm/9?campid=1")
        api = FakeApi([], items=[])
        offers = ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertIn("q=Pokemon+Prismatic+Evolutions+Booster+Bundle", api.searches()[0])
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0].availability, Listing.Availability.OUT_OF_STOCK)
        self.assertEqual(offers[0].url, "https://www.ebay.co.uk/itm/9?campid=1")

    def test_a_used_up_allowance_is_an_error_so_the_next_hour_tries_again(self):
        api = FakeApi([], searches_left=20)
        with self.assertRaises(ebay.EbayError) as caught:
            ebay.ebay_offers(self.retailer, limit=5, request=api, pause=0)
        self.assertIn("resets at 2026-10-02T07:00:00.000Z", str(caught.exception))
        self.assertEqual(api.searches(), [])

    def test_the_run_stays_inside_what_is_left_today(self):
        for n in range(5):
            make_product(self.set, name=f"Set {n} Booster Box", slug=f"set-{n}-box")
        api = FakeApi([], searches_left=ebay.KEEP_BACK + 2)
        ebay.ebay_offers(self.retailer, limit=100, request=api, pause=0)
        self.assertEqual(len(api.searches()), 2)

    def test_hitting_the_wall_mid_run_keeps_what_was_found(self):
        api = FakeApi([item("Pokemon TCG Prismatic Evolutions Elite Trainer Box", price="79.99")], fail_after=1)
        offers = ebay.ebay_offers(self.retailer, limit=5, request=api, pause=0)
        self.assertEqual(len(offers), 1)
        self.etb.refresh_from_db()
        self.assertIsNotNone(self.etb.ebay_checked_at)

    def test_a_dropped_connection_mid_run_skips_that_product_and_keeps_going(self):
        make_product(self.set, name="Set 9 Booster Box", slug="set-9-box")
        api = FakeApi([item("Pokemon TCG Prismatic Evolutions Elite Trainer Box", price="79.99")])
        real = api.__call__
        state = {"n": 0}

        def flaky(url, headers, data=None):
            if url.startswith(ebay.SEARCH_URL):
                state["n"] += 1
                if state["n"] == 1:
                    raise ebay.EbayError("eBay API unreachable: [Errno 104] Connection reset by peer")
            return real(url, headers, data)

        products = Product.objects.filter(is_active=True).count()
        ebay.ebay_offers(self.retailer, limit=50, request=flaky, pause=0)   # does not raise
        self.assertEqual(state["n"], products)   # every product was still looked up

    def test_eBay_down_for_good_stops_the_run_and_keeps_what_was_found(self):
        for n in range(10):
            make_product(self.set, name=f"Set {n} Booster Box", slug=f"set-{n}-box")
        api = FakeApi([item("Pokemon TCG Prismatic Evolutions Elite Trainer Box", price="79.99")])
        real = api.__call__
        state = {"n": 0}

        def dies(url, headers, data=None):
            if url.startswith(ebay.SEARCH_URL):
                state["n"] += 1
                if state["n"] > 1:
                    raise ebay.EbayError("eBay API unreachable: [Errno 104] Connection reset by peer")
            return real(url, headers, data)

        offers = ebay.ebay_offers(self.retailer, limit=20, request=dies, pause=0)
        self.assertEqual(state["n"], 1 + ebay.GIVE_UP_AFTER)
        self.assertEqual(len(offers), 1)

    def test_progress_is_written_to_the_run_every_hundred_products(self):
        for n in range(120):
            make_product(self.set, name=f"Set {n} Booster Box", slug=f"set-{n}-box")
        run = ImportRun.objects.create(retailer=self.retailer)
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=150, request=api, pause=0, run=run)
        run.refresh_from_db()
        # The limit counts searches; the run reports the products it got through.
        self.assertEqual(run.offers_found, Product.objects.filter(ebay_checked_at__isnull=False).count())
        self.assertLessEqual(len(api.searches()), 150)

    def test_limit_counts_products_not_results(self):
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=1, request=api, pause=0)
        self.assertEqual(len(api.searches()), 1)


@override_settings(**KEYS)
class ImportTests(TestCase):
    def setUp(self):
        self.set = make_set(make_game())
        self.etb = make_product(self.set, name="Prismatic Evolutions Elite Trainer Box", ean="0820650853500")
        self.retailer = Retailer.objects.create(
            name="eBay", slug="ebay", website="https://www.ebay.co.uk/", source_type=Retailer.Source.EBAY
        )

    def test_import_creates_a_listing_with_postage_in_the_delivered_price(self):
        api = FakeApi([item("Pokemon Prismatic Evolutions Elite Trainer Box", price="79.99", postage="3.49")])
        with mock.patch.object(ebay, "http", api), mock.patch.object(ebay, "PAUSE", 0):
            run = run_import(self.retailer)
        self.assertEqual(run.error, "")
        listing = Listing.objects.get(retailer=self.retailer, product=self.etb)
        self.assertEqual(listing.price, Decimal("79.99"))
        self.assertEqual(listing.delivery_cost, Decimal("3.49"))
        self.assertEqual(listing.delivered_price, Decimal("83.48"))
        self.assertIn("campid=5339012345", listing.url)

    def test_a_partial_run_leaves_unchecked_products_alone(self):
        other = make_product(self.set, name="Prismatic Evolutions Booster Bundle", slug="pev-bundle")
        kept = make_listing(other, self.retailer, price="30.00")
        with mock.patch.object(ebay, "ebay_offers", return_value=[]):
            run_import(self.retailer)
        kept.refresh_from_db()
        self.assertEqual(kept.availability, Listing.Availability.IN_STOCK)

    def test_every_hourly_read_searches_its_share_of_the_day(self):
        """eBay's item lookup is refused to this application, so a price is kept up to date only by searching again.
        One run a morning left every eBay price hidden after four hours; the owner chose on 16 Nov 2026 to spread the
        day's searches over every hour ("Spread out, show 24h")."""
        ImportRun.objects.create(retailer=self.retailer, offers_found=10, finished_at=timezone.now() - datetime.timedelta(hours=1))
        api = FakeApi([item("Pokemon TCG Prismatic Evolutions Elite Trainer Box", price="79.99")])
        with mock.patch.object(ebay, "http", api), mock.patch.object(ebay, "PAUSE", 0):
            run = run_import(self.retailer)
        self.assertTrue(api.searches())   # a run an hour ago no longer holds this one back
        self.assertEqual((run.error, run.offers_found), ("", 1))
        # None of the day's searches left: nothing searched, and not a failed read, so eBay is not made to wait.
        Product.objects.filter(pk=self.etb.pk).update(ebay_checked_at=None)
        api = FakeApi([], searches_left=ebay.KEEP_BACK)
        with mock.patch.object(ebay, "http", api):
            run = run_import(self.retailer)
        self.assertEqual((run.error, api.searches()), ("", []))
        self.retailer.refresh_from_db()
        self.assertEqual(self.retailer.error_streak, 0)

    def test_an_hours_share_is_whats_left_over_the_hours_to_ebays_reset(self):
        now = timezone.now()
        reset = (now + datetime.timedelta(hours=10, minutes=30)).isoformat().replace("+00:00", "Z")
        with override_settings(RIPRAPTOR_EBAY_DAILY_LIMIT=4800):
            self.assertEqual(ebay.hourly_searches(2250, reset, now), (2250 - ebay.KEEP_BACK) // 11)
            self.assertEqual(ebay.hourly_searches(4950, reset, now), 200)   # never more than the day's limit an hour
            self.assertEqual(ebay.hourly_searches(30, reset, now), 0)
            self.assertEqual(ebay.hourly_searches(None, "", now), 200)
            soon = (now + datetime.timedelta(minutes=20)).isoformat()
            self.assertEqual(ebay.hourly_searches(150, soon, now), 100)   # the last hour before the reset takes the rest

    def test_a_late_read_takes_the_share_of_every_hour_it_missed(self):
        """The owner's eBay log, 23 Nov 2026: hourly reads four hours apart, about 1,200 of the 4,800 searches spent,
        and 1,663 of 2,076 eBay items in stock over a day old. A late read now spends what the missed ones would."""
        now = timezone.now()
        reset = (now + datetime.timedelta(hours=20, minutes=30)).isoformat().replace("+00:00", "Z")
        hour = lambda hours: now - datetime.timedelta(hours=hours)   # noqa: E731
        with override_settings(RIPRAPTOR_EBAY_DAILY_LIMIT=4800):
            # 4,500 left over 21 hours is 211 an hour; 4,800 a day is at most 200 an hour.
            self.assertEqual(ebay.hourly_searches(4500, reset, now, since=hour(1.1)), 200)          # on time: one hour's
            self.assertEqual(ebay.hourly_searches(4500, reset, now, since=hour(1.45)), 200)         # a little late: still one
            self.assertEqual(ebay.hourly_searches(4500, reset, now, since=hour(4)), 800)            # four hours: four hours'
            self.assertEqual(ebay.hourly_searches(4500, reset, now, since=None), 200)               # never read: one hour's
            self.assertEqual(ebay.hourly_searches(2000, reset, now, since=hour(4)), (2000 - ebay.KEEP_BACK) * 4 // 21)
            # Never more than the day's limit an hour for each hour missed, nor more than is left.
            self.assertEqual(ebay.hourly_searches(4950, "", now, since=hour(3)), 600)
            soon = (now + datetime.timedelta(minutes=50)).isoformat()
            self.assertEqual(ebay.hourly_searches(400, soon, now, since=hour(6)), 400 - ebay.KEEP_BACK)
            self.assertEqual(ebay.hourly_searches(30, reset, now, since=hour(6)), 0)

    def test_a_read_is_sized_from_the_last_good_read(self):
        self.retailer.last_ok_at = timezone.now() - datetime.timedelta(hours=4)
        self.retailer.save(update_fields=["last_ok_at"])
        with mock.patch.object(ebay, "hourly_searches", return_value=0) as sized, \
                mock.patch.object(ebay, "http", FakeApi([])):
            list(ebay.iter_ebay_offers(self.retailer))
        self.assertEqual(sized.call_args.kwargs["since"], self.retailer.last_ok_at)

    def test_old_empty_skip_runs_do_not_block_the_fetch(self):
        # What the server holds now: a stack of empty runs from hourly skips, the newest minutes old.
        for hours in (3, 2, 1):
            ImportRun.objects.create(retailer=self.retailer, finished_at=timezone.now() - datetime.timedelta(hours=hours))
        api = FakeApi([item("Pokemon TCG Prismatic Evolutions Elite Trainer Box", price="79.99")])
        with mock.patch.object(ebay, "http", api):
            run_import(self.retailer)
        self.assertTrue(api.searches())

    def test_missing_keys_are_reported_not_raised(self):
        with override_settings(RIPRAPTOR_EBAY_APP_ID=""):
            run = run_import(self.retailer)
        self.assertIn("RIPRAPTOR_EBAY_APP_ID", run.error)

    def test_setup_shops_adds_ebay_only_with_keys(self):
        self.retailer.delete()
        out = StringIO()
        with override_settings(RIPRAPTOR_EBAY_APP_ID=""):
            call_command("setup_shops", stdout=out)
        self.assertFalse(Retailer.objects.filter(slug="ebay").exists())
        call_command("setup_shops", stdout=out)
        self.assertEqual(Retailer.objects.get(slug="ebay").source_type, Retailer.Source.EBAY)
        self.assertEqual(Product.objects.count(), 1)


class HttpRetryTests(TestCase):
    def test_a_reset_connection_is_retried_then_succeeds(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return b'{"ok": 1}'
        calls = {"n": 0}

        def opener(request, timeout=30):
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionResetError(104, "Connection reset by peer")
            return Response()

        with mock.patch("urllib.request.urlopen", opener), mock.patch("time.sleep"):
            self.assertEqual(ebay.http("https://api.ebay.com/x", {}), {"ok": 1})
        self.assertEqual(calls["n"], 3)

    def test_a_connection_that_never_comes_back_is_an_error(self):
        def opener(request, timeout=30):
            raise ConnectionResetError(104, "Connection reset by peer")

        with mock.patch("urllib.request.urlopen", opener), mock.patch("time.sleep"):
            with self.assertRaises(ebay.EbayError):
                ebay.http("https://api.ebay.com/x", {})


class ThisProductTests(TestCase):
    def setUp(self):
        self.game = make_game(name="Star Wars Unlimited", slug="star-wars-unlimited", search_aliases="swu")
        self.set = make_set(self.game, name="Jump to Lightspeed", slug="jtl", code="JTL")
        self.box = make_product(self.set, name="Jump To Lightspeed Booster Box", slug="jtl-box", product_type="booster_box")
        self.pack = make_product(self.set, name="Jump to Lightspeed Booster Pack", slug="jtl-pack", product_type="booster_pack")
        self.han = make_product(self.set, name="Jump to Lightspeed Spotlight Deck Han Solo", slug="jtl-han", product_type="deck")
        self.spotlight = make_product(self.set, name="Jump to Lightspeed Spotlight Deck", slug="jtl-spot", product_type="deck")
        self.specifics = ebay.Specifics(Product.objects.values_list("pk", "name"))

    def ok(self, product, title):
        return ebay.is_this_product(product, title, self.specifics)

    def test_padded_seller_titles_are_accepted(self):
        self.assertTrue(self.ok(self.box, "Star Wars Unlimited Jump to Lightspeed : Sealed Booster Box of 24 Packs"))
        self.assertTrue(self.ok(self.han, "Star Wars: Unlimited - Jump to Lightspeed Spotlight Deck : Han Solo"))
        self.assertTrue(self.ok(self.box, "Star Wars Unlimited Jump to Lightspeed Booster Display - English New"))

    def test_the_wrong_thing_is_refused(self):
        self.assertFalse(self.ok(self.box, "Star Wars Unlimited Jump to Lightspeed Booster Pack x3"))
        self.assertFalse(self.ok(self.pack, "Star Wars Unlimited Jump to Lightspeed 5 Booster Packs sealed"))
        self.assertFalse(self.ok(self.pack, "Star Wars Unlimited Jump to Lightspeed Booster Pack Japanese"))
        self.assertFalse(self.ok(self.box, "Jump to Lightspeed Booster Box Sleeves 60 pack"))
        self.assertFalse(self.ok(self.box, "Jump to Lightspeed Booster Box Play Mat"))
        self.assertFalse(self.ok(self.han, "Star Wars Unlimited Jump to Lightspeed Spotlight Deck Display (6)"))
        self.assertFalse(self.ok(self.han, "Jump to Lightspeed Spotlight Deck Han Solo (Deck Only)"))
        self.assertFalse(self.ok(self.box, "Jump to Lightspeed Booster Box 20 tokens from the box"))

    def test_stickers_and_too_short_names_are_refused(self):
        self.assertFalse(self.ok(self.han, "Jump to Lightspeed Spotlight Deck Han Solo Sticker Collection"))
        short = make_product(self.set, name="151 Booster Pack", slug="151-pack", product_type="booster_pack")
        self.assertFalse(self.ok(short, "Pokemon Collect 151: Surprise Slim Booster Pack 151C Sealed"))

    def test_a_more_specific_product_of_ours_keeps_its_listing(self):
        self.assertFalse(self.ok(self.spotlight, "Star Wars Unlimited Jump to Lightspeed Spotlight Deck Han Solo"))
        self.assertTrue(self.ok(self.han, "Star Wars Unlimited Jump to Lightspeed Spotlight Deck Han Solo"))

    def test_queries_lead_with_the_game_and_fall_back_to_a_plainer_name(self):
        football = make_game(name="Football cards", slug="football", search_aliases="")
        tin = make_product(make_set(football, name="WSL", slug="wsl", code="WSL"),
                           name="Women's WSL Eternity 2025/26 Official Trading Card Hobby Box (Soccer)", slug="wsl-box",
                           product_type="booster_box")
        self.assertEqual(ebay.search_queries(self.box)[0], "Star Wars Unlimited Jump To Lightspeed Booster Box")
        queries = ebay.search_queries(tin)
        self.assertEqual(queries[0], "Women's WSL Eternity 2025/26 Official Trading Card Hobby Box (Soccer)")
        self.assertEqual(queries[1], "Women's WSL Eternity 2025/26 Hobby Box")


@override_settings(**KEYS)
class FallbackSearchTests(TestCase):
    def setUp(self):
        self.set = make_set(make_game())
        self.retailer = Retailer.objects.create(
            name="eBay", slug="ebay", website="https://www.ebay.co.uk/", source_type=Retailer.Source.EBAY
        )

    def test_a_barcode_with_no_results_falls_back_to_the_name(self):
        product = make_product(self.set, name="Prismatic Evolutions Booster Bundle", slug="pev-bundle",
                               product_type="bundle", ean="0196214108325")
        state = {"n": 0}
        real = FakeApi([item("Pokemon TCG Prismatic Evolutions Booster Bundle", price="29.99")])

        def api(url, headers, data=None):
            if url.startswith(ebay.SEARCH_URL):
                state["n"] += 1
                if "gtin=" in url:
                    return {}
            return real(url, headers, data)

        offers = ebay.ebay_offers(self.retailer, limit=5, request=api, pause=0)
        self.assertEqual([o.product_pk for o in offers], [product.pk])
        self.assertEqual(state["n"], 2)

    def test_a_listing_far_below_the_shops_price_is_refused(self):
        from .testing import make_retailer

        magic = make_set(make_game("Magic: The Gathering", "magic-the-gathering"), name="The Hobbit", slug="the-hobbit")
        bundle = make_product(magic, name="The Hobbit Bundle", slug="hobbit-bundle", product_type="bundle")
        make_listing(bundle, make_retailer("Shop"), price="50.00")
        api = FakeApi([
            item("MTG The Hobbit Bundle 50 card bundle", price="8.66", item_id="v1|1|0"),
            item("Magic The Gathering The Hobbit Bundle Sealed", price="46.00", item_id="v1|2|0"),
        ])
        offers = ebay.ebay_offers(self.retailer, limit=5, request=api, pause=0)
        self.assertEqual([(o.product_pk, o.price) for o in offers], [(bundle.pk, Decimal("46.00"))])

    def test_a_sold_out_shop_still_sets_the_floor(self):
        from .testing import make_retailer

        pack = make_product(self.set, name="Darkness Ablaze Booster Pack", slug="da-pack", product_type="booster_pack")
        make_listing(pack, make_retailer("Shop"), price="3.95", delivery="3.95",
                     availability=Listing.Availability.OUT_OF_STOCK)
        api = FakeApi([
            item("Pokemon Darkness Ablaze Booster Pack", price="1.36", item_id="v1|1|0"),
            item("Pokemon TCG Darkness Ablaze Booster Pack Sealed", price="5.50", item_id="v1|2|0"),
        ])
        offers = ebay.ebay_offers(self.retailer, limit=5, request=api, pause=0)
        self.assertEqual([(o.product_pk, o.price) for o in offers], [(pack.pk, Decimal("5.50"))])

    def test_a_known_listing_now_too_cheap_is_replaced_by_the_genuine_one_the_search_finds(self):
        from .testing import make_retailer

        pack = make_product(self.set, name="Darkness Ablaze Booster Pack", slug="da-pack", product_type="booster_pack")
        make_listing(pack, make_retailer("Shop"), price="4.95", availability=Listing.Availability.OUT_OF_STOCK)
        make_listing(pack, self.retailer, price="1.36", url="https://www.ebay.co.uk/itm/1?campid=1")
        cheap = item("Pokemon Darkness Ablaze Booster Pack", price="1.36", item_id="v1|1|0")
        api = FakeApi([item("Pokemon TCG Darkness Ablaze Booster Pack Sealed", price="5.50", item_id="v1|2|0")],
                      items=[cheap])
        offers = ebay.ebay_offers(self.retailer, limit=5, request=api, pause=0)
        self.assertEqual([(o.product_pk, o.price, o.availability) for o in offers], [
            (pack.pk, Decimal("5.50"), Listing.Availability.IN_STOCK),
        ])
        self.assertEqual(len(api.searches()), 1)

    def test_a_known_listing_in_another_language_is_taken_off_when_its_product_is_searched(self):
        pack = make_product(self.set, name="30th Celebration Booster Pack", slug="30th-pack", product_type="booster_pack")
        make_listing(pack, self.retailer, price="5.44", url="https://www.ebay.co.uk/itm/1?campid=1")
        chinese = item("CHS Pokémon TCG 30th Celebration Booster Pack", price="5.44", item_id="v1|1|0")
        api = FakeApi([chinese])
        offers = ebay.ebay_offers(self.retailer, limit=5, request=api, pause=0)
        self.assertEqual([(o.product_pk, o.availability) for o in offers], [(pack.pk, Listing.Availability.OUT_OF_STOCK)])

    def test_an_ebay_item_on_a_product_taken_off_the_site_goes_out_of_stock(self):
        """Only the site's products are searched, so an item on one taken off it was never checked again and kept
        the eBay health page behind (one unchecked for ten days, 24 Nov 2026)."""
        gone = make_product(self.set, name="Gone Booster Box", slug="gone-box")
        row = make_listing(gone, self.retailer, price="50.00", url="https://www.ebay.co.uk/itm/8?campid=1")
        Product.objects.filter(pk=gone.pk).update(is_active=False)
        ebay.ebay_offers(self.retailer, limit=0, request=FakeApi([]), pause=0)
        row.refresh_from_db()
        self.assertEqual(row.availability, Listing.Availability.OUT_OF_STOCK)

    def test_tidy_removes_a_chinese_pack_and_asks_ebay_nothing(self):
        pack = make_product(self.set, name="30th Celebration Booster Pack", slug="30th-pack", product_type="booster_pack")
        chinese = make_listing(pack, self.retailer, price="5.44", url="https://www.ebay.co.uk/itm/1?campid=1",
                               title="CHS Pokémon TCG 30th Celebration Booster Pack")
        etb = make_product(self.set, name="Prismatic Evolutions Elite Trainer Box", slug="pev-etb")
        english = make_listing(etb, self.retailer, price="80.00", url="https://www.ebay.co.uk/itm/2?campid=1",
                               title="Pokemon TCG Prismatic Evolutions Elite Trainer Box")
        api = FakeApi([])
        out = StringIO()
        with mock.patch.object(ebay, "http", api), mock.patch.object(ebay, "PAUSE", 0):
            call_command("tidy_listings", stdout=out)
        english.refresh_from_db()
        # Another language is not the product: its row goes, so the next eBay search can find the English pack.
        self.assertFalse(Listing.objects.filter(pk=chinese.pk).exists())
        self.assertIn("removed: 30th Celebration Booster Pack <- eBay CHS Pokémon TCG 30th Celebration Booster Pack",
                      out.getvalue())
        self.assertEqual(english.availability, Listing.Availability.IN_STOCK)
        self.assertEqual(api.calls, [])

    def test_language_shorthand_and_foreign_script_are_another_edition(self):
        pack = make_product(self.set, name="30th Celebration Booster Pack", slug="30th-pack", product_type="booster_pack")
        jp = make_product(self.set, name="Japanese Pokemon: Abyss Eye Booster Pack", slug="abyss-jp", product_type="booster_pack")
        for title in ("CHS Pokémon TCG 30th Celebration Booster Pack", "Pokemon 30th Celebration Booster Pack (CHS) Sealed",
                      "Pokemon 30th Celebration Booster Pack S-Chinese", "Pokemon 30th Celebration Booster Pack JPN",
                      "宝可梦 Pokemon 30th Celebration Booster Pack", "Pokemon TCG 30th Celebration Booster Pack KOR",
                      "Pokemon 30th Celebration JP Booster Pack"):
            self.assertTrue(ebay.junk(pack, title), title)
        # "SC" is also Shiny Collection, and an all-capitals "KOR" may be Magic's Kor.
        self.assertFalse(ebay.junk(pack, "Pokemon 30th Celebration Booster Pack (SC) Sealed"))
        self.assertFalse(ebay.junk(pack, "Pokemon TCG 30th Celebration Booster Pack English Sealed"))
        self.assertFalse(ebay.junk(pack, "Pokemon TCG 30th Celebration Booster Pack TCG Sealed"))
        self.assertFalse(ebay.junk(jp, "Pokemon Abyss Eye Booster Pack JPN Sealed"))
        self.assertFalse(ebay.junk(jp, "ポケモン Pokemon Abyss Eye Booster Pack Japanese"))
        self.assertTrue(ebay.junk(jp, "Pokemon Abyss Eye Booster Pack CHS"))

    def test_the_import_keeps_the_ebay_title_and_tidy_removes_one_the_rules_now_refuse(self):
        from io import StringIO

        from django.core.management import call_command

        pack = make_product(self.set, name="XY Breakpoint Booster Pack", slug="xy-bp-pack", product_type="booster_pack")
        api = FakeApi([item("Pokemon XY Breakpoint Booster Pack Sealed", price="9.00", item_id="v1|1|0")])
        with mock.patch.object(ebay, "http", api), mock.patch.object(ebay, "PAUSE", 0):
            run_import(self.retailer)
        listing = Listing.objects.get(retailer=self.retailer, product=pack)
        self.assertEqual(listing.title, "Pokemon XY Breakpoint Booster Pack Sealed")
        # A match saved before the rule existed: its title now fails, so the tidy-up hides it.
        Listing.objects.filter(pk=listing.pk).update(title="Pokemon XY Breakpoint Sampling Pack Booster Pack NEW and SEALED")
        call_command("tidy_listings", stdout=StringIO())
        self.assertFalse(Listing.objects.filter(pk=listing.pk).exists())

    def test_tidy_hides_an_ebay_price_far_under_the_shops(self):
        from io import StringIO

        from django.core.management import call_command

        from .testing import make_retailer

        pack = make_product(self.set, name="Darkness Ablaze Booster Pack", slug="da-pack", product_type="booster_pack")
        make_listing(pack, make_retailer("Shop"), price="3.95", delivery="3.95",
                     availability=Listing.Availability.OUT_OF_STOCK)
        cheap = make_listing(pack, self.retailer, price="1.36", url="https://www.ebay.co.uk/itm/1?campid=1")
        fair = make_product(self.set, name="Darkness Ablaze Elite Trainer Box", slug="da-etb")
        make_listing(fair, make_retailer("Other"), price="60.00")
        kept = make_listing(fair, self.retailer, price="45.00", url="https://www.ebay.co.uk/itm/2?campid=1")
        with mock.patch.object(ebay, "http", FakeApi([])), mock.patch.object(ebay, "PAUSE", 0):
            call_command("tidy_listings", stdout=StringIO())
        cheap.refresh_from_db()
        kept.refresh_from_db()
        self.assertEqual(cheap.availability, Listing.Availability.OUT_OF_STOCK)
        self.assertEqual(kept.availability, Listing.Availability.IN_STOCK)

    def test_tidy_hiding_an_ebay_price_clears_the_lists_inside_the_window(self):
        from .testing import cache_lists, inside_the_cache_window, lists_due, make_retailer

        pack = make_product(self.set, name="Darkness Ablaze Booster Pack", slug="da-pack", product_type="booster_pack")
        make_listing(pack, make_retailer("Shop"), price="3.95", delivery="3.95",
                     availability=Listing.Availability.OUT_OF_STOCK)
        make_listing(pack, self.retailer, price="1.36", url="https://www.ebay.co.uk/itm/1?campid=1")
        inside_the_cache_window(self)
        cache_lists()
        with mock.patch.object(ebay, "http", FakeApi([])), mock.patch.object(ebay, "PAUSE", 0):
            call_command("tidy_listings", stdout=StringIO())
        self.assertTrue(lists_due())

    def test_single_cards_from_a_product_are_not_the_product(self):
        # The Holiday Calendar's cheapest price on 24 Oct 2026 was two of its promo cards on eBay.
        calendar = make_product(self.set, name="Holiday Calendar 2025", slug="holiday-2025", product_type="collection_box")
        for title in ("*SEALED* Pokémon TCG 2025 Holiday Calendar Eevee 133/165 Pikachu 025/165",
                      "Pokemon 2025 Holiday Calendar Pikachu PSA 10", "Pokemon Holiday Calendar 2025 Snorlax Reverse Holo",
                      "Holiday Calendar 2025 Eevee Illustration Rare Near Mint"):
            self.assertTrue(ebay.junk(calendar, title), title)
        for title in ("Pokemon TCG 2025 Holiday Calendar Brand New Sealed", "1x Pokemon Holiday Calendar 2025 Sealed",
                      "Pokemon Holiday Calendar 2025 Released 07/11/2025 Factory Sealed"):
            self.assertFalse(ebay.junk(calendar, title), title)
        pack = make_product(self.set, name="Surging Sparks Booster Pack", slug="ssp-pack", product_type="booster_pack")
        self.assertFalse(ebay.junk(pack, "Pokemon Surging Sparks Single Booster Pack Sealed"))

    def test_tidy_removes_a_single_card_and_takes_its_price_out_of_the_record(self):
        from .models import DailyLowestPrice

        calendar = make_product(self.set, name="Holiday Calendar 2025", slug="holiday-2025", product_type="collection_box")
        cards = make_listing(calendar, self.retailer, price="19.36", delivery="2.72", url="https://www.ebay.co.uk/itm/3?campid=1",
                             title="*SEALED* Pokémon TCG 2025 Holiday Calendar Eevee 133/165 Pikachu 025/165")
        today = timezone.localdate()
        for back, price in ((40, "44.99"), (2, "22.08"), (1, "22.08"), (0, "22.08")):
            DailyLowestPrice.objects.create(product=calendar, date=today - datetime.timedelta(days=back), price=Decimal(price))
        with mock.patch.object(ebay, "http", FakeApi([])), mock.patch.object(ebay, "PAUSE", 0):
            call_command("tidy_listings", stdout=StringIO())
        self.assertFalse(Listing.objects.filter(pk=cards.pk).exists())
        self.assertEqual(list(DailyLowestPrice.objects.filter(product=calendar).values_list("price", flat=True)),
                         [Decimal("44.99")])
        self.assertNotIn("£22.08", self.client.get(calendar.get_absolute_url()).content.decode())

    def test_check_command_shows_the_pick_and_why_others_were_refused(self):
        from io import StringIO

        from django.core.management import call_command

        from .testing import make_retailer

        pack = make_product(self.set, name="Darkness Ablaze Booster Pack", slug="da-pack", product_type="booster_pack")
        make_listing(pack, make_retailer("Shop"), price="3.95", delivery="3.95",
                     availability=Listing.Availability.OUT_OF_STOCK)
        api = FakeApi([
            item("Pokemon Darkness Ablaze Booster Pack", price="1.36", item_id="v1|1|0"),
            item("Pokemon Darkness Ablaze Booster Pack X1 Sealed New choose your artwork", price="5.99", item_id="v1|2|0"),
            item("Pokemon Darkness Ablaze Sleeved Booster Pack x3", price="17.00", item_id="v1|3|0"),
            item("Pokemon Darkness Ablaze Sampling Pack Booster Pack NEW and SEALED", price="12.94", item_id="v1|8|0"),
            item("Pokemon Darkness Ablaze 3 Card Sample Booster Pack", price="4.50", item_id="v1|9|0"),
            item("50 X Darkness Ablaze Booster Pack TCGO Codes Pokemon Trading Card Game Online", price="3.48", item_id="v1|4|0"),
            item("1x Pokemon Sword & Darkness Ablaze Fun Pack New Sealed Booster Pack UK", price="4.16", item_id="v1|5|0"),
            item("Pokémon - Sword & Shield - Darkness Ablaze - Booster x2", price="18.85", item_id="v1|6|0"),
        ])
        out = StringIO()
        with mock.patch.object(ebay, "http", api), \
                mock.patch.object(ebay, "credentials", return_value=("a", "c", "5339000000")):
            call_command("ebay_check", "https://ripraptor.com/products/da-pack/", stdout=out)
        text = out.getvalue()
        self.assertIn("PICK    £5.99  Pokemon Darkness Ablaze Booster Pack X1 Sealed", text)
        self.assertIn("too cheap to be the sealed product (under £3.16)", text)
        self.assertEqual(text.count("a multi-buy, an online code, a part, another language or plainly another product"), 6)

    def test_check_command_says_when_the_allowance_is_spent(self):
        from io import StringIO

        from django.core.management import call_command

        make_product(self.set, name="Darkness Ablaze Booster Pack", slug="da-pack", product_type="booster_pack")
        out = StringIO()
        with mock.patch.object(ebay, "http", FakeApi([], searches_left=0)), \
                mock.patch.object(ebay, "credentials", return_value=("a", "c", "5339000000")):
            call_command("ebay_check", "da-pack", stdout=out)
        self.assertIn("searches for today are used up", out.getvalue())

    def test_coverage_report(self):
        from io import StringIO

        from django.core.management import call_command

        a = make_product(self.set, name="Prismatic Evolutions Booster Bundle", slug="pev-bundle", product_type="bundle")
        b = make_product(self.set, name="Prismatic Evolutions Elite Trainer Box", slug="pev-etb")
        Product.objects.filter(pk__in=[a.pk, b.pk]).update(ebay_checked_at=timezone.now())
        make_listing(a, self.retailer, price="29.99", url="https://www.ebay.co.uk/itm/1")
        out = StringIO()
        call_command("ebay_report", stdout=out)
        text = out.getvalue()
        self.assertIn("Matched on eBay:             1 (50% of those looked up)", text)
        self.assertIn("Looked up on eBay:           2", text)


class ImportOrderTests(TestCase):
    def test_marketplaces_are_read_before_the_shops(self):
        from io import StringIO

        from django.core.management import call_command

        from .testing import make_retailer

        make_retailer("Aardvark Cards", source_type=Retailer.Source.SHOPIFY, source_url="https://a.example/")
        Retailer.objects.create(name="eBay", slug="ebay", website="https://www.ebay.co.uk/", source_type=Retailer.Source.EBAY)
        order = []

        def fake_run(retailer, feed_path=None):
            order.append(retailer.name)
            return ImportRun.objects.create(retailer=retailer, finished_at=timezone.now())

        with mock.patch("catalogue.management.commands.import_prices.run_import", fake_run):
            out = StringIO()
            call_command("import_prices", stdout=out)
        self.assertEqual(order, ["eBay", "Aardvark Cards"])
        self.assertRegex(out.getvalue(), r"eBay: 0 offers, 0 listings updated in \d+s")


@override_settings(**KEYS)
class SaveAsFoundTests(TestCase):
    def setUp(self):
        self.set = make_set(make_game())
        self.retailer = Retailer.objects.create(
            name="eBay", slug="ebay", website="https://www.ebay.co.uk/", source_type=Retailer.Source.EBAY
        )
        self.etb = make_product(self.set, name="Prismatic Evolutions Elite Trainer Box", slug="pev-etb")
        self.bundle = make_product(self.set, name="Prismatic Evolutions Booster Bundle", slug="pev-bundle", product_type="bundle")

    def test_prices_found_before_an_interruption_are_kept(self):
        searches = {"n": 0}
        base = FakeApi([])

        def api(url, headers, data=None):
            if url.startswith(ebay.SEARCH_URL):
                searches["n"] += 1
                if searches["n"] == 1:
                    return {"itemSummaries": [item("Pokemon TCG Prismatic Evolutions Booster Bundle", price="29.99")]}
                raise KeyboardInterrupt   # the run is stopped part-way
            return base(url, headers, data)

        with mock.patch.object(ebay, "http", api), mock.patch.object(ebay, "PAUSE", 0):
            with self.assertRaises(KeyboardInterrupt):
                run_import(self.retailer)
        # The first price was saved before the stop.
        self.assertEqual(Listing.objects.get(retailer=self.retailer).product, self.bundle)
        # The interrupted run did not finish, so it does not count as today's fetch.
        self.assertFalse(ImportRun.objects.filter(retailer=self.retailer, finished_at__isnull=False).exists())


@override_settings(**KEYS)
class RunTimeTests(TestCase):
    """A run stops by itself before the background reader's limit, so it never counts as failed."""

    def setUp(self):
        self.set = make_set(make_game())
        self.retailer = Retailer.objects.create(
            name="eBay", slug="ebay", website="https://www.ebay.co.uk/", source_type=Retailer.Source.EBAY
        )
        for n in range(6):
            make_product(self.set, name=f"Set {n} Booster Box", slug=f"set-{n}-box")

    def test_a_run_stops_starting_lookups_once_its_time_is_used_and_keeps_what_it_found(self):
        api = FakeApi([])
        ticks = iter(range(0, 10_000, 600))   # ten minutes pass between each look at the clock
        offers = ebay.ebay_offers(self.retailer, limit=100, request=api, pause=0, clock=lambda: next(ticks))
        self.assertEqual(offers, [])
        # 45 minutes: the start, then products at 10, 20, 30 and 40 minutes; the clock reads 50 before the fifth.
        # Each is searched by name, then by its plainer name when eBay finds nothing.
        self.assertEqual(Product.objects.filter(ebay_checked_at__isnull=False).count(), 4)
        self.assertEqual(len(api.searches()), 8)

    def test_the_run_finishes_as_a_good_read_and_tomorrow_starts_with_the_rest(self):
        api = FakeApi([])
        ticks = iter(range(0, 10_000, 600))
        now = [0]

        def clock():
            # Only the eBay read's own looks at the clock move it on: logging, the run log and the list caches read it
            # too, as often as the run's log lines and caches happen to need, so the count of products was 3 on some
            # runs and 4 on others (16 Dec 2026).
            if sys._getframe(1).f_code.co_filename.endswith("ebay.py"):
                now[0] = next(ticks)
            return now[0]

        with mock.patch.object(ebay, "http", api), mock.patch.object(ebay.time, "monotonic", clock), \
                mock.patch.object(ebay, "PAUSE", 0):
            run = run_import(self.retailer)
        self.assertEqual(run.error, "")
        self.assertIsNotNone(run.finished_at)
        from urllib.parse import parse_qs, urlsplit

        looked_up = set(Product.objects.filter(ebay_checked_at__isnull=False).values_list("name", flat=True))
        self.assertEqual(len(looked_up), 4)
        api = FakeApi([])
        ebay.ebay_offers(self.retailer, limit=4, request=api, pause=0)   # the limit counts searches: two each
        searched = {parse_qs(urlsplit(url).query)["q"][0].removeprefix("Pokemon ") for url in api.searches()}
        not_reached = set(Product.objects.values_list("name", flat=True)) - looked_up
        self.assertEqual(len(not_reached), 2)
        self.assertEqual(searched, not_reached)

    def test_name_cleaning_is_remembered_and_gives_the_same_answers(self):
        from .matching import _words, expand, score, words

        # Both caches emptied: what earlier tests left in them decided whether a name was cleaned again here.
        expand.cache_clear()
        _words.cache_clear()
        self.assertEqual(words("Pokémon Surging Sparks ETB"), ["surging", "sparks", "elite", "trainer", "box"])
        listed = words("Pokémon Surging Sparks ETB")
        listed.append("changed")   # a caller changing its copy never changes the next answer
        self.assertEqual(words("Pokémon Surging Sparks ETB"), ["surging", "sparks", "elite", "trainer", "box"])
        self.assertEqual(score("Surging Sparks Elite Trainer Box", "Pokemon Surging Sparks ETB New"), 100)
        # The same name three times: cleaned once, remembered twice.
        self.assertGreaterEqual(_words.cache_info().hits, 2)


@override_settings(**KEYS)
class WrongItemTests(TestCase):
    """eBay listings 41626 and 41627: one Future Flash SV4M box on our Scarlet ex SV1S and Violet ex SV1V boxes;
    28790: a Dragon Ball BT26 pack on our Magic Ultimate Masters pack."""

    def setUp(self):
        self.retailer = Retailer.objects.create(
            name="eBay", slug="ebay", website="https://www.ebay.co.uk/", source_type=Retailer.Source.EBAY
        )
        pokemon = make_set(make_game(), name="Scarlet ex", slug="scarlet-ex", code="SV1S")
        self.scarlet = make_product(pokemon, name="Japanese TCG: Scarlet ex SV1S Japanese Booster Box", slug="sv1s",
                                    product_type="booster_box")
        self.violet = make_product(pokemon, name="Japanese TCG: Violet ex SV1V Japanese Booster Box", slug="sv1v",
                                   product_type="booster_box")

    def test_a_title_with_another_set_code_or_game_is_refused(self):
        future = item("Pokemon TCG Scarlet Violet Future Flash SV4M  new  Booster Box Japanese Edition", price="70")
        self.assertTrue(ebay.junk(self.scarlet, future["title"]))
        offers = ebay.ebay_offers(self.retailer, limit=5, request=FakeApi([future]), pause=0)
        self.assertEqual(offers, [])
        magic = make_set(make_game("Magic: The Gathering", "magic-the-gathering"), name="Ultimate Masters", slug="uma")
        masters = make_product(magic, name="Ultimate Masters Booster Pack", slug="uma-pack", product_type="booster_pack")
        self.assertTrue(ebay.junk(masters, "Dragon ball super masters TCG Ultimate Advent booster pack factory sealed BT26"))

    def test_a_toy_with_the_games_name_is_not_the_card_product(self):
        """The owner, 16 Nov 2026, of the Holiday Calendar 2024 card box at £31.90 on eBay: "These aren't the same
        thing". It was Jazwares' figure advent calendar."""
        holiday = make_set(self.scarlet.game, name="Holiday 2024", slug="holiday-2024")
        calendar = make_product(holiday, name="Holiday Calendar 2024", slug="holiday-calendar-2024",
                                product_type="collection_box")
        self.assertTrue(ebay.junk(calendar, "Pokémon 2024 Holiday Advent Calendar Jazwares 24 Gifts 58 Pieces New Sealed"))
        self.assertTrue(ebay.junk(calendar, "Pokemon Holiday Advent Calendar 2024 Figures Sealed"))
        self.assertFalse(ebay.junk(calendar, "Pokemon TCG Holiday Calendar 2024 New Sealed"))
        figure_box = make_product(holiday, name="Paldea Figure Collection", slug="paldea-figure-collection",
                                  product_type="collection_box")
        self.assertFalse(ebay.junk(figure_box, "Pokemon TCG Paldea Figure Collection Box Sealed"))   # it says figure too

    def test_one_ebay_listing_stays_on_one_product(self):
        url = "https://www.ebay.co.uk/itm/336645392554"
        make_listing(self.scarlet, self.retailer, url=url, price="70.00")
        make_listing(self.violet, self.retailer, url=url, price="70.00")
        # Searched after Scarlet, and due again: a product on eBay is searched again after ebay.KNOWN_EVERY.
        Product.objects.filter(pk=self.violet.pk).update(ebay_checked_at=timezone.now() - ebay.KNOWN_EVERY)
        both = item("Pokemon Scarlet ex SV1S Japanese Booster Box", price="70", item_id="v1|336645392554|0")
        api = FakeApi([both], items=[both])
        offers = ebay.ebay_offers(self.retailer, limit=5, request=api, pause=0)
        live = [o for o in offers if o.availability != Listing.Availability.OUT_OF_STOCK]
        self.assertEqual([o.product_pk for o in live], [self.scarlet.pk])
        self.assertEqual([o.product_pk for o in offers if o not in live], [self.violet.pk])


@override_settings(**KEYS)
class SellerTests(TestCase):
    """What eBay says of an item and its seller (the owner, 3 Nov 2026: "Do we acknowledge verified sellers on ebay or
    ones who authenticate?"): a seller needs enough ratings, and eBay's Authenticity Guarantee, Top Rated Plus or a
    business seller shows on the eBay row in plain words. Nothing is said that eBay did not say."""

    def setUp(self):
        self.set = make_set(make_game())
        self.product = make_product(self.set, name="Prismatic Evolutions Elite Trainer Box", slug="pev-etb",
                                    ean="0820650853500")
        self.retailer = Retailer.objects.create(
            name="eBay", slug="ebay", website="https://www.ebay.co.uk/", source_type=Retailer.Source.EBAY)

    def offer(self, **extra):
        row = item("Pokemon Prismatic Evolutions Elite Trainer Box")
        seller = extra.pop("seller", {})
        row["seller"].update(seller)
        row.update(extra)
        return ebay.item_offer(row, self.product, Offer)

    def test_a_seller_with_too_few_ratings_is_skipped_and_one_eBay_gives_no_count_for_is_not(self):
        self.assertIsNone(self.offer(seller={"feedbackScore": 12, "feedbackPercentage": "100.0"}))
        self.assertIsNone(self.offer(seller={"feedbackScore": ebay.MIN_RATINGS - 1}))
        self.assertIsNotNone(self.offer(seller={"feedbackScore": ebay.MIN_RATINGS}))
        self.assertIsNotNone(self.offer())   # no count given: the percentage alone decides, as before
        self.assertIsNone(self.offer(seller={"feedbackScore": 5000, "feedbackPercentage": "90.0"}))

    def test_the_note_is_eBays_own_word_the_strongest_first(self):
        note = Listing.SellerNote
        self.assertEqual(self.offer().seller_note, note.NONE)
        self.assertEqual(self.offer(seller={"sellerAccountType": "INDIVIDUAL"}).seller_note, note.NONE)
        self.assertEqual(self.offer(seller={"sellerAccountType": "BUSINESS"}).seller_note, note.BUSINESS)
        self.assertEqual(self.offer(topRatedBuyingExperience=True, seller={"sellerAccountType": "BUSINESS"}).seller_note,
                         note.TOP_RATED)
        self.assertEqual(self.offer(topRatedBuyingExperience=False).seller_note, note.NONE)
        self.assertEqual(self.offer(qualifiedPrograms=["EBAY_PLUS", "AUTHENTICITY_GUARANTEE"],
                                    topRatedBuyingExperience=True).seller_note, note.AUTHENTICITY)
        self.assertEqual(self.offer(qualifiedPrograms=["AUTHENTICITY_VERIFICATION"]).seller_note, note.NONE)

    def test_the_read_saves_it_and_the_next_read_changes_or_clears_it(self):
        found = item("Pokemon Prismatic Evolutions Elite Trainer Box", price="79.99", postage="3.49")
        found["topRatedBuyingExperience"] = True
        with mock.patch.object(ebay, "http", FakeApi([found])), mock.patch.object(ebay, "PAUSE", 0):
            run_import(self.retailer)
        listing = Listing.objects.get(retailer=self.retailer, product=self.product)
        self.assertEqual(listing.seller_note, Listing.SellerNote.TOP_RATED)
        from .importers import apply_offers

        apply_offers(self.retailer, [Offer(title=listing.title, url=listing.url, price=Decimal("79.99"),
                                           delivery=Decimal("3.49"), product_pk=self.product.pk, seller_note="")])
        listing.refresh_from_db()
        self.assertEqual(listing.seller_note, "")
        apply_offers(self.retailer, [Offer(title=listing.title, url=listing.url, price=Decimal("79.99"),
                                           delivery=Decimal("3.49"), product_pk=self.product.pk,
                                           seller_note=Listing.SellerNote.BUSINESS)])
        apply_offers(self.retailer, [Offer(title=listing.title, url=listing.url, price=Decimal("79.99"),
                                           delivery=Decimal("3.49"), product_pk=self.product.pk)])   # not eBay's: left
        listing.refresh_from_db()
        self.assertEqual(listing.seller_note, Listing.SellerNote.BUSINESS)

    def test_the_product_page_says_it_on_the_eBay_row_in_plain_words(self):
        from .testing import make_retailer

        listing = make_listing(self.product, self.retailer, price="70.00")
        Listing.objects.filter(pk=listing.pk).update(seller_note=Listing.SellerNote.AUTHENTICITY)
        make_listing(self.product, make_retailer("Harbour Games"), price="80.00")
        cache.clear()
        html = self.client.get(self.product.get_absolute_url()).content.decode()
        self.assertIn('<span class="offer__name">eBay</span>\n    <span class="offer__seller">Authenticity Guarantee</span>',
                      html)
        self.assertEqual(html.count('class="offer__seller"'), 1)   # never on a shop's row


@override_settings(**KEYS)
class SellerStandingTests(TestCase):
    """The eBay seller's name, positive feedback and ratings, from eBay's own answer, on the row and under Buy now. The
    owner, 12 Nov 2026: "are we putting the seller reputation in the list so that people feel happy ... we're making
    people feel good about buying from those links"."""

    setUp = SellerTests.setUp
    offer = SellerTests.offer

    def test_the_offer_carries_the_sellers_standing_as_eBay_gives_it(self):
        offer = self.offer(seller={"username": "cardshop", "feedbackPercentage": "99.84", "feedbackScore": 12345})
        self.assertEqual(offer.seller, ("cardshop", Decimal("99.8"), 12345))
        offer = self.offer(seller={"username": "", "feedbackPercentage": None})
        self.assertEqual(offer.seller, ("", None, None))

    def test_the_read_saves_it_and_a_shops_read_leaves_it(self):
        found = item("Pokemon Prismatic Evolutions Elite Trainer Box", price="79.99", postage="3.49")
        found["seller"].update({"username": "pikachu_cards", "feedbackPercentage": "99.6", "feedbackScore": 4210})
        with mock.patch.object(ebay, "http", FakeApi([found])), mock.patch.object(ebay, "PAUSE", 0):
            run_import(self.retailer)
        listing = Listing.objects.get(retailer=self.retailer, product=self.product)
        self.assertEqual((listing.seller_name, listing.seller_feedback, listing.seller_ratings),
                         ("pikachu_cards", Decimal("99.6"), 4210))
        from .importers import apply_offers

        apply_offers(self.retailer, [Offer(title=listing.title, url=listing.url, price=Decimal("79.99"),
                                           delivery=Decimal("3.49"), product_pk=self.product.pk)])   # not eBay's: left
        listing.refresh_from_db()
        self.assertEqual(listing.seller_name, "pikachu_cards")

    def test_the_row_and_the_price_box_say_who_sells_it_and_how_they_are_rated(self):
        from .testing import make_retailer

        listing = make_listing(self.product, self.retailer, price="70.00")
        Listing.objects.filter(pk=listing.pk).update(seller_name="pikachu_cards", seller_feedback=Decimal("99.6"),
                                                     seller_ratings=4210, seller_note=Listing.SellerNote.TOP_RATED)
        make_listing(self.product, make_retailer("Harbour Games"), price="80.00")
        cache.clear()
        html = self.client.get(self.product.get_absolute_url()).content.decode()
        words = 'Sold by pikachu_cards<span aria-hidden="true"> · </span><span class="visually-hidden">, </span>' \
                '99.6% positive from 4,210 ratings'
        row = html[html.index('<span class="offer__name">eBay</span>'):]
        self.assertIn(words, row[:row.index("</li>")])
        box = html[html.index('class="buybox__seller"'):]
        self.assertIn(words, box[:box.index("</p>")])
        self.assertIn("Top Rated Plus", box[:box.index("</p>")])
        self.assertEqual(html.count('class="offer__trust"'), 1)   # never on a shop's row

    def test_rip_is_told_who_the_seller_is(self):
        from web import askrip

        listing = make_listing(self.product, self.retailer, price="70.00")
        Listing.objects.filter(pk=listing.pk).update(seller_name="pikachu_cards", seller_feedback=Decimal("99.6"),
                                                     seller_ratings=4210)
        found, _amounts, _checked = askrip.facts(self.product)
        self.assertEqual(found["offers"][0]["seller"],
                         {"name": "pikachu_cards", "positive_feedback_percent": 99.6, "ratings": 4210})
