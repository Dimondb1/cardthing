"""
Looking on a shop's own website for a link to its Trustpilot page (the button on the Shop check page). The owner,
4 Dec 2026: "I want it to have a button that says check shops that haven't been checked yet, and then it can go onto
each of those shops and check if it can find the Trustpilot review or not. And if it can, then I'll manually accept
or not".

What is read, and what is not. One page a shop: its own home page, by RipRaptor's own reader, after its robots.txt
allows it. A shop that asks readers like ours to stay out, or turns the reader away, is not read and nothing is
worked round. Trustpilot is never read by a program (catalogue/shop_check.py says why: a review site's pages are not
ours to read, nor its scores ours to publish), so nothing here knows a shop's score or even that the page exists.
What it knows is that the shop itself links to it.

A link found becomes the shop's finding (ShopCheck) proposed New, not yet checked, with the link to open: the owner
reads the page himself and gives the shop his label on the Shop check page, or not. A shop with no link is kept as
looked at (ShopLookup), so the button does not read it again unless he asks. Only shops switched on are read: one
switched off may be off because it asked not to be read.

The reader does the looking in the thread that checks the shops to add (catalogue/worker.py check_shops), a few
shops a turn, so a slow shop holds nothing up.
"""

import logging
import re
import time

from django.db.models import Q
from django.utils import timezone

from . import importers, shop_adding
from .models import Retailer, ShopCheck, ShopLookup
from .pricing import MARKETPLACES

logger = logging.getLogger(__name__)

LOOK_SECONDS = 15         # one shop's look gives up after this long
BATCH = 30                # shops looked at by one turn of the reader's thread
REVIEW_SITE = "Trustpilot"
# A link to a business's page on Trustpilot, on any of its country sites: trustpilot.com/review/shop.co.uk, or the
# "review us" link beside it (/evaluate/), which names the same business.
REVIEW_LINK = re.compile(r"https?://(?:[a-z]{2}\.|www\.)?trustpilot\.com/(?:review|evaluate)/([a-z0-9][a-z0-9.-]{2,120})",
                         re.I)

Status = ShopLookup.Status


def links_in(html):
    """The Trustpilot pages a page links to, as [(link, the address the page is for)], each once, in the order they
    come. The link is rebuilt from its two parts (the site and the business), so nothing else a page wrote rides
    along; an address written as JSON ("https:\\/\\/") reads the same."""
    found = {}
    for match in REVIEW_LINK.finditer(html.replace("\\/", "/")):
        site = match.group(0).split("://", 1)[1].split("/", 1)[0].lower()
        about = match.group(1).lower().rstrip(".-")
        found.setdefault(about.removeprefix("www."), f"https://{site}/review/{about}")
    return [(link, about) for about, link in found.items()]


def pick(links, host):
    """(link, whether it is for this shop's own address) from ``links``: the one for ``host`` when there is one,
    else the first, which may be someone else's (a supplier's badge) and is said to be."""
    for link, about in links:
        if about == host:
            return link, True
    return (links[0][0], False) if links else ("", False)


def due(again=False):
    """The shops the button looks at: switched on, not a marketplace, with no label and no finding, and never looked
    at; with ``again``, those looked at before with no link found or not read."""
    shops = (Retailer.objects.filter(is_active=True, trust="", shop_check__isnull=True)
             .exclude(source_type__in=MARKETPLACES))
    if again:
        return shops.filter(shop_lookup__status__in=(Status.NONE, Status.UNREAD))
    # A link found whose finding is gone (deleted in Admin) is looked for afresh.
    return shops.filter(Q(shop_lookup__isnull=True) | Q(shop_lookup__status=Status.FOUND))


def ask(again=False, now=None):
    """Put the shops due (``due``) in line for the reader. Returns how many."""
    now = now or timezone.now()
    done = 0
    for shop in due(again):
        ShopLookup.objects.update_or_create(retailer=shop, defaults={
            "status": Status.WAITING, "link": "", "note": "", "asked_at": now, "looked_at": None})
        done += 1
    return done


def propose(shop, link, own, host, now):
    """The finding for a link found, for the owner to read: proposed New, as the fixed rules have it for a shop
    nothing more is known of. Never over a finding or a label the shop already has."""
    if shop.trust or ShopCheck.objects.filter(retailer=shop).exists():
        return
    notes = ("Found on the shop's own home page. Its reviews have not been read: open the link, then choose the label."
             if own else
             f"The shop's home page links to a Trustpilot page for another address, not {host}. Check it is this "
             "shop's before you accept it.")
    ShopCheck.objects.create(retailer=shop, label=Retailer.Trust.NEW, review_site=REVIEW_SITE, reviews_url=link,
                             sources=[link], notes=notes, loaded_at=now)


def look(row, get=None, now=None):
    """Look at one shop: its robots.txt, then its home page, for a Trustpilot link. Never raises for the shop's own
    faults: the row says what happened."""
    now = now or timezone.now()
    shop = row.retailer
    row.looked_at, row.link = now, ""

    def done(status, note):
        row.status, row.note = status, note
        row.save()
        return row

    host = shop_adding.host_of(shop.website)
    if not shop.is_active:
        return done(Status.UNREAD, "Switched off, so its website is not read.")
    if not host:
        return done(Status.UNREAD, "No website address is saved for this shop.")
    base = shop_adding.base_of(shop.website)
    get = get or shop_adding.public_get(time.monotonic() + LOOK_SECONDS)
    rules = shop_adding.robots_for(base, get)
    if rules is None or not rules.can_fetch(importers.USER_AGENT, f"{base}/"):
        return done(Status.UNREAD, "Its website asks readers like ours to stay out. Nothing is worked round.")
    try:
        html = get(f"{base}/").decode("utf-8", "replace")
    except importers.ImportError_:
        return done(Status.UNREAD, "Its home page could not be read. Nothing is worked round.")
    link, own = pick(links_in(html), host)
    if not link:
        return done(Status.NONE, "No Trustpilot link on its home page.")
    row.link = link
    propose(shop, link, own, host, now)
    return done(Status.FOUND, "Its home page links to its Trustpilot page." if own
                else "Its home page links to a Trustpilot page for another address.")


def look_waiting(limit=BATCH, get=None):
    """Look at up to ``limit`` shops waiting, the longest waiting first. Returns how many were looked at."""
    done = 0
    for row in ShopLookup.objects.filter(status=Status.WAITING).select_related("retailer").order_by("asked_at", "pk")[:limit]:
        try:
            look(row, get=get)
        except Exception:  # noqa: BLE001 - one shop's fault never stops the rest
            logger.exception("Looking at %s failed", row.retailer.name)
            row.status, row.note, row.looked_at = Status.UNREAD, "The look failed: try again.", timezone.now()
            row.save()
        done += 1
    return done


def waiting():
    return ShopLookup.objects.filter(status=Status.WAITING).exists()
