"""
Pictures for the chase cards of the games other than Pokémon. The owner, 3 Dec 2026, of a Digimon card that opened as a
name on a plain card: "Need to know how many blanks we have and then work out how can fill them". Every game but
Pokémon was blank. Shown what each game could have, he chose the free sources, and asked "could we scrape the rest".

The chase cards and their prices stay Cardmarket's (catalogue/cardmarket.py top_cards). This only finds each card's
picture, from one source a game (SOURCES), saves it here once (card_pictures.save_picture: MEDIA_ROOT/cards/, a
large and a small WebP) and the site serves it, so a visitor loads nothing from elsewhere and a source is asked for a
picture once. Each source was asked by hand on 3 Dec 2026 and answered:

* **Magic: The Gathering**: Scryfall's API, which knows each card by Cardmarket's own number for it (the chase card's
  "id"), so the picture is that exact printing. It asks every request to say who is asking and what it accepts.
* **Yu-Gi-Oh!**: YGOPRODeck's API, by the card's name. Free "and always will be"; its rule is to "download and
  re-host the images yourself", which is what is done here.
* **One Piece**: the OPTCG API, by the card's code, which Cardmarket writes in its name ("Roronoa Zoro (OP01-001)").
  One person runs it and asks not to be flooded, so few are asked a run. Its newest set comes some weeks after the
  cards do, so a card it does not have is taken from the publisher's own card list, as Digimon's are.
* **Disney Lorcana**: LorcanaJSON's one file of every card, whose pictures are the official app's.
* **Star Wars: Unlimited**: SWU-DB's API, a set's cards a file.
* **Riftbound**: Riftcodex's API, every card over a few pages.
* **Digimon**: the publisher's own card list (world.digimoncard.com), by the card's code, the one way found. The fan
  site that has an API (digimoncard.io) keeps its pictures behind a check for automated visitors, which is not ours
  to get round; the publisher's picture files are served to anyone, with no such check and no robots file against it.
  One file a card, once, a few a run.
* **Dragon Ball**: the publisher's own card list for Fusion World cards, which Cardmarket names with their code. The
  older Masters cards have no code in their names and no free source knows them by name: they stay without one.

The pictures are the publishers' own, as Pokémon's are: a source only says where one is. Digimon's and One Piece's
carry the publisher's "SAMPLE" mark across the card, which is left as it is. Each game's files begin with its own
letters (lor-, swu-, rb-, op-, dgm-, dbs-, mtg-, ygo-), so a publisher or a source that asks for its pictures to come
down is answered by taking its source out of SOURCES and deleting those files from MEDIA_ROOT/cards/: its cards then
show as they did before, a name and a price in the list, and no deck.

Every source holds English printings. A product in another language says so under its chase cards
(web/views.py top_cards_context).

Which printing: a name can be several cards of a set (a plain one and a dearer alternate art). Where the source knows
the card by Cardmarket's number (Magic) there is no doubt. Elsewhere the chase card's place among Cardmarket's
printings of the name ("nth"), which follows the order they were added, picks the same place among the source's.

A card the source does not have is marked as looked for ("sought") and not asked about again for AGAIN_AFTER, so an
hourly run does not ask the same question for ever; a card the source could not be asked about waits for the next run
(catalogue/card_prices.py runs this each hour while any wait). A source that refuses us, or fails several times
running, is left alone for the rest of the run. At most a source's ``most`` new pictures a run, the newest sets first.
"""

import io
import json
import logging
import re
import time
import urllib.request
import zipfile
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit

from django.conf import settings
from django.utils import timezone

from . import card_pictures
from .card_pictures import PICTURES_DOWN_AFTER, REFUSALS, has_picture, in_order, picture_path, plain
from .cardmarket import MAX_BYTES, TIMEOUT, USER_AGENT, CardmarketError
from .models import CardmarketTopCards

logger = logging.getLogger(__name__)

