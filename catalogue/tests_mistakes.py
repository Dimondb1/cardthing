"""Possible pricing mistakes (catalogue/mistakes.py): a UK shop's price far too low on what is very likely the right
product, listed at the top of Things to check and told to the owner's phone. The owner, 4 Dec 2026: "Is there a way to
find a product that is probably so accidentally discounted that it was a mistake and put that in the admin"; he chose
"List, plus tell my phone"."""

from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import mail, mistakes, notify, sanity, testing
from .models import Listing, Product, Retailer, WorkerState
from .testing import make_game, make_product, make_retailer, make_set


def make_listing(product, retailer, **fields):
    """A shop's page as the reader keeps it, with the shop's own title: our name unless the test gives another, as
    a right match has. A notice needs the title to be our name (mistakes.names_ours)."""
    fields.setdefault("title", product.name)
    return testing.make_listing(product, retailer, **fields)


NOTIFY = {"RIPRAPTOR_ZEPTOMAIL_TOKEN": "tok", "RIPRAPTOR_MAIL_FROM": "alerts@ripraptor.com",
          "RIPRAPTOR_SITE_URL": "https://ripraptor.com", "RIPRAPTOR_INBOX_NOTIFY_EMAIL": "owner@example.com",
          "RIPRAPTOR_NTFY_TOPIC": "rr-test-topic", "RIPRAPTOR_NTFY_URL": "https://ntfy.sh"}
EAN = "0820650859847"


class MistakeCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set = make_set(make_game())
        self.box = make_product(self.set, name="Prismatic Evolutions Booster Box", slug="pe-box",
                                product_type=Product.Type.BOOSTER_BOX, ean=EAN)
        self.harbour, self.north, self.kestrel = (make_retailer(name) for name in
                                                  ("Harbour Games", "Northgate Cards", "Kestrel Cards"))
        make_listing(self.box, self.harbour, price="150.00")
        make_listing(self.box, self.north, price="148.00")
        self.offer = make_listing(self.box, self.kestrel, price="149.00")
        sanity.judge_product(self.box.pk)

    def reprice(self, listing, price, **fields):
        """The shop's next read finds another price at the same link, and the product is judged again."""
        Listing.objects.filter(pk=listing.pk).update(price=Decimal(price), last_checked=timezone.now(), **fields)
        sanity.judge_product(listing.product_id, repriced=[listing.pk])
        listing.refresh_from_db()
        return listing


