"""A search that names a product type opens with that type chosen (web.views._browse).

The owner, 4 Dec 2026, with a search for "Delta reign booster box" that listed six products, a bundle built round the
box first: "if it knows that it's matched Booster Box to the game, the product type, should it just filter to Booster
Box there?" The search already read the type for the trail above the heading. Offered the filter, the type first with
nothing hidden, or no change, he chose the filter, with All one tap away."""

from urllib.parse import parse_qs, urlsplit

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from catalogue.models import Product, SiteLook
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from content.registry import REGISTRY
from web import feed

BOX = "Mega Evolution Delta Reign Booster Box"
BUNDLE_OF_IT = "Delta Reign Booster Box + Mega Forces Tin + 2 Booster Packs"
ETB = "Delta Reign Elite Trainer Box"
PACK = "Delta Reign Booster Pack"


class SearchNamesATypeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        row = SiteLook.load()
        row.feed_home, row.compact = False, True   # the look the live site is in
        row.save()
        self.game = make_game()
        delta = make_set(self.game, name="Delta Reign", slug="delta-reign", code="DRE")
        shop = make_retailer("Harbour Games")
        for name, kind, price in ((BOX, Product.Type.BOOSTER_BOX, "154.99"),
                                  (BUNDLE_OF_IT, Product.Type.OTHER, "242.40"),
                                  (ETB, Product.Type.ELITE_TRAINER_BOX, "54.99"),
                                  (PACK, Product.Type.BOOSTER_PACK, "4.25")):
            # A type's tile is pictured by a product of it in stock, so each has a picture.
            make_listing(make_product(delta, name=name, product_type=kind,
                                      image_url=f"https://cdn.harbour.example/{kind}.jpg"), shop, price=price)

    def search(self, **params):
        return self.client.get(reverse("web:search"), params)

    def names(self, response):
        return sorted(product.name for product in response.context["page"].object_list)

    def tile(self, response, code):
        return next(tile for tile in response.context["compact_tiles"] if tile.code == code)

    def test_the_type_the_words_name_is_the_type_chosen(self):
        page = self.search(q="Delta reign booster box")
        self.assertEqual(self.names(page), [BOX])                      # not the bundle built round it
        self.assertEqual(page.context["total"], 1)
        self.assertContains(page, "Booster boxes only.")
        self.assertEqual(page.context["form"].value("type"), "booster_box")   # the Type menu shows it
        # The tiles: Booster boxes marked, and All one tap away, saying every type so it is not read again.
        self.assertTrue(self.tile(page, "booster_box").current)
        everything = self.tile(page, feed.ALL)
        self.assertFalse(everything.current)
        self.assertEqual(parse_qs(urlsplit(everything.url).query), {"q": ["Delta reign booster box"], "type": ["all"]})
        self.assertEqual(parse_qs(urlsplit(self.tile(page, "booster_box").url).query)["type"], ["all"])
        self.assertIn("browse.understood.type", REGISTRY)

    def test_a_price_limit_rip_set_stays_when_a_switch_is_flicked(self):
        """A live check (16 Dec 2026): "Unticking Great value dropped max=50 from the URL"."""
        page = self.search(q="Delta reign booster box", max="150", great="on")
        self.assertIn(("max", "150"), page.context["compact_keep"])
        self.assertContains(page, '<input type="hidden" name="max" value="150">', count=3)
        # A limit that is no number is not carried on.
        self.assertIn(("max", ""), self.search(q="Delta reign booster box", max="lots").context["compact_keep"])

    def test_all_shows_everything_again_and_stays_all(self):
        page = self.search(q="Delta reign booster box", type="all")
        self.assertEqual(self.names(page), sorted([BOX, BUNDLE_OF_IT]))
        self.assertNotContains(page, "Booster boxes only.")
        self.assertTrue(self.tile(page, feed.ALL).current)
        self.assertEqual(page.context["form"].value("type"), None)
        # A switch flicked on All keeps All: its form carries the choice on.
        self.assertIn(("type", "all"), page.context["compact_keep"])
        self.assertContains(page, '<input type="hidden" name="type" value="all">')
        flicked = self.search(q="Delta reign booster box", type="all", in_stock="on")
        self.assertEqual(self.names(flicked), sorted([BOX, BUNDLE_OF_IT]))
        # Clear filters keeps the words and All.
        self.assertEqual(parse_qs(urlsplit(page.context["clear_url"]).query),
                         {"q": ["Delta reign booster box"], "type": ["all"]})

    def test_a_type_chosen_by_hand_is_never_overridden(self):
        page = self.search(q="Delta reign booster box", type="elite_trainer_box")
        self.assertNotContains(page, "Booster boxes only.")
        self.assertEqual(page.context["form"].value("type"), "elite_trainer_box")

    def test_it_never_narrows_to_a_type_nothing_matching_is_filed_under(self):
        # "tin" is in the bundle's name, but no tin matches these words: the list is left whole.
        page = self.search(q="delta reign tin")
        self.assertEqual(self.names(page), [BUNDLE_OF_IT])
        self.assertNotContains(page, "only.")
        everything = self.tile(page, feed.ALL)
        self.assertNotIn("type", parse_qs(urlsplit(everything.url).query))

    def test_words_that_name_no_type_list_everything(self):
        page = self.search(q="delta reign")
        self.assertEqual(len(self.names(page)), 4)
        self.assertNotContains(page, "only.")
        self.assertNotIn("type", parse_qs(urlsplit(self.tile(page, feed.ALL).url).query))

    def test_a_games_own_page_is_left_as_it_is(self):
        page = self.client.get(self.game.get_absolute_url(), {"q": "booster box"})
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Booster boxes only.")

    def test_the_classic_look_unchooses_the_type_to_all_too(self):
        row = SiteLook.load()
        row.compact = False
        row.save()
        cache.clear()
        page = self.search(q="Delta reign booster box")
        self.assertEqual(self.names(page), [BOX])
        chip = next(chip for chip in page.context["quick"] if chip["active"])
        self.assertEqual(parse_qs(urlsplit(chip["url"]).query)["type"], ["all"])
