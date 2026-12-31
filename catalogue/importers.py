"""
Bring real prices in from retailers.

Two sources are supported:

* Shopify stores expose every product at ``/products.json``. Most UK card
  shops run on Shopify. Offers are matched to RipRaptor products by barcode
  (EAN), so fill in the barcode on each product first.
* A CSV product feed (from an affiliate network, Google Merchant Center or
  the retailer) with columns ``ean``, ``url``, ``price`` and optionally
  ``availability`` (in_stock, preorder, out_of_stock), ``delivery`` and
  ``title``.

Run ``python manage.py import_prices`` from cron. Each run is recorded as an
ImportRun, with the retailer products that could not be matched, so the
missing barcodes can be added in admin.
"""

import csv
import dataclasses
import email.utils
import html as html_
import http.client
import io
import ipaddress
import json
import logging
import random
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone as dt_timezone
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.db.models import Case, F, Q, Value, When
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from . import codes, languages, pricing, sale_days, sports
from .classify import (EITHER, GAMES, MULTI_BUY_VARIANT, RESTRICTED_PRICE_VARIANT, classify, find_game, game_word, one_label,
                       restricted_price_label, standard_price_label, variant_differs)
from .matching import (
    AUTO_LINK, NEAR_NAME, ONE_A_SET, SUGGEST, VARIANT_WORDS, best_match, chinese_code, code_key, contradiction, covers, match_key,
    names_something, naming_words, one_box, own_name_off, same_product, score, set_codes, shop_title, sold_as_another_unit,
    squash_key,
)
from .models import (
    Game, ImportRun, Listing, Product, ProductAlias, ProductSet, Retailer, RetailerCollection, ShopPage, ShopProduct,
    ebay_stale_cutoff, shown_change, stale_cutoff,
)
from .sanity import judge_product, trust_expiry

logger = logging.getLogger(__name__)

# Who is reading, with where to find us: a shop that sees the reader in its logs can look us up and get in touch. The
# address was ripraptor.example from 22 Nov to 16 Dec 2026, a placeholder that led nowhere.
USER_AGENT = "RipRaptor price check (+https://ripraptor.com)"
MAX_SHOPIFY_PAGES = 400
TIMEOUT = 30
PREORDER_WORDS = re.compile(r"\bpre[\s-]?sale|pre[\s-]?order", re.I)
# A tag counts only when it says pre-order (or pre-orders live, or coming soon) and nothing else. Shop apps
# add tags like "Pre-Order - Inventory Trigger" to products that are in stock today.
PREORDER_TAG = re.compile(r"^\s*(?:pre[\s-]?(?:orders?|sales?)(?:[\s-]?live)?|coming[\s-]?soon)\s*$", re.I)
# Collections a shop fills before release day: their available products are pre-orders.
COMING_SOON = re.compile(r"coming[\s-]?soon", re.I)
# Collections where a new pre-order often shows first. The pre-order pulse watches them, but being in one
# says nothing about stock, so a product found there is a pre-order only by its own title or tags.
NEW_IN = re.compile(r"new[\s-]?(?:releases?|arrivals?)", re.I)
# A collection named for leaving pre-orders out ("all-products-excluding-pre-orders").
NOT_PREORDER = re.compile(r"\b(?:exclud\w*|without|except|no|non|not)[\s-]+(?:\w+[\s-]+)?pre[\s-]?orders?", re.I)


@dataclass
class Offer:
    title: str
    url: str
    price: Decimal
    ean: str = ""
    sku: str = ""   # the shop's own stock code for it, when its feed or page gives one (clean_sku)
    availability: str = Listing.Availability.IN_STOCK
    delivery: Decimal | None = None
    # The charge is not known whatever the shop's own rules say: another seller's offer on Amazon, where the rules
    # are Amazon's for what it sells itself (amazon.item_offer). Its price shows as plus delivery.
    delivery_unknown: bool = False
    image: str = ""
    shop_type: str = ""   # the shop's own category, for example "Booster Box"
    vendor: str = ""
    tags: tuple = ()
    product_pk: int | None = None   # set when the source already knows which product this is
    page_pk: int | None = None   # the ShopPage a website read took this offer from
    published_at: datetime | None = None   # when the shop published the product (Shopify's published_at)
    variant: str = ""   # the shop's variant label ("1 Pack", "Booster Box"), when the product page has several
    # The Shopify variant it is and its page's handle ("123@surging-sparks-box", Listing.shop_variant), "" elsewhere.
    basket: str = ""
    # The shop's multi-buy on it as (quantity, price for them all), NO_DEAL when the read found it in none,
    # None when the read did not look, which leaves a listing's deal as it was.
    deal: tuple | None = None
    # The shop's description as plain text (clean_description): "" when the shop gives none, None when the
    # read did not carry one, which leaves the listing's as it was.
    description: str | None = None
    # Why the shop's own page says this is no sealed product (a single card, a used item), or "" (page_offer).
    not_sealed: str = ""
    # The RRP or before-sale price the shop gives beside its price: NO_LIST_PRICE when the read looked and the
    # shop gives none, None when the read did not look, which leaves the listing's as it was.
    list_price: Decimal | None = None
    # What eBay says of the item or its seller (Listing.SellerNote): "" when it says nothing, None when the read is
    # not eBay's, which leaves the listing's as it was.
    seller_note: str | None = None
    # The eBay seller's name, positive feedback (%) and number of ratings, from eBay's own answer; or the seller on
    # Amazon when it is not Amazon itself, with no feedback, and "" when it is. None when the read is neither's,
    # which leaves the listing's as they were.
    seller: tuple | None = None
    # Why the shop's description says it cannot be bought today (closed_reason), or "": set on reading.
    closed: str = ""
    # The shop's own sale it is in (sale_days.BLACK_FRIDAY or BOXING_DAY): "" when the read looked and it is in none, None when the
    # read could not tell, which leaves the listing's mark as it was. Set on reading from the name and tags, on the
    # days such sales are looked for; a Shopify read adds the shop's sale collections (sale_handles).
    sale: str | None = None

    def __post_init__(self):
        # An open draw is not stock, from whichever source the offer came.
        if self.availability in Listing.BUYABLE and says_lottery(self.title, self.tags):
            self.availability = Listing.Availability.LOTTERY
        # A draw that has closed, or a product kept for the shop's members, sold only to those it invites or only for
        # collection, cannot be bought online today whatever the shop's button says (closed_reason); a page that calls the product a
        # pre-order is one, whatever its flag.
        if self.availability in (*Listing.BUYABLE, Listing.Availability.LOTTERY):
            self.closed = closed_reason(self.description, self.tags, self.title)
            if self.closed:
                self.availability = Listing.Availability.OUT_OF_STOCK
        # A page that shows it is a pre-order (its title, its description's words or release day, its tags) is one,
        # whatever its stock flag: eBay's answer is always available, and many shops' buttons are too.
        if self.availability == Listing.Availability.IN_STOCK and shows_preorder(self.title, self.description,
                                                                              self.tags):
            self.availability = Listing.Availability.PREORDER
        # A shop read from a feed (Shopify's products.json, a CSV or XML feed) is never read page by page, so its
        # description and tags are read here for what a product page's own text is read for (not_sealed_reason).
        if not self.not_sealed:
            self.not_sealed = feed_not_sealed(self.title, self.description, self.tags)
        if self.sale is None:
            looked = sale_days.current()
            if looked and says_sale(self.title, self.tags, looked):
                self.sale = looked


NO_DEAL = (None, None)
NO_LIST_PRICE = Decimal("0")


class ImportError_(Exception):
    pass


class CoolingDown(ImportError_):
    """A request not sent: its shop is cooling down after a 429 or 403 (catalogue/shop_limits.py). Its message says
    "HTTP Error" and the status, so it is taken as the shop's own answer was."""


class HttpRefused(ImportError_):
    """A shop's answer with an HTTP error status. ``status`` is the code; ``retry_after`` the seconds its Retry-After
    header asked for, or None. Its message still says "HTTP Error 429", as every page that reads one expects."""

    def __init__(self, message, status=None, retry_after=None):
        super().__init__(message)
        self.status, self.retry_after = status, retry_after


# How a request not sent because the shop's robots.txt closes the page is worded. A read that ends on one starts with it,
# and Crawl health files the shop under it (crawl.is_robots).
ROBOTS_NO = "The shop's robots.txt asks us not to read this page"


class RobotsRefused(ImportError_):
    """A request not sent: the shop's robots.txt closes the page to us (catalogue/robots.py)."""

    def __init__(self, url):
        super().__init__(f"{ROBOTS_NO}: {url}")


class OptedOut(ImportError_):
    """A request not sent: the shop asked not to be on RipRaptor (catalogue/opt_out.py)."""

    def __init__(self, url):
        super().__init__(f"Not asked for {url}: the shop asked not to be on RipRaptor")


def unmatched_text(lines):
    """The unmatched lines a run keeps, every one: the stockist finder searches the latest list in full.
    The list stays small on disk because only each shop's latest good read keeps it (housekeeping.prune_runs)."""
    return "\n".join(lines)


# Amazon allows a limited number of calls a day, so each read spends this many hours' share of them
# (RIPRAPTOR_AMAZON_DAILY_LIMIT): every hour since 24 Nov 2026, the products longest unrefreshed first (the owner: "all
# stores must update at least every hour"); every six before. eBay is read every hour too, each read a share of the
# day's searches (ebay.hourly_searches). A read asked for sooner than AMAZON_AGAIN after the last that fetched anything
# (a hand-run import) hands that one back and spends nothing.
AMAZON_EVERY_HOURS = 1
AMAZON_AGAIN = timedelta(minutes=45)
# A run still open after this long was cut short (a deploy, a timeout, a crash): the longest real
# read, Amazon at 2000 calls 1.1 s apart, takes about 37 minutes.
ABANDONED_AFTER = timedelta(hours=3)
STOPPED = "Stopped before it finished."


def safe_url(url):
    """Percent-encode the characters urllib refuses ("é", curly quotes, spaces) in a page address."""
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(parts.query, safe="=&%:@!$'()*+,;/?-._~")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, query, ""))


def time_left(deadline):
    """Seconds before ``deadline`` (a time.monotonic() value), or None when there is no deadline."""
    return None if deadline is None else deadline - time.monotonic()


def socket_timeout(deadline):
    """The wait allowed for each connect or read: TIMEOUT, or less when a deadline is closer."""
    left = time_left(deadline)
    if left is None:
        return TIMEOUT
    if left <= 0:
        raise TimeoutError("ran out of time")
    return min(TIMEOUT, max(left, 0.1))


# The most of one answer that is read: far over a whole shop's product feed, so an answer that never ends (a sitemap
# streamed for ever, a robots.txt of millions of lines) is cut off before it fills the reader's memory.
MAX_BODY_BYTES = 64 * 1024 * 1024
# robots.txt is read only for its rules and Sitemap: lines; search engines read the first 500 KB of one too.
ROBOTS_BYTES = 512 * 1024


class TooBig(ImportError_):
    """An answer longer than its limit, given up part way."""


def read_body(response, deadline=None, limit=MAX_BODY_BYTES):
    """The whole answer, at most ``limit`` bytes: a longer one raises TooBig. With a deadline the body is given up
    once it passes.

    The socket timeout covers each read on its own, so a shop that sends a byte every few seconds could
    otherwise keep one request open for as long as it liked.
    """
    too_big = TooBig(f"The answer is over {max(1, limit // (1024 * 1024))} MB")
    if not hasattr(response, "read1"):   # not an HTTP answer: a test's stand-in, read whole
        body = response.read()
        if len(body) > limit:
            raise too_big
        return body
    pieces, size = [], 0
    while True:
        if deadline is not None and time_left(deadline) <= 0:
            raise TimeoutError("ran out of time")
        piece = response.read1(65536)
        if not piece:
            break
        size += len(piece)
        if size > limit:
            raise too_big
        pieces.append(piece)
    body = b"".join(pieces)
    if getattr(response, "length", None):
        raise http.client.IncompleteRead(body, response.length)
    return body


# Where a shop's reads may go -----------------------------------------------------------------------------------
# Every address a shop gives (its feed, its robots.txt and sitemaps, the pages they list, its redirects, its
# pictures) is read only over http or https, on the usual ports, from an address on the public internet: never a
# file on this server, the server itself or a private network. The address is checked when the connection is made,
# and the connection goes to the very address that was checked, so a name that answers differently a moment later
# (DNS rebinding) gets nowhere. Every redirect is held to the same. Tests that read from a server of their own on
# this machine set PRIVATE_OK.
PRIVATE_OK = False


class NotPublic(ImportError_):
    """An address that is not a public web address, refused before anything is sent to it."""


def vetted(host, port, private_ok=None):
    """Where to connect for ``host``: every address it resolves to, each one public. NotPublic otherwise."""
    private_ok = PRIVATE_OK if private_ok is None else private_ok
    try:
        found = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError) as exc:
        raise NotPublic(f"Could not find {host}") from exc
    if not found:
        raise NotPublic(f"Could not find {host}")
    addresses = []
    for *_rest, sockaddr in found:
        address = ipaddress.ip_address(sockaddr[0].split("%")[0])
        if (not address.is_global or address.is_multicast) and not private_ok:
            raise NotPublic(f"{host} is not on the public internet")
        addresses.append(sockaddr[0])
    return addresses


def public_host(host):
    """Raise NotPublic unless every address ``host`` resolves to is a public one: not loopback, private, link local,
    reserved, multicast or this server's own."""
    vetted(host, 443)


def connect_vetted(host, port, timeout, source_address=None, private_ok=None):
    """A socket to one of the addresses ``host`` was vetted for, tried in turn."""
    last = None
    for address in vetted(host, port, private_ok):
        try:
            return socket.create_connection((address, port), timeout, source_address)
        except OSError as exc:
            last = exc
    raise last


class PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *args, private_ok=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.private_ok = private_ok

    def connect(self):
        self.sock = connect_vetted(self.host, self.port, self.timeout, self.source_address, self.private_ok)


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, private_ok=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.private_ok = private_ok

    def connect(self):
        sock = connect_vetted(self.host, self.port, self.timeout, self.source_address, self.private_ok)
        # The certificate is still checked against the name, not the address.
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, private_ok=None):
        super().__init__()
        self.private_ok = private_ok

    def http_open(self, req):
        return self.do_open(PinnedHTTPConnection, req, private_ok=self.private_ok)


class PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, private_ok=None):
        super().__init__()
        self.private_ok = private_ok

    def https_open(self, req):
        return self.do_open(PinnedHTTPSConnection, req, context=self._context, private_ok=self.private_ok)


def web_address(url, private_ok=None):
    """``url`` when it is http or https on port 80 or 443 (any port for a test's own server); NotPublic otherwise.
    Whether its host is public is checked as it is connected to (vetted)."""
    private_ok = PRIVATE_OK if private_ok is None else private_ok
    parts = urllib.parse.urlsplit(str(url or ""))
    try:
        port = parts.port
    except ValueError:
        port = -1
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname or (
            port not in (None, 80, 443) and not private_ok):
        raise NotPublic(f"Not a web address: {str(url)[:80]}")
    return url


class PublicRedirects(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to a web address on the public internet; the connection checks the host again."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            web_address(newurl)
            if not PRIVATE_OK:
                public_host(urllib.parse.urlsplit(newurl).hostname)
        except NotPublic:
            if fp is not None:
                fp.close()
            raise NotPublic(f"Redirected to {newurl[:80]}") from None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def public_opener(*handlers, redirects=None, private_ok=None):
    """An opener for addresses a shop gave: http and https only (no files, ftp or data), no proxy from the
    environment, every connection pinned to a vetted public address, and redirects held to web addresses
    (``redirects``, PublicRedirects unless given). ``handlers`` adds others, such as a cookie jar."""
    opener = urllib.request.OpenerDirector()
    for handler in (urllib.request.ProxyHandler({}), urllib.request.UnknownHandler(),
                    PinnedHTTPHandler(private_ok), PinnedHTTPSHandler(private_ok), redirects or PublicRedirects(),
                    urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor(), *handlers):
        opener.add_handler(handler)
    return opener


def open_public(request, timeout):
    """Open ``request`` (a urllib Request for an address a shop gave) with a public_opener."""
    web_address(request.full_url)
    return public_opener().open(request, timeout=timeout)


def web_image(address):
    """A shop's picture address when it is http or https, else "": no other kind is ever kept."""
    address = str(address or "").strip()
    return address if address.lower().startswith(("http://", "https://")) else ""


def same_site(url, base):
    """Whether ``url`` is on the shop's own site (``base``'s host, with or without www, or one inside the other, as
    shop.example.com is in example.com)."""
    def host(address):
        return (urllib.parse.urlsplit(address).hostname or "").lower().removeprefix("www.")

    own, other = host(base), host(url)
    return bool(own and other) and (other == own or other.endswith("." + own) or own.endswith("." + other))


# Trying a request again ---------------------------------------------------------------------------------------
# A busy shop (429, or a 5xx) is asked again after a wait that doubles each try, from BACKOFF_FIRST up to BACKOFF_MOST,
# with jitter (a random 50 to 100% of it), so readers that failed together do not come back together. A shop that says
# how long to wait (Retry-After, seconds or a date) is waited out when that is at most INLINE_WAIT_MOST; a longer wait
# is not spent holding a reader's slot: the request fails at once with ``retry_after`` and the shop cools down for that
# long (catalogue/shop_limits.py). A 403 is never asked again: it is the shop, or its protection, saying no.
# A 403 or 429 is logged with its headers and the start of its answer, sanitised (log_refusal), so a block can be
# told from a slow shop without guessing.
RETRY_STATUSES = (429, 500, 502, 503, 504)
LOGGED_STATUSES = (403, 429)
BACKOFF_FIRST = 2.0
BACKOFF_MOST = 60.0
INLINE_WAIT_MOST = 30.0
ERROR_BODY_CHARS = 500
ERROR_BODY_BYTES = 64 * 1024
# Headers that may carry something private (a cookie, a session, a key) are never logged.
PRIVATE_HEADER = re.compile(r"cookie|authori[sz]ation|token|secret|session|api[-_]?key|password|signature", re.I)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
IPV6 = re.compile(r"\b(?:[0-9a-f]{1,4}:){3,7}[0-9a-f]{1,4}\b", re.I)
LONG_TOKEN = re.compile(r"[A-Za-z0-9_\-]{32,}")


def retry_after_seconds(headers, now=None):
    """The seconds a Retry-After header asks for, given as seconds or as an HTTP date, or None without one."""
    value = (headers.get("Retry-After") if headers is not None else None) or ""
    value = value.strip()
    if not value:
        return None
    if value.isdigit():
        return float(value)
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt_timezone.utc)
    now = now or datetime.now(dt_timezone.utc)
    return max(0.0, (when - now).total_seconds())


def backoff_delay(attempt, retry_after=None):
    """Seconds to wait before trying again after try ``attempt`` (0 for the first): the shop's Retry-After when it
    gave one, else BACKOFF_FIRST doubled each try, at most BACKOFF_MOST, with jitter."""
    if retry_after is not None:
        return retry_after
    return min(BACKOFF_MOST, BACKOFF_FIRST * 2 ** attempt) * random.uniform(0.5, 1.0)


