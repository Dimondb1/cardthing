"""
Merge products that are the same thing under slightly different names.

    python manage.py merge_duplicates --dry-run
    python manage.py merge_duplicates
    python manage.py merge_duplicates --loose --dry-run

--loose also ignores words shops add that do not change the product
("Exclusive", "English", "TCG", and for Pokémon the series name, such as
"Mega Evolution" or "Scarlet & Violet"). It never runs on its own: read the
dry run, then run it without --dry-run if every group is right.

Shops write the same product differently ("Commander Legends: Battle for
Baldur's Gate Bundle" and "Commander Legends Battle For Baldurs Gate
Bundle"), so one product can end up on two pages, each with one shop. This
groups products of one game and type whose names share the same matching
key, keeps the one with the most listings (or an image), moves the other
listings, price history, restocks, clicks, shop pages and stock alerts
across, and switches the rest off (merge_undoable). The old addresses
redirect to the kept product, and watchlists saved in browsers follow them.
Each merge is listed under Sorted for you on Things to check with Undo, and
no shop's listing is ever deleted. Run with --dry-run first.

The hourly run merges only what is certain: two names whose numbers differ
("Vol 4" and "Vol 6", "5 packs" and "10") or whose booster kind differs
("Set Booster" and "Booster") are left for Things to check instead, and so
is a pair a shop shows both of (two products, to that shop) or whose merge
would take a shop's shown price off the site. A pair the owner said are not
the same, or whose merge anyone undid, is never merged here.
"""

import re
import threading
from collections import defaultdict
from contextlib import contextmanager, nullcontext
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from catalogue.languages import CHINESE, SIMPLIFIED, TRADITIONAL, name as language_name, plain, product_language
from catalogue.matching import (
    BOX_EDITIONS, BOX_SIZES, GENERIC_WORDS, KIND_MARKS, KIND_WORDS, ONE_A_SET, VARIANT_WORDS, another_kind_of_box,
    booster_kinds, box_words,
    chinese_code, code_key, codes_differ, contradiction, half_box, one_box,
    key_text, key_words, lorcana_set_numbers_differ, marked_different, match_key, naming_words, numbers_differ, same_letters,
    same_product, set_codes, singular, squash_key,
)
from catalogue.sports import GAME as SPORTS_GAME
from catalogue.models import (
    DailyLowestPrice, Listing, OutboundClick, PreorderOpen, Product, ProductAlias, ProductSet, Restock, ShopProduct,
    StockAlert,
    shown_change,
)


# Words that never change which product it is.
FILLER = {"exclusive", "english", "tcg", "edition"}
# Pokémon series names, which some shops put before the set name and others leave out.
POKEMON_SERIES = {"pokemon", "mega", "evolution", "base", "set", "scarlet", "violet", "sv", "sword", "shield", "swsh"}


def identifying(words):
    return [w for w in words if w not in KIND_WORDS and not w.startswith("#")]


def merge_key(name, game_slug=""):
    """The matching key, with a plural dropped when its singular is already there: "Booster Bundle
    Display (10 Bundles)" and "Booster Bundle Display (10)" name the same thing.

    "" when nothing but the kind of product is left, so two names that say only "Elite Trainer Box" in
    different words never meet. ``game_slug`` adds the rules only one game's names need (matching.match_key).
    """
    words = match_key(name, game_slug).split()
    kept = [w for w in words if not (w.endswith("s") and w[:-1] in words)]
    return " ".join(kept) if identifying(kept) else ""


def loose_key(name, game_slug):
    """``merge_key`` without filler and series words, or "" when nothing identifying is left
    (a bare "Scarlet & Violet Elite Trainer Box" must never meet "Sword & Shield Elite Trainer Box").

    For Pokémon, also without the word Chinese and the Simplified Chinese set codes, which some shops leave
    out ("Gem Pack Vol 6 Booster Box (Simplified Chinese)" and "Gem Pack Vol. 6 CBB6 C Simplified Chinese
    Booster Box"). The products are grouped by language, so an English box is never among them; two boxes
    only a code tells apart are, and the owner or Claude says which they are."""
    noise = FILLER | (POKEMON_SERIES | {"chinese"} if game_slug == "pokemon" else set())
    words = [w for w in merge_key(name, game_slug).split() if w not in noise and not (game_slug == "pokemon" and chinese_code(w))]
    if not identifying(words):
        return ""
    return " ".join(sorted(set(words)))


def carry_index(keep, other):
    """The Fair-Price Index's place and its days of stock (catalogue/price_index.py) go to the kept product, so a
    merge never shrinks the basket. True when the place moved."""
    from catalogue.models import DailyStock, IndexProduct

    stocked = set(DailyStock.objects.filter(product=keep).values_list("date", flat=True))
    DailyStock.objects.filter(product=other).exclude(date__in=stocked).update(product=keep)
    if IndexProduct.objects.filter(product=keep).exists():
        return False
    return bool(IndexProduct.objects.filter(product=other).update(product=keep))


def carry_history(keep, other):
    """Move what belongs to ``other`` onto ``keep``, so a merge loses no history."""
    lows = dict(DailyLowestPrice.objects.filter(product=keep).values_list("date", "price"))
    for row in DailyLowestPrice.objects.filter(product=other):
        if row.date not in lows:
            row.product = keep
            row.save(update_fields=["product"])
        elif row.price < lows[row.date]:
            DailyLowestPrice.objects.filter(product=keep, date=row.date).update(price=row.price)
    Restock.objects.filter(product=other).update(product=keep)
    PreorderOpen.objects.filter(product=other).update(product=keep)
    OutboundClick.objects.filter(product=other).update(product=keep)
    carry_index(keep, other)
    asked = set(StockAlert.objects.filter(product=keep).values_list("email", flat=True))
    StockAlert.objects.filter(product=other).exclude(email__in=asked).update(product=keep)


def merge(keep, others):
    """Move listings from ``others`` onto ``keep`` and delete them. Returns listings moved."""
    moved = 0
    for other in others:
        for listing in other.listings.all():
            if Listing.objects.filter(product=keep, retailer=listing.retailer).exists():
                listing.delete()
            else:
                listing.product = keep
                fields = ["product"]
                if listing.is_active:
                    # The kept page gains this shop.
                    listing.changed_at = timezone.now()
                    fields.append("changed_at")
                listing.save(update_fields=fields)
                moved += 1
        carry_history(keep, other)
        if not keep.image_url and other.image_url:
            keep.image_url = other.image_url
            keep.save(update_fields=["image_url"])
        if not keep.ean and other.ean:
            keep.ean = other.ean
            keep.save(update_fields=["ean"])
        # The old address keeps working: it sends visitors and search engines to the kept page.
        ProductAlias.objects.filter(product=other).update(product=keep)
        ProductAlias.objects.filter(slug=other.slug).delete()
        other.delete()
        ProductAlias.objects.create(slug=other.slug, product=keep)
    return moved


# Why the hourly merge joined two products, as Sorted for you on Things to check says it.
HOURLY_WHY = "The hourly tidy merged them: their names say the same product in other words"
BARCODE_WHY = "The hourly tidy merged them: they have the same barcode, and one name says nothing the other does not"
SHOWN_WHY = ("The hourly tidy merged them: they have the same barcode, and their names differ only in how the shop "
             "shows the box")
TWICE_WHY = ("The hourly tidy merged them: the names say the same product, and the shop that lists both has them at "
             "the same price")


def shop_prices():
    """{product id: {shop id: (price, last checked)}} for the shown listings of products on the site at shops, not
    marketplaces. One query."""
    from catalogue.pricing import MARKETPLACES

    found = {}
    rows = (Listing.objects.filter(product__is_active=True, is_active=True).exclude(retailer__source_type__in=MARKETPLACES)
            .values_list("product_id", "retailer_id", "price", "last_checked").order_by())
    for product_id, retailer_id, price, checked in rows:
        found.setdefault(product_id, {})[retailer_id] = (price, checked)
    return found


