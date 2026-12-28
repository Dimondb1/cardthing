"""Rip's Picks: the row of large cards at the top of the home page. The owner, 28 Dec 2026: "a home page carousel with
large attractive carousel of products from ebay amazon and zatu at the top ... with genuinely good reasons to buy that
fit in with our price rules ... focusing on the more popular ones that people actually are looking at".

Every card is a product where eBay, Amazon or Zatu Games has the cheapest delivered price in stock, against at least one
other shop. Those three pay a commission, so the line under the heading says where the picks come from (the law asks it,
and web/tests_affiliate_independence.py holds the rest of the site to not favouring anyone). Nothing about a product's
own page changes.

The rules a price passes are the ones every deal on the site passes: a confirmed delivered price read within the last
day, no doubt it is this product, not dearer than usual by the Price check, not at a seller marked Caution, no cheaper
pre-order, a verified product. Each card then says one true thing about the price (pick_for): a 30-day low, a saving on
the next shop, under the RRP, a Good price, or, only to fill the row, that it is the cheapest of several shops.

Amazon forbids an Associates site to track its prices, so they are in no list, record or deal here (models.fresh). A pick
is a price now, compared as the product page compares it (views.amazon_offer): Amazon's own confirmed delivered price,
read within the hours Amazon allows, shown with its time and Amazon's notice under the row, and never called a 30-day
low or a Good price, which come from our record.

What people look at decides the order: views and clicks of the last week (catalogue.popularity.product_demand), with no
game, type, set or shop taking the whole row. The switch is in Admin, Featured deals settings.
"""

import copy
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal

from catalogue import offers, popularity
from catalogue.models import FeaturedSettings, Listing, Retailer, amazon_shown_cutoff
from web import listcache

ZATU = "zatu-games"      # the shop's address name in setup_shops; eBay and Amazon are known by how they are read
MARKETS = (Retailer.Source.EBAY, Retailer.Source.AMAZON)

SHOWN = 8
LOOKED_AT = 150          # how many of the most looked at are read in full to choose from
FEWEST = 3               # fewer than this is not a row: the home page starts with its deals instead
FILL_SHOPS = 3           # "Cheapest of 3 shops" is the least a card without a stronger reason can say
# The most of one kind in the row, while there are others to show.
MOST = {"game": 4, "kind": 3, "set": 2, "shop": 4}

RRP_LEAST = Decimal("0.05")    # under the RRP by this much is worth saying
RRP_MOST = Decimal("0.50")     # by more than this the RRP is likelier wrong than the price is good


class Pick:
    __slots__ = ("product", "summary", "why", "amount", "percent", "shops", "notice")

    def __init__(self, product, summary, why, shops, amount=None, percent=None):
        self.product, self.summary, self.why, self.shops = product, summary, why, shops
        self.amount, self.percent = amount, percent
        self.notice = False      # the first card with Amazon's price: Amazon's notice goes under the row once

    @property
    def amazon(self):
        return self.listing.retailer.source_type == Retailer.Source.AMAZON

    @property
    def listing(self):
        return self.summary.best


def ours(retailer):
    """Whether ``retailer`` is one of the three the row is for."""
    return retailer.source_type in MARKETS or retailer.slug == ZATU


