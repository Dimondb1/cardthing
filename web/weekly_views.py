"""The weekly wrap's pages (web/weekly.py): every wrap at /weekly/, and each week's at /weekly/<date>/."""

from datetime import date, datetime

from django.conf import settings
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.views.decorators.http import require_safe

from catalogue.models import WeeklyWrap

from . import hubs, weekly
from .pagecache import cached_page
from .views import breadcrumbs_json, ld_json, text


def long_date(day):
    return date_format(day, "j F Y")


def counted(request, key, count):
    """A section's count in words. A count that reached as far as a wrap counts (weekly.COUNT_UP_TO) is "over 1,000",
    never a round thousand that reads as made up (a test of the site, 15 Dec 2026: "1,000 products moved cap looks
    fake"); any other is written with its comma."""
    from .weekly import COUNT_UP_TO

    if not count:
        return text(request, f"{key}.none")
    shown = text(request, "weekly.count.over", count=f"{COUNT_UP_TO:,}") if count >= COUNT_UP_TO else f"{count:,}"
    return text(request, f"{key}.{'one' if count == 1 else 'other'}", count=shown)


def day_note(request, wrap):
    """What to say of a wrap not published on a Monday (the first, published the day the wraps began; one an update
    published late), or "": the page says every Monday, and a wrap dated a Tuesday looked like a mistake."""
    if wrap.published_on.weekday() == 0:
        return ""
    return text(request, "weekly.wrap.other_day", day=date_format(wrap.published_on, "l"))


def summary(request, wrap):
    """The wrap's figures in a sentence, for its page, its description and the list of wraps."""
    counts = wrap.facts.get("counts", {})
    return text(request, "weekly.wrap.summary", date=long_date(wrap.published_on),
                drops=counted(request, "weekly.count.drops", counts.get("drops", 0)),
                lows=counted(request, "weekly.count.lows", counts.get("lows", 0)),
                restocks=counted(request, "weekly.count.restocks", counts.get("restocks", 0)))


@require_safe
@cached_page
def weekly_index(request):
    """Every wrap, newest first: one query."""
    wraps = list(WeeklyWrap.objects.all())
    page_url = request.build_absolute_uri(reverse("web:weekly"))
    title = text(request, "weekly.title")
    return render(request, "web/weekly.html", {
        "items": [{"wrap": wrap, "date": long_date(wrap.published_on), "summary": summary(request, wrap),
                   "day_note": day_note(request, wrap)} for wrap in wraps],
        "meta_title": text(request, "weekly.meta.index_title"),
        "meta_description": text(request, "weekly.meta.index_description"),
        "canonical_url": page_url,
        "structured_json": ld_json(breadcrumbs_json(request, [(title, reverse("web:weekly"))])),
    })


@require_safe
@cached_page
def weekly_wrap(request, day):
    """One week's wrap as published. Four queries: the wrap, the dates of the others, its products and its sets."""
    try:
        published = date.fromisoformat(day)
    except ValueError:
        raise Http404 from None
    wrap = get_object_or_404(WeeklyWrap, published_on=published)
    dates = list(WeeklyWrap.objects.order_by("published_on").values_list("published_on", flat=True))
    at = dates.index(published)
    older = dates[at - 1] if at > 0 else None
    newer = dates[at + 1] if at + 1 < len(dates) else None
    heading = text(request, "weekly.wrap.title", date=long_date(published))
    said = summary(request, wrap)
    page_url = request.build_absolute_uri(wrap.get_absolute_url())
    home = request.build_absolute_uri("/")
    site = {"@type": "Organization", "name": settings.RIPRAPTOR_SITE_NAME, "url": home}
    article = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": heading,
        "description": hubs.fit_description(said),
        "datePublished": wrap.published_at.isoformat(),
        "dateModified": wrap.published_at.isoformat(),
        "author": site,
        "publisher": site,
        "mainEntityOfPage": page_url,
    }
    crumbs = breadcrumbs_json(request, [(text(request, "weekly.title"), reverse("web:weekly")),
                                        (heading, wrap.get_absolute_url())])
    checked = wrap.facts.get("checked")
    return render(request, "web/weekly_wrap.html", {
        "wrap": wrap,
        "heading": heading,
        "summary": said,
        "sections": weekly.shown(wrap),
        "checked": timezone.localtime(datetime.fromisoformat(checked)) if checked else wrap.published_at,
        "numbers": wrap.facts.get("numbers", {}),
        "older": {"date": long_date(older), "url": reverse("web:weekly_wrap", args=[older.isoformat()])} if older else None,
        "newer": {"date": long_date(newer), "url": reverse("web:weekly_wrap", args=[newer.isoformat()])} if newer else None,
        "meta_title": text(request, "weekly.meta.title", date=long_date(published)),
        "meta_description": hubs.fit_description(said),
        "canonical_url": page_url,
        "structured_json": ld_json([article, crumbs]),
    })
