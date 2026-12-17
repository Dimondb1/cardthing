"""
The owner's release schedule: the drops he knows are coming, kept as a calendar and fed to the release radar.

The owner, 16 Dec 2026, with a spreadsheet of 36 drops across eleven games: "add these drops to our calendar so we
ensure the shop is ready to sync and display them. It needs to be able to do this dynamically as we add to the
schedule". So a schedule is a file of the columns in COLUMNS, uploaded on Admin, Release schedule (web/schedule_admin.py)
or loaded by `load_release_schedule`, as often as it grows: a line already there is updated, a new one added, and
none is taken away by a file that leaves it out.

What a line does:

- It is kept (ScheduledRelease) with everything the file said: the day, the pre-release days, how sure the day
  is, where it came from and the notes, and the products it lists (ScheduledProduct: a product_name on a row of its
  own, with the barcode and picture the file gives and how sure it says they are). That is the calendar on Admin.
- It goes on the site by itself VISIBLE_DAYS before its day (bring_on: after each upload and every hour): its set,
  found by code or name or added, dated with the file's day where the set has none of the owner's or a publisher's,
  with the products the file lists, each found first among the products shops already list and made only when the
  site has none. A deck or collection line the file lists no product for is one product of its own name; a set it
  lists none for goes on alone, and its products come as shops list them. Until its day a product no shop has yet
  shows as dropping soon; on the day it is live like any other. The owner, 17 Dec 2026: "I add the release schedule
  then the set gets added with the products all by itself ... Sets should only be visible 60 days in advance to
  allow for Google to find the new urls".
- A line marked hidden never goes on the site, nor one whose set the owner marked Not a set on the release radar,
  nor one with a stand-in name ("Universes Beyond unnamed Aug 2027") until the file gives its real name: a page's
  address comes from its name, and one that changed later would lose what search engines had found (the owner,
  17 Dec 2026).
- A line that is a set in English goes to the release radar too, as one more source (SOURCE): marked public, inside
  its window its day counts as a publisher's would. The schedule's day never replaces the owner's own or a
  publisher's, and a publisher's replaces it later.
- Its products are checked like a drop's from DROP_BEFORE days before its first day to DROP_AFTER after
  (catalogue/heat.py): how often a shop is checked is ours to choose, and tells nobody anything.
- An event (a pre-release) stays on the calendar only, its days starting the stock checks early.

Nothing here invents a set, a product or a date: a line says what the owner's file said, a barcode or a picture the
file is unsure of is not used, and a product name the site cannot tell is a sealed product is named to the owner, not
made. The file itself is the owner's research and is not kept in the code, which anyone can read.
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
from .models import Game, Listing, Product, ProductBarcode, Release, ScheduledProduct, ScheduledRelease, fresh

COLUMNS = ("game", "set_name", "set_code", "release_type", "language", "region_basis", "release_date",
           "prerelease_start", "prerelease_end", "date_status", "source_name", "source_url", "source_checked",
           "public_visibility", "notes")
# A line's products: one product a row, the line's columns repeated on each (the owner's file, 17 Dec 2026). A row
# with no product_name is the line alone.
PRODUCT_COLUMNS = ("product_name", "barcode_ean_upc", "barcode_status", "image_url", "image_page_url", "image_status")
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
    """Public, admin only, or hidden ("hidden", "never", "do not publish"): a hidden line never goes on the site."""
    words = fold(text)
    if "hidden" in words or "never" in words or "do not publish" in words:
        return Visibility.HIDDEN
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
            product = clean(cell.get("product_name"), 120)
            line["products"] = [{
                "name": product, "barcode": barcode_of(cell.get("barcode_ean_upc")),
                "barcode_status": clean(cell.get("barcode_status"), 200),
                "image_url": web_address(cell.get("image_url"))[:1000],
                "image_page_url": web_address(cell.get("image_page_url")),
                "image_status": clean(cell.get("image_status"), 200),
            }] if product else []
            lines.append(line)
    except csv.Error as error:
        raise NotASchedule(f"That file could not be read as a spreadsheet saved as CSV ({error}).") from None
    return joined(lines), problems


def barcode_of(text):
    """The digits of a barcode cell (8 to 14 of them, as a spreadsheet may drop a leading 0 or add spaces), or ""."""
    digits = re.sub(r"\D", "", text or "")
    return digits if 8 <= len(digits) <= 14 else ""


def joined(lines):
    """The file's rows as lines: the rows of one line (the same game and key_for), one a product, become one line
    with every product, in the order the file gives them."""
    found, order = {}, []
    for line in lines:
        key = (fold(line["game_name"]), key_for(line["name"], line["code"], line["language"]))
        if key not in found:
            found[key] = line
            order.append(key)
            continue
        kept = found[key]
        names = {fold(product["name"]) for product in kept["products"]}
        kept["products"] += [product for product in line["products"] if fold(product["name"]) not in names]
        # The line's own columns from whichever row gives them.
        for field, value in line.items():
            if field not in ("line", "products") and value and not kept.get(field):
                kept[field] = value
    return [found[key] for key in order]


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
                row = ScheduledRelease.objects.create(game=game, key=key, visibility=line["visibility"], added_at=now,
                                                      updated_at=now, **values)
                counts["added"] += 1
                counts.update(keep_products(row, line.get("products", ()), now))
                continue
            counts.update(keep_products(row, line.get("products", ()), now))
            changed = [field for field, value in values.items() if getattr(row, field) != value]
            if line["visibility"] != Visibility.ADMIN and row.visibility != line["visibility"]:
                row.visibility = line["visibility"]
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
    brought = bring_on(now=now)
    counts.update({f"on the site: {what}": n for what, n in brought.items() if what != "problems"})
    return counts, problems + brought.get("problems", [])


def keep_products(row, products, now):
    """Keep a line's products (read's), each with its barcode and picture as the file gives them: one already kept
    is brought up to date, a new one added, and none taken away by a file that leaves it out. Returns counts."""
    counts = Counter()
    for given in products:
        values = {field: given[field] for field in ("barcode", "barcode_status", "image_url", "image_page_url",
                                                    "image_status")}
        kept = next((product for product in row.products.all() if fold(product.name) == fold(given["name"])), None)
        if kept is None:
            ScheduledProduct.objects.create(release=row, name=given["name"], added_at=now, updated_at=now, **values)
            counts["products added"] += 1
        elif any(getattr(kept, field) != value for field, value in values.items()):
            for field, value in values.items():
                setattr(kept, field, value)
            kept.updated_at = now
            kept.save(update_fields=[*values, "updated_at"])
            counts["products changed"] += 1
    return counts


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
    today = today_of(now)
    rows = [row for row in ScheduledRelease.objects.select_related("game")
            if for_radar(row) and row.visibility != Visibility.HIDDEN and not stand_in(row)]
    stats = Counter()

    def public(row):
        # A line marked public speaks as a publisher only inside its window (VISIBLE_DAYS), so its set is not on the
        # site sooner than any other line's; with no day to count from, as soon as it is public.
        opens = on_site_from(row)
        return row.visibility == Visibility.PUBLIC and (opens is None or today >= opens)

    for official in (False, True):
        signals = [signal_for(row) for row in rows if public(row) == official]
        if signals:
            stats.update(releases.accept(source(official), signals, now=now))
    return stats


def set_visibility(row, wanted, now=None):
    """The owner's tap: a line is kept off the site (hidden: nothing more goes on from it, and what is there already
    stays until the set is changed), or let go on again by itself inside its window, at once if that has opened."""
    if row.visibility != wanted:
        row.visibility = wanted
        row.updated_at = now or timezone.now()
        row.save(update_fields=["visibility", "updated_at"])
    stats = sync(now)
    stats.update({key: value for key, value in bring_on(now=now).items() if key != "problems"})
    return stats


def remove(row):
    """Take a line off the calendar. Its note on the radar goes with it while it still waits for a tap; a set that
    was added from it stays, as a set is never removed by a list."""
    Release.objects.filter(game=row.game, source=SOURCE, name=releases.clean_name(row.name),
                           status=Release.Status.PENDING).delete()
    row.delete()


# On the site by itself --------------------------------------------------------------------------------------------

# A line goes on the site this many days before its day, so search engines find its pages in time and nothing shows
# long before (the owner, 17 Dec 2026: "Sets should only be visible 60 days in advance to allow for Google to find the
# new urls"). Nor is one brought on once its day is this far past: by then it is the shops' to show.
VISIBLE_DAYS = 60
LATE_DAYS = 30
# A line of one of these kinds is one product when the file lists none for it: its own name is the product's, with
# its kind after it only when the name says no kind of product ("HERO Force" is "HERO Force Structure Deck";
# "Valentine's Box" stays as it is).
SINGLE_WORDS = ("deck", "collection")
PRODUCT_NAMED = ("deck", "collection", "box", "tin", "bundle", "pack", "blister", "trove", "display", "set")
# A barcode the file is unsure of is never used: it is how a shop's page finds its product, and a wrong one would
# bring another product's prices here. "verify" alone is the file's usual caution and is not doubt.
DOUBTFUL_BARCODE = re.compile(r"conflict|not |another|same code|shared|unverified|\d{8,}", re.I)
# Nor a picture the file says is someone else's, or a stand-in.
DOUBTFUL_PICTURE = re.compile(r"replace|not found|placeholder|shared", re.I)
# A name that holds the place of one still to come. Such a line waits for its real name before it goes on the site.
STAND_IN_NAME = re.compile(r"\b(?:unnamed|untitled|unannounced|tb[acd]|to be (?:announced|confirmed|named))\b", re.I)


def opening_day(row):
    """The day a line counts its VISIBLE_DAYS back from: its release day, or the first of the month it gives."""
    return row.release_date or month_of(row)


def on_site_from(row):
    day = opening_day(row)
    return day - timedelta(days=VISIBLE_DAYS) if day else None


def stand_in(row):
    return bool(STAND_IN_NAME.search(row.name or ""))


def due_on_site(row, today):
    """Whether a line belongs on the site today: not hidden, not an event, named, with a day, and inside its
    window."""
    day = opening_day(row)
    return bool(row.visibility != Visibility.HIDDEN and kind_of(row) != EVENT and not stand_in(row) and day
                and day - timedelta(days=VISIBLE_DAYS) <= today <= day + timedelta(days=LATE_DAYS))


def is_single(row):
    return any(word in fold(row.release_type).split() for word in SINGLE_WORDS)


def set_name_for(row):
    """A set's name as the site writes it: another language's after the name, "MEGA x MEGA Parade (Japanese)"."""
    return row.name if is_english(row) else f"{row.name} ({clean(row.language, 30).title()})"


def wanted_products(row):
    """The names of the products a line brings: the file's, else the line itself when it is one product (a deck, a
    collection), with its kind after its name when the name leaves it out. Nothing is guessed: a set the file lists
    no products for brings its page alone, and its products come as shops list them."""
    listed = list(row.products.all())
    if listed or not is_single(row):
        return listed
    kind = clean(row.release_type, 40)
    named = any(word in fold(row.name).split() for word in PRODUCT_NAMED)
    name = row.name if named else f"{row.name} {kind.title()}"
    product, _made = ScheduledProduct.objects.get_or_create(release=row, name=name[:200])
    return [product]


def product_title(row, product):
    """The full name of a line's product: "Booster Box 36 packs" of Flowing Fists is "Mega Evolution Flowing Fists
    Booster Box 36 packs", and another language's says it."""
    title = product.name if fold(row.name) in fold(product.name) else f"{row.name} {product.name}"
    if not is_english(row) and fold(row.language) not in fold(title):
        title = f"{title} {clean(row.language, 30).title()}"
    return title


