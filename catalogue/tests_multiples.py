"""A display or case of several sold under the single item's title (catalogue/multiples.py), and what keeps a moved
price where it was put (catalogue/moves.py). The owner, 8 Dec 2026, of Kirton Games' display of six trial decks at
£97.15 on the single deck's page beside Zatu's single at £13.28: "Pack of 6 vs a single how are stopping this
happening"."""

from decimal import Decimal
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase

from . import autopilot, checks, moves, multiples
from .importers import Offer, apply_offers
from .models import CheckAnswer, Listing, Product, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set

DECK = "Trial Deck + Hatsune Miku: Colorful Stage Wonderlands × Showtime"
KIRTON_TITLE = "Weiß Schwarz: Trial Deck+ Hatsune Miku: Colorful Stage! - Wonderlands×Showtime"
ZATU_TITLE = "Weiss Schwarz: Trial Deck + Hatsune Miku: Colorful Stage! - Wonderlands × Showtime"
SAYS_SIX = "50 cards per deck, 6 decks per display. The characters from the popular mobile game join the stage."
T = Product.Type


class Case(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game(name="Weiss Schwarz", slug="weiss-schwarz")
        self.set = make_set(self.game, name="Hatsune Miku Colorful Stage", slug="miku-colorful-stage", code="")
        self.deck = make_product(self.set, name=DECK, slug="trial-deck-miku-ws", product_type=T.DECK)
        self.zatu, self.kirton = make_retailer("Zatu Games"), make_retailer("Kirton Games")
        self.single = make_listing(self.deck, self.zatu, price="13.28", title=ZATU_TITLE,
                                   url="https://www.zatu-games.example/p/trial-deck-miku")
        self.display = make_listing(self.deck, self.kirton, price="97.15", title=KIRTON_TITLE,
                                    url="https://www.kirton-games.example/p/trial-deck-miku", description=SAYS_SIX)

    def others(self, product=None):
        return list(Listing.objects.filter(product=product or self.deck).select_related("retailer"))

    def read(self, listing):
        listing = Listing.objects.defer(None).select_related("product__game", "retailer").get(pk=listing.pk)
        return multiples.reading(listing, self.others(listing.product), text=listing.description)


class NamedTests(TestCase):
    def test_what_a_page_says_goes_to_a_display_or_case(self):
        for kind, text, wanted in (
            (T.DECK, SAYS_SIX, [(6, "Display", "Decks")]),
            (T.DECK, "Each display contains 8 decks.", [(8, "Display", "Decks")]),
            (T.DECK, "Structure Deck display of 8", [(8, "Display", "Decks")]),
            (T.DECK, "6-deck display", [(6, "Display", "Decks")]),
            (T.TIN, "10 tins per display. 2 booster packs per tin", [(10, "Display", "Tins")]),
            (T.ELITE_TRAINER_BOX, "Case of 10. Each box holds 9 packs.", [(10, "Case", "Boxes")]),
            (T.BOOSTER_BOX, "24 booster packs per box. 12 boxes per case", [(12, "Case", "Boxes")]),
            (T.BOOSTER_PACK, "10 cards per pack, 36 packs per box, 6 boxes per case", [(36, "Display", "Packs")]),
        ):
            with self.subTest(text=text):
                self.assertEqual([(one.count, one.container, one.unit) for one in multiples.named(kind, text)], wanted)

    def test_what_the_product_itself_holds_is_never_several_of_it(self):
        for kind, text in ((T.BOOSTER_BOX, "36 packs per display, 10 cards per pack."), (T.BOOSTER_BOX, "Display of 36 packs"),
                           (T.DECK, "This is a single deck. 60 cards per deck."), (T.DECK, "Display of 36 packs"),
                           (T.DECK, "2 decks per display"), (T.OTHER, "6 decks per display"), (T.DECK, "")):
            with self.subTest(text=text):
                self.assertEqual(multiples.named(kind, text), [])

    def test_how_far_a_price_may_be_from_n_times(self):
        for count, times, fits in ((6, "7.3", True), (6, "10.5", True), (6, "3.0", True), (6, "2.9", False),
                                   (6, "12.1", False), (36, "35", True), (36, "17", False), (3, "1.9", False)):
            with self.subTest(count=count, times=times):
                self.assertIs(multiples.fits(count, Decimal(times)), fits)

    def test_names_for_several_and_what_they_read_back_as(self):
        deck = Product(name="Blue-Eyes Structure Deck", product_type=T.DECK)
        box = Product(name="Surging Sparks Elite Trainer Box", product_type=T.ELITE_TRAINER_BOX)
        self.assertEqual(multiples.several_name(deck, 8), "Blue-Eyes Structure Deck Display (8 Decks)")
        self.assertEqual(multiples.several_name(box, 10, "Case"), "Surging Sparks Elite Trainer Box Case of 10 Boxes")
        for name, count, single in (("Blue-Eyes Structure Deck Display (8 Decks)", 8, "Blue-Eyes Structure Deck"),
                                    ("Surging Sparks Elite Trainer Box Case of 10 Boxes", 10, "Surging Sparks Elite Trainer Box"),
                                    ("Scene Box Set of 4", 4, "Scene Box"), ("151 Booster Box", None, "151 Booster Box")):
            with self.subTest(name=name):
                self.assertEqual((multiples.count_in_name(name), multiples.single_name(name)), (count, single))
        # Names the hourly retype and tidy leave as they are.
        from .classify import NOT_SEALED, plain_type, tidy_name

        for name, kind in ((multiples.several_name(deck, 8), T.DECK), (multiples.several_name(box, 10, "Case"), T.ELITE_TRAINER_BOX)):
            self.assertIsNone(plain_type(name, kind))
            self.assertFalse(NOT_SEALED.search(name))
            self.assertEqual(tidy_name(name), name)


class ReadingTests(Case):
    def test_the_owners_display_of_six(self):
        found = self.read(self.display)
        self.assertEqual((found.named.count, found.named.container, found.times, found.other_shop),
                         (6, "Display", Decimal("7.3"), "Zatu Games"))
        self.assertEqual(found.why, "A display of 6: its price is 7.3 times Zatu Games's £13.28, and its page says "
                                    "\"6 decks per display\"")
        self.assertIsNone(self.read(self.single))   # the single is no display, whatever its page says

    def test_neither_the_words_nor_the_price_alone(self):
        # The maker's line on a single deck's own page, at a single deck's price.
        Listing.objects.filter(pk=self.display.pk).update(price=Decimal("15.99"))
        self.assertIsNone(self.read(self.display))
        # A dear price whose page names no number to a display.
        Listing.objects.filter(pk=self.display.pk).update(price=Decimal("97.15"), description="A great deck.")
        self.assertIsNone(self.read(self.display))

    def test_only_a_shops_own_page_compared_with_shops_that_sell_it_now(self):
        ebay = Retailer.objects.create(name="eBay", slug="ebay", website="https://www.ebay.co.uk/",
                                       source_type=Retailer.Source.EBAY)
        on_ebay = make_listing(self.deck, ebay, price="97.15", title=KIRTON_TITLE, description=SAYS_SIX)
        self.assertIsNone(self.read(on_ebay))
        # With the only other shop out of stock there is nothing to compare with.
        Listing.objects.filter(pk=self.single.pk).update(availability=Listing.Availability.OUT_OF_STOCK)
        self.assertIsNone(self.read(self.display))


class SortTests(Case):
    def test_the_display_moves_to_a_product_of_its_own_made_for_it(self):
        out = StringIO()
        call_command("sort_multiples", dry_run=True, stdout=out)
        self.assertIn("would move: Kirton Games's £97.15", out.getvalue())
        self.assertEqual(Product.objects.count(), 1)   # a dry run changes nothing
        call_command("sort_multiples", stdout=out)
        made = Product.objects.get(name=f"{DECK} Display (6 Decks)")
        self.assertEqual((made.game, made.product_set, made.product_type, made.is_active, made.ean),
                         (self.game, self.set, T.DECK, True, ""))
        self.display.refresh_from_db()
        self.assertEqual(self.display.product, made)
        self.assertEqual(list(Listing.objects.filter(product=self.deck)), [self.single])
        answer = CheckAnswer.objects.get(kind=CheckAnswer.Kind.MOVE)
        self.assertEqual((answer.by_owner, answer.product, answer.other, answer.listing), (False, self.deck, made, self.display))
        self.assertIn("A display of 6: its price is 7.3 times Zatu Games's £13.28", answer.why)
        self.assertIn(answer, checks.undoable())                               # listed under Sorted for you
        self.assertIn(frozenset((self.deck.pk, made.pk)), checks.kept_apart())  # never paired as duplicates
        # The hour after, nothing more happens.
        call_command("sort_multiples", stdout=out)
        self.assertEqual(CheckAnswer.objects.filter(kind=CheckAnswer.Kind.MOVE).count(), 1)
        self.assertIn("0 prices were moved", out.getvalue())

    def test_the_sites_own_display_takes_it(self):
        own = make_product(self.set, name=f"{DECK} Display (6 Decks)", slug="trial-deck-miku-display", product_type=T.DECK)
        moved = multiples.sort()
        self.assertEqual([(listing.pk, target.pk, made) for listing, _found, target, made in moved],
                         [(self.display.pk, own.pk, False)])
        self.assertEqual(Product.objects.count(), 2)

    def test_undo_puts_it_back_and_it_is_never_moved_again(self):
        multiples.sort()
        answer = CheckAnswer.objects.get(kind=CheckAnswer.Kind.MOVE)
        made = answer.other
        self.assertIn(f"Undone: Kirton Games's price is back on {DECK}.", autopilot.undo(answer))
        self.display.refresh_from_db()
        made.refresh_from_db()
        self.assertEqual((self.display.product, made.is_active), (self.deck, False))
        self.assertNotIn(frozenset((self.deck.pk, made.pk)), checks.kept_apart())
        self.assertEqual(multiples.sort(), [])   # the owner's Undo is his No

    def test_a_price_the_owner_counted_or_anyone_answered_is_left_alone(self):
        from . import sanity

        sanity.trust(self.display)
        self.assertEqual(multiples.sort(), [])
        Listing.objects.filter(pk=self.display.pk).update(trusted_price=None, trusted_at=None)
        autopilot.owner_hid(self.display)
        self.assertEqual(multiples.sort(), [])

    def test_packs_go_to_their_sets_one_booster_box_and_nothing_is_made_for_them(self):
        pokemon = make_game()
        sparks = make_set(pokemon, name="Surging Sparks", slug="surging-sparks", code="SSP")
        pack = make_product(sparks, name="Surging Sparks Booster Pack", slug="ssp-pack", product_type=T.BOOSTER_PACK)
        make_listing(pack, self.zatu, price="3.99", title="Pokemon Surging Sparks Booster Pack")
        boxed = make_listing(pack, self.kirton, price="139.00", title="Pokemon Surging Sparks Booster",
                             description="10 cards per pack, 36 packs per box.")
        self.assertEqual([row for row in multiples.sort() if row[0].pk == boxed.pk], [])   # no box to move it to
        boxed.refresh_from_db()
        self.assertEqual(boxed.product, pack)
        box = make_product(sparks, name="Surging Sparks Booster Box", slug="ssp-box", product_type=T.BOOSTER_BOX)
        moved = [row for row in multiples.sort() if row[0].pk == boxed.pk]
        self.assertEqual([(target.pk, made) for _listing, _found, target, made in moved], [(box.pk, False)])


class PlacedTests(Case):
    """What keeps a moved price where it was put (catalogue/moves.py), against rules that read its title alone."""

    def setUp(self):
        super().setUp()
        multiples.sort()
        self.made = Product.objects.get(name=f"{DECK} Display (6 Decks)")

    def offer(self, **more):
        return Offer(title=KIRTON_TITLE, url=self.display.url, price=Decimal("95.00"), **more)

    def test_the_shops_next_read_keeps_the_page_on_the_display(self):
        Product.objects.filter(pk=self.deck.pk).update(ean="4570117919999")
        # Even with the single deck's barcode on the page, which is matched before anything else.
        _found, _updated, unmatched = apply_offers(self.kirton, [self.offer(ean="4570117919999")])
        self.assertEqual(unmatched, [])
        self.display.refresh_from_db()
        self.assertEqual((self.display.product, self.display.price), (self.made, Decimal("95.00")))
        self.assertFalse(Listing.objects.filter(product=self.deck, retailer=self.kirton).exists())

    def test_a_name_the_title_contradicts_does_not_send_it_back(self):
        # A case is named as a case, and a title that says nothing of one would be refused as another unit of sale.
        Product.objects.filter(pk=self.made.pk).update(name=f"{DECK} Case of 6 Decks")
        _found, _updated, unmatched = apply_offers(self.kirton, [self.offer()])
        self.assertEqual(unmatched, [])
        call_command("tidy_listings", stdout=StringIO())
        self.assertTrue(Listing.objects.filter(pk=self.display.pk, product=self.made).exists())
        # Undone, the usual rules judge it again.
        autopilot.undo(CheckAnswer.objects.get(kind=CheckAnswer.Kind.MOVE))
        self.assertEqual(moves.placed(), {})

    def test_placed_is_only_a_standing_move_onto_the_product_it_is_on(self):
        self.assertEqual(moves.placed(), {self.display.pk: self.made.pk})
        self.assertEqual(moves.placed(self.zatu), {})
        self.assertEqual(list(moves.placed_links(self.kirton).values()), [self.made.pk])
        # Moved on by hand since: no longer where the move put it.
        other = make_product(self.set, name="Another Deck", slug="another-deck", product_type=T.DECK)
        Listing.objects.filter(pk=self.display.pk).update(product=other)
        self.assertEqual(moves.placed(), {})


class ClaudeTests(TestCase):
    """Claude and several sold as one (catalogue/judge.py): it is asked about the other shop's price when that
    shop's page names a number to a display, told that and how many times the cheapest other shop's price it is, and a
    "different quantity" moves the price to the display's own product."""

    def setUp(self):
        from . import sanity
        from .tests_judge import Base

        # The judge's own test set-up: a key file of its own, and never a real client.
        self.base = Base("setUp")
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.game = make_game(name="Weiss Schwarz", slug="weiss-schwarz")
        self.set = make_set(self.game, name="Hatsune Miku Colorful Stage", slug="miku-colorful-stage", code="")
        self.deck = make_product(self.set, name=DECK, slug="trial-deck-miku-ws", product_type=T.DECK)
        self.zatu, self.kirton = make_retailer("Zatu Games"), make_retailer("Kirton Games")
        self.single = make_listing(self.deck, self.zatu, price="13.28", title=ZATU_TITLE)
        # Fourteen times the single: too far for the count rule to call it a display of six by itself.
        self.display = make_listing(self.deck, self.kirton, price="190.00", title=KIRTON_TITLE, description=SAYS_SIX)
        sanity.judge_product(self.deck.pk)

    def rows(self):
        from . import judge

        return {row.key: row for row in judge.open_rows()}

    def test_the_count_rule_leaves_it_and_claude_is_asked_about_both_prices(self):
        self.assertEqual(multiples.sort(), [])
        rows = self.rows()
        self.assertEqual(set(rows), {f"offer:{self.single.pk}", f"offer:{self.display.pk}"})
        evidence = rows[f"offer:{self.display.pk}"].evidence
        self.assertEqual(evidence["several_named_on_page"], ["6 decks per display"])
        self.assertEqual(evidence["price_times_cheapest_other_shop"], 14.3)
        # The single's row holds neither, and neither is part of what decides whether a row is asked again.
        single = rows[f"offer:{self.single.pk}"].evidence
        self.assertNotIn("several_named_on_page", single)
        self.assertNotIn("price_times_cheapest_other_shop", single)
        from . import judge

        without = {key: value for key, value in evidence.items()
                   if key not in ("several_named_on_page", "price_times_cheapest_other_shop")}
        self.assertEqual(judge.fingerprint(evidence), judge.fingerprint(without))

    def test_a_page_that_names_no_count_is_not_asked_about(self):
        Listing.objects.filter(pk=self.display.pk).update(description="A great deck.")
        self.assertEqual(set(self.rows()), {f"offer:{self.single.pk}"})

    def test_the_prompt_says_how_to_read_them(self):
        from . import judge

        self.assertIn('16. "several_named_on_page" lists what the shop\'s title or description says go to a display, case '
                      "or box", judge.SYSTEM_PROMPT)
        self.assertIn("the words alone prove nothing", judge.SYSTEM_PROMPT)
        self.assertEqual(judge.PROMPT_VERSION, 5)   # not moved: no earlier answer is asked for again

    def tins(self):
        """A display of ten tins at 4.2 times the single tin: under the five times the count rule wants before it
        calls it a display of ten by itself, so it waits for someone who has read the page."""
        from . import sanity

        tin = make_product(self.set, name="Colorful Stage Mini Tin", slug="colorful-stage-mini-tin", product_type=T.TIN)
        make_listing(tin, self.zatu, price="10.00", title="Weiss Schwarz Colorful Stage Mini Tin")
        display = make_listing(tin, self.kirton, price="42.00", title="Weiss Schwarz Colorful Stage Mini Tin",
                               description="2 booster packs per tin, 10 tins per display.")
        sanity.judge_product(tin.pk)
        return tin, display

    def test_a_different_quantity_moves_the_price_to_the_display_with_undo(self):
        from .tests_judge import reply

        tin, display = self.tins()
        self.assertEqual(multiples.sort(), [])   # not sure enough by itself
        self.base.switch_on()
        wrong = f"offer:{display.pk}"

        def answer(row_key, params):
            if row_key == wrong:
                return reply(row_key, "different", "high", ["quantity"], "The page sells a display of ten tins.")
            return reply(row_key)

        self.base.ask(answer)
        made = Product.objects.get(name="Colorful Stage Mini Tin Display (10 Tins)")
        display.refresh_from_db()
        self.assertEqual((display.product, display.is_active), (made, True))
        moved = CheckAnswer.objects.get(kind=CheckAnswer.Kind.MOVE)
        self.assertEqual((moved.by_owner, moved.product, moved.other, moved.listing), (False, tin, made, display))
        self.assertIsNotNone(moved.ask)
        self.assertIn("to its display of 10", moved.what)
        self.assertIn("Claude: The page sells a display of ten tins.", moved.why)
        self.assertFalse(CheckAnswer.objects.filter(kind=CheckAnswer.Kind.HIDE, listing=display).exists())
        self.assertIn(frozenset((tin.pk, made.pk)), checks.kept_apart())
        # Undo puts it back, and the product made for it comes off the site.
        self.assertIn("Undone: Kirton Games's price is back on Colorful Stage Mini Tin.", autopilot.undo(moved))
        display.refresh_from_db()
        self.assertEqual(display.product, tin)

    def test_only_a_quantity_the_page_names_at_a_price_that_fits_moves_it(self):
        from . import judge

        tin, display = self.tins()
        listing = Listing.objects.select_related("product__game", "retailer").get(pk=display.pk)
        quantity = type("Ask", (), {"differences": ["quantity"]})()
        self.assertEqual(judge.several_to_move(listing, quantity).count, 10)
        # Never on another difference, whatever the page names.
        self.assertIsNone(judge.several_to_move(listing, type("Ask", (), {"differences": ["language"]})()))
        # Nor with no count on the page: the price is hidden, as before.
        Listing.objects.filter(pk=display.pk).update(description="")
        self.assertIsNone(judge.several_to_move(listing, quantity))
        # Nor at a price too far from that many: fourteen times the single is no display of six.
        deck = Listing.objects.select_related("product__game", "retailer").get(pk=self.display.pk)
        self.assertIsNone(judge.several_to_move(deck, quantity))