def same_item_twice(taken, theirs, taken_prices, their_prices):
    """Whether every shop that shows both products, from their shop_listings, has them at the same price to the
    penny: one item a shop lists on two pages, an old address and a new one (the owner's catalogue log of 17 Nov
    2026: Magic Madhouse had "Cyber Eden Booster Box" and "Cyber Eden Booster Display Box" both at £99.95, one
    checked nine days before the other). The owner chose that these merge ("Merge same-price pairs"). A shop that
    would lose its shown price, or two prices that differ by a penny, is still two products to the hourly merge."""
    from catalogue.checks import shown_at

    both = shown_at(taken) & shown_at(theirs)
    if not both:
        return False
    if {shop for shop, shown in taken.items() if not shown} & shown_at(theirs):
        return False
    return all(shop in taken_prices and shop in their_prices and taken_prices[shop][0] == their_prices[shop][0]
               for shop in both)


def fresher_shown(taken_prices, their_prices, shops):
    """Whether the kept page's listing at each of ``shops`` was checked no earlier than the other page's. A merge
    leaves a shop's second listing on the page switched off, so the kept page must hold the one still being checked:
    a shop that moved an item to a new address leaves the old one unchecked."""
    return all(taken_prices[shop][1] >= their_prices[shop][1] for shop in shops)


def shared_shops(keep, other, shops):
    """The shops that show both products, from their shop_listings."""
    from catalogue.checks import shown_at

    return shown_at(shops.get(keep.pk, {})) & shown_at(shops.get(other.pk, {}))


def merge_with_undo(keep, other, why, by_owner=False, **refs):
    """Merge ``other`` into ``keep`` so it can be undone (merge_undoable), and write it down as a CheckAnswer
    MERGE holding what Undo needs, inside the caller's transaction. Returns the answer."""
    from catalogue.models import CheckAnswer

    note = merge_undoable(keep, [other])
    return CheckAnswer.objects.create(
        kind=CheckAnswer.Kind.MERGE, by_owner=by_owner, product=keep, other=other, undo_note=note,
        what=f"Merged {other.name} into {keep.name}"[:300], why=why[:300], **refs,
    )


def undone_merges():
    """{frozenset of two product pks} for every merge someone undid: Undo says they are not one product."""
    from catalogue.models import CheckAnswer

    return {frozenset(pair) for pair in CheckAnswer.objects.filter(
        kind=CheckAnswer.Kind.MERGE, undone_at__isnull=False, product__isnull=False, other__isnull=False,
    ).values_list("product_id", "other_id")}


def better_of_two(new, old):
    """Whether ``new``, a shop's listing on the page that goes, is the one to show rather than ``old``, its listing on
    the page that stays: shown, in stock, still being checked, and cheaper or the only one of the two in stock."""
    stocked = Listing.Availability.IN_STOCK
    if new.is_active and not old.is_active:
        return True   # the shop's price stays on the site, whatever it was hidden for on the kept page
    if not new.is_active or new.availability != stocked or not new.price:
        return False
    if old.last_checked and (not new.last_checked or new.last_checked < old.last_checked - timedelta(days=1)):
        return False
    return not old.is_active or old.availability != stocked or not old.price or new.price < old.price


def hidden_is_another_page(keeps, other, taken, theirs):
    """Whether each shop shown on ``other`` and hidden on the products kept (``keeps``) is hidden there for another of
    its pages: the shop's price then takes the hidden one's place (better_of_two) and stays on the site. Until 26 Dec
    2026 any hidden listing kept two pages for one product: Destined Rivals' booster box at £299.99 from 13 shops, and
    at £289.98 from one more on a page of its own. The same page hidden on one and shown on the other was said not to
    be that product, so it is left for Claude or the owner."""
    from catalogue.checks import shown_at
    from catalogue.importers import link_key

    shops = {shop for shop, shown in taken.items() if not shown} & shown_at(theirs)
    rows = Listing.objects.filter(retailer_id__in=shops)
    hidden = {(shop, link_key(url)) for shop, url in rows.filter(product__in=keeps, is_active=False)
              .values_list("retailer_id", "url")}
    shown = {(shop, link_key(url)) for shop, url in rows.filter(product=other, is_active=True)
             .values_list("retailer_id", "url")}
    return bool(shops) and not hidden & shown


def swap_places(first, second):
    """Exchange the products of two listings of one shop. A shop has one listing a product, so one waits on another
    product meanwhile, inside the caller's transaction. Returns whether it could."""
    spare = Product.objects.exclude(listings__retailer_id=first.retailer_id).values_list("pk", flat=True).first()
    if spare is None:
        return False
    ours, theirs, now = first.product_id, second.product_id, shown_change(timezone.now())
    Listing.objects.filter(pk=first.pk).update(product_id=spare)
    Listing.objects.filter(pk=second.pk).update(product_id=ours, changed_at=now)
    Listing.objects.filter(pk=first.pk).update(product_id=theirs, changed_at=now)
    return True


def merge_undoable(keep, others):
    """``merge``, but each other product is switched off rather than deleted, its history is copied rather
    than moved, and everything moved is noted, so ``unmerge`` can put it all back. The other product's old
    address redirects to the kept one, as after a merge. Returns the note, plain JSON.

    A switched-off product must be invisible to shop reads, or they would put a live price on it: its
    barcode moves to the kept product (or is cleared), its shop pages point at the kept product, and its
    address is an old address of the kept one, which is how reads and tidy_catalogue know to pass it by.
    The kept product is judged again at once, so a price moved onto it never claims a saving it should
    not. A listing at a shop the kept product is already listed at stays on the switched-off product,
    where nobody sees it, rather than being deleted; the better of the two is the one on the kept product
    (better_of_two).
    """
    from catalogue import sanity
    from catalogue.models import ShopPage

    today = timezone.localdate()
    involved = Listing.objects.filter(product__in=[keep, *others])
    note = {
        "keep": keep.pk, "others": [], "image_url": None, "ean": None, "at": today.isoformat(),
        # Each listing's verdict as it was, with the price it was given for, so Undo can put it back while
        # the price is the same, rather than start it afresh.
        "verdicts": {str(pk): [verdict, reason, str(ratio) if ratio is not None else None,
                               at.isoformat() if at else None, str(price), str(delivery), known,
                               str(last_ok) if last_ok is not None else None]
                     for pk, verdict, reason, ratio, at, price, delivery, known, last_ok in involved.values_list(
                         "pk", "sanity", "sanity_reason", "sanity_ratio", "sanity_at", "price", "delivery_cost",
                         "delivery_known", "last_ok_price")},
        # The kept product's low on the merge day as it was: later days held both products' prices.
        "day_low": str(DailyLowestPrice.objects.filter(product=keep, date=today).values_list("price", flat=True).first() or ""),
    }
    for other in others:
        entry = {"pk": other.pk, "listings": [], "swapped": [], "restocks": [], "preorders": [], "clicks": [], "alerts": [],
                 "aliases": [], "pages": [], "found": [], "lows_added": [], "lows_lowered": [], "alias": None,
                 "alias_was": None, "ean": other.ean, "active": other.is_active}
        shops = set(keep.listings.values_list("retailer_id", flat=True))
        for listing in other.listings.all():
            if listing.retailer_id not in shops:
                Listing.objects.filter(pk=listing.pk).update(product=keep, changed_at=shown_change(timezone.now()))
                entry["listings"].append(listing.pk)
                shops.add(listing.retailer_id)
                continue
            # A shop with a listing on both pages: the better of its two is the one shown (its next read chooses again).
            old = Listing.objects.filter(product=keep, retailer_id=listing.retailer_id).first()
            if old is not None and better_of_two(listing, old) and swap_places(old, listing):
                entry["swapped"].append([listing.pk, old.pk])
        lows = dict(DailyLowestPrice.objects.filter(product=keep).values_list("date", "price"))
        # Each day with the listing that set it: the listings moved here with it (pricing.forget_listing).
        for day, price, set_by in DailyLowestPrice.objects.filter(product=other).values_list("date", "price", "set_by"):
            if day not in lows:
                entry["lows_added"].append(
                    DailyLowestPrice.objects.create(product=keep, date=day, price=price, set_by=set_by).pk)
            elif price < lows[day]:
                DailyLowestPrice.objects.filter(product=keep, date=day).update(price=price, set_by=set_by)
                entry["lows_lowered"].append([day.isoformat(), str(lows[day]), str(price)])
                lows[day] = price
        for model, key in ((Restock, "restocks"), (PreorderOpen, "preorders"), (OutboundClick, "clicks"),
                           (ShopPage, "pages")):
            rows = model.objects.filter(product=other)
            entry[key] = list(rows.values_list("pk", flat=True))
            rows.update(product=keep)
        from catalogue.models import IndexProduct

        if not IndexProduct.objects.filter(product=keep).exists():
            entry["basket"] = bool(IndexProduct.objects.filter(product=other).update(product=keep))
        # A linked stockist or import row naming the other product would put a shop's price on it at the next
        # read. A row still waiting for a decision stays with it, hidden like the product.
        found = ShopProduct.objects.filter(suggested=other, status=ShopProduct.Status.LINKED)
        entry["found"] = list(found.values_list("pk", flat=True))
        found.update(suggested=keep)
        asked = set(StockAlert.objects.filter(product=keep).values_list("email", flat=True))
        alerts = StockAlert.objects.filter(product=other).exclude(email__in=asked)
        entry["alerts"] = list(alerts.values_list("pk", flat=True))
        alerts.update(product=keep)
        if not keep.image_url and other.image_url:
            note["image_url"] = other.image_url
            keep.image_url = other.image_url
            keep.save(update_fields=["image_url"])
        if not keep.ean and other.ean:
            note["ean"] = other.ean
            keep.ean = other.ean
            keep.save(update_fields=["ean"])
        # Its barcodes come too, one for each market: its own beside the kept product's, and its others.
        from catalogue.importers import ean_key
        from catalogue.models import ProductBarcode

        kept_keys = {ean_key(keep.ean)} | set(ProductBarcode.objects.filter(product=keep).values_list("key", flat=True))
        entry["barcode_added"] = None
        if other.ean and ean_key(other.ean) not in kept_keys:
            entry["barcode_added"] = ProductBarcode.objects.create(
                product=keep, code=other.ean, source=ProductBarcode.Source.MERGE).pk
            kept_keys.add(ean_key(other.ean))
        moving = ProductBarcode.objects.filter(product=other).exclude(key__in=kept_keys)
        entry["barcodes"] = list(moving.values_list("pk", flat=True))
        moving.update(product=keep)
        aliases = ProductAlias.objects.filter(product=other)
        entry["aliases"] = list(aliases.values_list("pk", flat=True))
        aliases.update(product=keep)
        Product.objects.filter(pk=other.pk).update(is_active=False, ean="")
        taken = ProductAlias.objects.filter(slug=other.slug).first()
        if taken is not None:
            # An old address of some product already has this slug: it now leads to the kept product.
            entry["alias"], entry["alias_was"] = taken.pk, taken.product_id
            ProductAlias.objects.filter(pk=taken.pk).update(product=keep)
        else:
            entry["alias"] = ProductAlias.objects.create(slug=other.slug, product=keep).pk
        note["others"].append(entry)
    sanity.judge_product(keep.pk)
    return note