class FindingTests(MistakeCase):
    def test_a_price_that_fell_far_below_at_the_same_link_is_one(self):
        self.assertEqual(mistakes.found(), [])                       # three shops within a pound or two: nothing
        self.reprice(self.offer, "60.00")
        self.assertEqual((self.offer.sanity, self.offer.last_ok_price), (Listing.Sanity.DOUBTFUL, Decimal("149.00")))
        row, = mistakes.found()
        self.assertEqual(row.pk, self.offer.pk)
        # The right product because the same link sold at a normal price before; measured against the other shops.
        self.assertEqual((row.sure, row.others, row.others_count, row.usual, row.under, row.sale),
                         ("dropped", Decimal("149.00"), 2, Decimal("149.00"), 59, False))
        # Under a third of the others, the site keeps it out of the comparison: listed all the same.
        self.reprice(self.offer, "15.00")
        self.assertEqual(self.offer.sanity, Listing.Sanity.EXCLUDED)
        self.assertEqual([(row.pk, row.under) for row in mistakes.found()], [(self.offer.pk, 89)])

    def test_the_shops_own_barcode_is_proof_without_an_earlier_price(self):
        tollgate = make_retailer("Tollgate TCG")
        new = make_listing(self.box, tollgate, price="55.00", shop_ean=EAN,
                           title="Pokemon Prismatic Evolutions Booster Box")
        sanity.judge_product(self.box.pk)
        new.refresh_from_db()
        self.assertEqual((new.sanity, new.last_ok_price), (Listing.Sanity.DOUBTFUL, None))
        row, = mistakes.found()
        self.assertEqual((row.pk, row.sure), (new.pk, "barcode"))
        # With no barcode, or another product's, a new link this cheap proves nothing: more likely a wrong match.
        for theirs in ("", None, "5012345678900"):
            Listing.objects.filter(pk=new.pk).update(shop_ean=theirs)
            self.assertEqual(mistakes.found(), [])

    def test_a_pack_page_filed_under_a_box_is_a_wrong_match_whatever_its_barcode(self):
        """The owner, 4 Dec 2026, of the first notice: "Ones a booster box ones a booster pack quite clearly". It
        named two shop pages for a single booster pack, each filed under our booster box and carrying its barcode,
        87% and 89% under the other shops."""
        tollgate = make_retailer("Tollgate TCG")
        game = make_game(name="Yu-Gi-Oh!", slug="yugioh")
        box = make_product(make_set(game, name="Glorious Victors", slug="glorious-victors", code=""),
                           name="Glorious Victors Booster Box (24 Count)", slug="glorious-victors-booster-box-24-count",
                           product_type=Product.Type.BOOSTER_BOX, ean=EAN)
        make_listing(box, self.harbour, price="57.00")
        make_listing(box, self.north, price="57.90")
        pack = make_listing(box, tollgate, price="5.90", shop_ean=EAN, title="Yu-Gi-Oh! Glorious Victors Booster Pack",
                            url="https://www.tollgate-tcg.example/products/yu-gi-oh-glorious-victors-booster-pack")
        sanity.judge_product(box.pk)
        pack.refresh_from_db()
        self.assertEqual(pack.sanity, Listing.Sanity.EXCLUDED)
        self.assertEqual(mistakes.wrong_product(pack), "the shop's title says booster pack, not booster box")
        self.assertEqual(mistakes.found(), [])
        # The address alone says so, when the shop's title was changed and its address left.
        Listing.objects.filter(pk=pack.pk).update(title="Glorious Victors Booster Box (24 Count)")
        self.assertEqual(mistakes.found(), [])
        # A title that names no kind is no proof on a barcode alone: a shop puts the box's barcode on its packs.
        Listing.objects.filter(pk=pack.pk).update(title="Yu-Gi-Oh! Glorious Victors Booster",
                                                  url="https://www.tollgate-tcg.example/products/glorious-victors")
        self.assertEqual(mistakes.found(), [])
        # Named as the box it is, by the title or by the address, it is listed.
        Listing.objects.filter(pk=pack.pk).update(title="Yu-Gi-Oh! Glorious Victors Booster Box")
        self.assertEqual([row.sure for row in mistakes.found()], ["barcode"])
        Listing.objects.filter(pk=pack.pk).update(
            title="Glorious Victors", url="https://www.tollgate-tcg.example/products/glorious-victors-booster-box")
        self.assertEqual([row.sure for row in mistakes.found()], ["barcode"])

    def test_one_item_filed_under_a_set_of_several_is_a_wrong_match_whatever_its_barcode(self):
        """One barcode covers a set of four scene boxes and each box of it (matching.unit_conflict)."""
        magic = make_game(name="Magic: The Gathering", slug="magic-the-gathering")
        four = make_product(make_set(magic, name="FINAL FANTASY", slug="final-fantasy", code="FIN"),
                            name="FINAL FANTASY Holiday Scene Box Set of 4", slug="ff-scene-set-of-4",
                            product_type=Product.Type.COLLECTION_BOX, ean=EAN)
        make_listing(four, self.harbour, price="150.00")
        make_listing(four, self.north, price="179.95")
        one = make_listing(four, self.kestrel, price="44.95", shop_ean=EAN,
                           title="Magic: The Gathering - FINAL FANTASY Holiday Scene Box - Garland at the Chaos Shrine")
        sanity.judge_product(four.pk)
        one.refresh_from_db()
        self.assertEqual(one.sanity, Listing.Sanity.EXCLUDED)
        self.assertEqual(mistakes.wrong_product(one), "one item, not the set")
        self.assertEqual(mistakes.found(), [])
        Listing.objects.filter(pk=one.pk).update(title="MTG Final Fantasy Scene Boxes (All 4)")
        self.assertEqual([row.sure for row in mistakes.found()], ["barcode"])

    def test_a_title_that_names_another_thing_is_never_one(self):
        """The owner, 4 Dec 2026, of one deck at £27.80 on our display of all four decks, the same barcode on both
        and a link whose price fell from the display's: "One is a 4 pack one is 2. Why are we still getting these".
        Neither the barcode nor the fall is proof when the shop's own title names something ours does not."""
        star_wars = make_game(name="Star Wars: Unlimited", slug="star-wars-unlimited")
        display = make_product(make_set(star_wars, name="Twin Suns", slug="twin-suns", code=""),
                               name="Twin Suns Deck Display (All 4 Decks)", slug="twin-suns-display",
                               product_type=Product.Type.DECK, ean=EAN)
        make_listing(display, self.harbour, price="109.90")
        make_listing(display, self.north, price="104.00")
        deck = make_listing(display, self.kestrel, price="109.90", shop_ean=EAN,
                            title="Star Wars: Unlimited - Twin Suns Deck Display")
        sanity.judge_product(display.pk)
        # The shop's page now holds one deck, its old address kept.
        deck = self.reprice(deck, "24.90", title="Star Wars: Unlimited - Twin Suns Deck - Master and Apprentice",
                            url="https://www.kestrel.example/star-wars-unlimited-twin-suns-deck-master-and-apprentice")
        self.assertEqual(deck.last_ok_price, Decimal("109.90"))
        self.assertEqual(mistakes.found(), [])
        # Named as ours, it is one: in its own words, with the game's name and a plural.
        for title in ("Star Wars: Unlimited - Twin Suns Deck Display", "Star Wars Unlimited Twin Suns Decks (All 4)"):
            with self.subTest(title=title):
                Listing.objects.filter(pk=deck.pk).update(title=title)
                self.assertEqual([row.pk for row in mistakes.found()], [deck.pk])
        # A title that names a character more is not ours, though every word of the set's is in it but one.
        Listing.objects.filter(pk=deck.pk).update(title="Twin Suns Deck Display Count Dooku")
        self.assertEqual(mistakes.found(), [])

    def test_a_link_that_fell_is_not_one_once_the_shop_says_it_is_another_product(self):
        self.reprice(self.offer, "60.00")
        self.assertEqual(len(mistakes.found()), 1)
        for title in ("Prismatic Evolutions Booster Pack",                # another kind
                      "Prismatic Evolutions Booster Box Japanese"):       # another language
            with self.subTest(title=title):
                Listing.objects.filter(pk=self.offer.pk).update(title=title)
                self.assertEqual(mistakes.found(), [])
        # A link with a good price behind it needs no kind named: its own history says what it is.
        Listing.objects.filter(pk=self.offer.pk).update(title="Prismatic Evolutions")
        self.assertEqual([row.sure for row in mistakes.found()], ["dropped"])

    def test_a_kind_shops_name_loosely_is_taken_on_its_barcode(self):
        tin = make_product(self.set, name="Prismatic Evolutions Mini Tin", slug="pe-mini-tin",
                           product_type=Product.Type.TIN, ean="5012345678900")
        make_listing(tin, self.harbour, price="12.00")
        make_listing(tin, self.north, price="12.50")
        cheap = make_listing(tin, self.kestrel, price="5.00", shop_ean="5012345678900", title="Prismatic Evolutions")
        sanity.judge_product(tin.pk)
        self.assertEqual([(row.pk, row.sure) for row in mistakes.found()], [(cheap.pk, "barcode")])

    def test_only_rows_that_could_qualify_are_read_from_the_database(self):
        # Most low prices kept out are wrong matches with no earlier good price and no barcode: never loaded.
        tollgate = make_retailer("Tollgate TCG")
        make_listing(self.box, tollgate, price="4.00", title="Prismatic Evolutions Booster Pack")
        sanity.judge_product(self.box.pk)
        self.assertEqual(Listing.objects.filter(sanity=Listing.Sanity.EXCLUDED).count(), 1)
        self.assertEqual(mistakes.doubted_low().count(), 0)
        self.reprice(self.offer, "60.00")
        self.assertEqual([row.pk for row in mistakes.doubted_low()], [self.offer.pk])

    def test_what_is_never_one(self):
        self.reprice(self.offer, "60.00")
        self.assertEqual(len(mistakes.found()), 1)
        for change, undo in (
            ({"availability": Listing.Availability.OUT_OF_STOCK}, {"availability": Listing.Availability.IN_STOCK}),
            ({"is_active": False}, {"is_active": True}),                                     # the owner hid it
            ({"last_checked": timezone.now() - timedelta(days=30)}, {"last_checked": timezone.now()}),   # stale
            ({"sanity_ratio": Decimal("2.50")}, {"sanity_ratio": Decimal("0.40")}),          # doubted for being dear
            ({"last_ok_price": Decimal("70.00")}, {"last_ok_price": Decimal("149.00")}),     # it was always about this
        ):
            with self.subTest(change=change):
                Listing.objects.filter(pk=self.offer.pk).update(**change)
                self.assertEqual(mistakes.found(), [])
                Listing.objects.filter(pk=self.offer.pk).update(**undo)
        self.assertEqual(len(mistakes.found()), 1)
        # A price found by a search (eBay, Amazon) is usually another item, never a shop's mistake.
        Retailer.objects.filter(pk=self.kestrel.pk).update(source_type=Retailer.Source.EBAY)
        self.assertEqual(mistakes.found(), [])
        Retailer.objects.filter(pk=self.kestrel.pk).update(source_type=Retailer.Source.SHOPIFY)
        # A product taken off the site.
        Product.objects.filter(pk=self.box.pk).update(is_active=False)
        self.assertEqual(mistakes.found(), [])

    def test_a_pre_order_counts_and_several_at_one_shop_read_as_a_sale(self):
        self.reprice(self.offer, "60.00", availability=Listing.Availability.PREORDER)
        self.assertEqual(len(mistakes.found()), 1)
        for n in range(mistakes.SALE_ROWS - 1):
            other = make_product(self.set, name=f"Surging Sparks Booster Box {n}", slug=f"ssp-{n}",
                                 product_type=Product.Type.BOOSTER_BOX)
            for shop, price in ((self.harbour, "150.00"), (self.north, "148.00")):
                make_listing(other, shop, price=price)
            cheap = make_listing(other, self.kestrel, price="149.00")
            sanity.judge_product(other.pk)
            self.reprice(cheap, "70.00")
        rows = mistakes.found()
        self.assertEqual(len(rows), mistakes.SALE_ROWS)
        self.assertTrue(all(row.sale for row in rows))

    def test_it_is_two_queries_however_many(self):
        self.reprice(self.offer, "60.00")
        with self.assertNumQueries(2):
            mistakes.found()
        Listing.objects.filter(pk=self.offer.pk).update(sanity=Listing.Sanity.OK)
        with self.assertNumQueries(1):
            self.assertEqual(mistakes.found(), [])


