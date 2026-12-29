"""
What the game and set pages (the hubs) say about themselves, from the catalogue at the moment of the request.

Their titles, search engine descriptions and the short paragraph under the heading quote real numbers: how many
products the hub holds, how many a UK shop has in stock now, how many shops have them and the cheapest delivered
price in stock. The wording is in Site wording (content/registry.py, the "meta" and "browse.hub" keys); this
module only works out the numbers and picks the wording that is true for them. Nothing says "in stock" or
"cheapest" unless a shop has it in stock now, so a hub with no stock gets plainer wording.

Four queries per page, however big the hub: the products by type and stock, the shops with a current price,
the cheapest in-stock offers and the price bands they are weighed against (believable_cheapest).
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import Count, Exists, OuterRef, Q
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

from catalogue.models import Listing, Product, fresh
from catalogue.pricing import MARKETPLACES
from catalogue.types import DEFAULT as DEFAULT_TYPES, plural_words, type_choices, type_label

# Search engines show about this many characters of a title before the site name, and of a description.
TITLE_LIMIT = 60
DESCRIPTION_LIMIT = 160
# Below this a description says too little, so a long one is cut at a word rather than losing a sentence.
DESCRIPTION_LEAST = 110


@dataclass
class HubStats:
    products: int = 0           # active products in the hub
    in_stock: int = 0           # of those, how many a UK shop has in stock now
    preorder: int = 0           # how many no shop has in stock but one takes pre-orders for now
    # Shops are UK shops, never eBay or Amazon: the count the home page and Shops we compare give (pricing.
    # shops_compared), so "UK shops" means one thing wherever it is said. A product only an eBay or Amazon seller has
    # is still in stock (in_stock), with no shop counted for it.
    shops: int = 0              # shops with a current price for any of them (in stock, on pre-order or sold out)
    stock_shops: int = 0        # shops with one of them in stock now
    preorder_shops: int = 0     # shops taking pre-orders for one of them now
    listed: int = 0             # shops listing any of them at all, current or not
    stocked_types: list = field(default_factory=list)   # product type codes with something in stock
    all_types: list = field(default_factory=list)       # product type codes in the hub at all
    cheapest: Listing = None    # the cheapest in-stock offer with a known delivered price, with product and shop
    floor: Decimal = None       # the cheapest believable price in stock in any language (believable_cheapest)


def in_stock_listings():
    """Offers a visitor can buy now: current, in stock and not kept out of the comparison."""
    return Listing.objects.buyable().filter(availability=Listing.Availability.IN_STOCK)


def preorder_listings():
    """Pre-orders a visitor can place now: current and not kept out of the comparison."""
    return Listing.objects.buyable().filter(availability=Listing.Availability.PREORDER)


def hub_stats(**scope):
    """HubStats for the active products matching ``scope`` (game=... or product_set=...)."""
    stats = HubStats()
    products = Product.objects.active().filter(**scope)
    stocked = Exists(in_stock_listings().order_by().filter(product=OuterRef("pk")))
    preordered = Exists(preorder_listings().order_by().filter(product=OuterRef("pk")))
    rows = (products.order_by().annotate(stocked=stocked, preordered=preordered)
            .values("product_type", "stocked", "preordered").annotate(n=Count("pk")))
    types, stocked_types = set(), set()
    for row in rows:
        stats.products += row["n"]
        types.add(row["product_type"])
        if row["stocked"]:
            stats.in_stock += row["n"]
            stocked_types.add(row["product_type"])
        elif row["preordered"]:
            # The Pre-orders tab's products: nobody has them in stock, a shop takes pre-orders.
            stats.preorder += row["n"]
    stats.all_types, stats.stocked_types = sorted(types), sorted(stocked_types)
    if not stats.products:
        return stats

    listing_scope = {f"product__{key}": value for key, value in scope.items()}
    # A shop counts only with a current price (checked recently and not kept out of the comparison): a shop
    # whose only listing is stale is not one the page compares. ``listed`` tells "no shop lists it" apart from
    # "no shop has a current price for it".
    current = fresh() & ~Q(sanity=Listing.Sanity.EXCLUDED)
    counted = (Listing.objects.live().filter(product__is_active=True, **listing_scope)
               .exclude(retailer__source_type__in=MARKETPLACES).order_by()).aggregate(
        listed=Count("retailer", distinct=True),
        shops=Count("retailer", distinct=True, filter=current),
        stock_shops=Count("retailer", distinct=True, filter=current & Q(availability=Listing.Availability.IN_STOCK)),
        preorder_shops=Count("retailer", distinct=True, filter=current & Q(availability=Listing.Availability.PREORDER)),
    )
    stats.listed = counted["listed"]
    stats.shops, stats.stock_shops = counted["shops"], counted["stock_shops"]
    stats.preorder_shops = counted["preorder_shops"]
    if stats.in_stock:
        stats.cheapest, stats.floor = believable_cheapest(
            in_stock_listings()
            .filter(product__is_active=True, delivery_known=True, **listing_scope)
            .select_related("product", "product__game", "retailer")
            .order_by("delivered_price", "retailer__name", "pk"))
    return stats


# The offer a hub names as its cheapest in stock is weighed first (a test of the site, 15 Dec 2026: "Magic cheapest
# play booster box was Naruto box £53.50. Lorcana cheapest booster box was Starter Deck Display £18.50. One Piece
# cheapest booster box was Panini Mega Box £25.98 ... Cheapest list must match game, kind and language"). The
# cheapest of a kind is very often the one product filed under it by mistake, which is why it is so cheap. So the
# offer named is the cheapest whose product is English (any language only when the hub has none in English), whose
# name does not plainly say another kind, whose price is one the Price check counts without doubt, and that is not
# under CHEAPEST_FLOOR of the cheapest tenth of its kind in its game (the price band, catalogue/sanity.py). Such a
# product is still listed and compared; it is only never called the hub's cheapest. Among the cheapest
# CHEAPEST_WEIGHED offers; none believable, none named, and the hub's wording says less.
CHEAPEST_FLOOR = Decimal("0.6")
CHEAPEST_WEIGHED = 40


def believable_cheapest(offers):
    """(offer, floor): the first of ``offers`` (cheapest first) that may be named a hub's cheapest, or None, and the
    cheapest believable price in any language, which a range of prices starts from. Two queries: the offers weighed,
    and the games' price bands; a third where the cheapest offers are all another language's."""
    from catalogue import classify
    from catalogue.models import TypeBand

    from catalogue import contents

    weighed = list(offers.filter(sanity=Listing.Sanity.OK)[:CHEAPEST_WEIGHED])
    if not weighed:
        return None, None
    # A big kind's cheapest offers can all be another language's: Pokémon's page of booster boxes, 788 of them, named
    # a Simplified Chinese box at £26.06 its cheapest in stock (29 Dec 2026), as none of the 40 cheapest was English.
    # So the cheapest English ones are weighed as well then: one query more, only for such a hub.
    if all(offer.product.language for offer in weighed):
        weighed += list(offers.filter(sanity=Listing.Sanity.OK, product__language="")[:CHEAPEST_WEIGHED])
    bands, pack_bands = {}, {}
    for game_id, kind, set_id, low in (TypeBand.objects.filter(game_id__in={offer.product.game_id for offer in weighed})
                                       .order_by().values_list("game_id", "product_type", "product_set_id", "p10")):
        if set_id is None:
            bands[(game_id, kind)] = low
        if kind == "booster_pack":
            pack_bands[(game_id, set_id)] = low

    def pack_low(product):
        return pack_bands.get((product.game_id, product.product_set_id)) or pack_bands.get((product.game_id, None))

    def believable(offer):
        product = offer.product
        kind = product.product_type
        if classify.makers_line(product.name, product.game.slug):
            return False
        settled = classify.settled_kind(product.name)
        if (settled and settled != kind) or classify.plain_type(product.name, kind):
            return False
        low = bands.get((product.game_id, kind))
        if low and offer.delivered_price < low * CHEAPEST_FLOOR:
            return False
        # A box whose price shared over the packs it holds is under CHEAPEST_FLOOR of the cheapest tenth of single
        # packs is another product, or another language's: "Great Age Flow Pack Display" at £41.48 named One Piece's
        # cheapest booster box, £1.73 a pack, while its packs sell from £3.16 (a test of the site, 16 Dec 2026).
        packs, each_low = product.packs_inside, pack_low(product)
        if packs and kind != "booster_pack" and each_low:
            each = contents.each_pack(offer.delivered_price, kind, packs)
            if each is not None and each < each_low * CHEAPEST_FLOOR:
                return False
        return True

    kept = [offer for offer in weighed if believable(offer)]
    english = [offer for offer in kept if not offer.product.language]
    # And one filed under a set the site knows before one filed under none: a shop's own translation of another
    # language's set ("Great Age Flow", a Simplified Chinese One Piece set under an English name) names no set we know
    # and says no language, so it read as the cheapest English box.
    filed = [offer for offer in english if offer.product.product_set_id]
    return (filed or english or kept or [None])[0], kept[0].delivered_price if kept else None


def join_words(words, joiner):
    """["a", "b", "c"] -> "a, b and c", with the site's own word for "and"."""
    if len(words) <= 1:
        return "".join(words)
    return f"{', '.join(words[:-1])} {joiner} {words[-1]}"


