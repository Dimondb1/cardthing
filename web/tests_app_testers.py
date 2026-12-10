"""The Play app's testers' report of 10 Dec 2026, beyond the narrow screen (web/tests_narrow_phones.py): Back "exits the
app straight to the launcher" with the search menu open, and the old menu came back with the page; a refer a friend
card that "appears as the user taps, the tap is lost"; the analytics question "over the bottom search bar and the game
tabs"; a scanner saying "The camera is blocked" after its question was only dismissed, with "no retry button, and a
large empty grey box"; a header that said "Checked 7 minutes ago" then six; Rip showing "only a small spinner" for
ten seconds and more, and "a Double Pack Set" among the booster boxes; and "The bottom search bar and game tabs move
to the top or disappear on some pages", which the owner answered with the bar on every phone page."""

import re
from pathlib import Path

from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from catalogue import classify
from content.registry import REGISTRY

from . import navigation
from .tests_compact import CompactCase


def static_text(path):
    return Path(finders.find(path)).read_text(encoding="utf-8")


def template_text(name):
    return (Path(__file__).resolve().parent / "templates" / "web" / "includes" / name).read_text(encoding="utf-8")


class BackAndTheMenuTests(SimpleTestCase):
    def test_back_closes_the_menu_and_a_page_left_forgets_it(self):
        js = static_text("js/site.js")
        # Chrome on Android hands an open CloseWatcher the phone's Back.
        self.assertIn("watcher = new window.CloseWatcher();", js)
        self.assertIn("watcher.onclose = () => { watcher = null; open(false); };", js)
        self.assertIn('if (watcher || !("CloseWatcher" in window)) return;', js)
        self.assertIn("old.destroy();", js)
        # Left with the menu open, the page comes back with it shut and empty.
        self.assertIn('window.addEventListener("pagehide", forget);', js)
        self.assertIn('window.addEventListener("pageshow", (event) => { if (event.persisted) forget(); });', js)
        forget = js[js.index("const forget = () => {"):js.index('window.addEventListener("pagehide", forget);')]
        self.assertIn("open(false);", forget)
        self.assertIn('list.textContent = "";', forget)


class CardsFromTheFootTests(SimpleTestCase):
    def test_a_card_comes_up_as_the_page_opens_or_not_on_this_page(self):
        for name in ("js/refer-card.js", "js/review-card.js"):
            with self.subTest(script=name):
                js = static_text(name)
                self.assertIn('const TOUCHES = ["pointerdown", "keydown", "scroll"];', js)
                self.assertIn("timer = setTimeout(show, SOON);", js)
                self.assertIn("TOUCHES.forEach((kind) => addEventListener(kind, onTouch, { passive: true }));", js)
                # A touch before it shows puts it off to a later page: the timer goes with the listeners.
                quiet = js[js.index("const quiet = () => {"):js.index("const onTouch")]
                self.assertIn("clearTimeout(timer);", quiet)
                self.assertIn("const onTouch = () => quiet();", js)
                # Never after seconds on the page or part way down it, where a thumb is about to land.
                self.assertNotIn("DELAY", js)
                self.assertNotIn("scrollHeight / 2", js)
                # A page drawn ahead of a tap waits until it is opened.
                self.assertIn('if (document.prerendering) document.addEventListener("prerenderingchange", wait, { once: true });',
                              js)

    def test_they_sit_above_the_bar_at_the_foot_of_a_phone(self):
        css = static_text("css/site.css")
        self.assertIn("body.feed-look, body:has(.feed-dock--site) { --card-bottom: calc(var(--feed-dock-space) - "
                      "var(--space-4) + env(safe-area-inset-bottom)); }", css)
        rule = css.index("body.feed-look, body:has(.feed-dock--site) { --card-bottom:")
        self.assertEqual(css.rfind("@media", 0, rule), css.rfind("@media (max-width: 47.99rem) {", 0, rule))
        # The cards read it, as they do above a product page's buy bar.
        self.assertIn("bottom: var(--card-bottom, var(--gutter));", css)
        self.assertIn("left: 0; right: 0; bottom: var(--card-bottom, 0);", css)


