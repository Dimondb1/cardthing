"""
The shop check: each shop's public record, looked up the way a shopper would, and the label the owner gives the shop
from it. The owner, 27 Nov 2026, told that a shop leading the deals was badly reviewed: "it just opens a question
about giving the user a bit more confidence in what they're buying and what shop they're buying from", and then:
"Look each shop up the way a person would (search, read what comes back) ... and use that to propose our own label
per shop: Checked, New or Caution. You confirm each one in Admin".

How it works. A search for each shop's reviews is run by hand or by an assistant (never a scraper: review sites'
pages are not read by a program, and their scores are not ours to publish). What it turned up is written as a file
of findings, one entry a shop, with the links it rests on and a label proposed by fixed rules:

- Caution: mostly negative public reviews (an average under 3 from at least 5), or two or more independent reports of
  orders not arriving, refunds not paid or fake goods, or an official warning;
- Checked: an average of 4 or more from at least 20 reviews on an independent review site, or a long-established
  retailer with no pattern of complaints;
- New: everything else, most often too little public information to say. That is not a mark against a shop, and the
  site shows nothing for it.

The figures are the constants below, and /for-shops/ prints them (web/for_shops.py), so what is published is what is
used. Whether a shop pays a commission is no part of any of it. The Geek Native brief, 21 Dec 2026, added: a Caution
cannot be given without a factual reason and a link a shopper can check, or with a word that is a conclusion rather
than a report (why_not); every label given, changed or taken off is written in the shop's history (ShopNote); and a
label that no longer meets the rules, or has not been looked at for LOOK_AGAIN_DAYS, comes back to the owner
(look_again).

The file is loaded on the Shop check page in Admin (web/shop_check.py; load below), which shows the owner each
finding with its links. He confirms, changes or ignores each: only then is the shop's own label set (Retailer.trust).
A shop looked up again later takes the newer finding; when that proposes a different label from the one he gave, the
shop is put in front of him again (differs below), and his label stays until he changes it.
The findings are research about named businesses, so the file is never part of the code, and nothing in ShopCheck is
shown to visitors.
"""

import json
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from django.utils import timezone

from .models import RemovedShop, Retailer, ShopCheck, ShopEvidence, ShopNote

MOST = 2000              # entries a file may hold
SOURCES_MOST = 12        # links kept for an entry
LABELS = set(Retailer.Trust.values)
CONFIDENCE = {"high", "medium", "low"}
# The rules, as published on /for-shops/.
CAUTION_UNDER, CAUTION_REVIEWS = Decimal("3"), 5
CHECKED_FROM, CHECKED_REVIEWS = Decimal("4"), 20
RECENT_DAYS = 365        # reviews all older than this say little about a shop today
LOOK_AGAIN_DAYS = 183    # each label is looked at again at least this often
# Words that say what someone is, not what was reported. A Caution is a statement about a named business: its reason
# says what the public record shows ("Several reviews in 2026 report orders not received") and leaves the conclusion to
# the reader.
CONCLUSIONS = re.compile(r"\b(scam\w*|fraud\w*|con (?:artist|man|men)\w*|crook\w*|criminal\w*|theft|thie(?:f|ves)|"
                         r"steal\w*|stole\w*|rip[- ]?offs?|dodgy|cowboys?|avoid|fakes?|counterfeit\w*|illegal\w*|liars?|"
                         r"lying|dishonest\w*)\b", re.I)


class Unsupported(Exception):
    """Why a label cannot be given as it stands, worded for the owner."""


def web_link(value, most=300):
    """``value`` when it is a plain web address (http or https, with a host) no longer than ``most``, else "". A
    finding's links are shown as links in Admin, so nothing else may be one."""
    value = str(value or "").strip()
    if len(value) > most or any(ch.isspace() for ch in value):
        return ""
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    return value if parts.scheme in ("http", "https") and parts.hostname else ""


def words(value, most):
    """Plain text of at most ``most`` characters: one line's worth of spaces, nothing unprintable."""
    text = " ".join("".join(ch for ch in str(value or "") if ch.isprintable() or ch.isspace()).split())
    return text[:most].strip()


def number(value, low, high):
    """A rating as a decimal between ``low`` and ``high``, or None."""
    try:
        found = Decimal(str(value)).quantize(Decimal("0.1"))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return found if low <= found <= high else None


