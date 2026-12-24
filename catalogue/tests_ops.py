"""Operational hygiene: database backups, the nightly checkpoint, runs cut short and the cron timeouts."""

import datetime
import fcntl
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from contextlib import closing
from io import StringIO
from pathlib import Path
from unittest import mock, skipUnless

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from . import ebay, insights
from .importers import STOPPED, close_abandoned_runs, run_import
from .management.commands import snapshot_daily_prices
from .management.commands.backup_db import backup_name
from .models import ImportRun, Retailer
from .testing import make_game, make_product, make_retailer, make_set
from .tests_db import file_database, rows_in_file
from .tests_ebay import KEYS, FakeApi, item

DEPLOY = Path(settings.BASE_DIR) / "deploy"
LOG = " >> /var/log/ripraptor-import.log 2>&1"
# What each file puts before every command: install.sh with its $DIR, deploy/crontab with the path.
PREFIX = re.compile(r"^cd (\$DIR|/srv/ripraptor) && set -a && \. \./\.env && set \+a && ")
SCHEDULE = re.compile(r"^((?:\S+\s+){5})(.*)$")
# Each command's budget plus five minutes, in seconds.
TIMEOUTS = {
    "import_prices": 3300,
    "fair_price_index": 600,
    "tidy_all": 1500,
    "watch_stock": 540,
    "send_stock_alerts": 540,
    "send_drop_alerts": 540,
    "send_search_alerts": 540,
    "check_alerts": 240,
    "post_discord": 300,
    "snapshot_daily_prices": 1800,
    "check_delivery": 3000,
    "fetch_geoip": 1800,
    "check_worker": 600,
    "backup_db": 1800,
    "judge_checks": 900,
    "check_set_retail": 1200,
    "tidy_referrals": 600,
    "warm_pages": 240,
    "read_card_prices": 2700,
    "match_cardmarket": 840,
    "check_new_pages": 540,
    "find_rrps": 1800,
    "indexnow": 300,
    "refresh_set_logos": 900,
    "publish_weekly_wrap": 900,
    "read_barcodes": 600,
}


def cron_lines(text):
    """(schedule, command) for every cron line, with the per-file prefix and the log redirect removed."""
    lines = []
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw or raw.startswith("#") or "=" in raw.split(" ", 1)[0]:
            continue
        found = SCHEDULE.match(raw)
        schedule, command = " ".join(found.group(1).split()), found.group(2)
        lines.append((schedule, PREFIX.sub("", command).replace(LOG, "")))
    return lines


def install_block():
    """The crontab install.sh pipes to crontab, as written in the script."""
    text = (DEPLOY / "install.sh").read_text()
    start = text.index('echo "PYTHONUNBUFFERED=1')
    return text[start + len('echo "'):text.index('" | crontab', start)]


def install_cron():
    return cron_lines(install_block())


def file_cron():
    return cron_lines((DEPLOY / "crontab").read_text())


class WarmCronTests(TestCase):
    def test_the_page_lists_are_built_every_five_minutes_on_their_own_lock_when_due(self):
        lines = [(schedule, command) for schedule, command in install_cron() if "warm_pages" in command]
        self.assertEqual(len(lines), 1)
        schedule, command = lines[0]
        self.assertEqual(schedule, "1-59/5 * * * *")
        self.assertIn("flock -n /tmp/ripraptor-warm.lock ", command)
        self.assertTrue(command.endswith("manage.py warm_pages --due"), command)


