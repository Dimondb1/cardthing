"""A set's banner in the colours of its own artwork (catalogue/set_colours.py). The owner, 9 Dec 2026, of White Flare's
page: "when you are on the collection could the gradient bar take colour accents from the design of the collection in
this case black and pink". He chose colours read from the picture, for sets only."""

import io
import re
import urllib.error
from io import StringIO
from pathlib import Path

from django.contrib.staticfiles import finders
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import SimpleTestCase
from PIL import Image

from catalogue import set_colours
from catalogue.models import ProductSet

from .tests_set_banner import BannerCase

PINK, BLACK, BLUE, GOLD, WHITE = (230, 60, 150), (15, 15, 18), (30, 90, 220), (240, 190, 20), (255, 255, 255)


def drawn(*parts, size=(100, 100), ground=WHITE + (255,), fmt="PNG"):
    """A picture on ``ground`` with each (colour, box) of ``parts`` painted on, as bytes."""
    image = Image.new("RGBA", size, ground)
    for colour, box in parts:
        image.paste(colour + (255,), box)
    out = io.BytesIO()
    (image.convert("RGB") if fmt == "JPEG" else image).save(out, format=fmt)
    return out.getvalue()


def upload(data, name="art.png"):
    return SimpleUploadedFile(name, data, content_type="image/png")


class ColoursOfTests(SimpleTestCase):
    def test_white_flare_black_and_pink_on_a_shops_white(self):
        # A white box with a pink band and black type, on the white a shop's photo stands on.
        data = drawn((PINK, (10, 10, 90, 45)), (BLACK, (10, 55, 90, 80)), fmt="JPEG")
        self.assertEqual(set_colours.colours_of(data), ["pink", "black"])

    def test_one_colour_alone_and_two_colours_together(self):
        self.assertEqual(set_colours.colours_of(drawn((BLUE, (0, 0, 100, 100)))), ["blue"])
        self.assertEqual(set_colours.colours_of(drawn((BLUE, (0, 0, 100, 55)), (GOLD, (0, 55, 100, 100)))),
                         ["blue", "gold"])
        # A small touch of a second colour is not a second colour.
        self.assertEqual(set_colours.colours_of(drawn((BLUE, (0, 0, 100, 85)), (GOLD, (0, 85, 100, 100)))),
                         ["blue"])

    def test_a_white_or_grey_picture_has_none_and_black_alone_is_black(self):
        self.assertEqual(set_colours.colours_of(drawn()), [])
        self.assertEqual(set_colours.colours_of(drawn((
            (140, 140, 145), (0, 0, 100, 100)))), [])
        self.assertEqual(set_colours.colours_of(drawn((BLACK, (20, 20, 80, 80)))), ["black"])

    def test_see_through_edges_are_left_out(self):
        data = drawn((PINK, (40, 40, 60, 60)), ground=(0, 0, 0, 0))
        self.assertEqual(set_colours.colours_of(data), ["pink"])

    def test_a_file_that_is_not_a_picture_raises(self):
        with self.assertRaises(OSError):
            set_colours.colours_of(b"<html>not a picture</html>")

    def test_the_owners_words_are_read_and_checked(self):
        self.assertEqual(set_colours.parse("Pink, black"), ["pink", "black"])
        self.assertEqual(set_colours.parse("pink pink blue gold"), ["pink", "blue"])
        self.assertEqual(set_colours.parse(""), [])
        set_colours.validate_banner_colours("pink black")
        for wrong in ("magenta", "red blue gold"):
            with self.subTest(wrong=wrong), self.assertRaises(ValidationError):
                set_colours.validate_banner_colours(wrong)


def tokens():
    return Path(finders.find("css/tokens.css")).read_text(encoding="utf-8")