def count(value):
    try:
        found = int(value)
    except (TypeError, ValueError):
        return None
    return found if 0 <= found <= 10_000_000 else None


def entries(text):
    """The entries of a findings file: a JSON list of objects. Raises ValueError with a line for the owner when it
    is not one."""
    try:
        found = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ValueError("That is not a findings file: it could not be read as JSON.") from exc
    if isinstance(found, dict):
        found = found.get("shops")
    if not isinstance(found, list):
        raise ValueError("That is not a findings file: it should be a list of shops.")
    if len(found) > MOST:
        raise ValueError(f"That file has {len(found):,} entries. The most a file may hold is {MOST:,}.")
    return [entry for entry in found if isinstance(entry, dict)]


def day(value):
    """An ISO date from a findings file, or None."""
    try:
        return date.fromisoformat(str(value or ""))
    except ValueError:
        return None


def shops_by_key():
    """({slug: shop}, {host: shop}) for every shop, to match an entry by its slug, else by its website."""
    by_slug, by_host = {}, {}
    for shop in Retailer.objects.all():
        by_slug[shop.slug] = shop
        host = RemovedShop.host_of(shop.website)
        if host:
            by_host.setdefault(host, shop)
    return by_slug, by_host


def load(text, now=None):
    """Take a findings file in: each entry that names a shop here (by its slug, else its website) and proposes one of
    the three labels becomes that shop's ShopCheck, replacing an earlier one. Returns {"saved": n, "unknown": [names
    of entries for no shop here], "bad": [names of entries without a label we know]}. Sets no shop's label: the owner
    does that. A finding he has answered stays answered when the newer one proposes the same label, and is not
    when it proposes another (differs below). Raises ValueError when the text is no findings file."""
    now = now or timezone.now()
    by_slug, by_host = shops_by_key()
    earlier = {found.retailer_id: found for found in ShopCheck.objects.all()}
    done = {"saved": 0, "unknown": [], "bad": []}
    for entry in entries(text):
        name = words(entry.get("name") or entry.get("slug") or entry.get("website"), 120) or "(no name)"
        shop = by_slug.get(str(entry.get("slug") or "")) or by_host.get(RemovedShop.host_of(str(entry.get("website") or "")))
        if shop is None:
            done["unknown"].append(name)
            continue
        label = str(entry.get("label") or "").strip().lower()
        if label not in LABELS:
            done["bad"].append(name)
            continue
        sources = entry.get("sources") if isinstance(entry.get("sources"), list) else []
        links = list(dict.fromkeys(link for link in (web_link(source, 500) for source in sources) if link))
        confidence = str(entry.get("confidence") or "").strip().lower()
        before = earlier.get(shop.pk)
        ShopCheck.objects.update_or_create(retailer=shop, defaults={
            "label": label,
            "reason": words(entry.get("reason"), 300),
            "review_site": "" if str(entry.get("review_site") or "").strip().lower() == "none"
                           else words(entry.get("review_site"), 40),
            "rating_seen": number(entry.get("rating_seen"), Decimal("0"), Decimal("5")),
            "review_count_seen": count(entry.get("review_count_seen")),
            "reviews_url": web_link(entry.get("reviews_url")),
            "newest_review": day(entry.get("newest_review")),
            "company": words(entry.get("company"), 200),
            "complaints": words(entry.get("complaints"), 1000),
            "sources": links[:SOURCES_MOST],
            "confidence": confidence if confidence in CONFIDENCE else "",
            "notes": words(entry.get("notes"), 1000),
            "loaded_at": now,
            # A second look that proposes what the first did is nothing new to him: his answer to it stands.
            "answered": bool(before is not None and before.answered and before.label == label),
        })
        done["saved"] += 1
    return done


def why_not(shop, label, note, reviews_url):
    """Why ``label`` cannot be given to ``shop`` with this reason and link, or "". Only a Caution can be refused: it is
    the one that says something against a business, so it must rest on what a shopper can read for themselves."""
    if label != Retailer.Trust.CAUTION:
        return ""
    if not words(note, 200):
        return ("A Caution needs a reason shoppers can read: what the public record shows, such as “Several reviews "
                "this year report orders not received.”")
    found = CONCLUSIONS.search(note)
    if found:
        return (f"The reason says “{found.group(0)}”, which is a conclusion about the business. Say what was reported "
                "instead, and let the reader decide.")
    if not web_link(reviews_url) and not ShopEvidence.objects.filter(retailer=shop, approved=True).exists():
        return ("A Caution needs something a shopper can check: a link to its public reviews, or an approved fact with "
                "its source under Shop evidence.")
    return ""


