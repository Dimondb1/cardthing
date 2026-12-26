"""
Price records and the queries behind price drops, popular products and
price history.

Price importers should call ``record_check`` each time they check a
retailer. It updates the listing and today's lowest price for the product.
"""

import logging
import time
from collections import defaultdict
from contextlib import contextmanager
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import OperationalError
from django.db.models import (
    Avg, Count, DecimalField, Exists, ExpressionWrapper, F, FloatField, Min, OuterRef, Q, Subquery,
)
from django.utils import timezone

from .models import (
    DailyLowestPrice, Listing, OutboundClick, PreorderOpen, Product, Restock, Retailer, fresh, listing_stale_cutoff,
    shown_change,
)
from .offers import MAX_REAL_PERCENT, not_dear, refused_now, verified, without_caution_lead

# A listing that flips out and back within this long is one restock, not two.
RESTOCK_COLLAPSE = timedelta(hours=2)
# Marketplaces are many sellers, so their stock coming and going is not a shop restocking.
MARKETPLACES = (Retailer.Source.AMAZON, Retailer.Source.EBAY)
# The busiest restock hours are only worth printing once there are this many to count.
RESTOCK_PATTERN_MIN = 6
# How a visitor's small write tries again after a lock: three tries, pausing between them.
LOCK_ATTEMPTS = 3
LOCK_WAITS = (0.5, 1, 2)
# A lock reported sooner than this came from a stale snapshot, which SQLite reports at once instead
# of waiting its busy timeout; only that kind is tried again. A lock reported after the full busy
# wait (20 s) is raised, so a request never waits the busy timeout twice.
LOCK_QUICK_SECONDS = 1.0

# The home page says how many UK shops the site compares; counted at most this often.
SHOPS_COMPARED_KEY = "shops-compared"
SHOPS_COMPARED_SECONDS = 600

logger = logging.getLogger(__name__)


def shops_compared():
    """How many UK shops the site has current prices from: shops (not eBay or Amazon, which are searches) with
    a listing checked inside the stale cutoff and not kept out of the comparison, so a shop that stops being read
    drops out of the count and a new one joins it with its first read. Counted at most every
    SHOPS_COMPARED_SECONDS. The owner: "I want it to say how many shops it compares and should dynamically
    change"."""
    from django.core.cache import cache

    count = cache.get(SHOPS_COMPARED_KEY)
    if count is None:
        count = (Listing.objects.current().exclude(retailer__source_type__in=MARKETPLACES)
                 .exclude(sanity=Listing.Sanity.EXCLUDED).order_by().values("retailer_id").distinct().count())
        cache.set(SHOPS_COMPARED_KEY, count, SHOPS_COMPARED_SECONDS)
    return count


def retry_locked(fn, attempts=LOCK_ATTEMPTS, waits=LOCK_WAITS):
    """Call ``fn`` and return its result, trying again when SQLite reports the database locked at once.

    SQLite already waits ``busy_timeout`` for another writer to finish. A write can still fail
    straight away when its snapshot went stale under it; that one is worth another try after a short
    pause. A lock that outlasted the busy wait, any other OperationalError and a lock that outlasts
    every attempt are raised.
    """
    for attempt in range(attempts):
        started = time.monotonic()
        try:
            return fn()
        except OperationalError as exc:
            quick = time.monotonic() - started < LOCK_QUICK_SECONDS
            if not is_locked(exc) or not quick or attempt == attempts - 1:
                raise
            time.sleep(waits[min(attempt, len(waits) - 1)])


def is_locked(exc):
    return "database is locked" in str(exc)


@contextmanager
def drop_if_locked(what):
    """Count on a best effort basis: a count that cannot be saved because the database is locked is
    logged and dropped, so the visitor still gets the page or the shop. Other errors are raised."""
    try:
        yield
    except OperationalError as exc:
        if not is_locked(exc):
            raise
        logger.warning("%s not counted: %s", what, exc)


