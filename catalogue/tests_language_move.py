"""Another language on Things to check (catalogue/language_move.py): a shop's price that is this product in another
language moves to that language's own product. The owner, 8 Dec 2026, of a Japanese box's eBay price on the English
"The Dominance Of God Booster Box": "these two options do not allow to handle this properly. So the Price is Right
versus hide this one doesn't actually do it. It just needs to be its own separate product"."""

from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from . import checks, language_move
from .models import CheckAnswer, Listing, Product, Retailer
from .testing import make_game, make_listing, make_product, make_retailer, make_set

BOX = "The Dominance Of God Booster Box"
DOUBTFUL = Listing.Sanity.DOUBTFUL


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class LanguageMoveTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game(name="Dragon Ball Super", slug="dragon-ball-super")
        self.set = make_set(self.game, name="The Dominance Of God", slug="dominance-of-god", code="FB09")
        self.box = make_product(self.set, name=BOX, slug="dominance-box", product_type="booster_box", packs=24,
                                ean="4570117919999")
        for n, price in enumerate(("169.99", "171.00", "174.50")):
            make_listing(self.box, make_retailer(f"Shop {n}"), price=price)
        self.ebay = Retailer.objects.create(name="eBay", slug="ebay", website="https://www.ebay.co.uk/",
                                            source_type=Retailer.Source.EBAY)
        self.cheap = make_listing(self.box, self.ebay, price="87.28", title=BOX,
                                  url="https://www.ebay.co.uk/itm/226512345678", sanity=DOUBTFUL)
        self.client.force_login(get_user_model().objects.create_superuser("boss", password="x"))
        self.url = reverse("checks")

    def tap(self, listing=None, language="ja", name=None, price=None, follow=True):
        listing = listing or self.cheap
        data = {"action": "language", "listing": listing.pk, "language": language,
                "price": price if price is not None else listing.price}
        if name is not None:
            data["name"] = name
        return self.client.post(self.url, data, follow=follow)

    def said(self, response):
        return " ".join(str(message) for message in response.context["messages"])

    def test_the_row_offers_another_language_with_the_language_and_name_ready(self):
        ask = SimpleNamespace(differences=["language"], reason="The shop page's item specifics and description name "
                              "Japanese and Japanese language, while ours is English")
        language_move.prepare(self.cheap, ask)
        self.assertEqual(self.cheap.language_guess, "ja")
        self.assertEqual(self.cheap.language_name, f"{BOX} (Japanese)")
        self.assertEqual(self.cheap.language_choices[0], ("ja", "Japanese"))
        self.assertNotIn("en", [code for code, _ in self.cheap.language_choices])   # English is its own
        page = self.client.get(self.url).content.decode()
        part = page[page.index('<section id="doubtful-prices">'):]
        part = part[:part.index("</section>")]
        self.assertIn("<summary>It is another language</summary>", part)
        self.assertIn('<option value="ja" selected>Japanese</option>', part)
        self.assertIn(f'name="name" value="{BOX} (Japanese)"', part)
        self.assertIn('<input type="submit" value="Move the price there">', part)
        self.assertIn("if it is this product in another language, tap It is another language", part)

    def test_the_language_is_the_titles_or_claudes_or_japanese(self):
        self.cheap.title = "Dragon Ball Super Card Game The Dominance Of God Booster Box Korean Ver"
        self.assertEqual(language_move.guess(self.cheap), "ko")
        self.cheap.title = BOX
        said = SimpleNamespace(differences=["language"], reason="The page says Simplified Chinese, not English.")
        self.assertEqual(language_move.guess(self.cheap, said), "zh-hans")
        unrelated = SimpleNamespace(differences=["quantity"], reason="A case of Korean boxes.")
        self.assertEqual(language_move.guess(self.cheap, unrelated), "ja")
        self.assertEqual(language_move.guess(self.cheap), "ja")
        # A Japanese product's price that is another language is most likely English.
        japanese = make_product(self.set, name=f"{BOX} (Japanese)", slug="dominance-box-jp", product_type="booster_box")
        listing = make_listing(japanese, make_retailer("Shop JP"), price="60.00", title=f"{BOX} (Japanese)")
        self.assertEqual(language_move.guess(listing), "en")

    def test_with_no_product_in_that_language_one_is_made_and_the_price_moves_there(self):
        response = self.tap()
        made = Product.objects.get(name=f"{BOX} (Japanese)")
        self.assertEqual((made.language, made.game, made.product_set, made.product_type, made.is_active),
                         ("ja", self.game, self.set, "booster_box", True))
        # Nothing that differs between languages is copied.
        self.assertEqual((made.ean, made.packs, made.image_url, made.release_date), ("", None, "", None))
        self.cheap.refresh_from_db()
        self.assertEqual(self.cheap.product, made)
        self.assertFalse(Listing.objects.filter(product=self.box, retailer=self.ebay).exists())
        said = self.said(response)
        self.assertIn(f"Moved: £87.28 at eBay is on {BOX} (Japanese), a new product.", said)
        self.assertIn(f"{BOX} no longer counts it.", said)
        answer = CheckAnswer.objects.get(kind=CheckAnswer.Kind.MOVE)
        self.assertEqual((answer.by_owner, answer.product, answer.other, answer.listing),
                         (True, self.box, made, self.cheap))
        self.assertEqual((answer.undo_note["made"], answer.undo_note["ebay_item"]), (True, "v1|226512345678|0"))
        # The two are never paired as duplicates.
        self.assertIn(frozenset((self.box.pk, made.pk)), checks.kept_apart())
        self.assertIn(answer, checks.undoable())
        # It has left the doubtful prices: the owner said what it is, so it counts on its own product.
        self.assertNotIn(self.cheap.pk, [row.pk for row in checks.doubtful_prices()])
        self.assertEqual((self.cheap.sanity, self.cheap.trusted_price), (Listing.Sanity.OK, Decimal("87.28")))
        # Recorded as the owner's addition in Django Admin's history.
        from django.contrib.admin.models import LogEntry

        self.assertTrue(LogEntry.objects.filter(object_id=str(made.pk), action_flag=1).exists())

    def test_the_product_the_site_has_in_that_language_takes_it(self):
        japanese = Product.objects.create(game=self.game, name="Dragon Ball Super The Dominance Of God Booster Box Japanese",
                                          slug="dbs-dominance-jp", product_type="booster_box")
        made_before = Product.objects.count()
        response = self.tap()
        self.assertEqual(Product.objects.count(), made_before)
        self.cheap.refresh_from_db()
        self.assertEqual(self.cheap.product_id, japanese.pk)
        self.assertIn("which the site had already", self.said(response))
        self.assertEqual(CheckAnswer.objects.get(kind=CheckAnswer.Kind.MOVE).undo_note["made"], False)

    def test_a_name_typed_is_used_and_always_says_the_language_chosen(self):
        self.tap(language="ko", name=f"{BOX} (Japanese)")
        made = Product.objects.get(name=f"{BOX} (Korean)")
        self.assertEqual(made.language, "ko")
        self.assertEqual(language_move.named("Booster Box Japanese Version", "zh-hans"), "Booster Box (Simplified Chinese)")
        self.assertEqual(language_move.named("Japanese 151 Booster Box", "en"), "151 Booster Box")
        self.assertEqual(language_move.named("Korean 151 Booster Box", "ko"), "Korean 151 Booster Box")

    def test_what_cannot_be_done_is_said_and_nothing_changes(self):
        count = Product.objects.count()
        for language, said in (("en", "is English already"), ("xx", "Choose the language")):
            with self.subTest(language=language):
                self.assertIn(said, self.said(self.tap(language=language)))
        # A price that changed since the page loaded is left for another look.
        self.assertIn("has changed since the page loaded", self.said(self.tap(price="80.00")))
        # A name that still reads as another language: no product is kept.
        from unittest import mock

        with mock.patch.object(language_move, "named", return_value="Japanese Dominance Booster Box"):
            self.assertIn("reads as Japanese", self.said(self.tap(language="ko")))
        self.assertEqual(Product.objects.count(), count)
        self.cheap.refresh_from_db()
        self.assertEqual(self.cheap.product, self.box)
        self.assertFalse(CheckAnswer.objects.filter(kind=CheckAnswer.Kind.MOVE).exists())

    def test_undo_puts_the_price_back_and_takes_a_product_made_for_it_off_the_site(self):
        self.tap()
        answer = CheckAnswer.objects.get(kind=CheckAnswer.Kind.MOVE)
        made = answer.other
        response = self.client.post(self.url, {"action": "undo", "answer": answer.pk}, follow=True)
        self.assertIn(f"Undone: eBay's price is back on {BOX}. {made.name}, made for it, is off the site again.",
                      self.said(response))
        self.cheap.refresh_from_db()
        made.refresh_from_db()
        self.assertEqual((self.cheap.product, made.is_active, self.cheap.trusted_price), (self.box, False, None))
        self.assertEqual(self.cheap.sanity, DOUBTFUL)   # judged afresh, doubtful as before
        # A product the site had keeps its place.
        japanese = Product.objects.create(game=self.game, name=f"{BOX} Japanese Version", slug="dominance-jp",
                                          product_type="booster_box")
        self.tap()
        answer = CheckAnswer.objects.filter(kind=CheckAnswer.Kind.MOVE).latest("pk")
        self.assertEqual(answer.other, japanese)
        self.client.post(self.url, {"action": "undo", "answer": answer.pk})
        japanese.refresh_from_db()
        self.assertTrue(japanese.is_active)

    def test_pokemon_names_the_new_product_from_the_shop_and_files_it_under_no_english_set(self):
        pokemon = make_game(name="Pokémon", slug="pokemon")
        english = make_set(pokemon, name="Destined Rivals", slug="destined-rivals", code="DRI")
        box = make_product(english, name="Destined Rivals Booster Box", slug="dri-box", product_type="booster_box")
        listing = make_listing(box, self.ebay, price="70.00", title="Pokemon Card Game Battle Partners Booster Box sealed",
                               url="https://www.ebay.co.uk/itm/226500000001", sanity=DOUBTFUL)
        language_move.prepare(listing)
        self.assertEqual(listing.language_name, "Pokemon Card Game Battle Partners Booster Box sealed (Japanese)")
        page = self.client.get(self.url).content.decode()
        self.assertIn("Pokémon's sets in other languages are other sets", page)
        self.tap(listing, name="Battle Partners Booster Box")
        made = Product.objects.get(name="Battle Partners Booster Box (Japanese)")
        self.assertEqual((made.language, made.product_set), ("ja", None))

    def test_a_shops_page_follows_the_move_and_an_amazon_item_takes_its_id(self):
        from .models import ShopProduct

        shop = make_retailer("Harbour Games")
        listing = make_listing(self.box, shop, price="88.00", title=BOX, url="https://harbour.example/p/dominance-jp",
                               sanity=DOUBTFUL)
        row = ShopProduct.objects.create(retailer=shop, url=listing.url, title=BOX, price=Decimal("88.00"),
                                         status=ShopProduct.Status.LINKED, suggested=self.box, product=self.box)
        self.tap(listing)
        made = Product.objects.get(name=f"{BOX} (Japanese)")
        row.refresh_from_db()
        self.assertEqual(row.suggested, made)
        # Amazon: the item's id goes with its price, so the English product is looked up afresh.
        amazon = Retailer.objects.create(name="Amazon", slug="amazon", website="https://www.amazon.co.uk/",
                                         source_type=Retailer.Source.AMAZON)
        Product.objects.filter(pk=self.box.pk).update(amazon_asin="B0DOMJP001")
        on_amazon = make_listing(self.box, amazon, price="85.00", title=BOX, sanity=DOUBTFUL,
                                 url="https://www.amazon.co.uk/dp/B0DOMJP001?tag=ripraptor-21")
        self.tap(on_amazon)
        self.box.refresh_from_db()
        made.refresh_from_db()
        self.assertEqual((self.box.amazon_asin, made.amazon_asin), ("", "B0DOMJP001"))
        self.assertIsNotNone(self.box.amazon_checked_at)

    def test_the_hourly_tidy_does_not_take_the_moved_ebay_price_off_for_its_title(self):
        """Its title reads as the English box, which is why it was on the English product: on the Japanese one the
        eBay rule calls that another language and removes it. A moved price is not judged by its title."""
        from io import StringIO

        from django.core.management import call_command

        from . import ebay

        self.tap()
        self.cheap.refresh_from_db()
        self.assertTrue(ebay.junk(self.cheap.product, self.cheap.title))   # what the title rule alone would say
        call_command("tidy_listings", stdout=StringIO())
        self.assertTrue(Listing.objects.filter(pk=self.cheap.pk).exists())
        # Undone, the price is back on the English box, where its title fits.
        self.client.post(self.url, {"action": "undo", "answer": CheckAnswer.objects.get(kind=CheckAnswer.Kind.MOVE).pk})
        call_command("tidy_listings", stdout=StringIO())
        self.assertTrue(Listing.objects.filter(pk=self.cheap.pk, product=self.box).exists())

    def test_ebays_search_never_gives_the_item_back_to_the_product_it_left(self):
        from . import ebay
        from .tests_ebay import KEYS, FakeApi, item

        self.tap()
        made = Product.objects.get(name=f"{BOX} (Japanese)")
        Product.objects.filter(pk=self.box.pk).update(ean="")
        same = item(BOX, price="87.28", item_id="v1|226512345678|0")
        another = item(f"{BOX} Factory Sealed", price="165.00", item_id="v1|226599999999|0")
        with self.settings(**KEYS):
            offers = ebay.ebay_offers(self.ebay, limit=10, request=FakeApi([same, another]), pause=0)
        by_product = {offer.product_pk: offer for offer in offers}
        # The English box takes the other item, never the one moved off it; the Japanese box keeps the one put on it.
        self.assertIn("226599999999", by_product[self.box.pk].url)
        self.assertIn("226512345678", by_product[made.pk].url)
        self.assertEqual(by_product[made.pk].availability, Listing.Availability.IN_STOCK)

    def test_only_staff_who_are_not_editors(self):
        self.client.logout()
        self.assertEqual(self.tap(follow=False).status_code, 302)
        self.cheap.refresh_from_db()
        self.assertEqual(self.cheap.product, self.box)
