"""Adding shops from pasted addresses: each is checked politely and added only when it passes
(catalogue/shop_adding.py, web/add_shops.py). The owner, 8 Nov 2026: "find how they are connecting 208 shops, we need
to best this"."""

import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalogue import crawl, shop_adding
from catalogue.importers import ImportError_
from catalogue.models import ImportRun, RemovedShop, Retailer, ShopToAdd
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set


class FuzzyInt(int):
    """A number of queries within a range, for assertNumQueries: the session and the user add a few."""

    def __new__(cls, low, high):
        value = super().__new__(cls, high)
        value.low, value.high = low, high
        return value

    def __eq__(self, other):
        return self.low <= other <= self.high

    def __hash__(self):
        return hash(int(self))

    def __repr__(self):
        return f"[{self.low}..{self.high}]"

SEALED = [{"title": "Pokémon TCG: Mega Evolution Delta Reign Elite Trainer Box", "product_type": "Pokemon"}]
SINGLES = [{"title": "Charizard ex 199/165 PSA 10", "product_type": "Single"}]
PRODUCT_PAGE = """<html><head><script type="application/ld+json">{"@context": "https://schema.org", "@type": "Product",
"name": "One Piece OP-14 Booster Box", "offers": {"@type": "Offer", "price": "99.99", "priceCurrency": "GBP",
"availability": "https://schema.org/InStock"}}</script></head><body>One Piece OP-14 Booster Box</body></html>"""


def shop(pages):
    """A fake shop: its address to bytes, or a status that fails like the real reader's fetch."""
    def get(url):
        answer = pages.get(url, 404)
        if isinstance(answer, int):
            raise ImportError_(f"Could not fetch {url}: HTTP Error {answer}: Error")
        return answer if isinstance(answer, bytes) else answer.encode()
    return get


def shopify(base, currency="GBP", products=SEALED, robots="User-agent: *\nDisallow: /cart\n", name="Example Cards"):
    return {
        f"{base}/robots.txt": robots,
        f"{base}/meta.json": json.dumps({"name": name, "currency": currency}),
        f"{base}/products.json?limit=250&page=1": json.dumps({"products": products}),
    }


class TakeTests(TestCase):
    def test_pasted_addresses_become_shops_to_check_once_each(self):
        saved, known = shop_adding.take("examplecards.co.uk\nhttps://www.another.example/products/x, not an address\n"
                                        "EXAMPLECARDS.co.uk")
        self.assertEqual((saved, known), (2, 1))
        self.assertEqual(sorted(ShopToAdd.objects.values_list("host", "address")),
                         [("another.example", "https://www.another.example"),
                          ("examplecards.co.uk", "https://examplecards.co.uk")])
        self.assertEqual(shop_adding.take("examplecards.co.uk"), (0, 1))


