"""The pictures in the guides and each guide's own share image (guides/figures.py), from the marketing team's drawings.
The owner, 30 Nov 2026: "review our guides and ensure they are up to date with what we do and the graphics are added
in appropriately". The guides' words are unchanged: a picture shows what the short answer beside it already says."""

import json
import re
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.urls import reverse
from PIL import Image

from content.registry import REGISTRY

from . import compare, figures, text
from .models import Guide
from .tests import GuideCase, add_section, make_guide

STATIC = Path(settings.BASE_DIR) / "web" / "static" / "guides"
FIGURE = re.compile(r'<figure class="explain-figure"><img src="/static/guides/([^"]+)" width="(\d+)" height="(\d+)" '
                    r'alt="([^"]+)"( loading="lazy")? decoding="async"></figure>')
COMPARE = reverse("web:guide_compare")

# The parent's guide's questions as they are on the site, each shaped as its section is: (question, detail, signs).
PARENTS = (
    ("What should I buy for my child?",
     "A booster pack is one sealed pack.\n\nA booster bundle is several packs.\n\nAn Elite Trainer Box is a gift box."
     "\n\n- To play: a box made for playing\n- To collect: packs or a bundle\n- Pick a set that is out now", ("", "")),
    ("Is this a fair price?", "Compare the delivered price, not the price on the shop's page.",
     ("The delivered price is close to the usual price", "The price is twice the usual price or more")),
    ("It is sold out everywhere. What do I do now?", "New sets can be ordered ahead.\n\n- Set an alert\n- Check the date",
     ("", "A private seller taking orders for a box they may not have")),
    ("English or Japanese cards: does it matter?", "Japanese cards are printed in Japanese.", ("", "")),
    ("They want one special card. Should I buy packs?",
     "A single is one card sold on its own.\n\n- Get the card's name and set\n- Keep packs for opening",
     ("", "A seller who will not show clear photos of the card")),
    ("How do I know a shop is real?", "Look for a UK address.\n\nThis is general guidance, not legal advice.",
     ("A UK address and phone number", "Bank transfer only")),
    ("How do I pay safely?", "A credit card protects items over 100 pounds.\n\nA debit card allows a chargeback.",
     ("Card or PayPal Goods and Services at checkout", "Asked to pay by gift card")),
    ("What changes if I buy from a private seller?", "An online shop gives you 14 days to change your mind.",
     ("", "A private seller asking far more than the usual price")),
)
PARENTS_FILES = [
    "parents-1-pack-bundle-box.svg", "parents-2-fair-price.svg", "parents-3-sold-out.svg", "guide-language.svg",
    "parents-5-single-or-packs.svg", "parents-6-real-shop.svg", "parents-7-pay-safely.svg",
    "parents-8-shop-or-private-seller.svg"]
COMPARE_FILES = [
    "compare-1-delivered-price.svg", "compare-2-free-delivery-line.svg", "compare-3-stock-preorder-raffle.svg",
    "compare-4-price-per-pack.svg", "compare-5-rrp-and-history.svg", "guide-language.svg",
    "compare-7-marketplace-seller.svg"]


def parents_guide(**kwargs):
    guide = make_guide(checklist="Check the language\nPay by card", **kwargs)
    for question, body, (green, red) in PARENTS:
        add_section(guide, question, body=body, green_flags=green, red_flags=red)
    return guide


def section_of(html, anchor):
    start = html.index(f'<section class="guide-section" id="{anchor}"')
    return html[start:html.index("</section>", start)]


def head_tags(html):
    """{property or name: content} of the page's meta tags."""
    return dict(re.findall(r'<meta (?:property|name)="([^"]+)" content="([^"]*)">', html))


def article(html):
    blocks = json.loads(re.search(r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S).group(1))
    return next(block for block in blocks if block.get("@type") == "Article")


