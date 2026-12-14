"""Missing sets (catalogue/missing_sets.py, web/missing_sets.py): the sets the site lacks for its Asian products, named
from what shops call them, for the owner to check and add. The owner, 14 Dec 2026: "why dont we get this number
down?", then chose to add the missing sets from the codes and names shops use, seeing the list first."""

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from . import missing_sets
from .models import Product, ProductSet
from .testing import make_game, make_listing, make_retailer, make_set


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class MissingSetsTests(TestCase):
    def setUp(self):
        self.game = make_game()
        self.english = make_set(self.game, name="Paldean Fates", slug="paldean-fates", code="PAF")
        self.shop = make_retailer("Quay Cards")

    def product(self, name, priced=True, product_set=None):
        made = Product.objects.create(game=self.game, name=name, slug=name.lower().replace(" ", "-")[:120],
                                      product_set=product_set, product_type="booster_box")
        if priced:
            make_listing(made, self.shop, price="10.00")
        return made

    def test_asian_products_with_a_code_and_no_set_are_grouped_with_a_name_from_the_shops(self):
        box = self.product("Shiny Treasure ex SV4a Japanese Booster Box")
        pack = self.product("Shiny Treasure ex High Class SV4a Japanese Booster Pack", priced=False)
        korean = self.product("Wild Force SV5K Korean Booster Box")
        self.product("Paldean Fates Booster Box", product_set=self.english)    # filed
        self.product("Surging Sparks SV8 Booster Box")                          # English: not this list's
        self.product("Japanese Booster Box Surprise")                           # no code
        found = {group.shown_code: group for group in missing_sets.missing()}
        self.assertEqual(set(found), {"SV4a", "SV5K"})
        japanese = found["SV4a"]
        self.assertEqual(japanese.name, "Shiny Treasure ex (Japanese)")
        self.assertEqual({pk for pk, _name, _priced in japanese.products}, {box.pk, pack.pk})
        self.assertEqual(japanese.priced, 1)
        self.assertEqual(japanese.would_file, 2)
        self.assertTrue(japanese.can_add)
        self.assertEqual(found["SV5K"].name, "Wild Force (Korean)")
        self.assertEqual([pk for pk, _name, _priced in found["SV5K"].products], [korean.pk])

    def test_adding_a_set_files_its_products_at_once(self):
        box = self.product("Shiny Treasure ex SV4a Japanese Booster Box")
        [group] = missing_sets.missing()
        made, filed = missing_sets.add(group, group.name)
        self.assertEqual((made.name, made.code, made.slug), ("Shiny Treasure ex (Japanese)", "SV4a",
                                                             "shiny-treasure-ex-japanese"))
        self.assertEqual(filed, 1)
        box.refresh_from_db()
        self.assertEqual(box.product_set, made)
        self.assertEqual(missing_sets.missing(), [])

    def test_a_name_that_does_not_say_its_language_is_refused(self):
        self.product("Shiny Treasure ex SV4a Japanese Booster Box")
        [group] = missing_sets.missing()
        with self.assertRaisesMessage(ValueError, "must say it is Japanese"):
            missing_sets.add(group, "Shiny Box")
        self.assertFalse(ProductSet.objects.filter(name="Shiny Box").exists())

    def test_a_set_of_that_name_with_no_code_is_given_the_code(self):
        known = make_set(self.game, name="Shiny Treasure ex (Japanese)", slug="shiny-treasure-ex-japanese", code="")
        box = self.product("Shiny Treasure ex SV4a Japanese Booster Box")
        group = missing_sets.Missing(self.game, "ja", "sv4a", shown_code="SV4a", products=[(box.pk, box.name, True)],
                                     name=known.name, would_file=1, existing=known)
        self.assertTrue(group.can_add)
        missing_sets.add(group, group.name)
        known.refresh_from_db()
        box.refresh_from_db()
        self.assertEqual(known.code, "SV4a")
        self.assertEqual(box.product_set, known)
        # One with another code is left as it is.
        known.code = "SV4"
        known.save()
        with self.assertRaisesMessage(ValueError, "is on the site already, with the code SV4"):
            missing_sets.add(group, group.name)

    def test_the_page_lists_them_and_adds_only_what_is_ticked(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", password="x"))
        self.product("Shiny Treasure ex SV4a Japanese Booster Box")
        korean = self.product("Wild Force SV5K Korean Booster Box")
        page = self.client.get(reverse("missing_sets"))
        self.assertContains(page, 'value="Shiny Treasure ex (Japanese)"')
        self.assertContains(page, "2 sets to add, filing 2 products.")
        self.assertNotContains(page, "style=")
        response = self.client.post(reverse("missing_sets"), {
            "add": ["pokemon|ja|sv4a"], "name-pokemon|ja|sv4a": "Shiny Treasure ex (Japanese)"}, follow=True)
        self.assertContains(response, "Shiny Treasure ex (Japanese) (SV4a): 1 product filed.")
        self.assertTrue(ProductSet.objects.filter(code="SV4a").exists())
        korean.refresh_from_db()
        self.assertIsNone(korean.product_set)

    def test_editors_and_visitors_cannot_open_it(self):
        response = self.client.get(reverse("missing_sets"))
        self.assertEqual(response.status_code, 302)


class OfferedNameTests(TestCase):
    def test_the_commonest_name_shops_use_wins_and_the_rest_are_shown(self):
        name, others = missing_sets.offered_name(
            ["Scarlet & Violet 151 (sv2a) Japanese Booster Box", "151 SV2a Japanese Booster Pack",
             "151 SV2a Japanese Booster Box"], "sv2a", "ja")
        self.assertEqual(name, "151 (Japanese)")
        self.assertEqual(others, ["Scarlet & Violet 151"])

    def test_the_edition_letter_after_a_chinese_code_goes(self):
        name, _others = missing_sets.offered_name(["Stellar Crystal csv9 C Simplified Chinese Slim Booster Box"],
                                                  "csv9", "zh-hans")
        self.assertEqual(name, "Stellar Crystal (Simplified Chinese)")
