"""
Pictures for the chase cards of Pokémon sets (the owner, 2 Dec 2026: "I want them there card images that can swiped
through like a deck"; he chose the free Pokémon TCG API from three sources).

The chase cards and their prices stay Cardmarket's (catalogue/cardmarket.py top_cards: each card named once, at its
dearest printing). This only finds each card's picture: our set is matched to the API's sets by its code ("PRE"), else
its name, and each card by its name among the set's cards. Where a name has several printings, the dearest by the API's
last Cardmarket price is taken, then the rarest: the API stopped keeping its prices up to date, so they only tell the
printings apart, never set a price. A card with no match shows without a picture.

* Pictures are saved here once (MEDIA_ROOT/cards/<card id>.webp, PICTURE_WIDTH wide, for a card tapped open, and
  <card id>-s.webp, THUMB_WIDTH wide, for the small deck) and served by the site, so a visitor never loads anything
  from the API, and the pictures saved keep working after it closes on 1 March 2027.
* The API often answers 500 or 502: each request is tried TRIES times.
* A set's cards are read once, and again each week while the set is new (NEW_FOR), when cards are still being added.
  A day's run is about one request a set with chase cards, well inside the 1,000 a day the API allows without a key.

Run with the Cardmarket read (import_cardmarket), which the reader starts each morning or from Crawler settings.
"""

import io
import logging
import re
import time
import unicodedata
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.utils import timezone
from PIL import Image

from .cardmarket import CardmarketError, fetch
from .models import CardmarketTopCards, PokemonCardSet, ProductSet

logger = logging.getLogger(__name__)

API = "https://api.pokemontcg.io/v2"
SETS_URL = f"{API}/sets?pageSize=250&select=id,name,ptcgoCode,releaseDate"
CARDS_URL = API + "/cards?q=set.id:{set_id}&pageSize=250&page={page}&select=id,name,number,rarity,images,cardmarket"
PICTURE_HOST = "images.pokemontcg.io"
TRIES = 5
WAIT_SECONDS = 3
NEW_FOR = timedelta(days=60)        # a set this new is read again each week (READ_AGAIN): cards are still added
READ_AGAIN = timedelta(days=7)
PICTURE_WIDTH = 500                 # sharp at a phone's width when tapped open, small to keep
THUMB_WIDTH = 160                   # the small cards in the deck, sharp on a phone's screen
MOST_PICTURES = 400                 # new pictures saved in one run at most; the rest the next morning
MAX_PIXELS = 4_000_000              # a card picture is about 750 by 1,050
FOLDER = "cards"
SAFE_ID = re.compile(r"^[a-z0-9][a-z0-9.-]{0,39}$")
# The printings of one card, rarest last, for the dearest when the API's prices do not tell them apart.
RARITY = ("common", "uncommon", "rare", "rare holo", "double rare", "ultra rare", "illustration rare",
          "special illustration rare", "hyper rare", "mega hyper rare")


class Fetched:
    """What one run did, for its line in the log and on Crawler settings."""

    def __init__(self):
        self.sets = 0        # our chase card lists looked at
        self.matched = 0     # cards given a picture
        self.missing = 0     # cards with no picture found
        self.saved = 0       # new pictures saved
        self.errors = []

    def line(self):
        found = f"Chase card pictures: {self.matched} of {self.matched + self.missing} cards in {self.sets} sets"
        return found + (f", {self.saved} new." if self.saved else ".")


def plain(text):
    """A card or set name for matching: lower case letters and digits only, accents and marks gone."""
    text = re.sub(r"[^\w']+", " ", (text or "").replace("\u2019", "'"))   # a dash parts words ("Mega Evolution—Delta Reign")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower().replace("'", "")).strip()


def read_json(url, read=fetch, sleep=time.sleep):
    """The API's answer at ``url``, tried TRIES times. Raises CardmarketError."""
    import json

    last = None
    for attempt in range(TRIES):
        try:
            return json.loads(read(url))
        except (CardmarketError, ValueError) as exc:
            last = exc
            if attempt < TRIES - 1:
                sleep(WAIT_SECONDS)
    raise CardmarketError(f"The Pokémon card list could not be read: {last}")


def refresh_sets(read=fetch, now=None, sleep=time.sleep):
    """Keep the API's list of sets (PokemonCardSet), their cards untouched. One request."""
    now = now or timezone.now()
    for item in read_json(SETS_URL, read, sleep).get("data") or []:
        set_id = str(item.get("id") or "")
        if not SAFE_ID.match(set_id):
            continue
        try:
            released = date.fromisoformat(str(item.get("releaseDate") or "").replace("/", "-"))
        except ValueError:
            released = None
        PokemonCardSet.objects.update_or_create(pk=set_id, defaults={
            "name": str(item.get("name") or "")[:120], "code": str(item.get("ptcgoCode") or "")[:20],
            "release_date": released, "seen_at": now})


def read_cards(card_set, read=fetch, now=None, sleep=time.sleep):
    """Read ``card_set``'s cards from the API and keep them on it. A request for every 250 cards."""
    now = now or timezone.now()
    cards, page = [], 1
    while True:
        answer = read_json(CARDS_URL.format(set_id=card_set.pk, page=page), read, sleep)
        for item in answer.get("data") or []:
            card_id = str(item.get("id") or "")
            image = str((item.get("images") or {}).get("large") or "")
            if not SAFE_ID.match(card_id) or urlsplit(image).hostname != PICTURE_HOST:
                continue
            trend = ((item.get("cardmarket") or {}).get("prices") or {}).get("trendPrice")
            cards.append({"id": card_id, "name": str(item.get("name") or "")[:120],
                          "number": str(item.get("number") or "")[:12], "rarity": str(item.get("rarity") or "")[:40],
                          "trend": trend if isinstance(trend, (int, float)) else None, "image": image})
        total = answer.get("totalCount") or 0
        if not answer.get("data") or page * 250 >= total:
            break
        page += 1
    card_set.cards, card_set.cards_read_at = cards, now
    card_set.save(update_fields=["cards", "cards_read_at"])