def unmerge(note):
    """Put back what ``merge_undoable`` did. Rows gone since are skipped, and only rows still on the kept
    product move back, so undoing merges out of order never moves a price to the wrong product. A listing a
    moved shop row brought in while merged goes back too.

    Verdicts: a listing on either product whose price is the same as at the merge gets back the verdict
    and last good price it had then; one whose price changed gets back its last good price and is judged as
    repriced, on its own evidence; one first seen while merged is judged afresh, since its verdict and last
    good price came from the other product's shops. Undo runs newest first (autopilot.undo refuses
    otherwise), so the merge-day low and the lowered days it puts back are the kept product's own. History: the kept
    product's days after the merge held both products' prices, so they are removed (lost rather than
    invented), and its merge-day low is put back as it was. Then both products are judged again.

    Does nothing, and returns [], when none of the other products is left. Returns the products switched
    back on."""
    from datetime import date, datetime
    from decimal import Decimal

    from catalogue import pricing, sanity
    from catalogue.importers import link_key
    from catalogue.models import ShopPage

    keep = Product.objects.filter(pk=note["keep"]).first()
    entries = [(entry, Product.objects.filter(pk=entry["pk"]).first()) for entry in note["others"]]
    if keep is None or not any(other is not None for _, other in entries):
        return []
    saved = note.get("verdicts")
    restored = []
    for entry, other in entries:
        if other is None:
            continue
        on_keep = {"product": keep}
        for shown, waiting in entry.get("swapped", []):
            pair = {row.pk: row for row in Listing.objects.filter(pk__in=[shown, waiting])}
            if len(pair) == 2 and pair[shown].product_id == keep.pk and pair[waiting].product_id == other.pk:
                swap_places(pair[shown], pair[waiting])
        Listing.objects.filter(pk__in=entry["listings"], **on_keep).exclude(retailer__listings__product=other).update(
            product=other, changed_at=shown_change(timezone.now()))
        for row in ShopProduct.objects.filter(pk__in=entry.get("found", []), suggested=keep).select_related("retailer"):
            # A listing the row's shop gained on the kept product while merged belongs to the other product.
            if saved is not None and not Listing.objects.filter(product=other, retailer=row.retailer).exists():
                for listing in Listing.objects.filter(product=keep, retailer=row.retailer).exclude(pk__in=[int(k) for k in saved]):
                    if link_key(listing.url) == link_key(row.url):
                        Listing.objects.filter(pk=listing.pk).update(product=other, changed_at=shown_change(timezone.now()))
            ShopProduct.objects.filter(pk=row.pk).update(suggested=other)
        Restock.objects.filter(pk__in=entry["restocks"], **on_keep).update(product=other)
        PreorderOpen.objects.filter(pk__in=entry.get("preorders", []), **on_keep).update(product=other)
        OutboundClick.objects.filter(pk__in=entry["clicks"], **on_keep).update(product=other)
        ShopPage.objects.filter(pk__in=entry.get("pages", []), **on_keep).update(product=other)
        StockAlert.objects.filter(pk__in=entry["alerts"], **on_keep).update(product=other)
        if entry.get("basket"):
            from catalogue.models import IndexProduct

            IndexProduct.objects.filter(product=keep).update(product=other)
        DailyLowestPrice.objects.filter(pk__in=entry["lows_added"]).delete()
        for day, before, after in entry["lows_lowered"]:
            DailyLowestPrice.objects.filter(product=keep, date=day, price=after).update(price=before)
        alias_was = entry.get("alias_was")
        if alias_was and Product.objects.filter(pk=alias_was).exists():
            ProductAlias.objects.filter(pk=entry["alias"]).update(product_id=alias_was)
        else:
            ProductAlias.objects.filter(pk=entry["alias"]).delete()
        ProductAlias.objects.filter(pk__in=entry["aliases"], product=keep).update(product=other)
        from catalogue.models import ProductBarcode

        if entry.get("barcode_added"):
            ProductBarcode.objects.filter(pk=entry["barcode_added"], product=keep).delete()
        ProductBarcode.objects.filter(pk__in=entry.get("barcodes", []), product=keep).update(product=other)
        # A product the owner had hidden before he merged it stays hidden.
        Product.objects.filter(pk=other.pk).update(is_active=entry.get("active", True),
                                                   ean=entry.get("ean", "") or other.ean, updated_at=timezone.now())
        restored.append(other)
    if note.get("image_url") and keep.image_url == note["image_url"]:
        Product.objects.filter(pk=keep.pk).update(image_url="", updated_at=timezone.now())
    if note.get("ean") and keep.ean == note["ean"]:
        Product.objects.filter(pk=keep.pk).update(ean="", updated_at=timezone.now())
    if note.get("at"):
        merged_on = date.fromisoformat(note["at"])
        DailyLowestPrice.objects.filter(product=keep, date__gt=merged_on).delete()
        if note.get("day_low"):
            DailyLowestPrice.objects.update_or_create(product=keep, date=merged_on,
                                                      defaults={"price": Decimal(note["day_low"])})
        else:
            DailyLowestPrice.objects.filter(product=keep, date=merged_on).delete()
    products = [keep, *restored]
    repriced = {}
    if saved is None:
        # A note from before verdicts were kept: start both products' verdicts afresh, as then.
        Listing.objects.filter(product__in=products, sanity__in=[Listing.Sanity.DOUBTFUL, Listing.Sanity.EXCLUDED]) \
            .exclude(sanity_reason=sanity.TRUSTED_REASON).update(sanity=Listing.Sanity.OK, sanity_reason="", sanity_ratio=None)
    else:
        known_before = [int(k) for k in saved]
        # First seen while merged: judged afresh, with no last good price from the other product's shops.
        Listing.objects.filter(product__in=products).exclude(pk__in=known_before).exclude(
            sanity_reason=sanity.TRUSTED_REASON).update(sanity=Listing.Sanity.OK, sanity_reason="", sanity_ratio=None,
                                                        last_ok_price=None)
        current = {pk: (product_id, price, delivery, known) for pk, product_id, price, delivery, known in
                   Listing.objects.filter(pk__in=known_before, product__in=products)
                   .values_list("pk", "product_id", "price", "delivery_cost", "delivery_known")}
        for key, (verdict, reason, ratio, at, *was) in saved.items():
            pk = int(key)
            if pk not in current:
                continue   # gone, or on a product this Undo does not judge
            product_id, price, delivery, known = current[pk]
            last_ok = {"last_ok_price": Decimal(was[3]) if len(was) > 3 and was[3] is not None else None} if len(was) > 3 else {}
            if was and (str(price), str(delivery), known) != (was[0], was[1], was[2]):
                Listing.objects.filter(pk=pk).update(**last_ok)
                repriced.setdefault(product_id, set()).add(pk)
                continue
            Listing.objects.filter(pk=pk).update(
                sanity=verdict, sanity_reason=reason, sanity_ratio=Decimal(ratio) if ratio is not None else None,
                sanity_at=datetime.fromisoformat(at) if at else None, **last_ok,
            )
    for product in products:
        sanity.judge_product(product.pk, repriced=repriced.get(product.pk, set()))
        pricing.correct_daily_lowest(product.pk)
        pricing.update_daily_lowest(product)
    return restored