def record_check(listing, *, price, delivery_cost, availability, checked_at=None, new=False):
    """Save one check of a listing. ``delivery_cost`` None means the charge is not known: it is stored as
    unknown, never as free.

    A price of nothing or less is not a price (a shop opening a pre-order before pricing it, a deposit
    variant, or a page that lost its price); a shop never sells for nothing, so this holds whatever the
    stock says. Such a check can only take an existing listing out of stock: its stock and check time are
    saved, its price stays, with no restock and no history. It never makes a listing buyable or marks its
    old price as freshly checked, so that price ages out as it would without the check. A new listing is
    not created. Returns None in every case.

    The price is judged against the other shops (sanity.judge_product) when it, its delivery or the
    stock changed, when the listing is new (``new``, for one just created by the caller), when its last
    verdict was not OK, when it comes back from being out of date or when the owner's trust in it has
    run out, so an unchanged price costs no extra queries. It is judged before any restock is kept, so a
    price kept out of the comparison is never announced as back in stock.

    A listing seen arriving on pre-order is stamped with when, and an existing listing that goes
    from out of stock to pre-order keeps a PreorderOpen (record_preorder_open), judged first in the same way.
    """
    from .sanity import trust_expiry

    checked_at = checked_at or timezone.now()
    new = new or not listing.pk or listing._state.adding
    if price is None or price <= 0:
        if listing.pk and not listing._state.adding and availability == Listing.Availability.OUT_OF_STOCK:
            moved = listing.availability != availability
            if listing.availability == Listing.Availability.IN_STOCK:
                listing.sold_out_at = checked_at
            listing.availability = availability
            listing.last_checked = checked_at
            fields = ["availability", "last_checked", "sold_out_at"]
            if moved and listing.is_active:
                listing.changed_at = checked_at
                fields.append("changed_at")
            listing.save(update_fields=fields)
            if moved:
                # No longer a price the other shops are judged against.
                judge(listing, checked_at)
        return None
    cost = delivery_cost if delivery_cost is not None else Decimal("0.00")
    # The figure it is judged on moved: a price the other shops kept out may then come back on its own evidence.
    repriced = not new and (
        listing.price != price or listing.delivery_known != (delivery_cost is not None) or listing.delivery_cost != cost
    )
    stale = (listing.last_checked is not None
             and listing.last_checked < listing_stale_cutoff(listing, checked_at, loaded_only=True))
    changed = new or repriced or (
        listing.availability != availability
        or listing.sanity != Listing.Sanity.OK
        or stale
        or (listing.trusted_at is not None and listing.trusted_at < trust_expiry(checked_at))
    )
    # An out of date (or never checked) listing that is in stock or on pre-order gets its buy button back.
    back = (stale or listing.last_checked is None) and availability in Listing.BUYABLE
    fields = ["price", "delivery_cost", "delivery_known", "availability", "last_checked"]
    if listing.is_active and (new or repriced or back or listing.availability != availability):
        # What the page shows for this shop changed: the sitemap's lastmod moves. A check that only confirms
        # what we hold is stamped by importers.stamp_checked, and a verdict alone by sanity. A hidden listing
        # is not on the page.
        listing.changed_at = checked_at
        fields.append("changed_at")
    was_in_stock = listing.availability == Listing.Availability.IN_STOCK
    restocked = availability == Listing.Availability.IN_STOCK and not was_in_stock and listing.pk and not listing._state.adding
    if restocked:
        listing.back_in_stock_at = checked_at
        fields.append("back_in_stock_at")
    if was_in_stock and availability != Listing.Availability.IN_STOCK and listing.pk and not listing._state.adding:
        # Sold out (or only on pre-order now): when, so the next restock can say how long it was gone.
        listing.sold_out_at = checked_at
        fields.append("sold_out_at")
    # Pre-orders opening: a listing we already had, out of stock (not in stock: a shop relabelling stock it
    # has is not opening anything), now on pre-order. A listing seen for the first time never counts.
    preorder = availability == Listing.Availability.PREORDER
    opened = preorder and not new and listing.availability not in (Listing.Availability.PREORDER, Listing.Availability.IN_STOCK)
    # Stamped only when it is seen arriving on pre-order (new, or moving from another state), never on a
    # listing that was already a pre-order before the field existed, which would time a wait that never was.
    if preorder and listing.first_preorder_at is None and (new or listing.availability != Listing.Availability.PREORDER):
        listing.first_preorder_at = checked_at
        fields.append("first_preorder_at")
    listing.price = price
    listing.delivery_known = delivery_cost is not None
    listing.delivery_cost = cost
    listing.availability = availability
    listing.last_checked = checked_at
    listing.save(update_fields=fields)
    if changed:
        judge(listing, checked_at, repriced=repriced)
    if restocked and listing.sanity != Listing.Sanity.EXCLUDED:
        record_restock(listing, checked_at)
    if opened and listing.sanity != Listing.Sanity.EXCLUDED:
        record_preorder_open(listing, checked_at)
    return update_daily_lowest(listing.product, date=timezone.localdate(checked_at))


