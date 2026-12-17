"""Set logos kept on RipRaptor's own storage (catalogue/set_logos.py): the owner's brief of 17 Dec 2026, "Redesign
RipRaptor's set banners and set thumbnails into a consistent, automatically generated system". Every picture here is
drawn by the test; every address is made up and never asked."""

import io
import tempfile
import zipfile
from datetime import timedelta

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from . import set_logos
from .models import LogoCandidate, LogoSource, ProductSet
from .testing import make_game, make_set


def picture(size=(1200, 500), colour=(230, 40, 60, 255), margin=40, kind="PNG"):
    """A logo-like picture: a coloured round shape inside see-through edges, so its corners stay see-through."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", size, (0, 0, 0, 0))
    ImageDraw.Draw(image).ellipse((margin, margin, size[0] - margin - 1, size[1] - margin - 1), fill=colour)
    buffer = io.BytesIO()
    (image.convert("RGB") if kind == "JPEG" else image).save(buffer, format=kind)
    return buffer.getvalue()


def answer(data, status=200, etag='"a1"', modified=""):
    calls = []

    def fetch(url, etag_sent="", modified_sent=""):
        calls.append((url, etag_sent, modified_sent))
        return status, data, etag, modified

    fetch.calls = calls
    return fetch


class LogoCase(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        moved = override_settings(MEDIA_ROOT=folder.name)
        moved.enable()
        self.addCleanup(moved.disable)
        self.pokemon = make_game()
        self.heroes = make_set(self.pokemon, name="Ascended Heroes", slug="ascended-heroes", code="ASC")
        self.reign = make_set(self.pokemon, name="Delta Reign", slug="delta-reign", code="ME03")
        self.series = make_set(self.pokemon, name="Mega Evolution", slug="mega-evolution", code="MEG")
        set_logos.ensure_sources()
        self.url = "https://imgeucdn.gamespress.com/cdn/files/Pokemon/2026/01/ascended-heroes-logo.png"


class PictureTests(LogoCase):
    def test_a_logo_is_trimmed_made_600_wide_see_through_webp_and_small(self):
        from PIL import Image

        webp, width, height = set_logos.optimise(picture())
        image = Image.open(io.BytesIO(webp))
        self.assertEqual((image.format, image.mode), ("WEBP", "RGBA"))
        self.assertEqual((width, height), image.size)
        self.assertEqual(width, set_logos.LOGO_WIDTH)
        # Its see-through edges went, keeping its shape: 1120 by 420 drawn, so 600 by 225.
        self.assertEqual(height, 225)
        self.assertLessEqual(len(webp), set_logos.LOGO_MOST_BYTES)
        # A smaller logo keeps its size.
        self.assertEqual(set_logos.optimise(picture(size=(300, 120), margin=0))[1:], (300, 120))
        # A picture with no see-through part has none to keep, and stays as it looks.
        self.assertEqual(set_logos.optimise(picture(kind="JPEG"))[1], set_logos.LOGO_WIDTH)

    def test_what_is_not_a_logo_is_turned_away(self):
        for data, why in ((b"<html>not found</html>", "not a picture"), (picture(size=(40, 30), margin=0), "pixels")):
            with self.subTest(why=why), self.assertRaisesRegex(set_logos.NotALogo, why):
                set_logos.optimise(data)


class StoreTests(LogoCase):
    def test_a_kept_logo_keeps_its_original_and_replaces_the_one_before_only_once_saved(self):
        self.assertTrue(set_logos.store(self.heroes, picture(), source="Pokémon press site", url=self.url,
                                        permission="Allowed"))
        self.heroes.refresh_from_db()
        first = (self.heroes.logo.name, self.heroes.logo_original.name)
        self.assertTrue(first[0].endswith(".webp") and first[1].endswith(".png"))
        self.assertEqual((self.heroes.logo_status, self.heroes.logo_source, self.heroes.logo_permission),
                         (ProductSet.LogoStatus.READY, "Pokémon press site", "Allowed"))
        self.assertTrue(self.heroes.colours_found)   # its banner takes the logo's colours at once
        storage = self.heroes.logo.storage
        # A picture that fails changes nothing.
        with self.assertRaises(set_logos.NotALogo):
            set_logos.store(self.heroes, b"broken")
        self.heroes.refresh_from_db()
        self.assertEqual((self.heroes.logo.name, self.heroes.logo_original.name), first)
        # A new one replaces it, and the old files go.
        set_logos.store(self.heroes, picture(colour=(20, 90, 200, 255)))
        self.heroes.refresh_from_db()
        self.assertNotEqual(self.heroes.logo.name, first[0])
        self.assertFalse(storage.exists(first[0]) or storage.exists(first[1]))

    def test_a_locked_logo_and_the_owners_own_picture_are_never_changed(self):
        ProductSet.objects.filter(pk=self.heroes.pk).update(logo_locked=True)
        self.heroes.refresh_from_db()
        self.assertFalse(set_logos.store(self.heroes, picture()))
        self.assertFalse(self.heroes.logo)
        # The owner's picture always shows first, a kept logo after it.
        self.reign.picture = SimpleUploadedFile("own.png", picture(size=(300, 300)), content_type="image/png")
        self.reign.save()
        set_logos.store(self.reign, picture())
        self.reign.refresh_from_db()
        self.assertTrue(self.reign.shown_logo()["own"])
        ProductSet.objects.filter(pk=self.reign.pk).update(picture="")
        self.reign.refresh_from_db()
        self.assertFalse(self.reign.shown_logo()["own"])


class DownloadTests(LogoCase):
    def address(self, product_set=None, url=None):
        product_set = product_set or self.heroes
        ProductSet.objects.filter(pk=product_set.pk).update(logo_url=url or self.url,
                                                            logo_status=ProductSet.LogoStatus.WAITING)
        product_set.refresh_from_db()
        return product_set

    def test_an_approved_address_is_downloaded_once_a_pause_and_kept(self):
        heroes = self.address()
        fetch = answer(picture())
        self.assertEqual(set_logos.refresh(heroes, fetch=fetch), "kept")
        heroes.refresh_from_db()
        self.assertEqual((heroes.logo_status, heroes.logo_etag), (ProductSet.LogoStatus.READY, '"a1"'))
        self.assertIn("press site", heroes.logo_permission)
        # The source is asked no more than once a pause.
        reign = self.address(self.reign, url=self.url.replace("ascended-heroes", "delta-reign"))
        self.assertEqual(set_logos.refresh(reign, fetch=fetch), "later")
        LogoSource.objects.update(next_request_at=None)
        # Asked again with its ETag: unchanged is not written again.
        self.assertEqual(set_logos.refresh(heroes, fetch=answer(b"", status=304)), "same")
        LogoSource.objects.update(next_request_at=None)
        self.assertEqual(set_logos.refresh(heroes, fetch=answer(picture())), "same")

    def test_an_address_off_every_approved_source_is_never_asked(self):
        for url in ("https://images.example/logo.png", "http://imgeucdn.gamespress.com/logo.png"):
            heroes = self.address(url=url)
            fetch = answer(picture())
            self.assertEqual(set_logos.refresh(heroes, fetch=fetch), "refused", url)
            self.assertEqual(fetch.calls, [])
        heroes.refresh_from_db()
        self.assertEqual(heroes.logo_status, ProductSet.LogoStatus.REFUSED)
        # A source switched off approves nothing; one for another game approves nothing for this one.
        LogoSource.objects.update(enabled=False)
        self.assertIsNone(set_logos.source_for(self.url, self.pokemon))
        LogoSource.objects.update(enabled=True, game=make_game(name="Lorcana", slug="lorcana"))
        self.assertIsNone(set_logos.source_for(self.url, self.pokemon))

    def test_a_failed_download_keeps_the_last_good_logo_and_waits_longer_each_time(self):
        heroes = self.address()
        set_logos.refresh(heroes, fetch=answer(picture()))
        heroes.refresh_from_db()
        kept = heroes.logo.name
        now = timezone.now()

        def broken(url, etag="", modified=""):
            raise OSError("HTTP 404")

        for tries, wait in ((1, timedelta(hours=1)), (2, timedelta(hours=6))):
            LogoSource.objects.update(next_request_at=None)
            self.assertEqual(set_logos.refresh(heroes, now=now, fetch=broken), "failed")
            heroes.refresh_from_db()
            self.assertEqual((heroes.logo.name, heroes.logo_failures, heroes.logo_next_try_at - now),
                             (kept, tries, wait))
        self.assertEqual((heroes.logo_status, heroes.logo_error), (ProductSet.LogoStatus.FAILED, "HTTP 404"))
        self.assertEqual(heroes.shown_logo()["url"], heroes.logo.url)   # still shown

    def test_the_night_asks_only_what_is_due_and_never_a_locked_set(self):
        heroes = self.address()
        self.address(self.reign, url=self.url.replace("ascended-heroes", "delta-reign"))
        ProductSet.objects.filter(pk=self.reign.pk).update(logo_locked=True)
        self.assertEqual([one.pk for one in set_logos.due()], [heroes.pk])
        clock = [timezone.now()]

        def now():
            clock[0] += timedelta(seconds=11)
            return clock[0]

        counts = set_logos.refresh_due(fetch=answer(picture()), clock=now, sleep=lambda seconds: None)
        self.assertEqual((counts["kept"], counts["left"]), (1, 0))
        self.assertEqual(list(set_logos.due()), [])   # kept: next asked in a week
        self.assertEqual([one.pk for one in set_logos.due(timezone.now() + timedelta(days=8))], [heroes.pk])

    def test_the_command_adds_the_sources_and_runs(self):
        LogoSource.objects.all().delete()
        out = io.StringIO()
        call_command("refresh_set_logos", stdout=out)
        self.assertIn("Set logos: 0 kept", out.getvalue())
        self.assertTrue(LogoSource.objects.filter(name="Pokémon press site", game=self.pokemon).exists())


class MatchTests(LogoCase):
    def test_a_files_name_finds_its_one_set(self):
        for name, expected in (("Mega_Evolution_Ascended_Heroes_Logo.png", self.heroes),
                               ("Pokemon-TCG-Ascended-Heroes-logo-2000x800.png", self.heroes),
                               ("Delta Reign Logo FINAL v2.png", self.reign),
                               ("ME03.png", self.reign)):
            with self.subTest(name=name):
                self.assertEqual(set_logos.match(name, self.pokemon)[0], expected)
        # A set named with its series and a dash: its own words end it.
        flare = make_set(self.pokemon, name="Mega Evolution—Phantasmal Flames", slug="phantasmal-flames", code="PFL")
        for name, expected in (("Phantasmal_Flames_Logo.png", flare), ("Mega Evolution Phantasmal Flames.png", flare)):
            with self.subTest(name=name):
                self.assertEqual(set_logos.match(name, self.pokemon)[0], expected)

    def test_a_number_that_names_a_set_counts(self):
        one51 = make_set(self.pokemon, name="151", slug="151", code="MEW")
        self.assertEqual(set_logos.match("Pokemon_151_Logo_2023.png", self.pokemon)[0], one51)

    def test_japanese_and_english_never_match_each_other_and_doubt_waits(self):
        japanese = make_set(self.pokemon, name="MEGA Dream ex (Japanese)", slug="mega-dream-ex-japanese", code="M2a")
        make_set(self.pokemon, name="MEGA Dream ex", slug="mega-dream-ex", code="MDX")
        self.assertEqual(set_logos.match("MEGA_Dream_ex_Japanese_logo.png", self.pokemon)[0], japanese)
        self.assertNotEqual(set_logos.match("MEGA_Dream_ex_logo.png", self.pokemon)[0], japanese)
        self.assertIsNone(set_logos.match("Ascended_Heroes_JP_logo.png", self.pokemon)[0])
        # Two sets a name could be: neither is chosen, both are offered.
        make_set(self.pokemon, name="Rising Heroes", slug="rising-heroes", code="RHE")
        chosen, possible = set_logos.match("Heroes_logo.png", self.pokemon)
        self.assertIsNone(chosen)
        self.assertEqual({one.name for one in possible}, {"Ascended Heroes", "Rising Heroes"})


class PackTests(LogoCase):
    def pack(self, files):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        buffer.seek(0)
        return buffer

    def test_a_logo_pack_places_sure_files_and_keeps_the_rest_to_check(self):
        ProductSet.objects.filter(pk=self.reign.pk).update(logo_locked=True)
        pack = self.pack({
            "logos/Mega_Evolution_Ascended_Heroes_Logo.png": picture(),
            "logos/Delta_Reign_Logo.png": picture(),
            "logos/Surprise_Box_Logo.png": picture(),
            "logos/readme.txt": b"press use",
            "__MACOSX/._Delta_Reign_Logo.png": b"x",
            "logos/Broken_Logo.png": b"not a picture",
        })
        result = set_logos.import_pack(pack, self.pokemon, permission="Press kit")
        self.assertEqual((result["kept"], result["check"], result["locked"], result["skipped"]), (1, 1, 1, 2))
        self.assertEqual(len(result["problems"]), 1)
        self.heroes.refresh_from_db()
        self.assertEqual((bool(self.heroes.logo), self.heroes.logo_source), (True, set_logos.PACK))
        self.reign.refresh_from_db()
        self.assertFalse(self.reign.logo)   # locked
        candidate = LogoCandidate.objects.get()
        self.assertEqual((candidate.file_name, candidate.product_set, candidate.status),
                         ("Surprise_Box_Logo.png", None, LogoCandidate.Status.WAITING))
        # The owner chooses its set and uses it.
        surprise = make_set(self.pokemon, name="Surprise Box", slug="surprise-box", code="SBX")
        candidate.product_set = surprise
        candidate.save()
        self.assertEqual(set_logos.apply_candidate(candidate), "kept")
        surprise.refresh_from_db()
        self.assertTrue(surprise.logo)
        self.assertEqual(LogoCandidate.objects.get().status, LogoCandidate.Status.APPLIED)

    def test_a_file_that_is_not_a_zip_or_is_too_big_is_turned_away(self):
        with self.assertRaisesRegex(set_logos.NotALogo, "not a zip"):
            set_logos.import_pack(io.BytesIO(b"plain"), self.pokemon)
        with self.settings(), self.assertRaisesRegex(set_logos.NotALogo, "files"):
            from unittest import mock

            with mock.patch.object(set_logos, "PACK_MOST_FILES", 1):
                set_logos.import_pack(self.pack({"a.png": picture(), "b.png": picture()}), self.pokemon)


class OrdinalTests(LogoCase):
    """The owner, 17 Dec 2026: "Sort out the big Th on 30th looks crap"."""

    def test_names_are_saved_with_small_letters_after_a_number_and_keep_their_address(self):
        from .models import Product

        celebration = make_set(self.pokemon, name="30Th Celebration", slug="30th-celebration-450", code="CEL")
        self.assertEqual(ProductSet.objects.get(pk=celebration.pk).name, "30th Celebration")
        product = Product.objects.create(game=self.pokemon, product_set=celebration, slug="30th-celebration-etb",
                                         name="30Th Celebration Elite Trainer Box", product_type="elite_trainer_box")
        self.assertEqual((product.name, product.slug), ("30th Celebration Elite Trainer Box", "30th-celebration-etb"))
        # Left as they are: a number alone, words that start with the letters, and codes inside a word.
        for name in ("151", "Thunder Thorns 30", "Mega 3RD Anniversary"):
            celebration.name = name
            celebration.save()
        self.assertEqual(ProductSet.objects.get(pk=celebration.pk).name, "Mega 3rd Anniversary")
        from .models import small_ordinals

        self.assertEqual([small_ordinals(name) for name in ("151", "Thunder Thorns 30", "OP12ST01", "25TH Anniversary")],
                         ["151", "Thunder Thorns 30", "OP12ST01", "25th Anniversary"])
