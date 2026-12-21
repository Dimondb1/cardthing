"""A shop that asked not to be on RipRaptor stays off for good (catalogue/opt_out.py), and what each robots.txt said is
kept (models.RobotsRecord). The owner's brief, 21 Dec 2026: "Ensure the retailer opt-out process prevents subsequent
automatic reactivation" and "Maintain an audit trail of crawling restrictions, checks and retailer exclusions"."""

from datetime import timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from inbox import shops as inbox_shops
from inbox.models import ShopContact, ShopRemoval

from . import crawl, delivery, helper, importers, opt_out, robots, shop_adding
from .management.commands import check_delivery
from .models import (Helper, ImportRun, Listing, Product, RemovedShop, Retailer, RobotsRecord, ShopNote, ShopOptOut,
                     ShopProduct, ShopToAdd)
from .testing import make_game, make_listing, make_product, make_retailer, make_set
from .tests_robots import ALL_CLOSED, BASE, SHOPIFY, ShopCase


class OptOutCase(ShopCase):
    def setUp(self):
        super().setUp()
        self.store = self.shop(website="https://www.card-shop.example/")

    def off(self, **kwargs):
        return opt_out.record("Card Shop", self.store.website, how=ShopOptOut.How.EMAIL, **kwargs)


class HostTests(OptOutCase):
    def test_an_address_is_covered_however_it_is_written_and_so_is_one_inside_it(self):
        self.assertEqual(opt_out.covers("https://card-shop.example/"), "")
        self.off()
        for address in ("https://card-shop.example/", "http://WWW.card-shop.example/products/x", "card-shop.example",
                        "https://shop.card-shop.example", "https://card-shop.example:443/"):
            with self.subTest(address=address):
                self.assertEqual(opt_out.covers(address), "card-shop.example")
        for address in ("https://other-card-shop.example/", "https://card-shop.example.net/", "", None, "http://[bad"):
            with self.subTest(address=address):
                self.assertEqual(opt_out.covers(address), "")

    def test_an_address_many_shops_share_is_never_opted_out(self):
        for shared in ("https://myshopify.com/", "co.uk", "https://www.ebay.co.uk/"):
            self.assertEqual(opt_out.record("Someone", shared), [])
        self.assertEqual(ShopOptOut.objects.count(), 0)
        with self.assertRaises(ValidationError):
            ShopOptOut(name="Someone", host="myshopify.com").full_clean()


