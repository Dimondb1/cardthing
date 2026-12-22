"""The owner's own pictures (catalogue/uploads.py). The owner, 9 Dec 2026: "Could the game icons be replaced with the
png upload, if we tick a box, it would have to make them smaller and uniform in size or keep the option to upload an
icon file also can we override set or collection images with our own uploads too?" And, of a game's picture lying over
its name on a phone: "Logo still in front and massive"."""

import io
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from catalogue import uploads
from catalogue.models import Game, ProductSet

from .tests_set_banner import BannerCase, png


def picture(name="picture.png", size=(300, 100), box=(100, 25, 200, 75), ground=(0, 0, 0, 0), fmt="PNG"):
    """A picture of a red box on ``ground`` (see-through by default)."""
    image = Image.new("RGBA", size, ground)
    image.paste((220, 30, 30, 255), box)
    out = io.BytesIO()
    (image.convert("RGB") if fmt == "JPEG" else image).save(out, format=fmt)
    return SimpleUploadedFile(name, out.getvalue(), content_type=f"image/{fmt.lower()}")


def stored(field):
    field.open("rb")
    try:
        return Image.open(io.BytesIO(field.read()))
    finally:
        field.close()


def css():
    return Path(finders.find("css/site.css")).read_text(encoding="utf-8")


class IconPictureTests(BannerCase):
    def bar(self):
        html = self.page(self.reign.get_absolute_url())
        start = html.index('<nav class="feed-games"')
        return html[start:html.index("</nav>", start)]

    def test_an_uploaded_icon_is_trimmed_and_made_the_same_small_square(self):
        self.pokemon.icon_picture = picture("logo.png")
        self.pokemon.save()
        icon = stored(Game.objects.get(pk=self.pokemon.pk).icon_picture)
        self.assertEqual((icon.format, icon.size), ("PNG", (uploads.ICON_SIDE, uploads.ICON_SIDE)))
        # The empty edges went, so the box is as wide as the square and centred in its height.
        self.assertEqual(icon.getchannel("A").getbbox(), (0, 24, 96, 72))

    def test_a_picture_without_see_through_edges_loses_its_plain_background(self):
        self.pokemon.icon_picture = picture("logo.jpg", ground=(255, 255, 255, 255), fmt="JPEG")
        self.pokemon.save()
        icon = stored(Game.objects.get(pk=self.pokemon.pk).icon_picture)
        self.assertEqual(icon.size, (96, 96))
        left, top, right, bottom = icon.convert("RGBA").getchannel("A").getbbox()
        self.assertEqual((left, right), (0, 96))   # the white around the box was trimmed

    def test_the_games_bar_shows_the_icon_in_place_of_the_line_drawing(self):
        self.assertIn('<use href="#rr-game-pokemon"/>', self.bar())
        self.pokemon.icon_picture = picture("logo.png")
        self.pokemon.save()
        bar = self.bar()
        self.assertRegex(bar, r'<img class="feed-ic feed-ic--picture" src="/media/icons/pokemon[^"]*\.png" alt="" '
                              r'width="96" height="96" decoding="async">')
        self.assertNotIn('<use href="#rr-game-pokemon"/>', bar)
        self.assertIn(".feed-ic--picture { object-fit: contain; }", css())

    def test_the_tick_box_uses_the_banner_picture_and_an_uploaded_icon_wins(self):
        self.pokemon.banner_picture = png("pikachu.png", (120, 90))
        self.pokemon.save()
        game = Game.objects.get(pk=self.pokemon.pk)
        self.assertTrue(game.banner_icon)                  # made ready for the box
        self.assertEqual(game.icon_url(), "")              # but not used until it is ticked
        self.assertIn('<use href="#rr-game-pokemon"/>', self.bar())
        game.icon_from_banner = True
        game.save()
        self.assertRegex(self.bar(), r'src="/media/icons/pokemon-banner[^"]*\.png"')
        game.icon_picture = picture("logo.png")
        game.save()
        self.assertRegex(self.bar(), r'src="/media/icons/pokemon(?!-banner)[^"]*\.png"')

    def test_ticking_the_box_for_a_banner_uploaded_before_makes_its_icon_then(self):
        self.pokemon.banner_picture = png("pikachu.png", (120, 90))
        self.pokemon.save()
        Game.objects.filter(pk=self.pokemon.pk).update(banner_icon="")   # as a banner saved before icons were made
        game = Game.objects.get(pk=self.pokemon.pk)
        game.icon_from_banner = True
        game.save()
        self.assertTrue(Game.objects.get(pk=game.pk).icon_url())

    def test_admin_offers_the_icon_and_the_tick_box(self):
        owner = get_user_model().objects.create_superuser("owner", "owner@example.com", "pw")
        self.client.force_login(owner)
        form = self.client.get(f"/admin/catalogue/game/{self.pokemon.pk}/change/").content.decode()
        self.assertIn('name="icon_picture"', form)
        self.assertIn('name="icon_from_banner"', form)
        self.assertIn("made a small square, the same size as every other game", form)


