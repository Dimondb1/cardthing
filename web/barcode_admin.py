"""
Admin, Add a barcode: give a product its barcode in two taps. Staff only, never for editors.

The owner, 7 Dec 2026, scanned a tin the site had under no barcode and sent a photo of it: "Added barcode image. We
must have a record of barcode". A product learns its barcode from its shops on its own (catalogue/barcodes.py), but a
product no shop gives a barcode for has to be told. Signed in, a scan or a search for a barcode no product has links
here with the number (browse.html): search for the product, tap This one, and it is saved, so the next scan opens it
and the next shop that gives the barcode is matched to it.

A barcode another product shown has is refused, naming it: they may be one product (Merge two products) or two.
A product that has a different barcode is refused too, and changed on its own Admin page if that one is wrong.

Admin, Barcodes (barcodes_page) is the other way round, from the products to their barcodes. The owner, 8 Dec 2026:
"Do we have a barcode for everything now? If not why not. And please explain how we will. Do. It." It says how many
products shown have a barcode and, for those without, why (catalogue.barcodes.gap: waiting for the next tidy, another
product has the same one, their shops disagree, no shop gives one, only on eBay or Amazon, no price), each a count to
tap. Under them the products of the reason chosen, the most looked at first, each with what its shops give as buttons
and a box for the number on its own box. Saving is Add a barcode's own (save_barcode), with its refusals.
"""

from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from catalogue import barcodes, codes
from catalogue.importers import ean_key, valid_gtin
from catalogue.models import DailyPageView, Listing, Product, ProductBarcode, Retailer
from catalogue.search import apply_search
from guides.access import not_for_editors

RESULTS = 20
PER_PAGE = 50
VIEW_DAYS = 30
# Each reason a product has no barcode: its heading, and what it means and what to do about it.
WHY = {
    barcodes.WAITING: ("Waiting for the next hourly tidy",
                       "Their shops all give one barcode that no other product has. Each takes it within the hour: "
                       "nothing to do, or tap Use to save it now."),
    barcodes.HELD: ("Another product has the same barcode",
                    "Their shops give a barcode that another product has, or is sold under. Most are one product on "
                    "two pages. The hourly tidy merges those whose names agree and Claude's Possible duplicates sorts "
                    "the rest, so this falls as those are settled: never give one barcode to both. A few are a shop's mistake: type the right number."),
    barcodes.DISAGREE: ("Their shops disagree",
                        "Their shops give two or more different barcodes, so none is taken. Tap the one on the box."),
    barcodes.UNREAD: ("Being read from the shops",
                      "Sold by a Shopify shop whose product list carries no barcode. Each product's own page data is "
                      "read for it, a few hundred an hour, then the next hourly tidy takes it."),
    barcodes.NONE_GIVEN: ("No shop gives one",
                          "Their shops' pages carry no barcode. Type the number from the box, or it is learned "
                          "when a shop that gives one starts to sell it."),
    barcodes.MARKETS: ("Only on eBay or Amazon",
                       "Their only prices are eBay's or Amazon's, and neither teaches a product its barcode."),
    barcodes.NO_PRICE: ("No price at the moment", "No shop has a price shown for them now, so nothing gives one."),
}


def holders(code):
    """The products shown that have this barcode, as their own or as one of their others (one for each market)."""
    forms = codes.barcode_forms(code)
    if not forms:
        return []
    found = Product.objects.filter(Q(ean__in=forms) | Q(other_barcodes__key=forms[0], other_barcodes__refused=False),
                                   is_active=True)
    return list(found.distinct().order_by("name"))


def save_barcode(product, code):
    """Give ``product`` the barcode ``code``: as its own when it has none, else as another of its barcodes, one for
    each market (the owner, 8 Dec 2026, of the Delta Reign pack's UK and US barcodes: "We need to be able to handle
    this as well"). Returns why not, or "" when it is saved."""
    if not code or not valid_gtin(code):
        return "That is not a whole barcode: check the digits under the bars."
    if product is None:
        return "Choose the product it belongs to."
    others = [held for held in holders(code) if held.pk != product.pk]
    if others:
        return (f"{others[0].name} already has this barcode. If they are one product, use Merge two products; "
                "if not, one of them has the wrong one.")
    if not product.ean:
        product.ean = code
        product.save(update_fields=["ean"])
    elif ean_key(product.ean) != ean_key(code):
        ProductBarcode.objects.update_or_create(product=product, key=ean_key(code), defaults={
            "code": code, "refused": False, "source": ProductBarcode.Source.OWNER})
    return ""


def saved_words(product, code):
    """What the owner is told once ``code`` is saved to ``product``."""
    if ean_key(product.ean) == ean_key(code):
        return f"Saved: {code} is the barcode of {product.name}. A scan now opens it."
    return (f"Saved: {code} is now another barcode of {product.name}, beside {product.ean}: one for each market. "
            "A scan of either opens it.")


@staff_member_required
@not_for_editors
@require_http_methods(["GET", "POST"])
def barcode_page(request):
    typed = (request.POST.get("code") or request.GET.get("code") or "").strip()
    code = codes.barcode(typed)
    words = (request.POST.get("q") or request.GET.get("q") or "").strip()[:100]
    if request.method == "POST":
        product = Product.objects.filter(pk=request.POST.get("product") or 0).select_related("game", "product_set").first()
        problem = save_barcode(product, code)
        if problem:
            messages.error(request, problem)
            return redirect(f"{reverse('add_barcode')}?{urlencode({'code': typed, 'q': words})}")
        messages.success(request, saved_words(product, code))
        return redirect(reverse("add_barcode"))
    found = []
    if code and words:
        matched, _terms = apply_search(Product.objects.filter(is_active=True).select_related("game"), words)
        found = list(matched.order_by("name_rank", "name")[:RESULTS])
    response = render(request, "admin/add_barcode.html", {
        **admin.site.each_context(request),
        "title": "Add a barcode",
        "typed": typed,
        "code": code,
        "words": words,
        "found": found,
        "holders": holders(code) if code else [],
    })
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def views_by_slug(today):
    """{product slug: times its page was opened in the last VIEW_DAYS days}. One query."""
    rows = (DailyPageView.objects.filter(kind=DailyPageView.Kind.PRODUCT, date__gte=today - timedelta(days=VIEW_DAYS))
            .values_list("key").annotate(total=Sum("hits")))
    return dict(rows)


