"""
For shops, at /for-shops/: how RipRaptor reads a shop, what its labels mean and the rules behind them, how a shop puts
something right, and how it comes off. The Geek Native brief, 21 Dec 2026: "a clear retailer-facing process" to
challenge a label, report wrong information, send new evidence or ask to be left out, with "a manageable review
process, audit trail, realistic response expectations".

The figures on the page are the ones the code uses (catalogue/shop_check.py for the labels, inbox/corrections.py for how
long an answer takes), so the page cannot say one thing while the site does another. The form is stored by
inbox/corrections.py for the owner; it changes nothing by itself. Coming off is the form Remove my shop already is.

A plain form, so it works without script. A sent one goes on to the thanks page whatever happened, so the page never
says what is already open for a shop.
"""

from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from catalogue import insights, robots, shop_check
from inbox import corrections, shops
from inbox.models import Correction

from .views import breadcrumbs_json, ld_json, text

FIELDS = ("name", "shop_url", "email", "message")
KINDS = [(kind, f"forshops.form.kind.{kind}") for kind in (Correction.Kind.DETAILS, Correction.Kind.LABEL,
                                                           Correction.Kind.EVIDENCE)]


def figures():
    """The numbers the page's text names, from the code that uses them."""
    return {"checked": shop_check.CHECKED_FROM, "checked_reviews": shop_check.CHECKED_REVIEWS,
            "caution": shop_check.CAUTION_UNDER, "caution_reviews": shop_check.CAUTION_REVIEWS,
            "months": round(shop_check.LOOK_AGAIN_DAYS / 30.5), "answer": corrections.ANSWER_DAYS,
            "remove": corrections.REMOVE_DAYS, "agent": robots.AGENT_NAME}


@require_http_methods(["GET", "POST"])
def for_shops(request):
    values, error = {**dict.fromkeys(FIELDS, ""), "kind": "", "page": ""}, ""
    if request.method == "POST":
        try:
            length = int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = shops.MAX_BODY + 1
        if length > shops.MAX_BODY:
            return HttpResponse(status=413)
        thanks = HttpResponseRedirect(reverse("web:for_shops_thanks"))
        if request.POST.get("website"):
            return thanks   # the hidden field is only ever filled by robots
        values = {name: request.POST.get(name, "")[:shops.MAX_MESSAGE * 2].strip() for name in (*FIELDS, "kind", "page")}
        try:
            corrections.ask(values["kind"], shops.clean(**{name: values[name] for name in FIELDS}),
                            insights.client_ip(request), page=values["page"])
        except shops.Invalid as exc:
            where = exc.args[0]
            error = f"forshops.form.{where}_missing" if where in ("kind", "say") else f"listshop.form.{where}_invalid"
        except shops.Refused:
            error = "listshop.form.busy"
        else:
            return thanks
    heading, path = text(request, "forshops.title"), reverse("web:for_shops")
    # A scorecard's link names its shop and that it is about the label, so the form opens with both filled in.
    if request.method == "GET" and request.GET.get("about") in dict(KINDS):
        values["kind"] = request.GET["about"]
    return render(request, "web/for_shops.html", {
        "heading": heading, "values": values, "error": error, "kinds": KINDS, "fig": figures(),
        "limits": {"name": shops.MAX_NAME, "url": shops.MAX_URL, "message": shops.MAX_MESSAGE},
        "meta_title": text(request, "forshops.meta_title"),
        "meta_description": text(request, "meta.forshops.description"),
        "canonical_url": request.build_absolute_uri(path),
        "structured_json": ld_json(breadcrumbs_json(request, [(heading, path)])),
    })


@require_GET
def for_shops_thanks(request):
    heading = text(request, "forshops.thanks.title")
    return render(request, "web/for_shops_thanks.html", {
        "heading": heading, "meta_title": heading, "noindex": True, "fig": figures()})