def chinese_code_key(name, game_slug):
    """For a Pokémon name carrying one Simplified Chinese set code, the code with the box size and the kind of
    product, else "". Shops translate set names differently ("Pursue Glory Together" and "Chasing Glory
    Together csv10", "Dark" and "Black Crystal Blaze csv5"), so for a suggestion the code is the surer
    guide. Never used for a merge on its own."""
    if game_slug != "pokemon":
        return ""
    words = match_key(name, game_slug).split()
    codes = {w for w in words if chinese_code(w)}
    if len(codes) != 1:
        return ""
    return " ".join([*codes, *sorted(BOX_SIZES & set(words)), *(w for w in words if w.startswith("#"))])


def says_language(name, language):
    """Whether a name says its language in words ("Simplified Chinese", "Japanese"). English needs no word."""
    return not language or language_name(language).lower() in plain(name)


def naming(product):
    """The words of a product's name that say which product it is: its loose key without the kind of product."""
    return set(identifying(loose_key(product.name, product.game.slug).split()))


def names_nest(a, b):
    """Whether one product's name says nothing the other's does not: "30th Celebration Mini Tin Mewtwo" within "Mini
    Tins Mewtwo & Scraggy 30th Celebration". The test two products with one barcode must pass to be merged without a
    person or Claude: shops do give one product another's barcode, and a row of tins can share one, so "Mini Tin
    Mewtwo" and "Mini Tin Pikachu" under one barcode stay two until someone says."""
    first, second = naming(a), naming(b)
    return bool(first) and bool(second) and (first <= second or second <= first)


# Words a shop adds for how it shows a box, never what is in it ("Random Design", "Artwork", "Assorted"). As
# naming() spells them: one word each, singular.
SHOWN_WORDS = {"artwork", "art", "design", "style", "random", "assorted", "variant", "version", "ver", "cover", "colour",
               "color", "picture", "image", "photo"}


def barcode_names_agree(a, b):
    """Whether two products with one barcode may be merged without a person or Claude. The owner, 8 Dec 2026, of a row
    of duplicate tins: "So can't we at least do barcode or SKU or something that's a unique identifier". He chose to
    merge them, except mini tins and names that name something different.

    One name says nothing the other does not (names_nest), as before; or, two of one kind neither of which is a mini
    tin, with nothing in their names in conflict (names_conflict), they nest once the words for how the shop shows the
    box are left out (SHOWN_WORDS: "Surprise Box Random Design" and "Surprise Box Assorted"). A character, an edition
    or a number one name gives and the other does not is never left out: "Mini Tin Mewtwo" and "Mini Tin Pikachu",
    "Mega Charizard X" and "Mega Charizard ex Tin Artwork 1", stay for Things to check."""
    if names_nest(a, b):
        return True
    if a.product_type != b.product_type or "mini" in naming(a) | naming(b) or names_conflict(a, b):
        return False
    first, second = naming(a) - SHOWN_WORDS, naming(b) - SHOWN_WORDS
    return bool(first) and bool(second) and (first <= second or second <= first)


def with_barcodes(products):
    """``products`` as a list, each given ``known_barcode``: its own barcode, else the one its shops agree on
    (catalogue/barcodes.py), or ""; and ``known_barcodes``, that with its other barcodes, one for each market. Two
    queries."""
    from catalogue import barcodes

    products = list(products)
    found = barcodes.known(products)
    every = barcodes.known_all(products)
    for product in products:
        product.known_barcode = found.get(product.pk, "")
        product.known_barcodes = every.get(product.pk, set()) | ({product.known_barcode} - {""})
    return products


def shared_barcodes(keep, other):
    """The barcodes two products both hold (with_barcodes)."""
    def held(product):
        return getattr(product, "known_barcodes", None) or ({getattr(product, "known_barcode", "")} - {""})

    return held(keep) & held(other)


def by_barcode(keep, other):
    """Whether two products are paired by their barcode and not by their names' own keys."""
    if not shared_barcodes(keep, other):
        return False
    slug = keep.game.slug
    return not (merge_key(keep.name, slug) and merge_key(keep.name, slug) == merge_key(other.name, slug)) \
        and not same_letters(keep.name, other.name, slug)


def uncoded_key(name, game_slug):
    """``merge_key`` without the set codes the name carries ("csv5" in "Dark Crystal Blaze (CSV5C) Booster Box"), so
    a name that gives its set's code meets one that leaves it out. Two names with different codes meet too, and are
    kept apart by why_not_merge (codes_differ). "" when nothing identifying is left."""
    words = merge_key(name, game_slug).split()
    codes = set_codes(name, game_slug)
    kept = [word for word in words if word not in codes]
    return " ".join(kept) if identifying(kept) else ""


def in_set_keys(product):
    """For a product filed under a set: its words and its letters without the set's own name and code, each led by
    the set, as certainty() compares two products of one set (compared_names). ["", ""] without a set."""
    product_set = getattr(product, "product_set", None)
    if product_set is None:
        return ["", ""]
    name, slug = without_set(product.name, product_set), product.game.slug
    if name == product.name:
        return ["", ""]   # the name holds nothing of its set's: the plain keys already say it
    words, letters = merge_key(name, slug), squash_key(name, slug)
    return [f"{product_set.pk}:{words}" if words else "", f"{product_set.pk}:{letters}" if letters else ""]


def box_slot(product, language):
    """For a booster box filed under a set (matching.ONE_A_SET): (set, type, whether it is a half box, the edition words
    its name says), the place the set has for one box of that size and edition, or None for any other product, a sports
    card box or a Chinese one (matching.one_box)."""
    if (product.product_type not in ONE_A_SET or not product.product_set_id or language in (CHINESE, SIMPLIFIED, TRADITIONAL)
            or game_slug_of(product) == SPORTS_GAME):
        return None
    name, slug = without_set(product.name, product.product_set), game_slug_of(product)
    editions = {singular(word) for word in key_text(name, slug).split()} & (BOX_EDITIONS - {"half"})
    return product.product_set_id, product.product_type, half_box(name), " ".join(sorted(editions))


def plain_box(product):
    """Whether a booster box's name says nothing but its set, kind, size and edition (matching.box_words): the set's
    plain box, which takes the boxes shops name another way ("Booster Display CDU", "Booster Box Stock Clearance")."""
    slug = game_slug_of(product)
    return not box_words(without_set(product.name, product.product_set), slug, set_words(product.product_set, slug))


