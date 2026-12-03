"""
The product file for ChatGPT's merchant portal ("Add products to ChatGPT", Use a hosted URL):

    /feeds/chatgpt-products.jsonl.gz      (also .jsonl, .csv.gz and .csv: the same rows)

The owner, 3 Dec 2026, with the portal's screen: "I need help with this". OpenAI's own pages said that day that
shopping in ChatGPT was live for US users only and a standard upload targets the US whatever the file says; that a
file is a seller's own offers, with the registered business named as the seller; and nothing on whether a price
comparison site may list. Told so, he chose "Upload it now anyway". So the file says only what is true of RipRaptor:

* A row is a product a UK shop we read has in stock, or on pre-order, at a delivered price that is known and that
  nothing doubts (the offers an answer may name, web/answers.py). Never eBay's or Amazon's: Amazon's prices may be
  shown only on a page beside its own notice, and neither is ours to pass on. A product with no such price, or with
  no picture, is left out: nothing is made up to fill a required field.
* ``price`` is that shop's item price and ``shipping_price`` its UK delivery, in pounds, which together are the
  delivered price the product's page leads with. ``seller_name`` is the shop, the seller supplying the offer (OpenAI
  puts the registered business's name in its place on a standard upload).
* ``description`` says in words that RipRaptor compares prices and does not sell the product, which shop the price
  is from and when it was checked (Site wording, feeds.chatgpt.*).
* ``target_countries`` and ``store_country`` are GB. Checkout in ChatGPT is never asked for: a shopper buys at the
  shop, from the product's page.

OpenAI's format (developers.openai.com/commerce/specs/file-upload/products, read 3 Dec 2026): eleven required fields
(item_id, title, description, url, brand, seller_name, image_url, availability, price, target_countries,
store_country), "amount CURRENCY" prices, booleans as true and false, one record a line in JSONL. Its pages name no
file extensions, so the same rows are given as JSONL and as CSV, each plain and gzipped, for whichever the portal
takes. Built at most once an hour from two queries (and the site's wording, read once) and kept in the cache; the
address is public and never behind the visitor check (/feeds/), since OpenAI fetches it from abroad.
"""

import csv
import gzip
import io
import json
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.views.decorators.http import require_safe

from catalogue import images, sports
from catalogue.models import Listing, Product
from catalogue.pricing import MARKETPLACES
from catalogue.types import type_label
from content import service as copy

from . import answers, hubs

CACHE_KEY = "web:chatgpt-feed:v1"
FEED_SECONDS = 3600           # built at most this often: shops are read hourly, and the file says when each was
TITLE_MOST, DESCRIPTION_MOST = 150, 5000     # OpenAI's "aim for at most"
COUNTRY, CURRENCY = "GB", "GBP"
IN_STOCK, PREORDER = "in_stock", "pre_order"
# The columns, in the order a CSV gives them: OpenAI's required eleven first.
FIELDS = ("item_id", "title", "description", "url", "brand", "seller_name", "image_url", "availability", "price",
          "target_countries", "store_country", "shipping_price", "gtin", "condition", "product_category",
          "is_eligible_search", "is_eligible_checkout")
FORMS = {"jsonl": "application/x-ndjson; charset=utf-8", "csv": "text/csv; charset=utf-8"}


def money(amount):
    """A price as OpenAI's format asks: "159.95 GBP", no thousands separator."""
    return f"{Decimal(amount):.2f} {CURRENCY}"


def gtin(code):
    """A barcode as the format takes it (8, 12, 13 or 14 digits with a right check digit), or ""."""
    digits = (code or "").strip()
    if not digits.isdigit() or len(digits) not in (8, 12, 13, 14):
        return ""
    total = sum(int(digit) * (3 if place % 2 == 0 else 1) for place, digit in enumerate(reversed(digits[:-1])))
    return digits if (10 - total % 10) % 10 == int(digits[-1]) else ""


def cut(text, most):
    """``text`` within ``most`` characters, cut at a whole word."""
    text = " ".join((text or "").split())
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0].rstrip(" ,;:")


def best_offers():
    """{product id: (availability, item price, delivery, shop, when checked)}: for each product the cheapest delivered
    offer a UK shop has in stock, else its cheapest pre-order. One query."""
    offers = (Listing.objects.buyable()
              .filter(delivery_known=True, sanity=Listing.Sanity.OK, product__is_active=True, product__game__is_active=True)
              .exclude(retailer__source_type__in=MARKETPLACES).order_by()
              .values_list("product_id", "availability", "price", "delivery_cost", "delivered_price", "retailer__name",
                           "last_checked"))
    best = {}
    for product_id, availability, price, delivery, delivered, shop, checked in offers.iterator(chunk_size=5000):
        rank = (0 if availability == Listing.Availability.IN_STOCK else 1, delivered, shop)
        if product_id not in best or rank < best[product_id][0]:
            best[product_id] = (rank, (IN_STOCK if rank[0] == 0 else PREORDER, price, delivery, shop, checked))
    return {product_id: offer for product_id, (_rank, offer) in best.items()}


