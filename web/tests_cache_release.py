"""Each update's cache entries in a folder of their own (ripraptor/caching.py), so an update can build the new
version's lists and pages before the site switches to it. The owner's server log, 21 Dec 2026: each update emptied
the cache after the restart, and for twenty minutes pages took over a second with the site's address check waiting 30
seconds ("it feels like it runs like shit")."""

import os
import tempfile
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, override_settings

from ripraptor import caching
from ripraptor.filecache import SharedFileCache


class ReleaseTests(SimpleTestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name)

    def cache_of(self, name=""):
        found = caching.shared_caches(self.folder, name)["default"]
        return SharedFileCache(found["LOCATION"], {"OPTIONS": found["OPTIONS"]})

    def test_the_release_is_the_updates_own_else_the_one_named_in_the_folder_else_none(self):
        self.assertEqual(caching.release({}, self.folder), "")
        caching.use_release(self.folder, "20261221-141500")
        self.assertEqual((self.folder / caching.RELEASE_FILE).read_text(), "20261221-141500\n")
        self.assertEqual(caching.release({}, self.folder), "20261221-141500")
        self.assertEqual(caching.release({"RIPRAPTOR_CACHE_RELEASE": " 20261221-160000 "}, self.folder),
                         "20261221-160000")
        self.assertEqual(caching.release({"RIPRAPTOR_CACHE_RELEASE": ""}, self.folder), "20261221-141500")
        self.assertEqual(list(self.folder.glob("*.new")), [])      # swapped in whole, nothing left beside it

    def test_a_name_that_could_leave_the_folder_is_no_name(self):
        for name in ("../elsewhere", "a/b", "..", ".hidden", "", " ", "x" * 65, "a b", "a\nb", "-rf"):
            with self.subTest(name=name):
                self.assertEqual(caching.release({"RIPRAPTOR_CACHE_RELEASE": name}, self.folder), "")
                with self.assertRaises(ValueError):
                    caching.use_release(self.folder, name)
                (self.folder / caching.RELEASE_FILE).write_text(name)
                self.assertEqual(caching.release({}, self.folder), "")
        (self.folder / caching.RELEASE_FILE).write_bytes(b"\xff\xfe\x00")
        self.assertEqual(caching.release({}, self.folder), "")
        # The line the name ends with in the file is not part of it; a name given with one is refused, not tidied.
        with self.assertRaises(ValueError):
            caching.use_release(self.folder, "r2\n")
        (self.folder / caching.RELEASE_FILE).write_text("r2\n")
        self.assertEqual(caching.release({}, self.folder), "r2")

    def test_each_release_keeps_its_entries_in_a_folder_of_its_own(self):
        self.assertEqual(caching.entries_dir(self.folder), self.folder)
        self.assertEqual(caching.entries_dir(self.folder, "r2"), self.folder / "releases" / "r2")
        found = caching.shared_caches(self.folder, "r2")["default"]
        self.assertEqual(found["BACKEND"], "ripraptor.filecache.SharedFileCache")
        self.assertEqual(found["LOCATION"], str(self.folder / "releases" / "r2"))
        self.assertTrue((self.folder / "releases" / "r2").is_dir())
        old, new = self.cache_of(), self.cache_of("r2")
        old.set("web:home-lists:v4", "lists pickled by the old code", 300)
        self.assertIsNone(new.get("web:home-lists:v4"))             # the new code never reads the old code's
        new.set("web:home-lists:v4", "built before the switch", 300)
        self.assertEqual(old.get("web:home-lists:v4"), "lists pickled by the old code")   # nor the old the new's
        old.clear()                                                  # an old job emptying its cache
        self.assertEqual(new.get("web:home-lists:v4"), "built before the switch")

    def test_pruning_deletes_what_the_old_version_kept_and_nothing_else(self):
        old, before, new = self.cache_of(), self.cache_of("r1"), self.cache_of("r2")
        for cache in (old, before, new):
            cache.set("list", "kept", 300)
        # Beside the entries: the files and folders that are not the cache's.
        (self.folder / "response-times.log").write_text("pages\n")
        (self.folder / "data-files.lock").write_text("")
        (self.folder / "sitemaps").mkdir()
        (self.folder / "sitemaps" / "sitemap.xml").write_text("<urlset/>")
        with tempfile.TemporaryDirectory() as outside:
            (Path(outside) / "precious.djcache").write_text("not ours")
            os.symlink(outside, self.folder / "releases" / "linked")          # a link is never followed
            os.symlink(Path(outside) / "precious.djcache", self.folder / "linked.djcache")
            # Without a release to keep, nothing goes.
            self.assertEqual(caching.prune_releases(self.folder, ""), (0, 0))
            self.assertEqual(caching.prune_releases(self.folder, "../r2"), (0, 0))
            self.assertEqual(old.get("list"), "kept")
            self.assertEqual(caching.prune_releases(self.folder, "r2"), (1, 1))
            self.assertEqual(os.listdir(outside), ["precious.djcache"])
            self.assertTrue((self.folder / "releases" / "linked").is_symlink())
        self.assertIsNone(old.get("list"))
        self.assertFalse((self.folder / "releases" / "r1").exists())
        self.assertEqual(new.get("list"), "kept")
        self.assertEqual((self.folder / "response-times.log").read_text(), "pages\n")
        self.assertTrue((self.folder / "data-files.lock").exists())
        self.assertTrue((self.folder / "sitemaps" / "sitemap.xml").exists())
        # A job of the old version that is still running writes its folder again; the next update deletes it.
        before.set("list", "late", 300)
        self.assertEqual(before.get("list"), "late")
        self.assertEqual(caching.prune_releases(self.folder, "r2"), (1, 0))

    def test_the_command_switches_says_and_prunes(self):
        with override_settings(RIPRAPTOR_CACHE_DIR=self.folder):
            said = StringIO()
            call_command("cache_release", stdout=said)
            self.assertIn("none (the cache folder itself)", said.getvalue())
            call_command("cache_release", "prune", stdout=said)
            self.assertIn("nothing was deleted", said.getvalue())
            self.cache_of().set("list", "old", 300)
            self.cache_of("r1").set("list", "older", 300)
            call_command("cache_release", "use", "r2", stdout=said)
            self.assertEqual(caching.release({}, self.folder), "r2")
            said = StringIO()
            call_command("cache_release", stdout=said)
            self.assertEqual(said.getvalue().strip(), "Cache release in use: r2")
            # Pruning keeps the release named in the folder, whatever this process was started with.
            with override_settings(RIPRAPTOR_CACHE_RELEASE="r1"):
                call_command("cache_release", "prune", stdout=said)
            self.assertIn("1 old release folders and 1 entries from before releases deleted. In use: r2",
                          said.getvalue())
            self.assertIsNone(self.cache_of().get("list"))
            for name in ("../r3", None):
                with self.subTest(name=name), self.assertRaises(CommandError):
                    call_command("cache_release", "use", *([name] if name else []), stdout=said)
            self.assertEqual(caching.release({}, self.folder), "r2")

    def test_the_tests_use_no_release(self):
        self.assertEqual(settings.RIPRAPTOR_CACHE_RELEASE, "")
