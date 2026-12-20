"""
The feed: the new home page, and the top of each game's page, while the owner's switch is on (web/look.py).

The marketing team's design of 4 Nov 2026 (site_redesign/README.md, "a Google Shopping style product feed with a game
bar at the bottom"), top to bottom: a title (Today's best prices, or the game's name), product type tiles each pictured
by a product of its kind in stock, Today's best deals (the deals with evidence on the most popular products, each
card saying why it is one), the Rip's Deals rail the usual home page has (the shops that pay a commission first, as
its disclosure says), the next drop with its pre-order price, and, fixed to the foot of a phone, the search box (by
voice too, where the browser can) and a bar of the games. The rails carry hidden spares so the visitor's own games
come first, worked out in the browser by interest.js as on the usual home page. Every price is a real delivered
price from the site's own offers, and a deal is only claimed where the data backs it: a verified 30-day low under
the month's average, or the next shop's confirmed delivered price, with the same rules every list uses
(catalogue/offers.summarise, Summary.is_deal). Nothing is measured against an RRP: the owner, 5 Nov 2026, "Don't
show RRP rip offs".

What reads every product is cached like the home page's other lists (web.listcache, built again by web.warming): the
rails in one entry for every game at once, the tile pictures hourly. A page then costs a handful of queries.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Q
from django.urls import reverse
from django.utils import timezone
from django.utils.http import urlencode

from catalogue import offers, pricing
from catalogue.models import FeaturedSettings, Game, Listing, OutboundClick, Product
from content import service as copy

from . import listcache, type_pages

RAILS_KEY = "web:feed-rails:v2"
# The first of the home page's rail on its own, for the Ask Rip popup on every page (today()): a small entry set
# with each build of the rails, so a page reads one card, never the rails.
TODAY_KEY = "web:ask-today:v1"
# Ask Rip's Quick insights on a desktop screen (web/rip_side.py): for each rail, its biggest saving after the first card
# and the shops with most of its deals, set with each build of the rails from the same cards, as Today's top deal is.
INSIGHTS_KEY = "web:ask-insights:v1"
TILES_KEY = "web:feed-tiles:v1"
TILES_SECONDS = 60 * 60
RAIL_SIZE = 12         # cards shown on a rail
RAIL_SPARES = 12       # more behind the home page's rails, hidden, for interest.js to bring the visitor's games forward
TILES_SHOWN = 8
ALL = "all"            # the first tile on a game's page: every type at once, so a set can be picked on its own
# The game bar's order: All first, then these by name, then the rest by size. Each game's icon in the sprite
# (web/templates/web/includes/feed_sprite.svg) is matched on its slug, so a renamed game keeps its icon.
BAR_ORDER = ("pokemon", "magic", "one-piece", "lorcana", "yu-gi-oh", "sports", "star-wars", "riftbound", "digimon",
             "dragon-ball", "flesh", "union-arena", "vanguard", "weiss")
ICONS = {"pokemon": "pokemon", "magic": "magic", "one-piece": "one-piece", "lorcana": "lorcana", "yu-gi-oh": "yugioh",
         "sports": "sports", "star-wars": "star-wars", "riftbound": "riftbound", "digimon": "digimon",
         "dragon-ball": "dragon-ball", "flesh": "flesh-and-blood", "union-arena": "union-arena", "vanguard": "vanguard",
         "weiss": "weiss-schwarz"}
# A desktop screen's row of games shows this many as buttons after All; the less popular ones (the bar's order) wait
# behind More (feed_dock.html marks them data-later, site.css hides them). Seven buttons fit a laptop's row with Ask
# Rip beside it, each name whole. Where the row has room for more (a wider screen, or Ask Rip folded away), feed.js
# brings in as many as fit at their own width and drops More once none are left (the owner, 9 Dec 2026: "if they can
# be shown they should be"). A phone's bar scrolls through them all.
DESK_BAR = 5
# The tiles' short labels, one a product type (a data label, so in code, as the stock states are).
TYPE_LABELS = {
    "booster_box": "Booster boxes", "booster_pack": "Booster packs", "elite_trainer_box": "ETBs", "bundle": "Bundles",
    "collection_box": "Collections", "deck": "Decks", "tin": "Tins", "gift_set": "Gift sets",
    "collector_booster_box": "Collector boxes", "collector_booster_pack": "Collector packs",
}


@dataclass
class Tile:
    code: str
    label: str
    product: object
    url: str
    current: bool = False   # the type the list under the tiles is filtered to; its link clears the filter
    count: object = None    # how many products of the type the list holds (views.kinds_in), on a list page only


@dataclass
class Card:
    """A product on a rail with the offers.Summary its deal was judged on: the card's label says why it is a deal
    from the summary (feed_card.html), so a changed wording in Admin shows without the rails being built again."""
    product: object
    summary: object


# The tiles ------------------------------------------------------------------------------------------------------

def tile_picks(fresh=False):
    """{"all": [(type, product pk, in stock)], "games": {game id: [...]}}, most stocked types first: for each game and
    across them, the product in stock of each type with a picture that the most shops sell, the cheapest of those.
    A product many shops stock is a mainstream one of its kind; the cheapest alone was a mis-typed accessory (a card
    display frame as the Booster boxes tile, 4 Nov 2026). One query over every product in stock, at most hourly,
    like the home page's type covers."""
    picks = None if fresh else cache.get(TILES_KEY)
    if picks is None:
        rows = (Product.objects.active().with_prices().filter(in_stock_count__gte=1)
                .exclude(product_type=Product.Type.OTHER).exclude(image="", image_url="")
                .order_by().values_list("game_id", "product_type", "pk", "lowest_known", "in_stock_count"))
        counts, best = {}, {}
        for game_id, kind, pk, price, shops in rows:
            order = (-shops, price is None, price or 0, pk)   # most shops; then a confirmed delivered price, cheapest
            for scope in (game_id, None):
                counts[(scope, kind)] = counts.get((scope, kind), 0) + 1
                if (scope, kind) not in best or order < best[(scope, kind)][0]:
                    best[(scope, kind)] = (order, pk)
        games = {}
        for (scope, kind), (_order, pk) in best.items():
            games.setdefault(scope, []).append((kind, pk, counts[(scope, kind)]))
        for found in games.values():
            found.sort(key=lambda row: (-row[2], row[0]))
        picks = {"all": games.pop(None, []), "games": games}
        cache.set(TILES_KEY, picks, TILES_SECONDS)
    return picks


