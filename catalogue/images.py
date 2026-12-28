"""Product pictures at the size they are shown.

Shops give us the address of their full-size original, often several megabytes. Two image CDNs can serve the
same picture smaller from a different address, so a card asks for a card-sized copy and the product page for a
hero-sized one. The picture itself never changes: only the width the CDN sends.

- Shopify (cdn.shopify.com, and shop domains serving /cdn/shop/ paths) takes a ``width`` query parameter. It
  keeps the proportions, never enlarges past the original and picks WebP or AVIF when the browser accepts them.
- BigCommerce (cdnNN.bigcommerce.com) names the size in the path: /images/stencil/500x659/... becomes
  /images/stencil/400w/... It never enlarges past the original either. Its older address for the same file,
  /products/<product>/images/<image>/<name>__<n>.<n>.<w>.<h>.jpg?c=1, is not resized by the CDN, so it is
  rewritten to the stencil form, /images/stencil/400w/products/<product>/<image>/<name>__<n>.<n>.jpg?c=1:
  checked on a picture ripraptor.com showed, both addresses give the same picture. Other forms are left alone.
- Unicorn Cards (nopCommerce) cannot resize to any width: it keeps a few fixed copies of each picture, named by
  their longest side, /images/thumbs/<picture>_960.jpeg and /images/thumbs/<picture>_415.jpeg. We hold the 960
  copy, so a slot that needs 415 pixels or fewer gets the 415 one (a quarter of the bytes). The shop makes a
  copy only for the sizes its own pages use: in October 2026 the 415 copy was there for all 14 pictures tried,
  the 550 copy for none and the 100 copy not for every one, so only 415 and 960 are offered.

Every other address, including our own uploads, is returned unchanged.
"""

import re
from urllib.parse import urlsplit, urlunsplit

BIGCOMMERCE_HOST = re.compile(r"^cdn\d*\.bigcommerce\.com$", re.IGNORECASE)
BIGCOMMERCE_STENCIL = re.compile(r"^(/s-[^/]+/images/stencil/)([^/]+)(/.+)$")
# The older product image address: the store, the product, the image, and the file name with the original's
# width and height before the extension.
BIGCOMMERCE_PRODUCT = re.compile(
    r"^(/s-[^/]+)/products/(\d+)/images/(\d+)/([^/]+__\d+\.\d+)\.\d+\.\d+(\.(?:jpe?g|png|gif|webp))$", re.IGNORECASE)
# Unicorn Cards' fixed copies: the host, then the picture's address with its size (the longest side) cut out.
NOPCOMMERCE_HOSTS = ("unicorncards.co.uk", "www.unicorncards.co.uk")
NOPCOMMERCE_THUMB = re.compile(r"^(/images/thumbs/[^/]+_)960(\.(?:jpe?g|png|gif|webp))$", re.IGNORECASE)
NOPCOMMERCE_SIZES = (415, 960)

# The widths a copy can be asked for: each about 1.25 to 1.3 times the one before, so whatever the box and the
# screen, the copy a browser picks (the smallest at least as wide as it draws, in Chromium) is never more than
# about 1.3 times the pixels it draws. Lighthouse flagged the old steps (200, 400, 600), which sent a 412px
# phone a copy up to 1.8 times too wide.
STEPS = (50, 65, 80, 100, 130, 160, 200, 260, 330, 420, 540, 700, 900, 1050, 1200)


def steps(low, high):
    """The STEPS a slot offers: from the first at least ``low`` (its smallest picture on a 1x screen) to the
    first at least ``high`` (its largest on a sharp screen)."""
    first = next(i for i, width in enumerate(STEPS) if width >= low)
    last = next((i for i, width in enumerate(STEPS) if width >= high), len(STEPS) - 1)
    return STEPS[first:last + 1]


