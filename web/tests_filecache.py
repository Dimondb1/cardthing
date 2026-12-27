"""The shared file cache's writes (ripraptor/filecache.py). The owner's server log, 21 Dec 2026: a Page not found,
which asks the database nothing, took 116 ms on the live server and 20 on a copy. Django's file cache lists its whole
folder before every write and deletes a run-out entry only when it is read again, so the folder fills to its 20,000
and every page pays for the listing."""

import io
import os
import shutil
import tempfile
import time
from unittest import mock

from django.core.cache import caches
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from ripraptor import filecache
from ripraptor.filecache import SharedFileCache


class FolderCase(SimpleTestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.addCleanup(filecache._looked.pop, self.folder, None)

    def store(self, most=20000):
        return SharedFileCache(self.folder, {"OPTIONS": {"MAX_ENTRIES": most}})

    def files(self):
        return sorted(name for name in os.listdir(self.folder) if name.endswith(".djcache"))


class WriteTests(FolderCase):
    def test_a_write_lists_the_folder_at_most_once_a_minute(self):
        store = self.store()
        with mock.patch.object(SharedFileCache, "_list_cache_files", wraps=store._list_cache_files) as listed:
            for number in range(50):
                store.set(f"k{number}", number, 60)
                self.assertTrue(store.add(f"a{number}", number, 60))
            self.assertEqual(listed.call_count, 1)
            another = self.store()                       # another thread's cache object in the same process
            another.set("other", 1, 60)
            self.assertEqual(listed.call_count, 1)
            ahead = time.monotonic() + filecache.LOOK_EVERY + 1
            with mock.patch.object(filecache.time, "monotonic", return_value=ahead):
                store.set("later", 1, 60)
                store.set("later still", 1, 60)
            self.assertEqual(listed.call_count, 2)
        self.assertEqual((store.get("k7"), store.get("a49"), store.get("other")), (7, 49, 1))

    def test_the_folder_is_still_kept_under_its_most(self):
        store = self.store(most=10)
        for number in range(30):
            store.set(f"k{number}", number, 60)
        self.assertEqual(len(self.files()), 30)          # between looks it may pass the most
        ahead = time.monotonic() + filecache.LOOK_EVERY + 1
        with mock.patch.object(filecache.time, "monotonic", return_value=ahead):
            store.set("one more", 1, 60)
        self.assertLess(len(self.files()), 30)           # Django's own cull: a random third deleted


class SweepTests(FolderCase):
    def test_what_has_run_out_is_deleted_and_the_rest_left(self):
        store = self.store()
        store.set("short", "s", 30)
        store.set("long", "l", 3600)
        store.set("for good", "g", None)
        with open(os.path.join(self.folder, "0" * 32 + ".djcache"), "wb"):
            pass                                         # an empty entry: run out, as Django reads it
        with open(os.path.join(self.folder, "f" * 32 + ".djcache"), "wb") as broken:
            broken.write(b"not a cache file")            # left alone, never an error
        old_write, new_write = os.path.join(self.folder, "tmpabc123"), os.path.join(self.folder, "tmpdef456")
        for path in (old_write, new_write):
            with open(path, "wb"):
                pass
        long_ago = time.time() - 7200
        os.utime(old_write, (long_ago, long_ago))
        self.assertEqual(store.sweep(now=time.time() + 60), (3, 3))     # short, the empty one, the old write
        self.assertEqual((store.get("short"), store.get("long"), store.get("for good")), (None, "l", "g"))
        self.assertFalse(os.path.exists(old_write))
        self.assertTrue(os.path.exists(new_write))       # a write in progress is not touched
        self.assertEqual(self.store().sweep(), (0, 3))
        shutil.rmtree(self.folder)
        self.assertEqual(store.sweep(), (0, 0))          # no folder yet: nothing to do

    def test_a_sweep_runs_at_most_every_ten_minutes_whichever_process_asks(self):
        store, other = self.store(), self.store()
        store.set("short", "s", 30)
        now = time.time()
        self.assertEqual(store.sweep_if_due(now=now + 60), (1, 0))
        store.set("short", "s", 30)
        self.assertIsNone(other.sweep_if_due(now=now + 120))            # swept a minute ago
        self.assertEqual(len(self.files()), 1)
        self.assertEqual(other.sweep_if_due(now=now + 60 + filecache.SWEEP_EVERY + 1), (1, 0))

    def test_the_page_warming_job_sweeps(self):
        folder = {"default": {"BACKEND": "ripraptor.filecache.SharedFileCache", "LOCATION": self.folder}}
        with override_settings(CACHES=folder):
            caches["default"].set("short", "s", 1)
            with mock.patch("web.management.commands.warm_pages.warm_pages", return_value={}), \
                    mock.patch("web.sitemap_files.refresh", return_value=None), \
                    mock.patch("catalogue.checks.find_if_due", return_value=False), \
                mock.patch("web.quality.keep_if_due", return_value=False), \
                    mock.patch("guides.state.remember"), mock.patch("web.seasons.remember"), \
                    mock.patch("web.partners.remember"), mock.patch("web.look.remember"), \
                    mock.patch.object(filecache.time, "time", return_value=time.time() + 5):
                out = io.StringIO()
                call_command("warm_pages", "--due", stdout=out)
            self.assertIn("Cache: 1 entries that had run out deleted, 0 kept.", out.getvalue())
            self.assertEqual(self.files(), [])
        with mock.patch("web.management.commands.warm_pages.warm_pages", return_value={}), \
                mock.patch("web.sitemap_files.refresh", return_value=None), \
                mock.patch("catalogue.checks.find_if_due", return_value=False), \
                mock.patch("web.quality.keep_if_due", return_value=False), \
                mock.patch("guides.state.remember"), mock.patch("web.seasons.remember"), \
                mock.patch("web.partners.remember"), mock.patch("web.look.remember"):
            out = io.StringIO()
            call_command("warm_pages", "--due", stdout=out)              # the tests' memory cache: nothing to sweep
        self.assertNotIn("Cache:", out.getvalue())


class HealthLogTests(FolderCase):
    def test_server_health_says_how_full_the_folder_is(self):
        from web import server_health

        self.assertIsNone(server_health.cache_folder())                  # the tests' memory cache: nothing to say
        folder = {"default": {"BACKEND": "ripraptor.filecache.SharedFileCache", "LOCATION": self.folder}}
        with override_settings(CACHES=folder):
            for number in range(3):
                caches["default"].set(f"k{number}", "x" * 4000, 60)
            entries, megabytes = server_health.cache_folder()
        self.assertEqual(entries, 3)
        self.assertGreater(megabytes, 0)
        controls = mock.Mock(summary=lambda: "as set")
        from django.utils import timezone

        log = server_health.log_text(timezone.now(), "ok", None, None, (), [], controls, None, kept=(12345, 678.4))
        self.assertIn("Cache folder: 12,345 entries, 678 MB", log)

