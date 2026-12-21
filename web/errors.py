"""
Page not found, kept ready.

The owner's server log, 21 Dec 2026: 14.7 requests a minute, nearly half of everything asked of the website, were for
addresses the site has never had (probes for other sites' files, mostly), and each had the whole Page not found page
built for it: 116 ms on the live server, a ninth of the website's time. That page is the same for everyone, so it is
built once, kept like any page that is (web.pagecache), and the copy is handed to the rest with this response's own
nonce written in.

Only where it is the same for everyone: an address that matched nothing on the site (a view that says not found has
a page of its own to name, in data-page and the header), asked by a visitor who is not signed in, with no preview of
a look or a theme. Everything else is built as before, by Django's own view.
"""

import time

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponseNotFound
from django.views import defaults

from . import look, pagecache, seasons

KEY = "#not-found"      # no address starts with a hash, so no page's copy shares the key


def same_for_everyone(request):
    return (request.method in ("GET", "HEAD") and pagecache.on() and getattr(request, "resolver_match", None) is None
            and settings.SESSION_COOKIE_NAME not in request.COOKIES and seasons.PREVIEW not in request.GET
            and look.PREVIEW not in request.GET and pagecache.keepable(request))


def page_not_found(request, exception, template_name="404.html"):
    """Django's handler404 (ripraptor/urls.py): the kept copy where the page is the same for everyone, else built."""
    if not same_for_everyone(request):
        return defaults.page_not_found(request, exception, template_name)
    key = pagecache.page_key(KEY, request.get_host().lower(), request.scheme)
    fresh = getattr(request, "csp_nonce", "")
    found = cache.get(key)
    if found is not None:
        body = found["body"]
        if found.get("nonce") and fresh:
            body = body.replace(found["nonce"].encode(), fresh.encode())
        response = HttpResponseNotFound(body)
        response[pagecache.HEADER] = "cached"
        return response
    response = defaults.page_not_found(request, exception, template_name)
    if response.status_code == 404 and not response.cookies:
        cache.set(key, {"body": response.content, "nonce": fresh, "at": time.time()}, pagecache.seconds())
    return response
