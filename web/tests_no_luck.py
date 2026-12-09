"""A search that finds nothing, on a desktop screen in the compact look: a list page like any other. The owner, 9 Dec
2026, of the phone's card standing in the middle of a desktop screen: "this looks weird on desktop". He agreed: no card,
Rip's line and a list's heading, the line of help, Popular right now as the shared cards, no second search box but
after a spoken search, no games listed again. A phone keeps its card."""

from pathlib import Path

from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.urls import reverse

from catalogue.models import OutboundClick

from .tests_compact import CompactCase, switch


class DesktopNoLuckTests(CompactCase):
    def setUp(self):
        super().setUp()
        OutboundClick.objects.create(product=self.box, retailer=self.box.listings.first().retailer)
        cache.clear()   # Popular right now reads the clicks afresh
        switch()        # and the compact look, kept in the cache, is switched on again

    def test_popular_right_now_comes_as_the_shared_rows_too(self):
        html = self.page(reverse("web:search"), q="papa chicken")
        start = html.index('<section class="no-luck__popular" aria-labelledby="no-luck-popular"')
        popular = html[start:html.index("</section>", start)]
        self.assertIn('<ul class="no-luck__picks">', popular)          # a phone's rows
        cards = popular[popular.index('<ul class="crows no-luck__cards">'):]
        self.assertIn('<li class="crow', cards)                          # the rows every list shows, cards on a desktop
        self.assertIn(self.box.get_absolute_url(), cards)
        self.assertIn('<p class="no-luck__browse">', html)

    def test_the_desktop_rules(self):
        css = Path(finders.find("css/site.css")).read_text(encoding="utf-8")
        self.assertIn(".no-luck__plain, .no-luck__cards { display: none; }", css)
        block = css[css.index("/* A desktop screen in the compact look: a list page like any other"):]
        block = block[:block.index("\n}\n")]
        self.assertIn("@media (min-width: 64rem) {", block)
        self.assertIn(".compact-look .no-luck { justify-items: start; max-width: none; margin: 0; padding: 0; border: 0; "
                      "background: none; text-align: left; }", block)
        self.assertIn(".compact-look .no-luck__title { font-size: var(--text-xl);", block)
        for hidden in (".compact-look .no-luck__shout", ".compact-look .no-luck__fix:not(.no-luck__fix--heard)",
                       ".compact-look .no-luck__browse", ".compact-look .no-luck .game-links",
                       ".compact-look .no-luck__popular:has(.no-luck__cards) > .no-luck__picks"):
            self.assertIn(hidden, block)
        self.assertIn(".compact-look .no-luck__cards { display: grid; }", block)

    def test_one_main_heading_still(self):
        html = self.page(reverse("web:search"), q="papa chicken")
        self.assertEqual(html.count("<h1"), 1)
