"""
The owner's release schedule: the drops he knows are coming, kept as a calendar and fed to the release radar.

The owner, 16 Dec 2026, with a spreadsheet of 36 drops across eleven games: "add these drops to our calendar so we
ensure the shop is ready to sync and display them. It needs to be able to do this dynamically as we add to the
schedule". So a schedule is a file of the columns in COLUMNS, uploaded on Admin, Release schedule (web/schedule_admin.py)
or loaded by `load_release_schedule`, as often as it grows: a line already there is updated, a new one added, and
none is taken away by a file that leaves it out.

What a line does:

- It is kept (ScheduledRelease) with everything the file said: the day, the pre-release days, how sure the day
  is, where it came from and the notes. That is the calendar, and only Admin sees it.
- A line that is a set in English goes to the release radar as one more source (SOURCE), under the radar's own
  rules (catalogue/releases.py accept): marked **public**, its set is added and its day written, as a publisher's
  would be; marked **admin only**, it waits under Announced sets to check for a tap, for Claude to find it on the
  publisher's own pages, or for a second source to give the same day. The schedule's day never replaces the
  owner's own or a publisher's, and a publisher's replaces it later.
- Its products are checked like a drop's from DROP_BEFORE days before its first day to DROP_AFTER after
  (catalogue/heat.py), public or not: how often a shop is checked is ours to choose, and tells nobody anything.
- A line in another language, a product (a collection, a tin) and an event (a pre-release) stay on the calendar
  only: the radar speaks of English sets, and no product is ever made from a schedule.

Nothing here invents a set or a date: a line says what the owner's file said, and the site shows it only by the
rules above. The file itself is the owner's research and is not kept in the code, which anyone can read.
"""

import csv
import io
import re
from collections import Counter
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import heat, releases
from .classify import find_game
from .models import Game, Listing, Product, Release, ScheduledRelease, fresh

COLUMNS = ("game", "set_name", "set_code", "release_type", "language", "region_basis", "release_date",
           "prerelease_start", "prerelease_end", "date_status", "source_name", "source_url", "source_checked",
           "public_visibility", "notes")
NEEDED = ("game", "set_name")
# A schedule is a page or two: anything bigger is not one.
MAX_BYTES = 512 * 1024
MAX_ROWS = 2000
# The Release.source of a line sent to the radar, and what Things to check calls it.
SOURCE = releases.OWNER_SCHEDULE
SOURCE_LABEL = "your release schedule"

Status, Visibility = ScheduledRelease.DateStatus, ScheduledRelease.Visibility
SET, PRODUCT, EVENT = "set", "product", "event"
EVENT_WORDS = ("prerelease", "pre-release", "pre release", "event", "launch party")
PRODUCT_WORDS = ("collection", "tin", "box", "bundle", "gift", "blister", "binder")
# A cell a spreadsheet would run as a sum is written with a quote in front (export).
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


class NotASchedule(ValueError):
    """The file cannot be read as a schedule at all; the message says why, in words for the owner."""


def fold(text):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).split())


def clean(text, most):
    return " ".join((text or "").split())[:most]


def game_for(text, games):
    """The game a line names, among ``games``, or None: its name or address as written, the game the site's own
    filing reads in the words ("Dragon Ball Fusion World"), or the one game whose name starts with them ("Magic")."""
    words = fold(text)
    if not words:
        return None
    for game in games:
        if words in (fold(game.name), fold(game.slug)):
            return game
    slug = find_game(text)
    if slug:
        return next((game for game in games if game.slug == slug), None)
    starts = [game for game in games if fold(game.name).startswith(words + " ")]
    return starts[0] if len(starts) == 1 else None


def day(text):
    """A day as the file writes it, 2027-01-29 or 29/01/2027, or None when the cell is empty. ValueError otherwise."""
    text = (text or "").strip()
    if not text:
        return None
    for pattern in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    raise ValueError(text)


def status_of(text, dated):
    words = fold(text)
    if "official" in words:
        return Status.OFFICIAL
    if "month" in words:
        return Status.TBA_MONTH
    if "quarter" in words:
        return Status.TBA_QUARTER
    if "tba" in words or "tbc" in words or not dated:
        return Status.TBA
    return Status.REPORTED


