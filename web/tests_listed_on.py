"""The directories that list RipRaptor, each with its badge or link back, in the footer of every page and on the
visitor check page (web/listed_on.py). The owner, 5 Dec 2026: "Build it as one component, not a snippet per
directory, so a redesign carries it over in one place", and "Every badge and link must stay live, because listings
are checked and can be pulled if a badge goes down"."""

import re
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit

from django.conf import settings
from django.test import SimpleTestCase
from django.core.cache import cache
from django.urls import reverse

from catalogue.models import SiteLook

from . import listed_on, look
from .tests import PageTestCase

# As each directory gave them (the brief's neeed-badge.txt and auraplusplus-badge.txt): the parts its checker reads.
NEEED_LINK = '<a href="https://neeed.directory/products/ripraptor?utm_source=ripraptor" target="_blank" rel="noopener">'
NEEED_BADGE = ('<img src="https://neeed.directory/badges/neeed-badge-light.svg" alt="Featured on neeed.directory" width="139" '
               'height="44"')
AURA_LINK = ('<a href="https://auraplusplus.com/projects/ripraptor" target="_blank" rel="noopener" '
             'title="View this project on Aura++">')
AURA_BADGE = ('<img src="https://auraplusplus.com/images/badges/featured-on-light.svg" alt="Featured on Aura++" '
              'width="150" height="44"')
GIVEN = (NEEED_LINK, NEEED_BADGE, AURA_LINK, AURA_BADGE)
ABROAD = "203.0.113.5"
CHECKER = "Mozilla/5.0 (compatible; DirectoryChecker/1.0)"