VERSION = 1                          # of how these pictures are found: a card marked as not found is asked about again
AGAIN_AFTER = timedelta(days=7)      # a card the source did not have is asked about again after this long: new sets arrive
DOWN_AFTER = 4                       # answers in a row that could not be read: the source is left alone this run
SAME_SET = 0.5                       # the share of a list's names a source's set must hold to be taken as its set
NOT_THERE = ("HTTP 404", "HTTP 400")   # the source's way of saying it has no such card (YGOPRODeck answers 400)
CODE = re.compile(r"\(([A-Z]{1,4}\d{0,3}-\d{2,4})\)")   # a card's code in Cardmarket's name: (BT27-018), (OP01-001), (P-001)
VARIANT = re.compile(r"\s*\((?:[^()]*)\)\s*$")          # a source's note after a name: "(Signature)", "(Alternate Art)"


def fetch(url):
    """The file at ``url``, as bytes, saying who asks and that anything is accepted: Scryfall answers nothing without
    both. Raises CardmarketError, with ``why`` where there was an answer ("HTTP 404")."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json;q=0.9,*/*;q=0.8"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            data = response.read(MAX_BYTES + 1)
    except (OSError, ValueError) as exc:
        why = f"HTTP {exc.code}" if getattr(exc, "code", None) else exc.__class__.__name__
        error = CardmarketError(f"{url} could not be read: {why}")
        error.why = why
        raise error from exc
    if len(data) > MAX_BYTES:
        raise CardmarketError(f"{url} is larger than expected")
    return data


class Asker:
    """Asks one source, a pause after each answer. ``get`` gives the bytes, or None where the source says it has no
    such thing (NOT_THERE). A source that refuses us, or cannot be read DOWN_AFTER times running, is left alone for
    the rest of the run (``left``, why), and every question after that raises CardmarketError at once."""

    def __init__(self, read, sleep, pause, label):
        self.read, self.sleep, self.pause, self.label = read, sleep, pause, label
        self.failed = 0
        self.left = ""

    def get(self, url):
        if self.left:
            raise CardmarketError(self.left)
        try:
            data = self.read(url)
        except CardmarketError as exc:
            why = getattr(exc, "why", "") or exc.__class__.__name__
            if why in NOT_THERE:
                self.failed = 0
                self.sleep(self.pause)
                return None
            if why in REFUSALS:
                self.left = f"{self.label} refused us ({why}), so it was asked no more this run."
                raise CardmarketError(self.left) from exc
            self.failed += 1
            if self.failed >= DOWN_AFTER:
                self.left = f"{self.label} could not be read {DOWN_AFTER} times running ({why}), so it was asked no more this run."
            raise CardmarketError(f"{self.label} could not be read ({why}).") from exc
        self.failed = 0
        self.sleep(self.pause)
        return data

    def json(self, url):
        """The answer at ``url`` read from JSON, or None where the source has no such thing."""
        data = self.get(url)
        if data is None:
            return None
        try:
            return json.loads(data)
        except ValueError as exc:
            raise CardmarketError(f"{self.label} answered with something that is not its usual data.") from exc


def found(card_id, image, hosts, number="", rarity=""):
    """A source's card as save_picture takes it ({"id", "image", "number", "rarity"}), or None where its picture's
    address is not a secure one on one of the source's own ``hosts``: an address comes from outside."""
    address = urlsplit(str(image or ""))
    if not card_id or address.scheme != "https" or address.hostname not in hosts:
        return None
    return {"id": str(card_id)[:70], "image": str(image), "number": str(number or "")[:12], "rarity": str(rarity or "")[:40]}


def code_of(chase):
    """The card's code in Cardmarket's name for it, the last where there are two, or ""."""
    codes = CODE.findall(chase.get("name") or "")
    return codes[-1] if codes else ""


def place(chase, same):
    """Which of a source's printings of a name (``same``, in the order of their numbers) a chase card is: the one in
    its place among Cardmarket's ("nth"), else the first, the plain one."""
    nth = chase.get("nth")
    return same[nth - 1] if isinstance(nth, int) and 1 <= nth <= len(same) else same[0]


