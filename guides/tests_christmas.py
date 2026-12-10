"""Christmas posting dates on the parents' guide (guides/christmas.py), from the owner's plan of 10 Dec 2026: "Add this
section to https://ripraptor.com/guides/parents/ and update the "Checked by RipRaptor on 27 October 2026" line to the
date it goes live ... After 23 December this section should come off, or stay clearly dated, so it does not go stale."""

import html as html_
from datetime import date, datetime
from unittest import mock

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from .models import Guide
from .tests import add_section, make_guide, visible

QUESTION = "When do I need to order by for Christmas?"


def on(day):
    """The site's today and now as ``day`` (noon)."""
    moment = timezone.make_aware(datetime(day.year, day.month, day.day, 12))
    return mock.patch.multiple("django.utils.timezone", localdate=mock.Mock(return_value=day), now=mock.Mock(return_value=moment))


class ChristmasPostingTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.guide = make_guide(audience=Guide.Audience.PARENTS, last_reviewed=date(2026, 10, 27),
                                next_review=date(2027, 1, 20))
        add_section(self.guide, "Is this shop real?")
        add_section(self.guide, "What should a booster box cost?")

    def page(self):
        response = self.client.get(self.guide.get_absolute_url())
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_first_on_the_parents_guide_with_the_dates_and_royal_mails_page(self):
        with on(date(2026, 12, 10)):
            html = self.page()
        text = html_.unescape(" ".join(visible(html).split()))
        self.assertLess(text.index(QUESTION), text.index("Is this shop real?"))
        for said in ("Order by Friday 18 December if the shop sends by 2nd Class", "Tracked 48 by Saturday 19 December",
                     "1st Class and Tracked 24 by Monday 21 December", "Special Delivery Guaranteed by Wednesday 23 December",
                     "check the shop's delivery page before you pay"):
            self.assertIn(said, text)
        self.assertIn('href="#christmas-posting-dates"', html)
        self.assertIn('id="christmas-posting-dates"', html)
        self.assertIn('href="https://www.royalmail.com/christmas/last-posting-dates"', html)
        # The checked line, and the page's data, give the day the dates were checked.
        self.assertIn("Checked by RipRaptor on 10 December 2026.", text)
        self.assertNotIn("27 October 2026", text)
        self.assertIn('"dateModified": "2026-12-10"', html)
        self.assertNotIn("—", text)

    def test_it_comes_off_after_23_december(self):
        with on(date(2026, 12, 23)):
            self.assertIn(QUESTION, self.page())
        with on(date(2026, 12, 24)):
            html = self.page()
        self.assertNotIn(QUESTION, html)
        self.assertIn("Checked by RipRaptor on 27 October 2026.", " ".join(visible(html).split()))

    def test_a_later_check_of_the_guide_itself_stands(self):
        Guide.objects.filter(pk=self.guide.pk).update(last_reviewed=date(2026, 12, 12))
        with on(date(2026, 12, 14)):
            self.assertIn("Checked by RipRaptor on 12 December 2026.", " ".join(visible(self.page()).split()))

    def test_not_on_a_guide_for_collectors(self):
        Guide.objects.filter(pk=self.guide.pk).update(audience=Guide.Audience.COLLECTORS)
        with on(date(2026, 12, 10)):
            html = self.page()
        self.assertNotIn(QUESTION, html)
        self.assertIn("Checked by RipRaptor on 27 October 2026.", " ".join(visible(html).split()))
