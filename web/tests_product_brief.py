"""The product page brief of 9 Dec 2026: Ask Rip in one place at a time, the prices higher up, each part on its own
colour, the price box on one edge, the cheapest shop easy to spot, and Price history and Product details as two panels
side by side."""

from pathlib import Path
from unittest import mock

from django.conf import settings

from django.core.cache import cache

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
        self.assertIn("html.has-js:not(.rip-side) .product-head--side > .ask-open { float: left; clear: left; "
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
        self.assertIn("--color-buy: #ff6c36;", TOKENS)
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