def brand_of(product):
    """The brand the product's page gives (its game), or for sports cards the maker its name says; "" when it names
    none, and the product is left out: the format refuses a placeholder."""
    if product.game.slug == sports.GAME:
        return sports.maker_of(product.name)
    return product.game.name


def row(product, offer, site, store):
    """One product as the file gives it, or None when a required field cannot be given truthfully."""
    availability, price, delivery, shop, checked = offer
    picture = images.sized_image_url(product.image_src, images.SHARE_WIDTH)
    brand = brand_of(product)
    if not picture or not brand:
        return None
    if picture.startswith("/"):
        picture = site + picture
    name = hubs.with_game(hubs.name_with_code(product), hubs.game_word(product))
    kind = "" if product.product_type == Product.Type.OTHER else type_label(product.game.slug, product.product_type)
    description = copy.get(
        "feeds.chatgpt.description_preorder" if availability == PREORDER else "feeds.chatgpt.description", store=store,
        product=name, game=product.game.name, price=hubs.money(price), retailer=shop, checked=answers.stamp(checked),
        delivery=(copy.get("feeds.chatgpt.delivery", store=store, cost=hubs.money(delivery)) if delivery
                  else copy.get("feeds.chatgpt.delivery_free", store=store)))
    found = {
        "item_id": str(product.pk),
        "title": cut(name, TITLE_MOST),
        "description": cut(description, DESCRIPTION_MOST),
        "url": site + product.get_absolute_url(),
        "brand": brand,
        "seller_name": shop,
        "image_url": picture,
        "availability": availability,
        "price": money(price),
        "target_countries": [COUNTRY],
        "store_country": COUNTRY,
        "shipping_price": money(delivery),
        "condition": "new",
        "product_category": " > ".join(part for part in ("Trading cards", product.game.name, kind) if part),
        "is_eligible_search": True,
        "is_eligible_checkout": False,
    }
    barcode = gtin(product.ean)
    if barcode:
        found["gtin"] = barcode
    return found


def rows(store=None):
    """Every row, by product name. Two queries, the offers and then the products, and the site's wording read once
    where the caller has not read it already (``store``)."""
    site = settings.RIPRAPTOR_SITE_URL.rstrip("/")
    offers = best_offers()
    if not offers:
        return []
    store = copy.load_all() if store is None else store
    products = (Product.objects.active().select_related("game", "product_set").defer("search_text")
                .order_by("name", "pk"))
    found = []
    for product in products.iterator(chunk_size=2000):
        offer = offers.get(product.pk)
        made = row(product, offer, site, store) if offer is not None else None
        if made is not None:
            found.append(made)
    return found


def snapshot(store=None, fresh=False):
    """The whole file as gzipped JSONL, one record a line, kept FEED_SECONDS."""
    data = None if fresh else cache.get(CACHE_KEY)
    if data is None:
        lines = "".join(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n" for record in rows(store))
        data = gzip.compress(lines.encode("utf-8"), mtime=0)
        cache.set(CACHE_KEY, data, FEED_SECONDS)
    return data


def as_csv(jsonl):
    """The same records as CSV with a header row: a list as JSON, a boolean as true or false, as the format asks of a
    delimited file."""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    for line in jsonl.splitlines():
        record = json.loads(line)
        writer.writerow({key: (json.dumps(value) if isinstance(value, (list, bool)) else value)
                         for key, value in record.items()})
    return out.getvalue()


@require_safe
def feed(request, form, packed=""):
    """The file in one of its forms (FORMS), gzipped when the address ends .gz."""
    if form not in FORMS:
        raise Http404("No such file.")
    data = snapshot(copy.for_request(request))
    if form == "csv":
        data = gzip.compress(as_csv(gzip.decompress(data).decode("utf-8")).encode("utf-8"), mtime=0)
    if not packed:
        data = gzip.decompress(data)
    response = HttpResponse(data, content_type="application/gzip" if packed else FORMS[form])
    response["Content-Disposition"] = f'attachment; filename="ripraptor-products.{form}{packed}"'
    response["X-Robots-Tag"] = "noindex"
    response["Cache-Control"] = "public, max-age=900"
    return response
