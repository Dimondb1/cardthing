"""
Pictures for the chase cards of Pokémon sets (the owner, 2 Dec 2026: "I want them there card images that can swiped
through like a deck"; he chose the free Pokémon TCG API from three sources). The other games' are found by
catalogue/card_sources.py, each from a source of its own, and saved by save_picture here.

The chase cards and their prices stay Cardmarket's (catalogue/cardmarket.py top_cards: each card named once, at its
dearest printing, with which printing of that name it is). This only finds each card's picture.

* **The card lists** come from the API's own open data files (github.com/PokemonTCG/pokemon-tcg-data: sets/en.json and
  one file of cards a set), not from the API itself. The API answered two requests in three with a 500 or 502 when
  measured, and on the owner's server its card lists failed for the first three sets asked, five tries each, while the
  files answer at once. The API closes on 1 March 2027; the files were still kept up then (Delta Reign, 8 Nov 2026).
* **Which set**: ours is matched to the data's by its code ("PRE"), else its name.
* **Which printing**: a card's name can be on four cards of a set (a Double Rare at £3 and a Special Illustration Rare
  at £190). Cardmarket lists a set's cards in the order of their numbers, so the dearest one's place among its
  printings of the name (CardmarketTopCards "nth" of "of") is its place among the data's, by number. Where the two
  do not line up, the rarest printing is taken (RARITY), then the highest number.
* **The pictures** are saved here once (MEDIA_ROOT/cards/<card>.webp, PICTURE_WIDTH wide, for a card tapped open, and
  <card>-s.webp, THUMB_WIDTH wide, for the small deck) and served by the site, so a visitor never loads anything from
  elsewhere. They come from the two hosts the data names (PICTURE_HOSTS): the API's own, and for the newest sets its
  successor's, Scrydex, whose guidance is to download card images and host them yourself.
* **Sets in another language** (Cardmarket lists Japanese and some Chinese sets; a Korean product shows the Japanese
  set's cards, cardmarket.chase_cards_for): the data has English cards only, so each chase card has the picture of
  the English printing of the same card (the owner, 2 Dec 2026, chose that over plain cards). The English set is the
  one holding the most of the list's names, SAME_SET of them at least and more than any other. A Chinese or
  Japanese set often holds the cards of two or three English ones instead (Primordial Arts - Overgrow is Battle Styles
  and Chilling Reign), so with no one set, each card is found among the few English sets of one time that hold several
  of the names (english_family); a card none of them has stays plain. Such a card is marked "english" and keeps no number or rarity, which are the English card's.
* The newest sets first: they are the ones people look at. At most MOST_PICTURES new pictures a run.
* A file that cannot be read is tried TRIES times, and the sets still unread at the end are gone through once more.
  A source that refuses us (429, 403) or fails DOWN_AFTER files running is left alone for the rest of the run. What is
  left is "waiting": the card prices read (catalogue/card_prices.py) runs this again each hour until nothing waits.
* The Cardmarket read keeps a card's picture from one day to the next, and a card keeps the picture it has while its
  set's cards cannot be read.
"""

import io
import json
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

from .cardmarket import CardmarketError, abroad, fetch
from .models import CardmarketTopCards, PokemonCardSet, ProductSet

logger = logging.getLogger(__name__)

