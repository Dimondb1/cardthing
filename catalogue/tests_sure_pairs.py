"""Possible duplicates sort themselves when Claude is sure, the page says how far it has got, and several pairs are
never merged by a slip. The owner, 15 Dec 2026: "Duplicates page is confusing and counts do not add up. Fix labelling
and finish sorting without me." No test here asks Anthropic anything."""

from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone

from . import checks, judge
from .management.commands import merge_duplicates
from .models import CheckAnswer, ClaudeAsk, ClaudeJudge, Product
from .testing import make_product
from .tests_judge import Base

Ask = ClaudeAsk
PAIRS = ["Surging Sparks Elite Trainer Box", "Surging Sparks Booster Bundle", "Surging Sparks Build & Battle Box"]


class PairCase(Base):
    def setUp(self):
        super().setUp()
        Product.objects.filter(pk=self.product.pk).delete()   # the base's box is not part of these pairs

    def pair(self, name, low=50, high=51):
        keep = make_product(self.set, name=name)
        other = make_product(self.set, name=f"Scarlet & Violet {name}")
        self.shop(low, product=keep, title=keep.name)
        self.shop(high, product=other, title=other.name)
        return keep, other

    def rows(self):
        return {row.key: row for row in judge.open_rows() if row.kind == "pair"}

    def answered(self, keep, other, verdict, confidence, differences=()):
        row = next(row for row in self.rows().values() if {keep.pk, other.pk} == {int(pk) for pk in row.key.split(":")[1:]})
        model = ClaudeJudge.current().model
        return Ask.objects.create(kind="pair", row_key=row.key, fingerprint=row.fingerprint, model_asked=model,
                                  model_answered=model, effort="low", outcome=Ask.Outcome.ANSWERED, verdict=verdict,
                                  confidence=confidence, differences=list(differences), reason="As the shops name them.",
                                  evidence={"price": row.evidence.get("price")})

    def left(self):
        return sum(len(others) for _keep, others in checks.duplicates())


class SurePairsTests(PairCase):
    def test_while_claude_only_suggests_the_pairs_it_is_sure_of_are_still_sorted(self):
        """ "Auto-sort safe ones yourself: same sure merge, different sure keep apart, do not leave them for me." """
        self.switch_on(may_act=False)
        same, apart, unsure = (self.pair(name) for name in PAIRS)
        self.assertEqual(self.left(), 3)
        self.answered(*same, "same", "high")
        self.answered(*apart, "different", "high", ["kind"])
        self.answered(*unsure, "same", "medium")
        self.assertTrue(ClaudeJudge.current().sort_sure_pairs)          # on unless the owner switches it off
        with mock.patch.object(judge, "send", side_effect=AssertionError("nothing is sent")):
            self.assertEqual(judge.act_on_earlier(), 2)
        self.assertEqual(sorted(answer.kind for answer in self.answers()),
                         [CheckAnswer.Kind.APART, CheckAnswer.Kind.MERGE])
        self.assertEqual(Product.objects.filter(is_active=True, pk__in=[p.pk for p in same]).count(), 1)
        self.assertEqual(Product.objects.filter(is_active=True, pk__in=[p.pk for p in apart]).count(), 2)
        # The fairly sure one is still a suggestion, for the owner or for Let Claude act.
        self.assertEqual(self.left(), 1)
        self.assertEqual(judge.act_on_earlier(), 0)

    def test_nothing_but_sure_pairs_acts_in_trial_and_the_owner_can_switch_that_off(self):
        self.switch_on(may_act=False, sort_sure_pairs=False)
        same = self.pair(PAIRS[0])
        self.answered(*same, "same", "high")
        self.assertEqual(judge.act_on_earlier(), 0)
        self.assertEqual(self.answers(), [])
        ClaudeJudge.objects.update(sort_sure_pairs=True)
        self.assertEqual(judge.act_on_earlier(), 1)
        # The rule itself: a pair, sure, and merged or kept apart for good. Nothing else.
        row = mock.Mock(kind="pair")
        sure, fairly = mock.Mock(confidence="high"), mock.Mock(confidence="medium")
        self.assertTrue(judge.sure_pair_only(row, sure, "merge"))
        self.assertTrue(judge.sure_pair_only(row, sure, "apart"))
        self.assertFalse(judge.sure_pair_only(row, sure, "held"))
        self.assertFalse(judge.sure_pair_only(row, fairly, "merge"))
        self.assertFalse(judge.sure_pair_only(mock.Mock(kind="offer"), sure, "hide"))

    def test_undoing_several_of_claudes_acts_switches_the_sure_pairs_off_too(self):
        self.switch_on(may_act=False)
        for name in PAIRS:
            self.answered(*self.pair(name), "different", "high", ["kind"])
        self.assertEqual(judge.act_on_earlier(), 3)
        CheckAnswer.objects.update(undone_at=timezone.now())
        self.assertTrue(judge.too_many_undone(timezone.now()))
        state = ClaudeJudge.current()
        self.assertEqual((state.may_act, state.sort_sure_pairs), (False, False))

    def test_answers_claude_has_given_are_acted_on_even_when_it_cannot_ask(self):
        """Out of credit, Claude asks nothing, but acting on what it has answered sends nothing."""
        self.switch_on()
        same = self.pair(PAIRS[0])
        self.answered(*same, "same", "high")
        ClaudeJudge.objects.update(problem="credit", problem_at=timezone.now())
        result = judge.run(client=mock.Mock(side_effect=AssertionError("nothing is asked")))
        self.assertEqual((result.note, result.acted), ("Claude has stopped.", 1))
        self.assertEqual(self.left(), 0)
        # Once an hour at most: the run is tried every five minutes.
        other = self.pair(PAIRS[1])
        self.answered(*other, "same", "high")
        self.assertEqual(judge.run(client=mock.Mock()).acted, 0)
        cache.delete(judge.FREE_PASS_KEY)
        self.assertEqual(judge.run(client=mock.Mock()).acted, 1)

    def test_the_section_names_say_what_was_matched_not_that_the_pair_is_the_same(self):
        labels = merge_duplicates.CERTAINTY_LABELS
        self.assertTrue(labels[merge_duplicates.CERTAIN].startswith("Strong name match: "))
        self.assertTrue(labels[merge_duplicates.LIKELY].startswith("Close name match: "))
        self.assertTrue(labels[merge_duplicates.POSSIBLE].startswith("Loose match: "))
        self.assertTrue(labels[merge_duplicates.DIFFERENT].startswith("Names differ: "))
        self.assertFalse(any(label.startswith(("Certain", "Likely")) for label in labels.values()))


