"""
The drop tracker: sets still to come with a date the site trusts, soonest first, each with the cheapest
shop offers for its products, and the sets that came out in the last fortnight.

A drop is a set with a release date (always a full day: catalogue/releases.py writes a set's date only
from the publisher or two sources that agree, or the owner types it), or a set with no date whose accepted
announcement gives a month only. A month-only drop is shown as its month, never as a day. A Release row
that is not accepted is never read here, and nothing is shown that no source or the owner gave.

A set with neither, that a UK shop already takes pre-orders for and none sells from stock, is a drop too,
listed last as "Date not announced yet" (the rule the Coming soon rows on the home and game pages follow),
so the page every "See all" leads to holds every pre-order those rows show. It takes no reminder: with no
day and no month there is nothing to remind about and no point at which the reminder would end.

A set the owner or Claude marked as not sold in UK shops (ProductSet.not_in_shops: only at events or direct
from the publisher) is never a drop: no shop will list it, so it takes no reminder either.

A product with its own later release date (a collection that follows the set by months) is not part of
the set's drop: it is left off the card and out of the emails, the same date every list uses
(Product.effective_release_date). A month-only drop that a shop already sells from stock is out, the rule
the Coming soon list follows, so it is not shown as still to come and takes no reminder.

Offers are shops only: eBay and Amazon are left out, as on the Coming soon list, because their pre-orders
are resellers' guesses. Each product's offer is its cheapest current one, in stock or on pre-order, with a
confirmed delivered price before an item price whose delivery is not known, the order every list uses.

The page costs three queries however many drops there are: the sets, their products and those products'
offers.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.db.models import OuterRef, Prefetch, Q, Subquery
from django.utils import timezone

from .models import Listing, Product, ProductSet, Release, Retailer
from .sports import GAME as SPORTS_GAME

MARKETPLACES = (Retailer.Source.AMAZON, Retailer.Source.EBAY)
RECENT_DAYS = 14          # a drop stays under Just dropped this long after its day
PRODUCTS_SHOWN = 4        # products listed on one drop card; the set page lists the rest
WEEK, MONTH, UNDATED = "week", "month", "undated"


def month_start(day):
    return day.replace(day=1)


def next_month(day):
    first = month_start(day)
    return (first + timedelta(days=32)).replace(day=1)


def drop_starts(day):
    """The moment a day-dated drop starts: midnight UK time at the start of its day."""
    return timezone.make_aware(datetime.combine(day, time.min), timezone.get_default_timezone())


def month_rows(outer="pk"):
    """The month an accepted, month-only announcement gives the set named by ``outer``, the publisher's first."""
    return (
        Release.objects.filter(
            product_set=OuterRef(outer), status=Release.Status.ACCEPTED, precision=Release.Precision.MONTH,
            release_date__isnull=False,
        )
        .order_by("-official", "-last_seen_at")
        .values("release_date")[:1]
    )


def with_month(sets):
    return sets.annotate(drop_month=Subquery(month_rows()))


def in_drop(product, day, month):
    """True when the product comes out with its set's drop: it has no date of its own, or its own date is not
    after the drop's day (or, for a month-only drop, not after its month)."""
    own = product.release_date
    if own is None:
        return True
    if day is not None:
        return own <= day
    return month is None or own < next_month(month)


def shop_offers():
    """Attach ``shop_offers`` to each product: its current shop listings, in stock or on pre-order, cheapest
    first. One query for every product."""
    return Prefetch(
        "listings",
        queryset=Listing.objects.buyable().exclude(retailer__source_type__in=MARKETPLACES)
        .select_related("retailer")
        .order_by("-delivery_known", "delivered_price", "retailer__name"),
        to_attr="shop_offers",
    )