def sanitised_text(raw, limit=ERROR_BODY_CHARS):
    """An answer's words, safe to keep in a log: scripts, styles and tags out, entities read, addresses, email
    addresses and long tokens (keys, sessions, challenge codes) blanked, spaces squeezed, at most ``limit`` long."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")
    text = DESCRIPTION_SCRIPTS.sub(" ", text)
    text = DESCRIPTION_TAGS.sub(" ", text)
    text = html_.unescape(text)
    text = DESCRIPTION_CONTROLS.sub(" ", text)
    text = EMAIL.sub("[email]", text)
    text = IPV6.sub("[address]", IPV4.sub("[address]", text))
    text = LONG_TOKEN.sub("[token]", text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def sanitised_headers(headers):
    """An answer's headers for a log, as "Name: value; ...": none that may carry something private, each value
    cut to 200 characters."""
    if headers is None:
        return ""
    shown = []
    for name, value in headers.items():
        if PRIVATE_HEADER.search(name):
            continue
        shown.append(f"{name}: {DESCRIPTION_CONTROLS.sub(' ', str(value))[:200]}")
    return "; ".join(shown)


def log_refusal(url, exc):
    """Log a 403 or 429: the status, the address, the headers and the first ERROR_BODY_CHARS of the answer, all
    sanitised. Never raises."""
    try:
        body = exc.read(ERROR_BODY_BYTES) if exc.fp is not None else b""
    except Exception:  # noqa: BLE001 - the log is a help, never a reason to fail differently
        body = b""
    logger.warning("HTTP %s from %s. Headers: %s. Answer (first %d characters, sanitised): %s", exc.code, url,
                   sanitised_headers(exc.headers) or "none", ERROR_BODY_CHARS, sanitised_text(body) or "empty")


def open_with_retries(open_once, url, retries, deadline, limit):
    """The body of ``url``, read with ``open_once(timeout)`` and tried again as the notes above say. Nothing is sent
    to a shop cooling down (shop_limits); a 429, a 403 or a Retry-After too long to wait out starts its cooldown. Nor
    is a page its robots.txt closes to us ever sent for (robots.check, RobotsRefused): every read of a shop comes
    through here."""
    from . import robots, shop_limits

    spent = robots.check(url)
    if deadline is not None:
        deadline += spent      # reading the shop's robots.txt first, once a day, never costs a check its own time
    last = None
    for attempt in range(retries + 1):
        cooling = shop_limits.cooling(url)
        if cooling is not None:
            raise CoolingDown(f"Not asked for {url}: the shop is cooling down until "
                              f"{timezone.localtime(cooling['until']):%H:%M} after HTTP Error {cooling['status']}")
        try:
            with open_once(socket_timeout(deadline)) as response:
                body = read_body(response, deadline, limit)
            robots.note(url, body)
            return body
        except urllib.error.HTTPError as exc:
            retry_after = retry_after_seconds(exc.headers)
            if exc.code in LOGGED_STATUSES:
                log_refusal(url, exc)
            wait = backoff_delay(attempt, retry_after)
            left = time_left(deadline)
            if (exc.code in RETRY_STATUSES and attempt < retries and wait <= INLINE_WAIT_MOST
                    and (left is None or wait < left)):
                time.sleep(wait)
                last = exc
                continue
            said = f"; asked to wait {int(round(retry_after))} seconds" if retry_after is not None else ""
            if exc.code in LOGGED_STATUSES or (retry_after is not None and retry_after > INLINE_WAIT_MOST):
                shop_limits.start(url, exc.code, retry_after)
            refused = HttpRefused(f"Could not fetch {url}: {exc}{said}", exc.code, retry_after)
            robots.note(url, exc=refused)
            raise refused from exc
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            last = exc
            if attempt < retries and not out_of_time(deadline):
                time.sleep(backoff_delay(attempt))
                continue
            break
    failed = ImportError_(f"Could not fetch {url}: {last}")
    robots.note(url, exc=failed)
    raise failed


def fetch(url, retries=2, deadline=None, limit=MAX_BODY_BYTES):
    """The page at ``url``. ``deadline`` (a time.monotonic() value) caps the whole request, every try included, and
    ``limit`` its length. Only a web address on the public internet is read (NotPublic, an ImportError_, otherwise).
    A busy shop is asked again with backoff and its Retry-After respected (open_with_retries)."""
    url = web_address(safe_url(url))
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return open_with_retries(lambda timeout: open_public(request, timeout=timeout), url, retries, deadline, limit)


def out_of_time(deadline):
    left = time_left(deadline)
    return left is not None and left <= 0


def clean_ean(value):
    digits = re.sub(r"\D", "", str(value or ""))
    return digits if 8 <= len(digits) <= 14 else ""


SKU_CHARS = 60


def scalar(value):
    """A value from a page's own data as text: the first of a list, a number as written, nothing for anything else."""
    if isinstance(value, list):
        value = value[0] if value else ""
    return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""


def clean_sku(value):
    """A shop's stock code as it writes it, on one line, or "" when it gives none or one too long to be a code."""
    text = " ".join(str(value or "").split())
    return text if 0 < len(text) <= SKU_CHARS else ""


