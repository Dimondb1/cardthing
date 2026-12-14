"""Rows Claude answered that still waited (the owner, 29 Nov 2026, of 223 doubtful prices and 89 possible duplicate
pairs: "Why isn't Claude getting through these outstanding tasks"). The Claude report that day showed four causes:
eBay prices waiting for a barcode eBay never gives, rows asked as often as they may be and then left for ever, rows
the owner had answered once kept from Claude after they changed, and a price that came back to what Claude had
answered left unacted on. No test here asks Anthropic anything."""

from decimal import Decimal

from django.test import SimpleTestCase

from . import autopilot, checks, judge, sanity
from .models import CheckAnswer, ClaudeAsk, ClaudeJudge, Listing, Retailer
from .testing import make_listing, make_product, make_retailer
from .tests_judge import BOX, Base, reply

Ask = ClaudeAsk


class BacklogTests(Base):
    def ebay_low(self, price=62):
        """A doubtful eBay price for the box, far under two shops'."""
        self.shop(100)
        self.shop(102)
        ebay = make_retailer("eBay", slug="ebay", source_type=Retailer.Source.EBAY, delivery_cost=Decimal("0"))
        cheap = make_listing(self.product, ebay, price=str(price), title=f"Pokemon {BOX} Sealed",
                             url="https://www.ebay.co.uk/itm/1")
        sanity.judge_product(self.product.pk)
        cheap.refresh_from_db()
        self.assertEqual(cheap.sanity, Listing.Sanity.DOUBTFUL)
        return cheap

    def answered(self, row_key, fingerprint, kind="offer", verdict="same", confidence="medium", price=None, **fields):
        model = ClaudeJudge.current().model
        return Ask.objects.create(kind=kind, row_key=row_key, fingerprint=fingerprint, model_asked=model,
                                  model_answered=model, effort="low", outcome=Ask.Outcome.ANSWERED, verdict=verdict,
                                  confidence=confidence, reason="Title names our box; only the price is low.",
                                  evidence={"price": price}, **fields)

    def test_an_ebay_price_claude_is_sure_of_is_checked_without_waiting_for_a_barcode(self):
        self.switch_on()
        cheap = self.ebay_low()
        self.assertIsNone(cheap.shop_ean)
        self.assertEqual(autopilot.check_bars(cheap, marketplace_ok=True), "")
        self.ask(lambda key, params: reply(key, "same", confidence="high"))
        [answer] = self.answers()
        self.assertEqual((answer.kind, answer.listing_id), (CheckAnswer.Kind.CHECKED, cheap.pk))
        # Still shown, claiming no saving: Checked changes nothing on the site.
        self.assertTrue(Listing.objects.get(pk=cheap.pk).is_active)
        # A shop that does record barcodes still waits for its read.
        listing = self.shop(31, title=BOX)
        Listing.objects.filter(pk=listing.pk).update(shop_ean=None)
        listing.refresh_from_db()
        self.assertEqual(autopilot.check_bars(listing, marketplace_ok=True), autopilot.BARCODE_NOT_RECORDED)

    def test_a_row_asked_out_takes_the_safe_choice_without_asking_again(self):
        self.switch_on()
        cheap = self.ebay_low()
        key = f"offer:{cheap.pk}"
        for n in range(judge.ASK_LIMIT):
            self.answered(key, f"old-{n}", price=f"{20 + n}.00")
        self.assertEqual(judge.waiting(), [])
        client, result = self.ask(lambda key, params: reply(key, "same"), force=True)
        self.assertEqual(client.sent, [])
        [answer] = self.answers()
        self.assertEqual((answer.kind, answer.listing_id), (CheckAnswer.Kind.CHECKED, cheap.pk))
        self.assertTrue(answer.why.startswith(f"Asked {judge.ASK_LIMIT} times without settling, so the safe choice"))
        self.assertEqual(checks.doubtful_count(), 0)

    def test_a_different_asked_out_hides_and_a_rule_still_leaves_some_to_the_owner(self):
        self.switch_on()
        cheap = self.ebay_low()
        for n in range(judge.ASK_LIMIT):
            self.answered(f"offer:{cheap.pk}", f"old-{n}", verdict="different", differences=["edition"])
        self.assertEqual(judge.settle_asked_out(), 1)
        self.assertFalse(Listing.objects.get(pk=cheap.pk).is_active)
        # Only while Claude may act.
        CheckAnswer.objects.all().delete()
        Listing.objects.filter(pk=cheap.pk).update(is_active=True)
        ClaudeJudge.objects.filter(pk=1).update(may_act=False)
        self.assertEqual(judge.settle_asked_out(), 0)

    def test_a_pair_asked_out_is_kept_apart_and_stays_so(self):
        self.switch_on()
        keep = make_product(self.set, name="Surging Sparks Elite Trainer Box")
        other = make_product(self.set, name="Scarlet & Violet Surging Sparks Elite Trainer Box")
        self.shop(50, product=keep, title=keep.name)
        self.shop(51, product=other, title=other.name)
        [(first, [second])] = checks.duplicates()
        key = judge.pair_key(first, second)
        for n in range(judge.ASK_LIMIT):
            self.answered(key, f"old-{n}", kind="pair", verdict="same", confidence="high")
        self.assertEqual(judge.settle_asked_out(), 1)
        [held] = self.answers()
        self.assertEqual(held.kind, CheckAnswer.Kind.HELD)    # never merged on an old answer
        self.assertEqual(checks.duplicates(), [])
        # Its evidence has moved since every answer, yet the hold stands.
        self.assertEqual(judge.lift_holds(), 0)
        self.assertEqual(checks.duplicates(), [])

    def test_a_row_the_owner_answered_is_claudes_again_once_it_changes(self):
        self.switch_on()
        cheap = self.ebay_low()
        row = next(row for row in judge.open_rows() if row.key == f"offer:{cheap.pk}")
        self.answered(row.key, "as-he-saw-it", owner_answer="same")
        self.assertEqual([r.key for r in judge.waiting()], [row.key])
        self.answered(row.key, row.fingerprint, owner_answer="same")
        self.assertEqual(judge.waiting(), [])

    def test_a_price_back_to_what_claude_answered_is_acted_on(self):
        self.switch_on()
        cheap = self.ebay_low()
        row = next(row for row in judge.open_rows() if row.key == f"offer:{cheap.pk}")
        # Claude answered the price as it is now, then a moved price; the row came back to the first.
        self.answered(row.key, row.fingerprint, confidence="high", price=row.evidence.get("price"))
        self.answered(row.key, "a-moved-price", confidence="high", price="99.00")
        self.assertEqual(judge.answers_for([row])[row.key].fingerprint, row.fingerprint)
        self.assertEqual(judge.act_on_earlier(), 1)
        [answer] = self.answers()
        self.assertEqual((answer.kind, answer.listing_id), (CheckAnswer.Kind.CHECKED, cheap.pk))


class PricedPairsFirstTests(SimpleTestCase):
    """The owner, 14 Dec 2026, chose to let Claude clear the possible duplicates: a pair with a price now goes first,
    and pairs take two turns in each round of the asking order."""

    def test_pairs_with_a_price_take_their_own_turn_ahead_of_the_rest(self):
        from .judge import Row, take_turns, worth

        plain = Row("pair", "pair:1", {})
        priced = [Row("pair", f"pair:{n}", {}, priced=True) for n in (2, 3)]
        self.assertEqual((worth(priced[0]), worth(plain)), (1, 4))
        self.assertEqual([row.key for row in take_turns([plain, *priced])], ["pair:2", "pair:1", "pair:3"])