def preorder_sets():
    """The ids of the sets a UK shop (not eBay or Amazon) takes a current pre-order for one of whose products, in one
    query read once through. Until 16 Dec 2026 the question was asked of each set inside drop_queryset, and the
    database answered each by reading every pre-order listing: 40 seconds for the Drops page on a copy of half the
    catalogue, 3.7 on the owner's server, every visit."""
    return list(
        Listing.objects.buyable().filter(
            product__product_set__isnull=False, product__is_active=True,
            availability=Listing.Availability.PREORDER,
        ).exclude(retailer__source_type__in=MARKETPLACES)
        .order_by().values_list("product__product_set_id", flat=True).distinct())


def sold_before(set_ids):
    """Of ``set_ids``, the sets a UK shop has been seen selling from stock: a day's stock record with a shop in stock
    (catalogue/stock_record.py), or a restock, for one of their products. A set with no date that a shop once sold is
    out, whatever a later pre-order says: without this, an old set every shop had sold out of, taken on pre-order by
    one, stood under Coming soon as "Date not announced yet" (a test of the site, 15 Dec 2026: "Drops stale Date not
    announced old products"). Two queries, and none without sets to ask about."""
    from .models import DailyStock, Restock

    set_ids = list(set_ids)
    if not set_ids:
        return set()
    stocked = DailyStock.objects.filter(in_stock_shops__gt=0, product__product_set_id__in=set_ids)
    back = Restock.objects.filter(product__product_set_id__in=set_ids)
    # A shop's listing that went from in stock to sold out, or came back in stock: sold before, whatever the stock
    # record began after.
    once = (Listing.objects.filter(product__product_set_id__in=set_ids)
            .filter(Q(sold_out_at__isnull=False) | Q(back_in_stock_at__isnull=False))
            .exclude(retailer__source_type__in=MARKETPLACES))
    return {pk for rows in (stocked, back, once)
            for pk in rows.order_by().values_list("product__product_set_id", flat=True).distinct()}


OLD_LISTED_DAYS = 365     # a shop published it this long ago: an old product, not one still to come
YEAR_NAMED = re.compile(r"\b20(\d\d)(\d\d)?\b")


def named_years(name):
    """The years a product's name gives: "Topps Stadium Club Baseball 2025 Hobby Box" gives 2025, and a season such
    as "Match Attax 202526" its later year, 2026."""
    return [2000 + int(second or first) for first, second in YEAR_NAMED.findall(name)]


def long_out(set_ids, today=None):
    """Of ``set_ids``, the sets that are plainly not still to come: one a UK shop published more than OLD_LISTED_DAYS
    ago, or one whose products' names give only years before this one. A live check (16 Dec 2026): "Date not
    announced section: 4 sports, pre-orders on undated, old starter pack under Coming soon". One query."""
    today = today or timezone.localdate()
    set_ids = list(set_ids)
    if not set_ids:
        return set()
    published_by = timezone.now() - timedelta(days=OLD_LISTED_DAYS)
    newest, old = {}, set()
    rows = (Listing.objects.filter(product__product_set_id__in=set_ids, product__is_active=True)
            .exclude(retailer__source_type__in=MARKETPLACES)
            .values_list("product__product_set_id", "product__name", "shop_published_at"))
    for set_id, name, published in rows:
        if published is not None and published < published_by:
            old.add(set_id)
        years = named_years(name)
        if years:
            newest[set_id] = max(newest.get(set_id, 0), *years)
    return old | {set_id for set_id, year in newest.items() if year < today.year}


def undated_preorders():
    """The ids of the sets with no release day that a UK shop takes a pre-order for and none has been seen selling
    from stock (preorder_sets, sold_before), nor is plainly old (long_out): the ones "Date not announced yet" may
    be said of. Sports cards are never among them: their makers' sets are named by season, not announced with a
    day, and shops' pre-order labels on them run for years."""
    waiting = list(ProductSet.objects.filter(pk__in=preorder_sets(), release_date__isnull=True)
                   .exclude(game__slug=SPORTS_GAME).values_list("pk", flat=True))
    sold = sold_before(waiting)
    left = [pk for pk in waiting if pk not in sold]
    return set(left) - long_out(left)


