"""Each set's official logo, kept on RipRaptor's own storage and shown on its banner and tiles.

The owner, 17 Dec 2026: "Redesign RipRaptor's set banners and set thumbnails into a consistent, automatically
generated system across all supported trading card games", with logos from publishers' press sites, used with the
permission of the relevant people, kept locally and never served from the source.

- Sources (LogoSource): the hosts a logo may come from, who allowed their use and how often each may be asked. Only
  an address on an enabled source is ever downloaded. ensure_sources() adds the Pokémon press site's, whose use the
  owner confirmed.
- One set's logo (refresh): its address (ProductSet.logo_url) is asked for at most once a source's pause, with the
  last copy's ETag and date so an unchanged logo is not sent again; a reply that is not a picture, too big or too
  small is turned away; a good one is kept as it came and as a see-through WebP about LOGO_WIDTH wide and under
  LOGO_MOST_BYTES where it can be (optimise), and only then replaces the copy before it. A failure keeps the last good
  copy and waits longer each time (FAILURE_WAITS).
- A logo pack (import_pack): a zip of logos as a publisher's press site gives them. Each file is matched to a set by
  its name (match): one sure match takes it, anything less waits for the owner (LogoCandidate, Admin, Logos to check),
  Japanese and English apart.
- Every night (refresh_set_logos, cron): each set with an address that is waiting, due a weekly check or due a retry.

What the banner shows is the owner's own picture, then a kept logo, then a product's photo, then the game's
placeholder (ProductSet.shown_logo, set_picture). Nothing here ever changes the owner's picture, nor a logo the owner
locked (logo_locked). No price, date or name is ever drawn into a picture: the banner writes them.

Not done, on purpose: the Pokémon press site lists its logos in a tab its own script fills, from addresses its
robots.txt asks robots to keep out of (/Files/AjaxThumbnailFetch, /Files/Download), so its logos are not looked for
there by a robot. They come as a pack the owner downloads there, or as the image address of one logo.
"""

import hashlib
import io
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from datetime import timedelta
from pathlib import PurePosixPath

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

LOGO_WIDTH = 600            # the kept WebP's width at most: twice the widest banner logo, for sharp phone screens
LOGO_MOST_BYTES = 50_000    # the WebP's size to aim under, by lowering its quality step by step
QUALITIES = (90, 85, 80, 75, 70, 60)
SMALLEST_SIDE = 64          # a picture smaller than this on either side is a thumbnail, not a logo
MOST_PIXELS = 40_000_000    # a picture larger than this is refused before it is read
MOST_BYTES = 8_000_000      # a download or a pack's file larger than this is refused
IMAGE_TYPES = {"PNG", "JPEG", "WEBP", "GIF"}
TIMEOUT = 20
CHECK_EVERY = timedelta(days=7)
FAILURE_WAITS = (timedelta(hours=1), timedelta(hours=6), timedelta(days=1), timedelta(days=3), timedelta(days=7))
PER_RUN = 40                # downloads one night's run makes at most
RUN_SECONDS = 600           # and the time it may take
PACK_MOST_FILES = 400
PACK_MOST_BYTES = 200_000_000   # a pack's files together, as unpacked
PACK = "Logo pack upload"

# The sources the owner confirmed (17 Dec 2026: "Only enable automated downloading and public use from sources where
# the relevant permissions and usage terms have been confirmed. Which they have on all of these by relevant people").
# Its robots.txt asks for ten seconds between requests.
DEFAULT_SOURCES = (
    {"name": "Pokémon press site", "game_slug": "pokemon",
     "domains": "imgeucdn.gamespress.com, pokemon.gamespress.com", "pause_seconds": 10,
     "permission": "The Pokémon Company International press site (pokemon.gamespress.com). Use on RipRaptor "
                   "confirmed by the relevant people, as the owner said on 17 Dec 2026; see its Media Usage "
                   "Guidelines page."},
)


class NotALogo(ValueError):
    """A download or file that cannot be a set's logo; the message says why, for the owner."""


def ensure_sources():
    """Add DEFAULT_SOURCES that are missing (never changing one the owner has edited)."""
    from .models import Game, LogoSource

    for row in DEFAULT_SOURCES:
        if LogoSource.objects.filter(name=row["name"]).exists():
            continue
        LogoSource.objects.create(name=row["name"], game=Game.objects.filter(slug=row["game_slug"]).first(),
                                  domains=row["domains"], permission=row["permission"],
                                  pause_seconds=row["pause_seconds"])


