"""
Black Friday: genuine price drops on sealed TCG products at UK shops, at /black-friday/ and a page for each game,
/black-friday/<game>/. The owner, 25 Nov 2026 (a brief for Black Friday and Cyber Monday 2026): "Real Black Friday
deals. Not inflated discounts." The addresses stay all year and serve every year's Black Friday: the year in the
titles is the current one, and the dates are worked out, never typed in.

What counts as a deal. Every figure comes from RipRaptor's own record of each product's cheapest delivered price each
day (DailyLowestPrice, as the product page's Price check and the Deals page use). A product is listed when:

- a UK shop, not only an eBay or Amazon seller, has it in stock at its cheapest confirmed delivered price, read within
  a day (pricing.read_lately), and that price is not doubtful (catalogue/sanity.py);
- its Price check rests on our own record (Product.price_basis): at least fair_price.MIN_SHOPS UK shops list it and
  it has fair_price.MIN_DAYS days of prices;
- the Price check calls today's price a good price or the lowest yet (Product.price_band, kept each hour by
  fair_price.refresh_bands), which sets it against the whole year as well as Cardmarket and the RRP, so a price that
  was pushed up and then cut back is not called good;
- and today's price is at least DROP under its average over the last MONTH days (with MONTH_LEAST days recorded in
  them, and at least LEAST_SAVING), or at or below the lowest we have recorded with the Price check's "Lowest yet".

A fall larger than offers.MAX_REAL_PERCENT is a wrong product link appearing, not a deal, as on the Deals page.

Two kinds of saving are shown apart, as the brief asks: the price history (today against the product's own past
prices: the 30-day average, the 7 and 30-day changes, the lowest recorded) and the difference between shops (today's
cheapest against the next shop's, offers.summarise), which is never called a reduction.

A game's page is published (indexed, in the sitemap, linked from the hub) when it has PUBLISH_LEAST deals now; below
that it still answers, for a visitor who follows a link, but asks search engines not to index it.

How it is drawn. It is a list page like a game's or a search's, built from the shared parts (the owner, 25 Nov 2026,
of its first design: "why is it different than everything else"), and made to sell (the owner, 27 Nov 2026, of a head
that was a paragraph and a line of links over small rows: "doesnt make me feel like buying anything ... just a load of
... text and tiny products"). The look the site is in (web/look.py), with the search box and games at the foot in the
feed and compact looks, and the status line; the seasonal banner as the page's own head, with the heading and the
page's real figures (headline: how many drops, the biggest in percent and in pounds, never made up); shortcuts as
chips (each game's page on the hub, and price bands, BANDS) either side of the product types as tiles (chips in the
classic look); switches; then each product as a picture tile (compact_row.html in a crows--tiles list; product_card.html
in the classic look) with a badge saying how far under its 30-day average it is in percent and one line saying it in
pounds. The words come after the products: how the deals are chosen (the introduction and the dates), the questions,
and the figures behind each (the 30-day average, the 7 and 30-day changes, the lowest recorded, the next shop, shops
in stock, when checked) as a table like the UK prices pages' (price-table).

Shops' own sales. On the sale's days the readers note which products a shop has put in its own Black Friday sale
(catalogue/sale_days.py, importers.sale_handles and says_sale, Listing.shop_sale). The page lists them in a section
of their own under the deals, each with what the price record says of it (sale_verdict): a real drop, cheaper at
another shop, no real drop, or too new to check. A shop's label is never taken for a saving, and green is only for a
real drop. The owner, 27 Nov 2026: "New section, each one checked".

Boxing Day. The owner, 19 Dec 2026, asked for a section for the Boxing Day sales and chose "Full page like Black
Friday", running "26 Dec to 1 Jan". It is the same engine at /boxing-day/ and /boxing-day/<game>/ (a Sale: its mark,
its wording, its addresses): the same rules for a genuine drop, the same page and parts, shops' own Boxing Day,
January and New Year sales each checked the same way. Its own wording is in the registry under "boxingday" only
where a sentence names the sale; everything else is the wording both share (SaleWords). Its pages list today's drops
from sale_days.BOXING_SOON days before Boxing Day, saying when it starts; it is on, with its banner, from Christmas
Day (BOXING_EARLY), when the Christmas gifts that hold its place come down (web/seasons.py gifts_showing). It lists
discounts only (discounted): the owner, 25 Dec 2026, "Can the boxing day deals really focus on discounts", of a page
of 516 drops, most of them a few pence or a few percent. So at least 10% and £2 under the 30-day average, and never a
product there for its lowest recorded price alone; and each says its average beside its saving.

Queries: the deals (one, plus one for the shops' offers of those shown, one for the cheapest shop of each, and one for
the questions' booster box figures) and the look's own (its numbers and games, kept). The head's figures, the games
and the price bands are counted from the deals already read. Pages are kept like any list page (web.pagecache), and
what every view of a page shares (shared: its deals, shops and box figures) is kept too, so a switch, a type or a
price band chooses from the deals already read (chosen_rows) and asks only for the offers of those it shows. The
page's own choices load in place (browse.js, the region marked data-browse), so the page does not move.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import (Avg, Count, DecimalField, ExpressionWrapper, F, FloatField, IntegerField, Min,
                              OuterRef, Q, Subquery)
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.http import require_safe

from catalogue import fair_price, offers, sale_days
from catalogue.sale_days import SEASON_FROM, black_friday, cyber_monday
from catalogue.models import DailyLowestPrice, Game, Listing, Product, Retailer
from catalogue.pricing import DEAL_FRESH, MARKETPLACES, doubtful_low, read_lately
from catalogue.types import DEFAULT as DEFAULT_TYPES, GAME_TYPES, plural_words, type_label

from . import hubs
from .pagecache import cached_page

WEEK, MONTH = 7, 30
MONTH_LEAST = offers.LOW_MIN_DAYS          # days with a price in the last MONTH, to have an average worth quoting
DROP = fair_price.GOOD                     # 5%: under the 30-day average by at least this
LEAST_SAVING = Decimal("0.50")             # and by at least this much money
PUBLISH_LEAST = 3                          # deals a game's page needs to be indexed
SHOWN = {None: 60, "game": 120}            # rows the hub and a game's page show
BOX = "booster_box"
QUESTION_GAME = "pokemon"                  # the hub's questions name this game, as the brief does
TOP_SHOPS = 3
PENCE = Decimal("0.01")
GOOD_BANDS = (fair_price.GOOD_PRICE, fair_price.LOWEST)
ON_RECORD = (fair_price.RECORD, fair_price.BOTH)

SALE_MOST = 300                            # products in shops' own sales read for a page, beyond its genuine drops
SALE_SHOWN = 24                            # and how many of them it shows
# What the price record says of a product a shop has put in its own Black Friday sale (sale_verdict).
REAL, ELSEWHERE, LEVEL, UNKNOWN = "real", "elsewhere", "level", "unknown"
SALE_ORDER = (REAL, ELSEWHERE, LEVEL, UNKNOWN)

POUNDS = "pounds"                          # ?sort=pounds: biggest saving in pounds first; else biggest % first
LOWEST = "lowest"                          # ?lowest=on: only the products at the lowest price we have recorded
# ?price=under-25: today's delivered price in a band, for a buyer with a budget. (code, from, under) in pounds: a
# price belongs to the band it is at least ``from`` and under ``under``.
BANDS = (("under-25", None, 25), ("25-50", 25, 50), ("50-100", 50, 100), ("over-100", 100, None))


@dataclass(frozen=True)
class Sale:
    """One of the year's sales these pages serve."""
    key: str        # the readers' mark for it (sale_days, Listing.Sale)
    words: str      # where its own wording is in the registry: "blackfriday.title", "boxingday.title"
    hub: str        # the name of its hub's address (web/urls.py)
    game: str       # and of a game's page
    soon: int       # its pages list today's drops this many days before its first day
    early: int = 0  # and it is on, banner and all, this many days before it
    drop: Decimal = DROP            # the least a product listed is under its 30-day average
    least: Decimal = LEAST_SAVING   # and in pounds
    lowest: bool = True             # whether one is listed for its lowest recorded price alone

    def discounted(self, saving, ratio):
        """Whether a genuine drop (deal_rows) of ``saving`` pounds, ``ratio`` of the average, is one this sale
        lists."""
        return self.lowest or (ratio >= float(self.drop) and saving >= self.least)