def judge(listing, now, repriced=False):
    """Judge the listing's product and copy the listing's own new verdict onto the instance.

    ``repriced`` says the check changed the listing's price or delivery.
    """
    from .sanity import judge_product

    verdict = judge_product(listing.product_id, now=now, repriced={listing.pk} if repriced else ()).get(listing.pk)
    if verdict is not None:
        listing.sanity, listing.sanity_reason, listing.sanity_ratio = verdict


def apply_delivery_rules(retailer):
    """Re-work every listing's delivery from the retailer's rules, after those rules change.

    Marketplaces are left alone: their delivery comes with each listing. Returns how many listings now
    have an unknown delivery charge.
    """
    if retailer.source_type in MARKETPLACES:
        return 0
    unknown = 0
    for listing in Listing.objects.filter(retailer=retailer):
        delivery = retailer.delivery_for(listing.price)
        known = delivery is not None
        cost = delivery if known else Decimal("0.00")
        unknown += not known
        if listing.delivery_known != known or listing.delivery_cost != cost:
            Listing.objects.filter(pk=listing.pk).update(delivery_cost=cost, delivery_known=known,
                                                         changed_at=shown_change(timezone.now()))
    from .signals import clear_list_caches

    clear_list_caches(force=True)
    return unknown


def record_restock(listing, at):
    """Keep a Restock for this listing coming back, unless it only flickered or the shop is a marketplace."""
    if listing.retailer.source_type in MARKETPLACES:
        return None
    if Restock.objects.filter(listing=listing, at__gte=at - RESTOCK_COLLAPSE).exists():
        return None
    sold_out = listing.sold_out_at
    return Restock.objects.create(
        product_id=listing.product_id, retailer_id=listing.retailer_id, listing=listing, at=at, price=listing.total,
        delivery_known=listing.delivery_known, out_since=sold_out if sold_out and sold_out < at else None,
    )


def record_preorder_open(listing, at):
    """Keep a PreorderOpen for this listing, unless it only flickered or the shop is a marketplace."""
    if listing.retailer.source_type in MARKETPLACES:
        return None
    if PreorderOpen.objects.filter(listing=listing, at__gte=at - RESTOCK_COLLAPSE).exists():
        return None
    return PreorderOpen.objects.create(
        product_id=listing.product_id, retailer_id=listing.retailer_id, listing=listing, at=at, price=listing.total,
        delivery_known=listing.delivery_known,
    )


def hour_label(hour):
    if hour == 0:
        return "midnight"
    if hour == 12:
        return "midday"
    return f"{hour % 12}{'am' if hour < 12 else 'pm'}"


