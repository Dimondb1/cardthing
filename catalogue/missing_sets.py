"""
Sets the site lacks for its Japanese, Chinese, Korean and other Asian products: the products whose name carries one
set code that no set of their language on the site has, grouped by game, language and code, each with a set name
offered from the names the shops use, for the owner to check and add in Admin (web/missing_sets.py). The hourly filing
(releases.attach_sets) then files the products, and adding a set files its own products at once.

The owner's Catalogue quality log, 14 Dec 2026, counted 389 Japanese, 207 Simplified Chinese, 102 Korean and 79
Traditional Chinese products left under no set for want of their set, and asked "why dont we get this number down?". He
chose to add the missing sets from the codes and names shops use, seeing the list first.

Nothing is added without the owner: a name worked out from shops' product names is a suggestion (offered_name), shown
with the other names shops use, and he can change it before adding. Each group says how many of its products the set
would file (would_file, the filing's own rules with every offered set in place), and a group whose set would file
none is not offered. A name already a set of the game is offered as giving that set the code, when it has none.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

from django.db.models import Exists, OuterRef
from django.utils import timezone

from . import languages
from .matching import set_codes
from .models import Game, Listing, Product, ProductSet

# The languages whose sets come from the shops' names: Asian editions, which no release source the site reads lists.
LANGUAGES = (languages.JAPANESE, languages.CHINESE, languages.SIMPLIFIED, languages.TRADITIONAL, languages.KOREAN,
             "th", "id")
EXAMPLES = 6

# Words taken out of a product's name to leave its set's: what kind of product it is, how many packs, the language,
# the game, and words shops add.
EXTRA_KINDS = (
    "high class pack", "high class", "special set", "deck build box", "build box", "gift box", "premium box",
    "enhanced expansion pack", "expansion pack", "strengthening expansion pack", "concept pack", "jumbo pack",
    "jumbo booster pack", "jumbo booster box", "jumbo", "slim booster box", "slim booster pack", "slim booster", "slim",
    "standard booster pack", "standard booster box", "standard booster", "standard", "attache briefcase", "briefcase",
    "blister set", "blister", "starter deck", "starter set", "start deck", "battle deck", "booster display",
    "display box", "display", "booster box", "booster pack", "booster packs", "booster", "boosters", "box", "boxes",
    "pack", "packs", "packet", "sealed case", "case", "sealed", "no shrink", "shrink wrapped", "shrink", "new",
    "1st edition", "first edition", "1st print", "unlimited", "sealed product", "tcg", "ccg", "card game",
    "trading card game", "cards", "card",
)
GAME_WORDS = re.compile(r"(?<![\w-])(?:pok[eé]mon|one piece|dragon ?ball(?: super)?|digimon|union arena|weiss schwarz|"
                        r"yu-?gi-?oh!?|cardfight!{0,2}\s*vanguard|vanguard|lorcana|disney|vg|cfv|dbs)(?![\w-])", re.I)
# The letter a Chinese, Thai or Indonesian edition puts after the Japanese set's code ("csv9 C", "m6a F", "S8b T").
EDITION_LETTER = {languages.SIMPLIFIED: "c", languages.CHINESE: "c", languages.TRADITIONAL: "f", "th": "t", "id": "i"}
COUNTS = re.compile(r"(?<![\w-])(?:x\s*)?\d{1,3}\s*(?:x\s*)?(?:packs?|cards?|boosters?|tins?|boxes)(?![\w-])", re.I)
LANGUAGE_NAMES = re.compile(
    r"(?<![\w-])(?:simplified|traditional|s|t)?[\s-]?(?:chinese)(?![\w-])|(?<![\w-])(?:japanese|japan|jpn?|korean|kor|"
    r"thai|indonesian|chs|cht|cn|asian?|edition|version|ver\.?)(?![\w-])", re.I)
PUNCTUATION = re.compile(r"[()\[\]{}*|/,:;\"]+|(?<!\w)[-–](?!\w)|\s[-–]\s")


def kind_words():
    from .classify import TYPES

    phrases = {phrase for _kind, words in TYPES for phrase in words} | set(EXTRA_KINDS)
    return re.compile(r"(?<![\w-])(?:" + "|".join(re.escape(p) for p in sorted(phrases, key=len, reverse=True))
                      + r")(?![\w-])", re.I)


def code_spelling(code, names):
    """The code as the shops write it most often ("SV4a" for "sv4a"), else as given."""
    found = Counter()
    for name in names:
        for token in re.findall(r"[A-Za-z0-9]+(?:[-.][A-Za-z0-9]+)*", name):
            if re.sub(r"[-.]", "", token).lower() == re.sub(r"[-.]", "", code).lower():
                found[token] += 1
    return found.most_common(1)[0][0] if found else code


def without_code(name, code, language=""):
    """The name with the set code taken out, however the shop wrote it ("sv4a", "SV4a"), with the letter an edition
    adds after it ("csv9 C", "m6a F")."""
    letters = [re.escape(ch) for ch in re.sub(r"[-.\s]", "", code)]
    letter = EDITION_LETTER.get(language)
    after = rf"(?:[\s-]?{letter})?" if letter else ""
    pattern = r"(?<![A-Za-z0-9])" + r"[\s.-]?".join(letters) + after + r"(?![A-Za-z0-9])"
    return re.sub(pattern, " ", name, flags=re.I)


def set_words(name, code, kinds, language=""):
    """What is left of a product's name for its set's name, in the shop's own spelling, or ''."""
    text = without_code(name, code, language)
    for pattern in (COUNTS, kinds, LANGUAGE_NAMES, GAME_WORDS):
        text = pattern.sub(" ", text)
    text = PUNCTUATION.sub(" ", text)
    text = " ".join(text.split()).strip(" -–&+.")
    return text if re.search(r"[A-Za-z0-9]{2}", text) else ""


