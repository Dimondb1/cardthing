"""Put the category copy the owner was given (content/data/category_copy.json, 14 Dec 2026: eight pages, below the
products, with questions) into Category text, once. A page that already has a Category text row, shown or not, is the
owner's and is left exactly as it is, so running this again changes nothing. Run by every update."""

import json
from pathlib import Path

from django.core.management.base import BaseCommand
from django.urls import NoReverseMatch, reverse

from catalogue.models import Game
from content.models import CategoryQuestion, CategoryText

FILE = Path(__file__).resolve().parents[2] / "data" / "category_copy.json"
# The words before the page's links to its neighbours, which the copy marked "[Link: ...]".
SEE_ALSO = "See also:"


def link_to(target, games):
    """(words, address) for one of the copy's link markers, or None when the page it names is not on this site."""
    from guides.models import Guide
    from web import type_pages

    kind = target[0]
    if kind == "page":
        try:
            return ("UK Sealed Fair-Price Index", reverse(target[1]))
        except NoReverseMatch:
            return None
    if kind == "guide":
        guide = Guide.objects.filter(slug=target[1]).first()
        return (guide.title, guide.get_absolute_url()) if guide is not None and guide.is_published else None
    game = games.get(target[1])
    if game is None:
        return None
    if kind == "game":
        return (game.name, game.get_absolute_url())
    address = type_pages.url_for(game, target[2])
    return (type_pages.heading(game, target[2]), address) if address else None


class Command(BaseCommand):
    help = "Add the category copy to Category text for the pages that have none. Never changes a page that has one."

    def handle(self, *args, **options):
        games = {game.slug: game for game in Game.objects.all()}
        added = 0
        for page in json.loads(FILE.read_text(encoding="utf-8"))["pages"]:
            game = games.get(page["game"])
            if game is None or CategoryText.objects.filter(game=game, product_type=page["kind"]).exists():
                continue
            paragraphs = list(page["text"])
            links = [found for found in (link_to(target, games) for target in page["links"]) if found]
            if links:
                paragraphs.append(f"{SEE_ALSO} " + ", ".join(f"[{words}]({address})" for words, address in links) + ".")
            row = CategoryText.objects.create(game=game, product_type=page["kind"], text="\n\n".join(paragraphs), show=True)
            CategoryQuestion.objects.bulk_create([
                CategoryQuestion(page=row, question=question, answer=answer, position=position)
                for position, (question, answer) in enumerate(page["questions"])])
            added += 1
        self.stdout.write(f"{added} category texts added.")
