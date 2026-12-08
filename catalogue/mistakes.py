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
from .models import Listing, PricingMistake, WorkerState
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
    from . import autopilot, matching

    for words in (listing.title, address_words(listing.url)):
        why = autopilot.contradiction(listing.product, words)
        if why:
            return why
    # Sold as another unit than ours: one box where ours is the set of four (matching.unit_conflict).
    return matching.sold_as_another_unit(listing.product.name, listing.title)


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


# Words a shop adds that name nothing: how many there are ("all 4"), and what they are put in ("set of").
SAYS_NOTHING = {"all", "of", "set", "the", "and", "with", "sealed", "new", "uk", "english"}


def page_words(url):
    """The words of the last part of a shop page's address: ".../collections/x/products/glorious-victors-booster-box"
    reads "glorious victors booster box", the page's own name and not the shop's folders."""
    words = address_words(url).split()
    try:
        last = unquote(urlsplit(url or "").path).rstrip("/").rsplit("/", 1)[-1]
    except ValueError:
        return ""
    return " ".join(last.replace("-", " ").replace("_", " ").split()) if words else ""


def nothing_more(word, ours, game):
    """Whether a word the shop added is ours in another form, or a word that names nothing (a kind of product, its
    plural): "boxes" read as "boxe" is "box", which names no product of its own."""
    from . import matching

    forms = {word, word[:-1]} if len(word) > 3 and word.endswith(("e", "s")) else {word}
    return any(form in ours or not matching.naming_words(form, game) for form in forms)


def names_ours(listing):
    """Whether the shop's own words name our product and nothing else: the shop's title (else its page's address)
    names no thing our name does not, or names every word of ours (matching.score at AUTO_LINK, the mark a name
    alone must reach to join a product). A shop adds its game's name, an edition or a count to ours ("YuGiOh ...
    (1st Edition) Booster Box"), or leaves words of ours out ("(24 Count)", "Prismatic Evolutions"): both are ours.
    A page for another thing names something ours does not: "Twin Suns Deck - Master and Apprentice", one deck, on
    our "Twin Suns Deck Display (All 4 Decks)".

    The owner, 4 Dec 2026, of that notice, the third that named another product: "One is a 4 pack one is 2. Why are
    we still getting these". A barcode and a price that fell had each been taken as proof. Neither is: a shop puts
    one barcode on a display and on each deck of it, and a link that moves from the display's page to a deck's
    "falls" by three quarters. A real mistake on a page whose title names something more is missed here; it is
    still doubted on the site and listed on Wrong links."""
    from . import matching

    name, game = listing.product.name, listing.product.game.slug
    ours = matching.naming_words(name, game)
    for words in (listing.title, page_words(listing.url)):
        said = matching.shop_title(words) if words else ""
        theirs = matching.naming_words(said, game) if said else set()
        if not theirs:
            continue
        more = {word for word in theirs - ours if word not in SAYS_NOTHING and not nothing_more(word, ours, game)}
        if not more or matching.score(name, said, game) >= matching.AUTO_LINK:
            return True
    return False


def why_sure(listing):
    """Why ``listing`` is the right product for sure ("barcode", "dropped"), or "" when nothing says so, the shop's
    own words say it is another product (wrong_product) or are not our name (names_ours)."""
    from .importers import ean_key, valid_gtin

    if wrong_product(listing) or not names_ours(listing):
        return ""
    last = listing.last_ok_price
    if last and last > 0 and listing.price <= last * DROP:
        return "dropped"
    from .barcodes import holds

    ours, theirs = listing.product.ean, listing.shop_ean or ""
    if (ours and theirs and valid_gtin(theirs) and (ean_key(ours) == ean_key(theirs) or holds(listing.product, theirs))
            and names_our_kind(listing)):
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


def how_ended(record, listing):
    """Why a mistake is no longer on the list, from the listing as it is now: the owner hid it, the shop put the
    price up, it sold out at that price, the owner said the price is right, or it is simply gone (no longer read,
    off the site, or the shop's words now say another product)."""
    Ended = PricingMistake.Ended
    if listing is None:
        return Ended.GONE
    if not listing.is_active:
        return Ended.HIDDEN
    if listing.price > record.price:
        return Ended.CORRECTED
    if listing.availability not in Listing.BUYABLE:
        return Ended.SOLD_OUT
    if listing.trusted_price is not None and listing.trusted_price == listing.price:
        return Ended.TRUSTED
    return Ended.GONE