class ScannerTests(SimpleTestCase):
    def test_a_camera_that_did_not_start_offers_another_go_and_no_empty_picture(self):
        sheet, js, css = template_text("scan_sheet.html"), static_text("js/scan.js"), static_text("css/site.css")
        self.assertIn('<button class="button button--small" type="button" hidden data-scan-retry>'
                      '{% copy "site.scan.retry" %}</button>', sheet)
        self.assertIn("off(true);", js[js.index("} catch (e) {\n      status.textContent = status.dataset.scanDenied;"):])
        self.assertIn("video.hidden = isOff;", js)
        self.assertIn("if (retry) retry.hidden = !isOff;", js)
        self.assertIn('retry.addEventListener("click", () => { status.textContent = hint; start(); });', js)
        self.assertIn(".scan-sheet__view[hidden] { display: none; }", css)   # its class sets display, which hidden loses to

    def test_the_words_do_not_say_blocked_or_this_site(self):
        words = REGISTRY["site.scan.denied"].default
        self.assertEqual(words, "The camera did not start. Try it again, or type the number under the barcode into the "
                                "search box.")
        for wrong in ("blocked", "this site"):
            self.assertNotIn(wrong, words)
        self.assertEqual(REGISTRY["site.scan.retry"].default, "Try the camera again")


class CheckedTimeTests(SimpleTestCase):
    def test_the_header_names_the_latest_check_and_the_page_counts_it_on(self):
        self.assertEqual(REGISTRY["compact.checked"].default, "Latest check {ago}")
        status = template_text("compact_status.html")
        self.assertIn("<span data-checked=\"{{ numbers.checked|date:'c' }}\" data-checked-words=\"{% copy 'compact.checked' "
                      "ago='{ago}' %}\">{% copy \"compact.checked\" ago=numbers.checked|ago %}</span>", status)
        js = static_text("js/site.js")
        self.assertIn('line.textContent = line.dataset.checkedWords.replace("{ago}", words);', js)
        self.assertIn("setInterval(tellChecked, 30000);", js)
        self.assertIn('window.addEventListener("pageshow", tellChecked);', js)
        # An older page of the same visit never names an earlier check than one already shown.
        self.assertIn('const seen = Number(sessionStorage.getItem("ripraptor.checked")) || 0;', js)
        self.assertIn("if (seen > then && seen <= Date.now()) then = seen;", js)

    def test_the_pages_words_are_the_servers(self):
        """agoWords in site.js and the ago filter say the same thing: the same steps, in the same words."""
        js = static_text("js/site.js")
        words = js[js.index("const agoWords = (then, now) => {"):js.index("const tellChecked")]
        for phrase in ('return "just now";', "minute${minutes === 1 ? \"\" : \"s\"} ago", "hour${hours === 1 ? \"\" : \"s\"} ago",
                       'return "yesterday";', "days < 14 ? `${days} days ago` : \"\""):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, words)
        from datetime import timedelta

        from django.utils import timezone

        from web.templatetags.ripraptor import ago

        now = timezone.now()
        self.assertEqual([ago(now - gap) for gap in (timedelta(seconds=5), timedelta(minutes=1), timedelta(minutes=18),
                                                     timedelta(hours=1), timedelta(hours=3), timedelta(days=1),
                                                     timedelta(days=4))],
                         ["just now", "1 minute ago", "18 minutes ago", "1 hour ago", "3 hours ago", "yesterday", "4 days ago"])


class RipTests(SimpleTestCase):
    def test_rip_says_he_is_working(self):
        sheet, css = template_text("ask_sheet.html"), static_text("css/site.css")
        self.assertIn('<p class="ask-sheet__working">{% copy "askrip.sheet.wait" %}</p>', sheet)
        self.assertIn(".ask-sheet__working { display: none;", css)
        self.assertIn(".ask-sheet__form.is-searching .ask-sheet__working { display: block; }", css)
        self.assertEqual(REGISTRY["askrip.sheet.wait"].default,
                         "Rip is reading your question and checking the prices. This can take a few seconds.")

    def test_a_double_pack_set_is_a_bundle_not_a_booster_box(self):
        for name in ("One Piece Card Game Adventure on Kami's Island DP-11 Double Pack Set", "Fusion World DP Double Pack Set",
                     "Double Pack Set Vol.7 [DP-07] (Double Pack)", "One Piece Double-Pack Sets Vol.5 Display of 8"):
            with self.subTest(name=name):
                self.assertEqual(classify.find_type(name, "Booster Boxes"), "bundle")
                self.assertEqual(classify.plain_type(name, "booster_box"), "bundle")
        # A booster box of the same set stays one.
        self.assertEqual(classify.find_type("Adventure on Kami's Island Booster Box"), "booster_box")


