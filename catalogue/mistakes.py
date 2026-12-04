"""
Possible pricing mistakes: a UK shop's price that is far too low on what is very likely the right product.

The owner, 4 Dec 2026: "Is there a way to find a product that is probably so accidentally discounted that it was a
mistake and put that in the admin". Offered the list alone or with a notice, he chose "List, plus tell my phone".

The site already doubts a price far under the other shops, under the shop's own last good price or under the usual
range of its kind (catalogue/sanity.py), and lists it on Things to check. That list mixes a shop's own mistake with a
wrong match (a single pack filed as a box), and reads as a chore. This picks the first kind out of what is held
already, with no read of any shop:

* a UK shop we read (never eBay or Amazon, whose prices come from a search), a current price, in stock or on
  pre-order, on a product that is on the site;
* doubted or kept out for being low (its sanity_ratio, the price over what it was measured against, is under 1);
* the right product for sure: the shop gives our barcode for it, or the same link had a good price before
  (Listing.last_ok_price) and is now at most DROP of it. A link that was always this cheap is a wrong match, and a
  new link with no barcode proves nothing;
* and the shop's own words do not say otherwise (wrong_product). The owner, 4 Dec 2026, of the first notice, which
  named two booster pack pages filed under booster boxes: "Ones a booster box ones a booster pack quite clearly".
  Both had our barcode: a shop puts the box's barcode on the single pack cut from it, and a barcode is how the page
  was filed under the box in the first place, so a barcode alone proves nothing about the kind. A page whose title
  or address plainly names another kind of product, another set's code or another language is a wrong match, and
  on the barcode alone a box, a pack, an Elite Trainer Box or a bundle must be named as that by the shop.

It can only say probably: a real clearance looks the same, and a shop often cancels an order placed at a mistaken
price. Nothing here shows on the site. The owner's This price is right (sanity.trust) makes it count, and it then
shows as the deal it is; Hide takes the listing off. Either takes it off this list, as the shop putting the price
right does.

The notice (tell): the reader looks every LOOK_EVERY and tells the owner of the ones not told about yet, at most
MOST_A_DAY times in a day, each notice covering all that are new. The push says only how many, as every push does
(catalogue/notify.py: anyone who guesses the topic can read it); the email names each with its prices and links.
What was told is kept in WorkerState.notices, by listing and price, so a listing is told of again only at a new
price. RIPRAPTOR_CRAWL_PUSHES=0, the switch for the reader's other notices, turns this one off too; the list stays.
"""

import logging
from datetime import datetime, timedelta
from decimal import Decimal
from statistics import median

from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from . import notify
from .models import Listing, WorkerState
from .pricing import MARKETPLACES

logger = logging.getLogger(__name__)

DROP = Decimal("0.70")          # "dropped": now at most this share of the link's last good price
ROWS = 50                       # the page lists this many, the newest first
CANDIDATES = 500                # the newest verdicts looked at: each costs a read of the shop's words, none a query
SALE_ROWS = 5                   # this many at one shop at once reads as a sale, and the row says so
LOOK_EVERY = timedelta(minutes=10)
MOST_A_DAY = 4                  # notices in any 24 hours
KEY = "pricing-mistakes"        # in WorkerState.notices: {"sent": [when], "told": {listing: price}}
SUBJECT = "Possible pricing mistake"
PATH = notify.CHECKS_PATH + "#pricing-mistakes"


def doubted_low():
    """Shop prices the site doubts or keeps out for being low, on products that are on the site, that why_sure could
    call the right product: the database hands back only those with an earlier good price they have fallen well
    under, or with a barcode on both sides. Most low prices kept out are wrong matches with neither, hundreds or
    thousands of them, and loading each with its product to find the few made the page and the reader wait."""
    fell = Q(last_ok_price__gt=0, price__lt=F("last_ok_price"))
    barcodes = Q(shop_ean__gt="", product__ean__gt="")
    return (Listing.objects.current()
            .filter(availability__in=Listing.BUYABLE, product__is_active=True, product__game__is_active=True,
                    sanity__in=(Listing.Sanity.DOUBTFUL, Listing.Sanity.EXCLUDED), sanity_ratio__lt=1, price__gt=0)
            .filter(fell | barcodes)
            .exclude(retailer__source_type__in=MARKETPLACES))


def address_words(url):
    """The words of a shop page's address after the site's name: ".../products/glorious-victors-booster-pack" reads
    "products glorious victors booster pack". A shop that changes a page's title often leaves its address."""
    try:
        path = unquote(urlsplit(url or "").path)
    except ValueError:
        return ""
    return " ".join(path.replace("/", " ").replace("-", " ").replace("_", " ").split())


def wrong_product(listing):
    """Why the shop's page is plainly not our product, in words, or "": its title or its address names another kind
    of product (a booster pack against our booster box), only another set's code, or another language
    (autopilot.contradiction, the rule that hides a wrong match)."""
    from . import autopilot

    for words in (listing.title, address_words(listing.url)):
        why = autopilot.contradiction(listing.product, words)
        if why:
            return why
    return ""


def names_our_kind(listing):
    """Whether the shop names the product as the kind ours is, in its title or its address, when ours is a kind a
    name states plainly (autopilot.CLEAR_KINDS: a box, a pack, an Elite Trainer Box, a bundle). True for every other
    kind, where shops' words vary too much to ask it ("Box Set", "Gift Set", "Display")."""
    from . import autopilot
    from .classify import says_kind

    ours = listing.product.product_type
    if ours not in autopilot.CLEAR_KINDS:
        return True
    return any(says_kind(words, ours) for words in (listing.title, address_words(listing.url)) if words)


