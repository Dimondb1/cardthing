"""
Asking a shop about one listing, rather than reading the whole shop.

A Shopify shop answers /products/<handle>.js in a few milliseconds; any
other shop's product page carries the same facts as schema.org data. The
background reader probes the listings people care about every ten minutes
this way, and watch_stock does the same from cron when the reader is not
running.
"""

import json
from urllib.parse import parse_qs, urlsplit, urlunsplit

from django.utils import timezone

from . import importers, pricing, shop_limits
from .importers import ImportError_, money, page_offer
from .models import Listing, Product, Retailer

# Listings read through their own shop's API or product page. A marketplace price comes from its
# daily search, a feed shop's from the feed the owner agreed with it (its links are affiliate clicks,
# which a server must never follow), and a price entered by hand is never fetched.
NOT_PROBED = (Retailer.Source.EBAY, Retailer.Source.AMAZON, Retailer.Source.MANUAL, Retailer.Source.FEED)
# None of those is asked about one listing at a time. eBay's were, through its twenty-at-once item lookup, until
# 24 Nov 2026: eBay has always refused it to this application, so its prices are kept fresh by its hourly searches.
NEVER_CHECKED = (Retailer.Source.EBAY, Retailer.Source.AMAZON, Retailer.Source.MANUAL, Retailer.Source.FEED)

# One cookie-keeping fetch per shop that needs a session, kept for the life of the process.
_session_fetches = {}


def shopify_js_url(url):
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/") + ".js", "", ""))


def released(product, today=None):
    """True when the product's release date is known and has come."""
    when = product.effective_release_date
    return when is not None and when <= (today or timezone.localdate())


def settle_preorder(listing, availability, today=None):
    """What a probe may say about a listing that is on pre-order.

    A shop often marks a pre-order as available, so "available" alone never turns a pre-order into
    stock. It does once the product's release date is known and has come; otherwise it stays a
    pre-order and the next whole-shop read decides.
    """
    if (
        listing.availability == Listing.Availability.PREORDER
        and availability == Listing.Availability.IN_STOCK
        and not released(listing.product, today)
    ):
        return Listing.Availability.PREORDER
    return availability


def variant_id(url):
    """The Shopify variant a listing's address names (?variant=123), or None."""
    found = parse_qs(urlsplit(url).query).get("variant")
    return found[0] if found else None


def ask(listing, fetch=None, today=None):
    """(price, availability) from the shop right now, or None when the shop's answer says nothing usable.

    Raises ImportError_ when the shop could not be asked (an HTTP error, a timeout, an answer that is not
    JSON), so the background reader can tell a shop that is throttling it from one listing gone missing.
    """
    if listing.retailer.source_type in NOT_PROBED:
        return None
    if fetch is None:
        # Asked on its own, not by the reader, whose fetch keeps the shop's wait already (worker.fetch_for).
        shop_limits.pace(listing.retailer)
        fetch = importers.fetch
    if listing.retailer.source_type == Retailer.Source.SHOPIFY and "/products/" in listing.url:
        try:
            data = json.loads(fetch(shopify_js_url(listing.url)))
        except json.JSONDecodeError as exc:
            raise ImportError_(f"{shopify_js_url(listing.url)} did not answer with JSON") from exc
        variants = data.get("variants") or []
        wanted = variant_id(listing.url)
        if wanted is not None:
            # A listing for one variant (a case, not a box) is that variant's price and stock, never the
            # cheapest of the page's. When the shop no longer has it, nothing is said.
            variants = [v for v in variants if str(v.get("id")) == wanted]
        available = [v for v in variants if v.get("available")]
        chosen = min(available or variants, key=lambda v: v.get("price", 0), default=None)
        if chosen is None:
            return None
        price = money(chosen.get("price", 0) / 100 if isinstance(chosen.get("price"), int) else chosen.get("price"))
        if price is None:
            return None
        if not available:
            return price, Listing.Availability.OUT_OF_STOCK
        # As a shop read does (importers.Offer): the page's own words win over its button. A draw that has
        # closed, or a product kept for the shop's members, cannot be bought today (closed_reason); the probe
        # once put such a box back in stock every ten minutes after each hourly read took it out. The owner,
        # 6 Nov 2026, with Eclipse's VIP-only Delta Reign ETB: "VIP product is back messing up listings".
        description = importers.clean_description(data.get("description")) if "description" in data else ""
        # Its tags and title too: TCG Group marks a box for its members with a tag alone (closed_reason).
        if importers.closed_reason(description, data.get("tags") or (), data.get("title", "")):
            return price, Listing.Availability.OUT_OF_STOCK
        # An open draw is not stock.
        if importers.says_lottery(data.get("title", ""), data.get("tags") or ()):
            return price, Listing.Availability.LOTTERY
        # A product whose own title, tags or description say pre-order is a pre-order while available, so a
        # probe never turns a newly opened pre-order into stock and a restock.
        # Its words may give a release day still to come, and a pre-order app sells it on a pre-order plan
        # (importers.shows_preorder, selling_plan_preorder).
        if (importers.says_preorder(data, today) or importers.selling_plan_preorder(data)
                or importers.shows_preorder(data.get("title", ""), description, data.get("tags") or (), today)):
            return price, Listing.Availability.PREORDER
        return price, settle_preorder(listing, Listing.Availability.IN_STOCK, today)
    if listing.retailer.session_url and fetch is importers.fetch:
        fetch = _session_fetches.setdefault(listing.retailer_id, importers.session_fetch(listing.retailer.session_url))
    offer = page_offer(listing.url, fetch(listing.url).decode("utf-8", "replace"))
    if offer is None:
        return None
    return offer.price, settle_preorder(listing, offer.availability, today)


def probe_listing(listing, fetch=None, today=None):
    """(price, availability) from the shop right now, or None if it could not be read or is not probed."""
    try:
        return ask(listing, fetch=fetch, today=today)
    except ImportError_:
        return None


def held_back(listing, checked_at=None):
    """Whether the listing's product is still to come, so a shop's In stock for it is a pre-order, as a read writes
    it (drops.unreleased_products). One query."""
    from .drops import unreleased_q

    today = timezone.localdate(checked_at) if checked_at else timezone.localdate()
    return Product.objects.filter(unreleased_q(today), pk=listing.product_id).exists()


def record_probe(listing, result, checked_at=None):
    """Save what a probe found. Returns "restocked", "changed", "same", or None when nothing was saved.

    No price is not a price: a listing the shop says is available at nothing is left as it was.
    """
    if result is None:
        return None
    # A marketplace check may give the item's own postage as a third value.
    price, availability, *postage = result
    if (price is None or price <= 0) and availability != Listing.Availability.OUT_OF_STOCK:
        return None
    if availability == Listing.Availability.IN_STOCK and held_back(listing, checked_at):
        availability = Listing.Availability.PREORDER
    outcome = "same"
    if availability != listing.availability or price != listing.price:
        outcome = "changed"
        if availability == Listing.Availability.IN_STOCK and listing.availability != Listing.Availability.IN_STOCK:
            outcome = "restocked"
    delivery = postage[0] if postage else listing.retailer.delivery_for(price)
    pricing.record_check(listing, price=price, delivery_cost=delivery, availability=availability, checked_at=checked_at)
    return outcome
