"""
The owner's own words for a game's page and a game's page of one kind (content.models.CategoryText): paragraphs shown
under the products in the page's About, and questions added to its questions and answers, with the page's FAQ data.
The owner's growth brief, 14 Dec 2026: category content below the product grid, never above it; the owner chose the
category text box first (Admin, Site text, Category text).

Every page reads them from one cached map, built on a miss (one query, and one more for the questions when there are
any) and dropped by any save or delete (forget, from content.signals), which also makes every kept page a miss, so an
edit shows at once.
"""

from django.core.cache import cache

KEY = "category-texts:v1"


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
        questions = [(item.question.strip(), item.answer.strip()) for item in page.questions.all()
                     if item.question.strip() and item.answer.strip()]
        words = paragraphs(page.text)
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