def safe_barcode(product):
    from .importers import valid_gtin

    code = product.barcode
    return code if code and valid_gtin(code) and not DOUBTFUL_BARCODE.search(product.barcode_status) else ""


def safe_picture(product):
    from .importers import web_image

    if not product.image_url or DOUBTFUL_PICTURE.search(product.image_status):
        return ""
    return web_image(product.image_url)[:1000]


def unique_slug(name, game):
    from django.utils.text import slugify

    slug = slugify(name)[:220]
    if Product.objects.filter(slug=slug).exists():
        slug = f"{slug[:200]}-{game.slug}"
    base, n = slug, 2
    while Product.objects.filter(slug=slug).exists():
        slug = f"{base[:210]}-{n}"
        n += 1
    return slug


def place_product(row, wanted, product_set, catalogue, owners, stats):
    """Find or make the site's product for one of a line's products, filed under ``product_set``, with the file's
    barcode and picture where the file is sure of them and the product has none. Never a second page for a product
    the site has: its barcode, then the importer's own matching (importers.already_listed), find it first."""
    from . import sports
    from .classify import classify
    from .importers import already_listed, ean_key

    game = row.game
    title = product_title(row, wanted)
    sealed = classify(f"{game.name} {title}")
    if sealed is None and is_single(row) and fold(row.release_type) not in fold(title):
        # "Valentine's Box" says too little to be told from an accessory; the file's own kind says what it is.
        sealed = classify(f"{game.name} {title} {clean(row.release_type, 40)}")
    if sealed is None or game.slug not in sports.known_as(sealed.game):
        problem = f"\"{wanted.name}\" was not recognised as a sealed product of {game.name}, so it is not on the site."
        if wanted.problem != problem:
            wanted.problem = problem
            wanted.save(update_fields=["problem"])
        stats["problems"].append(f"{row.name}: {problem}")
        return None
    code = safe_barcode(wanted)
    found = owners.get(ean_key(code)) if code else None
    # A barcode two products carry already names neither (importers.barcode_owners): it is not given to a third.
    taken = bool(code) and (found is not None or Product.objects.filter(ean=code).exists()
                            or ProductBarcode.objects.filter(key=ean_key(code)).exists())
    product = Product.objects.filter(pk=found, game=game).first() if found else None
    if product is None and wanted.product_id:
        product = Product.objects.filter(pk=wanted.product_id, is_active=True).first()
    if product is None:
        pk = already_listed(sealed, title, catalogue)
        product = Product.objects.filter(pk=pk, is_active=True).first() if pk else None
    if product is None:
        # Named as the file names it, the set's name in front: the classifier's clean name drops a game's name from
        # a product called after it ("Pokemon Day 2027 Collection"). It still says what kind of product it is.
        product = Product.objects.create(
            game=game, name=title[:200], slug=unique_slug(title, game), product_type=sealed.product_type,
            product_set=product_set, release_date=None if product_set else row.release_date,
            ean=code if code and not taken else "", image_url=safe_picture(wanted), is_active=True)
        catalogue.add(product.pk, product.name, game.slug)
        if code and not taken:
            owners[ean_key(code)] = product.pk
        stats["products added"] += 1
    else:
        fields = []
        if product_set is not None and product.product_set_id != product_set.pk and belongs_here(product, product_set):
            product.product_set, fields = product_set, [*fields, "product_set"]
            stats["products moved to their set"] += 1
        if product_set is None and product.release_date is None and row.release_date:
            product.release_date, fields = row.release_date, [*fields, "release_date"]
        if not product.image_url and not product.image and safe_picture(wanted):
            product.image_url, fields = safe_picture(wanted), [*fields, "image_url"]
        if code and not taken:
            if not product.ean:
                product.ean, fields = code, [*fields, "ean"]
            else:
                ProductBarcode.objects.get_or_create(product=product, code=code,
                                                     defaults={"source": ProductBarcode.Source.OWNER})
            owners[ean_key(code)] = product.pk
        if fields:
            product.save(update_fields=fields)
        stats["products found"] += 1
    if wanted.product_id != product.pk or wanted.problem:
        wanted.product, wanted.problem = product, ""
        wanted.save(update_fields=["product", "problem"])
    return product


