"""
Is today's price a fair one? A verdict from RipRaptor's own record of each product's cheapest delivered price,
one row a day (DailyLowestPrice), which the site keeps whatever happens to any source it reads.

Today's cheapest delivered price is set against the days before today, back up to WINDOW_DAYS:

    5  lowest   Lowest yet          at least GOOD under their average, and at or below the lowest of those days
    4  good     Good price          at least GOOD under their average, or within NEAR_LOW of the lowest of those
                                    days and at least half GOOD under their average
    3  fair     Fair price          within GOOD of it
    2  above    Above average       up to HIGH over it
    1  high     High price          more than HIGH over it

A price that has never moved is its own lowest every day: that is a fair price, never "Lowest yet".

Close to the lowest is a good price too, when it is also clearly under the average (the owner, 12 Nov 2026, on a
box at £36.99 against a lowest of £36.94 and an average of £38.86, called fair for being 4.8% under it, not 5%:
"This is only 5p more expensive ... it's pretty good still. Can we look at the rules and make it fairer").
"Lowest yet" still means at or below the lowest, never near it.

Our own record counts only with MIN_SHOPS UK shops listing the product: one shop's prices measured against its
own past say nothing about the market, so a lone £1,199.99 listing is never called a good price by it. eBay and
Amazon are searches, not shops, so they never count towards it. It also needs MIN_DAYS days of prices before
today. A doubtful cheapest price (catalogue/sanity.py) gets no verdict: it may not be this product.

The market: when Claude matched the product to Cardmarket's surely, or the owner confirmed it
(catalogue/cardmarket_match.py), Cardmarket's trend price for it in the last MARKET_FRESH_DAYS, in pounds at
the day's ECB rate, is a second reference, and the price is banded against it too (market_band): at most
MARKET_GOOD of it is good, up to MARKET_FAIR fair, up to MARKET_ABOVE above, more is high. Cardmarket's prices
are before post to the UK and import costs, so a UK price with delivery at or under them is good, and a fair UK
price may sit a little over them. The market never makes a price "Lowest yet" by itself (that is our own record's
word). With both references the verdict is the lower band of the two, so neither can make a dear price look good,
except that the market's good agrees with our record's lowest yet, which then stands (the owner, 31 Oct 2026, on
a mini tin at the lowest we had recorded, 21% under its average, called fair for being 4p over 95% of Cardmarket's
price: "why is this one fair price as it looks like it's at its lowest").

The RRP (Product.rrp_now): the owner's, typed in Admin, or the one at least RRP_SHOPS UK shops give beside their
price (shop_rrps), or else the one Claude found on a cited page (rrp_finder). It is a ceiling, never a reason to praise a price: up to RRP_FAIR of it changes nothing (and
is a fair price when nothing else measures it), up to RRP_ABOVE of it is above, more is high, whatever the other
references say. The owner: "ensure that deals we share on Discord aren't massively overpriced, not just a
pointless discount". The RRP is set against the item price, never the delivered total: an RRP never includes
postage, and a £4.29 pack with £2.99 delivery read as 70% over its RRP and High price (the owner, 16 Nov 2026,
who set 25% and 50%).

A product gets no verdict without any reference, or without a delivered price now (a shop whose delivery
is unknown). Every game has it: Pokémon first, on trial, then all of them at the owner's request.

at_lowest lists the products whose cheapest delivered price now is the lowest of the last LOW_DAYS, for the
Deals page.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Avg, Count, DecimalField, ExpressionWrapper, F, FloatField, IntegerField, Min, OuterRef, Q, Subquery
from django.utils import timezone

from .models import CardmarketMatch, CardmarketPrice, DailyLowestPrice, ExchangeRate, Listing, Product
from .offers import MAX_REAL_PERCENT

WINDOW_DAYS = 365
MIN_DAYS = 14
MIN_SHOPS = 2
GOOD = Decimal("0.05")
NEAR_LOW = Decimal("0.02")   # band_for: within this of the lowest recorded is near it
HIGH = Decimal("0.15")
LOW_DAYS = 90       # at_lowest: the lowest of this many days back
MARKET_GOOD, MARKET_FAIR, MARKET_ABOVE = Decimal("1.00"), Decimal("1.15"), Decimal("1.35")
MARKET_FRESH_DAYS = 7
RRP_SHOPS = 2
RRP_FAIR, RRP_ABOVE = Decimal("1.25"), Decimal("1.50")
# A shop's RRP more than this many times its own price, or under its price divided by it, is not believed.
RRP_SPREAD = Decimal("2")
# Nor is one the shops agree on that is more than RRP_KIND_MOST times the dearest tenth of the RRPs of its kind of
# product in its game (rrp_ceilings), once RRP_KIND_REFS products of that kind have one: a "was" price shops put
# beside a dear price, not the RRP. The owner, 12 Dec 2026: the 30th Celebration Elite Trainer Box showed "RRP
# £149.99 from 4 UK shops", where a shop's sticker on the box said £49.99, the sellers asked £76 to £105 and four shops
# gave £149.99 as the price before theirs. Pokémon's Elite Trainer Boxes have RRPs of about £50 to £65, so above about
# £90 is not believed; an Ultra Premium Collection's £119.99 is within its own kind's.
RRP_KIND_MOST = Decimal("1.5")
RRP_KIND_REFS = 5
LOWEST, GOOD_PRICE, FAIR, ABOVE, HIGH_PRICE = 5, 4, 3, 2, 1
KEYS = {LOWEST: "lowest", GOOD_PRICE: "good", FAIR: "fair", ABOVE: "above", HIGH_PRICE: "high"}
SIGNAL_BARS = 4   # the Price check's signal bars: lit for the lowest yet, one fewer for each band dearer


@dataclass
class Market:
    gbp: Decimal              # Cardmarket's price for the same product, in pounds
    eur: Decimal
    date: date


@dataclass
class Verdict:
    band: int                 # 1 (high) to 5 (lowest we've seen)
    price: Decimal            # today's cheapest delivered price
    average: Decimal | None = None   # the average of the days before today (None without our own record)
    low: Decimal | None = None
    low_date: date | None = None
    days: int = 0             # days with a price before today
    since: date | None = None  # the first of them
    market: Market | None = None
    rrp: Decimal | None = None
    rrp_shops: int | None = None   # how many UK shops give the RRP; None when the owner set it
    rrp_source: str = ""           # the site Claude found the RRP on, when it is that one

    @property
    def key(self):
        return KEYS[self.band]

    @property
    def rrp_leeway(self):
        """How far over its RRP a price may be, as a whole percentage, before it is never called fair (RRP_FAIR)."""
        return int((RRP_FAIR - 1) * 100)

    @property
    def signal(self):
        """The Price check's four signal bars, shortest first, each lit or not: all four for the lowest yet, one
        fewer for each band dearer, none for a high price."""
        lit = self.band - HIGH_PRICE
        return [bar < lit for bar in range(SIGNAL_BARS)]


def band_for(price, average, low):
    if price <= average * (1 - GOOD):
        return LOWEST if price <= low else GOOD_PRICE
    # Near the lowest and clearly under the average: a good price, so a few pence over the best day is not
    # "Fair". The second test keeps a price that barely moves, always near its own lowest, at fair.
    if price <= low * (1 + NEAR_LOW) and price <= average * (1 - GOOD / 2):
        return GOOD_PRICE
    if price <= average * (1 + GOOD):
        return FAIR
    if price <= average * (1 + HIGH):
        return ABOVE
    return HIGH_PRICE


def market_reference(product, today=None):
    """Cardmarket's price for ``product`` in pounds (Market), when its match is used and Cardmarket priced it in
    the last MARKET_FRESH_DAYS, or None. Three queries at most."""
    from .cardmarket import in_pounds

    today = today or timezone.localdate()
    found = (CardmarketMatch.objects.filter(product=product, status__in=CardmarketMatch.USED, cardmarket__isnull=False)
             .values_list("cardmarket_id", flat=True).first())
    if found is None:
        return None
    row = (CardmarketPrice.objects.filter(product_id=found, date__gte=today - timedelta(days=MARKET_FRESH_DAYS))
           .order_by("-date").first())
    euros = (row.trend or row.avg) if row else None
    rate = ExchangeRate.latest() if euros else None
    if rate is None:
        return None
    return Market(gbp=in_pounds(euros, rate), eur=euros, date=row.date)


def market_band(price, market_gbp):
    """The band for ``price`` against Cardmarket's price in pounds. Never LOWEST: that is our own record's."""
    if price <= market_gbp * MARKET_GOOD:
        return GOOD_PRICE
    if price <= market_gbp * MARKET_FAIR:
        return FAIR
    if price <= market_gbp * MARKET_ABOVE:
        return ABOVE
    return HIGH_PRICE


def rrp_cap(item_price, rrp):
    """The band the RRP holds a price down to, or None when its item price (without delivery) is within RRP_FAIR of
    it."""
    if item_price <= rrp * RRP_FAIR:
        return None
    return ABOVE if item_price <= rrp * RRP_ABOVE else HIGH_PRICE


def settle(bands, price, rrp, item_price=None):
    """The verdict's band from the record's and the market's bands and the RRP, or None without any of them: the
    lowest of them, but a good price beside our record's lowest yet is the lowest yet, since only the record can say
    lowest and the market's best is good. The RRP is set against ``item_price``, the price without delivery (the
    delivered ``price`` when it is not known)."""
    if rrp:
        cap = rrp_cap(price if item_price is None else item_price, rrp)
        if cap is not None:
            bands = bands + [cap]
        elif not bands:
            bands = [FAIR]
    if not bands:
        return None
    band = min(bands)
    return LOWEST if band == GOOD_PRICE and LOWEST in bands else band


def shop_rrps(product_ids=None):
    """{product id: (RRP, how many UK shops give it)} for the products whose live UK shop listings agree on an
    RRP: at least RRP_SHOPS shops give the same one, to the pound, and more give it than any other. Each shop's
    must be within RRP_SPREAD of its own price. The figure is the one most of them give, the lowest on a tie.
    One query."""
    from .pricing import MARKETPLACES

    rows = (
        Listing.objects.live().exclude(sanity=Listing.Sanity.EXCLUDED).exclude(retailer__source_type__in=MARKETPLACES)
        .filter(list_price__isnull=False, list_price__lte=F("price") * RRP_SPREAD, list_price__gte=F("price") / RRP_SPREAD)
    )
    if product_ids is not None:
        rows = rows.filter(product_id__in=list(product_ids))
    given, kinds = {}, {}
    for product_id, retailer_id, rrp, game_id, kind in rows.order_by().values_list(
            "product_id", "retailer_id", "list_price", "product__game_id", "product__product_type"):
        given.setdefault(product_id, {})[retailer_id] = rrp
        kinds[product_id] = (game_id, kind)
    ceilings = rrp_ceilings({kinds[pk] for pk in given}) if given else {}
    found = {}
    for product_id, by_shop in given.items():
        groups = {}
        for rrp in by_shop.values():
            groups.setdefault(rrp.quantize(Decimal("1")), []).append(rrp)
        ranked = sorted(groups.values(), key=len, reverse=True)
        best = ranked[0]
        if len(best) < RRP_SHOPS or (len(ranked) > 1 and len(ranked[1]) == len(best)):
            continue
        figure = min(set(best), key=lambda value: (-best.count(value), value))
        ceiling = ceilings.get(kinds[product_id])
        if ceiling is not None and figure > ceiling:
            continue   # far above what its kind's RRPs are: a "was" price (RRP_KIND_MOST)
        found[product_id] = (figure, len(best))
    return found


def rrp_ceilings(kinds):
    """{(game id, product type): the highest shop RRP believed for that kind of product in that game} for ``kinds``,
    those (game id, type) pairs: RRP_KIND_MOST times the dearest tenth of the RRPs the owner set or Claude found for
    products of the kind, or, with fewer than RRP_KIND_REFS of those, with the shops' agreed RRPs as last kept added.
    A kind with fewer still has no ceiling. One query."""
    games = {game_id for game_id, _kind in kinds}
    types = {kind for _game_id, kind in kinds}
    trusted, shops = {}, {}
    for game_id, kind, owner, found, shop in (
            Product.objects.active().filter(game_id__in=games, product_type__in=types).order_by()
            .values_list("game_id", "product_type", "rrp", "found_rrp", "shop_rrp")):
        if owner or found:
            trusted.setdefault((game_id, kind), []).append(owner or found)
        elif shop:
            shops.setdefault((game_id, kind), []).append(shop)
    ceilings = {}
    for key in kinds:
        values = trusted.get(key, [])
        if len(values) < RRP_KIND_REFS:
            values = values + shops.get(key, [])
        if len(values) < RRP_KIND_REFS:
            continue
        values = sorted(values)
        dear = values[min(len(values) - 1, int(len(values) * 0.9))]
        ceilings[key] = (dear * RRP_KIND_MOST).quantize(Decimal("0.01"))
    return ceilings


def verdict(product, price, today=None, shops=MIN_SHOPS, item_price=None):
    """The Verdict for ``product`` at ``price`` (its cheapest delivered price now), or None. ``shops`` is how
    many UK shops list it, in stock or not; ``item_price`` is that price without delivery, which the RRP is set
    against. Up to five queries."""
    if price is None:
        return None
    today = today or timezone.localdate()
    found = Verdict(band=HIGH_PRICE, price=price, market=market_reference(product, today))
    bands = []
    if shops >= MIN_SHOPS:
        rows = DailyLowestPrice.objects.filter(product=product, date__lt=today,
                                               date__gte=today - timedelta(days=WINDOW_DAYS))
        summary = rows.aggregate(days=Count("pk"), average=Avg("price"), low=Min("price"), since=Min("date"))
        if summary["days"] >= MIN_DAYS:
            pence = Decimal("0.01")
            found.average = Decimal(summary["average"]).quantize(pence)
            found.low = Decimal(summary["low"]).quantize(pence)
            # The latest day at the low, so "Lowest £x on <date>" names the most recent time it was that cheap.
            found.low_date = rows.filter(price=summary["low"]).order_by("-date").values_list("date", flat=True).first()
            found.days, found.since = summary["days"], summary["since"]
            bands.append(band_for(price, found.average, found.low))
    if found.market is not None:
        bands.append(market_band(price, found.market.gbp))
    rrp = product.rrp_now
    if rrp is not None:
        found.rrp, found.rrp_shops = rrp
        source = product.rrp_from
        found.rrp_source = source[1] if source and source[0] == "found" else ""
    band = settle(bands, price, found.rrp, item_price)
    if band is None:
        return None
    found.band = band
    return found


def verdicts(products, prices, today=None):
    """{product pk: Verdict} for several products at once, each as verdict() gives it alone: ``prices`` is {pk:
    (cheapest delivered price, that offer's price without delivery)}, and each product needs its RRP fields loaded.
    For a guide's price cards, which say why each has its rating. The day the price was lowest is not looked up
    (low_date stays None). Five queries at most, however many products."""
    from .cardmarket import in_pounds
    from .pricing import MARKETPLACES

    today = today or timezone.localdate()
    priced = [product for product in products if (prices.get(product.pk) or (None,))[0] is not None]
    ids = [product.pk for product in priced]
    if not ids:
        return {}
    shops = dict(
        Listing.objects.live().exclude(sanity=Listing.Sanity.EXCLUDED).exclude(retailer__source_type__in=MARKETPLACES)
        .filter(product_id__in=ids)
        .order_by().values("product_id").annotate(n=Count("retailer_id", distinct=True)).values_list("product_id", "n")
    )
    records = {
        row["product_id"]: row for row in
        DailyLowestPrice.objects.filter(product_id__in=ids, date__lt=today, date__gte=today - timedelta(days=WINDOW_DAYS))
        .order_by().values("product_id")
        .annotate(days=Count("pk"), average=Avg("price"), low=Min("price"), since=Min("date"))
    }
    matched = dict(CardmarketMatch.objects.filter(product_id__in=ids, status__in=CardmarketMatch.USED,
                                                  cardmarket__isnull=False).values_list("product_id", "cardmarket_id"))
    latest = {}
    if matched:
        for row in (CardmarketPrice.objects.filter(product_id__in=set(matched.values()),
                                                   date__gte=today - timedelta(days=MARKET_FRESH_DAYS))
                    .order_by("product_id", "-date")):
            latest.setdefault(row.product_id, row)
    rate = ExchangeRate.latest() if latest else None
    pence = Decimal("0.01")
    found = {}
    for product in priced:
        price, item_price = prices[product.pk]
        made = Verdict(band=HIGH_PRICE, price=price)
        bands = []
        record = records.get(product.pk)
        if shops.get(product.pk, 0) >= MIN_SHOPS and record and record["days"] >= MIN_DAYS:
            made.average = Decimal(record["average"]).quantize(pence)
            made.low = Decimal(record["low"]).quantize(pence)
            made.days, made.since = record["days"], record["since"]
            bands.append(band_for(price, made.average, made.low))
        row = latest.get(matched.get(product.pk))
        euros = (row.trend or row.avg) if row else None
        if euros and rate is not None:
            made.market = Market(gbp=in_pounds(euros, rate), eur=euros, date=row.date)
            bands.append(market_band(price, made.market.gbp))
        rrp = product.rrp_now
        if rrp is not None:
            made.rrp, made.rrp_shops = rrp
            source = product.rrp_from
            made.rrp_source = source[1] if source and source[0] == "found" else ""
        band = settle(bands, price, made.rrp, item_price)
        if band is None:
            continue
        made.band = band
        found[product.pk] = made
    return found


RECORD, MARKET, BOTH, RRP = "record", "market", "both", "rrp"


@dataclass
class Why:
    """Why a Verdict has its band, in the one comparison that settles it, for a line a shopper can read (the owner,
    30 Nov 2026, of a £39.98 bundle marked High price in a guide with nothing saying why: "Don't just bang a high
    price label on it ... annotate the price")."""
    basis: str          # RECORD (its usual price, our own record's average), MARKET (Cardmarket's) or RRP
    side: str           # "lowest", "under", "at" or "over"
    price: Decimal      # the price set against it: the delivered price, or for the RRP the price without delivery
    against: Decimal    # the usual price, the European market price or the RRP
    gap: Decimal        # how far ``price`` is from it, in pounds, never negative
    percent: int        # the same as a whole share of it


def why(verdict, item_price=None):
    """The Why of ``verdict``, or None for one with nothing to say it by. Our own record says it whenever the record
    gives the band the verdict has, as it is the plainest ("£2 under its usual price"); else the RRP when it is what
    holds the price down; else the market; else the RRP alone, when nothing else measures the price. ``item_price``
    is the price without delivery, as verdict() takes it."""
    price = verdict.price
    record = band_for(price, verdict.average, verdict.low) if verdict.average is not None else None
    market = market_band(price, verdict.market.gbp) if verdict.market is not None else None
    item = price if item_price is None else item_price
    cap = rrp_cap(item, verdict.rrp) if verdict.rrp else None
    band = verdict.band
    if record is not None and (band == LOWEST or record == band):
        basis, against, measured = RECORD, verdict.average, price
    elif cap is not None and cap == band:
        basis, against, measured = RRP, verdict.rrp, item
    elif market is not None and market == band:
        basis, against, measured = MARKET, verdict.market.gbp, price
    elif verdict.rrp and record is None and market is None:
        basis, against, measured = RRP, verdict.rrp, item
    else:
        return None
    gap = (measured - against).quantize(Decimal("0.01"))
    if band == LOWEST:
        side = "lowest"
    elif band == FAIR or not gap:
        side = "at"
    else:
        side = "over" if gap > 0 else "under"
    return Why(basis=basis, side=side, price=measured, against=against, gap=abs(gap),
               percent=int((abs(gap) / against * 100).quantize(Decimal("1"))) if against else 0)


@dataclass
class RRPLine:
    """The line under the cheapest price on a product page: the RRP, where it comes from (Product.rrp_from:
    "owner", "shops" with how many, "found" with the site's name), and how far ``price`` is under or over it."""
    rrp: Decimal
    kind: str
    source: object
    gap: Decimal | None = None   # how far under or over; None when not said
    side: str = ""               # "under", "over", "at", or "" when not said


def rrp_line(product, price):
    """The RRPLine for ``product`` at ``price``, the item price of the cheapest offer the page shows without its
    delivery (an RRP never includes postage: the owner, 16 Nov 2026, of "£4.69 over RRP" on a £4.29 pack at £5.99
    with £2.99 delivery), or None without an RRP. Under, at or over, whichever shop it is (the owner, 1 Dec 2026:
    "Show it for every shop")."""
    source = product.rrp_from
    if source is None:
        return None
    rrp = product.rrp_now[0]
    line = RRPLine(rrp=rrp, kind=source[0], source=source[1])
    if price is None:
        return line
    gap = (price - rrp).quantize(Decimal("0.01"))
    line.gap, line.side = abs(gap), "over" if gap > 0 else "under" if gap < 0 else "at"
    return line


def refresh_bands(today=None):
    """Store every active product's Price check band and what it rests on (Product.price_band, price_basis), as
    verdict() works it out, so lists can sort by it and show it with no query of their own, and the RRP UK shops
    give for it (Product.shop_rrp, shop_rrp_shops). A product whose verdict is gone has both emptied; the basis is
    the RRP's only when nothing else measures it. Eight queries (one of them for the item prices the RRP is set
    against) and one write for those that changed, however many products. Returns how many changed."""
    from .cardmarket import in_pounds

    today = today or timezone.localdate()
    from .pricing import MARKETPLACES

    # A product whose cheapest price is doubtful gets no band: it may not be this product.
    prices = {
        pk: price for pk, price, doubtful in
        Listing.objects.buyable().filter(delivery_known=True, product__is_active=True, product__game__is_active=True)
        .order_by().values("product_id")
        .annotate(price=Min("delivered_price"),
                  doubtful=Min("delivered_price", filter=Q(sanity=Listing.Sanity.DOUBTFUL)))
        .values_list("product_id", "price", "doubtful")
        if doubtful is None or doubtful > price
    }
    # The item price (without delivery) of each product's cheapest delivered offer, which the RRP is set against.
    items = {}
    for pk, delivered, item in (
        Listing.objects.buyable().filter(delivery_known=True, product_id__in=list(prices))
        .order_by("product_id", "delivered_price", "price").values_list("product_id", "delivered_price", "price")
    ):
        if delivered == prices[pk]:
            items.setdefault(pk, item)
    shops = dict(
        Listing.objects.live().exclude(sanity=Listing.Sanity.EXCLUDED).exclude(retailer__source_type__in=MARKETPLACES)
        .filter(product_id__in=list(prices))
        .order_by().values("product_id").annotate(n=Count("retailer_id", distinct=True)).values_list("product_id", "n")
    )
    records = {
        row["product_id"]: row for row in
        DailyLowestPrice.objects.filter(product_id__in=list(prices), date__lt=today,
                                        date__gte=today - timedelta(days=WINDOW_DAYS))
        .order_by().values("product_id").annotate(days=Count("pk"), average=Avg("price"), low=Min("price"))
    }
    matched = dict(CardmarketMatch.objects.filter(product_id__in=list(prices), status__in=CardmarketMatch.USED,
                                                  cardmarket__isnull=False).values_list("product_id", "cardmarket_id"))
    latest = {}
    for row in (CardmarketPrice.objects.filter(product_id__in=set(matched.values()),
                                               date__gte=today - timedelta(days=MARKET_FRESH_DAYS))
                .order_by("product_id", "-date")):
        latest.setdefault(row.product_id, row)
    rate = ExchangeRate.latest() if latest else None
    agreed = shop_rrps()
    pence = Decimal("0.01")

    def checked(product_id, price, rrp):
        """(band, basis) for the product at ``price``, or (None, "")."""
        bands, basis = [], []
        record = records.get(product_id)
        if shops.get(product_id, 0) >= MIN_SHOPS and record and record["days"] >= MIN_DAYS:
            average = Decimal(record["average"]).quantize(pence)
            bands.append(band_for(price, average, Decimal(record["low"]).quantize(pence)))
            basis.append(RECORD)
        row = latest.get(matched.get(product_id))
        euros = (row.trend or row.avg) if row else None
        if euros and rate is not None:
            bands.append(market_band(price, in_pounds(euros, rate)))
            basis.append(MARKET)
        band = settle(bands, price, rrp, items.get(product_id))
        if band is None:
            return None, ""
        return band, BOTH if len(basis) == 2 else basis[0] if basis else RRP

    changed = []
    fields = ["price_band", "price_basis", "shop_rrp", "shop_rrp_shops"]
    for product in Product.objects.active().only("pk", "rrp", "found_rrp", *fields):
        rrp, shops_giving = agreed.get(product.pk, (None, None))
        price = prices.get(product.pk)
        measured = product.rrp or rrp or product.found_rrp
        now = (checked(product.pk, price, measured) if price is not None else (None, "")) + (rrp, shops_giving)
        if tuple(getattr(product, name) for name in fields) != now:
            for name, value in zip(fields, now):
                setattr(product, name, value)
            changed.append(product)
    Product.objects.bulk_update(changed, fields, batch_size=500)
    return len(changed)


def at_lowest(limit=12, today=None, worth=False):
    """Products listed by MIN_SHOPS shops or more, whose cheapest confirmed delivered price now is at or
    below the lowest of the LOW_DAYS before today, with at least MIN_DAYS of them, and at least GOOD under their
    average: a price that has never moved is not news. Biggest saving on the average first, each with ``low_average`` (that average) and
    ``low_days``. Verified products only (offers.verified), and never one whose leading offer is at a shop marked
    Caution. ``worth``: never one the Price check calls dear (Above average or High price), for the Deals page. A
    price can be the lowest in 90 days and still be far over the market or the RRP: Pokémon GO Team Mystic Special
    Collection at £328.99, at a Caution shop, with a High price chip (the owner's brief, 5 Dec 2026). One query.
    """
    from .offers import lead_not_caution, not_dear, verified
    from .pricing import doubtful_low, read_lately

    today = today or timezone.localdate()
    window = DailyLowestPrice.objects.order_by().filter(
        product=OuterRef("pk"), date__lt=today, date__gte=today - timedelta(days=LOW_DAYS),
    ).values("product")
    money = DecimalField(max_digits=9, decimal_places=2)

    def summary(aggregate, field):
        return Subquery(window.annotate(value=aggregate).values("value"), output_field=field)

    products = lead_not_caution(Product.objects.for_lists().priced().filter(listing_count__gte=MIN_SHOPS)
                                .filter(verified()))
    if worth:
        products = read_lately(products.filter(not_dear()))
    return list(
        products
        .annotate(
            low_days=summary(Count("pk"), IntegerField()),
            low_before=summary(Min("price"), money),
            low_average=summary(Avg("price"), money),
            doubtful_low=doubtful_low(),
        )
        .filter(lowest_known__isnull=False, lowest_known=F("lowest_price"), low_days__gte=MIN_DAYS,
                lowest_known__lte=F("low_before"))
        .filter(lowest_known__lte=F("low_average") * (1 - GOOD))
        # A doubtful cheapest price is not news until it is confirmed.
        .filter(Q(doubtful_low__isnull=True) | Q(doubtful_low__gt=F("lowest_known")))
        .annotate(under=ExpressionWrapper((F("low_average") - F("lowest_known")) * 1.0 / F("low_average"),
                                          output_field=FloatField()))
        # A fall this large is a wrong product link appearing, not a low, as with savings and drops.
        .filter(under__lte=MAX_REAL_PERCENT / 100)
        .order_by("-under", "name")[:limit]
    )
