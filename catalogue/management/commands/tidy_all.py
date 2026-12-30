"""
Run every cleanup in the right order after an import or a code update.

    python manage.py tidy_all

tidy_listings (a shop item linked to the wrong product), tidy_catalogue
(products that no longer pass the rules, and names to mend), merge_duplicates
(one product under two names), then files products without a set under the set their name or
code names (catalogue/releases.py attach_sets) and puts the set codes in the names of products still without
one, for games no release source lists, under Announced sets to check (raise_name_candidates), sets each product's language from its name and set
(catalogue/languages.py), retypes products whose name plainly says another type (catalogue/types.py),
reads how many packs and cards a pack each product holds from the shops' descriptions (catalogue/contents.py),
forgets website shop pages
no sitemap has listed for 30 days, clears old import records, removed product addresses after a year and the
owner's old spreadsheets (catalogue/housekeeping.py) so the database stays small, deletes List your shop
enquiries past their keeping time (inbox/shops.py), and lets the autopilot answer the Things to
check rows the evidence settles (catalogue/autopilot.py), then counts the possible duplicates left for the
dashboard (catalogue/checks.py note_duplicate_counts). Run by start.bat, update_prices and the server's hourly import,
so a rule added in code is applied to data already in the database.

While an uploaded spreadsheet is part made (its runner was stopped part way, by a deploy say), the products
and the autopilot are left alone for the hour, and the runner is started to finish the file.

The server's hourly run is in three parts, the first two every three hours (PRODUCTS_EVERY). ``--part ready`` judges the
listings and changes nothing; ``--part products`` moves, merges and removes products, so it holds the import
lock and no shop read starts meanwhile; ``--part rest`` (pictures, scores, counts, the autopilot, the page lists) runs
after it with the lock free, beside the reads. Until 23 Dec 2026 the whole run held the lock, and the reader stood still
for 15 to 25 minutes of every hour: a round of every shop could not be done in the owner's three hours.

Each step's processor time is counted and the last run's figures kept (LAST_KEY) for the Server health page, so
an hour whose first minutes ran the processors hard can be put down to the step that did it. The owner, 28 Nov
2026: "here we are cpu sitting at 99 percent again"; his log showed the peaks in the first ten to twenty minutes of
each hour, when this runs, and nothing said which step.

It leaves the hour alone while an update is running (deploy/install.sh keeps UPDATE_MARK fresh): the update does much
of the same work itself, and on 9 Dec 2026 the two together held the server at 100% (the owner: "The site is fucked
please help").
"""

import signal
import time
from contextlib import nullcontext
from pathlib import Path

from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.utils import timezone

# The last real run's figures: {"at": when it ended (ISO), "seconds": how long it took, "cpu": its processor
# seconds, "steps": [[name, processor seconds], ...] in the order run}. Read by web/server_health.py.
LAST_KEY = "tidy:last-run:v1"
READY, PRODUCTS, REST = "ready", "products", "rest"
# The products part holds the import lock, about 20 minutes on the live server, and no shop is read meanwhile. Every hour
# that was a third of all the reading there is: on 24 Dec 2026 106 shops had waited over three hours. So it runs every
# three hours, and --part ready fails in the hours between (deploy/crontab: ready && products).
PRODUCTS_KEY = "tidy:products-done:v1"
PRODUCTS_EVERY = 3 * 3600
PRODUCTS_SLACK = 20 * 60     # it ends some minutes past the hour it began in
NOT_DUE = 75


# The mark an update keeps fresh every half minute while it runs (deploy/install.sh). One older than UPDATE_FRESH was
# left by an update killed outright, and is not waited for.
UPDATE_MARK = Path("/run/ripraptor-updating")
UPDATE_FRESH = 10 * 60


def updating(now=None):
    """Whether an update is running now: UPDATE_MARK is there and fresh."""
    try:
        age = (time.time() if now is None else now) - UPDATE_MARK.stat().st_mtime
    except OSError:
        return False
    return age < UPDATE_FRESH


