"""
What a product card needs beyond the cheapest price: the runner-up, the
saving between them, and whether today's price is a low point.

Deal claims rest on evidence, not on one dear listing:

* A saving on the next shop is claimed only when that shop's price is in line
  with the market: no more than OUTLIER_RATIO times the cheapest, or matched
  within MATCHED of it by a third shop. A lone £699.95 listing against a
  £250 cheapest says that shop is dear, not that £250 is a bargain.
* "Lowest in 30 days" (LOW_30) is verified from our own daily record: today's
  cheapest delivered price is at or below every day's cheapest over the last
  LOW_DAYS, with at least LOW_MIN_DAYS of them recorded, and LOW_UNDER below
  that month's average (a price that never moved is always its own low, and
  that is no news). "Best in 7 days" likewise needs the week to have been
  dearer at some point. Both are price history; which shop is cheapest today
  is the shop list's own "Cheapest" mark, never a badge.
* No badge at all for a product only one UK shop lists: its price measured
  against its own past says nothing about the market.
* A product is a deal (Summary.is_deal: featured deals, Too good to miss)
  only with such a 30-day low, or a credible saving of at least DEAL_PERCENT.
* Never a deal when the cheapest price is at a shop the owner marked Caution
  (Admin, Shop check; Summary.held_back, without_caution_lead). The owner, 27
  Nov 2026, told that a badly reviewed shop led the deals: "most of our top
  deals are pointing towards them". Such a shop is still listed and compared,
  with its label beside its price; it is only never put forward.
"""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.db.models import Case, OuterRef, Prefetch, Q, Subquery, Value, When
from django.utils import timezone

from .models import DailyLowestPrice, Listing, Retailer, fresh

LOW_30 = "low_30"
BEST_WEEK = "best_week"

LOW_DAYS = 30
LOW_MIN_DAYS = 14
LOW_UNDER = Decimal("0.03")       # a 30-day low counts as a deal this far under the month's average
OUTLIER_RATIO = Decimal("1.5")    # a runner-up dearer than this many times the cheapest is out of line
MATCHED = Decimal("0.10")         # unless a third shop is within this share of it
DEAL_PERCENT = 5                  # a credible saving this big or bigger is a deal


def with_lead(products):
    """``products`` with the cheapest delivered price in stock (delivery known) described: ``lead_source``, its shop's
    source type (Retailer.Source), and ``lead_checked``, when it was last checked. Story deals and the eBay search's
    deal re-checks (ebay.deal_ids) use it. Subqueries: no extra query."""
    cheapest = (Listing.objects.buyable()
                .filter(product=OuterRef("pk"), availability=Listing.Availability.IN_STOCK, delivery_known=True)
                .order_by("delivered_price", "retailer__name"))
    return products.annotate(lead_source=Subquery(cheapest.values("retailer__source_type")[:1]),
                             lead_checked=Subquery(cheapest.values("last_checked")[:1]))

# The labels of the shops whose prices may be put forward: every shop but one marked Caution. For a filter on a
# listing's own shop where a deal is found by one (the Black Friday pages' shop sales).
PUT_FORWARD = ("", *(value for value in Retailer.Trust.values if value != Retailer.Trust.CAUTION))


def lead_order():
    """How a product's offers are ranked, the leading one first: in stock before pre-orders, then confirmed delivered
    prices, cheapest first, with shops whose delivery is unknown after them."""
    return (Case(When(availability=Listing.Availability.IN_STOCK, then=Value(0)), default=Value(1)),
            "-delivery_known", "delivered_price", "retailer__name")


def without_caution_lead(products):
    """``products`` without those whose leading offer (buyable_prefetch's first, Summary.best) is at a shop the owner
    marked Caution: for a list of deals built in the database, where no Summary is to hand (pricing.price_drops).
    With no shop marked Caution, which is most days, the products come back untouched after one small query."""
    shops = list(Retailer.objects.order_by().filter(trust=Retailer.Trust.CAUTION).values_list("pk", flat=True))
    if not shops:
        return products
    lead = Listing.objects.buyable().filter(product=OuterRef("pk")).order_by(*lead_order())
    return (products.annotate(lead_shop=Subquery(lead.values("retailer_id")[:1]))
            .filter(Q(lead_shop__isnull=True) | ~Q(lead_shop__in=shops)))


def lead_not_caution(products):
    """``products`` without those whose leading offer is at a shop marked Caution, as without_caution_lead, in the
    same query: for a list that must stay one query (fair_price.at_lowest)."""
    lead = Listing.objects.buyable().filter(product=OuterRef("pk")).order_by(*lead_order())
    return (products.annotate(lead_trust=Subquery(lead.values("retailer__trust")[:1]))
            .exclude(lead_trust=Retailer.Trust.CAUTION))