# A shop's own description of a product, as plain text, is kept on its listing (and on a row waiting on
# Things to check) for the Claude judge to read. It is cut at about this many characters, at a word.
DESCRIPTION_CHARS = 1500
DESCRIPTION_SCRIPTS = re.compile(r"<(script|style)[^>]*>.*?</\1>", re.I | re.S)
DESCRIPTION_BREAKS = re.compile(r"<\s*(?:br|/p|/li|/h\d|/div|/tr)\b[^>]*>", re.I)
DESCRIPTION_TAGS = re.compile(r"<[^>]*>")
DESCRIPTION_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean_description(markup, limit=DESCRIPTION_CHARS):
    """A shop's description as plain text: tags, scripts and styles gone, entities read, whitespace
    collapsed, at most ``limit`` characters, cut at a word. "" for nothing. Only the first few times
    ``limit`` characters of the markup are looked at, so a huge description never costs much."""
    if not markup:
        return ""
    text = str(markup)[:limit * 20]
    text = DESCRIPTION_BREAKS.sub(" ", DESCRIPTION_SCRIPTS.sub(" ", text))
    text = html_.unescape(DESCRIPTION_TAGS.sub(" ", text))
    text = " ".join(DESCRIPTION_CONTROLS.sub(" ", text).split())
    if len(text) > limit:
        text = text[:limit + 1].rsplit(" ", 1)[0] if " " in text[limit // 2:limit + 1] else text[:limit]
    return text[:limit]


def ean_key(value):
    """Barcodes compare without leading zeros: a UPC is an EAN-13 with one dropped."""
    return clean_ean(value).lstrip("0")


MONEY_RE = re.compile(r"-?\d+(?:\.\d+)?")


def money(value):
    """'44.99', '£44.99', '44.99 GBP' and '1,249.00' all become Decimal('44.99') style values."""
    text = str(value or "").replace(",", "")
    if "GBP" not in text and "£" not in text and re.search(r"[A-Z]{3}", text):
        return None  # another currency
    match = MONEY_RE.search(text)
    if not match:
        return None
    try:
        return Decimal(match.group()).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


# Shopify --------------------------------------------------------------------

def session_fetch(session_url, timeout=None):
    """A fetch that keeps cookies, having first opened ``session_url``.

    Some shops show each visitor their own currency. Opening the shop's
    "switch to pounds" link sets a cookie, and every page read with this
    fetch afterwards is priced in pounds.
    """
    import http.cookiejar

    opener = public_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    state = {"ready": False}

    def fetch_with_cookies(url, retries=2, deadline=None):
        if not state["ready"]:
            state["ready"] = True
            try:
                fetch_with_cookies(session_url, retries=retries, deadline=deadline)
            except RobotsRefused:
                # Without its cookie the shop's prices may be in another currency, so nothing is read at all.
                state["ready"] = False
                raise
            except ImportError_:
                pass
        address = web_address(safe_url(url))
        request = urllib.request.Request(address, headers={"User-Agent": USER_AGENT})

        def open_once(wait):
            return opener.open(request, timeout=wait if deadline is not None else (timeout or TIMEOUT))

        return open_with_retries(open_once, address, retries, deadline, MAX_BODY_BYTES)

    return fetch_with_cookies


def retailer_fetch(retailer, fetch=None):
    """The fetch to read this retailer with: cookie-keeping when it needs a session, and the shop's own wait between
    requests (shop_limits.wrap). A fetch given (the reader's, already paced) is used as it is."""
    from . import shop_limits

    if fetch is not None:
        return fetch
    base = session_fetch(retailer.session_url) if retailer.session_url else globals()["fetch"]
    return shop_limits.wrap(retailer, base)


def shop_currency(base, fetch=fetch):
    """The currency a Shopify shop prices in, from its /meta.json, or "" if unknown."""
    try:
        return str(json.loads(fetch(f"{base}/meta.json")).get("currency") or "").upper()
    except (ImportError_, json.JSONDecodeError, AttributeError):
        return ""


PREORDER_COLLECTIONS = ("pre-order", "pre-orders", "preorder", "preorders")


def shop_collections(base, fetch=fetch):
    """The collections a Shopify shop lists in /collections.json, or None when it gives no list."""
    try:
        listed = json.loads(fetch(f"{base}/collections.json?limit=250")).get("collections")
    except Exception:   # a shop without the listing, or a test fake that has no answer for it
        return None
    return listed if isinstance(listed, list) else None


def preorder_collections(base, fetch=fetch, listed=None):
    """Handles of the shop's collections whose names say pre-order, plus the usual names.

    ``listed`` is the shop's collections.json list when the caller has already read it."""
    names = list(PREORDER_COLLECTIONS)
    if listed is None:
        listed = shop_collections(base, fetch=fetch) or []
    for collection in listed:
        handle = collection.get("handle", "")
        if collection_kind(handle) == PREORDER_KIND and handle not in names:
            names.append(handle)
    return names


PREORDER_KIND, NEW_KIND = "preorder", "new"


def collection_kind(handle):
    """PREORDER_KIND for a collection named for pre-orders or coming soon, NEW_KIND for new releases or
    arrivals, None for any other (and for one named for leaving pre-orders out)."""
    handle = str(handle or "")
    if not handle or NOT_PREORDER.search(handle):
        return None
    if PREORDER_WORDS.search(handle) or COMING_SOON.search(handle):
        return PREORDER_KIND
    if NEW_IN.search(handle):
        return NEW_KIND
    return None


def collection_handles(base, name, fetch=fetch, limit=20):
    """Handles of the products in one collection, or None when its first page could not be read."""
    handles = set()
    for page in range(1, limit + 1):
        try:
            products = json.loads(fetch(f"{base}/collections/{name}/products.json?limit=250&page={page}")).get("products", [])
        except (ImportError_, json.JSONDecodeError, AttributeError):
            return handles if page > 1 else None
        if not products:
            break
        handles.update(p.get("handle", "") for p in products)
        if len(products) < 250:
            break
    return handles


def preorder_handles(base, fetch=fetch, limit=20, listed=None):
    """Handles of products the shop lists in a pre-order collection.

    Many Shopify shops mark pre-orders only through a collection, so the
    product itself says "available" while the shop page says pre-order.
    Every collection named for pre-orders is read: shops call them
    "pre-order", "all-pre-order-items", "pokemon-pre-orders" and so on.
    """
    handles = set()
    for name in preorder_collections(base, fetch=fetch, listed=listed):
        handles.update(collection_handles(base, name, fetch=fetch, limit=limit) or ())
    return handles


# A multi-buy collection: "2 for £50", "Any 3 for £100", "Buy 2 for £45.00". The pounds sign is needed, so
# "3 for 2" (pay for two of three) is not read as three for £2.
DEAL_TITLE = re.compile(r"^\s*(?:buy\s+)?(?:any\s+)?(\d{1,2})\s+for\s+£\s?(\d{1,4}(?:\.\d{2})?)\s*$", re.I)
# A multi-buy price below this share of the single price is a mistake or another kind of offer, not a deal.
DEAL_FLOOR = Decimal("0.5")


def deal_terms(collection):
    """(quantity, total) for a collection named as a multi-buy, or None."""
    found = DEAL_TITLE.match(str(collection.get("title") or ""))
    if not found:
        return None
    quantity, total = int(found.group(1)), Decimal(found.group(2))
    if not 2 <= quantity <= 10 or total <= 0:
        return None
    return quantity, total


def deal_handles(base, listed, fetch=fetch):
    """{product handle: (quantity, total)} for the shop's multi-buy collections, or None when not known.

    None says the shop's collections could not be read, so listings keep the deal they have. A product in
    two multi-buys keeps the one that costs least per item."""
    if listed is None:
        return None
    deals = {}
    for collection in listed:
        terms = deal_terms(collection)
        if terms is None:
            continue
        handles = collection_handles(base, collection.get("handle", ""), fetch=fetch)
        if handles is None:
            return None   # one of them was not read: better no change than a deal cleared by mistake
        for handle in handles:
            held = deals.get(handle)
            if held is None or terms[1] / terms[0] < held[1] / held[0]:
                deals[handle] = terms
    return deals


# A shop's own Black Friday sale, as the shop names it: in a collection's name, a product's tag or its name. "BF" alone
# is too little to go on; with "deals", "sale" or the year it is not.
SALE_WORDS = re.compile(r"black[\s_-]*friday|cyber[\s_-]*(?:monday|week(?:end)?)|\bbfcm\b|black[\s_-]*week"
                        r"|\bbf[\s_-]*(?:deals?|sale|offers?|20\d\d)\b", re.I)
# A shop's own Boxing Day sale, as shops name theirs: Boxing Day or Boxing Week, a January or winter sale, or a New
# Year sale. "New Year" alone is a product's name (a Lunar New Year box); with "sale", "deals" or "offers" it is not.
BOXING_WORDS = re.compile(r"boxing[\s_-]*(?:day|week)|\bjan(?:uary)?[\s_-]*(?:sales?|deals?|offers?)\b"
                          r"|\bwinter[\s_-]*sales?\b"
                          r"|\bnew[\s_-]*year(?:'?s)?(?:[\s_-]*day)?[\s_-]*(?:sales?|deals?|offers?)\b", re.I)
SALE_WORDS_OF = {sale_days.BLACK_FRIDAY: SALE_WORDS, sale_days.BOXING_DAY: BOXING_WORDS}
# A listing found in the sale again is stamped again once its stamp is this old, so a sale's listings cost a write a
# few times a day and not one a read (Listing.SALE_FRESH is how long a stamp counts).
SALE_STAMP = timedelta(hours=6)


def sale_words(sale=None):
    """The words shops name ``sale`` with: the sale looked for today when none is given, or None out of the sales' days."""
    return SALE_WORDS_OF.get(sale_days.current() if sale is None else sale)


def says_sale(title, tags=(), sale=sale_days.BLACK_FRIDAY):
    """Whether the shop's own name for a product, or one of its tags, puts it in its ``sale`` (Black Friday's unless
    another is named)."""
    words = SALE_WORDS_OF[sale]
    return bool(words.search(str(title or "")) or any(words.search(str(tag)) for tag in tags or ()))


def sale_handles(base, listed, fetch=fetch):
    """Handles of the products in the shop's collections named for the sale looked for today (Black Friday or Cyber
    Monday; Boxing Day, January or the New Year), on the days such sales are looked for (sale_days.current); None
    when not known: out of those days, or the shop's collections or one of its sale collections could not be read,
    which leaves each listing's mark to its name and tags."""
    words = sale_words()
    if listed is None or words is None:
        return None
    handles = set()
    for collection in listed:
        if not words.search(f"{collection.get('handle') or ''} {collection.get('title') or ''}"):
            continue
        found = collection_handles(base, collection.get("handle", ""), fetch=fetch)
        if found is None:
            return None
        handles |= found
    return handles


def offer_deal(offer, terms):
    """The deal an offer carries: NO_DEAL unless the multi-buy really costs less than buying singly."""
    if not terms:
        return NO_DEAL
    quantity, total = terms
    each = total / quantity
    if offer.price <= 0 or each >= offer.price or each < offer.price * DEAL_FLOOR:
        return NO_DEAL
    return terms


# The background reader waits this long between products.json pages, on top of the shop's own rate.
PAGE_PAUSE = 0.5


# A scarce product some shops sell by a draw: tagged "Lottery" (Obsidia TCG, Oct 2026), or called a raffle or
# ballot. Entering is not buying, so while the draw is open the listing is LOTTERY, never stock.
LOTTERY_WORDS = re.compile(r"\b(?:lottery|lotteries|raffles?|ballots?)\b", re.I)


def says_lottery(title="", tags=()):
    """True when a product's title or one of its tags says it is sold by a draw."""
    return bool(LOTTERY_WORDS.search(title or "")) or any(LOTTERY_WORDS.search(str(tag)) for tag in tags or ())


# A shop's own words, in its description, that say the product cannot be bought by a visitor today though the
# shop's button still says it can: a draw that has closed, or a product kept for the shop's members. A Shopify
# product stays "available" through both, so the site showed a closed raffle and a VIP-only box as stock. The
# owner, 6 Nov 2026: "pre-orders that are closed, raffles closed: otherwise we're advertising old stuff". Read on
# the description every source carries (Offer.description), as the draw words are read on the title and tags.
CLOSED_DRAW = re.compile(
    r"\b(?:raffle|lottery|ballot|draw|entries|entry)\s+(?:is|are|has|have)\s+(?:now\s+)?(?:closed|ended|finished|over)\b"
    r"|\b(?:raffle|lottery|ballot)\s+(?:closed|ended)\b",
    re.I,
)
MEMBERS_ONLY = re.compile(
    r"\bvip[\s-]*(?:exclusive|only)\b"
    r"|\b(?:exclusive(?:ly)?|only)\s+(?:available\s+)?(?:to|for)\s+(?:\S+\s+){0,4}?(?:vip|members?)\b"
    r"|\bmembers[\s-]+only\b"
    r"|\b(?:will\s+)?not\s+be\s+available\s+(?:to|for)\s+purchase\b"
    # "Member only", "members' exclusive", "membership required", "you must be a member": a shop's Delta Reign ETB was
    # listed in stock at £58 while its page was for members or in store only (a test of the site, 15 Dec 2026:
    # "Member-only listing slipped through").
    r"|\bmembers?['’]?[\s-]+(?:only|exclusive)\b"
    r"|\bmembership\s+(?:is\s+)?(?:required|needed|only)\b"
    r"|(?<!n't )(?<!n’t )(?<!not )(?<!no )\b(?:must|need\s+to|have\s+to)\s+be\s+an?\s+(?:\S+\s+){0,2}?member\b",
    re.I,
)
# Sold only to people the shop invites, by its own words: "invite only", "by invitation", "only available to invited
# customers". The owner, 27 Nov 2026, of another site listing such boxes as deals: "doesn't know when it's invite only".
# Its button still says available, so the site would otherwise count a box nobody can simply buy. "Not invite only"
# says the opposite.
INVITE_ONLY = re.compile(
    r"(?<!not )(?<!not-)\binvit(?:e|ation)[\s-]*only\b"
    r"|\bby\s+invit(?:e|ation)\b"
    r"|\b(?:exclusive(?:ly)?|only)\s+(?:available\s+)?(?:to|for)\s+(?:\S+\s+){0,3}?invit(?:ed|ees?)\b"
    r"|\binvit(?:e|ation)s?\s+(?:is\s+|are\s+)?(?:required|needed)\b",
    re.I,
)
# Sold only for collection at the shop, never posted: the shop's description or title says so. "Premium Collection"
# is a kind of box, so the word counts only beside "only", "in store" or a refusal to post.
COLLECTION_ONLY = re.compile(
    r"\b(?:collection|pick[\s-]?up|click\s*(?:and|&)\s*collect)\s+(?:in[\s-]?store\s+)?only\b(?!\s+(?:one|1)\b)"
    r"|\bin[\s-]?store\s+(?:collection|pick[\s-]?up|purchase)\s+only\b"
    r"|\bnot\s+available\s+(?:for|by)\s+(?:delivery|post(?:age)?|shipping)\b"
    r"|\b(?:can\s*not|cannot|will\s+not|won't)\s+be\s+(?:posted|shipped|delivered)\b"
    # "In store only", "only available in store", "store pickup only", "in-store exclusive". "Online only" and "not in
    # store only" say the opposite.
    r"|(?<!not )\b(?:available\s+)?in[\s-]?store\s+(?:only|exclusive)\b|\binstore\s+only\b"
    r"|\bonly\s+(?:be\s+)?(?:available|sold|purchased|bought)\s+in[\s-]?store\b"
    r"|\b(?:local|store|shop)\s+pick[\s-]?up\s+only\b",
    re.I,
)
# A tag a shop puts on a product it keeps for members or for collection. TCG Group, 11 Nov 2026: "tier1_only_pokemon"
# on its Delta Reign booster box, whose page says Tier 1 members only, collection in store only, while the feed said
# in stock at £150, so the site led with it as the cheapest and "Lowest yet". The owner: "This product is collection
# only". A tag is the shop's own word, so it counts where a description says nothing.
# Tags join words with "_" or "-" as often as spaces ("tier1_only_pokemon"), so a word ends at any of them.
_START, _END = r"(?:^|[^a-z0-9])", r"(?=$|[^a-z0-9])"
RESTRICTED_TAG = re.compile(
    rf"{_START}tier[\s_-]*\d+[\s_-]*only{_END}|{_START}(?:vip|members?|invite|invitation)[\s_-]*only{_END}"
    rf"|{_START}(?:collection|collect|pick[\s_-]*up|in[\s_-]*store|instore|local[\s_-]*pick[\s_-]*up)[\s_-]*only{_END}"
    rf"|{_START}click[\s_-]*(?:and|&|n)?[\s_-]*collect[\s_-]*only{_END}",
    re.I,
)
COLLECT_WORD = re.compile(r"collect|pick|store", re.I)
INVITE_WORD = re.compile(r"invit", re.I)
CLOSED, MEMBERS, INVITE, COLLECTION = "closed", "members", "invite", "collection"
# A description that says the product itself is a pre-order, for a shop whose stock flag says in stock while its
# page says pre-order. Only the product's own standing: "pre-order bonus" or "pre-order now" in passing is not it.
PREORDER_TEXT = re.compile(r"\b(?:this|it)\s+is\s+an?\s+pre[\s-]?order\b|\bpre[\s-]?order\s+(?:product|item|listing)\b", re.I)


def closed_reason(description, tags=(), title=""):
    """Why a shop's own words say its product cannot be bought online today, or "": CLOSED for a draw that has ended,
    INVITE for a product sold only to those the shop invites, MEMBERS for one kept for the shop's members,
    COLLECTION for one sold only for collection at the shop. Read on the description, then the shop's tags, then the
    title."""
    if description:
        if CLOSED_DRAW.search(description):
            return CLOSED
        if INVITE_ONLY.search(description):
            return INVITE
        if MEMBERS_ONLY.search(description):
            return MEMBERS
        if COLLECTION_ONLY.search(description):
            return COLLECTION
    for tag in tags or ():
        found = RESTRICTED_TAG.search(str(tag))
        if found:
            word = found.group(0)
            return COLLECTION if COLLECT_WORD.search(word) else INVITE if INVITE_WORD.search(word) else MEMBERS
    if title and INVITE_ONLY.search(title):
        return INVITE
    if title and MEMBERS_ONLY.search(title):
        return MEMBERS
    if title and COLLECTION_ONLY.search(title):
        return COLLECTION
    return ""


def description_says_preorder(description):
    """True when a shop's description says the product itself is a pre-order."""
    return bool(description and PREORDER_TEXT.search(description))


# The signs of a pre-order the owner picked out on four shops' pages, 17 Dec 2026 ("We need to pick out these
# indicators of a pre order"): "PRE ORDER" in an eBay seller's title, "Expected Release: 06/02/2027" under a price,
# "Pre-order · out 6 Feb" and a Pre-order button. Each is read wherever a read can see it (shows_preorder,
# buy_button_preorder); a product whose day we know is held as a pre-order until then whatever its page shows
# (drops.unreleased_products).
MONTH_NUMBERS = {name: number for number, names in enumerate((
    ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",), ("jun", "june"),
    ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
    ("dec", "december")), start=1) for name in names}
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
# The words that put a release day before a date. Never dispatch, shipping or arrival words alone: a shop's
# Christmas posting note ("last dispatch 20th December") is on every page in December, and an expected arrival is a
# restock's.
RELEASE_LEAD = (r"(?:expected\s+release|release[sd]?|releasing|release\s+day|launch(?:es|ing)?|street\s+date|"
                r"due\s+(?:out|for\s+release)|out\s+on|pre[\s-]?order[\s:,.|\u00b7\u2022\u2013-]+(?:now\s+)?out)")
RELEASE_AHEAD = re.compile(
    rf"\b{RELEASE_LEAD}(?:[\s_-]*date)?[\s_:.,\u00b7\u2013-]*(?:(?:on|from|in)\s+)?"
    r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?"
    r"(?:(?P<d1>\d{1,2})[/.-](?P<m1>\d{1,2})[/.-](?P<y1>\d{4}|\d{2})(?!\d)"
    r"|(?P<y2>\d{4})-(?P<m2>\d{1,2})-(?P<d2>\d{1,2})(?!\d)"
    rf"|(?P<d3>\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?\s+(?P<m3>{_MONTH})\b\.?,?(?:\s+(?P<y3>\d{{4}}))?"
    rf"|(?P<m4>{_MONTH})\b\.?\s+(?P<d4>\d{{1,2}})(?:st|nd|rd|th)?\b,?(?:\s+(?P<y4>\d{{4}}))?"
    rf"|(?P<m5>{_MONTH})\b\.?\s+(?P<y5>\d{{4}}))",
    re.I,
)


def month_number(name):
    name = name.lower()
    return MONTH_NUMBERS.get(name) or MONTH_NUMBERS[name[:3]]


# A date further ahead than this is a typing slip, not a release day.
RELEASE_AHEAD_MOST = timedelta(days=730)


def release_days(text, today):
    """Each release day a shop's words give, as (day, whether the words gave its year). Dates are read the British
    way, day first. A date with no year is the coming one unless it passed in the last half year; a month alone is
    its first day."""
    for found in RELEASE_AHEAD.finditer(text or ""):
        parts = found.groupdict()
        try:
            if parts["d1"]:
                day, month, year = int(parts["d1"]), int(parts["m1"]), int(parts["y1"])
                if month > 12 >= day:
                    day, month = month, day   # written month first
            elif parts["y2"]:
                day, month, year = int(parts["d2"]), int(parts["m2"]), int(parts["y2"])
            elif parts["d3"] or parts["d4"]:
                day = int(parts["d3"] or parts["d4"])
                month = month_number(parts["m3"] or parts["m4"])
                year = int(parts["y3"] or parts["y4"] or 0)
            else:
                day, month, year = 1, month_number(parts["m5"]), int(parts["y5"])
            if year and year < 100:
                year += 2000
            dated = bool(year)
            if not year:
                found_day = date(today.year, month, day)
                if found_day < today - timedelta(days=183):
                    found_day = date(today.year + 1, month, day)
            else:
                found_day = date(year, month, day)
        except (KeyError, ValueError):
            continue
        yield found_day, dated


def release_ahead(text, today=None):
    """The release day a shop's words give when it is still to come ("Expected Release: 06/02/2027", "Release date:
    6th February", "Pre-order · out Sat 6 Feb"), else None (release_days)."""
    today = today or timezone.localdate()
    return next((day for day, _dated in release_days(text, today) if today < day <= today + RELEASE_AHEAD_MOST), None)


# Words in a description that keep a pre-order tag true after the first release: a second wave or a restock to come.
MORE_TO_COME = re.compile(
    r"pre[\s-]?order|back[\s-]?order|\b(?:reprint|restock|second wave|wave (?:2|two)|allocation|expected|estimated|"
    r"due (?:in|on|out)|arriv\w+|awaiting)\b", re.I)


def released_already(description, today=None):
    """Whether a shop's own description says its product is out: it gives a release day, with its year, that has come,
    none still to come, and nothing of a restock or another wave on the way (MORE_TO_COME)."""
    if not description or MORE_TO_COME.search(description):
        return False
    today = today or timezone.localdate()
    days = [(day, dated) for day, dated in release_days(description, today)]
    return bool(days) and all(dated and day <= today for day, dated in days)


def title_says_preorder(title):
    """True when a title calls the product a pre-order ("... Elite Trainer Box PRE ORDER"), and not one that says it
    is not one ("not a pre-order", "no pre orders")."""
    return bool(title and PREORDER_WORDS.search(title) and not NOT_PREORDER.search(title))


def shows_preorder(title="", description="", tags=(), today=None):
    """Whether a product's own words show it is a pre-order: its title says so, its description says it is one
    (description_says_preorder), or its title, description or tags give a release day still to come."""
    if title_says_preorder(title) or description_says_preorder(description):
        return True
    return any(release_ahead(text, today) for text in (title, description, " ".join(str(tag) for tag in tags or ())))


# A shop page's buy button: Shopify's (name="add", product-form__submit), WooCommerce's (single_add_to_cart_button,
# name="add-to-cart") and the add-to-cart classes most themes use. Only the button counts, never a link in the menu
# ("Pre-orders") that every page of a shop carries.
BUY_BUTTON = re.compile(
    r"<button\b(?=[^>]*(?:name=[\"']add(?:-to-cart)?[\"']|product-form__submit|single_add_to_cart_button|"
    r"add[-_]to[-_]cart|addtocart|btn-cart))[^>]*>(?P<words>.*?)</button>"
    r"|<input\b(?=[^>]*type=[\"']submit[\"'])(?=[^>]*(?:name=[\"']add(?:-to-cart)?[\"']|add[-_]to[-_]cart|addtocart))"
    r"[^>]*value=[\"'](?P<value>[^\"']*)[\"']",
    re.I | re.S,
)


def buy_button_preorder(html):
    """True when a shop page's own buy button says pre-order ("Pre-order", "Pre-order now")."""
    for found in BUY_BUTTON.finditer(html or ""):
        words = html_.unescape(re.sub(r"<[^>]+>", " ", found.group("words") or found.group("value") or ""))
        if title_says_preorder(" ".join(words.split())):
            return True
    return False


def selling_plan_preorder(data):
    """True when a Shopify product's own data (its .js) sells it on a pre-order plan, as pre-order apps do."""
    for group in data.get("selling_plan_groups") or ():
        names = [str(group.get("name", ""))] + [str(plan.get("name", "")) for plan in group.get("selling_plans") or ()]
        if any(title_says_preorder(name) for name in names):
            return True
    return False


def says_preorder(product, today=None):
    """True when a Shopify product's own title or tags say pre-order. A tag alone is no sign once the shop's own
    description says the product is out (released_already): shops leave the tag on. Neo Cards & Collectables had The
    Hobbit Bundle in stock at £39.99, "Release date: 14 August 2026", and still tagged Pre-Order in December, so the
    page led with a dearer shop (a check by the owner's tester, 23 Dec 2026)."""
    if PREORDER_WORDS.search(product.get("title", "") or ""):
        return True
    if not any(PREORDER_TAG.match(str(tag)) for tag in product.get("tags", []) or []):
        return False
    # products.json calls it body_html, a product's own .js description.
    return not released_already(clean_description(product.get("body_html") or product.get("description")), today)


def basket_item(variant, handle):
    """Listing.shop_variant for a Shopify variant's number and its page's handle, or "" when either is missing or too
    long to keep."""
    item = f"{variant}@{handle}" if str(variant or "").isdigit() and handle else ""
    return item if len(item) <= Listing._meta.get_field("shop_variant").max_length else ""


def product_offers(base, product, preorder=False):
    """One Offer per priced variant of a Shopify product (a products.json entry).

    ``preorder`` says the shop lists it in a pre-order collection; its own title or tags can say so too.
    An available variant of a pre-order is PREORDER, an unavailable one OUT_OF_STOCK.
    """
    url = f"{base}/products/{product.get('handle', '')}"
    preorder = preorder or says_preorder(product)
    images = product.get("images") or []
    product_image = images[0].get("src", "") if images else ""
    published_at = parse_published(product.get("published_at"))
    # One string for every variant of the page, so the page's variants never hold it more than once.
    description = clean_description(product.get("body_html")) if "body_html" in product else None
    for variant in product.get("variants", []):
        price = money(variant.get("price"))
        if price is None:
            continue
        variant_image = (variant.get("featured_image") or {}).get("src", "")
        if not variant.get("available", False):
            availability = Listing.Availability.OUT_OF_STOCK
        elif preorder:
            availability = Listing.Availability.PREORDER
        else:
            availability = Listing.Availability.IN_STOCK
        title = product.get("title", "")
        variant_url = url
        label = variant.get("title") or ""
        if label and label != "Default Title":
            # "Standard price" names the price everyone pays, not another product: the title stays the page's.
            if not standard_price_label(label):
                title = f"{title} ({label})"
            # Land the buyer on this variant, not the page's variant menu.
            if variant.get("id"):
                variant_url = f"{url}?variant={variant['id']}"
        yield Offer(
            title=title,
            url=variant_url,
            price=price,
            ean=clean_ean(variant.get("barcode")),
            sku=clean_sku(variant.get("sku")),
            basket=basket_item(variant.get("id"), product.get("handle")),
            availability=availability,
            image=variant_image or product_image,
            shop_type=product.get("product_type", "") or "",
            vendor=product.get("vendor", "") or "",
            tags=tuple(product.get("tags", []) or []),
            published_at=published_at,
            description=description,
            list_price=money(variant.get("compare_at_price")) or NO_LIST_PRICE,
            # Only a page with several variants can mix products up; a lone "6 Packs" variant is the page itself. A
            # members' price is judged even alone: it is never a price a shopper can pay.
            variant=label if label not in ("", "Default Title") and (
                len(product.get("variants") or []) > 1 or restricted_price_label(label)) else "",
        )


def parse_published(value):
    """A Shopify time ("2026-10-09T09:00:00+01:00") as an aware datetime, or None when missing or odd."""
    if not value or not isinstance(value, str):
        return None
    try:
        moment = parse_datetime(value)
    except ValueError:
        return None
    if moment is None:
        return None
    if timezone.is_naive(moment):
        moment = timezone.make_aware(moment, dt_timezone.utc)
    return moment


# A shop read from some of its collections is also read from its newest products, newest first: about a
# week of new listings at Zatu. Any of them that are our kind of product but sit outside those collections
# are kept on the retailer and read one by one from then on, so they never drop out of sight.
NEWEST_PAGES = 2
# Products read one by one at most, so a shop that files everything outside its card sections never
# turns one read into thousands of requests.
MAX_EXTRA_PRODUCTS = 300


def section_handles(retailer):
    """The Shopify collections a shop is read from, in order, or [] for the whole shop: the owner's (Shopify
    collections), else the sealed sections the reader picked (sealed sections picked by the reader)."""
    own = [h for h in re.split(r"[\s,]+", retailer.collection or "") if h]
    return own or [h for h in (getattr(retailer, "auto_collection", "") or "").split() if h]


# Shopify lists a shop's products 250 a page, the newest first, and no further than page SHOPIFY_PAGE_LIMIT: asked
# for the page after, it answers 400. A shop with more (a singles shop of 100,000 cards) is read from its sealed
# sections instead (sealed_sections), picked from its own collection list once a whole read shows it is past the
# limit, picked again every AUTO_SECTIONS_EVERY, at most AUTO_SECTIONS_MOST of them, the biggest first. With them
# the shop's newest products are read as for any shop read by its collections, and every product of ours already
# listed there that sits outside them is read on its own, so nothing known drops out of sight. The owner's log, 23
# Nov 2026: twelve shops stopping at page 101, their older sealed stock never seen; the owner: "Read their sealed
# sections".
SHOPIFY_PAGE_LIMIT = 100
AUTO_SECTIONS_EVERY = timedelta(days=7)
AUTO_SECTIONS_MOST = 60
SECTION_LIST_PAGES = 8   # pages of 250 collections looked through when picking
# A section of accessories, singles or anything else that is not a sealed product, whatever else its name says.
NOT_SEALED = re.compile(
    r"\b(?:singles?|sleeves?|play ?mats?|binders?|deck ?box(?:es)?|top ?loaders?|storage|dice|accessor(?:y|ies)|"
    r"graded|slabs?|grading|frames?|acrylic|protectors?|empty|figures?|plush|apparel|clothing|books?|puzzles?|"
    r"board ?games?|warhammer|paints?|miniatures?|lego)\b", re.I)
# Words that only fill a section's name: what is left once these and the sealed words are gone names something else.
SECTION_FILLER = re.compile(
    r"\b(?:tcg|ccg|trading|card|cards|game|games|english|japanese|korean|chinese|all|new|the|and|of|products?|range|"
    r"uk|latest|items?|stock|in|released?|releases|coming|soon|sale|offers?|\d+)\b", re.I)


def section_words():
    """(sealed, our games, other games): patterns for a section's name, from the importer's own product types and
    game words (catalogue/classify.py), our games being those the site lists."""
    from .classify import TYPES
    from .models import Game

    def pattern(words):
        words = sorted({w.strip() for w in words if w.strip()}, key=len, reverse=True)
        return re.compile(r"(?<![a-z])(?:" + "|".join(re.escape(w) for w in words) + r")(?:e?s)?(?![a-z])", re.I)

    sealed = pattern([word for _kind, words in TYPES for word in words]
                     + ["sealed", "pre order", "preorder", "pre-order", "pre release", "prerelease", "elite trainer"])
    listed = set(Game.objects.filter(is_active=True).values_list("slug", flat=True))
    ours = [word for slug, _name, _short, words in GAMES if slug in listed for word in words]
    theirs = [word for slug, _name, _short, words in GAMES if slug not in listed for word in words]
    return sealed, pattern(ours) if ours else None, pattern(theirs) if theirs else None


def sealed_section(handle, title, words):
    """Whether a Shopify collection, by its handle and title, holds sealed products of a game the site lists: named
    for a sealed kind (booster box, elite trainer box, bundle, tin, pre-order and so on), not for accessories or
    singles, and naming one of our games or no game at all ("booster-boxes")."""
    sealed, ours, theirs = words
    text = f"{title} {handle.replace('-', ' ')}".lower()
    if NOT_SEALED.search(text) or not sealed.search(text):
        return False
    if ours is not None and ours.search(text):
        return True
    if theirs is not None and theirs.search(text):
        return False
    return not SECTION_FILLER.sub(" ", sealed.sub(" ", handle.replace("-", " ").lower())).split()


def sealed_sections(base, fetch=fetch, pause=0.0):
    """The handles of a Shopify shop's sealed sections (sealed_section), the biggest first, at most
    AUTO_SECTIONS_MOST: [] when it lists none or gives no collection list."""
    listed = []
    for page in range(1, SECTION_LIST_PAGES + 1):
        if page > 1 and pause:
            time.sleep(pause)
        try:
            found = json.loads(fetch(f"{base}/collections.json?limit=250&page={page}")).get("collections") or []
        except (ImportError_, json.JSONDecodeError, AttributeError):
            break
        listed += [c for c in found if isinstance(c, dict)]
        if len(found) < 250:
            break
    words = section_words()
    chosen = {}
    for collection in listed:
        handle, count = collection.get("handle") or "", collection.get("products_count")
        if handle and count != 0 and sealed_section(handle, collection.get("title") or "", words):
            chosen.setdefault(handle, count if isinstance(count, int) else 0)
    return [handle for handle, _count in sorted(chosen.items(), key=lambda row: -row[1])][:AUTO_SECTIONS_MOST]


def keep_sections(retailer, handles, now=None):
    """Keep the sealed sections picked for ``retailer`` (empty: read the whole shop again)."""
    text = " ".join(handles)
    now = now or timezone.now()
    type(retailer).objects.filter(pk=retailer.pk).update(auto_collection=text, auto_collection_at=now)
    retailer.auto_collection, retailer.auto_collection_at = text, now


def known_handles(retailer):
    """The product handles of the shop's listings in stock or on pre-order, from their links."""
    from .models import Listing

    urls = Listing.objects.filter(retailer=retailer, is_active=True, availability__in=Listing.BUYABLE).values_list("url", flat=True)
    return [found.group(1) for found in (re.search(r"/products/([^/?#]+)", url or "") for url in urls) if found]


def shopify_pages(listing, fetch=fetch, pause=0.0, max_pages=MAX_SHOPIFY_PAGES, short=None):
    """The products of a products.json listing, page by page. The first page failing raises ImportError_.

    A later page failing ends the listing: some shops answer a request past their last page with an error
    rather than an empty page. It is still not the shop's whole range, so the failure is logged and added to
    ``short`` (a list) when one is given, and the read then leaves the products it never reached as they were
    (apply_offers) instead of taking every one of them as no longer listed."""
    page = 1
    first_handle = None
    while page <= max_pages:
        if page > 1 and pause:
            time.sleep(pause)
        try:
            raw = fetch(f"{listing}?limit=250&page={page}")
            products = json.loads(raw).get("products", [])
        except (ImportError_, json.JSONDecodeError) as exc:
            if page == 1:
                if isinstance(exc, ImportError_):
                    raise
                raise ImportError_(f"{listing} did not return Shopify JSON") from exc
            reason = f"page {page} of {listing} was not read ({exc})"
            logger.warning("%s; the products after it keep their last state", reason)
            if short is not None:
                short.append(reason)
            return
        if not products:
            return
        handle = products[0].get("handle")
        if page == 1:
            first_handle = handle
        elif handle == first_handle:
            return  # the shop repeats its first page instead of ending
        yield from products
        page += 1


def ours(product):
    """Whether a products.json entry is a sealed product of a game we list, by the importer's own rules."""
    variants = product.get("variants") or [{}]
    return classify(product.get("title", ""), product.get("product_type", ""), product.get("vendor", ""),
                    tuple(product.get("tags", []) or []), money(variants[0].get("price"))) is not None


def js_product(data):
    """A /products/<handle>.js answer in the products.json shape product_offers reads (.js prices are pence)."""
    def pounds(value):
        return f"{value / 100:.2f}" if isinstance(value, (int, float)) and not isinstance(value, bool) else value

    def absolute(src):
        return f"https:{src}" if isinstance(src, str) and src.startswith("//") else (src or "")

    return {
        "handle": data.get("handle", ""), "title": data.get("title", ""), "product_type": data.get("type", ""),
        "vendor": data.get("vendor", ""), "tags": data.get("tags") or [], "published_at": data.get("published_at"),
        "body_html": data.get("description") or "",
        "images": [{"src": absolute(src)} for src in data.get("images") or [] if isinstance(src, str)],
        "variants": [
            {"id": v.get("id"), "title": v.get("title"), "available": bool(v.get("available")), "barcode": v.get("barcode"),
             "price": pounds(v.get("price")), "compare_at_price": pounds(v.get("compare_at_price")),
             "featured_image": {"src": absolute((v.get("featured_image") or {}).get("src"))}}
            for v in data.get("variants") or []
        ],
    }


def gone(exc):
    """Whether a failed fetch says the page no longer exists, rather than that the shop is busy."""
    return "HTTP Error 404" in str(exc) or "HTTP Error 410" in str(exc)


def shopify_offers(retailer, fetch=fetch, pause=0.0, short=None):
    """Every offer of a Shopify shop. ``short`` (a list) is told when a page of the shop could not be read."""
    base = retailer.source_url.rstrip("/")
    currency = shop_currency(base, fetch=fetch)
    if currency and currency != "GBP":
        raise ImportError_(f"{base} prices in {currency}, not pounds. Prices were not imported.")
    listed = shop_collections(base, fetch=fetch)
    preorders = preorder_handles(base, fetch=fetch, listed=listed if listed is not None else [])
    # Multi-buys ("2 for £50") are read from the shop's collections of that name, so one that starts or ends
    # needs nothing from the owner.
    deals = deal_handles(base, listed, fetch=fetch)
    # So is the shop's own Black Friday sale, on its days: its sale collections, with each product's tags and name.
    sales = sale_handles(base, listed, fetch=fetch)

    def offers_of(product):
        handle = product.get("handle")
        for offer in product_offers(base, product, preorder=handle in preorders):
            if deals is not None:
                offer.deal = offer_deal(offer, deals.get(handle))
            if sales is not None:
                # The read knows: in the sale by its collection, its tags or its name, or in none.
                offer.sale = (offer.sale or sale_days.current()) if (offer.sale or handle in sales) else ""
            yield offer

    own = bool((retailer.collection or "").strip())
    sections = section_handles(retailer)
    picked_long_ago = (retailer.auto_collection_at is None
                       or timezone.now() - retailer.auto_collection_at >= AUTO_SECTIONS_EVERY)
    if sections and not own and picked_long_ago:
        # The sealed sections picked a week ago or more: picked again, as the shop adds sections for new sets.
        sections = sealed_sections(base, fetch=fetch, pause=pause) or sections
        keep_sections(retailer, sections)
    if not sections:
        missed = short if short is not None else []
        for product in shopify_pages(f"{base}/products.json", fetch, pause, short=missed):
            yield from offers_of(product)
        if any(reason.startswith(f"page {SHOPIFY_PAGE_LIMIT + 1} of {base}/products.json") for reason in missed):
            picked = sealed_sections(base, fetch=fetch, pause=pause)
            if picked:
                keep_sections(retailer, picked)
                logger.warning("%s: more products than Shopify lists (%d pages); read from %d sealed sections from the "
                               "next read", retailer.name, SHOPIFY_PAGE_LIMIT, len(picked))
        return
    # A shop that sells far more than cards (Zatu: board games, puzzles, books) is read from its card
    # collections, so the thousands of other products never reach the matcher. A product in two of them
    # is read once.
    seen = set()
    for section in sections:
        for product in shopify_pages(f"{base}/collections/{section}/products.json", fetch, pause, short=short):
            handle = product.get("handle")
            if handle in seen:
                continue
            seen.add(handle)
            yield from offers_of(product)
    in_sections = set(seen)
    kept = [h for h in (retailer.extra_products or "").split() if h not in in_sections]
    if not own:
        # Read by the sections the reader picked: every product of ours already listed outside them is read on its own,
        # so nothing known drops out of sight when a shop is first read this way.
        kept = [h for h in known_handles(retailer) if h not in in_sections and h not in kept] + kept
    extras = list(dict.fromkeys(kept))
    # The shop's newest products: one of ours filed outside the card collections joins the extras.
    try:
        for product in shopify_pages(f"{base}/products.json", fetch, pause, max_pages=NEWEST_PAGES):
            handle = product.get("handle")
            if handle in seen or not ours(product):
                continue
            seen.add(handle)
            if handle not in extras:
                extras.append(handle)
            yield from offers_of(product)
    except ImportError_ as exc:
        logger.warning("%s: newest products not read: %s", retailer.name, exc)
        if short is not None:
            # A product only found among the newest is left as it was, not taken as gone.
            short.append(f"the newest products of {base} were not read ({exc})")
    # Then every extra not met above, one by one, the newest kept when there are too many. One the shop
    # has deleted, or that is no longer ours, goes.
    extras = extras[-MAX_EXTRA_PRODUCTS:]
    unread = []
    for handle in list(extras):
        if handle in seen:
            continue
        if pause:
            time.sleep(pause)
        try:
            product = js_product(json.loads(fetch(f"{base}/products/{handle}.js")))
        except CoolingDown as exc:
            # The shop asked us to stop: nothing more is asked, and the products not read keep their last state.
            unread.append(f"{base}/products/{handle}.js and the extras after it were not read ({exc})")
            break
        except ImportError_ as exc:
            if gone(exc):
                extras.remove(handle)
            else:
                # A busy shop keeps the handle for the next read, and its product keeps its last state.
                unread.append(f"{base}/products/{handle}.js was not read ({exc})")
            continue
        except json.JSONDecodeError:
            continue
        if not ours(product):
            extras.remove(handle)
            continue
        seen.add(handle)
        yield from offers_of(product)
    if unread:
        logger.warning("%s: %d of its products read one by one were not read, so they keep their last state: %s",
                       retailer.name, len(unread), unread[0])
        if short is not None:
            short.extend(unread)
    text = "\n".join(extras)
    if text != (retailer.extra_products or ""):
        type(retailer).objects.filter(pk=retailer.pk).update(extra_products=text)
        retailer.extra_products = text


# The pre-order pulse ----------------------------------------------------------

# Pages of one collection read in a pulse, as for the pre-order collections of a whole-shop read.
COLLECTION_PAGES = 20
PULSE_NOTE = "Pre-order pulse"
HTTP_STATUS = re.compile(r"HTTP Error (\d{3})\b")


@dataclass
class Pulse:
    """What one look at a shop's collections did."""

    read: list = dataclasses.field(default_factory=list)   # handles whose products were read and applied
    run: ImportRun | None = None
    error: str = ""
    status: int | None = None   # the HTTP status of a failed request, when it gave one
    updated: int = 0
    no_list: bool = False   # the shop has no collection list, so it is looked at weekly


def status_of(error):
    found = HTTP_STATUS.search(str(error))
    return int(found.group(1)) if found else None


def tracked_collections(listed):
    """{handle: (kind, products_count, updated_at)} for the collections in a collections.json answer the pulse watches."""
    tracked = {}
    for collection in listed:
        if not isinstance(collection, dict):
            continue
        handle = str(collection.get("handle") or "")[:200]
        kind = collection_kind(handle)
        if kind is None:
            continue
        try:
            count = int(collection.get("products_count") or 0)
        except (TypeError, ValueError):
            count = 0
        tracked[handle] = (kind, count, parse_published(collection.get("updated_at")))
    return tracked


def collection_products(base, handle, fetch, pause=0.0, stop=None):
    """The products of one collection, page by page. Returns (products, finished): ``finished`` is False
    when ``stop()`` said time was up before the last page, so the collection is read again next time."""
    products, first = [], None
    for page in range(1, COLLECTION_PAGES + 1):
        if page > 1:
            if stop is not None and stop():
                return products, False
            if pause:
                time.sleep(pause)
        try:
            items = json.loads(fetch(f"{base}/collections/{handle}/products.json?limit=250&page={page}")).get("products", [])
        except (json.JSONDecodeError, UnicodeDecodeError, AttributeError) as exc:
            raise ImportError_(f"{base} did not return Shopify JSON for {handle}") from exc
        if not items or not isinstance(items, list):
            break
        if page == 1:
            first = items[0].get("handle")
        elif items[0].get("handle") == first:
            break   # the shop repeats its first page instead of ending
        products.extend(item for item in items if isinstance(item, dict))
        if len(items) < 250:
            break
    return products, True


def poll_collections(retailer, fetch=fetch, now=None, pause=0.0, stop=None):
    """One look at a Shopify shop's collection list, reading only the watched collections that changed.

    One request for /collections.json. A watched collection (named for pre-orders, coming soon, new
    releases or new arrivals) whose product count or change time moved since the last look, or that is
    new, has its products read (up to COLLECTION_PAGES pages) and applied like a shop read that covers
    part of the shop, on an ImportRun noted as the pulse. A product from a pre-order or coming soon
    collection is a pre-order while available; one from a new releases or arrivals collection is applied
    only when its own title or tags say pre-order, because being new says nothing about stock.

    A shop that answers 404 or not JSON has no collection list: it is marked so and looked at weekly.
    The look is stamped before the request, so a pulse that fails is not repeated in a loop. ``stop`` is
    asked between requests; a pre-order collection left part read is read again at the next look. Pre-order
    and coming soon collections are read before new arrivals, and one collection that cannot be read is
    noted on the run without stopping the others (a 429 still ends the look).
    """
    now = now or timezone.now()
    base = retailer.source_url.rstrip("/")
    Retailer.objects.filter(pk=retailer.pk).update(collections_polled_at=now)
    retailer.collections_polled_at = now
    pulse = Pulse()

    def has_list(ok):
        pulse.no_list = not ok
        if retailer.collections_ok is not ok:
            Retailer.objects.filter(pk=retailer.pk).update(collections_ok=ok)
            retailer.collections_ok = ok

    try:
        listed = json.loads(fetch(f"{base}/collections.json?limit=250")).get("collections")
        if not isinstance(listed, list):
            raise ValueError("no collections")
    except ImportError_ as exc:
        pulse.error, pulse.status = str(exc)[:300], status_of(exc)
        if pulse.status in (404, 410) or isinstance(exc, RobotsRefused):
            has_list(False)
        return pulse
    except (ValueError, UnicodeDecodeError, AttributeError):
        has_list(False)
        pulse.error = f"{base} has no collection list"
        return pulse
    has_list(True)

    tracked = tracked_collections(listed)
    known = {row.handle: row for row in RetailerCollection.objects.filter(retailer=retailer)}
    gone = [handle for handle in known if handle not in tracked]
    if gone:
        RetailerCollection.objects.filter(retailer=retailer, handle__in=gone).delete()
    # Pre-order and coming soon collections first: a large new arrivals collection listed before them
    # must not spend the pulse's time on products that are only new.
    changed = sorted(
        (
            handle for handle, (_kind, count, updated) in tracked.items()
            if handle not in known or known[handle].products_count != count or known[handle].updated_at != updated
        ),
        key=lambda handle: tracked[handle][0] != PREORDER_KIND,
    )
    if not changed:
        return pulse

    pulse.run = run = ImportRun.objects.create(retailer=retailer, note=f"{PULSE_NOTE}: {', '.join(changed)}"[:200])
    found = updated = 0
    unmatched, failed = [], []
    try:
        # As a whole-shop read does: prices in another currency are never applied.
        currency = shop_currency(base, fetch=fetch)
        if currency and currency != "GBP":
            raise ImportError_(f"{base} prices in {currency}, not pounds. Prices were not imported.")
        for attempt, handle in enumerate(changed):
            if attempt and stop is not None and stop():
                break
            kind, count, changed_at = tracked[handle]
            try:
                products, finished = collection_products(base, handle, fetch, pause=pause, stop=stop)
            except ImportError_ as exc:
                # A shop throttling the pulse ends it; one collection that cannot be read is noted and the
                # rest are still read, so it never blocks the collections listed after it.
                if status_of(exc) == 429:
                    raise
                failed.append(str(exc))
                pulse.status = status_of(exc)
                continue
            offers = []
            for product in products:
                for offer in product_offers(base, product, preorder=kind == PREORDER_KIND):
                    if kind == PREORDER_KIND or offer.availability == Listing.Availability.PREORDER:
                        offers.append(offer)
            if offers:
                n, changed_count, missed = apply_offers(retailer, offers, run=run, complete=False)
                found, updated, unmatched = found + n, updated + changed_count, unmatched + missed
            # A new arrivals collection read part way counts as read, so a large one is not read again from
            # its first page at every look; shops usually list it newest first and the whole read sees the rest.
            if finished or kind == NEW_KIND:
                RetailerCollection.objects.update_or_create(
                    retailer=retailer, handle=handle,
                    defaults={"products_count": count, "updated_at": changed_at, "last_read_at": now},
                )
                pulse.read.append(handle)
        if failed:
            run.error = pulse.error = " ".join(failed)[:300]
    except ImportError_ as exc:
        run.error = pulse.error = str(exc)[:300]
        pulse.status = status_of(exc)
    except Exception as exc:
        run.error = f"The pulse stopped on an unexpected error: {type(exc).__name__}: {exc}"[:300]
        raise
    finally:
        run.offers_found, run.listings_updated = found, updated
        run.unmatched = unmatched_text(unmatched)
        run.finished_at = timezone.now()
        run.save()
        pulse.updated = updated
        if updated:
            from .signals import clear_list_caches

            clear_list_caches(force=True)
    return pulse


# Any website: sitemap + schema.org product data -----------------------------

SITEMAP_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>", re.I)
SITEMAP_LASTMOD = re.compile(r"<lastmod>\s*([^<\s]+)\s*</lastmod>", re.I)
SITEMAP_ENTRY_END = re.compile(r"</(?:url|sitemap)\s*>", re.I)
JSON_LD = re.compile(r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S)
META = re.compile(r"<meta[^>]+(?:property|name)=[\"']([^\"']+)[\"'][^>]+content=[\"']([^\"']*)[\"']", re.I)
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
# What a shop's own page says that makes it no sealed product, whatever its title: an offer of a used item
# (schema.org UsedCondition, DamagedCondition or RefurbishedCondition), a breadcrumb filing it under single
# cards, or a description that calls it a card from a product. Magic Madhouse sells the cards of My First Battle
# Deck as "My First Battle Deck: Pikachu Deck / Electabuzz", filed under "Pokémon Singles", in "Mint / Near Mint"
# condition, marked UsedCondition and described as "... is a Basic Pokemon Card from the My First Battle Deck":
# twenty of them were pages on the site on 24 Oct 2026.
USED_CONDITION = re.compile(r"[\"']itemCondition[\"']\s*:\s*[\"'][^\"']*(?:Used|Damaged|Refurbished)Condition|"
                            r"itemprop=[\"']itemCondition[\"'][^>]*(?:href|content)=[\"'][^\"']*(?:Used|Damaged|Refurbished)Condition",
                            re.I)
SINGLES_CRUMB = re.compile(r"\bsingles?\b|\bsingle cards?\b", re.I)
SINGLE_CARD_TEXT = re.compile(r"\bis an? (?:[\w'’-]+ ){0,4}card from\b", re.I)
CRUMB_LIST = re.compile(r"itemtype=[\"']https?://schema\.org/BreadcrumbList[\"'][^>]*>(.*?)</(?:ol|ul|nav)>", re.I | re.S)
CRUMB_NAME = re.compile(r"itemprop=[\"']name[\"'][^>]*>([^<]+)<|<meta[^>]+itemprop=[\"']name[\"'][^>]+content=[\"']([^\"']+)",
                        re.I)
PRODUCT_PATH_WORDS = ("/product", "/products/", "/p/", "/item", "/shop/", "-p-")
MAX_PAGES = 3000   # pages of one shop kept in its index, the ones worth fetching first
# Pages fetched in one read: about ten minutes at one every two seconds, so a website shop can be read every hour
# and still never be read more than a third of the time (the owner, 24 Nov 2026: "all stores must update at least
# every hour"). A 3,000 page shop is read through in ten reads, well inside RECHECK_UNCHANGED. It was 600, twenty
# minutes, and a website shop was read about every two hours or less often.
PAGES_PER_READ = 300
READ_SECONDS = 600      # and the time that is meant to take, for a shop whose robots.txt asks for a longer wait
# A page unread this long is read before any page the sitemap says has changed, and a page the
# sitemap dates as unchanged is read again once it is this old. Its listing then never nears the
# 72 hour stale cutoff, even when a shop dates hundreds of pages as changed on every read, and a
# stock change the shop does not date is caught within a day.
RECHECK_UNCHANGED = timedelta(hours=24)
# But a page behind a price the site shows as buyable is read on every read of its shop, whatever the sitemap says, once
# it has gone unread this long. Until 31 Dec 2026 it waited out RECHECK_UNCHANGED like any other: a plan was built on
# a price read 20 hours before at a shop read every 3 hours (the owner: "no one should ever be 20 hours").
RECHECK_LIVE = timedelta(hours=1)
NEW_PAGES_ROOM = 60     # of a read's pages, the places pages never read keep ahead of those
# A page missing from the sitemap this long has gone from the shop.
PAGE_FORGOTTEN_AFTER = timedelta(days=30)
MAX_SITEMAPS = 500
INFORMATIVE_SITEMAP = 50   # this many product-looking pages and the rest of the sitemap is skipped
SITEMAP_WORKERS = 4


def sitemap_lastmod(text):
    """A sitemap <lastmod> as an aware datetime, or None when missing or unreadable."""
    from datetime import datetime, time as time_, timezone as tz

    from django.utils.dateparse import parse_date, parse_datetime

    if not text:
        return None
    try:
        when = parse_datetime(text)
        if when is None:
            day = parse_date(text)
            when = datetime.combine(day, time_.min) if day else None
        if when is None:
            return None
        if timezone.is_naive(when):
            when = when.replace(tzinfo=tz.utc)
        # Stored in UTC, so a date at the edge of the calendar ("0001-01-01T00:00:00+01:00") fails
        # here, where it is only unreadable, and not when the index is saved, where it would stop the read.
        return when.astimezone(tz.utc)
    except (ValueError, OverflowError):
        return None


def sitemap_pages(base, fetch=fetch, limit=MAX_PAGES, must_answer=False):
    """(address, lastmod) for every page the site's sitemap(s) list, product-looking ones first.

    lastmod is None when the sitemap does not date the page. With ``must_answer``, a site that
    answered neither robots.txt nor any sitemap raises ImportError_, so a shop that cannot be reached
    counts as a failed read instead of a read that found nothing. So does one whose robots.txt closes every
    sitemap to us (RobotsRefused).
    """
    from . import robots

    found, seen, queue = {}, set(), [f"{base}/sitemap.xml", f"{base}/sitemap_index.xml", f"{base}/xmlsitemap.php"]
    answered, failed, sitemaps = [], [], []
    try:
        rules = fetch(f"{base}/robots.txt")[:ROBOTS_BYTES].decode("utf-8", "replace")
        robots.prepare(base)
        answered.append(True)
        # Only sitemaps on the shop's own site: a robots.txt cannot send the reader elsewhere.
        listed = [line.split(":", 1)[1].strip() for line in rules.splitlines() if line.lower().startswith("sitemap:")]
        queue = [url for url in listed if same_site(url, base)] + queue
    except ImportError_ as exc:
        failed.append(exc)
    # Read every sitemap file (up to MAX_SITEMAPS of them) before ranking, so
    # a shop that lists its accessories first still gets its sealed products
    # fetched. The page limit is applied after ranking. Sitemap files are
    # static and large, so a few are read at once.
    def read(url):
        try:
            text = fetch(url).decode("utf-8", "replace")
        except ImportError_ as exc:
            failed.append(exc)
            return ""
        answered.append(True)
        sitemaps.append(url)
        return text

    with ThreadPoolExecutor(max_workers=SITEMAP_WORKERS) as pool:
        while queue and len(seen) < MAX_SITEMAPS:
            batch = []
            while queue and len(batch) < SITEMAP_WORKERS and len(seen) < MAX_SITEMAPS:
                url = queue.pop(0)
                if url not in seen:
                    seen.add(url)
                    batch.append(url)
            for text in pool.map(read, batch):
                for entry in SITEMAP_ENTRY_END.split(text):
                    locs = SITEMAP_LOC.findall(entry)
                    # A date belongs to a page only when its entry names that one page.
                    dated = SITEMAP_LASTMOD.search(entry) if len(locs) == 1 else None
                    lastmod = sitemap_lastmod(dated.group(1)) if dated else None
                    for loc in locs:
                        loc = loc.replace("&amp;", "&")
                        if not same_site(loc, base):
                            continue   # a sitemap lists the shop's own pages, and only those are read
                        if loc.endswith(".xml") or "sitemap" in loc.lower():
                            queue.append(loc)
                        elif loc not in found or (lastmod and (found[loc] is None or lastmod > found[loc])):
                            found[loc] = lastmod
    if must_answer and not answered and failed:
        raise ImportError_(str(failed[-1]))
    refused = [exc for exc in failed if isinstance(exc, RobotsRefused)]
    if must_answer and not sitemaps and refused:
        raise refused[0]      # its robots.txt closes its sitemaps to us: not a shop with nothing in it
    found = [(u, lastmod) for u, lastmod in found.items() if not u.lower().endswith((".jpg", ".png", ".webp", ".pdf"))]
    ranked = [(rank, i, page) for i, page in enumerate(found) if (rank := page_rank(page[0])) is not None]
    ranked.sort(key=lambda row: row[:2])
    # When the sitemap clearly marks its product pages, the pages that read as
    # neither product nor game (blog posts, guides, policies) are not worth an hour.
    if sum(1 for rank, _i, _p in ranked if rank <= 1) >= INFORMATIVE_SITEMAP:
        ranked = [row for row in ranked if row[0] <= 1]
    return [page for _rank, _i, page in ranked[:limit]]


def sitemap_urls(base, fetch=fetch, limit=MAX_PAGES):
    """Every page address listed in the site's sitemap(s), product-looking ones first."""
    return [url for url, _lastmod in sitemap_pages(base, fetch=fetch, limit=limit)]


def slug_words(url):
    """The last path segment of a page address as words: 'pokemon-151-etb' -> 'pokemon 151 etb'."""
    path = urllib.parse.urlsplit(url).path.rstrip("/")
    return re.sub(r"[-_+]+", " ", path.rsplit("/", 1)[-1]).strip()


# Path segments under which shops list many products: "/collections/booster-boxes", "/product-category/pokemon".
LIST_MARKS = {"collections", "collection", "category", "categories", "product-category", "shop"}
# Words of a section of a shop: its games, languages and kinds of product in the plural ("booster-boxes",
# "3-pack-blisters", "mini-tins", "other"). A page named only by these lists products.
SECTION_WORDS = {
    "english", "japanese", "korean", "chinese", "simplified", "traditional", "thai", "indonesian", "german", "french",
    "italian", "spanish", "portuguese", "booster", "boosters", "box", "boxes", "pack", "packs", "bundles", "tins",
    "mini", "blisters", "sleeved", "collections", "illustration", "super", "premium", "ultra", "special", "ex",
    "elite", "trainer", "decks", "starter", "battle", "other", "sealed", "products", "accessories", "displays",
    "cases", "etbs", "all", "new", "pre", "orders", "preorders", "latest", "arrivals", "sale", "collection", "blister",
    "tin", "bundle", "deck", "display", "case", "etb", "kits", "gift", "sets",
}


def listing_page(url):
    """True when a shop's address is a list of products, not one product: a Shopify collection without
    "/products/", or a section of the shop named only by its game, language and kinds of product
    ("maxoncards.co.uk/shop/pokemon/japanese/booster-boxes", "/shop/dandadan"). Such a page shows many
    products, so whatever one title a read takes from it is never a listing."""
    path = urllib.parse.urlsplit(url or "").path.lower().strip("/")
    segments = [segment for segment in path.split("/") if segment]
    if not segments or "products" in segments or "product" in segments:
        return False
    marks = [i for i, segment in enumerate(segments) if segment in LIST_MARKS]
    if not marks:
        return False
    rest = segments[marks[0] + 1:]
    if segments[marks[0]] in ("collections", "collection"):
        return True
    if not rest:
        return True
    return all(section_segment(segment) for segment in rest)


def section_segment(segment):
    """Whether one segment of an address names a section of a shop rather than a product."""
    words = [word for word in re.split(r"[-_+]+", segment) if word]
    if len(words) == 1 and not any(ch.isdigit() for ch in words[0]):
        return True   # "pokemon", "dandadan", "english": a product's address names more than one word
    text = " ".join(words)
    game = find_game(text)
    if game is not None:
        names = next(names for slug, _n, _s, names in GAMES if slug == game)
        for name in names:
            text = text.replace(name, " ")
        if not text.strip(" -"):
            return True
    # A number only as a count of packs ("3-pack-blisters"): "151-booster-packs" is a set's packs.
    counts = all(word in SECTION_WORDS or (word.isdigit() and words[i + 1:i + 2] == ["pack"])
                 for i, word in enumerate(words))
    return counts and any(word.endswith("s") for word in words if not word.isdigit())


def page_rank(url):
    """Order sitemap pages so the ones worth fetching come first.

    Big shops list every single card and accessory, far more pages than we can
    fetch each hour. The address usually carries the product title, so: pages
    whose address reads as a sealed product go first, then addresses that say
    nothing about a game, and a page whose address names a game but reads as a
    single card or accessory is skipped (None).
    """
    if listing_page(url):
        return None
    words = slug_words(url)
    if classify(words):
        return 0
    if find_game(words):
        return None
    return 1 if any(w in url.lower() for w in PRODUCT_PATH_WORDS) else 2


def _walk(node):
    if isinstance(node, list):
        for item in node:
            yield from _walk(item)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "itemListElement", "item", "mainEntity"):
            if key in node:
                yield from _walk(node[key])


