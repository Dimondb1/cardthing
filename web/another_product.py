"""
Admin, It is another product: move one shop's price to the product it really is. Staff only, never for editors.

The owner, 8 Dec 2026, of a display of six decks on the single deck's page and a Japanese box on the English one:
"the Price is Right versus hide this one doesn't actually do it. It just needs to be its own separate product."
Things to check links here from each doubtful or excluded price, and from the other shop's price when two shops
disagree. Two ways, both with Undo under Sorted for you (catalogue/moves.py):

* Several sold as one: a display or case of N of this product. The site's own product for it is used when it has one,
  else one is made with the name shown (catalogue/multiples.py). The count comes ready when the shop's page names one.
* Another product on the site: search for it and tap Move here.

Another language has its own form on Things to check (catalogue/language_move.py).
"""

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from catalogue import moves, multiples
from catalogue.models import Listing, Product
from catalogue.search import apply_search
from catalogue.signals import clear_list_caches
from guides.access import not_for_editors

RESULTS = 20
CONTAINERS = ("Display", "Case")


def said_moved(listing_price, shop, home, target, made):
    where = f"{target.name}, a new product. Set its picture on its Admin page" if made else f"{target.name}, which the site had already"
    return f"Moved: £{listing_price} at {shop} is on {where}. {home.name} no longer counts it. Undo is under Sorted for you."


def several(listing, count, container, name, user_id):
    """Move ``listing`` to ``count`` of its product sold as one. Returns (target, made). Raises moves.Refused."""
    product = listing.product
    if not 2 <= count <= multiples.MAX_COUNT:
        raise moves.Refused(f"Type how many are sold as one: a number from 2 to {multiples.MAX_COUNT}.")
    if container not in CONTAINERS:
        raise moves.Refused("Choose a display or a case.")
    unit = multiples.KIND_UNITS.get(product.product_type, ("", "Items"))[1]
    named_as = multiples.Named(count, container, unit, "")
    with transaction.atomic():
        target, made = multiples.target_for(product, named_as, name, user_id)
        if target is None:
            raise moves.Refused(f"The site has no one booster box for {product.name}'s set. Search for the box below "
                                "and tap Move here.")
        moves.move(listing, target, why=f"Several sold as one: a {container.lower()} of {count}", made=made, trust=True)
    return target, made


@staff_member_required
@not_for_editors
@require_http_methods(["GET", "POST"])
def move_page(request):
    pk = request.POST.get("listing") or request.GET.get("listing") or ""
    listing = get_object_or_404(
        Listing.objects.defer(None).select_related("product__game", "product__product_set", "retailer"),
        pk=pk if pk.isdigit() else 0, product__is_active=True)
    product = listing.product
    here = f"{reverse('move_price')}?listing={listing.pk}"
    if request.method == "POST":
        home, price, shop = product, listing.price, listing.retailer.name
        if request.POST.get("price") != str(listing.price):
            messages.warning(request, "That price has changed since the page loaded. Check it again below.")
            return redirect(here)
        try:
            if request.POST.get("action") == "several":
                count = request.POST.get("count", "")
                target, made = several(listing, int(count) if count.isdigit() else 0, request.POST.get("container", ""),
                                       " ".join(request.POST.get("name", "").split()), request.user.pk)
            else:
                target = Product.objects.filter(pk=request.POST.get("target") or 0, is_active=True).first()
                if target is None:
                    raise moves.Refused("Choose the product it is.")
                moves.move(listing, target, why="Another product, chosen by the owner", trust=True)
                made = False
        except moves.Refused as refused:
            messages.error(request, str(refused))
            return redirect(here)
        clear_list_caches(force=True)
        messages.success(request, said_moved(price, shop, home, target, made))
        return redirect(reverse("checks"))
    words = " ".join(request.GET.get("q", "").split())[:100]
    found = []
    if words:
        matched, _terms = apply_search(Product.objects.filter(is_active=True).exclude(pk=product.pk).select_related("game"),
                                       words)
        found = list(matched.order_by("name_rank", "name")[:RESULTS])
    counts = multiples.named(product.product_type, listing.title, listing.description)
    first = counts[0] if counts else None
    count = first.count if first else ""
    container = first.container if first else "Display"
    response = render(request, "admin/another_product.html", {
        **admin.site.each_context(request),
        "title": "It is another product",
        "listing": listing, "product": product, "words": words, "found": found,
        "count": count, "container": container, "containers": CONTAINERS,
        "page_says": first.words if first else "",
        "several_name": multiples.several_name(product, first.count, first.container, first.unit) if first else "",
        "pack": product.product_type in multiples.PACKS,
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