def fit_title(build, words, limit=TITLE_LIMIT, short=None):
    """The title ``build(types)`` gives with as many of ``words`` named as fit in ``limit`` characters, at least
    one. ``build`` takes the chosen words. When even one does not fit, ``short`` (a shorter wording built the
    same way) gets the same chance, and failing that the shorter of the two with one word named is used."""
    for builder in (build, short) if short else (build,):
        for count in range(len(words), 0, -1):
            title = builder(words[:count])
            if len(title) <= limit:
                return title
    return min((builder(words[:1]) for builder in (build, short) if builder), key=len)


DOUBLED_STOP = re.compile(r"(?<!\.)\.\.(?!\.)")


def tidy_stops(text):
    """One full stop where a name ending in one ("Marlow Card Co.") meets the full stop after it."""
    return DOUBLED_STOP.sub(".", text)


SENTENCE_END = re.compile(r"(?<=[.?])\s+(?=[A-Z£])")


def fit_description(text, limit=DESCRIPTION_LIMIT, least=DESCRIPTION_LEAST):
    """``text`` cut to ``limit`` characters without cutting a word. Whole sentences go from the end while what
    is left is still ``least`` characters or more; otherwise the text is cut after its last whole word that fits
    and ends with an ellipsis."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    sentences = SENTENCE_END.split(text)
    while len(sentences) > 1 and len(" ".join(sentences)) > limit and len(" ".join(sentences[:-1])) >= least:
        sentences.pop()
    text = " ".join(sentences)
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:.")
    return cut + "…"


class Words:
    """Site wording for one request, as views.text gives it."""

    def __init__(self, text, request):
        self.text, self.request = text, request

    def __call__(self, key, **values):
        return self.text(self.request, key, **values)

    def count(self, key, count, **values):
        """A wording with .one and .other forms."""
        return self(f"{key}.{'one' if count == 1 else 'other'}", count=f"{count:,}", **values)

    def types(self, game_slug, codes):
        return plural_words(game_slug, codes)

    def join(self, words):
        return join_words(words, self("meta.and"))


def money(value):
    from .templatetags.ripraptor import gbp

    return gbp(value)


def site_room():
    """How long a title may be and still be followed by " | RipRaptor" (the with_site_name filter drops the name from
    a longer one)."""
    from django.conf import settings

    from .templatetags.ripraptor import TITLE_MAX

    return min(TITLE_LIMIT, TITLE_MAX - len(f" | {settings.RIPRAPTOR_SITE_NAME}"))


def game_meta(words, game, stats):
    """(title, description) for a game page. The title names as many kinds as fit with the site's name after it, so
    every game's title carries the name (the owner, 9 Nov 2026: Pokémon's was a character too long for it and Magic's
    was not)."""
    name = game.display_short
    if stats.in_stock and stats.cheapest is not None and stats.stock_shops:
        types = words.types(game.slug, stats.stocked_types)
        title = fit_title(
            lambda chosen: words("meta.game.title", game=name, types=words.join(chosen)), types, limit=site_room(),
            short=lambda chosen: words("meta.game.title_short", game=name, types=words.join(chosen)),
        ) if types else words("meta.game.title_plain", game=name)
        description = words(
            "meta.game.description_stock", game=name, count=f"{stats.in_stock:,}",
            products=words.count("meta.products", stats.in_stock, game=name), shops=words.count("meta.shops", stats.stock_shops),
            price=money(stats.cheapest.delivered_price),
        )
    else:
        title = words("meta.game.title_plain", game=name)
        description = words("meta.game.description", game=name)
    return title, fit_description(tidy_stops(description))


def type_meta(words, game, kinds, stats):
    """(title, description) for a game's page of one kind of product (web/type_pages.py): ``kinds`` is the kind's
    plural in the game's words ("booster boxes"). "Cheapest" only while a shop has one in stock, as everywhere."""
    name = game.display_short
    if stats.in_stock and stats.cheapest is not None and stats.stock_shops:
        title = words("meta.type.title", game=name, types=kinds)
        if len(title) > site_room():
            title = words("meta.type.title_short", game=name, types=kinds)
        description = words(
            "meta.type.description_stock", game=name, types=kinds, count=f"{stats.in_stock:,}",
            shops=words.count("meta.shops", stats.stock_shops), price=money(stats.cheapest.delivered_price),
        )
    else:
        title = words("meta.type.title_plain", game=name, types=kinds)
        description = words("meta.type.description", game=name, types=kinds)
    return title, fit_description(tidy_stops(description))


