"""A set's banner in the colours of its own artwork.

The owner, 9 Dec 2026, of White Flare's page: "when you are on the collection could the gradient bar take colour
accents from the design of the collection in this case black and pink". A set's banner (compact/set.html) runs from
near the page's white to the site's soft orange; a set whose picture has colours of its own runs to those instead.

- colours_of(): the one or two colours of PALETTE a picture is mostly made of, the main one first. The white a shop's
  photo stands on and see-through edges are left out; black counts when there is plenty of it, and comes second to a
  colour, as on White Flare's black and pink box.
- refresh(): each set's colours from the picture its page shows (its own upload in Admin, else its cover product's),
  read again only when that picture changes. Hourly, from tidy_all, a few seconds' work each hour.
- The owner can choose them in Admin instead (ProductSet.banner_colours): "pink black", or "orange" for the site's own.

Only the banner of a set's page takes them: a game's page keeps the orange (the owner's choice, "Sets only"). Each
colour is a pair of tokens (tokens.css --set-banner-<name>): a pale tint on the light page and a deep shade on the dark
one, each keeping the banner's grey words at 4.6:1 or more.
"""

import colorsys
import io
import logging
import time
import urllib.error
import urllib.request
from collections import Counter

from django.core.exceptions import ValidationError

logger = logging.getLogger(__name__)

PALETTE = ("red", "orange", "gold", "green", "teal", "blue", "purple", "pink", "black")
# Each colour's hues, in degrees round the colour wheel: [start, end).
HUES = ((15, "orange"), (40, "gold"), (70, "green"), (160, "teal"), (195, "blue"), (255, "purple"), (290, "pink"),
        (345, "red"))
SAMPLE = 48           # the picture is read this many pixels across
WHITE_VALUE, WHITE_SATURATION = 0.9, 0.1    # this light and this grey: the white a shop's photo stands on
BLACK_VALUE = 0.2     # this dark or darker: black, whatever its hue
HUE_SATURATION, HUE_VALUE = 0.25, 0.3       # this rich and this light or more: a colour
HUE_SHARE = 0.1       # a colour counts when this share of the picture is it
BLACK_SHARE = 0.2     # black, when this share is
SECOND_SHARE = 0.5    # a second colour, when there is at least this much of it to the main one
MIN_PIXELS = 50       # a picture with less than this left once its background is out says nothing
MAX_PIXELS = 40_000_000
READ_WIDTH = 200      # a shop's picture is read this wide where its host can make it smaller (images.sized_image_url)
MAX_BYTES = 2_000_000
TIMEOUT = 8
PER_RUN = 150
BUDGET_SECONDS = 60


def parse(text):
    """The colours in ``text`` ("pink black", "Pink, black"), in order, at most two, PALETTE names only."""
    words = [word for word in (text or "").lower().replace(",", " ").split() if word in PALETTE]
    return list(dict.fromkeys(words))[:2]


def validate_banner_colours(text):
    words = (text or "").lower().replace(",", " ").split()
    wrong = [word for word in words if word not in PALETTE]
    if wrong:
        raise ValidationError(f"{', '.join(wrong)} is not one of the colours. Use {', '.join(PALETTE)}.")
    if len(dict.fromkeys(words)) > 2:
        raise ValidationError("Choose one or two colours.")


def hue_name(degrees):
    name = "red"
    for start, each in HUES:
        if degrees >= start:
            name = each
    return name


def colours_of(data):
    """The colours of PALETTE the picture in ``data`` is mostly made of, the main one first: [] when it is mostly
    white or grey, or none stands out. Raises OSError or ValueError for a file that is not a picture."""
    from PIL import Image

    image = Image.open(io.BytesIO(data))
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("picture too large to read")
    image.draft("RGB", (SAMPLE * 4, SAMPLE * 4))   # a JPEG is decoded small
    image = image.convert("RGBA")
    image.thumbnail((SAMPLE, SAMPLE))
    counts, total = Counter(), 0
    for red, green, blue, alpha in image.getdata():
        if alpha < 128:
            continue
        hue, saturation, value = colorsys.rgb_to_hsv(red / 255, green / 255, blue / 255)
        if value >= WHITE_VALUE and saturation <= WHITE_SATURATION:
            continue
        total += 1
        if value <= BLACK_VALUE:
            counts["black"] += 1
        elif saturation >= HUE_SATURATION and value >= HUE_VALUE:
            counts[hue_name(hue * 360)] += 1
    return chosen(counts, total)


