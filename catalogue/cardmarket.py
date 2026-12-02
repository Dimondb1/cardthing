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
    wanted = set(any_language)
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
    # A card keeps the picture found for it (catalogue/card_pictures.py) from one day's read to the next.
    pictured = {row.pk: {card.get("name"): {key: card[key] for key in ("picture", "number", "rarity") if card.get(key)}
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
            kept_cards.append({"name": name[:120], "trend": str(price), "nth": same.index(pk) + 1, "of": len(same),
                               **pictures.get(name[:120], {})})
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


def shown_cards(row, rate):
    """A CardmarketTopCards row's cards in pounds at ``rate`` (ExchangeRate): [{"name", "price", "picture": its
    address or "", "thumb": its small one's, "number", "rarity"}], or [] without a rate. Pictures come from
    catalogue/card_pictures.py."""
    from django.conf import settings

    if row is None or rate is None:
        return []
    media = "/" + settings.MEDIA_URL.lstrip("/")
    found = []
    for card in row.cards or []:
        price = in_pounds(euros(card.get("trend")), rate)
        if card.get("name") and price is not None:
            picture = card.get("picture") or ""
            found.append({"name": card["name"], "price": price, "picture": media + picture if picture else "",
                          "thumb": media + picture[:-len(".webp")] + "-s.webp" if picture else "",
                          "number": card.get("number") or "", "rarity": card.get("rarity") or ""})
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


def top_cards_for(product, rate=None):
    """(the top cards of ``product``'s Cardmarket set in pounds, its CardmarketTopCards row), or ([], None): the set of
    the Cardmarket product it was matched to, in its own language, else, for an English product, its set's English
    one. A product in another language with no match has none: another language's set holds other cards."""
    from .models import CardmarketMatch

    matched_ok = (CardmarketMatch.Status.MATCHED, CardmarketMatch.Status.CONFIRMED)
    expansion = (CardmarketMatch.objects.filter(product=product, status__in=matched_ok)
                 .values_list("cardmarket__expansion_id", flat=True).first())
    row = CardmarketTopCards.objects.filter(pk=expansion).first() if expansion else None
    if row is None and not product.language and product.product_set_id:
        return top_cards_for_set(product.product_set, rate)
    return shown_cards(row, rate or latest_rate()), row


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