def title_words(text):
    """``text`` with each word's first letter a capital, where it has none: "booster boxes" to "Booster Boxes", "ETBs"
    as it is."""
    return " ".join(word[:1].upper() + word[1:] if word[:1].islower() else word for word in text.split())


def all_meta(words, game, stats, page=1):
    """(title, heading, description) for a game's page of every product (/games/<game>/all-products/), or its page
    ``page`` from 2 on, whose title says which page it is."""
    name = game.display_short
    heading = words("meta.all.heading", game=name)
    title = words("meta.all.title_page", game=name, page=page) if page > 1 else words("meta.all.title", game=name)
    if stats.in_stock and stats.cheapest is not None and stats.stock_shops:
        description = words("meta.all.description_stock", game=name, count=f"{stats.in_stock:,}",
                            shops=words.count("meta.shops", stats.stock_shops),
                            price=money(stats.cheapest.delivered_price))
    else:
        description = words("meta.all.description", game=name)
    return title, heading, fit_description(tidy_stops(description))


def set_kind_meta(words, product_set, kinds, stats):
    """(title, heading, description) for a set's page of one kind of product (/games/<game>/<set>/<kind>/): ``kinds`` is
    the kind's plural in the game's words ("booster boxes"). "Cheapest" only while a shop has one in stock, as
    everywhere."""
    name = product_set.name
    heading = words("meta.setkind.heading", set=name, types=kinds)
    capitals = title_words(kinds)
    if stats.in_stock and stats.cheapest is not None and stats.stock_shops:
        from .templatetags.ripraptor import TITLE_MAX

        # The owner's wording in full where it fits a search result, the site's name then left off (with_site_name).
        title = words("meta.setkind.title", set=name, types=capitals)
        if len(title) > TITLE_MAX:
            title = words("meta.setkind.title_short", set=name, types=capitals)
        description = words(
            "meta.setkind.description_stock", set=name, types=kinds, count=f"{stats.in_stock:,}",
            shops=words.count("meta.shops", stats.stock_shops), price=money(stats.cheapest.delivered_price),
        )
    else:
        title = words("meta.setkind.title_plain", set=name, types=capitals)
        description = words("meta.setkind.description", set=name, types=kinds)
    return title, heading, fit_description(tidy_stops(description))


