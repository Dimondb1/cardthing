"""
Search visibility: one Admin page that shows whether the pages built for search engines and AI assistants say what
they should, and whether IndexNow is telling Bing about them. Staff only, never for editors.

The owner, 10 Nov 2026, asked to run two commands on the server and paste what they print: "On mobile I can't copy
from console". So the page runs the same checks (web/proof.py, on this machine's own copy of the site, as each of five
crawlers) and reads the same IndexNow record (catalogue/indexnow.py), and a screenshot of it says what the console
would. Opening it builds each page once more, a few seconds on the live site; nothing is changed or sent.

The checks say what each page holds, so they skip the bot limit (web/bot_limit.py; proof.inside). What the limit is
doing has its own section, Bots on the website (bots): what it tells search engines and other bots this moment and by
which figure, and how often each crawler the checks read as was asked to come back in the last 24 hours. The owner,
8 Dec 2026, of a page saying "18 of 93 checks failed" where every failure was the limit's own answer to the page's
own reads: "Can you have a look at this?"
"""

from datetime import timedelta

from django.conf import settings
from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from catalogue import indexnow
from guides.access import not_for_editors

from . import bot_limit, proof

DAY = timedelta(hours=24)
GROUPS = {bot_limit.SEARCH: "Search engines (Google, Bing and the like)",
          bot_limit.OTHER: "Other bots (GPTBot, ClaudeBot, PerplexityBot and the rest)"}


def turned_away(now):
    """[{"caller", "away", "requests", "percent"}] for the crawlers the checks read as, by the name Server health
    gives each (Google, Bing, OpenAI, Anthropic, Perplexity): how many of its requests in the last 24 hours were asked
    to come back later, from the server samples' counts (catalogue/response_times.py). One query."""
    from catalogue.models import ServerSample
    from catalogue.response_times import BETWEEN, caller_of

    counts = {caller_of(agent): [0, 0] for agent in proof.CRAWLERS.values()}   # caller: [asked to come back, requests]
    for found in ServerSample.objects.filter(at__gte=now - DAY, at__lte=now).values_list("requests", flat=True):
        if not isinstance(found, dict):
            continue
        for caller, count in counts.items():
            for part, name, at in (("by", f"{caller}{BETWEEN}away", 0), ("who", caller, 1)):
                try:
                    count[at] += int(((found.get(part) or {}).get(name) or [0])[0])
                except (TypeError, ValueError, IndexError, KeyError, AttributeError):
                    continue
    return [{"caller": caller, "away": away, "requests": requests,
             "percent": away * 100 / requests if requests else None}
            for caller, (away, requests) in counts.items()]


def bots(now):
    """The Bots on the website section: bot_limit.state() with each group named, and turned_away."""
    found = bot_limit.state()
    for group in found["groups"]:
        group["name"] = GROUPS[group["group"]]
        group["busy"] = group["reason"] == bot_limit.BUSY
        group["over"] = group["reason"] == bot_limit.OVER
    return {**found, "waiting": any(group["reason"] for group in found["groups"]), "day": turned_away(now)}


def indexnow_status():
    """What the page says of IndexNow: whether it is on, whether the site serves the key file (asked of this
    machine's own copy: the search engines read it at the same address), and the last accepted run."""
    from django.test import Client
    from urllib.parse import urlsplit

    from catalogue.response_times import OWN_CHECK

    site = urlsplit(settings.RIPRAPTOR_SITE_URL)
    key = indexnow.key()
    response = Client(HTTP_HOST=site.netloc).get(f"/{key}.txt", secure=site.scheme == "https", **{OWN_CHECK: "1"})
    return {
        "on": settings.RIPRAPTOR_INDEXNOW,
        "served": response.status_code == 200 and response.content.decode().strip() == key,
        "last": indexnow.status(),
        "pages_sent": indexnow.pages_sent(),
    }


@staff_member_required
@not_for_editors
@require_GET
def visibility_page(request):
    site = settings.RIPRAPTOR_SITE_URL.rstrip("/")
    now = timezone.now()
    limit = bots(now)   # before the checks: building forty pages is itself a load, and not the bots'
    rows = proof.run(proof.inside(site), site, proof.a_set())
    failed = sum(1 for row in rows if not row.passed)
    response = render(request, "admin/visibility.html", {
        **admin.site.each_context(request),
        "title": "Search visibility",
        "site": site,
        "checks": len(rows),
        "failed": failed,
        "pages": proof.by_page(rows),
        "crawlers": list(proof.CRAWLERS),
        "indexnow": indexnow_status(),
        "bots": limit,
        "now": now,
    })
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
