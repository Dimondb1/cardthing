"""
The owner's dashboard at /dashboard/: how the site is doing, on one page that reads well on a phone.

Every figure is read from the database by the functions the admin pages already use: the traffic explainer
(catalogue/traffic.py) for people, bursts and today against the same time last week, the clicks split into
people and direct hits (catalogue/clicks.py), the Things to check counts (catalogue/checks.py), Crawl health
(catalogue/crawl.py), the Claude judge's spend (catalogue/judge.py), the alerts, the refer a friend offer and
the inbox. Nothing is estimated: a figure with no rows behind it says so.

Each section is kept in the shared cache for SECTION_SECONDS, under a key of its own, so a reload within the
minute costs a few cache reads. Possible duplicates are counted when something reads the whole catalogue
anyway (catalogue/checks.py note_duplicate_counts) and shown with the time they were counted.
"""

import logging
import time
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlsplit

from django.contrib.admin.views.decorators import staff_member_required
from django.db import OperationalError

from guides.access import not_for_editors
from django.core.cache import cache
from django.db.models import Count, Exists, Max, Min, OuterRef, Q, Sum
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from catalogue import cardmarket, checks, crawl, insights, judge, online, referrals, traffic
from catalogue.drop_alerts import SENT_FIELD
from catalogue.models import (
    AffiliateSale, CardmarketMatch, CardmarketPrice, CardmarketProduct, ClaudeAsk, ClaudeJudge, DailyPageView, DailySearch,
    DailyVisitor, DashboardLayout, DropAlert, Game, Listing, OutboundClick, Product, ProductSet, ReferralSettings, Retailer,
    SearchAlert, StockAlert, WorkerState,
)
from content import service as copy
from inbox.service import unread_count
from inbox.shops import open_count

logger = logging.getLogger(__name__)

# Each part of the dashboard is built by the background reader once it is a minute old, while someone has had the
# dashboard open in the last WATCHED_SECONDS (warm, catalogue/worker.py), and the page serves the copy it holds: a
# part is built while the owner waits only when it is missing, or, for BUILD_SECONDS at most, older than SECTION_STALE
# because the reader is not running: past that the page serves the copies it has, however old, and says how old. Building them all took five seconds and more on every load after a minute (the owner, 7 Nov 2026:
# "look at why it takes so long to open the dashboard").
SECTION_SECONDS = 60
SECTION_IDLE_SECONDS = 5 * 60    # nobody looking: the reader still keeps every part this fresh, so an open never waits
SECTION_STALE = 15 * 60
SECTION_KEEP = 24 * 3600
BUILD_SECONDS = 10               # the website cuts a page off at 60, so it never opens with everything to build
SECTION_KEY = "dashboard:{name}:v3"
WATCHED_KEY = "dashboard:watched"
WATCHED_SECONDS = 30 * 60
WEEK_DAYS = 7
WEEKS_BACK = 8      # earlier weeks to swipe back through under the visitors chart
WEEKS_SHOWN = 12    # weeks in the chart of each week's people
TREND_WEEKS = 4     # the last weeks set against as many before them
TOP_SOURCES = 5
TOP_ROWS = 10
TOP_GAPS = 5
# A search that found this many products or fewer is a gap worth a look.
FEW_RESULTS = 2
FAILING_SHOWN = 5
# A shop counts as read lately when its last good read is this recent.
READ_LATELY = timedelta(hours=1)
# The tallest bar reaches this share of the chart, leaving room above it for its number.
BAR_REACH = 78
# A bar for anything above nought is at least this tall, so a small day still shows.
BAR_MIN = 4
# Each bar's share of its day's width: about 24px wide on a wide card and 13px on a phone.
BAR_SHARE = 30
PAIR_SHARE = 26

# How a shop's clicks can earn, from its price source and affiliate link format, in the order listed.
EBAY, AMAZON, AWIN, CJ, RAKUTEN, IMPACT, OTHER, DIRECT = (
    "ebay", "amazon", "awin", "cj", "rakuten", "impact", "other", "direct")
NETWORK_NAMES = {EBAY: "eBay Partner Network", AMAZON: "Amazon Associates", AWIN: "Awin", CJ: "CJ",
                 RAKUTEN: "Rakuten Advertising", IMPACT: "Impact"}
NETWORK_ORDER = [EBAY, AMAZON, AWIN, CJ, RAKUTEN, IMPACT, OTHER, DIRECT]
# The click addresses of each network, as catalogue/clicks.py REDIRECTORS knows them.
NETWORK_HOSTS = {
    "awin1.com": AWIN,
    "anrdoezrs.net": CJ, "dpbolvw.net": CJ, "jdoqocy.com": CJ, "kqzyfj.com": CJ, "tkqlhce.com": CJ, "emjcd.com": CJ,
    "linksynergy.com": RAKUTEN,
    "onepath.io": IMPACT,
}
# The alert emails counted when sent (DailyPageView kind ALERTS): back in stock, the drop reminders' three and
# the search alerts'.
SENT_KEYS = ["sent", *(f"drop_sent_{stage}" for stage in SENT_FIELD), "drop_sent_restock", "search_sent"]


def network_of(source_type, template):
    """Which way a shop's clicks earn: eBay and Amazon through their own programmes (their links carry our
    tag), a shop with an affiliate link format through the network its address belongs to, any other format
    as "other", and a shop with none earns nothing ("direct")."""
    if source_type == Retailer.Source.EBAY:
        return EBAY
    if source_type == Retailer.Source.AMAZON:
        return AMAZON
    if not (template or "").strip():
        return DIRECT
    host = (urlsplit(template.replace("{url}", "")).hostname or "").lower()
    for domain, network in NETWORK_HOSTS.items():
        if host == domain or host.endswith("." + domain):
            return network
    return OTHER


def say(store, key, **values):
    return copy.get(key, store=store, **values)


def share(part, whole):
    return round(100 * part / whole) if whole else 0


def change(now, then):
    """{"diff", "percent", "tone"} for a count against the one it is compared with: "up" or "down" when the
    change is more than day to day noise (traffic.is_noise), "same" otherwise."""
    diff = now - then
    if traffic.is_noise(now, then):
        tone = "same"
    else:
        tone = "up" if diff > 0 else "down"
    return {"diff": abs(round(diff)), "percent": share(abs(diff), then) if round(then) else None, "tone": tone}


def bars(days, keys):
    """Heights and places for a column chart of ``days``, one bar per key in ``keys`` side by side, all on one
    scale. Places and sizes are shares of the chart, so it fits any width without stretching its text."""
    top = max([day[key] for day in days for key in keys] + [0])
    band = 100 / len(days)
    width = band * (BAR_SHARE if len(keys) == 1 else PAIR_SHARE) / 100
    for index, day in enumerate(days):
        centre = band * (index + 0.5)
        # The whole of the day's width answers a pointer, so a short bar is as easy to point at as a tall one.
        day["band_x"], day["band"] = round(band * index, 3), round(band, 3)
        day["bars"] = []
        for number, key in enumerate(keys):
            value = day[key]
            height = max(BAR_MIN, BAR_REACH * value / top) if value and top else 0
            # A pair of bars sits either side of the middle of its day, with a 2px gap between them.
            left = centre - width / 2 if len(keys) == 1 else centre - width if number == 0 else centre
            day["bars"].append({
                "key": key, "value": value, "x": round(left, 3), "width": round(width, 3),
                "y": round(100 - height, 3), "height": round(height, 3), "middle": round(left + width / 2, 3),
                "nudge": 0 if len(keys) == 1 else (-1 if number == 0 else 1),
            })
    return days


