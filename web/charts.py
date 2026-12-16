"""Server-rendered price history chart. No JavaScript needed."""

import json
from datetime import timedelta

WIDTH = 600
HEIGHT = 160
# A chart with fewer days recorded than this, or with more than a quarter of its days missing, says how many days it
# rests on (a live check, 16 Dec 2026: "Price history sparse sample, chart gap. Data sparsity label if few points").
SPARSE_LEAST = 14
SPARSE_SHARE = 0.75


def price_chart(points, days, today):
    """Build what the template needs to draw a step chart.

    ``points`` is [(date, price), ...] oldest first. Returns None when there
    are too few points to be useful.
    """
    if len(points) < 2:
        return None

    # From the first day recorded, not the window's first: the axis then names the day the record began, as the
    # words under the chart do (a review, 13 Nov 2026: "The chart also starts on 16 Aug, while the text says the
    # record began on 20 Oct").
    start = max(today - timedelta(days=days - 1), points[0][0])
    values = [float(price) for _, price in points]
    low, high = min(values), max(values)
    padding = (high - low) * 0.15 or high * 0.05 or 1.0
    floor, ceiling = low - padding, high + padding
    span_days = max((today - start).days, 1)

    def x(day):
        return (day - start).days / span_days * WIDTH

    def y(value):
        return HEIGHT - (value - floor) / (ceiling - floor) * HEIGHT

    path = []
    previous = None
    for day, price in points:
        px, py = x(day), y(float(price))
        if previous is None or (day - previous).days > 1:
            path.append(f"M{px:.1f},{py:.1f}")
        else:
            path.append(f"H{px:.1f}V{py:.1f}")
        previous = day
    # Hold the last price to the end of its day so a single recent change shows.
    last_day = points[-1][0]
    if last_day == today:
        path.append(f"H{WIDTH:.1f}")

    # Most recent occurrence of the lowest and highest prices.
    low_day, low_price = max((p for p in points if float(p[1]) == low), key=lambda p: p[0])
    high_day, high_price = max((p for p in points if float(p[1]) == high), key=lambda p: p[0])

    # The days the price changed, oldest first, with the first day: the chart as a table (for a keyboard or a screen
    # reader, and for exact figures) and what a pointer over the chart reads (product.js). A day with no price
    # recorded after one with a price breaks the line, and the table says so.
    changes, before, gap_after = [], None, None
    for day, price in points:
        if gap_after is not None and (day - gap_after).days > 1:
            changes.append((gap_after + timedelta(days=1), None))
            before = None
        if before is None or price != before:
            changes.append((day, price))
            before = price
        gap_after = day
    if (today - last_day).days > 1:   # a whole day with no price; today's own may not be recorded yet
        changes.append((last_day + timedelta(days=1), None))
    # The days a price could have been recorded on: to today when today's is in, else to yesterday.
    counted_to = today if last_day == today else today - timedelta(days=1)
    shown_days = max((counted_to - start).days + 1, len(points))

    return {
        "width": WIDTH,
        "height": HEIGHT,
        "path": " ".join(path),
        "start": start,
        "end": today,
        "middle": start + timedelta(days=span_days // 2) if span_days >= 14 else None,
        "changes": changes,
        # For the pointer: the day each price began, as days from the chart's first, and the price as shown.
        "steps_json": json.dumps(
            [[max((day - start).days, 0), None if price is None else f"£{price:,.2f}"] for day, price in changes],
            separators=(",", ":"), ensure_ascii=False),
        "span_days": span_days,
        "recorded_days": len(points),
        "shown_days": shown_days,
        "sparse": len(points) < SPARSE_LEAST or len(points) < SPARSE_SHARE * shown_days,
        "low": low_price,
        "low_date": low_day,
        "high": high_price,
        "high_date": high_day,
        "low_y": round(y(low), 1),
        "high_y": round(y(high), 1),
        "low_top_pct": round(y(low) / HEIGHT * 100, 2),
        "high_top_pct": round(y(high) / HEIGHT * 100, 2),
        "low_left_pct": round(x(low_day) / WIDTH * 100, 2),
    }