# Where a product picture is shown: (the width of the copy in ``src``, ``sizes``, the widths offered in ``srcset``).
# ``sizes`` is the width of the picture itself, not of its box: every slot shows a square picture with
# object-fit: contain, so in a wide box (cover, swipe) the picture is as wide as the box is tall, and the
# padding round it is left out. The figures were measured in Chromium at 320 to 1920px wide (October 2026, after
# the home page redesign) and fitted to straight lines between the breakpoints site.css already uses;
# web/tests_images.py keeps them in step.
#   48rem, 60rem  the tablet and desktop breakpoints in site.css.
#   74rem         --page-width (70rem) plus two --gutter-wide (2rem): from here the page stops growing.
#   30rem         .deck-page's max-width.
#   thumb    .product-image--thumb is 3rem.
#   row      .product-image--row is 4rem, 5.5rem from 48rem.
#   compact  a row in .results--compact (the product page's related products) is 3.5rem at every width.
#   card     .card__top gives the picture 38.2% of the card: one card across on a phone, two from 48rem.
#   trend    .trending__item is 1/1.8 of a phone's width; from 48rem a fifth of the page, at least 8.8rem, and
#            11.4rem once the page stops growing.
#   deal     a card in .trending--compact (the home page's Rip's Deals), 2.3 across a phone and a fifth of the
#            page from 48rem: the picture is its 4:3 well less the well's 6% padding.
#   cover    a game tile's 4:3 picture well (.tile--game), 2.2 tiles across a phone, 3.5 from 48rem, 5.5 from 60rem:
#            the picture is the well less its 8% padding, as wide as a wide box is drawn.
#   type     .product-image--type fills its tile's picture well: half a phone's width less the gaps, a fifth of
#            the page from 48rem, 11rem once the page stops growing.
#   large    the product page's picture well: 17rem on a phone; from 60rem as tall as the name and price box
#            beside it, 22 to 35rem by how many shops it lists. 33rem takes the 540 copy on a 1x screen, sharp for all
#            of them up to a 1440px screen. Wider than that the well is up to 42rem (the golden split of 27 Nov 2026)
#            and the picture 37rem, drawn from the 540 copy until a test of the site (15 Dec 2026: "images light but
#            soft, hero 540px in about 800px well"): from 80rem, the nearest width site.css breaks at, it says
#            37rem, and a 1x screen takes the 700 copy.
#   spotlight the home page's drop spotlight: a fan of the set's boxes, 5.5rem a picture on a phone, 8rem from 48rem.
#   tile     the feed's product type tile (.feed-tile__well, web/feed.py): a 4.5rem picture in a 5.25rem well.
#   deal_grid the compact home page's deal card: 3.5rem in the phone's strip, 12rem in the desktop grid.
#   crow      a product row in the compact layout: 4.5rem on a phone, a card's picture in a desktop grid.
#   crow_tile the row as a picture tile (crows--tiles): its 8.5rem well under 64rem. crow_lead, the list's first:
#             12.5rem on a phone, where it is the width of the screen.
#   set_grid  the compact layout's set card: 6rem in its row on a phone, 13rem a tile from a tablet up.
#   feed     the feed's product card (.feed-card__well): a 6.75rem picture in its well.
#   swipe    .swipe__image: as tall as the screen allows on a phone, up to 27.5rem inside the 30rem deck, and
#            about 20.5rem from 48rem where the card has a fixed height.
# Each slot offers the steps from its smallest picture on a 1x screen to its largest on a 3x phone, so a sharp
# screen always has a sharp copy and no screen downloads one far bigger than it shows.
SLOTS = {
    "thumb": (100, "3rem", steps(48, 144)),
    "row": (100, "(min-width: 48rem) 5.5rem, 4rem", steps(64, 264)),
    "compact": (100, "3.5rem", steps(56, 168)),
    "card": (200, "(min-width: 74rem) 10.95rem, (min-width: 48rem) calc(19.1vw - 3.2rem), calc(38.2vw - 3rem)",
             steps(74, 735)),
    "trend": (200, "(min-width: 74rem) 11.4rem, (min-width: 60rem) calc(20vw - 3.4rem), (min-width: 48rem) 8.8rem, "
                   "calc(55.6vw - 3.6rem)", steps(120, 1106)),
    "deal": (200, "(min-width: 74rem) 10.67rem, (min-width: 48rem) calc(17.5vw - 2.3rem), calc(38.2vw - 2.41rem)",
             steps(84, 510)),
    "cover": (200, "(min-width: 74rem) 9.1rem, (min-width: 60rem) calc(15vw - 2.06rem), "
                   "(min-width: 48rem) calc(23.56vw - 2.31rem), calc(38.26vw - 2.4rem)", steps(84, 510)),
    "type": (200, "(min-width: 74rem) 11rem, (min-width: 48rem) calc(20vw - 3.5rem), calc(50vw - 3.5rem)",
             steps(96, 600)),
    "large": (540, "(min-width: 80rem) 37rem, (min-width: 60rem) 33rem, 17rem", steps(272, 1440)),
    "swipe": (420, "(min-width: 48rem) 20.5rem, (min-width: 30rem) 27.5rem, 85vw", steps(245, 1362)),
    "spotlight": (200, "(min-width: 48rem) 8rem, 5.5rem", steps(88, 384)),
    "tile": (100, "4.5rem", steps(72, 216)),
    # The compact home page's deal and set cards: small on a phone and a tablet as before, and drawn large in the desktop
    # grid from 64rem (the owner, 9 Nov 2026: "A reasonably large product image").
    # A Rip's Picks card (.pick-card__pic): a square as wide as the card, or beside the words on a phone.
    "pick": (330, "(min-width: 64rem) 14rem, 15rem", steps(224, 720)),
    "deal_grid": (100, "(min-width: 64rem) 12rem, 3.5rem", steps(56, 576)),
    # A product row in the compact layout: 4.5rem on a phone (3.5rem until 28 Nov 2026; the owner: "I would like images to
    # be better and bigger"), a card's picture in a desktop screen's grid from 64rem: 6rem, the height of the card's
    # short well (tokens.css --desk-row-well, 16 Dec 2026). It said 12rem, the taller well's, until then, so a 1x
    # screen took a copy twice as wide as the picture it drew.
    "crow": (130, "(min-width: 64rem) 6rem, 4.5rem", steps(72, 576)),
    # The same row drawn as a picture tile (site.css crows--tiles, the Black Friday pages): a picture the height of
    # the tile's well, 8.5rem on a phone and a tablet; the list's first, the width of a phone, 12.5rem.
    "crow_tile": (200, "(min-width: 64rem) 12rem, 8.5rem", steps(136, 576)),
    "crow_lead": (330, "(min-width: 64rem) 12rem, (min-width: 40rem) 8.5rem, 12.5rem", steps(136, 700)),
    # A set's picture: 6rem in its row on a phone (4rem until 28 Nov 2026), a tile's from a tablet up, where it is
    # drawn up to 13rem wide.
    "set_grid": (200, "(min-width: 48rem) 13rem, 6rem", steps(96, 624)),
    "feed": (200, "6.75rem", steps(108, 324)),
}

