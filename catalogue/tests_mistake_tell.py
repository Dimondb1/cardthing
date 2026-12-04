"""Telling a shop about a possible pricing mistake, and the record of each one (catalogue/mistakes.py).

The owner, 4 Dec 2026, with a shop's booster box at £5.99 that had been £59.99, 35 in stock: "we could offer a service
where people sign up for X amount of money per month, and if RipRaptor spots any price problems ... we could let them
know". Offered a paid sign-up now, a free heads-up first or a record only, he chose the free heads-up: "But I want to
review any at first before they are sent"."""

from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from content.registry import REGISTRY
from inbox import sending
from inbox.models import OutreachEmail, ShopContact

from . import mistakes, sanity
from .models import Listing, PricingMistake
from .tests_mistakes import MistakeCase

ADDRESS = "hello@kestrel.example"
ENDING = "Thanks,\nBen Dimond\nRipRaptor, https://ripraptor.com\n\nIf you'd rather I didn't email again, just reply and say so, and I won't."


@override_settings(RIPRAPTOR_SITE_URL="https://ripraptor.com")
class TellCase(MistakeCase):
    def setUp(self):
        super().setUp()
        Listing.objects.filter(pk=self.offer.pk).update(title="Pokemon TCG: Prismatic Evolutions Booster Box")
        self.reprice(self.offer, "60.00")
        self.contact = ShopContact.objects.create(retailer=self.kestrel, email=ADDRESS)
        self.sent = []
        self.ready("")
        patcher = mock.patch.object(sending, "send", lambda to, subject, body, row=None: self.sent.append((to, subject, body)))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client.force_login(get_user_model().objects.create_superuser("owner", "owner@example.com", "pw"))
        self.url = reverse("checks")

    def ready(self, why):
        """Whether the site can send shop emails itself: ``why`` is why not, or "" when it can."""
        patcher = mock.patch.object(sending, "why_not", lambda row=None: why)
        patcher.start()
        self.addCleanup(patcher.stop)

    def part(self):
        page = self.client.get(self.url).content.decode()
        return page[page.index('<section id="pricing-mistakes">'):page.index('<section id="new-pages">')]

    def post(self, **fields):
        data = {"action": "tell_shop", "listing": self.offer.pk, "price": "60.00", "how": "send",
                "subject": "A price on your site", "body": "Hello,\n\nThis one looks wrong.", **fields}
        return self.client.post(self.url, data, follow=True)


class DraftTests(TellCase):
    def test_the_draft_gives_the_shops_own_title_its_price_and_what_it_is_measured_against(self):
        row, = mistakes.found()
        subject, body, ending = mistakes.shop_draft(row)
        self.assertEqual(subject, "Possible pricing mistake on your site: Pokemon TCG: Prismatic Evolutions Booster Box")
        self.assertIn("Hi all at Kestrel Cards,", body)
        self.assertIn("Pokemon TCG: Prismatic Evolutions Booster Box\n£60.00 on your site now, down from £149.00. "
                      "Other UK shops we check charge about £149.00 delivered.\n" + self.offer.url, body)
        self.assertIn("If it's a sale, ignore me.", body)
        self.assertIn("Would a note like this be useful whenever we spot one?", body)
        self.assertEqual(ending, ENDING)
        for text in (subject, body):
            self.assertNotIn("—", text)
            self.assertNotIn("!", text)
        # A new link has no earlier price to quote, and a product nobody else sells has no other shops' price.
        row.last_ok_price, row.others = None, None
        self.assertIn("£60.00 on your site now.\n", mistakes.shop_draft(row)[1])
        for key in ("outreach.mistake.subject", "outreach.mistake.body", "outreach.mistake.was", "outreach.mistake.others"):
            self.assertIn(key, REGISTRY)


