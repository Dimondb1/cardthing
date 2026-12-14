"""The owner's own words for a game's page and its page of one kind (content/category_text.py, Admin, Category text):
paragraphs under the products in the page's About, questions with its questions and in its FAQ data, checked against
the house style on save. The owner's growth brief, 14 Dec 2026: category content below the product grid."""

import json
import re

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from catalogue.models import Product
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from content.admin import CategoryQuestionForm, CategoryTextForm
from content.models import CategoryQuestion, CategoryText
from web import type_pages

from .tests_compact import switch

BOX = Product.Type.BOOSTER_BOX


def faq_questions(html):
    """The questions of the page's FAQPage data."""
    found = []
    for block in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S):
        data = json.loads(block)
        for item in data if isinstance(data, list) else [data]:
            if item.get("@type") == "FAQPage":
                found += [entry["name"] for entry in item["mainEntity"]]
    return found


class CategoryTextTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        self.set = make_set(self.game)
        shop = make_retailer("Shop A")
        self.box = make_product(self.set, name="Delta Box", slug="delta-box", product_type=BOX)
        make_listing(self.box, shop, price="99.00")
        self.type_url = type_pages.url_for(self.game, BOX)

    def words(self, kind="", text="", questions=()):
        page = CategoryText.objects.create(game=self.game, product_type=kind, text=text)
        for n, (question, answer) in enumerate(questions):
            CategoryQuestion.objects.create(page=page, question=question, answer=answer, position=n)
        return page

    def test_a_kinds_page_shows_its_words_under_the_products_with_its_questions(self):
        self.words(BOX, "Booster boxes hold 36 packs.\n\nMost shops post them free.",
                   [("How many packs are in a booster box?", "Thirty six in most English sets.")])
        html = self.client.get(self.type_url).content.decode()
        self.assertIn('<p class="hub-about__text">Booster boxes hold 36 packs.</p>', html)
        self.assertIn('<p class="hub-about__text">Most shops post them free.</p>', html)
        self.assertGreater(html.index("Booster boxes hold 36 packs."), html.index("Delta Box"))   # under the products
        self.assertIn("How many packs are in a booster box?", html)
        self.assertIn("How many packs are in a booster box?", faq_questions(html))
        game_page = self.client.get(self.game.get_absolute_url()).content.decode()
        self.assertNotIn("Booster boxes hold 36 packs.", game_page)   # a kind's words are its page's alone

    def test_the_games_page_shows_its_words_in_either_look(self):
        self.words("", "Our own words about this game.", [("Which set is newest?", "The one at the top.")])
        for compact in (False, True):
            with self.subTest(compact=compact):
                switch(on=compact)
                cache.clear()
                html = self.client.get(self.game.get_absolute_url()).content.decode()
                self.assertIn('<p class="hub-about__text">Our own words about this game.</p>', html)
                self.assertIn("Which set is newest?", faq_questions(html))
                self.assertEqual(html.count("<h1"), 1)
        self.assertNotIn("Our own words about this game.", self.client.get(self.type_url).content.decode())

    def test_an_edit_shows_at_once_and_hidden_words_never_show(self):
        page = self.words("", "First words.")
        self.assertIn("First words.", self.client.get(self.game.get_absolute_url()).content.decode())
        page.text = "Second words."
        page.save()
        html = self.client.get(self.game.get_absolute_url()).content.decode()
        self.assertIn("Second words.", html)
        self.assertNotIn("First words.", html)
        page.show = False
        page.save()
        self.assertNotIn("Second words.", self.client.get(self.game.get_absolute_url()).content.decode())

    def test_the_house_style_is_checked_on_save(self):
        for text, said in (("Buy it now — quickly", "em dash"), ("Great boxes!", "exclamation mark"),
                           ("<b>Boxes</b>", "HTML"), ("Unlock the best deals", "phrases the site never uses")):
            with self.subTest(text=text):
                form = CategoryTextForm(data={"game": self.game.pk, "product_type": "", "text": text, "show": True})
                self.assertFalse(form.is_valid())
                self.assertIn(said, " ".join(form.errors["text"]))
        good = CategoryTextForm(data={"game": self.game.pk, "product_type": BOX, "text": "Plain words.", "show": True})
        self.assertTrue(good.is_valid(), good.errors)
        question = CategoryQuestionForm(data={"question": "Is it worth it?", "answer": "Yes!", "position": 0})
        self.assertFalse(question.is_valid())
        self.assertIn("Answer: remove the exclamation mark.", " ".join(question.non_field_errors()))

    @override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
    @override_settings(RIPRAPTOR_SITE_URL="https://ripraptor.com")
    def test_links_to_the_sites_own_pages_are_wired_and_any_other_is_refused(self):
        """Ben's handover, 14 Dec 2026: the copy comes "with link markers for you to wire to live pages"."""
        game_url = self.game.get_absolute_url()
        self.words(BOX, f"Compare every [{self.game.name} box]({game_url}) <here> and the "
                        "[index](https://ripraptor.com/reports/) too.",
                   [("Where do I start?", f"On the [game page]({game_url}).")])
        html = self.client.get(self.type_url).content.decode()
        self.assertIn(f'Compare every <a href="{game_url}">{self.game.name} box</a> &lt;here&gt; and the '
                      '<a href="/reports/">index</a> too.', html)
        self.assertIn("On the game page.", html)
        self.assertNotIn("[game page]", html)
        for text, why in ((f"[Elsewhere](https://elsewhere.example{game_url})", "not a page of this site"),
                          ("[Nowhere](/no-such-page/at-all/)", "no page at that address")):
            with self.subTest(text=text):
                form = CategoryTextForm(data={"game": self.game.pk, "product_type": "", "text": text, "show": True})
                self.assertFalse(form.is_valid())
                self.assertIn(why, " ".join(form.errors["text"]))
        good = CategoryTextForm(data={"game": self.game.pk, "product_type": "", "show": True,
                                      "text": f"See [the game]({game_url})."})
        self.assertTrue(good.is_valid(), good.errors)

    def test_the_fair_price_index_is_linked_under_the_products_once_published(self):
        """Ben's handover, 14 Dec 2026: internal links to the index "from category pages below the grid"."""
        from catalogue import price_index

        link = '<a href="/reports/sealed-fair-price-index/">Read the UK Sealed Fair-Price Index</a>'
        self.assertNotIn(link, self.client.get(self.type_url).content.decode())
        cache.set(price_index.LIVE_KEY, True)
        for compact in (False, True):
            with self.subTest(compact=compact):
                switch(on=compact)
                for url in (self.type_url, self.game.get_absolute_url()):
                    html = self.client.get(url).content.decode()
                    self.assertIn(link, html)
                    self.assertGreater(html.index(link), html.index("Delta Box"))

    def test_in_admin_with_a_link_from_its_home(self):
        owner = get_user_model().objects.create_superuser("ben", "ben@example.com", "pw")
        self.client.force_login(owner)
        page = self.words(BOX, "Box words.", [("A question?", "An answer.")])
        self.assertContains(self.client.get("/admin/"), reverse("admin:content_categorytext_changelist"))
        self.assertContains(self.client.get(reverse("admin:content_categorytext_changelist")), str(page))
        self.assertEqual(page.get_absolute_url(), self.type_url)
        response = self.client.get(reverse("admin:content_categorytext_change", args=[page.pk]))
        self.assertContains(response, "A question?")
