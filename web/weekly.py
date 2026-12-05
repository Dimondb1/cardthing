"""
The weekly wrap: every Monday, what changed in UK prices over the week before, as a page of its own that stays up.

The owner's brief, 1 Dec 2026: RipRaptor's pages are not seen in Google, and "fresh dated content is what wins the
head terms", so "add a weekly dated wrap page that links to that week's products ... publish the weekly wrap every
week on the same day ... and keep old weeks live on the site".

Every figure is the site's own, as checked when the wrap is published (gather): the biggest price drops on a week
before (pricing.price_drops), the products at their lowest in 90 days (fair_price.at_lowest), the products a UK shop
had back in stock (Restock), and the sets out that week and due the next. Nothing is written by hand or guessed. A
wrap is kept as published (catalogue.WeeklyWrap.facts), so an old week reads as it did; its products are looked up
when it is shown, so their links and pictures follow a renamed or merged product. Cron publishes one each Monday at
7:14 (publish_weekly_wrap); an update publishes the first when there is none.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.utils import timezone

DAYS = 7
SHOWN = 10            # rows a section shows
COUNT_UP_TO = 1000    # how far a section's count goes: further than any week reaches


def money(value):
    """A price as the wrap keeps it: pounds and pence, as text."""
    return None if value is None else str(Decimal(value).quantize(Decimal("0.01")))


def gather(now=None):
    """The week to ``now`` as a wrap keeps it (WeeklyWrap.facts). A handful of queries, once a week."""
    from catalogue import fair_price, offers, pricing
    from catalogue.models import Listing, Product, ProductSet, Restock

    from . import compact

    now = now or timezone.now()
    today = timezone.localdate(now)
    start = today - timedelta(days=DAYS)
    drops = list(pricing.price_drops(limit=COUNT_UP_TO, days=DAYS, today=today))
    lows = fair_price.at_lowest(limit=COUNT_UP_TO, today=today)
    back, seen = [], set()
    # Verified products at shops not marked Caution, as the Deals page's restocks (pricing.put_forward).
    restocks = pricing.put_forward(
        Restock.objects.filter(at__gt=now - timedelta(days=DAYS), at__lte=now, product__is_active=True,
                               retailer__is_active=True)
        .exclude(listing__sanity=Listing.Sanity.EXCLUDED)
        .select_related("product", "retailer").order_by("-at"))
    for restock in restocks:
        if restock.product_id not in seen and not offers.refused_now(restock.product.name):
            seen.add(restock.product_id)
            back.append(restock)
    sets = ProductSet.objects.filter(game__is_active=True, products__is_active=True).distinct().select_related("game")
    out = list(sets.filter(release_date__gt=start, release_date__lte=today).order_by("release_date", "name"))
    coming = list(sets.filter(release_date__gt=today, release_date__lte=today + timedelta(days=DAYS))
                  .order_by("release_date", "name"))
    numbers = compact.numbers(fresh=True)
    return {
        "start": start.isoformat(), "end": today.isoformat(), "checked": now.isoformat(),
        "numbers": {"offers": numbers["offers"], "shops": numbers["shops"],
                    "products": Product.objects.active().priced().count()},
        "counts": {"drops": len(drops), "lows": len(lows), "restocks": len(back), "out": len(out),
                   "coming": len(coming)},
        "drops": [{"pk": p.pk, "name": p.name, "was": money(p.previous_price), "now": money(p.lowest_price)}
                  for p in drops[:SHOWN]],
        "lows": [{"pk": p.pk, "name": p.name, "average": money(p.low_average), "now": money(p.lowest_price)}
                 for p in lows[:SHOWN]],
        "restocks": [{"pk": r.product_id, "name": r.product.name, "shop": r.retailer.name, "price": money(r.price),
                      "delivered": r.delivery_known, "at": r.at.isoformat()} for r in back[:SHOWN]],
        "out": [set_facts(s) for s in out[:SHOWN]],
        "coming": [set_facts(s) for s in coming[:SHOWN]],
    }


def set_facts(product_set):
    return {"pk": product_set.pk, "name": product_set.name, "game": product_set.game.display_short,
            "date": product_set.release_date.isoformat()}


def publish(now=None, first=False):
    """Publish the wrap for today, unless today's is out already (cron runs it each Monday, so the weeks keep one
    day). ``first``: only when there is no wrap at all, for an update to put the first one up. Returns (the wrap or
    None, whether it was made now)."""
    from catalogue.models import WeeklyWrap

    now = now or timezone.now()
    today = timezone.localdate(now)
    if first and WeeklyWrap.objects.exists():
        return None, False
    found = WeeklyWrap.objects.filter(published_on=today).first()
    if found is not None:
        return found, False
    return WeeklyWrap.objects.create(published_on=today, published_at=now, facts=gather(now)), True


def shown(wrap):
    """The wrap's sections ready to show: its figures as published, each row with its product (or set) as it is
    now, or None when it is gone, in which case the row keeps its name without a link. Two queries."""
    from catalogue.models import Product, ProductSet

    facts = wrap.facts
    pks = {row["pk"] for key in ("drops", "lows", "restocks") for row in facts.get(key, [])}
    products = Product.objects.active().select_related("game").in_bulk(pks)
    set_pks = {row["pk"] for key in ("out", "coming") for row in facts.get(key, [])}
    sets = ProductSet.objects.select_related("game").in_bulk(set_pks) if set_pks else {}

    def rows(key, prices, things):
        found = []
        for row in facts.get(key, []):
            row = dict(row)
            for name in prices:
                row[name] = Decimal(row[name]) if row.get(name) is not None else None
            row["thing"] = things.get(row["pk"])
            found.append(row)
        return found

    for row in facts.get("out", []) + facts.get("coming", []):
        row.setdefault("date", "")
    sections = {
        "drops": rows("drops", ("was", "now"), products),
        "lows": rows("lows", ("average", "now"), products),
        "restocks": rows("restocks", ("price",), products),
        "out": rows("out", (), sets),
        "coming": rows("coming", (), sets),
    }
    for row in sections["out"] + sections["coming"]:
        row["day"] = date.fromisoformat(row["date"]) if row["date"] else None
    for row in sections["restocks"]:
        row["when"] = timezone.localtime(datetime.fromisoformat(row["at"]))
    return sections
