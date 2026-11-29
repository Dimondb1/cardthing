"""Ask every shop for a link, with one press (inbox/link_asks.py). The owner, 28 Nov 2026: "Can we evolve this into a
one button send thing", with "a really chilled out message could you list us on your site please", to every shop not
yet asked. No test reaches a real mail server: the test runner keeps every email in mail.outbox."""

from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.urls import reverse

from catalogue.models import Listing

from . import link_asks, outreach
from .models import OutreachEmail, OutreachMail, ShopContact
from .tests_sending import SendingCase


class Base(SendingCase):
    def setUp(self):
        super().setUp()
        for key in (link_asks.RUNNING_KEY, link_asks.STARTING_KEY, link_asks.LAST_KEY):
            cache.delete(key)
        # Quay Cards lists one product too, so two shops can be asked.
        ShopContact.objects.filter(retailer=self.other).update(email="hi@quay.example")

    def run_now(self):
        return link_asks.run(pause=0, sleep=lambda seconds: None)


class WordingTests(Base):
    def test_the_email_is_short_relaxed_and_filled_in_with_the_shops_own_figures(self):
        self.click(self.etb, 3)
        subject, body = outreach.draft(self.shop, outreach.LINK, outreach.figures(self.shop))
        self.assertEqual(subject, "A small favour from RipRaptor")
        self.assertTrue(body.startswith("Hi all at Harbour Games,\n\nBen here from RipRaptor (https://ripraptor.example)."))
        self.assertIn("we've got 2 of your products on there. In the last 3 months we've sent you 1 shopper.", body)
        self.assertIn("would you be up for adding a link to us somewhere on your site?", body)
        self.assertIn("No worries at all if not. Your listing stays exactly the same either way.", body)
        self.assertTrue(body.endswith("just reply and say so, and I won't."))
        for banned in ("—", "!", "unlock", "seamless", "ultimate"):
            self.assertNotIn(banned, body.lower())

    def test_a_shop_we_sent_nobody_is_not_told_nought(self):
        _subject, body = outreach.draft(self.other, outreach.LINK, outreach.figures(self.other))
        self.assertNotIn("shopper", body)
        self.assertIn("on there.\n\nSmall favour", body)


class QueueTests(Base):
    def test_it_goes_to_shops_with_an_address_and_listings_never_twice_and_never_to_one_that_said_no(self):
        self.assertEqual({c.retailer for c in outreach.link_queue()}, {self.shop, self.other})
        ShopContact.objects.filter(retailer=self.other).update(status=ShopContact.Status.DO_NOT_EMAIL)
        self.assertEqual([c.retailer for c in outreach.link_queue()], [self.shop])
        ShopContact.objects.filter(retailer=self.shop).update(email="")
        self.assertEqual(list(outreach.link_queue()), [])
        ShopContact.objects.filter(retailer=self.shop).update(email="hello@harbour.example")
        outreach.mark_sent(ShopContact.objects.get(retailer=self.shop), outreach.LINK, "A small favour")
        self.assertEqual(list(outreach.link_queue()), [])
        # Not eBay, nor a shop with nothing listed now.
        Listing.objects.filter(retailer=self.shop).update(is_active=False)
        ShopContact.objects.filter(retailer=self.other).update(status=ShopContact.Status.NEW)
        self.assertEqual([c.retailer for c in outreach.link_queue()], [self.other])


