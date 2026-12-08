"""Things to check shows both prices when two shops disagree, and It is another product (web/another_product.py)
moves a price to several of its product sold as one or to a product found by search. The owner, 8 Dec 2026, of a
display of six trial decks on the single deck's page: "Pack of 6 vs a single how are stopping this happening"."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from catalogue import checks, sanity
from catalogue.models import CheckAnswer, Listing, Product
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from catalogue.tests_multiples import DECK, KIRTON_TITLE, SAYS_SIX, ZATU_TITLE
from guides.apps import EDITORS

T = Product.Type


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class Case(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game(name="Weiss Schwarz", slug="weiss-schwarz")
        self.set = make_set(self.game, name="Hatsune Miku Colorful Stage", slug="miku-colorful-stage", code="")
        self.deck = make_product(self.set, name=DECK, slug="trial-deck-miku-ws", product_type=T.DECK)
        self.zatu, self.kirton = make_retailer("Zatu Games"), make_retailer("Kirton Games")
        self.single = make_listing(self.deck, self.zatu, price="13.28", title=ZATU_TITLE)
        self.display = make_listing(self.deck, self.kirton, price="97.15", title=KIRTON_TITLE, description=SAYS_SIX)
        sanity.judge_product(self.deck.pk)   # two shops this far apart: both doubtful
        self.client.force_login(get_user_model().objects.create_superuser("boss", password="x"))
        self.checks = reverse("checks")
        self.url = reverse("move_price")

    def said(self, response):
        return " ".join(str(message) for message in response.context["messages"])


class BothPricesTests(Case):
    def test_the_other_shops_price_is_shown_with_buttons_of_its_own(self):
        rows = checks.attach_partners(checks.doubtful_prices())
        self.assertEqual([row.pk for row in rows], [self.single.pk])   # only the cheaper is a row of its own
        row = rows[0]
        self.assertEqual([(other.pk, other.times) for other in row.partners], [(self.display.pk, Decimal("7.3"))])
        self.assertEqual(row.several, "")
        self.assertIn("A display of 6: its price is 7.3 times Zatu Games's £13.28", row.partners[0].several)
        page = self.client.get(self.checks).content.decode()
        part = page[page.index('<section id="doubtful-prices">'):]
        part = part[:part.index("</section>")]
        self.assertIn("The other shop: ", part)
        self.assertIn("£97.15 at Kirton Games</a>, 7.3 times this price.", part)
        self.assertIn("its page says &quot;6 decks per display&quot;.", part)
        for pk, price in ((self.single.pk, "13.28"), (self.display.pk, "97.15")):
            self.assertIn(f'<input type="hidden" name="action" value="hide"><input type="hidden" name="listing" value="{pk}">'
                          f'<input type="hidden" name="price" value="{price}">', part)
            self.assertIn(f'href="{self.url}?listing={pk}">It is another product</a>', part)
        self.assertIn("When two shops disagree, both prices are shown, each with its own buttons.", part)

    def test_hiding_the_other_shops_price_works_from_the_row(self):
        response = self.client.post(self.checks, {"action": "hide", "listing": self.display.pk, "price": "97.15"}, follow=True)
        self.assertIn("Hidden", self.said(response))
        self.display.refresh_from_db()
        self.assertFalse(self.display.is_active)

    def test_a_price_three_shops_judge_has_no_partner(self):
        make_listing(self.deck, make_retailer("Harbour Games"), price="14.00", title=ZATU_TITLE)
        make_listing(self.deck, make_retailer("Quay Cards"), price="13.50", title=ZATU_TITLE)
        sanity.judge_product(self.deck.pk)
        for row in checks.attach_partners(checks.doubtful_prices()):
            self.assertEqual(row.partners, [])


class AnotherProductTests(Case):
    def test_the_page_comes_with_the_count_the_shops_page_names(self):
        page = self.client.get(self.url, {"listing": self.display.pk})
        self.assertEqual(page["X-Robots-Tag"], "noindex, nofollow")
        html = page.content.decode()
        self.assertIn("£97.15 at Kirton Games</a> is on", html)
        self.assertIn("Its page says: 6 decks per display.", html)
        self.assertIn('name="count" value="6"', html)
        self.assertIn('<option value="Display" selected>Display</option>', html)
        self.assertIn(f'name="name" value="{DECK} Display (6 Decks)"', html)
        # A price whose page names no count starts empty.
        self.assertIn('name="count" value=""', self.client.get(self.url, {"listing": self.single.pk}).content.decode())

    def test_several_sold_as_one_makes_the_display_and_moves_the_price(self):
        response = self.client.post(self.url, {"action": "several", "listing": self.display.pk, "price": "97.15",
                                               "count": "6", "container": "Display", "name": ""}, follow=True)
        made = Product.objects.get(name=f"{DECK} Display (6 Decks)")
        self.assertIn(f"Moved: £97.15 at Kirton Games is on {made.name}, a new product.", self.said(response))
        self.display.refresh_from_db()
        self.assertEqual((self.display.product, self.display.trusted_price), (made, Decimal("97.15")))
        answer = CheckAnswer.objects.get(kind=CheckAnswer.Kind.MOVE)
        self.assertEqual((answer.by_owner, answer.why), (True, "Several sold as one: a display of 6"))
        # The single's price is the only one left and no longer doubtful.
        self.single.refresh_from_db()
        self.assertEqual(self.single.sanity, Listing.Sanity.OK)
        # A second price of the same kind goes to the product just made, not another new one.
        third = make_listing(self.deck, make_retailer("Harbour Games"), price="92.00", title=KIRTON_TITLE)
        self.client.post(self.url, {"action": "several", "listing": third.pk, "price": "92.00", "count": "6",
                                    "container": "Display", "name": ""})
        third.refresh_from_db()
        self.assertEqual((third.product, Product.objects.count()), (made, 2))

    def test_a_case_and_a_name_typed(self):
        self.client.post(self.url, {"action": "several", "listing": self.display.pk, "price": "97.15", "count": "12",
                                    "container": "Case", "name": ""})
        self.assertTrue(Product.objects.filter(name=f"{DECK} Case of 12 Decks").exists())

    def test_a_product_found_by_search_takes_the_price(self):
        other = make_product(self.set, name="Trial Deck + Hatsune Miku Display", slug="miku-display", product_type=T.DECK)
        page = self.client.get(self.url, {"listing": self.display.pk, "q": "hatsune miku display"}).content.decode()
        self.assertIn(f'<input type="hidden" name="target" value="{other.pk}"><input type="submit" value="Move here">', page)
        self.assertNotIn(f'name="target" value="{self.deck.pk}"', page)   # never the product it is on
        response = self.client.post(self.url, {"action": "product", "listing": self.display.pk, "price": "97.15",
                                               "target": other.pk}, follow=True)
        self.assertIn("which the site had already", self.said(response))
        self.display.refresh_from_db()
        self.assertEqual(self.display.product, other)

    def test_what_cannot_be_done_is_said_and_nothing_changes(self):
        for data, said in (({"action": "several", "count": "1", "container": "Display"}, "a number from 2 to 60"),
                           ({"action": "several", "count": "six", "container": "Display"}, "a number from 2 to 60"),
                           ({"action": "several", "count": "6", "container": "Pallet"}, "Choose a display or a case"),
                           ({"action": "product", "target": ""}, "Choose the product it is"),
                           ({"action": "product", "target": self.deck.pk}, "is on")):
            with self.subTest(data=data):
                response = self.client.post(self.url, {"listing": self.display.pk, "price": "97.15", **data}, follow=True)
                self.assertIn(said, self.said(response))
        response = self.client.post(self.url, {"action": "several", "listing": self.display.pk, "price": "90.00",
                                               "count": "6", "container": "Display"}, follow=True)
        self.assertIn("has changed since the page loaded", self.said(response))
        self.assertEqual(Product.objects.count(), 1)
        self.assertFalse(CheckAnswer.objects.filter(kind=CheckAnswer.Kind.MOVE).exists())

    def test_only_staff_who_are_not_editors(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url, {"listing": self.display.pk}).status_code, 302)
        editor = get_user_model().objects.create_user("writer", password="x", is_staff=True)
        editor.groups.add(Group.objects.get_or_create(name=EDITORS)[0])
        self.client.force_login(editor)
        self.assertEqual(self.client.get(self.url, {"listing": self.display.pk}).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"action": "several", "listing": self.display.pk, "price": "97.15",
                                                     "count": "6", "container": "Display"}).status_code, 403)
        self.assertEqual(Product.objects.count(), 1)
