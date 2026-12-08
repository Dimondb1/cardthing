"""
Finding a product by its barcode or a shop's stock code (SKU). The owner, 7 Dec 2026: "You should be able to search by
barcode and sku. Also add a barcode scan button to the search".

A barcode is the number under the bars on the box (8, 12, 13 or 14 digits, typed with or without spaces): it finds the
product that carries it as ours (Product.ean) or that a shop sells under it (Listing.shop_ean), compared without leading
zeros, since a 12-digit UPC is a 13-digit EAN with its zero dropped. The search box's scan button reads one with the
phone's camera (web/static/js/scan.js) and searches for it.

A SKU is a shop's own code for a product ("POK85951", "290-85951"), kept from its feed or page on each read
(Listing.shop_sku): one search word that is a shop's code, compared without spaces, punctuation or capitals.

Only a listing that is shown counts, so a wrong match that was hidden never ties a code to a product.
"""

import re

BARCODE_LENGTHS = (8, 12, 13, 14)
BARCODE_LONGEST = 14
BARCODE_TYPED = re.compile(r"[\d\s-]+")
SKU_LEAST = 4   # a shorter code is a word


def sku_key(text):
    """A stock code as it is compared: lower case, letters and digits only."""
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def barcode(query):
    """The digits of ``query`` when the whole of it is a barcode, else ""."""
    text = (query or "").strip()
    if not BARCODE_TYPED.fullmatch(text):
        return ""
    digits = re.sub(r"\D", "", text)
    return digits if len(digits) in BARCODE_LENGTHS else ""


def barcode_forms(digits):
    """Every way the same barcode is written: with each number of leading zeros up to 14 digits."""
    key = digits.lstrip("0")
    return [key.zfill(length) for length in range(len(key), BARCODE_LONGEST + 1)] if key else []


def by_barcode(digits, queryset):
    """[pk, ...] of the products of ``queryset`` with this barcode, ours first."""
    from django.db.models import Q

    forms = barcode_forms(digits)
    if not forms:
        return []
    # Its own barcode, or one of its others (one for each market: the UK and the US Delta Reign pack).
    ours = list(queryset.filter(Q(ean__in=forms) | Q(other_barcodes__key=digits.lstrip("0"), other_barcodes__refused=False))
                .values_list("pk", flat=True).distinct())
    shops = queryset.filter(Q(listings__shop_ean__in=forms, listings__is_active=True)).exclude(pk__in=ours)
    return ours + list(shops.values_list("pk", flat=True).distinct())


def by_sku(query, queryset):
    """[pk, ...] of the products of ``queryset`` a shop sells under the stock code ``query``, when it is one word."""
    text = (query or "").strip()
    key = sku_key(text)
    if len(text.split()) != 1 or len(key) < SKU_LEAST:
        return []
    return list(queryset.filter(listings__shop_sku_key=key, listings__is_active=True)
                .values_list("pk", flat=True).distinct())