def keep_record(rows, now):
    """Write down each mistake in ``rows`` (found, all of them) not yet on record, and end the record of each one
    no longer among them, saying how (how_ended). One open record a listing. Three queries at most beside the
    writes, and none for a list that has not changed since the last look."""
    standing = {record.listing_id: record for record in PricingMistake.objects.filter(ended_at__isnull=True)}
    listed = {row.pk for row in rows}
    new = [PricingMistake(listing=row, product_id=row.product_id, retailer_id=row.retailer_id, price=row.price,
                          usual=row.usual, spotted_at=now)
           for row in rows if row.pk not in standing]
    if new:
        PricingMistake.objects.bulk_create(new)
    over = [record for listing_id, record in standing.items() if listing_id not in listed]
    if over:
        listings = {listing.pk: listing for listing in
                    Listing.objects.filter(pk__in=[record.listing_id for record in over if record.listing_id])}
        for record in over:
            record.ended, record.ended_at = how_ended(record, listings.get(record.listing_id)), now
        PricingMistake.objects.bulk_update(over, ["ended", "ended_at"])
    return len(new), len(over)


def tally():
    """The record in figures: how many were spotted and since when, how many shops were told, and how each ended.
    None before the first. One query."""
    from django.db.models import Count, Min, Q

    Ended = PricingMistake.Ended
    found = PricingMistake.objects.aggregate(
        spotted=Count("pk"), since=Min("spotted_at"), told=Count("pk", filter=Q(told_at__isnull=False)),
        corrected=Count("pk", filter=Q(ended=Ended.CORRECTED)), sold_out=Count("pk", filter=Q(ended=Ended.SOLD_OUT)),
        told_corrected=Count("pk", filter=Q(ended=Ended.CORRECTED, told_at__isnull=False)),
    )
    return found if found["spotted"] else None


def earlier(limit=30):
    """The mistakes that have ended, the latest first, each with its product and shop. One query."""
    return list(PricingMistake.objects.filter(ended_at__isnull=False).select_related("product", "retailer")
                .order_by("-ended_at", "-pk")[:limit])


# Telling the shop -------------------------------------------------------------------------------------------------
# Free, and never without the owner: each email is drafted for him to read and change on Things to check, and goes
# only when he presses send (the owner, 4 Dec 2026: "I want to review any at first before they are sent"). It goes the
# way every shop email goes (inbox/outreach.py): from his address, to the shop's business address he saved, never to a
# shop marked Do not email, within the day's limit, ending with the line on how to ask for no more.

SUBJECT_MOST, BODY_MOST = 200, 5000


def pounds(amount):
    return f"£{amount:,.2f}"


def shop_draft(row, store=None):
    """(subject, message, ending) of the heads-up for ``row`` (a row of found): the wording filled in with the
    shop's own title and price, and the sign-off and opt-out line that are added after the message."""
    from content import service as copy

    values = {
        "shop": row.retailer.name, "site_url": settings.RIPRAPTOR_SITE_URL, "url": row.url,
        "product": " ".join((row.title or row.product.name).split()), "price": pounds(row.price),
        "was": (copy.get("outreach.mistake.was", store=store, last=pounds(row.last_ok_price))
                if row.last_ok_price and row.last_ok_price > row.price else ""),
        # get() trims, and the sentence follows another on the same line.
        "others": (" " + copy.get("outreach.mistake.others", store=store, usual=pounds(row.others))
                   if row.others else ""),
    }
    ending = "\n\n".join(part for part in (copy.get("outreach.signoff", store=store, **values),
                                           copy.get("outreach.optout", store=store)) if part)
    return (copy.get("outreach.mistake.subject", store=store, **values)[:SUBJECT_MOST],
            copy.get("outreach.mistake.body", store=store, **values), ending)