class Scryfall:
    """Magic: The Gathering. A card by Cardmarket's number for it: the exact printing."""

    game, label, hosts, pause, most = "magic-the-gathering", "Scryfall", ("cards.scryfall.io",), 0.12, 700
    URL = "https://api.scryfall.com/cards/cardmarket/{id}"

    def prepare(self, rows, ask):
        pass

    def find(self, chase, row, ask):
        if not isinstance(chase.get("id"), int):
            raise CardmarketError("Magic's chase cards have not been read since each was given Cardmarket's number.")
        card = ask.json(self.URL.format(id=chase["id"]))
        if not isinstance(card, dict):
            return []
        faces = card.get("card_faces") or [{}]
        images = card.get("image_uris") or (faces[0].get("image_uris") if isinstance(faces[0], dict) else None) or {}
        return [found(f"mtg-{chase['id']}", images.get("large") or images.get("normal"), self.hosts,
                      card.get("collector_number"), str(card.get("rarity") or "").capitalize())]


class YgoProDeck:
    """Yu-Gi-Oh! A card by its name; its first picture, the art the card is known by."""

    game, label, hosts, pause, most = "yu-gi-oh", "YGOPRODeck", ("images.ygoprodeck.com",), 0.25, 700
    URL = "https://db.ygoprodeck.com/api/v7/cardinfo.php?name={name}"

    def prepare(self, rows, ask):
        pass

    def find(self, chase, row, ask):
        answer = ask.json(self.URL.format(name=quote(chase.get("name") or "", safe="")))
        cards = answer.get("data") if isinstance(answer, dict) else None
        if not cards or not isinstance(cards[0], dict):
            return []
        images = cards[0].get("card_images") or [{}]
        return [found(f"ygo-{cards[0].get('id')}", images[0].get("image_url") if isinstance(images[0], dict) else "",
                      self.hosts)]


class Optcg:
    """One Piece. A card by its code, from the list its code says it is in (a set, a starter deck, the promos); the
    printing in the chase card's place, the plain one first. A card the API does not have yet (its newest set comes
    some weeks after the cards do: OP18 was not there on 3 Dec 2026) is taken from the publisher's own card list, a
    picture file a card as Digimon's are, its alternate arts the same code with _p1, _p2."""

    game, label, pause, most = "one-piece", "The OPTCG API", 0.6, 150
    hosts = ("optcgapi.com", "www.optcgapi.com", "en.onepiece-cardgame.com")
    URL = "https://optcgapi.com/api/{kind}/card/{code}/"
    OFFICIAL = "https://en.onepiece-cardgame.com/images/cardlist/card/{name}.png"

    def prepare(self, rows, ask):
        pass

    def find(self, chase, row, ask):
        code = code_of(chase)
        if not code:
            return []
        kind = "decks" if code.startswith("ST") else "promos" if code.startswith("P-") else "sets"
        cards = ask.json(self.URL.format(kind=kind, code=quote(code, safe="-")))
        cards = [card for card in cards if isinstance(card, dict) and card.get("card_image")] if isinstance(cards, list) else []
        if cards:
            card = place(chase, cards)
            return [found(f"op-{card.get('card_image_id') or code}", card["card_image"], self.hosts, code, card.get("rarity"))]
        nth = chase.get("nth") if isinstance(chase.get("nth"), int) else 1
        names = ([f"{code}_p{nth - 1}"] if nth > 1 else []) + [code]
        return [found(f"op-{name}", self.OFFICIAL.format(name=name), self.hosts, code) for name in names]


