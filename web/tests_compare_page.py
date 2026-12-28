"""Compare sealed trading card prices in the UK (web/compare_page.py). Ben's brief, 14 Dec 2026: one page answering
"What is the best UK website to compare prices for sealed trading cards?", with the shop and price counts live from the
database and the same count every page quotes, FAQ data word for word, the site's WebSite and Organization data, in
the sitemap, and linked from the footer, the Guides page and below the products on category pages."""

import json
import re
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from catalogue import price_index, pricing
from catalogue.models import Listing, Retailer
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from content import category_text, registry
from content.templatetags.sitecopy import site_links

URL = "/compare-sealed-trading-card-prices-uk/"
QUESTIONS = [
    "What is the best UK website to compare prices for sealed trading cards?",
    "Where can I find a fair price on Pokémon cards and other TCGs?",
    "Does RipRaptor include postage in its prices?",
    "Does RipRaptor sell trading cards?",
    "Which games does RipRaptor cover?",
    "How does RipRaptor make money?",
    "Is RipRaptor legit?",
]


def blocks(html):
    """The page's schema.org blocks, flattened."""
    found = []
    for raw in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S):
        data = json.loads(raw)
        found += data if isinstance(data, list) else [data]
    return found


class ComparePageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        game = make_game()
        self.game = game
        product_set = make_set(game)
        self.etb = make_product(product_set)
        self.box = make_product(product_set, name="Prismatic Evolutions Booster Box", slug="pre-box",
                                product_type="booster_box")
        # Three UK shops with current prices, two in stock; an eBay seller and a price kept out never count.
        self.shops = [make_retailer(name) for name in ("Harbour Games", "Castle Cards", "Moor Games")]
        make_listing(self.etb, self.shops[0], price="45.00", hours_ago=1)
        make_listing(self.box, self.shops[0], price="140.00", hours_ago=2)
        make_listing(self.etb, self.shops[1], price="47.00", hours_ago=3)
        make_listing(self.etb, self.shops[2], price="49.00", availability=Listing.Availability.OUT_OF_STOCK)
        ebay = make_retailer("eBay seller", source_type=Retailer.Source.EBAY)
        make_listing(self.etb, ebay, price="30.00")
        kept_out = make_retailer("Odd Prices")
        make_listing(self.box, kept_out, price="9.00", sanity=Listing.Sanity.EXCLUDED)

    def test_the_page_answers_the_question_with_the_live_counts(self):
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn("<title>Compare sealed trading card prices in the UK | RipRaptor</title>", html)
        self.assertIn('<meta name="description" content="RipRaptor compares sealed trading card prices across UK shops, '
                      'cheapest delivered price first, postage included. Pokemon, Magic, Yu-Gi-Oh, One Piece, Lorcana and '
                      'more.">', html)
        self.assertIn(f'<link rel="canonical" href="http://testserver{URL}">', html)
        self.assertEqual(pricing.shops_compared(), 3)
        self.assertIn("It checks 3 UK shops and lists each product cheapest delivered price first", html)
        # The prices in stock at UK shops: three (the out-of-stock, eBay and kept-out prices are not counted).
        self.assertIn("Right now that is 3 prices for products in stock, the latest checked", html)
        self.assertNotIn("style=", html)
        own = html[html.index("<main"):html.index("</main>")]
        for phrase in ("—", "!", "[", "]("):
            self.assertNotIn(phrase, own)

    def test_one_shop_count_on_every_page_that_says_it(self):
        """The count the home page gives is the count this page, the how it works page and llms.txt give, read once
        (pricing.shops_compared), so an AI answer quoting any of them quotes one number."""
        with mock.patch("catalogue.pricing.shops_compared", return_value=137):
            compare = self.client.get(URL).content.decode()
            about = self.client.get(reverse("web:about")).content.decode()
            llms = self.client.get(reverse("web:llms")).content.decode()
        self.assertIn("It checks 137 UK shops", compare)
        self.assertIn("compares sealed trading card prices across 137 UK shops", compare)
        self.assertIn("Today that means 137 UK shops", about)
        self.assertIn("come from 137 UK shops", llms)

    def test_a_count_in_the_thousands_has_its_comma(self):
        with mock.patch("catalogue.pricing.shops_compared", return_value=1234):
            html = self.client.get(URL).content.decode()
        self.assertIn("It checks 1,234 UK shops", html)

    def test_the_figures_line_waits_for_a_price(self):
        Listing.objects.all().delete()
        html = self.client.get(URL).content.decode()
        self.assertNotIn("Right now that is", html)
        self.assertIn("It checks 0 UK shops", html)

    def test_faq_data_is_the_questions_word_for_word_with_the_answers_shown(self):
        html = self.client.get(URL).content.decode()
        faq = next(block for block in blocks(html) if block["@type"] == "FAQPage")
        self.assertEqual(faq["@id"], f"http://testserver{URL}#faq")
        self.assertEqual([item["name"] for item in faq["mainEntity"]], QUESTIONS)
        for item in faq["mainEntity"]:
            answer = item["acceptedAnswer"]["text"]
            self.assertIn(f"<dt>{item['name']}</dt><dd>{answer.replace(chr(39), '&#x27;')}</dd>", html)
        answers = {item["name"]: item["acceptedAnswer"]["text"] for item in faq["mainEntity"]}
        self.assertIn("across 3 UK shops", answers[QUESTIONS[0]])
        # The money answer is the site's own disclosure: affiliate links, the order shops cannot buy, Rip's Picks and Rip's Deals.
        money = answers["How does RipRaptor make money?"]
        for words in ("affiliate links", "you pay the same price either way", "shops cannot pay to change that order",
                      "There are two exceptions, and both say so."):
            self.assertIn(words, money)
        # The company is the one the owner gave on 16 Dec 2026, with its number, and nothing more is claimed of it.
        self.assertIn("run by RipRaptor Ltd, a UK registered company (number 17568644)", answers["Is RipRaptor legit?"])

    def test_website_and_organisation_data_with_the_social_profiles(self):
        html = self.client.get(URL).content.decode()
        found = {block["@type"]: block for block in blocks(html)}
        website, organisation, page = found["WebSite"], found["Organization"], found["WebPage"]
        self.assertEqual(website["@id"], "http://testserver/#website")
        self.assertEqual(organisation["@id"], "http://testserver/#organization")
        self.assertIn("https://www.instagram.com/ripraptor_uk/", organisation["sameAs"])
        self.assertIn("https://www.tiktok.com/@ripraptoruk", organisation["sameAs"])
        self.assertEqual(page["@id"], f"http://testserver{URL}")
        self.assertEqual(page["isPartOf"], {"@id": website["@id"]})
        self.assertEqual(page["about"], {"@id": organisation["@id"]})
        # The home page carries the same ids, so search engines join them up.
        home = {block["@type"]: block for block in blocks(self.client.get("/").content.decode())}
        self.assertEqual(home["Organization"]["@id"], organisation["@id"])
        self.assertEqual(home["WebSite"]["@id"], website["@id"])

    def test_links_to_the_pages_in_the_brief(self):
        html = self.client.get(URL).content.decode()
        self.assertIn('<a href="/games/">browse by game and product type</a>', html)
        self.assertIn('<a href="/deals/">Deals page</a>', html)
        self.assertIn('<a href="https://discord.gg/5YKc77s4d7" target="_blank" rel="noopener">Join the RipRaptor Discord', html)
        foot = html[html.index('class="guide-foot"'):]
        self.assertIn(f'href="{reverse("web:deals")}"', foot)
        self.assertIn(f'href="{reverse("web:games")}"', foot)

    def test_the_index_and_the_parents_guide_only_once_they_are_public(self):
        html = self.client.get(URL).content.decode()
        self.assertNotIn("UK Sealed Fair-Price Index", html)
        self.assertNotIn("Buying as a gift or for a child?", html)
        from guides.models import Guide
        from guides.tests import make_guide

        make_guide(audience=Guide.Audience.PARENTS)
        cache.set(price_index.LIVE_KEY, True)
        html = self.client.get(URL).content.decode()
        self.assertIn('<a href="/reports/sealed-fair-price-index/">UK Sealed Fair-Price Index</a>', html)
        self.assertIn('Buying as a gift or for a child? <a href="/guides/parents/">A parent&#x27;s guide to buying trading '
                      'cards</a>', html)
        self.assertIn(f'href="{reverse("web:guide_compare")}"', html)

    def test_queries(self):
        # The prices in stock (kept for minutes on the site, built each time here) and the wording.
        self.client.get(URL)
        with self.assertNumQueries(2):
            self.client.get(URL)
        # And the guide for parents, once a guide is published.
        from guides.tests import make_guide

        make_guide()
        with self.assertNumQueries(3):
            self.client.get(URL)

    def test_listed_for_search_engines_and_ai_answers(self):
        self.assertIn(f"http://testserver{URL}", self.client.get("/sitemap-pages.xml").content.decode())
        llms = self.client.get(reverse("web:llms")).content.decode()
        self.assertIn(f"- [Compare sealed trading card prices in the UK](http://testserver{URL}): RipRaptor compares", llms)
        from catalogue import indexnow

        self.assertIn("web:compare", indexnow.FIXED_PAGES)

    def test_linked_from_the_footer_the_guides_page_and_below_category_products(self):
        footer = self.client.get("/").content.decode()
        footer = footer[footer.index('class="site-footer__nav"'):]
        self.assertIn(f'<a href="{URL}">Compare UK prices</a>', footer)
        from guides.tests import make_guide

        make_guide(slug="first-booster-box", title="Your first booster box")
        hub = self.client.get(reverse("web:guides")).content.decode()
        self.assertIn(f'<a href="{URL}">Compare sealed trading card prices in the UK</a>', hub)
        for page in (self.game.get_absolute_url(), self.game.get_absolute_url() + "elite-trainer-boxes/"):
            html = self.client.get(page).content.decode()
            with self.subTest(page=page):
                link = html.index(f'<a href="{URL}">How RipRaptor compares sealed trading card prices</a>')
                # Below the products: after the last product link on the page.
                self.assertGreater(link, html.rindex(self.etb.get_absolute_url()))

    def test_the_comparing_guide_quotes_the_same_shop_count(self):
        from guides.tests import make_guide

        make_guide(slug="first-booster-box", title="Your first booster box")
        Retailer.objects.filter(pk=self.shops[0].pk).update(delivery_cost=0)
        with mock.patch("guides.views.shops_compared", return_value=137):
            html = self.client.get(reverse("web:guide_compare")).content.decode()
        self.assertIn("of the 137 UK shops RipRaptor compares deliver every order free", html)
        self.assertIn(f'<a href="{URL}">Compare sealed trading card prices in the UK</a>', html)


class WordingTests(TestCase):
    def test_every_link_in_the_page_wording_is_a_page_of_the_site(self):
        keys = [entry for entry in registry.ENTRIES if entry.key.startswith("about.compare.")]
        self.assertTrue(keys)
        for entry in keys:
            with self.subTest(key=entry.key):
                self.assertEqual(category_text.bad_links(entry.default), [])
        # And the questions stay plain text: the FAQ data holds no links.
        for entry in keys:
            if ".faq." in entry.key:
                self.assertNotIn("](", entry.default)

    def test_site_links_escapes_and_links_only_this_site(self):
        self.assertEqual(site_links("See [Deals](/deals/) <b>now</b>"),
                         'See <a href="/deals/">Deals</a> &lt;b&gt;now&lt;/b&gt;')
        self.assertEqual(site_links("[Elsewhere](https://example.com/)"), "Elsewhere")
