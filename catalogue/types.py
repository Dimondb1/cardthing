"""
What each game calls its sealed products.

The catalogue keeps one set of product types, but a Magic player looks for a
"Play booster box" and a Yu-Gi-Oh player for a "Structure deck". Each game
lists its types in the order a shop would, with the name its players use.
A game not listed gets the plain names.
"""

import re

DEFAULT = [
    ("booster_box", "Booster box"),
    ("booster_pack", "Booster pack"),
    ("elite_trainer_box", "Elite Trainer Box"),
    ("bundle", "Bundle"),
    ("collection_box", "Collection box"),
    ("deck", "Deck"),
    ("tin", "Tin"),
    ("gift_set", "Gift set"),
    ("collector_booster_box", "Collector booster box"),
    ("collector_booster_pack", "Collector booster pack"),
    ("other", "Other"),
]

GAME_TYPES = {
    "pokemon": [
        ("booster_box", "Booster box"),
        ("elite_trainer_box", "Elite Trainer Box"),
        ("bundle", "Booster bundle"),
        ("booster_pack", "Booster pack"),
        ("collection_box", "Collection box"),
        ("tin", "Tin"),
        ("deck", "Battle deck"),
        ("gift_set", "Gift set"),
        ("other", "Other"),
    ],
    "magic-the-gathering": [
        ("booster_box", "Play booster box"),
        ("collector_booster_box", "Collector booster box"),
        ("bundle", "Bundle"),
        ("deck", "Commander deck"),
        ("booster_pack", "Play booster pack"),
        ("collector_booster_pack", "Collector booster pack"),
        ("collection_box", "Box set"),
        ("gift_set", "Gift bundle"),
        ("other", "Other"),
    ],
    "one-piece": [
        ("booster_box", "Booster box"),
        ("booster_pack", "Booster pack"),
        ("deck", "Starter deck"),
        ("collection_box", "Premium collection"),
        ("bundle", "Double pack set"),
        ("other", "Other"),
    ],
    "yu-gi-oh": [
        ("booster_box", "Booster box"),
        ("booster_pack", "Booster pack"),
        ("deck", "Structure deck"),
        ("tin", "Tin"),
        ("collection_box", "Collector's set"),
        ("bundle", "Blister"),
        ("other", "Other"),
    ],
    "lorcana": [
        ("booster_box", "Booster box"),
        ("booster_pack", "Booster pack"),
        ("deck", "Starter deck"),
        ("collection_box", "Illumineer's Trove"),
        ("gift_set", "Gift set"),
        ("bundle", "Bundle"),
        ("other", "Other"),
    ],
    "star-wars-unlimited": [
        ("booster_box", "Booster box"),
        ("booster_pack", "Booster pack"),
        ("deck", "Starter deck"),
        ("collection_box", "Prerelease box"),
        ("other", "Other"),
    ],
    "flesh-and-blood": [
        ("booster_box", "Booster box"),
        ("booster_pack", "Booster pack"),
        ("deck", "Blitz or Armory deck"),
        ("collection_box", "Collection"),
        ("other", "Other"),
    ],
    "digimon": [
        ("booster_box", "Booster box"),
        ("booster_pack", "Booster pack"),
        ("deck", "Starter deck"),
        ("other", "Other"),
    ],
    "dragon-ball": [
        ("booster_box", "Booster box"),
        ("booster_pack", "Booster pack"),
        ("deck", "Starter deck"),
        ("collection_box", "Premium pack set"),
        ("other", "Other"),
    ],
    "riftbound": [
        ("booster_box", "Booster box"),
        ("booster_pack", "Booster pack"),
        # The Vault: six packs in a storage box (the owner, 28 Dec 2026, of one sold as the booster box: "Maybe we need to
        # have that category for that card type").
        ("bundle", "Vault bundle"),
        ("deck", "Champion deck"),
        ("collection_box", "Proving grounds"),
        ("other", "Other"),
    ],
    "cardfight-vanguard": [
        ("booster_box", "Booster box"),
        ("booster_pack", "Booster pack"),
        ("deck", "Start deck"),
        ("collection_box", "Special set"),
        ("other", "Other"),
    ],
    "union-arena": [
        ("booster_box", "Booster box"),
        ("booster_pack", "Booster pack"),
        ("deck", "Starter deck"),
        ("other", "Other"),
    ],
    "weiss-schwarz": [
        ("booster_box", "Booster box"),
        ("booster_pack", "Booster pack"),
        ("deck", "Trial deck"),
        ("collection_box", "Premium set"),
        ("other", "Other"),
    ],
    "sports-cards": [
        ("booster_box", "Hobby or retail box"),
        ("booster_pack", "Pack"),
        ("tin", "Tin"),
        ("collection_box", "Starter pack or multipack"),
        ("bundle", "Multipack"),
        ("other", "Other"),
    ],
}


