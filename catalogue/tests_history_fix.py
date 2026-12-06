"""A corrected match clears the days of price history it set (pricing.forget_listing). The owner, 6 Dec 2026,
answering a press question on how comparison errors are handled ("what happens to the affected prices and price
history when an error is corrected"): only today's low was worked out again, so a wrong low on earlier days stayed
in the record, its chart and its Price check."""

from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from . import autopilot, owner_edits, pricing
from .models import CheckAnswer, DailyLowestPrice, Listing, Product, Restock
from .testing import make_game, make_listing, make_product, make_retailer, make_set


class HistoryFixTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        pre = make_set(make_game())
        self.box = make_product(pre, name="Prismatic Evolutions Booster Box", slug="pre-box",
                                product_type=Product.Type.BOOSTER_BOX)
        self.other = make_product(pre, name="Prismatic Evolutions Booster Pack", slug="pre-pack",
                                  product_type=Product.Type.BOOSTER_PACK)
        self.harbour = make_listing(self.box, make_retailer("Harbour Games"), price="230.00")
        # A single pack filed under the box: the wrong match the owner or Claude corrects.
        self.wrong = make_listing(self.box, make_retailer("Quay Cards"), price="5.99")
        for back in range(0, 6):
            pricing.update_daily_lowest(self.box, date=self.today - timedelta(days=back))

    def days(self, product=None):
        return dict((product or self.box).daily_prices.values_list("date", "price"))

    def ago(self, back):
        return self.today - timedelta(days=back)

    def test_each_day_says_which_listing_set_it(self):
        row = DailyLowestPrice.objects.get(product=self.box, date=self.ago(1))
        self.assertEqual((row.price, row.set_by), (Decimal("5.99"), self.wrong.pk))
        Listing.objects.filter(pk=self.wrong.pk).update(is_active=False)
        pricing.correct_daily_lowest(self.box.pk, self.ago(1))
        row.refresh_from_db()
        self.assertEqual((row.price, row.set_by), (Decimal("230.00"), self.harbour.pk))

    def test_a_hide_takes_out_the_days_it_set_and_its_undo_puts_them_back(self):
        # Two days from before the record said who set them: one at the wrong price, one at the shop's.
        DailyLowestPrice.objects.create(product=self.box, date=self.ago(10), price=Decimal("5.99"))
        DailyLowestPrice.objects.create(product=self.box, date=self.ago(11), price=Decimal("229.99"))
        autopilot.hide(self.wrong)
        self.assertEqual(self.days(), {self.ago(11): Decimal("229.99"), self.today: Decimal("230.00")})
        parked = Listing.objects.get(pk=self.wrong.pk).forgotten_lows
        self.assertEqual(parked["product"], self.box.pk)
        self.assertEqual(len(parked["days"]), 6)
        # The record, its chart and the Price check no longer hold a £5.99 low to set every real price against.
        self.assertNotIn(Decimal("5.99"), self.days().values())

        answer = autopilot.owner_hid(self.wrong)
        self.assertEqual(answer.kind, CheckAnswer.Kind.HIDE)
        autopilot.undo(answer)
        self.assertEqual(self.days()[self.ago(1)], Decimal("5.99"))
        self.assertEqual(self.days()[self.ago(10)], Decimal("5.99"))
        self.assertEqual(DailyLowestPrice.objects.get(product=self.box, date=self.ago(1)).set_by, self.wrong.pk)
        self.assertIsNone(DailyLowestPrice.objects.get(product=self.box, date=self.ago(10)).set_by)
        self.assertEqual(Listing.objects.get(pk=self.wrong.pk).forgotten_lows, {})

    def test_a_day_another_shop_set_at_the_same_price_stays(self):
        mirror = make_listing(self.box, make_retailer("Northgate Cards"), price="5.99")
        DailyLowestPrice.objects.filter(product=self.box, date=self.ago(2)).update(set_by=mirror.pk)
        autopilot.hide(self.wrong)
        self.assertEqual(self.days()[self.ago(2)], Decimal("5.99"))
        self.assertNotIn(self.ago(1), self.days())

    def test_its_known_prices_include_each_restock(self):
        Restock.objects.create(product=self.box, retailer=self.wrong.retailer, listing=self.wrong, price=Decimal("6.49"))
        DailyLowestPrice.objects.create(product=self.box, date=self.ago(20), price=Decimal("6.49"))
        self.assertEqual(pricing.known_prices(self.wrong), {Decimal("5.99"), Decimal("6.49")})
        autopilot.hide(self.wrong)
        self.assertNotIn(self.ago(20), self.days())

    def test_not_this_product_takes_them_out_and_its_undo_has_them(self):
        undo = owner_edits.take_off_listing(self.wrong)
        self.assertEqual([day for day, _price, _set in undo["days"]],
                         [self.ago(back).isoformat() for back in range(5, 0, -1)])
        self.assertEqual(set(self.days().values()), {Decimal("230.00")})
        self.assertEqual(pricing.restore_days(self.box.pk, undo["days"]), 5)
        self.assertEqual(self.days()[self.ago(3)], Decimal("5.99"))
        # A day recorded dearer since is lowered back; one recorded cheaper is left.
        DailyLowestPrice.objects.filter(product=self.box, date=self.ago(3)).update(price=Decimal("4.00"))
        self.assertEqual(pricing.restore_days(self.box.pk, undo["days"]), 0)

    def test_a_move_takes_them_off_the_product_it_left_and_moving_back_returns_them(self):
        owner_edits.move_listing(self.wrong, self.other)
        self.assertEqual(set(self.days().values()), {Decimal("230.00")})
        self.wrong.refresh_from_db()
        owner_edits.move_listing(self.wrong, self.box)
        self.assertEqual(self.days()[self.ago(4)], Decimal("5.99"))
        self.assertEqual(self.days(self.other), {})   # its days on the pack were never recorded, so none go there

    def test_the_daily_snapshot_says_who_set_it(self):
        DailyLowestPrice.objects.filter(product=self.box, date=self.today).delete()
        pricing.snapshot_all(self.today)
        self.assertEqual(DailyLowestPrice.objects.get(product=self.box, date=self.today).set_by, self.wrong.pk)

    def test_a_listing_never_the_low_takes_nothing_with_it(self):
        before = self.days()
        autopilot.hide(self.harbour)
        self.assertEqual({day: price for day, price in self.days().items() if day != self.today},
                         {day: price for day, price in before.items() if day != self.today})


    def save_in_admin(self, changed, **values):
        """Save the wrong listing as the Admin change page does: loaded afresh, as each request loads it."""
        from types import SimpleNamespace

        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        from .admin import ListingAdmin

        listing = Listing.objects.get(pk=self.wrong.pk)
        for name, value in values.items():
            setattr(listing, name, value)
        form = SimpleNamespace(changed_data=changed, initial={}, instance=listing)
        ListingAdmin(Listing, site).save_model(RequestFactory().post("/"), listing, form, change=True)

    def test_unticking_show_on_site_in_admin_is_a_hide_and_ticking_it_a_show(self):
        self.save_in_admin(["is_active"], is_active=False)
        self.assertNotIn(Decimal("5.99"), self.days().values())
        self.save_in_admin(["is_active"], is_active=True)
        self.assertEqual(self.days()[self.ago(2)], Decimal("5.99"))