def type_about(words, stats, game, kinds):
    """The About paragraph at the foot of a game's page of one kind (type_meta): what it compares, then the kind's
    numbers in full with the cheapest in stock linked (intro). "" with no products."""
    if not stats.products:
        return ""
    first = words("browse.hub.about.type", game=game.name, types=kinds)
    return mark_safe(f"{escape(tidy_stops(first))} {intro(words, stats, kinds=kinds, game=game)}")


# Set codes ----------------------------------------------------------------------------------------
#
# Searchers type a set's code with buying words ("eb05 booster box uk", "op18 booster box uk"), so set and product
# titles carry it. Only a code with letters and digits is shown: three-letter codes such as FIN, PRE or SSP are
# not what people search and some are ordinary words.

CODE_PART = re.compile(r"[a-z]+|\d+|\.")


def shown_code(product_set):
    """The set's code as titles show it ("OP-18", "EB05", "SV8.5"), or "" when it has none worth showing. A code
    stored all in lower case is shown in upper case; otherwise it is shown as the publisher writes it."""
    code = " ".join((getattr(product_set, "code", "") or "").split())
    if not (re.search(r"[A-Za-z]", code) and re.search(r"\d", code)):
        return ""
    return code.upper() if code == code.lower() else code


def code_pattern(code):
    """A pattern finding ``code`` in a name loosely: any case, with or without a space or hyphen where letters
    meet digits, and with or without zeros before a number ("OP-18" finds "OP18" and "op 18", "EB05" finds
    "EB-5")."""
    # Parts are found before separators go, so a range code keeps its numbers apart ("BT19-20": 19 then 20).
    parts = CODE_PART.findall(code.lower())
    if not parts:
        return None
    pattern = ""
    for index, part in enumerate(parts):
        if index and part != "." and parts[index - 1] != ".":
            pattern += r"[\s-]?"
        if part.isdigit():
            pattern += "0*" + (part.lstrip("0") or "0")
        else:
            pattern += re.escape(part)
    return re.compile(rf"(?<![a-z0-9]){pattern}(?![a-z0-9])", re.I)


def has_code(name, code):
    """Whether ``name`` already gives ``code``, compared loosely (code_pattern)."""
    pattern = code_pattern(code) if code else None
    return bool(pattern and pattern.search(name or ""))


def search_name(name):
    """``name`` as search titles and descriptions give it: an em dash from a shop's or publisher's name becomes a
    space, since the site's copy uses none and titles already end in a colon ("Ditto Premium Collection, em dash,
    30th Celebration" -> "Ditto Premium Collection 30th Celebration"). Page headings keep the name as stored."""
    name = name or ""
    if "\u2014" not in name:
        return name
    return " ".join(re.sub("\u2014", " ", name).split())


ONE_PIECE = "one-piece"
# One Piece's set codes as its publisher writes them: OP-13, EB-05, ST-21, PRB-01.
ONE_PIECE_CODE = re.compile(r"(?<![A-Za-z0-9])(OP|EB|ST|PRB)[\s-]?0*(\d{1,2})(?![A-Za-z0-9])", re.I)


def one_piece_codes(name):
    """A One Piece name with its set codes written the publisher's way. For a product filed under no set (a
    Japanese box, whose set the site has only in English), whose title read "EB 05 Heroines Edition Vol.2 Japanese
    Booster Box" beside the English page's "EB05" and the set page's "EB-05" (the audit of 17 Nov 2026)."""
    return ONE_PIECE_CODE.sub(lambda m: f"{m.group(1).upper()}-{int(m.group(2)):02d}", name)


def unaccented(text):
    """``text`` in small letters with its accents off, so "Pokémon" and "Pokemon" compare equal."""
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFKD", text or "") if not unicodedata.combining(c)).lower()


def names_game(name, game):
    """Whether ``name`` already says which game it is: the game's short name or full name, or a word shops use
    for it ("MTG", "PTCG": classify.GAMES)."""
    from catalogue.classify import find_game

    flat = unaccented(name)
    for said in (game.display_short, game.name):
        if said and re.search(rf"(?<![a-z0-9]){re.escape(unaccented(said))}(?![a-z0-9])", flat):
            return True
    return find_game(name) == game.slug


