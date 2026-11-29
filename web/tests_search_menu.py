"""The search box's menu (the owner, 29 Nov 2026: "the recent searches blends in with the back ground too much",
"Need an x top right to dismiss this menu quicker" and "needs a button to delete recent searches")."""

import re

from django.test import TestCase
from django.urls import reverse

from catalogue.models import Game


def read(path):
    return open(path, encoding="utf-8").read()


class SearchMenuTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        Game.objects.create(name="Pokemon", slug="pokemon")

    def test_every_menu_has_a_cross_and_clear_searches_in_its_top_line(self):
        html = self.client.get(reverse("web:game", args=["pokemon"])).content.decode()
        panels = re.findall(r'<div class="live" hidden data-live-panel="[^"]+">(.*?)<ul class="live__results"', html, re.S)
        self.assertTrue(panels)
        for panel in panels:
            # The status first, so the cross sits at the top right; Clear searches waits hidden until there are some.
            self.assertTrue(panel.startswith('<div class="live__head"><p class="live__status" role="status" '
                                             'aria-live="polite"></p>'), panel)
            self.assertIn('<button class="live__clear" type="button" hidden data-live-clear>Clear searches</button>', panel)
            self.assertIn('<button class="live__close" type="button" data-live-close aria-label="Close"><svg class="icon-tool"',
                          panel)

    def test_the_menu_is_raised_above_the_page_in_both_themes(self):
        tokens = read("web/static/css/tokens.css")
        css = read("web/static/css/site.css")
        # Lighter than the dark page it sits on, where a shadow barely shows; white over the light page.
        self.assertIn("--color-raised: light-dark(#ffffff, #252a35);", tokens)
        self.assertIn("--color-raised-hover: light-dark(#f1f2f5, #303643);", tokens)
        self.assertIn("--color-paper: light-dark(#ffffff, #14161c);", tokens)
        rule = re.search(r"\n\.live \{(.*?)\}", css, re.S).group(1)
        self.assertIn("background: var(--color-raised);", rule)
        self.assertIn("border: 1px solid var(--color-line-strong);", rule)
        # The cross is a full finger's width, as every tap target is.
        self.assertIn("width: var(--tap); height: var(--tap);", re.search(r"\.live__close \{(.*?)\}", css).group(1))

    def test_the_buttons_close_the_menu_and_forget_the_searches(self):
        script = read("web/static/js/site.js")
        self.assertIn('if (closer) closer.addEventListener("click", () => open(false));', script)
        self.assertIn('localStorage.removeItem("ripraptor.searches");', script)
        # Shown only over recent searches, never over results as you type.
        recent = script[script.index("const showRecent = () => {"):]
        self.assertIn("status.textContent = form.dataset.recent;\n    if (clearer) clearer.hidden = false;", recent)
        typed = script[script.index("const show = (query, results) => {"):script.index("const filterLocally")]
        self.assertIn("if (clearer) clearer.hidden = true;", typed)
        # Every box on the page forgets them, not only the one pressed.
        self.assertIn('document.dispatchEvent(new CustomEvent("ripraptor:searches-cleared"));', script)
        self.assertIn('document.addEventListener("ripraptor:searches-cleared", () => {', script)
