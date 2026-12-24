"""Ask Rip and the price ratings in the guides. The owner, 30 Nov 2026, of the guides: "It doesn't mention ask rip, it's
such a useful element to be honest. Or it doesn't have our price ratings badges". Both are put in by the site, so a
guide written in Admin has them without a word of it being retyped. No test asks Rip anything: the box only opens
him."""

import re
from pathlib import Path

from django.contrib.staticfiles import finders
from django.urls import reverse

from decimal import Decimal

from django.utils import timezone

from catalogue import fair_price
from catalogue.models import Listing, Product
from catalogue.testing import make_game, make_set, make_listing, make_product, make_retailer
from catalogue.tests_fair_price import record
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
                # After the first answer, before the second: the answer the reader came for is not held back by it
                # (a test of the site, 15 Dec 2026: "article contents card delays answer"). Until then it sat
                # between the list of questions and the first of them.
                first = html.index('<section class="guide-section"')
                self.assertLess(html.index('class="guide-jump"'), first)
                self.assertLess(first, html.index('id="guide-ask-title"'))
                self.assertLess(html.index('id="guide-ask-title"'), html.index('<section class="guide-section"', first + 1))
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
        # £53.98 today is 9% under its usual £59.60, and not its lowest: a good price.
        record(self.etb, ["60.00"] * 19 + ["52.00"], timezone.localdate())
        html = self.page(other)
        self.assertEqual(html.count("fair-key__list"), 1)
        part = html[html.index('id="which-box"'):]
        self.assertLess(part.index('class="guide-prices"'), part.index("fair-key__list"))
        self.assertIn('<span class="fair fair--good fair--small">', part[:part.index("fair-key__list")])

    def test_a_guide_with_no_prices_has_no_key(self):
        plain = make_guide(slug="words-only")
        add_section(plain, "How do I pay safely?", body="By card.")
        self.assertNotIn("fair-key", self.page(plain))


def card_of(html, product):
    """The price card of ``product`` on the page, or "" when it has none."""
    marker = f'data-compare="guide_card">{product.name}</a></h3>'
    if marker not in html:
        return ""
    start = html.rindex('<li class="card guide-card">', 0, html.index(marker))
    return html[start:html.index("</li>", start)]


