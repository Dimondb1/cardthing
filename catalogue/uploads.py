"""Pictures the owner uploads in Admin, made the size the site shows them.

The owner, 9 Dec 2026: "Could the game icons be replaced with the png upload, if we tick a box, it would have to make
them smaller and uniform in size or keep the option to upload an icon file also can we override set or collection
images with our own uploads too?"

- icon(): a game's icon, from its own icon upload or its banner picture. Its empty edges are trimmed (see-through ones,
  or failing those a plain background the colour of its corner) and what is left is centred in a see-through square
  ICON_SIDE pixels across, so every game's icon is the same size whatever was uploaded. Drawn a few times smaller.
- smaller(): a set's own picture, no larger than SET_SIDE pixels on its longest side, as WebP, which keeps a
  see-through background. The largest box it fills is a set's tile on a sharp screen.
- banner(): a game's or set's banner picture the same way, no larger than BANNER_SIDE. The owner, 22 Dec 2026, of the
  games' logos: "they are loading slowly". They were kept as uploaded, up to 2 MB each, and drawn at most 240 pixels
  wide; BANNER_SIDE is that on the sharpest phone screen.

Only the owner uploads these (Admin, staff only), and the form has already checked each is a picture under 2 MB.
"""

import io

from PIL import Image, ImageChops

ICON_SIDE = 96
SET_SIDE = 640
BANNER_SIDE = 720
# A corner colour this close or closer is background, for a picture with no see-through edges.
BACKGROUND_TOLERANCE = 24


def read(field_file):
    """The bytes of an ImageField's file, whether just uploaded or already stored."""
    if not getattr(field_file, "_committed", True):
        upload = field_file.file
        upload.seek(0)
        data = upload.read()
        upload.seek(0)
        return data
    field_file.open("rb")
    try:
        return field_file.read()
    finally:
        field_file.close()


def opened(data):
    image = Image.open(io.BytesIO(data))
    image.load()
    return image.convert("RGBA")


def trimmed(image):
    """``image`` (RGBA) without its empty edges."""
    box = image.getchannel("A").getbbox()
    if box is None:
        return image   # nothing in it to keep: left as it is
    if box != (0, 0, *image.size):
        return image.crop(box)
    corner = image.getpixel((0, 0))
    difference = ImageChops.difference(image, Image.new("RGBA", image.size, corner)).convert("L")
    box = difference.point(lambda value: 255 if value > BACKGROUND_TOLERANCE else 0).getbbox()
    return image.crop(box) if box else image


def icon(data):
    """PNG bytes: the picture in ``data`` trimmed and centred in a see-through square ICON_SIDE across."""
    image = trimmed(opened(data))
    image.thumbnail((ICON_SIDE, ICON_SIDE), Image.LANCZOS)
    square = Image.new("RGBA", (ICON_SIDE, ICON_SIDE), (0, 0, 0, 0))
    square.paste(image, ((ICON_SIDE - image.width) // 2, (ICON_SIDE - image.height) // 2), image)
    out = io.BytesIO()
    square.save(out, format="PNG", optimize=True)
    return out.getvalue()


def smaller(data, side=SET_SIDE):
    """WebP bytes: the picture in ``data`` no larger than ``side`` on its longest side."""
    image = opened(data)
    image.thumbnail((side, side), Image.LANCZOS)
    out = io.BytesIO()
    image.save(out, format="WEBP", quality=85, method=6)
    return out.getvalue()


def banner(data):
    """WebP bytes: a banner picture no larger than BANNER_SIDE on its longest side."""
    return smaller(data, side=BANNER_SIDE)


def webp_name(name):
    """The name a picture made WebP is saved under: its own, so the owner still knows it in Admin."""
    stem = name.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return f"{stem or 'picture'}.webp"


def banner_is_small(field_file, width, height):
    """Whether a stored banner picture is already the WebP banner() makes: nothing for shrink_banners to do."""
    return field_file.name.lower().endswith(".webp") and max(width or 0, height or 0) <= BANNER_SIDE