def for_page(store=None):
    """What Things to check shows: {"rows", "tally", "earlier", "sending"}. Each row of found() carries ``record``
    (its PricingMistake, or None before the reader has looked) and ``tell``: {"state"} of "told", "no" (the shop
    asked not to be emailed), "address" (none saved, with ``contact_url`` to add one) or "ready" with the draft
    (``to``, ``subject``, ``body``, ``ending``, ``mailto``). ``sending`` is why the site cannot send it itself, or
    "". The same few queries however many rows."""
    from django.urls import reverse

    from content import service as copy
    from inbox import outreach, sending
    from inbox.models import ShopContact

    rows = found()
    store = copy.load_all() if store is None and rows else store   # read once, not for every sentence of every draft
    records = {record.listing_id: record for record in
               PricingMistake.objects.filter(ended_at__isnull=True, listing_id__in=[row.pk for row in rows])} if rows else {}
    contacts = {contact.retailer_id: contact for contact in
                ShopContact.objects.filter(retailer_id__in={row.retailer_id for row in rows})} if rows else {}
    for row in rows:
        row.record, contact = records.get(row.pk), contacts.get(row.retailer_id)
        if row.record is not None and row.record.told_at:
            row.tell = {"state": "told"}
        elif contact is not None and not outreach.can_email(contact):
            row.tell = {"state": "no"}
        elif contact is None or not contact.email:
            row.tell = {"state": "address", "contact_url": (
                reverse("admin:inbox_shopcontact_change", args=[contact.pk]) if contact is not None
                else reverse("admin:inbox_shopcontact_changelist"))}
        else:
            subject, body, ending = shop_draft(row, store)
            row.tell = {"state": "ready", "to": contact.email, "subject": subject, "body": body, "ending": ending,
                        "mailto": outreach.mailto(contact.email, subject, f"{body}\n\n{ending}")}
    return {"rows": rows, "tally": tally(), "earlier": earlier(), "sending": sending.why_not() if rows else ""}


def tell_shop(row, subject, body, now=None, myself=False, store=None):
    """Send the heads-up the owner read, as he left it, to the shop of ``row`` (a row of found), and write it down:
    an email to the shop (OutreachEmail) and ``told_at`` on the mistake's record. With ``myself`` nothing is sent:
    he sent it from his own mail app and it is only written down. Returns the address. Raises sending.SendError,
    worded for the owner, when nothing was sent and nothing is written down."""
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email

    from inbox import outreach, sending
    from inbox.models import ShopContact

    now = now or timezone.now()
    subject, body = " ".join((subject or "").split())[:SUBJECT_MOST], (body or "").strip()[:BODY_MOST]
    if not subject or not body:
        raise sending.SendError("The email needs a subject and a message, so nothing was sent.")
    contact, _made = ShopContact.objects.get_or_create(retailer=row.retailer)
    if not outreach.can_email(contact):
        raise sending.SendError(f"{contact} asked not to be emailed, so nothing was sent.")
    try:
        validate_email(contact.email)
    except ValidationError:
        raise sending.SendError(f"{contact} has no email address saved, so nothing was sent.") from None
    record = PricingMistake.objects.filter(listing=row, ended_at__isnull=True).first()
    if record is not None and record.told_at:
        raise sending.SendError(f"{contact} was told about this one already, so nothing was sent.")
    if not myself:
        why = sending.why_not()
        if why:
            raise sending.SendError(why)
        if not sending.room_today(now=now):
            raise sending.SendError("Today's limit is reached, so nothing was sent. It is on the Sending page, and "
                                    "tomorrow starts again.")
        _subject, _body, ending = shop_draft(row, store)
        sending.send(contact.email, subject, f"{body}\n\n{ending}")
    with transaction.atomic():
        outreach.mark_sent(contact, outreach.MISTAKE, subject, now)
        if record is None:
            record = PricingMistake(listing=row, product_id=row.product_id, retailer_id=row.retailer_id,
                                    price=row.price, usual=row.usual, spotted_at=now)
        record.told_at = now
        record.save()
    return contact.email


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
    """The reader's look: the record is brought up to date (keep_record), whatever the notices' switch says, then the
    owner is told of the possible pricing mistakes not told about yet: one notice for all that are new, at most
    MOST_A_DAY in 24 hours. Returns how many it told of (0 when there is none new, the day's notices are spent, the
    reader's notices are switched off or nothing can be sent: they are then told of at the next notice). What was told is remembered by listing and
    price, and forgotten once the listing is no longer on the list."""
    now = now or timezone.now()
    rows = found(limit=None)
    with transaction.atomic():
        keep_record(rows, now)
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
