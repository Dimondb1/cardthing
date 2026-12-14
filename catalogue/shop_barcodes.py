"""
Each Shopify shop's barcodes, read from each product's own data.

The owner, 8 Dec 2026: "Barcodes appear on most tcg products they get printed on the box by the manufacturer. We need
to find these they must exist." They did: a Shopify shop's whole read is its /products.json, and that list carries no
barcode at all (Zatu's, checked that day: sku, price and stock, no barcode key on any variant), while the same
product's own data, /products/<handle>.js, gives it (Zatu's Surging Sparks booster pack: 820650859281). So every
Shopify shop, most of the shops read, had given the site no barcode, and a product made from one never learned its own.

Now, every hour (manage.py read_barcodes, from cron), the listings of Shopify shops with no barcode held are read one
product at a time, slowly: at most one request a second to a shop, every shop in turn, for a few minutes. What each
gives is the listing's shop barcode (Listing.shop_ean), and the hourly tidy then gives the product the barcode its
shops agree on (catalogue/barcodes.py learn), and pairs two pages of one product by it. A page with nothing, or
several variants of different barcodes and none named by the listing's address, is marked read and asked again after
READ_AGAIN, as shops add barcodes. Listings of products with no barcode go first.

It keeps to Crawler settings as the delivery check does (catalogue/crawl_gate.py): the background reader counts it as
a job, it reads nothing while Pause all is on, and it waits while the reader holds new jobs for busy processors. A
shop paused, switched off or waiting after errors is left out, and a shop that fails ERRORS_IN_A_ROW requests in a row
is left for the rest of the run, its listings not marked, so they are asked again next hour.
"""

import json
import time
from dataclasses import dataclass, field
from datetime import timedelta

from django.db.models import Case, IntegerField, Q, Value, When
from django.utils import timezone

from . import crawl_gate
from .importers import ImportError_, clean_ean, fetch as fetch_page, status_of, valid_gtin
from .models import Listing, Retailer
from .probe import shopify_js_url, variant_id

READ_AGAIN = timedelta(days=60)   # a page that gave no barcode is asked again after this
BUDGET_SECONDS = 6 * 60           # no request starts after this; the cron gives the run ten minutes
SHOP_GAP = 1.0                    # seconds between two requests to one shop
GAP = 0.5                         # seconds between any two requests
MOST = 600                        # listings asked about in one run
ERRORS_IN_A_ROW = 3
REQUEST_SECONDS = 15              # each request is given up after this
GONE = (404, 410)


def due(now=None):
    """The listings to ask about, products with no barcode first: [(listing pk, its address, its shop's pk)]. Active
    listings of active Shopify shops that are read now, on a product shown, holding no shop barcode, never read for one
    or read longer than READ_AGAIN ago. One query."""
    now = now or timezone.now()
    rows = (Listing.objects
            .filter(is_active=True, product__is_active=True, retailer__is_active=True, retailer__reading_paused=False,
                    retailer__source_type=Retailer.Source.SHOPIFY, url__contains="/products/",
                    retailer__feed_url="")   # a shop read from its approved feed is not asked page by page
            .filter(Q(shop_ean__isnull=True) | Q(shop_ean=""))
            .filter(Q(barcode_read_at__isnull=True) | Q(barcode_read_at__lt=now - READ_AGAIN))
            .filter(Q(retailer__backoff_until__isnull=True) | Q(retailer__backoff_until__lte=now))
            .annotate(has=Case(When(product__ean="", then=Value(0)), default=Value(1), output_field=IntegerField()))
            .order_by("has", "barcode_read_at", "pk")
            .values_list("pk", "url", "retailer_id")[:MOST])
    return list(rows)


