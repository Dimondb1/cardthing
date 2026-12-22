"""A set's page opens with its banner, and a desktop screen's lists use the room they have. The owner, 9 Dec 2026, with
four screenshots: the home page's deals "missing deals for no reason leaving a gap"; the row of games, where "if they
can be shown they should be"; the room beside a set's name, "Chase cards could go here"; and a banner, "Could we add a
banner like this ... where the image can be customised in admin a png for instance". He chose two full rows of deals,
the deck in the banner, and a picture for each game that a set can override."""

import io
import tempfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.contrib.staticfiles import finders
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from catalogue import models as catalogue_models
from catalogue.models import Game, ProductSet
from web import compact, feed

from .tests_compact import CompactCase


def png(name="picture.png", size=(40, 30)):
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGBA", size, (255, 200, 0, 0)).save(buffer, format="PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


def static_text(path):
    return Path(finders.find(path)).read_text(encoding="utf-8")


class BannerCase(CompactCase):
    def setUp(self):
        self.addCleanup(cache.clear)   # the compact switch is read from the cache: never left on for later tests
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        moved = override_settings(MEDIA_ROOT=folder.name)
        moved.enable()
        self.addCleanup(moved.disable)
        super().setUp()

    def head(self, product_set=None):
        html = self.page((product_set or self.reign).get_absolute_url())
        start = html.index('<header class="cx-sethead')   # a set in colours of its own has more classes
        return html[start:html.index("</header>", start)]