def visibility_of(text):
    words = fold(text)
    return Visibility.PUBLIC if "public" in words and "admin" not in words and "not" not in words else Visibility.ADMIN


def key_for(name, code, language):
    """What makes two lines the same: the set's code where it has one, else its name, and its language when it is
    not English (a Japanese set shares its English set's code)."""
    key = releases.compact_code(code) or releases.name_key(name)
    other = fold(language)
    return (key if other in ("", "english", "en") else f"{key}:{other.replace(' ', '-')}")[:160]


def web_address(text):
    text = (text or "").strip()
    return text[:500] if re.match(r"https?://[^\s<>\"']+$", text) else ""


def read(text):
    """(lines, problems) from a schedule's text: each line a dict of ScheduledRelease's fields with "game_name" as
    written, each problem a sentence for the owner naming its line of the file. NotASchedule when there is no
    schedule in it. Nothing is saved."""
    try:
        table = csv.DictReader(io.StringIO(text.lstrip("﻿")))
        heads = {fold(head).replace(" ", "_"): head for head in (table.fieldnames or []) if head}
    except csv.Error as error:
        raise NotASchedule(f"That file could not be read as a spreadsheet saved as CSV ({error}).") from None
    missing = [name for name in NEEDED if name not in heads]
    if missing:
        raise NotASchedule("That file has no column called " + " or ".join(missing) + ". The first line must name the "
                           "columns: " + ", ".join(COLUMNS) + ".")
    lines, problems = [], []
    try:
        for number, raw in enumerate(table, start=2):
            if number > MAX_ROWS + 1:
                problems.append(f"Only the first {MAX_ROWS} lines were read.")
                break
            cell = {name: (raw.get(head) or "") if isinstance(raw.get(head), str) else "" for name, head in heads.items()}
            name = clean(cell.get("set_name"), 120)
            if not name and not any(value.strip() for value in cell.values()):
                continue   # an empty line of the sheet
            if not name:
                problems.append(f"Line {number} has no set_name and was left out.")
                continue
            line = {"line": number, "game_name": clean(cell.get("game"), 60), "name": name,
                    "code": clean(cell.get("set_code"), 20), "release_type": clean(cell.get("release_type"), 40),
                    "language": clean(cell.get("language"), 30), "region": clean(cell.get("region_basis"), 30),
                    "source_name": clean(cell.get("source_name"), 80), "notes": clean(cell.get("notes"), 300),
                    "source_url": web_address(cell.get("source_url")),
                    "visibility": visibility_of(cell.get("public_visibility"))}
            for field, column in (("release_date", "release_date"), ("prerelease_start", "prerelease_start"),
                                  ("prerelease_end", "prerelease_end"), ("source_checked", "source_checked")):
                try:
                    line[field] = day(cell.get(column))
                except ValueError as wrong:
                    line[field] = None
                    problems.append(f"Line {number} ({name}): {column} \"{clean(str(wrong), 30)}\" is not a day "
                                    "written as 2027-01-29, so it was left empty.")
            if cell.get("source_url", "").strip() and not line["source_url"]:
                problems.append(f"Line {number} ({name}): source_url is not a web address, so it was left empty.")
            line["date_status"] = status_of(cell.get("date_status"), line["release_date"] is not None)
            lines.append(line)
    except csv.Error as error:
        raise NotASchedule(f"That file could not be read as a spreadsheet saved as CSV ({error}).") from None
    return lines, problems


FIELDS = ("name", "code", "release_type", "language", "region", "release_date", "prerelease_start", "prerelease_end",
          "date_status", "source_name", "source_url", "source_checked", "notes")


