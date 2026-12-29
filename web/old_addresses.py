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
2. the one live product whose name holds every word the address has (twin): of the kind the address names, the same
   size (a half box is not the box), the same language and set code, and the only one so. The owner, 12 Dec 2026:
   /games/magic-the-gathering/booster-pack/final-fantasy-play-booster-pack/ went to its kind's page and
   journey-together-half-booster-box to Pokémon's booster boxes, where each product is still listed under a longer
   name ("Both should land on the exact product where it still exists, and the closest category only where the
   product is gone");
3. the page of the kind of product the address names (web/type_pages.py), in the game it names, or in the one game
   whose products carry the address's own words ("cg-masters-sealed-display" is Dragon Ball's: its CG Masters boxes);
4. the game's page;
5. the Games page.

Where it is only the closest page (3 to 5), the address ends "#moved" and the page says so in one line (MOVED).

A product taken down (410 Gone) whose twin is live goes to the twin the same way (views.product_detail): the owner's
same note, of delta-reign-booster-box, gone while Mega Evolution Delta Reign Booster Box is listed.

An address of a product that is on record but waiting for its first check (new_pages), or whose game is off, stays
not found: it may yet go up at that address. Its page says so, with the closest products in stock (views.product_held).
The answer is kept for a day, so a crawler asking again costs no search.
"""

import hashlib
import re

from django.core.cache import cache
from django.urls import reverse

KEPT = 24 * 60 * 60
# Ends the address of a page that is only the closest we have, not the product: base.html holds a line with this id,
# shown only when the address carries it (:target, no script), so nobody lands on a category wondering where the
# product went (the fix list, 15 Dec 2026: "bad product URL silently redirects category with no notice"). A crawler
# never sees a fragment, so the redirect is still one hop to the clean address.
MOVED = "#moved"
# Read with the address's words to tell what kind of product it is, not to name one (twin).
KIND_WORDS = {"box", "boxes", "display", "displays", "pack", "packs", "booster", "boosters", "bundle", "bundles",
              "tin", "tins", "deck", "decks", "case", "cases", "set", "sets"}
# Words an address carries that name no product.
NOISE = {"uk", "new", "sealed", "official", "english", "eng", "en", "tcg", "the", "and", "of", "buy", "sale", "in", "stock"}


def target(slug, game_slug="", kind_slug=""):
    """The address an unknown product address goes to (see above). Kept for KEPT seconds."""
    key = "old-address:v3:" + hashlib.sha256(f"{game_slug}/{kind_slug}/{slug}".encode()).hexdigest()[:32]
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
    kind = type_pages.code_for(game.slug, kind_slug) if kind_slug and game is not None else None
    kind = kind or find_type(words)
    found = twin(query, game, kind)
    if found is not None:
        return found.get_absolute_url()
    if game is None:
        game = game_of_words(query)
    if game is None:
        return reverse("web:games") + MOVED
    url = type_pages.url_for(game, kind) if kind else ""
    if url and Product.objects.active().filter(game=game, product_type=kind).exists():
        return url + MOVED
    return game.get_absolute_url() + MOVED


def old_set(request, slug):
    """/sets/<set>/, where Google still asks for set pages (Search Console, 29 Dec 2026: 1,170 addresses not found,
    among them /sets/lorcana-11-winterspell/, whose page is /games/lorcana/winterspell/). Sent for good to the set of
    that address, else the set of the game the address starts with, a set number taken off, else that game's page.
    An address that names neither is not found. Three queries at most."""
    from django.http import Http404, HttpResponsePermanentRedirect

    from catalogue.models import Game, ProductSet

    sets = ProductSet.objects.filter(game__is_active=True).select_related("game")
    found = list(sets.filter(slug=slug)[:2])
    if len(found) == 1:
        return HttpResponsePermanentRedirect(found[0].get_absolute_url())
    for game in sorted(Game.objects.filter(is_active=True), key=lambda g: -len(g.slug)):
        if slug.startswith(game.slug + "-"):
            rest = slug[len(game.slug) + 1:]
            named = sets.filter(game=game, slug__in=[rest, re.sub(r"^\d+-", "", rest)]).first()
            return HttpResponsePermanentRedirect((named or game).get_absolute_url())
    raise Http404("No such set.")


def gone_twin(slug, gone):
    """The address of the live product a product taken down (a RemovedProduct, or a Product switched off) is the same
    as (twin), or "" for none. Kept for KEPT seconds, so a crawler asking again costs no search."""
    from catalogue.classify import find_type
    from catalogue.models import Product

    key = "gone-twin:v1:" + hashlib.sha256(slug.encode()).hexdigest()[:32]
    found = cache.get(key)
    if found is None:
        kind = getattr(gone, "product_type", None) or find_type(gone.name)
        exclude = gone.pk if isinstance(gone, Product) else None
        live = twin(gone.name, gone.game, kind, exclude=exclude)
        found = live.get_absolute_url() if live is not None else ""
        cache.set(key, found, KEPT)
    return found


def twin(text, game=None, kind=None, exclude=None):
    """The one live product ``text`` (an address's or a gone product's name, in words) names under a longer name, or
    None: every identifying word of it in the product's name (matching.key_words), of ``kind`` when one is known and
    in ``game`` when one is known, the same size and nothing either says the other lacks among the words that make
    another product (a half box, a case: matching.VARIANT_WORDS, BOX_SIZES), the same language and no other set code;
    each word it spells out (matching.key_text, without the game's own name) in the product's name as well. Of several,
    the one whose identifying words are exactly its own, when only one is; one with more only when it is the only one,
    so "cg masters display" names none of Dragon Ball's several CG Masters boxes. ``exclude``: a product's id never
    taken (the gone product itself). A few queries."""
    import re as _re

    from catalogue import languages
    from catalogue.classify import filing_words
    from catalogue.matching import BOX_SIZES, VARIANT_WORDS, codes_differ, key_text, key_words, naming_words
    from catalogue.models import Product

    if kind is None:
        return None   # without its kind an address can name a pack, its box and its case alike
    slug = game.slug if game is not None else ""
    wanted = key_words(text, slug) - KIND_WORDS
    if not wanted:
        return None
    # The words as written, less the game's own name ("Pokémon TCG Delta Reign Booster Box" names Delta Reign's box).
    own_name = {word for phrase in filing_words(slug) for word in key_text(phrase, slug).split()} | set(slug.split("-"))
    spelt = {word for word in key_text(text, slug).split()} - NOISE - KIND_WORDS - own_name

    def stem(word):
        return word[:-1] if word.endswith("s") and len(word) > 3 else word
    marks = naming_words(text, slug) & (VARIANT_WORDS | BOX_SIZES)
    language = languages.language_of(text, slug)
    products = Product.objects.active().filter(product_type=kind).select_related("game")
    if game is not None:
        products = products.filter(game=game)
    if exclude is not None:
        products = products.exclude(pk=exclude)
    # The longest words, as whole words, narrow it in the database; the rest is read here.
    for word in sorted(wanted, key=len, reverse=True)[:2]:
        products = products.filter(name__iregex=rf"(^|[^a-z0-9]){_re.escape(word)}")
    fits = []
    for product in products[:200]:
        own = product.game.slug
        theirs = key_words(product.name, own) - KIND_WORDS
        if not wanted <= theirs:
            continue
        if (naming_words(product.name, own) & (VARIANT_WORDS | BOX_SIZES)) != marks:
            continue
        if not languages.same(languages.language_of(product.name, own), language) or codes_differ(product.name, text, own):
            continue
        written = {stem(word) for word in key_text(product.name, own).split()}
        if any(stem(word) not in written for word in spelt):
            continue
        fits.append((len(theirs - wanted), product))
    exact = [product for extra, product in fits if extra == 0]
    if len(exact) == 1:
        return exact[0]
    if not exact and len(fits) == 1:
        return fits[0][1]
    return None   # none, or several that name it as well as each other: neither is the one


def game_of_words(text):
    """The one game whose live products' names carry every word of ``text`` that is not a kind of product's ("cg
    masters": Dragon Ball's CG Masters boxes), or None. One query."""
    import re as _re

    from catalogue.models import Game, Product

    words = [word for word in text.split() if word not in KIND_WORDS and len(word) > 1]
    if not words:
        return None
    products = Product.objects.active().filter(game__is_active=True)
    for word in words[:4]:
        products = products.filter(name__iregex=rf"(^|[^a-z0-9]){_re.escape(word)}($|[^a-z0-9])")
    games = set(products.values_list("game_id", flat=True).distinct()[:2])
    return Game.objects.filter(pk=games.pop()).first() if len(games) == 1 else None
