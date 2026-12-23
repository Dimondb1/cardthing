"""Server health (catalogue/server_health.py, web/server_health.py): the processors, memory and disk sampled each
minute by the background reader, an Admin page, a notice when the processors stay busy, and the reader easing off.
The owner, 25 Nov 2026: "the server is running at 99% cpu how do we ensure that we monitor this from the ripraptor
admin"."""

from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from catalogue import server_health, worker
from catalogue.models import ServerSample
from catalogue.server_health import JOBS, OTHER, READER, WEB_SERVER, WEBSITE, Reading, Sampler

STAT = "cpu  {user} 0 {system} {idle} 0 0 0 0 0 0\ncpu0 1 2 3 4\n"
MEMINFO = "MemTotal:        2000000 kB\nMemFree:          100000 kB\nMemAvailable:     500000 kB\n"


def proc_stat(pid, name, ticks):
    """A /proc/<pid>/stat line with ``ticks`` of user time and none of system time."""
    rest = ["S"] + ["0"] * 10 + [str(ticks), "0"] + ["0"] * 30
    return f"{pid} ({name}) " + " ".join(rest)


class FakeProc:
    """Stands in for /proc: the processors' totals and each process's ticks, moved on by the test."""

    def __init__(self):
        self.busy, self.idle = 1000, 9000
        self.procs = {1: (WEBSITE, 100), 2: (READER, 500)}

    def read(self, path):
        if path == "/proc/stat":
            return STAT.format(user=self.busy, system=0, idle=self.idle)
        if path == "/proc/meminfo":
            return MEMINFO
        if path == "/proc/loadavg":
            return "1.50 1.20 1.00 2/300 999"
        return None

    def sampler(self):
        return Sampler(read=self.read, procs=lambda: dict(self.procs), cpus=lambda: 2, disk=lambda: 41)


class ReadingTests(TestCase):
    def test_reading_linux_files(self):
        self.assertEqual(server_health.cpu_times("cpu  10 5 20 60 5 0 0 0 0 0\n"), (35, 100))
        # A name with spaces and brackets is read past.
        line = proc_stat(7, "python (manage) x", 42)
        self.assertEqual(server_health.process_ticks(line), 42)
        self.assertIsNone(server_health.process_ticks("broken"))
        self.assertEqual(server_health.memory_mb(MEMINFO), (1465, 1953))
        self.assertEqual(server_health.load_average("0.42 0.3 0.2 1/2 3"), 0.42)

    def test_programs_by_command_line(self):
        program = server_health.program_for
        self.assertEqual(program(["/srv/ripraptor/.venv/bin/python", "-m", "gunicorn", "ripraptor.wsgi"]), WEBSITE)
        self.assertEqual(program([".venv/bin/python", "manage.py", "run_worker"]), READER)
        self.assertEqual(program([".venv/bin/python", "manage.py", "refresh_bands"]), JOBS)
        self.assertEqual(program(["/usr/bin/caddy", "run"]), WEB_SERVER)
        self.assertEqual(program(["/usr/sbin/sshd"]), OTHER)
        self.assertEqual(program([]), OTHER)

    def test_reading_this_server(self):
        # On the machine the tests run on: a sample a moment after the first, within range.
        sampler = Sampler()
        self.assertIsNone(sampler.take())
        reading = sampler.take()
        if reading is not None:   # a clock that did not move between the two gives none
            self.assertTrue(0 <= reading.cpu <= 100)
            self.assertGreaterEqual(reading.cpus, 1)
            self.assertGreater(reading.memory_total_mb, 0)