BLACK_FRIDAY = Sale(sale_days.BLACK_FRIDAY, "blackfriday", "black_friday", "black_friday_game", SEASON_FROM)
BOXING_DAY = Sale(sale_days.BOXING_DAY, "boxingday", "boxing_day", "boxing_day_game", sale_days.BOXING_SOON,
                  early=sale_days.BOXING_EARLY, drop=Decimal("0.10"), least=Decimal("2.00"), lowest=False)
SALES = (BLACK_FRIDAY, BOXING_DAY)


@dataclass
class Season:
    year: int
    first: date     # Black Friday; Boxing Day
    last: date      # Cyber Monday; New Year's Day
    today: date
    sale: Sale = BLACK_FRIDAY

    @property
    def friday(self):
        return self.first

    @property
    def monday(self):
        return self.last

    @property
    def state(self):
        """"before" the days the pages list drops, "soon" in them, "on" from the sale's first day (or ``early``) to its last,
        "after" once it is over (until the new year, when the next one is "before"). The Boxing Day sales end on
        New Year's Day, so they are never "after": the day after is before the next."""
        if self.today > self.last:
            return "after"
        if self.today >= self.first - timedelta(days=self.sale.early):
            return "on"
        if self.today >= self.first - timedelta(days=self.sale.soon):
            return "soon"
        return "before"

    @property
    def showing(self):
        """Whether the pages list today's drops and the prominent links show."""
        return self.state in ("soon", "on")

    @property
    def bannered(self):
        """Whether the banner on the home, Deals and game pages shows: with Black Friday's drops, in the two weeks
        before it too; for Boxing Day from Christmas Day, as the Christmas gifts hold its place until then."""
        return self.state == "on" if self.sale is BOXING_DAY else self.showing

    @property
    def cyber(self):
        """Cyber Monday itself, the sale's last day: the banner, the pages' head and a story's picture say Cyber
        Monday and wear its cooler look (bf-banner--cyber). The owner, 30 Nov 2026: "The site should now be showing
        for cyber Monday now Can we theme it slightly differently". The addresses, the deals and the page titles
        search engines keep are Black Friday's all year."""
        return self.sale is BLACK_FRIDAY and self.today == self.last

    @property
    def next_friday(self):
        return black_friday(self.year + 1)

    @property
    def next_monday(self):
        return cyber_monday(self.year + 1)


class SaleWords:
    """The site's wording for a sale's pages. A key is written as Black Friday's ("blackfriday.title",
    "meta.blackfriday.title") and gives the sale's own wording where it has some ("boxingday.title"), else Black
    Friday's, which the sales share: the table's headings, the switches, what a real drop is."""

    def __init__(self, words, sale):
        self.words, self.sale = words, sale

    def key(self, key):
        from content.registry import REGISTRY

        own = key.replace(f"{BLACK_FRIDAY.words}.", f"{self.sale.words}.", 1)
        return own if own in REGISTRY else key

    def __call__(self, key, **values):
        return self.words(self.key(key), **values)

    def own(self, key, **values):
        """A wording only this sale has: "faq.dates.q" is "boxingday.faq.dates.q"."""
        return self.words(f"{self.sale.words}.{key}", **values)

    def join(self, items):
        return self.words.join(items)


def local_today():
    """Today in UK time: the one place the pages read the date, so a test can choose it."""
    return timezone.localdate()