def set_tile_rows(product_set):
    """[(type, product pk, products)] for the tiles once a set is chosen: only the types the set holds, most products
    first, each pictured by one of the set's own: one with a picture when it has one, and not one sold by the case
    or the carton (pictures.carton_named: its picture is as often the shipping carton) when another has a picture.
    One query."""
    from catalogue import pictures

    rows = (Product.objects.active().filter(product_set=product_set, product_type__in=list(TYPE_LABELS))
            .order_by("pk").values_list("product_type", "pk", "image", "image_url", "name"))
    found = {}
    for kind, pk, image, image_url, name in rows:
        rank = (not (image or image_url), pictures.carton_named(name))
        count, pick, best = found.get(kind, (0, pk, rank))
        if rank < best:
            pick, best = pk, rank
        found[kind] = (count + 1, pick, best)
    return sorted(((kind, pick, count) for kind, (count, pick, _rank) in found.items()),
                  key=lambda row: (-row[2], row[0]))


def tiles(game=None, current="", keep=None, all_label="", product_set=None):
    """The product type tiles for ``game`` (or every game): TILES_SHOWN at most, each pictured by a real product and
    opening the list of that type. A game's row leads with an All types tile (ALL, no picture: the four tiles icon),
    which opens the whole list, where a set can be picked on its own (the owner, 6 Nov 2026: "select all and then
    set, as if I wanted to find all the Delta Reign stuff available"). With ``current`` (the type the list is
    filtered to) that tile is marked and leads back out: to the page unfiltered, or, with a set kept, to all of that
    set. ``keep`` is a dict of parameters every tile's link carries on (the set). With ``product_set`` (the set
    chosen in the row above), only the set's own types, pictured by its own products (set_tile_rows). One query for
    the products."""
    if product_set is not None:
        rows = set_tile_rows(product_set)
    else:
        picks = tile_picks()
        rows = picks["games"].get(game.pk, []) if game is not None else picks["all"]
    rows = [row for row in rows if row[0] in TYPE_LABELS][:TILES_SHOWN]
    products = Product.objects.active().in_bulk([pk for _kind, pk, _n in rows]) if rows else {}
    base = game.get_absolute_url() if game is not None else reverse("web:search")
    clear = game.get_absolute_url() if game is not None else reverse("web:home")
    kept = {key: value for key, value in (keep or {}).items() if value}
    carried = "&" + urlencode(kept) if kept else ""
    # A game's tiles open clean addresses, never "?type=" (the owner, 12 Dec 2026): with a set chosen, the set's page
    # of the kind and All the set's own page; else the game's page of the kind. The home page's tiles across every
    # game open the search page's list as before.
    in_set = product_set if game is not None and product_set is not None else None
    # All types: the set's own page, or the game's page of every product (type_pages.all_url), a clean address.
    whole = in_set.get_absolute_url() if in_set is not None else type_pages.all_url(game) if game is not None else clear
    out_of_type = (in_set.get_absolute_url() if in_set is not None else clear) if game is not None else clear
    found = []
    if game is not None:
        found.append(Tile(ALL, all_label, None, clear if current == ALL else whole, current == ALL))
    for kind, pk, _n in rows:
        product = products.get(pk)
        if product is None:
            continue
        chosen = kind == current
        if in_set is not None:
            own_page = type_pages.set_kind_url(in_set, kind)
        elif game is not None:
            own_page = type_pages.url_for(game, kind) or base
        else:
            own_page = ""
        found.append(Tile(kind, TYPE_LABELS[kind], product,
                          out_of_type if chosen else own_page or f"{base}?type={kind}{carried}", chosen))
    return found


