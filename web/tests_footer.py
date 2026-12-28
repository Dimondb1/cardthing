"""The footer as the owner's brief of 11 Dec 2026 lays it out (RipRaptor_Footer_Redesign.zip): the links in six groups
under their titles, Follow us in equal circles, Appearance as one control of three with icons, the directories as
equal tiles, and terms, privacy, the analytics choice and the copyright after them. No print behind it, no permanent
lines under its links, 30px rows packed into even columns, and room above a phone's dock."""

import re
from pathlib import Path

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from catalogue.models import SiteLook
from web import look

CSS = Path(__file__).resolve().parent / "static" / "css"
GROUPS = (
    ("About RipRaptor", ["How it works", "Our promise"]),
    ("Deals &amp; updates", ["Deals", "Drops", "Weekly wrap"]),
    ("Browse products", ["Games"]),
    ("Tools &amp; guides", ["About Ask Rip", "Watchlist", "Swipe", "Cheapest per card", "Usual UK prices"]),
    ("Community", ["Message us"]),
    ("For retailers", ["List your shop", "Remove my shop"]),
)


class FooterTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def footer(self, url=None):
        html = self.client.get(url or reverse("web:about")).content.decode()
        return html[html.index('<footer class="site-footer">'):html.index("</footer>")]

    def test_the_links_in_six_groups_in_order_each_under_its_title(self):
        footer = self.footer()
        nav = footer[footer.index('<nav class="site-footer__nav"'):footer.index("</nav>")]
        titles = re.findall(r'<summary class="site-footer__title" id="([^"]+)">([^<]+)</summary>', nav)
        self.assertEqual([title for _id, title in titles], [title for title, _links in GROUPS])
        groups = re.findall(r'<details class="site-footer__group">(.*?)</details>', nav, re.S)
        for (title, wanted), group, (anchor, _title) in zip(GROUPS, groups, titles):
            with self.subTest(group=title):
                self.assertIn(f'<ul aria-labelledby="{anchor}">', group)
                found = re.findall(r"<a [^>]*>([^<]+)</a>", group)
                self.assertEqual([words for words in found if words in wanted], wanted)
        # Plain links search engines follow, where they were before; the watchlist and Remove my shop still not.
        self.assertIn('<a href="/about/">How it works</a>', nav)
        self.assertIn('<a href="/watchlist/" rel="nofollow">Watchlist</a>', nav)
        self.assertIn('<a href="/list-your-shop/remove/" rel="nofollow">Remove my shop</a>', nav)

    @override_settings(RIPRAPTOR_ANDROID_PACKAGE="com.example.app")
    def test_the_android_app_is_linked_on_google_play(self):
        """The owner, 24 Dec 2026, of the app: "Yes it's public, add the app link"; and 28 Dec 2026: "I also want a
        proper Google play badge at the bottom of the page"."""
        footer = self.footer()
        self.assertEqual(footer.count("https://play.google.com/store/apps/details?id=com.example.app"), 1)
        badge = footer[footer.index('<p class="play-badge">'):]
        self.assertRegex(badge, r'^<p class="play-badge"><a href="https://play\.google\.com/[^"]+" target="_blank" '
                                r'rel="noopener"><img src="/static/img/google-play-badge[^"]*\.png" '
                                r'alt="Get it on Google Play" width="646" height="250"')
        self.assertGreater(footer.index("play-badge"), footer.index('class="listed-on"'))
        self.assertIn("Google Play and the Google Play logo are trademarks of Google LLC.", badge)
        # Never inside the app, which has no use for it.
        self.assertIn("@media (display-mode: standalone) { .play-badge, .play-badge__legal { display: none; } }",
                      (CSS / "site.css").read_text())

    @override_settings(RIPRAPTOR_GA_ID="G-TEST")
    def test_terms_privacy_the_analytics_choice_and_the_copyright_come_after_the_directories(self):
        footer = self.footer()
        legal = footer[footer.index('<p class="site-footer__legal">'):]
        self.assertLess(footer.index('class="listed-on"'), footer.index('<p class="site-footer__legal">'))
        for piece in ('<a href="/terms/">Terms</a>', '<a href="/terms/#terms-data">Privacy</a>',
                      '<button type="button" class="site-footer__choice" data-consent-open hidden>Analytics cookies</button>',
                      "&copy; "):
            self.assertIn(piece, legal)
        # The commission line keeps its Terms link at the top.
        self.assertIn('<p class="site-footer__line">', footer[:footer.index("site-footer__follow")])

    def test_appearance_is_one_control_of_three_with_system_first(self):
        footer = self.footer()
        options = re.search(r'<span class="theme-choice__options">(.*?)</span>', footer).group(1)
        self.assertEqual(re.findall(r'data-theme-set="([a-z]*)"[^>]*>([^<]+)</button>', options),
                         [("", "System"), ("light", "Light"), ("dark", "Dark")])

    def test_the_stylesheet_draws_it_as_the_brief_asks(self):
        css = (CSS / "site.css").read_text()
        footer = css[css.index(".site-footer { flex: none;"):css.index(".breadcrumbs { margin-top:")]
        # Equal circles for the accounts, equal tiles for the directories, two to a row on a phone, three from 40rem.
        self.assertIn("border-radius: var(--radius-pill); color: var(--color-ink);", footer[footer.index(".social__link {"):])
        self.assertIn(".listed-on__list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));", footer)
        self.assertIn("height: var(--badge-tile);", footer)
        self.assertIn("@media (min-width: 40rem) {\n  .listed-on__list { grid-template-columns: repeat(3, minmax(0, 1fr)); }", footer)
        # No line under a link until it is pointed at or focused. The groups are rows a tap opens on a phone, open from a
        # tablet up (the owner, 28 Dec 2026: "very busy and not as aligned as it could be"), and
        # every link has the same room above and below (the owner chose 30px rows, 11 Dec 2026).
        self.assertIn("text-decoration: none; }", footer)
        self.assertIn("justify-content: space-between; min-height: var(--tap);", footer)
        self.assertIn(".site-footer__group::details-content { display: block; content-visibility: visible; }",
                      footer[footer.index("@media (min-width: 48rem)"):])
        self.assertIn("padding-block: var(--space-2); line-height: var(--leading-snug);", footer)
        # The chosen look on the brand's orange with dark words (5:1), each part with its icon.
        self.assertIn('[aria-pressed="true"] { background: var(--color-brand); color: var(--theme-chosen-ink); }', footer)
        for choice in ('""', '"light"', '"dark"'):
            self.assertIn(f'.theme-choice__option[data-theme-set={choice}] {{ --theme-icon: url("data:image/svg+xml,', footer)
        # No print behind it at Christmas, and room over a phone's dock.
        self.assertIn('[data-season="christmas"] .site-footer::before { content: none; }', css)
        self.assertIn("+ var(--space-4) + env(safe-area-inset-bottom)); }", css)

    def test_no_header_or_footer_link_shares_its_name_with_one_that_goes_elsewhere(self):
        """PageSpeed, 21 Dec 2026: the header's Ask Rip (Rip himself; the Find page without script) and the footer's
        link to the page that explains him had one name, so a list of a page's links could not tell them apart."""
        SiteLook.objects.update_or_create(pk=1, defaults={"compact": True, "feed_home": True})
        look.remember()
        self.addCleanup(look.remember)
        for url in (reverse("web:home"), reverse("web:about"), reverse("web:ask_rip_about")):
            html = self.client.get(url).content.decode()
            chrome = html[html.index('<header class="masthead'):html.index("</header>")] + self.footer(url)
            places = {}
            for tag, href, inner in re.findall(r'(<a [^>]*?href="([^"]+)"[^>]*>)(.*?)</a>', chrome, re.S):
                inner = re.sub(r'<span class="masthead__find-brief">[^<]*</span>', "", inner)   # a phone's short word
                inner = re.sub(r'<span [^>]*aria-hidden="true"[^>]*>[^<]*</span>', "", inner)  # a hint, not its name
                inner = re.sub(r'<img [^>]*?alt="([^"]*)"[^>]*>', r" \1 ", inner)               # a picture's words
                label = re.search(r'aria-label="([^"]+)"', tag)
                name = label.group(1) if label else " ".join(re.sub(r"<[^>]+>", " ", inner).split())
                if name:
                    places.setdefault(name, set()).add(href.split("#")[0])
            with self.subTest(url=url):
                self.assertIn("Ask Rip", places)
                self.assertEqual(places["Ask Rip"], {reverse("web:find")})
                self.assertEqual(places["About Ask Rip"], {reverse("web:ask_rip_about")})
                self.assertEqual({name: hrefs for name, hrefs in places.items() if len(hrefs) > 1}, {})


class SearchAndFreeTests(TestCase):
    """The owner, 11 Dec 2026: "Do we tell AI sites like ChatGPT ... that RipRaptor can search by image, it can search by
    voice note, it's got a barcode scanner, it's got an AI assistant, there's no paywall". He chose both, naming no
    other site: a Search your way point and two questions on the how it works page, which llms.txt repeats."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_the_how_it_works_page_and_llms_txt_say_it(self):
        page = self.client.get(reverse("web:about")).content.decode().replace("&#x27;", "'")
        llms = self.client.get("/llms.txt").content.decode()
        for words in ("Search your way", "Can I search by photo, voice or barcode?", "Is RipRaptor free to use?",
                      "no subscription, no paywall and no account"):
            with self.subTest(words=words):
                self.assertIn(words, page)
                self.assertIn(words, llms)
        # In the page's questions for search engines too, and no other site is named.
        faq = re.search(r'"@type": "FAQPage".*?\]', page, re.S).group(0)
        self.assertIn("Is RipRaptor free to use?", faq)
        self.assertNotRegex(llms.lower(), r"pok[eé] ?saver")