def rate(part, whole, scale=100):
    """``part`` per ``scale`` of ``whole`` (a percentage by default), or None when there is no whole."""
    return Decimal(part) * scale / whole if whole else None


# Sections ------------------------------------------------------------------------------------------

# On the site now: people whose browser opened a page in the last this many minutes, and the pages most are on.
NOW_MINUTES = 5
NOW_PAGES = 6


def now_section(now, store):
    """Who is on the site now (the owner, 31 Oct 2026: "I don't know who is currently using the site"): the people
    whose browser opened a page in the last NOW_MINUTES minutes (DailyVisitor.browser and last_seen, kept when the
    page's script reports in), and the pages they are on, most people first. A visitor whose browser never ran a
    page (a scanner, a script) is never here, nor one found to be a script, today's newest judged first
    (online.marked_lately). Built on every load, never cached: a query, and one for the names."""
    online.marked_lately(now)
    rows = list(
        DailyVisitor.objects.filter(browser=True, automated=False, last_seen__gte=now - timedelta(minutes=NOW_MINUTES),
                                    views__lt=insights.VIEWS_PER_VISITOR_CAP)
        .order_by().values_list("last_page").annotate(n=Count("id")).order_by("-n", "last_page")
    )
    people = sum(n for _page, n in rows)
    shown = rows[:NOW_PAGES]
    wanted = {"product": set(), "game": set(), "set": set()}
    for page, _n in shown:
        kind, _, key = page.partition(":")
        if kind in wanted and key:
            wanted[kind].add(key)
    names = {}
    for kind, model in (("product", Product), ("game", Game), ("set", ProductSet)):
        if wanted[kind]:
            names.update({(kind, slug): name for slug, name in
                          model.objects.filter(slug__in=wanted[kind]).values_list("slug", "name")})
    kinds = dict(DailyPageView.Kind.choices)
    pages = []
    for page, n in shown:
        kind, _, key = page.partition(":")
        name = names.get((kind, key)) or (kinds.get(kind) if kind and kind != "other" else say(store, "dashboard.now.other"))
        url = reverse("web:product_old", args=[key]) if kind == "product" and (kind, key) in names else ""
        pages.append({"name": name, "kind": kinds.get(kind, "") if (kind, key) in names else "", "url": url,
                      "people": n})
    return {"people": people, "pages": pages, "more": len(rows) > NOW_PAGES, "minutes": NOW_MINUTES,
            "online_url": reverse("online")}


def people_by_day(since, today):
    """{date: people} from ``since`` to ``today``, counted as the week's chart counts them (traffic.explain): from the
    first day pages reported in, visitors whose browser ran the page and were not found to be scripts; before it,
    every visitor under the views cap. Two queries."""
    first_browser = DailyVisitor.objects.filter(browser=True).aggregate(day=Min("date"))["day"]
    return dict(
        DailyVisitor.objects.filter(traffic.people_q(first_browser), date__gte=since, date__lte=today,
                                    views__lt=insights.VIEWS_PER_VISITOR_CAP)
        .order_by().values_list("date").annotate(n=Count("id")).values_list("date", "n"))


def change_words(store, now_count, before):
    """"up 12%", "down 8%" or "no change": ``now_count`` against ``before``."""
    n = round(100 * (now_count - before) / before) if before else 0
    if n > 0:
        return say(store, "dashboard.visitors.up", n=n)
    if n < 0:
        return say(store, "dashboard.visitors.down", n=-n)
    return say(store, "dashboard.visitors.same")


def week_dates(store, start, end):
    return say(store, "dashboard.visitors.week_dates", start=f"{start:%-d}" if start.month == end.month
               else f"{start:%-d %b}", end=f"{end:%-d %b}")


def visitor_weeks(today, store, left_out=()):
    """The weeks before the visitors chart's own, each its seven days' people as a chart to swipe back through; the
    trends under them; and a chart of each week's people. A week is seven days ending on today's weekday, as the
    chart's own week is, and the days the chart leaves out as bursts (``left_out``) are left out here too. The owner, 18 Dec 2026: "swipe left on the graph so I can see performance over weeks also.
    Some visitor trends, busiest week this year, visitors trending down"."""
    year_start = today.replace(month=1, day=1)
    reach = WEEK_DAYS * max(WEEKS_BACK + 1, WEEKS_SHOWN, 2 * TREND_WEEKS)
    people = people_by_day(min(year_start, today - timedelta(days=reach - 1)), today)
    if not people:
        return {"weeks": [], "trends": [], "week_totals": []}
    first = min(people)

    def block(back, last=today):
        end = last - timedelta(days=WEEK_DAYS * back)
        start = end - timedelta(days=WEEK_DAYS - 1)
        dates = [start + timedelta(days=offset) for offset in range(WEEK_DAYS)]
        days = [{"date": day, "today": False, "burst": day in left_out, "people": people.get(day, 0)} for day in dates]
        return {"start": start, "end": end, "days": days, "dates": week_dates(store, start, end),
                "people": sum(day["people"] for day in days if not day["burst"])}

    weeks = []
    for back in range(1, WEEKS_BACK + 1):
        week = block(back)
        if week["end"] < first:
            break
        week["days"] = bars(week["days"], ["people"])
        week["best"] = max((day for day in week["days"] if not day["burst"] and day["people"]),
                           key=lambda day: (day["people"], day["date"]), default=None)
        weeks.append(week)

    # Set against each other in whole days only, the 7 to yesterday, so a morning is never "down" on a whole week; and
    # only when the days before are all on record.
    trends = []
    yesterday = today - timedelta(days=1)
    this, before = block(0, yesterday), block(1, yesterday)
    if before["start"] >= first and before["people"]:
        trends.append(say(store, "dashboard.visitors.trend_week", count=traffic.number(this["people"]),
                          change=change_words(store, this["people"], before["people"]),
                          before=traffic.number(before["people"])))
    recent = sum(block(back, yesterday)["people"] for back in range(TREND_WEEKS))
    earlier = [block(back, yesterday) for back in range(TREND_WEEKS, 2 * TREND_WEEKS)]
    older = sum(week["people"] for week in earlier)
    if earlier[-1]["start"] >= first and older:
        trends.append(say(store, "dashboard.visitors.trend_month", count=traffic.number(recent),
                          change=change_words(store, recent, older), before=traffic.number(older)))
    year = []
    back = 0
    while True:
        week = block(back)
        if week["start"] < year_start or week["end"] < first:
            break
        year.append(week)
        back += 1
    if year:
        busiest = max(year, key=lambda week: (week["people"], week["end"]))
        if busiest["people"]:
            trends.append(say(store, "dashboard.visitors.busiest_week", dates=busiest["dates"],
                              count=traffic.number(busiest["people"])))
    days = [(day, n) for day, n in people.items() if day >= year_start and day not in left_out]
    if days:
        day, n = max(days, key=lambda pair: (pair[1], pair[0]))
        trends.append(say(store, "dashboard.visitors.busiest_day", day=f"{day:%a %-d %b}", count=traffic.number(n)))

    totals = [block(back) for back in range(WEEKS_SHOWN - 1, -1, -1)]
    totals = [week for week in totals if week["end"] >= first]
    top = max((week["people"] for week in totals), default=0)
    # Each week by the day it starts, its month under it where the month changes, so twelve fit a phone.
    totals = bars([{"date": week["start"], "end": week["end"], "people": week["people"], "dates": week["dates"],
                    "latest": week["end"] == today, "busiest": week["people"] == top and top > 0,
                    "new_month": n == 0 or week["start"].month != totals[n - 1]["start"].month}
                   for n, week in enumerate(totals)], ["people"])
    return {"weeks": weeks, "trends": trends, "week_totals": totals if len(totals) > 1 else []}


