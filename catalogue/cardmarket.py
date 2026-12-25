"""
Cardmarket's public product catalogue and price guide, downloaded once a day and kept as our own copy.

Cardmarket publishes, for every game, a catalogue of its sealed products ("non-singles": boxes, packs, elite
trainer boxes, tins, decks) and a daily price guide, as files anyone may download
(https://www.cardmarket.com/Data/Download). We keep only sealed products, for the games in GAMES, and one row
a day of each one's prices (CardmarketPrice), so the history is ours whatever happens to the download. The
European Central Bank's daily reference rate (ExchangeRate) sets Cardmarket's euros beside our pounds.

Prices are Cardmarket's for the European market, in euros, before post to the UK and any import costs: a
reference for whether a UK price is in line with the market, never a price a visitor can buy at. Which of our
products each one is, is catalogue/cardmarket_match.py's.

Run daily from cron by import_cardmarket, after Cardmarket's own early morning update.
"""

import json
import logging
import re
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from django.utils import timezone

from .models import CardmarketPrice, CardmarketProduct, CardmarketTopCards, ExchangeRate, Game, ProductSet

logger = logging.getLogger(__name__)

# Our game's slug and Cardmarket's number for it (its download files are named by it).
GAMES = {
    "pokemon": 6, "magic-the-gathering": 1, "yu-gi-oh": 3, "dragon-ball": 13, "flesh-and-blood": 16,
    "digimon": 17, "one-piece": 18, "lorcana": 19, "star-wars-unlimited": 21, "riftbound": 22,
}
CATALOGUE_URL = "https://downloads.s3.cardmarket.com/productCatalog/productList/products_nonsingles_{id}.json"
PRICES_URL = "https://downloads.s3.cardmarket.com/productCatalog/priceGuide/price_guide_{id}.json"
ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
ECB_NS = {"e": "http://www.ecb.int/vocabulary/2002-08-01/eurofxref"}
TIMEOUT = 60
MAX_BYTES = 120 * 1024 * 1024
USER_AGENT = "RipRaptor (https://ripraptor.com) market reference"
# One price guide entry: a flat object, so entries for products we keep are picked out without loading the
# whole guide (singles included, tens of megabytes for Magic) as Python objects.
ENTRY = re.compile(rb'\{"idProduct":(\d+),[^{}]*\}')

# Each set's top cards (top_cards): Cardmarket's catalogue of single cards, the same kind of public file, read for the
# names and sets of the cards, whose prices are in the price guide already read. One flat object a card.
SINGLES_URL = "https://downloads.s3.cardmarket.com/productCatalog/productList/products_singles_{id}.json"
CARD = re.compile(rb"\{[^{}]*\}")
TOP_CARDS = 10            # cards kept for each set, the most valuable first
KEPT_KEYS = ("picture", "number", "rarity", "english", "sought")   # what is found for a card, kept from read to read
MIN_SINGLES = 40          # fewer single cards is not a set of its own (a promo bucket, a code card list): no top cards
MATCH_SHARE = 0.6         # the share of the votes a Cardmarket set needs to be taken as one of our sets
NAME_VOTES = 2            # and, found by name alone, at least this many sealed products
# A card that is a code for the online game, not a card to pull.
CODE_CARD = re.compile(r"\bcode card\b", re.I)
# Cardmarket names its versions of a set in other languages ("Black Bolt JP Booster Box", "CSV10.5C: Black Bolt S-Ch
# Booster"): an English set is found by name only among the products named without them.
LANGUAGE_MARKS = re.compile(r"\b(?:jp|jpn|japanese|s-?ch|t-?ch|chinese|korean|kr|thai|indonesian|german|french|"
                            r"italian|spanish|portuguese|russian)\b", re.I)
# What a card's name says beyond the card: Cardmarket adds its attacks in brackets ("Pikachu ex [Scrappy Spark]")
# and a version number to tell printings apart.
CARD_EXTRA = re.compile(r"\s*\[[^\]]*\]|\s*\(V\.\d+\)")


class CardmarketError(Exception):
    pass


@dataclass
class Imported:
    game: str
    products: int = 0
    new: int = 0
    prices: int = 0
    day: date | None = None
    top_sets: int = 0     # Cardmarket sets whose top cards were kept