def game_word(product):
    """The game's short name to put in front of a product's name in search titles and descriptions, or "" when
    the name already says the game. Searchers type the game ("one piece eb05 booster box"), and a name such as
    "Premium Booster Pack" could be any game's (the audit of 17 Nov 2026). Sports cards have no one game to name:
    their product lines (Topps, Panini, Match Attax) are in the names already."""
    from catalogue.sports import GAME as SPORTS_CARDS

    game = product.game
    if game.slug == SPORTS_CARDS or names_game(product.name, game):
        return ""
    return game.display_short


def name_with_code(product):
    """The product's name (search_name) with its set's code put in when the name does not give it: after the
    set's name when the product's name contains it, else before the product type ("Heroines Edition Vol.2 Booster
    Box" -> "Heroines Edition Vol.2 EB05 Booster Box"), else in front."""
    from catalogue.matching import set_codes

    name = search_name(product.name)
    code = shown_code(product.product_set) if product.product_set_id else ""
    game = getattr(getattr(product, "game", None), "slug", "")
    if code and has_code(name, code):
        # Written the set's way, however the shop wrote it ("EB05", "EB 05" and "eb-5" all read "EB-05").
        return code_pattern(code).sub(lambda _match: code, name)
    if not code:
        return one_piece_codes(name) if game == ONE_PIECE else name
    # A name giving some other set's code is left alone rather than given two: the product may be filed wrongly.
    if set_codes(name, game):
        return name
    lowered = name.lower()
    set_name = (product.product_set.name or "").strip().lower()
    at = re.search(rf"(?<![a-z0-9]){re.escape(set_name)}(?![a-z0-9])", lowered) if set_name else None
    if at:
        return f"{name[:at.end()]} {code}{name[at.end():]}"
    type_name = (product.type_name or "").lower()
    at = re.search(rf"(?<![a-z0-9]){re.escape(type_name)}", lowered) if type_name else None
    if at:
        return f"{name[:at.start()].rstrip()} {code} {name[at.start():]}".lstrip()
    return f"{code} {name}"


def fitted(candidates, limit=TITLE_LIMIT):
    """The first of ``candidates`` (titles, best first) within ``limit`` characters, or None."""
    return next((title for title in candidates if len(title) <= limit), None)


PRODUCT_TITLES = {
    False: ("meta.product.title_compare", "meta.product.title_compare_uk", "meta.product.title_compare_short",
            "meta.product.title_compare_shortest"),
    True: ("meta.product.title_preorder_compare", "meta.product.title_preorder_compare_uk",
           "meta.product.title_preorder_compare_short", "meta.product.title_preorder_compare_shortest"),
}


def with_game(name, game):
    """``name`` with the game's short name (game_word) in front, or ``name`` when there is none to add."""
    return f"{game} {name}" if game else name


def product_title(words, name, preorder, game="", cheapest=True, **values):
    """The title of a product page that has a price: the longest wording that fits, keeping "price UK" and
    "cheapest" (what searchers type: a brief from the owner, 1 Dec 2026, "put the product name plus 'price UK' and
    'cheapest' in them"), and "pre-order" when the price is a pre-order. ``name`` keeps its set code even when the
    title then runs long: the code is what searchers type, and the name is never cut.

    No price in it. From 17 Nov 2026 the title quoted the cheapest price; a search engine shows a title for weeks
    after it last read the page (Google had last read one on 12 Nov when looked at on 4 Dec 2026), so the figure
    was soon an old one with nothing to say when it was checked. The owner, 4 Dec 2026, asked which he wanted:
    "Take price out". The description carries the price, with the day it was checked.

    ``game`` (game_word) goes in front of the name. As the title runs long its parts go in this order:
    "delivered", then "compared", then "cheapest", then the site's name after it (with_site_name). The game, the
    name and "price UK" are never dropped, so a long name's title runs past TITLE_LIMIT."""
    keys = PRODUCT_TITLES[bool(preorder)]
    if not cheapest:
        # The price the page leads with is not the cheapest on it (a pre-order is cheaper): no wording that says so.
        keys = keys[3:]
    titles = [words(key, product=with_game(name, game), **values) for key in keys]
    return fitted(titles) or titles[-1]


UNPRICED_TITLES = ("meta.product.title", "meta.product.title_short")


def unpriced_title(words, name, game=""):
    """A product page's title when there is no price to quote, with the game in front as product_title has it."""
    titles = [words(key, product=with_game(name, game)) for key in UNPRICED_TITLES]
    return fitted(titles) or titles[-1]


def set_labels(words, product_set):
    """The set's name as titles may give it, best first: with its code, then without."""
    code = shown_code(product_set)
    if code and not has_code(product_set.name, code):
        return [words("meta.set.name_code", set=product_set.name, code=code), product_set.name]
    return [product_set.name]


