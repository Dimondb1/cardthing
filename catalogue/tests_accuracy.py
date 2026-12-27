"""Product accuracy (catalogue/accuracy.py): the share of products shown with nothing wrong found. The owner, 8 Dec
2026: "Can we provide a product accuracy rating the higher the percentage the more accurate we are. The more duplicates
products and other messed up ... score it down". He chose what scores it down (possible duplicates, doubtful prices,
missing barcodes, sets and pictures) and that only Admin shows it. On 14 Dec 2026 he chose to count missing barcodes
and sets apart, as completeness: only a set code with no set still scores accuracy down."""

from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import accuracy
from .models import AccuracyDay, Listing, Product
from .testing import make_game, make_listing, make_product, make_retailer, make_set

PICTURE = "https://cdn.example/box.jpg"


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class AccuracyTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set = make_set(make_game())
        self.harbour, self.quay = make_retailer("Harbour Games"), make_retailer("Quay Cards")

        def product(name, priced=True, **more):
            more.setdefault("ean", "")
            more.setdefault("image_url", PICTURE)
            made = make_product(self.set, name=name, slug=name.lower().replace(" ", "-"), **more)
            if priced:
                make_listing(made, self.quay, price="10.00")   # a price to quote now: counted
            return made

        # Two with nothing wrong.
        self.good = product("Prismatic Evolutions Booster Box", ean="0196214105133")
        self.also_good = product("Prismatic Evolutions Booster Bundle", ean="0196214105140", product_type="bundle")
        # One of each fault.
        self.no_barcode = product("Prismatic Evolutions Mini Tin", product_type="tin")
        self.no_picture = product("Prismatic Evolutions Poster Collection", ean="0196214105157", image_url="",
                                  product_type="collection_box")
        self.no_set = Product.objects.create(game=self.set.game, name="Surprise Box", slug="surprise-box",
                                             ean="0196214105164", image_url=PICTURE, product_type="collection_box")
        make_listing(self.no_set, self.quay, price="10.00")
        self.doubtful = product("Prismatic Evolutions Elite Trainer Box", ean="0196214105171", priced=False)
        make_listing(self.doubtful, self.harbour, price="9.99", sanity=Listing.Sanity.DOUBTFUL)
        # Two faults at once count once in the score.
        self.twice = product("Prismatic Evolutions Binder Collection", image_url="", product_type="collection_box")
        # A set code in its name and no set: it says where it belongs, so it scores accuracy down.
        self.coded = Product.objects.create(game=self.set.game, name="Shiny Treasure ex SV4a Japanese Booster Box",
                                            slug="shiny-treasure", ean="4521329365521", image_url=PICTURE,
                                            product_type="booster_box")
        make_listing(self.coded, self.quay, price="10.00")
        self.hidden = product("Prismatic Evolutions Old Page", is_active=False)
        # Shown, but with no price to quote now (sold out everywhere): not counted. The owner, 8 Dec 2026, of
        # 10,130 such pages of 17,421 dragging the score.
        self.sold_out = product("Prismatic Evolutions Sold Out Tin", product_type="tin", priced=False)
        make_listing(self.sold_out, self.quay, price="12.00", availability=Listing.Availability.OUT_OF_STOCK)

    def pairs(self, *products):
        """checks.duplicates()'s shape: [(keep, [others])]."""
        return [(products[0], [SimpleNamespace(pk=other.pk) for other in products[1:]])]

    def test_each_product_counts_once_and_each_reason_says_how_many(self):
        found = accuracy.measure(groups=self.pairs(self.good, self.also_good))
        self.assertEqual(found["shown"], 8)   # neither the hidden page nor the sold-out tin is counted
        # Good and also good are a possible duplicate pair; the doubtful price, the two with no picture and the one
        # with a set code and no set score it down. The tin with no barcode and the box with no set do not.
        self.assertEqual(found["accurate"], 2)
        only = {key: found["counts"].pop(f"only_{key}") for key, *_rest in accuracy.REASONS}
        self.assertEqual(only, {"duplicates": 2, "doubtful": 1, "unfiled": 1, "no_picture": 2})
        self.assertEqual(found["counts"], {"duplicates": 2, "doubtful": 1, "unfiled": 1, "no_picture": 2,
                                           "no_barcode": 2, "no_set": 2})
        found = accuracy.measure(groups=[])
        self.assertEqual(found["accurate"], 4)
        self.assertEqual(found["accurate"] * 100 / found["shown"], 50)
        # Completeness: everything but the tin and binder with no barcode and the two with no set.
        self.assertEqual(found["complete"], 4)

    def test_todays_row_is_written_over_each_hour_and_the_change_is_against_yesterday(self):
        today = timezone.localdate()
        AccuracyDay.objects.create(date=today - timedelta(days=1), shown=8, accurate=1, complete=4, counts={})
        first = accuracy.record(groups=[])
        self.assertEqual((first.shown, first.accurate, first.complete), (8, 4, 4))
        # An hour later a duplicate pair is found: today's row is written over, not added to.
        accuracy.record(groups=self.pairs(self.good, self.also_good))
        self.assertEqual(AccuracyDay.objects.filter(date=today).count(), 1)
        found = accuracy.summary()
        self.assertEqual(found["day"].accurate, 2)
        self.assertAlmostEqual(found["change"], 100 / 8, places=3)
        self.assertEqual([row.date for row in found["days"]], [today - timedelta(days=1), today])
        drawn = accuracy.line(found["days"])
        self.assertEqual(drawn["points"].count(","), 2)
        self.assertEqual((drawn["low"], drawn["high"]), (10, 100))   # 2 below the lowest, 12.5%

    def test_the_days_before_the_split_measured_something_else_and_are_not_shown(self):
        AccuracyDay.objects.create(date=timezone.localdate() - timedelta(days=1), shown=8, accurate=1, counts={})
        self.assertIsNone(accuracy.summary())
        accuracy.record(groups=[])
        found = accuracy.summary()
        self.assertEqual(len(found["days"]), 1)
        self.assertIsNone(found["change"])

    def test_nothing_is_said_before_the_first_measure_and_one_day_has_no_line(self):
        self.assertIsNone(accuracy.summary())
        accuracy.record(groups=[])
        found = accuracy.summary()
        self.assertIsNone(found["change"])
        self.assertIsNone(accuracy.line(found["days"]))

    def test_the_hourly_tidy_measures_it(self):
        call_command("tidy_all", stdout=(out := StringIO()))
        self.assertIn("== product accuracy", out.getvalue())
        day = AccuracyDay.objects.get(date=timezone.localdate())
        # Every product shown with a price to quote now, after the tidy has done its work.
        priced = Product.objects.filter(is_active=True, listings__in=Listing.objects.buyable()).distinct().count()
        self.assertEqual(day.shown, priced)
        self.assertIn(f"Product accuracy {day.score:.1f}%: {day.accurate} of {day.shown} products with a price now", out.getvalue())
        # And it works out Catalogue quality's figures, for the page to open from (the owner, 9 Dec 2026: "Product
        # accuracy takes ages to load").
        from web import quality

        self.assertIn("== catalogue quality", out.getvalue())
        self.assertIsNotNone(cache.get(quality.KEPT_KEY))

    def test_once_measured_the_page_shows_the_latest_and_never_measures_while_it_waits(self):
        """The hourly tidy measures it. Opening the page only reads the latest, with when it was measured: just after
        midnight that is yesterday's last, until the tidy's next run. The owner, 9 Dec 2026: "Product accuracy takes
        ages to load"."""
        self.client.force_login(get_user_model().objects.create_superuser("boss", password="x"))
        late = timezone.localtime().replace(hour=23, minute=5) - timedelta(days=1)
        AccuracyDay.objects.create(date=late.date(), shown=7, accurate=1, complete=3, counts={}, measured_at=late)
        with mock.patch.object(accuracy, "measure", side_effect=AssertionError("measured while the page waits")):
            page = self.client.get(reverse("catalogue_quality")).content.decode()
        self.assertFalse(AccuracyDay.objects.filter(date=timezone.localdate()).exists())
        self.assertIn("<b>14.3%</b>", page)
        self.assertIn(f"measured each hour by the tidy-up (last {late:%-d %b} at 23:05)", page)

    def test_catalogue_quality_and_the_admin_home_show_it_and_what_scores_it_down(self):
        self.client.force_login(get_user_model().objects.create_superuser("boss", password="x"))
        # Before anything is measured (straight after an update): the Admin home says where to measure it now.
        home = self.client.get(reverse("admin:index")).content.decode()
        self.assertIn(f'<a href="{reverse("catalogue_quality")}#accuracy"><strong>Product accuracy: tap to measure it '
                      'now</strong></a>', home)
        # Opening Catalogue quality measures it when it has never been measured. The owner, 8 Dec 2026: "Can't find".
        self.client.get(reverse("catalogue_quality"))
        self.assertTrue(AccuracyDay.objects.filter(date=timezone.localdate()).exists())
        AccuracyDay.objects.create(date=timezone.localdate() - timedelta(days=1), shown=8, accurate=2, complete=4,
                                   counts={})
        page = self.client.get(reverse("catalogue_quality")).content.decode()
        section = page[page.index('<section id="accuracy">'):page.index("</section>", page.index('<section id="accuracy">'))]
        self.assertIn("<b>50.0%</b>", section)
        self.assertIn("4 of 8 products with a price now have nothing wrong found", section)
        self.assertIn('class="up">up 25.0 points since yesterday', section)
        # Completeness, apart: 4 of 8 have a barcode and a set.
        self.assertIn("<h3>Completeness</h3>", section)
        self.assertIn("4 of 8 have a barcode and a set", section)
        self.assertIn('<polyline points="', section)
        for label, url in (("No barcode", reverse("barcodes")), ("Its cheapest price is doubtful",
                                                                  reverse("checks") + "#doubtful-prices"),
                           ("In a possible duplicate pair", reverse("checks") + "#duplicates"),
                           ("Has a set code but no set", reverse("catalogue_quality") + "#filing"),
                           ("Filed under no set", reverse("catalogue_quality") + "#filing"),
                           ("No picture", reverse("catalogue_quality") + "#filing")):
            with self.subTest(label=label):
                self.assertIn(f'<a href="{url}">{label}</a>', section)
        self.assertNotIn("style=", section)
        # And first in the log to copy.
        log = self.client.get(reverse("catalogue_quality")).context["log"]
        self.assertIn("PRODUCT ACCURACY\nScore: 50.0% (4 of 8 products with a price now have nothing wrong found), up 25.0 points "
                      "since yesterday\n", log)
        self.assertIn("Completeness: 50.0% (4 of 8 have a barcode and a set). Not in the score:\n    No barcode: 2\n", log)
        self.assertLess(log.index("PRODUCT ACCURACY"), log.index("A REAL COMPARISON"))
        home = self.client.get(reverse("admin:index")).content.decode()
        self.assertIn(f'<a href="{reverse("catalogue_quality")}#accuracy"><strong>Product accuracy 50.0%</strong></a>',
                      home)
        self.assertIn("up 25.0 points since yesterday", home)
        self.assertIn("Completeness 50.0%", home)


class MovesTests(TestCase):
    def test_what_would_move_the_score_most_comes_first(self):
        day = AccuracyDay(shown=1000, accurate=767, counts={
            "duplicates": 200, "only_duplicates": 120, "unfiled": 150, "only_unfiled": 100, "doubtful": 9,
            "only_doubtful": 2, "no_picture": 4, "only_no_picture": 1})
        found = accuracy.moves(day)
        self.assertEqual([(row["label"], row["only"]) for row in found["rows"]][0], ("In a possible duplicate pair", 120))
        self.assertEqual((found["rows"][0]["points"], found["short"], found["target"]), (12, 183, 95))
        # A day kept before this was counted still shows.
        self.assertIsNone(accuracy.moves(AccuracyDay(shown=10, accurate=9, counts={"doubtful": 1}))["rows"][0]["only"])