class Official:
    """A publisher's own card list, a picture file a card at an address made from its code. No list is read: the
    file is there or it is not."""

    pause, most = 1.0, 120

    def prepare(self, rows, ask):
        pass

    def addresses(self, code, nth):
        raise NotImplementedError

    def find(self, chase, row, ask):
        code = code_of(chase)
        if not code:
            return []
        nth = chase.get("nth") if isinstance(chase.get("nth"), int) else 1
        return [card for card in (found(f"{self.prefix}-{name}", address, self.hosts, code)
                                  for name, address in self.addresses(code, nth)) if card]


class DigimonOfficial(Official):
    """Digimon. The alternate arts are the same code with _P1, _P2: the chase card's place among Cardmarket's
    printings picks one, and the plain card stands in where that file is not there."""

    game, label, hosts, prefix = "digimon", "Digimon's official card list", ("world.digimoncard.com",), "dgm"
    URL = "https://world.digimoncard.com/images/cardlist/card/{name}.png"

    def addresses(self, code, nth):
        names = ([f"{code}_P{nth - 1}"] if nth > 1 else []) + [code]
        return [(name, self.URL.format(name=name)) for name in names]


class DragonBallOfficial(Official):
    """Dragon Ball Super: Fusion World, whose cards Cardmarket names with their code. A leader's picture is its
    front (_f)."""

    game, label, hosts, prefix = "dragon-ball", "Dragon Ball's official card list", ("www.dbs-cardgame.com",), "dbs"
    URL = "https://www.dbs-cardgame.com/fw/images/cards/card/en/{name}.webp"

    def addresses(self, code, nth):
        if not code.startswith(("FB", "FS", "FP", "SB")):
            return []
        names = ([f"{code}_p{nth - 1}"] if nth > 1 else []) + [code, f"{code}_f"]
        return [(name, self.URL.format(name=name)) for name in names]


class Catalogue:
    """A source that gives its cards as lists: all of them are read once a run (``cards``: [{"id", "name", "number",
    "rarity", "image", "set"}]), a chase card list's set is the source's set holding the most of its names, and a card
    is the printing of its name in that set, in its place by number; in any set where its own does not have it."""

    def __init__(self):
        self.cards = None

    def read(self, ask):
        raise NotImplementedError

    def prepare(self, rows, ask):
        if self.cards is None:
            cards = [card for card in self.read(ask) if card]
            self.by_set, self.by_name = {}, {}
            for card in cards:
                card["plain"] = plain(card["name"])
                self.by_set.setdefault(card["set"], {}).setdefault(card["plain"], []).append(card)
                self.by_name.setdefault(card["plain"], []).append(card)
            self.cards = cards
        self.set_of = {}
        for row in rows:
            names = {plain(chase.get("name")) for chase in row.cards or []} - {""}
            held = sorted(((len(names & set(cards)), key) for key, cards in self.by_set.items()), reverse=True)
            if held and names and held[0][0] >= SAME_SET * len(names) and (len(held) == 1 or held[1][0] < held[0][0]):
                self.set_of[row.pk] = held[0][1]

    def find(self, chase, row, ask):
        name = plain(chase.get("name"))
        same = self.by_set.get(self.set_of.get(row.pk), {}).get(name) or self.by_name.get(name) or []
        if not same:
            return []
        card = place(chase, sorted(same, key=in_order))
        return [{key: card[key] for key in ("id", "image", "number", "rarity")}]


class LorcanaJson(Catalogue):
    """Disney Lorcana. One zipped file of every card; a card's name is its name and version ("Stitch - Rock Star")."""

    game, label, hosts, pause, most = "lorcana", "LorcanaJSON", ("api.lorcana.ravensburger.com",), 0.5, 120
    URL = "https://lorcanajson.org/files/current/en/allCards.json.zip"

    def read(self, ask):
        data = ask.get(self.URL)
        try:
            with zipfile.ZipFile(io.BytesIO(data or b"")) as packed:
                inside = packed.infolist()[0]
                if inside.file_size > MAX_BYTES:
                    raise CardmarketError("LorcanaJSON's file is larger than expected")
                listed = json.loads(packed.read(inside)).get("cards") or []
        except (zipfile.BadZipFile, IndexError, ValueError, AttributeError) as exc:
            raise CardmarketError("LorcanaJSON's file could not be read.") from exc
        for card in listed:
            if isinstance(card, dict):
                card_set, number = str(card.get("setCode") or ""), str(card.get("number") or "")
                made = found(f"lor-{card_set}-{number}", (card.get("images") or {}).get("full"), self.hosts, number,
                             card.get("rarity"))
                if made and card.get("fullName"):
                    yield {**made, "name": str(card["fullName"]), "set": card_set}