def luminance(colour):
    channels = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    channels = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(one, two):
    light, dark = sorted((luminance(one), luminance(two)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


class PaletteTests(SimpleTestCase):
    def test_every_colour_keeps_the_banners_grey_words_readable_light_and_dark(self):
        text = tokens()
        muted = re.search(r"--color-ink-muted: light-dark\((#\w{6}), (#\w{6})\);", text).groups()
        for name in set_colours.PALETTE:
            with self.subTest(colour=name):
                light, dark = re.search(rf"--set-banner-{name}: light-dark\((#\w{{6}}), (#\w{{6}})\);", text).groups()
                self.assertIn(f"--set-banner-{name}: {light};", text)   # the light value for browsers without dark
                self.assertGreaterEqual(contrast(muted[0], light), 4.5)
                self.assertGreaterEqual(contrast(muted[1], dark), 4.5)

    def test_each_colour_has_its_classes(self):
        css = Path(finders.find("css/site.css")).read_text(encoding="utf-8")
        for name in set_colours.PALETTE:
            with self.subTest(colour=name):
                self.assertIn(f".cx-sethead--{name} {{ --set-banner-to: var(--set-banner-{name}); }}", css)
                self.assertIn(f".cx-sethead--mid-{name} {{ --set-banner-mid: var(--set-banner-{name}); }}", css)
        self.assertIn("var(--set-banner-mid, var(--set-banner-to)) var(--set-banner-mid-at), var(--set-banner-to)); }",
                      css)


class SetPageColoursTests(BannerCase):
    def header(self, product_set=None):
        html = self.page((product_set or self.reign).get_absolute_url())
        return re.search(r'<header class="(cx-sethead[^"]*)">', html).group(1)

    def test_no_colours_keeps_the_orange_and_found_ones_colour_the_banner(self):
        self.assertEqual(self.header(), "cx-sethead")
        ProductSet.objects.filter(pk=self.reign.pk).update(colours_found="pink black")
        self.assertEqual(self.header(), "cx-sethead cx-sethead--pink cx-sethead--two cx-sethead--mid-black")
        ProductSet.objects.filter(pk=self.reign.pk).update(colours_found="blue")
        self.assertEqual(self.header(), "cx-sethead cx-sethead--blue")

    def test_the_owners_choice_wins_and_the_games_page_keeps_its_orange(self):
        ProductSet.objects.filter(pk=self.reign.pk).update(colours_found="pink black", banner_colours="gold")
        self.assertEqual(self.header(), "cx-sethead cx-sethead--gold")
        game = self.page(self.pokemon.get_absolute_url())
        self.assertIn('<header class="cx-sethead cx-sethead--game">', game)

    def test_a_new_picture_in_admin_colours_the_banner_at_once(self):
        self.reign.picture = upload(drawn((PINK, (10, 10, 90, 45)), (BLACK, (10, 55, 90, 80))))
        self.reign.save()
        product_set = ProductSet.objects.get(pk=self.reign.pk)
        self.assertEqual(product_set.colours_found, "pink black")
        self.assertEqual(product_set.colours_from, product_set.picture.name)


class RefreshTests(BannerCase):
    def rows(self):
        return [(ProductSet.objects.get(pk=self.reign.pk), self.box)]

    def test_a_shops_picture_is_read_small_once_and_again_only_when_it_changes(self):
        self.box.image_url = "https://cdn.shopify.com/s/files/1/box.jpg?v=1"
        self.box.save()
        asked = []

        def fetch(url):
            asked.append(url)
            return drawn((BLUE, (0, 0, 100, 100)))

        done = set_colours.refresh(self.rows(), fetch=fetch)
        self.assertEqual((done["read"], done["coloured"]), (1, 1))
        self.assertEqual(asked, ["https://cdn.shopify.com/s/files/1/box.jpg?v=1&width=200"])
        self.assertEqual(ProductSet.objects.get(pk=self.reign.pk).colours(), ["blue"])
        set_colours.refresh(self.rows(), fetch=fetch)
        self.assertEqual(len(asked), 1)
        self.box.image_url = "https://cdn.shopify.com/s/files/1/new.jpg"
        self.box.save()
        set_colours.refresh(self.rows(), fetch=fetch)
        self.assertEqual(len(asked), 2)

    def test_a_shop_that_does_not_answer_is_asked_again_and_a_bad_file_is_not(self):
        self.box.image_url = "https://cdn.example/box.jpg"
        self.box.save()

        def down(url):
            raise urllib.error.URLError("timed out")

        done = set_colours.refresh(self.rows(), fetch=down)
        self.assertEqual(done["failed"], 1)
        self.assertEqual(ProductSet.objects.get(pk=self.reign.pk).colours_from, "")
        done = set_colours.refresh(self.rows(), fetch=lambda url: b"<html></html>")
        product_set = ProductSet.objects.get(pk=self.reign.pk)
        self.assertEqual((product_set.colours_from, product_set.colours_found), ("https://cdn.example/box.jpg", ""))

    def test_without_shop_reads_only_the_owners_own_pictures_are_read(self):
        self.box.image_url = "https://cdn.example/box.jpg"
        self.box.save()
        done = set_colours.refresh(self.rows(), fetch=None)
        self.assertEqual(done["read"], 0)

    def test_the_hourly_tidy_reads_a_sets_own_picture(self):
        self.reign.picture = upload(drawn((GOLD, (0, 0, 100, 100))))
        self.reign.save()
        ProductSet.objects.filter(pk=self.reign.pk).update(colours_found="", colours_from="")
        out = StringIO()
        call_command("tidy_all", stdout=out)
        self.assertEqual(ProductSet.objects.get(pk=self.reign.pk).colours(), ["gold"])
        self.assertIn("sets' pictures read for their banner colours", out.getvalue())
        # Taken away, with no product picture to read in its place, the set's colours go with it at the next hour.
        ProductSet.objects.filter(pk=self.reign.pk).update(picture="")
        self.reign.products.update(image_url="")
        call_command("tidy_all", stdout=StringIO())
        self.assertEqual(ProductSet.objects.get(pk=self.reign.pk).colours(), [])
