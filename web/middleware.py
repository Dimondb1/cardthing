"""Count public page views by kind and day. Nothing about the visitor is kept with the counts; their internet address
is held only while they are on the site, for the owner's Who is online page (catalogue/online.py).

One cookie is set, holding only "1", so a browser that comes back on another
day counts as a returning visitor. It carries no identifier.
"""

from django.http import HttpResponse

from catalogue.clicks import prefetching
from catalogue.insights import GUIDE_READ_PAGES, RETURN_COOKIE, RETURN_COOKIE_DAYS, is_bot, mark_guide_reader, record_view
from catalogue.models import DailyPageView

KINDS = {
    "home": DailyPageView.Kind.HOME,
    "product": DailyPageView.Kind.PRODUCT,
    "game": DailyPageView.Kind.GAME,
    "set": DailyPageView.Kind.SET,
    "all_products_page": DailyPageView.Kind.SET,   # page 2 on of /games/<game>/all-products/, counted with page 1
    "search": DailyPageView.Kind.SEARCH,
    "deck": DailyPageView.Kind.SWIPE,
    "deals": DailyPageView.Kind.DEALS,
    "drops": DailyPageView.Kind.NEW,   # /new/ is now a redirect here; the kind keeps its name for history
    "watchlist": DailyPageView.Kind.WATCHLIST,
    "games": DailyPageView.Kind.OTHER,
    "about": DailyPageView.Kind.OTHER,
    "terms": DailyPageView.Kind.OTHER,
    "list_shop": DailyPageView.Kind.OTHER,
    "guides": DailyPageView.Kind.GUIDE,
    "guide": DailyPageView.Kind.GUIDE,
    "guide_checklist": DailyPageView.Kind.GUIDE,
    "fair_price": DailyPageView.Kind.GUIDE,
}
KEYS = {"product": "slug", "game": "game_slug", "set": "set_slug", "guide": "slug", "guide_checklist": "slug"}
# Guides pages are one kind, keyed by guide; the checklist and the checker each under their own key.
PREFIXES = {"guide_checklist": "checklist/", "fair_price": "fair-price", "all_products_page": "all-products"}


def view_key(match):
    """The key a page view is counted under: the product, game, set or guide it shows."""
    return PREFIXES.get(match.url_name, "") + match.kwargs.get(KEYS.get(match.url_name, ""), "")


def set_kind_address(match):
    """Whether a product's address is a set's page of one kind (/games/<game>/<set>/<kind>/, views.set_kind_page): its
    second step is not a kind of the game and its last is. No query."""
    from . import type_pages

    if match.url_name != "product":
        return False
    game, kind, slug = (match.kwargs.get(name, "") for name in ("game", "kind", "slug"))
    return bool(game and kind and not type_pages.code_for(game, kind) and type_pages.code_for(game, slug))


def kind_and_key(match):
    """(DailyPageView kind, key) a page view counts under: a set's page of one kind counts as its set's page, never as a
    product's (its address has a product page's shape)."""
    if set_kind_address(match):
        return DailyPageView.Kind.SET, match.kwargs.get("kind", "")
    return KINDS[match.url_name], view_key(match)


class PageViewMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        match = getattr(request, "resolver_match", None)
        # Not a view: a page the browser fetched or rendered ahead of a tap (the speculation rules in base.html,
        # counted by views.note_api once it is shown) or a tab's list fetched by the page's own script (?pane=1).
        fetched_ahead = prefetching(request) or bool(request.GET.get("pane"))
        if (response.status_code == 200 and match and match.namespace == "web" and match.url_name in KINDS
                and not fetched_ahead):
            # A product page notes the shop it led with (views.product_detail), counted with the view.
            kind, key = kind_and_key(match)
            record_view(request, kind, key, lead=getattr(request, "lead_shop", None) if kind == KINDS["product"] else None)
            if request.method == "GET" and not is_bot(request) and RETURN_COOKIE not in request.COOKIES:
                response.set_cookie(
                    RETURN_COOKIE, "1", max_age=RETURN_COOKIE_DAYS * 24 * 3600,
                    httponly=True, samesite="Lax", secure=request.is_secure(),
                )
            if request.method == "GET" and match.url_name in GUIDE_READ_PAGES:
                mark_guide_reader(request, response)
        return response


# The refer a friend forms take an email address or a postal address: a body over this is refused before
# Django reads it, and before the CSRF check reads it either.
SMALL_FORM_PATHS = ("/refer/", "/r/")
SMALL_FORM_BYTES = 4096


class SmallFormMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST" and request.path.startswith(SMALL_FORM_PATHS):
            try:
                length = int(request.META.get("CONTENT_LENGTH") or 0)
            except ValueError:
                length = SMALL_FORM_BYTES + 1
            if length > SMALL_FORM_BYTES or request.META.get("HTTP_TRANSFER_ENCODING"):
                return HttpResponse(status=413)
        return self.get_response(request)


class OwnerEditsMiddleware:
    """The owner's changes leave the cached lists straight away.

    Visitors are served a cached list while the background jobs build it again (web.listcache), which can
    take from a few seconds to a few minutes. That suits price imports, not the owner hiding a product or
    fixing a price. A change the owner makes (any POST by a staff user, in Django Admin or on the site's
    owner pages) clears the lists hard: no visitor is served a copy built before it. The reader builds them
    on its next turn (a few seconds); a visitor who comes first builds them, or waits for the build already
    running, as for a missing list. The owner's own request does not build them, so a run of taps on Things
    to check stays quick.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method in ("GET", "HEAD", "OPTIONS") or not getattr(request, "user", None) \
                or not request.user.is_staff:
            return self.get_response(request)
        from web import listcache

        editing = listcache.owner_editing.set(True)
        try:
            return self.get_response(request)
        finally:
            listcache.owner_editing.reset(editing)


class ResponseTimeMiddleware:
    """Time each page the website serves, Admin and files left out, for the Server health page
    (catalogue/response_times.py). Near the top of the list, so the steps after it are in the time. Never makes a page
    wait: the time is added up in memory and written once a minute, as one line in a file."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from time import perf_counter

        from catalogue import response_times

        if response_times.own_check(request):
            # Search visibility reading the site as a crawler: Admin's own work, not Google's or OpenAI's.
            return self.get_response(request)
        started = perf_counter()
        response = self.get_response(request)
        response_times.record(request.path, (perf_counter() - started) * 1000,
                              agent=request.headers.get("User-Agent", ""), query=request.META.get("QUERY_STRING", ""),
                              match=getattr(request, "resolver_match", None),
                              kind=("away" if getattr(request, "bot_turned_away", None)
                                    else "held" if getattr(request, "address_held", False) else None))
        return response