def restock_summary(product, days=30, pattern_days=90, now=None):
    """What the product page says about restocks, or None when none has been seen.

    ``count`` and ``latest`` cover the last ``days``; ``latest`` falls back to
    the last restock ever. ``band`` is the two-hour window most restocks of the
    last ``pattern_days`` landed in, as (start label, end label), only once
    there are enough to mean something.
    """
    now = now or timezone.now()
    recent = list(
        Restock.objects.filter(product=product, at__gte=now - timedelta(days=pattern_days))
        .select_related("retailer").order_by("-at")
    )
    in_window = [r for r in recent if r.at >= now - timedelta(days=days)]
    latest = in_window[0] if in_window else (recent[0] if recent else None)
    if latest is None:
        latest = Restock.objects.filter(product=product).select_related("retailer").order_by("-at").first()
        if latest is None:
            return None
    band = None
    if len(recent) >= RESTOCK_PATTERN_MIN:
        hours = [0] * 24
        for restock in recent:
            hours[timezone.localtime(restock.at).hour] += 1
        # The fullest two-hour window; on a tie, the one that starts in the busier hour.
        start = max(range(24), key=lambda h: (hours[h] + hours[(h + 1) % 24], hours[h], -h))
        band = (hour_label(start), hour_label((start + 2) % 24))
    return {
        "count": len(in_window), "days": days, "latest": latest,
        "latest_date": timezone.localdate(latest.at), "band": band,
    }


def put_forward(rows):
    """Restocks (or pre-order openings) that may be shown as news: of a verified product (offers.verified), never at
    a shop marked Caution. The owner's brief, 5 Dec 2026, after a Newcastle United car air freshener reached the
    Deals page's restocks as a sports card pack: "Only surface verified sealed-card products in restocks"."""
    return rows.filter(verified("product__")).exclude(retailer__trust=Retailer.Trust.CAUTION)


# A restock the shop has since sold out of is told for this long, as news that it restocks, and then dropped.
SOLD_AGAIN_KEPT = timedelta(hours=24)


def restock_log(days=7, per_day=15, now=None):
    """Restocks of the last ``days`` grouped by day, newest first: [(date, [Restock, ...]), ...], of verified
    products at shops not marked Caution (put_forward), and never one whose name the rules now refuse.

    Each Restock carries ``still_in_stock`` so the page can say when a shop has sold out again. One that sold out
    again is kept for SOLD_AGAIN_KEPT and then left out: a week of them was a long tail of things nobody could buy
    (a test of the site, 15 Dec 2026: "sold out again tail", and of the page's size, "back in stock 8 to 15 Dec in
    one DOM").
    """
    now = now or timezone.now()
    rows = put_forward(
        Restock.objects.filter(at__gte=now - timedelta(days=days), product__is_active=True, retailer__is_active=True)
        # A price since kept out of the comparison is not repeated here.
        .exclude(listing__sanity=Listing.Sanity.EXCLUDED)
        .select_related("product__game", "retailer", "listing")
        .order_by("-at")
    )
    grouped = {}
    for restock in rows:
        if refused_now(restock.product.name):
            continue
        listing = restock.listing
        restock.still_in_stock = bool(listing and listing.availability == Listing.Availability.IN_STOCK and listing.is_active)
        if not restock.still_in_stock and now - restock.at > SOLD_AGAIN_KEPT:
            continue
        day = timezone.localtime(restock.at).date()
        bucket = grouped.setdefault(day, [])
        if len(bucket) < per_day:
            bucket.append(restock)
    return sorted(grouped.items(), key=lambda item: item[0], reverse=True)


def cheapest_now(product_id):
    """(the product's cheapest confirmed delivered price now, the listing that gives it), or (None, None)."""
    found = (Listing.objects.filter(product_id=product_id, delivery_known=True).buyable()
             .order_by("delivered_price", "pk").values_list("delivered_price", "pk").first())
    return found or (None, None)


def update_daily_lowest(product, date=None):
    """Store the product's current cheapest delivered price against ``date`` if it is lower, with the listing that
    gives it (DailyLowestPrice.set_by).

    Only confirmed delivered prices count: an item price without its delivery would make a false low.
    """
    date = date or timezone.localdate()
    lowest, listing_pk = cheapest_now(product.pk)
    if lowest is None:
        return None
    record, created = DailyLowestPrice.objects.get_or_create(
        product=product, date=date, defaults={"price": lowest, "set_by": listing_pk}
    )
    if not created and lowest < record.price:
        record.price, record.set_by = lowest, listing_pk
        record.save(update_fields=["price", "set_by"])
    return record


