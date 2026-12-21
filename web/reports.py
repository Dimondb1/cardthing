"""
Reports: /reports/, the UK Sealed Fair-Price Index at /reports/sealed-fair-price-index/, each month's report at
/reports/sealed-fair-price-index/<YYYY-MM>/ and its figures as CSV at .../<YYYY-MM>/data.csv (catalogue/price_index.py).
The owner's growth brief, 14 Dec 2026: "a permanent reports section ... one archived page per month ... so old reports
keep their links and Google sees a growing series", with a CSV, a methodology and a "Cite this report" box.

A published month reads its kept figures (FairPriceReport.facts): a few queries, no working out. Its products' links
are looked up when it is shown, so a renamed or merged product's link still leads to its page. A month that is not
over is public as "so far" (price_index.publish_so_far), named and dated as such, with its date in the citation.
Before the first report is published the pages are not found, except by staff, who see the month so far as a draft:
never indexed, never kept in the page cache (these views do not use it, so a staff draft can never be served to a
visitor).
"""

import csv
from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.formats import date_format
from django.views.decorators.http import require_GET, require_safe

from catalogue import price_index
from catalogue.models import FairPriceReport, Product

from . import hubs
from .views import breadcrumbs_json, ld_json, text


def staff(request):
    user = getattr(request, "user", None)
    return bool(user is not None and user.is_authenticated and user.is_staff)


def month_name(month):
    return date_format(month, "F Y")


def long_date(day):
    return date_format(day, "j F Y")


def figure(value):
    """A percentage as the pages show it: "104.5", or "104" for a whole number."""
    if value is None:
        return None
    found = Decimal(value)
    return f"{found:.0f}" if found == found.to_integral() else f"{found:.1f}"


def days_words(request, days):
    """A number of days in words: "1 day", "2.5 days", or "" for none."""
    if days is None:
        return ""
    shown = figure(days)
    return text(request, "reports.days.one" if shown == "1" else "reports.days.other", count=shown)


def change_words(request, change, before_month):
    """The change in percentage points in plain words, against the month before."""
    if change is None or before_month is None:
        return ""
    found = Decimal(change)
    name = month_name(before_month)
    if found > 0:
        return text(request, "reports.change.up", points=figure(found), month=name)
    if found < 0:
        return text(request, "reports.change.down", points=figure(-found), month=name)
    return text(request, "reports.change.same", month=name)


def sample_days(request, facts, start):
    """"2 days", when the month's records began after its first day, else "": the days its figures rest on."""
    if not facts.get("from") or not facts.get("to"):
        return ""
    first, last = (datetime.fromisoformat(facts[name]).date() for name in ("from", "to"))
    if first <= start:
        return ""
    return days_words(request, facts.get("days") or (last - first).days + 1)


def so_far(facts):
    """Whether the figures are a month's so far: worked out before it was over."""
    return not facts.get("complete", True)


def report_name(request, facts):
    """A month's name as its report goes by: "December 2026", or "December 2026 so far" while it runs."""
    name = month_name(datetime.fromisoformat(facts["month"]).date())
    return text(request, "reports.month.so_far_name", month=name) if so_far(facts) else name


def summary(request, facts):
    """The month's headline in one sentence: the page's description and the index page's line for it."""
    top = facts.get("headline", {})
    if top.get("index") is None:
        return text(request, "reports.month.summary_none", month=report_name(request, facts))
    return text(request, "reports.month.summary", month=report_name(request, facts), index=figure(top["index"]),
                fair=figure(top["fair"]))


def back_for(request, facts):
    """The back series as a page shows it: ({"months": [{"name", "index", "priced"}], "started", "line"}), or None
    when the record has no month."""
    back = facts.get("back") or {}
    months = back.get("months") or []
    if not months:
        return None
    shown = [{"name": month_name(datetime.fromisoformat(month["month"]).date()), "index": figure(month["index"]),
              "priced": month["priced"]} for month in months]
    this = f"{facts['month'][:7]}"
    now = next((item for month, item in zip(months, shown) if month["month"][:7] == this), None)
    before = None
    if now is not None:
        at = shown.index(now)
        before = shown[at - 1] if at > 0 else None
    if now is None:
        line = ""
    elif before is None:
        line = text(request, "reports.back.line_first", index=now["index"], month=now["name"])
    else:
        line = text(request, "reports.back.line", index=now["index"], month=now["name"], before=before["index"],
                    before_month=before["name"])
    started = back.get("started")
    return {"months": list(reversed(shown)), "line": line,
            "started": long_date(datetime.fromisoformat(started).date()) if started else ""}


def published():
    return list(FairPriceReport.objects.order_by("-month").only("month", "published_at", "facts"))


