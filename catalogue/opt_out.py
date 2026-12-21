"""
Shops that asked not to be on RipRaptor, kept for good (models.ShopOptOut).

The owner's brief of 21 Dec 2026, before a news site wrote about RipRaptor: "Ensure the retailer opt-out process prevents
subsequent automatic reactivation". Until then a shop taken off on request was only switched off. Nothing switched it
back on by itself, but nothing said why it was off either: ticking it in Admin, Try again on Add shops, discover_shops
or a second entry under another name would have brought it back.

Now the request is a record of its own, by web address, and it is asked:

- before any request is sent to a shop (robots.check), so nothing reads it: not a price read, a stock check, a picture
  check, the stockist finder, the delivery check or a laptop helper;
- when a shop is saved (Retailer.save): one at that address is never switched on, whoever or whatever saves it, and
  Admin says why (Retailer.clean);
- when a shop is added (Add shops, List your shop, discover_shops, setup_shops at every update).

It holds the business's name and web address, never the person who asked, so it is kept when the request itself is
deleted a year later (inbox.shops.purge). It ends only when the owner writes down why (lift), which is for a shop that
asks to come back.
"""

import logging
from urllib.parse import urlsplit

from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

KEY = "shop-opt-outs"
KEPT_FOR = 3600
# Addresses many shops share: an opt-out for one of these would take every shop on it off, so it is refused.
SHARED = {"myshopify.com", "shopify.com", "ebay.co.uk", "ebay.com", "amazon.co.uk", "amazon.com", "etsy.com",
          "wixsite.com", "wordpress.com", "square.site", "bigcartel.com", "co.uk", "org.uk", "com", "uk", "facebook.com"}


def host_of(address):
    """The host of a web address, or of one typed without https://, lower case and without "www."."""
    address = (address or "").strip()
    if address and "://" not in address:
        address = "https://" + address
    try:
        host = (urlsplit(address).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return host.removeprefix("www.")


def hosts():
    """Every host opted out now. Read from the cache; one query an hour, and after any change (forget)."""
    found = cache.get(KEY)
    if found is None:
        from .models import ShopOptOut

        found = frozenset(ShopOptOut.objects.filter(lifted_at__isnull=True).values_list("host", flat=True))
        cache.set(KEY, found, KEPT_FOR)
    return found


def forget():
    cache.delete(KEY)


def covers(*addresses):
    """The opted-out host that one of ``addresses`` is at, or inside (shop.example.co.uk for example.co.uk), or ""."""
    out = hosts()
    if not out:
        return ""
    for address in addresses:
        parts = host_of(address).split(".")
        for n in range(len(parts) - 1):
            if (host := ".".join(parts[n:])) in out:
                return host
    return ""


def record(name, *addresses, how="", note="", asked_on=None, by=""):
    """Keep that the shop at ``addresses`` asked to stay off, one row a host. Returns the hosts now opted out. An
    opt-out lifted before is in force again. Every shop at one of them is switched off, its pictures are replaced
    (let_go_pictures), and its history says so (ShopNote)."""
    from .models import Retailer, ShopNote, ShopOptOut

    now = timezone.now()
    wanted = [host for host in dict.fromkeys(host_of(address) for address in addresses)
              if host and "." in host and host not in SHARED]
    fresh = set()
    for host in wanted:
        row, made = ShopOptOut.objects.get_or_create(host=host, defaults={
            "name": name[:120], "how": how or ShopOptOut.How.OTHER, "note": note[:300], "asked_on": asked_on or timezone.localdate(now)})
        if not made and row.lifted_at is not None:
            row.lifted_at, row.lifted_note, row.asked_on = None, "", asked_on or timezone.localdate(now)
            row.how, row.note = how or row.how, note[:300] or row.note
            row.save()
            made = True
        if made:
            fresh.add(host)
    forget()
    for shop in Retailer.objects.all():
        host = covers(shop.website, shop.source_url)
        if host and (shop.is_active or host in fresh):
            if shop.is_active:
                shop.is_active = False
                shop.save(update_fields=["is_active"])     # saved, not updated, so the pages kept ready are cleared
            ShopNote.record(shop, ShopNote.Reason.OPTED_OUT, note, by)
            let_go_pictures(shop)
    return wanted


def lift(row, why, by=""):
    """End an opt-out: the shop asked to come back. ``why`` is kept with it. The shop stays switched off until the owner
    switches it on, or adds it."""
    from .models import Retailer, ShopNote

    if not (why or "").strip():
        raise ValueError("Say why: who at the shop asked to come back, and when.")
    row.lifted_at, row.lifted_note = timezone.now(), why.strip()[:300]
    row.save()
    forget()
    for shop in Retailer.objects.all():
        if host_of(shop.website) == row.host or host_of(shop.source_url) == row.host:
            ShopNote.record(shop, ShopNote.Reason.OPTED_BACK, why.strip(), by)


def let_go_pictures(shop):
    """The shop's own photos stop standing for products here: each gives way to another shop's picture of the product,
    else its outline, and is never used again (pictures.refuse). Only pictures this shop is known to have given, from
    its pages (ShopProduct) or its address. Returns how many. No request is made."""
    from . import pictures
    from .models import Product, ShopProduct

    given = set(ShopProduct.objects.filter(retailer=shop).exclude(image_url="").values_list("image_url", flat=True))
    host = host_of(shop.website)
    let_go = 0
    products = Product.objects.exclude(image_url="").filter(image="", listings__retailer=shop).distinct()
    for product in products:
        if product.image_url in given or (host and host_of(product.image_url) == host):
            pictures.refuse(product, look=lambda url: pictures.UNKNOWN if url in given or covers(url) else pictures.OK)
            let_go += 1
    return let_go


def adopt():
    """Opt-outs for the shops taken off on request before they were kept (inbox.ShopRemoval.removed_at). Run by every
    update (setup_shops); a second run changes nothing. Returns the names."""
    from inbox.models import ShopRemoval

    done = []
    known = set()
    from .models import ShopOptOut

    known.update(ShopOptOut.objects.values_list("host", flat=True))
    for asked in ShopRemoval.objects.filter(removed_at__isnull=False).select_related("retailer"):
        addresses = [asked.domain] + ([asked.retailer.website, asked.retailer.source_url] if asked.retailer else [])
        new = [address for address in addresses if (host := host_of(address)) and host not in known]
        if new:
            name = asked.retailer.name if asked.retailer else asked.domain
            made = record(name, *new, how=ShopOptOut.How.FORM, asked_on=timezone.localdate(asked.created_at))
            known.update(made)
            done.append(name)
    return done