def season(today=None, sale=BLACK_FRIDAY):
    today = today or local_today()
    if sale is BOXING_DAY:
        year = sale_days.boxing_year(today)
        return Season(year, sale_days.boxing_day(year), sale_days.boxing_last(year), today, sale)
    return Season(today.year, black_friday(today.year), cyber_monday(today.year), today, sale)


def day(when):
    """A date as the pages give it: "Friday 27 November 2026"."""
    return date_format(when, "l j F Y")


def short_day(when):
    """A date after the name of its day: "30 November"."""
    return date_format(when, "j F")


def week_day(when):
    """A date under a heading that gives the year: "Friday 27 November"."""
    return date_format(when, "l j F")


def band_of(code):
    """(from, under) of the price band ``code``, or None when there is no such band."""
    return next(((low, high) for each, low, high in BANDS if each == code), None)


def in_band(price, low, high):
    return (low is None or price >= low) and (high is None or price < high)


def deal_rows(game=None, kind="", sort="", lowest=False, today=None):
    """The genuine price drops now (see the module's notes), each with ``month_average``, ``month_days``,
    ``week_price`` and ``month_price`` (the cheapest price recorded about a week and a month ago), ``low`` and
    ``low_date`` (the lowest recorded before today, and the latest day at it), ``saving`` and ``saving_ratio``
    (today's price under the 30-day average). Narrowed to ``game`` and ``kind``, and with ``lowest`` to those at the
    lowest price recorded; biggest % saving first, or with ``sort`` POUNDS the biggest in pounds. One query. A page
    reads a game's once and makes its other choices from those rows (chosen_rows)."""
    today = today or timezone.localdate()
    money = DecimalField(max_digits=12, decimal_places=4)

    def window(days):
        return DailyLowestPrice.objects.order_by().filter(
            product=OuterRef("pk"), date__lt=today, date__gte=today - timedelta(days=days)).values("product")

    def summary(rows, aggregate, field=money):
        return Subquery(rows.annotate(value=aggregate).values("value"), output_field=field)

    def back(days):
        """The cheapest price recorded on the latest day at least ``days`` ago, within ``days`` before that."""
        target = today - timedelta(days=days)
        return Subquery(DailyLowestPrice.objects.filter(product=OuterRef("pk"), date__lte=target,
                                                        date__gt=target - timedelta(days=days))
                        .order_by("-date").values("price")[:1], output_field=money)

    month, year = window(MONTH), window(fair_price.WINDOW_DAYS)
    low_day = (DailyLowestPrice.objects.filter(product=OuterRef("pk"), date__lt=today,
                                               date__gte=today - timedelta(days=fair_price.WINDOW_DAYS))
               .order_by("price", "-date").values("date")[:1])
    # Never a drop to the price of a shop the owner marked Caution (offers.without_caution_lead).
    products = offers.without_caution_lead(Product.objects.for_lists().in_stock()
                                           .filter(price_basis__in=ON_RECORD, price_band__in=GOOD_BANDS))
    if game is not None:
        products = products.filter(game=game)
    if kind:
        products = products.filter(product_type=kind)
    products = (
        products.annotate(
            month_average=summary(month, Avg("price")),
            month_days=summary(month, Count("pk"), IntegerField()),
            low=summary(year, Min("price")),
            low_date=Subquery(low_day),
            week_price=back(WEEK),
            month_price=back(MONTH),
            doubtful_low=doubtful_low(),
        )
        # Today's price is the cheapest in stock at a confirmed delivered price, with a month of prices to set it
        # against, and not a doubtful one: it may not be this product.
        .filter(lowest_known__isnull=False, lowest_known=F("lowest_price"), in_stock_count__gt=0,
                month_days__gte=MONTH_LEAST)
        .filter(Q(doubtful_low__isnull=True) | Q(doubtful_low__gt=F("lowest_known")))
        .annotate(
            saving=ExpressionWrapper(F("month_average") - F("lowest_known"), output_field=money),
            saving_ratio=ExpressionWrapper((F("month_average") - F("lowest_known")) * 1.0 / F("month_average"),
                                           output_field=FloatField()),
        )
        # Clearly under the month's average, or at the lowest recorded with the Price check's "Lowest yet" (which
        # also needs it GOOD under the whole year's average): a price that never moved ties its own low every day.
        .filter(Q(saving_ratio__gte=float(DROP), saving__gte=LEAST_SAVING)
                | Q(lowest_known__lte=F("low"), price_band=fair_price.LOWEST))
        .filter(saving_ratio__lte=offers.MAX_REAL_PERCENT / 100)
    )
    products = read_lately(products, shops_only=True)
    if lowest:
        products = products.filter(lowest_known__lte=F("low"))
    order = ("-saving", "-saving_ratio") if sort == POUNDS else ("-saving_ratio", "-saving")
    return products.order_by(*order, "name")


def chosen_rows(every, kind="", sort="", lowest=False, band=None):
    """The rows of ``every`` (a page's deals, biggest % first) a visitor's choices leave, in the order asked for: as
    deal_rows would give them, with no query. The owner, 27 Nov 2026, of a switch that asked the database for every
    deal again: "takes ages to respond"."""
    rows = [row for row in every
            if (not kind or row.product_type == kind)
            and (not lowest or (row.low is not None and row.lowest_known <= row.low))
            and (band is None or in_band(row.lowest_known, *band))]
    if sort == POUNDS:
        rows.sort(key=lambda row: (-row.saving, -row.saving_ratio, row.name))
    return rows


@dataclass
class SaleItem:
    """A product a shop has put in its own Black Friday sale, and what our price record says of it."""
    product: Product          # with its buyable offers (``offers``)
    shop: str                 # the shop whose sale it is in: the cheapest of them, when several
    price: Decimal            # that shop's delivered price
    verdict: str              # REAL, ELSEWHERE, LEVEL or UNKNOWN
    percent: int = 0          # how far today's price is under the 30-day average, in whole percent (under is positive)
    saving: Decimal | None = None    # REAL: the same in pounds
    lowest: bool = False      # REAL: listed for being at its lowest recorded, not for a clear fall on the month
    gap: Decimal | None = None       # ELSEWHERE: how much less the cheapest shop charges


