"""
Build the cached lists the home, Deals, drops and game pages read, so the next visitor does not wait for them.

    python manage.py warm_pages            # build every list again
    python manage.py warm_pages --due      # build only the lists cleared, missing or nearly expired (cron)
    python manage.py warm_pages --missing  # build only the lists not in the cache

Each list is replaced in place, so a visitor is served the old copy while the new one is built. The background
reader, tidy_all, import_prices and watch_stock already do this after they change prices (web/warming.py); cron
runs --due every five minutes for when the reader is not running. The installer runs it for the new version's own
cache folder before the site switches to it (ripraptor/caching.py).
It also builds the sitemaps' kept copies when due (web/sitemap_files.py), every half hour.
"""

from django.core.management.base import BaseCommand

from web.warming import missing as missing_keys
from web.warming import warm_pages


class Command(BaseCommand):
    help = "Build the cached page lists (home deals, Deals, Out now, Coming soon) now."

    def add_arguments(self, parser):
        which = parser.add_mutually_exclusive_group()
        which.add_argument("--due", action="store_true",
                           help="Build only the lists cleared, missing or nearly expired.")
        which.add_argument("--missing", action="store_true", help="Build only the lists missing from the cache.")

    def handle(self, *args, due=False, missing=False, **options):
        from guides import state as guides
        from web import look, partners, seasons

        guides.remember()   # the Guides link is read from the cache: put back within five minutes of a deploy
        seasons.remember()  # and the seasonal themes switch, the same way
        partners.remember()   # and the partners row on the home page
        look.remember()   # and the new home page switch (web.look)
        if missing:
            took = warm_pages(only=missing_keys())
        else:
            took = warm_pages(fresh=not due)
        # The sitemaps, kept as files and built again every half hour (web/sitemap_files.py).
        from web import sitemap_files

        built = sitemap_files.refresh(force=not due and not missing)
        if built is not None:
            took = {**took, "sitemaps": built}
        # The possible duplicates, when the hourly tidy has not found them lately: here, in a process of its own, so
        # neither the dashboard nor the reader ever stops to (catalogue/checks.py find_if_due).
        from catalogue import checks

        if due and checks.find_if_due():
            self.stdout.write("Possible duplicates found again for Things to check and the dashboard.")
        elif due:
            # And the Catalogue quality page's figures, the next time round: one long job a run, inside cron's limit.
            from web import quality

            if quality.keep_if_due():
                self.stdout.write("Catalogue quality worked out for its page.")
        # What has run out of the shared cache is deleted (ripraptor/filecache.py), at most every ten minutes, so no
        # write ever pays for a folder of entries nobody will read again.
        from django.core.cache import cache

        sweep = getattr(cache, "sweep_if_due", None)
        swept = sweep() if sweep is not None else None
        if swept is not None:
            self.stdout.write(f"Cache: {swept[0]} entries that had run out deleted, {swept[1]} kept.")
        for name, seconds in took.items():
            self.stdout.write(f"{name}: {seconds:.2f} s")
        self.stdout.write(f"{len(took)} page lists ready in {sum(took.values()):.1f} s.")