def box_key(product, language, plain_slots=None):
    """For a booster box filed under a set (box_slot), the set's place for one box of its size, so the set's boxes of
    one size meet whatever else shops call them ("Booster Display CDU", "36 Count Booster Box"), when the set has a
    plain box of that size (``plain_slots``; None: any). Their names must still agree on every point names_conflict
    checks, an edition, a case or two names of their own among them (box_names_differ). "" otherwise."""
    slot = box_slot(product, language)
    if slot is None or (plain_slots is not None and (slot, language) not in plain_slots) \
            or not names_set(product.name, product.product_set, game_slug_of(product)):
        return ""
    set_pk, kind, half, editions = slot
    return f"{set_pk}:{kind}:{'half' if half else 'full'}:{editions}"


def box_names_differ(keep, other):
    """Whether two booster boxes are two products by their size or edition, the words their names say apart from what
    shops call the box (matching.one_box): a half box, a case, an enhanced or a first edition box. Two of one set whose
    names both have words of their own ("Alpha Booster Box", "Beta Booster Box") too: only the set's plain box takes a
    box a shop names another way."""
    if getattr(keep, "product_type", "") not in ONE_A_SET or getattr(other, "product_type", "") not in ONE_A_SET:
        return False
    first, second = compared_names(keep, other)
    slug = game_slug_of(keep)
    words = [{singular(word) for word in key_text(name, slug).split()} for name in (first, second)]
    if half_box(first) != half_box(second) or (words[0] ^ words[1]) & (BOX_EDITIONS - {"half"}):
        return True
    own = set_words(keep.product_set, slug) if getattr(keep, "product_set_id", None) else frozenset()
    if box_words(first, slug, own) != box_words(second, slug, own) and (
            another_kind_of_box(first, slug, own) or another_kind_of_box(second, slug, own)):
        return True
    if set_codes(first, slug) & set_codes(second, slug):
        return False   # one set code in both names: the code says which box, whatever else they say
    if getattr(keep, "product_set_id", None) and keep.product_set_id == getattr(other, "product_set_id", None):
        own = set_words(keep.product_set, slug)
        mine, theirs = box_words(first, slug, own), box_words(second, slug, own)
        if mine == theirs:
            return False
        # Two names of their own, a name that does not name the set, or a word of another of the game's sets (a box
        # filed under the wrong set).
        return bool(mine and theirs) or not (names_set(keep.name, keep.product_set, slug)
                                             and names_set(other.name, other.product_set, slug)) \
            or bool((mine ^ theirs) & other_set_words(keep.product_set, slug))
    return False


def tin_design(name, product_set, slug):
    """The Pokémon a mini tin's name gives ("riolu", "darumaka"), its set's and its kind's words left out, or an empty
    set for a name that gives none, a display or several, or anything with a number of its own."""
    text = key_text(name, slug)
    if slug != "pokemon" or product_set is None or not re.search(r"\bmini tins?\b", text) \
            or re.search(r"\bset of\b|\bdisplay\b|\bbundle\b|\bpacks?\b", text):
        return frozenset()
    words = naming_words(name, slug) - set_words(product_set, slug) - GENERIC_WORDS - SHOWN_WORDS
    return frozenset(words) if len(words) <= 3 and all(word.isalpha() for word in words) else frozenset()


def tin_twins(products, said):
    """[(product, product)] for a set's mini tins that are one design: one name gives a Pokémon ("Mini Tin Riolu") and
    just one design in the set has it ("Mini Tin Riolu & Darumaka"). One on two designs is left for a person."""
    found, by_set = [], defaultdict(list)
    for product in products:
        if product.product_type == "tin" and product.product_set_id:
            design = tin_design(product.name, product.product_set, game_slug_of(product))
            if design:
                by_set[(product.product_set_id, language_family(said[product.pk]))].append((design, product))
    for rows in by_set.values():
        designs = {design for design, _product in rows}
        whole = {design: product for design, product in rows if not any(design < other for other in designs)}
        for design, product in rows:
            over = [each for each in whole if design < each]
            if len(over) == 1:
                found.append((whole[over[0]], product))
    return found


def duplicate_groups(loose=False):
    """[(keep, [others])] for every group of products that name the same thing, the one to keep first:
    most listings, then one whose name says its language in words (the page then says it too), then one with
    an image, then the shortest name.

    A product has up to six keys: its words, its letters (matching.squash_key: "Super Heroes" and "Superheroes"),
    under the loose rule its Simplified Chinese code, its words without set codes (uncoded_key: "Dark Crystal Blaze
    (CSV5C) Booster Box" and "Dark Crystal Blaze Booster Box"), and, filed under a set, its words and its letters
    without the set's own name and code (in_set_keys), as certainty() compares two of one set. Products sharing any
    are one group. "Chinese" that says no more is Simplified Chinese here (language_family): the owner, 8 Dec 2026,
    chose to merge them, with Undo, after 14 such pairs waited ("Chasing Glory Together Slim Booster Box Simplified
    Chinese" and "... (Chinese)"). Two names that conflict are never merged, the group's other members checked
    against each other too (Command)."""
    groups = defaultdict(list)
    barcoded = defaultdict(list)
    products = {}
    said = {}
    shown = with_barcodes(shown_products())
    # The places in a set that hold a plain box (box_key): only there do its boxes of one size meet.
    plain_slots = set()
    for product in shown:
        family = language_family(product_language(product))
        slot = box_slot(product, family)
        if slot is not None and plain_box(product):
            plain_slots.add((slot, family))
    for product in shown:
        # Each kind of key in its own place: the words, a Simplified Chinese code (the loose rule only), and the
        # letters, which pair two names that differ only in where a shop put a space or a hyphen.
        keys = [loose_key(product.name, product.game.slug) if loose else merge_key(product.name, product.game.slug),
                chinese_code_key(product.name, product.game.slug) if loose else "",
                squash_key(product.name, product.game.slug),
                uncoded_key(product.name, product.game.slug),
                *in_set_keys(product)]
        # The key drops set codes and language words, so the language keeps a Japanese box (sv11B)
        # from ever being merged into the English one of the same name.
        language = said[product.pk] = product_language(product)
        language = language_family(language)
        # Last, so the keys above keep their places (uncoded below): a set's one box of a size.
        keys.append(box_key(product, language, plain_slots))
        for kind, key in enumerate(keys):
            if key:
                products[product.pk] = product
                groups[(kind, product.game_id, product.product_type, language, key)].append(product.pk)
        for code in sorted(product.known_barcodes):
            # One barcode, their own, one of their others or their shops': across product types, as shops file one
            # product under two.
            products[product.pk] = product
            barcoded[(product.game_id, language, code)].append(product.pk)
    # Products sharing any key are one group. With one key each (the strict rule) that is each key's group.
    parent = {}

    def root(pk):
        while parent.get(pk, pk) != pk:
            pk = parent[pk]
        return pk

    uncoded = 3   # the index of uncoded_key among each product's keys
    for (kind, *_rest), pks in groups.items():
        if kind == uncoded:
            # Only a name with no set code meets one with a code: two different codes ("csm1b", "csm1c") are two
            # products, and never one group through this key.
            bare = [pk for pk in pks if not set_codes(products[pk].name, products[pk].game.slug)]
            pks = bare + [pk for pk in pks if pk not in bare] if bare else []
        for pk in pks[1:]:
            parent[root(pk)] = root(pks[0])
    # And two with one barcode, when their names agree (barcode_names_agree): the barcode alone is never enough, and
    # the rest are left as pairs for Things to check (duplicate_pairs).
    for pks in barcoded.values():
        for i, first in enumerate(pks):
            for second in pks[i + 1:]:
                if barcode_names_agree(products[first], products[second]):
                    parent[root(second)] = root(first)
    for first, second in tin_twins(shown, said):
        products[first.pk], products[second.pk] = first, second
        parent[root(second.pk)] = root(first.pk)
    members = defaultdict(list)
    for pk in products:
        members[root(pk)].append(products[pk])
    found = []
    for group in members.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda p: keep_order(p, said[p.pk]))
        found.append((group[0], group[1:]))
    return sorted(found, key=lambda row: row[0].name)


def language_family(language):
    """"Chinese" that says no more is nearly always Simplified at UK shops. Suggested beside the Simplified ones
    until 8 Dec 2026, when the owner chose to merge them, with Undo (duplicate_groups)."""
    return SIMPLIFIED if language == CHINESE else language