def words_of(text):
    return set(fold(text).split()) - NAME_NOISE


def belongs_here(product, product_set):
    """Whether a product the site has goes under the schedule's set: it has no set, or its set's name is only part
    of this one's ("Mega Evolution" of "Mega Evolution Flowing Fists": filed there before this set existed, as the
    nearest name), and its own name names this set."""
    ours = words_of(product_set.name)
    if not ours or not ours <= words_of(product.name):
        return False
    current = product.product_set
    return current is None or words_of(current.name) < ours


def matching_set(row):
    """A set the site already has under a shorter or longer form of the line's name ("Flowing Fists" for "Mega
    Evolution Flowing Fists"), with no day or a day within MATCH_DAYS of the line's, when there is exactly one:
    so a set is not added twice. A set long out ("Mega Evolution", 2025) is another set whose name is part of it."""
    from .models import ProductSet

    def ordered(text):
        return [word for word in fold(text).split() if word not in NAME_NOISE]

    ours = ordered(row.name)
    if len(ours) < 2:
        return None
    found = []
    for product_set in ProductSet.objects.filter(game=row.game):
        theirs = ordered(product_set.name)
        if theirs == ours or len(theirs) < 2:
            continue
        # A shorter name is the end of the line's: "Flowing Fists" is the set, and "Mega Evolution" (the series
        # before it) is not. A longer one holds the line's whole name in order ("Pokemon Mega Evolution Flowing
        # Fists ME03").
        shorter = len(theirs) < len(ours) and ours[-len(theirs):] == theirs
        longer = len(theirs) > len(ours) and any(theirs[i:i + len(ours)] == ours for i in range(len(theirs)))
        if not (shorter or longer):
            continue
        day = product_set.release_date
        if day is None or (row.release_date and abs((day - row.release_date).days) <= MATCH_DAYS):
            found.append(product_set)
    return found[0] if len(found) == 1 else None


