"""Admin, Update the site (web/site_update.py) and root's side of it (deploy/control.sh). The owner, 22 Dec 2026: "the
console is such a faff", and "it must also show me the progress and it should have a restart button there too as well as
a log to download"."""

import os
import re
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone as tz
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import site_update

DEPLOY = Path(settings.BASE_DIR) / "deploy"
NOW = datetime(2026, 12, 22, 21, 0, tzinfo=tz.utc)


def lines(*said, start=NOW - timedelta(minutes=5), gap=60):
    return "".join(f"{start + timedelta(seconds=gap * n):%Y-%m-%dT%H:%M:%SZ} {text}\n" for n, text in enumerate(said))


class Folders:
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.asked, self.logs = Path(folder.name) / "asked", Path(folder.name) / "logs"
        self.asked.mkdir()
        self.logs.mkdir()
        for name, value in (("ASKED", self.asked), ("LOGS", self.logs)):
            patcher = mock.patch.object(site_update, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


class ProgressTests(Folders, SimpleTestCase):
    def said(self, *said, name="update", now=NOW):
        (self.logs / f"{name}.log").write_text(lines(*said))
        return site_update.described(name, now)

    def test_a_running_update_says_its_step_and_how_long(self):
        run = self.said("== Started from Admin", "== Step 1 of 10: Getting the server ready",
                        "== Step 4 of 10: Updating the database", "some output")
        self.assertEqual((run["state"], run["going"], run["percent"]), ("running", True, 30))
        self.assertEqual(run["detail"], "Step 4 of 10: Updating the database. Running for 5 min 00 s.")
        self.assertIn("some output", run["log"])

    def test_the_end_is_said_either_way(self):
        done = self.said("== Started from Admin", "== Step 10 of 10: Starting the shop reader", "== Finished")
        self.assertEqual((done["state"], done["percent"], done["going"]), ("done", 100, False))
        self.assertIn("after 2 min 00 s", done["detail"])
        for end in ("== Failed (1)", "== Stopped before it finished"):
            failed = self.said("== Started from Admin", "== Step 3 of 10: Copying the database", end)
            self.assertEqual(failed["title"], "The last update did not finish")
            self.assertIn("It had reached step 3 of 10: Copying the database.", failed["detail"])

    def test_one_that_died_with_the_server_is_not_running_for_ever(self):
        self.assertEqual(self.said("== Started from Admin", now=NOW + timedelta(hours=2))["state"], "failed")

    def test_asked_for_and_not_started_yet(self):
        (self.logs / "update.log").write_text(lines("== Started from Admin", "== Finished"))
        (self.asked / "update").touch()
        run = site_update.described("update", NOW)
        self.assertEqual((run["state"], run["going"], run["log"]), ("asked", True, ""))


class PageTests(Folders, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = get_user_model().objects.create_superuser("owner", "owner@example.com", "pw")
        self.client.force_login(self.owner)
        self.url = reverse("site_update")

    def page(self):
        return self.client.get(self.url).content.decode()

    def test_only_the_owner(self):
        staff = get_user_model().objects.create_user("editor", password="pw", is_staff=True)
        pages = (self.url, reverse("site_update_state"), reverse("site_update_log", args=["update"]))
        self.client.force_login(staff)
        for url in pages:
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.post(self.url, {"action": "update"}).status_code, 403)
        self.assertNotIn(self.url, self.client.get(reverse("admin:index")).content.decode())
        self.client.logout()
        for url in pages:
            self.assertEqual(self.client.get(url).status_code, 302, url)
        self.assertEqual(list(self.asked.iterdir()), [])

    def test_a_button_asks_with_an_empty_file_and_nothing_else(self):
        self.assertIn(self.url, self.client.get(reverse("admin:index")).content.decode())
        for action in ("update", "restart"):
            self.assertRedirects(self.client.post(self.url, {"action": action}), self.url)
            self.assertEqual([(each.name, each.stat().st_size) for each in self.asked.iterdir()], [(action, 0)])
            (self.asked / action).unlink()
        self.client.post(self.url, {"action": "../../etc/x"})
        self.client.get(self.url + "?action=update")
        self.assertEqual(list(self.asked.iterdir()), [])

    def test_nothing_new_starts_while_one_runs(self):
        (self.logs / "update.log").write_text(lines("== Started from Admin", start=site_update.timezone.now()))
        self.client.post(self.url, {"action": "restart"})
        self.assertEqual(list(self.asked.iterdir()), [])
        page = self.page()
        self.assertEqual(len(re.findall(r'data-ask disabled', page)), 2)
        self.assertIn("data-going", page)

    def test_a_server_not_set_up_yet_says_so(self):
        with mock.patch.object(site_update, "ASKED", self.asked / "none"):
            self.assertIn("one last update from the console", self.page())
            self.assertContains(self.client.post(self.url, {"action": "update"}, follow=True), "could not be asked")

    def test_the_log_downloads_and_only_a_log_does(self):
        self.assertEqual(self.client.get(reverse("site_update_log", args=["update"])).status_code, 404)
        (self.logs / "update.log").write_text(lines("== Started from Admin", "<b>x</b>"))
        got = self.client.get(reverse("site_update_log", args=["update"]))
        self.assertIn("attachment", got["Content-Disposition"])
        self.assertIn(b"<b>x</b>", b"".join(got.streaming_content))
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", self.page())
        (self.logs / "version").write_text("abc1234|2026-12-22T20:00:00+00:00|A change")
        self.assertIn("<strong>A change</strong>", self.page())
        self.assertEqual(self.client.get(reverse("site_update_log", args=["version"])).status_code, 404)

    def test_the_state_the_page_asks_for(self):
        state = self.client.get(reverse("site_update_state")).json()
        self.assertEqual({name: run["state"] for name, run in state.items()}, {"update": "none", "restart": "none"})


class RootSideTests(Folders, SimpleTestCase):
    """deploy/control.sh, with stand-ins for curl and systemctl."""

    def setUp(self):
        super().setUp()
        self.root = self.asked.parent
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.root / "conf").write_text("the-branch\nripraptor.com\nripraptor.co.uk\n")
        self.command("systemctl", 'echo "$@" >> "$ROOT/systemctl"')
        self.update_is('echo "== Step 1 of 10: Getting the server ready"; echo "$BRANCH $*"; echo oops >&2')

    def command(self, name, body):
        (self.bin / name).write_text(f"#!/usr/bin/env bash\n{body}\n")
        (self.bin / name).chmod(0o755)

    def update_is(self, body):
        (self.root / "new.sh").write_text(body + "\n")
        self.command("curl", 'echo "$@" > "$ROOT/curl"; while [ "$1" != -o ]; do shift; done; cp "$ROOT/new.sh" "$2"')

    def control(self, *words):
        return subprocess.run(["bash", str(DEPLOY / "control.sh"), *words], capture_output=True, text=True, timeout=30, env={
            **os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "ROOT": str(self.root),
            "RIPRAPTOR_CONTROL_ASKED": str(self.asked), "RIPRAPTOR_CONTROL_LOGS": str(self.logs),
            "RIPRAPTOR_CONTROL_CONF": str(self.root / "conf"), "RIPRAPTOR_CONTROL_LOCK": str(self.root / "lock")})

    def log(self, name="update"):
        return (self.logs / f"{name}.log").read_text()

    def test_an_update_runs_the_script_from_github_and_logs_it_with_times(self):
        (self.asked / "update").write_text("rm -rf /")          # what is in the file is never read
        self.assertEqual(self.control("update").returncode, 0)
        self.assertFalse((self.asked / "update").exists())
        self.assertIn("/the-branch/deploy/install.sh", (self.root / "curl").read_text())
        said = [line.split(" ", 1)[1] for line in self.log().splitlines()]
        self.assertEqual(said, ["== Started from Admin", "== Step 1 of 10: Getting the server ready",
                                "the-branch ripraptor.com ripraptor.co.uk", "oops", "== Finished"])
        self.assertEqual(site_update.described("update")["state"], "done")
        self.control("ended", "update")
        self.assertNotIn("Stopped", self.log())
        self.control("update")
        self.assertTrue((self.logs / "update-before.log").exists())

    def test_a_failed_update_and_a_failed_download_say_so(self):
        self.update_is("echo no; exit 3")
        self.assertEqual(self.control("update").returncode, 3)
        self.assertIn("== Failed (3)", self.log())
        self.command("curl", "exit 22")
        self.control("update")
        self.assertIn("could not be downloaded", self.log())
        self.assertEqual(site_update.described("update")["state"], "failed")

    def test_one_killed_part_way_is_said_to_have_stopped(self):
        (self.logs / "update.log").write_text(lines("== Started from Admin"))
        self.control("ended", "update")
        self.assertIn("== Stopped before it finished", self.log())

    def test_a_restart_restarts_the_site_and_the_reader(self):
        self.assertEqual(self.control("restart").returncode, 0)
        self.assertEqual((self.root / "systemctl").read_text().split("\n")[:2],
                         ["restart ripraptor", "restart ripraptor-worker"])
        self.assertEqual(site_update.described("restart")["state"], "done")

    def test_neither_runs_over_an_update_already_going(self):
        import fcntl

        with (self.root / "lock").open("w") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            for name in ("update", "restart"):
                self.assertEqual(self.control(name).returncode, 1)
                self.assertIn("== Failed (1)", self.log(name))
        self.assertFalse((self.root / "systemctl").exists())
        self.assertFalse((self.root / "curl").exists())