def set_title(words, labels, keys, types=(), **values):
    """The first title within the limit, trying each label (with the code first) in each wording ``keys`` (best
    first) with as many ``types`` as fit. The code goes before the wording and the types, so a title keeps the
    code ahead of a longer wording; the set's name is never dropped. When nothing fits, the shortest wording
    with the code is used, since dropping the code would not make it fit either."""
    def built(label, key, count):
        extra = {"types": words.join(list(types)[:count])} if types else {}
        return words(key, set=label, **extra, **values)

    from .templatetags.ripraptor import TITLE_MAX

    counts = range(len(types), 0, -1) if types else (0,)
    for index, label in enumerate(labels):
        title = fitted(built(label, key, count) for key in keys for count in counts)
        if title:
            return title
        if not index and len(labels) > 1:
            # The code is what searchers type ("eb05 booster box"): it stays while the title is within what
            # search engines show, and the site's name gives way first (the audit of 17 Nov 2026: "One Piece
            # Heroines Edition Vol.2 booster boxes: UK prices" had lost its EB-05).
            title = fitted((built(label, key, counts[-1]) for key in keys), TITLE_MAX)
            if title:
                return title
    return min((built(labels[0], key, counts[-1]) for key in keys), key=len)


def set_meta(words, product_set, stats, upcoming, date=""):
    """(title, description) for a set page. ``date`` is the release date as shown, for a set still to come."""
    game = product_set.game
    labels = set_labels(words, product_set)
    values = {"game": game.display_short}
    # Descriptions give the code too: they are not cut for it, so there is room.
    described = {"set": labels[0], **values}
    if stats.in_stock and stats.cheapest is not None and stats.stock_shops:
        types = words.types(game.slug, stats.stocked_types)
        if types:
            title = set_title(words, labels, ("meta.set.title", "meta.set.title_short"), types, **values)
        else:
            title = set_title(words, labels, ("meta.set.title_plain", "meta.set.title_plain_short"), **values)
        description = words(
            "meta.set.description_stock", count=f"{stats.in_stock:,}",
            products=words.count("meta.products", stats.in_stock, game=game.display_short),
            shops=words.count("meta.shops", stats.stock_shops), price=money(stats.cheapest.delivered_price),
            **described,
        )
    elif upcoming and date and stats.preorder_shops:
        keys = ("meta.set.title_upcoming", "meta.set.title_upcoming_short", "meta.set.title_upcoming_shortest")
        title = set_title(words, labels, keys, **values)
        description = words("meta.set.description_upcoming", date=date,
                            shops=words.count("meta.shops", stats.preorder_shops), **described)
    elif upcoming and date:
        # Still to come and no shop takes pre-orders yet: the date is all the page can promise.
        title = set_title(words, labels, ("meta.set.title_dated",), **values)
        # "Prices appear once shops list them" only when no shop lists any of them.
        key = "meta.set.description_dated_listed" if stats.listed else "meta.set.description_dated"
        description = words(key, date=date, **described)
    else:
        title = set_title(words, labels, ("meta.set.title_plain", "meta.set.title_plain_short"), **values)
        description = words("meta.set.description", **described)
    return title, fit_description(tidy_stops(description))


def intro_gives_date(stats, date="", undated=False):
    """Whether intro() gives the set's release date, or says it is not announced, so the page need not."""
    return bool(stats.products and not stats.in_stock and (date or undated))


def intro(words, stats, date="", undated=False, brief=False, kinds="", game=None):
    """The line under a hub's heading, as safe HTML, or "" for a hub with no products. The cheapest
    product in stock is a link to its page. ``date`` is the release date as shown, for a set still to come:
    while nothing is in stock its line gives the date and how many shops take pre-orders. ``undated`` is a
    set still to come with no date announced: while nothing is in stock its line ends saying so. ``brief``
    (a game page, thousands of products) says only how many products and shops while something is in stock:
    the In stock tab counts the rest. ``kinds`` and ``game``, on a game's page of one kind, count them in the words
    people search ("985 Pokémon booster boxes"), not as sealed products (a Search Console review, 3 Dec 2026)."""
    if not stats.products:
        return ""
    if kinds and game is not None:
        products = words.count("browse.hub.type_products", stats.products, game=game.display_short, types=kinds)
    else:
        products = words.count("browse.hub.products", stats.products)
    if date and not stats.in_stock:
        if stats.preorder_shops:
            return escape(words("browse.hub.upcoming", products=products, date=date,
                                shops=words.count("browse.hub.shops", stats.preorder_shops)))
        if stats.listed:
            return escape(words("browse.hub.upcoming_listed", products=products, date=date,
                                shops=words.count("browse.hub.shops", stats.listed)))
        return escape(words("browse.hub.upcoming_none", products=products, date=date))
    if not stats.in_stock:
        line = waiting_line(words, stats, products)
        return escape(f"{line} {words('browse.hub.no_date')}" if undated else line)
    if not stats.shops:
        # In stock, but only with an eBay or Amazon seller: no UK shop to count.
        first = words("browse.hub.intro_market", products=products, count=f"{stats.in_stock:,}")
        if brief:
            return escape(first)
    else:
        shops = words.count("browse.hub.shops", stats.shops)
        if brief:
            return escape(words("browse.hub.brief", products=products, shops=shops))
        first = words("browse.hub.intro", products=products, shops=shops, count=f"{stats.in_stock:,}")
    if stats.cheapest is None:
        return escape(first)
    # The product's name goes in as a marker, so the sentence is escaped whole and the name then becomes a link.
    marker = "\x00product\x00"
    second = escape(tidy_stops(words(
        "browse.hub.lowest", product=marker, price=money(stats.cheapest.delivered_price),
        retailer=stats.cheapest.retailer.name,
    )))
    link = format_html('<a href="{}">{}</a>', stats.cheapest.product.get_absolute_url(), stats.cheapest.product.name)
    return mark_safe(f"{escape(first)} {second.replace(escape(marker), link)}")


