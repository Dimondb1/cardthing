"""
Whole pages kept ready, so a tap on a game shows its page at once.

A game or set page at the live site's size takes a good part of a second to build: the counts for its
tabs, its sets and their stock, the cards and their prices (web.views._browse). Every visitor sees the
same page (nothing on it is theirs), so once built it is kept in the shared cache for
RIPRAPTOR_PAGE_CACHE_SECONDS and served from there, each tab's list and each set of filters under its own
address. Prices on a list can then be that many seconds behind the shops; the product page, the money
page, is never cached. warm_pages (web.warming) builds each game's own page before a visitor asks, so the
first tap of the day never pays either.

What is kept, and for how long (a test of the site, 15 Dec 2026: "cache public pages safely, prices still fresh,
explain cache strategy"):

- A game's, a set's and a price list's pages, Games, Drops, the weekly pages, Black Friday and the gift lists:
  RIPRAPTOR_PAGE_CACHE_SECONDS (ten minutes).
- The home page and Deals: MONEY_SECONDS (two minutes), since each puts a price beside a Buy button.
- A product's page, a search, the watchlist, every form and every page that sets a cookie: never.
- The visitor's own browser may reuse any page kept here for RIPRAPTOR_BROWSER_CACHE_SECONDS (a minute).
"""

import hashlib
import time
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache
from django.http import HttpResponse
from django.http.request import validate_host
from django.test import RequestFactory
from django.urls import resolve

from ripraptor import csp

from . import look, seasons

HEADER = "X-RipRaptor-Page"   # "cached" on a copy from the cache, so a check can tell
# Bumped by forget(): every page kept before it is then a miss, without a key to find and delete.
GENERATION_KEY = "page-cache-generation"


def seconds():
    return settings.RIPRAPTOR_PAGE_CACHE_SECONDS


def on():
    return seconds() > 0


def static_version():
    """The stylesheet's address in this process's copy of the static files (css/site.css under the name collectstatic
    gave it), part of every key. A page names the stylesheet of the version that built it, and a web server started
    before an update can send only the old one: on 20 Dec 2026 the web server was still the old version while pages
    kept by the new code named the new stylesheet, and it served them with no styles at all (the owner, of the
    Christmas gift tiles in the app: "help quick need this sorted"). Kept per version, a page is only ever served by
    the version that built it."""
    from django.templatetags.static import static

    try:
        return static("css/site.css")
    except ValueError:   # a manifest without it: one key for every version, as before
        return ""


def key_for(path):
    # Today's seasonal theme is part of the key: its art is in every page's header, so a page kept under one
    # theme is a miss once it ends or the owner switches themes off. So is the version of the static files
    # (static_version).
    theme = seasons.current()
    season = theme.key if theme else ""
    found = f"{cache.get(GENERATION_KEY, 0)}|{season}|{static_version()}|{path}"
    return "page:" + hashlib.sha256(found.encode()).hexdigest()[:40]


def forget():
    """Every kept page is a miss from now: the owner changed something and no visitor should see the page
    built before it (web.listcache.mark_stale with ``hard``)."""
    cache.set(GENERATION_KEY, time.time(), None)


def page_key(path, host, scheme):
    """A whole page's key. The page's own links (canonical, og:url, the breadcrumbs' JSON-LD) carry the address it
    was asked at, so a page is kept per host and scheme, and only for the site's own hosts (keepable)."""
    return key_for(f"{scheme}://{host}{path}")


def keepable(request):
    """Whether this request's page may be read from or kept in the cache: asked at one of the site's own hosts as
    named, without a port (Django lets ripraptor.com:1 through as ripraptor.com), or at the host pages are warmed
    for. Any other is built for that visitor alone, so no one can choose the address everyone else's copy names."""
    try:
        host = request.get_host()
    except Exception:   # DisallowedHost: Django answers it itself
        return False
    named = {h.lower() for h in settings.ALLOWED_HOSTS if h and not h.startswith(("*", "."))}
    return host.lower() in named or host.lower() == warm_host()[0].lower()


def has(path):
    host, scheme = warm_host()
    return cache.has_key(page_key(path, host, scheme))


# The home page and Deals put a price beside a Buy button, so their copy is kept a fifth as long as a list's: a
# price there is never more than two minutes behind our records. Both are quick to build from the kept lists
# (web.listcache), so no visitor waits for the rebuild.
MONEY_SECONDS = 120


def browser_seconds():
    return settings.RIPRAPTOR_BROWSER_CACHE_SECONDS


def for_browser(response):
    """Let the visitor's own browser reuse a page that is the same for everyone for a minute
    (RIPRAPTOR_BROWSER_CACHE_SECONDS): going back to the home page or a game's list then asks the server nothing.
    ``private``: only their browser, never a proxy between. A test of the site (15 Dec 2026) found every public
    page fetched again on every visit, since none said it could be kept. A page that says otherwise is left as is."""
    if browser_seconds() > 0 and not response.has_header("Cache-Control"):
        response["Cache-Control"] = f"private, max-age={browser_seconds()}"
    return response