class PageTests(MistakeCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))
        self.url = reverse("checks")

    def part(self):
        page = self.client.get(self.url).content.decode()
        return page[page.index('<section id="pricing-mistakes">'):page.index('<section id="new-pages">')]

    def test_it_leads_things_to_check_with_the_prices_and_why(self):
        self.assertIn("<h2>Possible pricing mistakes (0)</h2>", self.part())
        self.assertIn("None now.", self.part())
        self.reprice(self.offer, "60.00")
        part = self.part()
        self.assertIn("<h2>Possible pricing mistakes (1)</h2>", part)
        self.assertIn(f'<a href="{self.offer.url}" target="_blank" rel="noopener noreferrer">£60.00 at Kestrel Cards</a>, '
                      "59% under.", part)
        self.assertIn("Other shops: about £149.00 (2 shops). Was £149.00 at this shop. The same link sold at that price "
                      "before.", part)
        self.assertIn(f'href="{self.box.get_absolute_url()}"', part)
        # It leads the page: before the new pages, the doubtful prices and the rest.
        page = self.client.get(self.url).content.decode()
        self.assertLess(page.index('id="pricing-mistakes"'), page.index('id="doubtful-prices"'))

    def test_this_price_is_right_makes_it_count_and_hide_takes_it_off(self):
        self.reprice(self.offer, "60.00")
        self.client.post(self.url, {"action": "trust", "listing": self.offer.pk, "price": "60.00"})
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.sanity, Listing.Sanity.OK)          # counted: it now shows as the deal it is
        self.assertEqual(mistakes.found(), [])
        # A price said to be right is not asked about again when it moves a little.
        self.reprice(self.offer, "58.00")
        self.assertEqual(mistakes.found(), [])

    def test_hide_takes_it_off_the_site_and_the_list(self):
        self.reprice(self.offer, "60.00")
        self.assertEqual(len(mistakes.found()), 1)
        self.client.post(self.url, {"action": "hide", "listing": self.offer.pk, "price": "60.00"})
        self.offer.refresh_from_db()
        self.assertFalse(self.offer.is_active)
        self.assertEqual(mistakes.found(), [])
        # A tap on a price the shop has changed since the page was drawn does nothing.
        Listing.objects.filter(pk=self.offer.pk).update(is_active=True)
        self.client.post(self.url, {"action": "hide", "listing": self.offer.pk, "price": "61.00"})
        self.offer.refresh_from_db()
        self.assertTrue(self.offer.is_active)


