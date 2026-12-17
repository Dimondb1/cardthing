"""The owner's release schedule (catalogue/schedule.py, web/schedule_admin.py): a file of drops kept as a calendar,
told to the release radar by its own rules, and put on the site by itself 60 days before its day. Every name and day
here is made up for the tests."""

from datetime import date, datetime, timedelta, timezone as dt_timezone

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import heat, releases, schedule
from .models import Product, ProductSet, Release, ScheduledRelease
from .testing import make_game, make_listing, make_retailer, make_set

HEAD = ("game,set_name,set_code,release_type,language,region_basis,release_date,prerelease_start,prerelease_end,"
        "date_status,source_name,source_url,source_checked,public_visibility,notes\n")
NOW = datetime(2026, 12, 16, 9, 0, tzinfo=dt_timezone.utc)
TODAY = date(2026, 12, 16)


def sheet(*lines):
    return HEAD + "\n".join(lines) + "\n"


class ScheduleCase(TestCase):
    def setUp(self):
        self.pokemon = make_game()
        self.pirates = make_game("One Piece", slug="one-piece", search_aliases="")
        self.magic = make_game("Magic: The Gathering", slug="magic-the-gathering", search_aliases="mtg")

    def load(self, *lines, now=NOW):
        return schedule.load_text(sheet(*lines), now)

    def line(self, name):
        return ScheduledRelease.objects.get(name=name)


class ReadTests(ScheduleCase):
    def test_a_file_is_read_line_by_line_with_what_is_wrong_named(self):
        lines, problems = schedule.read(sheet(
            "One Piece,Harbour Raid,ST-90,starter deck,English,UK,2026-12-18,,,reported,Distributor,,2026-12-16,admin only,RRP reported",
            "Pokemon,Glass Tide,,main set,English,UK,06/02/2027,23/01/2027,2027-01-31,official,,https://example.com/a,,public,",
            "Pokemon,Second Wave,,main set,English,UK,next spring,,,TBA quarter,,not a link,,admin only,Q2 2027",
            ",,,,,,,,,,,,,,",
            "Pokemon,,,main set,,,,,,,,,,,",
        ))
        self.assertEqual([line["name"] for line in lines], ["Harbour Raid", "Glass Tide", "Second Wave"])
        raid, tide, wave = lines
        self.assertEqual((raid["code"], raid["release_date"], raid["date_status"], raid["visibility"]),
                         ("ST-90", date(2026, 12, 18), "reported", "admin"))
        self.assertEqual((tide["release_date"], tide["prerelease_start"], tide["prerelease_end"], tide["visibility"],
                          tide["source_url"]),
                         (date(2027, 2, 6), date(2027, 1, 23), date(2027, 1, 31), "public", "https://example.com/a"))
        self.assertEqual((wave["release_date"], wave["date_status"], wave["source_url"]), (None, "tba_quarter", ""))
        self.assertEqual(len(problems), 3)
        self.assertIn('Line 4 (Second Wave): release_date "next spring" is not a day', problems[0])
        self.assertIn("Line 4 (Second Wave): source_url is not a web address", problems[1])
        self.assertIn("Line 6 has no set_name", problems[2])

    def test_a_file_that_is_no_schedule_is_refused_whole(self):
        for text in ("", "name,when\nGlass Tide,2027-02-06\n", HEAD):
            with self.assertRaises(schedule.NotASchedule):
                schedule.load_text(text, NOW)
        self.assertFalse(ScheduledRelease.objects.exists())

    def test_the_game_is_found_as_people_write_it(self):
        games = [self.pokemon, self.pirates, self.magic]
        self.assertEqual(schedule.game_for("Pokemon", games), self.pokemon)
        self.assertEqual(schedule.game_for("Magic", games), self.magic)
        self.assertEqual(schedule.game_for("one piece", games), self.pirates)
        self.assertIsNone(schedule.game_for("Gundam", games))


