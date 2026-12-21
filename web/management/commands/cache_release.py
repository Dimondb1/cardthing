"""
Which update's cache entries the site uses (ripraptor/caching.py), for the update itself (deploy/install.sh).

    python manage.py cache_release              # say which release is in use
    python manage.py cache_release use NAME     # every process started from now uses NAME's entries
    python manage.py cache_release prune        # delete every other release's entries

An update builds its lists and pages under a name of its own before the site is restarted
(RIPRAPTOR_CACHE_RELEASE=NAME manage.py warm_pages), then switches to it and prunes: the old version answers from
its own entries until the moment it stops, and the new one starts with every list and page already built.
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from ripraptor import caching


class Command(BaseCommand):
    help = "Say, switch or prune the release whose cache entries the site uses."

    def add_arguments(self, parser):
        parser.add_argument("action", nargs="?", choices=("use", "prune"), help="Leave out to say which is in use.")
        parser.add_argument("name", nargs="?", help="With use: the release's name (letters, digits, . _ -).")

    def handle(self, *args, action=None, name=None, **options):
        folder = settings.RIPRAPTOR_CACHE_DIR
        if action == "use":
            try:
                caching.use_release(folder, name)
            except ValueError as exc:
                raise CommandError(str(exc))
            except OSError as exc:
                raise CommandError(f"Could not name the release in {folder}: {exc}")
            self.stdout.write(f"Cache release in use from now: {name}")
            return
        # The release named in the folder, whatever this process itself was started with.
        current = caching.release({}, folder)
        if action == "prune":
            folders, entries = caching.prune_releases(folder, current)
            if not current:
                self.stdout.write("No release is named, so nothing was deleted.")
            else:
                self.stdout.write(f"Cache: {folders} old release folders and {entries} entries from before releases "
                                  f"deleted. In use: {current}")
            return
        self.stdout.write(f"Cache release in use: {current or 'none (the cache folder itself)'}")