class BannerTests(BannerCase):
    def test_a_sets_page_opens_with_its_banner_and_no_picture_until_one_is_chosen(self):
        head = self.head()
        self.assertIn('<h1 class="cx-sethead__title">Mega Evolution—Delta Reign</h1>', head)
        self.assertNotIn("cx-sethead__art", head)
        css, tokens = static_text("css/site.css"), static_text("css/tokens.css")
        self.assertIn("background: linear-gradient(to right, var(--set-banner-from) var(--set-banner-hold), "
                      "var(--set-banner-mid, var(--set-banner-to)) var(--set-banner-mid-at), var(--set-banner-to)); }",
                      css)
        self.assertIn("--set-banner-mid-at: 100%;", tokens)   # a set without colours of its own: as it was
        # Near white to the soft orange of the owner's picture; the dark page's shelf to its brown.
        self.assertIn("--set-banner-from: light-dark(#fafafa, #1d2028);", tokens)
        self.assertIn("--set-banner-to: light-dark(#fcc0a8, #6b3420);", tokens)

    def test_the_games_picture_shows_on_each_of_its_sets_and_a_sets_own_wins(self):
        self.pokemon.banner_picture = png("pikachu.png", (120, 90))
        self.pokemon.save()
        for product_set in (self.reign, self.older):
            with self.subTest(set=product_set.name):
                head = self.head(product_set)
                self.assertRegex(head, r'<img class="cx-sethead__art" src="/media/banners/pikachu[^"]*\.webp" alt="" '
                                       r'width="120" height="90" decoding="async">')
        self.older.banner_picture = png("sparks.png")
        self.older.save()
        self.assertRegex(self.head(self.older), r'src="/media/banners/sparks[^"]*\.webp"')
        self.assertRegex(self.head(self.reign), r'src="/media/banners/pikachu[^"]*\.webp"')
        # Taken away again, the set shows its game's.
        self.older.banner_picture = ""
        self.older.save()
        self.assertRegex(self.head(self.older), r'src="/media/banners/pikachu[^"]*\.webp"')

    def test_a_picture_over_2_mb_is_refused(self):
        big = SimpleUploadedFile("huge.png", b"0" * (catalogue_models.BANNER_PICTURE_MAX_BYTES + 1))
        with self.assertRaisesMessage(ValidationError, "The picture is over 2 MB. Use a smaller file."):
            catalogue_models.validate_banner_picture(big)
        catalogue_models.validate_banner_picture(png())

    def test_admin_takes_the_picture_on_a_game_and_on_a_set(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", password="x"))
        with self.settings(RIPRAPTOR_TWO_STEP_REQUIRED=False):
            for url in (reverse("admin:catalogue_game_change", args=[self.pokemon.pk]),
                        reverse("admin:catalogue_productset_change", args=[self.reign.pk])):
                html = self.client.get(url).content.decode()
                with self.subTest(url=url):
                    self.assertIn('enctype="multipart/form-data"', html)
                    self.assertIn('name="banner_picture"', html)
                    self.assertIn("Only use a picture you have the right to use.", html)

    def test_a_changed_picture_shows_without_waiting(self):
        self.head()
        game = Game.objects.get(pk=self.pokemon.pk)
        game.banner_picture = png("new.png")
        game.save()
        self.assertRegex(self.head(), r'src="/media/banners/new[^"]*\.webp"')
        product_set = ProductSet.objects.get(pk=self.reign.pk)
        self.assertIn("banner_picture", ProductSet.PAGE_FIELDS)   # its page's date for the sitemap moves too
        self.assertIsNotNone(product_set.updated_at)


class GameBannerTests(BannerCase):
    """The owner, 9 Dec 2026, asked where game pictures are uploaded, and chose to show a game's picture on the game's
    own page too: the same banner its sets' pages open with. On 18 Dec 2026, of Flowing Fists' logo on the Pokemon
    page: "on the landing pages we just have the logo, and then when you get into the sets, that's when it should all
    look like the new set headers"."""

    def game_head(self):
        html = self.page(self.pokemon.get_absolute_url())
        start = html.index('<header class="cx-sethead')
        return html, html[start:html.index("</header>", start)]

    def test_a_games_page_opens_with_the_banner_its_sets_have(self):
        html, head = self.game_head()
        self.assertTrue(head.startswith('<header class="cx-sethead cx-sethead--game">'))
        self.assertIn(f'<p class="cx-sethead__title" aria-hidden="true">{self.pokemon.name}</p>', head)
        self.assertIn('<p class="cx-sethead__meta">', head)
        self.assertIn("in stock", head)
        self.assertNotIn("<img", head)
        # Its name there is not a heading: the page keeps its one heading, for search engines and screen readers.
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn('<h1 class="visually-hidden">', html)
        # Above the steps and the deals, as a set's page has it above its own.
        self.assertLess(html.index('<header class="cx-sethead'), html.index("cx-sets-title"))

    def test_the_games_picture_leads_its_own_page_where_a_sets_logo_sits(self):
        self.pokemon.banner_picture = png("pikachu.png", (120, 90))
        self.pokemon.save()
        _html, head = self.game_head()
        self.assertTrue(head.startswith('<header class="cx-sethead cx-sethead--game cx-sethead--logo">'))
        self.assertRegex(head, r'<img class="cx-sethead__logo" src="/media/banners/pikachu[^"]*\.webp" alt="" '
                               r'width="120" height="90" decoding="async">')
        self.assertEqual(head.count("<img"), 1)   # once, at the start: nothing at the end
        self.assertNotIn("cx-sethead__art", head)
        self.pokemon.banner_picture = ""
        self.pokemon.save()
        self.assertNotIn("<img", self.game_head()[1])

    def test_no_sets_logo_or_picture_on_the_games_page(self):
        self.reign.logo = png("delta.png", (300, 120))
        self.reign.logo_status = ProductSet.LogoStatus.READY
        self.reign.picture = png("reign.png", (64, 48))
        self.reign.banner_picture = png("sparks.png")
        self.reign.save()
        self.older.banner_picture = png("sparks.png")
        self.older.save()
        _html, head = self.game_head()
        for word in ("delta", "reign", "sparks", "/media/sets/", "/media/logos/", "cx-sethead__pic"):
            with self.subTest(word=word):
                self.assertNotIn(word, head)

    def test_with_no_picture_the_games_own_icon_leads(self):
        self.pokemon.icon_picture = png("pika-icon.png", (60, 60))
        self.pokemon.save()
        _html, head = self.game_head()
        self.assertRegex(head, r'<img class="cx-sethead__logo" src="/media/icons/pokemon[^"]*\.png" alt="" '
                               r'width="96" height="96" decoding="async">')
        # The game's Admin picture, when it has one, wins.
        self.pokemon.banner_picture = png("pikachu.png", (120, 90))
        self.pokemon.save()
        self.assertRegex(self.game_head()[1], r'src="/media/banners/pikachu')

    def test_a_games_logo_is_drawn_to_a_logos_height(self):
        css = static_text("css/site.css")
        self.assertIn(".cx-sethead--game.cx-sethead--logo { grid-template-columns: auto minmax(0, 1fr); }", css)
        self.assertIn(".cx-sethead--game .cx-sethead__logo { width: auto; height: var(--set-logo-height); "
                      "max-width: var(--set-logo-column); }", css)

    def test_admin_says_where_the_games_picture_shows(self):
        help_text = Game._meta.get_field("banner_picture").help_text
        self.assertIn("this game's page and each of its sets' page", help_text)


class GameRowTests(CompactCase):
    def setUp(self):
        self.addCleanup(cache.clear)
        super().setUp()

    def test_the_games_past_the_first_five_are_marked_to_wait_and_the_script_fits_more(self):
        games = feed.games_bar([self.pokemon] * (feed.DESK_BAR + 2))
        self.assertEqual([game["later"] for game in games], [False] * feed.DESK_BAR + [True, True])
        fit = static_text("js/games-fit.js")
        self.assertIn('if (style.display !== "grid" || more.open) return;', fit)
        self.assertIn("if ((row.clientWidth - gap * (items.length - 1)) / items.length >= widest) break;", fit)
        self.assertIn("more.hidden = take === waiting.length;", fit)
        self.assertIn("new ResizeObserver(fit).observe(row);", fit)
        self.assertNotIn("feed-games__more", static_text("js/feed.js"))

    def test_the_row_is_laid_out_before_the_page_is_drawn(self):
        """The owner, 9 Dec 2026: "really clunky changes between games ... it quickly goes to 5 buttons and then back
        to more". The fitting runs inline, straight after the row, so each page opens with the row as it stays; the
        buttons' widths are kept in the browser so a page fits from them before its fonts are in."""
        from catalogue.testing import make_game

        games = [self.pokemon] + [make_game(name=f"Game {n}", slug=f"game-{n}") for n in range(feed.DESK_BAR + 1)]
        with mock.patch("web.feed.games_with_products", return_value=games):
            html = self.page(self.pokemon.get_absolute_url())
        self.assertIn("data-later", html)
        row_end = html.index("</nav>", html.index('<nav class="feed-games"'))
        after = html[row_end:row_end + 200]
        self.assertRegex(after, r'^</nav>\s*<script nonce="[^"]+">')
        fit = static_text("js/games-fit.js")
        self.assertIn(fit[:80], html)
        self.assertNotIn("</", fit)                     # safe to inline
        self.assertIn("fit();   // now, before the first paint", fit)
        self.assertIn('var KEY = "ripraptor.gamesFit";', fit)
        self.assertIn("if (!widths) widths = kept() || measure();", fit)
        self.assertIn("document.fonts.ready.then(settle)", fit)


class DealsTests(CompactCase):
    def setUp(self):
        self.addCleanup(cache.clear)
        super().setUp()

    def test_the_strip_carries_more_deals_for_a_wide_screen_and_shows_ten_without_script(self):
        cards = compact.strip()
        self.assertTrue(cards)
        with mock.patch.object(compact.feed, "rail", return_value=cards * 30):
            html = self.page("/")
        strip = html[html.index('<ul class="cx-strip__row">'):html.index("</ul>", html.index('<ul class="cx-strip__row">'))]
        self.assertEqual(strip.count("<li"), compact.STRIP_MOST)
        self.assertEqual(strip.count("<li data-extra hidden>"), compact.STRIP_MOST - compact.STRIP)
        self.assertTrue(strip.startswith('<ul class="cx-strip__row">\n    <li><a class="cx-deal"'))
        script = static_text("js/feed.js")
        fill = script[script.index("// Today's best deals in a desktop grid (compact_strip.html)"):]
        self.assertIn("var rows = Math.min(2, Math.floor(cards.length / columns));", fill)
        self.assertIn("count = rows ? rows * columns : cards.length;", fill)
        self.assertIn("new ResizeObserver(fill).observe(row);", fill)