def source_for(url, game):
    """The enabled source whose hosts include ``url``'s, for ``game`` or any game, or None."""
    from .models import LogoSource

    host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    if not host or not (url or "").lower().startswith("https://"):
        return None
    for source in LogoSource.objects.filter(enabled=True).order_by("pk"):
        if (source.game_id is None or source.game_id == getattr(game, "pk", None)) and host in source.hosts():
            return source
    return None


# Making the picture ---------------------------------------------------------------------------------------------

def optimise(data):
    """(WebP bytes, width, height) of the logo in ``data``: checked to be a picture, its empty edges trimmed, no wider
    than LOGO_WIDTH, see-through where it was, at the best quality that fits LOGO_MOST_BYTES (the lowest step
    otherwise). Raises NotALogo."""
    from PIL import Image, UnidentifiedImageError

    from . import uploads

    if len(data) > MOST_BYTES:
        raise NotALogo("over 8 MB")
    try:
        image = Image.open(io.BytesIO(data))
        if image.format not in IMAGE_TYPES:
            raise NotALogo(f"a {image.format or 'file'} is not a picture the site keeps")
        width, height = image.size
        if width * height > MOST_PIXELS:
            raise NotALogo("too many pixels")
        if min(width, height) < SMALLEST_SIDE:
            raise NotALogo(f"only {width} by {height} pixels")
        image.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise NotALogo(f"not a picture ({type(error).__name__})") from error
    image = uploads.trimmed(image.convert("RGBA"))
    if image.width > LOGO_WIDTH:
        image = image.resize((LOGO_WIDTH, max(1, round(image.height * LOGO_WIDTH / image.width))), Image.LANCZOS)
    out = b""
    for quality in QUALITIES:
        buffer = io.BytesIO()
        image.save(buffer, format="WEBP", quality=quality, method=4)   # 6 took 5 s a try, 4 takes 0.05 s
        out = buffer.getvalue()
        if len(out) <= LOGO_MOST_BYTES:
            break
    return out, image.width, image.height


def extension(data, name=""):
    from PIL import Image

    try:
        kind = Image.open(io.BytesIO(data)).format or ""
    except Exception:   # noqa: BLE001 - only a name is wanted here; optimise has already checked the picture
        kind = ""
    return {"JPEG": "jpg"}.get(kind, kind.lower()) or PurePosixPath(name).suffix.lstrip(".").lower() or "bin"


def store(product_set, data, *, source="", url="", permission="", etag="", modified="", now=None, name=""):
    """Keep ``data`` as ``product_set``'s logo: optimised first, so a picture that fails leaves the logo before it as
    it was; its files are written before the set points at them, and the old ones go after. Returns True when kept,
    False when the owner locked the set's logo. Raises NotALogo."""
    from . import set_colours
    from .models import ProductSet

    if product_set.logo_locked:
        return False
    webp, width, height = optimise(data)
    now = now or timezone.now()
    digest = hashlib.sha256(data).hexdigest()
    stem = f"{product_set.game.slug}-{product_set.slug}-{digest[:10]}"
    old = [field.name for field in (product_set.logo, product_set.logo_original) if field]
    product_set.logo.save(f"{stem}.webp", ContentFile(webp), save=False)
    product_set.logo_original.save(f"{stem}.{extension(data, name)}", ContentFile(data), save=False)
    product_set.logo_width, product_set.logo_height = width, height
    product_set.logo_source = (source or "")[:80]
    product_set.logo_url = url or product_set.logo_url
    if permission and not product_set.logo_permission:
        product_set.logo_permission = permission[:300]
    product_set.logo_status = ProductSet.LogoStatus.READY
    product_set.logo_error = ""
    product_set.logo_downloaded_at = product_set.logo_checked_at = now
    product_set.logo_failures = 0
    product_set.logo_next_try_at = None
    product_set.logo_etag, product_set.logo_modified = etag[:200], modified[:100]
    product_set.logo_sha256 = digest
    fields = ["logo", "logo_width", "logo_height", "logo_original", "logo_source", "logo_url", "logo_permission",
              "logo_status", "logo_error", "logo_downloaded_at", "logo_checked_at", "logo_failures",
              "logo_next_try_at", "logo_etag", "logo_modified", "logo_sha256"]
    if not product_set.picture:
        # Its banner takes the logo's colours now, not in the next hour (set_colours.refresh reads the same).
        product_set.colours_found = " ".join(set_colours.colours_of(webp))
        product_set.colours_from = product_set.logo.name[:1000]
        fields += ["colours_found", "colours_from"]
    product_set.save(update_fields=fields)
    storage = product_set.logo.storage
    for name_ in old:
        if name_ not in (product_set.logo.name, product_set.logo_original.name):
            try:
                storage.delete(name_)
            except OSError:
                logger.warning("Old logo file %s not removed", name_)
    from .signals import clear_list_caches

    clear_list_caches()
    return True


