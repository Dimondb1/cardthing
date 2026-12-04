"""A product page's own paragraph and questions (web/product_words.py), its heading and data with the game's name,
its links to its set and kind, and the sitemap split by kind of page.

The owner, 4 Dec 2026, with a comparison against a competitor's product pages (two paragraphs, three questions and a
dozen related products each, where ours had a spec list): "ensure we are taking on all advice and 100% actioning these
issues". Every sentence is built from what the catalogue holds: one whose fact is missing is left out, and nothing is
written by hand."""

import json
import re
from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import RequestFactory, TestCase
from django.utils import timezone

from catalogue.models import Listing, Product
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from content.registry import REGISTRY
from web import hubs, product_words
from web.views import RELATED_MOST, text

TODAY = date(2026, 12, 4)


class Words(hubs.Words):
    """Site wording for one request, as a view's Words gives it."""

    def __init__(self):
        super().__init__(text, RequestFactory().get("/"))


class ParagraphTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.words = Words()
        self.set = make_set(make_game(), name="Delta Reign", slug="delta-reign", code="DLR")
        self.bundle = make_product(self.set, name="Mega Evolution Delta Reign Booster Bundle", slug="dr-bundle",
                                   product_type=Product.Type.BUNDLE, packs=6, cards_per_pack=10,
                                   release_date=date(2026, 11, 6), rrp=Decimal("24.99"))

    def test_the_paragraph_says_what_it_is_from_its_own_facts(self):
        said = product_words.about(self.words, self.bundle, TODAY, rrp=Decimal("24.99"))
        self.assertEqual(said, (
            "Mega Evolution Delta Reign Booster Bundle is a Pokémon booster bundle from the Delta Reign set. "
            "It was released on 6 Nov 2026. "
            "A few booster packs sold together, often 6, without the extras of a bigger box. "
            "This one holds 6 packs of 10 cards each. "
            "Its RRP is £24.99, before delivery."))
        for mark in ("—", "!"):
            self.assertNotIn(mark, said)

    def test_a_sentence_with_no_fact_behind_it_is_left_out(self):
        plain = make_product(self.set, name="Delta Reign Poster", slug="dr-poster", product_type=Product.Type.OTHER)
        # Nothing known but its set: one sentence is not a paragraph.
        self.assertEqual(product_words.about(self.words, plain, TODAY), "")
        due = make_product(self.set, name="Delta Reign Tin", slug="dr-tin", product_type=Product.Type.TIN,
                           release_date=TODAY + timedelta(days=20))
        said = product_words.about(self.words, due, TODAY)
        self.assertIn("It is due out on 24 Dec 2026, and shops can move that date.", said)
        self.assertNotIn("RRP", said)
        self.assertNotIn("holds", said)

    def test_a_product_of_another_language_and_one_with_no_set_say_so(self):
        japanese = make_product(self.set, name="Delta Reign Booster Box Japanese", slug="dr-box-jp",
                                product_type=Product.Type.BOOSTER_BOX, language="ja", release_date=date(2026, 9, 1))
        self.assertIn("is a Japanese Pokémon booster box from the Delta Reign set.",
                      product_words.about(self.words, japanese, TODAY))
        Product.objects.filter(pk=japanese.pk).update(product_set=None)
        japanese.refresh_from_db()
        self.assertIn("Delta Reign Booster Box Japanese is a Japanese Pokémon booster box.",
                      product_words.about(self.words, japanese, TODAY))


class PageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        self.set = make_set(self.game, name="Delta Reign", slug="delta-reign", code="DLR")
        self.bundle = make_product(self.set, name="Mega Evolution Delta Reign Booster Bundle", slug="dr-bundle",
                                   product_type=Product.Type.BUNDLE, packs=6, cards_per_pack=10,
                                   release_date=date(2026, 11, 6), rrp=Decimal("24.99"))
        self.shops = [make_retailer(name) for name in ("Harbour Games", "Northgate Cards", "Kestrel Cards")]
        for shop, price in zip(self.shops, ("29.00", "31.00", "33.00")):
            make_listing(self.bundle, shop, price=price, delivery="2.00")
        for n in range(RELATED_MOST + 2):
            make_listing(make_product(self.set, name=f"Delta Reign Tin {n:02d}", slug=f"dr-tin-{n}",
                                      product_type=Product.Type.TIN), self.shops[0], price="12.00")

    def page(self, product=None):
        response = self.client.get((product or self.bundle).get_absolute_url())
        self.assertEqual(response.status_code, 200)
        return response, response.content.decode()

    def data(self, html):
        return json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1))

    def test_the_heading_and_the_product_data_name_the_game(self):
        response, html = self.page()
        self.assertIn('<h1 class="product-title">Pokémon Mega Evolution Delta Reign Booster Bundle</h1>', html)
        product = next(item for item in self.data(html) if item["@type"] == "Product")
        self.assertEqual(product["name"], "Pokémon Mega Evolution Delta Reign Booster Bundle")
        # A name that already says the game is left as it is.
        named = make_product(self.set, name="Pokémon Delta Reign Elite Trainer Box", slug="dr-etb")
        make_listing(named, self.shops[0], price="45.00")
        self.assertIn('<h1 class="product-title">Pokémon Delta Reign Elite Trainer Box</h1>', self.page(named)[1])

    def test_the_paragraph_and_the_questions_are_on_the_page_and_in_its_data_word_for_word(self):
        response, html = self.page()
        self.assertIn('<p class="details__summary">Mega Evolution Delta Reign Booster Bundle is a Pokémon booster '
                      "bundle from the Delta Reign set. It was released on 6 Nov 2026.", html)
        faq = response.context["faq"]
        questions = [question for question, _answer in faq]
        self.assertEqual(questions, [
            "How much is Mega Evolution Delta Reign Booster Bundle in the UK?",
            "When was Mega Evolution Delta Reign Booster Bundle released?",
            "What is in Mega Evolution Delta Reign Booster Bundle?",
            "Is Mega Evolution Delta Reign Booster Bundle under its RRP?",
            "Which UK shops have Mega Evolution Delta Reign Booster Bundle in stock?"])
        answers = dict(faq)
        checked = timezone.localtime(Listing.objects.get(product=self.bundle, retailer=self.shops[0]).last_checked)
        self.assertEqual(answers[questions[0]],
                         f"The cheapest we found is £31.00 delivered at Harbour Games, checked on "
                         f"{checked.day} {checked:%b %Y} at {checked:%H:%M}. 3 UK shops have it in stock. "
                         "Its RRP is £24.99, before delivery.")
        # An RRP never includes delivery: the shop's item price is what is compared.
        self.assertEqual(answers[questions[3]],
                         "No. The cheapest is £29.00 before delivery at Harbour Games, £4.01 over its RRP of £24.99.")
        self.assertEqual(answers[questions[4]], "3 UK shops we check list it. In stock now, cheapest first: "
                                                "Harbour Games, Northgate Cards and Kestrel Cards.")
        # The part a game's page uses, each question a heading; and the same strings as FAQPage data.
        self.assertIn('<section class="block hub-faq" aria-labelledby="product-faq-title">', html)
        self.assertEqual(html.count('<details class="hub-faq__item" open data-fold>'), 5)
        page_faq = next(item for item in self.data(html) if item["@type"] == "FAQPage")
        self.assertEqual([(q["name"], q["acceptedAnswer"]["text"]) for q in page_faq["mainEntity"]], faq)
        for key in ("product.about.what_set", "product.faq.title", "product.faq.price.q"):
            self.assertIn(key, REGISTRY)

    def test_a_sold_out_product_says_its_last_price_and_one_with_little_known_asks_nothing(self):
        Listing.objects.filter(product=self.bundle).update(availability=Listing.Availability.OUT_OF_STOCK)
        response, html = self.page()
        answers = dict(response.context["faq"])
        self.assertIn("Which UK shops have Mega Evolution Delta Reign Booster Bundle in stock?", answers)
        self.assertEqual(answers["Which UK shops have Mega Evolution Delta Reign Booster Bundle in stock?"],
                         "3 UK shops we check list it. None has it in stock now.")
        self.assertNotIn("Is Mega Evolution Delta Reign Booster Bundle under its RRP?", answers)
        bare = make_product(self.set, name="Delta Reign Poster", slug="dr-poster", product_type=Product.Type.OTHER)
        response, html = self.page(bare)
        self.assertEqual(response.context["faq"], [])
        self.assertNotIn("hub-faq", html)
        self.assertFalse(any(item["@type"] == "FAQPage" for item in self.data(html)))

    def test_the_page_links_to_its_set_its_kind_and_a_dozen_of_its_set(self):
        response, html = self.page()
        self.assertEqual(len(response.context["related"]), RELATED_MOST)
        self.assertEqual(RELATED_MOST, 12)
        self.assertIn(f'<a class="section-head__all" href="{self.set.get_absolute_url()}">See all', html)
        self.assertIn('<dd><a href="/games/pokemon/booster-bundles/">Booster bundle</a></dd>', html)
        # Saving is a button, not a page: no search engine is sent to a watchlist address for every product.
        saves = re.findall(r'<a class="button button--quiet button--save[^>]*>', html)
        self.assertTrue(saves)
        self.assertTrue(all('rel="nofollow"' in link and "/watchlist/?p=" in link for link in saves))

    def test_the_words_cost_no_query(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from web.views import fair_price

        product = Product.objects.select_related("game", "product_set").get(pk=self.bundle.pk)
        current = list(Listing.objects.filter(product=product).select_related("retailer"))
        cheapest = min(current, key=lambda listing: listing.shown_price)
        line = fair_price.rrp_line(product, cheapest.price)
        words = Words()
        words("product.faq.title")   # the wording itself is read once a request
        with CaptureQueriesContext(connection) as queries:
            product_words.about(words, product, TODAY, rrp=line.rrp)
            product_words.faq(words, product, TODAY, current=current, cheapest=cheapest, in_stock_count=3, listed=3,
                              rrp_line=line)
        self.assertEqual(len(queries), 0)


class SitemapPartsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        game = make_game()
        base = make_set(game)
        shop = make_retailer("Harbour Games")
        for n in range(4):
            make_listing(make_product(base, name=f"Prismatic Evolutions Tin {n}", slug=f"pe-tin-{n}",
                                      product_type=Product.Type.TIN), shop, price="12.00")

    def locs(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        return re.findall(r"<loc>http://testserver([^<]*)</loc>", response.content.decode())

    def test_the_index_lists_a_part_for_each_kind_of_page_that_has_any(self):
        parts = self.locs("/sitemap-index.xml")
        self.assertIn("/sitemap-products.xml", parts)
        self.assertIn("/sitemap-games.xml", parts)
        self.assertIn("/sitemap-sets.xml", parts)
        # Nothing published or in season: no part for it, so no part is ever empty.
        self.assertNotIn("/sitemap-guides.xml", parts)
        self.assertNotIn("/sitemap-weekly.xml", parts)
        self.assertIn("<sitemapindex", self.client.get("/sitemap-index.xml").content.decode())
        self.assertTrue(all(self.locs(part) for part in parts))

    def test_the_parts_together_are_the_whole_sitemap(self):
        whole = self.locs("/sitemap.xml")
        split = [loc for part in self.locs("/sitemap-index.xml") for loc in self.locs(part)]
        self.assertEqual(sorted(split), sorted(whole))
        self.assertEqual(len(self.locs("/sitemap-products.xml")), 4)
        self.assertTrue(all(loc.startswith("/games/pokemon/tins/") for loc in self.locs("/sitemap-products.xml")))
        self.assertEqual(self.client.get("/sitemap-nonsense.xml").status_code, 404)

    def test_robots_names_the_index_and_the_whole_list(self):
        body = self.client.get("/robots.txt").content.decode()
        self.assertIn("Sitemap: http://testserver/sitemap-index.xml\nSitemap: http://testserver/sitemap.xml\n", body)