class LoadTests(ScheduleCase):
    def test_a_schedule_grows_and_changes_and_loses_nothing(self):
        counts, problems = self.load(
            "One Piece,Harbour Raid,ST-90,starter deck,English,UK,2026-12-18,,,reported,,,,admin only,",
            "Gundam,Iron Dawn,GD90,main set,English,UK,2027-01-29,,,reported,,,,admin only,",
        )
        self.assertEqual((counts["added"], counts["left out"]), (1, 1))
        self.assertIn('"Gundam" is not a game on the site', problems[0])
        # The next file moves the day, adds a line and leaves the first file's other lines out: nothing goes.
        counts, _problems = self.load(
            "One Piece,Harbour Raid (new name),ST 90,starter deck,English,UK,2026-12-19,,,official,,,,admin only,",
            "Pokemon,Glass Tide,,main set,English,UK,2027-02-06,,,reported,,,,admin only,",
        )
        self.assertEqual((counts["added"], counts["changed"]), (1, 1))
        raid = ScheduledRelease.objects.get(game=self.pirates)
        self.assertEqual((raid.name, raid.release_date, raid.date_status), ("Harbour Raid (new name)", date(2026, 12, 19), "official"))
        self.assertEqual(ScheduledRelease.objects.count(), 2)
        counts, _problems = self.load("Pokemon,Glass Tide,,main set,English,UK,2027-02-06,,,reported,,,,admin only,")
        self.assertEqual(counts["the same"], 1)

    def test_a_file_makes_a_line_public_and_never_admin_only_again(self):
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-02-06,,,official,,,,public,")
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-02-06,,,official,,,,admin only,")
        self.assertEqual(self.line("Glass Tide").visibility, "public")

    def test_a_japanese_set_is_its_own_line_beside_the_english_one(self):
        self.load("Pokemon,Glass Tide,GT1,main set,English,UK,2027-02-06,,,reported,,,,admin only,",
                  "Pokemon,Glass Tide,GT1,main set,Japanese,Japan,2026-12-20,,,reported,,,,admin only,")
        self.assertEqual(sorted(ScheduledRelease.objects.values_list("key", flat=True)), ["gt1", "gt1:japanese"])

    def test_the_command_loads_a_file_from_disk(self):
        import tempfile
        from io import StringIO
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "schedule.csv"
            path.write_text(sheet("Pokemon,Glass Tide,,main set,English,UK,2027-02-06,,,reported,,,,admin only,"),
                            encoding="utf-8")
            out = StringIO()
            call_command("load_release_schedule", str(path), stdout=out)
        self.assertIn("added: 1", out.getvalue())
        self.assertTrue(ScheduledRelease.objects.filter(name="Glass Tide").exists())