# Downloading -----------------------------------------------------------------------------------------------------

def download(url, etag="", modified=""):
    """(status, bytes, etag, modified) for ``url``, asked once: 304 with no bytes when unchanged since ``etag`` or
    ``modified``. Raises NotALogo for a reply that is not a picture or is too big, OSError for one that failed."""
    from . import importers

    headers = {"User-Agent": importers.USER_AGENT, "Accept": "image/png,image/webp,image/*;q=0.8"}
    if etag:
        headers["If-None-Match"] = etag
    if modified:
        headers["If-Modified-Since"] = modified
    request = urllib.request.Request(importers.safe_url(url), headers=headers)
    try:
        with importers.open_public(request, TIMEOUT) as response:
            kind = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if not kind.startswith("image/"):
                raise NotALogo(f"the address answered with {kind or 'no type'}, not a picture")
            length = response.headers.get("Content-Length")
            if length and length.isdigit() and int(length) > MOST_BYTES:
                raise NotALogo("over 8 MB")
            data = response.read(MOST_BYTES + 1)
            if len(data) > MOST_BYTES:
                raise NotALogo("over 8 MB")
            return (response.status, data, response.headers.get("ETag") or "",
                    response.headers.get("Last-Modified") or "")
    except urllib.error.HTTPError as error:
        if error.code == 304:
            return 304, b"", etag, modified
        raise OSError(f"HTTP {error.code}") from error


def refresh(product_set, now=None, fetch=download):
    """Ask ``product_set``'s logo address once, if its source allows it now. Returns "kept", "same", "locked",
    "refused", "later" (its source's pause has not passed) or "failed"."""
    from .models import LogoSource, ProductSet

    now = now or timezone.now()
    if product_set.logo_locked:
        return "locked"
    if not product_set.logo_url:
        return "refused"
    source = source_for(product_set.logo_url, product_set.game)
    if source is None:
        ProductSet.objects.filter(pk=product_set.pk).update(
            logo_status=ProductSet.LogoStatus.REFUSED, logo_checked_at=now,
            logo_error="The address is not on an approved logo source (Admin, Logo sources).")
        return "refused"
    if source.next_request_at and source.next_request_at > now:
        return "later"
    LogoSource.objects.filter(pk=source.pk).update(next_request_at=now + timedelta(seconds=source.pause_seconds))
    has_copy = bool(product_set.logo)
    try:
        status, data, etag, modified = fetch(product_set.logo_url, product_set.logo_etag if has_copy else "",
                                             product_set.logo_modified if has_copy else "")
        if status == 304 or (data and hashlib.sha256(data).hexdigest() == product_set.logo_sha256 and has_copy):
            ProductSet.objects.filter(pk=product_set.pk).update(
                logo_status=ProductSet.LogoStatus.READY, logo_checked_at=now, logo_error="", logo_failures=0,
                logo_next_try_at=None)
            return "same"
        with transaction.atomic():
            store(product_set, data, source=source.name, url=product_set.logo_url, permission=source.permission,
                  etag=etag, modified=modified, now=now)
        return "kept"
    except (NotALogo, OSError, ValueError, urllib.error.URLError) as error:
        failures = product_set.logo_failures + 1
        wait = FAILURE_WAITS[min(failures, len(FAILURE_WAITS)) - 1]
        ProductSet.objects.filter(pk=product_set.pk).update(
            logo_status=ProductSet.LogoStatus.FAILED, logo_checked_at=now, logo_failures=failures,
            logo_next_try_at=now + wait, logo_error=str(error)[:300] or type(error).__name__)
        logger.info("Logo of %s not downloaded: %s", product_set, error)
        return "failed"


