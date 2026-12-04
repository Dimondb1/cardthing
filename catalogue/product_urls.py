"""
Where a product's page lives: /games/<game>/<kind>/<product>/, such as
/games/pokemon/booster-bundles/mega-evolution-delta-reign-booster-bundle/.

Until 4 Dec 2026 every product was at /products/<product>/. A comparison with a competitor that day advised an
address that carries the game and the kind of product, and the owner, asked whether to move about 8,900 pages (the
project's rule: ask before changing the address structure) and told it would mean Google learning them again, chose
"Move them". The address sits under the pages that already exist, so each step of it is a real page: the game's
(/games/pokemon/) and the kind's for that game (/games/pokemon/booster-bundles/, web/type_pages.py). A product filed
under no kind of its own has "other" there.

The old address answers for good with a permanent redirect to the new one (web.views.product_detail), as does a new
address whose game or kind is no longer the product's: a product retyped by the hourly tidy moves, and its last
address follows it.

An address is built with no query: the game's slug comes from the game already loaded with the product, else from
the handful of games kept in memory for five minutes and forgotten the moment a game is saved.
"""

import time
from functools import lru_cache

from django.db.models.signals import post_delete, post_save
from django.urls import NoReverseMatch, reverse

OTHER_KIND = "other"      # the kind in the address of a product filed under no kind of its own
GAMES_FRESH = 300         # seconds the games' slugs are kept in memory

_games = {"at": 0.0, "slugs": {}}


def forget_games(**_kwargs):
    """A game was saved or deleted: its slug is read afresh."""
    _games.update(at=0.0, slugs={})


post_save.connect(forget_games, sender="catalogue.Game", dispatch_uid="product_urls_games_saved")
post_delete.connect(forget_games, sender="catalogue.Game", dispatch_uid="product_urls_games_deleted")


def game_slug(game_id):
    """The slug of the game with that id, from memory. One query at most every GAMES_FRESH seconds."""
    from .models import Game

    now = time.monotonic()
    if game_id not in _games["slugs"] or now - _games["at"] > GAMES_FRESH:
        _games.update(at=now, slugs=dict(Game.objects.values_list("pk", "slug")))
    return _games["slugs"].get(game_id, "")


def game_slug_of(product):
    """The product's game's slug with no query where it can be had: named by the query that loaded the product
    (``game_slug``, as the sitemap's does), else from the game loaded with it, else from memory."""
    named = product.__dict__.get("game_slug")
    if named:
        return named
    loaded = product._state.fields_cache.get("game")
    return loaded.slug if loaded is not None else game_slug(product.game_id)


@lru_cache(maxsize=None)
def kind_slug(game, product_type):
    """The kind's part of the address, as its own page has it ("booster-bundles", "commander-decks" for Magic)."""
    from web import type_pages

    return type_pages.slug_for(game, product_type) or OTHER_KIND


def old_path(slug):
    """The address a product had until 4 Dec 2026, which sends on to its page. For the owner's own tools, where
    only the slug is in hand."""
    return reverse("web:product_old", args=[slug])


def path(game, product_type, slug):
    """A product's address from its game's slug, its type and its own slug."""
    try:
        return reverse("web:product", args=[game, kind_slug(game, product_type), slug])
    except NoReverseMatch:   # a game with no slug: never on the site, and the old address still finds the product
        return old_path(slug)


def product_path(product):
    return path(game_slug_of(product), product.product_type, product.slug)


def paths_for(slugs):
    """{slug: address} for products by their slugs. One query."""
    from .models import Product

    rows = Product.objects.filter(slug__in=list(slugs)).values_list("slug", "game_id", "product_type")
    return {slug: path(game_slug(game_id), product_type, slug) for slug, game_id, product_type in rows}