class RadarTests(ScheduleCase):
    """What reaches the site: a line's set goes on by itself VISIBLE_DAYS before its day (bring_on), and the radar
    hears of every English set line as one more source."""

    def test_an_admin_only_line_goes_on_by_itself_inside_its_window_and_not_before(self):
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-04-06,,,official,,,,admin only,Verify first")
        note = Release.objects.get(source=schedule.SOURCE)
        self.assertEqual((note.name, note.status, note.official, note.precision, note.release_date),
                         ("Glass Tide", Release.Status.PENDING, False, "day", date(2027, 4, 6)))
        self.assertFalse(ProductSet.objects.filter(name="Glass Tide").exists())   # 111 days off: not yet
        later = datetime(2027, 2, 5, 9, 0, tzinfo=dt_timezone.utc)                  # 60 days before
        schedule.bring_on(now=later)
        self.assertEqual(ProductSet.objects.get(name="Glass Tide").release_date, date(2027, 4, 6))
        # It is on Things to check under a name the owner can read.
        from .checks import name_sources

        self.assertEqual(name_sources([note])[0].source_label, "your release schedule")

    def test_a_public_line_adds_its_set_and_day_and_files_its_products(self):
        loose = Product.objects.create(game=self.pokemon, name="Glass Tide Booster Box", slug="glass-tide-booster-box",
                                       product_type="booster_box")
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-02-06,,,official,,,,public,")
        made = ProductSet.objects.get(name="Glass Tide")
        self.assertEqual((made.release_date, made.release_date_source), (date(2027, 2, 6), "owner_schedule"))
        loose.refresh_from_db()
        self.assertEqual(loose.product_set, made)
        self.assertEqual(Release.objects.get(source=schedule.SOURCE).status, Release.Status.ACCEPTED)
        # No public page says where the day came from: the schedule is nobody's publisher.
        from web.views import date_source_label

        self.assertEqual(date_source_label(made), "")

    def test_the_owners_tap_keeps_a_line_off_and_lets_it_on(self):
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-02-06,,,reported,,,,hidden,")
        row = self.line("Glass Tide")
        self.assertFalse(ProductSet.objects.exists())
        schedule.set_visibility(row, ScheduledRelease.Visibility.ADMIN, now=NOW)
        made = ProductSet.objects.get(name="Glass Tide")
        self.assertEqual(made.release_date, date(2027, 2, 6))
        schedule.set_visibility(row, ScheduledRelease.Visibility.HIDDEN, now=NOW)
        made.refresh_from_db()
        self.assertEqual(made.release_date, date(2027, 2, 6))   # what is on the site stays until the set is changed

    def test_a_schedule_never_changes_the_owners_day_or_a_publishers(self):
        hand = make_set(self.pokemon, name="Glass Tide", slug="glass-tide", code="", release_date=date(2027, 2, 13),
                        release_date_source=releases.OWNER)
        official = make_set(self.magic, name="Sunken Vale", slug="sunken-vale", code="", release_date=date(2027, 2, 5),
                            release_date_source="scryfall_sets")
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-02-06,,,official,,,,public,",
                  "Magic,Sunken Vale,,main set,English,UK,2027-02-12,,,reported,,,,public,")
        hand.refresh_from_db()
        official.refresh_from_db()
        self.assertEqual((hand.release_date, official.release_date), (date(2027, 2, 13), date(2027, 2, 5)))
        self.assertEqual(ProductSet.objects.count(), 2)   # found, never added twice

    def test_a_second_source_giving_the_same_day_publishes_an_admin_only_line(self):
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-02-06,,,reported,,,,admin only,")
        other = releases.BY_NAME["tcgdex_sets"]
        releases.accept(other, [releases.ReleaseSignal("pokemon", "Glass Tide", "", date(2027, 2, 6), releases.DAY)], now=NOW)
        made = ProductSet.objects.get(name="Glass Tide")
        self.assertEqual(made.release_date, date(2027, 2, 6))

    def test_only_an_english_set_is_told_to_the_radar(self):
        self.load(
            "Pokemon,Glass Parade,,main set,Japanese,Japan,2027-02-19,,,reported,,,,public,Japanese only",
            "Pokemon,Winter Gift Box,,collection,English,UK,2027-01-15,,,reported,,,,public,",
            "Pokemon,Glass Tide prerelease,,prerelease event,English,UK,,2027-01-23,2027-01-31,official,,,,public,",
        )
        self.assertFalse(Release.objects.filter(source=schedule.SOURCE).exists())
        self.assertFalse(ProductSet.objects.exists())
        self.assertEqual([schedule.kind_of(row) for row in ScheduledRelease.objects.order_by("name")],
                         ["set", "event", "product"])

    def test_a_month_is_kept_as_a_month_and_never_written_as_a_day(self):
        self.load("One Piece,Tamer Box,PB-90,special set,English,UK,,,,TBA month,,,,public,\"Feb 2027, day TBA\"")
        note = Release.objects.get(source=schedule.SOURCE)
        self.assertEqual((note.precision, note.release_date), ("month", date(2027, 2, 1)))
        self.assertIsNone(ProductSet.objects.get(code="PB-90").release_date)

    def test_a_line_taken_off_takes_its_waiting_note_and_leaves_a_set(self):
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-02-06,,,reported,,,,admin only,",
                  "Pokemon,Stone Tide,,main set,English,UK,2027-02-10,,,reported,,,,public,")
        schedule.remove(self.line("Glass Tide"))
        schedule.remove(self.line("Stone Tide"))
        self.assertFalse(ScheduledRelease.objects.exists())
        self.assertEqual(list(Release.objects.filter(source=schedule.SOURCE).values_list("name", flat=True)), ["Stone Tide"])
        self.assertTrue(ProductSet.objects.filter(name="Stone Tide").exists())

    def test_a_set_the_owner_dismissed_stays_dismissed_at_the_next_upload(self):
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-04-06,,,reported,,,,admin only,")
        Release.objects.filter(source=schedule.SOURCE).update(status=Release.Status.DISMISSED)
        # Inside its window now, and public: still never on the site.
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-02-07,,,official,,,,public,")
        self.assertEqual(Release.objects.get(source=schedule.SOURCE).status, Release.Status.DISMISSED)
        self.assertFalse(ProductSet.objects.exists())