def products_due(now=None):
    """Whether the products part last finished PRODUCTS_EVERY ago, or never did as far as the cache knows."""
    done = cache.get(PRODUCTS_KEY)
    return not isinstance(done, (int, float)) or (now or time.time()) - done >= PRODUCTS_EVERY - PRODUCTS_SLACK


def last_run():
    """The last real run's figures (LAST_KEY), or None when none is kept or what is kept is not one."""
    kept = cache.get(LAST_KEY)
    if not isinstance(kept, dict) or not isinstance(kept.get("steps"), list):
        return None
    return kept


class OutOfTime(BaseException):
    """Its time limit is up. Not an Exception, so no step's own care for errors takes it for one."""


class Command(BaseCommand):
    help = ("Run tidy_listings, merge_duplicates and tidy_catalogue in order, file products under their sets, "
            "then forget pages gone from shop sitemaps.")

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Report what each would do and change nothing.")
        parser.add_argument("--part", choices=[READY, PRODUCTS, REST], default="",
                            help="Only what can be worked out before shop reads wait (ready), only the steps that need "
                                 "them to wait (products), or only the others (rest).")

    def section(self, name):
        """Say that the step ``name`` starts, and count the processor time of the step before it."""
        self.close_section()
        self.stdout.write(f"== {name}")
        self.step = (name, time.process_time())

    def close_section(self):
        if getattr(self, "step", None) is not None:
            name, started = self.step
            self.steps.append([name, round(time.process_time() - started, 2)])
        self.step = None

    def handle(self, *args, dry_run=False, part="", **options):
        if not dry_run and updating():
            self.stdout.write("An update is running, so this hour's tidy is left for the next hour.")
            return
        if part == READY:
            if not dry_run and not products_due():
                self.stdout.write("The products were tidied within three hours: shop reads are not kept waiting.")
                raise SystemExit(NOT_DUE)
            if not dry_run and not self.spreadsheet_part_made():
                call_command("tidy_listings", judge_only=True, stdout=self.stdout)
            return
        self.steps, self.step = [], None
        began, cpu_began = time.monotonic(), time.process_time()
        stopped = ""
        if part and not dry_run:
            # Stopped at its time limit (timeout sends SIGTERM): the figures below are kept all the same, with the step
            # it was in. Until 23 Dec 2026 it ended without a word, hour after hour, before it had joined a duplicate.
            signal.signal(signal.SIGTERM, self.out_of_time)
        try:
            self.tidy(dry_run, part)
            if part != REST and not dry_run:
                cache.set(PRODUCTS_KEY, time.time(), PRODUCTS_EVERY * 2)
        except OutOfTime:
            stopped = self.step[0] if self.step else "the end"
            self.stdout.write(f"Stopped at its time limit, in {stopped}. The next hour goes on.")
            raise SystemExit(1) from None
        finally:
            self.close_section()
            if not dry_run:
                took = {"at": timezone.now().isoformat(), "seconds": round(time.monotonic() - began, 1),
                        "cpu": round(time.process_time() - cpu_began, 1), "steps": self.steps, "part": part, "stopped": stopped}
                if part != REST:
                    # How long shop reads waited: the whole run, or its products part.
                    took["locked"] = took["seconds"]
                else:
                    before = last_run()
                    if before and before.get("part") == PRODUCTS and self.this_hour(before):
                        took = {**took, "seconds": round(took["seconds"] + before["seconds"], 1),
                                "cpu": round(took["cpu"] + before["cpu"], 1), "steps": before["steps"] + self.steps,
                                "locked": before.get("locked"), "stopped": before.get("stopped") or stopped}
                try:
                    cache.set(LAST_KEY, took, 7 * 24 * 3600)
                except Exception:  # noqa: BLE001 - only a figure for a page
                    pass
                heaviest = sorted(self.steps, key=lambda step: -step[1])[:3]
                self.stdout.write(f"Tidy took {took['seconds']:.0f} s, {took['cpu']:.0f} s of processor time"
                                  + (": " + ", ".join(f"{name} {seconds:.0f} s" for name, seconds in heaviest)
                                     if heaviest else "") + ".")

    @staticmethod
    def out_of_time(*_signal):
        raise OutOfTime

    @staticmethod
    def this_hour(kept):
        """Whether the products part kept as the last run is this run's own, not one from hours ago."""
        from datetime import datetime, timedelta

        try:
            return timezone.now() - datetime.fromisoformat(kept["at"]) < timedelta(minutes=50)
        except (KeyError, TypeError, ValueError):
            return False

    def tidy(self, dry_run, part=""):
        tidying = not self.spreadsheet_part_made()
        if tidying and part != REST:
            self.tidy_products(dry_run)
        if part == PRODUCTS:
            return
        if not dry_run:
            # Counted here, never while the dashboard waits: duplicates() reads the whole catalogue. First of all, so an
            # hour stopped at its time limit has done it.
            from catalogue import checks

            self.section("possible duplicates")
            alike = checks.duplicates()
            counted = checks.note_duplicate_counts(alike)
            self.stdout.write(f"{counted['pairs']} possible duplicate pairs wait on Things to check.")
        if tidying:
            self.after_products(dry_run)
        from catalogue.importers import forget_pages

        self.section("shop pages")
        gone = forget_pages(dry_run=dry_run)
        self.stdout.write(f"{gone} shop pages {'would be forgotten' if dry_run else 'forgotten'}.")

        self.section("import records")
        if dry_run:
            self.stdout.write("Old import records would be cleared.")
        else:
            from catalogue.housekeeping import prune_runs

            cleared, deleted = prune_runs()
            self.stdout.write(f"{cleared} lists of unmatched products cleared, {deleted} old runs deleted.")

        self.section("removed product addresses")
        if dry_run:
            self.stdout.write("Removed product addresses older than a year would be forgotten.")
        else:
            from catalogue.housekeeping import prune_removed

            self.stdout.write(f"{prune_removed()} removed product addresses forgotten.")

        self.section("spreadsheets")
        if dry_run:
            self.stdout.write("Old spreadsheet files would be cleared.")
        else:
            from catalogue.housekeeping import prune_data_files

            workbooks, exports, uploads, imports = prune_data_files()
            self.stdout.write(f"{workbooks + uploads} old spreadsheet files cleared, {exports} downloads and "
                              f"{imports} uploads deleted.")

        self.section("shop enquiries")
        if dry_run:
            self.stdout.write("Shop enquiries past their keeping time would be deleted.")
        else:
            from inbox import corrections
            from inbox.shops import purge

            self.stdout.write(f"{purge()} old shop enquiries deleted, {corrections.purge()} old corrections' names, "
                              "emails and messages blanked.")

        # Scripts that ran our pages, found visitor by visitor (catalogue/automated.py), and the addresses of the
        # visitors who have left forgotten (catalogue/online.py). The background reader does today every few minutes.
        self.section("visits")
        if dry_run:
            self.stdout.write("Automated visitors and clicks would be marked, and gone visitors' addresses deleted.")
        else:
            from catalogue import automated, online

            done = automated.classify()
            self.stdout.write(f"{done['direct'] + done['flood']} automated visitors and {done['clicks']} clicks "
                              f"marked, {online.forget()} gone visitors' addresses deleted.")

        # Pictures a shop has deleted or renamed, taken off before a list shows them broken (catalogue/pictures.py).
        from django.conf import settings

        if settings.RIPRAPTOR_CHECK_PICTURES:
            from catalogue import pictures

            self.section("pictures")
            done = pictures.check(dry_run=dry_run, log=self.stdout.write if dry_run else None)
            self.stdout.write(f"{done['checked']} product pictures checked, {done['gone']} found gone and "
                              f"{'would be ' if dry_run else ''}taken off ({done['replaced']} given another shop's "
                              "picture).")

        # Each set's banner colours from its picture (catalogue/set_colours.py), read only when the picture changes. The
        # sets and their cover products come from the game pages' kept lists, so this costs a query or two an hour; a
        # shop's picture is asked for only where pictures are checked (never in the tests).
        from catalogue import set_colours
        from catalogue.models import Game, ProductSet
        from web import compact

        self.section("set colours")
        groups = compact.with_covers_all([compact.game_sets(game) for game in Game.objects.filter(is_active=True)])
        sets = ProductSet.objects.in_bulk([row["set"].pk for rows in groups for row in rows])
        rows = [(sets[row["set"].pk], row["cover"]) for rows in groups for row in rows if row["set"].pk in sets]
        done = set_colours.refresh(rows, fetch=set_colours.fetch if settings.RIPRAPTOR_CHECK_PICTURES else None,
                                   dry_run=dry_run)
        self.stdout.write(f"{done['read']} sets' pictures read for their banner colours, {done['coloured']} with "
                          f"colours of their own, {done['failed']} not answered, {done['cleared']} cleared.")

        # Counted here, never while the Insights page waits: a big shop's list runs to thousands of lines.
        from catalogue.insights import count_left_out

        self.section("look sealed, left out")
        self.stdout.write(f"{count_left_out()['count']} items shops sell look sealed but were left out.")

        from catalogue import autopilot

        if tidying and autopilot.enabled():
            self.section("autopilot")
            done = autopilot.run(dry_run=dry_run)
            for kind, what, why in done:
                self.stdout.write(f"{what}: {why}.")
            self.stdout.write(f"{len(done)} things to check {'would be answered' if dry_run else 'answered'}.")

        if not dry_run:
            # The product accuracy score (catalogue/accuracy.py), from the duplicates just found: today's row in Admin.
            from catalogue import accuracy

            self.section("product accuracy")
            day = accuracy.record(alike)
            self.stdout.write(f"Product accuracy {day.score or 0:.1f}%: {day.accurate} of {day.shown} products with a "
                              f"price now have nothing wrong found. Completeness {day.completeness or 0:.1f}%: "
                              f"{day.complete} have a barcode and a set.")
            # The Catalogue quality page's figures, worked out here so the page opens from them (web/quality.py).
            from web import quality

            self.section("catalogue quality")
            kept = quality.keep_for_tidy()
            self.stdout.write("Catalogue quality left as it is: worked out less than three hours ago." if kept is None
                              else f"Catalogue quality worked out for its page: {kept['duplicates']['pairs']} possible "
                                   "duplicate pairs.")
            # The tidying cleared the cached page lists; build them now rather than on a visitor's request.
            from web.warming import warm_quietly

            self.section("page lists")
            took = warm_quietly()
            self.stdout.write("The page lists could not be built; visitors build them." if took is None
                              else f"Page lists built in {took:.1f} s.")

    def spreadsheet_part_made(self):
        """True while an uploaded spreadsheet is part made or part undone (its runner was stopped part way).
        The products are then left as they are for this hour, since tidying them could remove or join what
        the rest of the file counts on, and its runner is started to finish it."""
        from catalogue import data_jobs

        waiting = data_jobs.part_made()
        if not waiting:
            return False
        data_jobs.wake_runner([(status, created_at, heartbeat_at) for _pk, status, created_at, heartbeat_at in waiting])
        uploads = ", ".join(str(pk) for pk, *_rest in waiting)
        self.stdout.write(f"== products left as they are: spreadsheet upload {uploads} is part made. Its runner is "
                          "started to finish it, and the next hour tidies them.")
        return True

    def tidy_products(self, dry_run):
        # learn_barcodes before the merge: two pages of one product that now share a barcode are paired the same hour.
        # sort_multiples after tidy_listings: a display of several under the single's title moves to its own product.
        # tidy_catalogue before the merge: a name it mends ("Shop ... UK Best Choice 2026") meets its duplicate the same
        # hour, where until 23 Dec 2026 the merge had already gone by and it waited for the next.
        for name in ("tidy_listings", "sort_multiples", "learn_barcodes", "tidy_catalogue", "merge_duplicates"):
            self.section(name)
            call_command(name, dry_run=dry_run, stdout=self.stdout)
        from django.db import transaction

        from catalogue.releases import attach_sets, raise_name_candidates
        from catalogue.models import Game

        # The owner's release schedule: each line whose day is close enough goes on the site by itself, its set and
        # products, before the sets are filed (catalogue/schedule.py bring_on).
        if not dry_run:
            from catalogue import drops, schedule

            self.section("release schedule")
            brought = schedule.bring_on()
            self.stdout.write(f"{brought['sets added']} sets and {brought['products added']} products put on the "
                              f"site from the release schedule; {brought['products found']} already there.")
            for problem in brought.get("problems", [])[:10]:
                self.stdout.write(f"  {problem}")
            # A product still to come is on pre-order until its day, whatever a shop calls it: reads write it so
            # (drops.unreleased_products), and this catches a listing written before its set had its day, without
            # waiting for that shop's next read. On the day, the next read finds it in stock.
            # A name put in title case somewhere reads "30Th Celebration": saved again, it reads "30th" (models
            # small_ordinals). Its address stays as it is.
            self.section("names")
            from catalogue.models import ORDINAL_CAPITALS, Product, ProductSet

            renamed = 0
            for model in (ProductSet, Product):
                for row in model.objects.filter(name__regex=r"[0-9](St|Nd|Rd|Th|ST|ND|RD|TH)([^A-Za-z]|$)"):
                    if ORDINAL_CAPITALS.search(row.name):
                        row.save(update_fields=["name"])
                        renamed += 1
            self.stdout.write(f"{renamed} names given small letters after a number (30th, not 30Th).")
            self.section("pre-orders until drop day")
            held = drops.hold_until_drop_day()
            self.stdout.write(f"{held} listings of products still to come moved from in stock to pre-order.")

        self.section("sets")
        filed = 0
        codes = []
        for game in Game.objects.all():
            # Not in one transaction: that took the database's one write lock while every name was read, longer on a busy
            # server than the 20 seconds anyone else waits for it. Each set's products are one write of their own.
            with transaction.atomic() if dry_run else nullcontext():
                filed += attach_sets(game)
                if dry_run:
                    transaction.set_rollback(True)
            # Codes in the names of products still with no set, for games no release source lists, wait under
            # Announced sets to check for Claude or the owner to name.
            codes += raise_name_candidates(game, dry_run=dry_run)
        self.stdout.write(f"{filed} products {'would be filed' if dry_run else 'filed'} under their sets.")
        if codes:
            self.stdout.write(f"{len(codes)} set codes from product names {'would wait' if dry_run else 'wait'} "
                              "under Announced sets to check.")

        from catalogue.signals import refresh_search_words

        self.section("search words")
        rebuilt = refresh_search_words(dry_run=dry_run)
        self.stdout.write(f"{rebuilt} games' search words {'would be rebuilt' if dry_run else 'rebuilt'}.")

        from catalogue.languages import refresh_languages

        self.section("languages")
        changed = refresh_languages(dry_run=dry_run)
        self.stdout.write(f"{changed} product languages {'would change' if dry_run else 'set'}.")

        from catalogue.types import refresh_types

        self.section("types")
        changed = refresh_types(dry_run=dry_run)
        self.stdout.write(f"{changed} product types {'would change' if dry_run else 'set'}.")

        from catalogue.contents import refresh_contents

        self.section("what is inside")
        changed = refresh_contents(dry_run=dry_run)
        self.stdout.write(f"{changed} products' packs and cards {'would change' if dry_run else 'set'} from shops' "
                          "descriptions.")

    def after_products(self, dry_run):
        """What reads the tidied products but moves none of them, so shop reads go on beside it."""
        if not dry_run:
            # The hour's sample of what UK shops have in stock (catalogue/stock_record.py), for the Fair-Price Index.
            from catalogue import stock_record

            self.section("stock record")
            made, changed = stock_record.sample()
            self.stdout.write(f"Stock noted for {made + changed} products ({made} new today).")
            from catalogue import price_index

            price_index.remember()   # the footer's link to the reports

            self.section("price checks")
            call_command("refresh_price_checks", stdout=self.stdout)
