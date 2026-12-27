"""
Product accuracy: the share of the products with a price to quote now (in stock or on pre-order at a shop) with
nothing wrong found that a shopper would see, as a percentage. The owner, 8 Dec 2026: "Can we provide a product accuracy
rating the higher the percentage the more accurate we are. The more duplicates products and other messed up ... score
it down". He chose what scores it down and that only Admin shows it. At first it counted every product shown; his
Catalogue quality log that evening had 10,130 of 17,421 with no price to quote, pages visitors rarely reach, and he
chose to count only the products with a price.

A product counts as wrong (REASONS) when it is in a possible duplicate pair still waiting on Things to check
(checks.duplicates: the rules are not sure, or a shop shows both), its cheapest price is doubtful and waiting
(checks.doubtful_waiting), its name carries a set code but it is filed under no set, or it has no picture. One product
with several of these counts once in the score, and once under each reason in the breakdown.

Completeness is counted apart (GAPS): the products with a barcode and a set. Until 14 Dec 2026 a missing barcode or set
scored accuracy down too, and held it near 17% whatever was put right: most shops publish no barcode, and tins,
collections and promos often belong to no one set, so neither is a mistake a shopper would see. The owner, 14 Dec 2026:
"Why are we always fighting this ... why dont we get this number down?", then chose to split it. A set code with no set
stays in accuracy: the name says where it belongs.

The hourly tidy measures it after it counts the duplicates (tidy_all, "product accuracy") and keeps one row a day,
today's written over each hour (AccuracyDay), so Catalogue quality and the Admin home read it without working anything
out while the page waits. Rows from before the split (AccuracyDay.complete empty) measured something else and are
not shown: the line starts again from the day of the split.
"""

import math
from datetime import timedelta

from django.utils import timezone

# (key, what the breakdown says, the Admin page where it is put right, the place on that page)
REASONS = (
    ("duplicates", "In a possible duplicate pair", "checks", "#duplicates"),
    ("doubtful", "Its cheapest price is doubtful", "checks", "#doubtful-prices"),
    ("unfiled", "Has a set code but no set", "catalogue_quality", "#filing"),
    ("no_picture", "No picture", "catalogue_quality", "#filing"),
)
GAPS = (
    ("no_barcode", "No barcode", "barcodes", ""),
    ("no_set", "Filed under no set", "catalogue_quality", "#filing"),
)
DAYS = 30
TARGET = 95   # percent counted right: the owner's target, 26 Dec 2026


def measure(groups=None):
    """{"shown": the products with a price to quote now, "accurate", "complete", "counts": {reason or gap: products}}
    now. ``groups`` is checks.duplicates()'s answer when the caller has it (the hourly tidy has just worked it out);
    otherwise it is worked out here. A few queries."""
    from django.db.models import Exists, OuterRef

    from . import checks
    from .matching import set_codes
    from .models import Listing, Product

    if groups is None:
        groups = checks.duplicates()
    priced = Exists(Listing.objects.buyable().filter(product=OuterRef("pk")))
    products = list(Product.objects.filter(is_active=True).filter(priced)
                    .values_list("pk", "product_set_id", "image", "image_url", "ean", "name", "game__slug"))
    shown = {pk for pk, *_rest in products}
    no_set = {pk for pk, product_set, *_rest in products if not product_set}
    wrong = {
        "duplicates": ({keep.pk for keep, others in groups if others}
                       | {other.pk for _keep, others in groups for other in others}) & shown,
        "doubtful": set(checks.doubtful_waiting().values_list("product_id", flat=True)) & shown,
        # As Catalogue quality's filing counts it (web/quality.py filing): one set code in the name.
        "unfiled": {pk for pk, _set, _image, _url, _ean, name, game in products
                    if pk in no_set and len(set_codes(name, game or "")) == 1},
        "no_picture": {pk for pk, _set, image, url, *_rest in products if not image and not url},
        "no_barcode": {pk for pk, _set, _image, _url, ean, *_rest in products if not ean},
        "no_set": no_set,
    }
    anything = set().union(*(wrong[key] for key, *_rest in REASONS))
    gaps = set().union(*(wrong[key] for key, *_rest in GAPS))
    return {"shown": len(shown), "accurate": len(shown - anything), "complete": len(shown - gaps),
            "counts": {**{key: len(wrong[key]) for key, *_rest in REASONS + GAPS},
                       # Products with that reason and no other: what the score gains when its queue is cleared.
                       **{f"only_{key}": len(wrong[key] - set().union(*(wrong[other] for other, *_r in REASONS
                                                                       if other != key)))
                          for key, *_rest in REASONS}}}


def moves(day):
    """What would move the score most: [{"label", "count" (products with that problem), "only" (with no other problem,
    so what clearing its queue adds), "points", "page", "anchor"}], the most first, and how many more products count as
    right at TARGET. "only" is None on a day measured before it was kept (27 Dec 2026)."""
    rows = []
    for key, label, page, anchor in REASONS:
        only = day.counts.get(f"only_{key}")
        rows.append({"label": label, "count": day.counts.get(key, 0), "only": only, "page": page, "anchor": anchor,
                     "points": only * 100 / day.shown if only is not None and day.shown else None})
    rows.sort(key=lambda row: -(row["only"] if row["only"] is not None else row["count"]))
    return {"rows": rows, "short": max(0, math.ceil(day.shown * TARGET / 100) - day.accurate), "target": TARGET}


def record(groups=None, now=None):
    """Measure now and keep it as today's row. Returns the AccuracyDay."""
    from .models import AccuracyDay

    now = now or timezone.now()
    found = measure(groups)
    day, _made = AccuracyDay.objects.update_or_create(
        date=timezone.localdate(now), defaults={**found, "measured_at": now})
    return day


def summary(today=None):
    """What a page shows: {"day": today's or the latest row, "change": its score less the day before's (None without
    one), "days": the rows of the last DAYS days, oldest first}, or None before the first measure. Rows from before
    the split (complete empty) are left out. One query."""
    from .models import AccuracyDay

    today = today or timezone.localdate()
    rows = list(AccuracyDay.objects.filter(date__gt=today - timedelta(days=DAYS), date__lte=today, shown__gt=0,
                                           complete__isnull=False).order_by("date"))
    if not rows:
        return None
    day = rows[-1]
    before = rows[-2] if len(rows) > 1 else None
    return {"day": day, "change": day.score - before.score if before else None, "days": rows, "moves": moves(day)}


def line(rows, width=600, height=120, pad=8):
    """The points of the last days' scores as an SVG polyline in a ``width`` by ``height`` box, and the score at the
    bottom of the scale: {"points", "low", "high", "first", "last"}, or None with fewer than two days."""
    if len(rows) < 2:
        return None
    scores = [row.score for row in rows]
    low = max(0, int(min(scores)) - 2)
    high = 100
    step = (width - 2 * pad) / (len(rows) - 1)

    def y(score):
        return pad + (high - score) * (height - 2 * pad) / max(high - low, 1)

    points = " ".join(f"{pad + i * step:.1f},{y(score):.1f}" for i, score in enumerate(scores))
    return {"points": points, "low": low, "high": high, "first": rows[0].date, "last": rows[-1].date,
            "end": (pad + (len(rows) - 1) * step, y(scores[-1]))}