def set_words(product_set, game_slug):
    """The words and codes that name a set, spelt as keys spell them."""
    code = product_set.code or ""
    return (key_words(product_set.name, game_slug) | key_words(code, game_slug)
            | set_codes(f"{product_set.name} {code}", game_slug))


def set_key(name, game_slug, product_set):
    """For a product filed under a set, the words of its name that are not the set's, with the kind of
    product: "SV10 Booster Box" and "Destined Rivals Booster Box", both filed under Destined Rivals, are
    both "booster #box". "" without a set or a kind of product."""
    if product_set is None:
        return ""
    marks = [mark for mark, pattern in KIND_MARKS if pattern.search(key_text(name, game_slug))]
    if not marks:
        return ""
    return " ".join([*sorted(naming_words(name, game_slug) - set_words(product_set, game_slug)), *marks])


def names_set(name, product_set, slug=""):
    """Whether ``name`` names the set it is filed under: the set's name, the part of it after a series ("Delta Reign"
    of "Mega Evolution—Delta Reign"), or its code. A box whose name does not is never taken for the set's box by its
    other words (matching.one_box): "Stellar Crown Booster Display" filed under Surging Sparks is filed wrong."""
    import re

    def spaced(text):
        return " " + " ".join(re.findall(r"\w+", (text or "").lower())) + " "

    text = spaced(name)
    whole = product_set.name or ""
    parts = [whole] + [part for sep in ("—", "–", "-", ":") for part in whole.split(sep)[1:]] + [product_set.code or ""]
    for part in parts:
        words = spaced(part)
        if words.strip() and len(words.strip()) >= 3 and words in text:
            return True
    return bool(set_codes(name, slug) & set_codes(f"{whole} {product_set.code or ''}", slug))


_remembered = threading.local()


@contextmanager
def sets_remembered():
    """Within it, other_set_words reads each set's other sets once, not once a pair: for a walk over every product
    (duplicate_pairs, the hourly merge, the duplicate checks), which asked once for each pair of boxes it compared.
    Each thread its own, and forgotten when the walk ends, so a set added later is always seen."""
    if getattr(_remembered, "sets", None) is not None:
        yield
        return
    _remembered.sets = {}
    try:
        yield
    finally:
        _remembered.sets = None


def other_set_words(product_set, slug):
    """The words that name the game's other sets, less ``product_set``'s own (matching.one_box): one query, or none
    for a set already read within sets_remembered."""
    memo = getattr(_remembered, "sets", None)
    key = (product_set.pk, product_set.game_id, product_set.name, product_set.code, slug)
    if memo is not None and key in memo:
        return memo[key]
    own = set_words(product_set, slug)
    words = set()
    for name, code in ProductSet.objects.filter(game_id=product_set.game_id).exclude(pk=product_set.pk).values_list(
            "name", "code"):
        words |= key_words(name, slug) | key_words(code or "", slug)
    found = frozenset(words - own - GENERIC_WORDS - BOX_EDITIONS)
    if memo is not None:
        memo[key] = found
    return found


def without_set(name, product_set):
    """``name`` without its set's own name and code, for comparing two products filed under one set: "30th" in "30th
    Celebration Battle Deck Espeon ex" is the set's, not a number that makes another product (the owner, 30 Nov
    2026, of three pages for one Espeon ex deck: "What is Claude checking if it's letting this shit go"). The name
    as it was when nothing else is left."""
    import re

    if product_set is None:
        return name
    left = name
    for part in (product_set.name, product_set.code):
        if part:
            left = re.sub(rf"(?<![\w]){re.escape(part)}(?![\w])", " ", left, flags=re.I)
    left = " ".join(left.replace(":", " ").split()).strip(" -")
    return left or name


def compared_names(a, b):
    """The two products' names as a rule compares them: without their set's own words when both are filed under
    one set, else as they are."""
    if a.product_set_id and a.product_set_id == b.product_set_id:
        return without_set(a.name, a.product_set), without_set(b.name, b.product_set)
    return a.name, b.name


def core_key(name, game_slug, product_set):
    """For a product filed under a set: the words of its name that are neither the set's nor any kind of product's
    ("espeon" in "Tin Battle Deck Espeon ex"), or "". One product a shop names oddly shares it with its own page:
    "Espeon ex", "Battle Deck Espeon ex" and "Tin Battle Deck Espeon ex" were three pages for one 30th Celebration
    deck. It only points at a pair, and only when the two names' kinds of product agree or one names none."""
    if product_set is None:
        return ""
    words = naming_words(name, game_slug) - set_words(product_set, game_slug) - GENERIC_WORDS
    return " ".join(sorted(words))


def kind_marks(name, game_slug):
    return {mark for mark, pattern in KIND_MARKS if pattern.search(key_text(name, game_slug))}


def kinds_agree(a, b, game_slug):
    """Whether two names' kinds of product can be one: one names none, or they share one ("Tin Battle Deck" and
    "Battle Deck" both say deck; "Tin" and "Battle Deck" do not)."""
    first, second = kind_marks(a, game_slug), kind_marks(b, game_slug)
    return not first or not second or bool(first & second)


# Keys that only point at a pair: the two names must also agree on everything the hourly merge checks, and on
# their size and wrapping, before the pair is offered.
POINTING_KEYS = {"code", "set", "set_ex", "stems", "core", "box"}
# Of those, the keys of one set: its two products' names are compared without the set's own words.
SET_KEYS = {"set", "set_ex", "core"}
# The letters of each word a stem key keeps: enough to tell words apart, few enough that a shop's slip or plural
# ("Hero's United", "Heroes Unite") falls on the same stem.
STEM = 4


def stem_key(name, game_slug, kind):
    """The first STEM letters of each word that names the product, its numbers whole, with ``kind`` (the product's
    type: a name need not say it, "Scene Box"), or "" when fewer than two words are left or there is no kind. Two names one shop spelt another way share it:
    "Marvel Super Heroes Scene Box Hero's United" and "Marvel Super Heroes Scene Box Heroes Unite" were two pages
    splitting Google's searches between them (the owner, 28 Nov 2026, from Search Console). It only points at a pair,
    for Claude or the owner to say."""
    words = naming_words(name, game_slug)
    stems = {word if word.isdigit() else word[:STEM] for word in words}
    if not kind or sum(1 for stem in stems if not stem.isdigit()) < 2:
        return ""
    return " ".join([*sorted(stems), f"#{kind}"])


def pair_keys(product, language):
    """The keys two names of one product share, each (kind, scope, language, key). A pair needs one in common.

    words: the loose key (merge_key without filler and series words), across product types, since shops
        file one product under two ("Gift Set" and "Gift Box"); the kind of product is in the key.
    letters: the name with its spaces taken out (matching.squash_key): "Marvel Super Heroes Gift Bundle" and
        "Marvel Superheroes Gift Bundle".
    chinese: a Pokémon name's one Simplified Chinese set code, size and kind (translations differ).
    code: a name's one set code, size and kind ("Eeveelutions Terastal Festival ex sv8a" and "Terastal
        Festival sv8a High Class Booster Box").
    set: for a product filed under a set, its words that are not the set's, with its kind.
    set_ex: the same for a Pokémon product, without "ex", which shops write or leave out of a tin's or a box's
        name ("30th Celebration Greninja Tin", "30th Celebration Greninja ex Tin"). It only points at a pair:
        the names differ, so the owner or Claude says whether they are one.
    stems: the first letters of each naming word, with the kind (stem_key): one name with a slip or a plural in
        another place. It only points at a pair.
    barcode: the same barcode, the product's own or the one its shops agree on (with_barcodes gives it).
    """
    from catalogue.importers import ean_key

    slug = product.game.slug
    family = language_family(language)
    keys = [
        ("words", product.game_id, family, loose_key(product.name, slug)),
        ("letters", product.game_id, family, squash_key(product.name, slug)),
        ("chinese", product.game_id, family, chinese_code_key(product.name, slug)),
        ("code", product.game_id, family, code_key(product.name, slug)),
        ("stems", product.game_id, family, stem_key(product.name, slug, product.product_type)),
        ("barcode", product.game_id, family, getattr(product, "known_barcode", "") or ean_key(product.ean)),
    ]
    # Each of its other barcodes too, one for each market.
    for code in sorted(set(getattr(product, "known_barcodes", ())) - {keys[-1][-1]}):
        keys.append(("barcode", product.game_id, family, code))
    if product.product_set_id:
        in_set = set_key(product.name, slug, product.product_set)
        keys.append(("set", product.product_set_id, family, in_set))
        if slug == "pokemon" and in_set:
            keys.append(("set_ex", product.product_set_id, family, " ".join(w for w in in_set.split() if w != "ex")))
        keys.append(("core", product.product_set_id, family, core_key(product.name, slug, product.product_set)))
        keys.append(("box", product.product_set_id, family, box_key(product, family)))
    return [key for key in keys if key[-1]]