def page_availability(availability, html):
    """A page's stock as its data gives it, but a pre-order when its own buy button says so (buy_button_preorder):
    many shops' data says in stock while the button reads Pre-order."""
    if availability == Listing.Availability.IN_STOCK and buy_button_preorder(html):
        return Listing.Availability.PREORDER
    return availability


def _availability(text):
    text = (text or "").lower()
    if "preorder" in text or "pre-order" in text:
        return Listing.Availability.PREORDER
    if "outofstock" in text or "out_of_stock" in text or "soldout" in text or "discontinued" in text:
        return Listing.Availability.OUT_OF_STOCK
    return Listing.Availability.IN_STOCK


OUT_OF_STOCK_HINTS = re.compile(
    r"schema\.org/OutOfStock|\"instock\"\s*:\s*false|\"available_to_sell\"\s*:\s*0\b|"
    r"<button[^>]*add[- ]?to[- ]?(?:cart|basket)[^>]*\bdisabled\b|<button[^>]*\bdisabled\b[^>]*add[- ]?to[- ]?(?:cart|basket)",
    re.I,
)


def page_stock_hint(html):
    """"outofstock" when the page carries an explicit sold-out signal, else "" (in stock).

    A visible "Add to Cart" button proves nothing: shops render it disabled
    when the item is sold out.
    """
    if OUT_OF_STOCK_HINTS.search(html):
        return "outofstock"
    if re.search(r"out of stock|sold out", html, re.I) and not re.search(r"add to (?:cart|basket)", html, re.I):
        return "outofstock"
    return ""