def forget_low(product_id, price):
    """Take ``price`` out of a product's daily record: a price that was never one a visitor could pay (a shop's
    members or collection only, found after the fact). Its days are removed, today worked out again from what still
    counts. As tidy_listings does for a wrong eBay price; a day another shop matched it to the penny goes too, which
    the next day's low puts right."""
    today = timezone.localdate()
    DailyLowestPrice.objects.filter(product_id=product_id, price=price).exclude(date=today).delete()
    correct_daily_lowest(product_id, today)


def correct_daily_lowest(product_id, date=None):
    """Set the product's row for ``date`` to its current cheapest counted price, even when that is higher.

    update_daily_lowest only ever lowers a day's price. When a price is kept out after it was recorded,
    the day would keep a low that was never real, so the row is worked out again from what still counts,
    and removed when nothing does.
    """
    date = date or timezone.localdate()
    lowest, listing_pk = cheapest_now(product_id)
    rows = DailyLowestPrice.objects.filter(product_id=product_id, date=date)
    if lowest is None:
        rows.delete()
    else:
        rows.exclude(price=lowest, set_by=listing_pk).update(price=lowest, set_by=listing_pk)


def known_prices(listing):
    """The delivered prices this listing is known to have had: its own now and each time it came back in stock.
    Only these can be matched to the days recorded before the record said which listing set each one."""
    prices = set()
    if listing.delivery_known and listing.delivered_price is not None:
        prices.add(listing.delivered_price)
    prices.update(Restock.objects.filter(listing_id=listing.pk, delivery_known=True).values_list("price", flat=True))
    return prices


def forget_listing(listing, product_id=None, park=True, today=None, at_most=None):
    """Take out of a product's price history the days a wrong match set, when it is corrected (hidden, taken off
    as not this product, moved to another product, or a link undone): the owner, 6 Dec 2026, answering how the site
    handles comparison errors ("what happens to the affected prices and price history when an error is corrected"),
    when only today's low was worked out again and a wrong low on earlier days stayed in the record, its chart and
    its Price check. The days it set (DailyLowestPrice.set_by) go; so do the days recorded before the record said
    who set them whose price is one this listing is known to have had (known_prices), as forget_low does for a
    members-only price. A day goes rather than taking another shop's price: no one knows what the next shop
    charged that day. Today is worked out again from what still counts.

    ``product_id`` is the product whose history it is (the one it left, when moved). With ``park`` the days are
    kept on the listing (Listing.forgotten_lows), so Show or Undo puts them back (remember_listing). With
    ``at_most`` only the days at or under that price go: the hourly tidy's, for a link whose page now names another
    product (a single pack's page and price on the listing that was the shop's booster box), since the dearer days
    it set are from when it was the product. Returns the days, [[date, price, whether it set them]], oldest first."""
    product_id = product_id or listing.product_id
    today = today or timezone.localdate()
    rows = DailyLowestPrice.objects.filter(product_id=product_id, date__lt=today).filter(
        Q(set_by=listing.pk) | Q(set_by__isnull=True, price__in=known_prices(listing)))
    if at_most is not None:
        rows = rows.filter(price__lte=at_most)
    days = [[day.isoformat(), str(price), set_by is not None]
            for day, price, set_by in rows.order_by("date").values_list("date", "price", "set_by")]
    if days:
        rows.delete()
    correct_daily_lowest(product_id, today)
    if park and Listing.objects.filter(pk=listing.pk).exists():
        Listing.objects.filter(pk=listing.pk).update(forgotten_lows={"product": product_id, "days": days} if days else {})
    return days


def restore_days(product_id, days, listing_pk=None):
    """Put days forget_listing took out back into a product's history: a day missing comes back, a day since
    recorded dearer is lowered to it, and one recorded at or under it stays. Returns how many changed."""
    from datetime import date as Day

    changed = 0
    for iso, price, it_set in days:
        day, price = Day.fromisoformat(iso), Decimal(price)
        set_by = listing_pk if it_set else None
        row = DailyLowestPrice.objects.filter(product_id=product_id, date=day).first()
        if row is None:
            DailyLowestPrice.objects.create(product_id=product_id, date=day, price=price, set_by=set_by)
        elif price < row.price:
            DailyLowestPrice.objects.filter(pk=row.pk).update(price=price, set_by=set_by)
        else:
            continue
        changed += 1
    return changed