VERSION = 5                         # of how pictures are found: a change looks for them all again (card_prices.due)
DATA = "https://raw.githubusercontent.com/PokemonTCG/pokemon-tcg-data/master"
SETS_URL = f"{DATA}/sets/en.json"
CARDS_URL = DATA + "/cards/en/{set_id}.json"
PICTURE_HOSTS = ("images.pokemontcg.io", "images.scrydex.com")
TRIES = 4
WAIT_SECONDS = 2                    # after a failed try, and this much longer after each one more
PAUSE_SECONDS = 0.2                 # between files that were read
REFUSALS = ("HTTP 401", "HTTP 403", "HTTP 429")   # told not to ask: nothing more is asked this run
DOWN_AFTER = 3                      # files in a row that cannot be read: the source is down, so nothing more this run
PICTURES_DOWN_AFTER = 5             # and pictures in a row that cannot be downloaded
NEW_FOR = timedelta(days=60)        # a set this new is read again each week (READ_AGAIN): cards are still added
READ_AGAIN = timedelta(days=7)
PICTURE_WIDTH = 500                 # sharp at a phone's width when tapped open, small to keep
THUMB_WIDTH = 160                   # the small cards in the deck, sharp on a phone's screen
MOST_PICTURES = 500                 # new pictures saved in one run at most; the rest the next hour
MAX_PIXELS = 4_000_000              # a card picture is about 750 by 1,050
FAMILY_LEAST = 3                    # names the leading set of a family must hold (english_family),
FAMILY_EACH = 2                     # and each other set of it,
FAMILY_MOST = 5                     # of this many sets at most,
FAMILY_TIME = timedelta(days=550)   # released this near the leading one: a name comes back in other years, another card
SAME_SET = 0.7                      # the share of another language's chase cards an English set must hold to be its twin
FOLDER = "cards"
SAFE_ID = re.compile(r"^[a-z0-9][a-z0-9.-]{0,39}$")   # a set's id, which goes into an address
# The printings of one card, dearest last as a rule, for when Cardmarket's order does not place it. On Cardmarket,
# 2 Dec 2026, Mega Dragonite ex's Special Illustration Rare sold for more than its Mega Hyper Rare, and Pikachu ex's
# for four times its gold Hyper Rare.
RARITY = ("common", "uncommon", "rare", "promo", "rare holo", "double rare", "rare holo ex", "rare holo gx",
          "rare holo v", "rare holo vmax", "rare holo vstar", "ultra rare", "rare ultra", "mega attack rare",
          "illustration rare", "trainer gallery rare holo", "rare rainbow", "hyper rare", "rare secret",
          "mega hyper rare", "special illustration rare")
PICTURE_KEYS = ("picture", "number", "rarity", "english")


class Fetched:
    """What one run did, for its line in the log and on Crawler settings."""

    def __init__(self):
        self.sets = 0        # our chase card lists
        self.matched = 0     # cards with a picture
        self.missing = 0     # cards the data has no picture for: its set or the card is not in it
        self.waiting = 0     # cards whose picture may yet be found: a file or picture failed, or the run's limit came
        self.saved = 0       # new pictures saved
        self.errors = []
        self.said = ""       # why the run left the source alone, or the first thing that went wrong
        self.pictures_failed = 0   # downloads failed in a row

    def line(self):
        total = self.matched + self.missing + self.waiting
        found = f"Chase card pictures: {self.matched} of {total} cards in {self.sets} sets"
        found += f", {self.saved} new" if self.saved else ""
        return found + (f"; {self.waiting} still to fetch." if self.waiting else ".")


class Source:
    """Reads the data files: each tried TRIES times, waiting longer after each failure, and nothing more asked for the
    rest of the run once the source refuses us or fails DOWN_AFTER files running (``left``, why)."""

    def __init__(self, read=fetch, sleep=time.sleep):
        self.read, self.sleep = read, sleep
        self.failed = 0
        self.left = ""

    def json(self, url):
        """The file at ``url``, as read from JSON. Raises CardmarketError."""
        if self.left:
            raise CardmarketError(self.left)
        why = ""
        for attempt in range(TRIES):
            try:
                answer = json.loads(self.read(url))
            except (CardmarketError, ValueError) as exc:
                why = getattr(exc, "why", "") or exc.__class__.__name__
                if why in REFUSALS:
                    self.left = f"The card lists refused us ({why}), so no more was asked this run."
                    raise CardmarketError(self.left) from exc
                if why == "HTTP 404":
                    break   # not there: asking again will not find it, and it says nothing of the rest
                if attempt < TRIES - 1:
                    self.sleep(WAIT_SECONDS * (attempt + 1))
                continue
            self.failed = 0
            self.sleep(PAUSE_SECONDS)
            return answer
        if why != "HTTP 404":
            self.failed += 1
            if self.failed >= DOWN_AFTER:
                self.left = f"The card lists failed {DOWN_AFTER} files running ({why}), so no more was asked this run."
        raise CardmarketError(f"A card list could not be read ({why}).")


