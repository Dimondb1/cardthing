"""
The owner's own words for a game's page and a game's page of one kind (content.models.CategoryText): paragraphs shown
under the products in the page's About, and questions added to its questions and answers, with the page's FAQ data.
The owner's growth brief, 14 Dec 2026: category content below the product grid, never above it; the owner chose the
category text box first (Admin, Site text, Category text).

Every page reads them from one cached map, built on a miss (one query, and one more for the questions when there are
any) and dropped by any save or delete (forget, from content.signals), which also makes every kept page a miss, so an
edit shows at once.
"""

import re
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

KEY = "category-texts:v2"

# A link to a page of the site, written as [the words](/the/page/): only the site's own pages, by their address on it
# or in full. Ben's handover, 14 Dec 2026: the category copy comes "with link markers for you to wire to live pages".
LINK = re.compile(r"\[([^\[\]\n]{1,120})\]\(([^()\s]{1,300})\)")


def own_path(address):
    """The path of ``address`` when it is a page of this site ("/games/pokemon/" or the site's own full address),
    else ''."""
    parts = urlsplit(address)
    if parts.scheme or parts.netloc:
        site = urlsplit(settings.RIPRAPTOR_SITE_URL)
        if parts.scheme != "https" or parts.netloc.lower().removeprefix("www.") != site.netloc.lower().removeprefix("www."):
            return ""
    path = parts.path
    if not path.startswith("/") or path.startswith("//"):
        return ""
    return path + (f"#{parts.fragment}" if parts.fragment else "")


def bad_links(text):
    """The links in ``text`` that are not a page of this site: [(the words, the address, why)]."""
    from django.urls import Resolver404, resolve

    found = []
    for words, address in LINK.findall(text or ""):
        path = own_path(address)
        if not path:
            found.append((words, address, "not a page of this site"))
            continue
        try:
            resolve(path.split("#", 1)[0])
        except Resolver404:
            found.append((words, address, "no page at that address"))
    return found


def linked(paragraph):
    """A paragraph as safe HTML: its text escaped, each [words](/page/) of this site a link; any other kept as words."""
    out, last = [], 0
    for found in LINK.finditer(paragraph):
        out.append(escape(paragraph[last:found.start()]))
        path = own_path(found.group(2))
        out.append(format_html('<a href="{}">{}</a>', path, found.group(1)) if path else escape(found.group(1)))
        last = found.end()
    out.append(escape(paragraph[last:]))
    return mark_safe("".join(out))


def plain(text):
    """``text`` with each [words](address) as its words alone: for a question's answer, which is text everywhere."""
    return LINK.sub(lambda found: found.group(1), text or "")


def paragraphs(text):
    """A text's paragraphs: a blank line starts a new one; the lines of one paragraph are joined."""
    found = []
    for block in (text or "").replace("\r\n", "\n").split("\n\n"):
        joined = " ".join(line.strip() for line in block.splitlines() if line.strip())
        if joined:
            found.append(joined)
    return found


def build():
    """{(game id, kind or ""): {"paragraphs", "questions"}} for every text that is shown."""
    from .models import CategoryText

    found = {}
    for page in CategoryText.objects.filter(show=True).prefetch_related("questions"):
        questions = [(plain(item.question).strip(), plain(item.answer).strip()) for item in page.questions.all()
                     if item.question.strip() and item.answer.strip()]
        words = [linked(paragraph) for paragraph in paragraphs(page.text)]
        if words or questions:
            found[(page.game_id, page.product_type or "")] = {"paragraphs": words, "questions": questions}
    return found


def for_page(game_id, kind=""):
    """The owner's words for a game's page (``kind`` empty) or its page of one kind, or None."""
    found = cache.get(KEY)
    if found is None:
        found = build()
        cache.set(KEY, found, None)
    return found.get((game_id, kind or ""))


def forget(**_kwargs):
    """Drop the cached map and every kept page, so an edit shows at once."""
    from web import pagecache

    cache.delete(KEY)
    pagecache.forget()