def barcode_in(data, url):
    """The barcode a /products/<handle>.js answer gives for the listing at ``url``, as written, or "". The variant the
    address names (?variant=); without one, the page's only variant. A malformed barcode is none."""
    variants = [variant for variant in (data.get("variants") or []) if isinstance(variant, dict)]
    wanted = variant_id(url)
    if wanted is not None:
        variants = [variant for variant in variants if str(variant.get("id")) == wanted]
    elif len(variants) != 1:
        return ""   # several variants and the address names none: no telling which is the listing's
    if len(variants) != 1:
        return ""
    code = clean_ean(variants[0].get("barcode"))
    return code if code and valid_gtin(code) else ""


@dataclass
class Run:
    asked: int = 0
    found: int = 0
    none: int = 0
    gone: int = 0
    failed: int = 0
    stopped: str = ""                       # why the run ended early, in words, or ""
    shops_left: set = field(default_factory=set)   # shops left for the rest of the run after errors

    def words(self):
        text = (f"{self.asked} product pages read for their barcode: {self.found} gave one, {self.none} gave none, "
                f"{self.gone} are gone, {self.failed} could not be read.")
        return f"{text} {self.stopped}".strip()


def failed(run, errors, shop):
    run.failed += 1
    errors[shop] = errors.get(shop, 0) + 1
    if errors[shop] >= ERRORS_IN_A_ROW:
        run.shops_left.add(shop)


def in_turn(rows):
    """``rows`` (due) taken one shop at a time in turn, so no shop is asked twice while another waits."""
    queues = {}
    for row in rows:
        queues.setdefault(row[2], []).append(row)
    while queues:
        for shop in list(queues):
            yield queues[shop].pop(0)
            if not queues[shop]:
                del queues[shop]


def read(fetch=None, sleep=time.sleep, clock=time.monotonic, now=None, dry_run=False):
    """Ask each due listing's page for its barcode (due, in_turn) and save what it gives. Returns a Run."""
    fetch = fetch or (lambda url: fetch_page(url, retries=0, deadline=clock() + REQUEST_SECONDS))
    run = Run()
    rows = due(now)
    if not rows:
        return run
    began = clock()
    last_at = {}        # shop pk: when it was last asked
    last_any = None
    errors = {}         # shop pk: requests failed in a row
    with crawl_gate.reading("barcode read"):
        for pk, url, shop in in_turn(rows):
            if shop in run.shops_left:
                continue
            if clock() - began > BUDGET_SECONDS:
                run.stopped = "Out of time: the rest are read next hour."
                break
            why = crawl_gate.wait_for_turn(began + BUDGET_SECONDS, sleep=sleep, clock=clock)
            if why == crawl_gate.PAUSED:
                run.stopped = "Pause all is on: the rest are read next hour."
                break
            if why == crawl_gate.HELD:
                run.stopped = "The server stayed busy, so reads were held: the rest are read next hour."
                break
            wait = max(SHOP_GAP - (clock() - last_at[shop]) if shop in last_at else 0.0,
                       GAP - (clock() - last_any) if last_any is not None else 0.0)
            if wait > 0:
                sleep(wait)
            last_at[shop] = last_any = clock()
            run.asked += 1
            try:
                data = json.loads(fetch(shopify_js_url(url)))
                if not isinstance(data, dict):
                    raise ValueError("not a product")
            except ImportError_ as exc:
                if status_of(exc) in GONE:
                    run.gone += 1   # the shop's next read takes the listing down; nothing to save
                    errors[shop] = 0
                    continue
                failed(run, errors, shop)
                continue
            except ValueError:   # not JSON, or not a product: the shop answered with something else
                failed(run, errors, shop)
                continue
            errors[shop] = 0
            code = barcode_in(data, url)
            if code:
                run.found += 1
            else:
                run.none += 1
            if not dry_run:
                saved = {"barcode_read_at": timezone.now()}
                if code:
                    saved["shop_ean"] = code
                # Only a listing still without one: a whole read that ran meanwhile may have given it another.
                Listing.objects.filter(pk=pk).filter(Q(shop_ean__isnull=True) | Q(shop_ean="")).update(**saved)
    return run
