"""
Where an old product address goes when nothing on record names it.

A product's address moves when it is merged (ProductAlias), renamed by a tidy (addresses.py) or moved to its game and
kind (catalogue/product_urls.py), and each of those keeps the old address leading on. A product taken down answers
410 Gone with its set and game (views.product_gone). But some old addresses have no record at all: pages from before
the records were kept, under an old pattern such as /games/magic-the-gathering/booster-pack/<product>/. The owner's
Search Console plan, 10 Dec 2026: such addresses answered 404 while Google still sent people to them
(/products/cg-masters-sealed-display/, 8 clicks in 28 days), so "301 redirect every old pattern to its live page in
one hop ... Where the exact product no longer exists, redirect to the closest category page, not the homepage."

So an unknown product address goes, for good, to the first of:

1. the live product its words name: the site's search for them, in the game it names or else in any game, and only
   a product whose every word the address has (matching.score) and that nothing in the address contradicts
   (matching.contradiction);
2. the page of the kind of product the address names (web/type_pages.py), in the game it names;
3. the game's page;
4. the Games page.

An address of a product that is on record but waiting for its first check (new_pages) stays not found: it may yet go
up at that address. The answer is kept for a day, so a crawler asking again costs no search.
"""

import hashlib
import re

from django.core.cache import cache
from django.urls import reverse

KEPT = 24 * 60 * 60
# Words an address carries that name no product.
NOISE = {"uk", "new", "sealed", "official", "english", "eng", "en", "tcg", "the", "and", "of", "buy", "sale", "in", "stock"}


def target(slug, game_slug="", kind_slug=""):
    """The address an unknown product address goes to (see above). Kept for KEPT seconds."""
    key = "old-address:v1:" + hashlib.sha256(f"{game_slug}/{kind_slug}/{slug}".encode()).hexdigest()[:32]
    found = cache.get(key)
    if found is None:
        found = work_out(slug, game_slug, kind_slug)
        cache.set(key, found, KEPT)
    return found


def work_out(slug, game_slug="", kind_slug=""):
    from catalogue.classify import find_game, find_type
    from catalogue.matching import AUTO_LINK, contradiction, score
    from catalogue.models import Game, Product
    from catalogue.search import apply_search

    from . import type_pages

    words = " ".join(re.findall(r"[a-z0-9]+", (slug or "").lower()))
    game = Game.objects.filter(slug=game_slug, is_active=True).first() if game_slug else None
    if game is None:
        named = find_game(words)
        game = Game.objects.filter(slug=named, is_active=True).first() if named else None
    query = " ".join(word for word in words.split() if word not in NOISE)
    if query:
        # In the game it names, else in any game: "surging-sparks-booster-pack" names a product, not its game.
        products = Product.objects.active().select_related("game")
        found, terms = apply_search(products.filter(game=game) if game is not None else products, query)
        if terms:
            for product in found.order_by("name_rank", "name")[:10]:
                slug_of = product.game.slug
                if score(product.name, words, slug_of) >= AUTO_LINK and not contradiction(product.name, words, slug_of):
                    return product.get_absolute_url()
    if game is None:
        return reverse("web:games")
    kind = type_pages.code_for(game.slug, kind_slug) if kind_slug else None
    kind = kind or find_type(words)
    url = type_pages.url_for(game, kind) if kind else ""
    if url and Product.objects.active().filter(game=game, product_type=kind).exists():
        return url
    return game.get_absolute_url()