def load(lines, now=None):
    """Keep ``lines`` (read's) on the calendar and tell the radar. Returns (counts, problems): a line already there
    is updated and a new one added; a line of a game the site does not have is left out and named. A file only ever
    makes a line public, never admin only again: taking something back is the owner's tap on the page, not a file's
    silence."""
    now = now or timezone.now()
    games = list(Game.objects.filter(is_active=True))
    counts, problems, seen = Counter(), [], set()
    with transaction.atomic():
        for line in lines:
            game = game_for(line["game_name"], games)
            if game is None:
                counts["left out"] += 1
                problems.append(f"Line {line['line']} ({line['name']}): \"{line['game_name']}\" is not a game on the "
                                "site, so it was left out. Add the game first if you want its drops.")
                continue
            key = key_for(line["name"], line["code"], line["language"])
            if (game.pk, key) in seen:
                problems.append(f"Line {line['line']} ({line['name']}) is in the file twice: the later one was kept.")
            seen.add((game.pk, key))
            values = {field: line[field] for field in FIELDS}
            row = ScheduledRelease.objects.filter(game=game, key=key).first()
            if row is None:
                ScheduledRelease.objects.create(game=game, key=key, visibility=line["visibility"], added_at=now,
                                                updated_at=now, **values)
                counts["added"] += 1
                continue
            changed = [field for field, value in values.items() if getattr(row, field) != value]
            if line["visibility"] == Visibility.PUBLIC and row.visibility != Visibility.PUBLIC:
                row.visibility = Visibility.PUBLIC
                changed.append("visibility")
            if changed:
                for field in changed:
                    if field != "visibility":
                        setattr(row, field, values[field])
                row.updated_at = now
                row.save(update_fields=[*changed, "updated_at"])
                counts["changed"] += 1
            else:
                counts["the same"] += 1
    counts.update({f"radar: {what}": n for what, n in sync(now).items()})
    return counts, problems


def load_text(text, now=None):
    """read then load: (counts, problems). NotASchedule when the text is no schedule."""
    lines, problems = read(text)
    if not lines:
        raise NotASchedule("That file has the right columns and no lines under them.")
    counts, more = load(lines, now)
    return counts, problems + more


# What a line is ---------------------------------------------------------------------------------------------------

def is_english(row):
    return fold(row.language) in ("", "english", "en")


def kind_of(row):
    """A set, a product or an event, from the file's release_type: an event by its words, a set where it has a set
    code or is not called a collection, a tin, a box or a bundle."""
    kind = fold(row.release_type)
    if any(fold(word) in kind for word in EVENT_WORDS) or "prerelease" in fold(row.name).split():
        return EVENT
    if row.code:
        return SET
    return PRODUCT if any(word in kind.split() for word in PRODUCT_WORDS) else SET


def for_radar(row):
    """Whether the release radar hears of this line: an English set (see the top of this file)."""
    return kind_of(row) == SET and is_english(row)


def month_of(row):
    """The month a line with no day gives in its notes ("Feb 2027, day TBA"), as that month's first day, or None."""
    if row.date_status != Status.TBA_MONTH:
        return None
    found, precision = releases.parse_date(row.notes)
    return found if precision == releases.MONTH else None


def signal_for(row):
    if row.release_date is not None:
        when, precision = row.release_date, releases.DAY
    else:
        month = month_of(row)
        when, precision = (month, releases.MONTH) if month else (None, releases.NONE)
    return releases.ReleaseSignal(row.game.slug, row.name, row.code, when, precision, row.source_url)


def source(public):
    """The schedule as the radar sees it: a publisher's word when the owner marked the line public, else one
    unconfirmed source among others."""
    return releases.Source(SOURCE, SOURCE_LABEL, "", "", releases.JSON, bool(public), 0, 0.0)


def sync(now=None):
    """Tell the release radar every line it should hear of (for_radar), admin-only lines first. Returns its counts.
    A line the owner dismissed there stays dismissed; a set on the site already is found, never added twice."""
    now = now or timezone.now()
    rows = [row for row in ScheduledRelease.objects.select_related("game") if for_radar(row)]
    stats = Counter()
    for public in (False, True):
        signals = [signal_for(row) for row in rows if (row.visibility == Visibility.PUBLIC) == public]
        if signals:
            stats.update(releases.accept(source(public), signals, now=now))
    return stats