# What people type into a search engine for each label, plural: page titles and descriptions name the types a
# game or set has in stock with these ("Cheapest Pokémon booster boxes and ETBs ..."). A label not listed is
# lower-cased with an s added. "Other" is never named.
PLURALS = {
    "Battle deck": "battle decks",
    "Blister": "blisters",
    "Blitz or Armory deck": "Blitz and Armory decks",
    "Booster box": "booster boxes",
    "Booster bundle": "booster bundles",
    "Booster pack": "booster packs",
    "Box set": "box sets",
    "Bundle": "bundles",
    "Champion deck": "champion decks",
    "Collection": "collections",
    "Collection box": "collection boxes",
    "Collector booster box": "collector booster boxes",
    "Collector booster pack": "collector booster packs",
    "Collector's set": "collector's sets",
    "Commander deck": "Commander decks",
    "Deck": "decks",
    "Double pack set": "double pack sets",
    "Elite Trainer Box": "ETBs",
    "Gift bundle": "gift bundles",
    "Gift set": "gift sets",
    "Hobby or retail box": "hobby and retail boxes",
    "Illumineer's Trove": "Illumineer's Troves",
    "Multipack": "multipacks",
    "Pack": "packs",
    "Play booster box": "play booster boxes",
    "Play booster pack": "play booster packs",
    "Premium collection": "premium collections",
    "Premium pack set": "premium pack sets",
    "Premium set": "premium sets",
    "Prerelease box": "prerelease boxes",
    "Proving grounds": "Proving Grounds boxes",
    "Special set": "special sets",
    "Start deck": "start decks",
    "Starter deck": "starter decks",
    "Starter pack or multipack": "starter packs and multipacks",
    "Structure deck": "structure decks",
    "Tin": "tins",
    "Trial deck": "trial decks",
    "Vault bundle": "Vault bundles",
}


def plural_words(game_slug, codes):
    """The plural search words for ``codes`` (any order), in the game's own order of types, "other" left out."""
    wanted = set(codes)
    words = []
    for code, label in GAME_TYPES.get(game_slug, DEFAULT):
        if code in wanted and code != "other":
            words.append(PLURALS.get(label, label.lower() + "s"))
            wanted.discard(code)
    # A type the game does not list (filed before its list was trimmed) still counts, after the game's own.
    for code, label in DEFAULT:
        if code in wanted and code != "other":
            words.append(PLURALS.get(label, label.lower() + "s"))
    return words


def type_choices(game_slug=None, present=None):
    """(code, label) pairs for the filter, in the game's order.

    ``present`` limits the list to types the game's catalogue actually holds,
    so a filter never offers a type with nothing behind it.
    """
    choices = GAME_TYPES.get(game_slug, DEFAULT)
    if present is not None:
        choices = [(code, label) for code, label in choices if code in present]
    return choices