class InstallTests(SimpleTestCase):
    def test_every_step_is_said_once_in_order(self):
        text = (DEPLOY / "install.sh").read_text()
        steps = [int(n) for n in re.findall(r'^step (\d+) "', text, re.M)]
        self.assertEqual(steps, list(range(1, int(re.search(r"^STEPS=(\d+)", text, re.M)[1]) + 1)))

    def test_the_buttons_are_set_up_before_the_site_restarts(self):
        text = (DEPLOY / "install.sh").read_text()
        restart = text.index("\nsystemctl restart ripraptor\n")
        for line in ("install -m 755 deploy/control.sh /usr/local/sbin/ripraptor-control",
                     "install -d -m 770 -o root -g ripraptor /run/ripraptor-control",
                     "install -d -m 750 -o root -g ripraptor /var/log/ripraptor-update",
                     "ripraptor-control@update.path ripraptor-control@restart.path"):
            self.assertLess(text.index(line), restart, line)
        self.assertIn("-/run/ripraptor-control", (DEPLOY / "ripraptor.service").read_text())
        self.assertEqual(site_update.ASKED, Path("/run/ripraptor-control"))
        self.assertIn("PathExists=/run/ripraptor-control/%i", (DEPLOY / "ripraptor-control@.path").read_text())

    def test_one_update_at_a_time(self):
        text = (DEPLOY / "install.sh").read_text()
        self.assertLess(text.index("flock -n 9"), text.index("apt-get update"))
        self.assertIn(">/dev/null 2>&1 9>&- &", text)      # the background loop does not keep the lock
