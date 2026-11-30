"""Draw the Android app's pictures from the site's own artwork (run from the repo: python android/art.py).

- web/static/img/app-icon-512.png: the Play listing's icon, the raptor on the launch ground, edge to edge.
- web/static/img/app-icon-maskable-512.png: the launcher icon's picture. Android cuts it to a circle or a rounded
  square and may zoom it, so the raptor keeps to the middle.
- web/static/img/play-feature.png: the Play listing's feature graphic (1024 by 500): the logo and the owner's slogan.
- web/static/img/app-shortcut-<name>.png: the icons of the shortcuts a long press on the app's icon offers (Deals,
  Drops, Watchlist, Swipe): the site's own marks (feed_sprite.svg) in the brand's orange on a disc of the launch
  ground, so they read on a light launcher and a dark one.

The raptor is icon-512.png (no background of its own) and the ground is the app's launch ground (web.views
LAUNCH_GROUND), so the icon, the launch screen and the site's opening are one picture.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ripraptor.settings")

import django  # noqa: E402

django.setup()

from PIL import Image, ImageDraw  # noqa: E402

from content.registry import OWNERS_SLOGAN  # noqa: E402
from web import glyphs, share  # noqa: E402
from web.views import LAUNCH_GROUND  # noqa: E402

IMG = ROOT / "web" / "static" / "img"
SIZE = 512
LISTING_SHARE, MASKABLE_SHARE = 0.66, 0.54   # how much of the square the raptor spans
FEATURE = (1024, 500)
SHORTCUT, SHORTCUT_MARK = 192, 100
SHORTCUTS = {"deals": "rr-deals", "drops": "rr-drops", "watchlist": "rr-watchlist", "swipe": "rr-swipe"}


def raptor(span):
    """The raptor alone, cut to its own edges and scaled so its longer side is ``span`` pixels."""
    with Image.open(IMG / "icon-512.png") as found:
        head = found.convert("RGBA")
    head = head.crop(head.getbbox())
    scale = span / max(head.size)
    return head.resize((round(head.width * scale), round(head.height * scale)), Image.LANCZOS)


def centred(ground, head):
    ground.paste(head, ((ground.width - head.width) // 2, (ground.height - head.height) // 2), head)
    return ground


def icons():
    centred(Image.new("RGB", (SIZE, SIZE), LAUNCH_GROUND), raptor(SIZE * LISTING_SHARE)).save(
        IMG / "app-icon-512.png", optimize=True)
    centred(Image.new("RGB", (SIZE, SIZE), LAUNCH_GROUND), raptor(SIZE * MASKABLE_SHARE)).save(
        IMG / "app-icon-maskable-512.png", optimize=True)


def shortcuts():
    for name, mark in SHORTCUTS.items():
        over = 4   # drawn over size and scaled down, for a smooth edge
        disc = Image.new("RGBA", (SHORTCUT * over, SHORTCUT * over), (0, 0, 0, 0))
        ImageDraw.Draw(disc).ellipse((0, 0, SHORTCUT * over - 1, SHORTCUT * over - 1), fill=LAUNCH_GROUND)
        icon = disc.resize((SHORTCUT, SHORTCUT), Image.LANCZOS)
        ground = Image.new("RGB", (SHORTCUT, SHORTCUT), LAUNCH_GROUND)
        at = (SHORTCUT - SHORTCUT_MARK) // 2
        glyphs.paste(ground, mark, SHORTCUT_MARK, (at, at), share.BRAND)
        icon.paste(ground, (0, 0), icon.getchannel("A"))
        icon.save(IMG / f"app-shortcut-{name}.png", optimize=True)


def feature():
    card = Image.new("RGB", FEATURE, LAUNCH_GROUND)
    draw = ImageDraw.Draw(card)
    logo = share.logo_image(150)
    card.paste(logo, ((FEATURE[0] - logo.width) // 2, 118), logo)
    font = share.post_font(54, 700, 40)
    draw.text((FEATURE[0] / 2, 340), OWNERS_SLOGAN, font=font, fill=share.PAPER, anchor="mm")
    card.save(IMG / "play-feature.png", optimize=True)


if __name__ == "__main__":
    icons()
    shortcuts()
    feature()
    print("Drawn:", ", ".join(sorted(path.name for path in IMG.glob("app-icon-*.png"))), "and play-feature.png")
