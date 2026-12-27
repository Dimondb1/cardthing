"""A product's barcode, learned from the shops that sell it, and two products with one barcode (catalogue/barcodes.py,
merge_duplicates). The owner, 7 Dec 2026, scanned the 30th Celebration Mewtwo mini tin, which the site had on three
pages and under no barcode: "We have problems still multiple duplicates we can't have this ... We must have a record of
barcode to stop this"."""

from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase

from . import barcodes
from .importers import Offer, apply_offers
from .management.commands import merge_duplicates
from .management.commands.merge_duplicates import BARCODE_WHY, CERTAIN, certainty, duplicate_pairs, names_nest
from .models import CheckAnswer, Listing, Product, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set

TIN = "0196214146648"      # the barcode on the owner's tin
TIN_UPC = "196214146648"   # the same, as a shop that drops the zero writes it
OTHER = "5012345678900"
WRONG = "0196214146649"    # a wrong check digit


class BarcodeTestCase(TestCase):
    def setUp(self):
        self.game = make_game()
        self.set = make_set(self.game, name="30th Celebration", slug="30th-celebration", code="CEL")
        self.harbour = make_retailer("Harbour Games")
        self.quay = make_retailer("Quay Cards")
        self.ebay = make_retailer("eBay", source_type=Retailer.Source.EBAY)

    def tin(self, name="30th Celebration Mini Tin Mewtwo", **more):
        return make_product(self.set, name=name, product_type="tin", **more)

    def sold(self, product, shop, barcode, price="11.99", **more):
        return make_listing(product, shop, price=price, shop_ean=barcode, **more)

    def learned(self):
        return [(product.name, barcode) for product, barcode in barcodes.learn()]


class LearnTests(BarcodeTestCase):
    def test_a_product_with_none_takes_the_one_its_shops_agree_on(self):
        tin = self.tin()
        self.sold(tin, self.harbour, TIN)
        self.sold(tin, self.quay, TIN_UPC)   # the same barcode without its zero
        self.assertEqual(self.learned(), [(tin.name, TIN)])
        tin.refresh_from_db()
        self.assertEqual(tin.ean, TIN)
        self.assertIn(f" {TIN} ", tin.search_text)   # a search for it, typed or scanned, finds the product
        self.assertEqual(self.learned(), [])         # once

    def test_a_dry_run_and_the_command_say_what_would_be_learned(self):
        tin = self.tin()
        self.sold(tin, self.harbour, TIN)
        out = StringIO()
        call_command("learn_barcodes", dry_run=True, stdout=out)
        self.assertIn(f"would learn: {TIN} for {tin.name}", out.getvalue())
        self.assertEqual(Product.objects.get(pk=tin.pk).ean, "")
        out = StringIO()
        call_command("learn_barcodes", stdout=out)
        self.assertIn("1 products were given their shops' barcode.", out.getvalue())
        self.assertEqual(Product.objects.get(pk=tin.pk).ean, TIN)

    def test_shops_that_disagree_or_give_a_bad_one_teach_nothing(self):
        apart = self.tin("30th Celebration Mini Tin Pikachu")
        self.sold(apart, self.harbour, TIN)
        self.sold(apart, self.quay, OTHER)
        bad = self.tin("30th Celebration Mini Tin Eevee")
        self.sold(bad, self.harbour, WRONG)
        self.assertEqual(self.learned(), [])

    def test_ebay_a_hidden_offer_and_a_hidden_product_teach_nothing(self):
        marketplace = self.tin("30th Celebration Mini Tin Pikachu")
        self.sold(marketplace, self.ebay, TIN)            # eBay's is our own barcode sent back
        hidden_offer = self.tin("30th Celebration Mini Tin Eevee")
        self.sold(hidden_offer, self.harbour, OTHER, is_active=False)
        self.assertEqual(self.learned(), [])
        self.assertEqual(barcodes.agreed(), {})

    def test_a_barcode_another_product_has_or_is_sold_under_is_not_taken(self):
        # Shops do give one product another's barcode: it names neither until someone says.
        owner = self.tin("Mini Tins Mewtwo & Scraggy 30th Celebration", ean=TIN)
        tin = self.tin()
        self.sold(tin, self.harbour, TIN)
        first, second = self.tin("30th Celebration Mini Tin Pikachu"), self.tin("30th Celebration Mini Tin Eevee")
        self.sold(first, self.harbour, OTHER)
        self.sold(second, self.quay, OTHER)
        self.assertEqual(self.learned(), [])
        # Both pairs are known by their barcode all the same, for the duplicate finder.
        known = barcodes.known([owner, tin, first, second])
        self.assertEqual(known[owner.pk], known[tin.pk])
        self.assertEqual(known[first.pk], known[second.pk])

    def test_a_learned_barcode_brings_the_next_shops_offer_to_the_same_page(self):
        # What made the second page: a shop naming the same tin in other words, with the barcode.
        tin = self.tin()
        self.sold(tin, self.harbour, TIN)
        barcodes.learn()
        before = Product.objects.count()
        apply_offers(self.quay, [Offer(title="Pokemon TCG Night City Collectors Tin", price=Decimal("10.50"), ean=TIN_UPC,
                                       url="https://www.quay-cards.example/products/night-city-tin")])
        self.assertEqual(Product.objects.count(), before)
        self.assertTrue(Listing.objects.filter(product=tin, retailer=self.quay).exists())