class StaysOffTests(OptOutCase):
    def test_nothing_is_asked_of_it_again_not_even_its_robots_txt(self):
        self.pages = {"/robots.txt": SHOPIFY.encode(), "/products.json?limit=250&page=1": b'{"products": []}'}
        self.off()
        for url in (f"{BASE}/products.json?limit=250&page=1", f"{BASE}/robots.txt", "https://www.card-shop.example/"):
            with self.subTest(url=url), self.assertRaises(importers.OptedOut):
                importers.fetch(url)
        with robots.agreed(), self.assertRaises(importers.OptedOut):      # nor a feed it once approved
            importers.fetch(f"{BASE}/feed.csv")
        self.assertIn("asked not to be on RipRaptor", importers.run_import(self.store).error)
        self.assertEqual(self.asked, [])

    def test_it_cannot_be_switched_on_whoever_saves_it(self):
        self.off()
        self.store.refresh_from_db()
        self.assertFalse(self.store.is_active)
        self.store.is_active = True
        with self.assertRaisesMessage(ValidationError, "asked not to be on RipRaptor"):
            self.store.clean()
        self.store.save()
        self.assertFalse(Retailer.objects.get(pk=self.store.pk).is_active)
        self.store.is_active = True
        self.store.save(update_fields=["name"])
        self.assertFalse(Retailer.objects.get(pk=self.store.pk).is_active)
        # Another entry for the same shop, under another name.
        again = make_retailer("Card Shop Two", website="https://shop.card-shop.example/", is_active=True)
        self.assertFalse(Retailer.objects.get(pk=again.pk).is_active)
        # A shop at an address of its own is untouched.
        self.assertTrue(make_retailer("Other Shop", website="https://other.example/").is_active)

    def test_no_way_of_adding_a_shop_brings_it_back(self):
        self.off()
        RemovedShop.record(self.store)
        self.store.delete()
        shop_adding.take_rows("https://card-shop.example/")
        row = ShopToAdd.objects.get()
        for _attempt in range(2):
            shop_adding.try_again(row)       # which forgets a shop the owner only deleted
            row.refresh_from_db()
            shop_adding.check(row, get=lambda url: self.fail(f"asked for {url}"))
            self.assertEqual((row.status, row.note), (ShopToAdd.Status.NOT_ADDED, shop_adding.ASKED_TO_STAY_OFF))
        self.assertEqual(shop_adding.add_passed(row).status, ShopToAdd.Status.NOT_ADDED)
        said = StringIO()
        call_command("discover_shops", "card-shop.example", stdout=said)
        self.assertIn("asked not to be on RipRaptor", said.getvalue())
        self.assertEqual((Retailer.objects.count(), self.asked), (0, []))

    def test_an_update_never_adds_one_from_the_shop_list(self):
        from .management.commands import setup_shops

        slug, name, website = setup_shops.SHOPS[0][:3]
        opt_out.record(name, website)
        said = StringIO()
        call_command("setup_shops", stdout=said)
        self.assertIn(f"{name}: asked not to be on RipRaptor, not added", said.getvalue())
        self.assertFalse(Retailer.objects.filter(slug=slug).exists())

    def test_the_laptop_is_never_given_it(self):
        laptop = Helper.objects.create(name="Laptop", key_hash="x" * 64, max_shops=4)
        Retailer.objects.filter(pk=self.store.pk).update(last_ok_at=timezone.now() - timedelta(hours=9))
        robots.note(f"{BASE}/robots.txt", b"")
        self.off()
        self.assertEqual(helper.claim(laptop, 4), [])

    def test_its_prices_leave_the_site_its_history_says_so_and_its_records_are_kept(self):
        product = make_product(make_set(make_game()))
        listing = make_listing(product, self.store, price="10.00", url=f"{BASE}/products/x")
        self.assertIn(listing, Listing.objects.live())
        self.off(note="Email from Sam, 21 Dec 2026", by="ben")
        self.assertNotIn(listing, Listing.objects.live())
        self.assertTrue(Listing.objects.filter(pk=listing.pk).exists())
        note = ShopNote.objects.get(retailer=self.store)
        self.assertEqual((note.reason, note.note, note.by), (ShopNote.Reason.OPTED_OUT, "Email from Sam, 21 Dec 2026", "ben"))
        self.off()                                      # asked twice: one row, one line of history
        self.assertEqual((ShopOptOut.objects.count(), ShopNote.objects.count()), (1, 1))

    def test_its_photos_stop_standing_for_products_here_and_another_shops_takes_over(self):
        base = make_set(make_game())
        own, borrowed, other = (make_product(base, name=f"Box {n}", slug=f"box-{n}") for n in range(3))
        cdn = "https://cdn.shopify.com/s/files/1/box.png"
        rival = make_retailer("Rival", website="https://rival.example/")
        for product, url in ((own, cdn), (borrowed, "https://www.card-shop.example/b.png"), (other, "https://rival.example/o.png")):
            make_listing(product, self.store, price="10.00", url=f"{BASE}/products/{product.slug}")
            Product.objects.filter(pk=product.pk).update(image_url=url)
        ShopProduct.objects.create(retailer=self.store, url=f"{BASE}/products/box-0", title="Box", image_url=cdn,
                                   product=own, status=ShopProduct.Status.LINKED)
        ShopProduct.objects.create(retailer=rival, url="https://rival.example/box-0", title="Box", product=own,
                                   image_url="https://rival.example/own.png", status=ShopProduct.Status.LINKED)
        self.off()
        self.assertEqual([Product.objects.get(pk=p.pk).image_url for p in (own, borrowed, other)],
                         ["https://rival.example/own.png", "", "https://rival.example/o.png"])
        self.assertEqual(self.asked, [])

    def test_only_a_written_reason_ends_it_and_the_shop_is_still_the_owners_to_switch_on(self):
        self.off()
        row = ShopOptOut.objects.get()
        with self.assertRaises(ValueError):
            opt_out.lift(row, "  ")
        opt_out.lift(row, "Sam emailed to come back, 3 Jan 2027", by="ben")
        self.store.refresh_from_db()
        self.assertFalse(self.store.is_active)
        self.store.is_active = True
        self.store.clean()
        self.store.save()
        self.assertTrue(Retailer.objects.get(pk=self.store.pk).is_active)
        self.assertEqual(ShopNote.objects.first().reason, ShopNote.Reason.OPTED_BACK)
        # Asked to come off again: the same row, in force again.
        self.off()
        row.refresh_from_db()
        self.assertEqual((row.lifted_at, row.lifted_note, ShopOptOut.objects.count()), (None, "", 1))