def traffic_section(now, store):
    """People, page views and clicks for the last seven days, today against the same time last week, where
    people came from and which shops they clicked through to (the products are products_section's)."""
    why = traffic.explain(now, store=store)
    today = why["today"]
    first = today - timedelta(days=WEEK_DAYS - 1)
    rows = why["days"]
    start = traffic.start_of(first)
    # Direct hits each day, and how many of them pressed Continue on the page shown in their place (web.views.gate).
    direct, continued = {}, {}
    for day, n, on in (
        OutboundClick.objects.suspects().filter(created_at__gte=start, created_at__lte=now).order_by()
        .values_list("created_at__date").annotate(n=Count("id"), on=Count("id", filter=Q(continued=True)))
        .values_list("created_at__date", "n", "on")
    ):
        direct[day], continued[day] = n, on
    days = []
    for offset in range(WEEK_DAYS):
        day = first + timedelta(days=offset)
        row = rows.get(day, {})
        days.append({
            "date": day, "today": day == today, "burst": bool(row.get("burst")),
            "people": row.get("people", 0), "returning": row.get("returning", 0), "views": row.get("views", 0),
            "clicks": row.get("clicks", 0), "direct": direct.get(day, 0), "continued": continued.get(day, 0),
            "by_browser": bool(row.get("by_browser")), "automated": row.get("automated", 0),
        })
    # Burst days are left out of the people, and of the clicks set against them; every click from people counts.
    counted = [day for day in days if not day["burst"]]
    people = sum(day["people"] for day in counted)
    clicks = sum(day["clicks"] for day in days)
    counted_clicks = sum(day["clicks"] for day in counted)
    returning = sum(day["returning"] for day in counted)
    bursts = [day["date"] for day in days if day["burst"]]

    # Where people came from, on the days counted: one query, grouped as Insights groups them.
    browser_since = why["history"].get("browser_since")
    grouped = {}
    for host, n in (
        DailyVisitor.objects.filter(traffic.people_q(browser_since), date__gte=first, date__lte=today,
                                    views__lt=insights.VIEWS_PER_VISITOR_CAP)
        .exclude(date__in=bursts).order_by().values_list("source").annotate(n=Count("id")).values_list("source", "n")
    ):
        group = insights.source_group(host)
        grouped[group] = grouped.get(group, 0) + n
    sourced = sum(grouped.values())
    sources = [{"name": name, "people": n, "share": share(n, sourced)}
               for name, n in sorted(grouped.items(), key=lambda item: (-item[1], item[0]))[:TOP_SOURCES]]

    # Of the people who landed on the home page, how many went on to open a product, from when that was kept
    # (DailyVisitor.opened_product). The owner, 2 Nov 2026: "Is that maybe a reason why people leave the site?"
    landed = (DailyVisitor.objects.filter(traffic.people_q(browser_since), date__gte=first, date__lte=today, landing="home",
                                          opened_product__isnull=False, views__lt=insights.VIEWS_PER_VISITOR_CAP)
              .exclude(date__in=bursts).aggregate(n=Count("id"), on=Count("id", filter=Q(opened_product=True))))
    home = {"landed": landed["n"], "on": landed["on"], "share": share(landed["on"], landed["n"])}

    # Clicks from people this week by shop, grouped by how the shop earns.
    week = OutboundClick.objects.people().filter(created_at__gte=start, created_at__lte=now).order_by()
    networks = {}
    for pk, name, source_type, template, n in (
        week.values_list("retailer_id", "retailer__name", "retailer__source_type", "retailer__affiliate_url_template")
        .annotate(n=Count("id")).order_by("-n", "retailer__name")
    ):
        network = networks.setdefault(network_of(source_type, template), {"clicks": 0, "shops": []})
        network["clicks"] += n
        network["shops"].append({"name": name, "pk": pk, "clicks": n})
    week_clicks = sum(network["clicks"] for network in networks.values())
    names = {**NETWORK_NAMES, OTHER: say(store, "dashboard.clicks.network_other"),
             DIRECT: say(store, "dashboard.clicks.network_direct")}
    earning = [
        {"key": key, "name": names[key], "clicks": networks[key]["clicks"],
         "share": share(networks[key]["clicks"], week_clicks), "shops": networks[key]["shops"], "earns": key != DIRECT}
        for key in NETWORK_ORDER if key in networks
    ]

    # Today so far, against the same hours of the day the explainer compares it with.
    so_far = why.get("today_so_far") or {}
    references = so_far.get("references") or []
    reference = references[0] if references else None
    today_row = days[-1]
    today_people = so_far["now"] if reference else today_row["people"]
    today_clicks = so_far["now_clicks"] if reference else today_row["clicks"]
    local_now = timezone.localtime(now)
    best = max(counted, key=lambda day: (day["people"], day["date"])) if people else None
    most_clicks = max(days, key=lambda day: (day["clicks"], day["date"])) if any(d["clicks"] for d in days) else None
    return {
        "has_visitors": any(day["people"] or day["views"] for day in days),
        "has_clicks": any(day["clicks"] or day["direct"] for day in days),
        "days": bars([dict(day) for day in days], ["people"]),
        "click_days": bars([dict(day) for day in days], ["clicks", "direct"]),
        "people": people, "returning": returning, "returning_share": share(returning, people),
        "views": sum(day["views"] for day in counted), "clicks": clicks,
        "direct": sum(day["direct"] for day in days), "continued": sum(day["continued"] for day in days),
        "per_person": round(counted_clicks / people, 2) if people else None,
        "bursts": bursts, "best": best, "most_clicks": most_clicks,
        # The floods of scripts left out of people this week (catalogue/automated.py), newest first: (day, count).
        "floods": [(flood["date"], flood["count"]) for flood in why.get("floods", []) if flood["date"] >= first],
        # From the first day pages reported in, people are browsers; what else visited is counted as automated.
        "browser_since": browser_since if browser_since and browser_since >= first else None,
        "automated": sum(day["automated"] for day in days if day["by_browser"]),
        "sources": sources, "earning": earning, "home": home,
        # Earlier weeks to swipe back through, the trends and each week's people (visitor_weeks).
        **visitor_weeks(today, store, why["burst_dates"]),
        "headline": why["headline"] if why["enough"] else "",
        "today": {
            "people": today_people, "clicks": today_clicks, "burst": today_row["burst"], "until": f"{local_now:%H:%M}",
            "by_browser": today_row["by_browser"], "automated": today_row["automated"],
            "basis": reference["basis"] if reference else "",
            "then": reference["then"] if reference else None,
            "then_clicks": reference["then_clicks"] if reference else None,
            "people_change": change(today_people, reference["then"]) if reference else None,
            "clicks_change": change(today_clicks, reference["then_clicks"]) if reference else None,
        },
    }


MONEY_DAYS = 30
TOP_SHOPS = 12


