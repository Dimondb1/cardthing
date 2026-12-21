"""
The UK Sealed Fair-Price Index: each month, whether a fixed basket of popular sealed products could be bought from UK
shops at a fair price. The owner's growth brief, 14 Dec 2026: "Frame it around fairness, not just price movement ...
nobody publishes whether UK sealed product is actually available at a fair price", with "one archived page per month
... so old reports keep their links", a CSV of the figures and a methodology; the owner chose UK shops only, leaving
marketplaces out.

Every figure is worked out from what the site already records, never typed in:

- The basket (catalogue.IndexProduct) is chosen once by a written rule (basket_by_rule): English booster boxes, Elite
  Trainer Boxes, bundles and booster packs with an RRP, in stock at a UK shop and listed by at least LEAST_SHOPS of
  them, the most listed first, up to EACH_GAME a game, and only for a game with GAME_LEAST of them. It is then kept
  fixed; the owner adds or takes out a product in Admin, each change dated (joined, left).
- Stock and prices come from the daily stock record (catalogue.DailyStock, catalogue/stock_record.py): UK shops only,
  sampled each hour. A product's price for the month is the median of its daily cheapest in-stock delivered prices.
- The index is the median, across the basket, of each product's price as a share of its RRP (Product.rrp_now). The
  fair share is the share of product-days in stock at a UK shop at or below RRP. A product with no day in stock has
  no price that month and is left out of the index, never given one.
- The back series (back_series; the owner, 14 Dec 2026: "we've been tracking prices for more than a month now. Why
  are you only saying 1 month?"): the daily lowest price (DailyLowestPrice), kept since tracking began, gives the
  index's price figure for every month before the stock record, for the same basket, shown apart from the index and
  labelled plainly, as it counts eBay and pre-orders and has no stock figures (never Amazon: models.AMAZON). A product needs BACK_LEAST_DAYS
  days of prices in a month to count in it.
- Rises and falls compare each product's price with the last published month's. Sell-outs are spells of whole days
  when no UK shop had it in stock; restocks are the shops' own (catalogue.Restock), which leave marketplaces out too.

- Beside the index, never in it, is the same sum before delivery (price_only): postage is in a delivered price and not
  in an RRP, so it lifts a pack's share of RRP far more than a box's. It counts from the day the record began to keep
  it, for a product with ITEM_LEAST_DAYS of such days.
- Each product's row says where its RRP comes from (rrp_from): the owner, how many UK shops agree, the publisher's own
  site or a shop's page.

METHODS says what each version of the sums is. A change to them is a new version, never a silent one, and a month kept
as published keeps the version it was worked out with (facts["method"]). The Geek Native brief, 21 Dec 2026: "Do not
silently change historical calculations. Any methodological changes must be documented and versioned."

A month is public while it runs, as "so far" (publish_so_far; the owner, 14 Dec 2026: "a December-so-far report
published now, clearly dated, would be far more useful" than waiting for 1 January, Christmas being peak buying and
press interest): worked out again each morning and dated, with a citation that carries its date. Once the month is
over it is worked out a last time and kept as it was (publish, catalogue.FairPriceReport.facts), so a quoted figure
never changes when a wrong match is put right later. Cron runs ``fair_price_index`` each morning: it chooses the basket
when there is none, keeps the month just ended, then brings the month so far up to date. Staff can see a month with no
report yet as a draft.
"""

from collections import Counter
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from statistics import median

from django.db.models import Count, Q
from django.utils import timezone

from . import languages
from .models import DailyLowestPrice, DailyStock, FairPriceReport, IndexProduct, Listing, Product, Restock, Retailer
from .pricing import MARKETPLACES

KINDS = (Product.Type.BOOSTER_BOX, Product.Type.ELITE_TRAINER_BOX, Product.Type.BUNDLE, Product.Type.BOOSTER_PACK)
# "Cheapest now" in each report: these kinds, among the basket.
CHEAPEST_KINDS = (Product.Type.ELITE_TRAINER_BOX, Product.Type.BOOSTER_BOX, Product.Type.BOOSTER_PACK)
LEAST_SHOPS = 3       # UK shops that must list a product for the rule to choose it
EACH_GAME = 10        # products the rule chooses at most for a game
GAME_LEAST = 4        # and a game joins the basket only with this many
GAME_SHOWN = 3        # a game is shown on its own with at least this many products priced in the month
MOVES = 5             # rises and falls shown each
BACK_LEAST_DAYS = 7   # days of prices a product needs in a month to count in the back series
ITEM_LEAST_DAYS = 7   # days with a price before delivery a product needs to count in the figure without postage
# The versions of the sums, oldest first, each with the day it was written: described at reports.method.<number>.
# 1: the index, the fair share and the stock share. 2: the same three, worked out as before, with the price before
# delivery and the source of each RRP beside them.
METHODS = ((1, date(2026, 12, 14)), (2, date(2026, 12, 21)))
METHOD = METHODS[-1][0]
CENT = Decimal("0.01")
TENTH = Decimal("0.1")