def why_sure(listing):
    """Why ``listing`` is the right product for sure ("barcode", "dropped"), or "" when nothing says so or the
    shop's own words say it is another product (wrong_product)."""
    from .importers import ean_key, valid_gtin

    if wrong_product(listing):
        return ""
    last = listing.last_ok_price
    if last and last > 0 and listing.price <= last * DROP:
        return "dropped"
    ours, theirs = listing.product.ean, listing.shop_ean or ""
    if ours and theirs and valid_gtin(theirs) and ean_key(ours) == ean_key(theirs) and names_our_kind(listing):
        return "barcode"
    return ""


def found(limit=ROWS):
    """The possible pricing mistakes now, the newest verdict first: listings (each with its product and shop), each
    given ``sure`` (why_sure), ``others`` (what the other UK shops charge delivered, their median, or None),
    ``others_count``, ``usual`` (that, else the link's last good price), ``under`` (how far under it, a whole
    percent) and ``sale`` (SALE_ROWS or more at its shop at once). Two queries."""
    rows = []
    for row in (doubted_low().select_related("product__game", "product__product_set", "retailer")
                .defer("product__search_text").order_by("-sanity_at", "-pk")[:CANDIDATES]):
        row.sure = why_sure(row)
        if row.sure:
            rows.append(row)
    if not rows:
        return []
    peers = {}
    others = (Listing.objects.buyable()
              .filter(product_id__in={row.product_id for row in rows}, sanity=Listing.Sanity.OK, delivery_known=True)
              .exclude(retailer__source_type__in=MARKETPLACES).order_by()
              .values_list("product_id", "retailer_id", "delivered_price"))
    for product_id, retailer_id, delivered in others:
        peers.setdefault(product_id, []).append((retailer_id, delivered))
    at_shop = {}
    for row in rows:
        at_shop[row.retailer_id] = at_shop.get(row.retailer_id, 0) + 1
    for row in rows:
        prices = [price for retailer_id, price in peers.get(row.product_id, ()) if retailer_id != row.retailer_id]
        row.others = Decimal(median(prices)).quantize(Decimal("0.01")) if prices else None
        row.others_count = len(prices)
        # Like against like: the other shops' delivered prices against this one's, else its own item prices.
        now, row.usual = (row.shown_price, row.others) if row.others else (row.price, row.last_ok_price)
        row.under = int((1 - now / row.usual) * 100) if row.usual and row.usual > 0 else None
        row.sale = at_shop[row.retailer_id] >= SALE_ROWS
    return rows[:limit] if limit else rows


def line(row):
    """One mistake in words, for the email: the product, the price and shop, what it is measured against, links."""
    parts = [f"{row.product.name}: £{row.shown_price} at {row.retailer.name}"]
    if row.others:
        parts.append(f"other shops about £{row.others}")
    if row.last_ok_price:
        parts.append(f"was £{row.last_ok_price} at this shop")
    if row.under is not None:
        parts.append(f"{row.under}% under")
    return f"{', '.join(parts)}.\n{row.url}\n{notify.link_for(row.product.get_absolute_url())}"


def tell(now=None, opener=None):
    """Tell the owner of the possible pricing mistakes not told about yet: one notice for all that are new, at most
    MOST_A_DAY in 24 hours. Returns how many it told of (0 when there is none new, the day's notices are spent, the
    reader's notices are switched off or nothing can be sent: they are then told of at the next notice). What was told is remembered by listing and
    price, and forgotten once the listing is no longer on the list."""
    now = now or timezone.now()
    rows = found(limit=None)
    with transaction.atomic():
        state = WorkerState.load()
        notices = dict(state.notices or {})
        kept = notices.get(KEY) if isinstance(notices.get(KEY), dict) else {}
        told = {key: price for key, price in (kept.get("told") or {}).items()
                if key in {str(row.pk) for row in rows}}
        sent = []
        for when in kept.get("sent") or []:
            try:
                if now - datetime.fromisoformat(when) < notify.ONCE_EVERY:
                    sent.append(when)
            except (TypeError, ValueError):
                continue
        new = [row for row in rows if told.get(str(row.pk)) != str(row.price)]
        can = (bool(new) and len(sent) < MOST_A_DAY and settings.RIPRAPTOR_CRAWL_PUSHES
               and (notify.can_push() or notify.can_email()))
        if can:
            told.update({str(row.pk): str(row.price) for row in new})
            sent.append(now.isoformat())
        # Written only when it changes: a reader with nothing to tell leaves the row as it was.
        if (sent, told) != (kept.get("sent") or [], kept.get("told") or {}):
            notices[KEY] = {"sent": sent, "told": told}
            WorkerState.objects.filter(pk=state.pk).update(notices=notices)
    if not can:
        return 0
    title = SUBJECT if len(new) == 1 else f"{len(new)} possible pricing mistakes"
    detail = ("A UK shop's price is far below the other shops or its own last price, on what is very likely the right "
              "product. It may be a mistake, or a real clearance. Shops often cancel orders at a mistaken price.\n\n"
              + "\n\n".join(line(row) for row in new[:ROWS]))
    notify.owner(title, title, PATH, detail, now=now, once_a_day=False, link_label="Open Things to check",
                 tags="moneybag", opener=opener)
    logger.info("Told the owner of %d possible pricing mistake%s", len(new), "" if len(new) == 1 else "s")
    return len(new)
