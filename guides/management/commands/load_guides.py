"""Put the guides written for the owner (guides/data/*.txt, in the Import a guide format) on the site, once each.

The owner, 22 Dec 2026, of three guides answering searches from his list: "Just add them on". A guide already at the
address, live or a draft, is the owner's and is left exactly as it is, and one he deleted in Admin stays deleted, so
running this again changes nothing. One that breaks a guide rule is left out and said. Run by every update."""

from pathlib import Path

from django.contrib.admin.models import DELETION, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand

from guides import importer
from guides.models import Guide

FOLDER = Path(__file__).resolve().parents[2] / "data"


class Command(BaseCommand):
    help = "Publish the guides in guides/data that are not on the site yet. Never changes a guide that is."

    def handle(self, *args, **options):
        deleted = set(LogEntry.objects.filter(action_flag=DELETION, content_type=ContentType.objects.get_for_model(Guide))
                      .values_list("object_repr", flat=True))
        added = 0
        for path in sorted(FOLDER.glob("*.txt")):
            checked = importer.check(importer.lines_from_upload(path.name, path.read_bytes()))
            fields = checked.read.fields
            if Guide.objects.filter(slug=fields.get("slug", "")).exists() or fields.get("title") in deleted:
                continue
            if not checked.can_save:
                self.stderr.write(f"{path.name}: not added, it breaks a guide rule.")
                continue
            guide = importer.save(checked, publish=True)
            added += 1
            self.stdout.write(f"Guide {'published' if guide.is_published else 'saved as a draft'}: {guide.title}")
        self.stdout.write(f"{added} guides added.")