def remember_listing(listing):
    """Put back the days a listing's Hide or move took out (forget_listing), when it is shown again on the product
    they belong to. Days kept for another product are let go: the listing has moved on from it."""
    parked = Listing.objects.filter(pk=listing.pk).values_list("forgotten_lows", flat=True).first() or {}
    if not parked:
        return 0
    restored = 0
    if parked.get("product") == listing.product_id and parked.get("days"):
        restored = restore_days(listing.product_id, parked["days"], listing.pk)
    Listing.objects.filter(pk=listing.pk).update(forgotten_lows={})
    return restored


# A wrong price in the daily record (DailyLowestPrice): a day's low under WRONG_SHARE of the median of the product's
# lows in the Price check's window, lasting at most WRONG_RUN recorded days before a price at or above that share
# follows, was a wrong price (a pack filed as the box, a typo at a shop), not a low. A real fall stays: the price does
# not go straight back up. One wrong day made a £230 box's Price check say "Lowest £13.99", its chart dive to it, and
# its own low unreachable, so every later price looked high. Fewer than WRONG_MIN_DAYS rows give no median to trust.
WRONG_SHARE = Decimal("0.5")    # a quarter until 26 Dec 2026, when one day at £79.95 was a £300 box's "Lowest"
WRONG_RUN = 3
WRONG_MIN_DAYS = 14
# And a day's low over WRONG_TIMES that median, as short and followed by a normal price: the box's price filed on the
# pack's page. A £5.49 booster's chart said "Highest £111" (a test of the site, 24 Dec 2026).
WRONG_TIMES = Decimal("6")


def wrong_prices(rows):
    """The rows of ``rows`` ([(date, price)], oldest first, one product) that were wrong prices by the rule above."""
    if len(rows) < WRONG_MIN_DAYS:
        return []
    prices = sorted(price for _day, price in rows)
    middle = len(prices) // 2
    median = prices[middle] if len(prices) % 2 else (prices[middle - 1] + prices[middle]) / 2
    floor, ceiling = median * WRONG_SHARE, median * WRONG_TIMES

    def side(price):
        return -1 if price < floor else 1 if price > ceiling else 0

    wrong, start = [], 0
    while start < len(rows):
        if not side(rows[start][1]):
            start += 1
            continue
        end = start
        while end < len(rows) and side(rows[end][1]):
            end += 1
        # Short, and followed by a normal price: a run still going may be a real fall.
        if end < len(rows) and end - start <= WRONG_RUN:
            wrong.extend(rows[start:end])
        start = end
    return wrong


def prune_wrong_prices(today=None):
    """Remove the wrong prices (wrong_prices) from every product's daily record over the Price check's window. Returns
    how many rows went. refresh_price_checks runs it each hour before the bands are stored, and install.sh after an
    update, so the record the Price check and the chart rest on holds only prices a shop really charged."""
    from .fair_price import WINDOW_DAYS

    today = today or timezone.localdate()
    by_product = defaultdict(list)
    rows = (DailyLowestPrice.objects.filter(date__gte=today - timedelta(days=WINDOW_DAYS))
            .order_by("product_id", "date").values_list("product_id", "date", "price").iterator())
    for product_id, day, price in rows:
        by_product[product_id].append((day, price))
    gone = 0
    for product_id, record in by_product.items():
        wrong = wrong_prices(record)
        if wrong:
            gone += DailyLowestPrice.objects.filter(product_id=product_id, date__in=[day for day, _ in wrong]).delete()[0]
    return gone