class SamplerTests(TestCase):
    def test_the_share_busy_and_by_program_between_two_looks(self):
        proc = FakeProc()
        sampler = proc.sampler()
        self.assertIsNone(sampler.take())   # one look says nothing about a share
        proc.busy += 900
        proc.idle += 100
        proc.procs = {1: (WEBSITE, 300), 2: (READER, 1100), 3: (JOBS, 50)}   # 3 started since
        reading = sampler.take()
        self.assertEqual(reading.cpu, 90.0)
        self.assertEqual(reading.programs[WEBSITE], 20.0)
        self.assertEqual(reading.programs[READER], 60.0)
        self.assertEqual(reading.programs[JOBS], 5.0)
        self.assertEqual((reading.cpus, reading.load, reading.disk_used_percent), (2, 1.5, 41))
        self.assertEqual((reading.memory_used_mb, reading.memory_total_mb), (1465, 1953))

    def test_a_scheduled_job_is_named_beside_the_programs(self):
        # The owner, 16 Dec 2026: scheduled jobs at 47% of the processors and nothing saying which ("name scheduled job").
        self.assertEqual(server_health.job_for([".venv/bin/python", "manage.py", "tidy_all"]), "tidy_all")
        self.assertEqual(server_health.job_for(["/srv/ripraptor/.venv/bin/python", "/srv/ripraptor/manage.py",
                                                "warm_pages", "--due"]), "warm_pages")
        self.assertEqual(server_health.job_for(["python", "manage.py"]), "")
        self.assertEqual(server_health.job_for(["python", "manage.py", "--version"]), "")
        proc = FakeProc()
        sampler = proc.sampler()
        self.assertIsNone(sampler.take())
        proc.busy += 900
        proc.idle += 100
        proc.procs = {1: (WEBSITE, 200, ""), 2: (JOBS, 400, "tidy_all"), 3: (JOBS, 60, "warm_pages"),
                      4: (JOBS, 2, "check_alerts")}
        programs = sampler.take().programs
        self.assertEqual(programs[JOBS], 46.2)
        self.assertEqual(programs["job:tidy_all"], 40.0)
        self.assertEqual(programs["job:warm_pages"], 6.0)
        self.assertNotIn("job:check_alerts", programs)      # too little to name
        # The programs' list leaves the jobs' own lines out, and the jobs' list holds only them.
        self.assertEqual([words for words, _share in server_health.top_programs(programs)],
                         ["Scheduled jobs (hourly and nightly tasks)", "Website (the pages visitors open)"])
        self.assertEqual(server_health.top_jobs(programs), [("tidy_all", 40.0), ("warm_pages", 6.0)])

    def test_no_time_passed_gives_nothing(self):
        proc = FakeProc()
        sampler = proc.sampler()
        sampler.take()
        self.assertIsNone(sampler.take())

    def test_the_meter_averages_over_its_window(self):
        """The reader's look every few seconds (Crawler settings' window): the busy share between the first look in the
        window and the last."""
        seconds, stat = [0.0], ["cpu  0 0 0 0 0 0 0 0 0 0\n"]
        meter = server_health.CpuMeter(read=lambda path: stat[0], clock=lambda: seconds[0])

        def look(after, busy, idle, window=60):
            seconds[0] += after
            user, rest = [int(part) for part in stat[0].split()[1:3]], [int(part) for part in stat[0].split()[4:5]]
            stat[0] = f"cpu  {user[0] + busy} 0 0 {rest[0] + idle} 0 0 0 0 0 0\n"
            meter.look(window)
            return meter.average(window)

        self.assertIsNone(look(0, 0, 0))
        self.assertIsNone(look(5, 50, 50))          # five seconds is too few to go on
        self.assertIsNone(look(5, 50, 50))
        self.assertAlmostEqual(look(5, 50, 50), 50)  # fifteen seconds: half busy
        for _ in range(12):
            look(5, 90, 10)                          # a minute at 90%
        self.assertAlmostEqual(meter.average(60), 90)
        self.assertLessEqual(len(meter.looks), 14)   # only the looks in the window are kept
        self.assertAlmostEqual(look(5, 10, 90, window=10), 50)   # a shorter window sees the last ten seconds only

    def test_a_gap_in_the_looks_is_never_averaged_across(self):
        """The reader's loop waited minutes for a busy database, and its next figure was mostly how busy the server
        had been before the wait."""
        seconds, stat = [0.0], [""]
        meter = server_health.CpuMeter(read=lambda path: stat[0], clock=lambda: seconds[0])

        def look(at, busy, idle):
            seconds[0], stat[0] = at, f"cpu  {busy} 0 0 {idle} 0 0 0 0 0 0\n"
            meter.look(60)
            return meter.average(60)

        look(0, 0, 0)
        self.assertAlmostEqual(look(20, 1900, 100), 95)
        seconds[0] = 120
        self.assertIsNone(meter.average(60))            # an old look says nothing of now
        self.assertIsNone(look(320, 28900, 1100))       # five minutes later: afresh, not across the gap
        self.assertAlmostEqual(look(340, 30100, 1900), 60)

    def test_the_reading_is_taken_from_its_own_thread_and_kept_for_the_pages(self):
        from django.core.cache import cache

        cache.delete(server_health.LIVE_KEY)
        self.addCleanup(cache.delete, server_health.LIVE_KEY)
        now = timezone.now()
        with mock.patch.dict(server_health._kept, {"at": 0.0}):
            server_health.keep_live(61.26)
        cpu, at = server_health.live(None, timezone.now())
        self.assertEqual(cpu, 61.3)
        self.assertLess(abs((at - now).total_seconds()), 5)
        # A minute old, it is not now: read again there and then.
        with mock.patch.object(server_health, "measure", return_value=40.0):
            self.assertEqual(server_health.live(None, now + timedelta(minutes=2))[0], 40.0)

        class Stop(BaseException):
            pass

        looks, meter = [], server_health.CpuMeter(read=lambda path: looks.append(1), clock=lambda: 0)
        with mock.patch("threading.excepthook"):
            meter.keep_looking(lambda: 60, sleep=mock.Mock(side_effect=[None, None, Stop])).join(5)
        self.assertEqual(len(looks), 3)

    def test_measured_here_and_now(self):
        stats = iter(["cpu 100 0 0 100 0 0 0 0", "cpu 160 0 0 140 0 0 0 0"])
        self.assertEqual(server_health.measure(read=lambda path: next(stats), sleep=lambda s: None), 60)
        self.assertIsNone(server_health.measure(read=lambda path: None, sleep=lambda s: None))

    def test_the_meter_gives_nothing_without_proc(self):
        meter = server_health.CpuMeter(read=lambda path: None, clock=lambda: 0)
        meter.look(60)
        self.assertIsNone(meter.average(60))


