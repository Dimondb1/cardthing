"""The product file for ChatGPT's merchant portal (web/chatgpt_feed.py). The owner, 3 Dec 2026, with the portal's "Add
products to ChatGPT" screen: "I need help with this"; told it is built for shops that sell and is US only for now, he
chose "Upload it now anyway". The file may say only what is true of a site that compares prices and sells nothing."""

import csv
import gzip
import io
import json

from django.core.cache import cache
from django.test import TestCase, override_settings

from catalogue.models import Listing, Product, Retailer
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from content.registry import REGISTRY
from web import botcheck, chatgpt_feed, design

URL = "/feeds/chatgpt-products.jsonl.gz"
PICTURE = "https://cdn.harbour.example/pe-box.jpg"


@override_settings(RIPRAPTOR_SITE_URL="https://ripraptor.com")
class ChatGptFeedTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        self.set = make_set(self.game)
        self.harbour, self.north = make_retailer("Harbour Games"), make_retailer("Northgate Cards")
        self.box = make_product(self.set, name="Prismatic Evolutions Booster Box", slug="pe-box",
                                product_type=Product.Type.BOOSTER_BOX, image_url=PICTURE, ean="0820650859847")
        make_listing(self.box, self.harbour, price="150.00")                       # £150.00 delivered
        make_listing(self.box, self.north, price="139.00", delivery="2.95")        # £141.95 delivered: the cheapest

    def records(self):
        cache.clear()
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)
        return [json.loads(line) for line in gzip.decompress(response.content).decode().splitlines()]

    def test_a_row_is_the_cheapest_delivered_uk_shop_offer_and_says_who_sells_it(self):
        record, = self.records()
        self.assertEqual(record, {
            "item_id": str(self.box.pk),
            "title": "Pokémon Prismatic Evolutions Booster Box",
            "description": record["description"],
            "url": "https://ripraptor.com/games/pokemon/booster-boxes/pe-box/",
            "brand": "Pokémon",
            "seller_name": "Northgate Cards",
            "image_url": PICTURE,
            "availability": "in_stock",
            "price": "139.00 GBP",
            "target_countries": ["GB"],
            "store_country": "GB",
            "shipping_price": "2.95 GBP",
            "condition": "new",
            "product_category": "Trading cards > Pokémon > Booster box",
            "is_eligible_search": True,
            "is_eligible_checkout": False,
            "gtin": "0820650859847",
        })
        # In words: RipRaptor compares and does not sell, whose price it is, with its delivery, and when it was checked.
        description = record["description"]
        self.assertIn("RipRaptor is a UK price comparison site and does not sell it.", description)
        self.assertIn("£139.00 at Northgate Cards, plus £2.95 UK delivery, checked ", description)
        self.assertNotIn("—", description)
        self.assertNotIn("!", description)
        self.assertLessEqual(len(record["title"]), chatgpt_feed.TITLE_MOST)
        # The eleven fields OpenAI's format requires are all there.
        for field in chatgpt_feed.FIELDS[:11]:
            self.assertTrue(record[field], field)

    def test_ebay_and_amazon_prices_are_never_in_it(self):
        ebay = make_retailer("eBay", source_type=Retailer.Source.EBAY)
        amazon = make_retailer("Amazon", source_type=Retailer.Source.AMAZON)
        make_listing(self.box, ebay, price="99.00")
        make_listing(self.box, amazon, price="95.00")
        only_ebay = make_product(self.set, name="Prismatic Evolutions Booster Bundle", slug="pe-bundle",
                                 product_type=Product.Type.BUNDLE, image_url=PICTURE)
        make_listing(only_ebay, ebay, price="30.00")
        record, = self.records()
        self.assertEqual((record["seller_name"], record["price"]), ("Northgate Cards", "139.00 GBP"))

    def test_only_a_price_that_is_known_current_and_not_doubted_counts(self):
        Listing.objects.filter(retailer=self.north).update(delivery_known=False)      # delivery not known
        self.assertEqual(self.records()[0]["seller_name"], "Harbour Games")
        self.assertEqual(self.records()[0]["shipping_price"], "0.00 GBP")              # free, said as nothing charged
        self.assertIn("with free UK delivery", self.records()[0]["description"])
        Listing.objects.filter(retailer=self.north).update(delivery_known=True, sanity=Listing.Sanity.DOUBTFUL)
        self.assertEqual(self.records()[0]["seller_name"], "Harbour Games")
        Listing.objects.update(sanity=Listing.Sanity.OK, availability=Listing.Availability.OUT_OF_STOCK)
        self.assertEqual(self.records(), [])                                           # nobody has it: left out

    def test_a_pre_order_is_said_to_be_one_and_stock_comes_first(self):
        Listing.objects.filter(retailer=self.north).update(availability=Listing.Availability.PREORDER)
        record, = self.records()
        self.assertEqual((record["availability"], record["seller_name"]), ("in_stock", "Harbour Games"))
        Listing.objects.update(availability=Listing.Availability.PREORDER)
        record, = self.records()
        self.assertEqual((record["availability"], record["seller_name"]), ("pre_order", "Northgate Cards"))
        self.assertIn("the cheapest pre-order at a UK shop we check", record["description"])

    def test_nothing_is_made_up_to_fill_a_required_field(self):
        no_picture = make_product(self.set, name="Prismatic Evolutions Tin", slug="pe-tin", product_type=Product.Type.TIN)
        make_listing(no_picture, self.harbour, price="25.00")
        hidden = make_product(self.set, name="Prismatic Evolutions Poster Box", slug="pe-poster", image_url=PICTURE,
                              is_active=False)
        make_listing(hidden, self.harbour, price="20.00")
        sports = make_game(name="Sports cards", slug="sports-cards")
        football = make_set(sports, name="Match Attax 2026/27", slug="match-attax", code="")
        topps = make_product(football, name="Topps Match Attax 2026/27 Booster Tin", slug="ma-tin",
                             product_type=Product.Type.TIN, image_url=PICTURE)
        nameless = make_product(football, name="Football Stars Mega Tin", slug="stars-tin", product_type=Product.Type.TIN,
                                image_url=PICTURE)
        make_listing(topps, self.harbour, price="12.00")
        make_listing(nameless, self.harbour, price="12.00")
        Product.objects.filter(pk=self.box.pk).update(ean="1234567890123")     # a wrong check digit
        found = {record["url"].rsplit("/", 2)[1]: record for record in self.records()}
        self.assertEqual(sorted(found), ["ma-tin", "pe-box"])
        self.assertEqual(found["ma-tin"]["brand"], "Topps")                    # a sports product's maker, from its name
        self.assertNotIn("gtin", found["pe-box"])
        self.assertEqual(chatgpt_feed.gtin("0820650859847"), "0820650859847")
        self.assertEqual(chatgpt_feed.gtin("082065085984"), "")                # twelve digits, wrong check digit

    def test_the_same_rows_come_as_jsonl_and_csv_plain_and_gzipped(self):
        packed = self.client.get(URL)
        self.assertEqual((packed["Content-Type"], packed["X-Robots-Tag"]), ("application/gzip", "noindex"))
        self.assertIn('filename="ripraptor-products.jsonl.gz"', packed["Content-Disposition"])
        plain = self.client.get("/feeds/chatgpt-products.jsonl")
        self.assertEqual(plain["Content-Type"], "application/x-ndjson; charset=utf-8")
        self.assertEqual(plain.content, gzip.decompress(packed.content))
        table = self.client.get("/feeds/chatgpt-products.csv")
        self.assertEqual(table["Content-Type"], "text/csv; charset=utf-8")
        head, row = list(csv.reader(io.StringIO(table.content.decode())))
        self.assertEqual(tuple(head), chatgpt_feed.FIELDS)
        cells = dict(zip(head, row))
        # A list as JSON and booleans as true and false, as OpenAI's format asks of a delimited file.
        self.assertEqual((cells["target_countries"], cells["is_eligible_search"], cells["is_eligible_checkout"]),
                         ('["GB"]', "true", "false"))
        self.assertEqual((cells["price"], cells["gtin"]), ("139.00 GBP", "0820650859847"))
        self.assertEqual(gzip.decompress(self.client.get("/feeds/chatgpt-products.csv.gz").content), table.content)
        self.assertEqual(self.client.get("/feeds/chatgpt-products.xml").status_code, 404)
        self.assertEqual(self.client.head(URL).status_code, 200)
        self.assertEqual(self.client.post(URL).status_code, 405)

    def test_it_is_built_from_two_queries_and_the_wording_and_then_kept_an_hour(self):
        for n in range(3):
            more = make_product(self.set, name=f"Prismatic Evolutions Tin {n}", slug=f"pe-tin-{n}",
                                product_type=Product.Type.TIN, image_url=PICTURE)
            make_listing(more, self.harbour, price="25.00")
        with self.assertNumQueries(3):   # the offers, the site's wording once, the products: however many rows
            self.assertEqual(len(chatgpt_feed.rows()), 4)
        cache.clear()
        chatgpt_feed.snapshot()
        with self.assertNumQueries(0):
            chatgpt_feed.snapshot()
        self.assertGreaterEqual(chatgpt_feed.FEED_SECONDS, 3600)

    def test_openai_reaches_it_past_the_visitor_check_and_its_words_are_site_wording(self):
        self.assertTrue(URL.startswith(botcheck.OPEN_PREFIXES))
        self.assertIn("feed_chatgpt", design.NOT_PAGES)
        for key in ("feeds.chatgpt.description", "feeds.chatgpt.description_preorder", "feeds.chatgpt.delivery",
                    "feeds.chatgpt.delivery_free"):
            self.assertIn(key, REGISTRY)