def cached_page(view=None, *, period=None):
    """Keep the view's answer to a GET in the shared cache for RIPRAPTOR_PAGE_CACHE_SECONDS (or ``period``, when
    that is shorter), by its full address, and serve the copy to the next visitor. A HEAD is the same page without
    its body, so it is served and kept the same way. Only a 200 is kept, and never with cookies to set."""
    if view is None:
        return lambda inner: cached_page(inner, period=period)

    def wrapper(request, *args, **kwargs):
        # A staff preview of a seasonal theme (?theme=, web.seasons) or a look (?look=, web.look) is never kept or
        # served from the cache.
        if (request.method not in ("GET", "HEAD") or not on() or seasons.PREVIEW in request.GET or look.PREVIEW in request.GET
                or not keepable(request)):
            return view(request, *args, **kwargs)
        key = page_key(request.get_full_path(), request.get_host().lower(), request.scheme)
        found = cache.get(key)
        # The nonce on the page's scripts (ripraptor/csp.py) is this response's own: a kept page is served with a
        # fresh one written in where the one it was built with was.
        fresh = getattr(request, "csp_nonce", "")
        if found is not None:
            body = found["body"]
            if found.get("nonce") and fresh:
                body = body.replace(found["nonce"].encode(), fresh.encode())
            response = HttpResponse(body)
            for name, value in found["headers"]:
                response[name] = value
            response[HEADER] = "cached"
            return for_browser(response)
        response = view(request, *args, **kwargs)
        if response.status_code == 200 and not response.cookies and not getattr(response, "streaming", False):
            headers = [(name, value) for name, value in response.items() if name.lower() != "set-cookie"]
            kept_for = min(period, seconds()) if period else seconds()
            cache.set(key, {"body": response.content, "headers": headers, "nonce": fresh}, kept_for)
            for_browser(response)
        return response

    wrapper.__name__, wrapper.__doc__, wrapper.__wrapped__ = view.__name__, view.__doc__, view
    return wrapper


def warm_host():
    """The host a warmed page is built for, so its own links (canonical, share) carry the site's address: the
    one in RIPRAPTOR_SITE_URL when it is allowed, else the first allowed host."""
    site = urlsplit(settings.RIPRAPTOR_SITE_URL)
    host = site.hostname or ""
    if host and validate_host(host, settings.ALLOWED_HOSTS):
        return host, site.scheme or "https"
    named = [h for h in settings.ALLOWED_HOSTS if h and not h.startswith(("*", "."))]
    return (named[0] if named else "localhost"), "https"


def warm(path):
    """Build the page at ``path`` as a visitor would see it and keep it, whoever asks first. Returns True when
    a page was built and kept."""
    host, scheme = warm_host()
    request = RequestFactory(HTTP_HOST=host).get(path, secure=scheme == "https")
    request.user = AnonymousUser()
    request.csp_nonce = csp.nonce()
    request.resolver_match = match = resolve(urlsplit(path).path)   # its query is read by the view (request.GET)
    response = match.func(request, *match.args, **match.kwargs)
    return response.status_code == 200 and response.get(HEADER) != "cached"


def game_paths(games):
    """The pages kept warm: each game's own page, the one a tap from the home page opens, and in the compact layout the
    page with every set of a game with more than its own page lists (web/compact.py every_sets_url), so its Show all
    answers at once. Only the count of each game's sets is read, never the list. None while off."""
    if not on():
        return []
    from . import compact

    compact_layout = look.compact_on()
    paths = []
    for game in games:
        paths.append(game.get_absolute_url())
        count = compact.sets_count(game) if compact_layout else None
        if count is not None and count > compact.SETS_SHOWN:
            paths.append(compact.every_sets_url(game))
    return paths


def event_paths():
    """The hub of each sale while its pages list drops (web/black_friday.py: Black Friday's, the Boxing Day sales'),
    kept warm like a game's page: its first visitor, and every switch flicked on it, finds its deals already read.
    None while off or out of season."""
    from django.urls import reverse

    from . import black_friday

    if not on():
        return []
    return [reverse(f"web:{sale.hub}") for sale in black_friday.SALES if black_friday.season(sale=sale).showing]


def gift_paths():
    """The Christmas gift lists the home page's tiles open (web/gifts.py), while the Christmas theme shows: kept warm
    like a game's page, so a tap on a tile never waits for every product on the site to be sorted. Only the home
    page's, the lists over every game: a game's own tiles narrow to one game and are kept once a visitor opens one.
    None while off or out of season."""
    from . import gifts

    theme = seasons.current()
    if not on() or theme is None or theme.key != "christmas":
        return []
    return [gifts.url(gift) for _tab, listed in seasons.gift_tabs() for gift in listed]


TYPE_PATHS_KEY = "page-cache-type-paths"


def type_paths():
    """Each game's page of every product and its pages of one kind (web/type_pages.py: /games/pokemon/all-products/,
    /games/pokemon/booster-boxes/), kept warm like a game's page: where a game's All products link and a desktop's
    type tiles go, and where a search engine sends someone looking for "pokemon booster boxes". Built when asked,
    Pokémon's took up to two thirds of a second each, and most were asked for less than once a page's time (a speed
    review, 19 Dec 2026). Which pages they are is worked out once a page's time (two queries). None while off."""
    if not on():
        return []
    found = cache.get(TYPE_PATHS_KEY)
    if found is None:
        from . import type_pages

        pages = type_pages.sitemap_pages()
        games = {game.pk: game for game, _code in pages}
        found = [type_pages.all_url(game) for game in games.values()]
        found += [path for path in (type_pages.url_for(game, code) for game, code in pages) if path]
        cache.set(TYPE_PATHS_KEY, found, seconds())
    return found


def site_paths():
    """The pages every visit starts from or passes, kept warm like a game's page: Games (every game and its
    sets) and Drops (every set to come and just out), each a good part of a second to build. The home page and
    Deals are kept too (MONEY_SECONDS) but not warmed: they build in a twentieth of a second from the kept lists.
    None while off."""
    from django.urls import reverse

    return [reverse("web:games"), reverse("web:drops")] if on() else []


def warm_paths(games):
    """Every page kept warm (web.warming)."""
    return game_paths(games) + site_paths() + type_paths() + event_paths() + gift_paths()
