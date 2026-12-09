"""The database stays small: old import records and spreadsheets are cleared, the update shrinks it before
copying it, and the copy makes room first and never fills the disk."""

import datetime
import os
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from . import housekeeping, notify
from .importers import unmatched_text
from .management.commands.backup_db import backup_name
from .models import DataChange, DataExport, DataImport, ImportRun
from .testing import make_retailer
from .tests_db import file_database

LINES = "\n".join(f"Some board game {n} [no barcode] https://shop.example/products/{n}" for n in range(200))


def run(retailer, days_ago=0, **fields):
    started = timezone.now() - datetime.timedelta(days=days_ago)
    fields.setdefault("finished_at", started + datetime.timedelta(minutes=5))
    fields.setdefault("unmatched", LINES)
    return ImportRun.objects.create(retailer=retailer, started_at=started, **fields)


class PruneRunsTests(TestCase):
    def test_only_each_shops_latest_good_whole_read_keeps_its_list(self):
        shop, other = make_retailer("Shop"), make_retailer("Other")
        old_read = run(shop, days_ago=2)
        latest_read = run(shop, days_ago=1)
        pulse = run(shop, note="Pre-order pulse: pre-order")
        failed = run(shop, error="HTTP Error 500")
        others = run(other, days_ago=3)
        cleared, deleted = housekeeping.prune_runs()
        self.assertEqual((cleared, deleted), (3, 0))
        texts = {r.pk: r.unmatched for r in ImportRun.objects.all()}
        self.assertEqual(texts[latest_read.pk], LINES)
        self.assertEqual(texts[others.pk], LINES)
        for kept_empty in (old_read, pulse, failed):
            self.assertEqual(texts[kept_empty.pk], "")

    def test_runs_older_than_a_month_go_but_each_shops_latest_and_latest_good_stay(self):
        shop, quiet, ebay = make_retailer("Shop"), make_retailer("Quiet"), make_retailer("eBay", slug="ebay")
        gone = [run(shop, days_ago=40), run(shop, days_ago=35, error="timeout")]
        recent = run(shop, days_ago=2)
        only = run(quiet, days_ago=60)          # a shop not read for two months keeps its one record
        good = run(ebay, days_ago=45)           # the daily gate and the finder look at the latest good read
        later_failure = run(ebay, days_ago=40, error="429")
        housekeeping.prune_runs()
        left = set(ImportRun.objects.values_list("pk", flat=True))
        self.assertEqual(left, {recent.pk, only.pk, good.pk, later_failure.pk})
        self.assertFalse(left & {r.pk for r in gone})

    def test_tidy_all_clears_records_every_hour(self):
        shop = make_retailer("Shop")
        old = run(shop, days_ago=1)
        run(shop)
        out = StringIO()
        call_command("tidy_all", stdout=out)
        old.refresh_from_db()
        self.assertEqual(old.unmatched, "")
        self.assertIn("1 lists of unmatched products cleared", out.getvalue())

    def test_a_run_keeps_every_unmatched_line_for_the_stockist_finder(self):
        lines = [f"line {n}" for n in range(5000)]
        self.assertEqual(unmatched_text(lines).count("\n"), 4999)