def money_section(now, store):
    """What clicks to shops are worth over the last MONEY_DAYS days, whole site and by game and shop:

    * retailer click-through rate: visits with a click to a shop / visits (from the first day clicks carried
      the visit's token),
    * commission per 100 clicks: approved commission / clicks to shops x 100,
    * retailer conversion rate: sales the networks report (not declined) / clicks to shops,
    * revenue per 1,000 visits: approved commission / visits x 1,000,
    * affiliate coverage: in-stock offers at shops whose links earn / all in-stock offers.

    Clicks are people's (clicks.py), visits are DailyVisitor rows under the views cap, sales are AffiliateSale
    rows by order date, imported from the networks' reports. Visits cannot be split by game or shop, so the
    click-through rate and revenue per visit are for the whole site. Seven queries, however many rows."""
    today = timezone.localtime(now).date()
    first = today - timedelta(days=MONEY_DAYS - 1)
    clicks = OutboundClick.objects.people().filter(created_at__gte=traffic.start_of(first), created_at__lte=now)
    clicks = clicks.order_by()
    by = {"shop": {}, "game": {}}

    def add(kind, pk, name, **values):
        entry = by[kind].setdefault(pk, {"name": name, "clicks": 0, "sales": 0, "approved": Decimal("0"),
                                         "pending": Decimal("0"), "offers": 0, "earning": 0})
        for key, value in values.items():
            entry[key] += value or 0

    # Clicks by shop and game, with the first one that carried its visit's token.
    tracked = None
    for shop, shop_name, game, game_name, n, first_tracked in (
        clicks.values_list("retailer_id", "retailer__name", "product__game_id", "product__game__name")
        .annotate(n=Count("pk"), first_tracked=Min("created_at", filter=~Q(visitor="")))
    ):
        add("shop", shop, shop_name, clicks=n)
        add("game", game, game_name, clicks=n)
        if first_tracked and (tracked is None or first_tracked < tracked):
            tracked = first_tracked
    # The click-through rate counts from the first day clicks carried the visit's token, so days before it are
    # not counted as visits that never clicked.
    tracked_from = timezone.localtime(tracked).date() if tracked else first
    clicked_visits = (clicks.exclude(visitor="").values("created_at__date", "visitor").distinct().count()
                      if tracked else 0)
    # Visits are people's, as the clicks are: from the first day pages reported in, browsers not found automated.
    browser_since = (DailyVisitor.objects.filter(browser=True, date__gte=first - timedelta(days=traffic.WINDOW_DAYS))
                     .order_by("date").values_list("date", flat=True).first())
    counts = DailyVisitor.objects.filter(traffic.people_q(browser_since), date__gte=first, date__lte=today,
                                         views__lt=insights.VIEWS_PER_VISITOR_CAP)
    counts = counts.aggregate(visits=Count("pk"), tracked=Count("pk", filter=Q(date__gte=tracked_from)))
    visits, tracked_visits = counts["visits"], counts["tracked"]
    clicked_visits = min(clicked_visits, tracked_visits)

    # Sales the networks report, not declined, by shop and game; approved commission is what counts as earned.
    for shop, shop_name, game, game_name, n, approved, pending in (
        AffiliateSale.objects.filter(ordered_on__gte=first, ordered_on__lte=today)
        .exclude(status=AffiliateSale.Status.DECLINED).order_by()
        .values_list("retailer_id", "retailer__name", "game_id", "game__name")
        .annotate(n=Count("pk"), approved=Sum("commission", filter=Q(status=AffiliateSale.Status.APPROVED)),
                  pending=Sum("commission", filter=Q(status=AffiliateSale.Status.PENDING)))
    ):
        add("shop", shop, shop_name, sales=n, approved=approved, pending=pending)
        add("game", game, game_name or say(store, "dashboard.money.no_game"), sales=n, approved=approved,
            pending=pending)

    # In-stock offers, and those at shops whose links earn (an affiliate link format, or eBay and Amazon, whose
    # links carry our campaign and tag, as insights.earning_share counts them): what the programmes cover.
    paying = (Retailer.Source.AMAZON, Retailer.Source.EBAY)
    for shop, shop_name, template, source_type, game, game_name, n in (
        Listing.objects.buyable().filter(availability=Listing.Availability.IN_STOCK, product__is_active=True)
        .order_by().values_list("retailer_id", "retailer__name", "retailer__affiliate_url_template",
                                "retailer__source_type", "product__game_id", "product__game__name")
        .annotate(n=Count("pk"))
    ):
        earns = n if template.strip() or source_type in paying else 0
        add("shop", shop, shop_name, offers=n, earning=earns)
        add("game", game, game_name, offers=n, earning=earns)

    def row(pk, entry, url=""):
        return {
            "name": entry["name"], "url": url, "clicks": entry["clicks"], "sales": entry["sales"],
            "commission": entry["approved"], "per_100": rate(entry["approved"], entry["clicks"]),
            "conversion": rate(entry["sales"], entry["clicks"]), "offers": entry["offers"],
            "coverage": rate(entry["earning"], entry["offers"]),
        }

    def order(item):
        return -item["commission"], -item["clicks"], item["name"].lower()

    games = sorted((row(pk, entry) for pk, entry in by["game"].items()), key=order)
    # The shops that matter here: those clicked or selling, and those with stock whose links earn nothing.
    shops = [row(pk, entry, reverse("admin:catalogue_retailer_change", args=[pk])) for pk, entry in by["shop"].items()]
    shops = [shop for shop in sorted(shops, key=order) if shop["clicks"] or shop["sales"] or shop["coverage"] == 0]

    total = {key: sum(entry[key] for entry in by["shop"].values())
             for key in ("clicks", "sales", "approved", "pending", "offers", "earning")}
    labels = dict(OutboundClick.Button.choices)
    pressed = [{"name": labels.get(key) or say(store, "dashboard.money.button_unknown"), "count": n}
               for key, n in clicks.values_list("button").annotate(n=Count("pk"))]
    compare = (DailyPageView.objects.filter(kind=DailyPageView.Kind.TAPS, date__gte=first, date__lte=today)
               .aggregate(n=Sum("hits"))["n"] or 0)
    if compare:
        pressed.append({"name": say(store, "dashboard.money.compare"), "count": compare})
    pressed.sort(key=lambda item: (-item["count"], item["name"]))
    presses = sum(item["count"] for item in pressed)
    for item in pressed:
        item["share"] = share(item["count"], presses)
    return {
        "days": MONEY_DAYS, "visits": visits, "clicks": total["clicks"], "sales": total["sales"],
        "commission": total["approved"], "pending": total["pending"], "has_sales": bool(total["sales"]),
        "tracked_from": timezone.localtime(tracked).date() if tracked else None, "tracked_visits": tracked_visits,
        "clicked_visits": clicked_visits, "ctr": rate(clicked_visits, tracked_visits) if tracked else None,
        "per_100": rate(total["approved"], total["clicks"]), "conversion": rate(total["sales"], total["clicks"]),
        "per_1000": rate(total["approved"], visits, 1000),
        "offers": total["offers"], "earning_offers": total["earning"], "coverage": rate(total["earning"], total["offers"]),
        "games": games, "shops": shops[:TOP_SHOPS], "more_shops": max(0, len(shops) - TOP_SHOPS),
        "pressed": pressed, "best_game": max((game for game in games if game["per_100"]), default=None,
                                            key=lambda game: game["per_100"]),
    }