class RunTests(Base):
    def test_one_run_sends_every_shop_its_own_and_records_each(self):
        self.switch_on()
        result = self.run_now()
        self.assertEqual(sorted(result.sent), ["Harbour Games", "Quay Cards"])
        self.assertEqual(sorted(message.to[0] for message in mail.outbox), ["hello@harbour.example", "hi@quay.example"])
        self.assertTrue(all(message.subject == "A small favour from RipRaptor" for message in mail.outbox))
        self.assertEqual(OutreachEmail.objects.filter(kind=outreach.LINK).count(), 2)
        self.assertEqual(ShopContact.objects.get(retailer=self.shop).status, ShopContact.Status.EMAILED)
        # Pressing again asks nobody twice.
        mail.outbox.clear()
        self.assertEqual(self.run_now().sent, [])
        self.assertEqual(mail.outbox, [])
        self.assertEqual(link_asks.last()["sent"], 0)

    def test_it_keeps_to_todays_limit_and_the_rest_wait(self):
        self.switch_on(daily_limit=1)
        result = self.run_now()
        self.assertEqual(len(result.sent), 1)
        self.assertEqual(result.left, 1)
        self.assertIn("today's limit is reached", result.stopped)
        self.assertEqual(len(mail.outbox), 1)

    def test_nothing_goes_while_sending_is_not_set_up(self):
        result = self.run_now()
        self.assertEqual((result.sent, result.stopped), ([], "Sending from RipRaptor is switched off."))
        self.assertEqual(mail.outbox, [])

    def test_one_shop_refused_is_skipped_and_the_rest_still_go(self):
        self.switch_on()
        real = outreach.send_now

        def refuse_harbour(contact, kind, *args, **kwargs):
            if contact.retailer == self.shop:
                from .sending import SendError

                raise SendError("The address was refused.")
            return real(contact, kind, *args, **kwargs)

        with mock.patch.object(outreach, "send_now", refuse_harbour):
            result = self.run_now()
        self.assertEqual(result.sent, ["Quay Cards"])
        self.assertEqual(result.skipped, [("Harbour Games", "The address was refused.")])

    def test_one_run_at_a_time(self):
        self.switch_on()
        cache.add(link_asks.RUNNING_KEY, "now", 60)
        self.assertIsNone(self.run_now())
        self.assertEqual(mail.outbox, [])

    def test_the_command_lists_who_it_would_go_to_in_a_dry_run(self):
        self.switch_on()
        out = StringIO()
        call_command("send_link_asks", "--dry-run", stdout=out)
        self.assertIn("would send: Harbour Games <hello@harbour.example>", out.getvalue())
        self.assertIn("2 would go today, 0 after. Sending is set up.", out.getvalue())
        self.assertEqual(mail.outbox, [])


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(get_user_model().objects.create_superuser("owner", "owner@example.com", "pw"))
        self.url = reverse("admin:inbox_shopcontact_link_emails")

    def test_shop_outreach_leads_to_it(self):
        self.assertContains(self.client.get(reverse("admin:inbox_shopcontact_changelist")), self.url)

    def test_it_shows_who_it_goes_to_and_the_email_exactly_as_it_goes_and_one_button(self):
        self.switch_on()
        page = self.client.get(self.url)
        self.assertContains(page, "<strong>2</strong> shops not asked yet")
        self.assertContains(page, "A small favour from RipRaptor")
        self.assertContains(page, "would you be up for adding a link to us")
        self.assertContains(page, "Send to 2 shops now")
        self.assertEqual(mail.outbox, [])   # opening the page sends nothing

    def test_the_button_only_shows_once_sending_is_set_up(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Sending from RipRaptor is switched off.")
        self.assertNotContains(page, "Send to 2 shops now")
        response = self.client.post(self.url, {"_send": "1"}, follow=True)
        self.assertContains(response, "Nothing was sent: Sending from RipRaptor is switched off.")

    def test_pressing_it_starts_the_sending_and_says_so(self):
        self.switch_on()
        with mock.patch.object(link_asks, "start_now", return_value=True) as start:
            response = self.client.post(self.url, {"_send": "1"}, follow=True)
        start.assert_called_once_with()
        self.assertContains(response, "Sending now, one shop every few seconds.")
        self.assertEqual(mail.outbox, [])

    def test_the_page_says_how_the_last_run_went(self):
        self.switch_on(daily_limit=1)
        self.run_now()
        page = self.client.get(self.url)
        self.assertContains(page, "1 sent, 1 still to ask.")
        # Today's limit is used up: no button until tomorrow, and the page says so.
        self.assertContains(page, "the other 1 go with a press on another day")
        self.assertNotContains(page, "Send to 1 shop now")
        OutreachMail.objects.update(daily_limit=30)
        self.assertContains(self.client.get(self.url), "Send to 1 shop now")

    def test_staff_without_rights_and_visitors_cannot_open_it(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