class RequestTests(OptOutCase):
    def removal(self, **kwargs):
        kwargs = {"retailer": self.store, "domain": "card-shop.example", **kwargs}
        return ShopRemoval.objects.create(name="Sam", shop_url="card-shop.example", email="hello@card-shop.example", **kwargs)

    def test_taking_a_shop_off_on_request_keeps_it_off_after_the_request_is_deleted(self):
        removal = self.removal()
        self.assertEqual(inbox_shops.take_off(removal, by="ben"), self.store)
        self.assertEqual(ShopContact.objects.get(retailer=self.store).status, ShopContact.Status.DO_NOT_EMAIL)
        removal.delete()
        self.assertEqual(opt_out.covers(BASE), "card-shop.example")
        kept = ShopOptOut.objects.get()
        self.assertNotIn("Sam", f"{kept.name} {kept.note}")          # the business, never the person
        self.assertNotIn("hello@", f"{kept.name} {kept.note}")

    def test_one_not_on_ripraptor_yet_is_never_added_later(self):
        self.store.delete()
        self.assertIsNone(inbox_shops.take_off(self.removal(retailer=None)))
        self.assertEqual(opt_out.covers(BASE), "card-shop.example")

    def test_shops_taken_off_before_this_are_kept_off_by_the_next_update(self):
        self.store.is_active = False
        self.store.save()
        self.removal(removed_at=timezone.now(), handled_at=timezone.now())
        self.removal(domain="still-asking.example", retailer=None)      # not taken off: not opted out
        self.assertEqual(opt_out.adopt(), ["Card Shop"])
        self.assertEqual(opt_out.adopt(), [])
        self.assertEqual(list(ShopOptOut.objects.values_list("host", flat=True)), ["card-shop.example"])
        # One the owner has since let back is not taken off again.
        opt_out.lift(ShopOptOut.objects.get(), "It asked to come back")
        self.assertEqual(opt_out.adopt(), [])
        self.assertEqual(opt_out.covers(BASE), "")

    def test_the_owner_adds_and_ends_one_in_admin_and_can_never_delete_one(self):
        owner = get_user_model().objects.create_superuser("owner", "o@example.com", "pw")
        self.client.force_login(owner)
        page = reverse("admin:catalogue_shopoptout_add")
        self.client.post(page, {"name": "Card Shop", "host": "https://www.card-shop.example/about", "asked_on": "2026-12-21",
                                "how": "email", "note": ""})
        row = ShopOptOut.objects.get()
        self.assertEqual(row.host, "card-shop.example")
        self.assertFalse(Retailer.objects.get(pk=self.store.pk).is_active)
        change = reverse("admin:catalogue_shopoptout_change", args=[row.pk])
        self.assertEqual(self.client.post(reverse("admin:catalogue_shopoptout_delete", args=[row.pk])).status_code, 403)
        self.client.post(change, {"name": "Card Shop", "asked_on": "2026-12-21", "how": "email", "note": "",
                                  "lifted_note": "Sam asked to come back"})
        row.refresh_from_db()
        self.assertIsNotNone(row.lifted_at)
        self.assertContains(self.client.get(reverse("admin:catalogue_shopoptout_changelist")), "Card Shop")


class RecordTests(ShopCase):
    def test_each_change_of_answer_is_a_row_with_the_days_it_was_seen(self):
        shop = self.shop()
        for text in (SHOPIFY.encode(), SHOPIFY.encode(), ALL_CLOSED, 403, 404, 503):
            cache.clear()
            self.pages = {"/robots.txt": text, "/a": b"a"}
            with mock.patch.object(shop_limits_start(), "start"):
                try:
                    importers.fetch(f"{BASE}/a")
                except importers.ImportError_:
                    pass
        rows = list(RobotsRecord.objects.order_by("pk"))
        outcomes = RobotsRecord.Outcome
        self.assertEqual([row.outcome for row in rows], [outcomes.OPEN, outcomes.CLOSED, outcomes.REFUSED, outcomes.NONE,
                                                         outcomes.UNREADABLE])
        self.assertEqual((rows[0].checks, rows[0].closes, rows[0].retailer), (2, "basket", shop))
        self.assertGreaterEqual(rows[0].last_at, rows[0].first_at)
        self.assertIn("Disallow: /cart/", rows[0].said)
        self.assertIn("product list", rows[1].closes)

    def test_a_record_that_cannot_be_written_never_stops_a_read(self):
        self.pages = {"/robots.txt": b"", "/a": b"a"}
        with mock.patch.object(RobotsRecord.objects, "create", side_effect=RuntimeError("full")), \
                self.assertLogs("catalogue.robots", "ERROR"):
            self.assertEqual(importers.fetch(f"{BASE}/a"), b"a")

    def test_the_owner_reads_the_record_and_cannot_change_it(self):
        self.shop()
        robots.note(f"{BASE}/robots.txt", b"User-agent: *\nCrawl-delay: 10\nDisallow: /\n")
        self.client.force_login(get_user_model().objects.create_superuser("owner", "o@example.com", "pw"))
        self.assertContains(self.client.get(reverse("admin:catalogue_robotsrecord_changelist")),
                            "Asks us not to read its products")
        row = RobotsRecord.objects.get()
        self.assertEqual(float(row.delay), 10.0)
        page = self.client.get(reverse("admin:catalogue_robotsrecord_change", args=[row.pk]))
        self.assertNotContains(page, 'name="_save"')

    def test_a_shop_read_again_after_a_day_has_its_file_read_again_and_a_new_answer_obeyed(self):
        """Test robots.txt changes (the brief, section 8): open one day, closed the next, open again."""
        shop = self.shop()
        product_list = "/products.json?limit=250&page=1"
        self.pages = {"/robots.txt": SHOPIFY.encode(), product_list: b'{"products": []}'}
        self.assertEqual(importers.run_import(shop).error, "")
        self.pages["/robots.txt"] = ALL_CLOSED
        with self.later(robots.KEEP + 60):
            self.asked.clear()
            run = importers.run_import(shop)
            self.assertTrue(run.error.startswith(importers.ROBOTS_NO))
            self.assertEqual(self.asked, ["/robots.txt"])
            crawl.finish_read(shop, run, timezone.now(), 1)
        self.assertEqual(crawl.cause_of(shop, crawl.STOPPED, timezone.now()), crawl.ROBOTS)
        self.pages["/robots.txt"] = SHOPIFY.encode()
        with self.later(2 * robots.KEEP + 120):
            self.assertEqual(importers.run_import(shop).error, "")
        self.assertEqual(ImportRun.objects.filter(retailer=shop).count(), 3)