def page_description(html, meta=None):
    """The page's Open Graph or meta description, or "" (the schema.org description comes first)."""
    if meta is None:
        meta = {key.lower(): value for key, value in META.findall(html)}
    return meta.get("og:description") or meta.get("description") or ""


def offer_price(offers):
    """(price, currency) from a schema.org Offer, or (None, "GBP"). WooCommerce can give the price only in
    priceSpecification, where an entry marked ListPrice or StrikethroughPrice is the price before a sale."""
    price = money(offers.get("price") or offers.get("lowPrice"))
    if price is not None:
        return price, (offers.get("priceCurrency") or "GBP").upper()
    specs = offers.get("priceSpecification") or []
    for spec in specs if isinstance(specs, list) else [specs]:
        if isinstance(spec, dict) and not re.search(r"ListPrice|Strikethrough", str(spec.get("priceType", ""))):
            price = money(spec.get("price"))
            if price is not None:
                return price, (spec.get("priceCurrency") or offers.get("priceCurrency") or "GBP").upper()
    return None, "GBP"


LIST_PRICE_TYPE = re.compile(r"ListPrice|Strikethrough|MSRP|SRP")


def offer_list_price(offers):
    """The RRP or before-sale price a schema.org Offer gives in pounds (a priceSpecification marked ListPrice,
    StrikethroughPrice, MSRP or SRP), or NO_LIST_PRICE."""
    specs = offers.get("priceSpecification") or []
    for spec in specs if isinstance(specs, list) else [specs]:
        if (isinstance(spec, dict) and LIST_PRICE_TYPE.search(str(spec.get("priceType", "")))
                and (spec.get("priceCurrency") or offers.get("priceCurrency") or "GBP").upper() == "GBP"):
            price = money(spec.get("price"))
            if price:
                return price
    return NO_LIST_PRICE


def breadcrumbs(html, nodes=()):
    """The names in the page's breadcrumb trail, from its schema.org data or its microdata."""
    names = []
    for node in nodes:
        kind = node.get("@type", "")
        if "BreadcrumbList" in (kind if isinstance(kind, list) else [kind]):
            for item in node.get("itemListElement") or []:
                if isinstance(item, dict):
                    inner = item.get("item")
                    name = item.get("name") or (inner.get("name") if isinstance(inner, dict) else "")
                    if name:
                        names.append(str(name))
    for block in CRUMB_LIST.findall(html):
        names += [html_.unescape(a or b).strip() for a, b in CRUMB_NAME.findall(block)]
    return names


def calls_itself_a_card(title, description):
    """Whether a description opens by calling the item a card from a product: "My First Battle Deck: Pikachu Deck /
    Electabuzz is a Basic Pokemon Card from the My First Battle Deck". Only the item itself, named as in its title:
    a sealed box's description may say its promo "is a full art card from" a set."""
    found = SINGLE_CARD_TEXT.search(description or "")
    if not found or not title:
        return False
    def plain(text):
        return " ".join(re.sub(r"[^\w/&]+", " ", html_.unescape(text).lower()).split())
    return plain(description[:found.start()]) == plain(title)


# A shop's own tag for a single card: "Single Card", "Singles", "type:single-card". The whole tag, so "Pokemon
# Singles & Sealed" never counts.
SINGLES_TAG = re.compile(r"^\s*(?:type\s*[:=]\s*)?singles?(?:[\s_-]+cards?)?\s*$", re.I)


def feed_not_sealed(title="", description=None, tags=()):
    """Why a shop's description or tags say an item is no sealed product, whatever its title, or "". Read for every
    offer, so a shop read from a feed is held to the description rule a product page is (Winston's Emporium tags its
    single cards "type:single-card", Nov 2026)."""
    if any(SINGLES_TAG.match(str(tag)) for tag in tags or ()):
        return "the shop tags it as a single card"
    if description and calls_itself_a_card(title, description):
        return "the shop calls it a single card"
    return ""


def not_sealed_reason(html, title="", description="", nodes=()):
    """Why a product page says it is no sealed product, whatever its title, or "": see USED_CONDITION."""
    if USED_CONDITION.search(html):
        return "the shop sells it used"
    if any(SINGLES_CRUMB.search(name) and "sealed" not in name.lower() for name in breadcrumbs(html, nodes)):
        return "the shop files it under single cards"
    if calls_itself_a_card(title, description):
        return "the shop calls it a single card"
    return ""


def remove_not_sealed(listing_pks):
    """Remove shop listings that are not sealed products after all (a single card, a used item). A product no
    other shop lists was made from them, so its eBay and Amazon listings go too: the hourly tidy then retires
    the page (its address answers 410 Gone). The price history loses the days they set, and today's is worked
    out again. Returns how many went."""
    rows = list(Listing.objects.filter(pk__in=list(listing_pks))
                .only("pk", "product_id", "delivery_known", "delivered_price"))
    if not rows:
        return 0
    pks = {listing.pk for listing in rows}
    products = {listing.product_id for listing in rows}
    shops_left = set(Listing.objects.filter(product_id__in=products).exclude(pk__in=pks)
                     .exclude(retailer__source_type__in=pricing.MARKETPLACES).values_list("product_id", flat=True))
    orphaned = products - shops_left
    Listing.objects.filter(Q(pk__in=pks) | Q(product_id__in=orphaned)).delete()
    # The days each set the low of go too: it was never this product (pricing.forget_listing).
    for listing in rows:
        pricing.forget_listing(listing, park=False)
    return len(pks)


def page_offer(url, html):
    """An Offer from a product page's schema.org data or Open Graph tags, or None. A page whose data names
    several products is a list of them (a shop's category page), not one product's page: None."""
    if listing_page(url):
        return None
    named = set()
    every_node = []
    for block in JSON_LD.findall(html):
        try:
            data = json.loads(block.strip(), strict=False)
        except json.JSONDecodeError:
            continue
        for node in _walk(data):
            every_node.append(node)
            kind = node.get("@type", "")
            if "Product" in (kind if isinstance(kind, list) else [kind]) and node.get("name"):
                named.add(" ".join(str(node["name"]).lower().split()))
    if len(named) > 1:
        return None
    for block in JSON_LD.findall(html):
        try:
            data = json.loads(block.strip(), strict=False)  # some shops leave control characters in descriptions
        except json.JSONDecodeError:
            continue
        for node in _walk(data):
            kind = node.get("@type", "")
            kinds = kind if isinstance(kind, list) else [kind]
            if "Product" not in kinds:
                continue
            offers = node.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            price, currency = offer_price(offers)
            if price is None or currency != "GBP":
                continue
            image = node.get("image") or ""
            if isinstance(image, list):
                image = image[0] if image else ""
            if isinstance(image, dict):
                image = image.get("url", "")
            ean = clean_ean(node.get("gtin13") or node.get("gtin") or node.get("gtin14") or node.get("gtin12") or "")
            if not ean:
                upc = re.search(r'"(?:upc|gtin|ean|barcode)"\s*:\s*"(\d{8,14})"', html)
                ean = clean_ean(upc.group(1)) if upc else ""
            description = clean_description(node.get("description") or page_description(html))
            title = html_.unescape(str(node.get("name", ""))).strip()
            return Offer(
                title=title,
                url=offers.get("url") or url,
                price=price,
                ean=ean,
                sku=clean_sku(scalar(node.get("sku")) or scalar(offers.get("sku")) or scalar(node.get("mpn"))),
                availability=page_availability(_availability(str(offers.get("availability", ""))), html),
                image=image,
                description=description,
                not_sealed=not_sealed_reason(html, title, description, every_node),
                list_price=offer_list_price(offers),
            )
    meta = {key.lower(): value for key, value in META.findall(html)}
    upc = re.search(r'"(?:upc|gtin|ean|barcode)"\s*:\s*"(\d{8,14})"', html)
    if "product:price:amount" in meta and meta.get("product:price:currency", "GBP").upper() == "GBP":
        price = money(meta["product:price:amount"])
        if price is not None:
            title = meta.get("og:title") or (TITLE.search(html).group(1).strip() if TITLE.search(html) else "")
            description = clean_description(page_description(html, meta))
            return Offer(
                title=title, url=url, price=price,
                ean=clean_ean(meta.get("product:gtin13") or meta.get("product:ean") or meta.get("product:gtin") or (upc.group(1) if upc else "")),
                availability=page_availability(
                    _availability(meta.get("product:availability", "") or page_stock_hint(html)), html),
                image=meta.get("og:image", ""),
                description=description,
                not_sealed=not_sealed_reason(html, title, description, every_node),
            )
    return None


def index_pages(retailer, pages, now=None):
    """Record the sitemap's pages for ``retailer``. Returns {address: (page pk, last fetched)}."""
    now = now or timezone.now()
    rows = [
        ShopPage(retailer=retailer, url=url, slug_words=slug_words(url)[:300], lastmod=lastmod, last_seen_at=now)
        for url, lastmod in pages
        if len(url) <= 1000
    ]
    ShopPage.objects.bulk_create(
        rows, batch_size=500, update_conflicts=True,
        unique_fields=["retailer", "url"], update_fields=["lastmod", "last_seen_at"],
    )
    wanted = {row.url for row in rows}
    return {
        url: (pk, fetched)
        for pk, url, fetched in ShopPage.objects.filter(retailer=retailer).values_list("pk", "url", "last_fetched_at")
        if url in wanted
    }


def pages_to_read(retailer, pages, limit=PAGES_PER_READ, now=None):
    """The (page pk, address) pairs one read fetches, in order, after indexing ``pages``.

    Up to NEW_PAGES_ROOM pages never fetched come first, in sitemap rank order; then the pages of listings in stock
    or on pre-order unread for RECHECK_LIVE; then the other pages never fetched; then pages unread for RECHECK_UNCHANGED,
    so no listing nears the stale cutoff however many pages the sitemap calls changed; then pages
    the sitemap dates after their last fetch; then undated pages. Each group is longest unread
    first. A page the sitemap dates before its last fetch waits until it is overdue. A date in the
    future cannot be true, so it counts as no date: otherwise the page would count as changed on
    every read for ever.
    """
    now = now or timezone.now()
    pages = [(url, lastmod if lastmod is None or lastmod <= now else None) for url, lastmod in pages]
    index = index_pages(retailer, pages, now=now)
    buyable = {page_key(url) for url in Listing.objects.filter(
        retailer=retailer, is_active=True, availability__in=Listing.BUYABLE).values_list("url", flat=True)}
    never, live, overdue, changed, undated = [], [], [], [], []
    for position, (url, lastmod) in enumerate(pages):
        if url not in index:
            continue
        pk, fetched = index[url]
        if fetched is None:
            never.append((position, pk, url))
        elif fetched <= now - RECHECK_LIVE and page_key(url) in buyable:
            live.append((fetched, position, pk, url))
        elif fetched <= now - RECHECK_UNCHANGED:
            overdue.append((fetched, position, pk, url))
        elif lastmod is not None and lastmod > fetched:
            changed.append((fetched, position, pk, url))
        elif lastmod is None:
            undated.append((fetched, position, pk, url))
    order = never[:NEW_PAGES_ROOM] + sorted(live) + never[NEW_PAGES_ROOM:] + sorted(overdue) + sorted(changed) + sorted(undated)
    return [tuple(row[-2:]) for row in order[:limit]]


def website_offers(retailer, fetch=fetch, pause=0.5, limit=PAGES_PER_READ):
    """Offers from up to ``limit`` of the product pages the site's sitemap lists.

    Every page is indexed as a ShopPage, and each fetch is stamped on its page, so the next read
    carries on where this one stopped.
    """
    from . import robots

    base = retailer.source_url.rstrip("/")
    listed = sitemap_pages(base, fetch=fetch, must_answer=True)
    # A page the shop's robots.txt closes to us is never sent for (open_with_retries), so it is left out here too, or
    # it would stand at the front of every read and take a page's place.
    shut = robots.closed(url for url, _lastmod in listed)
    pages = [page for page in listed if page[0] not in shut]
    if listed and not pages:
        raise RobotsRefused(listed[0][0])
    if len(pages) < len(listed):
        logger.info("%s: %d of its %d pages are left out, as its robots.txt asks", retailer.name,
                    len(listed) - len(pages), len(listed))
    # A shop that asks for a long wait between requests has fewer pages read at a time, so a read still ends.
    waited = robots.delay_for(base)
    if waited:
        limit = min(limit, max(1, int(READ_SECONDS / waited)))
    for page_pk, url in pages_to_read(retailer, pages, limit=limit):
        try:
            html = fetch(url).decode("utf-8", "replace")
        except ImportError_:
            html = None
        # Stamped even when the page fails, so a broken page cannot hold the front of every read.
        ShopPage.objects.filter(pk=page_pk).update(last_fetched_at=timezone.now())
        offer = page_offer(url, html) if html is not None else None
        if offer and offer.title:
            # Some shops leave the game out of the title ("Kyurem V Collection
            # Box") but put it in the address, so the address words go along
            # as a tag for the classifier to read.
            if not offer.tags:
                offer = dataclasses.replace(offer, tags=(slug_words(url),))
            yield dataclasses.replace(offer, page_pk=page_pk)
        if pause:
            time.sleep(pause)


def forget_pages(now=None, dry_run=False):
    """Remove pages no sitemap has listed for PAGE_FORGOTTEN_AFTER. Returns how many."""
    gone = ShopPage.objects.filter(last_seen_at__lt=(now or timezone.now()) - PAGE_FORGOTTEN_AFTER)
    if dry_run:
        return gone.count()
    # A few at a time, so nobody waits long for the database behind them.
    ids = list(gone.values_list("pk", flat=True))
    return sum(ShopPage.objects.filter(pk__in=ids[start:start + 200]).delete()[0] for start in range(0, len(ids), 200))


# CSV feed -------------------------------------------------------------------

AVAILABILITY_WORDS = {
    "in_stock": Listing.Availability.IN_STOCK,
    "in stock": Listing.Availability.IN_STOCK,
    "instock": Listing.Availability.IN_STOCK,
    "preorder": Listing.Availability.PREORDER,
    "pre-order": Listing.Availability.PREORDER,
    "pre_order": Listing.Availability.PREORDER,
    "out_of_stock": Listing.Availability.OUT_OF_STOCK,
    "out of stock": Listing.Availability.OUT_OF_STOCK,
    "outofstock": Listing.Availability.OUT_OF_STOCK,
}


GOOGLE_NS = "{http://base.google.com/ns/1.0}"
ATOM_NS = "{http://www.w3.org/2005/Atom}"


def xml_feed_offers(text):
    """Offers from a Google Shopping feed (RSS 2.0 or Atom with the g: namespace)."""
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ImportError_(f"The feed is not valid XML: {exc}") from exc
    items = root.iter("item") if root.find("channel") is not None else root.iter(f"{ATOM_NS}entry")

    def field(item, name):
        node = item.find(f"{GOOGLE_NS}{name}")
        if node is None:
            node = item.find(name)
        if node is None:
            node = item.find(f"{ATOM_NS}{name}")
        return (node.text or "").strip() if node is not None and node.text else ""

    for item in items:
        price = money(field(item, "sale_price") or field(item, "price"))
        url = field(item, "link")
        if not url:
            link = item.find(f"{ATOM_NS}link")
            url = (link.get("href") or "").strip() if link is not None else ""
        if price is None or not url:
            continue
        shipping = item.find(f"{GOOGLE_NS}shipping")
        delivery = money(field(shipping, "price")) if shipping is not None else None
        yield Offer(
            title=field(item, "title"),
            url=url,
            price=price,
            ean=clean_ean(field(item, "gtin")),
            sku=clean_sku(field(item, "mpn")),
            availability=AVAILABILITY_WORDS.get(field(item, "availability").lower(), Listing.Availability.IN_STOCK),
            delivery=delivery,
            image=field(item, "image_link"),
            description=clean_description(field(item, "description")) or None,
        )