def snapshot_all(date=None):
    """Record today's lowest price for every product, with the listing that gives it where it is the cheapest
    confirmed delivered price (one query for all of them). Run once a day."""
    date = date or timezone.localdate()
    cheapest = {}
    for product_id, price, pk in (Listing.objects.filter(delivery_known=True).buyable()
                                  .order_by("product_id", "delivered_price", "pk")
                                  .values_list("product_id", "delivered_price", "pk")):
        cheapest.setdefault(product_id, (price, pk))
    count = 0
    for product in Product.objects.active().with_prices().filter(lowest_known__isnull=False):
        price, pk = cheapest.get(product.pk, (None, None))
        set_by = pk if price == product.lowest_known else None
        record, created = DailyLowestPrice.objects.get_or_create(
            product=product, date=date, defaults={"price": product.lowest_known, "set_by": set_by}
        )
        if not created and product.lowest_known < record.price:
            record.price, record.set_by = product.lowest_known, set_by
            record.save(update_fields=["price", "set_by"])
        count += 1
    return count


def doubtful_low():
    """The cheapest current delivered price that is doubtful (Listing.Sanity.DOUBTFUL), to annotate a product
    list with: a cheapest price no lower than it is confirmed, so news of a low can wait until it is."""
    return Min("listings__delivered_price", filter=fresh("listings__") & Q(
        listings__is_active=True, listings__retailer__is_active=True,
        listings__availability__in=Listing.BUYABLE, listings__delivery_known=True,
        listings__sanity=Listing.Sanity.DOUBTFUL,
    ))


# A price put forward as a deal was read this lately: a shop's price counts on the site for longer
# (RIPRAPTOR_STALE_AFTER_HOURS), saying how old it is, but a drop found two days ago may be gone (an audit of the site,
# 26 Dec 2026: two Boxing Day deals last checked on the 23rd and the 24th).
DEAL_FRESH = timedelta(hours=24)


def read_lately(products, shops_only=False, now=None):
    """``products`` (for_lists) whose cheapest confirmed price now, lowest_known, was read within DEAL_FRESH; with
    ``shops_only`` at a UK shop, not only an eBay or Amazon seller."""
    since = (now or timezone.now()) - DEAL_FRESH

    def low(availability):
        rows = fresh("listings__") & Q(
            listings__is_active=True, listings__retailer__is_active=True, listings__delivery_known=True,
            listings__sanity__in=Listing.COUNTED, listings__availability=availability, listings__last_checked__gte=since)
        if shops_only:
            rows &= ~Q(listings__retailer__source_type__in=MARKETPLACES)
        return Min("listings__delivered_price", filter=rows)

    return products.annotate(lately_stock=low(Listing.Availability.IN_STOCK), lately_ahead=low(Listing.Availability.PREORDER)) \
        .filter(Q(lately_stock=F("lowest_known")) | Q(in_stock_count=0, lately_ahead=F("lowest_known")))


# A fall put forward as a deal is at most half, from a price the product usually had. A test of the live site, 24 Dec
# 2026: "was £211.99 now £74.95" and "was £1,726.99 now £699.95" on Deals. For a week only a dear shop had had them in
# stock; the usual shops coming back is no reduction.
MOST_OFF = 0.5
USUAL_TIMES = 1.25     # the most the earlier price may be of the product's average
USUAL_DAYS = 90        # that average is over these days before today


