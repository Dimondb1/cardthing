"""Ask Rip and the price ratings in the guides. The owner, 30 Nov 2026, of the guides: "It doesn't mention ask rip, it's
such a useful element to be honest. Or it doesn't have our price ratings badges". Both are put in by the site, so a
guide written in Admin has them without a word of it being retyped. No test asks Rip anything: the box only opens
him."""

import re
from pathlib import Path

from django.contrib.staticfiles import finders
from django.urls import reverse

from catalogue import fair_price
from catalogue.models import Product
from catalogue.testing import make_listing, make_product
from web.tests_compact import switch

from . import views
from .tests import PageCase, add_section, make_guide

COMPARE = reverse("web:guide_compare")
CHIP = re.compile(r'<span class="fair fair--(\w+) fair--small">')
KEY = re.compile(r'<div class="guide-box fair-key">.*?</div>', re.S)


class AskRipTests(PageCase):
    def pages(self):
        return {url: self.client.get(url).content.decode() for url in (self.guide.get_absolute_url(), COMPARE)}

    def test_both_guides_say_what_rip_does_under_their_questions_list(self):
        switch()   # the look the site is in: the header has Ask
        for url, html in self.pages().items():
            with self.subTest(url):
                self.assertEqual(html.count('id="guide-ask-title"'), 1)
                self.assertIn('<h2 id="guide-ask-title" class="checker-panel__title">Not sure? Ask Rip</h2>', html)
                self.assertIn("Rip is RipRaptor&#x27;s shopping assistant.", html)
                # After the list of questions, before the first of them.
                self.assertLess(html.index('class="guide-jump"'), html.index('id="guide-ask-title"'))
                self.assertLess(html.index('id="guide-ask-title"'), html.index('<section class="guide-section"'))
                # The button opens him as the header's Ask does; with no script it is a link to the Find page.
                self.assertIn(f'<a class="button" href="{reverse("web:find")}" data-ask-also>Ask Rip</a>', html)
                self.assertIn(f'<a class="button button--quiet" href="{reverse("web:ask_rip_about")}">How Rip answers</a>',
                              html)
                self.assertEqual(html.count("<h1"), 1)

    def test_it_is_left_out_where_the_header_has_no_ask(self):
        switch(on=False)
        for url, html in self.pages().items():
            with self.subTest(url):
                self.assertNotIn("guide-ask-title", html)
                self.assertNotIn("data-ask-also", html)

    def test_the_button_only_ever_opens_him(self):
        script = Path(finders.find("js/ask-input.js")).read_text()
        self.assertIn('document.querySelectorAll("[data-ask-also]")', script)
        handler = script[script.index('querySelectorAll("[data-ask-also]")'):]
        handler = handler[:handler.index("data-ask-close")]
        self.assertIn("if (!beside()) openBeside(true);", handler)
        self.assertIn("else if (sheet.hidden) open();", handler)
        # It sends nothing: no fetch, no form.
        for word in ("fetch(", "submit(", "XMLHttpRequest"):
            self.assertNotIn(word, handler)