class SwuDb(Catalogue):
    """Star Wars: Unlimited. The sets, then a set's cards a file; a card's name is its name and subtitle ("Yoda, A
    Disturbing Puzzle"). A foil is the same picture as the card it is a foil of, and is left out."""

    game, label, hosts, pause, most = "star-wars-unlimited", "SWU-DB", ("cdn.swu-db.com",), 0.5, 120
    SETS, CARDS = "https://api.swu-db.com/sets", "https://api.swu-db.com/cards/{set}"

    def read(self, ask):
        sets = ask.json(self.SETS)
        for item in sets if isinstance(sets, list) else []:
            set_id = str(item.get("setId") or "") if isinstance(item, dict) else ""
            if not re.fullmatch(r"[A-Za-z0-9]{2,8}", set_id):
                continue
            answer = ask.json(self.CARDS.format(set=set_id))
            for card in (answer.get("data") if isinstance(answer, dict) else None) or []:
                if not isinstance(card, dict) or "Foil" in str(card.get("VariantType") or ""):
                    continue
                name = ", ".join(part for part in (str(card.get("Name") or ""), str(card.get("Subtitle") or "")) if part)
                number = str(card.get("Number") or "")
                made = found(f"swu-{set_id}-{number}", card.get("FrontArt"), self.hosts, number, card.get("Rarity"))
                if made and name:
                    yield {**made, "name": name, "set": set_id}


class Riftcodex(Catalogue):
    """Riftbound. Every card over a few pages; a card's name without the note of which printing it is
    ("Vi - Piltover Enforcer (Signature)")."""

    game, label, hosts, pause, most = "riftbound", "Riftcodex", ("cmsassets.rgpub.io",), 0.5, 120
    URL = "https://api.riftcodex.com/cards?size=100&page={page}"
    PAGES = 40

    def read(self, ask):
        for page in range(1, self.PAGES + 1):
            answer = ask.json(self.URL.format(page=page))
            items = answer.get("items") if isinstance(answer, dict) else None
            for card in items or []:
                if not isinstance(card, dict):
                    continue
                number = str(card.get("collector_number") or "")
                made = found(f"rb-{card.get('riftbound_id') or card.get('id')}", (card.get("media") or {}).get("image_url"),
                             self.hosts, number, (card.get("classification") or {}).get("rarity"))
                if made and card.get("name"):
                    yield {**made, "name": VARIANT.sub("", str(card["name"])), "set": str((card.get("set") or {}).get("set_id") or "")}
            if not items or page >= int(answer.get("pages") or 0):
                break


# In the order they are gone through in a run: the games with few cards first, which are done in minutes, then the two
# with thousands, which take what is left of the run and the runs after it.
SOURCES = (LorcanaJson, SwuDb, Riftcodex, Optcg, DigimonOfficial, DragonBallOfficial, Scryfall, YgoProDeck)
GAMES = tuple(source.game for source in SOURCES)


class Fetched:
    """What one run did for one game."""

    def __init__(self, source):
        self.game, self.label = source.game, source.label
        self.sets = self.matched = self.missing = self.waiting = self.saved = 0
        self.said = ""

    def line(self):
        total = self.matched + self.missing + self.waiting
        line = f"Chase card pictures, {self.game} ({self.label}): {self.matched} of {total} cards in {self.sets} sets"
        line += f", {self.saved} new" if self.saved else ""
        return line + (f"; {self.waiting} still to fetch." if self.waiting else ".")


