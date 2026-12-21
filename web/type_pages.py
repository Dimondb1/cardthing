"""
A page for each game and kind of product: /games/<game>/<kind>/, such as /games/digimon/booster-boxes/.

The owner's Search Console, 25 Nov 2026: of the searches Google named over a week, 89 of 147 impressions were "<game>
booster boxes" or "<game> booster packs" ("digimon booster boxes", "cardfight vanguard booster packs"), and the page
Google showed for them was the game's own, at about position 70. That page is about every kind of product, and its
list of one kind (?type=) named the game's page as its canonical address, so no page was about the thing searched for.
Now each kind with products has a page of its own: a heading, title and description in the words people search,
the line of live figures with the cheapest in stock, the list cheapest first, the game's sets that hold the kind, and
an About paragraph. It is the game's page with the kind fixed (views.game_page), in whichever look the site wears.

The address is the kind's plural in the game's own words (catalogue/types.py: "commander-decks" for Magic, "start-decks"
for Cardfight!! Vanguard), so a set with the same slug would win: set pages are looked up first (views.set_detail). The
type tiles on a game's page and its list of one kind link here; ?type= on the game's page still works and names this
page as its canonical address. The pages with PAGE_LEAST products or more are in the sitemap.
"""

import time

from django.db.models import Count, Min
from django.db.models.signals import post_delete, post_save
from django.urls import reverse
from django.utils.text import slugify

from catalogue import types
from catalogue.models import Product, ProductSet

# The words a kind's page is headed and titled with, where people search with others than its address's plural. A
# Search Console review, 3 Dec 2026: "pokemon card tin" (about 2,400 UK searches a month) and "pokemon card tins" were
# finding the tins page at about 15 and 8, from a handful of impressions. The address keeps the plural
# (/games/pokemon/tins/): changing it would change the site's addresses.
SEARCH_WORDS = {("pokemon", "tins"): "card tins"}
# A kind with fewer products than this has its page, but it is not offered to search engines in the sitemap.
PAGE_LEAST = 3
# Where a plural is a short form people also spell out, the address spells it out.
SLUGS = {"ETBs": "elite-trainer-boxes"}


def plural(game_slug, code):
    """The kind's plural in the game's own words, as people search it: "booster boxes", "Commander decks", "ETBs"."""
    words = types.plural_words(game_slug, [code])
    return words[0] if words else ""


def slug_for(game_slug, code):
    """The last part of the kind's address for this game ("booster-boxes"), or "" for a kind with no page."""
    if code == Product.Type.OTHER or code not in Product.Type.values:
        return ""
    words = plural(game_slug, code)
    return SLUGS.get(words) or slugify(words)


def code_for(game_slug, slug):
    """The kind whose address for this game ends ``slug``, or None."""
    for code, _label in types.type_choices(game_slug):
        if code != Product.Type.OTHER and slug_for(game_slug, code) == slug:
            return code
    for code in Product.Type.values:   # a kind the game does not list, still filed under it
        if code != Product.Type.OTHER and slug_for(game_slug, code) == slug:
            return code
    return None


def url_for(game, code):
    """The kind's page for ``game``, or "" for a kind with no page."""
    slug = slug_for(game.slug, code)
    return reverse("web:set", args=[game.slug, slug]) if slug else ""


# A game's page of every product (views.game_page with feed.ALL): the list the All types button opens, at an address
# search engines may follow, its products' links in the page itself. The owner, 12 Dec 2026: "make sure that full list
# is crawlable content on a clean address and not only loaded after a click".
ALL_SLUG = "all-products"


def all_url(game, page=None):
    """A game's page of every product, /games/<game>/all-products/, or its page ``page`` from 2 on,
    /games/<game>/all-products/<page>/: clean addresses, so search engines can follow the whole list (robots.txt keeps
    them off "?" addresses). Anything but a whole number from 2 up is its first page."""
    try:
        page = int(page) if page is not None else 1
    except (TypeError, ValueError):
        page = 1
    if page > 1:
        return reverse("web:all_products_page", args=[game.slug, page])
    return reverse("web:set", args=[game.slug, ALL_SLUG])


# A set whose products on the site are all of one kind has a page of that kind listing exactly what the set's own page
# lists. The owner's Search Console coverage of 21 Dec 2026 counted 172 pages as "Duplicate, Google chose different
# canonical than user"; a crawl of a copy of the site that day found 1,395 of the 3,333 set and kind pages in the
# sitemap were such twins, each naming itself as the page. So that kind's address is the set's own page: the links to
# it, its canonical address and the sitemap all name the set's page, and the kind's page itself, still answering for a
# link someone kept, names the set's page as its canonical address.
ONE_KIND_FRESH = 300   # seconds the sets of one kind are kept in memory
_one_kind = {"at": 0.0, "sets": None}