def sale_verdict(product, offer, drop, average):
    """A SaleItem for ``product``, in ``offer``'s shop's sale. ``drop`` is the product's row among the page's genuine
    drops, or None; ``average`` its 30-day average with enough days behind it, or None.

    - ELSEWHERE: another shop has it in stock for less, delivered. The sale price is not the price to pay.
    - REAL: the sale price is today's cheapest and the product is a genuine drop by the page's own rules.
    - LEVEL: today's cheapest, but no genuine drop: about its 30-day average, over it, or under it without the Price
      check calling it a good price (a price raised and then cut).
    - UNKNOWN: too few days of prices to say."""
    best = product.offers[0]
    item = SaleItem(product, offer.retailer.name, offer.delivered_price, UNKNOWN)
    if best.delivery_known and best.availability == Listing.Availability.IN_STOCK \
            and best.delivered_price < offer.delivered_price:
        item.verdict, item.gap = ELSEWHERE, offer.delivered_price - best.delivered_price
    elif drop is not None and drop.lowest_known == offer.delivered_price:
        item.verdict = REAL
        item.saving, item.percent = saved(drop)
        item.lowest = item.percent < int(DROP * 100)
    elif average:
        item.verdict = LEVEL
        gap = pounds(average) - offer.delivered_price
        item.percent = percent(abs(gap), pounds(average)) * (1 if gap >= 0 else -1)
    return item


def sale_items(game, every, now=None, today=None, sale=BLACK_FRIDAY):
    """([SaleItem], how many products are in a sale) for the products a UK shop has put in its own ``sale``
    and has in stock now (the readers mark them: Listing.shop_sale, importers.sale_handles), each with what the
    price record says of it; the real drops first, biggest first, then those cheaper elsewhere, then the rest.
    ``every`` is the page's genuine drops. A shop's label is never taken for a saving: the owner, 27 Nov 2026, chose
    "each one checked". The sale of a shop he marked Caution is never listed (offers.PUT_FORWARD). Every product in a
    sale that is a genuine drop is read, so the count of real drops is whole,
    and up to SALE_MOST of the others (a shop may put its whole range in its sale). Four queries; one when no shop
    has such a sale."""
    now = now or timezone.now()
    today = today or timezone.localdate()
    marked = (Product.objects.for_lists().in_stock()
              .filter(listings__shop_sale=sale.key,
                      listings__shop_sale_at__gt=now - Listing.SALE_FRESH,
                      listings__is_active=True, listings__availability=Listing.Availability.IN_STOCK,
                      listings__retailer__trust__in=offers.PUT_FORWARD))
    if game is not None:
        marked = marked.filter(game=game)
    ids = [pk for pk, _name in marked.order_by("name").values_list("pk", "name").distinct()]
    if not ids:
        return [], 0
    drops = {row.pk: row for row in every}
    others = [pk for pk in ids if pk not in drops][:SALE_MOST]
    products = list(Product.objects.for_lists().filter(pk__in=[pk for pk in ids if pk in drops] + others)
                    .prefetch_related(offers.buyable_prefetch()))
    month = (DailyLowestPrice.objects.order_by()
             .filter(product__in=[product.pk for product in products], date__lt=today,
                     date__gte=today - timedelta(days=MONTH))
             .values("product").annotate(average=Avg("price"), days=Count("pk")))
    averages = {row["product"]: row["average"] for row in month if row["days"] >= MONTH_LEAST}
    found = []
    for product in products:
        # The shop's own offer, in stock at a delivered price we know; the cheapest when two shops have it in a sale.
        offer = next((each for each in product.offers if each.in_sale(now) == sale.key and each.delivery_known
                      and each.availability == Listing.Availability.IN_STOCK and each.last_checked >= now - DEAL_FRESH
                      and each.sanity != Listing.Sanity.DOUBTFUL and not each.retailer.held_back), None)
        if offer is not None:
            found.append(sale_verdict(product, offer, drops.get(product.pk), averages.get(product.pk)))
    found.sort(key=lambda item: (SALE_ORDER.index(item.verdict), -item.percent if item.verdict == REAL else 0,
                                 -(item.gap or 0), item.product.name))
    return found, len(ids)


def gathered(game=None, sale=BLACK_FRIDAY):
    """What every view of a page shares, whatever is chosen on it: its deals (``every``), the game its questions are
    about, the shops with the most of its deals, that game's booster box figures, and while the season shows the
    products in shops' own Black Friday sales (``sales``: the first SALE_SHOWN, how many there are and how many are
    real drops). Four queries, and up to four for the sales."""
    drops = list(deal_rows(game=game))
    # The page's deals before its own filters, biggest % first.
    every = [row for row in drops if sale.discounted(row.saving, row.saving_ratio)]
    # The questions: about the page's game, or on the hub about Pokémon.
    asked = game or next((row.game for row in every if row.game.slug == QUESTION_GAME), None) \
        or Game.objects.filter(slug=QUESTION_GAME, is_active=True).first()
    # The sales are set against the price record up to the real today, as the deals are (deal_rows). local_today
    # decides only whether the season shows: a test that chooses that day must not move the record's month with it
    # (22 Dec 2026: tests that held the season at 25 Nov began to fail once their prices fell outside that month).
    items, marked = sale_items(game, drops, sale=sale) if season(sale=sale).showing else ([], 0)
    return {"every": every, "asked": asked, "shops": top_shops(every),
            "boxes": box_figures(asked) if asked is not None else None,
            "sales": {"items": items[:SALE_SHOWN], "count": marked,
                      "real": sum(1 for item in items if item.verdict == REAL)}}