class ReviewTests(TellCase):
    def test_the_page_drafts_the_email_and_sends_nothing_until_the_button(self):
        part = self.part()
        self.assertIn("<summary>Tell the shop</summary>", part)
        self.assertIn("Nothing is sent until you press the button. Read it, change what you like, then send. It goes "
                      f"to {ADDRESS}.", part)
        self.assertIn('name="subject" value="Possible pricing mistake on your site: Pokemon TCG: Prismatic Evolutions '
                      'Booster Box"', part)
        self.assertIn("£60.00 on your site now, down from £149.00.", part)
        self.assertIn('<button type="submit" class="button" name="how" value="send">Send this email to the shop</button>', part)
        self.assertEqual((self.sent, OutreachEmail.objects.count()), ([], 0))

    def test_what_he_sends_is_what_he_left_and_it_is_written_down(self):
        page = self.post()
        self.assertContains(page, f"Sent to Kestrel Cards at {ADDRESS}. Their reply comes to your inbox.")
        # His subject and message, then the sign-off and the line on how to ask for no more.
        self.assertEqual(self.sent, [(ADDRESS, "A price on your site", "Hello,\n\nThis one looks wrong.\n\n" + ENDING)])
        email = OutreachEmail.objects.get()
        self.assertEqual((email.contact, email.kind, email.subject), (self.contact, "mistake", "A price on your site"))
        record = PricingMistake.objects.get()
        self.assertEqual((record.listing, record.price, record.usual, record.ended), (self.offer, Decimal("60.00"),
                                                                                      Decimal("149.00"), ""))
        self.assertIsNotNone(record.told_at)
        # Told once: the row says so and offers no second email.
        part = self.part()
        self.assertIn("You told the shop", part)
        self.assertNotIn("<summary>Tell the shop</summary>", part)
        again = self.post()
        self.assertContains(again, "was told about this one already, so nothing was sent.")
        self.assertEqual((len(self.sent), OutreachEmail.objects.count()), (1, 1))

    def test_nothing_goes_to_a_shop_that_said_no_or_has_no_address_or_whose_price_has_moved(self):
        ShopContact.objects.filter(pk=self.contact.pk).update(status=ShopContact.Status.DO_NOT_EMAIL)
        self.assertIn("Kestrel Cards asked not to be emailed, so there is nothing to send.", self.part())
        self.assertContains(self.post(), "asked not to be emailed, so nothing was sent.")
        ShopContact.objects.filter(pk=self.contact.pk).update(status=ShopContact.Status.NEW, email="")
        part = self.part()
        self.assertIn("No email address is saved for Kestrel Cards.", part)
        self.assertIn(reverse("admin:inbox_shopcontact_change", args=[self.contact.pk]), part)
        self.assertContains(self.post(), "has no email address saved, so nothing was sent.")
        ShopContact.objects.filter(pk=self.contact.pk).update(email=ADDRESS)
        self.assertContains(self.post(price="59.00"), "That price has changed since the page loaded.")
        self.assertContains(self.post(body="  "), "The email needs a subject and a message, so nothing was sent.")
        self.reprice(self.offer, "149.00")                       # the shop put it right before he pressed send
        self.assertContains(self.post(), "That price has changed since the page loaded.")
        self.assertEqual((self.sent, OutreachEmail.objects.count(), PricingMistake.objects.filter(
            told_at__isnull=False).count()), ([], 0, 0))

    def test_the_days_limit_holds_for_these_too(self):
        with mock.patch.object(sending, "room_today", lambda row=None, now=None: 0):
            self.assertContains(self.post(), "limit is reached, so nothing was sent.")
        self.assertEqual(self.sent, [])

    def test_with_sending_switched_off_he_sends_it_himself_and_says_so(self):
        self.ready("Sending from RipRaptor is switched off.")
        part = self.part()
        self.assertIn("Sending from RipRaptor is switched off.", part)
        self.assertIn('href="mailto:hello@kestrel.example?subject=Possible%20pricing%20mistake', part)
        self.assertIn('<button type="submit" class="button" name="how" value="myself">I have sent this myself</button>', part)
        self.assertContains(self.post(), "Sending from RipRaptor is switched off.")          # the site cannot send it
        page = self.post(how="myself")
        self.assertContains(page, f"Written down as told: Kestrel Cards, at {ADDRESS}.")
        self.assertEqual((self.sent, OutreachEmail.objects.get().kind), ([], "mistake"))
        self.assertIsNotNone(PricingMistake.objects.get().told_at)

    def test_the_drafts_cost_the_same_queries_however_many_rows(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from .models import Product
        from .testing import make_product
        from .tests_mistakes import make_listing

        with CaptureQueriesContext(connection) as one:
            self.assertEqual(len(mistakes.for_page()["rows"]), 1)
        for n in range(3):
            other = make_product(self.set, name=f"Surging Sparks Booster Box {n}", slug=f"ssp-{n}",
                                 product_type=Product.Type.BOOSTER_BOX)
            for shop, price in ((self.harbour, "150.00"), (self.north, "148.00")):
                make_listing(other, shop, price=price)
            cheap = make_listing(other, self.kestrel, price="149.00")
            sanity.judge_product(other.pk)
            self.reprice(cheap, "70.00")
        with CaptureQueriesContext(connection) as four:
            self.assertEqual(len(mistakes.for_page()["rows"]), 4)
        self.assertEqual(len(one), len(four))


class RecordTests(TellCase):
    def setUp(self):
        super().setUp()
        self.start = timezone.now()

    def look(self, minutes=0):
        """The reader's look, ``minutes`` after the first."""
        now = self.start + timedelta(minutes=minutes)
        mistakes.tell(now)
        return now

    def test_each_is_written_down_once_when_the_reader_spots_it(self):
        self.assertEqual(PricingMistake.objects.count(), 0)
        first = self.look()
        self.look(10)
        record = PricingMistake.objects.get()
        self.assertEqual((record.listing, record.product, record.retailer, record.price, record.usual, record.spotted_at,
                          record.told_at, record.ended, record.ended_at),
                         (self.offer, self.box, self.kestrel, Decimal("60.00"), Decimal("149.00"), first, None, "", None))
        # The record is kept whatever the notices' switch says.
        PricingMistake.objects.all().delete()
        with override_settings(RIPRAPTOR_CRAWL_PUSHES=False):
            self.look(20)
        self.assertEqual(PricingMistake.objects.count(), 1)

    def test_how_each_ended_is_written_down(self):
        Ended = PricingMistake.Ended
        for change, ended in (
            (lambda: self.reprice(self.offer, "149.00"), Ended.CORRECTED),
            (lambda: Listing.objects.filter(pk=self.offer.pk).update(availability=Listing.Availability.OUT_OF_STOCK),
             Ended.SOLD_OUT),
            (lambda: sanity.trust(Listing.objects.get(pk=self.offer.pk)), Ended.TRUSTED),
            (lambda: Listing.objects.filter(pk=self.offer.pk).update(is_active=False), Ended.HIDDEN),
            (lambda: Listing.objects.filter(pk=self.offer.pk).update(last_checked=timezone.now() - timedelta(days=30)),
             Ended.GONE),
        ):
            with self.subTest(ended=ended):
                PricingMistake.objects.all().delete()
                Listing.objects.filter(pk=self.offer.pk).update(
                    availability=Listing.Availability.IN_STOCK, is_active=True, trusted_price=None, trusted_at=None,
                    last_checked=timezone.now())
                self.reprice(self.offer, "149.00")
                self.reprice(self.offer, "60.00")
                self.look()
                change()
                at = self.look(30)
                record = PricingMistake.objects.get()
                self.assertEqual((record.ended, record.ended_at, record.took), (ended, at, timedelta(minutes=30)))
                self.look(40)                                    # an ended record is left as it ended
                self.assertEqual(PricingMistake.objects.get().ended_at, at)

    def test_the_page_gives_the_figures_and_the_ones_that_ended(self):
        self.assertNotIn("spotted,", self.part())                # nothing on record yet
        self.look()
        self.post()
        self.reprice(self.offer, "149.00")
        self.look(45)
        part = self.part()
        self.assertIn("<h2>Possible pricing mistakes (0)</h2>", part)
        self.assertIn("1 spotted, 1 shop told, 1 put right by the shop (1 of them after you told it), 0 sold out at "
                      "that price.", part)
        self.assertIn("<summary>Earlier ones (1)</summary>", part)
        self.assertIn("£60.00 at Kestrel Cards, against about £149.00.", part)
        self.assertIn("The shop put the price up, 45\xa0minutes after it was spotted.", part)
        self.assertEqual(mistakes.tally()["told_corrected"], 1)