# The rails -------------------------------------------------------------------------------------------------------

def rails(fresh=False, candidates=None):
    """{game id or None: [Card]}: each game's Today's best deals and the home page's, cached together. ``fresh``
    and ``candidates`` as for the home page's lists (web.views.home_lists)."""
    from web import views

    return listcache.get_or_build(RAILS_KEY, lambda: build_rails(candidates), fresh=fresh,
                                  since=views.read_since(candidates))


def today():
    """The Ask Rip popup's Today's top deal (ask_sheet.html): the first card of the home page's Today's best deals as
    the rails were last built, from one small cache entry, so no page gains a query or reads the rails. None before the
    rails are first built, after the stale rule (web.listcache) has passed them by, or with no deal at all."""
    return cache.get(TODAY_KEY) or None


def click_counts(days=None):
    """{product pk: clicks through to a shop by people in the last ``days``} (RIPRAPTOR_TRENDING_DAYS, as the
    Trending list counts, catalogue.pricing.popular), in one query: what the site itself knows of what is popular."""
    since = timezone.now() - timedelta(days=days or settings.RIPRAPTOR_TRENDING_DAYS)
    rows = (OutboundClick.objects.people().filter(created_at__gte=since)
            .values("product").annotate(n=Count("id")).values_list("product", "n"))
    return dict(rows)


