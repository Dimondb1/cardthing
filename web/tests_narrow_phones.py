"""The narrowest phones. The app's testers, 10 Dec 2026, on an Android phone 320px wide (the Play closed test): product
names "cut to one or two words ... so every result looks the same", a search box showing eight letters of what was
typed, "Best for ripping" on three lines and out of its pill, "Buy / now / at eBay", "Compare prices" past its button's
edge, Ask Rip's box cut off at the right with "delivered · · Checked 54 minutes ago" under its deal, and the menu of
results "hidden behind the status bar". Every change had been checked at 375px and up; the rule is 320px now."""

from pathlib import Path

from django.contrib.staticfiles import finders
from django.test import SimpleTestCase

ROOT = Path(__file__).resolve().parent.parent


def static_text(path):
    return Path(finders.find(path)).read_text(encoding="utf-8")


class NarrowPhoneTests(SimpleTestCase):
    def setUp(self):
        self.css, self.tokens, self.js = static_text("css/site.css"), static_text("css/tokens.css"), static_text("js/site.js")

    def block(self, opening):
        """The rules inside the media query that follows ``opening`` (a comment's first words)."""
        start = self.css.index("@media", self.css.index(opening))
        return self.css[start:self.css.index("\n}", start)]

    def test_a_rows_name_has_the_room_and_the_small_lines_wrap(self):
        rules = self.block("/* A phone's row gives its name the room")
        self.assertTrue(rules.startswith("@media (max-width: 39.99rem) {"))
        self.assertIn(".crow__link { grid-template-columns: var(--cx-pic) minmax(0, 1fr) fit-content(var(--crow-offer)); }",
                      rules)
        self.assertIn(".crow__name { -webkit-line-clamp: 3; }", rules)
        self.assertIn(".crow__meta { white-space: normal; text-wrap: balance; }", rules)   # "9 packs," over "£12.65 each"
        self.assertIn(".crow__price small { display: block; }", rules)                     # "plus delivery" under the price
        self.assertIn("@media (max-width: 22.5rem) { .crow__name { -webkit-line-clamp: 4; } }", self.css)
        self.assertIn("--crow-offer: 5.5rem;", self.tokens)
        # A tablet's and a desktop's rows are as they were.
        self.assertIn(".crow__link { display: grid; grid-template-columns: var(--cx-pic) minmax(0, 1fr) auto;", self.css)

    def test_the_search_boxs_tools_give_way_to_what_is_typed(self):
        self.assertIn('.feed-search:has(input[name="q"]:not(:placeholder-shown)) .feed-search__mic { display: none; }',
                      self.css)
        self.assertIn("@media (max-width: 22.5rem) { .feed-search { gap: var(--space-2); padding-left: var(--space-3); } }",
                      self.css)

    def test_the_menu_of_results_is_no_taller_than_the_room_above_the_box(self):
        self.assertIn("max-height: min(60vh, var(--live-most, 60vh));", self.css)
        self.assertIn("const room = form.getBoundingClientRect().top - view.offsetTop - 16;", self.js)
        self.assertIn('panel.style.setProperty("--live-most", `${Math.max(120, Math.round(room))}px`);', self.js)
        # Worked out as the menu opens and again whenever the keyboard comes or goes.
        self.assertIn('view.addEventListener("resize", fit); view.addEventListener("scroll", fit);', self.js)
        self.assertIn("if (isOpen) { fit(); watch(); } else { select(-1); unwatch(); }", self.js)

    def test_the_switches_put_their_words_under_them(self):
        rules = self.block("/* On the narrowest phones a third of the row cannot hold a switch")
        self.assertTrue(rules.startswith("@media (max-width: 22.5rem) {"))
        self.assertIn(".cx-tools .toggle { flex-direction: column; justify-content: center; gap: var(--space-1); "
                      "height: auto; min-height: var(--tap);", rules)

    def test_buy_now_keeps_one_line_and_the_bar_names_the_shop(self):
        self.assertIn("@media (max-width: 22.5rem) { .buy-now { grid-template-columns: auto minmax(0, 1fr) auto; } }",
                      self.css)
        self.assertIn(".buy-bar__shop { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; "
                      "overflow: hidden;", self.css)
        self.assertNotIn(".buy-bar__shop { font-size: var(--text-xs); font-weight: var(--weight-medium); white-space: nowrap",
                         self.css)
        rules = self.block("/* On the narrowest phones Compare prices takes only the room")
        self.assertIn(".buy-bar:not(.buy-bar--compare-only) { grid-template-columns: minmax(0, 1fr) auto; }", rules)
        self.assertIn(".buy-bar__label { font-size: var(--text-sm); }", rules)
        self.assertIn(".buy-bar__arrow { display: none; }", rules)

    def test_ask_rips_box_stays_in_its_sheet_and_the_deal_names_its_shop(self):
        self.assertIn(".ask-sheet__form { display: grid; grid-template-columns: minmax(0, 1fr); gap: var(--space-2); "
                      "margin: 0; }", self.css)
        rules = self.block("/* On a phone when it was checked has a line of its own")
        self.assertTrue(rules.startswith("@media (max-width: 39.99rem) {"))
        self.assertIn(".ask-pick__meta { flex-wrap: wrap; }", rules)
        self.assertIn(".ask-pick__checked { flex-basis: 100%; }", rules)
        self.assertIn(".ask-pick__checked > [aria-hidden] { display: none; }", rules)   # no dot leading the new line

    def test_a_deals_saving_and_its_buy_button_do_not_overlap(self):
        self.assertIn('@media (max-width: 22.5rem) { .saving__link { grid-template-areas: "img body" "pill pill"; } }',
                      self.css)

    def test_the_project_rules_name_the_narrowest_phone(self):
        rules = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("Check every change at 320px, 768px and 1280px", rules)
        self.assertNotIn("375px", rules)
