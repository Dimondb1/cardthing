import datetime
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import amazon
from .importers import Offer, run_import
from .models import ImportRun, Listing, OutboundClick, Product, Retailer
from .testing import make_game, make_product, make_retailer, make_set

import os
import tempfile

KEY_FOLDER = tempfile.mkdtemp(prefix="ripraptor-amazon-tests-")
KEYS = {
    "RIPRAPTOR_AMAZON_CREDENTIAL_ID": "amzn1.application-oa2-client.test",
    "RIPRAPTOR_AMAZON_CREDENTIAL_SECRET": "secret",
    "RIPRAPTOR_AMAZON_PARTNER_TAG": "ripraptor-21",
    "RIPRAPTOR_AMAZON_KEY_FILE": os.path.join(KEY_FOLDER, "amazon-keys"),
}
NO_KEYS = {**KEYS, "RIPRAPTOR_AMAZON_CREDENTIAL_ID": "", "RIPRAPTOR_AMAZON_CREDENTIAL_SECRET": "",
           "RIPRAPTOR_AMAZON_KEY_FILE": os.path.join(KEY_FOLDER, "none")}


def api_item(asin, title, price="89.99", ean="0820650853500", stock="IN_STOCK", condition="New", seller="Amazon.co.uk",
             currency="GBP", message=None):
    """One item as the Creators API gives it (offersV2), with Amazon's own words on its stock when ``message``."""
    item = {
        "asin": asin,
        "detailPageURL": f"https://www.amazon.co.uk/dp/{asin}?tag=ripraptor-21&linkCode=ogi",
        "itemInfo": {
            "title": {"displayValue": title, "label": "Title", "locale": "en_GB"},
            "externalIds": {"eans": {"displayValues": [ean] if ean else [], "label": "EAN"}},
        },
        "offersV2": {"listings": [{
            "price": {"money": {"amount": float(price), "currency": currency, "displayAmount": f"£{price}"}},
            "availability": {"type": stock, "maxOrderQuantity": 1, "minOrderQuantity": 1},
            "condition": {"value": condition, "subCondition": "Unknown"},
            "merchantInfo": {"name": seller},
            "isBuyBoxWinner": True,
        }]},
    }
    if message is not None:
        item["offersV2"]["listings"][0]["availability"]["message"] = message
    return item


class FakeAmazon:
    """Amazon's token address and catalogue as amazon.post meets them: (status, answer, Retry-After)."""

    def __init__(self, answers=None, token_status=200):
        self.answers = answers or {}
        self.token_status = token_status
        self.sent = []
        self.tokens = 0

    def __call__(self, url, body, headers):
        self.sent.append((url, body, headers))
        if url == amazon.TOKEN_URL:
            self.tokens += 1
            if self.token_status != 200:
                return self.token_status, {"error": "invalid_client", "error_description": "Client authentication failed"}, None
            return 200, {"access_token": f"token-{self.tokens}", "token_type": "bearer", "expires_in": 3600}, None
        found = self.answers.get(url.rsplit("/", 1)[-1], (200, {}))
        if isinstance(found, list):
            found = found.pop(0)
        return (*found, None) if len(found) == 2 else found


@override_settings(**KEYS)
class TokenAndCallTests(TestCase):
    def setUp(self):
        amazon.forget_token()
        self.addCleanup(amazon.forget_token)

    def test_a_token_is_asked_for_with_the_credential_and_kept(self):
        api = FakeAmazon({"getItems": (200, {"itemsResult": {"items": []}})})
        amazon.call("getItems", {"itemIds": ["B0TEST"]}, "cid", "sec", send=api)
        amazon.call("getItems", {"itemIds": ["B0TEST"]}, "cid", "sec", send=api)
        url, body, _headers = api.sent[0]
        self.assertEqual(url, "https://api.amazon.co.uk/auth/o2/token")
        self.assertEqual(body, {"grant_type": "client_credentials", "client_id": "cid", "client_secret": "sec",
                                "scope": "creatorsapi::default"})
        self.assertEqual(api.tokens, 1)
        url, body, headers = api.sent[1]
        self.assertEqual(url, "https://creatorsapi.amazon/catalog/v1/getItems")
        self.assertEqual(headers, {"Authorization": "Bearer token-1", "x-marketplace": "www.amazon.co.uk"})

    def test_an_ended_token_is_renewed_once(self):
        api = FakeAmazon({"getItems": [(401, {"type": "UnauthorizedException", "reason": "TokenExpired"}),
                                       (200, {"itemsResult": {"items": []}})]})
        amazon.call("getItems", {}, "cid", "sec", send=api)
        self.assertEqual(api.tokens, 2)

    def test_throttled_it_waits_as_amazon_asks_then_asks_again(self):
        waits = []
        api = FakeAmazon({"searchItems": [(429, {"type": "ThrottleException", "retryAfterSeconds": 2}),
                                          (200, {"searchResult": {"items": []}})]})
        amazon.call("searchItems", {}, "cid", "sec", send=api, sleep=waits.append)
        self.assertEqual(waits, [2.0])

    def test_nothing_found_is_no_items_and_other_errors_say_what_amazon_said(self):
        api = FakeAmazon({"getItems": (404, {"type": "ResourceNotFoundException", "message": "No items found"})})
        self.assertEqual(amazon.call("getItems", {}, "cid", "sec", send=api), {})
        api = FakeAmazon({"getItems": (403, {"type": "AccessDeniedException", "reason": "AssociateNotEligible",
                                             "message": "Not eligible"})})
        with self.assertRaisesRegex(amazon.AmazonError, "AssociateNotEligible"):
            amazon.call("getItems", {}, "cid", "sec", send=api)
        with self.assertRaisesRegex(amazon.AmazonError, "Client authentication failed"):
            amazon.call("getItems", {}, "other", "sec", send=FakeAmazon(token_status=401))

    def test_missing_keys_are_a_clear_error(self):
        with override_settings(**NO_KEYS), self.assertRaisesRegex(amazon.AmazonError, "Admin, Amazon"):
            amazon.credentials()