def shop_limits_start():
    from . import shop_limits

    return shop_limits


class BasketTests(ShopCase):
    """The delivery check's test basket obeys robots.txt: Shopify's own file closes /cart to every robot."""

    def products(self):
        import json

        return json.dumps({"products": [{"title": "Pokemon Prismatic Evolutions Booster Bundle", "handle": "b", "tags": [],
                                         "product_type": "Trading Card Games", "variants": [
                                             {"id": 1, "price": "25.00", "available": True, "requires_shipping": True}]}]}).encode()

    def test_no_basket_is_made_where_the_shop_closes_its_basket(self):
        self.pages = {"/robots.txt": SHOPIFY.encode(), "/products.json?limit=250": self.products()}
        session = mock.Mock()
        self.assertEqual(delivery.shopify_delivery(BASE, session=session), (None, False))
        session.post.assert_not_called()
        opener = mock.Mock()
        with mock.patch.object(importers, "public_opener", return_value=opener):
            basket = delivery.CartSession()
            for ask in (lambda: basket.get(f"{BASE}/cart/shipping_rates.json"), lambda: basket.post(f"{BASE}/cart/add.js", {}),
                        lambda: delivery.CartSession().post(f"{BASE}/cart/clear.js", {})):
                with self.assertRaises(importers.RobotsRefused):
                    ask()
        opener.open.assert_not_called()

    def test_a_charge_the_basket_gave_before_stands_for_half_a_year_then_the_delivery_page_is_believed(self):
        shop = self.shop(website=BASE + "/", delivery_cost="4.95",
                         delivery_note="Standard £4.95 (basket check), free over £50 (delivery page), read 25 Oct 2026")
        shop.refresh_from_db()
        read = check_delivery.basket_read(shop)
        self.assertEqual(read.isoformat(), "2026-10-25")
        self.assertIsNone(check_delivery.basket_read(shop, today=read + check_delivery.BASKET_STANDS + timedelta(days=1)))
        page = delivery.Finding(url=f"{BASE}/pages/delivery", cost=delivery.Decimal("1.99"), free_over=delivery.Decimal("60"),
                                cost_quote="", free_quote="")
        with mock.patch.object(check_delivery, "check_delivery", return_value=page), \
                mock.patch.object(check_delivery, "shopify_delivery", return_value=(None, False)):
            for _week in range(2):       # the day the basket was read is not lost when the note is written again
                check_delivery.Command(stdout=StringIO()).check_shop(shop, True, "21 Dec 2026")
                shop.refresh_from_db()
                self.assertEqual((str(shop.delivery_cost), str(shop.free_delivery_over)), ("4.95", "60.00"))
                self.assertIn("basket check, read 25 Oct 2026", shop.delivery_note)
                self.assertEqual(check_delivery.basket_read(shop), read)


class CaseIsolation(TestCase):
    def test_the_list_is_read_once_and_again_after_a_change(self):
        cache.clear()
        with self.assertNumQueries(1):
            opt_out.covers(BASE)
            opt_out.covers(BASE)
        ShopOptOut.objects.create(name="Card Shop", host="card-shop.example")
        self.assertEqual(opt_out.covers(BASE), "card-shop.example")