class CardReasonTests(PageCase):
    """The owner, 30 Nov 2026, of a £39.98 bundle marked High price in the parent's guide with nothing saying why:
    "Don't just bang a high price label on it ... pick one with a good price on it and explain the price"."""

    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()
        # The guide's fair price question is the one with the checker (PageCase.what), and its pick is the box.
        self.moor = make_retailer("Moor Toys")

    def page(self):
        response = self.client.get(self.guide.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def other_box(self, name, price, usual, shops=2):
        box = make_product(self.etb.product_set, name=name, slug=name.lower().replace(" ", "-"))
        for shop in (self.harbour, self.quay, self.moor)[:shops]:
            make_listing(box, shop, price=price)
        # A day a pound cheaper than today, so today is a good price and not the lowest yet.
        record(box, [usual] * 19 + [str(Decimal(price) - 1)], self.today)
        return box

    def test_a_card_says_why_it_has_its_rating(self):
        record(self.etb, ["60.00"] * 19 + ["52.00"], self.today)    # £53.98 delivered today, usual £59.60
        card = card_of(self.page(), self.etb)
        self.assertIn('<span class="fair fair--good fair--small">', card)
        self.assertIn('<p class="guide-card__stock">Good price: £5.62 under its usual price of £59.60.</p>', card)
        # Where the guide explains the ratings, the card shows the figures the rating rests on.
        facts = card[card.index('<dl class="fair-facts">'):card.index("</dl>")]
        for label, figure in (("Today", "£53.98"), ("Average of 20 days", "£59.60"), ("Lowest", "£52.00")):
            self.assertIn(f"<dt>{label}</dt><dd>{figure}", facts)

    def test_a_card_with_no_rating_says_nothing_of_one(self):
        card = card_of(self.page(), self.etb)
        self.assertNotIn("fair fair--", card)
        self.assertNotIn("fair-facts", card)
        self.assertEqual(card.count('class="guide-card__stock"'), 1)   # only how many shops have it

    def test_where_ratings_are_explained_a_dear_pick_gives_way_to_one_at_a_good_price(self):
        record(self.etb, ["40.00"] * 20, self.today)           # £53.98 today: High price
        good = self.other_box("Surging Sparks Elite Trainer Box", "45.00", "50.00", shops=3)
        fair_price.refresh_bands()
        html = self.page()
        self.assertEqual(card_of(html, self.etb), "")
        card = card_of(html, good)
        self.assertIn('<p class="guide-card__stock">Good price: £4.70 under its usual price of £49.70.</p>', card)
        self.assertIn('<dl class="fair-facts">', card)
        self.assertNotIn("High price", html[html.index('class="guide-prices"'):html.index("fair-key__list")])

    def test_the_most_stocked_of_the_same_kind_stands_in_never_another_kind_or_language(self):
        record(self.etb, ["40.00"] * 20, self.today)
        self.other_box("Surging Sparks Elite Trainer Box", "45.00", "50.00", shops=2)
        most = self.other_box("Journey Together Elite Trainer Box", "45.00", "50.00", shops=3)
        bundle = self.other_box("Surging Sparks Booster Bundle", "25.00", "30.00", shops=3)
        Product.objects.filter(pk=bundle.pk).update(product_type="bundle")
        japanese = self.other_box("Terastal Festival Elite Trainer Box (Japanese)", "45.00", "50.00", shops=3)
        self.assertEqual(japanese.language, "ja")
        fair_price.refresh_bands()
        html = self.page()
        self.assertNotEqual(card_of(html, most), "")
        for other in (self.etb, bundle, japanese):
            self.assertEqual(card_of(html, other), "", other.name)

    def test_a_guide_about_one_game_never_takes_its_example_from_another(self):
        """A test of the site, 23 Dec 2026: the Pokémon guide for parents showed a Magic bundle as its live price."""
        magic = make_product(make_set(make_game("Magic: The Gathering", slug="magic-the-gathering"), "The Hobbit"),
                             name="The Hobbit Bundle", slug="the-hobbit-bundle", product_type="bundle")
        for shop in (self.harbour, self.quay, self.moor):
            make_listing(magic, shop, price="45.00")
        record(magic, ["50.00"] * 19 + ["44.00"], self.today)
        own = self.other_box("Surging Sparks Elite Trainer Box", "45.00", "50.00", shops=2)
        fair_price.refresh_bands()
        store = views.copy.for_request(self.client.get(self.guide.get_absolute_url()).wsgi_request)
        self.assertEqual(views.good_example(store), magic)     # the most shops, for a guide about no one game
        self.assertEqual(views.good_example(store, game=views.state.game_of("pokemon-cards-for-kids")), own)
        self.assertEqual(views.state.game_of("compare"), "")

    def test_with_nothing_better_the_pick_stays_and_says_why_it_is_dear(self):
        record(self.etb, ["40.00"] * 20, self.today)
        # The only other box is at one shop: not enough to call its price good.
        self.other_box("Surging Sparks Elite Trainer Box", "45.00", "50.00", shops=1)
        fair_price.refresh_bands()
        card = card_of(self.page(), self.etb)
        self.assertIn('<p class="guide-card__stock">High price: £13.98 over its usual price of £40.00.</p>', card)

    def test_a_dear_pick_elsewhere_in_the_guide_stays_with_its_reason(self):
        record(self.etb, ["40.00"] * 20, self.today)
        self.other_box("Surging Sparks Elite Trainer Box", "45.00", "50.00", shops=3)
        fair_price.refresh_bands()
        elsewhere = add_section(self.guide, "It is sold out. What now?", body="Set an alert.")
        elsewhere.products.add(self.etb)
        html = self.page()
        card = card_of(html[html.index('id="it-is-sold-out-what-now"'):], self.etb)
        self.assertIn("High price: £13.98 over its usual price of £40.00.", card)
        self.assertNotIn("fair-facts", card)

    def test_high_price_is_said_beside_a_shop_that_pays_commission_too(self):
        # The owner, 1 Dec 2026: "Show it for every shop".
        record(self.etb, ["40.00"] * 20, self.today)
        self.quay.affiliate_url_template = "https://track.example/?to={url}"
        self.quay.save()
        self.assertTrue(Listing.objects.filter(product=self.etb, retailer=self.quay).first().retailer.pays_commission)
        card = card_of(self.page(), self.etb)
        self.assertIn("High price", card)

    def test_the_rrp_is_set_against_the_price_before_delivery(self):
        # No record and no market: only the RRP measures it. £49.99 before delivery is 67% over a £29.99 RRP.
        Product.objects.filter(pk=self.etb.pk).update(rrp=Decimal("29.99"))
        card = card_of(self.page(), self.etb)
        self.assertIn("High price: £49.99 before delivery, 67% over its RRP of £29.99.", card)


class CompareExampleTests(PageCase):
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
        # No product is rated good yet, so no card is shown: nothing is made up.
        self.assertNotIn("A real example", part)
        self.assertNotIn("guide-card", html)

    def test_a_product_at_a_good_price_is_shown_with_what_its_rating_rests_on(self):
        record(self.box, ["28.00"] * 20, timezone.localdate())    # £25.00 today is £3.00 under its usual price
        fair_price.refresh_bands()
        _html, part = self.rrp()
        self.assertIn('<h3 class="guide-prices__title">A real example</h3>', part)
        card = card_of(part, self.box)
        self.assertIn('<span class="fair fair--lowest fair--small">', card)
        self.assertIn("Lowest yet: the lowest price we have recorded for it, £3.00 under its usual price of £28.00.", card)
        self.assertIn('<dl class="fair-facts">', card)
        self.assertIn("<dt>RRP</dt><dd>£26.99", card)
        self.assertLess(part.index("fair-key__list"), part.index("A real example"))

    def test_a_dear_or_single_shop_product_is_never_the_example(self):
        record(self.box, ["20.00"] * 20, timezone.localdate())    # £25.00 today is 25% over: High price
        lone = make_product(self.etb.product_set, name="Lone Shop Booster Bundle", product_type="bundle",
                            slug="lone-shop-booster-bundle")
        make_listing(lone, self.harbour, price="20.00")
        record(lone, ["30.00"] * 20, timezone.localdate())
        fair_price.refresh_bands()
        _html, part = self.rrp()
        self.assertNotIn("A real example", part)
