"""Product addresses that carry a shop's name or web address get a clean one, the old leading there for good
(catalogue/addresses.py clean_shop_addresses). The owner, 28 Nov 2026, from Search Console: Google showed
/products/spirit-warriors-booster-box-tcgshopukcouk/ and /products/northumbrian-tin-soldier-one-piece-peb-01-box-
sealed-battle/, made from shops' titles before their names were taken off: "Clean up product names that came from a
shop's listing"."""

from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .addresses import clean_shop_addresses, shop_marks, without_mark
from .models import Product, ProductAlias, RemovedProduct
from .testing import make_game, make_listing, make_retailer, make_set


class AddressTests(TestCase):
    def setUp(self):
        self.game = make_game(name="One Piece Card Game", slug="one-piece")
        self.set = make_set(self.game, name="Romance Dawn", slug="romance-dawn", code="OP01")
        self.tcg = make_retailer("TCG Shop UK", website="https://tcgshopuk.co.uk/")
        self.tin = make_retailer("Northumbrian Tin Soldier", website="https://northumbriantinsoldier.com/")
        self.generic = make_retailer("Display Box", website="https://www.displaybox.co.uk/")

    def product(self, name, slug, **kwargs):
        product = Product.objects.create(game=self.game, product_set=self.set, name=name, slug=slug,
                                         product_type=kwargs.pop("product_type", "booster_box"), **kwargs)
        make_listing(product, self.tcg)
        return product

    def test_the_marks_are_shops_addresses_and_their_own_names(self):
        marks = shop_marks()
        self.assertEqual(marks["tcgshopukcouk"], ("TCG Shop UK", True))
        self.assertEqual(marks["northumbrian-tin-soldier"], ("Northumbrian Tin Soldier", False))
        self.assertEqual(marks["northumbriantinsoldiercom"], ("Northumbrian Tin Soldier", True))
        # A shop named in the words of products is never taken off a product's address.
        self.assertNotIn("display-box", marks)
        self.assertEqual(without_mark("spirit-warriors-booster-box-tcgshopukcouk", marks),
                         ("spirit-warriors-booster-box", "TCG Shop UK", True))
        self.assertEqual(without_mark("romance-dawn-booster-box", marks), ("", "", False))
        self.assertEqual(without_mark("box-tcgshopukcouk", marks), ("", "", False))   # too little would be left

    def test_an_address_with_a_shops_web_address_moves_and_the_old_one_leads_there(self):
        box = self.product("Spirit Warriors Booster Box", "spirit-warriors-booster-box-tcgshopukcouk")
        self.assertEqual(clean_shop_addresses(), 1)
        box.refresh_from_db()
        self.assertEqual((box.slug, box.name), ("spirit-warriors-booster-box", "Spirit Warriors Booster Box"))
        self.assertEqual(ProductAlias.objects.get(slug="spirit-warriors-booster-box-tcgshopukcouk").product, box)
        response = self.client.get("/products/spirit-warriors-booster-box-tcgshopukcouk/")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], box.get_absolute_url())
        self.assertEqual(self.client.get(box.get_absolute_url()).status_code, 200)
        self.assertEqual(clean_shop_addresses(), 0)   # once

    def test_a_shops_name_in_front_goes_from_the_name_and_the_address_of_a_product_it_lists(self):
        box = self.product("Northumbrian Tin Soldier One Piece PEB 01 Box Sealed Battle",
                           "northumbrian-tin-soldier-one-piece-peb-01-box-sealed-battle")
        # Listed by another shop only: those words may be its product's, so it is left.
        self.assertEqual(clean_shop_addresses(), 0)
        make_listing(box, self.tin)
        self.assertEqual(clean_shop_addresses(), 1)
        box.refresh_from_db()
        self.assertEqual(box.slug, "one-piece-peb-01-box-sealed-battle")
        self.assertEqual(box.name, "One Piece PEB 01 Box Sealed Battle")

    def test_an_address_another_page_has_or_had_is_left_alone(self):
        self.product("Spirit Warriors Booster Box", "spirit-warriors-booster-box")
        marked = self.product("Spirit Warriors Booster Box", "spirit-warriors-booster-box-tcgshopukcouk")
        gone = self.product("Premium Trainers XY Collection", "premium-trainers-xy-collection-tcgshopukcouk",
                            product_type="collection_box")
        RemovedProduct.objects.create(slug="premium-trainers-xy-collection", name="Premium Trainers XY Collection",
                                      game=self.game)
        self.assertEqual(clean_shop_addresses(), 0)
        marked.refresh_from_db()
        gone.refresh_from_db()
        self.assertEqual(marked.slug, "spirit-warriors-booster-box-tcgshopukcouk")
        self.assertEqual(gone.slug, "premium-trainers-xy-collection-tcgshopukcouk")

    def test_switched_off_pages_and_a_dry_run_are_left(self):
        box = self.product("Spirit Warriors Booster Box", "spirit-warriors-booster-box-tcgshopukcouk", is_active=False)
        self.assertEqual(clean_shop_addresses(), 0)
        Product.objects.filter(pk=box.pk).update(is_active=True)
        lines = []
        self.assertEqual(clean_shop_addresses(dry_run=True, log=lines.append), 1)
        box.refresh_from_db()
        self.assertEqual(box.slug, "spirit-warriors-booster-box-tcgshopukcouk")
        self.assertEqual(lines, ["would move: /products/spirit-warriors-booster-box-tcgshopukcouk/ -> "
                                 "/products/spirit-warriors-booster-box/"])

    def test_the_hourly_tidy_does_it_and_says_so(self):
        box = self.product("Spirit Warriors Booster Box", "spirit-warriors-booster-box-tcgshopukcouk")
        out = StringIO()
        call_command("tidy_catalogue", stdout=out)
        self.assertIn("1 product address cleaned of a shop's name.", out.getvalue())
        box.refresh_from_db()
        self.assertEqual(box.slug, "spirit-warriors-booster-box")
        # The sitemap offers the clean address only.
        sitemap = self.client.get(reverse("web:sitemap")).content.decode()
        self.assertIn("/games/one-piece/booster-boxes/spirit-warriors-booster-box/</loc>", sitemap)
        self.assertNotIn("tcgshopukcouk", sitemap)
