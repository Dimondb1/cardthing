"""
Whole pages kept ready, so a tap on a game shows its page at once.

A game or set page at the live site's size takes a good part of a second to build: the counts for its
tabs, its sets and their stock, the cards and their prices (web.views._browse). Every visitor sees the
same page (nothing on it is theirs), so once built it is kept in the shared cache for
RIPRAPTOR_PAGE_CACHE_SECONDS and served from there, each tab's list and each set of filters under its own
address. Prices on a list can then be that many seconds behind the shops; the product page, the money
page, is never cached. warm_pages (web.warming) builds each game's own page before a visitor asks, so the
first tap of the day never pays either.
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


def key_for(path):
    # Today's seasonal theme is part of the key: its art is in every page's header, so a page kept under one
    # theme is a miss once it ends or the owner switches themes off.
    theme = seasons.current()
    season = theme.key if theme else ""
    return "page:" + hashlib.sha256(f"{cache.get(GENERATION_KEY, 0)}|{season}|{path}".encode()).hexdigest()[:40]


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


def cached_page(view):
    """Keep the view's answer to a GET in the shared cache for RIPRAPTOR_PAGE_CACHE_SECONDS, by its full
    address, and serve the copy to the next visitor. Only a 200 is kept, and never with cookies to set."""
    def wrapper(request, *args, **kwargs):
        # A staff preview of a seasonal theme (?theme=, web.seasons) or a look (?look=, web.look) is never kept or
        # served from the cache.
        if (request.method != "GET" or not on() or seasons.PREVIEW in request.GET or look.PREVIEW in request.GET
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
            return response
        response = view(request, *args, **kwargs)
        if response.status_code == 200 and not response.cookies and not getattr(response, "streaming", False):
            headers = [(name, value) for name, value in response.items() if name.lower() != "set-cookie"]
            cache.set(key, {"body": response.content, "headers": headers, "nonce": fresh}, seconds())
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
    """The pages kept warm: each game's own page, the one a tap from the home page opens. None while off."""
    return [game.get_absolute_url() for game in games] if on() else []


def event_paths():
    """The Black Friday hub while its season shows (web/black_friday.py), kept warm like a game's page: its first
    visitor, and every switch flicked on it, finds its deals already read. None while off or out of season."""
    from django.urls import reverse

    from . import black_friday

    return [reverse("web:black_friday")] if on() and black_friday.season().showing else []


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


def warm_paths(games):
    """Every page kept warm (web.warming)."""
    return game_paths(games) + event_paths() + gift_paths()