class OneBarcodeTests(BarcodeTestCase):
    def merge(self):
        out = StringIO()
        call_command("merge_duplicates", stdout=out)
        return out.getvalue()

    def test_two_pages_with_one_barcode_are_merged_when_one_name_is_within_the_other(self):
        # Not mini tins: their names alone say which design they are (tests_shop_wording, 27 Dec 2026).
        first = self.tin("30th Celebration Stacking Tin Mewtwo")          # no barcode of its own
        self.sold(first, self.harbour, TIN)
        second = self.tin("Stacking Tins Mewtwo & Scraggy 30th Celebration", ean=TIN_UPC)
        self.sold(second, self.quay, TIN)
        self.assertTrue(names_nest(first, second))
        [(keep, other)] = duplicate_pairs()
        self.assertEqual({keep.pk, other.pk}, {first.pk, second.pk})
        self.assertEqual(certainty(keep, other), CERTAIN)
        said = self.merge()
        self.assertIn("1 products merged", said)
        shown = Product.objects.filter(is_active=True, name__icontains="Mewtwo")
        self.assertEqual(shown.count(), 1)
        kept = shown.get()
        self.assertEqual(kept.listings.filter(is_active=True).count(), 2)   # both shops on one page
        self.assertIn(kept.ean, (TIN, TIN_UPC))
        self.assertEqual(CheckAnswer.objects.get(kind=CheckAnswer.Kind.MERGE).why, BARCODE_WHY)

    def test_the_hourly_tidy_learns_before_it_merges(self):
        text = (Path(merge_duplicates.__file__).parent / "tidy_all.py").read_text()
        self.assertIn('("tidy_listings", "sort_multiples", "learn_barcodes", "tidy_catalogue", "merge_duplicates")', text)

    def test_one_barcode_is_never_enough_on_its_own(self):
        # A row of tins can share a barcode, and a shop can give one product another's: these stay two pages, and are
        # a pair for Things to check.
        mewtwo, pikachu = self.tin(ean=TIN), self.tin("30th Celebration Mini Tin Pikachu")
        self.sold(mewtwo, self.harbour, TIN)
        self.sold(pikachu, self.quay, TIN)
        display = self.tin("30th Celebration Mini Tin Display (10 Tins)")
        self.sold(display, self.quay, TIN, price="110.00")
        self.assertFalse(names_nest(mewtwo, pikachu))
        self.assertFalse(names_nest(mewtwo, display))
        self.assertIn("0 products merged", self.merge())
        self.assertEqual(Product.objects.filter(is_active=True).count(), 3)
        paired = {frozenset((keep.pk, other.pk)) for keep, other in duplicate_pairs()}
        self.assertIn(frozenset((mewtwo.pk, pikachu.pk)), paired)

    def test_names_that_differ_only_in_how_the_shop_shows_the_box_are_merged(self):
        # The owner, 8 Dec 2026, of duplicates made by shops' names: "So can't we at least do barcode or SKU or
        # something that's a unique identifier". He chose to merge, except mini tins and names naming something else.
        from .management.commands.merge_duplicates import SHOWN_WHY, barcode_names_agree

        first = make_product(self.set, name="30th Celebration Surprise Box Random Design", product_type="collection_box",
                             slug="surprise-random")
        second = make_product(self.set, name="30th Celebration Surprise Box Assorted Artwork", product_type="collection_box",
                              ean=TIN, slug="surprise-assorted")
        self.sold(first, self.harbour, TIN)
        self.sold(second, self.quay, TIN)
        self.assertFalse(names_nest(first, second))
        self.assertTrue(barcode_names_agree(first, second))
        [(keep, other)] = duplicate_pairs()
        self.assertEqual(certainty(keep, other), CERTAIN)
        self.assertIn("1 products merged", self.merge())
        self.assertEqual(Product.objects.filter(is_active=True, name__icontains="Surprise").count(), 1)
        self.assertEqual(CheckAnswer.objects.get(kind=CheckAnswer.Kind.MERGE).why, SHOWN_WHY)

    def test_a_character_an_edition_a_number_a_mini_tin_or_another_kind_still_waits_for_someone(self):
        from .management.commands.merge_duplicates import barcode_names_agree

        from django.utils.text import slugify

        made = []

        def pair(a, b, kind_a="tin", kind_b="tin"):
            for name, kind in ((a, kind_a), (b, kind_b)):
                made.append(make_product(self.set, name=name, product_type=kind, slug=f"{slugify(name)}-{len(made)}"))
            return made[-2], made[-1]

        for a, b, kinds in (
                ("Mega Charizard ex Tin Artwork 1", "Mega Charizard X ex Tin", ()),          # a number, an edition
                ("Mega Charizard X ex Tin", "Mega Charizard Y ex Tin Random Design", ()),    # an edition
                ("Mini Tin Mewtwo Random Design", "Mini Tin Pikachu", ()),                  # a character, mini tins
                ("Mini Tin Mewtwo Artwork", "Mini Tin Mewtwo Assorted Design", ()),         # mini tins share barcodes
                ("Gengar ex Box Random Design", "Gengar ex Tin Artwork", ("collection_box", "tin"))):   # two kinds
            with self.subTest(a=a, b=b):
                first, second = pair(a, b, *kinds)
                self.assertFalse(barcode_names_agree(first, second))

    def test_a_number_that_differs_still_keeps_them_apart(self):
        first = self.tin("30th Celebration Booster Bundle 6 Packs", ean=TIN)
        second = self.tin("30th Celebration Booster Bundle 10 Packs Mewtwo")
        self.sold(first, self.harbour, TIN)
        self.sold(second, self.quay, TIN)
        self.assertIn("0 products merged", self.merge())

    def test_products_with_different_barcodes_are_untouched(self):
        first = self.tin("30th Celebration Stacking Tin Mewtwo", ean=TIN)
        second = self.tin("Stacking Tins Mewtwo & Scraggy 30th Celebration", ean=OTHER)
        self.sold(first, self.harbour, TIN)
        self.sold(second, self.quay, OTHER)
        self.assertIn("0 products merged", self.merge())