def unreleased_q(today, prefix=""):
    """Products whose day is still to come: their own day, else their set's (Product.effective_release_date)."""
    return (Q(**{f"{prefix}release_date__gt": today})
            | Q(**{f"{prefix}release_date__isnull": True, f"{prefix}product_set__release_date__gt": today}))


def unreleased_products(today=None):
    """The pks of every product whose day is still to come. Until then a shop's In stock for one is a pre-order
    (the owner, 17 Dec 2026: "all the products should be detected as pre-order only"): importers.apply_offers and
    probe.record_probe write it so, and on its day it is in stock like any other. One query."""
    today = today or timezone.localdate()
    return set(Product.objects.filter(unreleased_q(today)).values_list("pk", flat=True))


def hold_until_drop_day(today=None):
    """Move every listing a shop has in stock of a product still to come to pre-order, in one update, and clear the
    lists when any moved. Returns how many moved."""
    today = today or timezone.localdate()
    moved = (Listing.objects.filter(availability=Listing.Availability.IN_STOCK)
             .filter(unreleased_q(today, prefix="product__"))
             .update(availability=Listing.Availability.PREORDER))
    if moved:
        from .signals import clear_list_caches

        clear_list_caches()
    return moved


def drop_queryset(today):
    """Sets that drop from RECENT_DAYS ago onwards, whose announced month has not ended, or that have no date
    at all while a shop takes pre-orders and none was ever seen selling it, with their products and offers
    prefetched."""
    products = Product.objects.active().prefetch_related(shop_offers()).order_by("name")
    return (
        with_month(ProductSet.objects.filter(game__is_active=True, not_in_shops=False).select_related("game"))
        .filter(
            Q(release_date__gte=today - timedelta(days=RECENT_DAYS))
            | Q(release_date__isnull=True, drop_month__gte=month_start(today))
            | (Q(release_date__isnull=True, pk__in=undated_preorders())
               & (Q(drop_month__isnull=True) | Q(drop_month__lt=month_start(today))))
        )
        .prefetch_related(Prefetch("products", queryset=products, to_attr="drop_products"))
    )


@dataclass
class Offer:
    product: Product
    listing: Listing                  # the product's cheapest current offer, in stock or on pre-order
    preorder: Listing | None = None   # its cheapest pre-order, which may be dearer than an in-stock listing

    @property
    def other_preorder(self):
        """The cheapest pre-order when it is not already the listing shown, so the product list shows both."""
        return self.preorder if self.preorder is not None and self.preorder.pk != self.listing.pk else None


def offer_order(listing):
    """The order every list ranks shop offers in, the same as the Coming soon rows (web.views
    coming_soon_rows): a confirmed delivered price first, then the shown price, then the listing."""
    return (not listing.delivery_known, listing.shown_price, listing.pk)


@dataclass
class Drop:
    """One set on the tracker, with what its card shows."""

    product_set: ProductSet
    day: date | None              # a full day, from the set's own date
    month: date | None            # the first of the month, for a month-only drop; neither for an undated one
    offers: list = field(default_factory=list)       # Offer per product a shop lists, cheapest first
    unlisted: int = 0             # the set's products no shop lists
    preorder_shops: int = 0
    in_stock: bool = False
    checked_at: datetime | None = None

    @property
    def pk(self):
        return self.product_set.pk

    @property
    def sort_day(self):
        return self.day or self.month

    @property
    def undated(self):
        """No day and no month: listed only while a shop takes pre-orders, and never reminded about."""
        return self.day is None and self.month is None

    def is_upcoming(self, today):
        """Still to come: a dated drop from today on, or a month-only or undated one no shop sells from stock
        yet."""
        if self.day is not None:
            return self.day >= today
        return not self.in_stock

    @property
    def best(self):
        """(product, listing) the card leads with: the cheapest pre-order across the set's products when a shop
        takes them (a product's pre-order counts even when another shop sells it from stock for less), else the
        cheapest offer of any kind, else None. The Coming soon rows pick the same listing."""
        preorders = [Offer(o.product, o.preorder) for o in self.offers if o.preorder is not None]
        if preorders:
            return min(preorders, key=lambda o: offer_order(o.listing))
        return min(self.offers, key=lambda o: offer_order(o.listing)) if self.offers else None

    def days_until(self, today):
        return (self.day - today).days if self.day else None

    @property
    def starts_at(self):
        return drop_starts(self.day) if self.day else None

    @property
    def shown_offers(self):
        return self.offers[:PRODUCTS_SHOWN]

    @property
    def product_count(self):
        return len(self.offers) + self.unlisted

    @property
    def more(self):
        """Products the card leaves to the set page."""
        return max(0, self.product_count - len(self.shown_offers))


