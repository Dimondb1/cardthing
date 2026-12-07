"""The Trustpilot review card (web/static/js/review-card.js). The owner, 7 Dec 2026: "we only want people who have
clicked through to websites and possibly used ripraptor more than once to review. We need to avoid spam and review
bombing", and chose the on-site card: shown once to visitors who went to a shop and came back another day, with no
emails or personal data. It stays off until the owner ticks it in Site look."""

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from catalogue.models import SiteLook
from content.registry import REGISTRY

from . import look
from .context_processors import TRUSTPILOT_REVIEW
from .tests import PageTestCase

TEMPLATE = "data-review-card-template"
SCRIPT = "review-card.js"


def static_text(path):
    with open(finders.find(path), encoding="utf-8") as handle:
        return handle.read()


class ReviewCardTests(PageTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def switch(self, on):
        row = SiteLook.load()
        row.review_card = on
        row.save()   # the signal puts the switch in the cache (web/look.py)

    def html(self, url):
        return self.client.get(url).content.decode()

    def test_off_until_the_owner_ticks_it(self):
        self.assertFalse(SiteLook.load().review_card)
        self.assertFalse(look.review_card_on())
        html = self.html(reverse("web:about"))
        self.assertNotIn(TEMPLATE, html)
        self.assertNotIn(SCRIPT, html)
        self.assertNotIn("trustpilot", html.lower())

    def test_ticked_every_ordinary_page_carries_the_card_for_the_script_to_show(self):
        self.switch(True)
        self.assertTrue(look.review_card_on())
        for url in (reverse("web:home"), reverse("web:about"), self.game.get_absolute_url(), reverse("web:deals"),
                    reverse("web:search") + "?q=etb"):
            with self.subTest(url=url):
                html = self.html(url)
                self.assertIn(TEMPLATE, html)
                self.assertIn(SCRIPT, html)

    def test_the_link_sits_in_an_inert_template_so_crawlers_and_pages_without_scripts_never_see_it(self):
        self.switch(True)
        html = self.html(reverse("web:about"))
        start = html.index(f"<template {TEMPLATE}>")
        end = html.index("</template>", start)
        card = html[start:end]
        self.assertEqual(html.count(TRUSTPILOT_REVIEW), 1)
        self.assertIn(TRUSTPILOT_REVIEW, card)
        self.assertEqual(TRUSTPILOT_REVIEW, "https://uk.trustpilot.com/evaluate/ripraptor.com")
        self.assertIn(f'href="{TRUSTPILOT_REVIEW}" target="_blank" rel="noopener"', card)
        aside = card[card.index("<aside"):card.index(">", card.index("<aside"))]
        self.assertIn("install review-card", aside)
        self.assertIn(" hidden", aside)
        self.assertIn('role="complementary"', aside)
        self.assertIn('aria-label="Review RipRaptor"', aside)
        for key in ("review.card.text", "review.card.go", "review.card.dismiss"):
            with self.subTest(key=key):
                self.assertIn(REGISTRY[key].default.replace("'", "&#x27;"), card)

    def test_never_over_a_buy_box_a_form_the_swipe_page_the_leaving_page_or_an_error(self):
        self.switch(True)
        for url in (self.etb.get_absolute_url(), reverse("web:deck"), reverse("web:contact"),
                    reverse("web:list_shop"), reverse("web:go", args=[self.cheap.pk]), "/no-such-page/"):
            with self.subTest(url=url):
                self.assertNotIn(TEMPLATE, self.client.get(url, follow=False).content.decode())

    def test_the_card_adds_no_query(self):
        def count(url):
            self.client.get(url)
            with CaptureQueriesContext(connection) as queries:
                self.client.get(url)
            return len(queries)

        for url in (reverse("web:home"), reverse("web:about")):
            with self.subTest(url=url):
                off = count(url)
                self.switch(True)
                self.assertIn(TEMPLATE, self.html(url))
                self.assertEqual(count(url), off)
                self.switch(False)

    def test_the_switch_is_on_the_site_look_page(self):
        owner = get_user_model().objects.create_superuser("owner", "owner@example.com", "pw")
        self.client.force_login(owner)
        page = self.client.get(reverse("admin:catalogue_sitelook_change", args=[SiteLook.load().pk]))
        self.assertContains(page, "Trustpilot review card")
        self.assertContains(page, 'name="review_card"')

    def test_the_wording_is_neutral_and_offers_nothing(self):
        text = REGISTRY["review.card.text"].default
        self.assertIn("honest review", text)
        for word in ("happy", "enjoy", "5 star", "five star", "win", "free", "prize", "discount"):
            with self.subTest(word=word):
                self.assertNotIn(word, text.lower())


class ReviewCardScriptTests(PageTestCase):
    def test_only_after_a_shop_visit_on_an_earlier_day_and_only_once(self):
        script = static_text("js/review-card.js")
        self.assertIn('const SHOP = "ripraptor.shop";', script)
        self.assertIn('if (!template || get(DONE) === "done") return;', script)
        self.assertIn("if (!shopped || shopped >= today()) return;", script)
        show = script.split("const show")[1].split("const onScroll")[0]
        self.assertIn('set(DONE, "done");', show)   # once it has shown, never again
        self.assertNotIn(".focus()", show)            # focus never stolen
        self.assertNotIn("Math.random", script)
        self.assertIn('e.key === "Escape"', script)

    def test_the_script_is_offline_and_never_throws_on_blocked_storage(self):
        script = static_text("js/review-card.js")
        for call in ("fetch(", "XMLHttpRequest", "sendBeacon"):
            self.assertNotIn(call, script)
        for line in script.splitlines():
            if "localStorage." in line or "sessionStorage." in line or "[name].getItem" in line:
                with self.subTest(line=line.strip()):
                    self.assertIn("try {", line)

    def test_site_js_notes_the_first_shop_day_from_shop_links_alone(self):
        site = static_text("js/site.js")
        self.assertIn('const SHOP = "ripraptor.shop";', site)
        self.assertIn("""if (event.target.closest('a[href^="/go/"]')) shop();""", site)
        self.assertIn("if (!localStorage.getItem(SHOP)) localStorage.setItem(SHOP, day);", site)

    def test_one_card_at_a_time(self):
        self.assertIn("[data-consent]:not([hidden]), [data-install]:not([hidden]), [data-refer-card]:not([hidden])",
                      static_text("js/review-card.js"))
        self.assertIn("[data-review-card]:not([hidden])", static_text("js/refer-card.js"))
        self.assertIn("[data-review-card]:not([hidden])", static_text("js/install.js"))

    def test_it_wears_the_home_screen_cards_shape(self):
        css = static_text("css/site.css")
        self.assertIn("@media (min-width: 48rem) { .refer-card, .review-card { left: auto; "
                      "max-width: var(--panel-width); } }", css)