def verified(through=""):
    """A Q for the products that may be put forward as deals, restocks or news: a page a shop read made counts once
    Claude or the owner found it one sealed product (NewPage SEALED); one made any other way (by hand, or before
    new pages were checked, 1 Nov 2026) has no check and counts. A page that went up unchecked while Claude was off
    waits until it is checked. ``through`` reaches the product from another model ("product__"). The owner's brief
    of 5 Dec 2026, after a car air freshener reached the Deals page's restocks as a sports card pack: "Only surface
    verified sealed-card products in restocks"."""
    from .models import NewPage

    return Q(**{f"{through}new_page__isnull": True}) | Q(**{f"{through}new_page__status": NewPage.Status.SEALED})


def not_dear(through=""):
    """A Q for the products whose stored Price check does not call the cheapest price dear (Product.dear: Above
    average or High price), or that have none: the same rule biggest_savings keeps, for the lists built in the
    database. The owner, 6 Nov 2026: a box on Today's best deals that opened to a High price chip, "what am I
    supposed to believe?"."""
    from .fair_price import ABOVE

    return Q(**{f"{through}price_band__isnull": True}) | Q(**{f"{through}price_band__gt": ABOVE})


def refused_now(name):
    """Whether the rules that keep a title off the site refuse this product's name today: a rule added after the
    page went up takes it down at the next hourly tidy (tidy_catalogue), and until then it is put forward nowhere."""
    from .classify import NOT_SEALED

    return bool(NOT_SEALED.search(name))


def buyable_prefetch():
    """Attach ``product.offers``: buyable listings, in stock before pre-orders, then cheapest first. A list leads with
    the cheapest price in stock today, as the product page does; a pre-order leads only when nobody has it in stock.
    The owner, 14 Nov 2026: "It's showing a reserve price as the lowest not the cheapest available price today"."""
    return Prefetch(
        "listings",
        queryset=Listing.objects.filter(
            fresh(),
            is_active=True,
            retailer__is_active=True,
            availability__in=Listing.BUYABLE,
        )
        .exclude(sanity=Listing.Sanity.EXCLUDED)
        .select_related("retailer")
        # In stock first; then confirmed delivered prices, cheapest first; shops whose delivery is unknown after them.
        .order_by(*lead_order()),
        to_attr="offers",
    )


def offer_order(listing):
    """Sort key for offers: confirmed delivered prices first, cheapest first, then unknown delivery."""
    return (not listing.delivery_known, listing.delivered_price)


def cheaper_preorder(offers, best):
    """The cheapest pre-order in ``offers`` (buyable_prefetch's order) under ``best``'s price, when ``best`` is in
    stock; else None."""
    if best is None or best.availability != Listing.Availability.IN_STOCK:
        return None
    found = next((offer for offer in offers if offer.availability == Listing.Availability.PREORDER), None)
    return found if found is not None and found.shown_price < best.shown_price else None


# A saving above this share of the runner-up's price is a wrong product link (a pack against a box,
# a part against the whole), not a bargain. It is never shown, and suspect_savings lists it for checking.
# The price verdicts (catalogue/sanity.py) catch these first; this cap stays as a second guard.
MAX_REAL_PERCENT = 70


class Summary:
    __slots__ = ("best", "second", "saving", "percent", "badge", "suspect", "deal", "under", "cheaper_preorder")

    def __init__(self, best, second, saving, percent, badge, suspect=False, deal=None, under=None,
                 cheaper_preorder=None):
        self.best, self.second, self.saving, self.percent, self.badge = best, second, saving, percent, badge
        self.suspect = suspect
        self.deal = deal
        self.under = under      # with LOW_30: how far today's price is under the 30-day average, in percent
        # A pre-order cheaper than the best, which is in stock: lists say "Pre-order from £x" under the price.
        self.cheaper_preorder = cheaper_preorder

    @property
    def low_deal(self):
        """A verified 30-day low clearly under the month's average (the LOW_30 badge is only given for one)."""
        return self.badge == LOW_30

    @property
    def held_back(self):
        """True when the cheapest offer is at a shop the owner marked Caution (Retailer.held_back): the product is
        listed and compared as ever, and never put forward as a deal, a pick or a story."""
        return self.best is not None and self.best.retailer.held_back

    @property
    def is_deal(self):
        """Evidence that today's price is a good one: a 30-day low under the average, or a credible saving. Never
        when that price is at a shop marked Caution, nor when it was last checked over a day ago: a deal put forward
        as today's must be one."""
        return not self.held_back and not (self.best and self.best.check_is_old) and (self.low_deal or (self.percent or 0) >= DEAL_PERCENT)

    @property
    def strength(self):
        """How strong the evidence is, for ranking deals: the bigger of the two, in percent."""
        return max((self.under or 0) if self.low_deal else 0, self.percent or 0)


class Lows:
    """A product's recent daily cheapest prices (week_low_map): the lowest of the trending window, and the lowest,
    average and number of days over LOW_DAYS."""

    __slots__ = ("week", "week_high", "month", "average", "days")

    def __init__(self):
        self.week = self.week_high = self.month = self.average = None
        self.days = 0