def sample(at, cpu, **programs):
    return ServerSample.objects.create(at=at, cpu=cpu, cpus=2, load=1.0, memory_used_mb=900, memory_total_mb=1953,
                                       disk_used_percent=40, programs=programs or {READER: cpu * 0.7, WEBSITE: cpu * 0.2})


class BusyTests(TestCase):
    def setUp(self):
        self.now = timezone.now()

    def minutes(self, cpus, start=0):
        """A sample a minute, oldest first, ending ``start`` minutes ago."""
        for i, cpu in enumerate(reversed(cpus)):
            sample(self.now - timedelta(minutes=start + i), cpu)

    def test_busy_after_fifteen_minutes_at_ninety_or_more(self):
        self.minutes([40] * 5 + [95] * 20)
        busy = server_health.busy_now(self.now)
        self.assertEqual(busy.minutes, 19)
        self.assertEqual(busy.cpu, 95)

    def test_one_calm_minute_is_not_busy(self):
        self.minutes([95] * 10 + [60] + [95] * 5)
        self.assertIsNone(server_health.busy_now(self.now))

    def test_a_reader_that_just_started_is_not_busy(self):
        self.minutes([99] * 4)
        self.assertIsNone(server_health.busy_now(self.now))

    def busy_alert(self, threshold=90, minutes=15):
        from catalogue import server_alerts
        from catalogue.models import ServerAlert

        return server_alerts.check_busy(ServerAlert(key="busy", threshold=threshold, minutes=minutes), self.now)

    def test_the_owner_is_told_with_what_is_using_them(self):
        # The email is Server alerts' (catalogue/server_alerts.py), with the owner's own figure and time.
        self.minutes([97] * 16)
        reading = self.busy_alert()
        self.assertEqual(reading.state, "problem")
        self.assertIn("at least 90% busy for 15 minutes", reading.words)
        self.assertIn("background reader 68%", reading.words)
        self.assertEqual(self.busy_alert(threshold=98).state, "ok")

    def test_not_told_when_calm(self):
        self.minutes([30] * 16)
        self.assertEqual(self.busy_alert().state, "ok")
        self.assertEqual(self.busy_alert(threshold=80, minutes=5).state, "ok")

    def test_old_samples_go(self):
        sample(self.now - timedelta(days=8), 50)
        sample(self.now - timedelta(days=6), 50)
        self.assertEqual(server_health.prune(self.now), 1)
        self.assertEqual(ServerSample.objects.count(), 1)