def checks_section(now, store):
    """How many rows wait in each Things to check section, possible duplicates by certainty."""
    waiting = checks.waiting_counts(now)
    duplicates = checks.duplicate_counts(now)
    rows = [
        ("doubtful", "dashboard.checks.doubtful", waiting["doubtful"]),
        ("wrong", "dashboard.checks.wrong", waiting["wrong"]),
        ("duplicates", "dashboard.checks.duplicates", duplicates["pairs"]),
        ("found", "dashboard.checks.found", waiting["found"]),
        ("releases", "dashboard.checks.releases", waiting["releases"]),
        ("disagreements", "dashboard.checks.disagreements", waiting["disagreements"]),
        ("unknown_delivery", "dashboard.checks.unknown_delivery", waiting["unknown_delivery"]),
        ("stale_sources", "dashboard.checks.stale_sources", waiting["stale_sources"]),
    ]
    sections = [{"key": key, "label": say(store, label), "count": count} for key, label, count in rows]
    return {
        "sections": sections,
        "total": sum(row["count"] for row in sections),
        "lists": sum(1 for row in sections if row["count"]),
        # "Strong name match: same name, numbers and language" is shown as "Strong name match".
        "levels": [{"key": level, "label": label.split(":")[0], "count": n} for level, label, n in duplicates["levels"]],
        "duplicates_at": duplicates["counted_at"],
        "excluded": waiting["excluded"],
    }


def prices_section(now, store):
    """Of the products with a current price, how many show the Price check, and what it rests on: Cardmarket's
    price, our own daily record, or both (Product.price_band, kept each hour), and how many have an RRP (the
    owner's or UK shops'), for the whole site and each game, and Claude's matching of our products to Cardmarket's
    (matching): for each game Cardmarket lists, how many products Claude has looked at and matched, how many
    Cardmarket products were read and when their prices last were, so a game stuck at nought says why. Seven
    queries."""
    from catalogue.fair_price import BOTH, MARKET, RECORD

    on_sale = Exists(Listing.objects.buyable().filter(product=OuterRef("pk")))
    rows = (
        Product.objects.active().annotate(on_sale=on_sale).order_by().values("game__name", "game__slug")
        .annotate(
            products=Count("pk"),
            priced=Count("pk", filter=Q(on_sale=True)),
            checked=Count("pk", filter=Q(price_band__isnull=False)),
            market=Count("pk", filter=Q(price_basis__in=(MARKET, BOTH))),
            record=Count("pk", filter=Q(price_basis__in=(RECORD, BOTH))),
            rrp=Count("pk", filter=Q(on_sale=True) & (Q(rrp__isnull=False) | Q(shop_rrp__isnull=False))),
            looked=Count("cardmarket_match"),
            matched=Count("cardmarket_match", filter=Q(cardmarket_match__status__in=CardmarketMatch.USED)),
        )
    )
    rows = list(rows)
    listed = dict(CardmarketProduct.objects.order_by().values_list("game__slug").annotate(n=Count("pk")))
    priced_on = dict(CardmarketPrice.objects.order_by().values_list("product__game__slug").annotate(day=Max("date")))
    games = [{"name": row["game__name"], "covered": row["game__slug"] in cardmarket.GAMES,
              "listed": listed.get(row["game__slug"], 0), "priced_on": priced_on.get(row["game__slug"]),
              **{key: row[key] for key in ("products", "priced", "checked", "market", "record", "rrp", "looked", "matched")}}
             for row in rows if row["priced"]]
    for game in games:
        game["share"] = rate(game["checked"], game["priced"])
    total = {key: sum(game[key] for game in games) for key in ("priced", "checked", "market", "record", "rrp")}
    return {
        **total,
        "share": rate(total["checked"], total["priced"]),
        "market_share": rate(total["market"], total["priced"]),
        "record_share": rate(total["record"], total["priced"]),
        "rrp_share": rate(total["rrp"], total["priced"]),
        "games": sorted(games, key=lambda g: (-g["priced"], g["name"])),
        "matching": matching(now, sum(row["products"] for row in rows if row["game__slug"] in cardmarket.GAMES)),
    }


def matching(now, products):
    """Claude matching our products to Cardmarket's (catalogue/cardmarket_match.py): of the ``products`` in the
    games Cardmarket covers, how many it has looked at and what came of them, this month's spend and its last
    ask, how many days of Cardmarket prices we keep, and whether Claude is switched on to carry on. Four
    queries."""
    statuses = dict(CardmarketMatch.objects.order_by().values("status").annotate(n=Count("pk"))
                    .values_list("status", "n"))
    status = CardmarketMatch.Status
    asks = ClaudeAsk.objects.filter(kind=ClaudeAsk.Kind.MARKET).aggregate(
        cost=Sum("cost_micros", filter=Q(asked_at__gte=judge.month_start(now))),
        month=Count("pk", filter=Q(asked_at__gte=judge.month_start(now))), last=Max("asked_at"),
    )
    history = CardmarketPrice.objects.aggregate(since=Min("date"), days=Count("date", distinct=True))
    asked = sum(statuses.values())
    state = ClaudeJudge.current()
    return {
        "products": products, "asked": asked, "left": max(0, products - asked), "share": rate(asked, products),
        "matched": statuses.get(status.MATCHED, 0) + statuses.get(status.CONFIRMED, 0),
        "waiting": statuses.get(status.CHECK, 0),
        "none": statuses.get(status.NONE, 0) + statuses.get(status.REJECTED, 0),
        "asks_month": asks["month"], "spent": judge.dollars(asks["cost"] or 0),
        "last": insights.clock(asks["last"], now) if asks["last"] else "",
        "history_days": history["days"], "history_since": history["since"],
        "claude_on": state.enabled,
        "last_run": insights.clock(state.market_run_at, now) if state.market_run_at else "", "last_note": state.market_run_note,
    }


def shops_section(now, store):
    """Whether each shop is read on time: read in the last hour, up to date, paused, or late or failing (the
    shops to look at, failing first), the background reader and the last read to finish."""
    state = WorkerState.current()
    everything_paused = crawl.all_paused(state)
    counts = {"fresh": 0, "ok": 0, "paused": 0, "late": 0}
    problems = []
    rows = crawl.shops(now, state)
    for row in rows:
        retailer = row["retailer"]
        ok_at = retailer.last_ok_at
        failing = row["problem"] or retailer.error_streak > 0
        late = ok_at is None or ok_at < now - insights.stale_after(retailer)
        # Amazon waiting to share its prices with the account is paused by Amazon, not late or failing.
        if everything_paused or retailer.reading_paused or row["light"] in (crawl.WAITING, crawl.CLOSED):
            counts["paused"] += 1
        elif failing or late:
            counts["late"] += 1
            problems.append({
                "name": retailer.name, "pk": retailer.pk, "failing": failing,
                "error": retailer.last_error[:160] if failing else "",
                "last_ok": insights.clock(ok_at, now) if ok_at else "",
            })
        elif now - ok_at <= READ_LATELY:
            counts["fresh"] += 1
        else:
            counts["ok"] += 1
    problems.sort(key=lambda row: (not row["failing"], row["name"].lower()))
    total = len(rows)
    segments = [{"key": key, "label": say(store, f"dashboard.shops.{key}"), "count": counts[key],
                 "share": round(100 * counts[key] / total, 3) if total else 0}
                for key in ("fresh", "ok", "paused", "late")]
    worker = crawl.worker_status(state, now)
    last = crawl.last_finished()
    # Shops whose prices lack a delivery charge, set on one page (web/delivery.py; the owner, 9 Nov 2026: "an easy
    # way on dashboard to see how many shops don't have delivery and an easy way to update them at once").
    no_delivery = checks.unknown_delivery_shops()
    return {
        "no_delivery": len(no_delivery), "no_delivery_prices": sum(shop.unknown for shop in no_delivery),
        "total": total, "fresh": counts["fresh"], "segments": segments, "problems": problems[:FAILING_SHOWN],
        "more_problems": max(0, len(problems) - FAILING_SHOWN), "all_paused": everything_paused, "worker": worker,
        "stopped_at": insights.clock(state.heartbeat_at, now) if worker["known"] and not worker["alive"] else "",
        "last_finished": insights.clock(last, now) if last else "",
    }


