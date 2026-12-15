"""Compare, on Things to check: two possible duplicates side by side (catalogue.checks.compare, web.views.checks_compare).
The owner, 15 Dec 2026: "can I click a compare button and it shows both images from each site the description and the
price so I can see if it's the same or not. Same merges, not the same sets them as separate listings", then "I want to
be able to rapidly sort these, so maybe an expand all button is needed too, think about speed"."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from catalogue import checks
from catalogue.models import Product
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

A = "Pitch Black Pokémon Center Elite Trainer Box (Exclusive)"
B = "Mega Evolution Pitch Black Pokemon Center Elite Trainer Box"


class CompareTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set = make_set(make_game())
        self.harbour = make_retailer("Harbour Games", delivery_cost=Decimal("0"))
        self.kestrel = make_retailer("Kestrel Collectables", delivery_cost=Decimal("0"))
        self.a = make_product(self.set, name=A, slug="pb-a", image_url="https://pictures.example/a.jpg", ean="0196214112345")
        self.b = make_product(self.set, name=B, slug="pb-b", image_url="https://pictures.example/b.jpg")
        make_listing(self.a, self.harbour, price="80.00", title="Pitch Black PC ETB",
                     description="Nine booster packs,   a promo card\nand sleeves. " + "More words. " * 40)
        make_listing(self.b, self.kestrel, price="129.99", title="Mega Evolution Pitch Black Pokemon Center ETB",
                     description="Eleven booster packs and two promo cards.")
        self.client.force_login(get_user_model().objects.create_superuser("owner", "owner@example.com", "pw"))
        self.url = reverse("checks_compare")
        self.pair = f"{self.a.pk}:{self.b.pk}"

    def test_both_products_are_gathered_with_their_pictures_shops_descriptions_and_prices(self):
        with self.assertNumQueries(2):
            [found] = checks.compare([(self.a.pk, self.b.pk)])
        kept, other = found["sides"]
        self.assertEqual(found["key"], self.pair)
        self.assertEqual((kept["image"], other["image"]), ("https://pictures.example/a.jpg", "https://pictures.example/b.jpg"))
        self.assertEqual((kept["price"], kept["sellers"]), (Decimal("80.00"), 1))
        [row] = kept["shops"]
        self.assertEqual((row["shop"], row["title"], row["price"]), ("Harbour Games", "Pitch Black PC ETB", Decimal("80.00")))
        # The start of the shop's own description, on one line.
        self.assertTrue(row["words"].startswith("Nine booster packs, a promo card and sleeves. More words."))
        self.assertTrue(row["words"].endswith("..."))
        self.assertLessEqual(len(row["words"]), checks.COMPARE_WORDS + 3)
        self.assertEqual(other["shops"][0]["words"], "Eleven booster packs and two promo cards.")
        self.assertIn(("Barcode", "0196214112345"), kept["facts"])
        self.assertIn(("Barcode", "None"), other["facts"])
        # What differs, for a glance: the prices are far apart; the set, type and language are the same; one barcode
        # is not known, so barcodes are not weighed.
        self.assertEqual(found["differs"], ["Prices far apart: £80.00 and £129.99."])
        self.assertEqual(found["same"], ["set", "type", "language"])

    def test_two_queries_however_many_pairs_and_a_pair_with_a_product_gone_is_left_out(self):
        more = [(make_product(self.set, name=f"Box {n} one", slug=f"one-{n}").pk,
                 make_product(self.set, name=f"Box {n} two", slug=f"two-{n}").pk) for n in range(5)]
        with self.assertNumQueries(2):
            found = checks.compare([(self.a.pk, self.b.pk), *more, (self.a.pk, 999999)])
        self.assertEqual(len(found), 6)
        self.assertIsNone(found[1]["sides"][0]["price"])
        self.assertEqual(len(checks.compare([(self.a.pk, self.b.pk)] * 40)), checks.COMPARE_MOST)

    def test_what_differs_is_said(self):
        other_set = make_set(self.set.game, name="Other Set", slug="other-set")
        Product.objects.filter(pk=self.b.pk).update(product_set=other_set, language="ja", ean="4521329400000",
                                                    product_type=Product.Type.BOOSTER_BOX)
        [found] = checks.compare([(self.a.pk, self.b.pk)])
        self.assertEqual(found["differs"][:4], [
            f"Different set: {self.set.name} and Other Set.",
            "Different type: Elite Trainer Box and Booster box.",
            "Different language: English and Japanese.",
            "Different barcode: 0196214112345 and 4521329400000.",
        ])

    def test_each_pair_on_things_to_check_has_compare_and_the_page_has_compare_all(self):
        page = self.client.get(reverse("checks"))
        self.assertContains(page, "Possible duplicates (1)")
        self.assertContains(page, f'<details class="cmp" data-pair="{self.pair}">')
        self.assertContains(page, "<summary>Compare</summary>", html=True)
        # Without JavaScript Compare holds a link to the same comparison as a page.
        self.assertContains(page, f'<a href="{self.url}?pair={self.pair}">Open the comparison</a>', html=True)
        # Compare all needs the script, so it stays hidden until the script shows it.
        self.assertContains(page, 'data-compare-all aria-pressed="false" hidden>Compare all</button>')
        self.assertContains(page, f'data-compare="{self.url}"')
        self.assertContains(page, '<input type="submit" value="Same: merge them">', html=True)
        self.assertContains(page, '<input type="submit" value="Not the same">', html=True)

    def test_the_page_asks_for_panels_by_pair_several_at_once(self):
        response = self.client.get(self.url, {"pair": [self.pair, f"{self.a.pk}:999999", "nonsense"]},
                                   headers={"X-Checks-Tap": "1"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        panels = response.json()
        self.assertEqual(list(panels), [self.pair])
        panel = panels[self.pair]
        self.assertIn('src="https://pictures.example/a.jpg"', panel)
        self.assertIn('src="https://pictures.example/b.jpg"', panel)
        self.assertIn('loading="lazy"', panel)
        self.assertIn("From &pound;80.00", panel)
        self.assertIn("From &pound;129.99", panel)
        self.assertIn("Harbour Games: &pound;80.00", panel)
        self.assertIn("Pitch Black PC ETB", panel)
        self.assertIn("Eleven booster packs and two promo cards.", panel)
        self.assertIn("Prices far apart: £80.00 and £129.99.", panel)
        self.assertLess(panel.index("pb-a"), panel.index("pb-b"))        # the kept product first
        self.assertNotIn("<form", panel)                                  # the pair's own buttons sit under the panel

    def test_opened_as_a_page_it_has_same_and_not_the_same_and_they_work(self):
        page = self.client.get(self.url, {"pair": self.pair})
        self.assertContains(page, "Compare possible duplicates")
        self.assertContains(page, 'src="https://pictures.example/a.jpg"')
        self.assertContains(page, '<input type="submit" value="Same: merge them">', html=True)
        self.assertContains(page, f'<input type="hidden" name="pick" value="{self.pair}">', html=True)
        self.assertContains(page, '<input type="submit" value="Not the same">', html=True)
        self.assertContains(page, f'<form method="post" action="{reverse("checks")}">')
        self.assertContains(self.client.get(self.url, {"pair": f"{self.a.pk}:999999"}), "cannot be compared")
        # Not the same: they stay two products and are not suggested together again.
        self.client.post(reverse("checks"), {"action": "apart", "keep": self.a.pk, "other": self.b.pk})
        self.assertEqual(Product.objects.filter(is_active=True, pk__in=[self.a.pk, self.b.pk]).count(), 2)
        self.assertEqual(checks.duplicates(), [])

    def test_same_merges_the_pair(self):
        checks.duplicates()   # the pair as the page found it
        self.client.post(reverse("checks"), {"action": "ticked", "do": "merge", "pick": self.pair})
        kept = Product.objects.filter(is_active=True, pk__in=[self.a.pk, self.b.pk])
        self.assertEqual(kept.count(), 1)
        self.assertEqual(kept.get().listings.count(), 2)                  # both shops' prices on the one page

    def test_only_the_owners_staff_can_compare(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url, {"pair": self.pair}).status_code, 302)
        editor = get_user_model().objects.create_user("editor", password="pw", is_staff=True)
        from guides.apps import EDITORS

        editor.groups.add(Group.objects.get_or_create(name=EDITORS)[0])
        self.client.force_login(editor)
        self.assertEqual(self.client.get(self.url, {"pair": self.pair}).status_code, 403)
