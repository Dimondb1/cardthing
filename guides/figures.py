"""
The pictures in the guides and each guide's own share image, from the marketing team's drawings (web/static/guides/).
The owner, 30 Nov 2026: "review our guides and ensure they are up to date with what we do and the graphics are added
in appropriately".

A picture shows what the short answer beside it already says, and carries no price, shop or count, so nothing in it
goes out of date. Each is shown by the part the how it works page uses (web/includes/explain_figure.html), with its
size, so the page stays still while it loads, and its alt text from Site wording (guides.figure.<key>.alt).

The comparing guide is built in code, so each of its questions names its picture (COMPARE). A guide written in Admin
has its pictures placed by its questions' addresses (PLACED), which come from the questions' own words (text.anchors):
reword a question and its picture has nowhere to sit, so staff are told on the guide's page (unplaced).
"""

from django.templatetags.static import static

from content import service as copy

from . import compare

FOLDER = "guides"
# key: (file, width, height)
FIGURES = {
    "delivered": ("compare-1-delivered-price.svg", 360, 214),
    "threshold": ("compare-2-free-delivery-line.svg", 360, 184),
    "stock": ("compare-3-stock-preorder-raffle.svg", 360, 204),
    "packs": ("compare-4-price-per-pack.svg", 360, 172),
    "rrp": ("compare-5-rrp-and-history.svg", 360, 208),
    "language": ("guide-language.svg", 360, 180),
    "marketplaces": ("compare-7-marketplace-seller.svg", 360, 208),
    "kinds": ("parents-1-pack-bundle-box.svg", 360, 226),
    "fair": ("parents-2-fair-price.svg", 360, 190),
    "sold_out": ("parents-3-sold-out.svg", 360, 152),
    "single": ("parents-5-single-or-packs.svg", 360, 196),
    "real_shop": ("parents-6-real-shop.svg", 360, 238),
    "pay": ("parents-7-pay-safely.svg", 360, 238),
    "private": ("parents-8-shop-or-private-seller.svg", 360, 186),
}

# The comparing guide: every question's picture has its question's name, and sits under its short answer.
COMPARE = compare.SECTIONS

# Where a picture sits in a section of a guide written in Admin (guides/guide.html).
SHORT = "short"      # under the short answer
LIST = "list"        # in the detail, before its first list (after it when it has none)
BODY = "body"        # under the detail
FLAGS = "flags"      # under the good signs and warning signs
# guide's address: {question's address: (picture, place)}
PLACED = {
    "parents": {
        "what-should-i-buy-for-my-child": ("kinds", LIST),
        "is-this-a-fair-price": ("fair", FLAGS),
        "it-is-sold-out-everywhere-what-do-i-do-now": ("sold_out", SHORT),
        "english-or-japanese-cards-does-it-matter": ("language", SHORT),
        "they-want-one-special-card-should-i-buy-packs": ("single", LIST),
        "how-do-i-know-a-shop-is-real": ("real_shop", SHORT),
        "how-do-i-pay-safely": ("pay", BODY),
        "what-changes-if-i-buy-from-a-private-seller": ("private", SHORT),
    },
}

# A guide's own picture for a shared link, by its address: a PNG, as link previews draw no SVG. 1200 by 630.
SHARE = {"parents": "share-parents.png", compare.SLUG: "share-compare.png"}
SHARE_SIZE = (1200, 630)


def figure(key, store, eager=False):
    """A guide's picture as explain_figure.html takes it: {src, width, height, alt, eager}. ``eager`` for the first on
    a page, which is loaded with the page; the rest wait until they are scrolled to."""
    name, width, height = FIGURES[key]
    return {"src": static(f"{FOLDER}/{name}"), "width": width, "height": height,
            "alt": copy.get(f"guides.figure.{key}.alt", store=store), "eager": eager}


def place(guide, sections, store):
    """Give each of a guide's sections its picture (``figure``) and where it sits (``figure_place``), by the section's
    address; "" for a section with none. The first picture on the page is the eager one."""
    placed = PLACED.get(guide.slug, {})
    first = True
    for section in sections:
        key, where = placed.get(section.anchor, ("", ""))
        section.figure = figure(key, store, eager=first) if key else None
        section.figure_place = where
        first = first and not key


def unplaced(guide, sections):
    """The addresses a guide's pictures are placed by that none of its questions has any more, in order: each is a
    picture the page is not showing."""
    have = {section.anchor for section in sections}
    return [anchor for anchor in PLACED.get(guide.slug, {}) if anchor not in have]


def share(request, slug, title):
    """What the head says of a guide's own share image, or {} for a guide without one: {"meta_image", and
    "meta_image_about": {width, height, alt}}."""
    name = SHARE.get(slug)
    if not name:
        return {}
    width, height = SHARE_SIZE
    return {
        "meta_image": request.build_absolute_uri(static(f"{FOLDER}/{name}")),
        "meta_image_about": {"width": width, "height": height,
                             "alt": copy.get("guides.share_image.alt", store=copy.for_request(request), title=title)},
    }
