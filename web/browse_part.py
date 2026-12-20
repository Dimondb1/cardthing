"""
Lighter list loads (the owner, 20 Dec 2026, of the switches above a list: "Sliders take too long to respond ... Can
filters react quicker?"). A switch, a type or a filter on a list page changes the list in place (static/js/browse.js),
which fetched the whole page, about 150 KB of HTML (31 KB on the wire), to use the list in it, about 60 KB (6 KB on the
wire). browse.js now asks with the header X-Browse-Part: list, and the page it gets holds only what it uses: the title,
the list (<div data-browse>), the parts that follow the list elsewhere on the page (data-browse-also) and the dock at the
foot (the games and the search box's hint follow the list). The templates mark each with a pair of comments, so the
parts are cut from the page as rendered, or as the page cache keeps it, without parsing it.

A page with no list, an error or anything but HTML goes as it is. Every page with a list says it differs by the header
(Vary), so no cache hands one answer for the other. Without the header (no script, a crawler, a full load) nothing
changes.
"""

import re

from django.utils.cache import patch_vary_headers

HEADER = "X-Browse-Part"
META = "HTTP_X_BROWSE_PART"
ASKED = "list"
LIST = "<!--rr-browse-->"
# The parts browse.js uses, in the order it finds them: the dock, the list, the parts that follow the list.
MARKS = (("<!--rr-dock-->", "<!--/rr-dock-->"), (LIST, "<!--/rr-browse-->"), ("<!--rr-also-->", "<!--/rr-also-->"))
TITLE = re.compile(r"<title>.*?</title>", re.S)


def part_of(html):
    """The parts of a list page that browse.js puts on screen, as a page of their own, or None for a page with no
    list."""
    if LIST not in html:
        return None
    found = ["<!doctype html>"]
    title = TITLE.search(html)
    if title:
        found.append(title.group(0))
    for begin, end in MARKS:
        at = 0
        while True:
            start = html.find(begin, at)
            if start < 0:
                break
            stop = html.find(end, start)
            if stop < 0:
                break
            stop += len(end)
            found.append(html[start:stop])
            at = stop
    return "".join(found)


class BrowsePartMiddleware:
    """Answer browse.js's X-Browse-Part: list with the list's parts alone (part_of). Last in MIDDLEWARE, so it sees the
    view's page first, the page cache's included, before anything else times, compresses or sizes it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (response.status_code != 200 or getattr(response, "streaming", False)
                or not response.get("Content-Type", "").startswith("text/html")):
            return response
        charset = response.charset or "utf-8"
        if LIST.encode(charset) not in response.content:
            return response
        patch_vary_headers(response, (HEADER,))
        if request.method == "GET" and request.META.get(META) == ASKED:
            response.content = part_of(response.content.decode(charset, errors="replace")).encode(charset)
            if response.has_header("Content-Length"):
                response["Content-Length"] = str(len(response.content))
        return response