class FakeSampler:
    def __init__(self, cpus):
        self.cpus = list(cpus)

    def take(self):
        cpu = self.cpus.pop(0)
        return Reading(cpu=cpu, cpus=2, load=2.0, memory_used_mb=900, memory_total_mb=1953, disk_used_percent=40,
                       programs={READER: cpu})


class WorkerTests(TestCase):
    def setUp(self):
        self.now = timezone.now()

    def reader(self, sampler):
        return worker.Worker(clock=lambda: self.now, sleep=lambda seconds: None, sampler=sampler)

    def test_the_reader_samples_once_a_minute_with_what_it_was_doing(self):
        reader = self.reader(FakeSampler([50, 92]))
        reader.keep_server_sampled(self.now)
        reader.keep_server_sampled(self.now + timedelta(seconds=30))   # not a minute yet
        self.assertEqual(ServerSample.objects.count(), 1)
        first = ServerSample.objects.get()
        self.assertEqual((first.held, first.jobs, first.shop_requests, first.pages), (False, 0, 0, 0))
        reader.held_since = self.now
        reader.running[1] = worker.Job(worker.Task(worker.SHOP_READ, 1, "shopify", 1, "Read"), self.now, self.now)
        reader.keep_server_sampled(self.now + timedelta(minutes=1))
        latest = ServerSample.objects.order_by("-at").first()
        self.assertEqual((latest.cpu, latest.held, latest.jobs), (92, True, 1))
        self.assertEqual(list(ServerSample.objects.order_by("at").values_list("cpu", flat=True)), [50, 92])

    def test_each_sample_says_what_the_readers_processor_time_went_on(self):
        reader = self.reader(FakeSampler([50, 60]))
        with reader.spent(worker.LISTS):
            sum(i * i for i in range(200000))   # some processor time
        with reader.spent(worker.UPKEEP):
            pass   # none worth a line
        reader.keep_server_sampled(self.now)
        work = ServerSample.objects.get().reader_work
        self.assertEqual(list(work), [worker.LISTS])
        self.assertGreater(work[worker.LISTS], 0)
        # Counted afresh for the next sample.
        reader.keep_server_sampled(self.now + timedelta(minutes=1))
        self.assertEqual(ServerSample.objects.order_by("-at").first().reader_work, {})

    def test_waiting_is_not_processor_time(self):
        import time

        reader = self.reader(None)
        with reader.spent(worker.READS):
            time.sleep(0.05)   # a shop taking its time to answer
        self.assertEqual(reader.take_work(), {})

    def test_a_job_is_counted_under_its_kind_of_work(self):
        reader = self.reader(None)
        reader.executor = worker.InlineExecutor()
        busy = lambda job: sum(i * i for i in range(200000)) > 0   # noqa: E731
        with mock.patch.object(reader, "read_shop", busy), mock.patch.object(reader, "probe_shop", busy):
            reader.run_job(worker.Job(worker.Task(worker.SHOP_READ, 1, "shopify", 1, "Read"), self.now, self.now))
            self.assertEqual(list(reader.take_work()), [worker.READS])
            reader.run_job(worker.Job(worker.Task(worker.PROBE, 1, "shopify", 1, "Check"), self.now, self.now))
            self.assertEqual(list(reader.take_work()), [worker.CHECKS])

    def test_a_failing_sample_never_stops_the_reader(self):
        broken = mock.Mock()
        broken.take.side_effect = OSError("no /proc")
        reader = self.reader(broken)
        with self.assertLogs("catalogue.worker", level="ERROR"):
            reader.keep_server_sampled(self.now)
        self.assertEqual(ServerSample.objects.count(), 0)

    def test_without_a_sampler_nothing_is_sampled(self):
        reader = self.reader(None)
        reader.keep_server_sampled(self.now)
        self.assertEqual(ServerSample.objects.count(), 0)

    def test_the_service_gives_the_website_the_processors_first(self):
        unit = (Path(__file__).resolve().parent.parent / "deploy" / "ripraptor-worker.service").read_text()
        self.assertIn("CPUWeight=20", unit)
        self.assertIn("Nice=10", unit)