# Social previews and search engines want a large picture: about 1200 pixels wide.
SHARE_WIDTH = 1200
# Emails show the picture at 200 CSS pixels at most; twice that keeps it sharp on a phone.
EMAIL_WIDTH = 400


def _is_shopify(parts):
    return parts.netloc.lower() == "cdn.shopify.com" or parts.path.startswith("/cdn/shop/")


def _fixed_sizes(parts):
    """The widths a shop that keeps fixed copies has of this picture, or None when it can be resized freely
    (or not at all)."""
    if parts.netloc.lower() in NOPCOMMERCE_HOSTS and NOPCOMMERCE_THUMB.match(parts.path):
        return NOPCOMMERCE_SIZES
    return None


def sized_image_url(url, width):
    """The address of ``url`` at ``width`` pixels wide where its CDN can resize it, else ``url`` unchanged."""
    if not url or not width:
        return url or ""
    try:
        width = int(width)
    except (TypeError, ValueError):
        return url
    if width <= 0:
        return url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return url
    if _is_shopify(parts):
        # The rest of the query (v=, the shop's cache key) is kept byte for byte; any width already there goes.
        kept = [pair for pair in parts.query.split("&") if pair and pair.split("=", 1)[0] != "width"]
        return urlunsplit(parts._replace(query="&".join(kept + [f"width={width}"])))
    if BIGCOMMERCE_HOST.match(parts.netloc):
        match = BIGCOMMERCE_STENCIL.match(parts.path)
        if match:
            return urlunsplit(parts._replace(path=f"{match.group(1)}{width}w{match.group(3)}"))
        match = BIGCOMMERCE_PRODUCT.match(parts.path)
        if match:
            store, product, image, name, extension = match.groups()
            path = f"{store}/images/stencil/{width}w/products/{product}/{image}/{name}{extension}"
            return urlunsplit(parts._replace(path=path))
    if _fixed_sizes(parts):
        # The smallest copy at least ``width`` wide; the 960 one (the address as we hold it) past that.
        size = next((each for each in NOPCOMMERCE_SIZES if each >= width), NOPCOMMERCE_SIZES[-1])
        match = NOPCOMMERCE_THUMB.match(parts.path)
        return urlunsplit(parts._replace(path=f"{match.group(1)}{size}{match.group(2)}"))
    return url


def can_resize(url):
    """True when ``sized_image_url`` would give a smaller copy of ``url``."""
    return bool(url) and sized_image_url(url, 1) != url


def responsive(url, slot):
    """``src``, ``srcset`` and ``sizes`` for a picture shown in ``slot`` (a key of SLOTS), and ``full``, the
    address as we hold it, for the page to fall back to if the CDN cannot resize it (a shop that replaced
    the file can leave the old address cached and the resized ones missing).

    ``srcset`` and ``sizes`` are empty when the address cannot be resized, so the page shows it as it is.
    """
    width, sizes, widths = SLOTS[slot]
    url = url or ""
    if not can_resize(url):
        return {"src": url, "srcset": "", "sizes": "", "full": url}
    fixed = _fixed_sizes(urlsplit(url))
    if fixed:
        # Only the copies the shop has: listing a width it lacks would name one copy at several sizes.
        widths = fixed
    srcset = ", ".join(f"{sized_image_url(url, each)} {each}w" for each in widths)
    return {"src": sized_image_url(url, width), "srcset": srcset, "sizes": sizes, "full": url}