def chosen(counts, total):
    """The main colour and its second from ``counts`` of ``total`` pixels (colours_of)."""
    if total < MIN_PIXELS:
        return []
    hues = sorted(((-count, name) for name, count in counts.items() if name != "black" and count >= HUE_SHARE * total))
    black = counts["black"] >= BLACK_SHARE * total
    if not hues:
        return ["black"] if black else []
    main = hues[0][1]
    if black:
        return [main, "black"]
    if len(hues) > 1 and -hues[1][0] >= SECOND_SHARE * -hues[0][0]:
        return [main, hues[1][1]]
    return [main]


def fetch(url, timeout=TIMEOUT):
    """The bytes of a shop's picture at ``url``, as every shop read asks (importers.open_public), when its robots.txt
    allows it."""
    from . import importers, robots

    try:
        robots.check(url)
    except importers.ImportError_ as exc:
        raise OSError(str(exc)) from exc
    request = urllib.request.Request(importers.safe_url(url), headers={"User-Agent": importers.USER_AGENT})
    with importers.open_public(request, timeout) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("picture over 2 MB")
    return data


def source(product_set, cover, fetch=fetch):
    """(the picture's name or address, a function that reads it) for the picture ``product_set``'s page shows: its
    own upload, else ``cover``'s (its cover product). ("", None) when it has none; (a shop's address, None) when that is
    all it has and ``fetch`` is None, so it is left as it is."""
    from . import images, uploads

    if product_set.picture:
        return product_set.picture.name, lambda: uploads.read(product_set.picture)
    if getattr(product_set, "logo", None):
        return product_set.logo.name, lambda: uploads.read(product_set.logo)
    if cover is not None and cover.image:
        return cover.image.name, lambda: uploads.read(cover.image)
    if cover is not None and cover.image_url:
        if fetch is None:
            return cover.image_url, None
        return cover.image_url, lambda: fetch(images.sized_image_url(cover.image_url, READ_WIDTH))
    return "", None


def refresh(rows, fetch=fetch, limit=PER_RUN, budget=BUDGET_SECONDS, dry_run=False):
    """Read the colours of each (set, cover product) in ``rows`` whose picture has changed since they were last
    read. A shop that does not answer is asked again next hour; a file that is not a picture is not. Returns
    {"read", "coloured", "failed", "cleared"}."""
    from PIL import Image

    from .models import ProductSet

    stop = time.monotonic() + budget
    done = {"read": 0, "coloured": 0, "failed": 0, "cleared": 0}
    for product_set, cover in rows:
        key, read = source(product_set, cover, fetch=fetch)
        key = key[:1000]
        if key == product_set.colours_from:
            continue
        if not key:
            if product_set.colours_found or product_set.colours_from:
                done["cleared"] += 1
                if not dry_run:
                    ProductSet.objects.filter(pk=product_set.pk).update(colours_found="", colours_from="")
            continue
        if read is None:
            continue   # a shop's picture, and shops' pictures are not asked for here
        if done["read"] >= limit or time.monotonic() > stop:
            break
        done["read"] += 1
        try:
            data = read()
        except (OSError, ValueError, urllib.error.URLError) as error:
            done["failed"] += 1
            logger.info("Colours of %s not read: %s", product_set, error)
            continue
        try:
            found = colours_of(data)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:   # not a picture it can open
            logger.info("Colours of %s not read: %s", product_set, error)
            found = []
        if found:
            done["coloured"] += 1
        if not dry_run:
            ProductSet.objects.filter(pk=product_set.pk).update(colours_found=" ".join(found), colours_from=key)
    return done
