"""The search hint where the box is too narrow to show it whole (the owner, 23 Nov 2026, of "Search any pro..." in the
bar at the foot of a phone: "make the message scroll so you can read it. The fact it's cut off is ... annoying"; and
2 Dec 2026, of the header's "Search by product, set or" on a product page: "ensure that the instruction within the
search box scrolls as it's always cut off. Sort it out I've asked a million times")."""

import re

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse


def read(path):
    return open(path, encoding="utf-8").read()


class SearchGlideTests(SimpleTestCase):
    def setUp(self):
        self.css = read("web/static/css/site.css")
        self.script = read("web/static/js/site.js")

    def test_the_hint_moves_only_by_transform_and_never_with_reduced_motion(self):
        frames = re.search(r"@keyframes hint-run \{(.*?)\}\s*\}", self.css, re.S).group(1)
        self.assertEqual(set(re.findall(r"([a-z-]+):", frames)), {"transform"})
        # Round and round at a reading pace, resting at its start: not to its end and back, which sat cut off.
        self.assertIn("0%, 18% { transform: translateX(0); } 100% { transform: translateX(var(--glide-shift, 0)); }",
                      frames + "}")
        self.assertIn(".hint-glide > span { display: flex; flex: none; animation: hint-run var(--glide-time, "
                      "var(--motion-glide)) linear infinite; }", self.css)
        self.assertIn("@media (prefers-reduced-motion: reduce) { .hint-glide { display: none; }", self.css)
        self.assertIn('if (!field || !run || reduced) return;', self.script)
        self.assertIn("const REST = 0.18;", self.script)
        # Its pace and the fade at its edges are tokens, as every value is; far longer than the usual 400ms, at the
        # owner's request.
        tokens = read("web/static/css/tokens.css")
        for token in ("--motion-glide: 6s;", "--glide-speed: 45;", "--glide-gap: var(--space-6);", "--fade-x: "):
            self.assertIn(token, tokens)
        self.assertIn("-webkit-mask-image: var(--fade-x); mask-image: var(--fade-x);", self.css)

    def test_it_runs_the_whole_hint_round_without_a_jump(self):
        # The start follows on after a gap, and one run is the words and that gap, so it goes round seamlessly.
        self.assertIn("if (run.children.length < 2) copy();", self.script)
        self.assertIn('glide.style.setProperty("--glide-shift", `${-travel}px`);', self.script)
        self.assertIn("(travel / speed() / (1 - REST)).toFixed(2)", self.script)

    def test_it_shows_only_while_the_box_rests(self):
        # Never over what is typed, heard or being searched (a form's hidden fields are not the box); the box's own hint
        # is hidden under it only while it shows.
        self.assertIn(".hint-glide[hidden], input[type=search]:not(:placeholder-shown) ~ .hint-glide,\n.is-listening > "
                      ".hint-glide, .is-searching > .hint-glide, .is-voicing > .hint-glide { display: none; }", self.css)
        self.assertIn(".has-glide:not(.is-listening):not(.is-searching) input::placeholder { opacity: 0; }", self.css)
        # Only when the words are wider than the box, measured from its outline as shown, again when it changes size.
        self.assertIn("if (wide <= room + 1) { off(); return; }", self.script)
        self.assertIn('field.getBoundingClientRect().width - left - px("paddingRight") - px("borderRightWidth")',
                      self.script)
        self.assertIn("new ResizeObserver(fit).observe(field)", self.script)
        # In the box's own type.
        self.assertIn('["fontFamily", "fontSize", "fontWeight", "letterSpacing"]', self.script)

    def test_an_empty_box_gives_the_clear_buttons_room_to_the_hint_and_ends_it_in_an_ellipsis(self):
        # Chrome keeps that room though the button is invisible; at 384px "Search any product" then fits whole.
        self.assertIn(".feed-search input:placeholder-shown::-webkit-search-cancel-button { display: none; }\n", self.css)
        self.assertIn(".search input:placeholder-shown::-webkit-search-cancel-button { display: none; }\n", self.css)
        self.assertIn(".search input { text-overflow: ellipsis; }", self.css)


class EveryBoxTests(TestCase):
    def test_every_search_box_carries_its_hint_to_run(self):
        request = RequestFactory().get("/")
        header = render_to_string("web/includes/search_form.html", {"field_id": "q", "variant": "header",
                                                                     "button_key": "site.search.button"}, request)
        self.assertIn('<span class="hint-glide" aria-hidden="true" hidden><span>Search by product, set or game</span>'
                      '</span>', header)
        # After the box itself, so the rule that hides it while something is typed can find it.
        self.assertLess(header.index('type="search"'), header.index('class="hint-glide"'))
        page = self.client.get(reverse("web:about")).content.decode()
        self.assertIn('class="hint-glide"', page)

    def test_the_dock_too(self):
        dock = read("web/templates/web/includes/feed_dock.html")
        self.assertIn('<span class="hint-glide" aria-hidden="true" hidden><span>{{ feed.search_hint }}</span></span>', dock)
        self.assertNotIn("feed-search__glide", read("web/static/css/site.css"))
        self.assertNotIn("glide", read("web/static/js/feed.js"))
