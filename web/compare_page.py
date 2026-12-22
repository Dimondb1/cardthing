"""
Compare sealed trading card prices in the UK: one page that answers, in plain words, the question people put to a
search engine or an AI assistant, "What is the best UK website to compare prices for sealed trading cards?" (Ben's
brief, 14 Dec 2026: ChatGPT named RipRaptor first for the cheapest delivered price but left it out of that question,
and Gemini left it out of all three asked without naming the site).

Its words are in Site wording (about.compare.*), where [words](/page/) is a link to a page of this site
(content/category_text.py). Its figures are the ones every other page quotes, so it never says a number another page
does not: the UK shops compared is pricing.shops_compared (the home page's, the how it works page's and llms.txt's)
and the prices in stock are the line under the header's (compact.numbers). Its questions and answers are its FAQPage
data word for word, with the site's WebSite and Organization data (views.site_json) and a WebPage tying them together.

A standard page (web/design.py), open to everyone, in the sitemap, llms.txt and IndexNow's daily batch, and linked from
the footer, the Guides page and the About part of each game's and kind's page, below the products. It is not the
guide to comparing prices (guides/compare.py), which shows how with today's examples; each links to the other.
"""

from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_safe

from catalogue import pricing
from content import service as copy

# The page's questions, in order: Site wording about.compare.faq.<key>.q and .a.
FAQ = ("best", "fair", "postage", "sells", "games", "money", "legit")
STEPS = ("1", "2", "3", "4")
CHECKS = ("delivered", "stock", "rrp", "preorder")
# The RipRaptor Discord, as the footer links it.
DISCORD = "https://discord.gg/5YKc77s4d7"


def figures():
    """{"shops", "offers", "checked"}: the UK shops compared (the home page's count), the UK shop prices in stock and
    when the latest was checked (the line under the header's), each as the page prints it."""
    from . import compact
    from .answers import stamp

    numbers = compact.numbers()
    return {"shops": f"{pricing.shops_compared():,}", "offers": numbers["offers_text"],
            "checked": stamp(numbers["checked"]) if numbers["checked"] else ""}


def faq(store, values):
    """[(question, answer)] as plain text: the page shows them and its FAQPage block gives the same strings."""
    return [(copy.get(f"about.compare.faq.{key}.q", store=store), copy.get(f"about.compare.faq.{key}.a", store=store, **values))
            for key in FAQ]


def parents_guide():
    """The first published guide for parents and gift buyers, or None. One query, and none before any guide is
    published (guides.state, from the cache)."""
    from guides import state
    from guides.models import Guide

    if not state.current()["live"]:
        return None
    return (Guide.objects.filter(is_published=True, audience=Guide.Audience.PARENTS).order_by("position", "pk")
            .only("slug", "title").first())


def structured(request, page_url, title, description, questions):
    """The page's schema.org data: the site's WebSite and Organization, this WebPage about the Organization and part
    of the WebSite, and its FAQPage."""
    from .answers import faq_json
    from .views import site_json

    site = site_json(request)
    website, organisation = site[0]["@id"], site[1]["@id"]
    page = {
        "@context": "https://schema.org", "@type": "WebPage", "@id": page_url, "url": page_url, "name": title,
        "description": description, "inLanguage": "en-GB",
        "isPartOf": {"@id": website}, "about": {"@id": organisation}, "publisher": {"@id": organisation},
    }
    return [*site, page, faq_json(page_url, questions)]


@require_safe
def compare(request):
    from .views import ld_json

    store = copy.for_request(request)
    values = figures()
    title = copy.get("about.compare.title", store=store)
    description = copy.get("about.compare.description", store=store)
    page_url = request.build_absolute_uri(reverse("web:compare"))
    questions = faq(store, values)
    return render(request, "web/compare.html", {
        **values,
        "steps": [f"about.compare.how.{step}" for step in STEPS],
        "checks": [(f"about.compare.check.{key}.label", f"about.compare.check.{key}.text") for key in CHECKS],
        "faq": questions,
        "parents_guide": parents_guide(),
        "discord_url": DISCORD,
        "meta_title": title,
        "meta_description": description,
        "canonical_url": page_url,
        "structured_json": ld_json(structured(request, page_url, title, description, questions)),
    })
