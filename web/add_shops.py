"""
Add shops: the owner pastes shop addresses, and the background reader checks each one and adds those that pass
(catalogue/shop_adding.py). Staff only, never for editors. The owner, 8 Nov 2026: "find how they are connecting 208
shops, we need to best this", and the bulk Add shops tool was the first of the two answers.

An added shop says here whether it connects, and can be deleted from here. The page remembers a shop that was added
and deleted, with when and why, and offers Try again. The owner, 15 Dec 2026: "if a shop, once we've added it, is shit
and won't connect for whatever reason, we should be able to just delete it again ... it always remembers if you've
added it in the past and just says that you've added this in the past, didn't work. Do you want to try again".
"""

from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.http import require_http_methods

from catalogue import crawl, shop_adding
from catalogue.models import AffiliateSale, ImportRun, Listing, OutboundClick, Retailer, ShopToAdd
from guides.access import not_for_editors

SHOWN = 200
SEEN_MOST = 50      # rows pasted again that are shown at the top
# A read started within this long is taken as still going, so its shop is not deleted under it (as on Crawl health).
READING_FOR = timedelta(hours=1)
# Shops set up on pages of their own, with their keys, or priced by hand: never deleted from here.
NOT_FROM_HERE = (Retailer.Source.MANUAL, Retailer.Source.EBAY, Retailer.Source.AMAZON)


def past_words(row):
    """What the page remembers of a shop that was added and deleted: when, how often and why."""
    if not row.removed_times or row.removed_at is None:
        return ""
    when = date_format(timezone.localtime(row.removed_at), "j M Y")
    times = {1: "", 2: ", twice now"}.get(row.removed_times, f", {row.removed_times} times now")
    why = f": {row.removed_why}" if row.removed_why else "."
    if row.status == ShopToAdd.Status.REMOVED:
        return f"You added this before and deleted it on {when}{times}{why}"
    return f"Added before and deleted on {when}{times}{why}"


def dress(rows, now):
    """Give each row what the page shows beside it: what is remembered, whether its shop connects, and whether it can
    be deleted from here. One query for the shops' prices."""
    shops = {row.retailer_id for row in rows if row.retailer_id}
    prices = dict(Listing.objects.filter(retailer_id__in=shops).values("retailer_id")
                  .annotate(n=Count("pk")).values_list("retailer_id", "n")) if shops else {}
    for row in rows:
        row.past = past_words(row)
        row.reading, row.failing, row.can_delete = "", False, False
        shop = row.retailer if row.retailer_id else None
        if shop is not None and row.status in (ShopToAdd.Status.ADDED, ShopToAdd.Status.ALREADY):
            row.reading, row.failing = shop_adding.reading_words(shop, prices.get(shop.pk, 0), now)
            row.can_delete = row.status == ShopToAdd.Status.ADDED and shop.source_type not in NOT_FROM_HERE
    return rows


def has_history(shop):
    """Whether deleting ``shop`` takes anything a report or a shopper would miss: prices, clicks or sales. A shop that
    never connected has none, and goes at one tap; any other is deleted from the page that says what goes with it."""
    return (Listing.objects.filter(retailer=shop).exists()
            or OutboundClick.objects.people().filter(retailer=shop).exists()   # the clicks the reports count
            or AffiliateSale.objects.filter(retailer=shop).exists())


def delete_from_here(request, row):
    """Delete the shop ``row`` added. Returns where to go next."""
    if not request.user.has_perm("catalogue.delete_retailer"):
        raise PermissionDenied
    shop = row.retailer
    if shop is None or row.status != ShopToAdd.Status.ADDED or shop.source_type in NOT_FROM_HERE:
        messages.warning(request, "That shop is not one this page can delete. Delete it on Crawl health.")
        return reverse("add_shops")
    if ImportRun.objects.filter(retailer=shop, finished_at__isnull=True,
                                started_at__gte=timezone.now() - READING_FOR).exists():
        messages.warning(request, f"{shop.name} is being read now, so it was not deleted. Try again in a few minutes.")
        return reverse("add_shops")
    if has_history(shop):
        # It has prices, clicks or sales: the delete page says what goes with it, and comes back here.
        return f"{reverse('crawl_delete', args=[shop.pk])}?from=add-shops"
    name = shop.name
    crawl.delete_shop(shop, by=request.user.get_username(), note="Deleted on Add shops")
    messages.success(request, f"{name} is deleted. This page remembers it: tap Try again beside it to add it back.")
    return reverse("add_shops")


@staff_member_required
@not_for_editors
@require_http_methods(["GET", "POST"])
def add_shops_page(request):
    if request.method == "POST":
        if request.POST.get("delete"):
            row = ShopToAdd.objects.select_related("retailer").filter(pk=request.POST["delete"]).first()
            if row is not None:
                return redirect(delete_from_here(request, row))
        elif request.POST.get("again"):
            row = ShopToAdd.objects.filter(pk=request.POST["again"]).first()
            if row is not None and shop_adding.try_again(row):
                messages.success(request, "It will be checked again within a minute, and added back if it passes."
                                 if row.status == ShopToAdd.Status.REMOVED
                                 else "It will be checked again within a minute.")
        else:
            saved, known, twice = shop_adding.take_rows(request.POST.get("addresses", ""))
            if saved:
                messages.success(request, f"{saved} shop{'s' if saved != 1 else ''} to check. Each is checked within "
                                          "a few minutes and added if it passes.")
            if known:
                messages.info(request, f"{len(known)} address{'es' if len(known) != 1 else ''} already on this list: "
                                       "what happened before is at the top of the list.")
                return redirect(f"{reverse('add_shops')}?{urlencode({'seen': ','.join(str(row.pk) for row in known[:SEEN_MOST])})}")
            if not saved and not known and not twice:
                messages.warning(request, "No shop addresses found. Paste one address per line.")
        return redirect(reverse("add_shops"))
    now = timezone.now()
    asked = [int(pk) for pk in request.GET.get("seen", "").split(",")[:SEEN_MOST] if pk.isdigit()]
    seen = dress(list(ShopToAdd.objects.select_related("retailer").filter(pk__in=asked)), now) if asked else []
    rows = dress(list(ShopToAdd.objects.select_related("retailer")[:SHOWN]), now)
    counts = {status: 0 for status in ShopToAdd.Status.values}
    for status in ShopToAdd.objects.values_list("status", flat=True):
        counts[status] += 1
    response = render(request, "admin/add_shops.html", {
        **admin.site.each_context(request),
        "title": "Add shops",
        "rows": rows, "seen": seen, "counts": counts, "Status": ShopToAdd.Status,
        "more": max(0, sum(counts.values()) - SHOWN),
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