def shared(game=None, fresh=False, sale=BLACK_FRIDAY):
    """``gathered(game)``, kept in the shared cache for twice the time a page is (as the compact look's own lists are,
    compact.kept), so a switch, a type or a price band flicked on a page reads the deals once and not again each
    time. warm_pages builds the hub's again (``fresh``) as it builds the hub. Built every time while pages are not
    kept (the tests)."""
    from django.core.cache import cache

    from . import pagecache

    seconds = pagecache.seconds()
    if seconds <= 0:
        return gathered(game, sale)
    key = pagecache.key_for(f"{sale.words}/{game.slug if game is not None else ''}")
    found = None if fresh else cache.get(key)
    if found is None:
        found = gathered(game, sale)
        cache.set(key, found, seconds * 2)
    return found


def pounds(value):
    return Decimal(value).quantize(PENCE, rounding=ROUND_HALF_UP) if value is not None else None


def percent(part, whole):
    if not whole:
        return 0
    return int((Decimal(part) / Decimal(whole) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


@dataclass
class Change:
    """Today's price against one recorded ``days`` ago: ``amount`` up or down, ``direction`` "down", "up" or
    "same"."""
    days: int
    amount: Decimal
    percent: int
    direction: str


def change(today_price, then, days):
    if then is None:
        return None
    then = pounds(then)
    gap = today_price - then
    direction = "down" if gap < 0 else "up" if gap > 0 else "same"
    return Change(days, abs(gap), percent(abs(gap), then), direction)


def saved(product):
    """(pounds, whole percent) today's price is under the product's 30-day average, as its row and the page's
    headline figures give it: never less than nothing."""
    average = pounds(product.month_average)
    money = max(pounds(product.saving), Decimal("0.00"))
    return money, percent(money, average)


def finished(product, lead_shops=None):
    """A deal ready to show: its figures to the penny and in whole percent, its changes, its lowest recorded, and
    the between-shops saving (offers.summarise, from ``product.offers``)."""
    today_price = product.lowest_known
    product.average = pounds(product.month_average)
    product.saving_money, product.saving_percent = saved(product)
    product.week_change = change(today_price, product.week_price, WEEK)
    product.month_change = change(today_price, product.month_price, MONTH)
    product.changes = [moved for moved in (product.week_change, product.month_change) if moved is not None]
    product.at_low = product.low is None or today_price <= pounds(product.low)
    product.low_price = today_price if product.at_low else pounds(product.low)
    product.summary = offers.summarise(product)
    product.best = product.summary.best
    return product


def kinds_in(rows, game_slug):
    """[(type, its name)] of the kinds the deals hold, in the game's own order (the default order across games)."""
    found = {row.product_type for row in rows}
    ordered = [code for code, _label in GAME_TYPES.get(game_slug, DEFAULT_TYPES) if code in found]
    ordered += sorted(found - set(ordered))
    return [(code, type_label(game_slug, code)) for code in ordered]


def by_game(rows):
    """{game: deals} of the games with PUBLISH_LEAST deals or more among ``rows``, most first. No query: each row
    carries its game."""
    counts = {}
    for row in rows:
        counts[row.game] = counts.get(row.game, 0) + 1
    return dict(sorted(((game, n) for game, n in counts.items() if n >= PUBLISH_LEAST),
                       key=lambda item: (-item[1], item[0].name)))


def published_games(today=None, sale=BLACK_FRIDAY):
    """{game slug: genuine deals} for every active game whose page is published, while the season shows (out of it
    a game's page lists no deals and asks not to be indexed). One query, none out of season."""
    if not season(today, sale).showing:
        return {}
    counts = {}
    for slug, saving, ratio in deal_rows(today=today).values_list("game__slug", "saving", "saving_ratio"):
        if sale.discounted(saving, ratio):
            counts[slug] = counts.get(slug, 0) + 1
    return {slug: n for slug, n in counts.items() if n >= PUBLISH_LEAST}


def top_shops(rows):
    """[(shop name, deals)] of the UK shops (never eBay or Amazon) with the cheapest price on the most ``rows``, the
    first TOP_SHOPS. Two queries."""
    from .shop_report import lead_rows

    if not rows:
        return []
    markets = set(Retailer.objects.filter(source_type__in=MARKETPLACES).values_list("pk", flat=True))
    counts = {}
    for shop, name, _price, _known in lead_rows([row.pk for row in rows]).values():
        if shop not in markets:
            counts[name] = counts.get(name, 0) + 1
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:TOP_SHOPS]


@dataclass
class BoxFigures:
    total: int          # booster boxes in stock with a month of prices
    drops: int          # of them, at least DROP under their 30-day average
    percent: int        # how far today's prices are from their 30-day averages, on average (negative: cheaper)


def box_figures(game, today=None):
    """How the game's booster boxes compare with their own last month now, for the question about them. One query."""
    today = today or timezone.localdate()
    month = DailyLowestPrice.objects.order_by().filter(
        product=OuterRef("pk"), date__lt=today, date__gte=today - timedelta(days=MONTH)).values("product")
    money = DecimalField(max_digits=12, decimal_places=4)
    rows = list(
        Product.objects.for_lists().in_stock().filter(game=game, product_type=BOX, price_basis__in=ON_RECORD)
        .annotate(month_average=Subquery(month.annotate(value=Avg("price")).values("value"), output_field=money),
                  month_days=Subquery(month.annotate(value=Count("pk")).values("value"), output_field=IntegerField()))
        .filter(lowest_known__isnull=False, month_days__gte=MONTH_LEAST)
        .values_list("lowest_known", "month_average")
    )
    if len(rows) < PUBLISH_LEAST:
        return None
    ratios = [(Decimal(now) - Decimal(average)) / Decimal(average) for now, average in rows if average]
    drops = sum(1 for ratio in ratios if ratio <= -DROP)
    mean = sum(ratios) / len(ratios) if ratios else Decimal("0")
    return BoxFigures(len(rows), drops, int((mean * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP)))


def faq(words, when, game, lead, shops, boxes):
    """[(question, answer)]: the questions the brief names, answered with the page's own figures. ``lead`` is the
    game's biggest drop now (finished), or None. The hub's name Pokémon where a game is needed; a game's page names
    its own game."""
    from .answers import stamp

    name = game.display_short
    found = []
    if lead is not None and lead.best is not None:
        answer = words("blackfriday.faq.cheapest.a", game=name, product=lead.name, price=hubs.money(lead.lowest_known),
                       shop=lead.best.retailer.name, percent=lead.saving_percent, checked=stamp(lead.best.last_checked))
    else:
        answer = words("blackfriday.faq.cheapest.a_none", game=name)
    found.append((words("blackfriday.faq.cheapest.q", game=name, year=when.year), answer))
    boxes_word = plural_words(game.slug, [BOX])
    boxes_word = boxes_word[0] if boxes_word else "booster boxes"
    if boxes is None:
        answer = words("blackfriday.faq.boxes.a_none", game=name, boxes=boxes_word)
    else:
        key = ("blackfriday.faq.boxes.a_less" if boxes.percent < 0 else "blackfriday.faq.boxes.a_more"
               if boxes.percent > 0 else "blackfriday.faq.boxes.a_same")
        answer = words(key, game=name, boxes=boxes_word, drops=f"{boxes.drops:,}", total=f"{boxes.total:,}",
                       percent=abs(boxes.percent), drop=int(DROP * 100))
    found.append((words("blackfriday.faq.boxes.q", game=name, boxes=boxes_word), answer))
    if shops:
        listed = words.join([words("blackfriday.faq.shops.one", shop=shop, count=f"{count:,}") for shop, count in shops])
        answer = words("blackfriday.faq.shops.a", shops=listed)
    else:
        answer = words("blackfriday.faq.shops.a_none")
    found.append((words("blackfriday.faq.shops.q", year=when.year), answer))
    found.append((words("blackfriday.faq.how.q"),
                  words("blackfriday.faq.how.a", drop=int(when.sale.drop * 100), days=MONTH_LEAST, month=MONTH,
                        shops=fair_price.MIN_SHOPS)))
    if when.sale is not BLACK_FRIDAY:
        # When the sale is: its first and last day, worked out.
        found.append((words.own("faq.dates.q", year=when.year),
                      words.own("faq.dates.a", year=when.year, first=day(when.first), last=day(when.last))))
        return [(question, hubs.tidy_stops(answer)) for question, answer in found]
    if when.state == "after":
        answer = words("blackfriday.faq.cyber.a_after", year=when.year, monday=day(when.monday),
                       next_year=when.year + 1, next_monday=day(when.next_monday))
    else:
        answer = words("blackfriday.faq.cyber.a", year=when.year, monday=day(when.monday), friday=day(when.friday))
    found.append((words("blackfriday.faq.cyber.q", year=when.year), answer))
    return [(question, hubs.tidy_stops(answer)) for question, answer in found]


def spelled(names):
    """Plural type names for a sentence: "ETBs" written out, as a game's own answers do (answers.SPELLED)."""
    return ["Elite Trainer Boxes" if name == "ETBs" else name for name in names]


def season_line(words, when):
    if when.state == "after":
        return words("blackfriday.season.after", year=when.year, next_year=when.year + 1,
                     next_friday=day(when.next_friday))
    if when.cyber:
        return words("blackfriday.cyber.season")
    if when.state == "on":
        return words("blackfriday.season.on", year=when.year, monday=short_day(when.last), last=short_day(when.last))
    return words("blackfriday.season.before", year=when.year, friday=week_day(when.first),
                 monday=week_day(when.last), first=week_day(when.first), last=week_day(when.last))


def sale_rows(words, sales):
    """The products in shops' own sales, ready to show: each with its badge and its one line saying whose sale it is
    in and what the price record says of it. Green only for a real drop; every other verdict is plain."""
    rows = []
    for item in sales["items"]:
        product = item.product
        product.summary = offers.summarise(product)
        product.row_plain = item.verdict != REAL
        if item.verdict == REAL:
            product.row_badge = (words("blackfriday.row.badge_low") if item.lowest
                                 else words("blackfriday.row.badge", percent=item.percent))
            product.row_note = words("blackfriday.sale.real", shop=item.shop)
        elif item.verdict == ELSEWHERE:
            product.row_badge = words("blackfriday.sale.badge_elsewhere")
            product.row_note = words("blackfriday.sale.elsewhere", shop=item.shop, price=hubs.money(item.price))
        elif item.verdict == LEVEL:
            product.row_badge = words("blackfriday.sale.badge_level")
            key = ("blackfriday.sale.under" if item.percent >= int(DROP * 100)
                   else "blackfriday.sale.over" if item.percent <= -int(DROP * 100) else "blackfriday.sale.level")
            product.row_note = words(key, shop=item.shop)
        else:
            product.row_badge = words("blackfriday.sale.badge_unknown")
            product.row_note = words("blackfriday.sale.unknown", shop=item.shop)
        rows.append((product, product.summary))
    return rows


def hero_line(words, when):
    """The short line over the heading: whether the weekend is on, coming or over."""
    if when.state == "after":
        return words("blackfriday.hero.after", next_friday=day(when.next_friday))
    if when.cyber:
        return words("blackfriday.cyber.hero")
    if when.state == "on":
        return words("blackfriday.hero.on", monday=short_day(when.last), last=short_day(when.last))
    return words("blackfriday.hero.before", friday=week_day(when.first), first=week_day(when.first))


def ready(products):
    """``products`` with their shops' offers attached and finished. One query, none when all are already."""
    from django.db.models import prefetch_related_objects

    waiting = [product for product in products if not hasattr(product, "summary")]
    if waiting:
        prefetch_related_objects(waiting, offers.buyable_prefetch())
        for product in waiting:
            finished(product)
    return products


def type_tiles(request, path, every, kinds, chosen, all_label):
    """The product types the deals hold as the look's small tiles (feed.Tile, compact_tiles.html): All first, then
    each type pictured by its biggest drop, each a link to this page with the type chosen (the chosen one leads back
    to All), keeping the other choices. No query: the products are the deals'."""
    from . import feed

    def link(kind):
        params = request.GET.copy()
        for name in ("page", "type"):
            params.pop(name, None)
        if kind:
            params["type"] = kind
        return "?" + params.urlencode() if params else path

    first = {}
    for product in every:
        first.setdefault(product.product_type, product)
    tiles = [feed.Tile(feed.ALL, all_label, None, link(""), not chosen)]
    for kind, _label in kinds:
        if kind in feed.TYPE_LABELS:
            tiles.append(feed.Tile(kind, feed.TYPE_LABELS[kind], first[kind], link("" if kind == chosen else kind),
                                   kind == chosen))
    return tiles[:feed.TILES_SHOWN + 1]


@dataclass
class Shortcut:
    """One link in a row of shortcuts above the deals (chips): a game's own page, or a price band."""
    label: str
    url: str
    count: int = 0
    current: bool = False


def band_label(words, low, high):
    if low is None:
        return words("blackfriday.band.under", high=high)
    if high is None:
        return words("blackfriday.band.over", low=low)
    return words("blackfriday.band.between", low=low, high=high)


def band_links(request, path, rows, chosen, words):
    """The price bands that hold one of ``rows`` (the page's deals of the type chosen), each a link to this page with
    the band chosen (the chosen one leads back to every price), keeping the other choices. None when they sit in one
    band and none is chosen. No query."""
    def link(code):
        params = request.GET.copy()
        for name in ("page", "price"):
            params.pop(name, None)
        if code:
            params["price"] = code
        return "?" + params.urlencode() if params else path

    found = []
    for code, low, high in BANDS:
        count = sum(1 for row in rows if in_band(row.lowest_known, low, high))
        if count or code == chosen:
            found.append(Shortcut(band_label(words, low, high), link("" if code == chosen else code), count,
                                  code == chosen))
    return found if len(found) > 1 or chosen else []


def headline(every):
    """The page's headline figures, from its deals before its own filters: the furthest any is under its 30-day
    average, in whole percent, and the most any saves in pounds. None of each when there are no deals or none is
    clearly under its average. No query."""
    if not every:
        return None, None
    most_percent = max(saved(row)[1] for row in every)
    most_pounds = max(saved(row)[0] for row in every)
    return (most_percent if most_percent >= int(DROP * 100) else None,
            most_pounds if most_pounds >= LEAST_SAVING else None)


def page(request, game=None, sale=BLACK_FRIDAY):
    """The hub (``game`` None) or a game's page, of ``sale``."""
    from . import compact, look
    from .answers import faq_json
    from .views import breadcrumbs_json, ld_json, text

    words = SaleWords(hubs.Words(text, request), sale)
    when = season(sale=sale)
    hub_url = reverse(f"web:{sale.hub}")
    kind = request.GET.get("type", "")
    sort = POUNDS if request.GET.get("sort") == POUNDS else ""
    lowest = bool(request.GET.get(LOWEST))
    price = request.GET.get("price", "")
    band = band_of(price)
    price = price if band is not None else ""
    held = shared(game, sale=sale)
    # The page's deals before its own filters, biggest % first: only while the season shows. The rest of the year
    # the address still answers, saying when the next one is, but today's drops are the Deals page's, never called
    # Black Friday's (a live check, 16 Dec 2026: "530 live deals under a 2026 heading beside Back 26 November 2027").
    every = held["every"] if when.showing else []
    kinds = kinds_in(every, game.slug if game else "")
    kind = kind if kind in dict(kinds) else ""
    chosen = chosen_rows(every, kind=kind, sort=sort, lowest=lowest, band=band)
    limit = SHOWN["game" if game else None]
    # A kept row whose last shop has sold out since is left out: its offers are read now, and a tile with a saving and
    # no price would be wrong.
    shown = [product for product in ready(chosen[:limit]) if product.best is not None]
    for product in shown:
        # Its badge and its one line: how far under its 30-day average, in percent and in pounds. A product here for
        # being at its lowest recorded, not for a clear fall on the month, says that.
        if product.saving_percent >= int(DROP * 100):
            product.row_badge = words("blackfriday.row.badge", percent=product.saving_percent)
            product.row_note = words("blackfriday.row.note", percent=product.saving_percent,
                                     amount=hubs.money(product.saving_money), average=hubs.money(product.average))
        else:
            product.row_badge = words("blackfriday.row.badge_low")
            product.row_note = words("blackfriday.row.note_low")
    checked = max((row.best.last_checked for row in shown if row.best is not None), default=None)
    # The questions: about the page's game, or on the hub about Pokémon, with its biggest drop now.
    asked = held["asked"]
    questions = []
    if asked is not None:
        lead = next((row for row in every if row.game_id == asked.pk), None)
        if lead is not None:
            ready([lead])
        questions = faq(words, when, asked, lead, held["shops"] if when.showing else [], held["boxes"])
    least = min((row.lowest_known for row in every), default=None)
    if game is None:
        path = hub_url
        heading = words("blackfriday.cyber.title" if when.cyber else "blackfriday.title", year=when.year)
        short = words("meta.blackfriday.title_short", year=when.year)
        title = hubs.fitted([words("meta.blackfriday.title", year=when.year), short]) or short
        types = words.join(spelled(plural_words("", [code for code, _label in kinds][:3])))
        description = (words("meta.blackfriday.description", count=f"{len(every):,}", year=when.year, types=types,
                             price=hubs.money(least))
                       if every else words("meta.blackfriday.description_none", year=when.year))
        crumbs = [(words("blackfriday.crumb_deals"), reverse("web:deals")), (heading, path)]
        indexable = True
        intro = words("blackfriday.intro", drop=int(sale.drop * 100), month=MONTH)
    else:
        path = reverse(f"web:{sale.game}", args=[game.slug])
        name = game.display_short
        heading = words("blackfriday.cyber.title_game" if when.cyber else "blackfriday.title_game", year=when.year,
                        game=name)
        short = words("meta.blackfriday.title_game_short", year=when.year, game=name)
        title = hubs.fitted([words("meta.blackfriday.title_game", year=when.year, game=name), short]) or short
        named = spelled(plural_words(game.slug, [code for code, _label in kinds][:3]))
        types = words.join(named)
        description = (words("meta.blackfriday.description_game", count=f"{len(every):,}", year=when.year,
                             game=name, types=types, price=hubs.money(least))
                       if every else words("meta.blackfriday.description_game_none", year=when.year, game=name))
        crumbs = [(words("blackfriday.crumb_deals"), reverse("web:deals")),
                  (words("blackfriday.cyber.title" if when.cyber else "blackfriday.title", year=when.year),
                   hub_url), (heading, path)]
        indexable = len(every) >= PUBLISH_LEAST
        intro = words("blackfriday.intro_game", game=name, drop=int(sale.drop * 100), month=MONTH,
                      types=types if named else words("blackfriday.sealed"))
    url = request.build_absolute_uri(path)
    structured = [breadcrumbs_json(request, crumbs, page_url=url)]
    if questions:
        structured.append(faq_json(url, questions))
    mode = look.mode(request)
    drawn = mode != look.CLASSIC      # the feed and compact looks: the search box and games at the foot, tiles
    keep = [(name, value) for name, value in (("type", kind), ("sort", sort), (LOWEST, "on" if lowest else ""),
                                              ("price", price)) if value]
    most_percent, most_pounds = headline(every)
    # The price bands count the deals the other choices leave, so none leads to an empty list.
    narrowed = chosen_rows(every, kind=kind, lowest=lowest)
    games = [Shortcut(each.display_short, reverse(f"web:{sale.game}", args=[each.slug]), n)
             for each, n in by_game(every).items()] if game is None else []
    # The sentences that name the sale, each sale's own (the rest of the page's wording the sales share).
    named = {name: words(f"blackfriday.{key}") for name, key in (
        ("slogan", "cyber.slogan" if when.cyber else "slogan"), ("games_title", "games.title"),
        ("sale_title", "sale.title"), ("sale_intro", "sale.intro"), ("faq_title", "faq.title"),
        ("out_of_season", "out_of_season"))}
    named["hub_link"] = words("blackfriday.hub_link", year=when.year)
    return render(request, "web/black_friday.html", {
        "look": mode, "compact": mode == look.COMPACT,
        "dock": compact.dock(request, game) if drawn else None,
        "numbers": compact.numbers() if mode == look.COMPACT else None,
        "tiles": type_tiles(request, path, every, kinds, kind, words("compact.types.all")) if drawn else [],
        "game": game, "when": when, "rows": [(product, product.summary) for product in shown],
        "count": len(chosen), "every": len(every), "shown_limit": limit,
        "kinds": kinds, "kind": kind, "pounds_on": sort == POUNDS, "lowest_on": lowest, "keep": keep, "price": price,
        "checked": checked, "games": games, "bands": band_links(request, path, narrowed, price, words),
        "most_percent": most_percent, "most_pounds": most_pounds, "hero_line": hero_line(words, when),
        "sale_rows": sale_rows(words, held["sales"]), "sale_count": held["sales"]["count"],
        "sale_real": held["sales"]["real"],
        "questions": questions, "season_line": season_line(words, when), "heading": heading, "intro": intro,
        "in_season": when.showing,
        "cyber": when.cyber,
        "named": named, "hub_url": hub_url,
        "path": path, "crumbs": crumbs,
        "meta_title": title, "meta_description": hubs.fit_description(description),
        "canonical_url": url, "robots": "" if indexable else "noindex, follow",
        "structured_json": ld_json(structured),
    })


@require_safe
@cached_page
def hub(request):
    return page(request)


def game_or_404(game_slug):
    game = Game.objects.filter(slug=game_slug, is_active=True).first()
    if game is None:
        raise Http404("No game at that address.")
    return game


@require_safe
@cached_page
def game_page(request, game_slug):
    return page(request, game_or_404(game_slug))


@require_safe
@cached_page
def boxing_hub(request):
    return page(request, sale=BOXING_DAY)


@require_safe
@cached_page
def boxing_game_page(request, game_slug):
    return page(request, game_or_404(game_slug), sale=BOXING_DAY)


def banner(game=None, today=None):
    """What the seasonal banner links to while a sale's shows (Season.bannered), or None: the sale's hub, or
    ``game``'s page of it. ``sale`` names it for the banner's wording. No query."""
    for sale in SALES:
        when = season(today, sale)
        if when.bannered:
            url = reverse(f"web:{sale.game}", args=[game.slug]) if game is not None else reverse(f"web:{sale.hub}")
            return {"when": when, "url": url, "game": game, "monday": short_day(when.last), "cyber": when.cyber,
                    "sale": sale.key, "last": short_day(when.last), "drop": int(sale.drop * 100)}
    return None


def soon_link(today=None):
    """The hub of a sale whose pages list drops before its banner shows (Boxing Day's, in the week before it), for a
    plain link on the Deals page, or None. No query."""
    when = season(today, BOXING_DAY)
    return reverse(f"web:{BOXING_DAY.hub}") if when.showing and not when.bannered else None


def sitemap_paths(today=None):
    """The addresses for the sitemap: each sale's hub, and each published game's page of it. A query for each sale
    that shows."""
    return [path for sale in SALES
            for path in [reverse(f"web:{sale.hub}")] + [reverse(f"web:{sale.game}", args=[slug])
                                                         for slug in sorted(published_games(today, sale))]]