def fetch(url):
    """The file at ``url``, as bytes. Raises CardmarketError."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            data = response.read(MAX_BYTES + 1)
    except (OSError, ValueError) as exc:
        # The answer's status where there was one ("HTTP 502", "HTTP 403"), for the page that says what went wrong.
        why = f"HTTP {exc.code}" if getattr(exc, "code", None) else exc.__class__.__name__
        error = CardmarketError(f"{url} could not be read: {why}")
        error.why = why
        raise error from exc
    if len(data) > MAX_BYTES:
        raise CardmarketError(f"{url} is larger than expected")
    return data


def euros(value):
    if value in (None, ""):
        return None
    try:
        amount = Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    return amount if amount > 0 else None


def day_of(stamp, fallback):
    """The UK date of a file's createdAt ("2026-10-22T02:45:11+0200")."""
    try:
        return timezone.localdate(datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S%z"))
    except (TypeError, ValueError):
        return fallback


def import_game(game, read=fetch, now=None):
    """Read one game's sealed catalogue and today's price guide. Returns Imported."""
    now = now or timezone.now()
    number = GAMES[game.slug]
    try:
        catalogue = json.loads(read(CATALOGUE_URL.format(id=number)))
        products = catalogue["products"]
    except (ValueError, KeyError, TypeError) as exc:
        raise CardmarketError(f"The {game.name} catalogue could not be read") from exc
    result = Imported(game.slug)
    known = set(CardmarketProduct.objects.filter(pk__in=[p.get("idProduct") for p in products]).values_list("pk", flat=True))
    rows = []
    for item in products:
        try:
            pk = int(item["idProduct"])
        except (KeyError, TypeError, ValueError):
            continue
        try:
            added = datetime.strptime(item.get("dateAdded") or "", "%Y-%m-%d %H:%M:%S").date()
        except (TypeError, ValueError):
            added = None
        rows.append(CardmarketProduct(
            pk=pk, game=game, name=(item.get("name") or "")[:255], category_id=int(item.get("idCategory") or 0),
            category=(item.get("categoryName") or "")[:120], expansion_id=int(item.get("idExpansion") or 0),
            added_on=added, seen_at=now,
        ))
    CardmarketProduct.objects.bulk_create(
        rows, batch_size=500, update_conflicts=True, unique_fields=["id"],
        update_fields=["game", "name", "category_id", "category", "expansion_id", "added_on", "seen_at"],
    )
    result.products, result.new = len(rows), len({row.pk for row in rows} - known)
    sealed = {row.pk for row in rows}

    guide = read(PRICES_URL.format(id=number))
    header = re.search(rb'"createdAt":"([^"]+)"', guide[:400])
    result.day = day_of(header.group(1).decode() if header else None, timezone.localdate(now))
    prices = []
    for match in ENTRY.finditer(guide):
        pk = int(match.group(1))
        if pk not in sealed:
            continue
        try:
            entry = json.loads(match.group(0))
        except ValueError:
            continue
        trend, avg, low = euros(entry.get("trend")), euros(entry.get("avg")), euros(entry.get("low"))
        if trend or avg:
            prices.append(CardmarketPrice(product_id=pk, date=result.day, trend=trend, avg=avg, low=low))
    CardmarketPrice.objects.bulk_create(
        prices, batch_size=500, update_conflicts=True, unique_fields=["product", "date"],
        update_fields=["trend", "avg", "low"],
    )
    result.prices = len(prices)
    try:
        result.top_sets = top_cards(game, guide, result.day, read)
    except CardmarketError as exc:
        # The sealed prices are kept; the top cards wait for tomorrow's files.
        logger.warning("Cardmarket: %s top cards not read: %s", game.name, exc)
    return result


def words(text):
    """Lower case words only, for matching a set's name in a product's."""
    text = (text or "").lower().replace("&", " and ").replace("é", "e")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def set_phrase(product_set):
    """The words of a set's own name, without the series before its dash ("Scarlet & Violet—Black Bolt" is "black
    bolt"), or "" when that is too short to find safely by name ("151")."""
    name = re.split(r"[—–]", product_set.name)[-1]
    phrase = words(name)
    return phrase if len(phrase) >= 4 and re.search(r"[a-z]", phrase) else ""


def set_votes(game):
    """({our set's pk: {Cardmarket set: votes}} for its English products, whether those votes came from matches, and
    {Cardmarket set} that any of the game's matched products belongs to, any language). Votes come from the
    products Claude matched to Cardmarket's (CardmarketMatch); a set with none is found by its name among Cardmarket's
    sealed products named in no other language."""
    from collections import Counter, defaultdict

    from .models import CardmarketMatch

    matched_ok = (CardmarketMatch.Status.MATCHED, CardmarketMatch.Status.CONFIRMED)
    matches = (CardmarketMatch.objects.filter(status__in=matched_ok, product__game=game, cardmarket__expansion_id__gt=0)
               .values_list("product__product_set_id", "product__language", "cardmarket__expansion_id"))
    votes, by_match, any_language = defaultdict(Counter), set(), set()
    for set_pk, language, expansion in matches:
        any_language.add(expansion)
        if set_pk and not language:
            votes[set_pk][expansion] += 1
            by_match.add(set_pk)
    sealed = [(f" {words(name)} ", expansion) for name, expansion in
              CardmarketProduct.objects.filter(game=game, expansion_id__gt=0).values_list("name", "expansion_id")
              if not LANGUAGE_MARKS.search(name)]
    for product_set in ProductSet.objects.filter(game=game).exclude(pk__in=by_match):
        phrase = set_phrase(product_set)
        if not phrase:
            continue
        for name, expansion in sealed:
            if f" {phrase} " in name:
                votes[product_set.pk][expansion] += 1
    return votes, by_match, any_language


def chosen_expansion(counter, sizes, by_match):
    """The Cardmarket set that most of a set's votes name, among those big enough to be a set, or None when no one
    holds MATCH_SHARE of them (or, found by name, NAME_VOTES)."""
    counted = {expansion: count for expansion, count in counter.items() if sizes.get(expansion, 0) >= MIN_SINGLES}
    total = sum(counted.values())
    if not total:
        return None
    expansion, count = max(counted.items(), key=lambda item: (item[1], -item[0]))
    if count / total < MATCH_SHARE or (not by_match and count < NAME_VOTES):
        return None
    return expansion


def card_name(name):
    return CARD_EXTRA.sub("", name or "").strip()


def top_cards(game, guide, day, read=fetch):
    """Keep the TOP_CARDS most valuable single cards of every Cardmarket set one of our sets or matched products
    belongs to (CardmarketTopCards), by trend price in ``guide`` (today's price guide, as read), and note each of our
    sets' English Cardmarket set (ProductSet.cardmarket_expansion). A card is named once, at its most valuable
    printing, with which printing of that name it is in the set ("nth" of "of", in Cardmarket's own order, which
    follows the cards' numbers): what tells its picture from the other printings' (catalogue/card_pictures.py).
    Returns how many Cardmarket sets have top cards. Raises CardmarketError when the singles cannot be read."""
    votes, by_match, any_language = set_votes(game)
    wanted = set(any_language) | foreign_sets(game)
    for counter in votes.values():
        wanted.update(counter)
    if not wanted:
        return 0
    singles = read(SINGLES_URL.format(id=GAMES[game.slug]))
    sizes, cards = {}, {}
    for match in CARD.finditer(singles):
        try:
            item = json.loads(match.group(0))
            pk, expansion, name = int(item["idProduct"]), int(item.get("idExpansion") or 0), item.get("name") or ""
        except (ValueError, KeyError, TypeError):
            continue
        if not expansion or CODE_CARD.search(name):
            continue
        sizes[expansion] = sizes.get(expansion, 0) + 1
        if expansion in wanted:
            cards[pk] = (expansion, card_name(name))
    if not sizes:
        raise CardmarketError(f"The {game.name} single cards could not be read")
    # A set's printings of each name, in Cardmarket's order. It adds a set's cards in the order of their numbers
    # (checked on three sets, 2 Dec 2026: Surging Sparks' four Pikachu ex are its numbers 57, 219, 238 and 247), and
    # versions added later (a stamped promo) come after them.
    printings = {}
    for pk in sorted(cards):
        printings.setdefault(cards[pk], []).append(pk)
    best = {}
    for match in ENTRY.finditer(guide):
        pk = int(match.group(1))
        if pk not in cards:
            continue
        try:
            entry = json.loads(match.group(0))
        except ValueError:
            continue
        price = euros(entry.get("trend")) or euros(entry.get("avg"))
        if price is None:
            continue
        expansion, name = cards[pk]
        found = best.setdefault(expansion, {})
        if name and price > found.get(name, (Decimal(0), 0))[0]:
            found[name] = (price, pk)
    # A card keeps the picture found for it (catalogue/card_pictures.py, card_sources.py), or the note that none was
    # ("sought"), from one day's read to the next, while its dearest printing is the one it was found for.
    pictured = {row.pk: {card.get("name"): (card.get("id"), {key: card[key] for key in KEPT_KEYS if card.get(key)})
                         for card in row.cards or []}
                for row in CardmarketTopCards.objects.filter(game=game, pk__in=list(best))}
    rows = []
    for expansion, prices in best.items():
        if sizes.get(expansion, 0) < MIN_SINGLES:
            continue
        top = sorted(prices.items(), key=lambda item: (-item[1][0], item[0]))[:TOP_CARDS]
        pictures = pictured.get(expansion, {})
        kept_cards = []
        for name, (price, pk) in top:
            same = printings[(expansion, name)]
            was, kept = pictures.get(name[:120], (None, {}))
            # "id": Cardmarket's own number for the printing, which a source that knows it finds the exact card by.
            kept_cards.append({"name": name[:120], "trend": str(price), "id": pk, "nth": same.index(pk) + 1,
                               "of": len(same), **(kept if was in (None, pk) else {})})
        rows.append(CardmarketTopCards(expansion_id=expansion, game=game, day=day, singles=sizes[expansion],
                                       cards=kept_cards))
    CardmarketTopCards.objects.bulk_create(rows, batch_size=200, update_conflicts=True, unique_fields=["expansion_id"],
                                           update_fields=["game", "cards", "singles", "day"])
    kept = {row.expansion_id for row in rows}
    for product_set in ProductSet.objects.filter(game=game).only("pk", "cardmarket_expansion"):
        expansion = chosen_expansion(votes.get(product_set.pk, {}), sizes, product_set.pk in by_match)
        expansion = expansion if expansion in kept else None
        if expansion != product_set.cardmarket_expansion:
            ProductSet.objects.filter(pk=product_set.pk).update(cardmarket_expansion=expansion)
    return len(rows)


def shown_cards(row, rate, priced=True):
    """A CardmarketTopCards row's cards in pounds at ``rate`` (ExchangeRate): [{"name", "price", "picture": its
    address or "", "thumb": its small one's, "number", "rarity", "english": whether the picture is the English
    printing of a card in another language}], or [] without a rate. Not ``priced``: every card, its price None, and no
    rate needed. Pictures come from catalogue/card_pictures.py."""
    from django.conf import settings

    if row is None or (priced and rate is None):
        return []
    media = "/" + settings.MEDIA_URL.lstrip("/")
    found = []
    for card in row.cards or []:
        price = in_pounds(euros(card.get("trend")), rate) if priced else None
        if card.get("name") and (price is not None or not priced):
            picture = card.get("picture") or ""
            found.append({"name": card["name"], "price": price, "picture": media + picture if picture else "",
                          "thumb": media + picture[:-len(".webp")] + "-s.webp" if picture else "",
                          "number": card.get("number") or "", "rarity": card.get("rarity") or "",
                          "english": bool(card.get("english"))})
    return found


def latest_rate():
    return ExchangeRate.objects.order_by("-date").first()


def top_cards_for_set(product_set, rate=None):
    """(the top cards of ``product_set``'s English Cardmarket set in pounds, the CardmarketTopCards row), or ([], None).
    Two queries, one with ``rate`` given."""
    if product_set is None or not product_set.cardmarket_expansion:
        return [], None
    row = CardmarketTopCards.objects.filter(pk=product_set.cardmarket_expansion).first()
    return shown_cards(row, rate or latest_rate()), row


def matched_row(product):
    """The top cards of the Cardmarket set ``product`` was matched to (CardmarketMatch), or None."""
    from .models import CardmarketMatch

    matched_ok = (CardmarketMatch.Status.MATCHED, CardmarketMatch.Status.CONFIRMED)
    expansion = (CardmarketMatch.objects.filter(product=product, status__in=matched_ok)
                 .values_list("cardmarket__expansion_id", flat=True).first())
    return CardmarketTopCards.objects.filter(pk=expansion).first() if expansion else None


def top_cards_for(product, rate=None):
    """(the top cards of ``product``'s Cardmarket set in pounds, its CardmarketTopCards row), or ([], None). An
    English product: the set of the Cardmarket product it was matched to, else its set's English one. A product in
    another language: its own language's set (sibling_row), since another language's set holds other cards at other
    prices; none where that is not known. A Korean product has none ever: Cardmarket lists no Korean cards, and the
    set its sealed product is filed under there is the Japanese one, whose prices are not a Korean card's
    (chase_cards_for shows that set's cards unpriced)."""
    if as_japanese(product):
        return [], None
    if product.language:
        row = sibling_row(product, product.language)
        return shown_cards(row, rate or latest_rate()), row
    row = matched_row(product)
    if row is None and product.product_set_id:
        return top_cards_for_set(product.product_set, rate)
    return shown_cards(row, rate or latest_rate()), row


# What a product's name says besides its set, for finding the products of the same set in a language by their names.
NOT_THE_SET = frozenset((
    "pokemon", "pocket", "monsters", "tcg", "ccg", "card", "cards", "game", "trading", "the", "of", "and", "a", "an",
    "booster", "box", "boxes", "pack", "packs", "display", "case", "bundle", "elite", "trainer", "tin", "tins",
    "collection", "deck", "sealed", "new", "official", "edition", "version", "set", "expansion", "enhanced", "high",
    "class", "special", "premium", "no", "shrink", "noshrink", "wrap", "japanese", "japan", "jp", "jpn", "korean",
    "korea", "kr", "kor", "chinese", "china", "simplified", "traditional", "scarlet", "violet", "sword", "shield",
    "sv", "swsh", "ex",
))
PACK_COUNT = re.compile(r"\b\d+\s+(?:booster\s+)?(?:packs?|boosters?)\b")   # "(30 Booster Packs)": a size, not a set
SIBLING_SECONDS = 3600


def set_words(name, game=""):
    """The words of a product's name that name its set ("151 Korean Booster Pack" and "Pokémon Card 151 sv2a
    Japanese Booster Box" are both {"151"}), and the set codes it carries ({"sv2a"})."""
    from .matching import set_codes

    codes = set_codes(name, game)
    tokens = set(PACK_COUNT.sub(" ", words(name)).split())
    return frozenset(token for token in tokens if token not in NOT_THE_SET and token not in codes), codes


def same_set(mine, theirs):
    """Whether two products' set_words name one set: the same words, a set code both carry, or one's words within the
    other's where the fewer are two at least ("Abyss Eye" and "Abyss Eye (Pitch Black)"; never "Black" alone)."""
    (named, codes), (their_named, their_codes) = mine, theirs
    if codes and codes & their_codes:
        return True
    if not named or not their_named:
        return False
    fewer, more = sorted((named, their_named), key=len)
    return named == their_named or (len(fewer) >= 2 and fewer <= more)


# Cardmarket's name for a Simplified Chinese set begins with the code printed on its boxes: "CS3aC: Primordial Arts -
# Overgrow Booster Box". A shop's name for one carries it too ("Primordial Arts Venusaur cs3a C Simplified Chinese").
BOOSTER_NAME = re.compile(r"^\s*(.+?)\s+(?:jumbo\s+|slim\s+)?booster(?:\s+box)?\s*$", re.I)
WESTERN = re.compile(r"\b(?:elite trainer|blister|sleeved|checklane|theme deck|build & battle|booster bundle)\b", re.I)
CHINESE_SET = re.compile(r"^((?:C[A-Z]{1,4}\d*(?:\.\d+)?[A-Za-z]{0,3}|\d{3})C)\s*:")
# Sets whose cards are the Japanese set's in another language, as Korean ones are; and languages a game's own set is
# printed in, card for card, beside English. Cardmarket keeps no prices of their own for either.
AS_JAPANESE = ("ko", "zh-hant", "th", "id")
AS_ENGLISH = ("de", "fr", "it", "es", "pt", "ru", "pl", "nl")
# And the games whose every language is the English set's cards.
ONE_SET = ("magic-the-gathering", "lorcana", "riftbound", "star-wars-unlimited", "flesh-and-blood")
NAMED_SECONDS = 3600


def as_japanese(product):
    """Whether a product's set is the Japanese set in another language: Korean in any game, and Pokémon's others."""
    return product.language == "ko" or (product.language in AS_JAPANESE and product.game.slug == "pokemon")


def named_sets(game):
    """How the game's Cardmarket sets can be known from a name alone: {"codes": {a Chinese set's code, lower case: its
    expansion}, "ja" and "zh": [(the words of a set's own name, sorted, its expansion)], the Japanese and the Chinese
    sets}. A set's own name is the one its boosters are sold under (BOOSTER_NAME). One with an Elite Trainer Box or a
    blister is a Western set (WESTERN), and a name two Japanese sets have is neither's. Kept NAMED_SECONDS. One
    query."""
    from collections import defaultdict

    from django.core.cache import cache

    key = f"chase-named:{game.pk}"
    found = cache.get(key)
    if found is None:
        rows = list(CardmarketProduct.objects.filter(game=game, expansion_id__gt=0)
                    .order_by("pk").values_list("name", "expansion_id"))
        western = {expansion for name, expansion in rows if WESTERN.search(name)}
        codes, named = {}, {"ja": defaultdict(set), "zh": defaultdict(set)}
        for name, expansion in rows:
            coded = CHINESE_SET.match(name)
            if coded:
                codes.setdefault(coded.group(1).lower(), expansion)
            booster = BOOSTER_NAME.match(name[coded.end():] if coded else name)
            if booster is None or (not coded and expansion in western):
                continue
            own, _codes = set_words(LANGUAGE_MARKS.sub(" ", booster.group(1)), game.slug)
            if own:
                named["zh" if coded else "ja"][tuple(sorted(own))].add(expansion)
        found = {"codes": codes, **{language: [(words_of, next(iter(sets))) for words_of, sets in names.items()
                                               if len(sets) == 1] for language, names in named.items()}}
        cache.set(key, found, NAMED_SECONDS)
    return found


def named_set(name, language, game, sets=None):
    """The Cardmarket set a sealed product in ``language`` belongs to by its name alone, or None. A Chinese one by its
    set code, written with or without a space before the last C or a dot ("cs3a C", "CSV95C"). Else the set, of the
    Japanese or the Chinese ones, whose own name's words are all the product's, or all within them where they are two
    at least; the longest such name, and none when two are as long."""
    sets = sets or named_sets(game)
    chinese = language in ("zh", "zh-hans")
    if chinese:
        text = name.lower()
        for code, expansion in sets["codes"].items():
            body = re.escape(code[:-1]).replace(r"\.", r"[. ]?")
            if re.search(rf"(?<![a-z0-9.]){body}[\s-]?c(?![a-z0-9])", text):
                return expansion
    elif language != "ja":
        return None
    own, _codes = set_words(name, game.slug)
    fits = [(len(theirs), expansion) for theirs, expansion in sets["zh" if chinese else "ja"]
            if set(theirs) == own or (len(theirs) >= 2 and set(theirs) <= own)]
    if not fits:
        return None
    most = max(fits)[0]
    longest = {expansion for length, expansion in fits if length == most}
    return longest.pop() if len(longest) == 1 else None


def abroad(game):
    """{Cardmarket set} of the game that are a Chinese or a Japanese set by their own names, whatever set of ours they
    were taken for."""
    sets = named_sets(game)
    return set(sets["codes"].values()) | {expansion for key in ("ja", "zh") for _words, expansion in sets[key]}


def foreign_sets(game):
    """{Cardmarket set} of the game's products in another language, by their names (named_set)."""
    from .models import Product

    if game.slug != "pokemon":
        return set()
    sets = named_sets(game)
    return {named_set(name, "ja" if language in AS_JAPANESE else language, game, sets) for name, language in
            Product.objects.filter(game=game, is_active=True).exclude(language="").values_list("name", "language")
            } - {None}


def sibling_row(product, language):
    """The top cards of the Cardmarket set ``product`` belongs to in ``language``: the set its own sealed product is
    filed under there (its match), else the one most of the site's products of that language and the same set
    (same_set, by their names) were matched to. None where neither is known. So an unmatched Japanese pack has its
    matched box's cards, and a Korean product the Japanese set's, which Korean sets share. Kept SIBLING_SECONDS for
    each product."""
    from collections import Counter

    from django.core.cache import cache

    from .models import CardmarketMatch

    key = f"chase-sibling:2:{product.pk}:{language}"
    expansion = cache.get(key)
    if expansion is None:
        own = matched_row(product)
        expansion = own.pk if own is not None else 0
        if not expansion:
            mine = set_words(product.name, product.game.slug)
            matched_ok = (CardmarketMatch.Status.MATCHED, CardmarketMatch.Status.CONFIRMED)
            siblings = Counter()
            for name, theirs in (CardmarketMatch.objects
                                 .filter(status__in=matched_ok, product__game_id=product.game_id,
                                         product__language=language, cardmarket__expansion_id__gt=0)
                                 .exclude(product=product).values_list("product__name", "cardmarket__expansion_id")):
                if same_set(mine, set_words(name, product.game.slug)):
                    siblings[theirs] += 1
            kept = set(CardmarketTopCards.objects.filter(pk__in=list(siblings)).values_list("pk", flat=True))
            expansion = next((theirs for theirs, _count in siblings.most_common() if theirs in kept), 0)
        if product.game.slug == "pokemon":
            # A Chinese set's code is printed on it and says exactly which it is; a Japanese one's name only where
            # nothing else has said (the owner, 25 Dec 2026: "Can we get chase card on foreign cards too?").
            named = named_set(product.name, language, product.game)
            if named and (not expansion or language != "ja") and CardmarketTopCards.objects.filter(pk=named).exists():
                expansion = named
        cache.set(key, expansion, SIBLING_SECONDS)
    return CardmarketTopCards.objects.filter(pk=expansion).first() if expansion else None


def chase_cards_for(product, rate=None):
    """What a product's page shows of its set's chase cards: (the cards, their CardmarketTopCards row, whether they
    carry prices). A Korean product has the cards of the Japanese set it shares them with, without prices: Cardmarket
    lists no Korean cards at all. The owner, 2 Dec 2026, of a Korean pack with no chase cards ("Does it not do it for
    Korean cards then?"), chose the cards and their pictures with no prices over the Japanese version's prices. So for
    every language whose sets are the Japanese ones (AS_JAPANESE), and, from the English set, for those whose sets are
    the English ones (AS_ENGLISH, ONE_SET) where Cardmarket has nothing of their own (the owner, 25 Dec 2026)."""
    from .languages import JAPANESE

    game = product.game.slug
    if as_japanese(product) and game not in ONE_SET:
        row = sibling_row(product, JAPANESE)
        return shown_cards(row, None, priced=False), row, False
    cards, row = top_cards_for(product, rate)
    if cards or not product.language:
        return cards, row, True
    if product.product_set_id and (product.language in AS_ENGLISH or game in ONE_SET):
        # The English set's own cards in another language: which to look for, never the English ones' prices.
        row = CardmarketTopCards.objects.filter(pk=product.product_set.cardmarket_expansion or 0).first()
        return shown_cards(row, None, priced=False), row, False
    return [], None, True


def import_rate(read=fetch):
    """Today's ECB reference rate for pounds. Returns the ExchangeRate, or None if the file had none."""
    try:
        root = ET.fromstring(read(ECB_URL))
    except ET.ParseError as exc:
        raise CardmarketError("The ECB rates could not be read") from exc
    for day in root.iterfind(".//e:Cube[@time]", ECB_NS):
        for rate in day.iterfind("e:Cube[@currency='GBP']", ECB_NS):
            try:
                when = date.fromisoformat(day.get("time"))
                value = Decimal(rate.get("rate"))
            except (TypeError, ValueError, InvalidOperation):
                return None
            found, _ = ExchangeRate.objects.update_or_create(date=when, defaults={"gbp_per_eur": value})
            return found
    return None


def run(slugs=None, read=fetch, now=None, stop=None):
    """Import the rate and each game's files. Returns (rate, [Imported], [errors]). One game failing never
    stops the others. ``stop``, asked before each game, ends it early (Crawler settings' Stop)."""
    errors, done = [], []
    rate = None
    try:
        rate = import_rate(read)
    except CardmarketError as exc:
        errors.append(str(exc))
    for game in Game.objects.filter(slug__in=list(slugs or GAMES), is_active=True).order_by("pk"):
        if game.slug not in GAMES:
            continue
        if stop is not None and stop():
            break
        try:
            done.append(import_game(game, read, now))
        except CardmarketError as exc:
            logger.warning("Cardmarket: %s", exc)
            errors.append(str(exc))
    return rate, done, errors


def latest_prices(cardmarket_ids):
    """{Cardmarket product id: its newest CardmarketPrice}. One query."""
    found = {}
    for price in CardmarketPrice.objects.filter(product_id__in=list(cardmarket_ids)).order_by("product_id", "-date"):
        found.setdefault(price.product_id, price)
    return found


def in_pounds(euros_amount, rate):
    """Euros at a rate (ExchangeRate), in pounds to the penny, or None."""
    if euros_amount is None or rate is None:
        return None
    return (euros_amount * rate.gbp_per_eur).quantize(Decimal("0.01"))
