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

A product can hold a barcode for each market (ProductBarcode, "other barcodes"). The owner, 8 Dec 2026, of the English
Delta Reign booster pack, 196214144590 in the UK and Europe and 196214165847 in the US and Australia: "We need to be
able to handle this as well. It's a bloody nightmare." With one barcode a product, the two were its shops disagreeing
and neither was learned. He chose: learned on its own when it is clear, otherwise asked. A barcode is clear when at
least two shops give it, every one of those shops' titles agrees on how many the product is (matching.unit_conflict:
a shop that puts the pack's barcode on its box of 36 says so in its title), no other product has it or is sold under
it, and it starts with the same maker's number as the product's own (maker: the first seven digits of the 13-digit
form, 0196214 for the Pokémon Company's). The rest wait on the Barcodes page (plan's ask): Also this product's, or Not
this product's (a refused other barcode, never learned again).
"""

from collections import defaultdict
from dataclasses import dataclass, field

BATCH = 200
# Why a product shown on the site has no barcode, in the order the Barcodes page gives them.
WAITING, HELD, DISAGREE, UNREAD, NONE_GIVEN, MARKETS, NO_PRICE = (
    "waiting", "held", "disagree", "unread", "none", "markets", "unpriced")
REASONS = (WAITING, HELD, DISAGREE, UNREAD, NONE_GIVEN, MARKETS, NO_PRICE)
CLEAR_SHOPS = 2   # shops that must give a barcode before it is learned beside another


@dataclass
class Given:
    """One barcode the shops give for a product: as written most fully, by which shops, under which titles."""
    code: str
    shops: set = field(default_factory=set)
    titles: list = field(default_factory=list)
    names: list = field(default_factory=list)   # the shops' names, for the Barcodes page


def givers():
    """{product pk: {barcode key: Given}} from the shown listings of shops (eBay and Amazon left out) on products shown
    on the site, well-formed barcodes only. One query."""
    from .importers import clean_ean, ean_key, valid_gtin
    from .models import Listing, Retailer

    found = defaultdict(dict)
    rows = (Listing.objects.filter(is_active=True, product__is_active=True, shop_ean__gt="")
            .exclude(retailer__source_type__in=(Retailer.Source.AMAZON, Retailer.Source.EBAY))
            .values_list("product_id", "shop_ean", "retailer_id", "title", "retailer__name").order_by("pk"))
    for pk, written, shop, title, name in rows:
        if valid_gtin(written):
            digits = clean_ean(written)
            given = found[pk].setdefault(ean_key(digits), Given(digits))
            given.code = max(given.code, digits, key=len)   # the fullest way it is written
            given.shops.add(shop)
            given.titles.append(title or "")
            if name not in given.names:
                given.names.append(name)
    return found


def shop_barcodes():
    """{product pk: {barcode key: the barcode as a shop wrote it}}, as givers() finds them. One query."""
    return {pk: {key: given.code for key, given in codes.items()} for pk, codes in givers().items()}


def agreed():
    """{product pk: (barcode key, barcode)} for each product whose shops all give one barcode."""
    return {pk: next(iter(given.items())) for pk, given in shop_barcodes().items() if len(given) == 1}


def others():
    """({product pk: {barcode key: barcode}} of the other barcodes products shown hold, {product pk: {barcode key}} of
    those the owner said are not theirs). One query."""
    from .models import ProductBarcode

    held, refused = defaultdict(dict), defaultdict(set)
    for pk, key, code, no in ProductBarcode.objects.filter(product__is_active=True).values_list(
            "product_id", "key", "code", "refused"):
        if no:
            refused[pk].add(key)
        else:
            held[pk][key] = code
    return held, refused


def keys_of(product):
    """Every barcode key ``product`` holds: its own and its other barcodes. One query (none for a product not saved)."""
    from .importers import ean_key
    from .models import ProductBarcode

    keys = {ean_key(product.ean)} - {""}
    if product.pk:
        keys |= set(ProductBarcode.objects.filter(product_id=product.pk, refused=False).values_list("key", flat=True))
    return keys


def holds(product, code):
    """Whether ``code`` is ``product``'s own barcode or one of its others. A query only when it is not its own."""
    from .importers import ean_key
    from .models import ProductBarcode

    key = ean_key(code)
    if not key:
        return False
    if key == ean_key(product.ean):
        return True
    return bool(product.pk) and ProductBarcode.objects.filter(product_id=product.pk, key=key, refused=False).exists()


def maker(code):
    """The first seven digits of a barcode's 13-digit form: the country and the start of the maker's own number.
    0196214 and 0820650 are the Pokémon Company's."""
    from .importers import clean_ean

    return clean_ean(code).zfill(13)[:7]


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


def known_all(products):
    """{product pk: {barcode key}} for ``products``: its own barcode and its other barcodes, else the one its shops
    agree on. Two queries."""
    from .importers import ean_key

    shops = agreed()
    held, _refused = others()
    found = {}
    for product in products:
        keys = set(held.get(product.pk, {}))
        own = ean_key(product.ean)
        if own:
            keys.add(own)
        elif product.pk in shops:
            keys.add(shops[product.pk][0])
        if keys:
            found[product.pk] = keys
    return found


@dataclass
class Plan:
    own: dict = field(default_factory=dict)      # product pk: the barcode it takes as its own
    extra: dict = field(default_factory=dict)    # product pk: [barcodes it takes beside its own]
    ask: dict = field(default_factory=dict)      # product pk: [Given] its shops give that wait for the owner
    given: dict = field(default_factory=dict)    # givers(), for the caller
    holders: dict = field(default_factory=dict)  # barcode key: {product pks that have it or are sold under it}