class PruneDataFilesTests(TestCase):
    def export(self, days_ago):
        return DataExport.objects.create(created_at=timezone.now() - datetime.timedelta(days=days_ago),
                                         status=DataExport.Status.READY, workbook=b"PK workbook", base=b"base")

    def upload(self, days_ago, status, export=None):
        upload = DataImport.objects.create(created_at=timezone.now() - datetime.timedelta(days=days_ago),
                                           status=status, upload=b"PK upload", export=export, sha256="0" * 64)
        DataChange.objects.create(data_import=upload, step=3, seq=1, sheet="Products", kind=DataChange.Kind.HIDE,
                                  state=DataChange.State.READY, what="Hide 1.")
        return upload

    def test_files_are_cleared_when_nothing_needs_them_and_rows_go_after_their_time(self):
        Status = DataImport.Status
        fresh, fortnight, old = self.export(13), self.export(15), self.export(91)
        made = self.upload(1, Status.APPLIED, export=old)
        checked, waiting = self.upload(1, Status.CHECKED), self.upload(0, Status.QUEUED)
        stale = self.upload(8, Status.CHECKED)
        thrown = [self.upload(1, status) for status in (Status.DISCARDED, Status.REFUSED, Status.UNDONE)]
        ancient = self.upload(181, Status.APPLIED)
        self.assertEqual(housekeeping.prune_data_files(), (1, 1, 5, 1))
        workbooks = dict(DataExport.objects.values_list("pk", "workbook"))
        self.assertEqual(bytes(workbooks[fresh.pk]), b"PK workbook")
        self.assertIsNone(workbooks[fortnight.pk])
        self.assertNotIn(old.pk, workbooks)
        # The values it was made with stay as long as the download: an upload of it is compared with them.
        self.assertEqual(bytes(DataExport.objects.get(pk=fortnight.pk).base), b"base")
        uploads = dict(DataImport.objects.values_list("pk", "upload"))
        for kept in (checked, waiting):
            self.assertEqual(bytes(uploads[kept.pk]), b"PK upload")
        for cleared in (made, stale, *thrown):
            self.assertIsNone(uploads[cleared.pk])
        self.assertNotIn(ancient.pk, uploads)
        self.assertFalse(DataChange.objects.filter(data_import_id=ancient.pk).exists())
        # A file made from a download now deleted keeps its list of changes, so it can still be undone.
        made.refresh_from_db()
        self.assertIsNone(made.export_id)
        self.assertEqual(made.changes.count(), 1)
        self.assertEqual(housekeeping.prune_data_files(), (0, 0, 0, 0))

    def test_the_readme_counts_the_upload_window_from_when_the_file_was_made(self):
        from django.conf import settings

        # The values a file is compared with go 90 days after it was made, whenever it was downloaded.
        downloaded_late = self.export(91)
        DataExport.objects.filter(pk=downloaded_late.pk).update(downloaded_at=timezone.now() - datetime.timedelta(80))
        housekeeping.prune_data_files()
        self.assertFalse(DataExport.objects.filter(pk=downloaded_late.pk).exists())
        readme = (Path(settings.BASE_DIR) / "README.md").read_text()
        self.assertIn(f"A file can be uploaded for {housekeeping.EXPORTS_KEPT_DAYS} days after it was made", readme)

    def test_tidy_all_clears_them_every_hour(self):
        self.export(15)
        self.upload(181, DataImport.Status.APPLIED)
        out = StringIO()
        call_command("tidy_all", stdout=out)
        self.assertIn("1 old spreadsheet files cleared, 0 downloads and 1 uploads deleted.", out.getvalue())
        self.assertFalse(DataImport.objects.exists())
        self.assertIsNone(DataExport.objects.get().workbook)


class CompactTests(TestCase):
    def test_compact_db_gives_the_space_back_on_a_real_file(self):
        with file_database() as path:
            shop = make_retailer("Shop")
            big = "x" * 1024 * 1024
            for days in range(1, 6):
                run(shop, days_ago=days, unmatched=big)
            run(shop)
            before, _ = housekeeping.file_sizes()
            with mock.patch("catalogue.management.commands.compact_db.VACUUM_OVER", 1024 * 1024):
                out = StringIO()
                call_command("compact_db", stdout=out)
            self.assertLess(path.stat().st_size, before - 3 * 1024 * 1024)
            wal = path.with_name(path.name + "-wal")
            self.assertTrue(not wal.exists() or wal.stat().st_size == 0)
            self.assertIn("Database is now", out.getvalue())


class BackupRoomTests(TestCase):
    def test_unfinished_copies_go_first_and_older_named_copies_go_only_after_a_good_copy(self):
        with file_database() as path, tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            stamp = backup_name(path, timezone.now() - datetime.timedelta(days=2))
            cut_short = [folder / f"{stamp}.part", folder / f"{path.name}.20261009-1218"]
            older_style = [folder / f"{path.stem}-20261007-214811.sqlite3", folder / f"{path.stem}-20261007-214346.sqlite3-journal"]
            for file in cut_short + older_style:
                file.write_bytes(b"old")
            unrelated = folder / "notes.txt"
            unrelated.write_bytes(b"keep")
            out = StringIO()
            call_command("backup_db", dir=str(folder), stdout=out)
            self.assertEqual(len(list(folder.glob(f"{path.name}.*.bak"))), 1)
            for file in cut_short + older_style:
                self.assertFalse(file.exists(), file.name)
            self.assertTrue(unrelated.exists())
            self.assertIn("Removed an unfinished copy", out.getvalue())
            self.assertIn("Removed an older copy", out.getvalue())

    def test_no_room_means_nothing_is_written_and_older_copies_survive(self):
        with file_database() as path, tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            older = folder / f"{path.stem}-20261007-214811.sqlite3"
            older.write_bytes(b"the only good copy")
            full = mock.Mock(free=10 * 1024 * 1024, total=23 * 1024 ** 3, used=23 * 1024 ** 3)
            with mock.patch("catalogue.management.commands.backup_db.shutil.disk_usage", return_value=full):
                with self.assertRaises(CommandError) as raised:
                    call_command("backup_db", dir=str(folder), stdout=StringIO())
            self.assertIn("Not enough disk space", str(raised.exception))
            self.assertIn("Nothing was changed", str(raised.exception))
            self.assertEqual(list(folder.glob("*.bak")) + list(folder.glob("*.part")), [])
            self.assertTrue(older.exists())

    def test_the_oldest_copies_make_room_but_one_always_stays(self):
        with file_database() as path, tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            old = timezone.now() - datetime.timedelta(days=10)
            copies = [folder / backup_name(path, old + datetime.timedelta(days=n)) for n in range(3)]
            for copy in copies:
                copy.write_bytes(b"copy")
            frees = iter([0, 0, 10 ** 12, 10 ** 12])
            usage = lambda _folder: mock.Mock(free=next(frees, 10 ** 12))  # noqa: E731
            with mock.patch("catalogue.management.commands.backup_db.shutil.disk_usage", side_effect=usage):
                call_command("backup_db", dir=str(folder), stdout=StringIO())
            self.assertFalse(copies[0].exists())
            self.assertFalse(copies[1].exists())
            self.assertTrue(copies[2].exists())