def feed_offers(text):
    """Offers from a CSV feed (Awin, Google Merchant columns) or a Google Shopping XML feed."""
    if text.lstrip().startswith("<"):
        yield from xml_feed_offers(text)
        return
    reader = csv.DictReader(io.StringIO(text))
    fields = {name.strip().lower(): name for name in reader.fieldnames or []}

    def col(row, *names):
        for name in names:
            if name in fields:
                return (row.get(fields[name]) or "").strip()
        return ""

    # A feed with no description column says nothing about descriptions: the listings keep theirs.
    has_description = any(name in fields for name in (
        "description", "product_short_description", "short_description", "product_description"))

    for row in reader:
        # Awin: search_price / store_price; Google Merchant: price "44.99 GBP".
        price = money(col(row, "sale_price", "price", "search_price", "store_price", "display_price"))
        url = col(row, "url", "link", "aw_deep_link", "merchant_deep_link", "product_url")
        if price is None or not url:
            continue
        stock_word = col(row, "availability", "stock_status", "in_stock").lower()
        if stock_word in ("1", "true", "yes", "y"):
            stock_word = "in_stock"
        elif stock_word in ("0", "false", "no", "n"):
            stock_word = "out_of_stock"
        availability = AVAILABILITY_WORDS.get(stock_word, Listing.Availability.IN_STOCK)
        yield Offer(
            title=col(row, "title", "product_name", "name"),
            url=url,
            price=price,
            ean=clean_ean(col(row, "ean", "gtin", "barcode", "upc")),
            sku=clean_sku(col(row, "sku", "mpn", "merchant_product_id")),
            availability=availability,
            delivery=money(col(row, "delivery", "shipping", "delivery_cost", "delivery_cost_gbp")),
            image=col(row, "image_link", "image_url", "aw_image_url", "merchant_image_url", "image"),
            description=clean_description(col(row, "description", "product_short_description", "short_description",
                                              "product_description")) if has_description else None,
        )


# Applying offers ------------------------------------------------------------

def page_key(url):
    """The shop's page a link is on: without scheme, www, query string or trailing slash. Every variant of
    one Shopify page shares it."""
    parsed = urllib.parse.urlsplit(url.strip().lower())
    host = parsed.netloc.removeprefix("www.")
    path = parsed.path.rstrip("/")
    # Shopify serves the same product at /products/x and /en-gb/products/x.
    if "/products/" in path:
        path = "/products/" + path.split("/products/", 1)[1]
    return host + path


def variant_of(url):
    """The Shopify variant a link selects (?variant=123), or ""."""
    found = urllib.parse.parse_qs(urllib.parse.urlsplit(url.strip()).query).get("variant") or [""]
    return found[0] if found[0].isdigit() else ""


def link_key(url):
    """Product links compare without scheme, www, query string or trailing slash, but keep the Shopify
    variant they select: "Avengers Assemble" and "Fantastic Four" on one Commander deck page are two
    products at one address, told apart only by ?variant=."""
    variant = variant_of(url)
    return page_key(url) + (f"?variant={variant}" if variant else "")


class LinkIndex:
    """Which product each of one shop's links is, for a read.

    A link that selects a variant matches only that variant. A shop's link to the bare page (one added by
    hand, or from before the page had variants) still matches the page's offers, but an offer for one of
    several variants takes it only when its title names the product in full (``names``). Two listings on
    one exact link (left by reads before variants were told apart) go to the one whose name the title
    names, or to neither.
    """

    def __init__(self, rows, names=None):
        self.exact, self.bare, self.on_page = {}, {}, {}
        self.names = names if names is not None else {}
        for url, pk in rows:
            self.add(url, pk)

    def add(self, url, pk):
        key = link_key(url)
        held = self.exact.setdefault(key, [])
        if pk not in held:
            held.append(pk)
        page = page_key(url)
        self.on_page.setdefault(page, set()).add(pk)
        if not variant_of(url):
            self.bare.setdefault(page, set()).add(pk)

    def set(self, url, pk):
        """The link is now this product's alone."""
        self.exact[link_key(url)] = [pk]
        self.on_page.setdefault(page_key(url), set()).add(pk)

    def named(self, pks, title, game=None):
        """The one product of ``pks`` whose name the title names in full, or None."""
        sure = [pk for pk in pks if pk in self.names and score(self.names[pk], title, game or "") >= AUTO_LINK]
        return sure[0] if len(sure) == 1 else None

    def get(self, url, title="", variant="", game=None):
        held = self.exact.get(link_key(url))
        if held:
            return held[0] if len(held) == 1 else self.named(held, title, game)
        page = page_key(url)
        if not variant_of(url):
            # The page now sells one thing: the product listed at it, if only one is.
            pks = self.on_page.get(page, set())
            return next(iter(pks)) if len(pks) == 1 else None
        bare = self.bare.get(page, set())
        if len(bare) != 1:
            return None
        pk = next(iter(bare))
        if not variant or self.named([pk], title, game) == pk:
            return pk
        return None


# Unchanged listings are stamped this many at a time: one short UPDATE each.
STAMP_CHUNK = 500
# Progress is written to the run, and unchanged listings stamped, after this many offers.
PROGRESS_EVERY = 250


# A feed's own delivery charge under this is a placeholder (a penny, to get a feed past its checker), never what a
# parcel costs: the shop's delivery rule is used in its place (a test of the site, 15 Dec 2026: "£0.01 delivery
# placeholder seen").
DELIVERY_LEAST = Decimal("0.50")


def stated_delivery(offer):
    """The delivery charge a feed gives for an offer, or None when it gives none or only a placeholder."""
    if offer.delivery is None or Decimal("0") < offer.delivery < DELIVERY_LEAST:
        return None
    return offer.delivery


def unchanged(listing, offer, delivery):
    """True when this offer says nothing the existing ``listing`` does not already hold, so the check
    only needs its time stamped. ``delivery`` is the charge worked out for the offer (None = unknown).
    An offer without a price is never unchanged: it confirms no price, so it never stamps one."""
    if listing.pk is None or listing._state.adding or offer.price <= 0:
        return False
    return (
        offer.availability == listing.availability
        and listing.price == offer.price
        and listing.delivery_known == (delivery is not None)
        and listing.delivery_cost == (delivery if delivery is not None else Decimal("0.00"))
        and link_key(listing.url) == link_key(offer.url)
    )


def described(offer):
    """{"description": ...} for a row written from ``offer`` when the read carried the shop's description,
    else {} so the row keeps its own."""
    return {} if offer.description is None else {"description": offer.description}


def better(offer, than):
    """True when ``offer`` beats ``than`` for one product: in stock or on pre-order beats out of stock, then
    the lower price. A tie keeps the offer read first."""
    out = Listing.Availability.OUT_OF_STOCK
    return (offer.availability == out, offer.price) < (than.availability == out, than.price)


def stamp_checked(pks, checked_at):
    """Mark listings as checked at ``checked_at`` without rewriting anything else, then empty ``pks``.

    The product of a listing is judged again although its price is the same when the listing's last
    verdict was not OK (the other shops may have corrected theirs since), when the owner's trust in it
    has run out, or when it was out of date until now (the other shops were judged without it). One
    query per chunk, run before the stamp, finds them.

    A listing in stock or on pre-order that was out of date until now gets its buy button back on the
    page, so the same stamp also records that as a change (changed_at, the sitemap's lastmod).
    """
    # Out of date until now: past the shops' window, or past eBay's for an eBay listing.
    cutoff = stale_cutoff(checked_at)
    # By the shop's id in a subquery, not a join: the stamp's UPDATE reads it too.
    ebay_shops = Retailer.objects.filter(source_type=Retailer.Source.EBAY).values("pk")
    was_stale = Q(last_checked__lt=cutoff) | Q(last_checked__lt=ebay_stale_cutoff(checked_at), retailer_id__in=ebay_shops)
    back = Q(is_active=True, availability__in=Listing.BUYABLE) & (was_stale | Q(last_checked__isnull=True))
    again = (
        ~Q(sanity=Listing.Sanity.OK)
        | Q(trusted_at__lt=trust_expiry(checked_at))
        | (was_stale & Q(availability__in=Listing.BUYABLE))
    )
    for start in range(0, len(pks), STAMP_CHUNK):
        chunk = pks[start:start + STAMP_CHUNK]
        products = list(
            Listing.objects.filter(again, pk__in=chunk)
            .order_by().values_list("product_id", flat=True).distinct()
        )
        # One UPDATE: its CASE reads last_checked as it was before this stamp.
        Listing.objects.filter(pk__in=chunk).update(
            last_checked=checked_at,
            changed_at=Case(When(back, then=Value(checked_at)), default=F("changed_at")),
        )
        for product_id in products:
            judge_product(product_id, now=checked_at)
    pks.clear()


def without_shop_name(offer, shop_name):
    """An offer's title without the shop's own name at its end or start (matching.own_name_off). A variant keeps its
    place: "Booster Box | Topaz Cards (18 Packs)" is "Booster Box (18 Packs)"."""
    suffix = f" ({offer.variant})" if offer.variant else ""
    page = offer.title.removesuffix(suffix) if suffix else offer.title
    cleaned = own_name_off(page, shop_name)
    return cleaned + suffix if cleaned != page and cleaned else offer.title


# What apply_offers needs of a listing to tell that an offer changes nothing on it (quiet): a few fields, and the
# shop's description only as a fingerprint. The whole rows, descriptions and all, held for a big shop's read ran
# the reader into its memory rule (the owner's reader panel, 16 Dec 2026: "The reader uses 525 MB of its 630 MB").
HELD_FIELDS = ("pk", "product_id", "url", "title", "shop_ean", "shop_sku", "shop_variant", "shop_published_at", "deal_quantity",
               "deal_price", "list_price", "seller_note", "seller_name", "seller_feedback", "seller_ratings",
               "closed_why", "shop_sale", "shop_sale_at", "availability", "price", "delivery_known", "delivery_cost")


class HeldListing:
    """One listing as a read started, as small as it can be: the fields quiet reads, under the names unchanged
    reads them by. ``description_hash`` is hash() of the description, compared only within this process."""

    __slots__ = HELD_FIELDS + ("description_hash", "_state")

    class _State:
        adding = False

    def __init__(self, values, description):
        for name, value in zip(HELD_FIELDS, values):
            setattr(self, name, value)
        self.description_hash = hash(description or "")
        self._state = HeldListing._State


def held_listings(retailer):
    """{product id: HeldListing} of the shop's listings, read in chunks so the descriptions are never all held."""
    rows = Listing.objects.filter(retailer=retailer).values_list(*HELD_FIELDS, "description")
    return {values[1]: HeldListing(values[:-1], values[-1]) for values in rows.iterator(chunk_size=500)}