def type_label(game_slug, code):
    """The name a game's players use for a product type."""
    for known, label in GAME_TYPES.get(game_slug, DEFAULT):
        if known == code:
            return label
    for known, label in DEFAULT:
        if known == code:
            return label
    return code.replace("_", " ").capitalize()


# Products whose own name says what they are better than their kind's usual name does. Testers, 31 Dec 2026: a Draft
# Booster read "Play booster pack", and Battle Academy, a box for two, "Battle deck".
BOXED = {"deck", "other", "gift_set", "collection_box"}   # the kinds such a box is filed under
NAMED_KINDS = {
    "pokemon": [(re.compile(r"\bbattle academy\b", re.I), BOXED, "Two-player box")],
    "magic-the-gathering": [
        (re.compile(r"\bdraft (?:[a-z]+ )?booster\b", re.I), {"booster_pack"}, "Draft booster pack"),
        (re.compile(r"\bdraft (?:[a-z]+ )?booster\b", re.I), {"booster_box"}, "Draft booster box"),
        (re.compile(r"\bjump ?start\b", re.I), {"booster_pack"}, "Jumpstart booster pack"),
        (re.compile(r"\bjump ?start\b", re.I), {"booster_box"}, "Jumpstart booster box"),
        (re.compile(r"\bset booster\b", re.I), {"booster_pack"}, "Set booster pack"),
        (re.compile(r"\bset booster\b", re.I), {"booster_box"}, "Set booster box"),
        (re.compile(r"\b(?:beginner box|starter kit)\b", re.I), BOXED, "Two-player box"),
    ],
    "lorcana": [(re.compile(r"\bgateway\b|\b(?:2|two)[ -]player\b", re.I), BOXED, "Two-player box")],
    "one-piece": [(re.compile(r"\blearn together\b", re.I), BOXED, "Two-player box")],
}


def product_label(game_slug, code, name):
    """What a product is, in its players' words: by its own name where that says more than its kind."""
    for words, codes, label in NAMED_KINDS.get(game_slug, ()):
        if code in codes and words.search(name):
            return label
    return type_label(game_slug, code)


def owner_typed():
    """Products whose type the owner changed in Django Admin. Their type is his, never changed here."""
    from django.contrib.admin.models import CHANGE, LogEntry
    from django.contrib.contenttypes.models import ContentType

    from .models import Product

    return {
        int(pk) for pk in LogEntry.objects.filter(
            content_type=ContentType.objects.get_for_model(Product), action_flag=CHANGE,
            change_message__contains="Product type",
        ).values_list("object_id", flat=True)
        if pk and pk.isdigit()
    }


def refresh_types(dry_run=False, log=None):
    """Retype every product whose name plainly says another type (classify.plain_type), so the type
    filter shows only that type. A type the game does not use, and one the owner set, stay as they are.
    Returns how many changed."""
    from django.utils import timezone

    from .classify import makers_line, plain_type
    from .models import Product
    from .search import build_search_text

    keep = owner_typed()
    changed = []
    now = timezone.now()
    for product in Product.objects.select_related("game", "product_set").exclude(pk__in=keep):
        if makers_line(product.name, product.game.slug):
            # A sports card maker's own line under a card game is none of that game's kinds (classify.CARD_MAKERS).
            kind = None if product.product_type == Product.Type.OTHER else Product.Type.OTHER
        else:
            kind = plain_type(product.name, product.product_type)
        if kind is None or kind not in {code for code, _label in GAME_TYPES.get(product.game.slug, DEFAULT)}:
            continue
        if log:
            log(f"{'would retype' if dry_run else 'retyped'}: {product.name} -> {kind}")
        product.product_type = kind
        product.search_text = build_search_text(product)
        # The page and the type filter show the type: the page changed.
        product.updated_at = now
        changed.append(product)
    if not dry_run:
        Product.objects.bulk_update(changed, ["product_type", "search_text", "updated_at"], batch_size=500)
    return len(changed)