class DiskWarningTests(TestCase):
    """The owner's email about a full disk is Server alerts' (catalogue/server_alerts.py); check_worker says it in the
    cron log."""

    def test_the_disk_alert_goes_wrong_at_the_owners_figure(self):
        from catalogue import server_alerts
        from catalogue.models import ServerAlert

        nearly = mock.Mock(total=100, used=90, free=10 * 1024 ** 3)
        with mock.patch("shutil.disk_usage", return_value=nearly):
            self.assertEqual(notify.disk_used("/var/lib/ripraptor"), (90, 10 * 1024 ** 3))
            reading = server_alerts.check_disk(ServerAlert(key="disk", threshold=85), timezone.now())
            self.assertEqual(reading.state, "problem")
            self.assertIn("90% full, 10.0 GB free.", reading.words)
            self.assertIn("/var/lib/ripraptor/backups", reading.detail)
            self.assertEqual(server_alerts.check_disk(ServerAlert(key="disk", threshold=95), timezone.now()).state,
                             "ok")

    def test_the_hourly_check_says_how_full_the_disk_is(self):
        out = StringIO()
        with file_database(), mock.patch.object(notify, "disk_used", return_value=(40, 0)) as checked:
            with self.assertRaises(SystemExit):
                call_command("check_worker", stdout=out)
        checked.assert_called_once()
        self.assertIn("The server's disk is 40 percent full.", out.getvalue())


class InstallOrderTests(TestCase):
    def test_install_shrinks_the_database_before_copying_it_and_rotates_the_log(self):
        text = (Path(__file__).resolve().parent.parent / "deploy" / "install.sh").read_text()
        self.assertLess(text.index("manage.py compact_db"), text.index("manage.py backup_db"))
        self.assertLess(text.index("manage.py backup_db"), text.index("manage.py migrate -v0"))
        self.assertIn("/etc/logrotate.d/ripraptor", text)
        self.assertIn("maxsize 50M", text)

    def test_install_copies_the_database_only_when_it_will_change_or_the_last_copy_is_old(self):
        """Each update shrank and copied the whole database, minutes of both processors: the owner, 9 Dec 2026,
        after an evening of updates met the hourly tidy, "The site is fucked please help"."""
        text = (Path(__file__).resolve().parent.parent / "deploy" / "install.sh").read_text()
        test = text.index("manage.py migrate --check")
        self.assertLess(test, text.index("manage.py compact_db"))
        self.assertIn("-name 'db.sqlite3.*.bak' -mmin -360", text[text.index("RECENT_COPY="):test])
        self.assertIn('&& [ -n "$RECENT_COPY" ] && NEEDS_COPY=no', text[test:text.index("manage.py compact_db")])
        # The copy is named as backup_db names it, so the test finds it.
        self.assertRegex(backup_name(Path("/x/db.sqlite3"), timezone.now()), r"^db\.sqlite3\..+\.bak$")


class TidyDuringUpdateTests(TestCase):
    """The hourly tidy leaves the hour alone while an update runs (the owner, 9 Dec 2026: "Help site at 100")."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.mark = Path(folder.name) / "ripraptor-updating"
        patcher = mock.patch("catalogue.management.commands.tidy_all.UPDATE_MARK", self.mark)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_fresh_mark_skips_the_hour(self):
        self.mark.touch()
        out = StringIO()
        with mock.patch("catalogue.management.commands.tidy_all.Command.tidy") as tidy:
            call_command("tidy_all", stdout=out)
        tidy.assert_not_called()
        self.assertIn("An update is running", out.getvalue())

    def test_no_mark_or_an_old_one_runs_it(self):
        from catalogue.management.commands import tidy_all

        for left in (False, True):
            if left:
                self.mark.touch()
                old = self.mark.stat().st_mtime - tidy_all.UPDATE_FRESH - 60
                os.utime(self.mark, (old, old))
            with mock.patch("catalogue.management.commands.tidy_all.Command.tidy") as tidy:
                call_command("tidy_all", stdout=StringIO())
            tidy.assert_called_once()

    def test_a_dry_run_ignores_the_mark(self):
        self.mark.touch()
        with mock.patch("catalogue.management.commands.tidy_all.Command.tidy") as tidy:
            call_command("tidy_all", "--dry-run", stdout=StringIO())
        tidy.assert_called_once()