def plain(text):
    """A card or set name for matching: lower case letters and digits only, accents and marks gone."""
    text = re.sub(r"[^\w']+", " ", (text or "").replace("’", "'"))   # a dash parts words ("Mega Evolution—Delta Reign")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", text.lower().replace("'", "")).strip()


def refresh_sets(source, now=None):
    """Keep the data's list of sets (PokemonCardSet), their cards untouched. One file."""
    now = now or timezone.now()
    listed = source.json(SETS_URL)
    for item in listed if isinstance(listed, list) else []:
        if not isinstance(item, dict):
            continue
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


def read_cards(card_set, source, now=None):
    """Read ``card_set``'s cards from its data file and keep them on it. One file."""
    now = now or timezone.now()
    listed = source.json(CARDS_URL.format(set_id=card_set.pk))
    cards = []
    for item in listed if isinstance(listed, list) else []:
        if not isinstance(item, dict):
            continue
        card_id = str(item.get("id") or "")[:60]
        image = str((item.get("images") or {}).get("large") or "")
        address = urlsplit(image)
        if not card_id or address.scheme != "https" or address.hostname not in PICTURE_HOSTS:
            continue
        cards.append({"id": card_id, "name": str(item.get("name") or "")[:120],
                      "number": str(item.get("number") or "")[:12], "rarity": str(item.get("rarity") or "")[:40],
                      "image": image})
    card_set.cards, card_set.cards_read_at = cards, now
    card_set.save(update_fields=["cards", "cards_read_at"])


def due(card_set, now):
    """Whether ``card_set``'s cards should be read now: never read, read with none found, kept from the API (its
    cards carried its last price, and none of the newest sets' pictures), or new and not read this week."""
    if card_set.cards_read_at is None or not card_set.cards or "trend" in card_set.cards[0]:
        return True
    new = card_set.release_date is not None and now.date() - card_set.release_date <= NEW_FOR
    return new and now - card_set.cards_read_at >= READ_AGAIN


def sets_for(product_sets, card_sets):
    """The data's sets for some of our sets: those with the same code (a set and its classic collection share one),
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


def in_order(card):
    """A card's place in its set by its number: 57 before 238, and those with letters first (TG12, GG35) after."""
    number = card.get("number") or ""
    return (0 if number[:1].isdigit() else 1, int(re.sub(r"\D", "", number) or 0), number)


def rank(card):
    """How dear a printing is likely to be, where Cardmarket's order does not say: its rarity, then its place in the
    set (a set's special printings are numbered last)."""
    rarity = (card.get("rarity") or "").lower().replace("_", " ")
    return (RARITY.index(rarity) if rarity in RARITY else -1, in_order(card))


def picture_for(chase, cards):
    """The data's card for a chase card (a CardmarketTopCards card) among ``cards``, or None: of the cards of its
    name, the one in its place by number ("nth") where Cardmarket lists as many printings as the data ("of") or
    more, its extra ones being versions added later; else the rarest."""
    wanted = plain(chase.get("name"))
    same = sorted((card for card in cards if plain(card["name"]) == wanted), key=in_order)
    if not same:
        return None
    nth, of = chase.get("nth"), chase.get("of")
    if isinstance(nth, int) and isinstance(of, int) and 1 <= nth <= len(same) <= of:
        return same[nth - 1]
    return max(same, key=rank)