def customers_section(now, store):
    """Confirmed alerts waiting, alert emails sent this week, the refer a friend offer and the inbox."""
    from web.templatetags.ripraptor import refer_waiting

    first = timezone.localtime(now).date() - timedelta(days=WEEK_DAYS - 1)
    sent = (DailyPageView.objects.filter(kind=DailyPageView.Kind.ALERTS, key__in=SENT_KEYS, date__gte=first)
            .aggregate(n=Sum("hits"))["n"] or 0)
    offer = ReferralSettings.current()
    waiting = refer_waiting() or {"to_post": 0, "check": 0, "review": 0, "any": 0}
    if not offer.is_on:
        offer_line = "dashboard.customers.refer_off"
    elif referrals.taking_part(offer):
        offer_line = "dashboard.customers.refer_open"
    else:
        offer_line = "dashboard.customers.refer_closed"
    return {
        "drops": DropAlert.objects.filter(confirmed_at__isnull=False).count(),
        "searches": SearchAlert.objects.filter(confirmed_at__isnull=False).count(),
        "stock": StockAlert.objects.filter(confirmed_at__isnull=False).count(),
        "sent": sent,
        "unread": unread_count(),
        "shops": open_count(),
        "refer": {"on": offer.is_on, "line": say(store, offer_line), "keyrings": offer.keyrings_left,
                  "to_post": waiting["to_post"], "check": waiting["check"], "review": waiting["review"]},
    }


def week_start(now):
    """The first day of the last WEEK_DAYS days, today among them."""
    return timezone.localtime(now).date() - timedelta(days=WEEK_DAYS - 1)


def products_section(now, store):
    """The products people want this week (the owner, 31 Oct 2026: "the most clicked on products"): the TOP_ROWS
    people clicked through to a shop for most, each with its page views, and the TOP_ROWS whose pages were opened
    most, each with its clicks. Clicks are people's (clicks.py), views are DailyPageView rows for product pages,
    counted as Insights counts them. Five queries."""
    first = week_start(now)
    clicks = OutboundClick.objects.people().filter(created_at__gte=traffic.start_of(first), created_at__lte=now).order_by()
    views = DailyPageView.objects.filter(kind=DailyPageView.Kind.PRODUCT, date__gte=first).order_by()
    clicked = list(clicks.values_list("product__slug", "product__name").annotate(n=Count("id"))
                   .order_by("-n", "product__name")[:TOP_ROWS])
    viewed = list(views.values_list("key").annotate(n=Sum("hits")).order_by("-n", "key")[:TOP_ROWS])
    viewed_slugs = [slug for slug, _n in viewed]
    names = dict(Product.objects.filter(slug__in=viewed_slugs).values_list("slug", "name"))
    views_of = dict(views.filter(key__in=[slug for slug, _name, _n in clicked]).values_list("key").annotate(n=Sum("hits")))
    clicks_of = dict(clicks.filter(product__slug__in=viewed_slugs).values_list("product__slug").annotate(n=Count("id")))

    def row(slug, name, clicks_n, views_n):
        return {"name": name, "url": reverse("web:product_old", args=[slug]), "clicks": clicks_n, "views": views_n}

    return {
        "clicked": [row(slug, name, n, views_of.get(slug, 0)) for slug, name, n in clicked],
        # A page counted for a product since removed has no name, and is left out.
        "viewed": [row(slug, names[slug], clicks_of.get(slug, 0), n) for slug, n in viewed if slug in names],
    }


def searched_section(now, store):
    """What people searched for most this week (the owner, 31 Oct 2026: "the hottest searched products"), the
    TOP_ROWS made most, each with the most products it found and how often it was made the week before, so a
    search on the rise shows. Scanners' probes are left out (insights.people_searches). Two queries."""
    first = week_start(now)
    searches = insights.people_searches(DailySearch.objects.all())
    rows = list(searches.filter(date__gte=first).values("query").annotate(hits=Sum("hits"), found=Max("results"))
                .order_by("-hits", "query")[:TOP_ROWS])
    before = dict(searches.filter(date__gte=first - timedelta(days=WEEK_DAYS), date__lt=first,
                                  query__in=[row["query"] for row in rows])
                  .values_list("query").annotate(n=Sum("hits")).values_list("query", "n"))
    return {"searches": [{"query": row["query"], "hits": row["hits"], "results": row["found"],
                          "before": before.get(row["query"], 0)} for row in rows]}


def gaps_section(now, store):
    """The searches this week that found nothing (the owner, 31 Oct 2026: "searches that didn't return
    results"), most made first, then those that found FEW_RESULTS products or fewer: what to add. A search counts
    as finding nothing when it found nothing every time it was made this week. Two queries."""
    first = week_start(now)
    rows = (insights.people_searches(DailySearch.objects.filter(date__gte=first)).values("query")
            .annotate(hits=Sum("hits"), most=Max("results")).order_by("-hits", "query"))

    def listed(found, limit):
        return [{"query": row["query"], "hits": row["hits"], "results": row["most"]} for row in found[:limit]]

    return {"nothing": listed(rows.filter(most=0), TOP_ROWS),
            "few": listed(rows.filter(most__gt=0, most__lte=FEW_RESULTS), TOP_GAPS)}


SHOP_GAMES_DAYS = 30
SHOP_GAMES_SHOWN = 12
# Games named for a shop's most or least clicked, when several share the count; the rest are counted.
TIED_NAMES = 3


def shop_games_section(now, store):
    """For each shop people clicked through to in the last SHOP_GAMES_DAYS days, the game they clicked through to
    it for most and least (the owner, 31 Oct 2026: "by shop what game do people buy the most and least"). A game
    the shop has live listings for that nobody clicked is its least, at nought, so a shop's weak game shows even
    when it had no clicks. Clicks are people's (clicks.py). Two queries."""
    today = timezone.localtime(now).date()
    first = today - timedelta(days=SHOP_GAMES_DAYS - 1)
    shops = {}
    for pk, shop_name, game, game_name, n in (
        OutboundClick.objects.people().filter(created_at__gte=traffic.start_of(first), created_at__lte=now).order_by()
        .values_list("retailer_id", "retailer__name", "product__game_id", "product__game__name").annotate(n=Count("id"))
    ):
        shop = shops.setdefault(pk, {"name": shop_name, "clicks": 0, "games": {}})
        shop["clicks"] += n
        shop["games"][game] = {"name": game_name, "clicks": n}
    if shops:
        for pk, game, game_name in (
            Listing.objects.live().filter(retailer_id__in=list(shops), product__is_active=True, product__game__is_active=True)
            .order_by().values_list("retailer_id", "product__game_id", "product__game__name").distinct()
        ):
            shops[pk]["games"].setdefault(game, {"name": game_name, "clicks": 0})

    def named(games):
        names = sorted(game["name"] for game in games)
        shown = ", ".join(names[:TIED_NAMES])
        if len(names) > TIED_NAMES:
            shown = say(store, "dashboard.shop_games.and_more", names=shown, count=len(names) - TIED_NAMES)
        return {"names": shown, "clicks": games[0]["clicks"]}

    rows = []
    for pk, shop in shops.items():
        games = sorted(shop["games"].values(), key=lambda game: (-game["clicks"], game["name"]))
        top, bottom = games[0]["clicks"], games[-1]["clicks"]
        most = [game for game in games if game["clicks"] == top]
        least = [game for game in games if game["clicks"] == bottom] if bottom < top else []
        rows.append({"name": shop["name"], "url": reverse("admin:catalogue_retailer_change", args=[pk]),
                     "clicks": shop["clicks"], "games": len(games), "most": named(most),
                     "least": named(least) if least else None})
    rows.sort(key=lambda row: (-row["clicks"], row["name"].lower()))
    return {"days": SHOP_GAMES_DAYS, "shops": rows[:SHOP_GAMES_SHOWN], "more": rows[SHOP_GAMES_SHOWN:]}


