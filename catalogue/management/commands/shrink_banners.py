"""Make the banner pictures already uploaded the size they are drawn (catalogue/uploads.py banner).

The owner, 22 Dec 2026, of the games' logos: "they are loading slowly". A banner picture was kept as uploaded, up to
2 MB, and drawn at most 240 pixels wide. New uploads are made small when saved; this does the same once for the ones
uploaded before. The update runs it. A picture already small is left alone, so it is safe to run again, and the old
file stays where it is for any kept page that still names it.
"""

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand

from catalogue import uploads
from catalogue.models import Game, ProductSet


class Command(BaseCommand):
    help = "Make stored banner pictures the size they are drawn. Safe to run again."

    def handle(self, *args, **options):
        done = saved = 0
        for model in (Game, ProductSet):
            for row in model.objects.exclude(banner_picture=""):
                if uploads.banner_is_small(row.banner_picture, row.banner_width, row.banner_height):
                    continue
                try:
                    before = row.banner_picture.size
                    data = uploads.banner(uploads.read(row.banner_picture))
                except Exception as error:   # a missing or unreadable file is left as it is
                    self.stderr.write(f"{model.__name__} {row.slug}: left as it is ({error})")
                    continue
                row.banner_picture.save(uploads.webp_name(row.banner_picture.name), ContentFile(data), save=False)
                row.save(update_fields=["banner_picture", "banner_width", "banner_height"])
                done += 1
                saved += before - len(data)
        self.stdout.write(f"Banner pictures made smaller: {done}, saving {max(saved, 0) // 1024} KB.")
