"""
The questions folded at the foot of Deals and Drops. The owner, 22 Dec 2026, with a list of what people search for
("Pokemon deals under RRP", "next Pokemon set release date UK", "Pokemon restock alerts UK"): show them on the site
"without ... banging text everywhere", with "the lowest amount of" change to how it looks. So they are answers in the
folded question part every game's page already has, below everything else, with live figures where there are any.

The game's pages build their own (web/hubs.py type_faq, web/answers.py game_faq). Every sentence is in Site wording.
"""

from django.conf import settings
from django.utils.formats import date_format

from . import hubs


def words_for(request):
    from .views import text

    return hubs.Words(text, request)


def deals(request):
    words = words_for(request)
    found = [(words("deals.faq.how.q"), words("deals.faq.how.a", days=settings.RIPRAPTOR_TRENDING_DAYS)),
             (words("deals.faq.rrp.q"), words("deals.faq.rrp.a"))]
    restock = hubs.restock_question(words, words("browse.faq.restock.name"))
    return found + ([restock] if restock else [])


def drops(request, upcoming, chosen, today):
    """``upcoming``: the drops on the page (catalogue.drops.Drop), soonest first. ``chosen``: the game picked, or None,
    when the next set named is Pokémon's, or else the soonest."""
    words = words_for(request)
    found = []
    dated = [drop for drop in upcoming if not drop.undated and (drop.day is None or drop.day > today)]
    nearest = next((drop for drop in dated if chosen is None and drop.product_set.game.slug == "pokemon"), None) \
        or (dated[0] if dated else None)
    if nearest is not None:
        date = date_format(nearest.day, "j F Y") if nearest.day else date_format(nearest.month, "F Y")
        answer = [words("drops.faq.next.a", set=nearest.product_set.name, date=date)]
        if nearest.preorder_shops:
            answer.append(words.count("drops.faq.next.a_shops", nearest.preorder_shops))
        found.append((words("drops.faq.next.q", game=nearest.product_set.game.display_short), " ".join(answer)))
    found.append((words("drops.faq.preorder.q"), words("drops.faq.preorder.a")))
    restock = hubs.restock_question(words, words("browse.faq.restock.name"))
    return found + ([restock] if restock else [])
