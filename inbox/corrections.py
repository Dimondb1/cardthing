"""
Reports and corrections: someone says a thing on RipRaptor is wrong, the owner checks it, and what was done is kept
(inbox.models.Correction). Two ways in:

- a shopper's Report on a product page (web.views.report_listing, through inbox/service.py report), about one shop's
  offer or the page itself, with no name or email;
- a shop's form on /for-shops/ (web/for_shops.py): it questions its label, says a price or detail is wrong, or sends
  new information about itself. A shop that wants to come off uses Remove my shop (inbox/shops.py), as before.

Nothing changes by itself, whoever asks: anyone could report a rival. The queue is Admin > Reports and corrections,
counted on Things to check with how long the oldest has waited. While a shop's question about its label is being
checked its scorecard says so (looking_at_label).

The limits are the shop forms' own (inbox/shops.py address_allowed) and PER_SITE_HOUR for the whole site.
"""

from datetime import timedelta
from statistics import median

from django.db.models import Count, Min, Q
from django.urls import reverse
from django.utils import timezone

from catalogue import notify

from . import shops
from .models import Correction, ShopRemoval

Kind, Status = Correction.Kind, Correction.Status

PER_SITE_HOUR = 20
DUPLICATE_DAYS = 14          # the same shop asking the same thing again while the first is open adds nothing
KEEP_DETAILS_DAYS = 365      # a finished one's name, email and message are blanked after this
OPEN_KEEP_DAYS = 730         # and an unfinished one's after this
WAITING = Q(status__in=[Status.NEW, Status.LOOKING])
# How many working days the owner aims to answer a shop in, and to take one off in once the request is known to be its
# own. Said on /for-shops/ (for_shops.*), and what counts as late on Things to check.
ANSWER_DAYS, REMOVE_DAYS = 5, 2


def ask(kind, values, ip, page="", now=None):
    """Store what a shop sent (``values`` from shops.clean) and tell the owner. Returns the Correction, or None when
    the same shop has the same thing open already (nothing stored, nothing sent). Raises shops.Refused when the sender
    or the site has sent too many, shops.Invalid for a kind that is not a shop's or an empty message."""
    from catalogue import shop_adding

    now = now or timezone.now()
    if kind not in Correction.FROM_SHOPS:
        raise shops.Invalid("kind")
    if not values["message"]:
        raise shops.Invalid("say")
    if not shops.address_allowed(ip):
        raise shops.Refused
    if Correction.objects.filter(kind__in=Correction.FROM_SHOPS, created_at__gte=now - timedelta(hours=1)).count() \
            >= PER_SITE_HOUR:
        raise shops.Refused
    if Correction.objects.filter(WAITING, kind=kind, domain=values["domain"], message=values["message"],
                                 created_at__gte=now - timedelta(days=DUPLICATE_DAYS)).exists():
        return None
    row = Correction.objects.create(
        kind=kind, name=values["name"], shop_url=values["shop_url"], domain=values["domain"], email=values["email"],
        message=values["message"], page=" ".join(shops.strip_hidden(page, keep="").split())[:300], created_at=now,
        retailer=shop_adding.retailer_for(values["domain"]))
    tell_owner(row)
    return row


def tell_owner(row, opener=None):
    """Best effort, as shops.tell_owner: plain text, the website never made a link, and the push names nothing."""
    detail = (
        f"About: {row.get_kind_display()}\n"
        f"Name: {row.name}\n"
        f"Shop website (typed by them): {row.shop_url}\n"
        f"Shop on RipRaptor: {row.retailer.name if row.retailer_id else 'none found: look under Retailers'}\n"
        f"Email: {row.email}{'' if shops.email_matches(row) else ' (not on the shop website domain)'}\n"
        f"Page: {row.page or '(none)'}\n"
        f"Message: {row.message}\n\n"
        "Nothing has changed and nothing has been sent to them. Open it in admin, set it to Being checked while you "
        "look, then write what you did."
    )
    notify.owner(
        f"A shop asks for a correction: {row.domain}", "A shop asks for a correction",
        reverse("admin:inbox_correction_change", args=[row.pk]),
        detail=detail, once_a_day=False, link_label="Open in admin", tags="shopping", opener=opener,
        to=shops.owner_address(),
    )


def looking_at_label(shop):
    """True while the owner is checking a shop's question about its label: its scorecard says so."""
    return Correction.objects.filter(retailer=shop, kind=Kind.LABEL, status=Status.LOOKING).exists()


def finish(row, by="", now=None):
    """Stamp or clear when a correction was finished and by whom, from its status."""
    if row.finished and row.decided_at is None:
        row.decided_at, row.decided_by = now or timezone.now(), by[:150]
    elif not row.finished:
        row.decided_at, row.decided_by = None, ""
    return row


def waiting(now=None):
    """{"open", "from_shops", "oldest": days, "late": how many shops have waited past ANSWER_DAYS working days} for
    Things to check. One query for the counts, one for the late."""
    now = now or timezone.now()
    found = Correction.objects.filter(WAITING).aggregate(
        open=Count("pk"), from_shops=Count("pk", filter=Q(kind__in=Correction.FROM_SHOPS)), first=Min("created_at"))
    found["oldest"] = (now - found.pop("first")).days if found["open"] else 0
    # Working days, near enough: five of them are a week.
    found["late"] = Correction.objects.filter(
        WAITING, kind__in=Correction.FROM_SHOPS, created_at__lt=now - timedelta(days=ANSWER_DAYS * 7 / 5)).count()
    return found


def removal_facts():
    """What the site can say of the shops that asked to come off: {"asked": requests that named a shop kept off,
    "days": the median days from asking to off, or None}. From the requests still held and the standing opt-outs."""
    from catalogue.models import ShopOptOut

    took = [(row.removed_at - row.created_at).total_seconds() / 86400
            for row in ShopRemoval.objects.filter(removed_at__isnull=False).only("removed_at", "created_at")]
    return {"asked": ShopOptOut.objects.filter(lifted_at__isnull=True).count(),
            "days": round(median(took), 1) if took else None}


def purge(now=None):
    """Blank the name, email, website and message of finished corrections KEEP_DETAILS_DAYS on, and of unfinished ones
    OPEN_KEEP_DAYS on. What was asked about, the outcome and the dates stay: they are the record. Returns how many."""
    now = now or timezone.now()
    old = (Q(decided_at__lt=now - timedelta(days=KEEP_DETAILS_DAYS))
           | Q(decided_at__isnull=True, created_at__lt=now - timedelta(days=OPEN_KEEP_DAYS)))
    return (Correction.objects.filter(old).exclude(name="", email="", message="")
            .update(name="", email="", message="", shop_url=""))