class CheckTests(TestCase):
    def check(self, address, pages):
        shop_adding.take(address)
        return shop_adding.check(ShopToAdd.objects.get(host=shop_adding.host_of(address)), get=shop(pages))

    def test_a_shopify_shop_in_pounds_with_sealed_cards_is_added_and_switched_on(self):
        row = self.check("examplecards.co.uk", shopify("https://examplecards.co.uk"))
        self.assertEqual(row.status, ShopToAdd.Status.ADDED)
        added = row.retailer
        self.assertEqual((added.name, added.slug, added.website, added.source_type, added.source_url, added.is_active),
                         ("Example Cards", "example-cards", "https://examplecards.co.uk/", Retailer.Source.SHOPIFY,
                          "https://examplecards.co.uk/", True))
        # Never a guessed delivery charge: unknown until the daily check reads the shop's own.
        self.assertIsNone(added.delivery_cost)
        self.assertEqual(added.delivery_note, "Delivery charge not yet confirmed")

    def test_a_shop_already_on_the_site_is_left_as_it_is(self):
        mine = make_retailer("Example Cards", website="https://www.examplecards.co.uk/")
        row = self.check("examplecards.co.uk", {})
        self.assertEqual((row.status, row.retailer), (ShopToAdd.Status.ALREADY, mine))
        self.assertEqual(Retailer.objects.count(), 1)

    def test_shops_that_do_not_pass_are_never_added_and_say_why(self):
        cases = {
            "dollars.example": (shopify("https://dollars.example", currency="USD"), "Prices in USD, not pounds."),
            "singles.example": (shopify("https://singles.example", products=SINGLES), "No sealed trading card products"),
            "private.example": (shopify("https://private.example", robots="User-agent: *\nDisallow: /products.json\n"),
                                "robots.txt asks readers like ours not to read its products"),
            "blocked.example": ({"https://blocked.example/robots.txt": 403}, "turned our reader away"),
            "nothing.example": ({}, "No product feed or sitemap found"),
        }
        for host, (pages, why) in cases.items():
            with self.subTest(host=host):
                row = self.check(host, pages)
                self.assertEqual(row.status, ShopToAdd.Status.NOT_ADDED)
                self.assertIn(why, row.note)
        self.assertFalse(Retailer.objects.exists())

    def test_a_shop_the_owner_deleted_is_not_added_back(self):
        RemovedShop.objects.create(slug="example-cards", name="Example Cards", host="examplecards.co.uk")
        row = self.check("https://www.examplecards.co.uk/", shopify("https://www.examplecards.co.uk"))
        self.assertEqual(row.status, ShopToAdd.Status.REMOVED)
        self.assertIn("You deleted this shop before", row.note)
        self.assertFalse(Retailer.objects.exists())

    def test_a_shop_deleted_another_way_is_remembered_with_when_and_why_from_its_history(self):
        gone = make_retailer("Example Cards", website="https://www.examplecards.co.uk/",
                             source_type=Retailer.Source.SHOPIFY, source_url="https://www.examplecards.co.uk/")
        crawl.delete_shop(gone, by="ben", reason="broken", note="Checkout never loads")
        row = self.check("examplecards.co.uk", shopify("https://examplecards.co.uk"))
        self.assertEqual((row.status, row.removed_times), (ShopToAdd.Status.REMOVED, 1))
        self.assertEqual(row.removed_why, "Website does not work. Checkout never loads.")
        self.assertIsNotNone(row.removed_at)

    def test_another_shop_is_added_when_its_product_pages_carry_a_price_in_pounds(self):
        base = "https://pagesshop.example"
        pages = {
            f"{base}/robots.txt": f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n",
            f"{base}/sitemap.xml": f"<urlset><url><loc>{base}/products/one-piece-op-14-booster-box</loc></url></urlset>",
            f"{base}/products/one-piece-op-14-booster-box": PRODUCT_PAGE,
        }
        row = self.check("pagesshop.example", pages)
        self.assertEqual(row.status, ShopToAdd.Status.ADDED, row.note)
        self.assertEqual((row.retailer.name, row.retailer.source_type), ("Pagesshop", Retailer.Source.WEBSITE))
        euros = {key: value.replace("GBP", "EUR") for key, value in pages.items()}
        euros = {key.replace("pagesshop", "eurosshop"): value.replace("pagesshop", "eurosshop") for key, value in euros.items()}
        self.assertEqual(self.check("eurosshop.example", euros).status, ShopToAdd.Status.NOT_ADDED)

    def test_a_second_shop_with_the_same_name_gets_its_own(self):
        make_retailer("Example Cards", website="https://elsewhere.example/")
        row = self.check("examplecards.co.uk", shopify("https://examplecards.co.uk"))
        self.assertEqual((row.retailer.name, row.retailer.slug), ("Example Cards (2)", "example-cards-2"))

    def test_one_shops_fault_never_stops_the_rest(self):
        shop_adding.take("first.example\nsecond.example")
        with mock.patch("catalogue.shop_adding.check", side_effect=[RuntimeError("boom"), None]):
            self.assertEqual(shop_adding.check_waiting(), 2)
        first = ShopToAdd.objects.get(host="first.example")
        self.assertEqual((first.status, first.note), (ShopToAdd.Status.NOT_ADDED, "The check failed: try again."))


