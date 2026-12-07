"""
Admin, Add a barcode: give a product its barcode in two taps. Staff only, never for editors.

The owner, 7 Dec 2026, scanned a tin the site had under no barcode and sent a photo of it: "Added barcode image. We
must have a record of barcode". A product learns its barcode from its shops on its own (catalogue/barcodes.py), but a
product no shop gives a barcode for has to be told. Signed in, a scan or a search for a barcode no product has links
here with the number (browse.html): search for the product, tap This one, and it is saved, so the next scan opens it
and the next shop that gives the barcode is matched to it.

A barcode another product shown has is refused, naming it: they may be one product (Merge two products) or two.
A product that has a different barcode is refused too, and changed on its own Admin page if that one is wrong.
"""

from urllib.parse import urlencode

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from catalogue import codes
from catalogue.importers import ean_key, valid_gtin
from catalogue.models import Product
from catalogue.search import apply_search
from guides.access import not_for_editors

RESULTS = 20


def holders(code):
    """The products shown that have this barcode as their own."""
    forms = codes.barcode_forms(code)
    return list(Product.objects.filter(is_active=True, ean__in=forms).order_by("name")) if forms else []


def save_barcode(product, code):
    """Give ``product`` the barcode ``code``. Returns why not, or "" when it is saved."""
    if not code or not valid_gtin(code):
        return "That is not a whole barcode: check the digits under the bars."
    if product is None:
        return "Choose the product it belongs to."
    others = [held for held in holders(code) if held.pk != product.pk]
    if others:
        return (f"{others[0].name} already has this barcode. If they are one product, use Merge two products; "
                "if not, one of them has the wrong one.")
    if product.ean and ean_key(product.ean) != ean_key(code):
        return (f"{product.name} already has the barcode {product.ean}. If that one is wrong, change it on the "
                "product's own page in Admin.")
    product.ean = code
    product.save(update_fields=["ean"])
    return ""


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
        messages.success(request, f"Saved: {code} is the barcode of {product.name}. A scan now opens it.")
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
