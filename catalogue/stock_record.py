"""
The daily stock record (catalogue.DailyStock): what UK shops had of each product, one row a product a day.

The hourly tidy samples it (sample): for every active product a UK shop lists now, how many shops have it in stock and
on pre-order, and the cheapest confirmed delivered price in stock. A day keeps its busiest sample's shop counts and its
lowest price, so a day counts as in stock when any hourly sample found it in stock. The cheapest price before
delivery is kept beside it (from 21 Dec 2026), at any UK shop whether or not its charge is known. Marketplaces (eBay, Amazon) are
left out, as the restocks leave them out (pricing.MARKETPLACES): their stock is many sellers, not one shop.

Begun 14 Dec 2026 for the UK Sealed Fair-Price Index (catalogue/price_index.py). The owner's growth brief that day
asked whether "the crawl history is retained with timestamps": the daily lowest price (DailyLowestPrice) is kept for
good, but it is the day's lowest price in stock or on pre-order, marketplaces included, and says nothing of stock, so
a month's "in stock at or below RRP" and "sold out at every shop" can only be worked out from here, from this day on.
"""

from django.db.models import Count, F, Min, Q
from django.utils import timezone

from .models import DailyStock, Listing
from .pricing import MARKETPLACES

IN_STOCK, PREORDER = Listing.Availability.IN_STOCK, Listing.Availability.PREORDER


BATCH = 200


def now_by_product():
    """{product id: (shops in stock, shops on pre-order, cheapest confirmed delivered price in stock or None, cheapest
    price in stock before delivery or None)} for every active product a UK shop lists now. One query."""
    rows = (Listing.objects.current().filter(product__is_active=True).exclude(sanity=Listing.Sanity.EXCLUDED)
            .exclude(retailer__source_type__in=MARKETPLACES).order_by().values("product_id")
            .annotate(stocked=Count("retailer", filter=Q(availability=IN_STOCK), distinct=True),
                      preorder=Count("retailer", filter=Q(availability=PREORDER), distinct=True),
                      cheapest=Min("delivered_price", filter=Q(availability=IN_STOCK, delivery_known=True,
                                                               sanity__in=Listing.COUNTED)),
                      item=Min("price", filter=Q(availability=IN_STOCK, sanity__in=Listing.COUNTED))))
    return {row["product_id"]: (row["stocked"], row["preorder"], row["cheapest"], row["item"]) for row in rows}


def sample(today=None, found=None):
    """Add this hour's sample to today's rows: the most shops in stock and on pre-order seen today, and the lowest price.
    Returns (rows made, rows changed). Two queries, and a few hundred products to a write."""
    today = today or timezone.localdate()
    found = now_by_product() if found is None else found
    kept = {row.product_id: row for row in DailyStock.objects.filter(date=today)}
    made, changed, seen = [], [], []
    for product_id, (stocked, preorder, cheapest, item) in found.items():
        row = kept.get(product_id)
        if row is None:
            made.append(DailyStock(product_id=product_id, date=today, in_stock_shops=stocked, preorder_shops=preorder,
                                   cheapest=cheapest, cheapest_item=item, samples=1))
            continue
        seen.append(row.pk)
        before = (row.in_stock_shops, row.preorder_shops, row.cheapest, row.cheapest_item)
        row.in_stock_shops = max(row.in_stock_shops, stocked)
        row.preorder_shops = max(row.preorder_shops, preorder)
        if cheapest is not None and (row.cheapest is None or cheapest < row.cheapest):
            row.cheapest = cheapest
        if item is not None and (row.cheapest_item is None or item < row.cheapest_item):
            row.cheapest_item = item
        if before != (row.in_stock_shops, row.preorder_shops, row.cheapest, row.cheapest_item):
            changed.append(row)
    # A few rows at a time, each batch its own write: every row in one, which took all of them, had the shop reads and
    # the website told "database is locked" each hour (the owner's log, 23 Dec 2026).
    for start in range(0, len(made), BATCH):
        DailyStock.objects.bulk_create(made[start:start + BATCH], ignore_conflicts=True)
    for start in range(0, len(seen), BATCH):
        DailyStock.objects.filter(pk__in=seen[start:start + BATCH]).update(samples=F("samples") + 1)
    for start in range(0, len(changed), BATCH):
        DailyStock.objects.bulk_update(changed[start:start + BATCH],
                                       ["in_stock_shops", "preorder_shops", "cheapest", "cheapest_item"])
    return len(made), len(seen)


def started():
    """The first day of the record, or None before the first sample."""
    return DailyStock.objects.order_by("date").values_list("date", flat=True).first()
