"""
Ask Rip beside the page on a wide screen (the owner's brief of 26 Nov 2026: "an integrated desktop shopping assistant
rather than requiring users to leave their browsing experience", with suggestions "relevant to what the user is
browsing" and Quick insights from "existing calculated information"). What the panel adds to Ask Rip's own popup
(ask_sheet.html, ask_side.html, ask_insights.html), worked out for each page from what the page already has:

- suggestions: short questions about the list in view (its game, set and product type), each a plain link to an
  existing answer: Great value, Best for ripping, Lowest in 90 days, the Deals page. A tap costs Rip nothing; no
  question is sent to him unless typed.
- insights: the biggest saving on today's best deals after the first (which Today's top deal shows), the lowest
  price a pack among them, the set people want most, and the shops with most of today's best deals, all from the
  caches the home page's lists keep (feed.insights, compact.peek). A page never builds them: before they are built,
  the panel leaves them out.

No query, no request: the panel is drawn with the page, which the page cache keeps for visitors as it is.
"""

from django.urls import reverse

from catalogue.models import Game, Product, ProductSet
from content import service as copy

from . import compact, feed, type_pages


# The choices of the list in view that a question keeps, as its address names them: what is searched for, its game,
# kind and language, the price limit or band, and only what is in stock. A question changes the order or adds a
# switch; it never widens the list. A test of the site, 15 Dec 2026: on Rip's "ETBs under £50", "Show me the best
# value gave 878 all products including £153 and pre-orders. Keep game, type and price context".
KEPT = ("q", "game", "type", "set", "lang", "max", "price", "in_stock", "compared", "sport", "maker", "sold")


def kind_in(context):
    for name in ("type_chosen", "desk_kind", "product_type"):
        kind = context.get(name)
        if isinstance(kind, str) and kind in Product.Type.values:
            return kind
    request = context.get("request")
    kind = request.GET.get("type", "") if request is not None else ""
    return kind if kind in Product.Type.values else ""


def kept(context, *without):
    """[(name, value)] of the list's choices in the page's address (KEPT), in a fixed order, but ``without``."""
    request = context.get("request")
    if request is None:
        return []
    return [(name, request.GET[name]) for name in KEPT if name not in without and request.GET.get(name)]


def suggestions(context, store):
    """[(question, address)] about the list in view, or [] on a page that is not a list (a product's page has its own
    questions). Each address is the list in view with one thing added, its other choices kept (KEPT)."""
    from urllib.parse import urlencode

    # A list in the compact layout carries the dock (its search box and games); any other page has no list to ask about.
    if context.get("product") is not None or not (context.get("compact") or context.get("dock")):
        return []
    game = context.get("game")
    game = game if isinstance(game, Game) else None
    product_set = context.get("product_set")
    product_set = product_set if isinstance(product_set, ProductSet) else None
    kind = kind_in(context)
    if product_set is not None:
        # The set's page of the kind, a clean address (the owner, 12 Dec 2026), else the set's own.
        base = (type_pages.set_kind_url(product_set, kind) if kind else "") or product_set.get_absolute_url()
        keep = kept(context, "game", "set", "type")
    elif game is not None and kind and type_pages.url_for(game, kind):
        base, keep = type_pages.url_for(game, kind), kept(context, "game", "type")
    else:
        base = reverse("web:search")
        keep = [(name, value) for name, value in kept(context) if name not in ("game", "type")]
        # The game and kind of the page, where its address does not say them (a game's own page).
        keep = ([("game", game.slug)] if game is not None else []) + ([("type", kind)] if kind else []) + keep
        keep.sort(key=lambda item: KEPT.index(item[0]))

    def link(name, value):
        return f"{base}?{urlencode([item for item in keep if item[0] != name] + [(name, value)])}"

    if kind and game is not None:
        things = type_pages.plural(game.slug, kind)
    elif game is not None:
        things = copy.get("askrip.side.game_things", store=store, game=game.display_short)
    else:
        things = copy.get("askrip.side.things", store=store)
    found = [
        (copy.get("askrip.side.value", store=store, things=things), link("great", "on")),
        (copy.get("askrip.side.card", store=store, things=things), link("rip", "on")),
    ]
    if product_set is None:
        found.append((copy.get("askrip.side.low", store=store, things=things), link("sort", "low")))
    # The Deals page is every game's (it reads no game), so it is linked as it is: one page, one cache entry.
    found.append((copy.get("askrip.side.drops", store=store), reverse("web:deals")))
    return found


def in_view(context):
    """[(name, value)] of the list in view as the Ask popup's box sends it with what is typed (rip_list.on_list): its
    words, game, kind, language, price limit or band, and stock. [] on a page that is not a list."""
    if context.get("product") is not None or not (context.get("compact") or context.get("dock")):
        return []
    game = context.get("game")
    found = dict(kept(context))
    if isinstance(game, Game):
        found["game"] = game.slug
    kind = kind_in(context)
    if kind:
        found["type"] = kind
    return [(name, found[name]) for name in ("q", "game", "type", "lang", "max", "price", "in_stock") if found.get(name)]


def trending_set(game):
    """The set people want most now (compact.wanted_sets, from its cache alone), for ``game`` or any, or None."""
    wanted = compact.peek("wanted-sets")
    if not wanted:
        return None
    rows = wanted["games"].get(game.pk, []) if game is not None else wanted["all"]
    return rows[0] if rows else None


def panel(context):
    """What ask_side.html (the questions) and ask_insights.html draw: {"suggestions", "saving", "pack", "set",
    "shops"}."""
    request = context.get("request")
    store = copy.for_request(request) if request is not None else None
    game = context.get("game")
    game = game if isinstance(game, Game) else None
    found = feed.insights(game)
    return {
        "suggestions": suggestions(context, store),
        "saving": found.get("saving"),
        "pack": found.get("pack"),
        "shops": found.get("shops") or [],
        "set": trending_set(game),
    }