def set_visibility(row, public, now=None):
    """The owner's tap: a line goes public (its set and day go on the site, by the radar's rules) or admin only
    again (nothing more is published from it; what is on the site already stays until the set is changed)."""
    wanted = Visibility.PUBLIC if public else Visibility.ADMIN
    if row.visibility != wanted:
        row.visibility = wanted
        row.updated_at = now or timezone.now()
        row.save(update_fields=["visibility", "updated_at"])
    return sync(now)


def remove(row):
    """Take a line off the calendar. Its note on the radar goes with it while it still waits for a tap; a set that
    was added from it stays, as a set is never removed by a list."""
    Release.objects.filter(game=row.game, source=SOURCE, name=releases.clean_name(row.name),
                           status=Release.Status.PENDING).delete()
    row.delete()


# Is the shop ready ------------------------------------------------------------------------------------------------

def first_day(row):
    """The first day anything of the line can be bought or played: its pre-release where it has one."""
    days = [value for value in (row.prerelease_start, row.release_date) if value is not None]
    return min(days) if days else None


def last_day(row):
    days = [value for value in (row.prerelease_end, row.release_date, row.prerelease_start) if value is not None]
    return max(days) if days else None


def window(row):
    """(from, to): the days the line's products are checked like a drop's, or None when it has no day yet."""
    first, last = first_day(row), last_day(row)
    if first is None:
        return None
    return first - timedelta(days=heat.DROP_BEFORE), last + timedelta(days=heat.DROP_AFTER)


def site_set(row):
    """The set on the site a set line is: the one its note on the radar was filed under, else the game's set of its
    code or name (releases.find_set). English sets only, as the radar's are."""
    if not for_radar(row):
        return None
    noted = (Release.objects.filter(game=row.game, source=SOURCE, name=releases.clean_name(row.name),
                                    product_set__isnull=False).select_related("product_set").first())
    return noted.product_set if noted else releases.find_set(row.game, row.name, row.code)


NAME_NOISE = {"the", "of", "and", "a", "prerelease", "pre", "release", "set", "tcg"}


def products_of(row, set_id=None):
    """The live products a line is about: those filed under its set (``set_id``), else those of its game whose name
    holds its code or every word of its name (an event's without "prerelease"), in its language."""
    products = Product.objects.filter(is_active=True, game=row.game)
    if set_id is not None:
        return products.filter(product_set_id=set_id)
    words = [word for word in fold(row.name).split() if word not in NAME_NOISE and len(word) > 1]
    if not words:
        return products.none()
    named = Q()
    for word in words:
        named &= Q(name__icontains=word)
    if row.code:
        named |= Q(name__icontains=row.code) | Q(name__icontains=row.code.replace("-", ""))
    products = products.filter(named)
    return products.filter(language="") if is_english(row) else products.exclude(language="")


def due_products(today):
    """The ids of products whose line of the schedule is in its drop window today (window), for the stock checker:
    public or admin only alike. One query when no line is near its day, and one more a line that is, with one for
    their sets."""
    near = (Q(release_date__range=(today - timedelta(days=heat.DROP_AFTER), today + timedelta(days=heat.DROP_BEFORE)))
            | Q(prerelease_start__range=(today - timedelta(days=heat.DROP_AFTER),
                                         today + timedelta(days=heat.DROP_BEFORE))))
    rows = [row for row in ScheduledRelease.objects.filter(near).select_related("game")
            if window(row) and window(row)[0] <= today <= window(row)[1]]
    if not rows:
        return set()
    # The set each line's note on the radar was filed under: the radar finds a set already on the site when it hears
    # of the line, and Add set files the note, so the sets are not searched for again each minute.
    filed = {(game, name): product_set for game, name, product_set in Release.objects.filter(
        source=SOURCE, product_set__isnull=False, game__in={row.game_id for row in rows},
    ).values_list("game_id", "name", "product_set_id")}
    found = set()
    for row in rows:
        set_id = filed.get((row.game_id, releases.clean_name(row.name))) if for_radar(row) else None
        found.update(products_of(row, set_id).values_list("pk", flat=True))
    return found


