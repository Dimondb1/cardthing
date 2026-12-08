"""
A shop's price moved from one of our products to another, by the owner or by a rule that knows more than the title
says (another language, catalogue/language_move.py; a display or case of several, catalogue/multiples.py; another
product he picked), and what keeps it there.

The title rules judge a page by its title alone, every read and every hour, and would send a moved price straight
back: a Japanese box whose eBay title does not say Japanese reads as the English one, and a display of six decks whose
title is the single deck's reads as the single. So a move is remembered (CheckAnswer.Kind.MOVE, with Undo under Sorted
for you) and, while it stands:

* the price is "placed" on the product it moved to (placed): the hourly tidy (tidy_listings) does not judge it by its
  title or address, a shop's read brings the page to that product before its barcode or name is looked at and does
  not refuse it for what its title leaves out (importers.apply_offers), and eBay's search keeps the item there
  (ebay.iter_ebay_offers);
* the product it left never takes the same eBay item again (refused_items): its next search looks for another;
* the two products are kept apart (CheckAnswer.Kind.APART), so the duplicate finder never pairs or merges them.

Undo puts the price back, lifts all three, and takes a product made for the move off the site when it holds no other
price.
"""

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from . import judge, owner_edits, sanity
from .models import CheckAnswer, Listing, Product, Retailer

MOVE = CheckAnswer.Kind.MOVE


class Refused(Exception):
    """A rule says no. The message is the sentence the owner reads."""


def standing():
    """The moves that stand: not undone, their price and the product it went to still there. In no order."""
    return (CheckAnswer.objects.filter(kind=MOVE, undone_at__isnull=True, listing__isnull=False, other__isnull=False)
            .order_by())


def placed(retailer=None):
    """{listing pk: product pk} of the prices a standing move put on the product they are on now. One query."""
    rows = standing().filter(listing__product_id=F("other_id"))
    if retailer is not None:
        rows = rows.filter(listing__retailer=retailer)
    return dict(rows.values_list("listing_id", "other_id"))


def placed_links(retailer):
    """{link key: product pk} for the pages of ``retailer`` a standing move placed, for a read to bring each page to
    its product before anything else is looked at."""
    from .importers import link_key

    rows = standing().filter(listing__retailer=retailer, listing__product_id=F("other_id"))
    return {link_key(url): product for url, product in rows.values_list("listing__url", "other_id")}


def ebay_items():
    """({(product pk, eBay item id)} the product must never take again, {(product pk, item id)} placed on a product),
    from the standing moves of eBay prices."""
    refused, kept = set(), set()
    for home, there, note in standing().filter(listing__retailer__source_type=Retailer.Source.EBAY).values_list(
            "product_id", "other_id", "undo_note"):
        item = (note or {}).get("ebay_item")
        if item:
            if home:
                refused.add((home, item))
            kept.add((there, item))
    return refused, kept


def amazon_id(listing):
    from .amazon import asin_of

    return asin_of(listing.url) if listing.retailer.source_type == Retailer.Source.AMAZON else ""


def ebay_id(listing):
    from .ebay import item_id_of

    return (item_id_of(listing.url) or "") if listing.retailer.source_type == Retailer.Source.EBAY else ""


def carry(listing, target, *, why, made=False, by_owner=True, trust=False, note=None):
    """Move ``listing`` to ``target`` inside the caller's transaction and return what its answer holds besides what
    the caller knows: {"other", "undo_note"}. The two products are kept apart. Raises Refused."""
    home = listing.product
    if target.pk == home.pk:
        raise Refused(f"The price is on {home.name} already.")
    if not target.is_active:
        raise Refused(f"{target.name} is not shown on the site, so no price can move to it.")
    try:
        owner_edits.move_listing(listing, target)
    except owner_edits.Refused as refused:
        raise Refused(str(refused)) from refused
    if trust:
        sanity.trust(listing)
    asin = amazon_id(listing)
    if asin:
        # Amazon's item goes with its price: the product it left is looked up afresh.
        Product.objects.filter(pk=home.pk, amazon_asin=asin).update(amazon_asin="", amazon_checked_at=timezone.now())
        Product.objects.filter(pk=target.pk, amazon_asin="").update(amazon_asin=asin)
    apart = None
    if not CheckAnswer.objects.filter(kind=CheckAnswer.Kind.APART, undone_at__isnull=True,
                                      product__in=(home, target), other__in=(home, target)).exists():
        apart = CheckAnswer.objects.create(
            kind=CheckAnswer.Kind.APART, by_owner=by_owner, product=home, other=target,
            what=f"{target.name} is not {home.name}"[:300], why=why[:300])
    return {"other": target, "undo_note": {"made": made, "asin": asin, "ebay_item": ebay_id(listing),
                                           "apart": apart.pk if apart is not None else None, **(note or {})}}


def said(listing, home, target):
    return f"Moved {listing.retailer.name}'s price for {home.name} to {target.name}"[:300]


def move(listing, target, *, why, made=False, by_owner=True, trust=False, note=None):
    """Move ``listing`` to the product ``target`` and remember it. ``made`` says the product was made for this move;
    ``trust`` counts the price on its new product as This price is right does (the owner has said what it is).
    Returns the answer kept. Raises Refused, with nothing changed."""
    home = listing.product
    with transaction.atomic():
        fields = carry(listing, target, why=why, made=made, by_owner=by_owner, trust=trust, note=note)
        answer = CheckAnswer.objects.create(
            kind=MOVE, by_owner=by_owner, listing=listing, product=home, price=listing.price,
            title=(listing.title or "")[:300], what=said(listing, home, target), why=why[:300], **fields)
    if by_owner:
        # Claude is not asked about this price on the product it left: the owner said it is another product.
        judge.note_owner(f"offer:{listing.pk}", "different")
    return answer


def undo(answer):
    """Put the price back on the product it left; a product made for it that holds no other price comes off the
    site, and the two may be paired as duplicates again. Returns the message, or "" when it can no longer be undone."""
    listing, home, there = answer.listing, answer.product, answer.other
    if listing is None or home is None or there is None or not home.is_active:
        return ""
    listing = Listing.objects.select_related("retailer", "product").filter(pk=listing.pk).first()
    if listing is None or listing.product_id != there.pk:
        return ""
    # Judged afresh where it goes back, as it was before the move.
    Listing.objects.filter(pk=listing.pk).update(trusted_price=None, trusted_at=None)
    try:
        owner_edits.move_listing(listing, home)
    except owner_edits.Refused:
        return ""
    note = answer.undo_note or {}
    if note.get("asin"):
        Product.objects.filter(pk=there.pk, amazon_asin=note["asin"]).update(amazon_asin="")
        Product.objects.filter(pk=home.pk, amazon_asin="").update(amazon_asin=note["asin"])
    if note.get("apart"):
        CheckAnswer.objects.filter(pk=note["apart"], undone_at__isnull=True).update(undone_at=timezone.now())
    off = ""
    if note.get("made") and not Listing.objects.filter(product=there).exists():
        Product.objects.filter(pk=there.pk).update(is_active=False, updated_at=timezone.now())
        off = f" {there.name}, made for it, is off the site again."
    return f"Undone: {listing.retailer.name}'s price is back on {home.name}.{off}"