class RememberTests(TestCase):
    """The owner, 15 Dec 2026: "if a shop, once we've added it, is shit and won't connect for whatever reason, we
    should be able to just delete it again ... it always remembers if you've added it in the past and just says that
    you've added this in the past, didn't work. Do you want to try again"."""

    def added(self, pages=None):
        shop_adding.take("examplecards.co.uk")
        row = ShopToAdd.objects.get(host="examplecards.co.uk")
        return shop_adding.check(row, get=shop(pages or shopify("https://examplecards.co.uk")))

    def test_deleting_a_shop_this_page_added_is_remembered_on_its_row_however_it_is_deleted(self):
        row = self.added()
        self.assertEqual(row.status, ShopToAdd.Status.ADDED)
        Retailer.objects.filter(pk=row.retailer_id).update(error_streak=3, last_error="HTTP Error 403: Forbidden")
        crawl.delete_shop(Retailer.objects.get(pk=row.retailer_id), by="ben")
        row.refresh_from_db()
        self.assertEqual((row.status, row.retailer, row.removed_times),
                         (ShopToAdd.Status.REMOVED, None, 1))
        self.assertEqual(row.removed_why, "Its last read said: HTTP Error 403: Forbidden.")
        self.assertTrue(RemovedShop.covers("", "https://examplecards.co.uk/"))

    def test_a_shop_deleted_in_admin_is_remembered_too(self):
        row = self.added()
        owner = get_user_model().objects.create_user("ben", password="pw", is_staff=True, is_superuser=True)
        self.client.force_login(owner)
        self.client.post(reverse("admin:catalogue_retailer_delete", args=[row.retailer_id]), {"post": "yes"})
        row.refresh_from_db()
        self.assertFalse(Retailer.objects.exists())
        self.assertEqual((row.status, row.removed_times, row.removed_why),
                         (ShopToAdd.Status.REMOVED, 1, "It was never read."))

    def test_try_again_checks_it_afresh_and_the_row_still_remembers(self):
        row = self.added()
        crawl.delete_shop(Retailer.objects.get(pk=row.retailer_id), by="ben", reason="blocked")
        row.refresh_from_db()
        # Pasted again, nothing changes by itself: it stays deleted until he asks.
        self.assertEqual(shop_adding.take_rows("https://www.examplecards.co.uk/")[1], [row])
        self.assertEqual(shop_adding.check(row, get=shop(shopify("https://examplecards.co.uk"))).status,
                         ShopToAdd.Status.REMOVED)
        self.assertEqual(shop_adding.try_again(row), 1)
        row.refresh_from_db()
        self.assertEqual(row.status, ShopToAdd.Status.WAITING)
        self.assertFalse(RemovedShop.objects.exists())
        again = shop_adding.check(row, get=shop(shopify("https://examplecards.co.uk")))
        self.assertEqual(again.status, ShopToAdd.Status.ADDED)
        self.assertEqual((again.removed_times, again.removed_why), (1, "Blocks our reader (bot protection). It was never read."))
        crawl.delete_shop(Retailer.objects.get(pk=again.retailer_id), by="ben")   # and deleted once more
        again.refresh_from_db()
        self.assertEqual((again.status, again.removed_times), (ShopToAdd.Status.REMOVED, 2))

    def test_an_added_shop_is_never_sent_back_to_be_checked(self):
        row = self.added()
        self.assertEqual(shop_adding.try_again(row), 0)
        row.refresh_from_db()
        self.assertEqual(row.status, ShopToAdd.Status.ADDED)

    def test_what_an_added_shops_reading_is_doing(self):
        row = self.added()
        found = Retailer.objects.get(pk=row.retailer_id)
        self.assertEqual(shop_adding.reading_words(found, 0), ("Not read yet", False))
        found.error_streak, found.last_error = 2, "Could not fetch https://examplecards.co.uk/: HTTP Error 403: Forbidden"
        self.assertEqual(shop_adding.reading_words(found, 0), (
            "Not connecting, 2 failed reads: Could not fetch https://examplecards.co.uk/: HTTP Error 403: Forbidden", True))
        found.error_streak, found.last_error, found.last_ok_at = 0, "", timezone.now() - timedelta(minutes=20)
        self.assertEqual(shop_adding.reading_words(found, 124)[1], False)
        self.assertIn("124 prices", shop_adding.reading_words(found, 124)[0])
        self.assertEqual(shop_adding.reading_words(found, 0)[1], True)       # read, and nothing we sell on it
        self.assertIn("no prices found", shop_adding.reading_words(found, 0)[0])