def describe(rows, today):
    """Give each line what the Release schedule page shows: what it is, the set on the site and its day there, how
    many products the site has for it and at how many shops, when its checks step up, and one plain sentence
    (``state``, with ``ready`` as its light: "ready", "waiting" or "nothing"). A few small queries a line."""
    notes = {(note.game_id, note.name): note for note in Release.objects.filter(source=SOURCE)}
    buyable = (Q(listings__is_active=True, listings__retailer__is_active=True,
                 listings__availability__in=Listing.BUYABLE, listings__sanity__in=Listing.COUNTED)
               & fresh("listings__"))
    for row in rows:
        row.kind = kind_of(row)
        row.english = is_english(row)
        row.month = month_of(row)
        row.note = notes.get((row.game_id, releases.clean_name(row.name)))
        row.site_set = site_set(row)
        products = products_of(row, row.site_set.pk if row.site_set else None)
        row.product_count = products.count()
        row.shop_count = (products.filter(buyable).values("listings__retailer").distinct().count()
                          if row.product_count else 0)
        row.window = window(row)
        row.checking = bool(row.window and row.window[0] <= today <= row.window[1])
        row.days_to_go = (first_day(row) - today).days if first_day(row) else None
        site_day = row.site_set.release_date if row.site_set else None
        row.site_day = site_day
        row.day_differs = bool(site_day and row.release_date and site_day != row.release_date)
        row.dismissed = bool(row.note and row.note.status == Release.Status.DISMISSED)
        products_words = f"{row.product_count} product{'' if row.product_count == 1 else 's'}"
        shops_words = f"{row.shop_count} shop{'' if row.shop_count == 1 else 's'}"
        if row.shop_count:
            row.ready, row.state = "ready", f"Ready: {products_words} on the site, on sale at {shops_words}."
        elif row.product_count:
            row.ready, row.state = "waiting", f"{products_words.capitalize()} on the site, and no shop has it on sale yet."
        elif row.site_set is not None:
            row.ready, row.state = "waiting", "The set is on the site. No shop lists a product of it yet."
        else:
            row.ready, row.state = "nothing", "Nothing on the site yet: no shop we read lists it."
        if row.kind == SET and row.english:
            if row.dismissed:
                row.radar = "You marked it Not a set, so the site will not add it."
            elif row.site_set is None:
                row.radar = ("The set is not on the site. It waits under Announced sets to check."
                             if row.visibility == Visibility.ADMIN else "The set is being added.")
            elif site_day is None:
                row.radar = ("The set is on the site with no day shown."
                             + (" Yours is admin only." if row.visibility == Visibility.ADMIN and row.release_date else ""))
            elif row.day_differs:
                row.radar = f"The site shows {site_day:%-d %b %Y}, not your day."
            else:
                row.radar = f"The site shows {site_day:%-d %b %Y}."
        elif row.kind == SET:
            row.radar = "Not English: kept on the calendar only, and never used to date an English set."
        elif row.kind == EVENT:
            row.radar = "An event: kept on the calendar, and its days start the stock checks early."
        else:
            row.radar = "A product, not a set: kept on the calendar. Its page appears when a shop lists it."
    return rows


def export():
    """The calendar as a schedule file: the same columns, so it can be opened, added to and uploaded again."""
    out = io.StringIO()
    sheet = csv.writer(out, lineterminator="\n")
    sheet.writerow(COLUMNS)

    def safe(value):
        value = "" if value is None else str(value)
        return "'" + value if value.startswith(FORMULA_STARTS) else value

    statuses = {Status.OFFICIAL: "official", Status.REPORTED: "reported", Status.TBA_MONTH: "TBA month",
                Status.TBA_QUARTER: "TBA quarter", Status.TBA: "TBA"}
    for row in ScheduledRelease.objects.select_related("game").order_by("game__name", "release_date", "name"):
        sheet.writerow([safe(value) for value in (
            row.game.name, row.name, row.code, row.release_type, row.language, row.region,
            row.release_date or "", row.prerelease_start or "", row.prerelease_end or "", statuses[row.date_status],
            row.source_name, row.source_url, row.source_checked or "",
            "public" if row.visibility == Visibility.PUBLIC else "admin only", row.notes)])
    return out.getvalue()


def today_of(now=None):
    return timezone.localdate(now or timezone.now())

