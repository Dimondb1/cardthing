"""
A product's barcode, learned from the shops that sell it.

The owner, 7 Dec 2026, scanned a common tin (the 30th Celebration Mewtwo mini tin, 0196214146648) that the site had on
three pages and under no barcode: "We have problems still multiple duplicates we can't have this ... We must have a
record of barcode to stop this". A product's own barcode (Product.ean) was only ever the one its first shop gave as the
page was made. A product made from a shop that gives none stayed without one for good, though other shops selling it
gave theirs (Listing.shop_ean), so a shop that named the same product in other words made a second page, and the
duplicate finder, which pairs two products with one barcode, had no barcode to pair them by.

Now, every hour (tidy_all, before the merge):

- A product shown on the site with no barcode takes the one its shops give (learn), when they all give the same one,
  it is a well-formed barcode, and no other product shown has it or is sold under it. From then a shop that gives that
  barcode is matched to the product whatever it calls it (importers.barcode_owners), eBay is searched by it, and a
  scan finds it.
- Two products with one barcode, their own or their shops' (known), are a pair for the duplicate finder
  (merge_duplicates.pair_keys), merged that hour when one's name says nothing the other's does not, and put on Things
  to check otherwise. A barcode alone never merges: shops do give one product another's barcode.

eBay's and Amazon's listings carry our own barcode back, so they teach nothing. Only a listing that is shown counts.

Not every product has one, and gap() says why each without one has none. The owner, 8 Dec 2026: "Do we have a barcode
for everything now? If not why not. And please explain how we will. Do. It." A barcode only ever comes from a shop
that gives it or from the owner, so a product is without one because its shops' barcode is waiting for the next tidy
(WAITING), another product has the same one (HELD), its shops give different ones (DISAGREE), a Shopify shop of its
has not had its product data read for one yet (UNREAD, catalogue/shop_barcodes.py), its shops give none (NONE_GIVEN),
its only prices are eBay's or Amazon's (MARKETS) or it has no price at all (NO_PRICE). Admin's Barcodes
page (web/barcode_admin.py) counts each and lists them, most looked at first, with a box to add each.
"""

from collections import defaultdict

BATCH = 200
# Why a product shown on the site has no barcode, in the order the Barcodes page gives them.
WAITING, HELD, DISAGREE, UNREAD, NONE_GIVEN, MARKETS, NO_PRICE = (
    "waiting", "held", "disagree", "unread", "none", "markets", "unpriced")
REASONS = (WAITING, HELD, DISAGREE, UNREAD, NONE_GIVEN, MARKETS, NO_PRICE)


def shop_barcodes():
    """{product pk: {barcode key: the barcode as a shop wrote it}} from the shown listings of shops, eBay and Amazon
    left out, on products shown on the site, well-formed barcodes only. One query."""
    from .importers import clean_ean, ean_key, valid_gtin
    from .models import Listing, Retailer

    found = defaultdict(dict)
    rows = (Listing.objects.filter(is_active=True, product__is_active=True, shop_ean__gt="")
            .exclude(retailer__source_type__in=(Retailer.Source.AMAZON, Retailer.Source.EBAY))
            .values_list("product_id", "shop_ean"))
    for pk, written in rows:
        if valid_gtin(written):
            digits = clean_ean(written)
            held = found[pk].get(ean_key(digits), "")
            found[pk][ean_key(digits)] = max(held, digits, key=len)   # the fullest way it is written
    return found


def agreed():
    """{product pk: (barcode key, barcode)} for each product whose shops all give one barcode."""
    return {pk: next(iter(given.items())) for pk, given in shop_barcodes().items() if len(given) == 1}


def known(products):
    """{product pk: barcode key} for ``products``: its own barcode, else the one its shops agree on. One query."""
    from .importers import ean_key

    shops = agreed()
    found = {}
    for product in products:
        key = ean_key(product.ean) or shops.get(product.pk, ("", ""))[0]
        if key:
            found[product.pk] = key
    return found


def learn(dry_run=False):
    """Give each shown product with no barcode the one its shops agree on, when no other shown product has it or is
    sold under it. Returns [(product, barcode)] of those it learned (or would, on a dry run)."""
    from django.utils import timezone

    from .models import Product
    from .search import build_search_text

    shops = agreed()
    holders = holders_of(Product.objects.filter(is_active=True).exclude(ean="").values_list("pk", "ean"), shops)
    wanted = {pk: barcode for pk, (key, barcode) in shops.items() if holders[key] == {pk}}
    products = list(Product.objects.filter(is_active=True, ean="", pk__in=wanted)
                    .select_related("game", "product_set").order_by("pk"))
    now = timezone.now()
    for product in products:
        product.ean = wanted[product.pk]
        product.search_text = build_search_text(product)   # a search for the barcode finds it
        product.updated_at = now
    if not dry_run:
        for start in range(0, len(products), BATCH):
            Product.objects.bulk_update(products[start:start + BATCH], ["ean", "search_text", "updated_at"])
    return [(product, product.ean) for product in products]


def holders_of(own, shops):
    """{barcode key: {product pk}} of who has each barcode: as its own (``own``, (pk, barcode) pairs) or as the one
    its shops agree on (``shops``, as agreed() gives them)."""
    from .importers import ean_key

    holders = defaultdict(set)
    for pk, ean in own:
        holders[ean_key(ean)].add(pk)
    for pk, (key, _barcode) in shops.items():
        holders[key].add(pk)
    return holders


def gap():
    """Every product shown on the site, and why each one without a barcode has none:

        {"shown": how many products are shown, "have": how many of them have a barcode,
         "missing": [{"pk", "slug", "name", "game", "why": a REASONS word, "given": [the barcodes its shops give, as
                      written], "others": [the pks of the other products that have the one barcode its shops give]}]}

    WAITING is exactly what learn() takes at the next tidy. Three queries."""
    from .models import Listing, Product, Retailer

    products = list(Product.objects.filter(is_active=True).values_list("pk", "ean", "slug", "name", "game__name"))
    given = shop_barcodes()
    one = {pk: next(iter(found.items())) for pk, found in given.items() if len(found) == 1}
    holders = holders_of(((pk, ean) for pk, ean, _slug, _name, _game in products if ean), one)
    # Product pk: the kinds of seller with a price shown, and "unread" for a Shopify page the barcode read
    # (catalogue/shop_barcodes.py due) has still to ask.
    sold = defaultdict(set)
    rows = (Listing.objects.filter(is_active=True, product__is_active=True, product__ean="")
            .values_list("product_id", "retailer__source_type", "barcode_read_at", "url", "retailer__is_active",
                         "retailer__reading_paused"))
    for pk, source, read_at, url, shop_on, paused in rows:
        sold[pk].add("market" if source in (Retailer.Source.AMAZON, Retailer.Source.EBAY) else "shop")
        if (source == Retailer.Source.SHOPIFY and read_at is None and "/products/" in url and shop_on
                and not paused):
            sold[pk].add("unread")
    missing = []
    for pk, ean, slug, name, game in products:
        if ean:
            continue
        found = given.get(pk, {})
        others = []
        if len(found) == 1:
            others = sorted(holders[next(iter(found))] - {pk})
            why = HELD if others else WAITING
        elif found:
            why = DISAGREE
        else:
            why = (UNREAD if "unread" in sold[pk] else NONE_GIVEN if "shop" in sold[pk]
                   else MARKETS if sold[pk] else NO_PRICE)
        missing.append({"pk": pk, "slug": slug, "name": name, "game": game, "why": why,
                        "given": sorted(found.values()), "others": others})
    return {"shown": len(products), "have": len(products) - len(missing), "missing": missing}