MATCH_DAYS = 45


def place_set(row, stats):
    """The site's set for a set line: found by its code or name, else added, and dated with the file's day where
    the set has none of the owner's or a publisher's (releases.write_date)."""
    english = is_english(row)
    product_set = site_set(row) if english else releases.find_set(row.game, set_name_for(row))
    if product_set is None and english:
        product_set = matching_set(row)
    if product_set is None:
        product_set = releases.set_for(row.game, set_name_for(row), row.code if english else "")
        stats["sets added"] += 1
    if row.release_date and releases.write_date(product_set, row.release_date, SOURCE):
        stats["sets dated"] += 1
    releases.link_rows(product_set, row.game, row.name)
    return product_set


def bring_on(now=None, today=None):
    """Put on the site every line whose window has opened (due_on_site): its set, dated, with its products. Run
    after each upload and every hour (tidy_all), so a line comes on by itself VISIBLE_DAYS before its day. Until its
    day its products show as dropping soon (they have no shop yet, and their set's day is to come); on the day they
    are like any other. Returns counts, with "problems": sentences for the owner."""
    from .importers import barcode_owners, shared_catalogue

    now = now or timezone.now()
    today = today or today_of(now)
    stats = Counter()
    stats["problems"] = []
    # A set the owner marked Not a set on the release radar stays off the site, whatever the file says.
    dismissed = set(Release.objects.filter(source=SOURCE, status=Release.Status.DISMISSED)
                    .values_list("game_id", "name"))
    rows = [row for row in ScheduledRelease.objects.select_related("game").prefetch_related("products")
            if due_on_site(row, today) and (row.game_id, releases.clean_name(row.name)) not in dismissed]
    if not rows:
        return stats
    # The rows a shop's read matches against (importers.apply_offers), so both share the one kept catalogue.
    catalogue = shared_catalogue(Product.objects.filter(Q(is_active=True) | Q(new_page__status="waiting"))
                                 .values_list("pk", "name", "game__slug"))
    owners = barcode_owners()
    with transaction.atomic():
        for row in rows:
            product_set = place_set(row, stats) if kind_of(row) == SET else None
            for wanted in wanted_products(row):
                place_product(row, wanted, product_set, catalogue, owners, stats)
        # The products shops already list that name a new set, and have none, go under it now, not at the hour.
        for game in {row.game for row in rows if kind_of(row) == SET}:
            stats["products filed"] += releases.attach_sets(game)
    if stats["sets added"] or stats["products added"]:
        from .signals import clear_list_caches

        clear_list_caches()
    return stats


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
        row.on_site_from = on_site_from(row)
        row.hidden = row.visibility == Visibility.HIDDEN
        row.listed = [(product, product.product) for product in row.products.all()]
        if row.kind == SET and row.english:
            if row.dismissed:
                row.radar = "You marked it Not a set, so the site will not add it."
            elif row.site_set is None and row.hidden:
                row.radar = "Kept off the site: it never goes on by itself."
            elif row.site_set is None and stand_in(row):
                row.radar = ("A stand-in name: it goes on the site once the file gives its real name, so its page's "
                             "address never changes.")
            elif row.site_set is None and row.on_site_from and today < row.on_site_from:
                row.radar = (f"The set goes on the site by itself on {row.on_site_from:%-d %b %Y}, {VISIBLE_DAYS} days "
                             "before its day, with the products the file lists.")
            elif row.site_set is None and not row.on_site_from:
                row.radar = (f"No day yet: the set goes on the site {VISIBLE_DAYS} days before its day, once the file "
                             "gives one.")
            elif row.site_set is None:
                row.radar = "The set is being added."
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
        elif row.product_count:
            row.radar = "A product, not a set: it is on the site."
        elif row.hidden:
            row.radar = "A product, not a set, kept off the site: it never goes on by itself."
        elif stand_in(row):
            row.radar = ("A product, not a set, with a stand-in name: it goes on the site once the file gives its real "
                         "name.")
        elif row.on_site_from and today < row.on_site_from:
            row.radar = (f"A product, not a set: it goes on the site by itself on {row.on_site_from:%-d %b %Y}, "
                         f"{VISIBLE_DAYS} days before its day.")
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

