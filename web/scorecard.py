"""
A shop's scorecard: what we hold about one shop we compare, each fact dated and sourced, at /shops/<shop>/ (the shop's
label beside its prices links here). Ben's handover, 14 Dec 2026: "Dated, checkable evidence only ... Every claim dated
and sourced, no opinion dressed as fact ... right of reply with a contact route on the page ... Last-reviewed date per
shop". He chose a page per shop and no page listing every shop (14 Nov 2026, of the list he took down: it "means
people could do the same"), so these pages are kept out of the sitemap and out of search engines, and /shops/ itself
still goes to the home page.

What a page says:
- the owner's label (Checked or Caution) with his reason and the day he confirmed it (Retailer.trust, Shop check);
- since when its prices have been compared here: the day of its first read (ImportRun);
- the facts the owner approved (ShopEvidence), by kind, each with where to check it and when it was checked, and the
  shop's reply beside it while it is checked again;
- its public reviews, when the owner gave a page for them;
- when it was last reviewed, that its label is being looked at again when the shop has questioned it, the rules for
  each label (/for-shops/), and how a shop replies (the form there).

A shop with neither a label nor an approved fact has no page. A few queries; never kept, as an approved edit must show.
"""

from django.db.models import Min
from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_safe

from catalogue.models import ImportRun, Retailer, ShopEvidence
from inbox import corrections

from .views import breadcrumbs_json, ld_json, text


def scorecard(retailer):
    """{"evidence": [(kind label, [evidence])], "since", "reviewed"} for a shop, or None when it has nothing to show."""
    approved = list(ShopEvidence.objects.filter(retailer=retailer, approved=True))
    if not retailer.shop_mark and not approved:
        return None
    by_kind = {}
    for item in approved:
        by_kind.setdefault(item.kind, []).append(item)
    groups = [(label, by_kind[kind]) for kind, label in ShopEvidence.Kind.choices if kind in by_kind]
    first = ImportRun.objects.filter(retailer=retailer).aggregate(first=Min("started_at"))["first"]
    dates = [day for day in [retailer.trust_on if retailer.shop_mark else None,
                             *(item.checked_on for item in approved)] if day]
    return {"evidence": groups, "since": first.date() if first else None, "reviewed": max(dates) if dates else None}


@require_safe
def shop_scorecard(request, slug):
    retailer = Retailer.objects.filter(slug=slug, is_active=True).exclude(
        source_type__in=[Retailer.Source.EBAY, Retailer.Source.AMAZON]).first()
    card = scorecard(retailer) if retailer is not None else None
    if card is None:
        raise Http404("No scorecard for that shop.")
    heading = text(request, "shops.card.title", shop=retailer.name)
    path = reverse("web:shop_scorecard", args=[retailer.slug])
    response = render(request, "web/shop_scorecard.html", {
        "heading": heading, "retailer": retailer, "looking": corrections.looking_at_label(retailer), **card,
        "meta_title": text(request, "shops.card.meta_title", shop=retailer.name),
        "meta_description": text(request, "shops.card.intro", shop=retailer.name),
        "canonical_url": request.build_absolute_uri(path),
        "noindex": True,
        "structured_json": ld_json(breadcrumbs_json(request, [(heading, path)])),
    })
    response["X-Robots-Tag"] = "noindex"
    return response