class ParentsGuideTests(GuideCase):
    def page(self, guide):
        response = self.client.get(guide.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_its_questions_are_the_ones_the_pictures_are_placed_by(self):
        self.assertEqual(text.anchors([question for question, *_ in PARENTS]), list(figures.PLACED["parents"]))

    def test_eight_pictures_in_order_the_first_loaded_with_the_page(self):
        html = self.page(parents_guide())
        found = FIGURE.findall(html)
        self.assertEqual([name for name, *_ in found], PARENTS_FILES)
        self.assertEqual([bool(lazy) for *_, lazy in found], [False] + [True] * 7)
        for name, width, height, alt, _lazy in found:
            self.assertIn(f'viewBox="0 0 {width} {height}"', (STATIC / name).read_text(), name)
            self.assertGreater(len(alt), 40, name)

    def test_each_sits_where_its_words_are(self):
        html = self.page(parents_guide())

        def order(anchor, *marks):
            part = section_of(html, anchor)
            places = [part.index(mark) for mark in marks]
            self.assertEqual(places, sorted(places), (anchor, marks))

        # After the sentences that say what each is, before the list.
        order("what-should-i-buy-for-my-child", "An Elite Trainer Box is a gift box.", "parents-1-pack-bundle-box.svg",
              "<ul><li>To play")
        # Under the signs.
        order("is-this-a-fair-price", "Compare the delivered price", 'class="flags"', "twice the usual price or more",
              "parents-2-fair-price.svg")
        # Under the short answer, before the detail and the signs.
        for anchor, name in (("it-is-sold-out-everywhere-what-do-i-do-now", "parents-3-sold-out.svg"),
                             ("english-or-japanese-cards-does-it-matter", "guide-language.svg"),
                             ("how-do-i-know-a-shop-is-real", "parents-6-real-shop.svg"),
                             ("what-changes-if-i-buy-from-a-private-seller", "parents-8-shop-or-private-seller.svg")):
            order(anchor, 'class="guide-short__text"', name, 'class="prose guide-body"')
        order("how-do-i-know-a-shop-is-real", "parents-6-real-shop.svg", 'class="flags"')
        # After the sentence that says what a single is, before its list and the warning sign.
        order("they-want-one-special-card-should-i-buy-packs", "A single is one card sold on its own.",
              "parents-5-single-or-packs.svg", "<ul><li>Get the card", 'class="flags"')
        # After the ways to pay, before the signs.
        order("how-do-i-pay-safely", "A debit card allows a chargeback.", "parents-7-pay-safely.svg", 'class="flags"')

    def test_the_words_are_all_still_there_once_each(self):
        html = self.page(parents_guide())
        for _question, body, signs in PARENTS:
            for line in [*re.split(r"\n+", body), *signs]:
                line = line.removeprefix("- ")
                if line:
                    self.assertEqual(html.count(line.replace("'", "&#x27;")), 1, line)

    def test_a_reworded_question_loses_its_picture_and_staff_are_told(self):
        guide = parents_guide()
        guide.sections.filter(question="How do I pay safely?").update(question="What is the safest way to pay?")
        html = self.page(guide)
        self.assertNotIn("parents-7-pay-safely.svg", html)
        self.assertEqual(len(FIGURE.findall(html)), 7)
        self.assertNotIn("A picture is not shown", html)
        self.as_staff()
        self.assertIn("A picture is not shown, because no question has its address any more: #how-do-i-pay-safely.",
                      self.page(guide))

    def test_another_guide_and_the_checklist_have_no_pictures(self):
        other = make_guide(slug="first-box")
        add_section(other, "How do I pay safely?", body="By card.")
        self.assertEqual(FIGURE.findall(self.page(other)), [])
        self.assertNotIn("A picture is not shown", self.page(other))
        guide = parents_guide()
        checklist = self.client.get(reverse("web:guide_checklist", args=[guide.slug])).content.decode()
        self.assertNotIn("<figure", checklist)
        self.assertNotIn("/static/guides/", checklist)

    def test_a_shared_link_shows_the_guides_own_picture(self):
        guide = parents_guide()
        html = self.page(guide)
        tags = head_tags(html)
        picture = "http://testserver/static/guides/share-parents.png"
        self.assertEqual((tags["og:image"], tags["og:image:width"], tags["og:image:height"], tags["twitter:image"]),
                         (picture, "1200", "630", picture))
        self.assertEqual(tags["og:image:alt"], "A parent&#x27;s guide to buying trading cards, from RipRaptor")
        self.assertEqual(html.count('property="og:image"'), 1)
        self.assertEqual(article(html)["image"], picture)
        # One uploaded in Admin wins, and no size is claimed for it.
        Guide.objects.filter(pk=guide.pk).update(share_image="guides/own.png")
        html = self.page(guide)
        tags = head_tags(html)
        self.assertEqual(tags["og:image"], "http://testserver/media/guides/own.png")
        self.assertNotIn("og:image:width", tags)
        self.assertEqual(article(html)["image"], "http://testserver/media/guides/own.png")
        # A guide with no picture of its own keeps the site's.
        other = make_guide(slug="first-box")
        add_section(other)
        tags = head_tags(self.page(other))
        self.assertEqual(tags["og:image"], "http://testserver/static/img/share.png")
        self.assertNotIn("twitter:image", tags)


class CompareGuideTests(GuideCase):
    def test_seven_pictures_each_under_its_short_answer(self):
        make_guide()
        html = self.client.get(COMPARE).content.decode()
        found = FIGURE.findall(html)
        self.assertEqual([name for name, *_ in found], COMPARE_FILES)
        self.assertEqual([bool(lazy) for *_, lazy in found], [False] + [True] * 6)
        for anchor, name in zip(compare.SECTIONS, COMPARE_FILES):
            part = section_of(html, anchor)
            self.assertLess(part.index('class="guide-short__text"'), part.index(name), anchor)
            self.assertLess(part.index(name), part.index('class="prose guide-body"'), anchor)
        self.assertEqual(html.count("<h1"), 1)

    def test_a_shared_link_shows_its_own_picture(self):
        make_guide()
        html = self.client.get(COMPARE).content.decode()
        tags = head_tags(html)
        picture = "http://testserver/static/guides/share-compare.png"
        self.assertEqual((tags["og:image"], tags["og:image:width"], tags["og:image:height"], tags["twitter:image"]),
                         (picture, "1200", "630", picture))
        self.assertEqual(tags["og:image:alt"], "How to compare sealed TCG prices in the UK, from RipRaptor")
        self.assertEqual(article(html)["image"], picture)


class FilesTests(GuideCase):
    def test_every_picture_is_in_the_sites_files_and_says_what_it_shows(self):
        self.assertEqual(sorted(path.name for path in STATIC.iterdir()),
                         sorted([name for name, *_ in figures.FIGURES.values()] + list(figures.SHARE.values())))
        for key, (name, width, height) in figures.FIGURES.items():
            drawing = (STATIC / name).read_text()
            self.assertIn(f'viewBox="0 0 {width} {height}"', drawing, name)
            # A drawing only: nothing that runs and nothing fetched from elsewhere.
            self.assertIsNone(re.search(r"<script|<foreignObject|\son\w+=|href=\"(?!data:|#)", drawing), name)
            entry = REGISTRY[f"guides.figure.{key}.alt"]
            self.assertGreater(len(entry.default), 40, key)
            self.assertNotIn("—", entry.default)
            self.assertNotIn("!", entry.default)
        # Every question of the comparing guide has its picture, and every placed picture is one there is.
        self.assertEqual(set(figures.COMPARE), set(compare.SECTIONS))
        for placed in figures.PLACED.values():
            for key, where in placed.values():
                self.assertIn(key, figures.FIGURES)
                self.assertIn(where, (figures.SHORT, figures.LIST, figures.BODY, figures.FLAGS))

    def test_the_share_pictures_are_the_size_link_previews_ask(self):
        for name in figures.SHARE.values():
            with Image.open(finders.find(f"guides/{name}")) as picture:
                self.assertEqual((picture.format, picture.size), ("PNG", figures.SHARE_SIZE), name)

    def test_a_detail_splits_before_its_first_list(self):
        lead, rest = text.body_parts("One.\n\nTwo.\n\n- a\n- b\n\nThree.")
        self.assertEqual(lead, "<p>One.</p><p>Two.</p>")
        self.assertEqual(rest, "<ul><li>a</li><li>b</li></ul><p>Three.</p>")
        self.assertEqual(text.body_parts("One.\n\nTwo."), ("<p>One.</p><p>Two.</p>", ""))
        self.assertEqual(text.body_parts("- a\n- b"), ("", "<ul><li>a</li><li>b</li></ul>"))
        self.assertEqual(text.body_parts(""), ("", ""))
        # Whole, it is what it always was.
        self.assertEqual(text.body_html("One.\n\n- a\n- b"), "<p>One.</p><ul><li>a</li><li>b</li></ul>")