def build_rails(candidates=None):
    """The deals with evidence (offers.Summary.is_deal: a verified 30-day low clearly under the month's average, or a
    saving of at least offers.DEAL_PERCENT on a next shop in line with the market), the most popular products first:
    by clicks through to a shop this week, then the stronger evidence, then the more shops stocking it, so with no
    clicks to go on the rail is the strongest deals. The owner, 5 Nov 2026: "the best deals on the most popular
    products". Only a product in stock at a confirmed delivered price, with no sign of a wrong product link, and never
    one the Price check calls dearer than usual (Product.dear): the owner, 6 Nov 2026, after a box on the rail opened
    to a High price chip, "what am I supposed to believe?"."""
    from web import views

    products = (candidates or views.deal_candidates)()
    week_lows = views.lows_for(candidates, products)
    clicks = click_counts()
    good = []
    for product in products:
        summary = offers.summarise(product, week_lows)
        best = summary.best
        if (best is None or best.availability != Listing.Availability.IN_STOCK or not best.delivery_known
                or summary.suspect or not summary.is_deal or product.dear):
            continue
        shops = sum(1 for offer in product.offers if offer.availability == Listing.Availability.IN_STOCK)
        good.append(((-clicks.get(product.pk, 0), -summary.strength, -shops, product.name), product, summary))
    good.sort(key=lambda row: row[0])
    scopes = [None, *sorted({product.game_id for product in products})]
    chosen = {}
    for scope in scopes:
        # The home page's rail carries spares behind the shown cards (interest.js); a game's page needs none.
        size = RAIL_SIZE + RAIL_SPARES if scope is None else RAIL_SIZE
        chosen[scope] = [(product, summary) for _rank, product, summary in good
                         if scope is None or product.game_id == scope][:size]
    # The products as a list shows them (game, set, prices), in one query for every rail.
    groups = views.with_list_fields(*chosen.values())
    built = {scope: [Card(product, summary) for product, summary in group] for scope, group in zip(chosen, groups)}
    home = built.get(None) or []
    # Kept no longer than the rails may be served (web.listcache), so the popup's card is never older than they are.
    cache.set(TODAY_KEY, home[0] if home else "", listcache.max_stale())
    cache.set(INSIGHTS_KEY, rail_insights(built), listcache.max_stale())
    return built


def rail_insights(built):
    """{scope: {"saving": the card with the strongest evidence after the rail's first (which Today's top deal shows),
    "pack": (price a pack, card) for the deal with the lowest price a pack, or None when no deal's packs are known,
    "shops": [(shop, deals)] the three shops with most of the rail's shown deals}} for each rail with deals. All from
    the cards in hand: nothing is read."""
    from catalogue.contents import product_pack_price

    found = {}
    for scope, cards in built.items():
        shown = cards[:RAIL_SIZE]
        if not shown:
            continue
        rest = shown[1:]
        shops = {}
        packs = []
        for card in shown:
            name = card.summary.best.retailer.name
            shops[name] = shops.get(name, 0) + 1
            each = product_pack_price(card.summary.best.shown_price, card.product)
            if each is not None:
                packs.append((each, card))
        found[scope] = {
            "saving": max(rest, key=lambda card: card.summary.strength) if rest else None,
            "pack": min(packs, key=lambda item: item[0]) if packs else None,
            "shops": sorted(shops.items(), key=lambda item: (-item[1], item[0]))[:3],
        }
    return found


def insights(game=None):
    """Quick insights for ``game``'s rail or the home page's, from the cache alone (rail_insights): {} before the rails
    are built or once they have gone stale."""
    found = cache.get(INSIGHTS_KEY) or {}
    return found.get(game.pk if game is not None else None) or {}


def rail(game=None):
    """[Card] for ``game``'s rail or the home page's, from the cache: RAIL_SIZE to show, then the spares."""
    return rails().get(game.pk if game is not None else None, [])


def deals(game=None, shown=()):
    """([Card], spares) for the Rip's Deals rail: the home page's featured deals (web.views.featured_pick, which
    favours the shops that pay a commission, or takes only them with the owner's Featured deals setting) and the
    spares behind them, for ``game`` or any, less the products ``shown`` on the rail above. From the cache."""
    from web import views

    featured, _trending, spares = views.home_lists()
    keep = lambda product: product.pk not in shown and (game is None or product.game_id == game.pk)   # noqa: E731
    return ([Card(product, summary) for product, summary in featured if keep(product)],
            [Card(product, summary) for product, summary in spares if keep(product)])


# The drop and the bar ---------------------------------------------------------------------------------------------