class ItemTests(TestCase):
    def test_an_amazon_sold_item_becomes_an_offer_with_amazons_delivery_rules(self):
        offer = amazon.item_offer(api_item("B0TEST", "Pokemon TCG Prismatic Evolutions Elite Trainer Box"), Offer)
        self.assertEqual(offer.price, Decimal("89.99"))
        self.assertIsNone(offer.delivery)   # the shop's rules: Amazon's published rates
        self.assertEqual(offer.ean, "0820650853500")
        self.assertEqual(offer.availability, Listing.Availability.IN_STOCK)
        self.assertEqual(offer.tags, ("B0TEST",))
        self.assertIn("tag=ripraptor-21", offer.url)

    def test_stock_pre_order_and_the_rest(self):
        for kind, expected in (("IN_STOCK_SCARCE", Listing.Availability.IN_STOCK),
                               ("PREORDER", Listing.Availability.PREORDER),
                               ("OUT_OF_STOCK", Listing.Availability.OUT_OF_STOCK),
                               ("UNAVAILABLE", Listing.Availability.OUT_OF_STOCK)):
            with self.subTest(kind=kind):
                self.assertEqual(amazon.item_offer(api_item("B0TEST", "Box", stock=kind), Offer).availability, expected)

    def test_an_item_amazon_sells_by_invitation_is_invite_only_whatever_its_type(self):
        """The owner, 28 Nov 2026, with Amazon's page for the 30th Celebration Booster Bundle ("Available by
        invitation", a Request invite button): "Can we tell if invitation only"."""
        for kind in ("IN_STOCK", "UNAVAILABLE", "OUT_OF_STOCK"):
            for message in ("Available by invitation.", "Available by invitation", "Invitation only",
                            "Request invite: invitation required"):
                with self.subTest(kind=kind, message=message):
                    offer = amazon.item_offer(api_item("B0INV", "Box", stock=kind, message=message), Offer)
                    self.assertEqual((offer.closed, offer.availability),
                                     (Listing.Closed.INVITE, Listing.Availability.OUT_OF_STOCK))
                    self.assertEqual(offer.price, Decimal("89.99"))       # its price is still Amazon's to show

    def test_amazons_other_words_on_stock_change_nothing(self):
        # Prime members are no members-only stock: only the invite wording is read on Amazon's messages.
        for message in ("In Stock", "Only 2 left in stock.", "Usually dispatched within 1 to 2 months.",
                        "Exclusively for Prime members", "", None):
            with self.subTest(message=message):
                offer = amazon.item_offer(api_item("B0TEST", "Box", message=message), Offer)
                self.assertEqual((offer.closed, offer.availability), ("", Listing.Availability.IN_STOCK))

    def test_another_sellers_offer_is_kept_with_its_seller_and_no_delivery_charge(self):
        """The owner, 7 Dec 2026, of a Chinese box only marketplace sellers had on Amazon: "Why didn't we get this
        amazon listing", then "Other sellers too". Another seller's delivery charge is not given, so it is marked not
        known, never guessed from Amazon's own rates."""
        offer = amazon.item_offer(api_item("B0TEST", "Box", price="19.99", seller="  Card Kings   Ltd "), Offer)
        self.assertEqual((offer.price, offer.seller, offer.delivery_unknown, offer.delivery),
                         (Decimal("19.99"), ("Card Kings Ltd", None, None), True, None))
        # Amazon's own says it is Amazon's, which clears a seller the row named before.
        own = amazon.item_offer(api_item("B0TEST", "Box"), Offer)
        self.assertEqual((own.seller, own.delivery_unknown), (("", None, None), False))
        # A very long seller's name is cut to what the row holds.
        self.assertEqual(len(amazon.item_offer(api_item("B0TEST", "Box", seller="K" * 200), Offer).seller[0]), 80)

    def test_which_offer_of_an_item_is_shown(self):
        def listing(seller, price, condition="New", featured=None):
            row = api_item("B0TEST", "Box", price=price, seller=seller, condition=condition)["offersV2"]["listings"][0]
            if featured is None:
                del row["isBuyBoxWinner"]
            else:
                row["isBuyBoxWinner"] = featured
            return row

        def shown(*listings):
            item = api_item("B0TEST", "Box")
            item["offersV2"]["listings"] = list(listings)
            offer = amazon.item_offer(item, Offer)
            return (offer.price, offer.seller[0]) if offer is not None else None

        # Amazon's own comes before any other seller's, wherever it is in the answer and whatever it costs.
        self.assertEqual(shown(listing("Card Kings Ltd", "19.99", featured=True), listing("Amazon.co.uk", "24.99")),
                         (Decimal("24.99"), ""))
        # Then the one Amazon features; with none marked, the first.
        self.assertEqual(shown(listing("Card Kings Ltd", "19.99", featured=False), listing("Deck Depot", "21.50", featured=True)),
                         (Decimal("21.50"), "Deck Depot"))
        self.assertEqual(shown(listing("Card Kings Ltd", "19.99"), listing("Deck Depot", "21.50")),
                         (Decimal("19.99"), "Card Kings Ltd"))
        # A used one, and a seller Amazon does not name, are never shown.
        self.assertEqual(shown(listing("Card Kings Ltd", "9.99", condition="Used"), listing("Deck Depot", "21.50")),
                         (Decimal("21.50"), "Deck Depot"))
        self.assertIsNone(shown(listing("", "19.99")))
        self.assertIsNone(shown(listing("Card Kings Ltd", "9.99", condition="Used")))

    def test_used_another_currency_or_no_offer_is_skipped(self):
        self.assertIsNone(amazon.item_offer(api_item("B0TEST", "Box", condition="Used"), Offer))
        self.assertIsNone(amazon.item_offer(api_item("B0TEST", "Box", currency="USD"), Offer))
        item = api_item("B0TEST", "Box")
        item["offersV2"] = {}
        self.assertIsNone(amazon.item_offer(item, Offer))

    def test_only_amazons_uk_store_and_pounds(self):
        """The owner, 13 Nov 2026: "The compare on amazon link is taking uses .com instead of co.uk"."""
        item = api_item("B0TEST", "Box")
        item["detailPageURL"] = "https://www.amazon.com/dp/B0TEST?tag=ripraptor-21"
        self.assertIsNone(amazon.item_offer(item, Offer))
        item = api_item("B0TEST", "Box")
        del item["offersV2"]["listings"][0]["price"]["money"]["currency"]
        self.assertIsNone(amazon.item_offer(item, Offer))

    def test_both_names_amazon_gives_the_lookup_answer(self):
        items = [api_item("B0TEST", "Box")]
        self.assertEqual(amazon.items_of({"itemsResult": {"items": items}}, "itemsResult"), items)
        self.assertEqual(amazon.items_of({"itemResults": {"items": items}}, "itemsResult"), items)
        self.assertEqual(amazon.items_of({"searchResult": {"items": items}}, "searchResult"), items)


