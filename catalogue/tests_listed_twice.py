"""Duplicates are Claude's to settle, not the owner's. The owner, 24 Dec 2026: "duplicates should be handled by inbuilt
Claude AI in RipRaptor, not Ben or Taco manually ... Acceptance named pairs joined, public cheapest correct". A pair one
shop lists both of was dropped without a word: never merged, never sent to Claude, never shown. No test asks Anthropic."""

from decimal import Decimal
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import checks, judge
from .addresses import slug_of
from .models import CheckAnswer, Listing, Product
from .testing import make_game, make_listing, make_product, make_retailer, make_set
from .tests_judge import reply
from .tests_sure_pairs import PairCase

MAIN, OTHER = "Destined Rivals Booster Box", "S&V Destined Rivals Booster Box"


class ListedTwiceTests(PairCase):
    def setUp(self):
        super().setUp()
        self.rivals = make_set(self.game, name="Destined Rivals", slug="destined-rivals", code="SV10")
        self.keep = make_product(self.rivals, name=f"Scarlet & Violet 10 {MAIN}", slug="main", product_type="booster_box")
        self.other = make_product(self.rivals, name=OTHER, slug="twin", product_type="booster_box")
        make_product(self.set, name="Surging Sparks Booster Pack", slug="another", product_type="booster_pack")
        for price in ("292.50", "299.00"):
            self.shop(price, product=self.keep, title=MAIN)
        self.both = make_retailer("Infernocards", delivery_cost=Decimal("0"))
        make_listing(self.keep, self.both, price="305.00", title=MAIN)
        self.cheap = make_listing(self.other, self.both, price="289.98", title=OTHER)

    def offered(self):
        return [{keep.pk, other.pk} for keep, others in checks.duplicates() for other in others]

    def test_a_pair_one_shop_lists_twice_is_asked_about_and_joined_only_when_claude_is_sure(self):
        self.switch_on()
        call_command("merge_duplicates", stdout=StringIO())
        self.assertEqual(Product.objects.filter(is_active=True, product_set=self.rivals).count(), 2)   # never by the rules
        self.assertEqual(self.offered(), [{self.keep.pk, self.other.pk}])
        client, _result = self.ask()
        sent = client.sent[0][1]["messages"][0]["content"]
        for piece in ("shops_listing_both", "Infernocards", "289.98", "305.00"):
            self.assertIn(piece, sent)
        kept = Product.objects.get(is_active=True, product_set=self.rivals)
        # The public price is the cheapest of the two, that shop's own cheaper listing with it.
        self.assertEqual(min(kept.listings.live().values_list("price", flat=True)), Decimal("289.98"))
        answer = CheckAnswer.objects.get(kind=CheckAnswer.Kind.MERGE)
        self.assertFalse(answer.by_owner)
        gone = self.other if kept == self.keep else self.keep
        self.assertRedirects(self.client.get(reverse("web:product_old", args=[gone.slug])), kept.get_absolute_url(),
                             status_code=301, fetch_redirect_response=False)
        # And it can be undone: each page has its own prices again.
        from .management.commands.merge_duplicates import unmerge

        unmerge(answer.undo_note)
        self.cheap.refresh_from_db()
        self.assertEqual(self.cheap.product_id, self.other.pk)
        self.assertEqual(Listing.objects.get(product=self.keep, retailer=self.both).price, Decimal("305.00"))

    def test_fairly_sure_is_never_enough_and_waits_for_the_owner(self):
        self.switch_on()
        for _look in range(2):   # the second is the careful one
            self.ask(lambda key, params: reply(key, "same", "medium"), force=True)
        self.assertEqual(Product.objects.filter(is_active=True, product_set=self.rivals).count(), 2)
        self.assertEqual([row.kind for row in judge.unsure_pairs()], ["held"])
        self.assertEqual(judge.duplicate_report()["hour"]["unsure"], 1)

    def test_a_price_far_apart_a_hidden_listing_or_another_size_is_left_as_two_products(self):
        Listing.objects.filter(pk=self.cheap.pk).update(price=Decimal("90.00"))
        self.assertEqual(self.offered(), [])
        Listing.objects.filter(pk=self.cheap.pk).update(price=Decimal("289.98"), is_active=False)
        self.assertNotIn("shops_listing_both", str([row.evidence for row in self.rows().values()]))
        Listing.objects.filter(pk=self.cheap.pk).update(is_active=True)
        for name in ("Destined Rivals Half Booster Box", "Destined Rivals Booster Box Case of 6",
                     "Destined Rivals Japanese Booster Box"):
            Product.objects.filter(pk=self.other.pk).update(name=name)
            with self.subTest(name=name):
                self.assertEqual(self.offered(), [])

    def test_the_page_and_the_log_say_what_became_of_the_duplicates(self):
        self.switch_on()
        self.client.force_login(get_user_model().objects.create_superuser("owner", "o@example.com", "x"))
        page = self.client.get(reverse("checks")).content.decode()
        self.assertIn("Claude has still to look at 1 pair. Nothing for you to do", page)
        self.assertNotIn("Same: merge them", page)
        self.ask()
        page = self.client.get(reverse("checks")).content.decode()
        self.assertIn("Last hour: joined 0 by the rules and 1 by Claude", page)
        page = self.client.get(reverse("crawl")).content.decode()
        self.assertIn("duplicates: last hour joined 0 by the rules, 1 by Claude, 0 by you", page)