def about(words, stats, game, product_set=None):
    """The About paragraph at the foot of a game or set page, as safe HTML, or "" for a hub with no products: what
    the hub is, then its numbers in full (intro's long form, with the cheapest in stock linked). Search engines and
    AI answers quote sentences like these (the owner, 31 Oct 2026: whole-game and whole-set searches such as
    "cardfight vanguard booster boxes" were finding RipRaptor on page 2). The top of the page keeps its one short
    line, and a set's date stays there alone, as the owner asked: said once on the page. No queries of its own."""
    if not stats.products:
        return ""
    if product_set is None:
        present = set(stats.all_types or ())
        order = [code for code, _label in [*type_choices(game.slug), *DEFAULT_TYPES]]
        codes = [code for code in dict.fromkeys(order) if code in present and code != Product.Type.OTHER][:4]
        if codes:
            # Each kind links to its own page (web/type_pages.py), so the game's page names them in its own words (a
            # Search Console review, 3 Dec 2026: link the kinds' pages from the game's, with words that say what
            # they are). Each kind's words go in as a marker, so the sentence is escaped whole first.
            from . import type_pages

            markers = {f"\x00kind{n}\x00": (type_pages.url_for(game, code), type_pages.search_words(game.slug, code))
                       for n, code in enumerate(codes)}
            first = escape(tidy_stops(words("browse.hub.about.game", game=game.name, types=words.join(list(markers)))))
            for marker, (url, kind) in markers.items():
                shown = format_html('<a href="{}">{}</a>', url, kind) if url else escape(kind)
                first = first.replace(escape(marker), shown)
            return mark_safe(f"{first} {intro(words, stats)}")
        first = words("browse.hub.about.game_plain", game=game.name)
    else:
        first = words("browse.hub.about.set", set=product_set.name, game=game.display_short)
    return mark_safe(f"{escape(tidy_stops(first))} {intro(words, stats)}")


def waiting_line(words, stats, products):
    """The line for a hub with nothing in stock: on pre-order at how many shops (all of its products, or how
    many of them), else how many shops compare it, else that no shop lists it or has a current price."""
    if not stats.listed:
        return words("browse.hub.unlisted", products=products)
    if not stats.shops:
        return words("browse.hub.no_current", products=products)
    if stats.preorder and stats.preorder_shops:
        shops = words.count("browse.hub.shops", stats.preorder_shops)
        if stats.preorder == stats.products:
            return words("browse.hub.preorder", products=products, shops=shops)
        return words("browse.hub.preorder_some", products=products, count=f"{stats.preorder:,}", shops=shops)
    return words("browse.hub.none_in_stock", products=products, shops=words.count("browse.hub.shops", stats.shops))


def item_list_json(request, page_url, title, description, crumbs_id, products):
    """schema.org CollectionPage for a hub whose main content is ``products`` (the first page of the list as
    the canonical address shows it), as an ItemList."""
    return {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "@id": page_url + "#webpage",
        "url": page_url,
        "name": title,
        "description": description,
        "breadcrumb": {"@id": crumbs_id},
        "mainEntity": {
            "@type": "ItemList",
            "numberOfItems": len(products),
            "itemListElement": [
                {"@type": "ListItem", "position": i + 1, "url": request.build_absolute_uri(product.get_absolute_url()),
                 "name": product.name}
                for i, product in enumerate(products)
            ],
        },
    }


# Questions on a game's page of one kind --------------------------------------------------------------------------
#
# The owner's Search Console plan, 10 Dec 2026: "Keep a short intro with the search term, cheapest current examples, a
# price range and an FAQ on the main category pages. These are the pages Google shows for head terms, and they need
# to look like the best answer, not just a grid." The intro names the cheapest in stock already (intro); these add the
# range and the questions, every figure live, in the hub's own question part (hub-faq).


def price_range(game, code):
    """(lowest, highest, how many) of the in-stock products of ``code`` in ``game``: each product by its cheapest
    delivered price now (in_stock_listings, delivery known). (None, None, 0) with none. One query."""
    from django.db.models import Min

    lows = list(in_stock_listings().filter(product__game=game, product__product_type=code, product__is_active=True,
                                           delivery_known=True)
                .order_by().values("product").annotate(low=Min("delivered_price")).values_list("low", flat=True))
    if not lows:
        return None, None, 0
    return min(lows), max(lows), len(lows)


def at_rrp(game, code=None):
    """(how many of the game's products, of kind ``code`` or any, a UK shop has in stock with an RRP we know, how many
    of those a UK shop sells at or under it). Before delivery, as an RRP is; never a doubtful price. Two queries."""
    from django.db.models import Min

    offers = (in_stock_listings().filter(product__game=game, product__is_active=True)
              .exclude(retailer__source_type__in=MARKETPLACES).exclude(sanity=Listing.Sanity.DOUBTFUL))
    if code:
        offers = offers.filter(product__product_type=code)
    lows = dict(offers.order_by().values("product").annotate(low=Min("price")).values_list("product", "low"))
    known = [(lows[product.pk], product.rrp_now[0]) for product in
             Product.objects.filter(game=game, pk__in=offers.values("product"))
             .only("pk", "rrp", "shop_rrp", "shop_rrp_shops", "found_rrp") if product.rrp_now and product.pk in lows]
    return len(known), sum(1 for low, rrp in known if low <= rrp)