def in_line(offers, second, best):
    """True when the runner-up's price is in line with the market, so a saving on it means something: no more
    than OUTLIER_RATIO times the cheapest, or matched within MATCHED by a third shop's confirmed price."""
    if second.delivered_price <= best.delivered_price * OUTLIER_RATIO:
        return True
    return any(
        offer.delivery_known and offer.sanity != Listing.Sanity.DOUBTFUL
        and offer.delivered_price <= second.delivered_price * (1 + MATCHED)
        for offer in offers[2:]
    )


def best_deal(offers, best):
    """The offer whose multi-buy ("2 for £50") costs least per item, when that beats buying one at ``best``.

    Only delivered prices are compared, so a deal is never called cheaper against a price without delivery.
    The ranking itself stays on buying one: a multi-buy asks the buyer to spend more."""
    if best is None or not best.delivery_known:
        return None
    found = None
    for offer in offers:
        if not offer.has_deal or offer.deal_delivery is None or offer.sanity == Listing.Sanity.DOUBTFUL:
            continue
        if offer.deal_each < best.delivered_price and (found is None or offer.deal_each < found.deal_each):
            found = offer
    return found


def summarise(product, week_lows=None):
    """Summary for a product loaded with ``buyable_prefetch``.

    ``week_lows`` maps product id to the lowest daily price in the trending
    window, from ``week_low_map``; without it no badge is given.
    """
    offers = getattr(product, "offers", [])
    best = offers[0] if offers else None
    second = offers[1] if len(offers) > 1 else None
    saving = percent = None
    # A doubtful price is shown but never claimed as a saving or a low: it may not be this product.
    suspect = any(offer is not None and offer.sanity == Listing.Sanity.DOUBTFUL for offer in (best, second))
    # A saving is only claimed between two confirmed delivered prices.
    comparable = not suspect and best and second and best.delivery_known and second.delivery_known
    if comparable and second.delivered_price > best.delivered_price:
        saving = second.delivered_price - best.delivered_price
        percent = int((saving / second.delivered_price * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        if percent > MAX_REAL_PERCENT:
            saving = percent = None
            suspect = True
        elif not in_line(offers, second, best):
            # One dear listing: the gap says that shop is dear, not that the cheapest is a bargain.
            saving = percent = None
    badge = under = None
    lows = week_lows.get(product.pk) if week_lows is not None else None
    # Shops listing it, in stock or not (with_prices' listing_count, or the product page's own count).
    shops = max(len({offer.retailer_id for offer in offers}), getattr(product, "listing_count", 0) or 0)
    if best and best.delivery_known and not suspect and lows is not None and shops >= 2:
        price = best.delivered_price
        if lows.days >= LOW_MIN_DAYS and lows.average and price <= lows.month:
            under = int(((lows.average - price) / lows.average * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        if under is not None and under >= LOW_UNDER * 100:
            badge = LOW_30
        elif lows.week is not None and price <= lows.week and price < lows.week_high:
            badge = BEST_WEEK
        under = under if badge == LOW_30 else None
    return Summary(best, second, saving, percent, badge, suspect, best_deal(offers, best), under,
                   cheaper_preorder(offers, best))


def week_low_map(product_ids, days=None, today=None):
    """{product id: Lows} from the daily cheapest prices before today: the lowest over the last ``days`` (the
    trending window) and the lowest, average and count over LOW_DAYS. One query."""
    days = days or settings.RIPRAPTOR_TRENDING_DAYS
    today = today or timezone.localdate()
    week_from, month_from = today - timedelta(days=days), today - timedelta(days=LOW_DAYS)
    lows, totals = {}, {}
    rows = DailyLowestPrice.objects.filter(
        product_id__in=list(product_ids), date__gte=min(week_from, month_from), date__lt=today
    ).values_list("product_id", "date", "price")
    for pk, day, price in rows:
        row = lows.setdefault(pk, Lows())
        if day >= week_from:
            if row.week is None or price < row.week:
                row.week = price
            if row.week_high is None or price > row.week_high:
                row.week_high = price
        if day >= month_from:
            row.days += 1
            totals[pk] = totals.get(pk, 0) + price
            if row.month is None or price < row.month:
                row.month = price
    for pk, row in lows.items():
        if row.days:
            row.average = Decimal(totals[pk]) / row.days
    return lows


# A saving is put forward only while both of its prices were read this lately: twice the owner's target for a round of
# the shops. A test of the site, 24 Dec 2026, found savings on the Deals page last checked 7 to 19 hours before.
SAVING_FRESH = timedelta(hours=6)


def biggest_savings(products, limit=6):
    """Products whose cheapest offer beats the runner-up by the most, as (product, summary). Never one the Price
    check calls dearer than usual (Product.dear): beating the next shop is no saving on a high price. Nor one whose
    cheapest offer is at a shop marked Caution, nor one read longer ago than SAVING_FRESH."""
    rows = []
    since = timezone.now() - SAVING_FRESH
    for product in products:
        summary = summarise(product)
        if (summary.saving and not product.dear and not summary.held_back
                and all(offer.last_checked and offer.last_checked >= since for offer in (summary.best, summary.second))):
            rows.append((product, summary))
    rows.sort(key=lambda row: (-row[1].percent, -row[1].saving, row[0].name))
    return rows[:limit]