def build(product_set, today):
    """A Drop from a set loaded by drop_queryset. An announced month that has ended without a day counts as no
    date at all."""
    month = product_set.drop_month
    if month is not None and month < month_start(today):
        month = None
    drop = Drop(product_set, product_set.release_date,
                None if product_set.release_date or month is None else month_start(month))
    preorder_shops = set()
    for product in product_set.drop_products:
        if not in_drop(product, drop.day, drop.month):
            continue
        if not product.shop_offers:
            drop.unlisted += 1
            continue
        preorder = min((listing for listing in product.shop_offers
                        if listing.availability == Listing.Availability.PREORDER), key=offer_order, default=None)
        drop.offers.append(Offer(product, product.shop_offers[0], preorder))
        for listing in product.shop_offers:
            if listing.availability == Listing.Availability.PREORDER:
                preorder_shops.add(listing.retailer_id)
            else:
                drop.in_stock = True
            if drop.checked_at is None or listing.last_checked > drop.checked_at:
                drop.checked_at = listing.last_checked
    drop.offers.sort(key=lambda o: (not o.listing.delivery_known, o.listing.shown_price, o.product.name))
    drop.preorder_shops = len(preorder_shops)
    return drop


def tracker(today=None, game=None):
    """(upcoming, recent): drops still to come, soonest first, month-only drops after the dated ones of their
    month and undated ones last; and drops of the last RECENT_DAYS days, newest first. A month-only or undated
    drop already in stock at a shop is in neither: it is out, but has no day to list it under. ``game`` keeps
    one game's."""
    today = today or timezone.localdate()
    sets = drop_queryset(today)
    if game is not None:
        sets = sets.filter(game=game)
    drops = [build(product_set, today) for product_set in sets]
    upcoming = sorted(
        (d for d in drops if d.is_upcoming(today)),
        key=lambda d: (d.undated, month_start(d.sort_day or today), d.day is None, d.sort_day or today,
                       d.product_set.name),
    )
    recent = sorted((d for d in drops if d.day is not None and d.day < today),
                    key=lambda d: (-d.day.toordinal(), d.product_set.name))
    return upcoming, recent


def group(upcoming, today):
    """[(key, first of month or None, drops)]: This week (dated within six days, even when that runs into
    next month), This month (the rest of this calendar month, month-only ones included), one group per
    later month, then the undated ones. Each keeps the order it is given."""
    week_end = today + timedelta(days=6)
    groups = {}
    for drop in upcoming:
        if drop.undated:
            key, month = (3, UNDATED), None
        elif drop.day is not None and drop.day <= week_end:
            key, month = (0, WEEK), None
        elif month_start(drop.sort_day) == month_start(today):
            key, month = (1, MONTH), None
        else:
            month = month_start(drop.sort_day)
            key = (2, month.isoformat())
        groups.setdefault(key, (month, []))[1].append(drop)
    return [(key[1], month, drops) for key, (month, drops) in sorted(groups.items())]


def upcoming_drop(product_set, today=None):
    """The set's drop when it is still to come and has a day or a month (a reminder can be asked for), else
    None. Two queries."""
    today = today or timezone.localdate()
    loaded = drop_queryset(today).filter(pk=product_set.pk).first()
    if loaded is None:
        return None
    drop = build(loaded, today)
    return drop if drop.is_upcoming(today) and not drop.undated else None
