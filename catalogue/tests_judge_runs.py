"""Claude's sorting that looked on while doing nothing. The owner, 26 Dec 2026: "Claude is on and says starting, but
sorting has not started since 17:25 today." No test here asks Anthropic anything."""

import signal
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from . import checks, judge
from .models import CheckAnswer, ClaudeAsk, ClaudeJob, ClaudeJudge
from .tests_sure_pairs import PAIRS, PairCase


class RunTests(PairCase):
    def state(self):
        return ClaudeJudge.objects.get(pk=1)

    def command(self):
        out = StringIO()
        call_command("judge_checks", stdout=out)
        return out.getvalue()

    def test_a_run_says_it_has_begun_before_it_does_anything(self):
        self.switch_on(asked_at=timezone.now())
        seen = []

        def looking(*args, **kwargs):
            seen.append((self.state().running_since is not None, judge.page_status()["now"]))
            return []

        with mock.patch.object(judge, "lift_holds", side_effect=looking):
            self.ask()
        self.assertTrue(seen[0][0])
        self.assertIn("and is sorting the answers", seen[0][1])
        self.assertIsNone(self.state().running_since)
        self.assertEqual(self.state().run_stage, "")

    def test_a_run_never_finds_the_duplicates_again_in_a_big_catalogue(self):
        self.switch_on()
        self.answered(*self.pair(PAIRS[0]), "same", "high")
        checks.keep_duplicates(checks.duplicates())
        with mock.patch.object(checks, "FIND_AT_ONCE", 0), \
                mock.patch.object(checks, "duplicates", side_effect=AssertionError("found again")):
            self.assertEqual(judge.act_on_earlier(), 1)
            cache.clear()
            self.assertEqual(checks.duplicates_to_ask(), [])   # none kept: the next run has them
        self.assertTrue(CheckAnswer.objects.filter(kind=CheckAnswer.Kind.MERGE).exists())

    def test_sorting_stops_at_its_time_and_leaves_the_rest(self):
        self.switch_on()
        self.answered(*self.pair(PAIRS[0]), "same", "high")
        self.assertEqual(judge.act_on_earlier(until=0), 0)
        self.assertEqual(judge.act_on_earlier(), 1)

    def test_a_run_the_server_stops_says_so_and_the_signal_is_put_back(self):
        self.switch_on()
        before = signal.getsignal(signal.SIGTERM)

        def stopped(*args, **kwargs):
            signal.raise_signal(signal.SIGTERM)

        with mock.patch.object(judge, "lift_holds", side_effect=stopped):
            self.assertIn("out of time", self.command())
        state = self.state()
        self.assertIsNone(state.running_since)
        self.assertEqual(state.runs[0]["note"], "The run was out of time while sorting the answers it already has")
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)

    def test_a_run_killed_outright_is_noted_by_the_next(self):
        self.switch_on(running_since=timezone.now() - timedelta(minutes=9), last_run_at=timezone.now(),
                       run_stage="sorting the answers it already has")
        self.command()
        self.assertIn("The server stopped the run while sorting", self.state().runs[0]["note"])
        self.assertIsNone(self.state().running_since)

    def test_a_fault_says_what_it_was_and_is_tried_again_within_the_hour(self):
        self.switch_on()
        with mock.patch.object(judge, "run", side_effect=ValueError("no such column")), self.assertRaises(ValueError):
            self.command()
        self.assertIn("ValueError: no such column", judge.page_status()["problem_detail"])
        now = timezone.now()
        self.assertEqual(judge.due(self.state(), now), "Claude has stopped.")
        self.assertNotEqual(judge.due(self.state(), now + timedelta(minutes=61)), "Claude has stopped.")
        # A refused key still waits for the owner, a day.
        ClaudeJudge.objects.update(problem="key")
        self.assertEqual(judge.due(self.state(), now + timedelta(minutes=61)), "Claude has stopped.")


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class PageTests(PairCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))

    def test_ask_claude_now_starts_the_run_and_does_none_of_its_work(self):
        self.switch_on()
        with mock.patch.object(checks, "FIND_AT_ONCE", -1), mock.patch.object(judge, "start_now") as start, \
                mock.patch.object(judge, "act_on_earlier", side_effect=AssertionError("in the page")):
            checks.keep_duplicates([])
            for action in ("claude_now", "claude_act_on", "claude_sort_on"):
                self.assertEqual(self.client.post(reverse("checks"), {"action": action}).status_code, 302)
        self.assertEqual(start.call_count, 3)
        self.assertIsNotNone(ClaudeJudge.objects.get().asked_at)

    def test_look_again_is_done_in_the_background(self):
        checks.note_duplicate_counts(checks.duplicates())
        self.assertFalse(checks.find_if_due())
        with mock.patch.object(checks, "FIND_AT_ONCE", -1), \
                mock.patch.object(checks, "duplicates", side_effect=AssertionError("in the page")):
            page = self.client.post(reverse("checks"), {"action": "find_duplicates"}, follow=True)
        self.assertContains(page, "The site looks again in the background")
        self.assertTrue(checks.find_if_due())
        self.assertFalse(checks.find_if_due())

    def test_the_pairs_called_the_same_say_why_each_is_held(self):
        self.switch_on(may_act=False, sort_sure_pairs=False)
        self.answered(*self.pair(PAIRS[0]), "same", "high")
        self.answered(*self.pair(PAIRS[1]), "same", "medium")
        self.answered(*self.pair(PAIRS[2], low=20, high=90), "same", "high")
        page = self.client.get(reverse("checks"))
        self.assertEqual(dict(page.context["same_held"]), {
            "ready to merge": 1, "Claude is only fairly sure": 1, "their shops charge very different prices": 1})
        self.assertContains(page, "Of the pairs Claude calls the same:")
        self.assertEqual(len(page.context["sure_pairs"]), 1)

    def test_a_job_near_its_limit_says_so_on_the_claude_page_and_admin_home(self):
        self.switch_on(monthly_budget_usd=Decimal("100"), last_run_at=timezone.now())
        ClaudeJob.objects.create(name="pages", monthly_budget_usd=Decimal("25"))
        ClaudeAsk.objects.create(kind="page", row_key="page:1", outcome="answered", cost_micros=24_770_000,
                                 model_asked="claude-sonnet-5-5", asked_at=timezone.now())
        with override_settings(RIPRAPTOR_CLAUDE_MAX_MONTHLY_USD=200):
            again = f"{judge.next_month(timezone.now()):%-d %B}"
            # Too little for a careful look, enough for quick ones: new pages go on (28 Dec 2026).
            self.assertContains(self.client.get(reverse("claude")), "enough for quick looks")
            self.assertEqual(judge.wrong_now(), [])
            ClaudeAsk.objects.update(cost_micros=24_999_000)
            page = self.client.get(reverse("claude"))
            self.assertContains(page, "Stopped at its monthly limit of $25.00")
            self.assertContains(page, f"It starts again on {again}")
            [line] = judge.wrong_now()
            self.assertIn("New pages job: stopped at its monthly limit", line)
            self.assertContains(self.client.get(reverse("admin:index")), "New pages job: stopped")
            ClaudeAsk.objects.update(cost_micros=1_000_000)
            self.assertEqual(judge.wrong_now(), [])
            self.assertContains(self.client.get(reverse("claude")), "$24.00 is left")
            # On, but no run for hours.
            ClaudeJudge.objects.update(last_run_at=timezone.now() - timedelta(days=5))
            self.assertIn("its sorting is not running. It last ran on", judge.wrong_now()[0])
            ClaudeJudge.objects.update(enabled=False)
            self.assertEqual(judge.wrong_now(), [])