class RatingKeyTests(PageCase):
    def page(self, guide=None):
        response = self.client.get((guide or self.guide).get_absolute_url())
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_the_five_ratings_best_first_each_with_its_meaning(self):
        (key,) = KEY.findall(self.page())
        self.assertIn('<h3 class="guide-box__title">What the price ratings mean</h3>', key)
        self.assertEqual(CHIP.findall(key), ["lowest", "good", "fair", "above", "high"])
        for word, means in (("Lowest yet", "At or below the lowest price we have recorded for it."),
                            ("Good price", "At least 5% under its usual price, or close to its lowest."),
                            ("Fair price", "Within 5% of its usual price."),
                            ("Above average", "Up to 15% over its usual price."),
                            ("High price", "More than 15% over its usual price.")):
            self.assertIn(f'<span class="fair__word">{word}</span></span></dt><dd>{means}</dd>', key)
        self.assertIn("More bars mean a better price.", key)
        self.assertIn("No rating means we do not have enough prices for the product yet.", key)

    def test_its_shares_are_the_price_checks_own(self):
        means = {row["card_check"].key: row["means"] for row in views.rating_key(None)}
        self.assertEqual([row["card_check"].band for row in views.rating_key(None)], [5, 4, 3, 2, 1])
        self.assertIn(f"{float(fair_price.GOOD * 100):g}%", means["good"])
        self.assertIn(f"{float(fair_price.GOOD * 100):g}%", means["fair"])
        self.assertIn(f"{float(fair_price.HIGH * 100):g}%", means["above"])
        self.assertIn(f"{float(fair_price.HIGH * 100):g}%", means["high"])

    def test_it_sits_once_where_the_guide_checks_a_price(self):
        html = self.page()
        self.assertEqual(html.count("fair-key__list"), 1)
        # Under that section's price cards, over its Fair Price Checker.
        self.assertLess(html.index('class="guide-prices"'), html.index("fair-key__list"))
        self.assertLess(html.index("fair-key__list"), html.index('class="checker-panel checker-panel--inline">'))

    def test_with_no_checker_it_is_under_the_first_cards_that_carry_a_rating(self):
        other = make_guide(slug="first-box")
        add_section(other, "What is a booster pack?", body="One sealed pack.")
        rated = add_section(other, "Which box?", body="This one.")
        rated.products.add(self.etb)
        # No card has a rating yet, so there is nothing to explain.
        self.assertNotIn("fair-key", self.page(other))
        Product.objects.filter(pk=self.etb.pk).update(price_band=fair_price.GOOD_PRICE)
        html = self.page(other)
        self.assertEqual(html.count("fair-key__list"), 1)
        part = html[html.index('id="which-box"'):]
        self.assertLess(part.index('class="guide-prices"'), part.index("fair-key__list"))
        self.assertIn('<span class="fair fair--good fair--small">', part[:part.index("fair-key__list")])

    def test_a_guide_with_no_prices_has_no_key(self):
        plain = make_guide(slug="words-only")
        add_section(plain, "How do I pay safely?", body="By card.")
        self.assertNotIn("fair-key", self.page(plain))


class CompareRatingTests(PageCase):
    def setUp(self):
        super().setUp()
        # A boxed product in stock at two UK shops with an RRP: the comparing guide's RRP example.
        self.box = make_product(self.etb.product_set, name="Prismatic Evolutions Booster Bundle", product_type="bundle",
                                slug="prismatic-evolutions-booster-bundle", rrp="26.99")
        make_listing(self.box, self.harbour, price="25.00")
        make_listing(self.box, self.quay, price="26.00")

    def rrp(self):
        html = self.client.get(COMPARE).content.decode()
        start = html.index('<section class="guide-section" id="rrp"')
        return html, html[start:html.index("</section>", start)]

    def test_the_key_is_in_the_question_about_fair_prices_over_its_example(self):
        html, part = self.rrp()
        self.assertEqual(html.count("fair-key__list"), 1)
        self.assertEqual(CHIP.findall(KEY.findall(part)[0]), ["lowest", "good", "fair", "above", "high"])
        self.assertLess(part.index("fair-key__list"), part.index('class="guide-box guide-live"'))
        self.assertIn("Prismatic Evolutions Booster Bundle</a> has an RRP of £26.99.", part)

    def test_the_example_carries_its_own_rating_as_its_page_shows_it(self):
        # None stored yet: the example says nothing of a rating.
        _html, part = self.rrp()
        self.assertNotIn("Its Price check today:", part)
        Product.objects.filter(pk=self.box.pk).update(price_band=fair_price.GOOD_PRICE)
        _html, part = self.rrp()
        live = part[part.index('class="guide-box guide-live"'):]
        self.assertIn('<p class="fair-key__now">Its Price check today: <span class="fair fair--good fair--small">', live)
        self.assertEqual(CHIP.findall(live), ["good"])
        # Never High price beside a named shop.
        Product.objects.filter(pk=self.box.pk).update(price_band=fair_price.HIGH_PRICE)
        _html, part = self.rrp()
        self.assertNotIn("Its Price check today:", part)