def picture_path(card_id):
    """Where a card's picture is kept, under MEDIA_ROOT, as the page names it. The card's id in the data in lower
    case, with anything but letters, digits and dashes written as its code (ex10-? is ex10-_3f): ids come from outside
    and become a file's name."""
    safe = re.sub(r"[^a-z0-9-]", lambda found: f"_{ord(found.group()):x}", card_id.lower())
    return f"{FOLDER}/{safe[:80]}.webp"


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


def has_picture(chase, folder):
    return bool(chase.get("picture")) and (folder / chase["picture"]).exists()


def standing():
    """How the chase cards' pictures stand in every game: [{"game": its name, "sets", "cards", "pictured", "blank"}]
    over every list kept (CardmarketTopCards), the game with the most blank cards first. A card has its picture when
    the file is there, as a page would show it. One query. The owner, 3 Dec 2026, of a Digimon card opened blank:
    "Need to know how many blanks we have and then work out how can fill them"."""
    folder = Path(settings.MEDIA_ROOT)
    found = {}
    for row in CardmarketTopCards.objects.select_related("game").only("cards", "game__name"):
        cards = [chase for chase in row.cards or [] if chase.get("name")]
        if not cards:
            continue
        game = found.setdefault(row.game_id, {"game": row.game.name, "sets": 0, "cards": 0, "pictured": 0})
        game["sets"] += 1
        game["cards"] += len(cards)
        game["pictured"] += sum(1 for chase in cards if has_picture(chase, folder))
    rows = [{**game, "blank": game["cards"] - game["pictured"]} for game in found.values()]
    return sorted(rows, key=lambda row: (-row["blank"], row["game"]))


def unplaced():
    """Whether Pokémon chase cards kept before each said which printing it is ("nth") are still there: the prices
    are then read afresh before the pictures are looked for (card_prices.run)."""
    for row in CardmarketTopCards.objects.filter(game__slug="pokemon").only("cards"):
        if any("nth" not in chase for chase in row.cards or []):
            return True
    return False


def card_names(card_sets):
    """{a set's id: its cards' names, as plain() writes them}, worked out once for english_twin."""
    return {card_set.pk: {plain(card["name"]) for card in card_set.cards or []} for card_set in card_sets}


def english_twin(row, card_sets, names_of):
    """The data's set a chase card list in another language shares its cards with: the one holding the most of its
    names (``names_of``, card_names), SAME_SET of them at least and more than any other set. None where no set stands
    out: a wrong one would show another card of the same name."""
    names = {plain(chase.get("name")) for chase in row.cards or []} - {""}
    if not names:
        return None
    held = sorted(((len(names & names_of[card_set.pk]), card_set.pk) for card_set in card_sets), reverse=True)
    if not held or held[0][0] < SAME_SET * len(names) or (len(held) > 1 and held[1][0] == held[0][0]):
        return None
    return next(card_set for card_set in card_sets if card_set.pk == held[0][1])


def english_family(row, card_sets, names_of):
    """The English sets that share out a chase card list in another language, the one holding the most of its names
    first and promos last: those with FAMILY_EACH of them at least, released within FAMILY_TIME of the first, which
    has FAMILY_LEAST and the time that holds the most. [] where no set has. Then the sets of that time that alone have a name none of those has."""
    names = {plain(chase.get("name")) for chase in row.cards or []} - {""}

    def held(card_set):
        return len(names & names_of[card_set.pk])

    def promo(card_set):
        return "promo" in card_set.name.lower()

    dated = [card_set for card_set in card_sets if card_set.release_date]
    several = sorted((card_set for card_set in dated if held(card_set) >= FAMILY_EACH),
                     key=lambda card_set: (promo(card_set), -held(card_set), card_set.pk))

    def around(lead):
        """The sets with several of the names released near ``lead``, in order, it first."""
        near = [card_set for card_set in several if abs(card_set.release_date - lead.release_date) <= FAMILY_TIME]
        return [lead] + [card_set for card_set in near if card_set is not lead]

    def covered(lead):
        return len(names & set().union(*(names_of[card_set.pk] for card_set in around(lead) if not promo(card_set))))

    leads = [card_set for card_set in several if held(card_set) >= FAMILY_LEAST and not promo(card_set)]
    if not leads:
        return []
    # The time whose sets hold the most of the names between them: one set of another year may hold as many itself.
    lead = max(leads, key=lambda card_set: (covered(card_set), held(card_set)))
    family = around(lead)[:FAMILY_MOST]
    near = [card_set for card_set in dated if abs(card_set.release_date - lead.release_date) <= FAMILY_TIME]
    for name in sorted(names - set().union(*(names_of[card_set.pk] for card_set in family))):
        having = [card_set for card_set in near if name in names_of[card_set.pk]]
        if len(having) == 1:
            family.append(having[0])
    return family