class ReadyTests(ScheduleCase):
    def setUp(self):
        super().setUp()
        self.shop = make_retailer("Harbour Games")

    def product(self, name, game=None, **extra):
        return Product.objects.create(game=game or self.pokemon, name=name, slug=name.lower().replace(" ", "-"),
                                      product_type="booster_box", **extra)

    def test_products_near_a_scheduled_day_are_checked_like_a_drops_though_no_day_is_public(self):
        # "so we ensure the shop is ready to sync": the line is admin only, its set is not on the site, and the
        # products shops already list for it are stepped up all the same.
        box = self.product("Glass Tide Booster Box")
        far = self.product("Stone Tide Booster Box")
        deck = self.product("Harbour Raid Starter Deck ST-90", game=self.pirates)
        for product in (box, far, deck):
            for shop in (self.shop, make_retailer(f"Shop for {product.pk}")):
                make_listing(product, shop)
        Product.objects.update(created_at=NOW - timedelta(days=60))
        soon, later = TODAY + timedelta(days=heat.DROP_BEFORE), TODAY + timedelta(days=heat.DROP_BEFORE + 1)
        self.load(f"Pokemon,Glass Tide,,main set,English,UK,{soon},,,reported,,,,admin only,",
                  f"Pokemon,Stone Tide,,main set,English,UK,{later},,,reported,,,,admin only,",
                  f"One Piece,Harbour Raid,ST-90,starter deck,English,UK,{TODAY + timedelta(days=2)},,,reported,,,,admin only,")
        self.assertEqual(schedule.due_products(TODAY), {box.pk, deck.pk})
        scores = heat.heat_scores(NOW)
        self.assertGreaterEqual(scores[box.pk], heat.HOT)
        self.assertGreaterEqual(scores[deck.pk], heat.HOT)
        self.assertNotIn(far.pk, scores)
        # A pre-release starts the window early, and it closes DROP_AFTER days after the last day.
        self.load(f"Pokemon,Stone Tide,,main set,English,UK,{later},{TODAY + timedelta(days=3)},,reported,,,,admin only,")
        self.assertIn(far.pk, schedule.due_products(TODAY))
        self.assertNotIn(box.pk, schedule.due_products(soon + timedelta(days=heat.DROP_AFTER + 1)))

    def test_each_line_says_plainly_whether_the_shop_is_ready(self):
        box = self.product("Glass Tide Booster Box")
        make_listing(box, self.shop, availability="preorder")
        self.product("Stone Tide Booster Box")
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-02-06,,,reported,,,,admin only,",
                  "Pokemon,Stone Tide,,main set,English,UK,2027-03-06,,,reported,,,,admin only,",
                  "Pokemon,River Tide,,main set,English,UK,2027-04-06,,,reported,,,,public,",
                  "Pokemon,Lake Tide,,main set,English,UK,2027-02-01,,,reported,,,,public,",
                  "Pokemon,Far Tide,,main set,English,UK,,,,TBA quarter,,,,admin only,Q2 2027")
        rows = {row.name: row for row in schedule.describe(list(ScheduledRelease.objects.select_related("game")), TODAY)}
        # Inside its window: the set went on by itself, and the shop's product that names it went under it.
        self.assertEqual((rows["Glass Tide"].ready, rows["Glass Tide"].state),
                         ("ready", "Ready: 1 product on the site, on sale at 1 shop."))
        self.assertEqual(rows["Glass Tide"].radar, "The site shows 6 Feb 2027.")
        self.assertEqual((rows["Stone Tide"].ready, rows["Stone Tide"].state),
                         ("waiting", "1 product on the site, and no shop has it on sale yet."))
        # Public, but 111 days off: it waits like any other line, its set not on the site sooner.
        self.assertEqual(rows["River Tide"].radar, "The set goes on the site by itself on 5 Feb 2027, 60 days before "
                                                   "its day, with the products the file lists.")
        self.assertEqual(rows["Far Tide"].radar, "No day yet: the set goes on the site 60 days before its day, once the "
                                                 "file gives one.")
        self.assertEqual((rows["Lake Tide"].ready, rows["Lake Tide"].state),
                         ("waiting", "The set is on the site. No shop lists a product of it yet."))
        self.assertEqual(rows["Lake Tide"].radar, "The site shows 1 Feb 2027.")
        self.assertEqual((rows["Far Tide"].ready, rows["Far Tide"].window), ("nothing", None))
        self.assertEqual(rows["Glass Tide"].window, (date(2027, 2, 6) - timedelta(days=heat.DROP_BEFORE),
                                                     date(2027, 2, 6) + timedelta(days=heat.DROP_AFTER)))

    def test_the_calendar_comes_back_out_as_the_same_kind_of_file(self):
        self.load("Pokemon,Glass Tide,,main set,English,UK,2027-02-06,2027-01-23,,official,Publisher,https://example.com/a,2026-12-16,public,=1+1",
                  "One Piece,Tamer Box,PB-90,special set,English,UK,,,,TBA month,,,,admin only,\"Feb 2027, day TBA\"")
        text = schedule.export()
        self.assertTrue(text.startswith(HEAD))
        self.assertIn("'=1+1", text)   # a cell a spreadsheet would run as a sum is written as words
        ScheduledRelease.objects.all().delete()
        Release.objects.all().delete()
        counts, problems = schedule.load_text(text, NOW)
        self.assertEqual((counts["added"], problems), (2, []))
        tide = self.line("Glass Tide")
        self.assertEqual((tide.release_date, tide.prerelease_start, tide.date_status, tide.visibility, tide.source_name),
                         (date(2027, 2, 6), date(2027, 1, 23), "official", "public", "Publisher"))
        self.assertEqual(self.line("Tamer Box").date_status, "tba_month")


