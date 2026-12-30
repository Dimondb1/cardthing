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
- A search's page (views.search_kept), since 21 Dec 2026: RIPRAPTOR_PAGE_CACHE_SECONDS, each visitor of the copy
  given their own token to count the search with (own_search).
- A product's page, the watchlist, Rip's own lists, every form and every page that sets a cookie: never.
- The visitor's own browser may reuse any page kept here for RIPRAPTOR_BROWSER_CACHE_SECONDS (a minute).

Nobody waits for a page to be built again (the owner's server log, 21 Dec 2026: the home page took 0.4 to 1.1 seconds
on the live server, since at under one visit a minute its two-minute copy had nearly always run out, so most visitors
had it built for them; a list page 0.75). While RIPRAPTOR_PAGE_REFRESH_BEHIND is on, a copy past its time above is
still given to the visitor at once, and a fresh one is built behind them in this process (refresh_behind), for the
next. A copy is never given older than OLDEST of RIPRAPTOR_PAGE_CACHE_SECONDS (twelve minutes), and a list's copy is
built again from half its time, so a page opened at least every eleven minutes never makes anyone wait. Only a
person's visit starts a build; a bot is given the copy and no more. The owner chose it, told the prices on these
pages can be about ten minutes behind our records, which are themselves read from each shop every three hours; a
product's page is never kept.

The jobs build a game's page of one kind of product again only when what it shows has changed (web/page_changes.py).
"""

import hashlib
import logging
import threading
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

logger = logging.getLogger(__name__)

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


# A copy is given to visitors until it is this much of RIPRAPTOR_PAGE_CACHE_SECONDS old (twelve minutes), while one
# past its time is being built again behind them; the jobs build a warmed page again from WARM_AT of it (eight
# minutes), which at a run every five minutes is every other run, as before, with the copy never running out between.
OLDEST = 1.2
WARM_AT = 0.8
BUSY_SECONDS = 90        # how long one build behind a visitor may hold its mark before another may start


def behind():
    """Whether a copy past its time is still served while it is built again (off in the tests, where a page is built
    in the request that asks, as before)."""
    return bool(getattr(settings, "RIPRAPTOR_PAGE_REFRESH_BEHIND", False))


def kept_for(period=None):
    """Seconds a page's copy is good for: RIPRAPTOR_PAGE_CACHE_SECONDS, or its own ``period`` when shorter."""
    return min(period, seconds()) if period else seconds()


def refresh_at(period=None):
    """The age from which a visit has the page built again behind it: its time, or half a list's, whichever is less."""
    return min(kept_for(period), seconds() / 2)


def oldest():
    return seconds() * OLDEST


def age_of(found, now=None):
    """Seconds since a kept copy was built (one kept before copies carried the time counts as just built)."""
    return max(0.0, (time.time() if now is None else now) - found.get("at", time.time()))


def ready(request):
    """Whether a kept copy of the page ``request`` asks for can be given now, so answering it costs next to nothing."""
    if request.method not in ("GET", "HEAD") or not on() or seasons.PREVIEW in request.GET or look.PREVIEW in request.GET \
            or not keepable(request):
        return False
    found = cache.get(page_key(request.get_full_path(), request.get_host().lower(), request.scheme))
    return found is not None and (not behind() or age_of(found) <= oldest())


def due(path):
    """Whether the jobs should build the page at ``path`` now (web.warming): none is kept, or the copy is WARM_AT of
    the page seconds old or more, so it is replaced before it runs out."""
    host, scheme = warm_host()
    found = cache.get(page_key(path, host, scheme))
    return found is None or age_of(found) >= seconds() * WARM_AT


def keep_on(path, mark, longest):
    """Keep the copy of the page at ``path`` as if built now, when it was built with this same ``mark`` of what it
    shows (web/page_changes.py) less than ``longest`` seconds ago. Returns whether it was: if not, build it again."""
    host, scheme = warm_host()
    key = page_key(path, host, scheme)
    found = cache.get(key)
    if found is None or not mark or found.get("mark") != mark:
        return False
    built = found.get("built", found["at"])
    if not 0 <= time.time() - built < longest:
        return False
    cache.set(key, {**found, "built": built, "at": time.time()}, oldest() if behind() else kept_for())
    return True


def keep(key, response, nonce, period=None, mark=""):
    """Keep a built page under ``key``: only a 200, never with cookies to set. Returns whether it was kept. ``mark``
    says what the page showed when the jobs built it (keep_on)."""
    if response.status_code != 200 or response.cookies or getattr(response, "streaming", False):
        return False
    headers = [(name, value) for name, value in response.items() if name.lower() != "set-cookie"]
    found = {"body": response.content, "headers": headers, "nonce": nonce, "at": time.time()}
    if mark:
        found["mark"] = mark
    search = getattr(response, "kept_search", None)
    if search:
        found["search"] = search      # a search's page: the token it was built with (own_search)
    cache.set(key, found, oldest() if behind() else kept_for(period))
    return True


def own_search(found, body, request):
    """A kept search page for this visitor: the token the copy was built with (catalogue.insights.hold_search) is
    replaced by one of their own, so the page's report that it was shown counts their search once, as when every
    search was built for its visitor. A bot runs no script and reports nothing, so it is handed the copy as it is."""
    search = found.get("search")
    if not search or not by_a_person(request):
        return body
    from catalogue import insights

    token = insights.hold_search(search["query"], search["results"])
    return body.replace(search["token"].encode(), token.encode()) if token else body


def by_a_person(request):
    """Whether the request names a browser (catalogue.response_times.caller_of): a bot, a script that says it is one
    and the jobs' own builds never start a page's build behind them."""
    from catalogue import response_times

    return response_times.caller_of(request.META.get("HTTP_USER_AGENT", "")) == response_times.BROWSER