def give_pictures(row, product_sets, card_sets, sets_known, done, now, source, save, halted, twins=()):
    """Give one chase card list (a CardmarketTopCards row) its pictures and keep it: from our sets' own sets in the
    data (``product_sets``), or, for a list in another language, from ``twins``, the English set with the same cards
    or the few that share them, a card from the first that has it.
    Returns (matched, missing, waiting, whether a set's cards could not be read)."""
    folder = Path(settings.MEDIA_ROOT)
    cards, each, failed = [], [], False
    for card_set in twins or sets_for(product_sets, card_sets):
        if due(card_set, now):
            try:
                read_cards(card_set, source, now)
            except CardmarketError as exc:
                if str(exc) not in done.errors:
                    done.errors.append(str(exc))
                failed = failed or not card_set.cards   # an older list still serves
        each.append([card for card in card_set.cards or [] if "image" in card])
        cards += each[-1]
    # Nothing to match against, and it may yet come: the set list or this set's cards could not be read.
    unknown = not cards and (failed or not sets_known)
    matched = missing = waiting = 0
    for chase in row.cards or []:
        if unknown:
            # Keep the picture it has; without one it waits.
            if has_picture(chase, folder):
                matched += 1
            else:
                waiting += 1
            continue
        found = (picture_for(chase, own) for own in (each if twins else [cards]))
        card = next((card for card in found if card is not None), None)
        if card is None:
            for key in PICTURE_KEYS:
                chase.pop(key, None)
            missing += 1
            continue
        if not (folder / picture_path(card["id"])).exists():
            if done.saved >= MOST_PICTURES or done.pictures_failed >= PICTURES_DOWN_AFTER or halted():
                waiting += 1
                continue
            try:
                save(card)
                done.saved += 1
                done.pictures_failed = 0
            except CardmarketError as exc:
                done.errors.append(str(exc))
                done.pictures_failed += 1
                waiting += 1
                continue
        for key in PICTURE_KEYS:
            chase.pop(key, None)
        if twins:
            chase.update({"picture": picture_path(card["id"]), "english": True})
        else:
            chase.update({"picture": picture_path(card["id"]), "number": card["number"], "rarity": card["rarity"]})
        matched += 1
    CardmarketTopCards.objects.filter(pk=row.pk).update(cards=row.cards)
    return matched, missing, waiting, failed