def apply_offers(retailer, offers, checked_at=None, run=None, complete=True, short=None, covered=None):
    """Update listings from ``offers``.

    ``complete`` says the offers cover the shop's whole range, so anything not
    among them is out of stock there. A website read fetches PAGES_PER_READ pages
    and is not complete: its unseen products keep their last state. So does a read
    that ``short`` (a list the offers fill in as they come) says lost a page.
    ``covered``, when given, is the products the read asked about (Amazon's, a share
    of its known products each hour): only those can go out of stock for want of an offer.

    Offers match a product by barcode, or by the link of a listing that was
    added by hand for this retailer, or by a page the owner said Yes to before
    any read had priced it. Returns (found, updated, unmatched titles).

    A product's listing is written once a read, from the best of its offers: the cheapest in stock or on
    pre-order, else the cheapest. Its offers are held while the read stays on one page (a page's variants
    come together) and written when it moves on. An offer from another page than the one the listing links
    to (two pages sharing a barcode) waits for the end of the read while that page is still to come. So a
    page whose variants differ never moves the listing back and forth within a read, and a read that finds
    what the last one did changes nothing. Counted in ``updated`` once per product.

    An offer that changes nothing on its listing is not written: its listing is only stamped as
    checked, in chunks, before each progress post and at the end, and when the read fails part way.

    An offer without a price is held until every offer has been read, because variants of one product
    come in any order. It is used only for a product no priced offer in this run touched, never changes
    a listing's link or title, never creates a listing, and can only take a listing out of stock.
    """
    from .drops import unreleased_products

    checked_at = checked_at or timezone.now()
    marketplace = retailer.source_type in (Retailer.Source.AMAZON, Retailer.Source.EBAY)
    # Until its day a product still to come is on pre-order, whatever a shop calls it (drops.unreleased_products);
    # on its day the next read finds it in stock.
    unreleased = unreleased_products(timezone.localdate(checked_at))
    # A new page waiting for Claude (new_pages) is matched too, so a second shop's item joins it rather than making
    # another page that waits beside it.
    catalogue = shared_catalogue(Product.objects.filter(Q(is_active=True) | Q(new_page__status="waiting"))
                                 .values_list("pk", "name", "game__slug"))
    # This shop's listings as the read starts, to tell an offer that changes nothing without asking the database
    # for its listing one at a time (quiet). A profile of a 9,700-product read, 16 Dec 2026: 8,216 lookups of a
    # listing, two thirds of a read in which nothing had changed. Only an offer that changes nothing is decided from
    # these: any other loads its listing afresh, as before, so what is written is never from this older copy. A
    # listing another reader checked while this read ran is stamped as checked like any other unchanged one.
    held_rows = held_listings(retailer)
    # Each listing's link, the variant it selects included, so one variant never takes over another's listing.
    links = LinkIndex(
        ((url, pk) for pk, url in Listing.objects.filter(retailer=retailer).values_list("product_id", "url")),
        names=catalogue.names,
    )
    products_by_ean = barcode_owners()
    found = updated = 0
    unmatched = []
    seen_products = set()
    not_sealed = set()   # links of pages that say they are no sealed product
    multi_buy = set()    # links that select a multi-buy variant: a listing made on one before the rule goes
    images_by_product = {}
    # A page the owner said is not one of ours is never matched by name. A No to the stockist finder is
    # about one product only: the page can still be matched by name to any other.
    # A page the owner said Yes to before any read had priced it (a website page the stockist finder
    # found by its address) waits: the first read that prices it adds its listing. Read in the same query.
    ignored, refused, waiting = set(), {}, {}
    listed = {pk for pks in links.on_page.values() for pk in pks}
    answers = ShopProduct.objects.filter(retailer=retailer).filter(
        Q(status=ShopProduct.Status.IGNORED)
        | (Q(status=ShopProduct.Status.LINKED, suggested__isnull=False) & (Q(price__isnull=True) | Q(price__lte=0)))
    ).order_by()
    for row_pk, status, url, source, suggested_pk, looked_for_pk in answers.values_list(
        "pk", "status", "url", "source", "suggested_id", "product_id"
    ):
        if status == ShopProduct.Status.LINKED:
            if suggested_pk not in listed:
                waiting[link_key(url)] = (row_pk, suggested_pk)
        elif source == ShopProduct.Source.FINDER:
            refused[url] = {suggested_pk, looked_for_pk} - {None}
        else:
            ignored.add(url)

    # Pages a standing move placed on a product (catalogue/moves.py): each comes to that product before its barcode
    # or name is looked at, and is not refused for what its title says or leaves out.
    from . import moves

    placed = moves.placed_links(retailer)
    # The barcode each of this shop's pages gave before, for a read that carries none: Shopify's products.json never
    # does, so a Shopify shop's come from each product's own data (catalogue/shop_barcodes.py). With it the page is
    # matched by its barcode, the same at every shop, before its link or its name: a page a shop renames, or lists
    # again under a new title, still comes to its product. The owner, 8 Dec 2026, of duplicates made by shops' names:
    # "can't we at least do barcode or SKU or something that's a unique identifier that Shopify has?"
    held_barcodes = {} if marketplace else {
        link_key(url): code for url, code in Listing.objects.filter(retailer=retailer, shop_ean__gt="")
        .values_list("url", "shop_ean") if valid_gtin(code)}
    identities = Identities()

    def wrong_product(product_pk, offer, marketplace):
        """Why the offer's title plainly names another product than ``product_pk``, or "". A shop's own barcode
        that is ours and valid settles it, all but the unit it is sold as (matching.unit_conflict: one barcode
        covers a box and the pack cut from it, a set of four and each of the four); a marketplace's barcode is
        our own, copied in, so it never does."""
        name, game, language, _ean = identities.get(product_pk)
        if name is None:
            return ""
        if (not marketplace and offer.ean and valid_gtin(offer.ean)
                and products_by_ean.get(ean_key(offer.ean)) == product_pk):
            # Its own barcode or one of its others (one for each market).
            return sold_as_another_unit(name, offer.title)
        return contradiction(name, offer.title, game or "", language)

    to_stamp = []
    # Listing pk -> its Shopify variant (Offer.basket), for those this read finds otherwise unchanged: written together
    # at the end, so the first read to learn them does not write a shop's listings one by one.
    to_fill = {}
    # Product pk -> (first offer without a price, whether every such offer said out of stock).
    unpriced = {}
    # Product pk -> its best priced offer so far in this read; the ones still to write for the page being
    # read (pending) and at the end of the read (late); and the pages read so far, by page_key (a page's
    # variants are one page).
    best, pending, late = {}, {}, {}
    pages = set()
    page = None

    def quiet(listing, offer):
        """Whether ``offer`` would change nothing on ``listing`` (this shop's listing as the read started), so write
        would only stamp it as checked: every test write makes before it writes anything, answered the same way."""
        title = (offer.title or "")[:300]
        shop_ean = listing.shop_ean if marketplace else ((offer.ean or "")[:20] or listing.shop_ean or "")
        if not (listing.url == offer.url and listing.title == title and listing.shop_ean == shop_ean
                and (marketplace or not offer.sku or offer.sku == listing.shop_sku)
                and (offer.published_at is None or listing.shop_published_at is not None)
                and (offer.deal is None or offer.deal == (listing.deal_quantity, listing.deal_price))
                and (offer.description is None or hash(offer.description) == listing.description_hash)
                and (offer.list_price is None or (offer.list_price or None) == listing.list_price)
                and (offer.seller_note is None or offer.seller_note == listing.seller_note)
                and (offer.seller is None
                     or offer.seller == (listing.seller_name, listing.seller_feedback, listing.seller_ratings))
                and listing.closed_why == offer.closed):
            return False
        if offer.sale is not None and not marketplace:
            stamped = listing.shop_sale_at
            if offer.sale and (listing.shop_sale != offer.sale or stamped is None or checked_at - stamped >= SALE_STAMP):
                return False
            if not offer.sale and listing.shop_sale:
                return False
        said = stated_delivery(offer)
        delivery = (None if offer.delivery_unknown
                    else said if said is not None else retailer.delivery_for(offer.price))
        return unchanged(listing, offer, delivery)

    def write(product_pk, offer, final=False):
        """Bring the product's listing at this shop up to ``offer``. Unless ``final``, an offer from another
        page than the listing's waits in ``late`` while the listing's own page has not been read yet. An offer
        that names its product (eBay's, one per product) never waits: eBay's reads keep each as it comes, so
        an interrupted run keeps its work."""
        if offer.availability == Listing.Availability.IN_STOCK and product_pk in unreleased:
            offer.availability = Listing.Availability.PREORDER
        held_row = held_rows.get(product_pk)
        if held_row is not None and quiet(held_row, offer):
            image = web_image(offer.image)
            if image and getattr(settings, "RIPRAPTOR_USE_FEED_IMAGES", True):
                images_by_product.setdefault(product_pk, []).append(image)
            offer.description = None
            if offer.basket and offer.basket != held_row.shop_variant:
                to_fill[held_row.pk] = offer.basket
            to_stamp.append(held_row.pk)
            return
        listing, created = Listing.objects.defer(None).get_or_create(
            product_id=product_pk, retailer=retailer, defaults={"url": offer.url, "price": offer.price}
        )
        other_page = page_key(listing.url) != page_key(offer.url) and page_key(listing.url) not in pages
        if not (final or created) and offer.product_pk is None and other_page:
            late[product_pk] = offer
            return
        title = (offer.title or "")[:300]
        # The shop's own barcode, to compare with ours. A marketplace's is our own, copied in. A read that gives none
        # keeps the one held: Shopify's products.json never carries a barcode, so a Shopify shop's comes from each
        # product's own data (catalogue/shop_barcodes.py), and the next whole read must not wipe it.
        shop_ean = listing.shop_ean if marketplace else ((offer.ean or "")[:20] or listing.shop_ean or "")
        # The shop's own stock code, for a search by SKU: kept from the last read that gave one.
        shop_sku = listing.shop_sku if marketplace or not offer.sku else offer.sku
        # What a Shopify shop's basket link needs (web/scenarios.py): kept from the last read that gave one.
        shop_variant = offer.basket or listing.shop_variant
        # The shop's own publishing time is kept from the first read that gives it, so a later
        # republish cannot make a pre-order look as if it reached the site sooner than it did.
        published = offer.published_at if listing.shop_published_at is None else None
        # A read that looked for multi-buys sets or clears the listing's; one that did not leaves it.
        held = (listing.deal_quantity, listing.deal_price)
        deal = held if offer.deal is None else offer.deal
        # A read that carried the shop's description sets it; one that did not leaves it. It is written only
        # when it changed, with the rest, and is never shown to visitors, so it is no change on the page.
        description = listing.description if offer.description is None else offer.description
        # Written once: the offer stays in this read's best offers, which then never hold every description.
        offer.description = None
        # The shop's RRP, set or cleared by a read that looked for it and left by one that did not. Not shown as a
        # change on the page: the Price check takes it up at the next hourly refresh.
        list_price = listing.list_price if offer.list_price is None else (offer.list_price or None)
        seller_note = listing.seller_note if offer.seller_note is None else offer.seller_note
        held_seller = (listing.seller_name, listing.seller_feedback, listing.seller_ratings)
        seller = held_seller if offer.seller is None else offer.seller
        # The first read to find the shop's words saying no visitor can buy it online (members or collection only):
        # its price comes out of the daily record, whichever reader took it out of stock first.
        newly_closed = bool(offer.closed) and not created and listing.closed_why != offer.closed and listing.delivery_known
        closed_price = listing.delivered_price
        if (created or listing.url != offer.url or listing.title != title or listing.shop_ean != shop_ean or published
                or listing.shop_sku != shop_sku or listing.shop_variant != shop_variant
                or deal != held or listing.description != description or listing.list_price != list_price
                or listing.seller_note != seller_note or seller != held_seller or listing.closed_why != offer.closed):
            # The page shows the multi-buy and links to the shop's page: a new one of either is a change. Another
            # variant of the same page is not.
            shown = not created and listing.is_active and (deal != held or page_key(listing.url) != page_key(offer.url))
            listing.url = offer.url
            listing.title = title
            listing.deal_quantity, listing.deal_price = deal
            fields = ["url", "title", "deal_quantity", "deal_price"]
            # Written only when it changed: the barcode read saves one while a whole read runs, and a read that loaded
            # the listing before it must not write the old blank back.
            if listing.shop_ean != shop_ean:
                listing.shop_ean = shop_ean
                fields.append("shop_ean")
            if listing.shop_sku != shop_sku:
                listing.shop_sku, listing.shop_sku_key = shop_sku, codes.sku_key(shop_sku)
                fields += ["shop_sku", "shop_sku_key"]
            if listing.shop_variant != shop_variant:
                listing.shop_variant = shop_variant
                fields.append("shop_variant")
            if listing.description != description:
                listing.description = description
                fields.append("description")
            if listing.list_price != list_price:
                listing.list_price = list_price
                fields.append("list_price")
            if listing.seller_note != seller_note:
                listing.seller_note = seller_note
                fields.append("seller_note")
            if seller != held_seller:
                listing.seller_name, listing.seller_feedback, listing.seller_ratings = seller
                fields += ["seller_name", "seller_feedback", "seller_ratings"]
            if listing.closed_why != offer.closed:
                listing.closed_why = offer.closed
                fields.append("closed_why")
            if published:
                listing.shop_published_at = published
                fields.append("shop_published_at")
            if shown:
                listing.changed_at = checked_at
                fields.append("changed_at")
            listing.save(update_fields=fields)
        # The shop's own sale: a read that found the listing in it marks it and stamps it again every SALE_STAMP; one
        # that looked and did not takes the mark off; one that could not tell leaves it. Never a marketplace's: a
        # seller's "Black Friday" in a title is no shop's sale. Not a change on the page.
        if offer.sale is not None and not marketplace:
            stamped = listing.shop_sale_at
            if offer.sale and (listing.shop_sale != offer.sale or stamped is None or checked_at - stamped >= SALE_STAMP):
                listing.shop_sale, listing.shop_sale_at = offer.sale, checked_at
                listing.save(update_fields=["shop_sale", "shop_sale_at"])
            elif not offer.sale and listing.shop_sale:
                listing.shop_sale, listing.shop_sale_at = "", None
                listing.save(update_fields=["shop_sale", "shop_sale_at"])
        image = web_image(offer.image)   # a picture is kept only as a web address, never a file or other kind
        if image and getattr(settings, "RIPRAPTOR_USE_FEED_IMAGES", True):
            images_by_product.setdefault(product_pk, []).append(image)
        said = stated_delivery(offer)
        delivery = (None if offer.delivery_unknown
                    else said if said is not None else retailer.delivery_for(offer.price))
        if not created and unchanged(listing, offer, delivery):
            to_stamp.append(listing.pk)
            if newly_closed:
                pricing.forget_low(listing.product_id, closed_price)
            return
        pricing.record_check(
            listing,
            price=offer.price,
            delivery_cost=delivery,
            availability=offer.availability,
            checked_at=checked_at,
            new=created,
        )
        # A price no visitor could buy online: the days it was the product's low are taken out of the record, so no
        # Price check or chart rests on it.
        if newly_closed:
            pricing.forget_low(listing.product_id, closed_price)

    def write_pending():
        # Popped one at a time, so one that fails is not tried again when the read's failure writes the rest.
        for product_pk in list(pending):
            write(product_pk, pending.pop(product_pk))

    def write_late():
        for product_pk in list(late):
            write(product_pk, late.pop(product_pk), final=True)
    # Set codes in pre-order titles and pre-release event tickets: the earliest sign of a new set.
    from .releases import ShopSignals

    shop_signals = ShopSignals(retailer)
    # The game a shop that sells only one leaves out of its product names (Retailer.default_game).
    one_game = game_word(retailer.default_game.slug) if retailer.default_game_id else ""

    try:
        for offer in offers:
            if found and found % PROGRESS_EVERY == 0:
                # Stamp first, so a run cut short after this point leaves these listings fresh.
                stamp_checked(to_stamp, checked_at)
                if run is not None:
                    ImportRun.objects.filter(pk=run.pk).update(offers_found=found, listings_updated=updated)
            found += 1
            if not marketplace:
                # The shop's own name on its titles ("... Booster Box | Topaz Cards") is no part of the product's.
                offer.title = without_shop_name(offer, retailer.name)
            if one_game and find_game(offer.title, offer.vendor, " ".join(offer.tags), offer.shop_type) is None:
                # A shop that sells one game and leaves it out of its names ("Surging Sparks Booster Box").
                offer.tags = (*offer.tags, one_game)
            notice_release(shop_signals, offer, checked_at)
            if listing_page(offer.url):
                # A shop's list of products: whichever title came with it is not this page's product.
                unmatched.append(f"{offer.title} [a page listing many products] {offer.url}")
                continue
            if offer.not_sealed:
                # The shop's own page says it is a single card or a used item, whatever its title: never a
                # listing, and one made before the page said so goes at the end of the read.
                unmatched.append(f"{offer.title} [{offer.not_sealed}] {offer.url}")
                not_sealed.add(link_key(offer.url))
                continue
            if offer.variant:
                # "1 Pack", "18 Packs", "Half Box" or "Case" on a booster box page is another product at another
                # price. It is judged against the page before any matching, so it can never take over the
                # box's listing (whose address it shares) or leave a linked row behind.
                page_title = offer.title.removesuffix(f" ({offer.variant})")
                why = variant_differs(page_title, offer.variant, offer.shop_type)
                if why:
                    unmatched.append(f"{offer.title} [{why}] {offer.url}")
                    # A listing made on a "Buy 3+" or a members' price before the rule knew it goes at the end of the
                    # read: neither was ever the price of one to a shopper.
                    if why in (MULTI_BUY_VARIANT, RESTRICTED_PRICE_VARIANT) and variant_of(offer.url):
                        multi_buy.add(link_key(offer.url))
                    continue
                if one_label(offer.variant) or standard_price_label(offer.variant):
                    # "Buy 1" beside "Buy 3+", or "Standard price" beside a members' price: the page's own product at
                    # its own price, named as the page names it.
                    offer.title = page_title
            if not offer.ean and held_barcodes:
                offer.ean = held_barcodes.get(link_key(offer.url), "")
            product_pk = offer.product_pk
            was_placed = False
            if product_pk is None and placed:
                product_pk = placed.get(link_key(offer.url))
                was_placed = product_pk is not None
            if product_pk is None:
                product_pk = products_by_ean.get(ean_key(offer.ean)) if offer.ean else None
                # A barcode whose product is sold as another unit than this page (the set of four's barcode on
                # one box of it) says nothing: the page is matched as one with no barcode, so it can reach the
                # product its title names.
                if product_pk is not None and sold_as_another_unit(identities.name(product_pk), offer.title):
                    product_pk = None
            if product_pk is None:
                product_pk = links.get(offer.url, offer.title, offer.variant)
            answer = None
            if product_pk is None and link_key(offer.url) in waiting:
                answer, product_pk = waiting[link_key(offer.url)]
            sealed = None
            if product_pk is None and offer.url not in ignored:
                # No barcode and no hand-made link: guess from the name, but
                # only for things that are sealed products of a known game.
                sealed = classify(offer.title, offer.shop_type, offer.vendor, offer.tags, offer.price)
                if sealed is None:
                    unmatched.append(f"{offer.title} [{offer.ean or 'no barcode'}] {offer.url}")
                    continue
                match, value = catalogue.best_match(offer.title, game=sealed.game)
                if match is not None and match[0] in refused.get(offer.url, ()):
                    # The owner or Claude said this page is not that product: the read log says so, so a No
                    # that keeps a shop's price off the site for good can be seen and undone.
                    unmatched.append(f"{offer.title} [an earlier No for {match[1]}] {offer.url}")
                    continue
                if (match is None or value < AUTO_LINK) and getattr(settings, "RIPRAPTOR_AUTO_CATALOGUE", True):
                    created_pk = create_from_offer(offer, catalogue, sealed=sealed, refused=refused.get(offer.url, ()),
                                                   near=match[1] if match is not None and value >= NEAR_NAME else "")
                    if created_pk is not None:
                        product_pk = created_pk
                    elif refused.get(offer.url):
                        unmatched.append(f"{offer.title} [an earlier No for the product of this name] {offer.url}")
                        continue
                if product_pk is not None:
                    pass
                elif match and value >= AUTO_LINK and match[0] not in seen_products:
                    product_pk = match[0]
                    ShopProduct.objects.update_or_create(
                        retailer=retailer, url=offer.url,
                        defaults={"title": offer.title, "price": offer.price, "availability": offer.availability,
                                  "image_url": web_image(offer.image), "suggested_id": product_pk, "confidence": value,
                                  "status": ShopProduct.Status.LINKED, "last_seen": checked_at, **described(offer)},
                    )
                elif match and value >= SUGGEST:
                    ShopProduct.objects.update_or_create(
                        retailer=retailer, url=offer.url,
                        defaults={"title": offer.title, "price": offer.price, "availability": offer.availability,
                                  "image_url": web_image(offer.image), "suggested_id": match[0], "confidence": value,
                                  "last_seen": checked_at, **described(offer)},
                    )
                    unmatched.append(f"{offer.title} -> maybe {match[1]} ({value}%)")
                    continue
            if product_pk is None:
                unmatched.append(f"{offer.title} [{offer.ean or 'no barcode'}] {offer.url}")
                continue
            if not offer.url.lower().startswith(("http://", "https://")):
                unmatched.append(f"{offer.title} [link is not a web address]")
                continue
            # A product named from this very title (create_from_offer) is the title's own product.
            why = "" if was_placed or (sealed is not None and identities.name(product_pk) == sealed.name) \
                else wrong_product(product_pk, offer, marketplace)
            if why:
                # However the page came to this product (its link, the owner's Yes, its name, eBay's search,
                # the stockist finder), a title that plainly names another product never prices it.
                unmatched.append(f"{offer.title} [{why}, not {identities.name(product_pk)}] {offer.url}")
                continue
            if offer.page_pk is not None:
                # The shop's page now names its product, so a search can find it without a fetch.
                ShopPage.objects.filter(pk=offer.page_pk).exclude(product_id=product_pk).update(product_id=product_pk)
            if offer.price <= 0:
                # No price is not a price. A priced variant of the same product may still come later in
                # the run, so this offer waits until the end and never stands in for one.
                first, all_out = unpriced.get(product_pk, (offer, True))
                unpriced[product_pk] = (first, all_out and offer.availability == Listing.Availability.OUT_OF_STOCK)
                continue
            if answer is not None:
                # Priced now, so the row no longer waits.
                ShopProduct.objects.filter(pk=answer).update(price=offer.price, availability=offer.availability,
                                                             last_seen=checked_at)
                waiting.pop(link_key(offer.url), None)
                links.set(offer.url, product_pk)
            if page_key(offer.url) != page:
                # The read moved on to another page: the last page's products are written.
                write_pending()
                page = page_key(offer.url)
                pages.add(page)
            if product_pk in best and not better(offer, best[product_pk]):
                continue
            if product_pk not in best:
                updated += 1
            best[product_pk] = pending[product_pk] = offer
            late.pop(product_pk, None)
            seen_products.add(product_pk)
        write_pending()
        write_late()
    except BaseException:
        # The offers read so far, and the listings seen so far were checked: keep that, unless the database
        # cannot take it either.
        try:
            write_pending()
            write_late()
        except Exception:
            logger.warning("Offers from %s not written after the read failed", retailer, exc_info=True)
        try:
            stamp_checked(to_stamp, checked_at)
        except Exception:
            logger.warning("Checks of %s not stamped after the read failed", retailer, exc_info=True)
        raise

    stamp_checked(to_stamp, checked_at)
    Listing.objects.bulk_update([Listing(pk=pk, shop_variant=item) for pk, item in to_fill.items()], ["shop_variant"],
                                batch_size=200)
    try:
        shop_signals.finish(checked_at)
    except Exception:  # noqa: BLE001 - a release note must never cost a price read
        logger.warning("Release notes from %s not stamped", retailer, exc_info=True)

    # Products this run saw only without a price: the stock of a listing we have, nothing more.
    unpriced = {pk: held for pk, held in unpriced.items() if pk not in seen_products}
    pks = list(unpriced)
    listings = {}
    for start in range(0, len(pks), STAMP_CHUNK):
        for listing in Listing.objects.filter(retailer=retailer, product_id__in=pks[start:start + STAMP_CHUNK]):
            listings.setdefault(listing.product_id, listing)
    for pk, (offer, all_out) in unpriced.items():
        listing = listings.get(pk)
        if listing is None:
            unmatched.append(f"{offer.title} [{offer.ean or 'no barcode'}] {offer.url} (no price)")
            continue
        # Still listed by the shop, so not swept out of stock below.
        seen_products.add(pk)
        if all_out and listing.availability != Listing.Availability.OUT_OF_STOCK:
            pricing.record_check(listing, price=Decimal("0"), delivery_cost=None,
                                 availability=Listing.Availability.OUT_OF_STOCK, checked_at=checked_at)
            updated += 1

    # Fill in images for products that have none.
    if images_by_product:
        for product in Product.objects.filter(pk__in=images_by_product, image="", image_url=""):
            # Never the picture the picture check found gone (catalogue/pictures.py): a shop's feed can name a
            # file it has deleted. Nor one the owner said is no good (pictures.refuse).
            barred = product.pictures_not_to_use()
            fresh = next((url for url in images_by_product[product.pk] if url[:1000] not in barred), "")
            if fresh:
                product.image_url = fresh[:1000]
                product.save(update_fields=["image_url"])

    if not_sealed:
        remove_not_sealed(pk for pk, url in Listing.objects.filter(retailer=retailer).values_list("pk", "url")
                          if link_key(url) in not_sealed)
    if multi_buy:
        # A listing priced from a "Buy 3+" variant before the rule knew it: it was never the price of one, so it goes
        # with the days it set, as a page that turned out not to be the product does.
        remove_not_sealed(pk for pk, url in Listing.objects.filter(retailer=retailer).values_list("pk", "url")
                          if link_key(url) in multi_buy)

    # Anything the retailer no longer lists is out of stock there, once every page of the shop was read. A read that
    # found nothing at all (a feed or a page that answered empty) is not taken as the shop having nothing: every listing
    # stays as it was (the owner, 14 Dec 2026: "Never mark products as out of stock following an unsuccessful import").
    if complete and not short and found:
        gone = Listing.objects.filter(retailer=retailer).exclude(product_id__in=seen_products)
        if covered is not None:
            gone = gone.filter(product_id__in=set(covered))
        gone.exclude(availability=Listing.Availability.OUT_OF_STOCK).update(
            availability=Listing.Availability.OUT_OF_STOCK, last_checked=checked_at,
            changed_at=shown_change(checked_at))

    return found, updated, unmatched


def notice_release(shop_signals, offer, checked_at):
    """Note a set code or pre-release event in the offer's title. A failure is logged, never raised."""
    try:
        shop_signals.see(offer, now=checked_at)
    except Exception:  # noqa: BLE001 - a release note must never cost a price read
        logger.warning("Could not note a release from %r", offer.title, exc_info=True)


def barcode_owners():
    """{barcode key: product pk} for each barcode that names one product: the one shown on the site that
    carries it, else the one switched-off product that does. A barcode two shown products carry (144
    groups in the October 2026 export: Chaos Origins carried Glorious Gallery's) names neither, so a
    shop page is matched by its link or its name instead."""
    from .models import ProductBarcode

    shown, hidden = {}, {}
    for pk, ean, active in Product.objects.exclude(ean="").values_list("pk", "ean", "is_active"):
        key = ean_key(ean)
        if key:
            (shown if active else hidden).setdefault(key, set()).add(pk)
    # And each product's other barcodes, one for each market (the UK and the US Delta Reign pack).
    for pk, key, active in ProductBarcode.objects.filter(refused=False).values_list("product_id", "key",
                                                                                    "product__is_active"):
        if key:
            (shown if active else hidden).setdefault(key, set()).add(pk)
    owners = {key: next(iter(pks)) for key, pks in hidden.items() if len(pks) == 1}
    for key, pks in shown.items():
        if len(pks) == 1:
            owners[key] = next(iter(pks))
        else:
            owners.pop(key, None)
    return owners