# Words that can be another edition or only a shop's own. Two of one set, kind and character that differ by nothing else
# are asked about rather than passed over in silence, as the Premium pages of 30th Celebration's figure collections were
# (the owner, 26 Dec 2026). Never merged on this alone.
SHOP_SIZE_WORDS = re.compile(r"\b(?:premium(?! edition\b)|standard)\b", re.I)


def pair_offered(kind, a, b):
    """Whether two products a key of ``kind`` groups are offered as a pair: a key that only points needs the two
    names to agree on every point a rule checks (points_at_one_product), a set's own key without the set's words,
    and the core key their kinds of product to agree too."""
    if kind not in POINTING_KEYS:
        return True
    slug = a.game.slug
    if kind == "core" and not kinds_agree(a.name, b.name, slug):
        return False
    if kind == "box":
        if a.product_type != b.product_type or not a.product_set_id or not names_set(a.name, a.product_set, slug) \
                or not names_set(b.name, b.product_set, slug):
            return False
        return one_box(*compared_names(a, b), slug, set_words(a.product_set, slug), other_set_words(a.product_set, slug))
    if points_at_one_product(a.name, b.name, slug):
        return True
    if kind == "core" and a.product_type == b.product_type and a.product_type not in ONE_A_SET \
            and points_at_one_product(*(SHOP_SIZE_WORDS.sub(" ", name) for name in compared_names(a, b)), slug):
        return True
    # The set's own words only ever take a difference away ("30th" is the set's), never make one.
    first, second = compared_names(a, b) if kind in SET_KEYS else (a.name, b.name)
    return (first, second) != (a.name, b.name) and points_at_one_product(first, second, slug)


def points_at_one_product(a, b, game_slug):
    """For two names a pointing key pairs: whether their numbers, set codes, booster kinds, the words that
    mark another product, and their size and wrapping all agree (a case, an unwrapped box or a half box is
    not the box)."""
    return (same_product(a, b, game_slug)
            and not (naming_words(a, game_slug) ^ naming_words(b, game_slug)) & (VARIANT_WORDS | BOX_SIZES))


def keep_order(product, language):
    """Which of two products to keep: most listings, then one whose name says what kind of product it is ("Espeon
    ex" kept over "30th Celebration Battle Deck Espeon ex" left the page saying nothing of a deck), then one whose
    name says its language in words (the page then says it too), then one with an image, then the shortest name.
    Needs ``listing_total``."""
    return (-product.listing_total, not kind_marks(product.name, product.game.slug),
            not says_language(product.name, language), not product.image, not product.image_url, len(product.name),
            product.pk)


def shown_products():
    """Every product shown on the site, with its game, set and listing count, in one query."""
    from django.db.models import Count

    return Product.objects.filter(is_active=True).select_related("game", "product_set").annotate(
        listing_total=Count("listings")).order_by("pk")


@sets_remembered()
def duplicate_pairs(products=None):
    """[(keep, other)] for every two products shown on the site that may be one product: they share a key
    of pair_keys, in one game and language. Each pair stands alone, so a product that only looks like one
    of a group is never pulled in with the rest. Two queries (the products, and their shops' barcodes), or one
    for ``products`` from shown_products."""
    products = with_barcodes(shown_products() if products is None else products)
    said = {product.pk: product_language(product) for product in products}
    by_pk = {product.pk: product for product in products}
    buckets = defaultdict(list)
    for product in products:
        for key in pair_keys(product, said[product.pk]):
            buckets[key].append(product.pk)
    pairs = {}
    for (kind, *_), pks in buckets.items():
        for i, first in enumerate(pks):
            for second in pks[i + 1:]:
                pair = (first, second)
                if pair in pairs and pairs[pair]:
                    continue
                pairs[pair] = pair_offered(kind, by_pk[first], by_pk[second])
    found = []
    for (first, second), offered in pairs.items():
        if not offered:
            continue
        a, b = by_pk[first], by_pk[second]
        keep, other = (a, b) if keep_order(a, said[a.pk]) <= keep_order(b, said[b.pk]) else (b, a)
        found.append((keep, other))
    return sorted(found, key=lambda pair: (pair[0].name, pair[0].pk, pair[1].name, pair[1].pk))


def names_agree(keep, other):
    """Whether two products' names say they are one product on every point a rule can check: one game and
    language, the same words once shop wording is set aside (loose_key, across product types), nothing
    why_not_merge finds (numbers, set codes, booster kinds, words that mark another product), and no size
    or wrapping only one of them has. A shared set code is not enough: "Checklane Blister Kingambit" and
    "Checklane Blister Annihilape" carry one. The judge lets a fairly sure "same" from Claude merge such a
    pair; barcodes and prices are its own to check."""
    if keep.game_id != other.game_id:
        return False
    if product_language(keep) != product_language(other):
        return False
    slug = keep.game.slug
    words = loose_key(keep.name, slug)
    if not words or words != loose_key(other.name, slug) or why_not_merge(keep, other):
        return False
    return not (naming_words(keep.name, slug) ^ naming_words(other.name, slug)) & (VARIANT_WORDS | BOX_SIZES)


def share_a_key(a, b):
    """Whether duplicate_pairs pairs these two products (with game and set loaded), whatever their shops say."""
    first = set(pair_keys(a, product_language(a)))
    common = [key for key in pair_keys(b, product_language(b)) if key in first]
    return any(pair_offered(kind, a, b) for kind, *_ in common)


def game_slug_of(product):
    """The game's slug of a product, or of the workbook's plain record of one."""
    slug = getattr(product, "game_slug", None)
    if slug is not None:
        return slug
    return product.game.slug if product.game_id else ""


def why_not_merge(keep, other, apart=frozenset()):
    """Why two products a key groups must not be merged without a person or Claude, or "" when it is safe.
    ``apart`` holds the pairs the owner said are not the same (checks.kept_apart).

    Two products of one set are also compared without the set's own words, and a difference only the set's words
    made is none: "30th" in "30th Celebration Battle Deck Espeon ex" is the set's, not another product's number.
    The set's words never make a difference that was not there."""
    if frozenset((keep.pk, other.pk)) in apart:
        return "you said they are not the same"
    why = names_conflict(keep, other)
    if why == CODES_DIFFER and series_slip(keep, other):
        why = names_conflict(_named(keep, series_off(keep.name)), _named(other, series_off(other.name)))
    if why and getattr(keep, "product_set_id", None) and keep.product_set_id == other.product_set_id:
        first, second = compared_names(keep, other)
        if (first, second) != (keep.name, other.name) and identifying(key_words(first, game_slug_of(keep))) \
                and identifying(key_words(second, game_slug_of(keep))):
            return names_conflict(_named(keep, first), _named(other, second))
    return why


CODES_DIFFER = "their set codes differ"
# Pokémon's series as shops write them before a set's name.
SERIES_WORDS = re.compile(r"\b(?:pok[eé]mon\s+)?(?:scarlet\s*(?:&|and)\s*violet|s\s*&\s*v|sv|mega\s+evolutions?|me|"
                          r"sword\s*(?:&|and)\s*shield|swsh)\b(?!\s*\d)", re.I)


def series_off(name):
    return " ".join(SERIES_WORDS.sub(" ", name or "").split()) or name


def series_slip(keep, other):
    """Whether two names differ only in the series a shop put before one set both are filed under and both name:
    "Scarlet & Violet Ascended Heroes Elite Trainer Box" is Mega Evolution's Ascended Heroes, a shop's slip. Never where
    a set code with a number says otherwise, nor a set named only by its series ("Scarlet & Violet Base Set")."""
    pset = getattr(keep, "product_set", None)
    if game_slug_of(keep) != "pokemon" or pset is None or keep.product_set_id != getattr(other, "product_set_id", None):
        return False
    first, second = set_codes(keep.name, "pokemon"), set_codes(other.name, "pokemon")
    if first and second and first != second:
        return False
    return all(names_set(series_off(product.name), pset, "pokemon") for product in (keep, other)) \
        and bool(series_off(pset.name).strip()) and series_off(pset.name).lower() not in ("base", "base set")