def series_crumbs(request):
    return [(text(request, "reports.title"), reverse("web:reports")),
            (text(request, "reports.index.title"), reverse("web:fair_price_index"))]


@require_safe
def reports(request):
    """Every series of reports: the Fair-Price Index, with its latest month. Not found before the first report."""
    found = published()
    if not found and not staff(request):
        raise Http404("No report published yet.")
    latest = found[0] if found else None
    heading = text(request, "reports.title")
    return render(request, "web/reports.html", {
        "heading": heading,
        "latest": latest, "latest_summary": summary(request, latest.facts) if latest else "",
        "latest_month": report_name(request, latest.facts) if latest else "",
        "meta_title": text(request, "reports.meta_title"),
        "meta_description": text(request, "reports.intro"),
        "canonical_url": request.build_absolute_uri(reverse("web:reports")),
        "structured_json": ld_json(breadcrumbs_json(request, [(heading, reverse("web:reports"))])),
    })


def basket_words(request):
    """When the basket was chosen and each change to it since, in words, for the index's page; None before there is one."""
    found = price_index.basket_changes()
    if found is None:
        return None
    return {"chosen": text(request, "reports.basket.chosen", count=found["first"], date=long_date(found["chosen"])),
            "changes": [text(request, f"reports.basket.{change['what']}", date=long_date(change["date"]),
                             product=change["name"]) + (f" {change['why']}" if change["why"] else "")
                        for change in found["changes"]]}


def method_words(request):
    """Each version of the sums in a line, newest first (price_index.METHODS)."""
    return [text(request, f"reports.method.{number}", date=long_date(day))
            for number, day in reversed(price_index.METHODS)]


def rrp_words(request, row):
    """Where a row's RRP comes from, in a few words, or "" for a report kept before it was noted."""
    kind = row.get("rrp_from")
    if not kind:
        return ""
    if kind == "shops":
        return text(request, "reports.rrp.shops", count=row.get("rrp_shops") or 0)
    if kind == "owner" and row.get("rrp_note"):
        return row["rrp_note"]
    return text(request, f"reports.rrp.{kind}", source=row.get("rrp_note") or "")


@require_safe
def fair_price_index(request):
    """The index: its latest month, every month in a table, and what it is. Not found before the first report."""
    found = published()
    if not found and not staff(request):
        raise Http404("No report published yet.")
    months = [{"report": report, "name": report_name(request, report.facts), "url": report.get_absolute_url(),
               "index": figure(report.facts.get("headline", {}).get("index")),
               "fair": figure(report.facts.get("headline", {}).get("fair")),
               "stock": figure(report.facts.get("headline", {}).get("stock"))} for report in found]
    latest = found[0] if found else None
    heading = text(request, "reports.index.title")
    back = back_for(request, latest.facts) if latest else None
    this = timezone.localdate().replace(day=1)
    draft = (reverse("web:fair_price_report", args=[f"{this:%Y-%m}"])
             if staff(request) and not any(report.month == this for report in found) else "")
    return render(request, "web/report_series.html", {
        "heading": heading, "months": months, "latest": latest, "back": back,
        "back_days": price_index.BACK_LEAST_DAYS, "basket": basket_words(request), "methods": method_words(request),
        "shops": latest.facts.get("shops", 0) if latest else price_index.shops_now(), "item_days": price_index.ITEM_LEAST_DAYS,
        "rule": {"least_shops": price_index.LEAST_SHOPS, "each_game": price_index.EACH_GAME,
                 "game_least": price_index.GAME_LEAST},
        "back_csv_url": (reverse("web:fair_price_record_csv", args=[f"{latest.month:%Y-%m}"]) if latest else ""),
        "index_csv_url": reverse("web:fair_price_index_csv") if found else "",
        "latest_summary": summary(request, latest.facts) if latest else "", "draft_url": draft,
        "meta_title": text(request, "reports.index.meta_title"),
        "meta_description": hubs.fit_description(summary(request, latest.facts) if latest
                                                 else text(request, "reports.index.intro")),
        "canonical_url": request.build_absolute_uri(reverse("web:fair_price_index")),
        "structured_json": ld_json(breadcrumbs_json(request, series_crumbs(request))),
    })


def facts_for(request, month_text):
    """(facts, report or None) for the month an address names: its published report, or for staff the month so far as
    a draft. Not found otherwise."""
    month = price_index.month_from(month_text)
    if month is None or month_text != f"{month:%Y-%m}":
        raise Http404("No such month.")
    report = FairPriceReport.objects.filter(month=month).first()
    if report is not None:
        return report.facts, report
    if staff(request) and month <= timezone.localdate():
        return price_index.gather(month), None
    raise Http404("No report for that month.")


