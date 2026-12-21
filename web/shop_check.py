"""
Shop check (Admin): the owner reads what a search for each shop's public record turned up and gives the shop his own
label, Checked, New or Caution. The owner, 27 Nov 2026: "Look each shop up the way a person would (search, read what
comes back) ... and use that to propose our own label per shop: Checked, New or Caution. You confirm each one in
Admin".

The findings come as a file (catalogue/shop_check.py says how they are made, and why they are never part of the
code), loaded here by choosing it or pasting it. Each shop with a finding waiting is a card: the label proposed and
its one-sentence reason, what the search showed, any complaints, and the links it rests on, to open and read. Under
it the label to give, the reason in words a shopper could read, and the link to the shop's public reviews; Confirm
saves them on the shop (Retailer.trust). A shop he would rather not list can be switched off in the same tap. The
shops proposed New can be confirmed together, as the site shows nothing for them. A Checked and a Caution never are:
the site says of the one that its public reviews were read, and the other is a statement about a business, so each is
read and confirmed by itself (Checked could be confirmed together until 21 Dec 2026). Nothing is set by a program.

The labels to look at again come first: any the published rules no longer support, any not looked at for six months,
and any given before labels were recorded one by one (catalogue/shop_check.py look_again).

A shop is looked up more than once. When a finding loaded after he labelled a shop proposes a different label, the
shop goes back among those waiting, saying what he chose and when, so a second look is never hidden behind his
first answer. His label stays until he changes it, and such a shop is never swept up by a confirm-together.

Shops with no finding can be looked at by a button (the owner, 4 Dec 2026: "a button that says check shops that
haven't been checked yet, and then it can go onto each of those shops and check if it can find the Trustpilot review
or not. And if it can, then I'll manually accept or not"). The reader opens each such shop's own home page and looks
for a link to its Trustpilot page (catalogue/shop_lookup.py); Trustpilot itself is never read. A shop with a link
joins those waiting, proposed New, with the link for him to open and read; one without is listed with where its page
would be, to try by hand, and is not read again unless he asks.

Staff only, never for editors, never cached or indexed. A few queries for the page.
"""

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from catalogue import shop_check, shop_lookup
from catalogue.models import RemovedShop, Retailer, ShopCheck, ShopLookup
from catalogue.pricing import MARKETPLACES
from guides.access import not_for_editors
from inbox.models import Correction

FILE_MOST = 2 * 1024 * 1024          # a findings file, at most
TOGETHER = (Retailer.Trust.NEW,)     # the labels that may be confirmed many at once: the site shows nothing for them
ORDER = {Retailer.Trust.CAUTION: 0, Retailer.Trust.NEW: 1, Retailer.Trust.CHECKED: 2}


def proposal_of(shop):
    """The shop's finding, or None."""
    try:
        return shop.shop_check
    except ShopCheck.DoesNotExist:
        return None


def lookup_of(shop):
    """The look at the shop's own website for a link to its reviews, or None."""
    try:
        return shop.shop_lookup
    except ShopLookup.DoesNotExist:
        return None


def shops():
    """Every shop that is not a marketplace (their sellers have their own standing), each with its finding, as
    ``shop.proposal``, the look at its website as ``shop.lookup``, ``shop.host``, and why its label should be looked at
    again, ``shop.again``. Two queries, and one more for each Caution without a link."""
    read = shop_check.labelled_by_hand()
    found = list(Retailer.objects.exclude(source_type__in=MARKETPLACES).select_related("shop_check", "shop_lookup")
                 .order_by("name"))
    for shop in found:
        shop.proposal = proposal_of(shop)
        shop.lookup = lookup_of(shop)
        shop.host = RemovedShop.host_of(shop.website)
        shop.differs = shop_check.differs(shop, shop.proposal)
        shop.again = shop_check.look_again(shop, shop.proposal, shop.pk in read)
    return found


# Where a shop with no finding stands with the button: not looked at yet, in line for the reader, looked at with no
# link found, not readable, or switched off (never read: it may be off because it asked not to be).
FRESH, LOOKING, NO_LINK, UNREAD, OFF = "fresh", "looking", "no_link", "unread", "off"
LOOKED = {ShopLookup.Status.WAITING: LOOKING, ShopLookup.Status.NONE: NO_LINK, ShopLookup.Status.UNREAD: UNREAD}


def standing(shop):
    looked = LOOKED.get(shop.lookup.status) if shop.lookup is not None else None
    return looked or (FRESH if shop.is_active else OFF)


def look(request, again=False):
    """The button: put the shops not checked yet (or, ``again``, those with no link found) in line for the reader."""
    asked = shop_lookup.ask(again=again)
    if not asked:
        messages.info(request, "No shop is left to check.")
        return
    messages.success(request, f"{asked} shop{'s' if asked != 1 else ''} in line. The reader opens each shop's own home "
                              "page over the next few minutes. Open this page again to see what it found.")


def take_file(request):
    """The findings the owner sent: the file he chose, else what he pasted. ("", why not) when there is none to
    read."""
    sent = request.FILES.get("file")
    if sent is not None:
        if sent.size > FILE_MOST:
            return "", "That file is too large to be a findings file."
        try:
            return sent.read().decode("utf-8-sig"), ""
        except UnicodeDecodeError:
            return "", "That file could not be read as text."
    text = request.POST.get("findings", "").strip()
    return (text, "") if text else ("", "Choose the findings file, or paste what it holds.")