UK_PACK, US_PACK = "196214144590", "196214165847"     # the English Delta Reign booster pack, by market
UK_BOX = "196214144606"                               # its 36-pack box


class MarketBarcodeTests(BarcodeTestCase):
    """One product, a barcode for each market. The owner, 8 Dec 2026, of the English Delta Reign booster pack,
    196214144590 in the UK and Europe and 196214165847 in the US and Australia: "We need to be able to handle this as
    well. It's a bloody nightmare." He chose: learned on its own when clear, otherwise asked."""

    def setUp(self):
        super().setUp()
        self.pack = make_product(self.set, name="Delta Reign Booster Pack", product_type="booster_pack")
        self.shops = [make_retailer(name) for name in ("Imperial Games", "Burbank Cards", "Kestrel Cards", "Tollgate TCG")]

    def sell(self, product, shop, code, title="Pokemon TCG Mega Evolution Delta Reign Booster Pack", price="4.99"):
        return make_listing(product, shop, price=price, shop_ean=code, title=title)

    def test_two_markets_each_given_by_two_shops_are_both_learned(self):
        harbour, quay, kestrel, tollgate = self.harbour, self.quay, self.shops[2], self.shops[3]
        for shop in (harbour, quay, kestrel):
            self.sell(self.pack, shop, UK_PACK)
        self.sell(self.pack, tollgate, US_PACK)
        self.sell(self.pack, self.shops[1], "0" + US_PACK)
        # The fullest way a shop writes it is kept: one wrote the US pack's with its leading zero.
        self.assertEqual(self.learned(), [(self.pack.name, UK_PACK), (self.pack.name, "0" + US_PACK)])
        pack = Product.objects.get(pk=self.pack.pk)
        self.assertEqual(pack.ean, UK_PACK)   # the one most shops give is its own
        self.assertEqual(list(pack.other_barcodes.values_list("code", "source")), [("0" + US_PACK, "shops")])
        # From then a shop page with either comes to it, whatever its title, and a scan of either opens it.
        from .importers import barcode_owners

        owners = barcode_owners()
        self.assertEqual((owners[UK_PACK], owners[US_PACK]), (pack.pk, pack.pk))
        self.assertEqual(barcodes.learn(), [])
        self.assertEqual(barcodes.gap()["ask"], [])

    def test_one_shop_alone_or_a_box_title_or_another_maker_is_asked_not_learned(self):
        Product.objects.filter(pk=self.pack.pk).update(ean=UK_PACK)
        self.sell(self.pack, self.harbour, US_PACK)                                     # one shop only
        self.sell(self.pack, self.quay, "5012345000015")                                # another maker's number
        self.sell(self.pack, self.shops[2], "5012345000015")
        # A shop that puts the pack's barcode on its box says so in its title.
        self.sell(self.pack, self.shops[0], "0820650859281", title="Delta Reign Booster Box (36 Packs)", price="144.00")
        self.sell(self.pack, self.shops[1], "0820650859281")
        self.assertEqual(barcodes.learn(), [])
        [ask] = barcodes.gap()["ask"]
        self.assertEqual(ask["pk"], self.pack.pk)
        self.assertEqual(sorted(one.code for one in ask["given"]), ["0820650859281", "196214165847", "5012345000015"])

    def test_a_barcode_another_product_has_is_left_to_the_duplicate_finder(self):
        Product.objects.filter(pk=self.pack.pk).update(ean=UK_PACK)
        box = make_product(self.set, name="Delta Reign Booster Box", product_type="booster_box", ean=UK_BOX)
        self.sell(self.pack, self.harbour, UK_BOX)
        self.sell(self.pack, self.quay, UK_BOX)
        self.assertEqual(barcodes.learn(), [])
        self.assertEqual(barcodes.gap()["ask"], [])
        self.assertFalse(box.other_barcodes.exists())

    def test_not_this_products_is_never_learned_or_asked_again(self):
        from .models import ProductBarcode

        Product.objects.filter(pk=self.pack.pk).update(ean=UK_PACK)
        self.sell(self.pack, self.harbour, US_PACK)
        self.sell(self.pack, self.quay, US_PACK)
        ProductBarcode.objects.create(product=self.pack, code=US_PACK, refused=True, source="owner")
        self.assertEqual(barcodes.learn(), [])
        self.assertEqual(barcodes.gap()["ask"], [])
        from .importers import barcode_owners

        self.assertNotIn(US_PACK, barcode_owners())

    def test_a_shops_page_with_the_other_markets_barcode_comes_to_the_product(self):
        from .models import ProductBarcode

        Product.objects.filter(pk=self.pack.pk).update(ean=UK_PACK)
        ProductBarcode.objects.create(product=self.pack, code=US_PACK)
        before = Product.objects.count()
        apply_offers(self.quay, [Offer(title="Delta Reign Booster Pack (US Version)", price=Decimal("4.49"), ean=US_PACK,
                                       url="https://www.quay-cards.example/products/delta-reign-pack-us")])
        self.assertEqual(Product.objects.count(), before)
        listing = Listing.objects.get(product=self.pack, retailer=self.quay)
        self.assertEqual(listing.price, Decimal("4.49"))
        # Sold as another unit, the barcode settles nothing: the box with the pack's barcode is not the pack.
        apply_offers(self.harbour, [Offer(title="Delta Reign Booster Box 36 Packs", price=Decimal("150.00"), ean=US_PACK,
                                          url="https://www.harbour.example/products/delta-reign-box")])
        self.assertFalse(Listing.objects.filter(product=self.pack, retailer=self.harbour).exists())
        from .autopilot import barcode_check

        self.assertEqual(barcode_check(Product.objects.get(pk=self.pack.pk), US_PACK), "same")
        self.assertEqual(barcode_check(Product.objects.get(pk=self.pack.pk), UK_BOX), "different")

    def test_two_pages_for_two_markets_are_paired_and_a_merge_keeps_both_barcodes_until_undone(self):
        from .management.commands.merge_duplicates import merge_with_undo, unmerge
        from .models import ProductBarcode

        uk = Product.objects.get(pk=self.pack.pk)
        Product.objects.filter(pk=uk.pk).update(ean=UK_PACK)
        ProductBarcode.objects.create(product=uk, code=US_PACK)
        us = make_product(self.set, name="Delta Reign Booster Pack US Version", product_type="booster_pack", ean=US_PACK,
                          slug="delta-reign-pack-us")
        self.sell(uk, self.harbour, UK_PACK)
        self.sell(us, self.quay, US_PACK)
        paired = {frozenset((keep.pk, other.pk)) for keep, other in duplicate_pairs()}
        self.assertIn(frozenset((uk.pk, us.pk)), paired)
        # Merged the other way round: the kept page takes the other's barcode beside its own, and Undo takes it back.
        uk.refresh_from_db()
        ProductBarcode.objects.all().delete()
        keep = Product.objects.get(pk=us.pk)
        answer = merge_with_undo(keep, Product.objects.get(pk=uk.pk), "test")
        self.assertEqual(list(keep.other_barcodes.values_list("code", "source")), [(UK_PACK, "merge")])
        unmerge(answer.undo_note)
        self.assertFalse(ProductBarcode.objects.exists())
        self.assertEqual(Product.objects.get(pk=uk.pk).ean, UK_PACK)