@override_settings(**KEYS)
class LookupTests(TestCase):
    def setUp(self):
        self.set = make_set(make_game())
        self.etb = make_product(self.set, name="Prismatic Evolutions Elite Trainer Box", ean="0820650853500")
        self.box = make_product(self.set, name="Prismatic Evolutions Booster Bundle", slug="pev-bundle")
        self.calls = []

    def fake_api(self, answers):
        def api(operation, payload):
            self.calls.append((operation, payload))
            return answers.get(operation, {})
        return api

    def test_barcode_search_stores_the_asin_and_returns_the_offer(self):
        api = self.fake_api({"searchItems": {"searchResult": {"items": [
            api_item("B0OTHER", "Some other tin", ean="5012345678900"),
            api_item("B0ETB", "Pokemon Scarlet and Violet Prismatic Evolutions Elite Trainer Box"),
        ]}}})
        offers = amazon.amazon_offers(None, limit=5, call_api=api, pause=0)
        self.etb.refresh_from_db()
        self.assertEqual(self.etb.amazon_asin, "B0ETB")
        self.assertIsNotNone(self.etb.amazon_checked_at)
        self.assertEqual([o.tags[0] for o in offers if o.ean == "0820650853500"], ["B0ETB"])
        search = [p for op, p in self.calls if op == "searchItems"]
        self.assertEqual(search[0]["keywords"], "0820650853500")
        self.assertEqual(search[0]["partnerTag"], "ripraptor-21")
        self.assertEqual(search[0]["marketplace"], "www.amazon.co.uk")
        self.assertIn("offersV2.listings.merchantInfo", search[0]["resources"])

    def test_an_item_another_product_is_linked_to_is_never_taken_for_a_second(self):
        """A price the owner moved to its own language's product (catalogue/language_move.py) keeps its Amazon id there:
        the product it left, searched again, does not take the same item back."""
        japanese = make_product(self.set, name="Prismatic Evolutions Elite Trainer Box (Japanese)", slug="pre-etb-jp")
        Product.objects.filter(pk=japanese.pk).update(amazon_asin="B0ETB", amazon_checked_at=timezone.now())
        api = self.fake_api({"getItems": {}, "searchItems": {"searchResult": {"items": [
            api_item("B0ETB", "Pokemon Scarlet and Violet Prismatic Evolutions Elite Trainer Box"),
        ]}}})
        offers = amazon.amazon_offers(None, limit=5, call_api=api, pause=0)
        self.etb.refresh_from_db()
        self.assertEqual(self.etb.amazon_asin, "")
        self.assertEqual([offer.product_pk for offer in offers if offer.tags == ("B0ETB",)], [])

    def test_name_search_keeps_only_a_result_that_matches_the_product(self):
        self.etb.delete()
        api = self.fake_api({"searchItems": {"searchResult": {"items": [
            api_item("B0SINGLE", "Pokemon Prismatic Evolutions Umbreon ex single card", ean=""),
            api_item("B0BUNDLE", "Pokemon TCG Scarlet and Violet Prismatic Evolutions Booster Bundle", ean=""),
        ]}}})
        offers = amazon.amazon_offers(None, limit=5, call_api=api, pause=0)
        self.box.refresh_from_db()
        self.assertEqual(self.box.amazon_asin, "B0BUNDLE")
        self.assertEqual(len(offers), 1)
        self.assertEqual(offers[0].product_pk, self.box.pk)

    def test_amazons_bracket_of_what_is_inside_is_left_out_of_the_name_match(self):
        """The owner, 4 Dec 2026, of a tin Amazon listed and RipRaptor showed as "Price not tracked": "Why isn't the
        Amazon Creators API showing these products? Even though they're there." Amazon's titles list what is inside
        after the name, which the name rule read as another product."""
        long = ("Pokémon TCG: Scarlet & Violet—Prismatic Evolutions Elite Trainer Box (9 Booster Packs, 1 Full-Art "
                "Foil Promo Card & Premium Accessories)")
        self.assertEqual(amazon.amazon_title(long), "Pokémon TCG: Scarlet & Violet—Prismatic Evolutions Elite Trainer Box")
        self.assertEqual(amazon.amazon_title("Mini Tin: Riolu & Darumaka (2 Booster Packs, 1 Sticker Sheet & 1 Art Card)"),
                         "Mini Tin: Riolu & Darumaka")
        # A bracket that names the product, or how many of it are sold, stays.
        for title in ("Ascended Heroes Mini Tin (Riolu & Darumaka)", "Ascended Heroes Mini Tin (1 of 5 at random)",
                      "Prismatic Evolutions Elite Trainer Box (Pack of 2, 18 Booster Packs)",
                      "Destined Rivals Booster Display Box (36 Booster Packs)", "Charizard ex Tin (Charizard & Pikachu Promo Cards)"):
            with self.subTest(title=title):
                self.assertEqual(amazon.amazon_title(title), title)
        api = self.fake_api({"searchItems": {"searchResult": {"items": [api_item("B0LONG", long, ean="")]}}})
        offers = amazon.amazon_offers(None, limit=1, call_api=api, pause=0)
        self.etb.refresh_from_db()
        self.assertEqual((self.etb.amazon_asin, [offer.product_pk for offer in offers]), ("B0LONG", [self.etb.pk]))
        # Two of them sold as one is still not the product.
        Product.objects.update(amazon_asin="", amazon_checked_at=None)
        two = "Pokémon TCG: Prismatic Evolutions Elite Trainer Box (Pack of 2, 18 Booster Packs)"
        api = self.fake_api({"searchItems": {"searchResult": {"items": [api_item("B0TWO", two, ean="")]}}})
        self.assertEqual(amazon.amazon_offers(None, limit=1, call_api=api, pause=0), [])
        self.etb.refresh_from_db()
        self.assertEqual(self.etb.amazon_asin, "")

    def test_a_product_found_is_remembered_though_nobody_is_selling_it_new(self):
        """So its Amazon button opens the item's own page, not a search, and its price shows at the first read
        Amazon gives one."""
        from web.views import amazon_search_url

        used_only = api_item("B0ETB12345", "Pokemon Prismatic Evolutions Elite Trainer Box", seller="Card Shop Ltd",
                             condition="Used")
        api = self.fake_api({"searchItems": {"searchResult": {"items": [used_only]}}})
        self.assertEqual(amazon.amazon_offers(None, limit=1, call_api=api, pause=0), [])   # no new offer to show
        self.etb.refresh_from_db()
        self.assertEqual(self.etb.amazon_asin, "B0ETB12345")
        self.assertEqual(amazon_search_url(self.etb, []), "https://www.amazon.co.uk/dp/B0ETB12345?tag=ripraptor-21")
        # An answer with no offer at all (sold by invitation, with only "See options"): remembered the same.
        Product.objects.update(amazon_asin="", amazon_checked_at=None)
        bare = api_item("B0BARE", "Pokemon Prismatic Evolutions Elite Trainer Box")
        bare["offersV2"] = {}
        api = self.fake_api({"searchItems": {"searchResult": {"items": [bare]}}})
        self.assertEqual(amazon.amazon_offers(None, limit=1, call_api=api, pause=0), [])
        self.etb.refresh_from_db()
        self.assertEqual(self.etb.amazon_asin, "B0BARE")
        # The next read asks Amazon for it by that id, and its price shows once Amazon sells it.
        api = self.fake_api({"getItems": {"itemsResult": {"items": [api_item("B0BARE", "Elite Trainer Box", price="49.99")]}},
                             "searchItems": {}})
        offers = amazon.amazon_offers(None, limit=2, call_api=api, pause=0)
        self.assertEqual([(offer.product_pk, offer.price) for offer in offers], [(self.etb.pk, Decimal("49.99"))])

    def test_another_sellers_offer_is_kept_for_the_product_and_refreshed_by_its_id(self):
        other_seller = api_item("B0ETB12345", "Pokemon Prismatic Evolutions Elite Trainer Box", seller="Card Shop Ltd",
                                price="61.00")
        api = self.fake_api({"searchItems": {"searchResult": {"items": [other_seller]}}})
        offers = amazon.amazon_offers(None, limit=1, call_api=api, pause=0)
        self.assertEqual([(offer.product_pk, offer.price, offer.seller[0], offer.delivery_unknown) for offer in offers],
                         [(self.etb.pk, Decimal("61.00"), "Card Shop Ltd", True)])
        self.etb.refresh_from_db()
        self.assertEqual(self.etb.amazon_asin, "B0ETB12345")
        # The next read asks by that id: Amazon itself now sells it, and the offer says so.
        api = self.fake_api({"getItems": {"itemsResult": {"items": [api_item("B0ETB12345", "Elite Trainer Box", price="54.99")]}},
                             "searchItems": {}})
        offers = amazon.amazon_offers(None, limit=2, call_api=api, pause=0)
        self.assertEqual([(offer.price, offer.seller[0], offer.delivery_unknown) for offer in offers],
                         [(Decimal("54.99"), "", False)])

    def test_amazons_own_offer_is_the_one_kept_where_two_results_are_the_product(self):
        api = self.fake_api({"searchItems": {"searchResult": {"items": [
            api_item("B0RESELL", "Pokemon Prismatic Evolutions Elite Trainer Box", seller="Card Shop Ltd", ean=""),
            api_item("B0AMAZON", "Pokemon TCG: Prismatic Evolutions Elite Trainer Box", price="54.99", ean=""),
        ]}}})
        offers = amazon.amazon_offers(None, limit=1, call_api=api, pause=0)
        self.etb.refresh_from_db()
        self.assertEqual(self.etb.amazon_asin, "B0AMAZON")
        self.assertEqual([(offer.product_pk, offer.price) for offer in offers], [(self.etb.pk, Decimal("54.99"))])

    def test_a_result_that_is_another_of_our_products_is_kept_for_that_product(self):
        """A search for one mini tin answers with its neighbours: each is a product found, at no extra call."""
        bundle = api_item("B0BUNDLE", "Pokemon TCG: Prismatic Evolutions Booster Bundle (6 Booster Packs)", price="27.99",
                          ean="")
        api = self.fake_api({"searchItems": {"searchResult": {"items": [bundle]}}})
        offers = amazon.amazon_offers(None, limit=1, call_api=api, pause=0)     # asked about the Elite Trainer Box
        self.assertEqual(self.calls[0][1]["keywords"], "0820650853500")
        self.box.refresh_from_db()
        self.etb.refresh_from_db()
        self.assertEqual((self.box.amazon_asin, self.etb.amazon_asin), ("B0BUNDLE", ""))
        self.assertEqual([(offer.product_pk, offer.ean) for offer in offers], [(self.box.pk, "")])
        # One already known on Amazon keeps the id it has.
        Product.objects.filter(pk=self.box.pk).update(amazon_asin="B0FIRST")
        Product.objects.update(amazon_checked_at=None)
        again = api_item("B0SECOND", "Pokemon TCG: Prismatic Evolutions Booster Bundle", ean="")
        api = self.fake_api({"getItems": {}, "searchItems": {"searchResult": {"items": [again]}}})
        amazon.amazon_offers(None, limit=3, call_api=api, pause=0)
        self.box.refresh_from_db()
        self.assertEqual(self.box.amazon_asin, "B0FIRST")

    def test_nothing_found_is_remembered_and_tried_last_next_time(self):
        api = self.fake_api({"searchItems": {}})
        amazon.amazon_offers(None, limit=1, call_api=api, pause=0)
        self.assertEqual(len(self.calls), 1)
        first = self.calls[0][1]["keywords"]
        amazon.amazon_offers(None, limit=1, call_api=api, pause=0)
        self.assertNotEqual(self.calls[1][1]["keywords"], first)

    def test_a_clicked_product_is_looked_up_first_and_ties_keep_the_barcode_first_order(self):
        cache.clear()
        self.addCleanup(cache.clear)
        api = self.fake_api({"searchItems": {}})
        amazon.amazon_offers(None, limit=1, call_api=api, pause=0)
        self.assertEqual(self.calls[-1][1]["keywords"], "0820650853500")
        Product.objects.update(amazon_checked_at=None)
        shop = make_retailer("Shop A")
        OutboundClick.objects.create(product=self.box, retailer=shop)
        amazon.amazon_offers(None, limit=1, call_api=api, pause=0)
        self.assertEqual(self.calls[-1][1]["keywords"], self.box.name)

    def test_known_products_are_refreshed_ten_a_request_before_new_lookups(self):
        Product.objects.filter(pk=self.etb.pk).update(amazon_asin="B0ETB")
        api = self.fake_api({
            "getItems": {"itemsResult": {"items": [api_item("B0ETB", "Elite Trainer Box", price="79.00")]}},
            "searchItems": {},
        })
        offers = amazon.amazon_offers(None, limit=2, call_api=api, pause=0)
        self.assertEqual(self.calls[0][0], "getItems")
        self.assertEqual(self.calls[0][1]["itemIds"], ["B0ETB"])
        self.assertEqual(offers[0].price, Decimal("79.00"))
        self.assertEqual(sum(1 for op, _ in self.calls if op == "searchItems"), 1)

    def test_an_hourly_run_refreshes_the_known_products_longest_unrefreshed_first_within_its_calls(self):
        from .models import Listing, Retailer

        shop = Retailer.objects.create(name="Amazon", slug="amazon", website="https://www.amazon.co.uk/",
                                       source_type=Retailer.Source.AMAZON)
        known = []
        for n in range(25):
            product = make_product(self.set, name=f"Known Box {n}", slug=f"known-box-{n}")
            Product.objects.filter(pk=product.pk).update(amazon_asin=f"B0K{n:03d}")
            Listing.objects.create(product=product, retailer=shop, url=f"https://www.amazon.co.uk/dp/B0K{n:03d}",
                                   price=Decimal("10"), last_checked=timezone.now() - datetime.timedelta(hours=25 - n))
            known.append(f"B0K{n:03d}")
        api = self.fake_api({"getItems": {}, "searchItems": {}})
        amazon.amazon_offers(None, limit=3, call_api=api, pause=0)
        asked = [payload["itemIds"] for op, payload in self.calls if op == "getItems"]
        # Three calls: two refresh the twenty refreshed longest ago, one looks for a product not yet found.
        self.assertEqual(asked, [known[:10], known[10:20]])
        self.assertEqual(sum(1 for op, _ in self.calls if op == "searchItems"), 1)

    def test_a_run_takes_a_share_of_the_days_lookups(self):
        from .importers import AMAZON_EVERY_HOURS

        api = self.fake_api({"searchItems": {}})
        with override_settings(RIPRAPTOR_AMAZON_DAILY_LIMIT=8):
            amazon.amazon_offers(None, call_api=api, pause=0)
        self.assertLessEqual(len(self.calls), max(1, 8 * AMAZON_EVERY_HOURS // 24))


@override_settings(**KEYS)
class ImportTests(TestCase):
    def setUp(self):
        self.set = make_set(make_game())
        self.etb = make_product(self.set, name="Prismatic Evolutions Elite Trainer Box", ean="0820650853500")
        self.retailer = Retailer.objects.create(
            name="Amazon", slug="amazon", website="https://www.amazon.co.uk/",
            source_type=Retailer.Source.AMAZON, delivery_cost=Decimal("4.99"), free_delivery_over=Decimal("35"),
        )

    def test_import_creates_a_listing_with_amazons_tracked_link_and_its_delivery(self):
        answer = {"searchResult": {"items": [api_item("B0ETB", "Prismatic Evolutions Elite Trainer Box")]}}
        with mock.patch.object(amazon, "call", return_value=answer), mock.patch.object(amazon, "PAUSE", 0):
            run = run_import(self.retailer)
        self.assertEqual(run.error, "")
        listing = Listing.objects.get(retailer=self.retailer, product=self.etb)
        self.assertEqual(listing.url, "https://www.amazon.co.uk/dp/B0ETB?tag=ripraptor-21&linkCode=ogi")
        self.assertEqual(listing.price, Decimal("89.99"))
        self.assertEqual(listing.delivered_price, Decimal("89.99"))   # free over £35

    def test_another_sellers_offer_is_a_listing_plus_delivery_until_amazon_sells_it_itself(self):
        """The owner, 7 Dec 2026: "Other sellers too". The seller's delivery charge is not Amazon's, so none is kept."""
        answer = {"searchResult": {"items": [api_item("B0ETB", "Prismatic Evolutions Elite Trainer Box", price="61.00",
                                                      seller="Card Kings Ltd")]}}
        with mock.patch.object(amazon, "call", return_value=answer), mock.patch.object(amazon, "PAUSE", 0):
            run = run_import(self.retailer)
        self.assertEqual(run.error, "")
        listing = Listing.objects.get(retailer=self.retailer, product=self.etb)
        self.assertEqual((listing.price, listing.seller_name, listing.delivery_known, listing.availability),
                         (Decimal("61.00"), "Card Kings Ltd", False, Listing.Availability.IN_STOCK))
        self.assertIsNone(listing.seller_feedback)
        # The same answer again changes nothing but its time.
        ImportRun.objects.update(finished_at=timezone.now() - datetime.timedelta(hours=2))
        again = {"itemsResult": {"items": answer["searchResult"]["items"]}}
        with mock.patch.object(amazon, "call", return_value=again), mock.patch.object(amazon, "PAUSE", 0):
            run_import(self.retailer)
        listing.refresh_from_db()
        self.assertEqual((listing.seller_name, listing.delivery_known), ("Card Kings Ltd", False))
        # Amazon itself sells it now: its own price, its own delivery rules, and no seller named.
        ImportRun.objects.update(finished_at=timezone.now() - datetime.timedelta(hours=2))
        own = {"itemsResult": {"items": [api_item("B0ETB", "Prismatic Evolutions Elite Trainer Box", price="54.99")]}}
        with mock.patch.object(amazon, "call", return_value=own), mock.patch.object(amazon, "PAUSE", 0):
            run_import(self.retailer)
        listing.refresh_from_db()
        self.assertEqual((listing.price, listing.seller_name, listing.delivery_known, listing.delivered_price),
                         (Decimal("54.99"), "", True, Decimal("54.99")))

    def test_a_read_marks_an_item_sold_by_invitation_and_a_later_one_clears_it(self):
        answer = {"searchResult": {"items": [api_item("B0ETB", "Prismatic Evolutions Elite Trainer Box",
                                                      message="Available by invitation.")]}}
        with mock.patch.object(amazon, "call", return_value=answer), mock.patch.object(amazon, "PAUSE", 0):
            run_import(self.retailer)
        listing = Listing.objects.get(retailer=self.retailer, product=self.etb)
        self.assertEqual((listing.closed_why, listing.availability),
                         (Listing.Closed.INVITE, Listing.Availability.OUT_OF_STOCK))
        ImportRun.objects.update(finished_at=timezone.now() - datetime.timedelta(hours=2))
        answer = {"itemsResult": {"items": [api_item("B0ETB", "Prismatic Evolutions Elite Trainer Box",
                                                     message="In Stock")]}}
        with mock.patch.object(amazon, "call", return_value=answer), mock.patch.object(amazon, "PAUSE", 0):
            run_import(self.retailer)
        listing.refresh_from_db()
        self.assertEqual((listing.closed_why, listing.availability), ("", Listing.Availability.IN_STOCK))

    def test_import_runs_every_hour_and_a_read_asked_again_sooner_spends_nothing(self):
        """The owner, 24 Nov 2026: "all stores must update at least every hour". It was every six."""
        ImportRun.objects.create(retailer=self.retailer, offers_found=10,
                                 finished_at=timezone.now() - datetime.timedelta(minutes=20))
        with mock.patch.object(amazon, "call") as called:
            run_import(self.retailer)
        called.assert_not_called()
        ImportRun.objects.update(finished_at=timezone.now() - datetime.timedelta(minutes=55))
        with mock.patch.object(amazon, "call", return_value={}) as called, mock.patch.object(amazon, "PAUSE", 0):
            run_import(self.retailer)
        called.assert_called()

    def test_a_read_amazon_refuses_for_want_of_sales_waits_three_hours_and_is_not_a_failure(self):
        """The owner, 25 Nov 2026: "can change to 3 hours checks please". It was six."""
        from . import crawl

        Retailer.objects.filter(pk=self.retailer.pk).update(error_streak=2, failing_since=timezone.now())
        self.retailer.refresh_from_db()
        refusal = ("Amazon API 403 AccessDeniedException AssociateNotEligible: Your account does not currently meet "
                   "the eligibility requirements.")
        with mock.patch.object(amazon, "call", side_effect=amazon.AmazonError(refusal)):
            run = run_import(self.retailer)
        began = timezone.now()
        self.assertFalse(crawl.finish_read(self.retailer, run, began, 1))
        self.retailer.refresh_from_db()
        self.assertTrue(self.retailer.awaiting_access)
        self.assertEqual((self.retailer.error_streak, self.retailer.failing_since), (0, None))
        self.assertGreater(self.retailer.backoff_until, timezone.now() + datetime.timedelta(hours=2, minutes=59))
        self.assertLess(self.retailer.backoff_until, timezone.now() + datetime.timedelta(hours=3, minutes=1))
        self.assertFalse(Retailer.due(timezone.now()).filter(pk=self.retailer.pk).exists())
        light, why = crawl.light_for(self.retailer, timezone.now(), False)
        self.assertEqual(light, crawl.WAITING)
        # A read that works ends the wait.
        self.retailer.read_ok(timezone.now(), 30)
        self.assertFalse(self.retailer.awaiting_access)

    @override_settings(RIPRAPTOR_INBOX_NOTIFY_EMAIL="owner@example.com", RIPRAPTOR_SITE_URL="https://ripraptor.com")
    def test_the_owner_is_emailed_once_when_amazon_starts_sharing_its_prices(self):
        """The owner, 25 Nov 2026: "Can I be emailed when the amazon api finally accepts"."""
        from . import crawl, mail, notify

        sent = []
        refusal = "Amazon API 403 AccessDeniedException AssociateNotEligible: Your account does not currently meet."
        answer = {"searchResult": {"items": [api_item("B0ETB", "Prismatic Evolutions Elite Trainer Box")]}}
        with mock.patch.object(mail, "enabled", return_value=True), \
                mock.patch.object(mail, "send", lambda to, subject, text, html, **kw: sent.append((to, subject, text))), \
                mock.patch.object(amazon, "PAUSE", 0):
            # Still refused: no email.
            with mock.patch.object(amazon, "call", side_effect=amazon.AmazonError(refusal)):
                began = timezone.now()
                crawl.finish_read(self.retailer, run_import(self.retailer), began, 1)
            self.assertTrue(self.retailer.awaiting_access)
            self.assertEqual(sent, [])
            # Amazon says yes: one email to the owner, with a link to the Amazon page.
            with mock.patch.object(amazon, "call", return_value=answer):
                began = timezone.now()
                self.assertTrue(crawl.finish_read(self.retailer, run_import(self.retailer), began, 1))
            self.assertEqual([(to, subject) for to, subject, _text in sent],
                             [("owner@example.com", notify.AMAZON_OPEN)])
            self.assertIn("Amazon prices show on the product pages from now on", sent[0][2])
            self.assertIn("https://ripraptor.com/admin/amazon/", sent[0][2])
            # The next good read sends nothing: the wait was already over.
            with mock.patch.object(amazon, "call", return_value=answer):
                began = timezone.now()
                crawl.finish_read(self.retailer, run_import(self.retailer), began, 1)
            self.assertEqual(len(sent), 1)

    def test_missing_keys_are_reported_not_raised(self):
        with override_settings(**NO_KEYS):
            run = run_import(self.retailer)
        self.assertIn("Admin, Amazon", run.error)

    def test_terms_page_carries_the_amazon_line_only_while_amazon_is_a_shop(self):
        html = self.client.get(reverse("web:terms")).content.decode()
        self.assertIn("As an Amazon Associate", html)
        self.retailer.is_active = False
        self.retailer.save()
        with override_settings(RIPRAPTOR_AMAZON_PARTNER_TAG=""):
            html = self.client.get(reverse("web:terms")).content.decode()
        self.assertNotIn("As an Amazon Associate", html)

    def test_terms_page_carries_the_amazon_line_while_the_search_link_is_tagged(self):
        self.retailer.delete()
        html = self.client.get(reverse("web:terms")).content.decode()
        self.assertIn("As an Amazon Associate", html)
        with override_settings(RIPRAPTOR_AMAZON_PARTNER_TAG=""):
            html = self.client.get(reverse("web:terms")).content.decode()
        self.assertNotIn("As an Amazon Associate", html)

    def test_setup_shops_adds_amazon_only_with_keys(self):
        self.retailer.delete()
        out = StringIO()
        with override_settings(**{**NO_KEYS, "RIPRAPTOR_AMAZON_PARTNER_TAG": ""}):
            call_command("setup_shops", stdout=out)
        self.assertFalse(Retailer.objects.filter(slug="amazon").exists())
        # The tag alone: switched off, never read, there to count the Amazon buttons' clicks against.
        with override_settings(**NO_KEYS):
            call_command("setup_shops", stdout=out)
        self.assertFalse(Retailer.objects.get(slug="amazon").is_active)
        self.assertNotIn(Retailer.objects.get(slug="amazon"), list(Retailer.due()))
        Retailer.objects.filter(slug="amazon").delete()
        call_command("setup_shops", stdout=out)
        shop = Retailer.objects.get(slug="amazon")
        self.assertEqual(shop.source_type, Retailer.Source.AMAZON)
        self.assertTrue(shop.is_active)
        self.assertEqual(shop.delivery_cost, Decimal("4.99"))


class OtherStoreTests(TestCase):
    def test_a_listing_linking_to_another_amazon_store_is_taken_off_and_searched_again(self):
        from .testing import make_listing

        shop = Retailer.objects.create(name="Amazon", slug="amazon", website="https://www.amazon.co.uk/",
                                       source_type=Retailer.Source.AMAZON)
        box = make_product(make_set(make_game()), name="Surging Sparks Booster Box", slug="surging-box")
        Product.objects.filter(pk=box.pk).update(amazon_asin="B0COM")
        wrong = make_listing(box, shop, price="120.00", url="https://www.amazon.com/dp/B0COM?tag=ripraptor-21")
        other = make_product(box.product_set, name="Surging Sparks Tin", slug="surging-tin")
        right = make_listing(other, shop, price="20.00", url="https://www.amazon.co.uk/dp/B0UK?tag=ripraptor-21")
        self.assertEqual(amazon.forget_other_stores(shop), 1)
        wrong.refresh_from_db()
        right.refresh_from_db()
        self.assertEqual((wrong.is_active, right.is_active), (False, True))
        self.assertEqual(Product.objects.get(pk=box.pk).amazon_asin, "")

    @override_settings(**KEYS)
    def test_the_keys_check_says_when_amazon_answers_from_another_store(self):
        item = api_item("B0TEST", "Box")
        item["detailPageURL"] = "https://www.amazon.com/dp/B0TEST"
        api = FakeAmazon({"searchItems": (200, {"searchResult": {"items": [item]}})})
        ok, said = amazon.check(send=api)
        self.assertFalse(ok)
        self.assertIn("www.amazon.com, not amazon.co.uk", said)

    def test_a_click_on_an_amazon_button_is_counted_with_no_amazon_shop_yet(self):
        """The owner, 13 Nov 2026: "do we record how many amazon button clicks we make on our dashboard"."""
        box = make_product(make_set(make_game()), name="Surging Sparks Booster Box", slug="surging-box")
        url = box.get_absolute_url()
        from catalogue import clicks

        browser = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Safari/604.1"
        with override_settings(RIPRAPTOR_AMAZON_PARTNER_TAG="ripraptor-21"):
            response = self.client.get(f"/go/search/{box.slug}/amazon/?b=amazon", HTTP_REFERER=f"http://testserver{url}",
                                       HTTP_USER_AGENT=browser, HTTP_COOKIE=f"{clicks.PAGE_COOKIE}=1")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("https://www.amazon.co.uk/s?"))
        self.assertIn("tag=ripraptor-21", response["Location"])
        shop = Retailer.objects.get(source_type=Retailer.Source.AMAZON)
        self.assertFalse(shop.is_active)
        click = OutboundClick.objects.get()
        self.assertEqual((click.retailer, click.button), (shop, "amazon"))

    def test_working_keys_switch_a_switched_off_amazon_on(self):
        shop = amazon.ensure_shop(active=False)
        self.assertFalse(shop.is_active)
        self.assertEqual(amazon.ensure_shop(active=False).pk, shop.pk)
        self.assertTrue(amazon.ensure_shop(active=True).is_active)


@override_settings(**KEYS)
class NeverComparedTests(TestCase):
    """Amazon's price is never part of the price history, any alert or a list, as Amazon's rules forbid price
    tracking and alerting on an Associates site unless Amazon agrees, and ask for the time and the disclaimer beside
    every price. On its product page it is compared like any shop's (the owner, 29 Nov 2026: "treat Amazon like
    everybody else, except it gets its own button"), with its time and Amazon's disclaimer beside it."""

    def setUp(self):
        from .testing import make_listing

        self.box = make_product(make_set(make_game()), name="Surging Sparks Booster Box", slug="surging-box")
        self.shop = make_retailer("Harbour Games")
        make_listing(self.box, self.shop, price="150.00", delivery="0.00")
        self.amazon = Retailer.objects.create(name="Amazon", slug="amazon", website="https://www.amazon.co.uk/",
                                              source_type=Retailer.Source.AMAZON, delivery_cost=Decimal("4.99"),
                                              free_delivery_over=Decimal("35"))
        self.on_amazon = make_listing(self.box, self.amazon, price="120.00", delivery="0.00",
                                      url="https://www.amazon.co.uk/dp/B0BOX?tag=ripraptor-21")

    def test_it_is_never_the_cheapest_nor_in_the_record(self):
        from . import pricing

        self.assertEqual(list(Listing.objects.current()), list(Listing.objects.filter(retailer=self.shop)))
        self.assertEqual(Product.objects.with_prices().get(pk=self.box.pk).lowest_known, Decimal("150.00"))
        self.assertEqual(pricing.update_daily_lowest(self.box).price, Decimal("150.00"))

    def test_the_product_page_compares_it_like_a_shop_with_the_time_and_amazons_disclaimer(self):
        page = self.client.get(self.box.get_absolute_url())
        # Cheaper than the shop, so it leads the page and the list.
        self.assertEqual(page.context["cheapest"].retailer, self.amazon)
        self.assertEqual([row.retailer for row in page.context["current"]], [self.amazon, self.shop])
        self.assertEqual(page.context["amazon_offer"], self.on_amazon)
        self.assertIsNone(page.context["amazon_search"])
        html = page.content.decode()
        row = html[html.index("offer--amazon-priced"):]
        row = row[:row.index("</li>")]
        self.assertIn("offer--cheapest", html[html.index("offer--amazon-priced") - 200:html.index("offer--amazon-priced")])
        self.assertIn("£120.00", row)
        self.assertIn("Amazon&#x27;s price and stock at", row)
        self.assertIn("Product prices and availability are accurate as of the date/time indicated", row)
        self.assertIn("As an Amazon Associate, RipRaptor earns from qualifying purchases.", row)
        self.assertIn("Buy on Amazon", row)
        self.assertIn(f"/go/{self.on_amazon.pk}/", row)

    def test_another_sellers_price_is_a_row_plus_delivery_and_never_the_cheapest(self):
        """The owner, 7 Dec 2026: "Other sellers too". The row names the seller and claims no delivered price."""
        Listing.objects.filter(pk=self.on_amazon.pk).update(price=Decimal("19.99"), seller_name="Card Kings Ltd",
                                                             delivery_known=False)
        page = self.client.get(self.box.get_absolute_url())
        # Far under the shop's price, and still after it: its delivery is not known.
        self.assertEqual(page.context["cheapest"].retailer, self.shop)
        self.assertEqual([row.retailer for row in page.context["current"]], [self.shop, self.amazon])
        html = page.content.decode()
        row = html[html.index("offer--amazon-priced"):]
        row = row[:row.index("</li>")]
        self.assertNotIn("offer--cheapest", html[html.index("offer--amazon-priced") - 200:html.index("offer--amazon-priced")])
        self.assertIn("Sold by Card Kings Ltd", row)
        self.assertIn("£19.99 + delivery", row)
        self.assertIn("Not confirmed", row)
        self.assertIn("Delivery charge not confirmed", row)
        self.assertNotIn("Cheapest", row)
        self.assertIn("Amazon&#x27;s price and stock at", row)
        self.assertIn("Product prices and availability are accurate as of the date/time indicated", row)
        self.assertIn("Buy on Amazon", row)
        # The button in the price box says whose price it is.
        self.assertContains(page, "A seller on Amazon has this. Its price is in the list below, before delivery.")
        self.assertNotContains(page, "Amazon&#x27;s own price is in the list below.")
        # Still in no list, record or alert.
        self.assertEqual(list(Listing.objects.current()), list(Listing.objects.filter(retailer=self.shop)))

    def test_with_no_shop_a_sellers_price_leads_as_plus_delivery(self):
        Listing.objects.filter(retailer=self.shop).delete()
        Listing.objects.filter(pk=self.on_amazon.pk).update(price=Decimal("19.99"), seller_name="Card Kings Ltd",
                                                             delivery_known=False)
        page = self.client.get(self.box.get_absolute_url())
        self.assertEqual(page.context["amazon_offer"], self.on_amazon)
        self.assertContains(page, "Sold by Card Kings Ltd")
        self.assertContains(page, "£19.99 + delivery")
        self.assertNotContains(page, "£19.99 delivered")

    def test_after_a_day_unchecked_it_goes_and_the_search_row_comes_back(self):
        Listing.objects.filter(pk=self.on_amazon.pk).update(
            last_checked=timezone.now() - datetime.timedelta(hours=25))
        page = self.client.get(self.box.get_absolute_url())
        self.assertIsNone(page.context["amazon_offer"])
        self.assertNotContains(page, "offer--amazon-priced")
        self.assertContains(page, "Not compared: affiliate link")

    def invite_only(self):
        Listing.objects.filter(pk=self.on_amazon.pk).update(availability=Listing.Availability.OUT_OF_STOCK,
                                                             closed_why=Listing.Closed.INVITE)

    def test_one_sold_by_invitation_keeps_its_row_saying_invite_only(self):
        """The owner, 28 Nov 2026: "Can we tell if invitation only. Also can the amazon be in the list of prices as
        well as keeping the shiny amazon button"."""
        self.invite_only()
        page = self.client.get(self.box.get_absolute_url())
        self.assertEqual(page.context["amazon_offer"], self.on_amazon)
        html = page.content.decode()
        row = html[html.index("offer--amazon-priced"):]
        row = row[:row.index("</li>")]
        self.assertIn('<span class="stock-inline stock-inline--out_of_stock">Invite only</span>', row)
        self.assertNotIn("In stock", row)
        self.assertIn("£120.00", row)
        self.assertIn("Request invite on Amazon", row)
        self.assertIn("Product prices and availability are accurate as of the date/time indicated", row)
        # The shiny button in the price box says the same, and what it means.
        cta = html[html.index('class="amazon-cta"'):]
        cta = cta[:cta.index("</a>")]
        self.assertIn('<span class="amazon-cta__label">Request invite on Amazon</span>', cta)
        self.assertContains(page, "Amazon sells this by invitation only. Its price is in the list below.")
        # And it is in the list in sight, not folded away with the shops that have no current price (a test of the
        # site, 15 Dec 2026: "Product page says Amazon price is in list below, Amazon not in list").
        self.assertNotIn(self.on_amazon, page.context["unavailable"])
        shown = html[html.index('<ul class="offers">'):]
        self.assertIn("offer--amazon-priced", shown[:shown.index("</ul>")])
        self.assertEqual(html.count("offer--amazon-priced"), 1)
        # Never the cheapest, never in stock anywhere on the page: the shop is.
        self.assertEqual(page.context["cheapest"].retailer, self.shop)

    def test_one_amazon_sells_outright_comes_before_one_by_invitation(self):
        from web.views import amazon_offer

        self.invite_only()
        self.on_amazon.refresh_from_db()
        from .testing import make_listing

        other = make_product(self.box.product_set, name="Surging Sparks Booster Bundle", slug="surging-bundle")
        sold = make_listing(other, self.amazon, price="130.00", delivery="0.00",
                            url="https://www.amazon.co.uk/dp/B0BUNDLE?tag=ripraptor-21")
        self.assertEqual(amazon_offer([self.on_amazon, sold]), sold)
        self.assertEqual(amazon_offer([self.on_amazon]), self.on_amazon)
        # Plain out of stock is still no row of its own: the search row comes back.
        Listing.objects.filter(pk=self.on_amazon.pk).update(closed_why="")
        self.on_amazon.refresh_from_db()
        self.assertIsNone(amazon_offer([self.on_amazon]))

    def test_rip_is_never_told_it_even_by_invitation(self):
        from web import askrip

        self.invite_only()
        found, _amounts, _checked = askrip.facts(self.box)
        self.assertNotIn("Amazon", str(found))

    def test_rip_is_never_told_it(self):
        from web import askrip

        found, _amounts, _checked = askrip.facts(self.box)
        self.assertEqual([offer["shop"] for offer in found["offers"]], ["Harbour Games"])
        self.assertNotIn("not_for_sale_now_at", found)


@override_settings(**KEYS)
class KeysPageTests(TestCase):
    """Admin, Amazon: the keys typed in a page of their own, never in a message (the owner, 13 Nov 2026: "I have this
    and a secret password thing ... I now need you to build it in")."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        self.staff = get_user_model().objects.create_user("owner", password="pw", is_staff=True)
        self.client.force_login(self.staff)
        self.url = reverse("amazon_keys")
        self.addCleanup(lambda: os.path.exists(KEYS["RIPRAPTOR_AMAZON_KEY_FILE"])
                        and os.unlink(KEYS["RIPRAPTOR_AMAZON_KEY_FILE"]))

    def test_keys_are_saved_privately_tested_and_amazon_added(self):
        import stat

        with override_settings(RIPRAPTOR_AMAZON_CREDENTIAL_ID="", RIPRAPTOR_AMAZON_CREDENTIAL_SECRET=""), \
                mock.patch.object(amazon, "check", return_value=(True, 7)):
            response = self.client.post(self.url, {"credential_id": "amzn1.application-oa2-client.abc",
                                                   "secret": "s3cret", "tag": "ripraptor-21"}, follow=True)
            self.assertContains(response, "Amazon accepted the keys and answered a test search with 7 items")
            path = KEYS["RIPRAPTOR_AMAZON_KEY_FILE"]
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(amazon.keys(), ("amzn1.application-oa2-client.abc", "s3cret", "ripraptor-21"))
            self.assertTrue(Retailer.objects.filter(source_type=Retailer.Source.AMAZON, is_active=True).exists())
            # The secret is never shown back; an empty box keeps it.
            page = self.client.get(self.url)
            self.assertNotContains(page, "s3cret")
            self.assertContains(page, "Saved. Leave empty to keep it")
            self.client.post(self.url, {"credential_id": "amzn1.application-oa2-client.abc", "secret": "",
                                        "tag": "ripraptor-21"})
            self.assertEqual(amazon.keys()[1], "s3cret")

    def test_keys_amazon_refuses_are_saved_and_say_why(self):
        with override_settings(RIPRAPTOR_AMAZON_CREDENTIAL_ID="", RIPRAPTOR_AMAZON_CREDENTIAL_SECRET=""), \
                mock.patch.object(amazon, "check", return_value=(False, "InvalidClient")):
            response = self.client.post(self.url, {"credential_id": "x", "secret": "y", "tag": "ripraptor-21"},
                                        follow=True)
        self.assertContains(response, "Amazon did not accept them yet: InvalidClient")
        self.assertFalse(Retailer.objects.filter(source_type=Retailer.Source.AMAZON).exists())

    def test_an_account_amazon_will_not_share_prices_with_yet_waits_quietly(self):
        """The owner, 25 Nov 2026: "Amazon still failing what's going on?". The keys work; Amazon shares its prices
        only with an account that has enough sales (AssociateNotEligible). Asked again every few hours, never red."""
        refusal = ("Amazon API 403 AccessDeniedException AssociateNotEligible: Your account does not currently meet "
                   "the eligibility requirements.")
        with override_settings(RIPRAPTOR_AMAZON_CREDENTIAL_ID="", RIPRAPTOR_AMAZON_CREDENTIAL_SECRET=""), \
                mock.patch.object(amazon, "check", return_value=(False, refusal)):
            response = self.client.post(self.url, {"credential_id": "x", "secret": "y", "tag": "ripraptor-21"},
                                        follow=True)
        self.assertContains(response, "The keys work, but Amazon will not share its prices with this account yet: it "
                                      "needs 10 sales in the last 30 days. The site asks Amazon again every 3 hours")
        shop = Retailer.objects.get(source_type=Retailer.Source.AMAZON)
        self.assertTrue(shop.is_active)
        self.assertTrue(shop.awaiting_access)
        self.assertEqual((shop.error_streak, shop.failing_since), (0, None))
        self.assertGreater(shop.backoff_until, timezone.now() + datetime.timedelta(hours=2, minutes=59))
        self.assertLess(shop.backoff_until, timezone.now() + datetime.timedelta(hours=3, minutes=1))
        self.assertContains(response, '<p id="waiting"><strong>Waiting for Amazon.</strong> The keys work')
        self.assertContains(response, "Your Amazon links earn as before.")
        # Amazon says yes: the wait is over and it is read at the next turn.
        with override_settings(RIPRAPTOR_AMAZON_CREDENTIAL_ID="", RIPRAPTOR_AMAZON_CREDENTIAL_SECRET=""), \
                mock.patch.object(amazon, "check", return_value=(True, 7)):
            self.client.post(self.url, {"credential_id": "x", "secret": "y", "tag": "ripraptor-21"})
        shop.refresh_from_db()
        self.assertFalse(shop.awaiting_access)
        self.assertIsNone(shop.backoff_until)
        self.assertLessEqual(shop.next_read_at, timezone.now())

    def test_the_page_has_a_log_to_copy_with_no_key_in_it(self):
        """The owner, 24 Nov 2026: "Need to ensure Amazon health area has a log"."""
        import html

        from catalogue import worklog

        shop = Retailer.objects.create(name="Amazon", slug="amazon", website="https://www.amazon.co.uk/",
                                       source_type=Retailer.Source.AMAZON, error_streak=1,
                                       last_error="Amazon API 429: TooManyRequests")
        ImportRun.objects.create(retailer=shop, finished_at=timezone.now(), offers_found=12, listings_updated=9,
                                 log="12:00:01 INFO Amazon: 40 known products refreshed, 5 looked up, 12 offers")
        self.addCleanup(lambda: worklog.path().unlink(missing_ok=True))
        import logging

        worklog.Keeper().emit(logging.makeLogRecord({
            "name": "catalogue.amazon", "levelno": logging.INFO, "levelname": "INFO",
            "msg": "Amazon: 40 known products refreshed, 5 looked up, 12 offers"}))
        with override_settings(RIPRAPTOR_AMAZON_CREDENTIAL_ID="amzn1.secret-id-123456",
                               RIPRAPTOR_AMAZON_CREDENTIAL_SECRET="very-secret-value-99"):
            page = self.client.get(self.url).content.decode()
        start = page.index('<textarea id="amazon-log"')
        text = html.unescape(page[page.index(">", start) + 1:page.index("</textarea>", start)])
        self.assertTrue(text.startswith("RipRaptor Amazon log, "))
        self.assertIn("keys: set (in the server settings)", text)
        self.assertIn(f"Amazon (id {shop.pk}): switched on yes, paused no, reads every 60 min", text)
        self.assertIn("last error: Amazon API 429: TooManyRequests", text)
        self.assertIn(": 12 offers found, 9 listings updated\n    12:00:01 INFO Amazon: 40 known products", text)
        self.assertIn("READER LOG: LINES ABOUT AMAZON", text)
        self.assertIn("INFO Amazon: 40 known products refreshed, 5 looked up, 12 offers", text)
        self.assertIn("about 83 a read, every 1 h", text)
        self.assertIn("sold by invitation only now: 0", text)
        for secret in ("amzn1.secret-id-123456", "very-secret-value-99"):
            self.assertNotIn(secret, page)
        self.assertIn('data-copy-from="amazon-log"', page)

    def test_the_page_says_why_a_product_is_not_on_amazon_and_links_one_it_finds(self):
        """The owner, 4 Dec 2026: "Why isn't the Amazon Creators API showing these products? Even though they're
        there." One search, as a read makes it, with what the site made of each result."""
        pset = make_set(make_game(), name="Ascended Heroes", slug="ascended-heroes")
        tin = make_product(pset, name="Mega Evolution Ascended Heroes Mini Tin Riolu & Darumaka", slug="ah-riolu",
                           product_type=Product.Type.TIN)
        make_product(pset, name="Mega Evolution Ascended Heroes Mini Tin Pikachu & Tepig", slug="ah-pikachu",
                     product_type=Product.Type.TIN)
        invited = api_item("B0RIOLU", "Pokémon TCG: Mega Evolution—Ascended Heroes Mini Tin: Riolu & Darumaka (2 Booster "
                           "Packs, 1 Sticker Sheet & 1 Art Card)", price="11.36", ean="",
                           message="Available by invitation")
        neighbour = api_item("B0PIKA", "Pokémon TCG: Mega Evolution—Ascended Heroes Mini Tin: Pikachu & Tepig", ean="",
                             seller="Card Shop Ltd", price="24.00")
        stranger = api_item("B0BOOK", "Pokémon Ascended Heroes Sticker Book", ean="")
        answer = {"searchResult": {"items": [invited, neighbour, stranger]}}
        with mock.patch.object(amazon, "call", return_value=answer) as called:
            page = self.client.post(self.url, {"why": f"https://ripraptor.com{tin.get_absolute_url()}"}).content.decode()
        self.assertEqual(called.call_count, 1)                               # one search of Amazon
        self.assertEqual(called.call_args[0][1]["keywords"], tin.name)       # as a read asks: by name, with no barcode
        part = page[page.index('<section id="why">'):page.index('<details id="log">')]
        self.assertIn("gave 3 results. One of them is this product, so it is linked to Amazon now (B0RIOLU)", part)
        self.assertIn("This product, by its name. Amazon sells it by invitation only: shown as Invite only with its "
                      "price.", part)
        self.assertIn("Amazon.co.uk, new, 11.36 GBP, IN_STOCK (&quot;Available by invitation&quot;)", part)
        self.assertIn("Another of our products: Mega Evolution Ascended Heroes Mini Tin Pikachu &amp; Tepig.", part)
        self.assertIn("Card Shop Ltd, new, 24.0 GBP, IN_STOCK", part)
        self.assertIn("The name does not match.", part)
        tin.refresh_from_db()
        self.assertEqual(tin.amazon_asin, "B0RIOLU")
        # Asked again, it says the product is linked already and changes nothing.
        with mock.patch.object(amazon, "call", return_value=answer):
            page = self.client.post(self.url, {"why": tin.slug}).content.decode()
        self.assertIn("This product is already linked to Amazon (B0RIOLU). Amazon has given no offer of its own for "
                      "it yet.", page)
        # No product at the address, and Amazon not answering, are said plainly; a GET shows the empty box.
        page = self.client.post(self.url, {"why": "https://ripraptor.com/products/no-such-thing/"}).content.decode()
        self.assertIn("No product on the site is at that address.", page)
        Product.objects.filter(pk=tin.pk).update(amazon_asin="")
        with mock.patch.object(amazon, "call", side_effect=amazon.AmazonError("Amazon API 429: TooManyRequests")):
            page = self.client.post(self.url, {"why": tin.slug}).content.decode()
        self.assertIn("Amazon did not answer: Amazon API 429: TooManyRequests", page)
        self.assertIn('name="why" value=""', self.client.get(self.url).content.decode())

    def test_a_result_the_name_rule_refused_can_be_linked_with_one_tap(self):
        """The owner, 7 Dec 2026, of a box Amazon's sellers word differently: "Why didn't we get this amazon listing"."""
        box = make_product(make_set(make_game()), name="Pokémon Collect 151 Chinese Dream Figure Box Vol.2",
                           slug="collect-151-dream-figure-box-vol2")
        theirs = api_item("B0DREAM002", "Pokemon | Dream Painting 151 Vol.2 | Figurine Blind Box", price="19.99", ean="",
                          seller="Card Kings Ltd")
        with mock.patch.object(amazon, "call", return_value={"searchResult": {"items": [theirs]}}):
            page = self.client.post(self.url, {"why": box.slug}).content.decode()
        part = page[page.index('<section id="why">'):page.index('<section id="link">')]
        self.assertIn("The name does not match.", part)
        self.assertIn("None of them is this product, so it is not linked to Amazon.", part)
        self.assertIn(f'<input type="hidden" name="link_product" value="{box.slug}">'
                      '<input type="hidden" name="link_amazon" value="B0DREAM002">'
                      '<input type="submit" value="This is the product: link it">', part)
        with mock.patch.object(amazon, "call", return_value={"itemsResult": {"items": [theirs]}}) as called:
            response = self.client.post(self.url, {"link_product": box.slug, "link_amazon": "B0DREAM002"}, follow=True)
        self.assertEqual(called.call_args[0][0], "getItems")                 # one call, for that item
        self.assertEqual(called.call_args[0][1]["itemIds"], ["B0DREAM002"])
        said = " ".join(str(message) for message in response.context["messages"])
        self.assertIn("Linked: Pokémon Collect 151 Chinese Dream Figure Box Vol.2 is B0DREAM002 on Amazon.", said)
        self.assertIn('Amazon calls it "Pokemon | Dream Painting 151 Vol.2 | Figurine Blind Box".', said)
        self.assertIn("Card Kings Ltd sells it on Amazon, not Amazon itself: its price is shown as plus delivery", said)
        box.refresh_from_db()
        self.assertEqual(box.amazon_asin, "B0DREAM002")
        self.assertIsNotNone(box.amazon_checked_at)
        # Linked, so a result is not offered again.
        with mock.patch.object(amazon, "call", return_value={"searchResult": {"items": [theirs]}}):
            page = self.client.post(self.url, {"why": box.slug}).content.decode()
        self.assertNotIn("This is the product: link it", page)

    def test_a_pasted_amazon_page_is_linked_and_a_wrong_one_refused(self):
        pset = make_set(make_game())
        box = make_product(pset, name="Dream Figure Box Vol.2", slug="dream-figure-box-vol2")
        other = make_product(pset, name="Dream Figure Box Vol.1", slug="dream-figure-box-vol1")
        Product.objects.filter(pk=other.pk).update(amazon_asin="B0DREAM001")
        item = api_item("B0DREAM002", "Pokemon | Dream Painting 151 Vol.2 | Figurine Blind Box", ean="")

        def link(product, page, answer=None, error=None):
            patched = mock.patch.object(amazon, "call", **({"side_effect": error} if error else
                                                           {"return_value": answer or {"itemsResult": {"items": [item]}}}))
            with patched as called:
                response = self.client.post(self.url, {"link_product": product, "link_amazon": page}, follow=True)
            return " ".join(str(message) for message in response.context["messages"]), called

        # What is not an item's page on Amazon's UK store is refused before Amazon is asked.
        for pasted in ("https://www.amazon.com/dp/B0DREAM002", "https://amzn.eu/d/abc1234", "dream painting",
                       "https://www.amazon.co.uk/s?k=dream+painting+151", "B0DREAM", ""):
            with self.subTest(pasted=pasted):
                said, called = link(box.slug, pasted)
                self.assertIn("That is not an item's page on Amazon.co.uk.", said)
                self.assertEqual(called.call_count, 0)
        said, _ = link("no-such-product", "B0DREAM002")
        self.assertIn("No product on the site is at that address.", said)
        # A page another product is linked to is refused, naming it.
        said, called = link(box.slug, "https://www.amazon.co.uk/dp/B0DREAM001")
        self.assertIn("Dream Figure Box Vol.1 is already linked to that Amazon page.", said)
        self.assertEqual(called.call_count, 0)
        # An id Amazon's UK store does not have is refused.
        said, _ = link(box.slug, "B0DREAM002", answer={"itemsResult": {"items": []}})
        self.assertIn("Amazon's UK store has no item B0DREAM002.", said)
        box.refresh_from_db()
        self.assertEqual(box.amazon_asin, "")
        # Every way a UK page is written is read; Amazon itself selling it is said.
        for pasted in ("https://www.amazon.co.uk/Pokemon-Dream-Painting/dp/B0DREAM002/ref=sr_1_2?keywords=x",
                       "amazon.co.uk/gp/product/b0dream002", "https://m.amazon.co.uk/gp/aw/d/B0DREAM002",
                       " b0dream002 "):
            with self.subTest(pasted=pasted):
                Product.objects.filter(pk=box.pk).update(amazon_asin="")
                said, _ = link(f"https://ripraptor.com{box.get_absolute_url()}", pasted)
                self.assertIn("Linked: Dream Figure Box Vol.2 is B0DREAM002 on Amazon.", said)
                self.assertIn("Amazon itself sells it: its price is shown.", said)
                box.refresh_from_db()
                self.assertEqual(box.amazon_asin, "B0DREAM002")
        # Amazon not answering: linked all the same, and said.
        Product.objects.filter(pk=box.pk).update(amazon_asin="")
        said, _ = link(box.slug, "B0DREAM002", error=amazon.AmazonError("Amazon API 429: TooManyRequests"))
        self.assertIn("Linked: Dream Figure Box Vol.2 is B0DREAM002 on Amazon.", said)
        self.assertIn("Amazon did not answer just now (Amazon API 429: TooManyRequests)", said)

    def test_linking_another_page_hides_the_price_of_the_one_before(self):
        from .testing import make_listing

        box = make_product(make_set(make_game()), name="Dream Figure Box Vol.2", slug="dream-figure-box-vol2")
        Product.objects.filter(pk=box.pk).update(amazon_asin="B0WRONG001")
        shop = Retailer.objects.create(name="Amazon", slug="amazon", website="https://www.amazon.co.uk/",
                                       source_type=Retailer.Source.AMAZON)
        held = make_listing(box, shop, price="45.00", url="https://www.amazon.co.uk/dp/B0WRONG001")
        item = api_item("B0DREAM002", "Pokemon | Dream Painting 151 Vol.2 | Figurine Blind Box", ean="")
        with mock.patch.object(amazon, "call", return_value={"itemsResult": {"items": [item]}}):
            response = self.client.post(self.url, {"link_product": box.slug, "link_amazon": "B0DREAM002"}, follow=True)
        self.assertIn("It was linked to B0WRONG001 before.",
                      " ".join(str(message) for message in response.context["messages"]))
        held.refresh_from_db()
        self.assertEqual(held.availability, Listing.Availability.OUT_OF_STOCK)

    def test_it_names_amazons_rule_on_price_tracking(self):
        self.assertContains(self.client.get(self.url), "must not have price tracking or price alerts")

    def test_only_staff(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)


class AmazonPolicyTests(TestCase):
    """Amazon Associates rules the site keeps: no Amazon picture is stored, and Amazon's statement shows
    on every page and beside its buttons while Amazon links carry our tag."""

    def test_no_amazon_picture_is_asked_for_or_kept(self):
        from . import amazon
        from .importers import Offer

        self.assertFalse([name for name in amazon.RESOURCES if name.startswith("images")])
        offer = amazon.item_offer(api_item("B0TEST", "Surging Sparks Booster Box", "99.99"), Offer)
        self.assertEqual(offer.image, "")

    def test_the_statement_is_on_every_page_and_beside_the_amazon_buttons_while_tagged(self):
        game = make_game()
        product = make_product(make_set(game))
        line = "As an Amazon Associate, RipRaptor earns from qualifying purchases."
        with override_settings(RIPRAPTOR_AMAZON_PARTNER_TAG="ripraptor-21"):
            for url in (reverse("web:home"), game.get_absolute_url(), reverse("web:about")):
                with self.subTest(url=url):
                    self.assertContains(self.client.get(url), line, count=1)
            page = self.client.get(product.get_absolute_url())
            self.assertContains(page, f"/go/search/{product.slug}/amazon/")
            # The footer, and beside the Amazon button in the price box.
            self.assertContains(page, line, count=2)
        with override_settings(RIPRAPTOR_AMAZON_PARTNER_TAG=""):
            self.assertNotContains(self.client.get(product.get_absolute_url()), line)

    def test_the_privacy_part_of_the_terms_is_linked_from_every_footer_and_names_shop_cookies(self):
        home = self.client.get(reverse("web:home"))
        self.assertContains(home, f'href="{reverse("web:terms")}#terms-data">Privacy</a>')
        terms = self.client.get(reverse("web:terms"))
        self.assertContains(terms, 'id="terms-data"')
        self.assertContains(terms, "may set its own cookies to record that you came from RipRaptor")
