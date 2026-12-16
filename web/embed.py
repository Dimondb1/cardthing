"""
The price box other sites can put on their pages. The owner's growth brief, 14 Dec 2026, asked for an embed widget;
the owner chose it after the category text box. /embed/<product id>/ shows a product's box and the code to paste;
/embed/<product id>/box/ is the box itself, shown in a frame on the other site.

- The link that counts is outside the frame. A link inside a frame belongs to the frame's own page, not the page
  around it, so the code puts one plain text link under the frame, to the product's page, in the product's name.
  Google's spam rules count stuffed or hidden widget links as a link scheme, so there is only that one.
- The box links only to the product's page, never to a shop: a commission link is never placed on another site.
- Every price says when it was checked, and a product nobody has says so. Nothing is made up.
- Cheap for the server: each box is kept for BOX_SECONDS and runs no script. The visitor check never holds it
  (botcheck.OPEN_PREFIXES): a frame cannot show the check.
"""

from django.conf import settings
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import escape
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.http import require_safe

from catalogue.models import Listing, Product
from catalogue.offers import buyable_prefetch
from ripraptor import csp

from .views import text

BOX_SECONDS = 300
BOX_WIDTH, BOX_HEIGHT = 320, 280
# The box's own policy: its styles and pictures, no script, and any site may show it in a frame.
BOX_POLICY = ("default-src 'none'; style-src 'self'; img-src 'self' data: https:; font-src 'self'; "
              "base-uri 'none'; form-action 'none'; frame-ancestors *")


def product_for(pk):
    """The live product with its buyable offers (offers.buyable_prefetch: in stock first, then cheapest), or None."""
    return (Product.objects.active().select_related("game").prefetch_related(buyable_prefetch())
            .filter(pk=pk).first())


def box_facts(product):
    """What the box says: the offer it leads with (in stock first, a doubtful price never), whether that is a
    pre-order, how many UK shops have it in stock, its RRP and its usual price (the Price check's average, as the
    product page's own line gives it), each when known. Ben's handover, 14 Dec 2026: "RRP and usual price where
    known". A few queries, once a BOX_SECONDS."""
    from catalogue import fair_price

    offers = [offer for offer in getattr(product, "offers", []) if offer.sanity != Listing.Sanity.DOUBTFUL]
    best = offers[0] if offers else None
    in_stock = len({offer.retailer_id for offer in offers if offer.availability == Listing.Availability.IN_STOCK})
    found = product.rrp_now
    verdict = (fair_price.verdict(product, best.delivered_price, item_price=best.price)
               if best is not None and best.delivered_price is not None else None)
    usual = verdict.average if verdict is not None and verdict.days and verdict.average else None
    return {"best": best, "preorder": best is not None and best.availability == Listing.Availability.PREORDER,
            "in_stock": in_stock, "rrp": found[0] if found else None, "usual": usual}


def site():
    return settings.RIPRAPTOR_SITE_URL.rstrip("/")


@require_safe
@xframe_options_exempt
def box(request, pk):
    """The box, for a frame on any site: kept whole for BOX_SECONDS, and for as long in the visitor's browser."""
    key = f"embed-box:{pk}"
    body = cache.get(key)
    if body is None:
        product = product_for(pk)
        context = {"product": product, "url": site() + (product.get_absolute_url() if product else "/"),
                   "terms_url": site() + reverse("web:terms")}
        if product is not None:
            context.update(box_facts(product))
        body = render_to_string("web/embed_box.html", context)
        cache.set(key, body, BOX_SECONDS)
    response = HttpResponse(body)
    response[csp.HEADER] = BOX_POLICY
    response["Cache-Control"] = f"public, max-age={BOX_SECONDS}"
    response["X-Robots-Tag"] = "noindex"
    return response


def code_for(request, product):
    """The code to paste: the frame, then one plain text link to the product's page in its name."""
    box_url = site() + reverse("web:embed_box", args=[product.pk])
    title = text(request, "product.embed.box_title", name=product.name)
    credit = text(request, "product.embed.credit")
    return (f'<iframe src="{escape(box_url)}" title="{escape(title)}" width="{BOX_WIDTH}" height="{BOX_HEIGHT}" '
            f'loading="lazy" style="border:0;max-width:100%"></iframe>\n'
            f'<p><a href="{escape(site() + product.get_absolute_url())}">{escape(product.name)}</a>: '
            f'{escape(credit)}</p>')


@require_safe
def page(request, pk):
    """A product's box as it shows on another site, and the code to paste. Never indexed: it says nothing the
    product's own page does not."""
    product = product_for(pk)
    if product is None:
        raise Http404("No such product.")
    response = render(request, "web/embed.html", {
        "product": product,
        "box_url": reverse("web:embed_box", args=[product.pk]),
        "box_width": BOX_WIDTH, "box_height": BOX_HEIGHT,
        "code": code_for(request, product),
        "meta_title": text(request, "product.embed.title"),
        "meta_description": text(request, "product.embed.intro", name=product.name),
        "noindex": True,
    })
    # Its preview is the box in a frame from the site itself.
    response[csp.HEADER] = csp.policy(request.csp_nonce, frames_self=True)
    response["X-Robots-Tag"] = "noindex"
    return response
