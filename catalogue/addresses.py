"""
Product addresses the owner pastes: which product an address is now, and where a switched-off page's address
should lead.

Used by Merge two products (web/merge_box.py) and by the product form in Admin, where switching a page off can
send its address to the live page of the same product (the audit of 17 Nov 2026: an address Google had shown
answered not found while the same product was live at another).
"""

import re
from urllib.parse import urlsplit

from .models import Product, ProductAlias

SLUG = re.compile(r"^[-a-zA-Z0-9_]{1,220}$")


PUBLIC = re.compile(r"(?:/|^|\b)games/[-\w]+/[-\w]+/([-a-zA-Z0-9_]{1,220})(?=/|\W|$)")


def slug_of(text):
    """The product address in what the owner pasted: a whole link, a path or the last part alone. "" when it is
    none of these."""
    text = (text or "").strip()
    if not text:
        return ""
    # A product's public address anywhere in what was pasted, with whatever came with it: a full stop, brackets, a note.
    public = PUBLIC.search(text)
    if public:
        return public.group(1).lower()
    path = urlsplit(text).path if "/" in text else text
    parts = [part for part in path.split("/") if part]
    if "products" in parts:
        parts = parts[parts.index("products") + 1:]
    elif len(parts) >= 4 and "games" in parts[:-3]:
        parts = parts[-1:]   # /games/<game>/<kind>/<product>/, a product's address since 4 Dec 2026
    slug = parts[0] if parts else ""
    return slug.lower() if SLUG.match(slug) else ""


def find(text):
    """What an address is now: {"slug", "product", "old"}. ``product`` is the product at that address, on the site
    or switched off; or, for an old address that already leads somewhere, the product it leads to (``old`` True);
    or None when the address is no product at all."""
    slug = slug_of(text)
    found = {"slug": slug, "product": None, "old": False}
    if not slug:
        return found
    products = Product.objects.select_related("game", "product_set")
    found["product"] = products.filter(slug=slug).first()
    if found["product"] is None or not found["product"].is_active:
        alias = ProductAlias.objects.filter(slug=slug, product__is_active=True).values_list("product_id", flat=True).first()
        if alias is not None:
            found["product"], found["old"] = products.get(pk=alias), True
    return found


def send_to(slug, product):
    """Send the address ``slug`` to ``product`` from now on: an old product address, as a merge leaves."""
    ProductAlias.objects.update_or_create(slug=slug, defaults={"product": product})


# Product addresses that carry a shop's name or web address -----------------------------------------------------------
#
# A product's address is made once, from its first shop's title, and never follows a later rename: the hourly tidy
# took "tcgshopuk.co.uk" off "Spirit Warriors Booster Box tcgshopuk.co.uk", and the page stayed at
# /products/spirit-warriors-booster-box-tcgshopukcouk/. Google showed six such pages, and one beginning
# northumbrian-tin-soldier- (the owner, 28 Nov 2026, from Search Console: "Clean up product names that came from a
# shop's listing"). clean_shop_addresses gives each a clean address, and its old one leads there for good, as after a
# merge, so links and search results follow.

# Words of a shop's name or address a mark may run to, at the start or end of an address.
MARK_WORDS = 5


def shop_marks():
    """{address words: (shop name, whether it is the shop's web address)}: each shop's web address as an address
    writes it ("tcgshopukcouk"), and its name ("northumbrian-tin-soldier") when its name is its own
    (matching.own_name_off would take it off a title). One query."""
    from django.utils.text import slugify

    from .matching import _shop_pattern
    from .models import RemovedShop, Retailer

    marks = {}
    for name, website in Retailer.objects.values_list("name", "website"):
        host = RemovedShop.host_of(website)
        if host and "." in host:
            marks[slugify(host)] = (name, True)
        if _shop_pattern(name) is not None:
            marks.setdefault(slugify(name), (name, False))
    return {mark: found for mark, found in marks.items() if mark and len(mark.split("-")) <= MARK_WORDS}


def without_mark(slug, marks):
    """(the address without a shop's mark at its start or end, the shop's name, whether the mark was its web
    address), or ("", "", False) when it carries none or too little would be left (two words at least)."""
    words = slug.split("-")
    for size in range(min(MARK_WORDS, len(words) - 2), 0, -1):
        for mark, rest in (("-".join(words[:size]), words[size:]), ("-".join(words[-size:]), words[:-size])):
            if mark in marks:
                return ("-".join(rest), *marks[mark])
    return "", "", False


def clean_shop_addresses(dry_run=False, log=None):
    """Give every product on the site whose address carries a shop's name or web address a clean one, the old
    address leading to it for good (ProductAlias), and take the shop's name off its name too when it is still
    there. A web address is never part of a product's name (matching.SHOP_ADDRESS); a shop's name is taken off
    only a product that shop lists, as the tidy takes it off names (another shop's product may end in those
    words). A clean address another page already has, or had, is left alone: two pages for one product are a
    duplicate pair for Claude and the owner to settle, never a reason to move one onto the other. Returns how
    many it moved."""
    from django.db import transaction
    from django.utils.text import slugify

    from .classify import tidy_name
    from .matching import own_name_off
    from .models import Listing, RemovedProduct

    marks = shop_marks()
    if not marks:
        return 0
    moved = 0
    for pk, name, slug in Product.objects.filter(is_active=True).values_list("pk", "name", "slug"):
        new_slug, shop, address = without_mark(slug, marks)
        if not new_slug or not (address or Listing.objects.filter(product_id=pk, retailer__name=shop).exists()):
            continue
        new_name = tidy_name(own_name_off(name, shop)) or name
        if slugify(shop) in slugify(new_name).split("-") or len(new_slug) > 220:
            continue
        taken = (Product.objects.filter(slug=new_slug).exists() or ProductAlias.objects.filter(slug=new_slug).exists()
                 or RemovedProduct.objects.filter(slug=new_slug).exists())
        if taken:
            continue
        if log:
            log(f"{'would move' if dry_run else 'moved'}: /products/{slug}/ -> /products/{new_slug}/"
                + (f" ({name} -> {new_name})" if new_name != name else ""))
        moved += 1
        if dry_run:
            continue
        with transaction.atomic():
            product = Product.objects.select_for_update().get(pk=pk)
            if product.slug != slug:
                continue
            product.slug, product.name = new_slug, new_name
            # Through save: the page's time moves (its name may have), and the lists and pages are cleared.
            product.save(update_fields=["slug", "name"])
            send_to(slug, product)
    return moved
