"""The priority list on Crawl health: shops read every hour and first in line. The owner, 16 Dec 2026: "Add zatu games
to a priority list to be read hourly as they are way behind and an affiliate"."""

from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalogue import crawl
from catalogue.models import CrawlerSettings, ReadPriority, Retailer, ShopNote
from catalogue.testing import make_retailer


class PriorityListTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_superuser("ben", "ben@example.com", "pw")
        self.client.force_login(self.owner)
        self.now = timezone.now()
        self.zatu = make_retailer("Zatu Games", source_type=Retailer.Source.SHOPIFY, read_every_minutes=180,
                                  last_ok_at=self.now - timedelta(minutes=100))
        self.other = make_retailer("Harbour Games", source_type=Retailer.Source.SHOPIFY, read_every_minutes=180,
                                   last_ok_at=self.now - timedelta(minutes=100))
        self.url = reverse("crawl")

    def row(self, page, slug):
        mine = page[page.index(f'id="shop-{slug}"'):]
        return mine[:mine.index("</li>")]

    def test_one_tap_puts_a_shop_on_the_list_and_another_takes_it_off(self):
        page = self.client.get(self.url).content.decode()
        self.assertIn("Priority shops (0)", page)
        self.assertIn('value="priority_on"', self.row(page, "zatu-games"))
        answer = self.client.post(self.url, {"action": "priority_on", "shop": self.zatu.pk}, follow=True)
        self.assertContains(answer, "Zatu Games is on the priority list: read every 60 minutes, before every other shop.")
        self.zatu.refresh_from_db()
        self.assertEqual((self.zatu.read_priority, self.zatu.read_every_minutes), (ReadPriority.HIGH, 60))
        self.assertLessEqual(self.zatu.next_read_at, timezone.now())            # due now
        page = answer.content.decode()
        self.assertIn("Priority shops (1)", page)
        listed = page[page.index('id="priority-title"'):page.index('<section id="shops">')]
        self.assertIn('<a href="#shop-zatu-games">Zatu Games</a>', listed)
        self.assertNotIn("Harbour Games", listed)
        mine = self.row(page, "zatu-games")
        self.assertIn('<span class="cause">Priority</span>', mine)
        self.assertIn('value="priority_off"', mine)
        self.assertNotIn('<span class="cause">Priority</span>', self.row(page, "harbour-games"))
        # Its history says so, with who.
        note = ShopNote.objects.get(retailer=self.zatu)
        self.assertEqual((note.reason, note.by), (ShopNote.Reason.PRIORITY, "ben"))
        answer = self.client.post(self.url, {"action": "priority_off", "shop": self.zatu.pk}, follow=True)
        self.assertContains(answer, "Zatu Games is off the priority list and read on its usual schedule.")
        self.zatu.refresh_from_db()
        self.assertEqual(self.zatu.read_priority, ReadPriority.NORMAL)
        self.assertEqual(ShopNote.objects.filter(retailer=self.zatu).first().reason, ShopNote.Reason.PRIORITY_OFF)

    def test_a_priority_shop_is_late_after_its_hour_and_first_in_line(self):
        from catalogue.worker import line_key

        controls = CrawlerSettings.current()
        controls.read_at_least_every_minutes = 180
        controls.save()
        rows = {row["retailer"].slug: row for row in crawl.shops(self.now)}
        self.assertEqual(rows["zatu-games"]["light"], crawl.OK)                # 100 minutes inside a 3 hour target
        crawl.set_priority(self.zatu, True, "ben")
        rows = {row["retailer"].slug: row for row in crawl.shops(self.now)}
        self.assertEqual(rows["zatu-games"]["light"], crawl.LATE)              # judged against its hour
        self.assertEqual(rows["harbour-games"]["light"], crawl.OK)
        self.zatu.refresh_from_db()
        # Read first when both are due, though the other has gone longer unread; and never read as a quiet shop.
        self.other.last_ok_at = self.now - timedelta(hours=9)
        self.assertLess(line_key(self.zatu, self.now), line_key(self.other, self.now))
        self.assertFalse(self.zatu.is_quiet(self.now))
        self.assertEqual(self.zatu.read_minutes(self.now)[0], 60)

    def test_a_wait_the_shop_asked_for_still_stands(self):
        self.zatu.backoff_until = self.now + timedelta(minutes=40)
        self.zatu.save()
        answer = self.client.post(self.url, {"action": "priority_on", "shop": self.zatu.pk}, follow=True)
        self.assertContains(answer, "It asked us to wait, so its next read comes when that wait is over.")
        self.zatu.refresh_from_db()
        self.assertIsNotNone(self.zatu.backoff_until)

    def test_the_laptops_read_of_a_priority_shop_is_saved_first(self):
        from catalogue.worker import SHOP_READ, Task, take_turns

        waiting = [Task(SHOP_READ, 1, "shopify", 500, "Save A", rank=ReadPriority.NORMAL, helped=1),
                   Task(SHOP_READ, 2, "shopify", 500, "Save Zatu Games", rank=ReadPriority.HIGH, helped=2),
                   Task(SHOP_READ, 3, "shopify", 500, "Save C", rank=ReadPriority.NORMAL, helped=3)]
        waiting.sort(key=lambda task: -task.rank)                              # as Worker.plan sorts them
        self.assertEqual([task.label for task in take_turns(waiting, [])], ["Save Zatu Games", "Save A", "Save C"])

    def test_the_update_adds_zatu_once_and_never_puts_back_a_shop_the_owner_took_off(self):
        out = StringIO()
        call_command("priority_shops", "zatu", stdout=out)
        self.assertEqual(out.getvalue(), "Zatu Games is on the priority list.\n")
        self.zatu.refresh_from_db()
        self.assertEqual((self.zatu.read_priority, self.zatu.read_every_minutes), (ReadPriority.HIGH, 60))
        self.other.refresh_from_db()
        self.assertEqual(self.other.read_priority, ReadPriority.NORMAL)
        self.client.post(self.url, {"action": "priority_off", "shop": self.zatu.pk})
        out = StringIO()
        call_command("priority_shops", "zatu", "nobody", stdout=out)
        self.assertEqual(out.getvalue(), "Zatu Games: left as it is, off the priority list.\n"
                                         "No shop's name starts with nobody.\n")
        self.zatu.refresh_from_db()
        self.assertEqual(self.zatu.read_priority, ReadPriority.NORMAL)

    def test_the_marketplaces_have_no_button(self):
        ebay = make_retailer("eBay", source_type=Retailer.Source.EBAY, last_ok_at=self.now)
        page = self.client.get(self.url).content.decode()
        self.assertNotIn("priority_on", self.row(page, ebay.slug))
