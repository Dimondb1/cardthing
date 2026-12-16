"""The product page brief of 9 Dec 2026: Ask Rip in one place at a time, the prices higher up, each part on its own
colour, the price box on one edge, the cheapest shop easy to spot, and Price history and Product details as two panels
side by side."""

from pathlib import Path
from unittest import mock

from django.conf import settings

from django.core.cache import cache
from django.test import SimpleTestCase

from catalogue.models import SiteLook

from . import look
from .tests_product_page_ways import Base

STATIC = Path(settings.BASE_DIR) / "web" / "static"
CSS = (STATIC / "css" / "site.css").read_text()
TOKENS = (STATIC / "css" / "tokens.css").read_text()


def compact(on):
    SiteLook.objects.update_or_create(pk=1, defaults={"compact": on, "feed_home": False})
    cache.clear()
    look.remember()


def script(name):
    return (STATIC / "js" / name).read_text()


class AskRipOnePlaceTests(Base):
    def setUp(self):
        super().setUp()
        compact(True)   # the site's look as it is live: Ask Rip's column is in it (find_link)

    def open_page(self):
        with mock.patch("web.askrip.closed_reason", return_value=""):
            return self.page()

    def test_the_picture_has_a_button_that_opens_his_column_and_says_continue_once_started(self):
        html = self.open_page()
        self.assertIn(' product-head--rip product-head--side"', html)
        self.assertIn('<a class="ask-open" href="#ask" data-ask-also data-ask-side-button data-start="Ask Rip about this '
                      'product" data-continue="Continue Ask Rip"><span class="mark ask-open__mark" aria-hidden="true">'
                      '</span><span class="ask-open__label">Ask Rip about this product</span></a>', html)
        # After the price box, so the floated button can sit under the picture without pushing the box down.
        self.assertLess(html.index('<section class="buybox'), html.index('<a class="ask-open"'))
        # The place the conversation goes back to on a narrower screen, and its place in the column.
        self.assertIn('<span data-ask-home hidden></span><section class="ask ask--intro" id="ask"', html)
        self.assertIn('<div class="ask-sheet__chat" data-ask-slot></div>', html)

    def test_no_button_when_rip_takes_no_questions_or_the_site_has_no_column_for_him(self):
        self.assertNotIn('class="ask-open"', self.page())
        compact(False)   # the classic look has no column for him
        html = self.open_page()
        # The conversation stays under the picture, where it always was.
        self.assertNotIn('class="ask-open"', html)
        self.assertNotIn("product-head--side", html)
        self.assertIn('<section class="ask ask--intro" id="ask"', html)

    def test_from_80rem_with_script_he_is_only_in_his_column(self):
        self.assertIn(".ask-open { display: none; }", CSS)
        self.assertIn("html.has-js .product-head--side > .ask, html.has-js .product-head--side .product-intro .ask-strip "
                      "{ display: none; }", CSS)
        self.assertIn("html.has-js:not(.rip-side) .product-head--side > .ask-open { grid-area: ask; justify-self: start; "
                      "display: inline-flex;", CSS)
        # In the column only the conversation shows, once there is one.
        self.assertIn(".ask-sheet .ask--intro, .ask-sheet .ask__title, .ask-sheet .ask__form, .ask-sheet .ask__chips, "
                      ".ask-sheet .ask__fold { display: none; }", CSS)
        # The button and the column's head in one warm charcoal.
        self.assertIn("background: var(--color-rip-warm); color: var(--color-ink);", CSS)
        self.assertIn("html.rip-side .ask-sheet__head { padding:", CSS)
        self.assertIn("--color-rip-warm: light-dark(#fff1ea, #2b211d);", TOKENS)

    def test_the_script_moves_the_conversation_keeps_the_draft_and_names_the_button(self):
        moving = script("ask-input.js")
        self.assertIn("if (chat.parentNode !== askSlot) askSlot.appendChild(chat);", moving)
        self.assertIn("askHome.after(chat);", moving)
        self.assertIn("askButton.querySelector(\".ask-open__label\").textContent = started ? askButton.dataset.continue "
                      ": askButton.dataset.start;", moving)
        self.assertIn('var started = (chat && chat.querySelector("[data-ask-you]")) || (askTyped && askTyped.value.trim());',
                      moving)
        # Beside the page a question leaves the column open, and the words sent leave the box.
        self.assertIn('if (questions) questions.addEventListener("submit", function () { if (!beside()) close(); });',
                      moving)
        self.assertIn('if (beside()) words.value = "";', moving)
        asking = script("ask.js")
        self.assertIn('box.classList.remove("ask--intro");', asking)
        self.assertIn('block: side ? "nearest" : "start"', asking)