def claude_section(now, store):
    """What Claude costs this month against its limit, what it settled this month and today, its last run."""
    state = ClaudeJudge.current()
    spent = judge.spent_this_month(now)
    limit = judge.monthly_limit_micros(state)
    kind = judge.status_kind(state, now, bool(judge.key()), spent, limit)
    since = judge.month_start(now)
    day_ago = now - timedelta(hours=24)
    acts = judge.claudes_acts().filter(created_at__gte=min(since, day_ago)).aggregate(
        month=Count("pk", filter=Q(created_at__gte=since)), day=Count("pk", filter=Q(created_at__gte=day_ago)),
    )
    reason = judge.problem_text(state.problem) if kind == "stopped" else ""
    return {
        "kind": kind, "status": say(store, f"dashboard.claude.{kind}", reason=reason),
        "spent": judge.dollars(spent), "limit": judge.dollars(limit),
        "share": min(100, round(100 * spent / limit, 1)) if limit else 0, "at_limit": kind == "limit" or bool(limit and spent >= limit),
        "settled_month": acts["month"], "settled_day": acts["day"],
        "last_run": insights.clock(state.last_run_at, now) if state.last_run_at else "",
        "last_note": state.last_run_note,
    }


def guides_section(now, store):
    """How the guides are doing (marketing's measures): visits to each guide in the last week, taps from a guide
    or the Fair Price Checker to a product page, checker uses by verdict, visits on a later day by browsers that
    read a guide before (the guide reader cookie, catalogue.insights.GUIDE_COOKIE), and Yes and No in the last 30
    days. None before a guide is published, read from the cached flag (guides.state) so it costs nothing until
    then. Six queries."""
    from guides import state
    from guides.models import Guide, PriceCheck, Vote

    if not state.current()["live"]:
        return None
    guides = list(Guide.objects.filter(is_published=True).values_list("pk", "slug", "title", "next_review"))
    if not guides:
        return None
    today = timezone.localtime(now).date()
    first, month = today - timedelta(days=WEEK_DAYS - 1), today - timedelta(days=29)
    views = dict(DailyPageView.objects.filter(kind=DailyPageView.Kind.GUIDE, date__gte=first).order_by()
                 .values_list("key").annotate(n=Sum("hits")))
    taps = (DailyPageView.objects.filter(kind=DailyPageView.Kind.TAPS, date__gte=first)
            .filter(Q(key__startswith="guide_card:") | Q(key__startswith="checker:")).aggregate(n=Sum("hits"))["n"] or 0)
    back = DailyVisitor.objects.filter(date__gte=first, guide_reader=True).count()
    verdicts = dict(PriceCheck.objects.filter(date__gte=first).order_by().values_list("verdict").annotate(n=Sum("hits")))
    votes = {}
    for guide_id, useful, n in (Vote.objects.filter(date__gte=month).order_by().values_list("guide", "useful")
                                .annotate(n=Sum("hits"))):
        votes.setdefault(guide_id, {True: 0, False: 0})[useful] = n
    rows = [{"title": title, "url": reverse("web:guide", args=[slug]), "views": views.get(slug, 0),
             "yes": votes.get(pk, {}).get(True, 0), "no": votes.get(pk, {}).get(False, 0),
             "due": bool(due and due < today)} for pk, slug, title, due in guides]
    rows.sort(key=lambda row: (-row["views"], row["title"]))
    order = ["scalper", "high", "above", "fair", "good", "lowest", "unknown"]
    mix = [{"key": key, "label": say(store, f"dashboard.guides.verdict.{key}"), "count": verdicts[key]}
           for key in order if verdicts.get(key)]
    return {
        "views": sum(row["views"] for row in rows), "taps": taps, "back": back, "checks": sum(verdicts.values()), "mix": mix,
        "yes": sum(row["yes"] for row in rows), "no": sum(row["no"] for row in rows), "rows": rows,
        "due": sum(1 for row in rows if row["due"]),
        "admin": reverse("admin:guides_guide_changelist"),
        "checks_admin": reverse("admin:guides_pricecheck_changelist"),
    }


SECTIONS = [
    ("money", money_section),
    ("traffic", traffic_section),
    ("products", products_section),
    ("searched", searched_section),
    ("shop_games", shop_games_section),
    ("checks", checks_section),
    ("prices", prices_section),
    ("shops", shops_section),
    ("customers", customers_section),
    ("gaps", gaps_section),
    ("claude", claude_section),
    ("guides", guides_section),
]


# The dashboard's cards, in the order they open in until a login arranges its own (the owner, 31 Oct 2026: "I want
# it to be customisable so I can order the sections"): (name, the context it shows, its title, whether it spans
# both columns on a wide screen). The name is the card's id, its template's name (web/includes/dash/) and what
# DashboardLayout keeps. A card whose context is None (the guides, before one is published) is left out.
CARDS = [
    ("now", "now_on", "dashboard.now.title", False),
    ("money", "money", "dashboard.money.title", True),
    ("visitors", "traffic", "dashboard.visitors.title", False),
    ("clicks", "traffic", "dashboard.clicks.title", False),
    ("products", "products", "dashboard.products.title", False),
    ("searched", "searched", "dashboard.searched.title", False),
    ("searches", "gaps", "dashboard.gaps.title", False),
    ("shop_games", "shop_games", "dashboard.shop_games.title", False),
    ("checks", "checks", "dashboard.checks.title", False),
    ("prices", "prices", "dashboard.prices.title", False),
    ("shops", "shops", "dashboard.shops.title", False),
    ("customers", "customers", "dashboard.customers.title", False),
    ("guides", "guides", "dashboard.guides.title", False),
    ("claude", "claude", "dashboard.claude.title", True),
]
CARD_NAMES = [name for name, *_rest in CARDS]
# The card that arranges the others: always last, and it can be hidden like any other.
ARRANGE = "arrange"


def arranged(saved):
    """Every card's name once, in the ``saved`` order, names it does not know passed over. A card it does not hold
    (one added since it was saved) goes in after the card it follows in CARDS, so a new card opens where it was
    meant to be rather than at the foot."""
    order = [name for name in dict.fromkeys(saved or []) if name in CARD_NAMES]
    for index, name in enumerate(CARD_NAMES):
        if name not in order:
            before = next((earlier for earlier in reversed(CARD_NAMES[:index]) if earlier in order), None)
            order.insert(order.index(before) + 1 if before else 0, name)
    return order


def moved(order, name, step, shown=None):
    """``order`` with ``name`` moved above the card shown before it (``step`` -1) or below the one after it (1).
    Cards not ``shown`` (the guides, before one is published) are passed over, so every press moves the card."""
    order = list(order)
    seen = [card for card in order if shown is None or card in shown or card == name]
    if name not in seen or not 0 <= seen.index(name) + step < len(seen):
        return order
    target = seen[seen.index(name) + step]
    order.remove(name)
    order.insert(order.index(target) + (1 if step > 0 else 0), name)
    return order


