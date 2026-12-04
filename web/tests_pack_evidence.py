"""A price a pack only where the catalogue's own evidence allows it (catalogue/contents.py believable), on every page
that shows one. The owner's screenshot of 28 Nov 2026: 30th Celebration under Sets people want now read "From £0.60 a
pack", pictured by a carton labelled "2-PACK BLISTER ... QTY: 12 per Carton", when its packs sell for about £4.

Eight single packs make the set's band and the game's (the cheapest tenth £4.00, so nothing under £2.00 a pack is
believed); a carton's count of 12 beside a single blister's price of £7.20 would be £0.60 a pack. Every product, shop
and price here is fictional."""

import json
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import TestCase

from catalogue import sanity
from catalogue.models import Listing, Product
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import answers, askrip, compact, feed

from .tests_compact import switch

T = Product.Type


class EvidenceCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)   # the look switched on here must not outlast the test
        self.game = make_game()
        self.set = make_set(self.game, name="30th Celebration", slug="30th-celebration", code="CEL")
        self.shops = [make_retailer("Harbour Games"), make_retailer("Kestrel Cards")]
        self.packs = [self.item(self.set, f"30th Celebration Booster Pack {n}", T.BOOSTER_PACK, f"{4 + n / 4:.2f}")
                      for n in range(8)]
        sanity.rebuild_bands()
        self.carton = self.item(self.set, "30th Celebration 2-Pack Blister Carton", T.BUNDLE, "7.20", packs_found=12,
                                cards_found=10)
        self.box = self.item(self.set, "30th Celebration Booster Box", T.BOOSTER_BOX, "108.00", packs_found=36,
                             cards_found=10)

    def item(self, product_set, name, kind, price, **fields):
        slug = name.lower().replace(" ", "-")
        product = make_product(product_set, name=name, slug=slug, product_type=kind, **fields)
        make_listing(product, self.shops[0], price=price)
        return product

    def html(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def row_of(self, html, product):
        """The part of a list page that draws ``product``, from its link to the next product's."""
        start = html.index(f'href="{product.get_absolute_url()}"')
        end = min((html.find(f'href="{other.get_absolute_url()}"', start + 1)
                   for other in (self.carton, self.box, *self.packs) if other != product
                   and html.find(f'href="{other.get_absolute_url()}"', start + 1) > 0), default=len(html))
        return html[start:end]


class SetRowTests(EvidenceCase):
    def rows(self, game=None):
        return {row["set"].pk: row for row in compact.set_rows(game)}

    def test_a_price_a_pack_the_single_packs_contradict_is_passed_over_for_the_next(self):
        row = self.rows()[self.set.pk]
        self.assertEqual(row["pack"], Decimal("3.00"))   # the box's, not the carton's £0.60
        self.assertEqual(row["from"], Decimal("4.00"))   # the cheapest product, a single pack

    def test_with_none_left_the_row_says_from_its_cheapest_price(self):
        heroes = make_set(self.game, name="Ascended Heroes", slug="ascended-heroes", code="ASC")
        self.item(heroes, "Ascended Heroes 2-Pack Blister Carton", T.BUNDLE, "7.20", packs_found=12)
        row = self.rows()[heroes.pk]   # no band of its own: the game's single packs judge it
        self.assertEqual((row["pack"], row["from"]), (None, Decimal("7.20")))
        switch()
        html = self.html("/")
        self.assertIn("From £7.20</span>", html)
        self.assertIn("From £3.00 a pack", html)
        self.assertNotIn("£0.60", html)

    def test_with_no_band_nothing_contradicts_it(self):
        lorcana = make_game(name="Lorcana", slug="lorcana")
        archazia = make_set(lorcana, name="Archazia", slug="archazia", code="ARC")
        self.item(archazia, "Archazia Booster Display", T.BOOSTER_BOX, "7.20", packs_found=12)
        self.assertEqual(self.rows(lorcana)[archazia.pk]["pack"], Decimal("0.60"))

    def test_still_two_queries_however_many_sets(self):
        for n in range(3):
            extra = make_set(self.game, name=f"Extra {n}", slug=f"extra-{n}", code=f"EX{n}")
            self.item(extra, f"Extra {n} Booster Box", T.BOOSTER_BOX, "100.00", packs_found=36)
        with self.assertNumQueries(2):
            compact.set_rows()


class ListTests(EvidenceCase):
    def test_a_compact_row_says_the_packs_and_price_of_each_only_where_believed(self):
        switch()
        html = self.html(self.set.get_absolute_url())
        self.assertIn("36 packs, £3.00 each", self.row_of(html, self.box))
        carton = self.row_of(html, self.carton)
        self.assertNotIn("each", carton)
        self.assertNotIn("£0.60", html)
        # The set's own line gives the cheapest believed price a pack, and the rows are ordered by it.
        self.assertLess(html.index(self.box.get_absolute_url()), html.index(self.carton.get_absolute_url()))

    def test_a_product_card_does_the_same(self):
        switch(on=False)
        html = self.html(self.set.get_absolute_url())
        self.assertIn("£3.00 a pack", self.row_of(html, self.box))
        self.assertNotIn("a pack", self.row_of(html, self.carton))
        self.assertNotIn("a card", self.row_of(html, self.carton))
        self.assertNotIn("£0.60", html)


class ProductPageTests(EvidenceCase):
    def test_the_price_box_gives_no_price_a_pack_or_a_card_it_cannot_back(self):
        html = self.html(self.carton.get_absolute_url())
        self.assertNotIn("buybox__packs", html)
        self.assertNotIn("£0.60", html)
        # On its own, as a price is written: the page's random form token and script nonce can hold "6p" by chance,
        # which failed a full run on 4 Dec 2026.
        self.assertNotRegex(html, r"(?<![A-Za-z0-9_-])6p(?![A-Za-z0-9_-])")
        # What the shops say is inside is still given, with where it comes from.
        self.assertIn("<dt>Inside</dt><dd>12 packs of 10 cards", html)
        html = self.html(self.box.get_absolute_url())
        self.assertIn("36 packs, £3.00 each", html)

    def test_the_band_comes_with_the_product_and_costs_no_query(self):
        from catalogue import contents

        carried, real = [], contents.band_low

        def band_low(product):
            carried.append(hasattr(product, "pack_band_low"))
            return real(product)

        with mock.patch.object(contents, "band_low", band_low):
            self.html(self.box.get_absolute_url())
        self.assertTrue(carried)
        self.assertTrue(all(carried), carried)   # read with the product, never on its own


class InsightTests(EvidenceCase):
    def test_quick_insights_lowest_price_a_pack_passes_it_over(self):
        def card(product, price):
            best = SimpleNamespace(shown_price=Decimal(price), retailer=SimpleNamespace(name="Harbour Games"))
            return feed.Card(Product.objects.for_lists().get(pk=product.pk), SimpleNamespace(best=best, strength=1))

        found = feed.rail_insights({None: [card(self.carton, "7.20"), card(self.box, "108.00")]})
        each, chosen = found[None]["pack"]
        self.assertEqual((each, chosen.product), (Decimal("3.00"), self.box))

    def test_the_game_pages_box_or_packs_question_needs_a_believed_price_a_pack(self):
        pack = Listing.objects.select_related("product").get(product=self.packs[0])
        box = SimpleNamespace(kind=T.BOOSTER_BOX, listing=Listing.objects.select_related("product").get(product=self.box))
        self.assertEqual(answers.pack_facts({"picks": [box], "pack": pack})["each"], Decimal("3.00"))
        box.listing = Listing.objects.select_related("product").get(product=self.carton)
        Product.objects.filter(pk=self.carton.pk).update(product_type=T.BOOSTER_BOX)
        box.listing.product.refresh_from_db()
        self.assertIsNone(answers.pack_facts({"picks": [box], "pack": pack}))

    def test_the_guides_example_skips_a_box_it_cannot_back(self):
        from guides import compare

        Product.objects.filter(pk=self.carton.pk).update(product_type=T.BOOSTER_BOX)
        make_listing(self.carton, self.shops[1], price="7.20")   # the most stocked box comes first
        boxes = Listing.objects.filter(product__product_type=T.BOOSTER_BOX)
        packs = Listing.objects.filter(product__product_type=T.BOOSTER_PACK)
        found = compare.pack_example(boxes, packs)
        self.assertEqual((found["box"].product, found["each"]), (self.box, Decimal("3.00")))


class AskRipTests(EvidenceCase):
    def test_rip_is_given_no_price_a_pack_the_single_packs_contradict(self):
        def facts(product):
            found, _amounts, _checked = askrip.facts(Product.objects.select_related("game", "product_set").get(pk=product.pk))
            return found

        text = json.dumps(facts(self.carton), default=str)
        self.assertNotIn("per_pack", text)
        self.assertNotIn("against_the_same_kind_a_pack", text)
        self.assertNotIn("£0.60", text)
        with mock.patch.object(askrip, "SET_SENT", 20):   # past the eight single packs, which are cheaper
            found = facts(self.box)
        self.assertEqual(found["cheapest_per_pack"], "£3.00")
        same_set = {row["product"]: row for row in found["same_set_for_sale"]}
        self.assertEqual(same_set[self.carton.name]["cheapest_delivered"], "£7.20")
        self.assertNotIn("per_pack", same_set[self.carton.name])