def offered_name(names, code, language, kinds=None):
    """(the set name offered, the other names shops use): the commonest set words among ``names``, longer first on a
    tie, with the language after it in brackets ("Shiny Treasure ex (Japanese)")."""
    kinds = kinds or kind_words()
    counted = Counter()
    spelt = {}
    for name in names:
        words = set_words(name, code, kinds, language)
        if words:
            counted[words.lower()] += 1
            spelt.setdefault(words.lower(), words)
    ranked = sorted(counted, key=lambda key: (-counted[key], -len(key), key))
    if not ranked:
        return "", []
    suffix = f" ({languages.name(language)})"
    best = spelt[ranked[0]]
    return best + suffix, [spelt[key] for key in ranked[1:4]]


@dataclass
class Missing:
    game: Game
    language: str
    code: str              # set_codes' spelling, the group's key
    shown_code: str = ""   # as shops write it, what the set is given
    products: list = field(default_factory=list)   # (pk, name, priced)
    name: str = ""
    others: list = field(default_factory=list)
    would_file: int = 0
    existing: ProductSet | None = None

    @property
    def key(self):
        return f"{self.game.slug}|{self.language}|{self.code}"

    @property
    def priced(self):
        return sum(1 for _pk, _name, priced in self.products if priced)

    @property
    def language_name(self):
        return languages.name(self.language)

    @property
    def examples(self):
        return [name for _pk, name, _priced in sorted(self.products, key=lambda row: (not row[2], row[1]))][:EXAMPLES]

    @property
    def can_add(self):
        return self.would_file > 0 and (self.existing is None or not self.existing.code)


def missing(now=None):
    """Every set the site lacks for its Asian products, the most products with a price first: [Missing]. A few queries
    a game."""
    from . import releases

    now = now or timezone.now()
    today = releases.local_today(now)
    kinds = kind_words()
    found = []
    priced = Exists(Listing.objects.buyable().filter(product=OuterRef("pk")))
    for game in Game.objects.all():
        groups = {}
        rows = (Product.objects.filter(game=game, is_active=True, product_set__isnull=True)
                .annotate(priced=priced).values_list("pk", "name", "priced"))
        rules = None
        for pk, name, has_price in rows:
            language = languages.language_of(name, game.slug)
            if language not in LANGUAGES:
                continue
            codes = set_codes(name, game.slug)
            if len(codes) != 1:
                continue
            if rules is None:
                rules, _listed = releases.filing_rules(game, today)
            chosen, why = releases.choose_set_why(name, rules, game.slug) if rules else (None, "no sets")
            if chosen is not None or not (why.startswith("no set in ") or why in ("names no set the site has", "no sets")):
                continue
            [code] = codes
            group = groups.setdefault((language, code), Missing(game, language, code))
            group.products.append((pk, name, bool(has_price)))
        if not groups:
            continue
        sets = list(ProductSet.objects.filter(game=game).values_list("pk", "name", "code"))
        by_slug = {item.slug: item for item in ProductSet.objects.filter(game=game)}
        offered = []
        for group in groups.values():
            names = [name for _pk, name, _priced in group.products]
            group.shown_code = code_spelling(group.code, names)[:20]
            group.name, group.others = offered_name(names, group.code, group.language, kinds)
            if not group.name or len(group.name) > 120:
                continue
            group.existing = by_slug.get(releases.name_key(group.name))
            offered.append(group)
        would_file(game, sets, offered)
        found.extend(offered)
    return sorted(found, key=lambda group: (-group.priced, -len(group.products), group.game.name, group.name))


def would_file(game, sets, groups):
    """Set each group's would_file: how many of its products the filing's own rules (releases.choose_set) would file
    under its set, with every offered set in place beside the game's own."""
    from . import releases

    candidates = [(("missing", index), group.name, group.shown_code) for index, group in enumerate(groups)
                  if group.existing is None]
    rules = releases.set_rules(game.slug, sets + candidates)
    for index, group in enumerate(groups):
        target = group.existing.pk if group.existing is not None else ("missing", index)
        if group.existing is not None:
            # The set of that name takes the code: its rule as it would be with it.
            with_code = [(pk, name, group.shown_code if pk == group.existing.pk else code) for pk, name, code in sets]
            own = releases.set_rules(game.slug, with_code + [c for c in candidates if c[0] != ("missing", index)])
        else:
            own = rules
        group.would_file = sum(1 for _pk, name, _priced in group.products
                               if releases.choose_set(name, own, game.slug) == target)


def add(group, name, now=None):
    """Add ``group``'s set under ``name`` (or give the set of that name its code) and file its products. Returns
    (the set, products filed). Raises ValueError with what is wrong."""
    from . import releases

    now = now or timezone.now()
    name = " ".join((name or "").split())
    if not name or len(name) > ProductSet._meta.get_field("name").max_length:
        raise ValueError("Give the set a name of at most 120 characters.")
    # The name itself says the language, as every set of another language's does, not only its code.
    if not languages.same(languages.language_of(name, group.game.slug), group.language):
        raise ValueError(f"The name must say it is {group.language_name}, for example “{group.name}”.")
    slug = releases.name_key(name)
    existing = ProductSet.objects.filter(game=group.game, slug=slug).first()
    if existing is not None:
        if existing.code and existing.code.lower() != group.shown_code.lower():
            raise ValueError(f"{existing.name} is on the site already, with the code {existing.code}.")
        existing.code = group.shown_code
        existing.save()
        made = existing
    else:
        made = ProductSet.objects.create(game=group.game, name=name, slug=slug, code=group.shown_code)
    filed = releases.attach_sets(group.game, [pk for pk, _name, _priced in group.products], now=now)
    return made, filed