def shops_giving(pks):
    """{product pk: {barcode key: [the shops that give it, by name]}} from the shown listings of shops on these
    products. One query."""
    found = {}
    rows = (Listing.objects.filter(is_active=True, product_id__in=pks, shop_ean__gt="")
            .exclude(retailer__source_type__in=(Retailer.Source.AMAZON, Retailer.Source.EBAY))
            .values_list("product_id", "shop_ean", "retailer__name").order_by("retailer__name"))
    for pk, written, shop in rows:
        if valid_gtin(written):
            names = found.setdefault(pk, {}).setdefault(ean_key(written), [])
            if shop not in names:
                names.append(shop)
    return found


def back_to(why, page):
    query = urlencode({name: value for name, value in (("why", why), ("page", page)) if value and value != "1"})
    return reverse("barcodes") + (f"?{query}" if query else "")


@staff_member_required
@not_for_editors
@require_http_methods(["GET", "POST"])
def barcodes_page(request):
    why = request.POST.get("why") or request.GET.get("why") or ""
    why = why if why in WHY else ""
    number = request.POST.get("page") or request.GET.get("page") or "1"
    if request.method == "POST":
        product = Product.objects.filter(pk=request.POST.get("product") or 0, is_active=True).first()
        action = request.POST.get("action") or "save"
        if action == "not" and product is not None and codes.barcode(request.POST.get("code") or ""):
            # Not this product's: never learned for it, and not asked about again.
            code = codes.barcode(request.POST.get("code"))
            ProductBarcode.objects.update_or_create(product=product, key=ean_key(code), defaults={
                "code": code, "refused": True, "source": ProductBarcode.Source.OWNER})
            messages.success(request, f"Noted: {code} is not {product.name}'s. It is not asked about again.")
            return redirect(back_to(why, number) + "#confirm")
        typed = request.POST.getlist("code") if action == "all" else [request.POST.get("code") or ""]
        saved = []
        for one in typed:
            code = codes.barcode(one.strip())
            problem = save_barcode(product, code)
            if problem:
                messages.error(request, problem)
                break
            saved.append(code)
        if saved and product is not None:
            if len(saved) > 1:
                messages.success(request, f"Saved: {', '.join(saved)} are all barcodes of {product.name}, one for each "
                                          "market. A scan of any opens it, and a shop that gives one is matched to it.")
            else:
                messages.success(request, saved_words(product, saved[0]) + " A shop that gives it is matched to it.")
        return redirect(back_to(why, number) + ("#confirm" if action == "also" else ""))
    found = barcodes.gap()
    missing = found["missing"]
    counts = {reason: 0 for reason in barcodes.REASONS}
    for row in missing:
        counts[row["why"]] += 1
    views = views_by_slug(timezone.localdate())
    chosen = sorted((row for row in missing if not why or row["why"] == why),
                    key=lambda row: (-views.get(row["slug"], 0), row["name"].lower(), row["pk"]))
    page = Paginator(chosen, PER_PAGE).get_page(number)
    rows = list(page.object_list)
    wanted = {row["pk"] for row in rows} | {pk for row in rows for pk in row["others"]}
    products = {product.pk: product for product in Product.objects.filter(pk__in=wanted).select_related("game")}
    shops = shops_giving([row["pk"] for row in rows if row["given"]]) if any(row["given"] for row in rows) else {}
    for row in rows:
        row["product"] = products.get(row["pk"])
        row["views"] = views.get(row["slug"], 0)
        row["heading"] = WHY[row["why"]][0]
        row["choices"] = [{"code": code, "shops": shops.get(row["pk"], {}).get(ean_key(code), [])}
                          for code in row["given"]]
        row["same"] = [products[pk] for pk in row["others"] if pk in products]
    # Barcodes its shops give beside a product's own, not clear enough to learn on their own (barcodes.plan): the
    # owner says Also this product's, or Not this product's.
    ask = sorted(found["ask"], key=lambda row: (-views.get(row["slug"], 0), row["name"].lower(), row["pk"]))
    asked = ask[:PER_PAGE]
    for row in asked:
        row["views"] = views.get(row["slug"], 0)
    confirm_products = {product.pk: product for product in Product.objects.filter(
        pk__in=[row["pk"] for row in asked]).select_related("game")} if asked else {}
    for row in asked:
        row["product"] = confirm_products.get(row["pk"])
    shown = found["shown"]
    response = render(request, "admin/barcodes.html", {
        **admin.site.each_context(request),
        "title": "Barcodes",
        "shown": shown,
        "have": found["have"],
        "without": len(missing),
        "percent": found["have"] * 100 / shown if shown else None,
        "reasons": [{"key": reason, "heading": WHY[reason][0], "note": WHY[reason][1], "count": counts[reason],
                     "chosen": reason == why} for reason in barcodes.REASONS],
        "why": why,
        "why_heading": WHY[why][0] if why else "",
        "why_note": WHY[why][1] if why else "",
        "rows": rows,
        "page": page,
        "view_days": VIEW_DAYS,
        "ask": asked,
        "ask_count": len(ask),
    })
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