def under_rrp(product, price):
    """(pounds, percent) the delivered ``price`` is under the RRP, or None when it is not, or by too much to believe."""
    known = product.rrp_now
    if known is None or not known[0] or price >= known[0]:
        return None
    rrp = Decimal(known[0])
    share = (rrp - price) / rrp
    if not RRP_LEAST <= share <= RRP_MOST:
        return None
    return rrp - price, int((share * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def may_show(product, summary):
    """Whether the price passes the rules every deal on the site passes (the module's docstring), and is at one of the
    three. Reads nothing: ``product`` as deal_candidates gives it is enough."""
    best = summary.best
    return not (best is None or not ours(best.retailer) or best.availability != Listing.Availability.IN_STOCK
                or not best.delivery_known or best.check_is_old or summary.suspect or summary.held_back
                or summary.cheaper_preorder or product.dear or offers.refused_now(product.name))


def pick_for(product, summary):
    """The Pick for ``product`` (with its list fields), or None when there is no picture or nothing to say for it."""
    from catalogue.fair_price import GOOD_PRICE

    if not may_show(product, summary) or not product.image_src:
        return None
    best = summary.best
    shops = len({offer.retailer_id for offer in product.offers
                 if offer.availability == Listing.Availability.IN_STOCK and offer.delivery_known})
    if shops < 2:
        return None   # cheapest of one says nothing
    if summary.low_deal:
        return Pick(product, summary, "low", shops, percent=summary.under)
    if (summary.percent or 0) >= offers.DEAL_PERCENT and summary.second:
        return Pick(product, summary, "saving", shops, amount=summary.saving, percent=summary.percent)
    under = under_rrp(product, best.delivered_price)
    if under:
        return Pick(product, summary, "rrp", shops, amount=under[0], percent=under[1])
    if best.retailer.source_type != Retailer.Source.AMAZON and product.price_band and product.price_band >= GOOD_PRICE:
        return Pick(product, summary, "good", shops)
    return Pick(product, summary, "cheapest", shops) if shops >= FILL_SHOPS else None


def choose(picks, demand):
    """At most SHOWN of ``picks``: those with a reason beyond being cheapest first, the most looked at first in each,
    keeping to MOST until there is nothing else left to show."""
    ranked = sorted(picks, key=lambda pick: (pick.why == "cheapest", -demand.get(pick.product.pk, 0),
                                             -pick.summary.strength, pick.product.name))
    rows, spare, seen = [], [], Counter()
    for pick in ranked:
        product = pick.product
        keys = [("game", product.game_id), ("kind", product.product_type), ("shop", pick.listing.retailer_id)]
        if product.product_set_id:
            keys.append(("set", product.product_set_id))
        if any(seen[key] >= MOST[key[0]] for key in keys):
            spare.append(pick)
            continue
        seen.update(keys)
        rows.append(pick)
        if len(rows) == SHOWN:
            return rows
    return (rows + spare)[:SHOWN]


def with_amazon(products):
    """``products`` as the product page compares them: where Amazon's current delivered price beats every shop's, a copy
    of the product with Amazon's offer first. The products given are shared with the other lists and stay as they are.
    One query."""
    rows = Listing.objects.filter(
        retailer__source_type=Retailer.Source.AMAZON, retailer__is_active=True, retailer__closed_since__isnull=True,
        is_active=True, availability=Listing.Availability.IN_STOCK, delivery_known=True,
        last_checked__gte=amazon_shown_cutoff(), sanity__in=Listing.COUNTED,
    ).select_related("retailer").order_by("-delivered_price")
    amazon = {row.product_id: row for row in rows}   # the cheapest is the last of each, so the one kept
    found = []
    for product in products:
        row = amazon.get(product.pk)
        if row is not None and product.offers and row.delivered_price < product.offers[0].delivered_price:
            product, shops = copy.copy(product), product.offers
            product.offers = [row, *shops]
        found.append(product)
    return found


def summary_of(product, lows):
    """offers.summarise, without the record of daily prices when Amazon's is the price (the module's docstring)."""
    return offers.summarise(product, {} if product.offers[0].retailer.source_type == Retailer.Source.AMAZON else lows)


def build(candidates=None):
    from web import views

    if not FeaturedSettings.current().rips_picks:
        return []
    products = (candidates or views.deal_candidates)()
    lows = views.lows_for(candidates, products)
    allowed = [(product, summary) for product, summary in
               ((product, summary_of(product, lows)) for product in with_amazon(products)
                if product.offers and ours(product.offers[0].retailer))
               if may_show(product, summary)]
    if len(allowed) < FEWEST:
        return []
    demand = popularity.product_demand([product.pk for product, _ in allowed])
    allowed.sort(key=lambda row: (-demand.get(row[0].pk, 0), -row[1].strength, row[0].name))
    # The picture, type, set and RRP are read for the most looked at alone, with the fields the cards show.
    rows, = views.with_list_fields(allowed[:LOOKED_AT])
    picks = [pick for pick in (pick_for(product, summary_of(product, lows)) for product, _ in rows) if pick]
    if len(picks) < FEWEST:
        return []
    chosen = choose(picks, demand)
    for pick in [pick for pick in chosen if pick.amazon][:1]:
        pick.notice = True
    return chosen


def current(fresh=False, candidates=None):
    """[Pick] for the home page, cached like its other lists and built ahead by the jobs (web.warming)."""
    from catalogue.signals import PICKS_CACHE_KEY
    from web import views

    return listcache.get_or_build(PICKS_CACHE_KEY, lambda: build(candidates), fresh=fresh,
                                  since=views.read_since(candidates))