def money(value):
    return None if value is None else str(Decimal(value).quantize(CENT, ROUND_HALF_UP))


def share(part, whole):
    """``part`` of ``whole`` as a percentage to one decimal place, as text, or None with nothing to share."""
    if not whole:
        return None
    return str((Decimal(part) * 100 / Decimal(whole)).quantize(TENTH, ROUND_HALF_UP))


def month_of(day):
    return day.replace(day=1)


def month_end(month):
    return (month.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def previous_month(month):
    return month_of(month - timedelta(days=1))


def shops_now():
    """The UK shops compared now: shown on the site, not a marketplace, with a current listing. One query."""
    return (Retailer.objects.filter(is_active=True).exclude(source_type__in=MARKETPLACES)
            .filter(pk__in=Listing.objects.current().values("retailer_id")).count())


# The basket --------------------------------------------------------------------------------------------------------

def basket_by_rule():
    """The products the written rule chooses (see the module's notes), per game, most listed first. Two queries."""
    from .stock_record import now_by_product

    stock = now_by_product()
    listed = (Listing.objects.current().exclude(sanity=Listing.Sanity.EXCLUDED)
              .exclude(retailer__source_type__in=MARKETPLACES).order_by().values("product_id")
              .annotate(shops=Count("retailer", distinct=True)).filter(shops__gte=LEAST_SHOPS))
    shops = {row["product_id"]: row["shops"] for row in listed}
    candidates = (Product.objects.active().filter(pk__in=list(shops), product_type__in=KINDS,
                                                  language=languages.ENGLISH, game__is_active=True)
                  .select_related("game"))
    by_game = {}
    for product in candidates:
        if product.rrp_now is None or not stock.get(product.pk, (0, 0, None))[0]:
            continue
        by_game.setdefault(product.game_id, []).append(product)
    chosen = []
    for products in by_game.values():
        products.sort(key=lambda product: (-shops[product.pk], product.name))
        if len(products) >= GAME_LEAST:
            chosen += products[:EACH_GAME]
    return chosen


def choose_basket(today=None):
    """Fill an empty basket by the rule. Returns the products chosen, or [] when there is a basket already."""
    if IndexProduct.objects.exists():
        return []
    today = today or timezone.localdate()
    chosen = basket_by_rule()
    IndexProduct.objects.bulk_create([IndexProduct(product=product, joined=today, by_rule=True) for product in chosen],
                                     ignore_conflicts=True)
    return chosen


def basket_for(start, end):
    """The basket's products in the month from ``start`` to ``end``: joined by its end and not left before its start."""
    entries = (IndexProduct.objects.filter(joined__lte=end).filter(Q(left__isnull=True) | Q(left__gt=start))
               .select_related("product__game", "product__product_set"))
    return [entry.product for entry in entries if entry.product.is_active]


# A month's figures -------------------------------------------------------------------------------------------------

def spells(rows):
    """Spells of whole days with no UK shop in stock, after a day in stock, in date order: [(days, came back)]."""
    found, run, seen_stock = [], 0, False
    for row in rows:
        if row.in_stock_shops:
            if run and seen_stock:
                found.append((run, True))
            run, seen_stock = 0, True
        elif seen_stock:
            run += 1
    if run and seen_stock:
        found.append((run, False))
    return found


def rrp_from(product):
    """Where a product's RRP comes from, for its row: {"rrp_from": "owner", "shops", "publisher" or "shop",
    "rrp_shops": how many agree, "rrp_note": the source's name or the owner's own note, "rrp_url"}."""
    from urllib.parse import urlsplit

    from .set_judge import DOMAINS

    where = product.rrp_from
    if where is None:
        return {"rrp_from": "", "rrp_shops": None, "rrp_note": "", "rrp_url": ""}
    kind, said = where
    if kind == "owner":
        return {"rrp_from": "owner", "rrp_shops": None, "rrp_note": product.rrp_note, "rrp_url": ""}
    if kind == "shops":
        return {"rrp_from": "shops", "rrp_shops": said, "rrp_note": "", "rrp_url": ""}
    host = (urlsplit(product.found_rrp_url).hostname or "").lower()
    publishers = {name for official, _others in DOMAINS.values() for name in official}
    own = any(host == name or host.endswith("." + name) for name in publishers)
    return {"rrp_from": "publisher" if own else "shop", "rrp_shops": None, "rrp_note": said, "rrp_url": product.found_rrp_url}


def product_figures(product, rows, restocks):
    """One product's month: its days recorded and in stock, its median cheapest in-stock price and its share of RRP,
    its days in stock at or below RRP, lowest and highest, its sell-out spells and restocks."""
    rrp = product.rrp_now[0] if product.rrp_now else None
    prices = sorted(row.cheapest for row in rows if row.in_stock_shops and row.cheapest is not None)
    typical = Decimal(median(prices)).quantize(CENT, ROUND_HALF_UP) if prices else None
    fair = sum(1 for row in rows if row.in_stock_shops and row.cheapest is not None and rrp and row.cheapest <= rrp)
    gone = spells(rows)
    items = [row.cheapest_item for row in rows if row.in_stock_shops and row.cheapest_item is not None]
    item = Decimal(median(items)).quantize(CENT, ROUND_HALF_UP) if len(items) >= ITEM_LEAST_DAYS else None
    return {
        "pk": product.pk, "name": product.name, "url": product.get_absolute_url(), "game": product.game.display_short,
        "game_slug": product.game.slug, "kind": product.product_type, "kind_name": product.type_name,
        "set": product.product_set.name if product.product_set else "",
        "rrp": money(rrp), "days": len(rows), "in_stock_days": sum(1 for row in rows if row.in_stock_shops),
        "fair_days": fair, "typical": money(typical), "low": money(prices[0]) if prices else None,
        "high": money(prices[-1]) if prices else None,
        "of_rrp": share(typical, rrp) if typical is not None and rrp else None,
        "sold_out_spells": len(gone), "sold_out_days": sum(days for days, _back in gone),
        "came_back": sum(1 for _days, back in gone if back), "back_after": [days for days, back in gone if back],
        "restocks": restocks, "item_days": len(items), "item_typical": money(item),
        "item_of_rrp": share(item, rrp) if item is not None and rrp else None, **rrp_from(product),
    }


def price_only(rows, by_product):
    """The index's sum on prices before delivery: {"index", "priced", "from": the first day such prices were kept}. Its
    own figure beside the index, never part of it."""
    shares = [Decimal(row["item_of_rrp"]) for row in rows if row["item_of_rrp"] is not None]
    dates = [day.date for found in by_product.values() for day in found if day.cheapest_item is not None]
    return {"index": str(Decimal(median(shares)).quantize(TENTH, ROUND_HALF_UP)) if shares else None,
            "priced": len(shares), "from": min(dates).isoformat() if dates else None}


def basket_changes():
    """What has changed in the basket since it was chosen: {"chosen": the day, "first": how many products, "changes":
    [{"date", "name", "what": "joined" or "left", "why"}], newest first}, or None before there is one. One query."""
    entries = list(IndexProduct.objects.select_related("product"))
    if not entries:
        return None
    chosen = min(entry.joined for entry in entries)
    changes = [{"date": entry.joined, "name": entry.product.name, "what": "joined", "why": entry.why if not entry.left else ""}
               for entry in entries if entry.joined > chosen]
    changes += [{"date": entry.left, "name": entry.product.name, "what": "left", "why": entry.why}
                for entry in entries if entry.left]
    changes.sort(key=lambda change: (change["date"], change["name"]), reverse=True)
    return {"chosen": chosen, "first": sum(1 for entry in entries if entry.joined == chosen), "changes": changes}


def headline(rows):
    """The basket's figures from its products' rows: the index (median share of RRP), the fair share (product-days in
    stock at or below RRP), the stock share, and how many products and how many priced."""
    priced = [Decimal(row["of_rrp"]) for row in rows if row["of_rrp"] is not None]
    days = sum(row["days"] for row in rows)
    return {
        "index": str(Decimal(median(priced)).quantize(TENTH, ROUND_HALF_UP)) if priced else None,
        "fair": share(sum(row["fair_days"] for row in rows), days),
        "stock": share(sum(row["in_stock_days"] for row in rows), days),
        "products": len(rows), "priced": len(priced),
    }


def points(now, before):
    """The change between two percentages, in percentage points to one place, as text, or None."""
    if now is None or before is None:
        return None
    return str((Decimal(now) - Decimal(before)).quantize(TENTH, ROUND_HALF_UP))


def back_series(products, last):
    """The basket's price figure for every month of the daily lowest price record up to ``last``: {"started" (the
    record's first day for the basket), "months": [{"month", "index", "priced"}], "rows": one a product a month}. Each
    product's price for a month is the median of its daily lowest prices, if it has BACK_LEAST_DAYS of them, as a share
    of its RRP; the month's figure is the median across the basket. One query."""
    rrps = {product.pk: product.rrp_now[0] for product in products if product.rrp_now}
    by_month = {}
    first = None
    for product_id, day, price in (DailyLowestPrice.objects.filter(product_id__in=list(rrps), date__lte=last)
                                   .order_by("date").values_list("product_id", "date", "price")):
        first = first or day
        by_month.setdefault(month_of(day), {}).setdefault(product_id, []).append(price)
    known = {product.pk: product for product in products}
    months, rows = [], []
    for month in sorted(by_month):
        shares = []
        for product_id, prices in sorted(by_month[month].items()):
            if len(prices) < BACK_LEAST_DAYS:
                continue
            typical = Decimal(median(prices)).quantize(CENT, ROUND_HALF_UP)
            of_rrp = share(typical, rrps[product_id])
            shares.append(Decimal(of_rrp))
            product = known[product_id]
            rows.append({"month": f"{month:%Y-%m}", "pk": product_id, "name": product.name,
                         "game": product.game.display_short, "kind_name": product.type_name,
                         "rrp": money(rrps[product_id]), "days": len(prices), "typical": money(typical),
                         "of_rrp": of_rrp, "url": product.get_absolute_url()})
        if shares:
            months.append({"month": month.isoformat(), "index": str(Decimal(median(shares)).quantize(TENTH, ROUND_HALF_UP)),
                           "priced": len(shares)})
    return {"started": first.isoformat() if first else None, "months": months, "rows": rows}


def gather(month, now=None):
    """The month's figures as a report keeps them (FairPriceReport.facts): to today while the month is running. A
    handful of queries."""
    from .stock_record import now_by_product, started

    now = now or timezone.now()
    today = timezone.localdate(now)
    start, end = month_of(month), month_end(month)
    last = min(end, today)
    products = basket_for(start, last)
    pks = [product.pk for product in products]
    by_product = {}
    for row in DailyStock.objects.filter(product_id__in=pks, date__gte=start, date__lte=last).order_by("date"):
        by_product.setdefault(row.product_id, []).append(row)
    restocked = dict(Restock.objects.filter(product_id__in=pks, at__date__gte=start, at__date__lte=last).order_by()
                     .values("product_id").annotate(n=Count("pk")).values_list("product_id", "n"))
    gaps = [(at - since).total_seconds() / 86400 for at, since in
            Restock.objects.filter(product_id__in=pks, at__date__gte=start, at__date__lte=last, out_since__isnull=False)
            .values_list("at", "out_since")]
    rows = [product_figures(product, by_product.get(product.pk, []), restocked.get(product.pk, 0))
            for product in products]
    rows.sort(key=lambda row: (row["game"], row["name"]))
    recorded = [row for row in rows if row["days"]]
    dates = sorted({day.date for found in by_product.values() for day in found})

    games = []
    for slug in sorted({row["game_slug"] for row in recorded}):
        mine = [row for row in recorded if row["game_slug"] == slug]
        figures = headline(mine)
        if figures["priced"] >= GAME_SHOWN:
            games.append({"slug": slug, "name": mine[0]["game"], **figures})
    games.sort(key=lambda game: (-game["products"], game["name"]))

    before = FairPriceReport.objects.filter(month=previous_month(start)).first()
    top = headline(recorded)
    moves = []
    if before is not None:
        was = {row["pk"]: row for row in before.facts.get("rows", [])}
        for row in recorded:
            old = was.get(row["pk"], {}).get("typical")
            if row["typical"] is not None and old:
                change = share(Decimal(row["typical"]) - Decimal(old), Decimal(old))
                moves.append({"pk": row["pk"], "name": row["name"], "url": row["url"], "game": row["game"],
                              "was": old, "now": row["typical"], "change": change})
    rises = sorted((move for move in moves if Decimal(move["change"]) > 0), key=lambda move: -Decimal(move["change"]))
    falls = sorted((move for move in moves if Decimal(move["change"]) < 0), key=lambda move: Decimal(move["change"]))

    back_after = [days for row in recorded for days in row["back_after"]]
    stock_now = now_by_product()
    cheapest = []
    for kind in CHEAPEST_KINDS:
        found = [(stock_now[product.pk][2], product) for product in products
                 if product.product_type == kind and stock_now.get(product.pk, (0, 0, None))[2] is not None]
        if found:
            price, product = min(found, key=lambda pair: (pair[0], pair[1].name))
            rrp = product.rrp_now[0] if product.rrp_now else None
            cheapest.append({"kind": kind, "kind_name": product.type_name, "pk": product.pk, "name": product.name,
                             "url": product.get_absolute_url(), "price": money(price), "rrp": money(rrp),
                             "of_rrp": share(price, rrp) if rrp else None})
    begun = started()
    return {
        "month": start.isoformat(), "method": METHOD, "from": dates[0].isoformat() if dates else None,
        "to": dates[-1].isoformat() if dates else None, "days": len(dates), "checked": now.isoformat(),
        "complete": today > end, "stock_from": begun.isoformat() if begun else None,
        "shops": shops_now(), "rule": {"least_shops": LEAST_SHOPS, "each_game": EACH_GAME, "game_least": GAME_LEAST},
        "headline": top, "games": games, "price_only": price_only(recorded, by_product),
        "rrps": dict(Counter(row["rrp_from"] for row in rows if row["rrp_from"])),
        "before": ({"month": before.month.isoformat(), "index": before.facts.get("headline", {}).get("index"),
                    "fair": before.facts.get("headline", {}).get("fair")} if before is not None else None),
        "change": ({name: points(top[name], before.facts.get("headline", {}).get(name))
                    for name in ("index", "fair", "stock")} if before is not None else None),
        "rises": rises[:MOVES], "falls": falls[:MOVES],
        "sold_out": {"products": sum(1 for row in recorded if row["sold_out_spells"]),
                     "came_back": sum(1 for row in recorded if row["came_back"]),
                     "days_back": str(Decimal(median(back_after)).quantize(TENTH, ROUND_HALF_UP)) if back_after else None},
        "restocks": {"count": sum(row["restocks"] for row in recorded),
                     "days_gone": str(Decimal(median(gaps)).quantize(TENTH, ROUND_HALF_UP)) if gaps else None},
        "cheapest": cheapest,
        "rows": rows,
        "back": back_series(products, last),
    }


def publish(month, now=None):
    """Keep ``month`` once it is over: (report, made). Its report so far is worked out a last time and kept from then;
    a month kept already never changes. None when the month is not over or has no basket."""
    now = now or timezone.now()
    start = month_of(month)
    if timezone.localdate(now) <= month_end(start):
        return None, False
    found = FairPriceReport.objects.filter(month=start).first()
    if found is not None and not found.so_far:
        return found, False
    facts = gather(start, now)
    if not facts["rows"]:
        return found, False
    if found is None:
        found = FairPriceReport.objects.create(month=start, published_at=now, facts=facts)
    else:
        found.published_at, found.facts = now, facts
        found.save(update_fields=["published_at", "facts"])
    remember()
    return found, True


def publish_so_far(now=None):
    """Publish this month so far, or bring it up to date: (report, made, the first time). None before the basket has
    a day of stock in the month. The morning command calls it after publish, so the month before is kept first and
    this month's changes are against it."""
    now = now or timezone.now()
    start = month_of(timezone.localdate(now))
    found = FairPriceReport.objects.filter(month=start).first()
    if found is not None and not found.so_far:
        return found, False
    facts = gather(start, now)
    if not facts["rows"] or not facts["from"]:
        return found, False
    if found is None:
        found = FairPriceReport.objects.create(month=start, published_at=now, facts=facts)
        made = True
    else:
        found.facts = facts
        found.save(update_fields=["facts"])
        made = False
    remember()
    return found, made


# What the pages read -------------------------------------------------------------------------------------------------

LIVE_KEY = "fair-price-index:live"


def live():
    """Whether a report is published, for the footer's link: from the cache alone, so no page gains a query. Kept by
    remember, which publishing, the morning command (also run by an update, after the cache is emptied) and the
    hourly tidy call."""
    from django.core.cache import cache

    return bool(cache.get(LIVE_KEY))


def remember():
    """Look whether a report is published (one query) and keep the answer in the cache for live."""
    from django.core.cache import cache

    found = FairPriceReport.objects.exists()
    cache.set(LIVE_KEY, found, None)
    return found


def month_from(text):
    """The first of the month a "YYYY-MM" address names, or None."""
    try:
        year, month = text.split("-")
        if len(year) != 4 or len(month) != 2:
            return None
        return date(int(year), int(month), 1)
    except ValueError:
        return None


CSV_COLUMNS = ("month", "game", "product", "kind", "set", "rrp_gbp", "days_recorded", "days_in_stock",
               "days_in_stock_at_or_below_rrp", "median_cheapest_in_stock_gbp", "percent_of_rrp", "lowest_gbp",
               "highest_gbp", "days_sold_out_everywhere", "restocks_at_uk_shops", "url",
               # From method version 2, after the columns that were there, so a sheet made on them still lines up.
               "rrp_from", "uk_shops_giving_that_rrp", "rrp_source", "days_with_a_price_before_delivery",
               "median_cheapest_in_stock_before_delivery_gbp", "percent_of_rrp_before_delivery")
RRP_WORDS = {"owner": "entered by RipRaptor", "shops": "UK shops agree", "publisher": "the publisher's site",
             "shop": "one UK shop's page", "": ""}


BACK_COLUMNS = ("month", "game", "product", "kind", "rrp_gbp", "days_priced", "median_cheapest_delivered_gbp",
                "percent_of_rrp", "url")


# The index itself, one row a month (index_rows): the figures a citation quotes, apart from the products behind them.
INDEX_COLUMNS = ("month", "month_complete", "figures_from", "figures_to", "worked_out",
                 "cheapest_delivered_price_percent_of_rrp", "days_in_stock_at_or_below_rrp_percent",
                 "days_in_stock_at_a_uk_shop_percent", "products_in_basket", "products_priced", "uk_shops", "url",
                 "method_version", "price_before_delivery_percent_of_rrp", "products_priced_before_delivery",
                 "prices_before_delivery_from")


def index_rows(reports, site):
    """The rows of the index's CSV, one a published month, oldest first, after INDEX_COLUMNS."""
    for report in sorted(reports, key=lambda report: report.month):
        facts = report.facts
        top = facts.get("headline", {})
        yield (facts["month"][:7], "no" if report.so_far else "yes", facts.get("from") or "", facts.get("to") or "",
               (facts.get("checked") or "")[:16].replace("T", " "), top.get("index") or "", top.get("fair") or "",
               top.get("stock") or "", top.get("products", 0), top.get("priced", 0), facts.get("shops", 0),
               site + report.get_absolute_url(), facts.get("method", 1), (facts.get("price_only") or {}).get("index") or "",
               (facts.get("price_only") or {}).get("priced") or "", (facts.get("price_only") or {}).get("from") or "")


def back_rows(facts, site):
    """The rows of the back series' CSV (the price record, UK shops, eBay and pre-orders), one a product a month, after BACK_COLUMNS."""
    for row in (facts.get("back") or {}).get("rows", []):
        yield (row["month"], row["game"], row["name"], row["kind_name"], row["rrp"] or "", row["days"],
               row["typical"], row["of_rrp"], site + row["url"])


def csv_rows(facts, site):
    """The rows of the month's CSV, one a product, after CSV_COLUMNS."""
    month = facts["month"][:7]
    for row in facts.get("rows", []):
        yield (month, row["game"], row["name"], row["kind_name"], row["set"], row["rrp"] or "", row["days"],
               row["in_stock_days"], row["fair_days"], row["typical"] or "", row["of_rrp"] or "", row["low"] or "",
               row["high"] or "", row["sold_out_days"], row["restocks"], site + row["url"],
               RRP_WORDS.get(row.get("rrp_from", ""), ""), row.get("rrp_shops") or "", row.get("rrp_note") or "",
               row.get("item_days", ""), row.get("item_typical") or "", row.get("item_of_rrp") or "")