def sought_lately(chase, today):
    """Whether a card was looked for and not found lately enough, in the way cards are found now, to leave it be."""
    mark = str(chase.get("sought") or "")
    version, _, day = mark.partition(":")
    try:
        return version == str(VERSION) and today - date.fromisoformat(day) < AGAIN_AFTER
    except ValueError:
        return False


def needs_ids():
    """Whether Magic's chase cards were kept before each carried Cardmarket's number for it ("id"), which is how its
    picture is found: the prices are then read afresh first (card_prices.run)."""
    for row in CardmarketTopCards.objects.filter(game__slug=Scryfall.game).only("cards"):
        if any("id" not in chase for chase in row.cards or []):
            return True
    return False


def run(read=fetch, now=None, sleep=time.sleep, save=None, stop=None, until=None, clock=None, sources=SOURCES):
    """Give the other games' chase cards their pictures, a game at a time, the newest sets first. Returns [Fetched],
    one a game that has chase cards. ``stop`` and ``until`` (a time by ``clock``) end it early; what is not reached
    waits for the next run."""
    now = now or timezone.now()
    clock = clock or timezone.now
    save = save or (lambda card: card_pictures.save_picture(card, read))
    today = timezone.localdate(now)
    folder = Path(settings.MEDIA_ROOT)
    results = []

    def halted():
        return bool(stop and stop()) or (until is not None and clock() >= until)

    for kind in sources:
        rows = list(CardmarketTopCards.objects.filter(game__slug=kind.game).order_by("-expansion_id"))
        if not rows:
            continue
        source, done = kind(), Fetched(kind)
        ask = Asker(read, sleep, kind.pause, kind.label)
        done.sets = len(rows)
        todo = [row for row in rows if any(not has_picture(chase, folder) and not sought_lately(chase, today)
                                           for chase in row.cards or [])]
        ready, failed = bool(todo) and not halted(), 0
        if ready:
            try:
                source.prepare(todo, ask)
            except CardmarketError as exc:
                done.said, ready = str(exc), False
        for row in rows:
            changed = False
            for chase in row.cards or []:
                if has_picture(chase, folder):
                    done.matched += 1
                    continue
                if sought_lately(chase, today):
                    done.missing += 1
                    continue
                if (not ready or ask.left or done.saved >= kind.most or failed >= PICTURES_DOWN_AFTER or halted()):
                    done.waiting += 1
                    continue
                try:
                    cards = [card for card in source.find(chase, row, ask) if card]
                except CardmarketError as exc:
                    done.said = done.said or str(exc)
                    done.waiting += 1
                    continue
                kept = None
                for card in cards:
                    if (folder / picture_path(card["id"])).exists():
                        kept = card
                        break
                    try:
                        save(card)
                    except CardmarketError as exc:
                        # Not there (an alternate art the publisher has no file for): the next address is tried.
                        if getattr(exc, "why", "") in NOT_THERE:
                            continue
                        done.said = done.said or str(exc)
                        failed += 1
                        kept = False
                        break
                    done.saved += 1
                    failed = 0
                    sleep(kind.pause)
                    kept = card
                    break
                if kept is False:
                    done.waiting += 1
                    continue
                for key in card_pictures.PICTURE_KEYS + ("sought",):
                    chase.pop(key, None)
                if kept is None:
                    chase["sought"] = f"{VERSION}:{today.isoformat()}"
                    done.missing += 1
                else:
                    chase.update({key: value for key, value in (("picture", picture_path(kept["id"])),
                                                                ("number", kept["number"]), ("rarity", kept["rarity"]))
                                  if value})
                    done.matched += 1
                changed = True
            if changed:
                CardmarketTopCards.objects.filter(pk=row.pk).update(cards=row.cards)
        done.said = ask.left or done.said
        if done.said:
            logger.warning("Chase card pictures, %s: %s", kind.game, done.said)
        results.append(done)
    return results