class NamedPairsTests(TestCase):
    """The pages the owner's testers named, each at a shop of its own: joined by the rules, with nobody asked."""

    def left(self, game, set_name, code, kind, names):
        game = make_game(*game)
        found = make_set(game, name=set_name, slug="the-set", code=code)
        for n, name in enumerate(names):
            product = make_product(found, name=name, slug=f"page-{n}", product_type=kind)
            make_listing(product, make_retailer(f"Shop {n}"), price="100.00")
        for command in ("tidy_catalogue", "merge_duplicates"):
            call_command(command, stdout=StringIO())
        return Product.objects.filter(is_active=True).count()

    def test_destined_rivals(self):
        self.assertEqual(self.left(("Pokémon", "pokemon"), "Destined Rivals", "SV10", "booster_box", [
            "Scarlet & Violet 10 Destined Rivals Booster Box", "S&V Destined Rivals Booster Box",
            "Destined Rivals Team Rocket Booster Box",
            "Destined Rivals Half Booster Box", "Scarlet & Violet Destined Rivals Booster Box (German)"]), 3)

    def test_ascended_heroes(self):
        self.assertEqual(self.left(("Pokémon", "pokemon"), "Ascended Heroes", "ME2.5", "elite_trainer_box", [
            "Mega Evolution Ascended Heroes Elite Trainer Box", "Scarlet & Violet Ascended Heroes Elite Trainer Box",
            "Elite Trainer Box ME Ascended Heroes",
            # Pokémon Center's own box is another product, and the two names shops give it are one.
            "Ascended Heroes Pokemon Center Elite Trainer Box English",
            "Ascended Heroes Pokemon Center Elite Trainer Box (Exclusive)"]), 2)

    def test_op16(self):
        self.assertEqual(self.left(("One Piece", "one-piece"), "The Time of Battle", "OP-16", "booster_box", [
            "The Time of Battle Booster Box", "The Time Of Battle OP16", "Booster Box (OP-16)",
            "2026 Bandai One Piece The Time Of Battle Booster Box",
            "The Time of Battle Japanese Booster Box", "The Time of Battle Booster Box Case of 12"]), 3)

    def test_riftbound_origins(self):
        self.assertEqual(self.left(("Riftbound", "riftbound"), "Origins", "OGN", "booster_box", [
            "Origins Booster Box", "Riftbound Origins Booster Box",
            "Origins Chinese (Slim) Booster Box", "League of Legends Origins OGN 01 Chinese Slim Booster Box",
            "Origins Chinese (Jumbo) Booster Box", "League of Legends Origins OGN 01 Chinese Jumbo Booster Box",
            "Origins Korean Booster Box", "Origins Booster Display (2nd Print)"]), 5)

    def test_one_series_is_never_taken_for_another(self):
        self.assertEqual(self.left(("Pokémon", "pokemon"), "Base Set", "", "booster_box", [
            "Scarlet & Violet Base Set Booster Box", "Mega Evolution Base Set Booster Box"]), 2)


class PastedAddressTests(SimpleTestCase):
    def test_a_public_address_is_read_with_whatever_came_with_it(self):
        address = "ripraptor.com/games/pokemon/booster-boxes/destined-rivals-booster-box/"
        for text in (f"https://{address}", address, f"https://{address} .", f"<https://{address}>", f"(https://{address})",
                     f"Main page: https://{address}?q=1", f"https://www.{address}#prices", f"https://{address.rstrip('/')}."):
            with self.subTest(text=text):
                self.assertEqual(slug_of(text), "destined-rivals-booster-box")
        self.assertEqual(slug_of("destined-rivals-booster-box"), "destined-rivals-booster-box")
        self.assertEqual(slug_of("/products/old-page/"), "old-page")