class PageTests(ScheduleCase):
    URL = "release_schedule"

    def setUp(self):
        super().setUp()
        self.client.force_login(get_user_model().objects.create_superuser("boss", password="x"))

    def send(self, text, name="schedule.csv"):
        return self.client.post(reverse(self.URL), {"action": "upload", "file": SimpleUploadedFile(name, text.encode())},
                                follow=True)

    def test_the_page_is_for_staff_only(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse(self.URL)).status_code, 302)
        user = get_user_model().objects.create_user("visitor", password="x")
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse(self.URL)).status_code, 302)

    def test_an_upload_fills_the_calendar_and_says_what_it_did(self):
        page = self.client.get(reverse(self.URL))
        self.assertContains(page, "The schedule is empty.")
        self.assertEqual(page["Cache-Control"], "private, no-store")
        soon = timezone.localdate() + timedelta(days=2)
        page = self.send(sheet(
            f"One Piece,Harbour Raid,ST-90,starter deck,English,UK,{soon},,,reported,Distributor,,,admin only,RRP reported",
            "Pokemon,Glass Tide,,main set,English,UK,2099-02-06,,,official,,,,public,",
            "Gundam,Iron Dawn,GD90,main set,English,UK,2099-01-29,,,reported,,,,admin only,",
            "Pokemon,Far Tide,,main set,English,UK,,,,TBA quarter,,,,admin only,Q2 2099",
        ))
        self.assertContains(page, "Schedule read: 3 added, 1 left out.")
        # The starter deck two days off goes on at once: its set, dated, and the deck itself. Glass Tide, public but
        # in 2099, waits for its window.
        self.assertContains(page, "On the site: 1 set added to the site, 1 release day written, 1 product added.")
        self.assertContains(page, "&quot;Gundam&quot; is not a game on the site")
        self.assertContains(page, "3 lines on the schedule: 0 ready.")
        self.assertFalse(ProductSet.objects.filter(name="Glass Tide").exists())
        self.assertTrue(Product.objects.filter(name="Harbour Raid Starter Deck", product_set__name="Harbour Raid").exists())
        html = page.content.decode()
        self.assertLess(html.index("Next two weeks (1)"), html.index("Later (1)"))
        self.assertLess(html.index("Later (1)"), html.index("No day yet (1)"))
        self.assertIn("Stock checks are stepped up now", html)
        self.assertIn("Harbour Raid (ST-90)", html)
        self.assertIn("Distributor · RRP reported", html)

    def test_a_file_that_is_not_a_schedule_changes_nothing(self):
        self.assertContains(self.send("name,when\nGlass Tide,2027-02-06\n"), "Nothing was changed.")
        self.assertContains(self.client.post(reverse(self.URL), {"action": "upload", "file": SimpleUploadedFile(
            "schedule.csv", b"\xff\xfe\x00\x01" * 8)}, follow=True), "That file is not text.")
        self.assertContains(self.client.post(reverse(self.URL), {"action": "upload"}, follow=True),
                            "Choose the schedule file first")
        self.assertFalse(ScheduledRelease.objects.exists())

    def test_a_line_is_kept_off_let_on_and_taken_off(self):
        soon = timezone.localdate() + timedelta(days=20)
        self.send(sheet(f"Pokemon,Glass Tide,,main set,English,UK,{soon},,,reported,,,,hidden,"))
        row = self.line("Glass Tide")
        self.assertEqual(row.visibility, ScheduledRelease.Visibility.HIDDEN)
        self.assertFalse(ProductSet.objects.filter(name="Glass Tide").exists())
        page = self.client.post(reverse(self.URL), {"action": "show", "pk": row.pk}, follow=True)
        self.assertContains(page, "Glass Tide is on the site.")
        self.assertEqual(ProductSet.objects.get(name="Glass Tide").release_date, soon)
        self.assertContains(page, f"The site shows {soon:%-d %b %Y}.")
        page = self.client.post(reverse(self.URL), {"action": "hide", "pk": row.pk}, follow=True)
        self.assertContains(page, "Glass Tide is kept off the site.")
        page = self.client.post(reverse(self.URL), {"action": "remove", "pk": row.pk}, follow=True)
        self.assertContains(page, "Glass Tide was taken off the schedule.")
        self.assertContains(self.client.post(reverse(self.URL), {"action": "remove", "pk": row.pk}, follow=True),
                            "That line is no longer on the schedule.")

    def test_the_schedule_downloads_to_be_added_to(self):
        self.send(sheet("Pokemon,Glass Tide,,main set,English,UK,2099-02-06,,,reported,,,,admin only,"))
        response = self.client.get(reverse(self.URL) + "?download=1")
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("ripraptor-release-schedule.csv", response["Content-Disposition"])
        self.assertIn("Pokémon,Glass Tide,,main set,English,UK,2099-02-06", response.content.decode())

    def test_admin_home_and_things_to_check_lead_to_it(self):
        self.assertContains(self.client.get(reverse("admin:index")), reverse(self.URL))
        self.assertContains(self.client.get(reverse("checks")), reverse(self.URL))

    def test_a_line_added_by_hand_in_admin_is_told_to_the_radar(self):
        response = self.client.post(reverse("admin:catalogue_scheduledrelease_add"), {
            "game": self.pokemon.pk, "name": "Glass Tide", "code": "", "release_type": "main set", "language": "English",
            "region": "UK", "release_date": "2099-02-06", "date_status": "reported", "visibility": "admin",
            "source_name": "", "source_url": "", "notes": "", "prerelease_start": "", "prerelease_end": "",
            "source_checked": "",
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.line("Glass Tide").key, "glass-tide")
        self.assertTrue(Release.objects.filter(source=schedule.SOURCE, name="Glass Tide").exists())


PRODUCT_HEAD = HEAD.rstrip("\n") + ",product_name,barcode_ean_upc,barcode_status,image_url,image_page_url,image_status\n"
BOX_EAN, ETB_EAN = "4006381333931", "9780201379624"   # valid check digits, made-up products


def product_sheet(*lines):
    return PRODUCT_HEAD + "\n".join(lines) + "\n"


class AutomaticTests(ScheduleCase):
    """The owner, 17 Dec 2026: "I add the release schedule then the set gets added with the products all by itself.
    Should be in a dropping soon state where it still lists the products and then when drop day happens it changes
    to live ... Sets should only be visible 60 days in advance to allow for Google to find the new urls"."""

    LINE = "Pokemon,Mega Tide Glass Fists,,main set,English,UK,{day},,,official,,,,admin only,"

    def rows(self, day="2027-02-06"):
        line = self.LINE.format(day=day)
        return (
            f"{line},Booster Box 36 packs,{BOX_EAN},UK EAN verify,https://img.example/box.jpg,,og:image verify",
            f"{line},Elite Trainer Box,{ETB_EAN},UK EAN conflict: another code listed,https://img.example/etb.jpg,,"
            "shared article image, replace before publish",
        )

    def load_products(self, *lines, now=NOW):
        return schedule.load_text(product_sheet(*lines), now)

    def test_a_lines_rows_are_one_line_with_its_products(self):
        lines, problems = schedule.read(product_sheet(
            *self.rows(), "Pokemon,Valentine Box,,collection,English,UK,2027-01-15,,,reported,,,,admin only,,,,,,,"))
        self.assertEqual(problems, [])
        self.assertEqual([line["name"] for line in lines], ["Mega Tide Glass Fists", "Valentine Box"])
        tide, valentine = lines
        self.assertEqual([product["name"] for product in tide["products"]], ["Booster Box 36 packs", "Elite Trainer Box"])
        self.assertEqual(tide["products"][0]["barcode"], BOX_EAN)
        self.assertEqual(valentine["products"], [])
        self.assertEqual(schedule.barcode_of(" 0 196214 163744 "), "0196214163744")

    def test_inside_its_window_the_set_and_its_products_go_on_dropping_soon(self):
        counts, problems = self.load_products(*self.rows())
        self.assertEqual(problems, [])
        tide = ProductSet.objects.get(name="Mega Tide Glass Fists")
        self.assertEqual((tide.release_date, tide.release_date_source), (date(2027, 2, 6), schedule.SOURCE))
        box = Product.objects.get(name="Mega Tide Glass Fists Booster Box 36 packs")
        etb = Product.objects.get(name="Mega Tide Glass Fists Elite Trainer Box")
        self.assertEqual((box.product_set, box.product_type, etb.product_type), (tide, "booster_box", "elite_trainer_box"))
        # The file's sure barcode and picture are used; a barcode it says conflicts and a picture it says to replace
        # are not.
        self.assertEqual((box.ean, box.image_url), (BOX_EAN, "https://img.example/box.jpg"))
        self.assertEqual((etb.ean, etb.image_url), ("", ""))
        self.assertEqual(counts["on the site: products added"], 2)
        # Dropping soon until the day; then like any other.
        self.assertEqual(box.drops_on(TODAY), date(2027, 2, 6))
        self.assertIsNone(box.drops_on(date(2027, 2, 6)))
        # A second upload makes nothing twice.
        self.load_products(*self.rows())
        self.assertEqual(Product.objects.count(), 2)
        self.assertEqual(ProductSet.objects.count(), 1)

    def test_before_its_window_nothing_shows_and_the_hour_brings_it_on(self):
        self.load_products(*self.rows(day="2027-04-06"))
        self.assertFalse(ProductSet.objects.exists())
        self.assertFalse(Product.objects.exists())
        schedule.bring_on(now=datetime(2027, 2, 4, 9, 0, tzinfo=dt_timezone.utc))   # 61 days before
        self.assertFalse(Product.objects.exists())
        schedule.bring_on(now=datetime(2027, 2, 5, 9, 0, tzinfo=dt_timezone.utc))   # 60 days before
        self.assertEqual(Product.objects.filter(product_set__name="Mega Tide Glass Fists").count(), 2)

    def test_a_product_shops_list_already_is_used_and_moved_from_a_broader_set(self):
        series = make_set(self.pokemon, name="Mega Tide", slug="mega-tide", release_date=date(2025, 9, 26))
        listed = Product.objects.create(game=self.pokemon, product_set=series, name="Mega Tide Glass Fists Elite Trainer Box",
                                        slug="mega-tide-glass-fists-etb", product_type="elite_trainer_box")
        make_listing(listed, make_retailer("Harbour Games"), availability="preorder")
        self.load_products(*self.rows())
        listed.refresh_from_db()
        self.assertEqual(listed.product_set.name, "Mega Tide Glass Fists")
        self.assertEqual(Product.objects.filter(product_type="elite_trainer_box").count(), 1)
        series.refresh_from_db()
        self.assertEqual(series.release_date, date(2025, 9, 26))   # the series is not taken for the new set

    def test_a_set_the_site_has_under_a_shorter_name_is_not_added_twice(self):
        fists = make_set(self.pokemon, name="Glass Fists", slug="glass-fists", release_date=None)
        self.load_products(*self.rows())
        self.assertEqual(ProductSet.objects.count(), 1)
        fists.refresh_from_db()
        self.assertEqual(fists.release_date, date(2027, 2, 6))
        self.assertEqual(Product.objects.filter(product_set=fists).count(), 2)

    def test_a_collection_line_is_one_product_of_its_own_name(self):
        self.load_products("Pokemon,Valentine Box,,collection,English,UK,2027-01-15,,,reported,,,,admin only,,,,,,,",
                           "Pokemon,Ember Path,,premium collection,English,UK,2027-01-20,,,reported,,,,admin only,,,,,,,")
        valentine = Product.objects.get(name="Valentine Box")
        self.assertEqual((valentine.product_set, valentine.release_date, valentine.product_type),
                         (None, date(2027, 1, 15), "collection_box"))
        self.assertTrue(Product.objects.filter(name="Ember Path Premium Collection").exists())

    def test_a_stand_in_name_waits_for_the_real_one(self):
        # The owner, 17 Dec 2026: lines like "Universes Beyond unnamed Aug 2027" stay off the site until they have a
        # real name, so no page goes up at an address that would change.
        self.load_products(
            "Pokemon,Mega Tide unnamed Feb 2027,,main set,English,UK,2027-02-06,,,official,,,,public,,"
            "Booster Box 36 packs,,,,,",
            "Pokemon,Spring Collection TBA,,collection,English,UK,2027-01-15,,,reported,,,,admin only,,,,,,,")
        self.assertFalse(ProductSet.objects.exists())
        self.assertFalse(Product.objects.exists())
        self.assertFalse(Release.objects.filter(source=schedule.SOURCE).exists())   # nor told to the radar
        rows = {row.name: row for row in schedule.describe(list(ScheduledRelease.objects.select_related("game")), TODAY)}
        self.assertIn("stand-in name", rows["Mega Tide unnamed Feb 2027"].radar)
        self.assertIn("stand-in name", rows["Spring Collection TBA"].radar)
        # Named in the next file, it goes on.
        self.load_products(*self.rows())
        self.assertTrue(ProductSet.objects.filter(name="Mega Tide Glass Fists").exists())
        # Words that only look like one are names.
        self.assertEqual([name for name in ("Tbaal Rising", "Untamed Wilds", "Set TBC", "To Be Named")
                          if schedule.STAND_IN_NAME.search(name)], ["Set TBC", "To Be Named"])

    def test_a_product_the_site_cannot_tell_is_named_not_made(self):
        line = self.LINE.format(day="2027-02-06")
        _counts, problems = self.load_products(f"{line},Mystery Item,,,,,")
        self.assertFalse(Product.objects.exists())
        self.assertIn('"Mystery Item" was not recognised as a sealed product', problems[-1])
        self.assertIn("not recognised", schedule.ScheduledProduct.objects.get().problem)

    def test_dropping_soon_pages_until_the_day_then_live(self):
        self.load_products(*self.rows())
        box = Product.objects.get(product_type="booster_box")
        with self.settings(RIPRAPTOR_PAGE_CACHE_SECONDS=0):
            page = self.client.get(box.get_absolute_url()).content.decode()
            self.assertIn("Dropping soon: out 6 February 2027.", page)
            self.assertNotIn("Sold out at the shops we check", page)
            self.assertNotIn("In stock instead", page)
            listed = self.client.get(box.product_set.get_absolute_url()).content.decode()
            self.assertIn("Dropping soon", listed)
            ProductSet.objects.filter(pk=box.product_set_id).update(release_date=timezone.localdate())
            page = self.client.get(box.get_absolute_url()).content.decode()
            self.assertNotIn("Dropping soon", page)


class UntilTheDayTests(TestCase):
    """The owner, 17 Dec 2026: new sets sit with the others in the lists of sets, "just with a coming soon on them",
    and "all the products should be detected as pre-order only" until their day."""

    def setUp(self):
        from django.core.cache import cache

        from .models import SiteLook
        from .testing import make_product

        # In the look the live site is in (web/look.py).
        cache.clear()
        look = SiteLook.load()
        look.compact = True
        look.save()
        self.today = timezone.localdate()
        self.game = make_game()
        self.soon = make_set(self.game, name="Glass Tide", slug="glass-tide", code="GLT",
                             release_date=self.today + timedelta(days=30))
        self.out = make_set(self.game, name="Old Tide", slug="old-tide", code="OLT",
                            release_date=self.today - timedelta(days=30))
        self.shop = make_retailer("Tide Shop", source_type="shopify", source_url="https://tide.example")
        self.box = make_product(self.soon, name="Glass Tide Booster Box", product_type="booster_box", ean=BOX_EAN)
        self.old = make_product(self.out, name="Old Tide Elite Trainer Box", ean=ETB_EAN)

    def offers(self):
        from decimal import Decimal

        from .importers import Offer

        return [Offer(title="Glass Tide Booster Box", url="https://tide.example/products/glass", price=Decimal("120"),
                      ean=BOX_EAN),
                Offer(title="Old Tide Elite Trainer Box", url="https://tide.example/products/old", price=Decimal("45"),
                      ean=ETB_EAN)]

    def test_a_shops_in_stock_is_a_preorder_until_the_day(self):
        from .importers import apply_offers
        from .models import Listing

        apply_offers(self.shop, self.offers())
        self.assertEqual(Listing.objects.get(product=self.box).availability, Listing.Availability.PREORDER)
        self.assertEqual(Listing.objects.get(product=self.old).availability, Listing.Availability.IN_STOCK)
        # A second read changes nothing; on the day it is in stock like any other.
        apply_offers(self.shop, self.offers())
        self.assertEqual(Listing.objects.get(product=self.box).availability, Listing.Availability.PREORDER)
        ProductSet.objects.filter(pk=self.soon.pk).update(release_date=self.today)
        apply_offers(self.shop, self.offers())
        self.assertEqual(Listing.objects.get(product=self.box).availability, Listing.Availability.IN_STOCK)

    def test_a_product_of_its_own_earlier_day_is_out(self):
        from .importers import apply_offers
        from .models import Listing

        Product.objects.filter(pk=self.box.pk).update(release_date=self.today - timedelta(days=1))
        apply_offers(self.shop, self.offers())
        self.assertEqual(Listing.objects.get(product=self.box).availability, Listing.Availability.IN_STOCK)

    def test_a_stock_check_and_the_hour_hold_it_too(self):
        from decimal import Decimal

        from . import drops
        from .models import Listing
        from .probe import record_probe

        listing = make_listing(self.box, self.shop, availability="out_of_stock")
        self.assertEqual(record_probe(listing, (Decimal("120"), "in_stock")), "changed")   # not a restock
        listing.refresh_from_db()
        self.assertEqual(listing.availability, Listing.Availability.PREORDER)
        # One written in stock before its set had a day is moved by the hour.
        other = make_retailer("Brine Shop")
        early = make_listing(self.box, other)
        kept = make_listing(self.old, other)
        self.assertEqual(drops.hold_until_drop_day(), 1)
        early.refresh_from_db()
        kept.refresh_from_db()
        self.assertEqual((early.availability, kept.availability), ("preorder", "in_stock"))

    def test_the_sets_list_says_coming_soon_and_the_set_page_lists_its_products(self):
        from .models import Listing

        make_listing(self.box, self.shop, availability=Listing.Availability.PREORDER)
        make_listing(self.old, self.shop)
        with self.settings(RIPRAPTOR_PAGE_CACHE_SECONDS=0):
            page = self.client.get(self.game.get_absolute_url()).content.decode()
            page = page[page.index('<ul class="cx-sets">'):]   # the list of sets, a card each
            glass = page.index("Glass Tide")
            self.assertIn("Coming soon", page[glass:glass + 400])
            old = page.index("Old Tide")
            self.assertNotIn("Coming soon", page[old:old + 400])
            listed = self.client.get(self.soon.get_absolute_url()).content.decode()
            self.assertIn("Glass Tide Booster Box", listed)

    def test_a_set_with_nothing_listed_yet_says_so(self):
        empty = make_set(self.game, name="Brine Tide", slug="brine-tide", code="BRT",
                         release_date=self.today + timedelta(days=20))
        with self.settings(RIPRAPTOR_PAGE_CACHE_SECONDS=0):
            page = self.client.get(empty.get_absolute_url()).content.decode()
        self.assertIn("Coming soon. No UK shop we check lists it yet", page)
        self.assertNotIn("Nothing matches these filters", page)