def due(card_set, now):
    """Whether ``card_set``'s cards should be read now: never read, or new and not read this week."""
    if card_set.cards_read_at is None:
        return True
    new = card_set.release_date is not None and now.date() - card_set.release_date <= NEW_FOR
    return new and now - card_set.cards_read_at >= READ_AGAIN


def sets_for(product_sets, card_sets):
    """The API's sets for some of our sets: those with the same code (a set and its classic collection share one),
    else the one whose name ours ends with ("Mega Evolution—Delta Reign" is Delta Reign)."""
    by_code = {}
    for card_set in card_sets:
        if card_set.code:
            by_code.setdefault(card_set.code.lower(), []).append(card_set)
    found = {}
    for product_set in product_sets:
        matched = by_code.get((product_set.code or "").lower(), [])
        if not matched:
            ours = plain(product_set.name)
            matched = [card_set for card_set in card_sets if plain(card_set.name)
                       and (ours == plain(card_set.name) or ours.endswith(" " + plain(card_set.name)))]
        for card_set in matched:
            found[card_set.pk] = card_set
    return list(found.values())


def rank(card):
    rarity = (card.get("rarity") or "").lower()
    return (card.get("trend") or 0, RARITY.index(rarity) if rarity in RARITY else 0)


def picture_for(name, cards):
    """The API card for a chase card's name among ``cards``: the dearest printing of that name, or None."""
    wanted = plain(name)
    same = [card for card in cards if plain(card["name"]) == wanted]
    return max(same, key=rank) if same else None


def picture_path(card_id):
    """Where a card's picture is kept, under MEDIA_ROOT, as the page names it."""
    return f"{FOLDER}/{card_id}.webp"


def thumb_path(picture):
    """The small picture kept beside a picture (picture_path)."""
    return picture[:-len(".webp")] + "-s.webp"


def save_picture(card, read=fetch):
    """Download a card's picture and keep it PICTURE_WIDTH wide as WebP. Raises CardmarketError."""
    data = read(card["image"])
    try:
        with Image.open(io.BytesIO(data)) as opened:
            if opened.width * opened.height > MAX_PIXELS:
                raise CardmarketError(f"The picture of {card['id']} is too large")
            picture = opened.convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise CardmarketError(f"The picture of {card['id']} could not be read") from exc
    target = Path(settings.MEDIA_ROOT) / picture_path(card["id"])
    target.parent.mkdir(parents=True, exist_ok=True)
    # The small one first: the large one is what says the card is done (run), so a cut short save is made again.
    for width, path in ((THUMB_WIDTH, Path(settings.MEDIA_ROOT) / thumb_path(picture_path(card["id"]))),
                        (PICTURE_WIDTH, target)):
        sized = picture
        if picture.width > width:
            sized = picture.resize((width, round(picture.height * width / picture.width)), Image.LANCZOS)
        partial = path.with_suffix(".part")
        sized.save(partial, "WEBP", quality=80, method=4)
        partial.replace(path)


def run(read=fetch, now=None, sleep=time.sleep, save=None):
    """Give each Pokémon set's chase cards their pictures (cards on CardmarketTopCards: "picture", "number",
    "rarity"). Returns Fetched. The API failing leaves the pictures found before."""
    now = now or timezone.now()
    save = save or (lambda card: save_picture(card, read))
    done = Fetched()
    rows = list(CardmarketTopCards.objects.filter(game__slug="pokemon"))
    if not rows:
        return done
    ours = {}
    for product_set in ProductSet.objects.filter(game__slug="pokemon", cardmarket_expansion__in=[r.pk for r in rows]):
        ours.setdefault(product_set.cardmarket_expansion, []).append(product_set)
    try:
        refresh_sets(read, now, sleep)
    except CardmarketError as exc:   # the sets kept before still serve
        done.errors.append(str(exc))
    card_sets = list(PokemonCardSet.objects.all())
    folder = Path(settings.MEDIA_ROOT)
    for row in rows:
        if row.pk not in ours:
            continue
        done.sets += 1
        cards = []
        for card_set in sets_for(ours[row.pk], card_sets):
            if due(card_set, now):
                try:
                    read_cards(card_set, read, now, sleep)
                except CardmarketError as exc:
                    done.errors.append(str(exc))
            cards += card_set.cards or []
        for chase in row.cards or []:
            for key in ("picture", "number", "rarity"):
                chase.pop(key, None)
            card = picture_for(chase.get("name"), cards)
            if card is None:
                done.missing += 1
                continue
            if not (folder / picture_path(card["id"])).exists():
                if done.saved >= MOST_PICTURES:
                    done.missing += 1
                    continue
                try:
                    save(card)
                    done.saved += 1
                except CardmarketError as exc:
                    done.errors.append(str(exc))
                    done.missing += 1
                    continue
            chase.update({"picture": picture_path(card["id"]), "number": card["number"], "rarity": card["rarity"]})
            done.matched += 1
        CardmarketTopCards.objects.filter(pk=row.pk).update(cards=row.cards)
    for error in done.errors[:3]:
        logger.warning("Chase card pictures: %s", error)
    return done
