"""
Merge two products: the owner's page for a duplicate the site did not spot itself, and for an old address that
leads nowhere.

Things to check only offers the pairs the site's own rules find. An audit of the site (17 Nov 2026) found pages the
rules never meet: "One Piece Heroines Edition Vol.2 Booster Box Extra Booster" beside "EB05 Heroines Edition Vol.2
Booster Box", one saying from £204.99 and the other from £119.95 for the same box, and an address Google had shown
that answered not found while the same product was live at another. The owner: "Approve, add merge box".

The owner pastes two product addresses: the page to keep and the page to fold into it. The page shows the two side
by side (game, set, kind, language, shops and cheapest price) and says what would happen:

- Both on the site: merged as Things to check merges (merge_duplicates.merge_with_undo). The other page's shops,
  prices, price history, alerts and clicks move to the kept page, its address redirects there for good, and the
  merge is listed under Sorted for you with Undo.
- The other page is switched off, or its address is no product at all: only its address is sent to the kept page
  (an old product address), so visitors and search engines land on the live one. Its shops and prices are not
  moved: a page is switched off for a reason, often that its items are not sealed products.
- Never merged: two games, or two languages (an English box is not the Japanese one). When the kinds differ, the
  names say something different (a number, a set code, a Collector's Edition), nothing in the names points at one
  product, or a shop lists both, the owner must tick that they are the same product first.

Staff only, never for editors, never indexed or cached. Nothing happens on a GET: it only shows.
"""

import re

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from catalogue import addresses, languages
from catalogue.addresses import find
from catalogue.models import Listing
from catalogue.pricing import MARKETPLACES
from catalogue.types import type_label
from guides.access import not_for_editors

WHY = "You merged them by address"


def side(product):
    """What the page shows of one product, read in two queries."""
    rows = list(Listing.objects.filter(product=product).live().select_related("retailer"))
    buyable = [row for row in rows if row.is_buyable]
    game = product.game.slug if product.game_id else ""
    return {
        "product": product,
        "kind": type_label(game, product.product_type) or product.product_type,
        "language": languages.name(languages.product_language(product)),
        "shops": len({row.retailer_id for row in rows}),
        "priced": len({row.retailer_id for row in buyable}),
        "cheapest": min((row.delivered_price for row in buyable if row.delivery_known), default=None),
        # What settles a pair without opening both pages (29 Dec 2026: "I had to open pages to prove Hobbit").
        "set_code": product.product_set.code if product.product_set_id else "",
        "released": product.product_set.release_date if product.product_set_id else None,
        "barcode": product.ean,
        "packs": product.packs_inside,
        "picture": product.image_src,
    }


def better(one, two):
    """Whether ``two`` is the better page to keep than ``one``: more shops with a price now, then more shops."""
    return (two["priced"], two["shops"]) > (one["priced"], one["shops"])


# Words that make two products of one name: a half box is not the box, a case or a counter display is not one of what
# it holds, and a Pokémon Center edition is not the standard one (the owner, 28 Dec 2026: "Never merge Japanese with
# English, half box with full box, case with pack or box, or Pokemon Center with standard").
TELLING = (
    ("half", re.compile(r"\bhalf\b", re.I), "a half box is not the full box"),
    ("case", re.compile(r"\bcases?\b|\bcarton\b", re.I), "a case is not one box or pack"),
    ("display", re.compile(r"\bdisplays?\b|\bcdu\b|\bcounter\b", re.I), "a display holds several of the single product"),
    ("Pokémon Center", re.compile(r"\bpok[eé]mon\s+cent(?:er|re)\b|\bpc\s+(?:etb|exclusive)\b", re.I),
     "a Pokémon Center edition is not the standard one"),
    ("pack", re.compile(r"\bpacks?\b|\bblisters?\b", re.I), "a pack is not a box"),
    ("box", re.compile(r"\bbox(?:es)?\b", re.I), "a box is not a pack"),
    ("bundle", re.compile(r"\bbundles?\b", re.I), "a bundle is several products together"),
)


def telling_words(keep, other):
    """A caution for each telling word only one of the two names carries."""
    found = []
    for word, pattern, why in TELLING:
        if bool(pattern.search(keep.name)) != bool(pattern.search(other.name)):
            found.append(f"Only one name says \"{word}\": {why}. Do not merge unless both pages are plainly that product.")
    return found


