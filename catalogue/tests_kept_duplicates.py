"""Things to check opens from the duplicates as they were last found (checks.kept_duplicates), and a tap checks only
its own products (checks.duplicates(among)). The owner, 4 Dec 2026: "Things to check in admin is never loading". On a
copy of the site at live size, finding the duplicates again on every open was two thirds of the page's time."""

from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import checks
from .management.commands import merge_duplicates
from .models import CheckAnswer, Product, WorkerState
from .testing import make_game, make_listing, make_product, make_retailer, make_set

A = "Pitch Black Pokémon Center Elite Trainer Box (Exclusive)"
B = "Mega Evolution Pitch Black Pokemon Center Elite Trainer Box"


def shape(groups):
    return [(keep.pk, [(other.pk, other.certainty) for other in others]) for keep, others in groups]


class KeptDuplicatesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set = make_set(make_game())
        self.shop = make_retailer("Harbour Games", delivery_cost=Decimal("0"))
        self.a = make_product(self.set, name=A, slug="pb-a")
        self.b = make_product(self.set, name=B, slug="pb-b")
        make_listing(self.a, self.shop, price="80.00")
        self.client.force_login(get_user_model().objects.create_superuser("owner", "owner@example.com", "pw"))
        self.url = reverse("checks")

    def never_found(self):
        """The whole catalogue is not read for duplicates while this stands; a tap may still check its own products."""
        real = merge_duplicates.duplicate_pairs

        def pairs(products=None):
            if products is None:
                raise AssertionError("the whole catalogue was read for duplicates")
            return real(products)

        return mock.patch.object(merge_duplicates, "duplicate_pairs", pairs)

    def another_pair(self):
        return (make_product(self.set, name="Surging Sparks Pokémon Center Elite Trainer Box (Exclusive)", slug="ss-a"),
                make_product(self.set, name="Scarlet Violet Surging Sparks Pokemon Center Elite Trainer Box", slug="ss-b"))

    def test_what_is_found_is_kept_and_read_back_without_finding_again(self):
        found = checks.duplicates()
        self.assertEqual(len(found), 1)
        with self.never_found(), self.assertNumQueries(3):   # the products, kept apart, held apart
            kept, at = checks.kept_duplicates()
        self.assertEqual(shape(kept), shape(found))
        self.assertLess(timezone.now() - at, timedelta(minutes=1))
        # Each pair is its own copy of the product, as duplicates() gives, with its game and set read with it.
        keep, (other,) = kept[0]
        with self.assertNumQueries(0):
            self.assertEqual((keep.game.slug, other.product_set.slug), ("pokemon", self.set.slug))
        self.assertTrue(hasattr(other, "listing_total"))

    def test_the_page_opens_from_the_copy_and_says_when_it_was_found(self):
        first = self.client.get(self.url)                      # no copy yet: found now, as before, and kept
        self.assertContains(first, "Possible duplicates (1)")
        with self.never_found():
            page = self.client.get(self.url)
        self.assertContains(page, "Possible duplicates (1)")
        self.assertContains(page, "The site looks for duplicates every hour. Last looked")
        self.assertContains(page, 'value="Look for duplicates again now"')
        self.assertEqual(checks.duplicate_counts()["pairs"], 1)   # the dashboard's count is the page's

    def test_a_pair_merged_or_kept_apart_since_leaves_the_copy_at_once(self):
        c, d = self.another_pair()
        self.assertEqual(len(checks.duplicates()), 2)
        Product.objects.filter(pk=d.pk).update(is_active=False)                      # merged away since
        with self.never_found():
            (keep, (other,)), = checks.kept_duplicates()[0]
        self.assertEqual({keep.pk, other.pk}, {self.a.pk, self.b.pk})
        CheckAnswer.objects.create(kind=CheckAnswer.Kind.APART, what="Kept apart", why="You said so",
                                   product=keep, other=Product.objects.get(pk=other.pk))
        with self.never_found():
            self.assertEqual(checks.kept_duplicates()[0], [])
            self.assertContains(self.client.get(self.url), "Possible duplicates (0)")

    def test_a_duplicate_new_since_shows_after_look_again_or_the_next_hourly_find(self):
        self.client.get(self.url)
        self.another_pair()
        self.assertContains(self.client.get(self.url), "Possible duplicates (1)")   # the copy, until the next find
        page = self.client.post(self.url, {"action": "find_duplicates"}, follow=True)
        self.assertContains(page, "Looked again just now: 2 possible duplicate pairs.")
        self.assertContains(page, "Possible duplicates (2)")

    def test_an_old_copy_is_not_used(self):
        checks.duplicates()
        self.another_pair()
        later = timezone.now() + checks.DUPLICATES_OLD + timedelta(minutes=1)   # the hourly tidy has not run for two hours
        groups, at = checks.kept_duplicates(later)
        self.assertEqual((len(groups), at), (2, later))
        with self.never_found():
            self.assertEqual(len(checks.kept_duplicates()[0]), 2)

    def test_a_tap_checks_only_its_own_products(self):
        for n in range(6):
            make_product(self.set, name=f"Destined Rivals Booster Bundle {n}", slug=f"dr-{n}")
        (keep, (other,)), = checks.duplicates()
        seen = []
        real = merge_duplicates.duplicate_pairs

        def pairs(products=None):
            products = list(products) if products is not None else None
            seen.append(None if products is None else sorted(product.pk for product in products))
            return real(products)

        with mock.patch.object(merge_duplicates, "duplicate_pairs", pairs):
            self.assertEqual(shape(checks.duplicates(among=[keep.pk, other.pk])), [(keep.pk, [(other.pk, other.certainty)])])
            said = self.client.post(self.url, {"action": "apart", "keep": keep.pk, "other": other.pk}, follow=True)
        self.assertEqual(seen, [sorted([keep.pk, other.pk])] * 2)   # never the whole catalogue
        self.assertContains(said, "Possible duplicates (0)")
        self.assertTrue(CheckAnswer.objects.filter(kind=CheckAnswer.Kind.APART, product=keep, other=other.pk).exists())

    def test_merge_these_merges_the_group_as_shown_and_refuses_one_that_no_longer_stands(self):
        (keep, (other,)), = checks.duplicates()
        with self.never_found():
            stale = self.client.post(self.url, {"action": "merge", "keep": other.pk, "other": [keep.pk]}, follow=True)
        self.assertContains(stale, "That group has changed since the page loaded.")
        self.assertEqual(Product.objects.filter(is_active=True, pk__in=[keep.pk, other.pk]).count(), 2)
        with mock.patch.object(merge_duplicates, "shown_products", wraps=merge_duplicates.shown_products) as shown:
            done = self.client.post(self.url, {"action": "merge", "keep": keep.pk, "other": [other.pk]}, follow=True)
        self.assertContains(done, f"Merged into {keep.name}.")
        self.assertFalse(Product.objects.get(pk=other.pk).is_active)
        self.assertTrue(shown.called)
        with self.never_found():
            self.assertContains(self.client.get(self.url), "Possible duplicates (0)")   # gone from the copy at once

    def test_with_no_copy_and_the_reader_running_the_page_leaves_the_search_to_it(self):
        """After an update empties the cache, the first open does not read the whole catalogue while the owner waits:
        the reader finds the duplicates on its next turn, for the dashboard's counts."""
        WorkerState.objects.update_or_create(pk=1, defaults={"heartbeat_at": timezone.now()})
        with self.never_found():
            page = self.client.get(self.url)
        self.assertContains(page, "<h2>Possible duplicates</h2>", html=True)
        self.assertContains(page, "The site is looking for duplicates now, in the background. Open this page again "
                                  "in a minute or two.")
        self.assertIsNone(cache.get(checks.DUPLICATE_COUNTS_KEY))    # nothing counted as none
        # The reader's turn: the dashboard asks for the counts, which finds and keeps them.
        self.assertEqual(checks.duplicate_counts()["pairs"], 1)
        with self.never_found():
            page = self.client.get(self.url)
            self.assertEqual(checks.duplicate_counts()["pairs"], 1)  # and not again while the copy stands
        self.assertContains(page, "Possible duplicates (1)")

    def test_the_page_finds_them_itself_when_the_reader_never_does(self):
        WorkerState.objects.update_or_create(pk=1, defaults={"heartbeat_at": timezone.now()})
        now = timezone.now()
        self.assertEqual(checks.kept_duplicates(now, wait=True), (None, None))
        self.assertEqual(checks.kept_duplicates(now + timedelta(minutes=9), wait=True), (None, None))
        late = now + checks.DUPLICATES_WAIT + timedelta(seconds=1)
        WorkerState.objects.filter(pk=1).update(heartbeat_at=late)
        groups, at = checks.kept_duplicates(late, wait=True)
        self.assertEqual((len(groups), at), (1, late))
        # A reader that is not running is never waited for.
        cache.clear()
        WorkerState.objects.filter(pk=1).update(heartbeat_at=now - timedelta(hours=3))
        self.assertEqual(len(checks.kept_duplicates(now, wait=True)[0]), 1)

    def test_the_dashboards_count_is_found_again_when_the_copy_it_counted_has_gone(self):
        self.assertEqual(checks.duplicate_counts()["pairs"], 1)
        cache.delete(checks.DUPLICATES_KEY)
        self.another_pair()
        self.assertEqual(checks.duplicate_counts()["pairs"], 2)
        self.assertEqual(len(checks.kept_duplicates()[0]), 2)