# Fewer products than this with an RRP say little about a kind, so nothing is said of it.
RRP_LEAST = 3
# The short name people type for a kind, given once beside its full name.
SHORT_NAMES = {Product.Type.BOOSTER_BOX: "BB", Product.Type.ELITE_TRAINER_BOX: "ETB"}


def cards_of(name):
    """A game's cards as people say them: "Pokémon cards", and "Sports cards" for the game already called that."""
    return name if name.lower().endswith("cards") else f"{name} cards"


def rrp_answer(words, priced, under):
    """The answer to where something sells at RRP or what a fair price is, from at_rrp, or "" with too few."""
    if priced < RRP_LEAST:
        return ""
    key = "browse.faq.rrp.a" if under else "browse.faq.rrp.a_none"
    return words(key, count=f"{priced:,}", under=f"{under:,}")


def restock_question(words, name):
    """(question, answer) on hearing when ``name`` ("Pokémon booster boxes") is back in stock, or None while the site
    can send no email."""
    from catalogue import mail

    if not mail.enabled():
        return None
    return words("browse.faq.restock.q", name=name), words("browse.faq.restock.a")


def type_faq(words, game, kinds, stats, prices, checked, code="", rrps=(0, 0)):
    """[(question, answer)] for a game's page of one kind, as plain text: the page shows them and its FAQPage block
    gives the same strings. ``prices``: price_range. ``checked``: the latest check of one of its prices, or None. A
    question whose figures are missing is left out. ``rrps``: at_rrp for the kind (``code``)."""
    from .answers import singular

    name = game.display_short
    faq = []
    lead = stats.cheapest
    low, high, priced = prices
    if low is not None and stats.floor is not None and low < stats.floor <= high:
        # The range starts at the cheapest believable price, as the cheapest named does: a product filed under the
        # kind by mistake is no part of what the kind costs (believable_cheapest).
        low = stats.floor
    if lead is not None and stats.in_stock:
        answer = [words("browse.type.faq.cost.a_cheapest", game=name, types=kinds, product=lead.product.name,
                        shop=lead.retailer.name, price=money(lead.delivered_price), checked=stamp(lead.last_checked))]
        if priced > 1 and low != high:
            answer.append(words("browse.type.faq.cost.a_range", game=name, types=kinds, low=money(low), high=money(high),
                                count=f"{priced:,}"))
        faq.append((words("browse.type.faq.cost.q", game=name, types=kinds), " ".join(answer)))
    fair = rrp_answer(words, *rrps)
    if fair and code:
        one = singular(type_label(game.slug, code))
        short = SHORT_NAMES.get(code)
        faq.append((words("browse.type.faq.fair.q", game=name, type=f"{one} ({short})" if short and short != one else one),
                    fair))
    delivery = [words("browse.hub.faq.delivery.a")]
    if lead is not None:
        key = "browse.hub.faq.delivery.a_example" if lead.delivery_cost else "browse.hub.faq.delivery.a_free"
        delivery.append(words(key, product=lead.product.name, shop=lead.retailer.name, item=money(lead.price),
                              delivery=money(lead.delivery_cost), price=money(lead.delivered_price)))
    faq.append((words("browse.hub.faq.delivery.q", game=name), " ".join(delivery)))
    if stats.products:
        stock = [words("browse.hub.faq.stock.a")]
        if stats.in_stock:
            stock.append(words("browse.type.faq.stock.a_now", in_stock=f"{stats.in_stock:,}",
                               products=words.count("browse.hub.type_products", stats.products, game=name, types=kinds),
                               shops=words.count("browse.hub.shops", stats.stock_shops)))
        faq.append((words("browse.type.faq.stock.q", game=name, types=kinds), " ".join(stock)))
    often = [words("browse.hub.faq.checked.a")]
    if checked:
        often.append(words("browse.hub.faq.checked.a_latest", game=name, checked=stamp(checked)))
    faq.append((words("browse.hub.faq.checked.q", game=name), " ".join(often)))
    restock = restock_question(words, f"{name} {kinds}")
    if restock:
        faq.append(restock)
    return [(question, tidy_stops(answer)) for question, answer in faq]


def stamp(moment):
    """A check's date and time as the hub's questions give it (web/answers.py)."""
    from .answers import stamp as written

    return written(moment) if moment else ""


def type_figures(game, code):
    """(price_range, the latest check of one of its prices, at_rrp) for a game's page of one kind. Four queries."""
    from django.db.models import Max

    latest = (Listing.objects.filter(product__game=game, product__product_type=code, product__is_active=True)
              .aggregate(at=Max("last_checked"))["at"])
    return price_range(game, code), latest, at_rrp(game, code)