def both_sell(keep, other):
    """How many shops (never eBay or Amazon, which search for every product) show both products."""
    def shops(product):
        return set(Listing.objects.filter(product=product).live().exclude(retailer__source_type__in=MARKETPLACES)
                   .values_list("retailer_id", flat=True))
    return len(shops(keep) & shops(other))


def judge_pair(keep, other):
    """(what would happen, why not, cautions) for folding ``other`` into ``keep``.

    What: "merge" (both on the site), "redirect" (``other`` is switched off: only its address moves), or "" with
    the reason it cannot be done. Cautions are what the owner must look at and tick before a merge."""
    from catalogue.management.commands.merge_duplicates import share_a_key, why_not_merge

    if keep.pk == other.pk:
        return "", "Both addresses are the same product.", []
    if not keep.is_active:
        return "", f"{keep.name} is switched off. Keep the page that is on the site.", []
    if keep.game_id != other.game_id:
        return "", f"They are in different games: {keep.game.name} and {other.game.name}.", []
    ours, theirs = languages.product_language(keep), languages.product_language(other)
    if not languages.same(ours, theirs):
        return "", (f"They are in different languages: {languages.name(ours)} and {languages.name(theirs)}. "
                    "Each language keeps its own page."), []
    if not other.is_active:
        return "redirect", "", []
    cautions = []
    if keep.product_type != other.product_type:
        game = keep.game.slug
        cautions.append(f"They are filed as different kinds: {type_label(game, keep.product_type) or keep.product_type} "
                        f"and {type_label(game, other.product_type) or other.product_type}.")
    cautions += telling_words(keep, other)
    if keep.ean and other.ean and keep.ean != other.ean:
        cautions.append(f"Their barcodes differ: {keep.ean} and {other.ean}. Two barcodes usually mean two products.")
    packs = keep.packs_inside, other.packs_inside
    if all(packs) and packs[0] != packs[1]:
        cautions.append(f"They hold different numbers of packs: {packs[0]} and {packs[1]}.")
    why = why_not_merge(keep, other)
    if why:
        cautions.append(f"The site's own rules would not merge them: {why}.")
    elif not share_a_key(keep, other):
        # Any two addresses can be pasted here: say so when nothing in the names, codes or set points at one product.
        cautions.append("Their names do not say the same product to the site. Open both pages and check they are "
                        "one product: the same set, kind, language and size.")
    shared = both_sell(keep, other)
    if shared:
        cautions.append(f"{shared} shop{'s' if shared != 1 else ''} list{'s' if shared == 1 else ''} both. A shop that "
                        "sells both may mean two products. Merged, the kept page keeps its own price from that shop.")
    return "merge", "", cautions


def address(slug):
    """The product's address as the owner's tools give it: the old one, which sends on to the page."""
    return reverse("web:product_old", args=[slug])


def do_merge(request, keep, other):
    """Merge ``other`` into ``keep`` as Things to check does, so it can be undone there."""
    from catalogue import judge
    from catalogue.management.commands.merge_duplicates import merge_with_undo
    from catalogue.signals import clear_list_caches

    with transaction.atomic():
        row_key = judge.pair_key(keep, other)
        merge_with_undo(keep, other, WHY, by_owner=True)
        judge.note_owner(row_key, "same")
    clear_list_caches(force=True)
    messages.success(request, f"Merged {other.name} into {keep.name}. {address(other.slug)} now leads to "
                              f"{address(keep.slug)}. It is listed under Sorted for you on Things to check, with Undo.")


REASONS = (
    ("quantity", "A different quantity: half box, case, display or pack count"),
    ("edition", "A different edition: Pokémon Center, collector's or another print"),
    ("language", "A different language"),
    ("product", "A different product with a similar name"),
)


def do_apart(request, keep, other, reason):
    """The owner's Not the same from this page: the pair is never offered or merged again, the reason kept with it."""
    from django.utils import timezone

    from catalogue import owner_edits
    from catalogue.models import CheckAnswer
    from catalogue.signals import clear_list_caches

    why = dict(REASONS).get(reason, "")
    with transaction.atomic():
        answer = owner_edits.keep_apart(keep, other)
        if why:
            CheckAnswer.objects.filter(pk=answer.pk).update(why=why)
        # Kept apart for good now: it leaves Claude could not tell.
        CheckAnswer.objects.filter(kind=CheckAnswer.Kind.HELD, undone_at__isnull=True,
                                   product__in=[keep, other], other__in=[keep, other]).update(undone_at=timezone.now())
    clear_list_caches(force=True)
    messages.success(request, f"Noted: {other.name} is not {keep.name}. They will not be offered as duplicates again. "
                              "It is listed under Sorted for you on Things to check, with Undo.")