class ListedOnTests(PageTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def pages(self):
        return {
            "home": reverse("web:home"), "game": self.game.get_absolute_url(), "set": self.pre.get_absolute_url(),
            "product": self.etb.get_absolute_url(), "search": reverse("web:search") + "?q=etb",
            "deals": reverse("web:deals"), "drops": reverse("web:drops"), "about": reverse("web:about"),
            "terms": reverse("web:terms"), "watchlist": reverse("web:watchlist"), "swipe": reverse("web:deck"),
            "not found": "/no-such-page/",
        }

    def test_both_badges_are_on_every_page_as_the_directories_gave_them_in_every_look(self):
        for mode in (look.CLASSIC, look.COMPACT, look.FEED):
            SiteLook.objects.update_or_create(pk=1, defaults={"compact": mode == look.COMPACT,
                                                              "feed_home": mode == look.FEED})
            cache.clear()
            look.remember()
            for name, address in self.pages().items():
                with self.subTest(look=mode, page=name):
                    html = self.client.get(address).content.decode()
                    footer = html[html.index('<footer class="site-footer">'):]
                    for part in GIVEN:
                        self.assertEqual(footer.count(part), 1, part)
                    self.assertIn('<p class="listed-on__title" id="listed-on-title">Listed on</p>', footer)

    def test_the_badges_load_as_the_footer_nears_and_a_screen_reader_hears_where_they_go(self):
        html = self.client.get(reverse("web:home")).content.decode()
        self.assertIn(f'{NEEED_BADGE} loading="lazy" decoding="async"><span class="visually-hidden"> (opens in a new '
                      "tab)</span></a>", html)
        self.assertIn(f'{AURA_BADGE} loading="lazy" decoding="async">', html)

    def test_a_directorys_checker_abroad_finds_them_on_the_visitor_check(self):
        """The visitor check shows a first visit from abroad its own page in place of the home page, so a checker
        there would never see the footer."""
        with mock.patch("catalogue.geo.country_of", return_value="US"):
            response = self.client.get("/", REMOTE_ADDR=ABROAD, HTTP_USER_AGENT=CHECKER)
        html = response.content.decode()
        self.assertIn("data-check ", html)
        self.assertNotIn("site-footer", html)
        for part in GIVEN:
            self.assertEqual(html.count(part), 1, part)
        # Never indexed, and its links count as followed for a directory that checks.
        self.assertEqual(response["X-Robots-Tag"], "noindex")
        self.assertIn('<meta name="robots" content="noindex">', html)
        self.assertNotIn("nofollow", html)

    def test_on_the_visitor_check_they_sit_below_the_first_screen(self):
        """The owner, 9 Dec 2026: "Showing badges is not right at this page". They stay in it, visible, for the
        checkers; the check's own part fills the first screen, so a person sees only the logo, the line and the
        button."""
        with mock.patch("catalogue.geo.country_of", return_value="US"):
            html = self.client.get("/", REMOTE_ADDR=ABROAD, HTTP_USER_AGENT=CHECKER).content.decode()
        self.assertLess(html.index("</main>"), html.index('class="botcheck__foot"'))
        css = (Path(settings.BASE_DIR) / "web/static/css/site.css").read_text()
        rule = re.search(r"^\.botcheck \{([^}]*)\}", css, re.M).group(1)
        self.assertIn("min-height: var(--botcheck-screen)", rule)
        self.assertIn("align-content: center", rule)
        tokens = (Path(settings.BASE_DIR) / "web/static/css/tokens.css").read_text()
        self.assertIn("--botcheck-screen: 100vh;", tokens)
        # The screen with the browser's bars showing, set after the fallback so it wins where it is known.
        self.assertLess(tokens.index("--botcheck-screen: 100vh;"), tokens.index("--botcheck-screen: 100svh;"))

    def test_every_link_is_one_the_directories_count(self):
        for site in listed_on.LISTED_ON:
            with self.subTest(site=site.name):
                self.assertEqual(urlsplit(site.href).scheme, "https")
                self.assertNotIn("nofollow", site.rel)
                self.assertNotIn("sponsored", site.rel)
                self.assertTrue(site.image or site.text, "a badge or words to link")
                if site.image:
                    self.assertEqual(urlsplit(site.image).scheme, "https")
                    self.assertTrue(site.alt, "a badge says what it is")
                for words in (site.alt, site.title, site.text):
                    self.assertNotIn("—", words)
                    self.assertNotIn("!", words)
        named = [site.name for site in listed_on.LISTED_ON] + [name for name, _asks in listed_on.AWAITING]
        self.assertEqual(len(named), len(set(named)))
        brief = {"Twelve Tools", "Startup Fame", "Findly.tools", "Turbo0", "DeepLaunch", "Show My Sites",
                 "AI Toolz Dir", "DailyPings", "EasyLaunch", "Launch Vault", "SaaSGrow", "DodoDirectory",
                 "EasyDoFollow", "Startup Benchmarks", "Neeed", "Aura++"}
        self.assertLessEqual(brief, set(named))   # every directory in the brief, shown or awaiting its code

    def test_twelve_tools_and_startup_fame_as_they_gave_them(self):
        """Twelve Tools removes a submission without its badge or link within 24 hours (the owner, 6 Dec 2026)."""
        for address in (reverse("web:home"), self.etb.get_absolute_url()):
            html = self.client.get(address).content.decode()
            footer = html[html.index('<footer class="site-footer">'):]
            self.assertEqual(footer.count(
                '<li><a href="https://twelve.tools" target="_blank" rel="noopener"><img '
                'src="https://twelve.tools/badge0-white.svg" alt="Featured on Twelve Tools" width="200" height="54" '
                'loading="lazy" decoding="async">'), 1)
            self.assertEqual(footer.count(
                '<li><a href="https://startupfa.me/s/ripraptor?utm_source=ripraptor.com" target="_blank" '
                'rel="noopener"><img src="https://startupfa.me/badges/featured-badge-small.webp" alt="RipRaptor - '
                'Featured on Startup Fame" width="224" height="36" loading="lazy" decoding="async">'), 1)
        self.assertNotIn("Turbo0", [site.name for site in listed_on.LISTED_ON])

    def test_deeplaunch_and_show_my_sites_as_they_gave_them_and_followed(self):
        html = self.client.get(reverse("web:home")).content.decode()
        footer = html[html.index('<footer class="site-footer">'):]
        self.assertEqual(footer.count(
            '<li><a href="https://deeplaunch.io" target="_blank" rel="noopener"><img '
            'src="https://deeplaunch.io/badge/badge_light.svg" alt="Featured on DeepLaunch.io" width="153" height="44" '
            'loading="lazy" decoding="async">'), 1)
        self.assertEqual(footer.count(
            '<li><a href="https://www.showmysites.com" target="_blank" rel="noopener"><img '
            'src="https://www.showmysites.com/static/backlink/name_logo.webp" alt="ShowMySites Badge" width="200" '
            'height="40" loading="lazy" decoding="async" class="listed-on__plain">'), 1)
        self.assertNotIn('name="robots" content="noindex, nofollow"', html)
        self.assertNotIn("nofollow", footer[footer.index('class="listed-on"'):])

    def test_findly_is_its_badge_as_given(self):
        html = self.client.get(reverse("web:home")).content.decode()
        footer = html[html.index('<footer class="site-footer">'):]
        self.assertEqual(footer.count(
            '<li><a href="https://findly.tools/ripraptor?utm_source=ripraptor" target="_blank" '
            'rel="noopener noreferrer"><img src="https://findly.tools/badges/findly-tools-badge-light.svg" '
            'alt="Featured on Findly.tools" width="175" height="55" loading="lazy" decoding="async">'), 1)

    def test_easylaunch_as_it_gave_it(self):
        html = self.client.get(reverse("web:home")).content.decode()
        footer = html[html.index('<footer class="site-footer">'):]
        self.assertEqual(footer.count(
            '<li><a href="https://easylaunch.dev/e-commerce/ripraptor" target="_blank" rel="noopener"><img '
            'src="https://easylaunch.dev/badge/easylaunch-badge-light.svg" alt="Featured on EasyLaunch" width="188" '
            'height="56" loading="lazy" decoding="async">'), 1)
        self.assertNotIn("Launch Vault", [site.name for site in listed_on.LISTED_ON])

    def test_builtbyindies_is_its_badge_as_its_copy_code_gives_it(self):
        html = self.client.get(reverse("web:home")).content.decode()
        footer = html[html.index('<footer class="site-footer">'):]
        self.assertEqual(footer.count(
            '<li><a href="https://builtbyindies.com/products/ripraptor?utm_source=badge&amp;utm_medium=embed&amp;'
            'utm_campaign=live" target="_blank" rel="noopener"><img src="https://builtbyindies.com/badge/'
            '31792eea-5a16-428b-9817-ade295cdbe97.svg" alt="BuiltByIndies" width="250" height="60" loading="lazy" '
            'decoding="async"><span class="visually-hidden"> (opens in a new tab)</span></a></li>'), 1)

    def test_a_directory_that_asks_for_a_text_link_is_one_line(self):
        added = listed_on.LISTED_ON + (listed_on.Listing("A directory", "https://directory.example/",
                                                         text="A directory"),)
        with mock.patch("web.context_processors.LISTED_ON", added):
            html = self.client.get(reverse("web:about")).content.decode()
        self.assertIn('<li><a href="https://directory.example/" target="_blank" rel="noopener" class="listed-on__text">'
                      'A directory<span class="visually-hidden"> (opens in a new tab)</span></a></li>', html)

    def test_no_directory_no_heading(self):
        with mock.patch("web.context_processors.LISTED_ON", ()):
            html = self.client.get(reverse("web:about")).content.decode()
        self.assertNotIn("listed-on", html)
        self.assertNotIn("Listed on", html)


class BadgeSizeTests(SimpleTestCase):
    def test_every_badge_keeps_its_place_before_it_loads(self):
        # The owner's PageSpeed brief, 21 Dec 2026: three badges had a side missing, so the footer moved as they came.
        from web.listed_on import LISTED_ON

        for site in LISTED_ON:
            if site.image:
                with self.subTest(site=site.name):
                    self.assertTrue(site.width and site.height)