@override_settings(**NOTIFY)
class NoticeTests(MistakeCase):
    def setUp(self):
        super().setUp()
        self.pushes, self.emails = [], []
        for patcher in (
            mock.patch.object(notify.urllib.request, "urlopen",
                              lambda request, timeout=None: self.pushes.append(request) or mock.MagicMock()),
            mock.patch.object(mail, "send", lambda to, subject, text, html, **kw: self.emails.append((to, subject, text))),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_new_one_reaches_the_phone_once_with_nothing_named_in_the_push(self):
        self.assertEqual(mistakes.tell(), 0)
        self.assertEqual(self.pushes, [])
        self.reprice(self.offer, "60.00")
        self.assertEqual(mistakes.tell(), 1)
        push, = self.pushes
        self.assertEqual(push.get_header("Title"), "Possible pricing mistake")
        self.assertEqual(push.get_header("Click"), "https://ripraptor.com/admin/checks/#pricing-mistakes")
        # Anyone who guesses the topic can read a push: no product, shop or price in it.
        for text in (push.get_header("Title"), push.data.decode()):
            for word in ("Prismatic", "Kestrel", "60"):
                self.assertNotIn(word, text)
        # The email is the owner's alone and names it, with both links.
        to, subject, text = self.emails[0]
        self.assertEqual((to, subject), ("owner@example.com", "Possible pricing mistake"))
        self.assertIn("Prismatic Evolutions Booster Box: £60.00 at Kestrel Cards, other shops about £149.00, was £149.00 "
                      "at this shop, 59% under.", text)
        self.assertIn(self.offer.url, text)
        self.assertIn("https://ripraptor.com/games/pokemon/booster-boxes/pe-box/", text)
        self.assertIn("Shops often cancel orders at a mistaken price.", text)
        # Told once: the next look says nothing, until the shop changes the price again.
        self.assertEqual(mistakes.tell(), 0)
        self.assertEqual(len(self.pushes), 1)
        self.reprice(self.offer, "55.00")
        self.assertEqual(mistakes.tell(), 1)
        self.assertEqual(len(self.pushes), 2)

    def test_several_new_at_once_are_one_notice_and_a_day_has_four_at_most(self):
        start = timezone.now()
        self.reprice(self.offer, "60.00")
        second = make_product(self.set, name="Surging Sparks Booster Box", slug="ssp-box",
                              product_type=Product.Type.BOOSTER_BOX)
        for shop, price in ((self.harbour, "150.00"), (self.north, "148.00")):
            make_listing(second, shop, price=price)
        other = make_listing(second, self.kestrel, price="149.00")
        sanity.judge_product(second.pk)
        self.reprice(other, "65.00")
        self.assertEqual(mistakes.tell(start), 2)
        self.assertEqual([push.get_header("Title") for push in self.pushes], ["2 possible pricing mistakes"])
        # Each new price is news, but only four notices go in any 24 hours: the fifth waits, and goes the next day.
        for n, price in enumerate(("59.00", "58.00", "57.00"), start=1):
            self.reprice(self.offer, price)
            self.assertEqual(mistakes.tell(start + timedelta(hours=n)), 1)
        self.reprice(self.offer, "56.00")
        self.assertEqual(mistakes.tell(start + timedelta(hours=5)), 0)
        self.assertEqual(len(self.pushes), mistakes.MOST_A_DAY)
        self.assertEqual(mistakes.tell(start + timedelta(hours=25)), 1)
        self.assertEqual(len(self.pushes), mistakes.MOST_A_DAY + 1)

    def test_one_no_longer_listed_is_forgotten_and_nothing_is_marked_told_when_nothing_can_be_sent(self):
        self.reprice(self.offer, "60.00")
        with override_settings(RIPRAPTOR_NTFY_TOPIC="", RIPRAPTOR_INBOX_NOTIFY_EMAIL=""):
            self.assertEqual(mistakes.tell(), 0)
        with override_settings(RIPRAPTOR_CRAWL_PUSHES=False):   # the switch for the reader's notices covers it
            self.assertEqual(mistakes.tell(), 0)
        self.assertEqual((self.pushes, self.emails), ([], []))
        self.assertEqual(mistakes.tell(), 1)                 # told as soon as it can be
        self.assertEqual(WorkerState.load().notices[mistakes.KEY]["told"], {str(self.offer.pk): "60.00"})
        self.reprice(self.offer, "149.00")                   # the shop put it right
        self.assertEqual(mistakes.tell(), 0)
        self.assertEqual(WorkerState.load().notices[mistakes.KEY]["told"], {})

    def test_nothing_to_tell_writes_nothing(self):
        self.assertEqual(mistakes.tell(), 0)
        self.assertNotIn(mistakes.KEY, WorkerState.load().notices or {})

    def test_the_reader_looks_every_few_minutes_and_never_while_paused(self):
        from . import crawl, worker

        class Clock:
            now = timezone.now()

            def __call__(self):
                return self.now

        clock = Clock()
        reader = worker.Worker(clock=clock, sleep=lambda seconds: None, page_pause=0)
        with mock.patch.object(mistakes, "tell") as told:
            reader.notice_problems(clock())
            clock.now += timedelta(minutes=1)
            reader.notice_problems(clock())
            self.assertEqual(told.call_count, 1)
            clock.now += mistakes.LOOK_EVERY
            reader.notice_problems(clock())
            self.assertEqual(told.call_count, 2)
            with mock.patch.object(crawl, "all_paused", return_value=True):
                clock.now += mistakes.LOOK_EVERY
                reader.notice_problems(clock())
            self.assertEqual(told.call_count, 2)