def price_drops(limit=6, days=None, today=None, game=None, worth=False):
    """Products whose cheapest delivered price is lower than ``days`` ago, optionally within one game, verified
    (offers.verified). ``worth``: only those whose Price check does not call the new price dear (Above average or
    High price), for a list that calls them deals; a fall from £87.99 to £29.44 on a pack whose RRP is £13.99 is a
    real movement but no deal (the owner's brief, 5 Dec 2026: "a price can be a 90-day low and still be a bad
    deal"), and the earlier price must be its usual one (MOST_OFF, USUAL_TIMES). The weekly wrap keeps
    every drop and shows today's Price check beside it."""
    days = days or settings.RIPRAPTOR_TRENDING_DAYS
    today = today or timezone.localdate()
    target = today - timedelta(days=days)
    previous = (
        DailyLowestPrice.objects.filter(
            product=OuterRef("pk"),
            date__lte=target,
            date__gt=target - timedelta(days=days),
        )
        .order_by("-date")
        .values("price")[:1]
    )
    money = DecimalField(max_digits=9, decimal_places=2)
    # Only products with a price now and one from back then can have dropped: the WHERE tests leave the rest
    # out before the database works out every product's prices and looks up its old one several times over.
    had_price = DailyLowestPrice.objects.filter(
        product=OuterRef("pk"), date__lte=target, date__gt=target - timedelta(days=days),
    )
    # A fall to the price of a shop marked Caution is not put forward (offers.without_caution_lead).
    products = without_caution_lead(Product.objects.for_lists().priced().filter(Exists(had_price)).filter(verified()))
    if game is not None:
        products = products.filter(game=game)
    most = MAX_REAL_PERCENT / 100
    if worth:
        most = MOST_OFF
        usual = (DailyLowestPrice.objects.order_by()
                 .filter(product=OuterRef("pk"), date__lt=today, date__gte=today - timedelta(days=USUAL_DAYS))
                 .values("product").annotate(value=Avg("price")).values("value"))
        products = products.filter(not_dear()).annotate(usual_price=Subquery(usual, output_field=money))
    drops = (
        products
        .annotate(
            previous_price=Subquery(previous, output_field=money),
            doubtful_low=doubtful_low(),
        )
        # Drops are measured on confirmed delivered prices only, like the history they come from.
        .filter(lowest_known__isnull=False, lowest_known=F("lowest_price"), lowest_price__lt=F("previous_price"))
        # A doubtful cheapest price is not news until it is confirmed.
        .filter(Q(doubtful_low__isnull=True) | Q(doubtful_low__gt=F("lowest_known")))
        .annotate(
            drop=ExpressionWrapper(F("previous_price") - F("lowest_price"), output_field=money),
            drop_ratio=ExpressionWrapper(
                (F("previous_price") - F("lowest_price")) * 1.0 / F("previous_price"),
                output_field=FloatField(),
            ),
        )
        # A fall this large is a wrong product link appearing, not a price drop, as with savings.
        .filter(drop_ratio__lte=most)
    )
    if worth:
        drops = read_lately(drops).filter(previous_price__lte=F("usual_price") * USUAL_TIMES)
    return drops.order_by("-drop_ratio", "name")[:limit]


def previous_price_map(product_ids, days=None, today=None):
    """{product id: cheapest price recorded about ``days`` ago}, for movement labels."""
    days = days or settings.RIPRAPTOR_TRENDING_DAYS
    today = today or timezone.localdate()
    target = today - timedelta(days=days)
    previous = {}
    rows = (
        DailyLowestPrice.objects.filter(
            product_id__in=list(product_ids), date__lte=target, date__gt=target - timedelta(days=days)
        )
        .order_by("product_id", "-date")
        .values_list("product_id", "price")
    )
    for pk, price in rows:
        previous.setdefault(pk, price)
    return previous


def popular(limit=8, days=None):
    """Products with the most clicks through to a retailer recently."""
    days = days or settings.RIPRAPTOR_TRENDING_DAYS
    since = timezone.now() - timedelta(days=days)
    top = (
        OutboundClick.objects.people().filter(created_at__gte=since)
        .values("product")
        .annotate(clicks=Count("id"))
        .order_by("-clicks", "product")[: limit * 2]
    )
    ids = [row["product"] for row in top]
    products = {product.pk: product for product in Product.objects.for_lists().filter(pk__in=ids)}
    ordered = [products[pk] for pk in ids if pk in products]
    return ordered[:limit]


def history(product, days=None, today=None):
    """[(date, price), ...] for the last ``days`` days, oldest first."""
    days = days or settings.RIPRAPTOR_HISTORY_DAYS
    today = today or timezone.localdate()
    start = today - timedelta(days=days - 1)
    return list(
        product.daily_prices.filter(date__gte=start, date__lte=today)
        .order_by("date")
        .values_list("date", "price")
    )


def last_known_price(product):
    return product.daily_prices.order_by("-date").first()