class WorkerTests(TestCase):
    def test_the_background_reader_checks_waiting_shops_in_a_thread_of_their_own(self):
        from django.utils import timezone

        from catalogue.worker import Worker

        worker = Worker(threads=1, warm=True)
        with mock.patch("catalogue.worker.threading.Thread") as thread:
            worker.keep_shops_checked(timezone.now())
            thread.assert_not_called()   # nothing waiting
            shop_adding.take("examplecards.co.uk")
            worker.last_shops = None
            worker.keep_shops_checked(timezone.now())
            thread.assert_called_once()
            thread.return_value.start.assert_called_once()


class PageTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("ben", password="pw", is_staff=True, is_superuser=True)

    def test_the_owner_pastes_addresses_and_sees_what_happened(self):
        self.client.force_login(self.owner)
        url = reverse("add_shops")
        response = self.client.post(url, {"addresses": "examplecards.co.uk\nother.example"}, follow=True)
        self.assertContains(response, "2 shops to check.")
        self.assertContains(response, "Waiting: 2")
        self.assertContains(response, '<meta http-equiv="refresh" content="30">', html=False)
        row = ShopToAdd.objects.get(host="other.example")
        row.status, row.note = ShopToAdd.Status.NOT_ADDED, "Prices in USD, not pounds."
        row.save()
        page = self.client.get(url)
        self.assertContains(page, "Prices in USD, not pounds.")
        self.assertEqual(page["Cache-Control"], "private, no-store")
        self.client.post(url, {"again": row.pk})
        row.refresh_from_db()
        self.assertEqual((row.status, row.note), (ShopToAdd.Status.WAITING, ""))
        self.assertContains(self.client.get(reverse("admin:index")),
                            f'<a href="{url}" class="section">Add shops</a>', html=False)

    def added(self, host="examplecards.co.uk"):
        shop_adding.take(host)
        return shop_adding.check(ShopToAdd.objects.get(host=host), get=shop(shopify(f"https://{host}")))

    def test_an_added_shop_that_will_not_connect_is_deleted_at_one_tap_and_remembered(self):
        self.client.force_login(self.owner)
        url = reverse("add_shops")
        row = self.added()
        Retailer.objects.filter(pk=row.retailer_id).update(error_streak=2, last_error="HTTP Error 403: Forbidden")
        page = self.client.get(url)
        self.assertContains(page, "Not connecting, 2 failed reads: HTTP Error 403: Forbidden")
        self.assertContains(page, f'<button type="submit" name="delete" value="{row.pk}" class="button danger">Delete</button>',
                            html=True)
        response = self.client.post(url, {"delete": row.pk}, follow=True)
        self.assertRedirects(response, url)
        self.assertContains(response, "Example Cards is deleted. This page remembers it")
        self.assertFalse(Retailer.objects.exists())
        self.assertContains(response, "Added before, then deleted: 1")
        self.assertContains(response, "You added this before and deleted it on ")
        self.assertContains(response, "Deleted on Add shops. Its last read said: HTTP Error 403: Forbidden.")
        self.assertContains(response, f'<button type="submit" name="again" value="{row.pk}" class="button">Try again</button>',
                            html=True)
        self.assertNotContains(response, 'name="delete"')
        # Try again: checked afresh, and no longer held to the deletion.
        response = self.client.post(url, {"again": row.pk}, follow=True)
        self.assertContains(response, "It will be checked again within a minute, and added back if it passes.")
        row.refresh_from_db()
        self.assertEqual(row.status, ShopToAdd.Status.WAITING)
        self.assertFalse(RemovedShop.objects.exists())
        shop_adding.check(row, get=shop(shopify("https://examplecards.co.uk")))
        page = self.client.get(url)
        self.assertContains(page, "Added again")
        self.assertContains(page, "Added before and deleted on ")

    def test_pasting_a_shop_deleted_before_says_so_and_offers_to_try_again(self):
        self.client.force_login(self.owner)
        url = reverse("add_shops")
        row = self.added()
        crawl.delete_shop(Retailer.objects.get(pk=row.retailer_id), by="ben", reason="broken")
        other = ShopToAdd.objects.create(host="usd.example", address="https://usd.example",
                                         status=ShopToAdd.Status.NOT_ADDED, note="Prices in USD, not pounds.")
        response = self.client.post(url, {"addresses": "https://www.examplecards.co.uk/\nusd.example\nnew.example"},
                                    follow=True)
        self.assertRedirects(response, f"{url}?seen={row.pk}%2C{other.pk}")
        self.assertContains(response, "1 shop to check.")
        self.assertContains(response, "2 addresses already on this list: what happened before is at the top of the list.")
        page = response.content.decode()
        again = page.index('id="pasted-again"')
        self.assertLess(again, page.index("<h2>Shops pasted here</h2>"))
        top = page[again:page.index("<h2>Shops pasted here</h2>")]
        self.assertIn("You added this before and deleted it on ", top)
        self.assertIn("Website does not work. It was never read.", top)
        self.assertIn(f'name="again" value="{row.pk}" class="button">Try again</button>', top)
        self.assertIn("Prices in USD, not pounds.", top)
        self.assertIn(f'name="again" value="{other.pk}" class="button">Check again</button>', top)
        row.refresh_from_db()
        self.assertEqual(row.status, ShopToAdd.Status.REMOVED)        # pasting it again changed nothing
        self.assertNotIn('id="pasted-again"', self.client.get(url).content.decode())
        self.assertEqual(self.client.get(f"{url}?seen=nonsense,999999").status_code, 200)

    def test_a_shop_with_prices_is_deleted_from_the_page_that_says_what_goes_with_it(self):
        self.client.force_login(self.owner)
        url = reverse("add_shops")
        row = self.added()
        found = Retailer.objects.get(pk=row.retailer_id)
        make_listing(make_product(make_set(make_game())), found, price="39.99")
        confirm = f"{reverse('crawl_delete', args=[found.pk])}?from=add-shops"
        self.assertRedirects(self.client.post(url, {"delete": row.pk}), confirm)
        self.assertTrue(Retailer.objects.filter(pk=found.pk).exists())
        page = self.client.get(confirm)
        self.assertContains(page, "1 price on 1 product")
        self.assertContains(page, '<input type="hidden" name="from" value="add-shops">', html=True)
        self.assertContains(page, f'<a href="{url}">Keep it</a>', html=True)
        response = self.client.post(confirm, {"from": "add-shops", "reason": "broken", "note": ""}, follow=True)
        self.assertRedirects(response, url)
        self.assertFalse(Retailer.objects.exists())
        row.refresh_from_db()
        self.assertEqual((row.status, row.removed_why), (ShopToAdd.Status.REMOVED, "Website does not work. It was never read."))

    def test_a_shop_being_read_or_not_this_pages_is_not_deleted_from_here(self):
        self.client.force_login(self.owner)
        url = reverse("add_shops")
        row = self.added()
        run = ImportRun.objects.create(retailer_id=row.retailer_id)
        response = self.client.post(url, {"delete": row.pk}, follow=True)
        self.assertContains(response, "Example Cards is being read now, so it was not deleted.")
        self.assertTrue(Retailer.objects.exists())
        run.delete()
        # A shop that was on RipRaptor already when its address was pasted has no Delete here.
        ShopToAdd.objects.filter(pk=row.pk).update(status=ShopToAdd.Status.ALREADY)
        self.assertNotContains(self.client.get(url), 'name="delete"')
        self.assertContains(self.client.post(url, {"delete": row.pk}, follow=True), "not one this page can delete")
        self.assertTrue(Retailer.objects.exists())
        # Staff without leave to delete shops cannot delete one here either.
        ShopToAdd.objects.filter(pk=row.pk).update(status=ShopToAdd.Status.ADDED)
        staff = get_user_model().objects.create_user("helper", password="pw", is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.post(url, {"delete": row.pk}).status_code, 403)
        self.assertTrue(Retailer.objects.exists())

    def test_the_page_asks_the_database_the_same_few_things_however_many_shops(self):
        self.client.force_login(self.owner)
        for number in range(6):
            self.added(f"shop{number}.example")
        self.client.get(reverse("add_shops"))
        with self.assertNumQueries(FuzzyInt(4, 9)):
            self.client.get(reverse("add_shops"))

    def test_only_the_owners_staff_can_use_it(self):
        url = reverse("add_shops")
        self.assertEqual(self.client.get(url).status_code, 302)
        editor = get_user_model().objects.create_user("editor", password="pw", is_staff=True)
        from guides.apps import EDITORS

        editor.groups.add(Group.objects.get_or_create(name=EDITORS)[0])
        self.client.force_login(editor)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {"addresses": "x.example"}).status_code, 403)
        self.assertFalse(ShopToAdd.objects.exists())