def load(request):
    text, why = take_file(request)
    if not text:
        messages.warning(request, why)
        return
    try:
        done = shop_check.load(text)
    except ValueError as exc:
        messages.error(request, str(exc))
        return
    messages.success(request, f"{done['saved']} shop{'s' if done['saved'] != 1 else ''} loaded. Read each one below "
                              "and confirm its label.")
    if done["unknown"]:
        messages.info(request, f"Not a shop here, so left out: {', '.join(done['unknown'][:20])}"
                               f"{' and more' if len(done['unknown']) > 20 else ''}.")
    if done["bad"]:
        messages.warning(request, f"No label we know, so left out: {', '.join(done['bad'][:20])}.")


def confirm_one(request):
    shop = Retailer.objects.exclude(source_type__in=MARKETPLACES).filter(pk=request.POST.get("shop") or 0).first()
    if shop is None:
        messages.error(request, "That shop is no longer here.")
        return ""
    label = request.POST.get("label", "")
    try:
        shop_check.confirm(shop, label, request.POST.get("note", ""), request.POST.get("reviews_url", ""),
                           by=request.user.get_username())
    except shop_check.Unsupported as exc:
        messages.error(request, f"{shop.name}: not saved. {exc}")
        return f"#shop-{shop.pk}"
    said = f"{shop.name}: {shop.get_trust_display()}." if shop.trust else f"{shop.name}: no label."
    if request.POST.get("hide") and shop.is_active:
        shop.is_active = False
        shop.save(update_fields=["is_active"])
        said += " Switched off: its prices leave the site within a few minutes."
    messages.success(request, said)
    return f"#shop-{shop.pk}"


def confirm_together(request):
    label = request.POST.get("label", "")
    if label not in TOGETHER:
        messages.error(request, "Only shops proposed New can be confirmed together. Read each of the others by itself.")
        return
    done = 0
    for shop in shops():
        if not shop.trust and shop.proposal is not None and shop.proposal.label == label:
            shop_check.confirm(shop, label, shop.proposal.reason, shop.proposal.reviews_url,
                               by=request.user.get_username())
            done += 1
    messages.success(request, f"{done} shop{'s' if done != 1 else ''} confirmed as {Retailer.Trust(label).label}.")


@staff_member_required
@not_for_editors
@require_http_methods(["GET", "POST"])
def shop_check_page(request):
    if request.method == "POST":
        action, anchor = request.POST.get("action", ""), ""
        if action == "load":
            load(request)
        elif action == "confirm":
            anchor = confirm_one(request)
        elif action == "together":
            confirm_together(request)
        elif action in ("look", "look_again"):
            look(request, again=action == "look_again")
            anchor = "#not-looked-up"
        return redirect(reverse("shop_check") + anchor)
    every = shops()
    # Waiting: a finding he has not answered, the shops whose newer finding disagrees with his label first.
    waiting = sorted((shop for shop in every if shop.proposal is not None and (not shop.trust or shop.differs)),
                     key=lambda shop: (not shop.differs, ORDER.get(shop.proposal.label, 9), shop.name.lower()))
    again = sorted((shop for shop in every if shop.again and not shop.differs),
                   key=lambda shop: (ORDER.get(shop.trust, 9), shop.name.lower()))
    confirmed = sorted((shop for shop in every if shop.trust and not shop.differs and not shop.again),
                       key=lambda shop: (ORDER.get(shop.trust, 9), shop.name.lower()))
    bare = [shop for shop in every if not shop.trust and shop.proposal is None]
    stand = {key: [shop for shop in bare if standing(shop) == key] for key in (FRESH, LOOKING, NO_LINK, UNREAD, OFF)}
    for shop in stand[NO_LINK]:
        # Where its page would be, for him to open himself: the address is Trustpilot's own pattern, never read here.
        shop.would_be = f"https://uk.trustpilot.com/review/{shop.host}" if shop.host else ""
    together = [(label, Retailer.Trust(label).label,
                 sum(1 for shop in waiting if not shop.trust and shop.proposal.label == label)) for label in TOGETHER]
    response = render(request, "admin/shop_check.html", {
        **admin.site.each_context(request),
        "title": "Shop check",
        "waiting": waiting, "confirmed": confirmed, "bare": bare, "labels": Retailer.Trust.choices,
        "fresh": stand[FRESH], "looking": stand[LOOKING], "no_link": stand[NO_LINK], "unread": stand[UNREAD],
        "off": stand[OFF], "again": len(stand[NO_LINK]) + len(stand[UNREAD]), "look_again": again,
        "questioned": Correction.objects.filter(kind=Correction.Kind.LABEL, status__in=[
            Correction.Status.NEW, Correction.Status.LOOKING]).count(),
        "together": [row for row in together if row[2]],
        "cautions": sum(1 for shop in waiting if shop.proposal.label == Retailer.Trust.CAUTION),
        "differing": sum(1 for shop in waiting if shop.differs),
        "counts": {label: sum(1 for shop in every if shop.trust == value) for value, label in Retailer.Trust.choices},
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
