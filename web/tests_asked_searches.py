"""What people search for, answered where the site already answers (web/hubs.py, web/page_questions.py) and found by its
own search (catalogue/search.py without_asking). The owner, 22 Dec 2026, with a list of 365 searches: "ensure we showing
these terms in our site but without ... banging text everywhere"."""

import html as html_
import json
import re
from unittest import mock

from catalogue import search
from catalogue.models import Listing, Product

from . import hubs, page_questions
from .tests_compact import CompactCase


class AskedCase(CompactCase):
    def words(self, page):
        return html_.unescape(" ".join(re.sub(r"<[^>]+>", " ", page).split()))

    def questions(self, page):
        found = [item for block in re.findall(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', page, re.S)
                 for data in [json.loads(block)] for item in (data if isinstance(data, list) else [data])
                 if item.get("@type") == "FAQPage"]
        return {q["name"]: q["acceptedAnswer"]["text"] for item in found for q in item["mainEntity"]}


class SearchTests(AskedCase):
    def found(self, query):
        return search.nearest(search.read_query(query).words, Product.objects.all())

    def test_the_words_that_only_ask_do_not_hide_the_products(self):
        self.item(self.older, "Surging Sparks Booster Box", "booster_box", ["150.00"])
        for query in ("Cheapest Surging Sparks booster box UK", "Surging Sparks booster box RRP UK",
                      "Where to buy Surging Sparks booster box at RRP UK", "Surging Sparks pre order booster box UK",
                      "Surging Sparks card game booster box in stock UK", "Compare Surging Sparks booster box prices UK today"):
            with self.subTest(query=query):
                self.assertEqual(self.found(query), "surging sparks booster box")
                page = self.words(self.page("/search/", q=query))
                self.assertIn("Surging Sparks Booster Box", page)

    def test_a_name_with_one_of_them_in_it_is_still_matched_whole(self):
        self.item(self.older, "Back to School Pencil Tin", "tin", ["9.00"])
        found, _ = search.apply_search(Product.objects.all(), search.read_query("back to school tin").words)
        self.assertEqual([p.name for p in found], ["Back to School Pencil Tin"])

    def test_only_asking_finds_nothing_rather_than_everything(self):
        self.assertEqual(search.without_asking("deals uk", Product.objects.all()), "")


class QuestionTests(AskedCase):
    def boxes(self, *prices, rrp="100.00"):
        for n, price in enumerate(prices):
            item = self.item(self.older, f"Box {n} Booster Box", "booster_box", [price])
            Product.objects.filter(pk=item.pk).update(rrp=rrp)

    def test_a_kinds_page_says_what_is_fair_with_the_short_name_once(self):
        self.boxes("90.00", "100.00", "140.00")
        page = self.page("/games/pokemon/booster-boxes/")
        question = "What is a fair price for a Pokémon booster box (BB)?"
        answer = self.questions(page)[question]
        self.assertIn("Of the 3 in stock at UK shops with an RRP we know, 2 can be bought at or under it now", answer)
        self.assertIn(answer, self.words(page))
        self.assertEqual(page.count("(BB)"), 2)      # once shown, once in the same question's data
        self.assertLess(page.index('class="crow'), page.index("hub-faq-title"))       # below the prices

    def test_too_few_rrps_say_nothing_and_none_under_says_so(self):
        self.boxes("140.00", "150.00")
        self.assertNotIn("What is a fair price", self.page("/games/pokemon/booster-boxes/"))
        words = page_questions.words_for(self.client.get("/").wsgi_request)
        self.assertEqual(hubs.rrp_answer(words, 2, 1), "")
        self.assertIn("none of the 5 in stock", hubs.rrp_answer(words, 5, 0))

    def test_a_doubtful_or_marketplace_price_is_not_counted(self):
        self.boxes("90.00", "95.00", "96.00")
        self.assertEqual(hubs.at_rrp(self.pokemon, "booster_box"), (3, 3))
        Listing.objects.filter(product__name="Box 0 Booster Box").update(sanity=Listing.Sanity.DOUBTFUL)
        self.assertEqual(hubs.at_rrp(self.pokemon, "booster_box"), (2, 2))

    def test_a_games_page_answers_rrp_and_restocks(self):
        self.boxes("90.00", "100.00", "140.00")
        with mock.patch("catalogue.mail.enabled", return_value=True):
            asked = self.questions(self.page("/games/pokemon/"))
        self.assertIn("Where can I buy Pokémon cards at RRP in the UK?", asked)
        self.assertIn("How do I get UK restock alerts for Pokémon cards?", asked)
        self.assertEqual(hubs.cards_of("Sports cards"), "Sports cards")

    def test_restock_alerts_are_not_promised_when_no_email_can_be_sent(self):
        with mock.patch("catalogue.mail.enabled", return_value=False):
            self.assertNotIn("restock alerts for", self.page("/deals/"))

    def test_deals_and_drops_fold_theirs_below_everything(self):
        with mock.patch("catalogue.mail.enabled", return_value=True):
            for url, asked in (("/deals/", ("How are these deals chosen?", "Are these sealed Pokémon and TCG deals under RRP?")),
                               ("/drops/", ("How do I pre-order Pokémon cards at RRP in the UK?",))):
                page = self.page(url)
                part = page[page.index("page-faq-title"):]
                for question in (*asked, "How do I get UK restock alerts for Pokémon and other trading cards?"):
                    self.assertIn(question, html_.unescape(part))
                self.assertEqual(part.count("data-fold"), part.count('class="hub-faq__item"'))
                self.assertNotIn('<h2 ', part[part.index("</section>"):part.index("</main>")])
        self.assertNotIn("page-faq-title", self.page("/drops/", show="out"))