def confirm(shop, label, note="", reviews_url="", today=None, by=""):
    """The owner's label for ``shop``: one of Retailer.Trust, or "" to take it off. The reason and the link to its
    public reviews are his to word; the day is today's. The shop's finding is answered: only one loaded later can
    put the shop in front of him again (differs below). Each is written in the shop's history. Raises Unsupported,
    changing nothing, for a Caution with nothing to rest on (why_not)."""
    label = label if label in LABELS else ""
    why = why_not(shop, label, note, reviews_url)
    if why:
        raise Unsupported(why)
    before = shop.get_trust_display() if shop.trust else "no label"
    shop.trust = label
    shop.trust_note = words(note, 200) if label else ""
    shop.trust_on = (today or timezone.localdate()) if label else None
    shop.reviews_url = web_link(reviews_url)
    shop.save(update_fields=["trust", "trust_note", "trust_on", "reviews_url"])
    ShopCheck.objects.filter(retailer=shop).update(answered=True)
    after = shop.get_trust_display() if label else "no label"
    said = f"{after}, looked at again" if before == after else f"{before} to {after}"
    ShopNote.record(shop, ShopNote.Reason.LABELLED, f"{said}. {shop.trust_note}".strip(), by=by)
    return shop


def look_again(shop, finding, read, today=None):
    """Why the label the owner gave ``shop`` should be looked at again, as a list of short reasons, by the rules above
    and what its last finding showed. [] when it stands, or the shop shows no label. ``read``: whether its history
    says a person confirmed this label by itself (labelled_by_hand)."""
    if not shop.shop_mark:
        return []
    today, why = today or timezone.localdate(), []
    if not read:
        why.append("Given before 21 December 2026, when labels could be confirmed many at once. Open its reviews, "
                   "check it still fits, and confirm it again")
    elif shop.trust_on and (today - shop.trust_on).days > LOOK_AGAIN_DAYS:
        why.append(f"Last looked at on {shop.trust_on:%-d %B %Y}, over six months ago")
    caution = shop.trust == Retailer.Trust.CAUTION
    problem = why_not(shop, shop.trust, shop.trust_note, shop.reviews_url)
    if problem:
        why.append(problem.rstrip("."))
    if not caution and not shop.reviews_url:
        why.append("No link to its public reviews, though the site says you have read them")
    if finding is None:
        return why
    rating, reviews = finding.rating_seen, finding.review_count_seen
    if not caution and rating is not None and rating < CHECKED_FROM:
        why.append(f"The average seen was {rating}, under the {CHECKED_FROM} Shop checked needs")
    if not caution and reviews is not None and reviews < CHECKED_REVIEWS:
        why.append(f"Only {reviews} reviews were seen, under the {CHECKED_REVIEWS} Shop checked needs, unless it is "
                   "long established")
    if caution and rating is not None and rating >= CAUTION_UNDER and not finding.complaints:
        why.append(f"The average seen was {rating}, not under {CAUTION_UNDER}, and no complaints are written down")
    if caution and reviews is not None and reviews < CAUTION_REVIEWS and not finding.complaints:
        why.append(f"Only {reviews} reviews were seen, under the {CAUTION_REVIEWS} a Caution needs, and no complaints "
                   "are written down")
    if finding.newest_review and (today - finding.newest_review).days > RECENT_DAYS:
        why.append(f"The newest review seen is from {finding.newest_review:%B %Y}, over a year ago")
    return why


def labelled_by_hand():
    """The ids of the shops whose history says a person gave or confirmed their label since labels are recorded."""
    return set(ShopNote.objects.filter(reason=ShopNote.Reason.LABELLED, retailer__isnull=False)
               .values_list("retailer_id", flat=True))


def differs(shop, finding):
    """True when ``finding`` proposes a label the owner has not answered, different from the one he gave ``shop``:
    a second look found something the first did not, so he should read it rather than have his earlier answer hide
    it. A proposal he already read and chose against is not raised again."""
    return bool(shop.trust and finding is not None and not finding.answered and finding.label != shop.trust)