class InstallStepTests(TestCase):
    def test_the_installer_loads_the_hand_added_products_after_the_shops(self):
        text = (DEPLOY / "install.sh").read_text()
        shops = text.index(".venv/bin/python manage.py setup_shops\n")
        loaded = text.index(".venv/bin/python manage.py import_products catalogue/data/union_arena.csv")
        self.assertGreater(loaded, shops)
        self.assertLess(loaded, text.index("systemctl restart ripraptor"))

    def test_it_parses(self):
        subprocess.run(["bash", "-n", str(DEPLOY / "install.sh")], check=True)

    def test_every_step_waits_five_minutes_for_a_busy_database(self):
        # The owner's update, 21 Dec 2026, stopped with "database is locked": a scheduled job held the database past the
        # 20 seconds the website waits. The update's own steps wait longer (ripraptor/database.py).
        text = (DEPLOY / "install.sh").read_text()
        helper = next(line for line in text.splitlines() if line.startswith("site() {"))
        self.assertIn("export RIPRAPTOR_DB_WAIT=300 && exec", helper)
        self.assertLess(helper.index(". ./.env"), helper.index("RIPRAPTOR_DB_WAIT"))   # the .env never undoes it

    def test_the_hand_added_products_try_again_and_never_end_the_update(self):
        text = (DEPLOY / "install.sh").read_text()
        start = text.index("# Products added by hand")
        part = text[start:text.index("[ -f /var/lib/ripraptor/dbip-country.mmdb ]", start)]
        # Under the script's own strict mode, a step that fails twice says so and the update goes on.
        stubs = 'set -euo pipefail\nsite() { echo tried; return 1; }\nsleep() { :; }\nSTEP=""\n'
        done = subprocess.run(["bash", "-c", stubs + part + "echo carried-on\n"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.count("tried"), 0)   # its output goes to /dev/null
        self.assertIn("The hand-added products were not loaded this time; the next update loads them.", done.stdout)
        self.assertTrue(done.stdout.rstrip().endswith("carried-on"))
        # A step that works the second time ends quietly.
        once = 'set -euo pipefail\ntries=0\nsite() { tries=$((tries + 1)); [ "$tries" -gt 1 ]; }\nsleep() { :; }\nSTEP=""\n'
        again = subprocess.run(["bash", "-c", once + part + "echo \"tries=$tries\"\n"], capture_output=True, text=True)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(again.stdout.strip(), "tries=2")

    def test_ubuntus_updates_install_themselves_and_restart_the_server_at_night_when_needed(self):
        text = (DEPLOY / "install.sh").read_text()
        self.assertIn("apt-get install -y -qq unattended-upgrades", text)
        self.assertIn('APT::Periodic::Unattended-Upgrade "1";', text)
        # Ordinary fixes as well as security ones, added to Ubuntu's own list rather than replacing it.
        self.assertIn('Unattended-Upgrade::Allowed-Origins:: "${distro_id}:${distro_codename}-updates";', text)
        self.assertIn('Unattended-Upgrade::Automatic-Reboot "true";', text)
        self.assertIn('Unattended-Upgrade::Automatic-Reboot-Time "02:40";', text)
        self.assertIn("OnCalendar=*-*-* 02:10", text)
        self.assertLess(text.index("OnCalendar=\n"), text.index("OnCalendar=*-*-* 02:10"))   # Ubuntu's 06:00 cleared
        # Nothing long runs over the restart: no daily or weekly job starts from 00:41 to 03:29 beyond the hourly ones.
        for schedule, command in install_cron():
            minute, hour = schedule.split()[:2]
            if hour != "*" and "/" not in hour:
                started = [(int(h), int(m)) for h in hour.split(",") for m in minute.split(",")]
                with self.subTest(command=command.split("manage.py ")[1].split()[0]):
                    self.assertFalse([at for at in started if (0, 41) <= at <= (3, 29)])

    def test_the_firewall_lets_ssh_in_before_it_goes_on(self):
        text = (DEPLOY / "install.sh").read_text()
        enable = text.index("ufw --force enable")
        for rule in ('for port in 22 $(sshd -T', 'ufw allow "$port/tcp"', "ufw allow 80/tcp", "ufw allow 443/tcp",
                     "ufw allow 443/udp"):
            self.assertLess(text.index(rule), enable, rule)
        # A server that cannot run a firewall still gets the update.
        self.assertIn("} || echo \"Could not turn on the firewall; carrying on without it.\"", text[enable:])


class WhyDownTests(TestCase):
    """deploy/why_down.sh, the owner's report for when the site was down, is valid and only reads."""

    def test_it_parses_and_never_changes_anything(self):
        script = DEPLOY / "why_down.sh"
        subprocess.run(["bash", "-n", str(script)], check=True)
        body = "\n".join(line for line in script.read_text().splitlines() if not line.lstrip().startswith("#"))
        for writes in (r"systemctl (?:start|stop|restart|reload|enable|disable|kill)", r"\brm\b", r"\bkill\b",
                       r"\bcrontab\b", r"\bapt(?:-get)? +(?:install|remove|purge|upgrade|update)\b", r"\bchown\b",
                       r"\bchmod\b", r"\bmanage\.py\b", r"\bsed -i\b", r">>?\s*(?!/dev/null|&)[\w/$\"]"):
            self.assertIsNone(re.search(writes, body), writes)


class IntegrityCheckTests(TestCase):
    """deploy/integrity_check.sh, the owner's check that nothing is on the server that should not be (written for
    Search Console's Twitch pages under /en/, 18 Dec 2026), is valid, only reads and never prints a key."""

    def test_it_parses_only_reads_and_prints_no_secrets(self):
        script = DEPLOY / "integrity_check.sh"
        subprocess.run(["bash", "-n", str(script)], check=True)
        body = "\n".join(line for line in script.read_text().splitlines() if not line.lstrip().startswith("#"))
        for writes in (r"systemctl (?:start|stop|restart|reload|enable|disable|kill)", r"\brm\b", r"\bkill\b",
                       r"\bcrontab (?!-l)", r"\bapt(?:-get)? +(?:install|remove|purge|upgrade|update)\b", r"\bchown\b",
                       r"\bchmod\b", r"\bmanage\.py (?!shell)", r"\bsed -i\b", r">>?\s*(?!/dev/null|&)[\w/$\"]",
                       r"\.(?:save|delete|update|create|bulk_create)\(", r"\bgit (?:fetch|pull|reset|checkout|clean)\b"):
            self.assertIsNone(re.search(writes, body), writes)
        # .env is only ever loaded for the site's own commands, never shown; nor are the server's keys.
        for shows in (r"cat\s+\S*\.env", r"\benv\s*$", r"printenv", r"authorized_keys\"?\s*\|", r"cat\s+\S*authorized_keys"):
            self.assertIsNone(re.search(shows, body, re.M), shows)
        self.assertIn("/en/how-to-download-twitch-vods/", body)


def minutes(field):
    """The minutes a cron minute (or hour) field fires at: *, */n, a-b/n, a-b or a number."""
    if field == "*":
        return set(range(60))
    spread, _, step = field.partition("/")
    first, last = (0, 59) if spread == "*" else map(int, spread.split("-")) if "-" in spread else (int(spread),) * 2
    return set(range(first, last + 1, int(step or 1)))


class MemoryTests(TestCase):
    """On 14 Oct 2026 a 1 GB server with no swap ran out of memory and the kernel killed the site's
    gunicorn. The update gives it swap, has the kernel stop background work first and starts no more than
    two cron commands in one minute (WorkerThreadsInstallTests: and runs the reader with two jobs)."""

    def test_install_adds_swap_once_before_the_heavy_steps(self):
        text = (DEPLOY / "install.sh").read_text()
        swap = text.index('if [ -z "$(swapon --show --noheadings 2>/dev/null)" ]; then')
        self.assertLess(swap, text.index("pip install"))
        block = text[swap:text.index("sysctl -q -p")]
        self.assertIn("[ ! -f /swapfile ]", block)
        self.assertIn("fallocate -l 1G /swapfile", block)
        self.assertIn("grep -q '^/swapfile ' /etc/fstab ||", block)
        self.assertIn("vm.swappiness=10", block)

    def test_the_kernel_stops_the_reader_before_the_site(self):
        site = (DEPLOY / "ripraptor.service").read_text()
        reader = (DEPLOY / "ripraptor-worker.service").read_text()
        web = int(re.search(r"^OOMScoreAdjust=(-?\d+)$", site, re.M).group(1))
        background = int(re.search(r"^OOMScoreAdjust=(-?\d+)$", reader, re.M).group(1))
        self.assertLess(web, 0)
        self.assertGreater(background, 0)
        self.assertIn("MemorySwapMax=100M", reader)

    def test_no_more_than_two_cron_commands_start_in_one_minute(self):
        starts = {}
        for schedule, command in install_cron():
            minute, hour = schedule.split()[:2]
            for h in (set(range(24)) if hour == "*" else minutes(hour)):
                for m in minutes(minute):
                    starts.setdefault((h, m), []).append(command.split("manage.py ")[1].split()[0])
        crowded = {at: names for at, names in starts.items() if len(names) > 2}
        self.assertEqual(crowded, {})


class OneAddressTests(TestCase):
    """www. forwards permanently to the address without it: serving both, Google indexed the site twice."""

    def test_caddy_sends_www_to_the_bare_domain(self):
        # Read from the file the script writes, so the other domains it can forward are covered too.
        from .tests_install_domain import caddyfile

        for others in ((), ("ripraptor.co.uk",)):
            with self.subTest(others=others):
                caddy = caddyfile("ripraptor.com", *others)
                forwarded, rest = caddy.split("\n}\n", 1)
                names = forwarded.splitlines()[0].rstrip(" {").split(", ")
                self.assertEqual(names[:2], ["www.ripraptor.com", "http://www.ripraptor.com"])
                self.assertNotIn("ripraptor.com", names)
                self.assertEqual(forwarded.splitlines()[1], "    redir https://ripraptor.com{uri} permanent")
                self.assertIn("    reverse_proxy 127.0.0.1:8000", rest[rest.index("ripraptor.com {"):])

    def test_http_www_reaches_the_bare_domain_in_one_hop(self):
        # The owner's speed test (Oct 2026): http://www. went to https://www. (Caddy's own redirect) and only then
        # to https:// on the bare domain. Naming the http:// address sends it straight there; the sample matches.
        install = (DEPLOY / "install.sh").read_text()
        sample = (DEPLOY / "caddy.Caddyfile").read_text()
        self.assertIn('FORWARDED="www.$DOMAIN, http://www.$DOMAIN"', install)
        self.assertIn("www.cardscout.example, http://www.cardscout.example {\n"
                      "    redir https://cardscout.example{uri} permanent\n}", sample)


class SpreadsheetDeployTests(TestCase):
    """A deploy restarts the web app, and the spreadsheet runner it started with it: the update waits for a
    file being made first, so it is never stopped part way and the database is not shrunk or migrated under it."""

    def test_install_waits_for_a_spreadsheet_being_made(self):
        from . import data_jobs

        text = (DEPLOY / "install.sh").read_text()
        self.assertIn('DATA_LOCK="${RIPRAPTOR_CACHE_DIR:-/var/lib/ripraptor/cache}/data-files.lock"', text)
        self.assertEqual(data_jobs.lock_path().name, "data-files.lock")
        wait = text.index('sudo -u ripraptor timeout 1800 flock "$DATA_LOCK" true')
        self.assertGreater(wait, text.index('RIPRAPTOR_CACHE_DIR="$(env_value RIPRAPTOR_CACHE_DIR)"'))
        for later in ("manage.py compact_db", "manage.py migrate", "systemctl restart ripraptor"):
            self.assertLess(wait, text.index(later), later)


class UploadLimitTests(TestCase):
    """Django reads a whole request body before a view can refuse it, so Caddy refuses a body far over the
    largest upload (a 10 MB spreadsheet) before it reaches a web worker."""

    def test_both_caddyfiles_cap_the_request_body_alike(self):
        install = (DEPLOY / "install.sh").read_text()
        written = install[install.index("cat > /etc/caddy/Caddyfile <<CADDY"):install.index("\nCADDY\n")]
        sample = (DEPLOY / "caddy.Caddyfile").read_text()
        cap = "    request_body {\n        max_size 25MB\n    }\n"
        site = written[written.index("\n$DOMAIN {") + 1:]
        self.assertIn(cap, site)
        self.assertIn("    handle {\n        reverse_proxy 127.0.0.1:8000\n    }", site)
        # The sample is what the script writes, with the pictures' lines (MEDIA_BLOCK) in their place.
        self.assertEqual(site.replace("$DOMAIN", "cardscout.example").replace("${MEDIA_BLOCK:-}", media_block()),
                         "\n".join(line for line in sample[sample.index("\ncardscout.example {") + 1:].rstrip("\n")
                                   .splitlines() if not line.startswith("    # Uploaded pictures (between")
                                   and not line.startswith("    # found there goes")))


def media_block(root="/srv/ripraptor"):
    """The lines install.sh adds to Caddy's settings so Caddy hands out uploaded pictures itself, as it writes them."""
    install = (DEPLOY / "install.sh").read_text()
    start = install.index('MEDIA_BLOCK="    # media-start') + len('MEDIA_BLOCK="')
    return install[start:install.index('# media-end"', start) + len("# media-end")].replace('\\"', '"').replace("$DIR", root)


class PicturesFromCaddyTests(TestCase):
    """The owner, 22 Dec 2026, of the games' logos: "they are loading slowly". A page asks for 60 to 90 uploaded
    pictures, and each waited its turn at one of the two web workers. Caddy hands them out itself now."""

    def test_only_files_that_are_there_under_media_come_from_caddy(self):
        block = media_block()
        self.assertIn("path /media/*", block)
        self.assertIn("file {\n            root /srv/ripraptor\n        }", block)   # a missing file is Django's to answer
        self.assertIn("file_server", block)
        self.assertNotIn("browse", block)                                           # a folder is never listed
        for header in ('Cache-Control "public, max-age=604800"', "X-Content-Type-Options nosniff",
                       "Content-Security-Policy \"default-src 'none'; style-src 'unsafe-inline'; sandbox\""):
            self.assertIn(header, block)

    def test_the_cache_time_is_the_one_django_gives(self):
        from web import media

        self.assertIn(f"max-age={media.CACHE_SECONDS}", media_block())

    def test_the_update_leaves_the_lines_out_when_caddy_cannot_read_the_pictures_or_refuses_them(self):
        install = (DEPLOY / "install.sh").read_text()
        self.assertIn('chmod -R a+rX "$DIR/media"', install)
        self.assertIn('sudo -u caddy test -r "$MEDIA_SAMPLE"', install)
        check = install.index("caddy adapt --config /etc/caddy/Caddyfile")
        self.assertLess(check, install.index("systemctl reload caddy"))
        self.assertIn("sed -i '/# media-start/,/# media-end/d' /etc/caddy/Caddyfile", install)

    def test_caddy_accepts_the_settings_and_serves_only_the_pictures(self):
        import shutil
        import subprocess
        import tempfile
        from pathlib import Path

        if not shutil.which("caddy"):
            self.skipTest("Caddy is not installed here")
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "Caddyfile"
            config.write_text("http://127.0.0.1:8799 {\n" + media_block(folder)
                              + "\n    handle {\n        reverse_proxy 127.0.0.1:8000\n    }\n}\n")
            done = subprocess.run(["caddy", "adapt", "--config", str(config), "--adapter", "caddyfile"],
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn('"file_server"', done.stdout)

    def test_banners_are_made_small_before_the_pages_are_built(self):
        install = (DEPLOY / "install.sh").read_text()
        self.assertLess(install.index("manage.py shrink_banners"), install.index("manage.py warm_pages"))


class CronTests(TestCase):
    def test_install_sh_and_crontab_carry_identical_cron_lines(self):
        installed = install_cron()
        self.assertEqual(len(installed), 27)
        self.assertEqual(installed, file_cron())

    def test_shopify_barcodes_are_read_hourly_on_their_own_lock_at_a_minute_of_their_own(self):
        # Shopify's product list carries no barcode; each product's own data does (catalogue/shop_barcodes.py).
        lines = [(schedule, command) for schedule, command in install_cron() if "read_barcodes" in command]
        self.assertEqual(lines, [("35 * * * *", "timeout -k 30 600 flock -n /tmp/ripraptor-barcodes.lock "
                                                ".venv/bin/python manage.py read_barcodes")])
        # No other command starts at 35 past.

        def minutes(field):
            found = set()
            for part in field.split(","):
                span, _slash, step = part.partition("/")
                low, high = (0, 59) if span == "*" else (int(span.split("-")[0]), int(span.split("-")[-1]))
                if not step and span != "*" and "-" not in span:
                    high = low
                found |= set(range(low, high + 1, int(step or 1)))
            return found

        clash = [schedule for schedule, command in install_cron()
                 if "read_barcodes" not in command and 35 in minutes(schedule.split()[0])]
        self.assertEqual(clash, [])

    def test_delivery_is_read_weekly_for_every_shop_and_daily_where_still_unknown(self):
        lines = [(schedule, command) for schedule, command in install_cron() if "check_delivery" in command]
        self.assertEqual([schedule for schedule, _ in lines], ["30 3 * * 0", "30 4 * * *"])
        self.assertTrue(lines[0][1].endswith("check_delivery --apply"))
        # The daily one waits a while for a shop read to finish, and otherwise tries the next day.
        self.assertRegex(lines[1][1], r"^flock -w \d+ /tmp/ripraptor-import\.lock timeout .*check_delivery --apply --unknown$")

    def test_both_files_load_the_settings_before_every_command(self):
        for name, block in (("install.sh", install_block()), ("crontab", (DEPLOY / "crontab").read_text())):
            commands = [SCHEDULE.match(raw.strip()).group(2) for raw in block.splitlines() if "manage.py" in raw]
            self.assertEqual(len(commands), 27, name)
            for command in commands:
                self.assertRegex(command, PREFIX, name)

    def test_every_cron_line_has_a_timeout_wrapper(self):
        seen = set()
        for schedule, command in install_cron():
            for part in re.split(r" && |; ", re.sub(r"^(flock \S+ \S+) sh -c '(.*)'$", r"\1 \2", command)):
                # A flock may come first, so its wait is not counted; see the tests below.
                found = re.match(r"(?:RIPRAPTOR_NICE=0 |flock (?:-n |-w \d+ )?\S+ )*timeout -k (\d+) (\d+) .*manage\.py (\w+)", part)
                self.assertIsNotNone(found, f"No timeout before: {part}")
                kill, seconds, name = int(found.group(1)), int(found.group(2)), found.group(3)
                self.assertEqual(seconds, TIMEOUTS[name], name)
                if schedule.split()[0].endswith("/10"):
                    # Killed outright before the next run ten minutes later starts.
                    self.assertLess(seconds + kill, 600, name)
                if name == "warm_pages":
                    # Killed outright before the next run five minutes later starts.
                    self.assertLess(seconds + kill, 300, name)
                seen.add(name)
        self.assertEqual(seen, set(TIMEOUTS))

    def test_a_blocking_lock_wait_does_not_count_against_the_timeout(self):
        blocking = []
        for _, command in install_cron():
            for part in command.split(" && "):
                lock = re.search(r"flock (-\w+ )?(\d+ )?(/\S+)", part)
                if lock and not lock.group(1):
                    # flock waits without a limit, then starts the timeout once it holds the lock.
                    self.assertRegex(part, r"^flock /\S+ timeout -k \d+ \d+ \.venv/bin/python manage\.py ", part)
                    blocking.append(re.search(r"manage\.py (\w+)", part).group(1))
        self.assertEqual(sorted(blocking), ["check_delivery", "snapshot_daily_prices"])

    @skipUnless(shutil.which("flock") and shutil.which("timeout"), "needs flock and timeout")
    def test_the_snapshot_line_runs_after_a_lock_held_longer_than_its_limit(self):
        """The real snapshot line, scaled down: the lock is held 2 s and the limit is 1 s."""
        line = next(command for _, command in install_cron() if "snapshot_daily_prices" in command)
        with tempfile.TemporaryDirectory() as folder:
            lock = Path(folder) / "import.lock"
            command = (
                line.replace("/tmp/ripraptor-import.lock", str(lock))
                .replace("timeout -k 60 1800", "timeout -k 1 1")
                .replace(".venv/bin/python manage.py snapshot_daily_prices", "echo SNAPSHOT_RAN")
            )
            self.assertIn("echo SNAPSHOT_RAN", command)
            with open(lock, "w") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                started = time.monotonic()
                waiter = subprocess.Popen(["sh", "-c", command], stdout=subprocess.PIPE, text=True)
                time.sleep(2)
                fcntl.flock(held, fcntl.LOCK_UN)
            out, _ = waiter.communicate(timeout=20)
        self.assertEqual(waiter.returncode, 0)
        self.assertEqual(out.strip(), "SNAPSHOT_RAN")
        self.assertGreaterEqual(time.monotonic() - started, 2)

    @skipUnless(shutil.which("flock") and shutil.which("timeout"), "needs flock and timeout")
    def test_tidy_waits_for_a_read_holding_the_import_lock(self):
        """The real tidy_all line, scaled down: a read holds the import lock for 2 s and tidy runs after it."""
        line = next(command for _, command in install_cron() if "tidy_all" in command)
        with tempfile.TemporaryDirectory() as folder:
            lock = Path(folder) / "import.lock"
            command = (
                line.replace("/tmp/ripraptor-import.lock", str(lock))
                .replace("/tmp/ripraptor-tidy.lock", str(Path(folder) / "tidy.lock"))
                .replace(".venv/bin/python manage.py tidy_all", "echo TIDY_RAN")
            )
            self.assertIn("echo TIDY_RAN", command)
            with open(lock, "w") as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                started = time.monotonic()
                waiter = subprocess.Popen(["sh", "-c", command], stdout=subprocess.PIPE, text=True)
                time.sleep(2)
                self.assertIsNone(waiter.poll())
                fcntl.flock(held, fcntl.LOCK_UN)
            out, _ = waiter.communicate(timeout=20)
        self.assertEqual((waiter.returncode, out.strip()), (0, "TIDY_RAN --part ready\nTIDY_RAN --part products\nTIDY_RAN --part rest"))
        self.assertGreaterEqual(time.monotonic() - started, 2)
        # In an hour the products are not due, the first part fails: no wait for the lock, and the rest still runs.
        skipped = line.replace("/tmp/ripraptor-tidy.lock", "/dev/null")
        skipped = re.sub(r"\S+python manage\.py tidy_all --part ready", "false", skipped)
        skipped = skipped.replace(".venv/bin/python manage.py tidy_all", "echo TIDY_RAN")
        done = subprocess.run(["sh", "-c", skipped], capture_output=True, text=True, timeout=20)
        self.assertEqual(done.stdout.strip(), "TIDY_RAN --part rest")

    def test_the_hourly_import_takes_the_lock_itself_once_it_knows_it_will_read(self):
        """Waiting in flock before the command had looked whether the reader was alive made the reader start no read
        until every read in flight had ended, at the top of each hour, for a command that then did nothing (the owner's
        log, 15 Dec 2026: "Reads have waited 5 minutes for the import lock" at ten past every hour)."""
        hourly = [command for schedule, command in install_cron() if schedule == "0 * * * *"]
        self.assertIn("manage.py import_prices --due --if-worker-dead 30 --lock 1800", hourly[0])
        self.assertNotIn("flock", hourly[0])

    def test_the_import_lock_is_asked_for_only_after_the_reader_is_found_dead(self):
        from datetime import timedelta

        from catalogue import worker
        from catalogue.management.commands import import_prices
        from catalogue.models import WorkerState

        with tempfile.TemporaryDirectory() as folder:
            lock = str(Path(folder) / "import.lock")
            with mock.patch.object(worker, "IMPORT_LOCK", lock):
                # The reader is alive: nothing is read and the lock is never touched.
                WorkerState.objects.update_or_create(pk=1, defaults={"heartbeat_at": timezone.now()})
                out = StringIO()
                call_command("import_prices", "--due", "--if-worker-dead", "30", "--lock", "5", stdout=out)
                self.assertIn("The background reader is running", out.getvalue())
                self.assertFalse(Path(lock).exists())
                # Held by another command: it asks again and again, never waiting in flock, then gives up.
                with open(lock, "w") as held:
                    fcntl.flock(held, fcntl.LOCK_EX)
                    waits = []
                    self.assertIsNone(import_prices.take_import_lock(4, sleep=waits.append,
                                                                     clock=lambda: 100.0 + sum(waits)))
                    self.assertEqual(waits, [import_prices.LOCK_POLL_SECONDS] * 2)
                    WorkerState.objects.filter(pk=1).update(heartbeat_at=timezone.now() - timedelta(hours=2))
                    out = StringIO()
                    call_command("import_prices", "--due", "--if-worker-dead", "30", "--lock", "0", stdout=out)
                    self.assertIn("still held the import lock after 0 seconds", out.getvalue())
                # Free: taken, and let go when the run ends.
                out = StringIO()
                call_command("import_prices", "--due", "--if-worker-dead", "30", "--lock", "0", stdout=out)
                self.assertNotIn("still held", out.getvalue())
                fd = import_prices.take_import_lock(0)
                self.assertIsNotNone(fd)
                os.close(fd)

    def test_the_hourly_import_reads_only_the_shops_that_are_due(self):
        hourly = [command for schedule, command in install_cron() if schedule == "0 * * * *"]
        self.assertIn("manage.py import_prices --due ", hourly[0])

    def test_no_import_or_stock_watch_runs_beside_a_live_background_reader(self):
        """Every cron read of the shops is a fallback: none is a bare import_prices or watch_stock."""
        for name, text in (("install.sh", install_block()), ("crontab", (DEPLOY / "crontab").read_text())):
            reads = [line for line in text.splitlines() if re.search(r"manage\.py (import_prices|watch_stock)\b", line)]
            self.assertEqual(len(reads), 2, name)
            for line in reads:
                self.assertIn(" --if-worker-dead 30 ", line, name)
            self.assertIn(" import_prices --due --if-worker-dead 30 ", reads[0], name)
        # install.sh no longer starts an import of its own: the reader reads every shop on its first start.
        text = (DEPLOY / "install.sh").read_text()
        self.assertEqual(len(re.findall(r"manage\.py import_prices", text)), 1)
        self.assertNotIn("nohup", text)

    def test_tidy_runs_hourly_on_its_own_lock_and_the_reader_is_checked_and_backed_up(self):
        lines = dict((command.split("manage.py ")[1].split()[0], (schedule, command)) for schedule, command in install_cron())
        self.assertEqual(lines["tidy_all"][0], "5 * * * *")
        # Tidying merges and moves products, so it waits for the reads in flight and none starts while it runs.
        self.assertIn(
            "flock -n /tmp/ripraptor-tidy.lock sh -c 'RIPRAPTOR_NICE=0 timeout -k 60 1500 .venv/bin/python manage.py "
            "tidy_all --part ready && RIPRAPTOR_NICE=0 flock -w 1800 /tmp/ripraptor-import.lock timeout -k 60 1500 "
            ".venv/bin/python manage.py tidy_all --part products; ",
            lines["tidy_all"][1],
        )
        # Only that part: the rest runs after it with the lock free, so shops are read beside it.
        self.assertTrue(lines["tidy_all"][1].split("; ")[1].startswith("timeout -k 60 1500 .venv/bin/python manage.py "
                                                                       "tidy_all --part rest'"))
        self.assertNotIn("tidy_all", lines["import_prices"][1])
        self.assertEqual(lines["check_worker"][0], "20 * * * *")
        self.assertEqual(lines["backup_db"][0], "40 0 * * *")
        self.assertIn("backup_db --keep 5", lines["backup_db"][1])
        # The stock alerts never depend on the reader.
        self.assertNotIn("--if-worker-dead", lines["send_stock_alerts"][1])
        # The drop reminders run every 15 minutes on their own lock, at minutes no other command starts on.
        self.assertEqual(lines["send_drop_alerts"][0], "9-59/15 * * * *")
        self.assertIn("flock -n /tmp/ripraptor-drops.lock .venv/bin/python manage.py send_drop_alerts", lines["send_drop_alerts"][1])
        self.assertNotIn("--if-worker-dead", lines["send_drop_alerts"][1])
        # The watchlist's search alerts likewise, every 15 minutes at 4 past, on their own lock.
        self.assertEqual(lines["send_search_alerts"][0], "4-59/15 * * * *")
        self.assertIn("flock -n /tmp/ripraptor-search-alerts.lock .venv/bin/python manage.py send_search_alerts",
                      lines["send_search_alerts"][1])
        self.assertNotIn("--if-worker-dead", lines["send_search_alerts"][1])
        # The Discord posts every ten minutes at 8 past, a minute no other command starts on, on their own lock.
        self.assertEqual(lines["post_discord"][0], "8-58/10 * * * *")
        self.assertIn("flock -n /tmp/ripraptor-discord.lock .venv/bin/python manage.py post_discord", lines["post_discord"][1])

    def test_the_scheduled_jobs_have_a_processor_ceiling_the_owner_can_move(self):
        # The owner, 16 Dec 2026: scheduled jobs at 47% of both processors, the reader held ("cap CPU").
        text = (DEPLOY / "install.sh").read_text()
        start = text.index('JOBS_CPU="$(env_value RIPRAPTOR_JOBS_CPU_PERCENT)"')
        block = text[start:text.index("\nfi\n", start) + len("\nfi\n")]
        self.assertGreater(start, text.index("| crontab -u ripraptor -"))     # once the jobs are installed
        with tempfile.TemporaryDirectory() as folder:
            said = Path(folder) / "said"
            for value, quota in (("", "60%"), ("80", "80%"), ("400", "400%"), ("5", "60%"), ("500", "60%"),
                                 ("half", "60%"), ("80%", "60%"), ("80; touch hacked", "60%"), ("-20", "60%")):
                said.write_text("")
                script = ("env_value() { printf '%s' \"$VALUE\"; }\n"
                          f"systemctl() {{ [ \"$1\" = cat ] || printf '%s\\n' \"$*\" >> {said}; }}\n" + block)
                subprocess.run(["bash", "-c", script], cwd=folder, check=True, env={**os.environ, "VALUE": value})
                self.assertEqual(said.read_text(), f"set-property cron.service CPUQuota={quota} CPUWeight=20\n", value)
                self.assertFalse((Path(folder) / "hacked").exists())
            # A server whose cron is not a service of that name is left alone, and a refusal never stops the update.
            said.write_text("")
            script = "env_value() { :; }\nsystemctl() { return 1; }\n" + block + "echo carried on\n"
            done = subprocess.run(["bash", "-ec", script], cwd=folder, check=True, capture_output=True, text=True)
            self.assertEqual(done.stdout, "carried on\n")
            script = ("env_value() { :; }\nsystemctl() { [ \"$1\" = cat ]; }\n" + block + "echo carried on\n")
            done = subprocess.run(["bash", "-ec", script], cwd=folder, check=True, capture_output=True, text=True)
            self.assertIn("could not be set; carrying on.\ncarried on\n", done.stdout)

    def test_the_reader_has_a_processor_ceiling_the_owner_can_move(self):
        # The owner, 28 Nov 2026, with a second processor added: "here we are cpu sitting at 99 percent again".
        unit = (DEPLOY / "ripraptor-worker.service").read_text()
        self.assertEqual(re.findall(r"^CPUQuota=(.*)$", unit, re.M), ["50%"])
        text = (DEPLOY / "install.sh").read_text()
        start = text.index('WORKER_CPU="$(env_value RIPRAPTOR_WORKER_CPU_PERCENT)"')
        block = text[start:text.index("esac\n", start) + len("esac\n")]
        # Applied to the copy systemd reads, after it is copied and before systemd reads it again.
        self.assertGreater(start, text.index("cp deploy/ripraptor-worker.service /etc/systemd/system/"))
        self.assertLess(start, text.index("systemctl daemon-reload", start))
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "ripraptor-worker.service"
            for value, quota in (("", "50%"), ("80", "80%"), ("400", "400%"), ("5", "50%"), ("500", "50%"),
                                 ("half", "50%"), ("80%", "50%"), ("80; touch hacked", "50%"), ("-20", "50%")):
                copy.write_text(unit)
                script = ("env_value() { printf '%s' \"$VALUE\"; }\n"
                          + block.replace("/etc/systemd/system/ripraptor-worker.service", str(copy)))
                subprocess.run(["bash", "-c", script], cwd=folder, check=True, env={**os.environ, "VALUE": value})
                self.assertEqual(re.findall(r"^CPUQuota=(.*)$", copy.read_text(), re.M), [quota], value)
                self.assertEqual(sorted(path.name for path in Path(folder).iterdir()), ["ripraptor-worker.service"])

    def test_scheduled_jobs_give_way_to_the_website(self):
        import manage

        for name, text in (("install.sh", install_block()), ("crontab", (DEPLOY / "crontab").read_text())):
            with self.subTest(file=name):
                self.assertIn("PYTHONUNBUFFERED=1\nRIPRAPTOR_NICE=10\n", text)
        asked = []
        self.assertEqual(manage.lower_priority({"RIPRAPTOR_NICE": "10"}, nice=asked.append), 10)
        self.assertEqual(asked, [10])
        # The website and a command run by hand set nothing; a bad value changes nothing and stops nothing.
        for value in ("", "0", "20", "-5", "ten", "10; reboot"):
            self.assertEqual(manage.lower_priority({"RIPRAPTOR_NICE": value}, nice=asked.append), 0, value)
        self.assertEqual(manage.lower_priority({}, nice=asked.append), 0)
        self.assertEqual(asked, [10])

        def refused(by):
            raise OSError("not permitted")

        self.assertEqual(manage.lower_priority({"RIPRAPTOR_NICE": "10"}, nice=refused), 0)
        # Neither the site's own service nor the reader's is given it: the reader has its own Nice.
        for unit in ("ripraptor.service", "ripraptor-worker.service"):
            self.assertNotIn("RIPRAPTOR_NICE", (DEPLOY / unit).read_text())

    def test_the_worker_unit_restarts_it_under_a_watchdog_and_install_starts_it(self):
        unit = (DEPLOY / "ripraptor-worker.service").read_text()
        for setting in ("Type=notify", "WatchdogSec=180", "MemoryMax=32%", "Restart=always", "RestartSec=10",
                        "StartLimitIntervalSec=0", "Nice=10", "KillSignal=SIGINT", "TimeoutStopSec=60",
                        "User=ripraptor", "EnvironmentFile=/srv/ripraptor/.env", "manage.py run_worker"):
            self.assertIn(setting, unit)
        text = (DEPLOY / "install.sh").read_text()
        self.assertIn("cp deploy/ripraptor-worker.service /etc/systemd/system/", text)
        self.assertIn("systemctl restart ripraptor-worker", text)
        # Restarted after the migration, so the new code never runs on the old tables.
        self.assertGreater(text.index("systemctl restart ripraptor-worker"), text.index("manage.py migrate"))

    def test_install_backs_up_with_backup_db_not_cp(self):
        text = (DEPLOY / "install.sh").read_text()
        self.assertIn("manage.py backup_db --keep 5", text)
        self.assertNotRegex(text, r"\bcp\b[^\n]*db\.sqlite3")

    def test_install_empties_the_shared_cache_after_migrate_and_the_restart(self):
        """The cache folder outlives a restart, so the new code must not read lists the old code pickled. Each update
        has a folder of its own since 21 Dec 2026 (ripraptor/caching.py); this is what an update that could not name
        its folder still does."""
        from django.core.cache import cache
        from django.core.cache.backends.filebased import FileBasedCache

        text = (DEPLOY / "install.sh").read_text()
        # Under the update's time limit ($STEP), like every step run while the reader is stopped.
        found = re.search(r"^ *site \$STEP \.venv/bin/python manage\.py shell -c '([^']+)'$", text, re.M)
        self.assertIsNotNone(found, "install.sh does not empty the cache")
        self.assertGreater(found.start(), text.index("manage.py migrate"))
        self.assertGreater(found.start(), text.index("systemctl restart ripraptor"))

        # The command it runs empties a file cache that another process filled.
        folder = tempfile.mkdtemp(prefix="ripraptor-cache-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        old_worker = FileBasedCache(folder, {})
        old_worker.set("web:home-lists:v4", "lists pickled by the old code", 300)
        with override_settings(CACHES={"default": {
            "BACKEND": "django.core.cache.backends.filebased.FileBasedCache", "LOCATION": folder,
        }}):
            self.assertEqual(cache.get("web:home-lists:v4"), "lists pickled by the old code")
            call_command("shell", command=found.group(1), stdout=StringIO())
        self.assertIsNone(FileBasedCache(folder, {}).get("web:home-lists:v4"))


class BackupTests(TestCase):
    def test_backup_db_writes_a_file_that_opens_with_the_same_product_count(self):
        with file_database() as path, tempfile.TemporaryDirectory() as folder:
            product_set = make_set(make_game())
            for n in range(3):
                make_product(product_set, name=f"Prismatic Evolutions Booster {n}", slug=f"pev-{n}")
            out = StringIO()
            call_command("backup_db", dir=folder, stdout=out)
            copies = list(Path(folder).glob("*.bak"))
            self.assertEqual(len(copies), 1)
            self.assertTrue(copies[0].name.startswith(f"{path.name}."))
            self.assertEqual(rows_in_file(copies[0], "catalogue_product"), 3)
            self.assertEqual(rows_in_file(copies[0], "catalogue_product"), rows_in_file(path, "catalogue_product"))
            with closing(sqlite3.connect(copies[0])) as copy:
                self.assertEqual(copy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(list(Path(folder).glob("*.part")), [])
            self.assertIn("Backed up to", out.getvalue())

    def test_backup_db_keeps_only_the_newest_five(self):
        with file_database() as path, tempfile.TemporaryDirectory() as folder:
            old = timezone.now() - datetime.timedelta(days=10)
            for days in range(6):
                (Path(folder) / backup_name(path, old + datetime.timedelta(days=days))).write_bytes(b"")
            other = Path(folder) / "something-else.bak"
            other.write_bytes(b"")
            call_command("backup_db", dir=folder, keep=5, stdout=StringIO())
            kept = sorted(p.name for p in Path(folder).glob(f"{path.name}.*.bak"))
            self.assertEqual(len(kept), 5)
            self.assertEqual(kept[-1], backup_name(path))
            self.assertNotIn(backup_name(path, old), kept)
            self.assertTrue(other.exists())   # files that are not this database's backups are left alone

    def test_default_folder_is_backups_beside_the_database(self):
        with file_database() as path:
            call_command("backup_db", stdout=StringIO())
            self.assertEqual(len(list((path.parent / "backups").glob("*.bak"))), 1)

    def test_an_in_memory_database_is_refused(self):
        with self.assertRaises(CommandError):
            call_command("backup_db", dir=tempfile.gettempdir(), stdout=StringIO())

    def test_the_name_sorts_by_time(self):
        self.assertRegex(backup_name("/var/lib/ripraptor/db.sqlite3"), r"^db\.sqlite3\.\d{8}-\d{4}\.bak$")


class CheckpointTests(TestCase):
    def test_snapshot_runs_a_truncate_checkpoint(self):
        fake = mock.MagicMock(vendor="sqlite")
        cursor = fake.cursor.return_value.__enter__.return_value
        cursor.fetchone.return_value = (0, 0, 0)
        with mock.patch.object(snapshot_daily_prices, "connection", fake), mock.patch.object(
            snapshot_daily_prices, "snapshot_all", return_value=4
        ) as snapshot:
            out = StringIO()
            call_command("snapshot_daily_prices", stdout=out)
        snapshot.assert_called_once()
        cursor.execute.assert_called_once_with("PRAGMA wal_checkpoint(TRUNCATE)")
        self.assertIn("Recorded prices for 4 products.", out.getvalue())

    def test_a_busy_checkpoint_is_reported_not_raised(self):
        fake = mock.MagicMock(vendor="sqlite")
        fake.cursor.return_value.__enter__.return_value.fetchone.return_value = (1, 10, 3)
        with mock.patch.object(snapshot_daily_prices, "connection", fake):
            err = StringIO()
            call_command("snapshot_daily_prices", stdout=StringIO(), stderr=err)
        self.assertIn("could not be emptied", err.getvalue())

    def test_the_checkpoint_empties_the_wal_file_on_a_real_database(self):
        with file_database() as path:
            make_game()
            wal = Path(f"{path}-wal")
            self.assertGreater(wal.stat().st_size, 0)
            call_command("snapshot_daily_prices", stdout=StringIO())
            self.assertEqual(wal.stat().st_size, 0)
            self.assertEqual(rows_in_file(path, "catalogue_game"), 1)


class AbandonedRunTests(TestCase):
    def setUp(self):
        self.retailer = make_retailer()
        self.now = timezone.now()

    def run_started(self, hours, retailer=None, **kwargs):
        run = ImportRun.objects.create(retailer=retailer or self.retailer, **kwargs)
        ImportRun.objects.filter(pk=run.pk).update(started_at=self.now - datetime.timedelta(hours=hours))
        return run

    def test_close_abandoned_runs_closes_a_4h_old_run_with_the_fixed_text_and_leaves_a_1h_old_one(self):
        stuck = self.run_started(4)
        running = self.run_started(1)
        finished = self.run_started(5, finished_at=self.now - datetime.timedelta(hours=4))
        self.assertEqual(close_abandoned_runs(now=self.now), 1)
        stuck.refresh_from_db()
        running.refresh_from_db()
        finished.refresh_from_db()
        self.assertEqual(stuck.error, "Stopped before it finished.")
        self.assertEqual(stuck.error, STOPPED)
        self.assertEqual(stuck.finished_at, self.now)
        self.assertFalse(stuck.ok)
        self.assertIsNone(running.finished_at)
        self.assertEqual(running.error, "")
        self.assertEqual(finished.error, "")
        self.assertEqual(finished.finished_at, self.now - datetime.timedelta(hours=4))

    @override_settings(**KEYS)
    def test_a_closed_run_does_not_count_as_todays_ebay_fetch(self):
        make_product(make_set(make_game()), ean="0820650853500")
        marketplace = Retailer.objects.create(
            name="eBay", slug="ebay", website="https://www.ebay.co.uk/", source_type=Retailer.Source.EBAY
        )
        # Cut short four hours ago after posting progress: offers found, never finished.
        self.run_started(4, retailer=marketplace, offers_found=40)
        close_abandoned_runs()
        api = FakeApi([item("Pokemon TCG Prismatic Evolutions Elite Trainer Box", price="79.99")])
        with mock.patch.object(ebay, "http", api), mock.patch.object(ebay, "PAUSE", 0):
            run = run_import(marketplace)
        self.assertTrue(api.searches())
        self.assertEqual(run.error, "")

    def test_import_prices_closes_abandoned_runs_before_reading(self):
        stuck = self.run_started(4)
        seen = []

        def fake_run(retailer, feed_path=None):
            stuck.refresh_from_db()
            seen.append(stuck.error)
            return ImportRun.objects.create(retailer=retailer, finished_at=timezone.now())

        self.retailer.source_type = Retailer.Source.SHOPIFY
        self.retailer.source_url = "https://harbour.example/"
        self.retailer.save()
        out = StringIO()
        with mock.patch("catalogue.management.commands.import_prices.run_import", fake_run):
            call_command("import_prices", stdout=out)
        self.assertEqual(seen, [STOPPED])
        self.assertIn("Closed 1 earlier runs that stopped before they finished.", out.getvalue())


class ClosedRunInsightsTests(TestCase):
    """A closed run's finished_at is when it was closed, so Insights must not read it as when it ran."""

    def setUp(self):
        self.now = timezone.now()

    def add_run(self, retailer, started_hours, finished_hours=None, **kwargs):
        finished = None if finished_hours is None else self.now - datetime.timedelta(hours=finished_hours)
        return ImportRun.objects.create(
            retailer=retailer, started_at=self.now - datetime.timedelta(hours=started_hours),
            finished_at=finished, **kwargs
        )

    def test_a_closed_ebay_run_is_not_the_last_ebay_run_that_found_offers(self):
        marketplace = Retailer.objects.create(
            name="eBay", slug="ebay", website="https://www.ebay.co.uk/", source_type=Retailer.Source.EBAY
        )
        self.add_run(marketplace, 5, offers_found=40)               # cut short after posting progress
        good = self.add_run(marketplace, 4, 3, offers_found=120)
        self.assertEqual(close_abandoned_runs(now=self.now), 1)
        self.assertEqual(insights.ebay_coverage()["last_run"], good.finished_at)

    def test_shop_health_reports_the_read_that_started_last(self):
        shop = make_retailer(source_type=Retailer.Source.SHOPIFY, source_url="https://harbour.example/")
        self.add_run(shop, 5)                                        # died five hours ago
        good = self.add_run(shop, 4, 3.5)
        close_abandoned_runs(now=self.now)
        health = {row["name"]: row for row in insights.report(30)["shops_health"]}[shop.name]
        self.assertEqual(health["last_ok"], good.finished_at)
        self.assertEqual(health["problem"], "")

    def test_a_closed_run_that_is_the_latest_still_shows_as_the_problem(self):
        shop = make_retailer(source_type=Retailer.Source.SHOPIFY, source_url="https://harbour.example/")
        self.add_run(shop, 5, 4.5)
        self.add_run(shop, 4)
        close_abandoned_runs(now=self.now)
        health = {row["name"]: row for row in insights.report(30)["shops_health"]}[shop.name]
        self.assertEqual(health["problem"], STOPPED)


class WorkerThreadsInstallTests(TestCase):
    """install.sh gives a small server two reader jobs at once, once, and never changes a value set by hand."""

    def run_line(self, env_text, mem_kb):
        text = (DEPLOY / "install.sh").read_text()
        line = "\n".join(l for l in text.splitlines() if "RIPRAPTOR_WORKER_THREADS" in l and " .env" in l
                         and not l.startswith("#"))
        folder = Path(tempfile.mkdtemp(prefix="ripraptor-install-test-"))
        self.addCleanup(shutil.rmtree, folder, True)
        (folder / ".env").write_text(env_text)
        (folder / "meminfo").write_text(f"MemTotal:       {mem_kb} kB\nMemFree:        1000 kB\n")
        line = line.replace("/proc/meminfo", str(folder / "meminfo"))
        subprocess.run(["bash", "-euo", "pipefail", "-c", line], cwd=folder, check=True)
        return (folder / ".env").read_text()

    def test_a_server_under_1_gb_gets_two_threads(self):
        self.assertIn("RIPRAPTOR_WORKER_THREADS=2", self.run_line("DJANGO_DEBUG=0\n", 480000))

    def test_a_1_gb_server_gets_two_threads_too(self):
        # A "1 GB" droplet reports about 984,000 kB; with three jobs its reader hit 300 MB eight times a night.
        self.assertIn("RIPRAPTOR_WORKER_THREADS=2", self.run_line("DJANGO_DEBUG=0\n", 985000))

    def test_a_2_gb_server_keeps_the_default(self):
        self.assertNotIn("RIPRAPTOR_WORKER_THREADS", self.run_line("DJANGO_DEBUG=0\n", 2000000))

    def test_a_value_set_by_hand_stays(self):
        env = self.run_line("RIPRAPTOR_WORKER_THREADS=3\n", 480000)
        self.assertEqual(env.count("RIPRAPTOR_WORKER_THREADS"), 1)
        self.assertIn("RIPRAPTOR_WORKER_THREADS=3", env)
        self.assertIn("RIPRAPTOR_WORKER_THREADS=4", self.run_line("RIPRAPTOR_WORKER_THREADS=4\n", 2000000))

    def test_a_server_resized_to_2_gb_loses_the_two_written_for_it(self):
        # The owner's 1 GB server, resized: the next update lets its reader run three jobs at once.
        env = self.run_line("DJANGO_DEBUG=0\nRIPRAPTOR_WORKER_THREADS=2\n", 2000000)
        self.assertNotIn("RIPRAPTOR_WORKER_THREADS", env)
        self.assertIn("DJANGO_DEBUG=0", env)
        # Still 1 GB: it keeps its two.
        self.assertIn("RIPRAPTOR_WORKER_THREADS=2", self.run_line("RIPRAPTOR_WORKER_THREADS=2\n", 985000))

    def test_the_update_says_how_many_jobs_the_reader_runs(self):
        # So the owner can see a resize took effect from the update's own output.
        text = (DEPLOY / "install.sh").read_text()
        [line] = [l for l in text.splitlines() if l.startswith('echo "The background reader runs')]
        folder = Path(tempfile.mkdtemp(prefix="ripraptor-install-test-"))
        self.addCleanup(shutil.rmtree, folder, True)
        (folder / "meminfo").write_text("MemTotal:       2000000 kB\n")
        line = line.replace("/proc/meminfo", str(folder / "meminfo"))
        said = subprocess.run(["bash", "-euo", "pipefail", "-c", line], check=True, capture_output=True, text=True).stdout
        self.assertEqual(said.strip(), "The background reader runs up to 6 jobs at once on this server's 1953 MB of memory.")

    def test_it_is_written_before_the_reader_starts(self):
        text = (DEPLOY / "install.sh").read_text()
        self.assertLess(text.index("grep -q RIPRAPTOR_WORKER_THREADS"), text.index("systemctl restart ripraptor-worker"))


class CommandMethodTests(TestCase):
    """A command's own method named like one of Django's (check, execute) replaces it: check_delivery's check()
    took the place of Django's system checks, so every run from cron or the console stopped before it began, while
    the tests, which call commands without those checks, passed."""

    ALLOWED = {"handle", "add_arguments", "help", "requires_system_checks", "requires_migrations_checks",
               "output_transaction", "suppressed_base_arguments", "leave_locale_alone", "stealth_options"}

    def test_no_command_replaces_a_method_django_calls(self):
        from importlib import import_module

        from django.core.management import get_commands
        from django.core.management.base import BaseCommand

        ours = {name: app for name, app in get_commands().items() if app in ("catalogue", "web", "content", "inbox")}
        self.assertIn("check_delivery", ours)
        clashes = []
        for name, app in ours.items():
            command = import_module(f"{app}.management.commands.{name}").Command
            for attribute in vars(command):
                if attribute in self.ALLOWED or attribute.startswith("__"):
                    continue
                if hasattr(BaseCommand, attribute):
                    clashes.append(f"{name}.{attribute}")
        self.assertEqual(clashes, [])

    def test_check_delivery_runs_with_djangos_checks(self):
        out = StringIO()
        call_command("check_delivery", "no-such-shop", skip_checks=False, stdout=out, stderr=StringIO())


class SharedFileCacheTests(TestCase):
    """The shared cache's backend (ripraptor/filecache.py): a cache file this process may not read is a miss, not an
    error. On 10 Nov 2026 a command run on the console as root kept the Pokémon and Magic pages as root's files, and
    the site, which runs as its own user, answered 500 for them until the next update emptied the cache."""

    def setUp(self):
        from ripraptor.filecache import SharedFileCache

        self.folder = tempfile.mkdtemp(prefix="ripraptor-shared-cache-test-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.cache = SharedFileCache(self.folder, {})

    def unreadable(self, key):
        """Reads of ``key``'s file fail as they do for a file another user wrote (mode 600): the tests may run as
        root, who can read anything, so the refusal is put in by hand."""
        import builtins

        path, real = self.cache._key_to_file(key), builtins.open

        def refuse(name, mode="r", *args, **kwargs):
            if name == path and ("r" in mode or "+" in mode):
                raise PermissionError(13, "Permission denied", name)
            return real(name, mode, *args, **kwargs)

        return mock.patch("builtins.open", side_effect=refuse)

    def test_the_site_uses_it_for_the_shared_folder(self):
        from ripraptor.caching import shared_caches
        from ripraptor.filecache import SharedFileCache

        found = shared_caches(self.folder)["default"]
        self.assertEqual(found["BACKEND"], "ripraptor.filecache.SharedFileCache")
        from django.core.cache.backends.filebased import FileBasedCache

        self.assertTrue(issubclass(SharedFileCache, FileBasedCache))   # web/listcache.py looks for the file cache

    def test_an_entry_it_cannot_read_is_missing_and_django_would_have_raised(self):
        from django.core.cache.backends.filebased import FileBasedCache

        self.cache.set("page:/games/pokemon/", {"body": "kept by root"}, 300)
        with self.unreadable("page:/games/pokemon/"):
            with self.assertRaises(PermissionError):
                FileBasedCache(self.folder, {}).get("page:/games/pokemon/")   # what took the pages down
            self.assertIsNone(self.cache.get("page:/games/pokemon/"))
            self.assertEqual(self.cache.get("page:/games/pokemon/", "built again"), "built again")
            self.assertFalse(self.cache.has_key("page:/games/pokemon/"))
            self.assertFalse(self.cache.touch("page:/games/pokemon/", 300))

    def test_the_site_then_writes_its_own_copy_over_it(self):
        self.cache.set("game-counts:1", (5772, 1901, 101), None)
        with self.unreadable("game-counts:1"):
            # A miss, so the page builds the entry and keeps it: add and set replace the file.
            self.assertTrue(self.cache.add("game-counts:1", (5772, 1909, 100), None))
        self.assertEqual(self.cache.get("game-counts:1"), (5772, 1909, 100))

    @skipUnless(hasattr(__import__("os"), "geteuid") and __import__("os").geteuid() != 0,
                "root can read any file, so there is nothing to refuse")
    def test_a_file_only_its_writer_may_read_for_real(self):
        import os

        self.cache.set("key", "kept by another user", 300)
        path = self.cache._key_to_file("key")
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
        self.assertIsNone(self.cache.get("key"))
        self.assertFalse(self.cache.has_key("key"))

    def test_entries_it_can_read_work_as_ever(self):
        self.cache.set("a", [1, 2, 3], 300)
        self.assertEqual(self.cache.get("a"), [1, 2, 3])
        self.assertTrue(self.cache.has_key("a"))
        self.assertTrue(self.cache.touch("a", 300))
        self.assertIsNone(self.cache.get("missing"))
        self.cache.delete("a")
        self.assertIsNone(self.cache.get("a"))
