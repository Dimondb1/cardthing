"""The Claude report (the owner, 29 Nov 2026, of rows still waiting after Claude settled 305 in a day: "Produce a
Claude report that I can copy and paste that gives you all the info you need"). No test asks Anthropic anything:
the judge tests' fake client stands in."""

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from catalogue import sanity
from catalogue.models import ClaudeJudge
from catalogue.tests_judge import Base, reply
from web import claude_report


class ClaudeReportTests(Base):
    def doubtful(self):
        cheap = self.shop(30)
        self.shop(100)
        sanity.judge_product(self.product.pk)
        return cheap

    def test_it_says_why_each_row_waits_with_claudes_answer(self):
        self.switch_on(may_act=False)
        self.doubtful()
        report = claude_report.build(timezone.now())
        self.assertIn("Let Claude act: off (suggests only)", report)
        self.assertIn("Doubtful prices: 1", report)
        self.assertIn("    1  not asked yet", report)
        self.ask(lambda key, params: reply(key, "same", reason="The names match word for word."))
        report = claude_report.build(timezone.now())
        self.assertIn("    1  answered; a suggestion only, as Let Claude act is off", report)
        self.assertIn(f"{self.product.name} | Shop 1: \"{self.product.name}\" £30.00", report)
        self.assertIn("    Claude: same (high): The names match word for word.", report)
        # The run Claude made, and what came of its question.
        self.assertIn("LAST RUNS", report)
        self.assertRegex(report, r"offer\s+answered\s+suggested\s+1")

    def test_an_answer_that_has_not_acted_says_what_it_waits_for(self):
        self.switch_on(may_act=True)
        self.shop(30, title="Surging Sparks Sleeved Booster Pack")
        self.shop(100)
        sanity.judge_product(self.product.pk)
        self.ask(lambda key, params: reply(key, "same"))
        report = claude_report.build(timezone.now())
        self.assertIn("    1  waits for Claude: Claude takes a careful second look before it acts", report)
        self.assertIn("flagged: the two shops disagree", report)
        # The run's time and spend as people read them.
        self.assertRegex(report, r"\n\d\d [A-Z][a-z]{2} \d\d:\d\d\s+1\s+0\s+1\s+0\s+\$0\.\d\d")

    def test_lists_claude_has_no_part_in_close_it(self):
        report = claude_report.build(timezone.now())
        self.assertIn("Shops with unknown delivery charges: 0", report)
        self.assertIn("Release sources not answering: 0", report)
        self.assertNotIn("@", report)

    def test_the_page_is_staff_only_with_a_copy_button(self):
        url = reverse("claude_report")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))
        ClaudeJudge.objects.update_or_create(pk=1, defaults={"enabled": False})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertContains(response, 'data-copy-from="claude-report"')
        self.assertContains(response, "RipRaptor Claude report")
        # Reached from the Claude page and the dashboard's Things to correct.
        self.assertContains(self.client.get(reverse("claude")), f'href="{url}"')
        self.assertContains(self.client.get(reverse("web:dashboard")), f'href="{url}"')
