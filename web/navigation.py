"""
The games for the header's Games menu on a desktop screen (header.html; the owner, 9 Nov 2026, on the desktop site: "Do
not present 14 tiny game icons stretching across the screen"), read from the shared cache alone so no page gains a
query, like the refer link and the site's look. Pages that read the games anyway (the compact layout's dock, the
feed) put them there, and so does warm_pages every few minutes; with none kept the menu offers All games alone.
"""

from django.core.cache import cache

KEY = "nav:games:v1"
SECONDS = 60 * 60


def remember(games):
    """Keep ``games`` (feed.games_with_products: active games with products, in the bar's order) for the menu."""
    from . import feed

    found = [{"name": game.name, "label": game.display_short, "slug": game.slug, "url": game.get_absolute_url(),
              "icon": feed.icon_for(game.slug), "picture": game.icon_url(),
              "products": getattr(game, "product_count", None)} for game in games]
    cache.set(KEY, found, SECONDS)
    return found


def games():
    """The games kept for the menu, or [] when none are."""
    return cache.get(KEY) or []


def site_dock(request, kept):
    """The search box and games at the foot of a phone (feed_dock.html) for a page that has none of its own: the
    watchlist, Find with Rip, the guides and the rest. The app's testers, 10 Dec 2026: "The bottom search bar and game
    tabs move to the top or disappear on some pages"; the owner the same day: every phone page. Made from the games
    ``kept`` for the header's menu (games()), so no page gains a query; None outside the compact layout or with no
    games kept, where the header's own search box stays. A page says it has its own dock, or wants none, by emptying
    base.html's dock block."""
    from content import service as copy

    from . import look

    if not kept or look.mode(request) != look.COMPACT:
        return None
    return {"site": True, "game": None, "more": False, "hints": "",
            "search_hint": copy.get("feed.search.placeholder", store=copy.for_request(request)),
            "games": [{"slug": game["slug"], "label": game["label"], "icon": game["icon"],
                       "picture": game.get("picture", ""), "url": game["url"], "later": False} for game in kept]}
