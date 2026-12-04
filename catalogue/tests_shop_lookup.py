"""Looking on a shop's own website for a link to its Trustpilot page (catalogue/shop_lookup.py). The owner, 4 Dec
2026: "check shops that haven't been checked yet ... go onto each of those shops and check if it can find the
Trustpilot review or not. And if it can, then I'll manually accept or not".

Only the shop's own home page is read, after its robots.txt allows it. Trustpilot is never read, and no label is set
by a program."""

from unittest import mock

from django.test import TestCase
from django.utils import timezone

from catalogue import importers, shop_lookup
from catalogue.models import Retailer, ShopCheck, ShopLookup
from catalogue.testing import make_retailer

Status = ShopLookup.Status
HOME = "https://www.kestrel.example/"
ROBOTS = "https://www.kestrel.example/robots.txt"
WIDGET = ('<footer><div class="trustpilot-widget" data-businessunit-id="5f1"><a href="https://uk.trustpilot.com/review/'
          'kestrel.example?utm_medium=trustbox" target="_blank">Trustpilot</a></div></footer>')


def site(pages):
    """A shop's website: ``pages`` by address (text, or an error to raise). Any other address is not found. Keeps
    what was asked for, in order."""
    asked = []

    def get(url):
        asked.append(url)
        page = pages.get(url)
        if page is None:
            raise importers.ImportError_(f"Could not fetch {url}: HTTP Error 404: Not Found")
        if isinstance(page, Exception):
            raise page
        return page.encode()

    get.asked = asked
    return get


def shop(name="Kestrel Cards", website=HOME, **fields):
    made = make_retailer(name)
    Retailer.objects.filter(pk=made.pk).update(website=website, **fields)
    made.refresh_from_db()
    return made


class LinksTests(TestCase):
    def test_the_review_pages_a_page_links_to_each_once_and_nothing_else(self):
        html = (WIDGET
                + '<a href="https://www.trustpilot.com/evaluate/www.kestrel.example">Review us</a>'
                + '<script type="application/ld+json">{"sameAs":["https:\\/\\/uk.trustpilot.com\\/review\\/kestrel.example"]}</script>'
                + '<a href="https://uk.trustpilot.com/">Trustpilot</a><a href="https://uk.trustpilot.com/review/supplier.example.">x</a>'
                + '<a href="https://nottrustpilot.example/review/kestrel.example">y</a>')
        self.assertEqual(shop_lookup.links_in(html), [
            ("https://uk.trustpilot.com/review/kestrel.example", "kestrel.example"),
            ("https://uk.trustpilot.com/review/supplier.example", "supplier.example")])
        self.assertEqual(shop_lookup.links_in("<p>We are on Trustpilot.</p>"), [])

    def test_the_shops_own_page_is_picked_before_anyone_elses(self):
        links = [("https://uk.trustpilot.com/review/supplier.example", "supplier.example"),
                 ("https://uk.trustpilot.com/review/kestrel.example", "kestrel.example")]
        self.assertEqual(shop_lookup.pick(links, "kestrel.example"), ("https://uk.trustpilot.com/review/kestrel.example", True))
        self.assertEqual(shop_lookup.pick(links[:1], "kestrel.example"), ("https://uk.trustpilot.com/review/supplier.example", False))
        self.assertEqual(shop_lookup.pick([], "kestrel.example"), ("", False))


