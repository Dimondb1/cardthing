"""
Amazon: the Creators API credential and the Associates tag, typed in on a page of their own in Admin and saved into a
file only the site can read (catalogue/amazon.py), so the owner never pastes a key into a message or a server's
settings. Each save asks Amazon for a token and one search, and says plainly whether the keys work. Staff only, never
for editors. The owner, 13 Nov 2026: "We have been approved for the amazon creators api ... I have this and a secret
password thing ... I now need you to build it in".

Working keys also add Amazon as a shop and switch it on (amazon.ensure_shop), so the next hourly read starts reading
it; the page shows how many Amazon prices the product pages show now, and a Log to copy (log_text) of everything about
Amazon's reading, for the owner to paste to Claude (the owner, 24 Nov 2026: "Need to ensure Amazon health area has a
log").
"""

from datetime import timedelta

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from catalogue import amazon, notify, worklog
from catalogue.importers import AMAZON_EVERY_HOURS
from catalogue.models import ImportRun, Listing, Product, Retailer
from guides.access import not_for_editors

LOG_RUNS, LOG_RUN_LINES, LOG_LINES = 6, 8, 60


def status():
    """What the page says of Amazon now: the shop, its last read, and the Amazon prices shown."""
    shop = Retailer.objects.filter(source_type=Retailer.Source.AMAZON).order_by("pk").first()
    if shop is None:
        return {"shop": None}
    since = timezone.now() - timedelta(hours=settings.RIPRAPTOR_AMAZON_SHOW_HOURS)
    return {
        "shop": shop,
        "waiting": shop.awaiting_access,
        "last": ImportRun.objects.filter(retailer=shop, finished_at__isnull=False).order_by("-finished_at").first(),
        "shown": Listing.objects.filter(retailer=shop, is_active=True, availability__in=Listing.BUYABLE,
                                        last_checked__gte=since).count(),
        "known": shop.listings.count(),
    }