def run(read=fetch, now=None, sleep=time.sleep, save=None, stop=None, until=None, clock=None):
    """Give each Pokémon set's chase cards their pictures (cards on CardmarketTopCards: "picture", "number",
    "rarity"), the newest sets first. Returns Fetched. ``stop`` (asked between sets and pictures) and ``until`` (a time
    by ``clock``) end it early; what is not reached waits for the next run. The source failing leaves the pictures
    found before."""
    now = now or timezone.now()
    clock = clock or timezone.now
    save = save or (lambda card: save_picture(card, read))
    done = Fetched()
    rows = {row.pk: row for row in CardmarketTopCards.objects.filter(game__slug="pokemon")}
    ours = {}
    for product_set in ProductSet.objects.filter(game__slug="pokemon", cardmarket_expansion__in=list(rows)):
        ours.setdefault(product_set.cardmarket_expansion, []).append(product_set)
    # A Chinese or Japanese set we have as a set of our own ("Eevee Heroes") is in no English data under its name: it is
    # looked for as the others are.
    game = next((row.game for row in rows.values()), None)
    away = abroad(game) if game is not None else set()
    ours = {expansion: product_sets for expansion, product_sets in ours.items() if expansion not in away}
    # The lists that are no set of ours: another language's (Japanese, Chinese), reached through matched products.
    others = sorted((expansion for expansion in rows if expansion not in ours), reverse=True)
    if not rows:
        return done

    def halted():
        return bool(stop and stop()) or (until is not None and clock() >= until)

    def newest(expansion):
        released = [product_set.release_date for product_set in ours[expansion] if product_set.release_date]
        return (max(released) if released else date.min, expansion)

    order = sorted(ours, key=newest, reverse=True)
    source = Source(read, sleep)
    sets_known = True
    try:
        refresh_sets(source, now)
    except CardmarketError as exc:   # the sets kept before still serve
        done.errors.append(str(exc))
        sets_known = PokemonCardSet.objects.exists()
    card_sets = list(PokemonCardSet.objects.all())
    folder = Path(settings.MEDIA_ROOT)
    counts, again = {}, []
    for expansion in order:
        row = rows[expansion]
        if halted():
            have = sum(1 for chase in row.cards or [] if has_picture(chase, folder))
            counts[expansion] = (have, 0, len(row.cards or []) - have)
            continue
        *counts[expansion], failed = give_pictures(row, ours[expansion], card_sets, sets_known, done, now, source, save,
                                                   halted)
        if failed:
            again.append(expansion)
    # Once more through the sets whose cards could not be read, unless the source was left alone.
    for expansion in again:
        if halted() or source.left:
            break
        *counts[expansion], _failed = give_pictures(rows[expansion], ours[expansion], card_sets, sets_known, done, now,
                                                    source, save, halted)
    if others:
        # Another language's lists are matched against every English set, so each set's cards are read first, the
        # newest sets first: all of them the first time (about a minute), then only the new.
        for card_set in sorted(card_sets, key=lambda card_set: card_set.release_date or date.min, reverse=True):
            if halted() or source.left:
                break
            if due(card_set, now):
                try:
                    read_cards(card_set, source, now)
                except CardmarketError as exc:
                    if str(exc) not in done.errors:
                        done.errors.append(str(exc))
        known = [card_set for card_set in card_sets if card_set.cards]
        whole = sets_known and not source.left and len(known) == len(card_sets)
        names_of = card_names(known)
        for expansion in others:
            row = rows[expansion]
            twin = english_twin(row, known, names_of) if not halted() else None
            twins = [twin] if twin is not None else [] if halted() else english_family(row, known, names_of)
            if not twins:
                # No twin among the sets read: final once every set was, else it may yet be found.
                have = sum(1 for chase in row.cards or [] if has_picture(chase, folder))
                rest = len(row.cards or []) - have
                counts[expansion] = (have, rest, 0) if whole and not halted() else (have, 0, rest)
                continue
            *counts[expansion], _failed = give_pictures(row, [], card_sets, sets_known, done, now, source, save, halted,
                                                        twins=twins)
    done.sets = len(order) + len(others)
    done.matched = sum(count[0] for count in counts.values())
    done.missing = sum(count[1] for count in counts.values())
    done.waiting = sum(count[2] for count in counts.values())
    if done.pictures_failed >= PICTURES_DOWN_AFTER:
        done.said = (f"{PICTURES_DOWN_AFTER} pictures running could not be downloaded, so no more were this run: "
                     f"{done.errors[-1]}")
    else:
        done.said = source.left or (done.errors[0] if done.errors else "")
    for error in done.errors[:3]:
        logger.warning("Chase card pictures: %s", error)
    return done