class PairsPageTests(PairCase):
    def setUp(self):
        super().setUp()
        self.switch_on(may_act=False, sort_sure_pairs=False)
        self.client.force_login(get_user_model().objects.create_superuser("owner", "owner@example.com", "pw"))
        self.url = reverse("checks")

    def test_the_heading_and_the_sections_count_the_same_thing_pairs(self):
        keep, other = self.pair(PAIRS[0])
        third = make_product(self.set, name=f"Pokemon TCG {PAIRS[0]}")
        self.shop(52, product=third, title=third.name)
        self.pair(PAIRS[1])
        groups = checks.duplicates()
        pairs = sum(len(others) for _keep, others in groups)
        self.assertGreater(pairs, len(groups))               # one product kept, two to merge into it
        page = self.client.get(self.url)
        self.assertContains(page, f"<h2>Possible duplicates ({pairs})</h2>", html=True)
        self.assertEqual(page.context["duplicate_pairs"], sum(count for _label, count, _rows in page.context["duplicate_sections"]))
        self.assertContains(page, f"{pairs} pairs left: ")

    def test_the_page_says_how_far_the_sorting_has_got_and_why_it_waits(self):
        now = timezone.now()
        same, apart = self.pair(PAIRS[0]), self.pair(PAIRS[1])
        self.answered(*same, "same", "high")
        self.answered(*apart, "different", "medium", ["edition"])
        for kind, hours in ((CheckAnswer.Kind.MERGE, 2), (CheckAnswer.Kind.MERGE, 30), (CheckAnswer.Kind.APART, 3),
                            (CheckAnswer.Kind.HELD, 4), (CheckAnswer.Kind.MERGE, 24 * 9)):
            CheckAnswer.objects.create(kind=kind, what="Sorted", created_at=now - timedelta(hours=hours))
        page = self.client.get(self.url)
        progress = page.context["pairs_progress"]
        self.assertEqual((progress["left"], progress["same"], progress["different"], progress["unsure"], progress["unanswered"]),
                         (2, 1, 1, 0, 0))
        self.assertEqual((progress["merged"], progress["apart"], progress["held"], progress["today"]), (2, 1, 1, 3))
        self.assertEqual(progress["finish"], "about 16 hours")          # 2 left at 3 a day
        self.assertContains(page, "2 pairs left: Claude says 1 the same, 1 different, could not tell 0, not asked yet 0. "
                                  "In the last 7 days: 2 merged, 1 kept apart for good, 1 kept apart for now. At the last "
                                  "24 hours' rate (3 sorted) the list is done in about 16 hours.")
        self.assertContains(page, "Claude only suggests, and sorting the pairs it is sure of is switched off.")
        # Why it waits, in the owner's words, for each state.
        state = ClaudeJudge.current()
        state.sort_sure_pairs = True
        self.assertEqual(judge.pairs_waiting_reason(state, now), "")
        state.problem, state.problem_at = "credit", now
        self.assertIn("Claude has stopped. Your Anthropic credit has run out", judge.pairs_waiting_reason(state, now))
        self.assertIn("already answered are still sorted each hour", judge.pairs_waiting_reason(state, now))
        state.enabled = False
        self.assertIn("Claude is off", judge.pairs_waiting_reason(state, now))
        self.assertEqual(judge.pairs_progress(0, {}, state, now)["finish"], "")

    def test_each_pair_says_in_plain_words_what_same_and_not_the_same_do(self):
        self.pair(PAIRS[0])
        page = self.client.get(self.url)
        self.assertContains(page, "Same: the first page goes, its address redirects to the second, and its prices move "
                                  "there. Undo for 7 days under Sorted for you. Not the same: both pages stay and are "
                                  "not suggested together again.")
        self.assertContains(page, "The headings below say how close the two names are, not that the pair is the same")

    def test_merge_ticked_asks_for_the_count_and_never_merges_a_pair_claude_is_not_sure_of(self):
        sure, fairly, unrated = (self.pair(name) for name in PAIRS)
        self.answered(*sure, "same", "high")
        self.answered(*fairly, "same", "medium")
        groups = checks.duplicates()
        picks = [f"{keep.pk}:{other.pk}" for keep, others in groups for other in others]
        self.assertEqual(len(picks), 3)
        page = self.client.get(self.url)
        # Tick all ticks only what Merge ticked may merge, and the count is confirmed.
        self.assertContains(page, 'data-bulk="1"', count=2)
        self.assertContains(page, 'data-bulk="0"', count=1)
        self.assertContains(page, "Not merged by Merge ticked: Claude is not sure it is one product.")
        self.assertContains(page, '<input type="checkbox" name="confirmed" value="1" required>', html=True)
        self.assertContains(page, 'name="do" value="apart" formnovalidate>')
        self.assertContains(page, "Tick all Claude is sure are the same")
        # Not confirmed: nothing is merged.
        response = self.client.post(self.url, {"action": "ticked", "do": "merge", "pick": picks}, follow=True)
        self.assertContains(response, "Nothing was merged. Tick I checked every ticked pair")
        self.assertEqual(Product.objects.filter(is_active=True).count(), 6)
        # Confirmed: the sure pair and the one he ticked by hand merge; the fairly sure pair is left for its own button.
        response = self.client.post(self.url, {"action": "ticked", "do": "merge", "pick": picks, "confirmed": "1"},
                                    follow=True)
        self.assertContains(response, "Merged 2 pairs.")
        self.assertContains(response, "1 ticked pair was not merged: the names differ, or Claude is not sure it is one "
                                      "product.")
        self.assertEqual(Product.objects.filter(is_active=True).count(), 4)
        self.assertEqual(Product.objects.filter(is_active=True, pk__in=[p.pk for p in fairly]).count(), 2)
        # One pair on its own, by its own button, merges without the confirmation: he is looking at it.
        [left] = [f"{keep.pk}:{other.pk}" for keep, others in checks.duplicates() for other in others]
        self.client.post(self.url, {"action": "ticked", "do": "merge", "pick": left})
        self.assertEqual(Product.objects.filter(is_active=True).count(), 3)

    def test_a_pair_whose_names_differ_is_never_merged_with_others(self):
        other = mock.Mock(certainty=merge_duplicates.DIFFERENT, claude=None)
        self.assertEqual(judge.bulk_merge_bar(other), "its names differ")
        self.assertEqual(judge.bulk_merge_bar(mock.Mock(certainty=merge_duplicates.CERTAIN, claude=None)), "")
        rated = mock.Mock(verdict="different", confidence="high", differences=["kind"])
        self.assertEqual(judge.bulk_merge_bar(mock.Mock(certainty=merge_duplicates.CERTAIN, claude=rated)),
                         "Claude is not sure it is one product")

    def test_the_sure_pairs_switch_is_in_claudes_settings(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'name="sort_sure_pairs" value="1"')
        self.client.post(self.url, {"action": "claude_settings", "model": ClaudeJudge.current().model, "effort": "medium",
                                    "budget": "25.00", "sort_sure_pairs": "1"})
        self.assertTrue(ClaudeJudge.current().sort_sure_pairs)
        self.client.post(self.url, {"action": "claude_settings", "model": ClaudeJudge.current().model, "effort": "medium",
                                    "budget": "25.00"})
        self.assertFalse(ClaudeJudge.current().sort_sure_pairs)