def do_redirect(request, keep, slug):
    """Send an address that shows no page to ``keep``: an old product address, as a merge leaves."""
    from catalogue.signals import clear_list_caches

    addresses.send_to(slug, keep)
    clear_list_caches(force=True)
    messages.success(request, f"{address(slug)} now leads to {address(keep.slug)}. To take it back, delete it under "
                              "Old product addresses.")


@staff_member_required
@not_for_editors
@require_http_methods(["GET", "POST"])
def merge_page(request):
    asked = request.POST if request.method == "POST" else request.GET
    keep_text, other_text = asked.get("keep", ""), asked.get("other", "")
    keep, other = find(keep_text), find(other_text)
    problem, what, cautions, swapped = "", "", [], False
    both = keep["product"] is not None and other["product"] is not None and not other["old"] and not keep["old"]
    sides = {key: side(found["product"]) for key, found in (("keep", keep), ("other", other))
             if found["product"] is not None}
    # A pair opened from Things to check (auto) keeps the page with more shops: a fresh link kept "Ascended Heros", a
    # misspelt page with no shop, and would have folded the page 16 shops list into it (29 Dec 2026).
    if (request.method == "GET" and asked.get("auto") and both and keep["product"].is_active
            and other["product"].is_active and better(sides["keep"], sides["other"])):
        keep, other, keep_text, other_text = other, keep, other_text, keep_text
        sides = {"keep": sides["other"], "other": sides["keep"]}
        swapped = True
    if keep_text or other_text:
        if not keep["slug"] or not other["slug"]:
            problem = "Paste both addresses: the page to keep and the page to fold into it."
        elif keep["product"] is None:
            # A link kept from an earlier look at Things to check: the product was merged or removed since.
            problem = (f"No product is at {address(keep['slug'])} any more: it was merged or removed since this pair "
                       "was listed, so there is nothing left to settle. Reload Things to check for the pairs still waiting.")
        elif other["product"] is None:
            # No product at all: only the address can be sent on.
            what = "redirect" if keep["product"].is_active else ""
            problem = "" if what else f"{keep['product'].name} is switched off. Keep the page that is on the site."
        elif other["old"] and other["product"].pk == keep["product"].pk:
            problem = f"{address(other['slug'])} already leads to {keep['product'].name}."
        else:
            what, problem, cautions = judge_pair(keep["product"], other["product"])
    if request.method == "POST" and request.POST.get("do") == "apart":
        if both and keep["product"].pk != other["product"].pk:
            do_apart(request, keep["product"], other["product"], request.POST.get("reason", ""))
            return redirect("merge_products")
        messages.warning(request, "Both pages must be products to note them as not the same.")
    elif request.method == "POST":
        if not what:
            messages.warning(request, problem or "Paste both addresses first.")
        elif what == "merge" and cautions and request.POST.get("same") != "yes":
            messages.warning(request, "Tick that they are the same product first, then merge.")
        elif what == "merge":
            do_merge(request, keep["product"], other["product"])
            return redirect("merge_products")
        else:
            # A switched-off page keeps its own address: that is the one sent on, never an old address of another.
            dead = other["product"] is None or (not other["old"] and not other["product"].is_active)
            if dead:
                do_redirect(request, keep["product"], other["slug"])
                return redirect("merge_products")
            messages.warning(request, f"{address(other['slug'])} already leads to another page. Merge that page.")
    response = render(request, "admin/merge_products.html", {
        **admin.site.each_context(request),
        "title": "Merge two products",
        "keep_text": keep_text, "other_text": other_text,
        "keep": sides.get("keep"), "other": sides.get("other"),
        "swapped": swapped, "may_swap": both and other["product"].is_active, "may_apart": both and what == "merge",
        "reasons": REASONS,
        "other_slug": other["slug"], "other_old": other["old"],
        "what": what, "problem": problem, "cautions": cautions,
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