def with_links(rows):
    """Each row with ``link``: its product's address now (a renamed or merged product's page), else as kept."""
    pks = {row["pk"] for row in rows if row.get("pk")}
    found = {product.pk: product.get_absolute_url()
             for product in Product.objects.filter(pk__in=pks, is_active=True).select_related("game")}
    return [{**row, "link": found.get(row.get("pk"), row.get("url", ""))} for row in rows]


@require_safe
def fair_price_report(request, month):
    """One month of the index, as published or so far (or, for staff, a month with no report yet as a draft)."""
    facts, report = facts_for(request, month)
    start = datetime.fromisoformat(facts["month"]).date()
    running = report is not None and so_far(facts)
    name = report_name(request, facts)
    top = facts.get("headline", {})
    rows = with_links(facts.get("rows", []))
    links = {row["pk"]: row["link"] for row in rows}

    def linked(items):
        return [{**item, "link": links.get(item["pk"], item.get("url", ""))} for item in items]

    months = list(FairPriceReport.objects.order_by("month").values_list("month", flat=True))
    older = max((m for m in months if m < start), default=None)
    newer = min((m for m in months if m > start), default=None)
    before = facts.get("before") or {}
    before_month = datetime.fromisoformat(before["month"]).date() if before.get("month") else None
    change = facts.get("change") or {}
    heading = text(request, "reports.month.title", month=name)
    said = summary(request, facts)
    page_path = reverse("web:fair_price_report", args=[f"{start:%Y-%m}"])
    page_url = request.build_absolute_uri(page_path)
    csv_url = request.build_absolute_uri(reverse("web:fair_price_csv", args=[f"{start:%Y-%m}"]))
    checked = timezone.localtime(datetime.fromisoformat(facts["checked"]))
    site = {"@type": "Organization", "name": settings.RIPRAPTOR_SITE_NAME, "url": request.build_absolute_uri("/")}
    published_at = report.published_at if report else checked
    end = price_index.month_end(start)
    to = datetime.fromisoformat(facts["to"]).date() if facts.get("to") else checked.date()
    structured = [
        {"@context": "https://schema.org", "@type": "Article", "headline": heading,
         "description": hubs.fit_description(said), "datePublished": published_at.isoformat(),
         "dateModified": (checked if running else published_at).isoformat(), "author": site, "publisher": site, "mainEntityOfPage": page_url},
        {"@context": "https://schema.org", "@type": "Dataset", "name": heading,
         "description": text(request, "reports.month.dataset", month=name),
         "url": page_url, "creator": site, "isAccessibleForFree": True,
         "temporalCoverage": f"{start.isoformat()}/{(to if running else end).isoformat()}",
         "spatialCoverage": "United Kingdom",
         "variableMeasured": [text(request, "reports.figures.index"), text(request, "reports.figures.fair"),
                              text(request, "reports.figures.stock")],
         "distribution": [{"@type": "DataDownload", "encodingFormat": "text/csv", "contentUrl": csv_url},
                          {"@type": "DataDownload", "encodingFormat": "text/csv", "contentUrl": request.build_absolute_uri(
                              reverse("web:fair_price_record_csv", args=[f"{start:%Y-%m}"]))}]},
        breadcrumbs_json(request, series_crumbs(request) + [(heading, page_path)]),
    ]
    stock_from = facts.get("stock_from")
    stock_began = datetime.fromisoformat(stock_from).date() if stock_from else None
    response = render(request, "web/report.html", {
        "heading": heading, "month": name, "summary": said, "draft": report is None, "so_far": running, "facts": facts,
        "top": {"index": figure(top.get("index")), "fair": figure(top.get("fair")), "stock": figure(top.get("stock")),
                "products": top.get("products", 0), "priced": top.get("priced", 0)},
        "change_index": change_words(request, change.get("index"), before_month),
        "change_fair": change_words(request, change.get("fair"), before_month),
        "change_stock": change_words(request, change.get("stock"), before_month),
        "before_month": month_name(before_month) if before_month else "",
        "games": [{**game, "index": figure(game["index"]), "fair": figure(game["fair"])}
                  for game in facts.get("games", [])],
        "rises": [{**move, "change": figure(move["change"])} for move in linked(facts.get("rises", []))],
        "falls": [{**move, "change": figure(Decimal(move["change"]).copy_abs())}
                  for move in linked(facts.get("falls", []))],
        "sold_out": facts.get("sold_out", {}), "restocks": facts.get("restocks", {}),
        "sold_days": days_words(request, (facts.get("sold_out") or {}).get("days_back")),
        "gone_days": days_words(request, (facts.get("restocks") or {}).get("days_gone")),
        "cheapest": [{**item, "of_rrp": figure(item.get("of_rrp"))} for item in linked(facts.get("cheapest", []))],
        "rows": [{**row, "of_rrp": figure(row.get("of_rrp")), "rrp_words": rrp_words(request, row)} for row in rows],
        # The same sum on prices before delivery, beside the index and never part of it (method version 2).
        "price_only": {"index": figure((facts.get("price_only") or {}).get("index")),
                       "priced": (facts.get("price_only") or {}).get("priced"),
                       "from": long_date(datetime.fromisoformat(facts["price_only"]["from"]).date())
                               if (facts.get("price_only") or {}).get("from") else ""},
        "item_days": price_index.ITEM_LEAST_DAYS, "method": facts.get("method", 1),
        "rrps": facts.get("rrps") or {},
        "from_day": long_date(datetime.fromisoformat(facts["from"]).date()) if facts.get("from") else "",
        "to_day": long_date(datetime.fromisoformat(facts["to"]).date()) if facts.get("to") else "",
        "checked": checked, "shops": facts.get("shops", 0), "rule": facts.get("rule", {}),
        "late_start": bool(stock_began and stock_began > start),
        # The days the figures rest on, said at the top when they are not the whole month: a month whose records began
        # on its 14th read as "December so far" with shares of two days (a test of the site, 15 Dec 2026: "Label
        # sample days clearly"). A report kept before the days were counted is counted from its first and last day.
        "sample_days": sample_days(request, facts, start),
        "stock_began": long_date(stock_began) if stock_began else "",
        "publish_day": long_date(end + timedelta(days=1)),
        "csv_url": reverse("web:fair_price_csv", args=[f"{start:%Y-%m}"]),
        "back": back_for(request, facts), "back_days": price_index.BACK_LEAST_DAYS,
        "back_csv_url": reverse("web:fair_price_record_csv", args=[f"{start:%Y-%m}"]),
        "so_far_to": long_date(to),
        "cite": (text(request, "reports.cite.text_so_far", year=checked.year, month=name, to=long_date(to), url=page_url)
                 if running else text(request, "reports.cite.text", year=published_at.year, month=name, url=page_url)),
        # The same as a link to paste into a page: what earns the report its links (Ben's handover, 14 Dec 2026).
        "cite_link": format_html('<a href="{}">{}</a>', page_url, text(request, "reports.cite.link", month=name)),
        "index_csv_url": reverse("web:fair_price_index_csv") if report is not None else "",
        "older": {"name": month_name(older), "url": reverse("web:fair_price_report", args=[f"{older:%Y-%m}"])}
                 if older else None,
        "newer": {"name": month_name(newer), "url": reverse("web:fair_price_report", args=[f"{newer:%Y-%m}"])}
                 if newer else None,
        "meta_title": text(request, "reports.month.meta_title", month=name),
        "meta_description": hubs.fit_description(said),
        "canonical_url": page_url,
        "structured_json": ld_json(structured),
        "noindex": report is None,
    })
    if report is None:
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex"
    return response