class SetPictureTests(BannerCase):
    def test_a_sets_own_picture_is_made_smaller_and_shown_in_place_of_the_shop_photo(self):
        self.reign.picture = picture("reign.png", size=(1600, 1200), box=(200, 200, 1400, 1000))
        self.reign.save()
        product_set = ProductSet.objects.get(pk=self.reign.pk)
        saved = stored(product_set.picture)
        self.assertEqual((saved.format, saved.size), ("WEBP", (640, 480)))
        self.assertEqual((product_set.picture_width, product_set.picture_height), (640, 480))
        self.assertIn("picture", ProductSet.PAGE_FIELDS)   # its page's date for the sitemap moves too
        own = (r'<span class="product-image product-image--{size}"><img src="/media/sets/delta-reign[^"]*\.webp" '
               r'alt="Mega Evolution—Delta Reign" loading="lazy" decoding="async" width="640" height="480"></span>')
        # The top of the set's page, and its tile in the row of sets on a desktop screen.
        html = self.page(self.reign.get_absolute_url())
        # Since 17 Dec 2026 (the owner's brief) the set's own artwork opens its banner like a logo, with no well.
        self.assertRegex(self.head(), r'<img class="cx-sethead__logo" src="/media/sets/delta-reign[^"]*\.webp" '
                                      r'alt="Mega Evolution—Delta Reign" width="640" height="480"')
        row = html[html.index('class="cx-setrow'):]
        self.assertRegex(row, own.format(size="tile"))
        # The game's page: its list of sets shows it; its banner never does (the owner, 18 Dec 2026: "on the landing
        # pages we just have the logo").
        game = self.page(self.pokemon.get_absolute_url())
        self.assertRegex(game, own.format(size="set_grid"))
        head = game[game.index('<header class="cx-sethead'):]
        self.assertNotIn("/media/sets/", head[:head.index("</header>")])
        # A set without one keeps its product's photo.
        self.assertNotRegex(self.head(self.older), r"/media/sets/")

    def test_admin_offers_the_sets_own_picture(self):
        owner = get_user_model().objects.create_superuser("owner", "owner@example.com", "pw")
        self.client.force_login(owner)
        form = self.client.get(f"/admin/catalogue/productset/{self.reign.pk}/change/").content.decode()
        self.assertIn('name="picture"', form)
        self.assertIn("shown in place of a shop", form)


class BannerFitsAPhoneTests(BannerCase):
    def test_the_picture_gives_way_to_the_name(self):
        sheet = css()
        # The picture's column is only as wide as the picture shows, never its full natural width: a wide logo's
        # column took the room and broke "Yu-Gi-Oh!" into three lines (the owner, 9 Dec 2026: "That looks awful").
        self.assertIn(".cx-sethead { display: grid; grid-template-columns: var(--cx-sethead-pic) minmax(min-content, "
                      "1fr); grid-auto-flow: column; grid-auto-columns: fit-content(var(--set-banner-art-phone-most));",
                      sheet)
        self.assertIn("  .cx-sethead { grid-auto-columns: fit-content(var(--set-banner-art-most)); ", sheet)
        self.assertIn(".cx-sethead__art { display: block; width: auto; height: var(--set-banner-art); "
                      "max-width: min(100%, var(--set-banner-art-phone-most)); object-fit: contain; }", sheet)
        tokens = Path(finders.find("css/tokens.css")).read_text(encoding="utf-8")
        self.assertIn("--set-banner-art: 3rem;", tokens)
        self.assertIn("--set-banner-art-phone-most: 5rem;", tokens)


