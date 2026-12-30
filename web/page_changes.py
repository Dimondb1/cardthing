"""
Whether what a kept page shows has changed since it was built, so the jobs build it again only when it has.

The jobs (web.warming) built every game's pages of one kind of product again every ten minutes, whether or not a price
on them had moved: 132 pages of the 149 kept warm, three quarters of the processor time warm_pages took on a full-size
copy of the site (30 Dec 2026). warm_pages was itself the largest scheduled job on the live server. The owner: "lets
make the background jobs lighter".

Now each of those pages is kept with a mark (marks) of what it shows: its kind's products, their shops' prices and
stock, when any of them last changed, and the parts beside the list that carry a price. When its copy is due and the
mark is still the same, the copy is kept on (pagecache.keep_on) instead of being built again. So a price that has
changed reaches the page when it always did, and only a page with nothing new on it is spared.

What a mark leaves out (a new set logo, the times beside unchanged prices, the order sets are offered in) waits for
RIPRAPTOR_PAGE_UNCHANGED_SECONDS, half an hour, after which a page is built again whatever its mark says. 0 builds
every page every time, as before. Two queries a run for every page's mark, however many pages.
"""

import hashlib

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, F, Max, Q, Sum

from catalogue.models import Listing, Product

from . import compact, feed, listcache, pagecache


def longest():
    """The age past which a page is built again though nothing on it changed."""
    return settings.RIPRAPTOR_PAGE_UNCHANGED_SECONDS


def on():
    return pagecache.on() and longest() > pagecache.seconds()


def card_mark(card):
    """What a deal beside a list says: the product, its price, its shop and why it is a deal."""
    if not card:
        return None
    best = card.summary.best
    return (card.product.pk, card.product.name, best.shown_price, best.retailer_id, card.summary.saving,
            card.summary.under, card.summary.low_deal)


def beside(game_id):
    """What stands beside a game's lists with a price in it (web/rip_side.py, the Ask Rip sheet), from the caches the
    page itself reads: today's top deal, the biggest saving, the cheapest pack, the busiest shops, the wanted set."""
    found = (cache.get(feed.INSIGHTS_KEY) or {}).get(game_id) or {}
    pack = found.get("pack")
    rows = ((compact.peek("wanted-sets") or {}).get("games") or {}).get(game_id) or []
    return (card_mark(feed.today()), card_mark(found.get("saving")), pack and (pack[0], card_mark(pack[1])),
            found.get("shops"), rows and (rows[0]["set"].pk, rows[0].get("pack")))


def marks():
    """{address: mark} for every page of pagecache.type_pages_kept. A mark is worked out before its page is built, so a
    price that changes during the build leaves the page due again, never counted as shown."""
    kinds = {}
    products = (Product.objects.active().order_by().values_list("game_id", "product_type").annotate(
        listed=Count("pk"), edited=Max("updated_at"), bands=Sum("price_band"), sets=Max("product_set__updated_at"),
        bare=Count("pk", filter=Q(image="", image_url=""))))
    for game_id, kind, *figures in products:
        kinds[game_id, kind] = figures
    offers = (Listing.objects.buyable().filter(product__is_active=True).order_by()
              .values_list("product__game_id", "product__product_type").annotate(
                  offers=Count("pk"), which=Sum("pk"), delivered=Sum(F("price") + F("delivery_cost")),
                  changed=Max("changed_at"), stocked=Count("pk", filter=Q(availability=Listing.Availability.IN_STOCK)),
                  known=Count("pk", filter=Q(delivery_known=True)), sound=Count("pk", filter=Q(sanity=Listing.Sanity.OK))))
    for game_id, kind, *figures in offers:
        kinds.setdefault((game_id, kind), []).extend(figures)
    # The owner's edits in a run of them (listcache.mark_stale) change every page's mark, whatever was edited.
    edited = listcache.cleared().get("edited_at", 0)
    games, sides = {}, {}
    for (game_id, kind), figures in sorted(kinds.items()):
        games.setdefault(game_id, []).append((kind, figures))
    found = {}
    for path, game_id, code in pagecache.type_pages_kept():
        whole = games.get(game_id, [])
        if game_id not in sides:
            sides[game_id] = beside(game_id)
        # The tiles over every list say how many products each kind has.
        shows = (edited, sides[game_id], [(kind, figures[0]) for kind, figures in whole],
                 whole if code == feed.ALL else kinds.get((game_id, code)))
        found[path] = hashlib.sha256(repr(shows).encode()).hexdigest()[:20]
    return found


def forget_figures(changed):
    """Let go of the figures a game's pages share (views.shared_for_game) for the pages about to be built because what
    they show changed: kept ten minutes, they could put the old count on a page then kept for longer than that."""
    wanted = {(game_id, code): path for path, game_id, code in pagecache.type_pages_kept() if path in changed}
    names = {f"sets/{game_id}/" for game_id, _code in wanted}
    for (game_id, code), path in wanted.items():
        names |= {f"tabs{path}", f"typefaq/{game_id}/{code}",
                  f"stats/{game_id}" if code == feed.ALL else f"stats/{game_id}/{code}"}
    cache.delete_many([pagecache.key_for(f"game-shared/{name}") for name in names])