@require_GET
def fair_price_csv(request, month):
    """The month's figures, one row a product (price_index.CSV_COLUMNS)."""
    facts, report = facts_for(request, month)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    running = so_far(facts) and facts.get("to")
    name = f'{facts["month"][:7]}-so-far-to-{facts["to"]}' if running else facts["month"][:7]
    response["Content-Disposition"] = f'attachment; filename="ripraptor-fair-price-index-{name}.csv"'
    if report is None:
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex"
    writer = csv.writer(response)
    writer.writerow(price_index.CSV_COLUMNS)
    site = request.build_absolute_uri("/").rstrip("/")
    for row in price_index.csv_rows(facts, site):
        writer.writerow(row)
    return response


@require_GET
def fair_price_index_csv(request):
    """The index itself, one row a published month (price_index.INDEX_COLUMNS): the figures a citation quotes, labelled
    apart from each month's products and the price record. Ben's handover, 14 Dec 2026: "Confirm the CSV holds the
    index figures themselves, not only the underlying price record"."""
    found = published()
    if not found:
        raise Http404("No report published yet.")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="ripraptor-fair-price-index-by-month.csv"'
    writer = csv.writer(response)
    writer.writerow(price_index.INDEX_COLUMNS)
    site = request.build_absolute_uri("/").rstrip("/")
    for row in price_index.index_rows(found, site):
        writer.writerow(row)
    return response


@require_GET
def fair_price_record_csv(request, month):
    """The back series behind a month's report: the price record, all sellers, one row a product a month
    (price_index.BACK_COLUMNS)."""
    facts, report = facts_for(request, month)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (f'attachment; filename="ripraptor-price-record-to-{facts["month"][:7]}.csv"')
    if report is None:
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex"
    writer = csv.writer(response)
    writer.writerow(price_index.BACK_COLUMNS)
    site = request.build_absolute_uri("/").rstrip("/")
    for row in price_index.back_rows(facts, site):
        writer.writerow(row)
    return response