class BannerSizeTests(BannerCase):
    """The owner, 22 Dec 2026, of the games' logos: "they are loading slowly". A banner picture was kept as uploaded,
    up to 2 MB, and drawn at most 240 pixels wide."""

    def test_a_games_banner_is_kept_the_size_it_is_drawn(self):
        self.pokemon.banner_picture = picture("logo.png", size=(2400, 900), box=(200, 100, 2200, 800))
        self.pokemon.save()
        game = Game.objects.get(pk=self.pokemon.pk)
        kept = stored(game.banner_picture)
        self.assertEqual((kept.format, kept.size), ("WEBP", (720, 270)))
        self.assertEqual((game.banner_width, game.banner_height), (720, 270))
        self.assertEqual(kept.convert("RGBA").getpixel((2, 2))[3], 0)      # still see-through
        self.assertTrue(game.banner_icon)                                  # and its icon is still made from it
        self.assertRegex(game.banner()["url"], r"^/media/banners/logo[^/]*\.webp$")

    def test_a_sets_banner_is_kept_the_size_it_is_drawn(self):
        self.reign.banner_picture = picture("art.png", size=(1500, 3000), box=(100, 100, 1400, 2900))
        self.reign.save()
        found = ProductSet.objects.get(pk=self.reign.pk)
        self.assertEqual((stored(found.banner_picture).format, found.banner_width, found.banner_height),
                         ("WEBP", 360, 720))
        self.assertIn(f'src="{found.banner_picture.url}"', self.head(found))
        self.assertIn('width="360" height="720"', self.head(found))

    def test_a_small_picture_is_not_made_bigger(self):
        self.pokemon.banner_picture = png("small.png", (120, 90))
        self.pokemon.save()
        game = Game.objects.get(pk=self.pokemon.pk)
        self.assertEqual((game.banner_width, game.banner_height), (120, 90))

    def test_saving_again_leaves_the_picture_alone(self):
        self.pokemon.banner_picture = picture("logo.png", size=(2400, 900), box=(200, 100, 2200, 800))
        self.pokemon.save()
        game = Game.objects.get(pk=self.pokemon.pk)
        name = game.banner_picture.name
        game.name = "Pokemon TCG"
        game.save()
        self.assertEqual(Game.objects.get(pk=game.pk).banner_picture.name, name)


class ShrinkBannersTests(BannerCase):
    """Banner pictures uploaded before 22 Dec 2026 are made small once, by the update."""

    def old_banner(self, row, size=(2400, 900)):
        """A banner as it was stored before: the upload itself, whatever its size."""
        from django.core.files.base import ContentFile

        upload = picture("old.png", size=size, box=(200, 100, size[0] - 200, size[1] - 100))
        row.banner_picture.save("old.png", ContentFile(upload.read()), save=False)
        type(row).objects.filter(pk=row.pk).update(banner_picture=row.banner_picture.name, banner_width=size[0],
                                                   banner_height=size[1])
        return type(row).objects.get(pk=row.pk)

    def run_it(self):
        from django.core.management import call_command

        out = io.StringIO()
        call_command("shrink_banners", stdout=out, stderr=out)
        return out.getvalue()

    def test_old_banners_are_made_small_and_their_pages_name_the_new_file(self):
        game = self.old_banner(self.pokemon)
        product_set = self.old_banner(self.reign, size=(900, 1800))
        old_file = Path(game.banner_picture.path)
        self.assertIn("Banner pictures made smaller: 2", self.run_it())
        game, product_set = Game.objects.get(pk=game.pk), ProductSet.objects.get(pk=product_set.pk)
        self.assertEqual((stored(game.banner_picture).format, game.banner_width, game.banner_height), ("WEBP", 720, 270))
        self.assertEqual((product_set.banner_width, product_set.banner_height), (360, 720))
        self.assertLess(game.banner_picture.size, old_file.stat().st_size)
        self.assertTrue(old_file.exists())            # a kept page may still name it
        self.assertIn(f'src="{product_set.banner_picture.url}"', self.head(product_set))

    def test_running_it_again_changes_nothing(self):
        self.old_banner(self.pokemon)
        self.run_it()
        name = Game.objects.get(pk=self.pokemon.pk).banner_picture.name
        self.assertIn("Banner pictures made smaller: 0", self.run_it())
        self.assertEqual(Game.objects.get(pk=self.pokemon.pk).banner_picture.name, name)

    def test_a_banner_whose_file_is_missing_is_left_and_the_rest_are_done(self):
        game = self.old_banner(self.pokemon)
        self.old_banner(self.reign)
        Path(game.banner_picture.path).unlink()
        said = self.run_it()
        self.assertIn("left as it is", said)
        self.assertIn("Banner pictures made smaller: 1", said)
        self.assertEqual(Game.objects.get(pk=game.pk).banner_picture.name, game.banner_picture.name)