def due(now=None):
    """Sets whose logo address should be asked now: waiting, failed and due a retry, or kept and due a weekly check.
    Never a locked one."""
    from django.db.models import Q

    from .models import ProductSet

    now = now or timezone.now()
    ready = ProductSet.LogoStatus.READY
    return (ProductSet.objects.select_related("game").exclude(logo_url="").filter(logo_locked=False)
            .filter(Q(logo_next_try_at__isnull=True) | Q(logo_next_try_at__lte=now))
            .filter(~Q(logo_status=ready) | Q(logo_checked_at__isnull=True)
                    | Q(logo_checked_at__lte=now - CHECK_EVERY))
            .order_by("logo_checked_at", "pk"))


def refresh_due(now=None, fetch=download, limit=PER_RUN, budget=RUN_SECONDS, sleep=time.sleep, clock=timezone.now):
    """Ask every due set's logo address (due), one source's pause apart, within ``limit`` downloads and ``budget``
    seconds. Returns counts by outcome."""
    from collections import Counter

    counts = Counter()
    stop = time.monotonic() + budget
    waiting = list(due(now or clock()))
    while waiting and counts["asked"] < limit and time.monotonic() < stop:
        later = []
        for product_set in waiting:
            if counts["asked"] >= limit or time.monotonic() >= stop:
                break
            outcome = refresh(product_set, now=clock(), fetch=fetch)
            if outcome == "later":
                later.append(product_set)
                continue
            counts[outcome] += 1
            if outcome not in ("locked", "refused"):
                counts["asked"] += 1
        if later == waiting:
            sleep(1)   # every one left waits for its source's pause
        waiting = later
    counts["left"] = len(waiting)
    return counts


# Matching a file to a set ---------------------------------------------------------------------------------------

# Words a logo file's name carries that name no set: what it is, its size and its version.
NOISE = {"logo", "logos", "official", "final", "transparent", "background", "bg", "hires", "hi", "res", "highres",
         "rgb", "cmyk", "png", "jpg", "jpeg", "webp", "tcg", "trading", "card", "cards", "game", "the", "en", "uk",
         "us", "eu", "vertical", "horizontal", "stacked", "colour", "color", "white", "black", "copy", "expansion",
         "set", "new", "of", "and", "web", "print", "large", "small", "medium"}
JAPANESE = {"japanese", "jp", "jpn", "japan"}


def words(text):
    """``text`` as lower-case words, accents dropped and "pokémon" as "pokemon"."""
    import unicodedata

    # Every mark between words (a dash, an underscore, a colon) parts them before accents are dropped, so
    # "Evolution—Delta" is two words.
    text = re.sub(r"[\W_]+", " ", text or "")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z0-9]+", text)


def game_words(game):
    return set(words(game.name)) | ({"pokemon"} if game.slug == "pokemon" else set())


def file_words(name, game):
    """The words of a logo file's name that could name a set, in order: its noise, sizes ("2000x1000"), versions
    ("v2") and its game's own name left out. Its numbers stay for match, as a set may be named by one ("151")."""
    stem = PurePosixPath(name).stem
    left_out = game_words(game)
    return [word for word in words(stem)
            if word not in NOISE and word not in left_out and not re.fullmatch(r"v\d+|\d+x\d+", word)]


def set_words(product_set):
    name = re.sub(r"\((japanese|korean|chinese|thai|indonesian)\)", " ", product_set.name, flags=re.I)
    left_out = game_words(product_set.game) | {"the", "of", "and"}
    return [word for word in words(name) if word not in left_out]


def is_japanese(product_set):
    return bool(re.search(r"\bjapan", product_set.name, re.I))