def names_conflict(keep, other):
    """What in two products' names says they are two products, or ""."""
    if lorcana_set_numbers_differ(keep.name, other.name, game_slug_of(keep)):
        # Before the letters: they leave Lorcana's set numbers out as the keys do.
        return "their set numbers differ"
    if same_letters(keep.name, other.name, game_slug_of(keep)):
        # One name with the spaces in other places: nothing below can differ but how it reads a split word
        # ("Jumpstart Booster" and "Jump Start Booster").
        return ""
    if numbers_differ(keep.name, other.name, game_slug_of(keep)):
        return "their numbers differ"
    if codes_differ(keep.name, other.name, game_slug_of(keep)):
        return CODES_DIFFER
    if booster_kinds(keep.name) != booster_kinds(other.name):
        return "their booster kinds differ"
    if marked_different(keep.name) != marked_different(other.name):
        return "one says Collector's Edition, Case or the like and the other does not"
    if box_names_differ(keep, other):
        return "one is a half box, a case or another edition of the box, or each has a name of its own"
    # The rule every shop read applies to a title (matching.contradiction): a Pokémon Center edition, a damaged
    # or unwrapped box, another unit of sale or pack count is never merged into the plain product.
    why = contradiction(keep.name, other.name, game_slug_of(keep))
    if why:
        return f"their names differ: {why}"
    return ""


def _named(product, name):
    """``product`` as why_not_merge reads it, with ``name`` in place of its own (a light copy, never saved)."""
    if name == product.name:
        return product
    from copy import copy

    named = copy(product)
    named.name = name
    return named


class Command(BaseCommand):
    help = "Merge products whose names identify the same thing."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--loose", action="store_true", help="Also ignore filler and series words. Review a dry run first.")

    def handle(self, *args, dry_run=False, loose=False, **options):
        with sets_remembered():
            self.merge(dry_run, loose)

    def merge(self, dry_run, loose):
        from catalogue.checks import LEAVES_THE_SITE, kept_apart, shop_listings, shops_in_the_way

        merged = moved = 0
        # His Not the same (on Things to check or in his spreadsheet) stands, and so does an Undo of a merge:
        # such a pair is never merged here.
        apart = kept_apart() | undone_merges()
        shops = shop_listings()
        prices = shop_prices()
        # Each merge is its own short transaction, so one that fails leaves the earlier ones merged and
        # nothing else waits for the whole walk. A dry run wraps them all and rolls back.
        with transaction.atomic() if dry_run else nullcontext():
            for keep, group in duplicate_groups(loose):
                if len(group) == 1 and shared_shops(keep, group[0], shops):
                    # One item a shop lists on two pages: the page kept is the one holding that shop's listing
                    # still being checked, so its price goes on updating.
                    other = group[0]
                    both = shared_shops(keep, other, shops)
                    ours, theirs_prices = prices.get(keep.pk, {}), prices.get(other.pk, {})
                    if same_item_twice(shops.get(keep.pk, {}), shops.get(other.pk, {}), ours, theirs_prices) \
                            and same_item_twice(shops.get(other.pk, {}), shops.get(keep.pk, {}), theirs_prices, ours) \
                            and not fresher_shown(ours, theirs_prices, both) and fresher_shown(theirs_prices, ours, both):
                        keep, group = other, [keep]
                others, taken = [], dict(shops.get(keep.pk, {}))
                taken_prices = dict(prices.get(keep.pk, {}))
                for other in group:
                    theirs = shops.get(other.pk, {})
                    why = why_not_merge(keep, other, apart)
                    if not why:
                        # Never two that conflict through a third: "Dynamax Clash cs1a" and "cs1b" each meet a
                        # "Dynamax Clash" with no code, and are two products.
                        for accepted, _twice in others:
                            clash = why_not_merge(accepted, other, apart)
                            if clash:
                                why = f"{clash} beside {accepted.name}"
                                break
                    twice = False
                    if not why:
                        # A shop showing both, or two of the others, sells two products, unless it has them at the
                        # same price: one item it lists on two pages, merged while the kept page holds the shop's
                        # listing still being checked.
                        why = shops_in_the_way(taken, theirs)
                        if why == LEAVES_THE_SITE and hidden_is_another_page(
                                [keep, *(accepted for accepted, _twice in others)], other, taken, theirs):
                            why = ""
                        filed_apart = keep.product_set_id and other.product_set_id and keep.product_set_id != other.product_set_id
                        if why and not filed_apart and same_item_twice(taken, theirs, taken_prices, prices.get(other.pk, {})):
                            from catalogue.checks import shown_at

                            both = shown_at(taken) & shown_at(theirs)
                            if fresher_shown(taken_prices, prices.get(other.pk, {}), both):
                                why, twice = "", True
                            else:
                                why = "a shop lists both at one price, and its newer listing is on the other page"
                    if why:
                        self.stdout.write(f"left: {other.name} and {keep.name}, {why}")
                        continue
                    taken.update({shop: shown or taken.get(shop, False) for shop, shown in theirs.items()})
                    for shop, row in prices.get(other.pk, {}).items():
                        taken_prices.setdefault(shop, row)
                    others.append((other, twice))
                if not others:
                    continue
                self.stdout.write(f"{'would keep' if dry_run else 'kept'}: {keep.name}")
                for other, twice in others:
                    self.stdout.write(f"    merged: {other.name}{' (one shop lists both, at one price)' if twice else ''}")
                merged += len(others)
                if dry_run:
                    continue
                for other, twice in others:
                    with transaction.atomic():
                        why = (TWICE_WHY if twice else HOURLY_WHY if not by_barcode(keep, other)
                               else BARCODE_WHY if names_nest(keep, other) else SHOWN_WHY)
                        answer = merge_with_undo(keep, other, why)
                    moved += sum(len(entry["listings"]) for entry in answer.undo_note["others"])
            if dry_run:
                transaction.set_rollback(True)
        if merged and not dry_run:
            from catalogue.signals import clear_list_caches

            clear_list_caches(force=True)
        shown = Product.objects.filter(is_active=True).count()
        self.stdout.write(f"{merged} products merged, {moved} listings moved. {shown} products are shown.")


# How close two names are, from the rules alone (Claude's own rating is shown beside it). The headings say what was
# matched, never that the pair is the same: until 15 Dec 2026 the first read "Certain", and held pairs Claude had
# rated "different, sure" (a pack and a box of one set). The owner: "Certain is misleading".
CERTAIN, LIKELY, POSSIBLE, DIFFERENT = "certain", "likely", "possible", "different"
CERTAINTY_LABELS = {
    CERTAIN: "Strong name match: same name, numbers and language, or one barcode and one name within the other",
    LIKELY: "Close name match: same product words, one detail to check",
    POSSIBLE: "Loose match: shares a code or set only",
    DIFFERENT: "Names differ: a number, language, edition or kind differs",
}


def certainty(keep, other):
    """One of CERTAIN, LIKELY, POSSIBLE or DIFFERENT for a pair duplicate_pairs found.

    DIFFERENT is any conflict why_not_merge names. CERTAIN is the strict key the hourly merge uses, of the same
    kind of product. LIKELY shares the loose key of the same kind. Anything else only shares a code or set."""
    if why_not_merge(keep, other):
        return DIFFERENT
    if product_language(keep) != product_language(other):
        return DIFFERENT
    if by_barcode(keep, other) and barcode_names_agree(keep, other):
        return CERTAIN   # one barcode, and names that agree: the hourly tidy merges them
    if keep.product_type != other.product_type:
        return POSSIBLE
    slug = keep.game.slug
    # As they are, then for two products of one set without the set's own words, as why_not_merge compares them.
    for first, second in dict.fromkeys([(keep.name, other.name), compared_names(keep, other)]):
        if merge_key(first, slug) == merge_key(second, slug) and merge_key(first, slug):
            return CERTAIN
        if same_letters(first, second, slug):
            return CERTAIN
        if loose_key(first, slug) == loose_key(second, slug) and loose_key(first, slug):
            return LIKELY
    return POSSIBLE
