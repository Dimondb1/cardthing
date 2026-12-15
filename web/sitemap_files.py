"""
The sitemaps, built in the background and served from a kept copy. Search Console, 14 Dec 2026 (the owner's note): Google
"could not fetch" /sitemap.xml. It was built afresh for each request, about 11,000 addresses and nine seconds of the
processors, and that time counted against the search engines' share (web/bot_limit.py), so a fetch could be asked to
come back in two minutes (503, Retry-After 120) or take long enough to be given up on.

Now warm_pages (cron, every five minutes) builds every part at most every EVERY: the whole list (/sitemap.xml), the index
of the parts by kind of page (/sitemap-index.xml) and each part (/sitemap-<kind>.xml), reading each kind's addresses
once for all three. Each is kept gzipped in a file in the cache folder, which both website processes read, and replaced
whole, so a fetch never sees half a file. A fetch is a file read: gzipped as kept to anything that accepts gzip (Google
does), unpacked for anything that does not. A copy older than EVERY is still served while the next is built; with no
copy yet (just after an install), the fetch builds them. The sitemaps and robots.txt are always answered, whoever asks
(bot_limit.ALWAYS), as they now cost nothing.

While pages are not kept (the tests, a development copy) every fetch is built from the request, as before, so the
addresses carry the request's own host.
"""

import gzip
import os
import tempfile
import time
from datetime import timedelta
from email.utils import formatdate
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.http import Http404, HttpResponse

EVERY = timedelta(minutes=30)   # a kept copy is built again once it is this old
INDEX = "index"
WHOLE = "whole"
CONTENT_TYPE = "application/xml"
# As Django's sitemap views say it (django.contrib.sitemaps.views.x_robots_tag): the sitemap itself is not a page.
ROBOTS = "noindex, noodp, noarchive"


def folder():
    return Path(settings.RIPRAPTOR_CACHE_DIR) / "sitemaps"


def path_for(name):
    return folder() / f"{name}.xml.gz"


def kept(name):
    """The kept copy of ``name`` (WHOLE, INDEX or a kind of page) gzipped, with when it was built, or (None, None)."""
    try:
        path = path_for(name)
        return path.read_bytes(), path.stat().st_mtime
    except OSError:
        return None, None


def age(now=None):
    """Seconds since the whole list was last built, or None before it ever was."""
    _data, built = kept(WHOLE)
    return None if built is None else (now or time.time()) - built


def due(now=None):
    seconds = age(now)
    return seconds is None or seconds >= EVERY.total_seconds()


def site_request(path):
    """A request for ``path`` on the site's own address, as Google makes it, for building the files away from one."""
    from django.test import RequestFactory

    site = urlsplit(settings.RIPRAPTOR_SITE_URL)
    return RequestFactory().get(path, HTTP_HOST=site.netloc, secure=site.scheme == "https")


def live_sitemaps():
    """{kind: its Sitemap with its addresses read once}, for the kinds with any (as views.sitemap_index leaves an empty
    kind out)."""
    from .sitemaps import SITEMAPS

    live = {}
    for name, site in SITEMAPS.items():
        site = site()
        found = list(site.items())
        if found:
            site.items = lambda found=found: found
            live[name] = site
    return live


def render(response):
    response.render()
    return response.content


def build():
    """Build every part and keep each in its file. Returns {name: bytes of XML}. Each kind's addresses are read once."""
    from django.contrib.sitemaps.views import index, sitemap

    live = live_sitemaps()
    found = {WHOLE: render(sitemap(site_request("/sitemap.xml"), sitemaps=live)),
             INDEX: render(index(site_request("/sitemap-index.xml"), live, sitemap_url_name="web:sitemap_section"))}
    for name in live:
        found[name] = render(sitemap(site_request(f"/sitemap-{name}.xml"), sitemaps=live, section=name))
    place = folder()
    place.mkdir(parents=True, exist_ok=True)
    for name, xml in found.items():
        # Written beside its place, then moved over it in one step: a fetch reads the old file or the new, never half.
        handle, temporary = tempfile.mkstemp(dir=place, prefix=f".{name}.")
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(gzip.compress(xml, compresslevel=6, mtime=0))
            os.replace(temporary, path_for(name))
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
    # A kind that has nothing in it now (Black Friday out of season) is no longer offered.
    for old in place.glob("*.xml.gz"):
        if old.name.removesuffix(".xml.gz") not in found:
            old.unlink(missing_ok=True)
    return found


def refresh(force=False):
    """Build the files when they are due (or ``force``). Returns the seconds it took, or None when nothing was due."""
    if not force and not due():
        return None
    started = time.monotonic()
    build()
    return time.monotonic() - started


def serve(request, name, fresh):
    """The kept copy of ``name``, gzipped when the asker takes gzip; built first when there is none. ``fresh`` builds the
    answer from the request instead, while pages are not kept or for anything but the first page (?p=)."""
    from . import pagecache

    from .sitemaps import SITEMAPS

    if not pagecache.on() or request.GET:
        return fresh()
    if name not in SITEMAPS and name not in (WHOLE, INDEX):
        raise Http404("No sitemap for that kind of page")
    data, built = kept(name)
    if data is None:
        if kept(WHOLE)[0] is not None:
            raise Http404("No sitemap for that kind of page")   # built, and this kind had nothing in it
        build()
        data, built = kept(name)
        if data is None:
            raise Http404("No sitemap for that kind of page")
    zipped = "gzip" in request.headers.get("Accept-Encoding", "")
    response = HttpResponse(data if zipped else gzip.decompress(data), content_type=CONTENT_TYPE)
    if zipped:
        response["Content-Encoding"] = "gzip"
    response["Vary"] = "Accept-Encoding"
    response["X-Robots-Tag"] = ROBOTS
    response["Last-Modified"] = formatdate(built, usegmt=True)
    response["Cache-Control"] = f"public, max-age={int(EVERY.total_seconds())}"
    return response