class DockOnEveryPhonePageTests(CompactCase):
    """The search box and games at the foot of a phone, on the pages that had none of their own."""

    def setUp(self):
        self.addCleanup(cache.clear)   # the compact switch and the games kept for the menu: never left for later tests
        super().setUp()
        self.page(reverse("web:home"))   # a list page keeps the games for the header's menu, as warm_pages does

    def docks(self, html):
        return len(re.findall(r'<div class="feed-dock(?: feed-dock--site)?">', html))

    def dock(self, html):
        start = re.search(r'<div class="feed-dock(?: feed-dock--site)?">', html).start()
        return html[start:html.index('<div class="feed-dock__cues">', start)]

    def test_a_page_with_no_dock_of_its_own_gets_the_phones_bar(self):
        for name in ("web:watchlist", "web:find", "web:deals", "web:about", "web:terms", "web:games"):
            with self.subTest(page=name):
                html = self.page(reverse(name))
                self.assertEqual(self.docks(html), 1)
                dock = self.dock(html)
                self.assertTrue(dock.startswith('<div class="feed-dock feed-dock--site">'))
                self.assertIn('id="rr-search"', html)            # the dock's icons come with it
                self.assertIn('<form class="feed-search" ', dock)
                self.assertIn(f'href="{self.pokemon.get_absolute_url()}"', dock)
                self.assertNotIn('aria-current="page"', dock)    # no game is the one in view here
                self.assertNotIn("feed-games__more", dock)       # the phone's bar alone: no desktop row, no script for it
                self.assertEqual(html.count("<h1"), 1)

    def test_a_list_page_keeps_its_own_and_a_product_page_keeps_its_buy_bar(self):
        home = self.page(reverse("web:home"))
        self.assertEqual(self.docks(home), 1)
        self.assertIn('<div class="feed-dock">', home)
        game = self.page(self.pokemon.get_absolute_url())
        self.assertEqual(self.docks(game), 1)
        self.assertIn('aria-current="page"', self.dock(game))    # its game marked
        product = self.page(self.box.get_absolute_url())
        self.assertEqual(self.docks(product), 0)
        self.assertIn('class="buy-bar', product)

    def test_the_dock_costs_no_query_and_keeps_to_the_compact_layout(self):
        request = RequestFactory().get("/watchlist/")
        kept = navigation.games()
        self.assertTrue(kept)
        from content import service as copy

        copy.get("site.search.button", store=copy.for_request(request))   # the page's wording: read once a request anyway
        with self.assertNumQueries(0):
            dock = navigation.site_dock(request, kept)
        self.assertEqual([game["slug"] for game in dock["games"]], [game["slug"] for game in kept])
        self.assertEqual((dock["site"], dock["more"], dock["game"]), (True, False, None))
        self.assertIsNone(navigation.site_dock(request, []))             # no games kept: the header's box stays
        from unittest import mock

        from . import look

        with mock.patch("web.look.mode", return_value=look.CLASSIC):   # the older looks keep the header's own box
            self.assertIsNone(navigation.site_dock(request, kept))

    def test_only_a_phone_shows_it_and_the_header_gives_up_its_own_box_there(self):
        css = static_text("css/site.css")
        self.assertIn("@media (min-width: 48rem) { .feed-dock--site { display: none; } }", css)
        self.assertIn("@media (max-width: 47.99rem) { body.feed-look .masthead__search, "
                      "body:has(.feed-dock--site) .masthead__search { display: none; } }", css)
        self.assertIn("body.feed-look .site-footer, body:has(.feed-dock--site) .site-footer { padding-bottom:", css)

    def test_the_pages_that_empty_the_block(self):
        templates = Path(__file__).resolve().parent / "templates" / "web"
        base = (templates / "base.html").read_text(encoding="utf-8")
        self.assertIn('{% block dock %}{% if site_dock %}{% include "web/includes/feed_sprite.svg" %}'
                      '{% include "web/includes/feed_dock.html" with feed=site_dock %}{% endif %}{% endblock %}', base)
        own = ("browse.html", "compact/home.html", "compact/game.html", "compact/set.html", "black_friday.html", "home_feed.html")
        none = ("product.html", "deck.html", "dashboard.html", "go_gate.html", "offline.html")
        for name in own + none:
            with self.subTest(template=name):
                self.assertIn("{% block dock %}{% endblock %}", (templates / name).read_text(encoding="utf-8"))
        # Every page with a dock of its own empties the block, or a phone would have two.
        for path in templates.rglob("*.html"):
            text = path.read_text(encoding="utf-8")
            if 'extends "web/base.html"' in text and "includes/feed_dock.html" in text:
                with self.subTest(template=path.name):
                    self.assertIn("{% block dock %}{% endblock %}", text)
