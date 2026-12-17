"""A set's banner and tiles with its official logo (catalogue/set_logos.py, compact/set.html): the owner's brief of
17 Dec 2026, "Display the official expansion logo on the left without a surrounding square", with the game, name,
price a pack and day on the right, the owner's own picture first, and a product's photo where there is no logo."""

import io
import zipfile
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from catalogue import set_logos
from catalogue.models import Listing, LogoCandidate, ProductSet
from catalogue.testing import make_set
from catalogue.tests_set_logos import picture

from .tests_set_banner import BannerCase, png


class LogoBannerTests(BannerCase):
    def with_logo(self, product_set=None):
        product_set = product_set or self.reign
        set_logos.store(product_set, picture(), source="Pokémon press site")
        product_set.refresh_from_db()
        return product_set

    def test_a_logo_opens_the_banner_with_no_box_its_game_name_price_and_day(self):
        reign = self.with_logo()
        self.pokemon.banner_picture = png("pikachu.png", (120, 90))
        self.pokemon.save()
        head = self.head()
        self.assertIn("cx-sethead--logo", head)
        self.assertIn(f'<img class="cx-sethead__logo" src="{reign.logo.url}" alt="Mega Evolution—Delta Reign"', head)
        self.assertNotIn("cx-sethead__pic", head)   # no well round it
        self.assertIn('<p class="cx-sethead__game">Pokémon</p>', head)
        self.assertIn("a pack", head)
        self.assertIn("Released", head)
        # The game's picture is not shown beside the set's logo; the set's own banner picture still is.
        self.assertNotIn("cx-sethead__art", head)
        reign.banner_picture = png("reign-art.png", (120, 90))
        reign.save()
        self.assertIn("cx-sethead__art", self.head())

    def test_the_owners_picture_wins_and_no_artwork_keeps_the_products_photo(self):
        self.assertIn("cx-sethead__pic", self.head())          # nothing of its own: a product's photo in its well
        self.assertNotIn("cx-sethead--logo", self.head())
        reign = self.with_logo()
        reign.picture = png("own.png", (300, 200))
        reign.save()
        reign.refresh_from_db()
        self.assertIn(reign.picture.url, self.head())
        self.assertNotIn(reign.logo.url, self.head())

    def test_the_sets_tile_shows_its_logo(self):
        reign = self.with_logo()
        page = self.page(self.pokemon.get_absolute_url())
        tiles = page[page.index('<ul class="cx-sets">'):]
        self.assertIn(f'product-image--logo"><img src="{reign.logo.url}"', tiles)

    def test_a_set_still_to_come_shows_its_cheapest_pre_order_and_a_long_name_whole(self):
        name = "Mega Evolution Expansion With A Very Long Name That Must Wrap On A Phone"
        coming = make_set(self.pokemon, name=name, slug="very-long", code="VLN",
                          release_date=timezone.localdate() + timedelta(days=30))
        self.item(coming, f"{name} Elite Trainer Box", "elite_trainer_box", ["44.99", "39.99"],
                  availability=Listing.Availability.PREORDER)
        head = self.head(coming)
        self.assertIn(f">{name}</h1>", head)
        self.assertIn("Pre-order from £39.99", head)

    def test_a_logo_address_that_stops_working_keeps_the_last_good_logo_on_the_page(self):
        set_logos.ensure_sources()
        reign = self.with_logo()
        ProductSet.objects.filter(pk=reign.pk).update(
            logo_url="https://imgeucdn.gamespress.com/gone.png", logo_status=ProductSet.LogoStatus.WAITING)
        reign.refresh_from_db()

        def gone(url, etag="", modified=""):
            raise OSError("HTTP 404")

        self.assertEqual(set_logos.refresh(reign, fetch=gone), "failed")
        self.assertIn(reign.logo.url, self.head())


class LogoAdminTests(BannerCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(get_user_model().objects.create_superuser("owner", "owner@example.com", "pw"))

    def test_the_sets_admin_shows_its_logo_where_it_came_from_and_its_status(self):
        set_logos.store(self.reign, picture(), source="Pokémon press site")
        page = self.client.get(reverse("admin:catalogue_productset_change", args=[self.reign.pk])).content.decode()
        for words in ("Logo from Pokémon press site.", "Logo address", "Keep this logo", "Logo ready"):
            self.assertIn(words, page)
        listed = self.client.get(reverse("admin:catalogue_productset_changelist")).content.decode()
        self.assertIn("Logo</td>", listed)

    def test_a_logo_pack_is_uploaded_matched_and_the_rest_checked_and_used(self):
        page = self.client.get(reverse("admin:catalogue_logocandidate_changelist")).content.decode()
        self.assertIn("Upload a logo pack", page)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("Delta_Reign_Logo.png", picture())
            archive.writestr("Mystery_Logo.png", picture())
        buffer.seek(0)
        buffer.name = "logos.zip"
        response = self.client.post(reverse("admin:catalogue_logocandidate_upload"),
                                    {"game": self.pokemon.pk, "pack": buffer, "source": "Pokémon press site",
                                     "permission": "Press kit"}, follow=True)
        self.assertContains(response, "1 logos placed on their sets; 1 wait here for you to check")
        self.reign.refresh_from_db()
        self.assertTrue(self.reign.logo)
        candidate = LogoCandidate.objects.get()
        candidate.product_set = self.older
        candidate.save()
        self.client.post(reverse("admin:catalogue_logocandidate_changelist"),
                         {"action": "use", "_selected_action": [candidate.pk]}, follow=True)
        self.older.refresh_from_db()
        self.assertTrue(self.older.logo)