def forget_one_kind(**_kwargs):
    """A product was saved or deleted: the sets of one kind are worked out afresh."""
    _one_kind.update(at=0.0, sets=None)


post_save.connect(forget_one_kind, sender="catalogue.Product", dispatch_uid="type_pages_one_kind_saved")
post_delete.connect(forget_one_kind, sender="catalogue.Product", dispatch_uid="type_pages_one_kind_deleted")


def one_kind_sets():
    """{set id: kind} for every set whose products on the site are all of one kind (Other counts as a kind of its
    own). One query at most every ONE_KIND_FRESH seconds."""
    now = time.monotonic()
    if _one_kind["sets"] is None or now - _one_kind["at"] > ONE_KIND_FRESH:
        rows = (Product.objects.active().exclude(product_set=None).order_by().values("product_set_id")
                .annotate(kinds=Count("product_type", distinct=True), kind=Min("product_type")).filter(kinds=1)
                .values_list("product_set_id", "kind"))
        _one_kind.update(at=now, sets=dict(rows))
    return _one_kind["sets"]


def set_kind_url(product_set, code, game_slug=None, one_kind=None):
    """The page of one kind of product in one set, /games/<game>/<set>/<kind>/ (the owner, 12 Dec 2026: "Create a clean
    address for set plus product type ... instead of /games/pokemon/ascended-heroes/?type=booster_box"), or "" for a
    kind with no address, or a set whose own slug is a kind's (its third step would read as a product's kind). The
    set's own page when that kind is all the set holds (``one_kind``, as one_kind_sets gives it, which is read when
    not given). It does not look whether the set holds the kind: set_kinds does. No query when the set's game is loaded
    or remembered and the sets of one kind are known."""
    from catalogue.product_urls import game_slug as remembered

    game_slug = game_slug or (product_set.game.slug if "game" in product_set._state.fields_cache
                              else remembered(product_set.game_id))
    slug = slug_for(game_slug, code)
    if not slug or code_for(game_slug, product_set.slug):
        return ""
    if (one_kind_sets() if one_kind is None else one_kind).get(product_set.pk) == code:
        return reverse("web:set", args=[game_slug, product_set.slug])
    return reverse("web:product", args=[game_slug, product_set.slug, slug])


def set_kinds(product_set=None, game=None):
    """{(set id, code)} of every set and kind with a product on the site (a set's page of that kind exists: no empty
    pages), for ``product_set``, ``game`` or every live game. One query."""
    products = Product.objects.active().exclude(product_set=None).exclude(product_type=Product.Type.OTHER)
    if product_set is not None:
        products = products.filter(product_set=product_set)
    elif game is not None:
        products = products.filter(game=game)
    else:
        products = products.filter(game__is_active=True)
    return set(products.order_by().values_list("product_set_id", "product_type").distinct())


def search_words(game_slug, code):
    """The kind as the page heads, titles and describes it (SEARCH_WORDS), else its plural: "card tins" for Pokémon's
    tins, "booster boxes"."""
    words = plural(game_slug, code)
    return SEARCH_WORDS.get((game_slug, words), words)


def heading(game, code):
    """The page's heading as people search it: "Digimon booster boxes", "Pokémon card tins"."""
    return f"{game.display_short} {search_words(game.slug, code)}"


def sitemap_pages():
    """[(game, code)] for every kind with PAGE_LEAST products or more on the site, its address not taken by a set, the
    game's name order. The games carry their id, slug and name only. Two queries."""
    from catalogue.models import Game

    rows = (Product.objects.active().filter(game__is_active=True).exclude(product_type=Product.Type.OTHER)
            .order_by().values("game_id", "game__slug", "game__name", "product_type").annotate(n=Count("pk"))
            .filter(n__gte=PAGE_LEAST))
    taken = set(ProductSet.objects.filter(game__is_active=True).values_list("game_id", "slug"))
    found = []
    for row in rows:
        slug = slug_for(row["game__slug"], row["product_type"])
        if slug and (row["game_id"], slug) not in taken:
            found.append((Game(pk=row["game_id"], slug=row["game__slug"], name=row["game__name"]), row["product_type"]))
    found.sort(key=lambda pair: (pair[0].name, pair[1]))
    return found
