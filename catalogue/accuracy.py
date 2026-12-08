"""
Product accuracy: the share of the products with a price to quote now (in stock or on pre-order at a shop) with
nothing wrong found, as a percentage. The owner, 8 Dec 2026: "Can we provide a product accuracy rating the higher the
percentage the more accurate we are. The more duplicates products and other messed up ... score it down". He chose
what scores it down and that only Admin shows it. At first it counted every product shown; his Catalogue quality log
that evening had 10,130 of 17,421 with no price to quote, pages visitors rarely reach, and he chose to count only the
products with a price.

A product counts as wrong (REASONS) when it is in a possible duplicate pair still waiting on Things to check
(checks.duplicates: the rules are not sure, or a shop shows both), its cheapest price is doubtful and waiting
(checks.doubtful_waiting), or it has no barcode, no set or no picture. One product with several of these counts once
in the score, and once under each reason in the breakdown.

The hourly tidy measures it after it counts the duplicates (tidy_all, "product accuracy") and keeps one row a day,
today's written over each hour (AccuracyDay), so Catalogue quality and the Admin home read it without working anything
out while the page waits.
"""

from datetime import timedelta

from django.utils import timezone

# (key, what the breakdown says, the Admin page where it is put right, the place on that page)
REASONS = (
    ("duplicates", "In a possible duplicate pair", "checks", "#duplicates"),
    ("doubtful", "Its cheapest price is doubtful", "checks", "#doubtful-prices"),
    ("no_barcode", "No barcode", "barcodes", ""),
    ("no_set", "Filed under no set", "catalogue_quality", "#filing"),
    ("no_picture", "No picture", "catalogue_quality", "#filing"),
)
DAYS = 30


def measure(groups=None):
    """{"shown": the products with a price to quote now, "accurate", "counts": {reason: products}} now. ``groups`` is checks.duplicates()'s answer when the
    caller has it (the hourly tidy has just worked it out); otherwise it is worked out here. A few queries."""
    from django.db.models import Exists, OuterRef

    from . import checks
    from .models import Listing, Product

    if groups is None:
        groups = checks.duplicates()
    priced = Exists(Listing.objects.buyable().filter(product=OuterRef("pk")))
    products = list(Product.objects.filter(is_active=True).filter(priced)
                    .values_list("pk", "product_set_id", "image", "image_url", "ean"))
    shown = {pk for pk, *_rest in products}
    wrong = {
        "duplicates": ({keep.pk for keep, others in groups if others}
                       | {other.pk for _keep, others in groups for other in others}) & shown,
        "doubtful": set(checks.doubtful_waiting().values_list("product_id", flat=True)) & shown,
        "no_barcode": {pk for pk, _set, _image, _url, ean in products if not ean} & shown,
        "no_set": {pk for pk, product_set, *_rest in products if not product_set},
        "no_picture": {pk for pk, _set, image, url, _ean in products if not image and not url},
    }
    anything = set().union(*wrong.values())
    return {"shown": len(shown), "accurate": len(shown - anything),
            "counts": {key: len(wrong[key]) for key, *_rest in REASONS}}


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
    one), "days": the rows of the last DAYS days, oldest first}, or None before the first measure. One query."""
    from .models import AccuracyDay

    today = today or timezone.localdate()
    rows = list(AccuracyDay.objects.filter(date__gt=today - timedelta(days=DAYS), date__lte=today, shown__gt=0)
                .order_by("date"))
    if not rows:
        return None
    day = rows[-1]
    before = rows[-2] if len(rows) > 1 else None
    return {"day": day, "change": day.score - before.score if before else None, "days": rows}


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