_building = threading.Lock()     # one page at a time in this process, so a run of visits never piles builds up


def spawn(work):
    """Run ``work`` off the visitor's back. The tests swap this for a call in place."""
    threading.Thread(target=work, name="page-refresh", daemon=True).start()


def refresh_behind(view, request, args, kwargs, key, period=None):
    """Build the page the visitor was just given a kept copy of again, in a thread of this process, and keep it for
    the next visitor. One at a time in a process, and one at a time for a page across processes (a mark in the shared
    cache); a build that fails is logged and the copy stays until it runs out. The page is built for a visitor with
    nothing of their own, as the jobs build it (warm). Returns whether a build was started."""
    if not _building.acquire(blocking=False):
        return False
    mark = key + ":again"
    if not cache.add(mark, 1, BUSY_SECONDS):
        _building.release()
        return False
    path, host, secure, match = request.get_full_path(), request.get_host(), request.is_secure(), request.resolver_match

    def work():
        from django.db import connections

        try:
            again = RequestFactory(HTTP_HOST=host).get(path, secure=secure)
            again.user = AnonymousUser()
            again.csp_nonce = csp.nonce()
            again.resolver_match = match
            keep(key, view(again, *args, **kwargs), again.csp_nonce, period)
        except Exception:  # noqa: BLE001 - the visitor has their page; the next visit, or the jobs, try again
            logger.exception("Could not build %s again behind a visitor", path)
        finally:
            cache.delete(mark)
            connections.close_all()      # this thread's own connection to the database
            _building.release()

    spawn(work)
    return True


# The home page and Deals put a price beside a Buy button, so their copy's time is a fifth of a list's: a visit two
# minutes or more after it was built has it built again (behind the visitor, who is given the copy: see the top of
# this file). They were thought quick to build from the kept lists; on the live server the home page took 0.4 to 1.1
# seconds (21 Dec 2026), so both are warmed by the jobs as well (site_paths).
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
        # The jobs' own build (warm) replaces the copy: they ask because it is due, not to be handed it back.
        found = None if getattr(request, "page_rebuild", False) else cache.get(key)
        # The nonce on the page's scripts (ripraptor/csp.py) is this response's own: a kept page is served with a
        # fresh one written in where the one it was built with was.
        fresh = getattr(request, "csp_nonce", "")
        if found is not None and (not behind() or age_of(found) <= oldest()):
            body = found["body"]
            if found.get("nonce") and fresh:
                body = body.replace(found["nonce"].encode(), fresh.encode())
            response = HttpResponse(own_search(found, body, request))
            for name, value in found["headers"]:
                response[name] = value
            response[HEADER] = "cached"
            # Past its time: this visitor has the copy now, and the next has a fresh one (refresh_behind).
            if behind() and age_of(found) > refresh_at(period) and by_a_person(request):
                refresh_behind(view, request, args, kwargs, key, period)
            return for_browser(response)
        response = view(request, *args, **kwargs)
        if keep(key, response, fresh, period, mark=getattr(request, "page_mark", "")):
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


def warm(path, mark="", shared=None):
    """Build the page at ``path`` as a visitor would see it and keep it, whoever asks first. Returns True when
    a page was built and kept. ``mark`` is kept with it (keep_on). ``shared`` is a dict the pages of one run hand on
    to each other (views.kinds_held)."""
    host, scheme = warm_host()
    request = RequestFactory(HTTP_HOST=host).get(path, secure=scheme == "https")
    request.user = AnonymousUser()
    request.csp_nonce = csp.nonce()
    request.resolver_match = match = resolve(urlsplit(path).path)   # its query is read by the view (request.GET)
    request.page_rebuild = True     # built now and kept in place of any copy (cached_page)
    request.page_mark, request.page_shared = mark, shared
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


TYPE_PATHS_KEY = "page-cache-type-paths:v2"


def type_pages_kept():
    """[(address, game id, kind)] of each game's page of every product (kind feed.ALL) and its pages of one kind
    (web/type_pages.py: /games/pokemon/all-products/, /games/pokemon/booster-boxes/), kept warm like a game's page:
    where a game's All products link and a desktop's type tiles go, and where a search engine sends someone looking for
    "pokemon booster boxes". Built when asked, Pokémon's took up to two thirds of a second each, and most were asked
    for less than once a page's time (a speed review, 19 Dec 2026). Which pages they are is worked out once a page's
    time (two queries). None while off."""
    if not on():
        return []
    found = cache.get(TYPE_PATHS_KEY)
    if found is None:
        from . import feed, type_pages

        pages = type_pages.sitemap_pages()
        games = {game.pk: game for game, _code in pages}
        found = [(type_pages.all_url(game), game.pk, feed.ALL) for game in games.values()]
        found += [(path, game.pk, code) for path, game, code in
                  ((type_pages.url_for(game, code), game, code) for game, code in pages) if path]
        cache.set(TYPE_PATHS_KEY, found, seconds())
    return found


def type_paths():
    """The addresses of type_pages_kept."""
    return [path for path, _game_id, _code in type_pages_kept()]


def site_paths():
    """The pages every visit starts from or passes, kept warm like a game's page: the home page, Deals, Games (every
    game and its sets) and Drops (every set to come and just out), each a good part of a second to build. The home
    page and Deals joined them on 21 Dec 2026 (the top of this file). None while off."""
    from django.urls import reverse

    return [reverse("web:home"), reverse("web:deals"), reverse("web:games"), reverse("web:drops")] if on() else []


def warm_paths(games):
    """Every page kept warm (web.warming)."""
    return game_paths(games) + site_paths() + type_paths() + event_paths() + gift_paths()
