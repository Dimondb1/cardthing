"""Set a shop aside on Crawl health with a reason, and keep why. The owner, 14 Dec 2026, of shops whose owners go on
holiday, block the reader or close down: "we basically click a drop down which is like temporarily closed or whatever,
family emergency, or box blocked, or just doesn't work, website closed down. So we've got a reason and a timestamp ...
why did I get rid of that shop?"."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalogue import crawl
from catalogue.models import Retailer, ShopNote
from catalogue.testing import make_retailer


class SetAsideTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_superuser("ben", "ben@example.com", "pw")
        self.client.force_login(self.owner)
        self.shop = make_retailer("Crack The Pack", source_type=Retailer.Source.SHOPIFY, error_streak=4,
                                  last_error="Could not fetch: 403 Forbidden", website="https://crackthepack.example/",
                                  last_ok_at=timezone.now() - timedelta(days=3))
        self.fine = make_retailer("Harbour Games", source_type=Retailer.Source.SHOPIFY, last_ok_at=timezone.now())
        self.url = reverse("crawl")

    def post(self, **data):
        return self.client.post(self.url, {"shop": self.shop.pk, **data}, follow=True)

    def test_a_shop_that_needs_a_look_offers_the_reasons(self):
        page = self.client.get(self.url).content.decode()
        mine = page[page.index('id="shop-crack-the-pack"'):]
        mine = mine[:mine.index("</li>")]
        self.assertIn('<input type="hidden" name="action" value="set_aside">', mine)
        for label in ("Temporarily closed", "Holiday or family emergency", "Blocks our reader (bot protection)",
                      "Website does not work", "Closed down", "Something else"):
            self.assertIn(f">{label}</option>", mine)
        fine = page[page.index('id="shop-harbour-games"'):]
        self.assertNotIn('value="set_aside"', fine[:fine.index("</li>")])   # nothing to set aside

    def test_setting_aside_pauses_it_keeps_why_and_when_and_moves_it_out_of_need_a_look(self):
        before = timezone.now()
        page = self.post(action="set_aside", reason=ShopNote.Reason.AWAY, note="Back after New Year").content.decode()
        self.assertIn("Crack The Pack is set aside: holiday or family emergency.", page)
        self.shop.refresh_from_db()
        self.assertTrue(self.shop.reading_paused)
        self.assertEqual((self.shop.aside_reason, self.shop.aside_note), ("away", "Back after New Year"))
        self.assertGreaterEqual(self.shop.aside_at, before)
        note = ShopNote.objects.get()
        self.assertEqual((note.retailer, note.shop_name, note.reason, note.note, note.by),
                         (self.shop, "Crack The Pack", "away", "Back after New Year", "ben"))
        light, why = crawl.light_for(self.shop, timezone.now(), False)
        self.assertEqual(light, crawl.ASIDE)
        self.assertTrue(why.startswith("Holiday or family emergency since "))
        self.assertTrue(why.endswith(": Back after New Year"))
        page = self.client.get(self.url).content.decode()
        self.assertNotIn("Need a look", page)   # no longer counted as a problem
        self.assertIn("Set aside (1)", page)
        self.assertIn('<input type="submit" value="Back to normal">', page)
        counts = crawl.lights(crawl.shops(timezone.now()))
        self.assertEqual((counts[crawl.STOPPED], counts[crawl.ASIDE]), (0, 1))   # not counted as behind

    def test_back_to_normal_reads_it_again_and_notes_it(self):
        self.post(action="set_aside", reason=ShopNote.Reason.BLOCKED)
        self.post(action="back_to_normal")
        self.shop.refresh_from_db()
        self.assertFalse(self.shop.reading_paused)
        self.assertEqual((self.shop.aside_reason, self.shop.aside_at), ("", None))
        self.assertEqual(list(ShopNote.objects.values_list("reason", flat=True)), ["back", "blocked"])
        # Resume does the same for a shop set aside.
        self.post(action="set_aside", reason=ShopNote.Reason.BROKEN)
        self.post(action="resume")
        self.shop.refresh_from_db()
        self.assertEqual((self.shop.reading_paused, self.shop.aside_reason), (False, ""))
        self.assertEqual(ShopNote.objects.first().reason, "back")

    def test_the_history_is_on_the_page_and_in_admin(self):
        self.post(action="set_aside", reason=ShopNote.Reason.CLOSED_FOR_NOW, note="Stock take")
        page = self.client.get(self.url).content.decode()
        history = page[page.index('id="shop-history"'):]
        self.assertIn("<td>Crack The Pack</td><td>Temporarily closed</td><td>Stock take</td><td>ben</td>", history)
        listing = self.client.get(reverse("admin:catalogue_shopnote_changelist") + "?q=crack")
        self.assertContains(listing, "Stock take")

    def test_deleting_keeps_why_after_the_shop_is_gone(self):
        self.post(action="set_aside", reason=ShopNote.Reason.CLOSED_DOWN, note="Site gone")
        delete = reverse("crawl_delete", args=[self.shop.pk])
        page = self.client.get(delete).content.decode()
        self.assertIn('<option value="closed_down" selected>Closed down</option>', page)   # its reason offered
        self.client.post(delete, {"reason": "closed_down", "note": "Site gone for good"})
        self.assertFalse(Retailer.objects.filter(pk=self.shop.pk).exists())
        note = ShopNote.objects.first()
        self.assertEqual((note.retailer, note.shop_name, note.shop_slug, note.reason, note.why_deleted, note.note),
                         (None, "Crack The Pack", "crack-the-pack", "deleted", "closed_down", "Site gone for good"))
        history = self.client.get(self.url).content.decode()
        self.assertIn("<td>Deleted: closed down</td><td>Site gone for good</td>", history)

    def test_only_the_offered_reasons(self):
        self.assertEqual(self.post(action="set_aside", reason="bored").status_code, 404)
        self.assertFalse(ShopNote.objects.exists())