def match(name, game, sets=None):
    """(the one set ``name`` (a logo file's name) is surely the logo of, or None; the sets it might be, best first).

    Sure: its words are a set's words; or a set's words end it in order and what comes before is a series the game's
    other sets name ("Mega Evolution Ascended Heroes" is Ascended Heroes); or two or more of its words end one set's
    name ("Delta Reign" is Mega Evolution—Delta Reign); or it carries one set's code alone; and no other set fits so. A Japanese file is only a Japanese set's, an English one never is."""
    from .models import ProductSet

    found = file_words(name, game)
    if not found:
        return None, []
    japanese = bool(set(found) & JAPANESE)
    found = [word for word in found if word not in JAPANESE]
    sets = list(sets if sets is not None else ProductSet.objects.filter(game=game))
    sets = [one for one in sets if is_japanese(one) == japanese]
    names = {one.pk: set_words(one) for one in sets}
    counts = Counter(word for listed in names.values() for word in set(listed))
    # A number no set's name carries is a size, a year or a version ("_2026", "_1"); one that does names a set.
    found = [word for word in found if not word.isdigit() or word in counts]
    if not found:
        return None, []

    def series(head, one):
        """Whether ``head`` (words before a set's name) are all words other sets of the game name: a series."""
        own = set(names[one.pk])
        return all(counts[word] > (1 if word in own else 0) for word in head)

    exact, tails, partial, codes = [], [], [], []
    for one in sets:
        listed = names[one.pk]
        if not listed:
            continue
        if listed == found:
            exact.append(one)
        elif len(listed) < len(found) and found[-len(listed):] == listed and series(found[:-len(listed)], one):
            tails.append(one)   # "Mega Evolution Ascended Heroes": Ascended Heroes, of the Mega Evolution series
        elif len(found) >= 2 and len(found) < len(listed) and listed[-len(found):] == found:
            tails.append(one)   # "Delta Reign": Mega Evolution—Delta Reign, its series left out; sure only alone
        elif set(listed) <= set(found) or set(found) <= set(listed):
            partial.append(one)
        if one.code and words(one.code) and words(one.code)[0] in found and len(found) <= 2:
            codes.append(one)
    if len(exact) == 1:
        return exact[0], exact
    if not exact and tails:
        tails.sort(key=lambda one: -len(names[one.pk]))
        if len(tails) == 1:
            return tails[0], tails + partial
    if not exact and not tails and len(codes) == 1:
        return codes[0], codes
    possible = exact + tails + codes + partial
    return None, list(dict.fromkeys(possible))


def import_pack(upload, game, source_name=PACK, permission="", now=None):
    """Read a zip of logos (``upload``, a file) for ``game``: each picture is matched to a set (match) and kept as its
    logo when sure, else kept for the owner to check (LogoCandidate). The zip is read in memory, never unpacked to
    disk; folders, hidden files and anything not a picture are passed over. Returns {"kept", "check", "skipped",
    "locked", "problems"}. Raises NotALogo when it is not a zip at all."""
    from .models import LogoCandidate

    now = now or timezone.now()
    result = {"kept": 0, "check": 0, "skipped": 0, "locked": 0, "problems": []}
    try:
        archive = zipfile.ZipFile(upload)
    except (zipfile.BadZipFile, OSError) as error:
        raise NotALogo("not a zip file") from error
    members = [info for info in archive.infolist() if not info.is_dir()]
    if len(members) > PACK_MOST_FILES:
        raise NotALogo(f"over {PACK_MOST_FILES} files")
    if sum(info.file_size for info in members) > PACK_MOST_BYTES:
        raise NotALogo("over 200 MB once unpacked")
    sets = list(game.sets.all())
    for info in members:
        name = PurePosixPath(info.filename).name
        if (not name or name.startswith(".") or "__MACOSX" in info.filename
                or PurePosixPath(name).suffix.lower() not in (".png", ".webp", ".jpg", ".jpeg", ".gif")):
            result["skipped"] += 1
            continue
        if info.file_size > MOST_BYTES:
            result["problems"].append(f"{name}: over 8 MB")
            continue
        data = archive.read(info)
        try:
            optimise(data)
        except NotALogo as error:
            result["problems"].append(f"{name}: {error}")
            continue
        chosen, possible = match(name, game, sets)
        if chosen is not None:
            if chosen.logo_locked:
                result["locked"] += 1
                continue
            store(chosen, data, source=source_name, permission=permission, now=now, name=name)
            result["kept"] += 1
            continue
        candidate = LogoCandidate(
            game=game, product_set=possible[0] if possible else None, file_name=name[:300], source=source_name[:80],
            permission=permission[:300], suggestions=", ".join(one.name for one in possible[:5])[:300],
            reason=("It could be more than one set." if len(possible) > 1 else
                    "It may be this set, but not surely." if possible else "No set has this name."))
        candidate.file.save(name, ContentFile(data), save=False)
        candidate.save()
        result["check"] += 1
    return result


def apply_candidate(candidate, now=None):
    """Keep a checked logo as its chosen set's. Returns "kept", "locked" or "no set"."""
    from .models import LogoCandidate
    from . import uploads

    if candidate.product_set is None:
        return "no set"
    data = uploads.read(candidate.file)
    if not store(candidate.product_set, data, source=candidate.source or PACK, permission=candidate.permission,
                 now=now, name=candidate.file_name):
        return "locked"
    candidate.status = LogoCandidate.Status.APPLIED
    candidate.decided_at = now or timezone.now()
    candidate.save(update_fields=["status", "decided_at"])
    return "kept"