class PageTests(TestCase):
    def setUp(self):
        self.now = timezone.now()
        self.user = get_user_model().objects.create_user("owner", password="pw", is_staff=True, is_superuser=True)
        self.client.force_login(self.user)
        self.url = reverse("server_health")

    def test_only_the_owner_and_staff(self):
        self.assertEqual(self.url, "/admin/server/")
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
        editor = get_user_model().objects.create_user("editor", password="pw", is_staff=True)
        from guides.apps import EDITORS

        editor.groups.add(Group.objects.get_or_create(name=EDITORS)[0])
        self.client.force_login(editor)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_before_any_sample(self):
        response = self.client.get(self.url)
        self.assertContains(response, "No samples yet")
        self.assertEqual(response["Cache-Control"], "private, no-store")

    def test_calm(self):
        for i in range(30):
            sample(self.now - timedelta(minutes=i), 35)
        response = self.client.get(self.url)
        self.assertContains(response, "Fine: processors 35% busy")
        self.assertContains(response, "Background reader (reading the shops)")
        self.assertContains(response, '<polyline class="line"')
        self.assertContains(response, "Each hour as a table")
        self.assertContains(response, "Log to copy")

    def test_what_the_readers_share_went_on(self):
        sample(self.now - timedelta(minutes=11), 40)   # a sample from before the reader counted: left out
        self.assertContains(self.client.get(self.url), "Nothing counted yet")
        for i in range(10):
            row = sample(self.now - timedelta(minutes=i), 40)
            row.reader_work = {worker.LISTS: 9.0, worker.READS: 3.0}
            row.save()
        response = self.client.get(self.url)
        self.assertContains(response, "What the background reader's share went on")
        page = response.content.decode()
        self.assertLess(page.index("Building the page lists"), page.index("Reading shops"))   # the most first
        self.assertContains(response, '<span class="share">9.0 s</span>')
        log = response.context["log"]
        self.assertIn("the reader's own processor time by kind of work, seconds a minute: "
                      "Building the page lists 9.0 (75%); Reading shops 3.0 (25%)", log)

    def test_who_asked_the_website_and_for_what(self):
        """The owner, 2 Dec 2026: "There's never that many people including bots I don't think". Who is online
        leaves bots out, so this says who the website's pages went to."""
        from catalogue import response_times

        for i in range(30):
            row = sample(self.now - timedelta(minutes=i), 60)
            row.requests = {"who": {"OpenAI": [90, 45000], response_times.BROWSER: [6, 1800], "Google": [4, 1200]},
                            "what": {"game_query": [80, 40000], "product": [20, 8000]}}
            row.save()
        sample(self.now - timedelta(minutes=40), 60)    # one from before the update: left out
        response = self.client.get(self.url)
        self.assertContains(response, "Who asked the website")
        page = response.content.decode()
        self.assertLess(page.index("OpenAI: 90.0 a minute, 500 ms each"), page.index(response_times.BROWSER))
        self.assertContains(response, "Game, set and type pages with filters, sorts or page numbers: 80.0 a minute")
        log = response.context["log"]
        self.assertIn("Last 15 minutes, who asked the website: OpenAI 90.0 a minute (94% of its time, 500 ms each); "
                      f"{response_times.BROWSER} 6.0 a minute (4% of its time, 300 ms each); Google 4.0 a minute "
                      "(2% of its time, 300 ms each)", log)
        self.assertIn("Last 24 hours, what the website served: Game, set and type pages with filters, sorts or page "
                      "numbers 80.0 a minute (83% of its time, 500 ms each); Product pages 20.0 a minute", log)

    def test_who_asked_waits_for_the_first_sample_that_counts_it(self):
        sample(self.now - timedelta(minutes=1), 40)
        response = self.client.get(self.url)
        self.assertContains(response, "Nothing counted yet: it starts with the reader's next sample after the update.")
        self.assertNotIn("who asked the website", response.context["log"])

    def test_a_sample_keeps_who_asked(self):
        from catalogue import server_health as health

        reading = health.Reading(cpu=50, cpus=2, load=1.0, memory_used_mb=900, memory_total_mb=1953,
                                 disk_used_percent=40, programs={})
        saved = health.save(reading, self.now, pages={"pages": 3, "average": 100, "slowest": 200, "slow": 0,
                                                      "who": {"Google": [3, 300]}, "what": {"product": [3, 300]}})
        self.assertEqual(saved.requests, {"who": {"Google": [3, 300]}, "what": {"product": [3, 300]}, "by": {},
                                          "other": {}})
        finer = health.save(reading, self.now, pages={
            "pages": 3, "average": 100, "slowest": 200, "slow": 0, "who": {"Google": [3, 300]},
            "what": {"product": [2, 250], "other": [1, 50]}, "by": {"Google|product": [2, 250], "Google|other": [1, 50]},
            "other": {"/deals/": [1, 50]}})
        self.assertEqual(finer.requests["by"], {"Google|product": [2, 250], "Google|other": [1, 50]})
        self.assertEqual(finer.requests["other"], {"/deals/": [1, 50]})
        self.assertEqual(health.save(reading, self.now, pages={"pages": 0}).requests, {})

    def test_who_asked_for_what_and_what_everything_else_was(self):
        """The owner, 5 Dec 2026, told the log could not say which crawler fetched the share pictures, nor what
        "Everything else" was: "Why don't you add it then"."""
        from catalogue import response_times

        browser = response_times.BROWSER
        for i in range(10):
            row = sample(self.now - timedelta(minutes=i), 95)
            row.requests = {
                "who": {"OpenAI": [140, 70000], "Anthropic": [50, 25000], browser: [10, 5000]},
                "what": {"picture": [20, 41000], "product": [80, 36000], "other": [100, 23000]},
                "by": {"OpenAI|picture": [16, 33000], "OpenAI|product": [50, 22000], "OpenAI|other": [74, 15000],
                       "Anthropic|picture": [4, 8000], "Anthropic|product": [26, 12000], "Anthropic|other": [20, 5000],
                       f"{browser}|product": [4, 2000], f"{browser}|other": [6, 3000]},
                "other": {"/products/<slug>/post/": [80, 16000], "/search/": [6, 3000], "/": [10, 3000],
                          response_times.NO_ADDRESS: [4, 1000]}}
            row.save()
        # Samples from before these were counted carry who and what only: they are left out of the finer two.
        for i in range(10, 14):
            row = sample(self.now - timedelta(minutes=i), 95)
            row.requests = {"who": {"OpenAI": [200, 100000]}, "what": {"picture": [200, 100000]}}
            row.save()
        response = self.client.get(self.url)
        self.assertContains(response, "Who asked for what, the 15 that took the most of the website's time")
        self.assertContains(response, "OpenAI: Share pictures: 16.0 a minute, 2062 ms each")
        self.assertContains(response, "/products/&lt;slug&gt;/post/: 80.0 a minute, 200 ms each")
        log = response.context["log"]
        self.assertIn("Last 15 minutes, who asked for what: OpenAI: Share pictures 16.0 a minute (33% of its time, "
                      "2062 ms each); OpenAI: Product pages 50.0 a minute (22% of its time, 440 ms each); OpenAI: "
                      "Everything else 74.0 a minute (15% of its time, 203 ms each); Anthropic: Product pages", log)
        # A shape's share is of the whole website's time, so it can be set against the lines above it.
        self.assertIn("Last 15 minutes, Everything else by address: /products/<slug>/post/ 80.0 a minute (16% of its "
                      "time, 200 ms each); /search/ 6.0 a minute (3% of its time, 500 ms each); / (the home page) 10.0 a "
                      "minute (3% of its time, 300 ms each); No such address 4.0 a minute (1% of its time, 250 ms each)", log)
        self.assertIn("Last 24 hours, who asked for what: OpenAI: Share pictures 16.0 a minute", log)

    def test_the_finer_counts_wait_for_the_first_sample_that_carries_them(self):
        row = sample(self.now - timedelta(minutes=1), 40)
        row.requests = {"who": {"Google": [3, 300]}, "what": {"product": [3, 300]}}
        row.save()
        response = self.client.get(self.url)
        self.assertContains(response, "Google: 3.0 a minute, 100 ms each")
        self.assertContains(response, "Who asked for what, and what Everything else was, start with the reader's "
                                      "next sample after the update.")
        self.assertNotIn("who asked for what", response.context["log"])
        self.assertNotIn("Everything else by address", response.context["log"])

    def test_no_more_than_the_heaviest_few_are_listed(self):
        from web.server_health import FINER_MOST, requests_by

        found = [{"who": {"Google": [40, 4000]}, "what": {"other": [40, 4000]},
                  "by": {f"Bot {i}|other": [1, 100 + i] for i in range(40)},
                  "other": {f"/page-{i}/": [1, 100 + i] for i in range(40)}}]
        self.assertEqual(len(requests_by(found, "by", FINER_MOST)), FINER_MOST)
        self.assertEqual(requests_by(found, "other", FINER_MOST)[0][0], "/page-39/")
        self.assertEqual(len(requests_by(found, "other")), 40)

    def test_the_hourly_tidys_last_run_step_by_step(self):
        from django.core.cache import cache
        from django.core.management import call_command

        from catalogue.management.commands import tidy_all

        cache.delete(tidy_all.LAST_KEY)
        self.addCleanup(cache.delete, tidy_all.LAST_KEY)
        sample(self.now, 40)
        self.assertContains(self.client.get(self.url), "No run counted yet")
        cache.set(tidy_all.LAST_KEY, {"at": (self.now - timedelta(minutes=20)).isoformat(), "seconds": 724.0, "cpu": 640.5,
                                      "steps": [["tidy_listings", 300.2], ["sets", 0.1], ["merge_duplicates", 120.0]]})
        response = self.client.get(self.url)
        self.assertContains(response, "it took 12 minutes 4 seconds and 10 minutes 40 seconds of processor time")
        page = response.content.decode()
        self.assertLess(page.index("<span>tidy_listings</span>"), page.index("<span>merge_duplicates</span>"))
        self.assertNotIn("<span>sets</span>", page)   # under half a second: not worth a line
        self.assertIn("took 12 minutes 4 seconds, 640 seconds of processor time; by step, seconds: "
                      "tidy_listings 300; merge_duplicates 120", response.context["log"])
        # Something else under the key is no run.
        cache.set(tidy_all.LAST_KEY, "not a run")
        self.assertContains(self.client.get(self.url), "No run counted yet")
        # A real run keeps its own figures, every step in the order run; a dry run keeps none.
        cache.delete(tidy_all.LAST_KEY)
        out = StringIO()
        with override_settings(RIPRAPTOR_CHECK_PICTURES=False):
            call_command("tidy_all", dry_run=True, stdout=out)
            self.assertIsNone(tidy_all.last_run())
            call_command("tidy_all", stdout=out)
        kept = tidy_all.last_run()
        names = [name for name, _seconds in kept["steps"]]
        self.assertEqual(names[:5], ["tidy_listings", "sort_multiples", "learn_barcodes", "tidy_catalogue",
                                     "merge_duplicates"])
        self.assertEqual(names[-1], "page lists")
        self.assertGreaterEqual(kept["cpu"], sum(seconds for _name, seconds in kept["steps"]) - 0.5)
        self.assertRegex(out.getvalue(), r"Tidy took \d+ s, \d+ s of processor time")
        self.assertContains(self.client.get(self.url), "Last run ended")

    def test_the_log_gives_each_ten_minutes_share_by_program(self):
        start = self.now - timedelta(minutes=30)
        for i in range(10):
            sample(start + timedelta(seconds=i), 80, **{READER: 26.0, WEBSITE: 7.0, JOBS: 45.0})
        log = self.client.get(self.url).context["log"]
        self.assertIn("then the share of the processors by program: reader %, website %, scheduled jobs %", log)
        self.assertRegex(log, r"80\.0   80\.0 .*  26\.0    7\.0   45\.0\n")
        self.assertNotIn("scheduled jobs by command", log)

    def test_the_page_and_its_log_name_the_scheduled_job(self):
        start = timezone.now() - timedelta(minutes=3)
        for i in range(10):
            sample(start + timedelta(seconds=i), 80, **{READER: 26.0, WEBSITE: 7.0, JOBS: 45.0, "job:tidy_all": 41.0,
                                                        "job:warm_pages": 3.0})
        page = self.client.get(self.url)
        self.assertContains(page, "Scheduled jobs by command: tidy_all 41.0%, warm_pages 3.0%.")
        log = page.context["log"]
        self.assertIn("Last 15 minutes, scheduled jobs by command: tidy_all 41.0%; warm_pages 3.0%", log)
        self.assertRegex(log, r"  26\.0    7\.0   45\.0  tidy_all 41\.0(\n|$)")
        # The programs' list on the page holds programs only.
        self.assertNotIn("job:", "".join(words for words, _share in page.context["using"]))

    def test_busy_says_so_here_and_on_admin_home(self):
        for i in range(20):
            sample(self.now - timedelta(minutes=i), 96)
        ServerSample.objects.update(held=True)
        response = self.client.get(self.url)
        self.assertContains(response, "Busy: processors at least 90% for")
        self.assertContains(response, "starts no new job while they are over 75%")
        self.assertContains(response, '<rect class="held"')
        home = self.client.get(reverse("admin:index"))
        self.assertContains(home, "Server busy: processors 96% for")
        self.assertContains(home, f'href="{self.url}"')

    def test_admin_home_links_here_when_calm_and_says_nothing(self):
        sample(self.now, 20)
        home = self.client.get(reverse("admin:index")).content.decode()
        self.assertIn(f'href="{self.url}"', home)
        self.assertNotIn("Server busy", home)

    def test_no_sample_for_long_means_the_reader_is_not_running(self):
        sample(self.now - timedelta(minutes=30), 99)
        self.assertContains(self.client.get(self.url), "No sample since")

    def test_queries_do_not_grow_with_the_samples(self):
        for i in range(10):
            sample(self.now - timedelta(minutes=i), 40)
        with CaptureQueriesContext(connection) as few:
            self.client.get(self.url)
        for i in range(10, 600):
            sample(self.now - timedelta(minutes=i), 40)
        with CaptureQueriesContext(connection) as many:
            self.client.get(self.url)
        self.assertEqual(len(many), len(few))