def plan():
    """What the hourly learn takes, and what it leaves for the owner (module docstring). Four queries."""
    from .importers import ean_key
    from .matching import unit_conflict
    from .models import Product

    products = {pk: (ean, name) for pk, ean, name in
                Product.objects.filter(is_active=True).values_list("pk", "ean", "name")}
    given = givers()
    held, refused = others()
    holders = defaultdict(set)
    for pk, (ean, _name) in products.items():
        if ean:
            holders[ean_key(ean)].add(pk)
    for pk, codes in held.items():
        for key in codes:
            holders[key].add(pk)
    for pk, codes in given.items():
        if len(codes) == 1:
            holders[next(iter(codes))].add(pk)   # sold under it: every shop of it gives this one
    found = Plan(given=given, holders=holders)
    for pk, codes in given.items():
        if pk not in products:
            continue
        ean, name = products[pk]
        own = ean_key(ean)
        have = {own} | set(held.get(pk, {}))
        fresh = {key: one for key, one in codes.items() if key not in have and key not in refused.get(pk, ())}
        if not fresh:
            continue

        def taken(key):
            return holders[key] - {pk}

        def clear(key, one):
            return (len(one.shops) >= CLEAR_SHOPS and not taken(key)
                    and not any(unit_conflict(name, title) for title in one.titles))

        if not own:
            if len(codes) == 1:
                key, one = next(iter(codes.items()))
                if not taken(key):
                    found.own[pk] = one.code   # every shop gives this one: as before
                continue
            sure = {key: one for key, one in fresh.items() if clear(key, one)}
            if not sure or len({maker(one.code) for one in sure.values()}) != 1:
                continue   # its shops disagree: the owner chooses (Barcodes page)
            first = max(sure, key=lambda key: (len(sure[key].shops), -int(key or 0)))
            found.own[pk] = sure[first].code
            beside = [one.code for key, one in sure.items() if key != first]
            if beside:
                found.extra[pk] = beside
            waiting = [one for key, one in fresh.items() if key not in sure and not taken(key)]
            if waiting:
                found.ask[pk] = waiting
            continue
        for key, one in fresh.items():
            if clear(key, one) and maker(one.code) == maker(ean):
                found.extra.setdefault(pk, []).append(one.code)
            elif not taken(key):
                found.ask.setdefault(pk, []).append(one)   # another product's is the duplicate finder's to pair
    return found


def learn(dry_run=False):
    """Give each shown product the barcodes plan() takes: its own when it has none, and others beside it. Returns
    [(product, barcode)] of those it learned (or would, on a dry run), its own first."""
    from django.utils import timezone

    from .models import Product, ProductBarcode
    from .search import build_search_text

    found = plan()
    products = {product.pk: product for product in Product.objects.filter(
        is_active=True, pk__in=set(found.own) | set(found.extra)).select_related("game", "product_set").order_by("pk")}
    now = timezone.now()
    learned, changed = [], []
    for pk, code in found.own.items():
        product = products.get(pk)
        if product is None or product.ean:
            continue
        product.ean = code
        product.search_text = build_search_text(product)   # a search for the barcode finds it
        product.updated_at = now
        changed.append(product)
        learned.append((product, code))
    beside = []
    for pk, codes in found.extra.items():
        product = products.get(pk)
        if product is None:
            continue
        for code in codes:
            beside.append(ProductBarcode(product=product, code=code, source=ProductBarcode.Source.SHOPS))
            learned.append((product, code))
    if not dry_run:
        for start in range(0, len(changed), BATCH):
            Product.objects.bulk_update(changed[start:start + BATCH], ["ean", "search_text", "updated_at"])
        for row in beside:
            row.save()
    return learned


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
    """Every product shown on the site, why each one without a barcode has none, and the barcodes waiting for the owner:

        {"shown": how many products are shown, "have": how many of them have a barcode,
         "missing": [{"pk", "slug", "name", "game", "why": a REASONS word, "given": [the barcodes its shops give, as
                      written], "others": [the pks of the other products that have the one barcode its shops give]}],
         "ask": [{"pk", "slug", "name", "game", "own": its own barcode, "given": [Given]}]}

    WAITING is exactly what learn() takes at the next tidy, and "ask" what it leaves. Five queries."""
    from .models import Listing, Product, Retailer

    found = plan()
    given, holders = found.given, found.holders
    products = list(Product.objects.filter(is_active=True).values_list("pk", "ean", "slug", "name", "game__name"))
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
    missing, ask = [], []
    for pk, ean, slug, name, game in products:
        if found.ask.get(pk):
            ask.append({"pk": pk, "slug": slug, "name": name, "game": game, "own": ean or found.own.get(pk, ""),
                        "given": found.ask[pk]})
        if ean:
            continue
        codes = given.get(pk, {})
        others = []
        if pk in found.own:
            why = WAITING
        elif len(codes) == 1:
            others = sorted(holders[next(iter(codes))] - {pk})
            why = HELD if others else WAITING
        elif codes:
            why = DISAGREE
        else:
            why = (UNREAD if "unread" in sold[pk] else NONE_GIVEN if "shop" in sold[pk]
                   else MARKETS if sold[pk] else NO_PRICE)
        missing.append({"pk": pk, "slug": slug, "name": name, "game": game, "why": why,
                        "given": sorted(one.code for one in codes.values()), "others": others})
    return {"shown": len(products), "have": len(products) - len(missing), "missing": missing, "ask": ask}