def valid_gtin(value):
    """Whether a barcode is a well-formed GTIN (8, 12, 13 or 14 digits) with the right check digit."""
    digits = clean_ean(value)
    if len(digits) not in (8, 12, 13, 14):
        return False
    body, check = digits[:-1], int(digits[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


class Identities:
    """Name, game, language and barcode of our products, read once a read and only when first needed."""

    def __init__(self):
        self.rows = None

    def get(self, pk):
        if self.rows is None:
            self.rows = {
                pk: (name, game, language, ean)
                for pk, name, game, language, ean in Product.objects.values_list("pk", "name", "game__slug", "language", "ean")
            }
        if pk not in self.rows:
            # Made during this read.
            row = Product.objects.filter(pk=pk).values_list("name", "game__slug", "language", "ean").first()
            self.rows[pk] = row or (None, None, None, None)
        return self.rows[pk]

    def name(self, pk):
        return self.get(pk)[0]


# The catalogue every read matches against, built once and kept while the products it was built from stay the same
# (shared_catalogue). Building it worked out three keys for every product's name: over a second each read, on the
# owner's server more (a profile, 16 Dec 2026). The reader's slots are threads, so it is built under a lock and
# each read is handed a fork of it.
_SHARED = {"rows": None, "catalogue": None}
_SHARED_LOCK = threading.Lock()


def shared_catalogue(rows):
    """A Catalogue of ``rows`` ((pk, name, game slug) of the products), for one read: a fork of the kept one when
    the rows are the same as the ones it was built from, else a new one, kept for the next read. Reading the rows is
    one quick query; comparing them catches a product added, renamed, moved to another game or taken off."""
    rows = list(rows)
    with _SHARED_LOCK:
        if _SHARED["rows"] != rows:
            _SHARED["catalogue"], _SHARED["rows"] = Catalogue(rows), rows
        return _SHARED["catalogue"].fork()


class Catalogue:
    """Our products, indexed by word so an offer is only scored against likely matches."""

    def __init__(self, rows):
        from .matching import words

        self.names = {}
        self.games = {}
        self.index = {}
        self.by_key = {}
        self.by_letters = {}   # (game, squash_key) -> [pk]: the same name with the spaces in other places
        self._by_code = None   # (game, code_key) -> [pk], made when first asked
        self._words = words
        # Built in place: nothing shares these yet.
        for pk, name, *game in rows:
            game = game[0] if game else None
            self.names[pk] = name
            self.games[pk] = game
            self.by_key.setdefault((game, match_key(name, game or "")), []).append(pk)
            letters = squash_key(name, game or "")
            if letters:
                self.by_letters.setdefault((game, letters), []).append(pk)
            for word in set(words(name)):
                self.index.setdefault(word, set()).add(pk)
        # Kept as tuples: they are only ever looped over, and a tuple of numbers takes a fraction of a set's room. The
        # reader keeps one catalogue between reads (shared_catalogue), under the reader's memory rule.
        self.index = {word: tuple(pks) for word, pks in self.index.items()}
        self.by_key = {key: tuple(pks) for key, pks in self.by_key.items()}
        self.by_letters = {key: tuple(pks) for key, pks in self.by_letters.items()}

    def add(self, pk, name, game=None):
        # Each list and set is replaced, never changed in place: a fork shares them with the catalogue it came from
        # and with the other reads' forks (fork, shared_catalogue).
        self.names[pk] = name
        self.games[pk] = game
        key = (game, match_key(name, game or ""))
        self.by_key[key] = (*self.by_key.get(key, ()), pk)
        letters = squash_key(name, game or "")
        if letters:
            self.by_letters[(game, letters)] = (*self.by_letters.get((game, letters), ()), pk)
        for word in set(self._words(name)):
            if pk not in self.index.get(word, ()):
                self.index[word] = (*self.index.get(word, ()), pk)
        if self._by_code is not None:
            self._add_code(pk, name, game)

    def _add_code(self, pk, name, game):
        key = code_key(name, game or "")
        if key:
            self._by_code[(game, key)] = (*self._by_code.get((game, key), ()), pk)

    def fork(self):
        """A catalogue that starts as this one and takes its own additions (a product a read makes): its dicts
        are its own copies, and the lists and sets in them are shared until add replaces one."""
        forked = Catalogue.__new__(Catalogue)
        forked.names, forked.games = dict(self.names), dict(self.games)
        forked.index, forked.by_key, forked.by_letters = dict(self.index), dict(self.by_key), dict(self.by_letters)
        forked._by_code = dict(self._by_code) if self._by_code is not None else None
        forked._words = self._words
        return forked

    def twin(self, name, title, game=None):
        """The one product that is surely the one a shop names ``name`` (its title as classify cleans it), under
        other shops' words, or None. Asked before a product is made, so a read never makes a second page for
        a product the catalogue has.

        The same key (matching.match_key) in the same language, with equal numbers, set codes and booster
        kinds: "Foundations Play Booster Display" is "Foundations Play Booster Box". Or else the same set code
        with the same size and kind, in the same language, when only one product carries it: a code names one
        set, however a shop words the rest. Simplified Chinese names are translations ("Pursue Glory Together
        csv10" and "Chasing Glory Together (csv10)"), so they need only be a likely match; any other code
        needs every naming word of ours in the shop's name ("Terastal Festival ex sv8a" in "Eeveelutions
        Terastal Festival ex High Class sv8a"), and an unwrapped box or a case is never the plain box.
        """
        slug = game or ""
        language = languages.language_of(name, slug)
        if languages.mixed(name, slug):
            return None

        def same_language(pk):
            return languages.same(languages.language_of(self.names[pk], slug), language)

        # The shop's own title is judged too: classify's clean name drops "(20 Packs)" and other words that
        # tell a box from a pack.
        plain = shop_title(title)
        key = match_key(name, slug)
        if names_something(key):
            for pk in self.by_key.get((game, key), ()):
                if (same_language(pk) and same_product(name, self.names[pk], slug)
                        and same_product(plain, self.names[pk], slug)):
                    return pk
        # Or the same letters with a space or a hyphen in another place ("Marvel Superheroes Gift Bundle" for our
        # "Marvel Super Heroes Gift Bundle"), when the shop's own title says nothing against it.
        letters = squash_key(name, slug)
        for pk in self.by_letters.get((game, letters), ()) if letters else ():
            if same_language(pk) and not contradiction(self.names[pk], title, slug):
                return pk
        code = code_key(name, slug)
        if not code:
            return None
        if self._by_code is None:
            self._by_code = {}
            for pk, other in self.names.items():
                self._add_code(pk, other, self.games[pk])
        ours = naming_words(name, slug)
        chinese = any(chinese_code(word) for word in set_codes(name, slug))
        found = []
        for pk in self._by_code.get((game, code), ()):
            other = self.names[pk]
            if not same_language(pk) or not same_product(name, other, slug):
                continue
            theirs = naming_words(other, slug)
            if (ours ^ theirs) & VARIANT_WORDS:
                continue
            likely = score(other, title, slug) >= SUGGEST if chinese else theirs <= ours
            if likely:
                found.append(pk)
        return found[0] if len(found) == 1 else None

    def append(self, row):
        self.add(*row)

    def __iter__(self):
        return iter(self.names.items())

    def best_match(self, title, game=None):
        """(product, score) for the shop title, only among products of ``game``: _best_match's, below
        SUGGEST when the title plainly names another product (matching.contradiction)."""
        match, value = self._best_match(title, game)
        if match is not None and value >= SUGGEST and contradiction(match[1], title, game or ""):
            value = SUGGEST - 1
        return match, value

    def _best_match(self, title, game=None):
        """(product, score) for the shop title, only among products of ``game``.

        A full score needs every meaningful word of our name in the title
        and every identifying word of the title in our name, so a short
        product name cannot swallow another set's, edition's or game's product.
        """
        title = shop_title(title)
        title_words = set(self._words(title))
        # The key drops set codes and language words, so it is taken only in the title's language: a title
        # naming none is English. "151 (sv2a)" never takes our English "151", and a plain "151" title only
        # suggests our Japanese one. A key that names nothing but the kind of product ("Booster Box") is no
        # match, and neither is a name whose numbers or set code differ ("3 Pack Bundle" is not the Booster
        # Bundle, "Gem Vol 4" not "Vol 6").
        key = match_key(title, game or "")
        keyed = [pk for pk in self.by_key.get((game, key), ()) if same_product(title, self.names[pk], game or "")]
        if keyed and names_something(key) and not languages.mixed(title, game or ""):
            theirs = languages.language_of(title, game or "")
            for pk in keyed:
                if languages.same(languages.language_of(self.names[pk], game or ""), theirs):
                    return (pk, self.names[pk]), AUTO_LINK
            if not theirs:
                return (keyed[0], self.names[keyed[0]]), SUGGEST
        # The same letters with the spaces in other places is the same name, in the title's language.
        letters = squash_key(title, game or "")
        if letters and not languages.mixed(title, game or ""):
            theirs = languages.language_of(title, game or "")
            for pk in self.by_letters.get((game, letters), ()):
                if languages.same(languages.language_of(self.names[pk], game or ""), theirs):
                    return (pk, self.names[pk]), AUTO_LINK
        counts = {}
        for word in title_words:
            for pk in self.index.get(word, ()):
                if game is None or self.games.get(pk) == game:
                    counts[pk] = counts.get(pk, 0) + 1
        # Only products sharing at least two words (or all of a short name) are worth scoring.
        candidates = [(pk, self.names[pk]) for pk, n in counts.items() if n >= 2 or n >= len(set(self._words(self.names[pk])))]
        match, value = best_match(title, candidates, game or "")
        if match and value >= AUTO_LINK and not covers(match[1], title, game or ""):
            value = SUGGEST
        return match, value


def set_box(sealed, refused=()):
    """The page already on the site of the booster box ``sealed`` names, when its name files it under a set that has
    one of this size and edition in its language (matching.ONE_A_SET, one_box), or None. A shop's "Booster Display CDU"
    is then the set's Booster Box, not a page of its own (the owner, 10 Dec 2026). The page with most shops first.
    Never one the owner or Claude said this page is not (``refused``), never sports cards and never Chinese."""
    if sealed.product_type not in ONE_A_SET or sealed.game == sports.GAME:
        return None
    language = languages.language_of(sealed.name, sealed.game)
    if language in languages.CHINESE_FAMILY:
        return None
    game = Game.objects.filter(slug=sealed.game).first()
    if game is None:
        return None
    from django.db.models import Count

    from .management.commands.merge_duplicates import names_set, other_set_words, set_words, without_set
    from .releases import choose_set, filing_rules, local_today

    rules, _listed = filing_rules(game, local_today(timezone.now()))
    set_pk = choose_set(sealed.name, rules, game.slug)
    product_set = ProductSet.objects.filter(pk=set_pk).first() if isinstance(set_pk, int) else None
    if product_set is None:
        return None   # no set, or one the site does not have yet
    if not names_set(sealed.name, product_set, game.slug):
        return None   # filed by another rule than its name: never the set's box by its other words
    ours = without_set(sealed.name, product_set)
    own, others = set_words(product_set, game.slug), other_set_words(product_set, game.slug)
    found = []
    rows = (Product.objects.filter(product_set=product_set, product_type=sealed.product_type, is_active=True)
            .exclude(pk__in=list(refused)).select_related("game", "product_set").annotate(shops=Count("listings")))
    for product in rows:
        if languages.same(languages.product_language(product), language) and names_set(product.name, product_set, game.slug) \
                and one_box(ours, without_set(product.name, product_set), game.slug, own, others):
            found.append(product)
    return min(found, key=lambda product: (-product.shops, product.pk)).pk if found else None


def set_tin(sealed, refused=()):
    """The page of the mini tin ``sealed`` names in part ("Ascended Heroes Mini Tin Riolu" for "Riolu & Darumaka") or
    more fully, when its set has just one with that Pokémon (merge_duplicates.tin_twins), or None."""
    if sealed.product_type != "tin" or sealed.game != "pokemon" or "mini" not in sealed.name.lower():
        return None
    from .management.commands.merge_duplicates import tin_design
    from .releases import choose_set, filing_rules, local_today

    game = Game.objects.filter(slug=sealed.game).first()
    if game is None:
        return None
    rules, _listed = filing_rules(game, local_today(timezone.now()))
    set_pk = choose_set(sealed.name, rules, game.slug)
    product_set = ProductSet.objects.filter(pk=set_pk).first() if isinstance(set_pk, int) else None
    ours = tin_design(sealed.name, product_set, game.slug)
    if not ours:
        return None
    language = languages.language_of(sealed.name, sealed.game)
    found = {}
    for product in Product.objects.filter(product_set=product_set, product_type="tin", is_active=True).exclude(
            pk__in=list(refused)).select_related("game", "product_set").order_by("-pk"):
        theirs = tin_design(product.name, product_set, game.slug)
        if theirs and (ours <= theirs or theirs <= ours) \
                and languages.same(languages.product_language(product), language):
            found[theirs] = product.pk
    whole = [design for design in found if not any(design < other for other in found)]
    return found[whole[0]] if len(whole) == 1 else None


def already_listed(sealed, title, catalogue, refused=()):
    """The product the site has already for ``sealed`` (classify's reading of ``title``), or None: by its clean name,
    by other shops' words for the same thing, or as its set's one booster box. Asked before any product is made,
    by a shop's read (create_from_offer) and by the owner's release schedule (catalogue/schedule.py)."""
    # The clean name may already exist under a slightly different shop title.
    match, value = catalogue.best_match(sealed.name, game=sealed.game)
    if match and value >= AUTO_LINK and score(sealed.name, match[1]) >= AUTO_LINK and match[0] not in refused:
        return match[0]
    # Or under other shops' words for the same thing ("Booster Display", a set code, a translation).
    twin = catalogue.twin(sealed.name, title, game=sealed.game)
    # Never a product the owner or Claude said this page is not, and never another kind of product.
    if twin is not None and twin not in refused and Product.objects.filter(
            pk=twin, product_type=sealed.product_type).exists():
        return twin
    # The set's one booster box of this size and edition, whatever else the shop calls it (matching.one_box), or its
    # one mini tin with the Pokémon the shop names.
    return set_box(sealed, refused) or set_tin(sealed, refused)


def create_from_offer(offer, catalogue, sealed=None, refused=(), near=""):
    """Make a product for a sealed item no catalogue product matches. Returns its pk or None. ``near`` is the product
    whose name comes close to this one's without being surely it: such a page never goes up without a check
    (new_pages.held).

    ``catalogue`` is the live list of (pk, name, game) and is extended in place
    so later offers in the same run match the new product.
    """
    sealed = sealed or classify(offer.title, offer.shop_type, offer.vendor, offer.tags, offer.price)
    if sealed is None:
        return None
    found = already_listed(sealed, offer.title, catalogue, refused)
    if found is not None:
        return found
    if EITHER.search(sealed.name):
        return None   # one of two products, the shopper's choice: no page of its own
    game = Game.objects.filter(slug__in=sports.known_as(sealed.game)).first()
    if game is None:
        for slug, name, short, words in GAMES:
            if slug == sealed.game:
                game = Game.objects.create(name=name, short_name=short, slug=slug, search_aliases=", ".join(words),
                                           sort_order=Game.objects.count() + 1)
    from django.utils.text import slugify

    slug = slugify(sealed.name)[:220]
    existing = Product.objects.filter(slug=slug).first()
    if existing is not None and not existing.is_active:
        # A product merged into another: its address now leads to the kept one, and so does the offer.
        alias = ProductAlias.objects.filter(slug=slug, product__is_active=True).select_related("product").first()
        if alias is not None:
            existing = alias.product
    if existing is not None and existing.pk in refused:
        return None   # the owner or Claude said this page is not that product
    if existing is not None and existing.game_id == game.pk:
        catalogue.append((existing.pk, existing.name, game.slug))
        return existing.pk
    if existing is not None:
        # Same words, another game ("Origins Booster Pack"): keep the addresses apart.
        slug = f"{slug[:200]}-{game.slug}"
        existing = Product.objects.filter(slug=slug).first()
        if existing is not None:
            catalogue.append((existing.pk, existing.name, game.slug))
            return existing.pk
    # While Claude can act, a new page waits off the site until it has checked the shop's words and photo say a
    # sealed product (new_pages); otherwise it goes up at once and Claude checks it when it can.
    from . import new_pages

    held = new_pages.held(near)
    product = Product.objects.create(
        game=game, name=sealed.name, slug=slug, product_type=sealed.product_type,
        ean=offer.ean or "", image_url=web_image(offer.image)[:1000], is_active=not held,
    )
    new_pages.note_new(product, held, near)
    catalogue.append((product.pk, product.name, game.slug))
    # Born in its set when its name or code names one.
    from .releases import attach_sets

    attach_sets(game, product_ids=[product.pk])
    return product.pk


def _as_import_errors(offers, errors):
    """Pass offers through, turning a source's own errors into ImportError_ for run_import to record."""
    try:
        yield from offers
    except errors as exc:
        raise ImportError_(str(exc)) from exc


def close_abandoned_runs(older_than=ABANDONED_AFTER, now=None):
    """Close every run that started more than ``older_than`` ago and never finished. Returns how many.

    Such a run stays "Running" in admin for ever otherwise. It gets an error, so it never counts
    as today's marketplace fetch and never as a shop's last good read.
    """
    now = now or timezone.now()
    return ImportRun.objects.filter(finished_at__isnull=True, started_at__lt=now - older_than).update(
        finished_at=now, error=STOPPED
    )


def run_import(retailer, feed_path=None, fetch=None, page_pause=0.0):
    """Read one retailer's prices and save them. ``page_pause`` is the wait between Shopify product pages.

    What the read logs is kept on the run when it fails or warns (catalogue/runlog.py)."""
    from . import runlog

    created = ImportRun.objects.create(retailer=retailer)
    with runlog.capture(created) as captured:
        run = _run_import(created, retailer, feed_path, fetch, page_pause)
    # A marketplace already read today hands back its earlier run, whose log is not this one's.
    if run is created:
        run.log = captured.text() if run.error or captured.warned else ""
        if run.log or captured.saved:
            ImportRun.objects.filter(pk=run.pk).update(log=run.log)
    return run


# A Shopify shop closed behind its password page ("The store is temporarily unavailable"): Shopify answers its
# product list with 401. Its prices come off the site at once (nobody is sent to a shop they cannot buy from:
# Retailer.closed_since keeps them out of fresh), their stock is left as it was, it is read again a day later rather
# than every few minutes (Retailer.closed_for_now), and a read that works brings it back. The owner's log, 23 Nov
# 2026: Tayler TCG and Tier Zero Games failing on every read and pre-order check.
SHOP_CLOSED = "Closed for now: the shop's website is behind its password page"


# The shops an approved feed can stand in for (Retailer.feed_url): the ones read from their own pages. A feed shop is
# read from its source address already; Amazon and eBay from their own APIs.
APPROVED_FEED_SOURCES = (Retailer.Source.SHOPIFY, Retailer.Source.WEBSITE)


def reads_feed(retailer):
    """Whether the shop is read from a feed it approved instead of its own pages, so its pages are never checked one
    by one (no stock checks, pre-order looks or stockist searches)."""
    return bool(retailer.feed_url) and retailer.source_type in APPROVED_FEED_SOURCES


def closed_behind_password(retailer, error):
    """Whether a failed read says the Shopify shop is closed behind its password page (Shopify's 401)."""
    return retailer.source_type == Retailer.Source.SHOPIFY and "HTTP Error 401" in str(error)


def _run_import(run, retailer, feed_path, fetch, page_pause):
    from . import robots

    fetch = retailer_fetch(retailer, fetch)
    short = []   # pages of the shop that could not be read, filled in as the offers come
    covered = None   # the products an Amazon read asked about (amazon_offers, asked)
    try:
        if retailer.feed_url and retailer.source_type in APPROVED_FEED_SOURCES:
            # The feed the shop approved for us, instead of its own pages (Retailer.feed_url): its whole range. Its
            # approval is the shop's word, so no robots.txt is asked about it.
            with robots.agreed():
                offers = feed_offers(fetch(retailer.feed_url).decode("utf-8-sig"))
        elif retailer.source_type == Retailer.Source.SHOPIFY:
            if not retailer.source_url:
                raise ImportError_("Set the shop address on the retailer first.")
            offers = shopify_offers(retailer, fetch=fetch, pause=page_pause, short=short)
        elif retailer.source_type == Retailer.Source.WEBSITE:
            if not retailer.source_url:
                raise ImportError_("Set the shop address on the retailer first.")
            offers = website_offers(retailer, fetch=fetch)
        elif retailer.source_type == Retailer.Source.FEED:
            if feed_path:
                text = open(feed_path, encoding="utf-8-sig").read()
            elif retailer.source_url:
                with robots.agreed():      # a feed is given to us to read
                    text = fetch(retailer.source_url).decode("utf-8-sig")
            else:
                raise ImportError_("Set the feed address on the retailer or pass a file.")
            offers = feed_offers(text)
        elif retailer.source_type in (Retailer.Source.AMAZON, Retailer.Source.EBAY):
            from .amazon import AmazonError, amazon_offers
            from .ebay import EbayError, iter_ebay_offers

            # The last run that actually fetched something. Empty runs are left out, so the
            # skip records an older version of this code saved cannot keep postponing the fetch.
            last = (
                ImportRun.objects.filter(retailer=retailer, error="", finished_at__isnull=False, offers_found__gt=0)
                .exclude(pk=run.pk)
                .order_by("-finished_at")
                .first()
            )
            if (retailer.source_type == Retailer.Source.AMAZON and last
                    and last.finished_at > timezone.now() - AMAZON_AGAIN):
                # Already fetched today. Leave no trace of this skip: an empty, error-free
                # run here would itself count as "fetched today" next hour, and the
                # retailer would never be read again.
                run.delete()
                return last
            try:
                if retailer.source_type == Retailer.Source.AMAZON:
                    covered = []
                    offers = amazon_offers(retailer, asked=covered)
                else:
                    # Saved one by one as eBay finds them, so an interrupted run keeps its work.
                    offers = _as_import_errors(iter_ebay_offers(retailer, run=run), (EbayError,))
            except (AmazonError, EbayError) as exc:
                raise ImportError_(str(exc)) from exc
        else:
            raise ImportError_("This retailer's prices are entered by hand.")
        complete = bool(retailer.feed_url and retailer.source_type in APPROVED_FEED_SOURCES) or \
            retailer.source_type not in (Retailer.Source.WEBSITE, Retailer.Source.EBAY)
        found, updated, unmatched = apply_offers(retailer, offers, run=run, complete=complete, short=short,
                                                 covered=covered)
        run.offers_found = found
        run.listings_updated = updated
        run.unmatched = unmatched_text(unmatched)
    except (ImportError_, OSError) as exc:
        if closed_behind_password(retailer, exc):
            # Its prices come off the site while it is closed (Retailer.closed_since, set by crawl.finish_read, keeps
            # them out of fresh), and their stock is left as it was: a read that failed takes nothing out of stock.
            run.error = f"{SHOP_CLOSED} ({exc})"[:500]
            logger.warning("%s: %s; its prices are off the site until it reopens, their stock left as it was",
                           retailer, SHOP_CLOSED)
        elif isinstance(exc, RobotsRefused):
            run.error = str(exc)[:500]
            logger.warning("%s: %s; not read, and its robots.txt is looked at again tomorrow", retailer, exc)
        else:
            run.error = str(exc)
            logger.error("Import for %s failed: %s", retailer, exc)
    run.finished_at = timezone.now()
    run.save()
    from .signals import clear_list_caches

    clear_list_caches(force=True)
    return run