def log_text(now, found, keys_set, from_settings):
    """Everything about Amazon's reading as plain text: the keys (set or not, never their values), the shop's row, the
    prices shown and the products found, the day's calls and a run's share, the last runs with the end of each one's
    log, and the reader's own lines about Amazon (catalogue/worklog.py). Five queries."""
    def at(moment):
        if moment is None:
            return "none"
        minutes = int((now - moment).total_seconds() // 60)
        ago = f"{minutes} min ago" if 0 <= minutes < 120 else f"{minutes // 60} h ago" if minutes >= 0 else \
            f"in {-minutes} min" if minutes > -120 else f"in {-minutes // 60} h"
        return f"{timezone.localtime(moment):%d %b %H:%M} ({ago})"

    shop = found.get("shop")
    out = [f"RipRaptor Amazon log, {timezone.localtime(now):%a %d %b %Y %H:%M} UK time",
           f"keys: {'set' if keys_set else 'NOT SET'}{' (in the server settings)' if from_settings else ''}"]
    out += ["", "AMAZON SHOP ROW"]
    if shop is None:
        out.append("no Amazon shop yet")
    else:
        out += [f"{shop.name} (id {shop.pk}): switched on {'yes' if shop.is_active else 'NO'}, paused "
                f"{'YES' if shop.reading_paused else 'no'}, reads every {shop.every_minutes} min",
                f"next read: {at(shop.next_read_at)}, last good read: {at(shop.last_ok_at)}, last read took "
                f"{shop.last_read_seconds or 0} s",
                f"failed tries in a row: {shop.error_streak}, waiting until: {at(shop.backoff_until)}",
                f"last error: {shop.last_error or 'none'}",
                f"prices shown on product pages now: {found['shown']}, Amazon listings found: {found['known']}"]
        invited = list(Listing.objects.filter(retailer=shop, is_active=True, closed_why=Listing.Closed.INVITE)
                       .order_by("product__name").values_list("product__name", flat=True)[:20])
        out.append(f"sold by invitation only now: {len(invited)}" + (f" ({', '.join(invited)})" if invited else ""))
    products = Product.objects.active()
    out += [f"products found on Amazon: {products.exclude(amazon_asin='').count()}, never looked up: "
            f"{products.filter(amazon_asin='', amazon_checked_at__isnull=True).count()}",
            f"calls: at most {settings.RIPRAPTOR_AMAZON_DAILY_LIMIT} a day, about "
            f"{max(1, settings.RIPRAPTOR_AMAZON_DAILY_LIMIT * AMAZON_EVERY_HOURS // 24)} a read, every "
            f"{AMAZON_EVERY_HOURS} h; a price shows for {settings.RIPRAPTOR_AMAZON_SHOW_HOURS} h after its check"]
    out += ["", f"AMAZON READS (the last {LOG_RUNS})"]
    runs = list(ImportRun.objects.filter(retailer__source_type=Retailer.Source.AMAZON).order_by("-started_at")[:LOG_RUNS])
    for run in runs:
        ended = f"{timezone.localtime(run.finished_at):%H:%M}" if run.finished_at else "STILL RUNNING"
        out.append(f"{timezone.localtime(run.started_at):%d %b %H:%M} to {ended}: {run.offers_found} offers found, "
                   f"{run.listings_updated} listings updated{', ERROR: ' + run.error[:300] if run.error else ''}")
        out += ["    " + line[:300] for line in (run.log or "").splitlines()[-LOG_RUN_LINES:]]
    if not runs:
        out.append("none on record")
    kept = [lines for _bad, lines in worklog.entries() if any("amazon" in line.lower() for line in lines)][-LOG_LINES:]
    out += ["", f"READER LOG: LINES ABOUT AMAZON (the newest {LOG_LINES}, oldest first)"]
    out += [line for lines in kept for line in lines] or ["none kept yet"]
    # A shop's last error and a run's own log come from outside: nothing secret leaves in them either.
    return worklog.scrub("\n".join(out))


HOW = {
    "barcode": "This product, by its barcode.",
    "name": "This product, by its name.",
    "not uk": "Not on Amazon's UK store.",
    "no title": "Amazon gave no title for it.",
}


def sold_how(seen, any_offer=True):
    """What the site makes of who sells an item on Amazon (amazon.explain's result, or amazon.look_at's)."""
    if seen["invite"]:
        return "Amazon sells it by invitation only: shown as Invite only with its price."
    if seen["ours"]:
        return "Amazon itself sells it: its price is shown."
    if seen["seller"]:
        return (f"{seen['seller']} sells it on Amazon, not Amazon itself: its price is shown as plus delivery, with "
                "the seller named, and is never called the cheapest.")
    if any_offer:
        return "Nobody sells it new there now, so no price is shown."
    return "Amazon's answer holds no offer for it, so no price is shown."


def link_by_hand(product_text, amazon_text):
    """Link a product to the Amazon page the owner says is its own, where Amazon words the name too differently for
    the name rule: (whether it was linked, what to say). The owner, 7 Dec 2026, of a box Amazon's sellers call "Dream
    Painting 151 Vol.2 Figurine Blind Box" and the site "Collect 151 Chinese Dream Figure Box Vol.2": "Why didn't we
    get this amazon listing". One call to Amazon for the item, to say what it is and who sells it; the next hourly read
    asks for its price by that id. A page another product is linked to is refused, naming it."""
    from catalogue.addresses import find

    product = find(product_text)["product"] if product_text.strip() else None
    if product is None or not product.is_active:
        return False, "No product on the site is at that address. Paste a product page's link."
    asin = amazon.asin_of(amazon_text)
    if not asin:
        return False, ("That is not an item's page on Amazon.co.uk. Paste its full address from Amazon's UK store (not "
                       "a short link or a search), or its ASIN: ten letters and digits.")
    other = Product.objects.filter(is_active=True, amazon_asin=asin).exclude(pk=product.pk).order_by("pk").first()
    if other is not None:
        return False, (f"{other.name} is already linked to that Amazon page. If they are one product, use Merge two "
                       "products; if not, one of them has the wrong page.")
    try:
        seen = amazon.look_at(asin)
    except amazon.AmazonError as exc:
        seen, said = None, f"Amazon did not answer just now ({exc}), so the page could not be checked."
    else:
        if seen is None:
            return False, f"Amazon's UK store has no item {asin}. Check the address and paste it again."
        said = f"Amazon calls it \"{seen['title']}\". {sold_how(seen, bool(seen['offers']))}"
    before = (product.amazon_asin or "").strip()
    Product.objects.filter(pk=product.pk).update(amazon_asin=asin, amazon_checked_at=timezone.now())
    if before and before != asin:
        # The price held is the other page's: it is not shown again until a read gives this page's.
        (Listing.objects.filter(product=product, retailer__source_type=Retailer.Source.AMAZON)
         .update(availability=Listing.Availability.OUT_OF_STOCK, closed_why=""))
    was = f" It was linked to {before} before." if before and before != asin else ""
    return True, (f"Linked: {product.name} is {asin} on Amazon.{was} {said} Its Amazon button opens that page now, "
                  "and the next hourly read asks Amazon for its price.")


def why_not(text):
    """What the Amazon page shows for a product address the owner pasted: {"asked", "product", "problem", "summary",
    "rows": [{"title", "asin", "match", "sells", "kept"}]}. One search of Amazon, as a read makes it
    (amazon.explain); a result that is the product is remembered there and then. The owner, 4 Dec 2026, of a mini
    tin Amazon listed by invitation and RipRaptor showed as "Price not tracked": "Why isn't the Amazon Creators API
    showing these products? Even though they're there." """
    from catalogue.addresses import find
    from catalogue.matching import AUTO_LINK

    found = {"asked": text.strip(), "product": None, "problem": "", "summary": "", "rows": []}
    product = find(text)["product"] if text.strip() else None
    if product is None or not product.is_active:
        found["problem"] = "No product on the site is at that address. Paste a product page's link."
        return found
    found["product"] = product
    held = (Listing.objects.filter(product=product, retailer__source_type=Retailer.Source.AMAZON)
            .order_by("-last_checked").first())
    try:
        said = amazon.explain(product)
    except amazon.AmazonError as exc:
        found["problem"] = f"Amazon did not answer: {exc}"
        return found
    for result in said["results"]:
        how = result["how"]
        if how == "other":
            match = f"Another of our products: {result['is']}."
        elif how == "no match":
            match = (f"The name does not match. The nearest of ours is {result['nearest']}, at {result['score']} of the "
                     f"{AUTO_LINK} needed." if result["nearest"] else "The name matches none of our products.")
        else:
            match = HOW[how]
        offers = [f"{offer['seller'] or 'A seller it does not name'}, {offer['condition'].lower()}, "
                  f"{offer['price'] or 'no price'}, {offer['stock'] or 'no stock given'}"
                  + (f" (\"{offer['message']}\")" if offer["message"] else "") for offer in result["offers"]]
        kept = sold_how(result, bool(offers))
        found["rows"].append({"title": result["title"], "asin": result["asin"], "match": match,
                              "sells": offers or ["No offer in Amazon's answer."],
                              "kept": kept if how in ("barcode", "name") else "",
                              # A result whose name the rule did not take: the owner can say it is the product.
                              "linkable": how == "no match" and not said["linked"]})
    searched = f"Amazon was searched for \"{said['keywords']}\" and gave {len(said['results'])} result"
    searched += "." if len(said["results"]) == 1 else "s."
    if said["new"]:
        found["summary"] = (f"{searched} One of them is this product, so it is linked to Amazon now ({said['linked']}): "
                            "its Amazon button opens that page, and the next hourly read asks Amazon for its price.")
    elif said["linked"]:
        price = (f" Its last answer was checked {timezone.localtime(held.last_checked):%d %b %H:%M}." if held else
                 " Amazon has given no offer of its own for it yet.")
        found["summary"] = f"{searched} This product is already linked to Amazon ({said['linked']}).{price}"
    else:
        found["summary"] = f"{searched} None of them is this product, so it is not linked to Amazon."
    return found


@staff_member_required
@not_for_editors
@require_http_methods(["GET", "POST"])
def amazon_page(request):
    credential_id, secret, tag = amazon.keys()
    from_settings = bool(settings.RIPRAPTOR_AMAZON_CREDENTIAL_ID and settings.RIPRAPTOR_AMAZON_CREDENTIAL_SECRET)
    why = None
    if request.method == "POST" and "why" in request.POST:
        # Why a product is not on Amazon: one search, as a read makes it, and what a read makes of each result.
        why = why_not(request.POST.get("why", ""))
    elif request.method == "POST" and "link_amazon" in request.POST:
        # The owner says which Amazon page is a product's own (link_by_hand).
        linked, said = link_by_hand(request.POST.get("link_product", ""), request.POST.get("link_amazon", ""))
        (messages.success if linked else messages.error)(request, said)
        return redirect(reverse("amazon_keys") + "#link")
    elif request.method == "POST":
        if from_settings:
            messages.warning(request, "The credential is set in the server's settings, which win, so nothing was saved.")
            return redirect(reverse("amazon_keys"))
        typed_id = request.POST.get("credential_id", "").strip()
        typed_secret = request.POST.get("secret", "").strip()
        typed_tag = request.POST.get("tag", "").strip() or tag
        if not typed_id or not (typed_secret or secret) or not typed_tag:
            messages.error(request, "Type the Credential ID, the Credential Secret and the tracking tag, then Save.")
            return redirect(reverse("amazon_keys"))
        amazon.save_keys(typed_id, typed_secret, typed_tag)
        ok, said = amazon.check()
        if ok:
            shop = amazon.ensure_shop(active=True)
            # A wait for Amazon to share its prices is over: read at the next turn, not hours later.
            if shop.awaiting_access:
                Retailer.objects.filter(pk=shop.pk).update(last_error="", backoff_until=None, next_read_at=timezone.now())
                notify.amazon_open()
            messages.success(request, f"Saved. Amazon accepted the keys and answered a test search with {said} "
                                      "items. Amazon is read at the next hourly read, then every hour.")
        elif Retailer.NOT_ELIGIBLE in str(said):
            # The keys work: Amazon will not share its prices with this account yet. The shop is switched on and asked
            # again every few hours, so prices show by themselves once Amazon says yes.
            amazon.ensure_shop(active=True).waiting_for_access(timezone.now(), str(said))
            messages.warning(request, f"Saved. The keys work, but Amazon will not share its prices with this account "
                                      f"yet: it needs 10 sales in the last 30 days. The site asks Amazon again every "
                                      f"{Retailer.ACCESS_WAIT.seconds // 3600} hours, and Amazon prices show by "
                                      "themselves once it says yes.")
        else:
            messages.error(request, f"Saved, but Amazon did not accept them yet: {said}. Amazon says access can take up "
                                    "to 48 hours after a credential is made; save again later to check.")
        return redirect(reverse("amazon_keys"))
    found = status()
    response = render(request, "admin/amazon_keys.html", {
        **admin.site.each_context(request),
        "title": "Amazon",
        "log": log_text(timezone.now(), found, bool(credential_id and secret and tag), from_settings),
        "credential_id": credential_id,
        "has_secret": bool(secret),
        "tag": tag or "ripraptor-21",
        "from_settings": from_settings,
        "show_hours": settings.RIPRAPTOR_AMAZON_SHOW_HOURS,
        "access_hours": Retailer.ACCESS_WAIT.seconds // 3600,
        "will_email": notify.can_email(),
        "why": why,
        **found,
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
