"""The guides the update puts on the site (guides/data, load_guides). The owner, 22 Dec 2026: "Just add them on"."""

import re
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .management.commands.load_guides import FOLDER
from .models import Guide

SLUGS = {"pokemon-cards-at-rrp", "booster-box-etb-or-bundle", "pokemon-cards-for-kids"}


class LoadGuidesTests(TestCase):
    def run_it(self):
        out = StringIO()
        call_command("load_guides", stdout=out, stderr=out)
        return out.getvalue()

    def test_each_is_published_opens_and_is_on_the_guides_page(self):
        self.assertIn("3 guides added", self.run_it())
        self.assertEqual(set(Guide.objects.filter(is_published=True).values_list("slug", flat=True)), SLUGS)
        listed = self.client.get(reverse("web:guides")).content.decode()
        for guide in Guide.objects.all():
            page = self.client.get(guide.get_absolute_url())
            self.assertEqual(page.status_code, 200, guide.slug)
            self.assertContains(page, "Checked by RipRaptor")
            self.assertIn(guide.get_absolute_url(), listed)

    def test_running_it_again_leaves_the_owners_changes(self):
        self.run_it()
        Guide.objects.filter(slug="pokemon-cards-for-kids").update(title="Mine now", is_published=False)
        self.assertIn("0 guides added", self.run_it())
        kept = Guide.objects.get(slug="pokemon-cards-for-kids")
        self.assertEqual((kept.title, kept.is_published), ("Mine now", False))

    def test_one_deleted_in_admin_does_not_come_back(self):
        self.run_it()
        self.client.force_login(get_user_model().objects.create_superuser("owner", "o@example.com", "pw"))
        guide = Guide.objects.get(slug="pokemon-cards-at-rrp")
        self.client.post(reverse("admin:guides_guide_delete", args=[guide.pk]), {"post": "yes"})
        self.assertFalse(Guide.objects.filter(slug="pokemon-cards-at-rrp").exists())
        self.assertIn("0 guides added", self.run_it())

    def test_their_links_are_pages_of_this_site_or_their_sources(self):
        for path in FOLDER.glob("*.txt"):
            for address in re.findall(r"\]\(([^)]*)\)", path.read_text()):
                self.assertTrue(address.startswith("/"), address)

    def test_they_are_linked_from_the_pokemon_pages_and_from_each_other(self):
        # Search Console, 22 Dec 2026: "unknown to Google", with a link from the Guides page alone.
        from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

        self.run_it()
        for game, name in ((make_game(), "Surging Sparks"), (make_game("Lorcana", "lorcana"), "Azurite Sea")):
            box = make_product(make_set(game, name), name=f"{name} Booster Box", slug=f"{game.slug}-box", product_type="booster_box")
            make_listing(box, make_retailer(f"{game.name} Shop"), price="100.00")
        page = self.client.get("/games/pokemon/booster-boxes/").content.decode()
        for guide in Guide.objects.all():
            self.assertIn(f'<a href="{guide.get_absolute_url()}">', page)
            for other in Guide.objects.exclude(pk=guide.pk):
                self.assertContains(self.client.get(guide.get_absolute_url()), f'<a href="{other.get_absolute_url()}">')
        self.assertNotIn("/guides/pokemon-cards-for-kids/", self.client.get("/games/lorcana/booster-boxes/").content.decode())