def placed(cards):
    """Two columns on a wide screen: a card left alone at the end of a row before a card that spans both is
    widened to the row's end too, so the grid has no hole whatever the order."""
    column = 0
    for index, card in enumerate(cards):
        if card["wide"]:
            if column == 1:
                cards[index - 1]["wide"] = True
            column = 0
        else:
            column = 1 - column
    return cards


def layout_of(user):
    """(order, hidden) for ``user``'s dashboard: the cards' names in their order and the set hidden. One query."""
    saved = DashboardLayout.objects.filter(user=user).values_list("order", "hidden").first()
    order, hidden = saved or ([], [])
    return arranged(order), {name for name in hidden or [] if name in CARD_NAMES or name == ARRANGE}


def cards_for(order, hidden, context, store):
    titles = {"money": {"days": MONEY_DAYS}, "shop_games": {"days": SHOP_GAMES_DAYS}}
    by_name = {name: (data, title, wide) for name, data, title, wide in CARDS}
    cards = []
    for name in order:
        data, title, wide = by_name[name]
        if context.get(data) is None:
            continue
        cards.append({"key": name, "title": say(store, title, **titles.get(name, {})), "wide": wide, "own_wide": wide,
                      "hidden": name in hidden, "template": f"web/includes/dash/{name}.html"})
    return placed(cards)


def section(name, build, now, store, fresh=False, may_build=True):
    """{"built_at", "data"} for one section: the shared cache's copy, built here only when missing, or, while
    ``may_build``, when ``fresh`` or older than SECTION_STALE (the background reader keeps it under a minute old while
    the dashboard is in use). One that cannot be built now (a busy database) keeps the copy there is."""
    key = SECTION_KEY.format(name=name)
    kept = cache.get(key)
    if kept is not None and (not may_build or not (
            fresh or (now - kept["built_at"]).total_seconds() >= SECTION_STALE)):
        return kept
    try:
        found = {"built_at": now, "data": build(now, store)}
    except OperationalError:
        if kept is None:
            raise
        logger.warning("The dashboard's %s could not be built: the last copy is shown", name)
        return kept
    cache.set(key, found, SECTION_KEEP)
    return found


def warm(now=None, store=None, force=False, progress=None):
    """Build again every section older than SECTION_SECONDS while someone has had the dashboard open in the last
    WATCHED_SECONDS (or ``force``), and older than SECTION_IDLE_SECONDS while nobody has, so the first open after a
    while (or after an update emptied the cache) finds a recent copy too. The background reader runs it on its
    turn, and is told between parts that it moves on (``progress``). Returns the names built."""
    now = now or timezone.now()
    age = SECTION_SECONDS if force or cache.get(WATCHED_KEY) else SECTION_IDLE_SECONDS
    built = []
    for name, build in SECTIONS:
        key = SECTION_KEY.format(name=name)
        found = cache.get(key)
        if found is None or (now - found["built_at"]).total_seconds() >= age:
            if store is None:
                store = copy.load_all()
            cache.set(key, {"built_at": now, "data": build(now, store)}, SECTION_KEEP)
            built.append(name)
            if progress is not None:
                progress()
    return built


def admin_links():
    """The admin pages each section opens, so the template and the tests share one list."""
    changelist = "admin:catalogue_{}_changelist".format
    return {
        "insights": reverse("insights") + "?days=7",
        "insights_clicks": reverse("insights") + "?days=7#clicks",
        "insights_searches": reverse("insights") + "?days=7#searches",
        "clicks": reverse(changelist("outboundclick")) + "?suspect__exact=0",
        "checks": reverse("checks"),
        "claude_report": reverse("claude_report"),
        "delivery": reverse("shop_delivery"),
        "crawl": reverse("crawl"),
        "runs": reverse(changelist("importrun")),
        "drops": reverse(changelist("dropalert")) + "?confirmed_at__isnull=False",
        "searches": reverse(changelist("searchalert")) + "?confirmed_at__isnull=False",
        "stock": reverse(changelist("stockalert")) + "?confirmed_at__isnull=False",
        "refer": reverse(changelist("referralsettings")),
        "to_post": reverse(changelist("keyringclaim")) + "?state=to_post",
        "review": reverse(changelist("referral")) + "?status__exact=review",
        "unread": reverse("admin:inbox_conversation_changelist") + "?unread__exact=1",
        "shops": reverse("admin:inbox_shopenquiry_changelist") + "?handled=no",
        "claude": reverse(changelist("claudeask")),
        "sales": reverse(changelist("affiliatesale")),
        "sales_import": reverse("admin:catalogue_affiliatesale_import"),
        "matches": reverse(changelist("cardmarketmatch")) + "?status__exact=check",
        "admin": reverse("admin:index"),
    }


@staff_member_required
@not_for_editors
@require_GET
def dashboard(request):
    """The owner's dashboard. Staff only, never indexed or cached by a browser or proxy, no third-party script."""
    now = timezone.now()
    store = copy.for_request(request)
    fresh = request.GET.get("fresh") == "1"
    # The background reader keeps the parts fresh from now on, for the next half hour (warm).
    cache.set(WATCHED_KEY, True, WATCHED_SECONDS)
    began, found = time.monotonic(), {}
    for name, build in SECTIONS:
        found[name] = section(name, build, now, store, fresh, may_build=time.monotonic() - began < BUILD_SECONDS)
    data = {name: entry["data"] for name, entry in found.items()}
    order, hidden = layout_of(request.user)
    data["now_on"] = now_section(now, store)
    cards = cards_for(order, hidden, data, store)
    context = {
        **data,
        "cards": cards,
        "card_keys": ",".join(card["key"] for card in cards),
        "arrange_hidden": ARRANGE in hidden,
        "updated": timezone.localtime(min(entry["built_at"] for entry in found.values())),
        "links": admin_links(),
        "few_results": FEW_RESULTS,
        "meta_title": say(store, "dashboard.title"),
        "noindex": True,
        "robots": "noindex, nofollow",
    }
    response = render(request, "web/dashboard.html", context)
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


# What the layout form may ask: move a card up or down, hide or show it, hide or show every card, or go back to the
# usual order. The page's script sends the whole order at once instead of a move, and hides and shows as it goes.
MOVES = {"up": -1, "down": 1}


@staff_member_required
@not_for_editors
@require_POST
def dashboard_layout(request):
    """Keep how this login arranges its dashboard: the order of its cards and the ones hidden. Without the page's
    script each button posts here and comes back to the card it moved or hid; with it, the page changes at once
    and posts here in the background (204, nothing to read)."""
    order, hidden = layout_of(request.user)
    back = ""
    how, _, name = request.POST.get("move", "").partition(":")
    if how in MOVES and name in order:
        shown = set(request.POST.get("shown", "").split(",")) & set(CARD_NAMES) or None
        order, back = moved(order, name, MOVES[how], shown), "arrange"
    if "order" in request.POST:
        order = arranged(request.POST["order"].split(","))
    how, _, name = request.POST.get("fold", "").partition(":")
    if how in ("hide", "show") and (name in order or name == ARRANGE):
        (hidden.add if how == "hide" else hidden.discard)(name)
        back = name
    every = request.POST.get("every")
    if every == "hide":
        hidden.update(order)
        back = "arrange"
    elif every == "show":
        hidden.clear()
        back = "arrange"
    if request.POST.get("reset") == "order":
        order, back = list(CARD_NAMES), "arrange"
    DashboardLayout.objects.update_or_create(user=request.user, defaults={
        "order": order, "hidden": sorted(hidden)})
    if request.headers.get("X-Dashboard") == "1":
        return HttpResponse(status=204)
    return redirect(reverse("web:dashboard") + (f"#{back}" if back else ""))