def drop(game=None):
    """The next set a visitor can pre-order now, for ``game`` or any: the first of the cached Coming soon rows with a
    pre-order price, or None."""
    from web import views

    rows = views.coming_soon_sets(game, limit=None) if game is not None else views.home_coming_soon()
    return next((row for row in rows if row.preorder_count and row.best_id), None)


def icon_for(slug):
    """The sprite's icon for a game, matched on its slug; a game the sprite has no motif for shows the four tiles."""
    return next((icon for key, icon in ICONS.items() if key in slug), "all")


def games_with_products():
    """Every game with products, in the bar's order: BAR_ORDER by name, then the rest by size. One query."""
    found = list(
        Game.objects.filter(is_active=True)
        .annotate(product_count=Count("products", filter=Q(products__is_active=True)))
        .filter(product_count__gt=0)
    )

    def rank(game):
        place = next((i for i, key in enumerate(BAR_ORDER) if key in game.slug), len(BAR_ORDER))
        return (place, -game.product_count, game.name)

    return sorted(found, key=rank)


def games_bar(games=None):
    """The bar's items for ``games`` (games_with_products): All is the template's."""
    if games is None:
        games = games_with_products()
    return [{"slug": game.slug, "label": game.display_short, "icon": icon_for(game.slug), "picture": game.icon_url(),
             "url": game.get_absolute_url(), "later": index >= DESK_BAR} for index, game in enumerate(games)]


def context(request, game=None, kind="", keep=None, list_title="", product_set=None):
    """Everything the feed's templates show for the home page (``game`` None), a game's page, or, with ``kind`` a
    product type (or ALL on a game's page), the list filtered to that type: then only the tiles show, the chosen one
    marked and the row stuck to the top, and the list sits right under them with the type as its heading (or
    ``list_title``: the set's name, when a set alone narrows a game's whole list), so the feed's title is left out.
    ``keep`` and ``product_set`` as for tiles()."""
    from web import views

    store = copy.for_request(request)
    filtered = kind in TYPE_LABELS or (kind == ALL and game is not None)
    if filtered:
        shown, spares, deal_rows, deal_spares = [], [], [], []
    else:
        cards = rail(game)
        shown, spares = cards[:RAIL_SIZE], cards[RAIL_SIZE:]
        deal_rows, deal_spares = deals(game, {card.product.pk for card in cards})
    games = games_with_products()
    if game is not None:
        title = game.name
        rail_url = f"{reverse('web:deals')}?game={game.slug}"
        search_hint = copy.get("feed.search.placeholder_game", store=store, game=game.display_short)
    else:
        title = copy.get("feed.title", store=store)
        rail_url = reverse("web:deals")
        search_hint = copy.get("feed.search.placeholder", store=store)
    return {
        "game": game, "show_game": game is None, "title": title, "show_title": not filtered,
        "shops": pricing.shops_compared() if not filtered else 0,
        # Filtered to a type: the list's heading is the tile's label, and Clear leads back to the page unfiltered.
        "filtered": filtered, "kind": kind if filtered else "",
        "list_title": list_title or (copy.get("browse.all.title", store=store) if kind == ALL else TYPE_LABELS.get(kind, "")),
        # The quiet hints each landing gets (feed.js): by the game bar and the tiles on the home page, by the sets and
        # the tiles on a game's page; none on a filtered list, where the tiles get theirs once a set is picked.
        "hints": ("home" if game is None else "game") if not filtered else "",
        "clear_url": game.get_absolute_url() if game is not None else reverse("web:home"),
        "tiles": tiles(game, current=kind, keep=keep, all_label=copy.get("feed.tiles.all", store=store),
                       product_set=product_set),
        "rail": shown, "rail_spares": spares,
        "rail_title": copy.get("feed.rail.deals", store=store), "rail_url": rail_url,
        "deals": deal_rows, "deals_spares": deal_spares,
        "deals_paying_only": FeaturedSettings.current().paying_only if deal_rows else False,
        "drop": None if filtered else drop(game), "games": games_bar(games), "more": len(games) > DESK_BAR,
        "interest_games": views.interest_lexicon(games), "search_hint": search_hint, "today": date.today(),
    }
