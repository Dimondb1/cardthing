"""The smaller copies of the logo and the gift pictures (make_sized_pictures). The owner's PageSpeed brief, 21 Dec 2026:
every page loaded the 1,200px logo to draw it about 126px wide, and the gift tiles their 256px pictures to draw 38px."""

import re
from pathlib import Path

from django.conf import settings
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from web.gifts import GIFTS, SIZED_WIDTHS, sized_art
from web.management.commands.make_sized_pictures import LOGO_WIDTHS, logo_name

IMG = Path(settings.BASE_DIR) / "web" / "static" / "img"


def close_to(test, copy_path, original_path):
    """``copy_path`` is ``original_path`` scaled down: the same size it would be now, and within a few levels of it on
    average, so a changed original without new copies fails here."""
    from PIL import Image, ImageChops, ImageStat

    with Image.open(original_path) as original, Image.open(copy_path) as copy:
        copy = copy.convert("RGBA")
        width = copy.width
        expected = original.convert("RGBA").resize((width, round(original.height * width / original.width)), Image.LANCZOS)
        test.assertEqual(copy.size, expected.size)
        difference = ImageStat.Stat(ImageChops.difference(copy, expected)).mean
        test.assertLess(max(difference), 6, f"{copy_path.name}: run make_sized_pictures")


class SizedPictureTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_the_logo_and_gift_copies_are_there_and_up_to_date(self):
        for width in LOGO_WIDTHS:
            with self.subTest(logo=width):
                close_to(self, IMG / logo_name(width), IMG / "logo.png")
        arts = {gift.art for gift in GIFTS} | {"idea-ready-to-wrap.png"}
        for art in sorted(arts):
            for width in SIZED_WIDTHS:
                with self.subTest(art=art, width=width):
                    path = Path(finders.find(sized_art(art, width)))
                    close_to(self, path, IMG / "gifts" / art)
                    self.assertLess(path.stat().st_size, (IMG / "gifts" / art).stat().st_size)
        self.assertLess(max((IMG / logo_name(width)).stat().st_size for width in LOGO_WIDTHS[:2]), 10_000)

    def test_every_page_offers_the_logo_at_the_size_it_is_drawn(self):
        html = self.client.get(reverse("web:about")).content.decode()
        source = re.search(r'<picture><source srcset="([^"]+)" sizes="([^"]+)" type="image/webp">', html)
        self.assertIsNotNone(source)
        offered = [part.strip().rsplit(" ", 1) for part in source.group(1).split(",")]
        self.assertEqual([width for _path, width in offered], ["170w", "340w", "540w", "1200w"])
        self.assertTrue(offered[0][0].endswith("logo-170.webp") and offered[-1][0].endswith("logo.webp"))
        self.assertEqual(source.group(2), "(min-width: 48rem) 7.9rem, 10.4rem")   # 2rem and 2.625rem tall, x 3.95
        self.assertIn('alt="ripraptor" width="1200" height="304"', html)          # the page keeps its room