class ColourAndLayoutTests(Base):
    def test_each_part_has_its_own_colour(self):
        self.assertIn("--color-paper: light-dark(#ffffff, #141519);", TOKENS)
        self.assertIn("--color-panel: light-dark(#f6f6f8, #20232b);", TOKENS)
        self.assertIn("--color-panel-history: light-dark(#eef3f9, #1a2532);", TOKENS)
        # The Buy button's orange is the other buttons' (the owner chose "Darker orange" once white words on his
        # #ff6c36 measured 2.8:1; a test of the site, 15 Dec 2026: "contrast test white on orange"). White on it
        # is 4:1, over the 3:1 large bold words need.
        self.assertIn("--color-buy: #e5470e;", TOKENS)
        self.assertIn("--color-brand-action: #e5470e;", TOKENS)

        def luminance(colour):
            parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            parts = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
            return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

        self.assertGreaterEqual(1.05 / (luminance("#e5470e") + 0.05), 3.9)
        self.assertIn(".buybox { border-color: var(--color-line); background: var(--color-panel); }", CSS)
        self.assertIn(".offers { background: var(--color-panel); }", CSS)
        self.assertIn(".product-lower > .history { background: var(--color-panel-history); }", CSS)
        self.assertIn(".product-lower > .details { background: var(--color-panel); }", CSS)

    def test_the_price_box_lines_up(self):
        self.assertIn(".buybox__amount { align-items: last baseline; }", CSS)
        self.assertIn(".buy-now { grid-template-columns: var(--buy-side) minmax(0, 1fr) var(--buy-side); "
                      "--buy-surface: var(--color-buy); }", CSS)
        # Save, Track price, Share and Add to list: columns of one width, however many are shown.
        self.assertIn(".buybox__save { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr);", CSS)

    def test_the_shops_table_fits_beside_ask_rip_on_a_laptop(self):
        """Seen 16 Dec 2026 on a 1280px screen with Ask Rip's column open: the seven columns' least widths and their
        gaps came to more than the table, the row ran past its edge and every Buy button was cut off there."""
        import re

        self.assertIn(".offers__head, .offer { grid-template-columns: minmax(var(--offer-shop), 1.6fr) "
                      "minmax(var(--offer-shop), 1fr) var(--offer-figure) var(--offer-figure) var(--offer-total) "
                      "minmax(var(--offer-figure), 1fr) var(--offer-action); grid-template-areas: "
                      '"retailer stock price delivery total checked action"; column-gap: var(--space-3); }', CSS)

        def rem(name):
            return float(re.search(rf"  {name}: (?:calc\()?([\d.]+)rem", TOKENS).group(1))

        least = (2 * rem("--offer-shop") + 3 * rem("--offer-figure") + rem("--offer-total") + rem("--offer-action")
                 + 6 * rem("--space-3") + 2 * rem("--space-4"))            # six gaps, and the row's padding either side
        # The page beside Ask Rip at 80rem: the screen less its gutters, his column (22rem there) and the gap to it.
        beside_rip = 80 - 2 * rem("--gutter-wide") - 22 - rem("--space-5")
        self.assertIn("--rip-side: clamp(22rem, 25vw, 23.75rem);", TOKENS)
        self.assertLessEqual(least, beside_rip)
        # The button's column holds Amazon's on one line, the longest there is.
        self.assertEqual(rem("--offer-action"), 8.5)

    def test_the_cheapest_row_is_graphite_with_a_green_stripe(self):
        self.assertIn(".offer--cheapest { background: none; box-shadow: inset var(--offer-stripe) 0 0 var(--color-price); }",
                      CSS)
        self.assertIn(".offer--cheapest .offer__action .button:not(.button--quiet) { border-color: var(--color-buy); "
                      "background: var(--color-buy); }", CSS)
        html = self.page()
        self.assertIn('<li class="offer offer--cheapest"', html)

    def test_history_and_details_are_two_panels_level_at_the_top(self):
        self.assertIn("--panel-gap: var(--space-4);", TOKENS)
        self.assertIn(".product-lower > .history, .product-lower > .details { padding: var(--panel-gap); "
                      "border-radius: var(--radius-card); }", CSS)
        self.assertIn("@media (min-width: 60rem) { .product-lower { column-gap: var(--panel-gap); } }", CSS)
        html = self.page()
        lower = html[html.index('<div class="block product-lower">'):]
        self.assertLess(lower.index('<section class="history"'), lower.index('<section class="details"'))

    def test_the_tabs_sit_under_the_head_then_all_prices(self):
        self.assertIn(".page--product .product-head ~ .chips .chips__list { justify-content: flex-start; }", CSS)
        self.assertIn(".page--product .product-head ~ .offers-section { margin-top: var(--space-5); }", CSS)
        html = self.page()
        self.assertLess(html.index('<nav class="chips"'), html.index('id="offers-title"'))


class RipColumnFitsTests(SimpleTestCase):
    """The owner, 9 Dec 2026, of a long answer that pushed the box under the screen and over the footer: "rip went off
    the page". The answer scrolls in its own space in the column, between the product and the questions."""

    def test_the_answer_scrolls_and_the_rest_of_the_column_keeps_its_size(self):
        self.assertIn('html.rip-side [data-ask-view="product"] > * { flex: none; }', CSS)
        self.assertIn('html.rip-side [data-ask-view="product"] > .ask-sheet__chat { flex: 0 1 auto; min-height: 0; '
                      "overflow-y: auto; overscroll-behavior: contain; scrollbar-width: thin; }", CSS)
        # The column itself is never taller than the screen.
        self.assertIn("max-height: calc(100vh - 2 * var(--space-3));", CSS)

    def test_a_new_answer_opens_at_its_question_with_the_whole_column_in_view(self):
        script = (Path(settings.BASE_DIR) / "web" / "static" / "js" / "ask.js").read_text()
        self.assertIn('const slot = fresh.closest("[data-ask-slot]");', script)
        self.assertIn("slot.scrollTop = 0;", script)
        self.assertIn('if (column) column.scrollIntoView({ behavior: still ? "auto" : "smooth", block: "nearest" });', script)

    def test_a_long_amazon_button_wraps_inside_a_narrow_price_box(self):
        self.assertIn(".buybox__amazon-button { flex: none; max-width: 100%; }", CSS)