class LookTests(TestCase):
    def setUp(self):
        self.kestrel = shop()
        self.row = ShopLookup.objects.create(retailer=self.kestrel)

    def look(self, pages):
        get = site(pages)
        shop_lookup.look(self.row, get=get)
        self.row.refresh_from_db()
        self.kestrel.refresh_from_db()
        return get

    def test_a_link_on_the_home_page_becomes_a_finding_for_the_owner_and_sets_no_label(self):
        get = self.look({HOME: WIDGET})
        self.assertEqual((self.row.status, self.row.link), (Status.FOUND, "https://uk.trustpilot.com/review/kestrel.example"))
        self.assertIsNotNone(self.row.looked_at)
        found = ShopCheck.objects.get(retailer=self.kestrel)
        self.assertEqual((found.label, found.review_site, found.reviews_url, found.sources, found.answered),
                         ("new", "Trustpilot", "https://uk.trustpilot.com/review/kestrel.example",
                          ["https://uk.trustpilot.com/review/kestrel.example"], False))
        self.assertIsNone(found.rating_seen)          # no score is known: the review site was never read
        self.assertIsNone(found.review_count_seen)
        self.assertEqual(found.reason, "")            # the words a shopper reads are the owner's to write
        self.assertIn("have not been read", found.notes)
        self.assertEqual(self.kestrel.trust, "")      # nothing is labelled by a program
        # Only the shop's own website was asked for anything.
        self.assertEqual(get.asked, [ROBOTS, HOME])

    def test_a_link_for_another_address_is_found_and_said_to_be_someone_elses(self):
        self.look({HOME: '<a href="https://uk.trustpilot.com/review/supplier.example">Trustpilot</a>'})
        self.assertEqual(self.row.status, Status.FOUND)
        self.assertIn("another address", self.row.note)
        self.assertIn("Check it is this shop's before you accept it.", ShopCheck.objects.get(retailer=self.kestrel).notes)

    def test_no_link_is_kept_as_looked_at_with_no_finding(self):
        self.look({HOME: "<p>Sealed cards, posted from Kent.</p>"})
        self.assertEqual((self.row.status, self.row.note), (Status.NONE, "No Trustpilot link on its home page."))
        self.assertFalse(ShopCheck.objects.exists())

    def test_a_shop_that_asks_readers_to_stay_out_is_not_read(self):
        get = self.look({ROBOTS: "User-agent: *\nDisallow: /\n", HOME: WIDGET})
        self.assertEqual(self.row.status, Status.UNREAD)
        self.assertIn("Nothing is worked round.", self.row.note)
        self.assertEqual(get.asked, [ROBOTS])          # its home page was never opened
        self.assertFalse(ShopCheck.objects.exists())

    def test_a_shop_that_turns_the_reader_away_is_not_read(self):
        get = self.look({ROBOTS: importers.ImportError_(f"Could not fetch {ROBOTS}: HTTP Error 403: Forbidden"), HOME: WIDGET})
        self.assertEqual((self.row.status, get.asked), (Status.UNREAD, [ROBOTS]))
        self.row.status = Status.WAITING
        self.look({HOME: importers.ImportError_(f"Could not fetch {HOME}: HTTP Error 403: Forbidden")})
        self.assertEqual((self.row.status, self.row.note),
                         (Status.UNREAD, "Its home page could not be read. Nothing is worked round."))

    def test_a_shop_switched_off_or_with_no_address_is_never_read(self):
        Retailer.objects.filter(pk=self.kestrel.pk).update(is_active=False)
        self.row.refresh_from_db()
        get = self.look({HOME: WIDGET})
        self.assertEqual((self.row.status, get.asked), (Status.UNREAD, []))
        Retailer.objects.filter(pk=self.kestrel.pk).update(is_active=True, website="")
        self.row = ShopLookup.objects.get(pk=self.row.pk)
        get = self.look({HOME: WIDGET})
        self.assertEqual((self.row.status, self.row.note, get.asked),
                         (Status.UNREAD, "No website address is saved for this shop.", []))

    def test_a_finding_or_a_label_the_shop_has_is_never_written_over(self):
        ShopCheck.objects.create(retailer=self.kestrel, label="caution", reason="Orders not arriving.", loaded_at=timezone.now())
        self.look({HOME: WIDGET})
        self.assertEqual(ShopCheck.objects.get(retailer=self.kestrel).label, "caution")


class AskTests(TestCase):
    def test_only_shops_switched_on_with_no_label_no_finding_and_no_look_are_put_in_line(self):
        fresh = shop()
        labelled = shop("Harbour Games", "https://harbourgames.example/", trust="checked")
        loaded = shop("Moor Toys", "https://moortoys.example/")
        ShopCheck.objects.create(retailer=loaded, label="new", loaded_at=timezone.now())
        off = shop("Quay Cards", "https://quaycards.example/", is_active=False)
        market = shop("eBay", "https://www.ebay.co.uk/", source_type=Retailer.Source.EBAY)
        looked = shop("Tor Games", "https://torgames.example/")
        ShopLookup.objects.create(retailer=looked, status=Status.NONE, looked_at=timezone.now())
        self.assertEqual(shop_lookup.ask(), 1)
        self.assertEqual(list(ShopLookup.objects.filter(status=Status.WAITING).values_list("retailer__name", flat=True)),
                         [fresh.name])
        self.assertFalse(ShopLookup.objects.filter(retailer__in=[labelled, loaded, off, market]).exists())
        self.assertEqual(shop_lookup.ask(), 0)          # pressing it again adds nothing
        # Again: those looked at before with no link, or not read.
        self.assertEqual(shop_lookup.ask(again=True), 1)
        self.assertEqual(ShopLookup.objects.get(retailer=looked).status, Status.WAITING)

    def test_waiting_shops_are_looked_at_and_one_fault_never_stops_the_rest(self):
        first, second = shop(), shop("Moor Toys", "https://moortoys.example/")
        shop_lookup.ask()
        self.assertTrue(shop_lookup.waiting())
        get = site({HOME: WIDGET, "https://moortoys.example/": "<p>Toys.</p>"})
        self.assertEqual(shop_lookup.look_waiting(get=get), 2)
        self.assertEqual({row.retailer_id: row.status for row in ShopLookup.objects.all()},
                         {first.pk: Status.FOUND, second.pk: Status.NONE})
        self.assertFalse(shop_lookup.waiting())
        # Every address asked for is on a shop's own website.
        self.assertTrue(all(url.startswith(("https://www.kestrel.example/", "https://moortoys.example/")) for url in get.asked))
        shop_lookup.ask(again=True)
        with mock.patch("catalogue.shop_lookup.look", side_effect=RuntimeError("boom")):
            self.assertEqual(shop_lookup.look_waiting(), 1)
        self.assertEqual(ShopLookup.objects.get(retailer=second).note, "The look failed: try again.")


class WorkerTests(TestCase):
    def test_the_background_reader_looks_at_waiting_shops_in_its_shop_thread(self):
        from catalogue.worker import Worker, check_shops

        worker = Worker(threads=1, warm=True)
        with mock.patch("catalogue.worker.threading.Thread") as thread:
            worker.keep_shops_checked(timezone.now())
            thread.assert_not_called()   # nothing waiting
            shop()
            shop_lookup.ask()
            worker.last_shops = None
            worker.keep_shops_checked(timezone.now())
            thread.assert_called_once()
        with mock.patch("catalogue.shop_lookup.look_waiting") as looked, mock.patch("catalogue.worker.connections"):
            check_shops()
            looked.assert_called_once()
