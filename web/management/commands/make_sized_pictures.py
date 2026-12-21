"""
Make the smaller copies of the logo and the Christmas gift pictures that pages ask for.

    python manage.py make_sized_pictures

The owner's PageSpeed brief, 21 Dec 2026: every page loaded the 1,200px logo to draw it about 126px wide, and the gift
tiles their 256px pictures to draw them at most 38px. This writes, from the same artwork:

    web/static/img/sized/logo-170.webp, logo-340.webp, logo-540.webp   (from logo.png, lossless)
    web/static/img/gifts/sized/<name>-64.png and <name>-128.png        (from each gift picture, 256 colours)

Pages offer them with srcset, so a browser takes the smallest that is sharp on its screen. Run it again after changing
logo.png or a gift picture, then commit the files (web/tests_sized_pictures.py fails until then).
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

STATIC = Path(settings.BASE_DIR) / "web" / "static"
IMG = STATIC / "img"
LOGO_WIDTHS = (170, 340, 540)    # the logo drawn up to 166px wide (a phone), at 1x, 2x and 3x


def logo_name(width):
    return f"sized/logo-{width}.webp"


def sized(picture, width):
    """``picture`` (a Pillow image) scaled to ``width``, its proportions kept."""
    from PIL import Image

    rgba = picture.convert("RGBA")
    return rgba.resize((width, max(1, round(rgba.height * width / rgba.width))), Image.LANCZOS)


class Command(BaseCommand):
    help = "Write the sized copies of the logo and the gift pictures."

    def handle(self, *args, **options):
        from PIL import Image

        from web.gifts import GIFTS, SIZED_WIDTHS, sized_art

        (IMG / "sized").mkdir(exist_ok=True)
        (IMG / "gifts" / "sized").mkdir(exist_ok=True)
        logo = Image.open(IMG / "logo.png")
        for width in LOGO_WIDTHS:
            path = IMG / logo_name(width)
            sized(logo, width).save(path, "WEBP", lossless=True, method=6)
            self.stdout.write(f"{path.name}: {path.stat().st_size:,} bytes")
        for art in sorted({gift.art for gift in GIFTS} | {"idea-ready-to-wrap.png"}):
            picture = Image.open(IMG / "gifts" / art)
            for width in SIZED_WIDTHS:
                path = STATIC / sized_art(art, width)
                # Back to a palette of 256 colours, as the pictures are drawn: a quarter of the bytes of full colour.
                sized(picture, width).quantize(256, method=Image.Quantize.FASTOCTREE).save(path, "PNG", optimize=True)
                self.stdout.write(f"{path.name}: {path.stat().st_size:,} bytes")
