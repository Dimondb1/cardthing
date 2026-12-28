"""
Guess which of our products a shop product is, from its name.

Used when a shop gives no barcode and nobody has linked the product by hand.
The score is the share of words in our product's name that appear in the
shop's title, with a few checks that stop "Booster Box" matching a "Booster
Pack" or a case of six boxes.
"""

import re
from functools import lru_cache
from html import unescape as html_unescape

from . import languages
from .search import normalise

# Words in our product names that carry no meaning for matching.
STOP = {"the", "and", "of", "a", "tcg", "trading", "card", "game", "pokemon", "pokémon", "magic",
        "gathering", "mtg", "disney", "lorcana", "one", "piece", "en", "english"}

# If the shop title has one of these and our product name does not, it is a different thing.
DIFFERENT = {"case", "sleeves", "single", "singles", "playmat", "binder", "deck box", "x2", "x3", "x4",
             "x6", "japanese", "korean", "chinese", "traditional", "simplified", "thai", "german", "french",
             "italian", "spanish", "portuguese", "pack of 2", "pack of 3", "pack of 6", "empty", "damaged",
             "collectors edition", "collector's edition", "extended art", "borderless", "foil", "promo"}

# Product types that must both appear or both not appear.
TYPE_WORDS = ("elite trainer box", "booster box", "booster bundle", "bundle", "booster pack", "collection",
              "tin", "deck", "gift set", "display")

AUTO_LINK = 100
SUGGEST = 60
# A name this like another product's, without being surely it, may be that product under other words (Espeon ex Battle
# Deck, 30th Celebration Tin Battle Deck Espeon ex). 60 is not enough: the same kind of box of any two sets scores that.
NEAR_NAME = 70


# "TGC" is shops' slip for "TCG": Pixel-Hub's "Pokémon (TGC): Mega Evolution Delta Reign Elite Trainer Box" kept
# the word, so it never met "Delta Reign Elite Trainer Box" and became a second page (the owner, 1 Nov 2026).
# "30th Anniversary" is what some shops call Pokémon's 30th Celebration: a shop's "30th Anniversary Elite Trainer Box"
# was a page of its own beside the 30th Celebration one (the owner, 16 Dec 2026). Every other game's "30th
# Anniversary" (Magic's edition) reads the same on both sides, so nothing else changes.
ABBREVIATIONS = {" etb ": " elite trainer box ", " bb ": " booster box ", " upc ": " ultra premium collection ",
                 " centre ": " center ", " tgc ": " tcg ", " 30th anniversary ": " 30th celebration "}

# A shop that sells several artworks on one page names the one chosen in brackets at the end: "30th Celebration
# Sylveon / Greninja Ex Tin (Greninja)" is the Greninja tin, which other shops call "30th Celebration Greninja ex
# Tin", and "Paldea Collection Sprigatito / Fuecoco / Quaxly (Sprigatito)" the Sprigatito one. Each option has as
# many words as the choice: the first ends the words before the first slash, the last starts those after the last.
CHOSEN = re.compile(r"^(?P<before>[^()]*/[^()]*?)\s*\((?P<chosen>[^()/]+)\)\s*$")
# The variant a shop's system names when a product has only one ("Default", "Default Title"), the plain one beside a
# damaged one ("Normal"), or the price everyone pays ("Standard price", "RRP": classify.STANDARD_PRICE): never part of
# it. The hourly tidy takes it off names already made, and merges a product renamed onto another's name into it.
DEFAULT_VARIANT = re.compile(
    r"\s*[\[(]\s*(?:default(?: title)?|normal|(?:standard|regular|normal|full|retail|public|usual|everyday|"
    r"non[\s-]?members?)\s+(?:price|rrp)|r\.?r\.?p\.?)\s*[\])]\s*$|\s*[-–:|]\s*default title\s*$",
    re.I)
# Only the price one: a product whose name carries it was made from a shop's price option, and the tidy looks for
# the product the name meant (tidy_catalogue).
PRICE_VARIANT = re.compile(
    r"\s*[\[(]\s*(?:(?:standard|regular|normal|full|retail|public|usual|everyday|non[\s-]?members?)\s+(?:price|rrp)|"
    r"r\.?r\.?p\.?)\s*[\])]\s*$",
    re.I)
# The undamaged one of a shop's two options, its dented one beside it: "30th Celebration Mew Figure Collection (Standard
# box)" was a page of its own beside "(Slightly Dented Box )" and the product itself (the owner, 26 Dec 2026: "stupid
# descriptions making new products again"). Not where standard is a size: a booster box, or beside slim and jumbo.
STANDARD_BOX = re.compile(
    r"^(?!.*\b(?:booster|slim|jumbo)\b)(?P<name>.*\S)\s*[\[(]\s*(?:standard|regular|normal|undamaged|perfect)\s+"
    r"(?:box|packaging|condition)\s*[\])]\s*$", re.I)
# What some shops add to every name, which never says which product it is (the owner, 9 Nov 2026: "Other duplicates
# are getting through probably"). The shop's own web address: TCG Shop UK's page titles end "tcgshopuk.co.uk", and
# 351 pages carried it, many a second page for a product already listed. A marketplace tag: Impact's "Delta Reign
# Booster Pack (MARKET)" was a page of its own beside the same pack at eight shops.
SHOP_ADDRESS = re.compile(
    r"(?<![\w.-])(?:www\.)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:co\.uk|org\.uk|com|net|org|uk|shop|store)(?![\w.-])", re.I
)
MARKET_TAG = re.compile(r"[\[(]\s*market(?:place)?\s*[\])]", re.I)
# A sports shop's till names every product "<year> <game> <name> One Size" ("2026 Pokemon Mega Evolution Pitch Black
# Elite Trainer Box One Size", 177 pages). With that mark the year and the game in front say nothing either. Without
# it a year can name the product ("2024 Holiday Calendar" is not 2025's), so it stays.
ONE_SIZE = re.compile(r"\s*(?:[\[(]\s*one size\s*[\])]|[-–:|]?\s*\bone size)\s*$", re.I)
TILL_HEAD = re.compile(
    r"^\s*20\d\d\s+(?:pok[eé]mon|one piece|riftbound(?: league of legends)?|disney lorcana(?: ravensburger)?|lorcana|"
    r"magic(?::? the gathering)?|yu-?gi-?oh!?|dragon ball super|digimon|star wars unlimited|union arena|gundam)\b\s*",
    re.I,
)


def shop_marks_off(text):
    """The name without the marks some shops add to every name: their web address, a marketplace tag and a till's
    "<year> <game> ... One Size"."""
    text = text or ""
    if ONE_SIZE.search(text):
        text = TILL_HEAD.sub("", ONE_SIZE.sub("", text))
    return re.sub(r"\s+", " ", MARKET_TAG.sub(" ", SHOP_ADDRESS.sub(" ", text))).strip(" :,-–|")
# Text a shop's feed sends in the wrong character set: "Pokémon" arrives as "PokÃ©mon" and a dash or a quote
# as "â€“" or "â€™". Read back the way it was written, it mends. Some feeds have already swapped what they
# could not show for question marks ("Commander Deck â?? Tyranid Swarm", the audit of 17 Nov 2026, a page of its
# own with that name): what was lost cannot be read back, but it was a dash between words or a quote inside one.
MOJIBAKE = re.compile(r"[ÃÂâ][\u0080-\u00bf\u2018-\u203a\u20ac\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u02c6\u02dc\u2122]")
LOST_MARK = re.compile(r"â\?{1,2}")


def mend(text):
    """The text with wrongly decoded characters put right, where they can be: "PokÃ©mon" is "Pokémon", "â€“" a
    dash, and a lost "â??" a dash between words or an apostrophe inside one. Text with none is left as it is."""
    text = text or ""
    if MOJIBAKE.search(text):
        try:
            mended = text.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            mended = text
        if mended != text and not MOJIBAKE.search(mended):
            text = mended
    if "â?" in text:
        text = LOST_MARK.sub(lambda m: "'" if (m.start() and text[m.start() - 1].isalnum()
                                               and m.end() < len(text) and text[m.end()].isalnum()) else " - ", text)
        text = re.sub(r"\s+", " ", text).strip()
    return text


# A shop's own name on its titles. Page titles end with it ("Girls Band Cry Premium Booster Box | Topaz Cards": 72
# pages carried that shop's name on 17 Nov 2026, each beside the page other shops' prices are on) and some tills
# put it in front ("Northumbrian Tin Soldier One Piece: Heroines Battle Vol.2", which was then filed as a tin). It is
# only ever taken off the titles of the shop itself, and only when its name is its own: a shop called Display Box
# or TCG Box is named in the words of the products.
SHOP_NAME_WORDS = {"the", "and", "of", "uk", "ltd", "limited", "shop", "store", "online", "card", "cards", "game", "games",
                   "gaming", "tcg", "ccg", "trading", "collectables", "collectibles", "collectable", "collectible",
                   "collectors", "collector", "hobbies", "hobby", "toys", "toy", "comics", "box", "boxes", "pack", "packs",
                   "booster", "boosters", "display", "deck", "decks", "tin", "tins", "bundle", "collection", "sealed",
                   "pokemon", "magic", "direct", "world", "club", "co", "company"}
# What a shop's name may follow with only a space between: the end of a product's name.
NAME_ENDS = {"box", "pack", "packs", "deck", "decks", "display", "bundle", "tin", "collection", "set", "case", "kit",
             "blister", "trove", "english", "japanese", "korean", "chinese", "edition", "sealed", "booster", "boosters",
             "game", "tcg"}


@lru_cache(maxsize=1024)
def _shop_pattern(shop_name):
    words = normalise(shop_name).split()
    own = [w for w in words if w not in SHOP_NAME_WORDS and not w.isdigit()]
    if not any(len(w) >= 4 for w in own):
        return None
    if words and words[0] == "the":
        words = words[1:]
    # As the shop writes it or run together, with whatever stands between its words, and an apostrophe or a space
    # wherever we left one out: we had "Trainershaven" for the shop that ends every title "- Trainer's Haven", so its
    # £269.99 Destined Rivals box had a page of its own while the box's page led with £292.50 (23 Dec 2026).
    name = r"[\W_]*".join(re.escape(letter) for letter in "".join(words))
    return (re.compile(rf"^\s*(?:the\s+)?{name}(?:\s*[-–—|:,]\s*|\s+)(?=\S)", re.I),
            re.compile(rf"(?P<before>\S)(?P<gap>\s*[-–—|:,(\[@]\s*|\s+(?:at|by|from)\s+|\s+)(?:the\s+)?{name}\s*[)\]]?\s*$", re.I))


def own_name_off(title, shop_name):
    """A shop's ``title`` without the shop's own name at its end or its start. Left alone: a shop whose name is
    made of the words products are named in, a mystery box or pack (the shop's own make, which its name is part
    of), a name that would be all that is left, and a name in the middle of a title."""
    title = title or ""
    pattern = _shop_pattern(shop_name or "")
    if pattern is None or re.search(r"\bmystery\b", title, re.I):
        return title
    head, tail = pattern
    found = tail.search(title)
    if found:
        before = title[:found.start("gap")]
        last = normalise(before).split()[-1:] or [""]
        if found.group("gap").strip() or last[0] in NAME_ENDS:
            title = before.rstrip(" -–—|:,([")
    found = head.match(title)
    if found and len(title[found.end():].split()) >= 2:
        title = title[found.end():]
    return title.strip()


# Notes a shop adds to a name that never say which product it is: how many each customer may buy ("*1pp limit*",
# "WEBSTORE 1 PER CUSTOMER", "Limit 2"), and when it comes out or came back ("(Releases 27.03.26)", "February
# Restock", "Final Drop", "Wave 2"), and that it is a pre-order ("(Pre Order)", "Preorder", "(PRESALE)"): "Gem Pack
# Vol.7 Booster Box (Pre Order)" became a page of its own (the owner, 3 Nov 2026). Whether a listing is a pre-order is
# read from the shop's own title and tags (importers.PREORDER_WORDS), never from this. Read on the name as the shop
# wrote it, before any other rule.
SHOP_NOTES = re.compile(
    r"\b(?:webstore\s+)?(?:(?:strictly|max(?:imum)?|limit(?:ed)?(?:\s+to)?)\s+)?\d+\s*"
    r"(?:pp|per\s*(?:person|customer|household|order|address|account))\b(?:\s+limit(?:ed)?\b)?"
    r"|\blimit(?:ed)?\s+(?:to\s+|of\s+)?\d+\b"
    r"|(?:\b(?:releases?|released|release\s+date|out|available|dispatch(?:es|ed|ing)?|ships?|shipping)"
    r"(?:\s+(?:on|from))?:?\s+)?\b\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})\b"
    r"|\b(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+)?re-?stock(?:ed)?\b"
    r"|\bfinal\s+drop\b|\bwave\s*\d+\b"
    r"|\bpre[\s-]?(?:orders?|sales?)\b",
    re.I,
)
# That one is sold ("(1 Box)"), and what a booster pack holds, in brackets ("Booster Packs (12 Cards)"). Only a
# booster pack's: "Tin of Ancient Battles Mega Pack (18 Cards)" is one pack from the tin, not the tin.
ONE_SOLD = re.compile(r"\(\s*1\s*(?:box|unit)\s*\)", re.I)
CARD_COUNT = re.compile(r"\(\s*\d{1,3}\s*cards?\s*\)", re.I)
BOOSTER_PACK = re.compile(r"\bbooster\b.*\bpacks?\b|\bpacks?\b.*\bbooster\b", re.I)
NOT_A_PACK = re.compile(r"\b(?:tins?|box|display|decks?|bundle|collection|case|blisters?)\b", re.I)
# Lorcana's sets have numbers, which shops add or leave out: "Fabled (Set 9)", "Fabled (Chapter 9)".
LORCANA_NUMBER = re.compile(r"\b(?:set|chapter)\s*\d{1,2}\b", re.I)
LORCANA_NUMBER_OF = re.compile(r"\b(?:set|chapter)\s*(\d{1,2})\b", re.I)


def lorcana_set_numbers_differ(a, b, game=""):
    """Whether two Lorcana names each give a set number and the numbers differ. The keys leave the number out,
    since shops add it or leave it out beside the set's name ("Fabled (Set 9)"), so a name with no set's name
    ("Illumineer's Trove Set 7", "Illumineer's Trove Set 6", one shop's two prices on the owner's catalogue log of
    17 Nov 2026) is told from another only by its number."""
    if game != "lorcana":
        return False
    ours = {int(n) for n in LORCANA_NUMBER_OF.findall(a or "")}
    theirs = {int(n) for n in LORCANA_NUMBER_OF.findall(b or "")}
    return bool(ours and theirs and ours != theirs)


def without_notes(text, game=""):
    """The name without SHOP_NOTES, what a pack holds, or (for Lorcana) the set's number."""
    text = ONE_SOLD.sub(" ", SHOP_NOTES.sub(" ", text or ""))
    if BOOSTER_PACK.search(text) and not NOT_A_PACK.search(text):
        text = CARD_COUNT.sub(" ", text)
    return LORCANA_NUMBER.sub(" ", text) if game == "lorcana" else text


def chosen_option(name):
    """The name with only the chosen one of a shop's options, and without a "(Default)" variant or the marks some
    shops add to every name (shop_marks_off)."""
    name = STANDARD_BOX.sub(r"\g<name>", DEFAULT_VARIANT.sub("", shop_marks_off(name)))
    found = CHOSEN.match(name)
    if not found:
        return name
    chosen = found.group("chosen").split()
    n = len(chosen)
    parts = [part.split() for part in found.group("before").split("/")]
    first, middle, last = parts[0], parts[1:-1], parts[-1]
    if len(first) < n or len(last) < n or any(len(part) != n for part in middle):
        return name
    options = [first[-n:], *middle, last[:n]]
    if [w.lower() for w in chosen] not in [[w.lower() for w in option] for option in options]:
        return name
    return " ".join(first[:-n] + chosen + last[n:])


# Remembered: one eBay run scores each of up to 200,000 titles against hundreds of our product names, and
# cleaning the same name again each time was nearly all of its work. Both depend only on the text.
@lru_cache(maxsize=languages.CACHED_TITLES)
def expand(text):
    text = " " + normalise(text) + " "
    for short, full in ABBREVIATIONS.items():
        text = text.replace(short, full)
    return text.strip()


@lru_cache(maxsize=languages.CACHED_TITLES)
def _words(text):
    return tuple(w for w in expand(text).split() if w not in STOP)


def words(text):
    return list(_words(text))


# Words shops add or drop at will: two names that differ only by these are one product. "Vol" goes and
# its number stays ("Gem Pack Vol. 2" and "Gem 2"). "Simplified" goes too: whether a box is Simplified
# Chinese is the product's language, which every use of the key checks apart, and shops write "Chinese"
# for the same box.
# "Blind bag" and "blind box" say how a shop packs a product, not which one it is: one badge set sold as a bag
# at one shop and a box at another is one product.
LOOSE = STOP | {"blind", "bag", "edition", "reprint", "reprinted", "sealed", "new", "official", "version", "ver", "release",
                "structure", "starter", "theme", "preconstructed", "precon", "box", "boxes", "set", "sets",
                # The shop chooses the design: "Mini Tin (Random)" is the "Mini Tin" other shops list.
                "random", "assorted",
                "pack", "packs", "yugioh", "yu", "gi", "oh", "digimon", "riftbound",
                "star", "wars", "flesh", "blood", "tm", "vol", "volume", "simplified",
                # The game's name as shops shorten it: "Dragon Ball Super CG", "DBS", "SWU".
                "cg", "dbs", "swu"}
# The game or franchise in words, which shops put in front of a name, inside it or nowhere: "Riftbound:
# League of Legends TCG Origins", "Star Wars: Unlimited Spark of Rebellion", "Dungeons & Dragons:
# Adventures in the Forgotten Realms", "Dragon Ball Super Fusion World FB05".
PHRASES = ("universes beyond", "trading card game", "card game", "dragon ball super", "dragon ball", "union arena",
           "sealed tcg collection", "league of legends", "star wars unlimited", "dungeons and dragons", "fusion world",
           "weiss schwarz", "cardfight vanguard")
# Words that name a language. Every use of a key checks the language apart (duplicate groups are made per
# language, the importer compares the title's language with the product's), and shops put the word anywhere
# or leave it out: "Japanese Pokemon Mega Dream Booster Box" and "Mega Dream ex Japanese Booster Box".
# "JP", "CHS", "CHT", "CHN" and a bare "Traditional" stay: the language reader takes them only in some places,
# so dropping them anywhere would let a Japanese name meet the English one.
LANGUAGE_WORDS = re.compile(r"\b(?:japanese|chinese|korean|thai|indonesian|german|french|italian|spanish|"
                            r"portuguese|russian|english|eng|jpn)\b")
# Series prefixes shops add or drop, with any set number after them:
# "Scarlet & Violet 8 Surging Sparks", "SV8.5 Prismatic Evolutions", "SWSH Evolving Skies". Each becomes one
# code ("sv8", "sv8.5", "swsh"), which a name keeps only when nothing else in it names the product.
SERIES = re.compile(
    r"\b(scarlet and violet|sword and shield|sun and moon|black and white|s and v|sv|swsh|sm|xy|bw|dp|hgss)"
    r"\s*-?\s*(\d{0,2})(?:\.(\d)|\s(\d)(?=\s|$))?\b",
    re.I,
)
SERIES_CODE = {"scarlet and violet": "sv", "s and v": "sv", "sword and shield": "swsh", "sun and moon": "sm",
               "black and white": "bw"}
# Counts that describe the same product: "36 packs", "x 10". "set of 4" stays: a set of four decks is not one
# deck. Union Arena's codes too ("UE02BT", "UE18ST", Japanese "UA18BT"), but not an EX set's ("UEX01BT"),
# which shops sometimes write instead of "Vol. 2" and must never meet the first volume.
# A number after "vol", "volume", "series", "set" or "gem" names the product ("Gem Pack Vol 6 Booster Pack"),
# so it is never taken for a count.
COUNTS = re.compile(r"(?<!\bvol )(?<!\bvolume )(?<!\bseries )(?<!\bset )(?<!\bgem )"
                    r"\b\d+ (?:sealed )?(?:booster )?packs?\b|\bx\s?\d+\b|\bu[ae]\d{1,2} ?(?:bt|st)\b")
# Set codes, one spelling each: "OP-09", "OP 09" and "OP09" are "op9", "PRB-01" and "PRB01" are "prb1",
# "FS06" is "fs6". Like the series, a name keeps its code only when nothing else names the product
# ("OP-09 Booster Box"), so "OP-09 Emperors in the New World" meets "Emperors in the New World".
SET_CODES = re.compile(r"\b((?:op|eb|prb)[ck]?|st|bt|ex|lm|pb|fb|fs|sd|led)[- ]?(\d{1,3})\b")
# Pokémon's own codes: English Mega Evolution sets (ME01, ME02.5) and Japanese sets (M1L, M2a, S6a, S12a).
# Pokémon only: Magic's "M20" and "M21" are two core sets whose names differ by nothing else.
POKEMON_CODES = re.compile(r"\b(?:me ?(0\d)|(me|m|s)(\d{1,2}))(?: (5)(?= |$))?([a-z]{0,2})\b")
# Pokémon's Mega Evolution series, written in front of its sets' names or left out.
MEGA_EVOLUTION = re.compile(r"\bmega evolutions?\b")
# With the set's number after it ("Mega Evolution 2 Phantasmal Flames", "Mega Evolution 2.5 Ascended Heroes"):
# the set's code, ME02 and ME02.5. Not a count: "Mega Evolution 2 Pack Blister" is two packs.
MEGA_SET_NUMBER = re.compile(r"\bmega evolutions? (\d{1,2})( 5)?\b(?! ?x\b| (?:packs?|boosters?|blisters?|pk)\b)")
# What a booster box is called at many shops: "Booster Display", "Booster Display Box", "Boosters Display Box",
# "Booster Box Display". Not "Tin Display", "Bundle Display" or "Elite Trainer Box Display", which hold tins,
# bundles or boxes.
BOOSTER_DISPLAY = re.compile(r"\bboosters? (?:box )?display(?: box)?\b")
# A bare count straight after the box is what a full box holds ("Booster Box (36)", "Booster Display (24)").
# Not 18: "Booster Box (18)" is a half box, or an Enhanced one.
BOX_COUNT = re.compile(r"\b(booster box)(?: of)? (\d{1,2})(?= |$)")
FULL_BOX = {24, 30, 36}
# Unwrapped boxes are their own product, however a shop says it.
NO_SHRINK = re.compile(r"\b(?:no (?:shrink ?wrap|shrink|plastic wrap|plastic|wrap)|unwrapped)\b")
# Numbers shops write in words or numerals: "Rarity Collection II", "Three Pack Blister".
NUMBER_WORDS = ((re.compile(r"\bii\b"), "2"), (re.compile(r"\biii\b"), "3"),
                (re.compile(r"\btwo(?= (?:pack|booster|player|deck))"), "2"),
                (re.compile(r"\bthree(?= (?:pack|booster|player|deck))"), "3"),
                (re.compile(r"\btriple(?= blister)"), "3 pack"))
# Kinds of Pokémon product that a set's name says "ex" in and shops leave out: "Shiny Treasure ex Booster
# Box" and "Shiny Treasure Booster Box". A collection, tin, deck or gift is named after its Pokémon, and
# "Charizard ex" is not "Charizard".
POKEMON_BOOSTER_KIND = re.compile(r"\bbooster\b|\bbundle\b|\bdisplay\b")
POKEMON_NAMED_KIND = re.compile(r"\bcollection\b|\btrove\b|\btins?\b|\bdecks?\b|\bgift\b|\belite trainer\b|\bbattle\b")
# Simplified Chinese Pokémon codes, read on normalised text ("csv9.5C" is "csv9 5c"), with the language
# letter shops glue on, leave apart or leave out ("csv7C", "csv7 C", "CBB2 C"): one spelling each, so two
# shops' titles for one box share a key. The code stays, because one name can cover two boxes that only
# the code tells apart ("Storming Emergence csm1b" and "csm1c"); only the letter C goes.
CHINESE_CODE = re.compile(
    r"\b(csv(?:10|[1-9])(?: 5)?|csm[12](?: 5|[abc])|cs[1-6](?: 5|[ab])|cbb\d{1,2}|csvl[12]|csvm2a|csvh5|cs[eqp]1)"
    r"(?: ?c)?\b")
# A Gem Pack's code with its language letter put first, a shop's slip: "Gem Pack Vol 7 Booster Box CBBC7" is CBB7 C.
GEM_CODE_SLIP = re.compile(r"\bcbbc(\d{1,2})\b")
# A Gem Pack box or pack is named by its volume, and some shops add the Pokémon on its cover: "Gem Pack Vol.7 Booster
# Box Psyduck" is the box others call "Gem Pack Vol 7 Booster Box" (the owner, 3 Nov 2026). Only words that say what
# kind of thing it is, or that it is a different thing (a case, empty, damaged), are kept.
GEM_NAME = re.compile(r"\bgem (?:pack )?(?:vol(?:ume)? )?\d{1,2}\b")
# "151C" and "30th C" are codes many products share, so only the number is kept: it is in the name already.
SHARED_CHINESE_CODE = re.compile(r"\b(30th|151) ?c\b")
CHINESE_CODE_WORD = re.compile(
    r"^(?:csv(?:10|[1-9])(?:\.5)?|csm[12](?:\.5|[abc])|cs[1-6](?:\.5|[ab])|cbb\d{1,2}|csvl[12]|csvm2a|csvh5|cs[eqp]1)$")
BOX_PACKS = re.compile(r"\b((?:booster )?display(?: box)?|booster box|elite trainer box) +(\d{1,2}) ?x (?:sealed )?(?:booster )?packs?\b")
# A word of a key that is a set or series code, as key_text spells them.
SET_CODE = re.compile(r"^(?:(?:sv|swsh|sm|xy|bw|dp|hgss)(?:\d{1,2}(?:\.5)?)?|(?:sv|swsh|sm|xy)\d{1,3}[a-z]{1,2}|"
                      r"(?:(?:op|eb|prb)[ck]?|st|bt|ex|lm|pb|b|fb|fs|sd|led)\d{1,3}[a-z]?)$")
POKEMON_SET_CODE = re.compile(r"^(?:me(?:\d{1,2}(?:\.5)?)?|m\d{1,2}[a-z]{0,2}|s\d{1,2}[a-z]{0,2})$")
POKEMON = "pokemon"
ONE_PIECE = "one-piece"
STAR_WARS_UNLIMITED = "star-wars-unlimited"
VANGUARD = "cardfight-vanguard"
YUGIOH = "yu-gi-oh"
RIFTBOUND = "riftbound"
VAULT = re.compile(r"\bvault\b")
# Yu-Gi-Oh!'s Legendary Duelists sets are numbered by their code: "Legendary Duelists 9: Duels From the Deep" is LED9,
# whose name Konami gives without the number ("Legendary Duelists: Duels From the Deep"). Shops write it either way
# (the owner, 3 Nov 2026, with two pages for one pack), so the number is the set's code and not a count. Not a count
# after it: "Legendary Duelists 3x Booster Packs" is not the third set.
LEGENDARY_DUELISTS_NUMBER = re.compile(
    r"\b(legendary duelists?) (\d{1,2})\b(?! ?x\b| (?:packs?|boosters?|blisters?|pk)\b)")
# Words that say what kind of thing a product is, or describe it, without naming which one. A name made of
# these and a code is named by its code: "PRB-01 Premium Booster Box" is not "PRB-02 Premium Booster Box".
KIND_WORDS = {"elite", "trainer", "box", "center", "booster", "bundle", "display", "pack", "packs", "case", "tin",
              "collection"}
GENERIC_WORDS = KIND_WORDS | {
    "deck", "blister", "sleeved", "checklane", "premium", "extra", "best", "special", "deluxe", "mini", "ultra",
    "super", "double", "triple", "start", "build", "battle", "enhanced", "expansion", "high", "class", "jumbo",
    "slim", "standard", "half", "story", "prerelease", "pre", "kit", "gift", "exclusive", "limited", "tournament",
    "noshrink", "japan", "korea", "china", "ex", "base"}
KIND_MARKS = (
    ("#box", re.compile(r"\bbooster box\b|\bdisplay\b|\bbox of \d+|\bcase of \d+")),
    ("#pack", re.compile(r"\bbooster\b(?! box| bundle| display)|\bblister\b|\bchecklane\b|\bsleeved\b")),
    ("#bundle", re.compile(r"\bbundle\b")),
    ("#etb", re.compile(r"\belite trainer\b")),
    ("#collection", re.compile(r"\bcollection\b|\btrove\b")),
    ("#tin", re.compile(r"\btins?\b")),
    ("#deck", re.compile(r"\bdecks?\b|\bprecon\b")),
    ("#gift", re.compile(r"\bgift\b")),
)


# The game a shop writes in front of a product name, with whatever separator follows. Taken off a
# shop title before matching, so "Star Wars: Unlimited - A Lawless Time - Booster Box" is judged on
# "A Lawless Time Booster Box"; our names never carry the game, the product's game field does.
GAME_NAMES = (
    r"(?:pok[eé]mon(?: tcg| trading card game)?|magic(?: the gathering|: the gathering)?|mtg|"
    r"one piece(?: card game| tcg)?|disney lorcana(?: tcg| trading card game)?|lorcana(?: tcg)?|"
    r"yu-?gi-?oh!*(?: tcg| trading card game)?|star wars:? unlimited|swu|flesh (?:and|&) blood(?: tcg)?|"
    r"digimon(?: card game| tcg)?|dragon ball super(?: card game| cg| fusion world)?(?: fusion world)?|dbs(?: cg)?|"
    r"riftbound:?(?: league of legends(?: tcg)?)?|league of legends(?: tcg)?|union arena|gundam(?: card game| tcg)?|"
    r"weiss schwarz|cardfight!*(?: vanguard)?|final fantasy tcg|ff ?tcg|topps|panini)"
)
GAME_PREFIX = re.compile(r"^\s*" + GAME_NAMES + r"\s*[:\-–|]*\s+", re.I)
# The same at a title's end, where a shop names the game after the product: "The Hobbit™ Play Booster | Magic: The
# Gathering" (Dice and Dumplings, 10 Dec 2026), "Surging Sparks Booster - Pokemon TCG". Only after a separator or in
# brackets, so a product whose own name ends in a game's word keeps it.
GAME_SUFFIX = re.compile(r"\s*(?:[-–|:]\s*|\(\s*)" + GAME_NAMES + r"\s*\)?\s*$", re.I)
SEPARATORS = re.compile(r"\s*[-–|]\s*|\s*:\s+")


def shop_title(title):
    """A shop title with the game taken off its start and its end, and its separators collapsed to spaces."""
    text = html_unescape(title or "").strip()
    for _ in range(2):   # "Pokemon TCG: Pokemon - Scarlet & Violet ..." carries it twice
        text = GAME_PREFIX.sub("", text)
    text = GAME_SUFFIX.sub("", text)
    return re.sub(r"\s+", " ", SEPARATORS.sub(" ", text)).strip(" :,-")


def _series_code(match):
    name = match.group(1).lower()
    code = SERIES_CODE.get(name, name)
    number = match.group(2)
    if not number:
        return f" {code} "
    point = match.group(3) or match.group(4)
    return f" {code}{int(number)}{'.' + point if point else ''} "


def _set_code(match):
    return f" {match.group(1)}{int(match.group(2))} "


def _pokemon_code(match):
    family, number = ("me", match.group(1)) if match.group(1) else (match.group(2), match.group(3))
    point = f".{match.group(4)}" if match.group(4) else ""
    return f" {family}{int(number)}{point}{match.group(5)} "


# A shop's words for a booster box that say nothing of which box it is, on expand()ed text: the counter display unit
# it is ("Booster Display CDU"), "Factory Sealed", and the count a full box holds ("36 Count"; a half box's "18 Count"
# when it says half). Delta Reign's Booster Box had three more pages named this way (the owner, 10 Dec 2026: "Stop
# making new pages for products that have a stupid name"). Only in a box's name (classify.box_words_off).
BOX_SHOP_WORDS = re.compile(r"\b(?:cdu|counter display(?: unit)?)\b|\bfactory(?= sealed\b)|\b(?:24|30|36) ?(?:count|ct)\b")
HALF_COUNT = re.compile(r"\b(?:12|18) ?(?:count|ct)\b")


def box_shop_words_off(text):
    """expand()ed ``text`` without BOX_SHOP_WORDS when it names a box, else as it is."""
    if not re.search(r"\bbox\b|\bdisplay\b", text):
        return text
    text = BOX_SHOP_WORDS.sub(" ", text)
    return HALF_COUNT.sub(" ", text) if re.search(r"\bhalf\b", text) else text


# 30th Celebration's ten mini tins, five of a day scene and five of a night one. Shops name a tin by its large Pokémon
# ("Espeon"), with its scene ("Day Espeon") or with the small ones too ("Espeon & Meowth"), and each was a page: the
# owner, 27 Dec 2026, of four pages for the two Pikachu tins, "identify the correct one and then stop. It getting
# through". {the large Pokémon: the words that add nothing beside it}. Pikachu is on one of each, told apart below.
THIRTIETH_TINS = {
    "greninja": {"illumise"}, "umbreon": {"alolan", "meowth"}, "mewtwo": {"scraggy"}, "zapdos": {"hisuian", "zorua"},
    "espeon": {"meowth"}, "lapras": {"drifloon", "maushold"}, "mew": {"alolan", "exeggutor"}, "moltres": {"articuno"},
}
THIRTIETH_PIKACHU = {"toxtricity": "night", "vivillon": "day"}
TIN_SCENES = {"day", "night", "scene", "unown"}


def one_tin_name(text):
    """key text of a 30th Celebration mini tin with its design said one way, else as it is. A name with two large
    Pokémon (a pair of tins), or Pikachu with nothing to say which, is left for a person."""
    words = text.split()
    if not re.search(r"\bmini tins?\b", text) or "30th celebration" not in text:
        return text
    held = set(words)
    leads = held & set(THIRTIETH_TINS)
    if len(leads) == 1 and not held & {"pikachu", *THIRTIETH_PIKACHU}:
        extra = THIRTIETH_TINS[next(iter(leads))] | TIN_SCENES
        return " ".join(word for word in words if word not in extra)
    if leads or not held & {"pikachu", *THIRTIETH_PIKACHU}:
        return text
    said = {other for other, scene in THIRTIETH_PIKACHU.items() if other in held or scene in held}
    if len(said) != 1:
        return text
    rest = [word for word in words if word not in TIN_SCENES | {"pikachu", *THIRTIETH_PIKACHU}]
    return " ".join([*rest, "pikachu", said.pop()])


def _spaced(text):
    return " " + " ".join(text.split()) + " "


@lru_cache(maxsize=languages.CACHED_TITLES)
def key_text(text, game=""):
    """The name with every phrase shops add or drop at will taken out, and every code spelt one way. ``game``
    (the game's slug) adds the rules only one game's names need."""
    expanded = " " + expand(without_notes(chosen_option(text), game)) + " "
    expanded = re.sub(r"\b(\w+)( \1\b)+", r"\1", expanded)  # "booster booster box", a shop's slip
    for phrase in PHRASES:
        expanded = expanded.replace(f" {phrase} ", " ")
    expanded = LANGUAGE_WORDS.sub(" ", expanded)
    for pattern, number in NUMBER_WORDS:
        expanded = pattern.sub(number, expanded)
    expanded = BOOSTER_DISPLAY.sub("booster box", expanded)
    expanded = re.sub(r"\bfull (?=booster box\b)", "", expanded)
    expanded = NO_SHRINK.sub("noshrink", expanded)
    if game == ONE_PIECE:
        # "Extra Booster" is One Piece's name for its EB sets, which shops add or leave out: "Heroines Edition Vol.2
        # Booster Box Extra Booster" and "Extra Booster Box EB-05" are the set's Booster Box, and were pages of
        # their own beside "EB05 Heroines Edition Vol.2 Booster Box" (the audit of 17 Nov 2026). The word "extra"
        # goes, and with it a second "booster" that then says nothing the box or pack has not.
        expanded = re.sub(r"\bextra (?=boosters?\b)", "", expanded)
        if re.search(r"\bbooster (?:box|pack)\b", expanded):
            expanded = re.sub(r"\bboosters?\b(?! box| pack| bundle)", " ", expanded)
    if game == POKEMON:
        # A Japanese High Class box is the set's only box, and the Booster Bundle the set's only bundle:
        # shops say so or not ("Mega Dream ex High Class Booster Box", "Journey Together Bundle").
        expanded = re.sub(r"\bhigh class\b", " ", expanded)
        # The 2026 set is 30th Celebration; shops call it 30th Anniversary too ("30th Anniversary Celebration").
        expanded = re.sub(r"\b30th anniversary(?: celebration)?\b", "30th celebration", expanded)
        expanded = re.sub(r"\bbooster bundle\b|(?<!\d )\bbooster pack bundle\b", "bundle", expanded)
        # Pokémon's boxes say "Figure Collection", and some shops call the same box a Premium one: 30th Celebration's
        # Mew and Mewtwo each had two pages (the owner, 26 Dec 2026). A set has one figure collection a Pokémon.
        expanded = _spaced(one_tin_name(expanded))
        if re.search(r"\bcenter\b", expanded):
            # "Ascended Heroes Pokémon Center Elite Trainer Box (Exclusive)": every Pokémon Center edition is one.
            expanded = re.sub(r"\bexclusive\b", " ", expanded)
        expanded = re.sub(r"\bpremium (?=figure collection\b)", "", expanded)
        # A checklane is a blister, and a three pack blister a triple blister, whichever a shop writes.
        expanded = re.sub(r"\bcheck ?lane blisters?\b", "checklane", expanded)
        expanded = re.sub(r"\b3 ?(?:x )?(?:booster )?packs? blisters?(?: packs?)?\b", "triple blister", expanded)
        expanded = MEGA_SET_NUMBER.sub(lambda m: f" me{int(m.group(1))}{m.group(2) or ''} ", expanded)
        expanded = re.sub(r"\bpc (?=elite trainer box)", "center ", expanded)
        expanded = MEGA_EVOLUTION.sub(" me ", expanded)
        # Shops' names for the Simplified Chinese Gem Pack boxes: "Gem Series 4", "Gem Pack Vol. 4", "Gem 4".
        expanded = re.sub(r"\bgem series (?=\d)", "gem ", expanded)
    if game == YUGIOH:
        expanded = LEGENDARY_DUELISTS_NUMBER.sub(lambda m: f"{m.group(1)} led{int(m.group(2))}", expanded)
    expanded = SERIES.sub(_series_code, _spaced(expanded))
    if game == POKEMON:
        # A series' first set is named after the series, and shops add "Base Set" to it or not: "Mega Evolution Base
        # Set Booster Box" is the Mega Evolution Booster Box. 1999's Base Set, with no series before it, stays.
        expanded = re.sub(r"\b(me|sv|swsh|sm|xy|bw) base(?: set)?\b", r"\1", expanded)
    if game == STAR_WARS_UNLIMITED:
        # Every product of the game is Star Wars, and shops put it in front or not ("Star Wars Booster Box Shadows
        # of the Galaxy").
        expanded = re.sub(r"\bstar wars\b", " ", expanded)
    if game == VANGUARD:
        # Vanguard's series names, which shops put in front of a set's name or not ("DivineZ Envoys of the Crimson
        # Moon Booster Box", "overDress Record of Ragnarok Trial Deck").
        expanded = re.sub(r"\b(?:divine ?z|over ?dress|will ?\+? ?dress)\b", " ", expanded)
    # Codes before counts: "PRB 02 Booster Pack" is the second Premium Booster, and "(csv9.5) Booster Pack" a
    # pack of csv9.5, not five packs. Pokémon's "ex" is a kind of card ("Charizard ex"), never a code.
    expanded = SET_CODES.sub(lambda m: m.group(0) if game == POKEMON and m.group(1) == "ex" else _set_code(m), expanded)
    if game == POKEMON:
        expanded = POKEMON_CODES.sub(_pokemon_code, _spaced(expanded))
    expanded = GEM_CODE_SLIP.sub(r"cbb\1", expanded)
    expanded = CHINESE_CODE.sub(lambda m: m.group(1).replace(" ", "."), _spaced(expanded))
    expanded = SHARED_CHINESE_CODE.sub(r"\1", expanded)
    # "Booster Box (36x Packs)" says what is inside the box, the same rule classify uses: only the count
    # straight after the box, once. "3x Booster Packs" and "+ 6x Booster Packs" keep their counts and marks.
    expanded = BOX_PACKS.sub(lambda m: f"{m.group(1)} " if 6 <= int(m.group(2)) <= 36 else m.group(0), _spaced(expanded),
                             count=1)
    expanded = _spaced(COUNTS.sub(" ", expanded))
    expanded = BOX_COUNT.sub(lambda m: m.group(1) if int(m.group(2)) in FULL_BOX else m.group(0), expanded)
    expanded = _spaced(box_shop_words_off(expanded))
    if game == POKEMON:
        # "Gem Pack Vol. 4 CBB4 C": the code says the volume again, and other shops leave it out.
        gem = re.search(r"\bcbb(\d{1,2})\b", expanded)
        if gem and re.search(r"\bgem\b", expanded) and re.search(rf"(?<![a-z.]){gem.group(1)}\b", expanded):
            expanded = expanded.replace(f" cbb{gem.group(1)} ", " ")
        if POKEMON_BOOSTER_KIND.search(expanded) and not POKEMON_NAMED_KIND.search(expanded):
            expanded = re.sub(r"\bex\b", " ", expanded)
    return _spaced(LEADING_ZEROS.sub("", expanded))


# A number a shop writes with a leading zero is the same number: "Ultra Bout Series Set 05" is Ultra Bout 5. Two
# pages of the Dragon Ball B32 box split Google's searches between them, each told apart from the other by its
# "05" and "5" (the owner, 28 Nov 2026, from Search Console). Only a number standing alone: a code keeps its own.
LEADING_ZEROS = re.compile(r"(?<![\w.])0+(?=\d)")


# What a box holds, straight after the box ("Booster Box 36 Packs", "Display (24)", "Elite Trainer Box 9 x Packs"):
# the same box written two ways, not two products.
BOX_CONTENTS = re.compile(r"\b(?:booster box|display(?: box)?|elite trainer box|case)(?: of)? \d{1,3}(?: ?x)?"
                          r"(?: (?:sealed )?(?:booster )?packs?)?\b")
CODES = re.compile(r"\b(?:(?:op|eb|prb)[ck]?|st|bt|ex|lm|led|pb|fb|fs|sd|b|sv|swsh|sm|xy|me|m|s)[- ]?\d{1,3}(?: 5)?[a-z]{0,2}\b"
                   r"|\bu[ae]\d{1,2} ?(?:bt|st)\b")
# A box's packs in brackets, as a shop writes what the box holds: "Booster Box M2A High Class Packs (10 Booster
# Packs)". Only in a box's name: a bundle's "(5 Packs)" says which bundle it is.
HALF_BOX = re.compile(r"\b(?:12|18)\b")
BRACKETED_PACKS = re.compile(r"\(\s*\d{1,2}\s*[x×]?\s*(?:sealed\s+)?(?:booster\s+)?packs?\s*\)", re.I)
BOX_NAME = re.compile(r"\bbooster\s+box\b|\bdisplay\b|\belite\s+trainer\s+box\b|\betb\b", re.I)


@lru_cache(maxsize=languages.CACHED_TITLES)
def identity_numbers(name, game=""):
    """The numbers that say which product a name is: a volume, a set number, how many packs a multi-pack
    holds. Not a series or set code, what a box holds, nor a shop's note (without_notes). Two names with
    different ones are two products, even when every word matches ("Gem Pack Vol 4" and "Vol 6", "5 Sealed
    Booster Packs" and "10")."""
    name = without_notes(name, game)
    half = set()
    if BOX_NAME.search(name or ""):
        # A half box ("(18 Packs)", "(12 Packs)") is another product from the full box, so its count stays.
        half = {f"{n} packs" for m in BRACKETED_PACKS.finditer(name) for n in HALF_BOX.findall(m.group(0))}
        name = BRACKETED_PACKS.sub(" ", name)
    text = " " + expand(name) + " "
    for pattern, number in NUMBER_WORDS:
        text = pattern.sub(number, text)
    text = SERIES.sub(" ", MEGA_SET_NUMBER.sub(" ", text))
    if game == YUGIOH:
        text = LEGENDARY_DUELISTS_NUMBER.sub(r"\1", text)
    if game == POKEMON and re.search(r"\bbooster (?:pack )?bundle\b", text):
        # A Pokémon Booster Bundle holds six packs, which some shops say: what it holds, not which it is.
        text = re.sub(r"\b6 ?x? (?:sealed )?(?:booster )?packs?\b", " ", text)
    text = CHINESE_CODE.sub(" ", text)
    text = SHARED_CHINESE_CODE.sub(r" \1 ", text)
    text = CODES.sub(" ", text)
    text = BOX_CONTENTS.sub(" ", text)
    text = box_shop_words_off(text)
    return frozenset(str(int(n)) for n in re.findall(r"\d+", text)) | half


# The volume a set is named with: "Heroines Edition Vol.2" is One Piece's EB-05, which other shops call by its code
# alone ("Extra Booster Pack EB-05").
VOLUME = re.compile(r"\bvol(?:ume)?\.?\s*(\d{1,2})\b", re.I)


def numbers_differ(a, b, game=""):
    """Whether two names' identity_numbers say two products. A volume only one of them names is no difference when
    both carry the same set code: the code names the set, and its volume with it."""
    first, second = identity_numbers(a, game), identity_numbers(b, game)
    if first == second:
        return False
    codes = set_codes(a, game)
    if not codes or codes != set_codes(b, game):
        return True
    for these, those, name in ((first, second, a), (second, first, b)):
        volumes = {str(int(n)) for n in VOLUME.findall(name or "")}
        if not those - these and these - those <= volumes:
            return False
    return True


def chinese_code(word):
    """Whether a word of a key is a Simplified Chinese set code, as ``key_text`` spells them ("csv9.5")."""
    return bool(CHINESE_CODE_WORD.match(word))


# Words whose last "s" is not a plural.
# "Evolutions" is a Pokémon set, "Mega Evolution" a series.
NOT_PLURAL = {"series", "species", "always", "news", "lens", "plus", "bonus", "versus", "chaos", "atlas", "evolutions"}


def singular(word):
    """One spelling for a word and its plural: "decks" and "deck", "horrors" and "horror", "rarities" and
    "rarity". Codes and numbers are left as they are ("m1s" is a set)."""
    if len(word) <= 3 or not word.isalpha() or not word.endswith("s") or word in NOT_PLURAL:
        return word
    if word.endswith(("ss", "us", "is", "os")):
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    return word[:-1]


# What a Gem Pack's name keeps (GEM_NAME): the kind of thing it is, and any word saying it is a different thing.
GEM_KEEP = GENERIC_WORDS | {"gem"} | {singular(w) for w in DIFFERENT if " " not in w}


def is_code(word, game=""):
    """Whether a word of a key is a set or series code ("op9", "sv8.5", "prb1", Pokémon's "m2a")."""
    return bool(SET_CODE.match(word) or (game == POKEMON and POKEMON_SET_CODE.match(word)))


@lru_cache(maxsize=languages.CACHED_TITLES)
def _key_words(text, game=""):
    expanded = key_text(text, game)
    words = {singular(w) for w in expanded.split()}
    words = {w for w in words if w not in LOOSE}
    if game == POKEMON and GEM_NAME.search(expanded) and re.search(r"\bbooster\b|\bdisplay\b", expanded):
        words = {w for w in words if w in GEM_KEEP or w.isdigit() or is_code(w, game) or chinese_code(w)}
    codes = {w for w in words if is_code(w, game)}
    # The code goes when something else names the product, and stays when nothing does: "OP-09 Booster Box"
    # and "OP09 Booster Box" share a key, which "OP-10 Booster Box" does not.
    if any(w not in GENERIC_WORDS for w in words - codes):
        return frozenset(words - codes)
    return frozenset(words)


def key_words(text, game=""):
    """The identifying words of a name: everything shops do not add or drop at will."""
    return set(_key_words(text, game))


def set_codes(text, game=""):
    """The set codes a name carries, one spelling each, without a bare series ("sv8", "op9", "m2a", "csv7"):
    two names carrying different ones are two products."""
    words = {singular(w) for w in key_text(text, game).split()}
    return frozenset(w for w in words if (is_code(w, game) and re.search(r"\d", w)) or chinese_code(w))


# Pokémon's Japanese codes belong to a series as the English ones do: "s12a" is Sword & Shield's, "m2a" Mega
# Evolution's.
SERIES_FAMILY = {"s": "swsh", "m": "me"}
SERIES_NAMES = {"sv", "swsh", "sm", "xy", "bw", "dp", "hgss", "me"}


def series_of(text, game=""):
    """The series a name's codes and series words name ("sv", "swsh", "me"), as a set."""
    found = set()
    for word in key_text(text, game).split():
        if not is_code(word, game):
            continue
        family = re.match(r"[a-z]+", word).group(0)
        if game == POKEMON:
            family = SERIES_FAMILY.get(family, family)
        if family in SERIES_NAMES:
            found.add(family)
    return found


def codes_differ(a, b, game=""):
    """True when both names carry a set code and the codes are not the same, or name two series ("Scarlet &
    Violet Base Set" is not "Mega Evolution Base Set")."""
    first, second = set_codes(a, game), set_codes(b, game)
    if first and second and first != second:
        return True
    first, second = series_of(a, game), series_of(b, game)
    return bool(first and second and not first & second)


def names_something(key):
    """Whether a key holds a word that names a product, beyond the kind of product it is."""
    return any(w not in KIND_WORDS and not w.startswith("#") for w in key.split())


def covers(product_name, title, game=""):
    """Does our name account for every identifying word in the shop title?

    "Ashes of the Empire Carbonite Booster Pack" is not covered by "Ashes of
    the Empire Booster Pack": "carbonite" names a different product.
    """
    return key_words(title, game) <= key_words(product_name, game)


def match_key(text, game=""):
    """A sorted bag of the words that identify a product, for exact cross-shop matching.

    'Commander Legends: Battle for Baldur's Gate Bundle' and
    'Commander Legends Battle For Baldurs Gate Bundle' share a key; a booster
    box and a booster pack of the same set do not, because the kind of thing
    (box, pack, bundle, deck) is kept as a marker. Editions ("1st",
    "Unlimited") are kept because they are different products. ``game`` (the
    game's slug) adds the rules only one game's names need, such as Pokémon's
    set codes.
    """
    expanded = key_text(text, game)
    kept = sorted(_key_words(text, game))
    kept += [mark for mark, pattern in KIND_MARKS if pattern.search(expanded)]
    return " ".join(kept)


def squash_key(text, game=""):
    """The name with its spaces taken out, and its numbers as they were written: two names that differ only in
    where a shop put a space or a hyphen share it ("Marvel Super Heroes" and "Marvel Superheroes", "Knockout"
    and "Knock Out", "Jumpstart" and "Jump Start", "LT-01" and "LT01", "Tuck Box" and "Tuckbox"). A key of
    whole words never pairs these: the audit of 17 Nov 2026 found sixteen such pairs live, each product on two
    pages.

    Every letter and every number must be the same: only shops' notes (without_notes), the marks some add to
    every name and the game's own name are set aside, never a pack count or a volume as key_text sets them
    aside for the words' key ("1 Pack Blister" is not "3 Pack Blister", "Gem Pack 4" not "Gem Pack 6"). The
    numbers are kept beside the letters so "Vol 1 2" is not "Vol 12". "" for a name that says nothing but its
    kind."""
    words = [w for w in expand(without_notes(chosen_option(text or ""), game)).split() if w not in STOP]
    if not any(w not in KIND_WORDS for w in words):
        return ""
    return "".join(words) + " " + ",".join(re.findall(r"\d+", " ".join(words)))


def same_letters(a, b, game=""):
    """Whether two names are one name written with the spaces in other places (squash_key)."""
    key = squash_key(a, game)
    return bool(key) and key == squash_key(b, game)


# A Magic booster's kind: a set booster box is not a draft booster box, though "set" is a word shops drop.
# Read on the plain name, so "Collector's Booster" and "Collectors English Booster" are Collector Boosters.
BOOSTER_KIND = re.compile(r"\b(set|draft|play|collector|jumpstart|gift|prerelease)s? booster")


def booster_kinds(name):
    return set(BOOSTER_KIND.findall(" ".join(LANGUAGE_WORDS.sub(" ", expand(name)).split())))


LANGUAGE_DIFFERENT = {"japanese", "korean", "chinese", "traditional", "simplified", "thai", "german", "french",
                      "italian", "spanish", "portuguese"}


def marked_different(name):
    """The words of DIFFERENT a name says, but its language: "Collector's Edition", "Case", "Damaged". The hourly
    tidy (tidy_listings) removes a shop's listing whose address says one its product's name does not."""
    text = f" {expand(name)} "
    return {word for word in DIFFERENT - LANGUAGE_DIFFERENT if f" {word} " in text}


def same_product(a, b, game=""):
    """Whether two names that share a key may be taken for one product without a person: their numbers
    agree ("Vol 4" is not "Vol 6"), and so do their set codes, booster kinds and the words that mark another
    product ("Collector's Edition Commander Deck" is left for a person, and the hourly tidy would take the
    listings it brought off "Collector Commander Deck")."""
    return (not numbers_differ(a, b, game) and not codes_differ(a, b, game)
            and not lorcana_set_numbers_differ(a, b, game)
            and booster_kinds(a) == booster_kinds(b) and marked_different(a) == marked_different(b))


# Sizes of one set's box: a slim box and a jumbo box of one code are two products.
BOX_SIZES = {"slim", "jumbo", "standard", "mini", "half"}
# Words that make a product a variant of another with the same name: an unwrapped box, a case of boxes.
VARIANT_WORDS = {"noshrink", "case", "half", "damaged", "mini", "center", "enhanced", "deluxe", "premium", "frame"}
# A set has one booster box of each size, edition and kind of booster, in each language, and a shop's other words for
# it say nothing of which: "Booster Display CDU", "Booster Display (36 Packs Factory Sealed Box)" and "36 Count Booster
# Box" were three pages beside Delta Reign's Booster Box (the owner, 10 Dec 2026: "Stop making new pages for products
# that have a stupid name ... we cannot keep on allowing so many duplicates"). So two boxes of one set are one product
# unless their numbers, codes, booster kinds or unit sold say otherwise (same_product, contradiction) or one of them
# names a size or an edition the other does not (BOX_EDITIONS; "Exclusive" is shops' filler, a Pokémon Center edition
# says Center). Not an Elite Trainer Box or a bundle: a set can have
# two, told apart by the Pokémon on them (Scarlet & Violet's Koraidon and Miraidon). Not sports cards, whose hobby,
# blaster and mega boxes are all boxes, and not Chinese, whose sets come in boxes of several sizes and kinds.
ONE_A_SET = {"booster_box", "collector_booster_box"}
BOX_EDITIONS = VARIANT_WORDS | BOX_SIZES | {
    "1st", "first", "unlimited", "special", "limited", "alpha", "beta", "omega", "compleat", "carbonite", "foil",
    "promo", "anniversary", "prize", "championship", "league", "staff", "gift", "holiday",
    "bundle", "sleeved", "blister", "tin", "deck", "collection", "trainer", "elite", "build", "battle", "starter",
    "trial", "jumbo", "slim", "plus", "with", "lot", "x2", "x3", "x4", "x5", "x6", "x10", "art", "sleeves", "playmat",
    "binder", "single", "booster pack", "tournament"}


def box_words(name, game="", set_words=frozenset()):
    """The words of a box's name that name it beyond its set, kind, size and edition: none for the set's plain box
    ("Delta Reign Booster Box", "Booster Display CDU" once its shop words are off), {"stock", "clearance"} for a shop's
    "Booster Box Stock Clearance", {"alpha"} for an "Alpha Booster Box". ``set_words``: its set's own (merge_duplicates.
    set_words)."""
    return naming_words(name, game) - set_words - GENERIC_WORDS - BOX_EDITIONS - BOOSTER_KIND_WORDS


BOOSTER_KIND_WORDS = {"set", "draft", "play", "collector", "jumpstart", "gift", "prerelease"}


def another_kind_of_box(name, game="", set_words=frozenset()):
    """Whether a name filed as a booster box has words of its own and never says booster box: "Origins Proving Grounds"
    and its "Box Set", a £28 starter box, are not the set's £148 Booster Box said another way."""
    return bool(box_words(name, game, set_words)) and not re.search(r"\bbooster\b.*\bbox\b", key_text(name, game))


def one_box(a, b, game="", set_words=frozenset(), other_sets=frozenset()):
    """Whether two names of booster boxes filed under one set, each without the set's own words, name the set's one
    box of a size, edition and kind (ONE_A_SET above). Their language is the caller's to compare. Words beyond those
    (box_words) are a shop's only when the other is the set's plain box: two boxes each with words of their own
    ("Alpha Booster Box", "Beta Booster Box") are two products. And never words of another of the game's sets
    (``other_sets``): "Stellar Crown Booster Display" filed under Surging Sparks is another set's box, filed wrong."""
    if not same_product(a, b, game) or contradiction(a, b, game) or contradiction(b, a, game):
        return False
    first, second = key_text(a, game), key_text(b, game)
    if not re.search(r"\bbox\b", first) or not re.search(r"\bbox\b", second):
        return False
    words = lambda text: {singular(w) for w in text.split()}
    if (words(first) ^ words(second)) & (BOX_EDITIONS - {"half"}):
        return False
    # Half or not by what the name says in words or by its count: "Booster Box 18 Count" is not the box, and "Booster
    # Box (18 Packs)" is the Half Booster Box.
    if half_box(a) != half_box(b):
        return False
    first, second = box_words(a, game, set_words), box_words(b, game, set_words)
    if (first ^ second) & other_sets:
        return False
    if first != second and (another_kind_of_box(a, game, set_words) or another_kind_of_box(b, game, set_words)):
        return False
    return first == second or not first or not second


HALF_SIGNS = re.compile(r"\bhalf\b|\b(?:12|18) ?(?:x ?)?(?:count|ct|(?:sealed )?(?:booster )?packs?|boosters?)\b")


def half_box(name):
    """Whether a box's name says it is a half box, in words or by its count."""
    return bool(HALF_SIGNS.search(expand(name or "")))


def code_key(name, game=""):
    """A name carrying one set code: the code with the box size and the kind of product ("sv8a #box",
    "csv10 slim #box"), else "". A code names one set, so two shops' names for one box share it however
    else they word it ("Eeveelutions Terastal Festival ex sv8a", "Pursue Glory Together csv10" and "Chasing
    Glory Together (csv10)")."""
    codes = set_codes(name, game)
    if len(codes) != 1:
        return ""
    text = key_text(name, game)
    marks = [mark for mark, pattern in KIND_MARKS if pattern.search(text)]
    return " ".join([*codes, *sorted(BOX_SIZES & set(text.split())), *marks])


def naming_words(name, game=""):
    """The words of a key that name the product, without its codes."""
    words = {singular(w) for w in key_text(name, game).split()} - LOOSE
    return {w for w in words if not is_code(w, game) and not chinese_code(w)}


def score(product_name, title, game=""):
    """0 to 100. 100 means every meaningful word of our name is in the title. ``game`` lets the language
    rules read set codes (catalogue/languages.py)."""
    ours = words(product_name)
    if not ours:
        return 0
    theirs = expand(title)
    their_words = set(theirs.split())
    hit = sum(1 for w in ours if w in their_words)
    value = int(hit / len(ours) * 100)
    ours_text = expand(product_name)
    for word in DIFFERENT:
        if word in theirs and word not in ours_text:
            return min(value, SUGGEST - 1)
    # A title in another language is another product, whether it says so in words, a seller's code or
    # a set code only that language has ("151 sv2a" is Japanese, our "151" English).
    if not same_language(product_name, title, game):
        return min(value, SUGGEST - 1)
    for kind in TYPE_WORDS:
        if (kind in theirs) != (kind in ours_text):
            if kind == "display" and "booster box" in ours_text:
                continue
            value = min(value, SUGGEST + 10)
    return value


def same_language(product_name, title, game=""):
    """False when the shop's title is in a language our product's name is not, or states two. A title that
    names no language says nothing here: shops selling only Japanese boxes often leave it out."""
    if languages.mixed(title or "", game):
        return False
    theirs = languages.language_of(title or "", game)
    return not theirs or languages.same(languages.language_of(product_name or "", game), theirs)


def best_match(title, products, game=""):
    """(product, score) for the best of ``products`` (iterable of (pk, name)) or (None, 0)."""
    best, best_score = None, 0
    for pk, name in products:
        value = score(name, title, game)
        if value > best_score or (value == best_score and best is not None and len(name) > len(best[1])):
            best, best_score = (pk, name), value
    return best, best_score


# What a shop's page or a product can say about its state: damaged, opened or unwrapped is never the plain
# sealed product, nor the plain product the damaged one. Read on expand()ed text.
DAMAGED = (r"\b(?:damaged|dent(?:ed|s)?|dinged|crushed|torn|creased|b[ -]grade|imperfect|packaging damage|"
           r"minor (?:rip|tear|damage|scuff)s?)\b")   # a page of its own is never made for one (classify.NOT_SEALED)
CONDITIONS = (
    ("damaged", re.compile(DAMAGED + r"|\bdamage\b")),
    # Not "unsealed": eBay sellers write it of One Piece boxes, which Bandai does not shrink wrap, nor
    # "resealed", which they write in warnings ("beware of resealed boxes").
    ("opened", re.compile(r"\b(?:opened|ripped seals?|cut seals?|seal (?:ripped|cut|broken)|broken seals?)\b")),
    ("noshrink", NO_SHRINK),
)
# A Pokémon Center edition ("Pokémon Center Elite Trainer Box", our "Center Perfect Order Elite Trainer Box",
# a shop's "PC ETB") is another product from the shops' edition.
POKEMON_CENTER = re.compile(r"\bcent(?:er|re)\b|\bpc (?:etb|elite trainer)\b")
# The unit a product is sold as, read after what a box holds is taken out ("Booster Box (36 Packs)").
UNITS = (
    ("case", re.compile(r"\bcases?\b")),
    ("box", re.compile(r"\bbooster box\b|\bboosters? display\b|\bdisplay box\b|\bbox of \d+|\bhobby box\b|\bdisplay$|"
                       r"\bmany packs\b")),
    ("etb", re.compile(r"\belite trainer\b|\betb\b")),
    ("bundle", re.compile(r"\bbundle\b")),
    ("pack", re.compile(r"\bbooster pack\b|\bblister\b|\bsleeved booster\b|\bbooster$|\bpacks?$")),
)
# What a shop writes after a product's own name, on expand()ed text: the game ("magic the gathering", "pokemon tcg",
# "mtg"), the language, and notes on the sale ("pre order", "sealed", "1st edition"). Taken off the end before the
# unit is read, so the unit a title ends on is still its unit. Every Dice and Dumplings title ends "| Magic: The
# Gathering", so its single "Play Booster" read as no unit at all and its price went on the booster box: the owner,
# 10 Dec 2026, of a pack at £12 beside boxes at £180: "it consistently gets booster box and booster pack messed up".
TAIL = re.compile(
    r"(?: (?:magic the gathering|magic|mtg|pokemon(?: tcg| trading card game)?|ptcg|one piece(?: card game| tcg)?|"
    r"disney lorcana(?: tcg| trading card game)?|lorcana(?: tcg)?|yu gi oh(?: tcg| trading card game)?|yugioh(?: tcg)?|"
    r"star wars unlimited|swu|flesh and blood(?: tcg)?|digimon(?: card game| tcg)?|"
    r"dragon ball super(?: card game| cg)?(?: fusion world)?|riftbound(?: league of legends)?(?: tcg)?|"
    r"league of legends(?: tcg)?|union arena|gundam(?: card game| tcg)?|weiss schwarz|cardfight vanguard|"
    r"tcg|ccg|trading card game|card game|"
    r"english|japanese|korean|chinese|german|french|italian|spanish|en|eng|jp|jpn|"
    r"pre order|preorder|sealed|new|single|1st edition|first edition|unlimited edition))+$")
CONTAINER = re.compile(r"\bbox\b|\bdisplay\b|\belite trainer\b|\betb\b|\bbundle\b|\bcases?\b|\bcollection\b|\btin\b|\bblister\b")
CONTENTS = re.compile(r"(?<!\bvol )(?<!\bvolume )(?<!\bseries )(?<!\bset )(?<!\bgem )(?<!\bwave )"
                      r"\b(?:x ?)?(\d{1,3}) ?x? (?:sealed )?(?:booster )?(packs?)\b")
# How many packs a pack product is: "3 Pack Blister", "3-Pack Blister", "2 Booster Packs". Not a volume, set or
# series number ("Vol. 3 Booster Pack", "Gem 4 Booster Pack", "Set 2 Booster Pack").
PACK_COUNT = re.compile(r"(?<!\bvol )(?<!\bvolume )(?<!\bseries )(?<!\bset )(?<!\bgem )(?<!\bwave )"
                        r"\b(\d{1,2}) ?(?:x )?(?:sealed )?(?:booster )?packs?\b")


def conditions(text):
    """Which states the text says, of CONDITIONS."""
    expanded = expand(text)
    return frozenset(name for name, pattern in CONDITIONS if pattern.search(expanded))


def units(text):
    """The units of sale the text names: case, box, etb, bundle or pack. A box's contents are not a unit."""
    expanded = expand(text)
    if CONTAINER.search(CONTENTS.sub(" ", expanded)):
        expanded = CONTENTS.sub(" ", expanded)   # what the box, bundle or blister holds
    else:
        # Six packs or more on their own are a box's worth ("Attack on Titan (16 Booster Packs)").
        expanded = CONTENTS.sub(lambda m: " many packs " if m.group(2) == "packs" and 6 <= int(m.group(1)) <= 60
                                else m.group(0), expanded)
    expanded = " ".join(expanded.split())
    ended = TAIL.sub("", expanded)   # the unit the title ends on, whatever the shop wrote after it
    return frozenset(name for name, pattern in UNITS if pattern.search(expanded) or pattern.search(ended))


# A set of several of one product sold as one: "Scene Box Set of 4", "Commander Deck Set of 2", "Scene Box Set
# (2 Count)", "Deck Display (All 4 Decks)", "Mini Tins Set Of All 5 Artworks". Never a set's own number ("Set 4",
# "Base Set 2"). Read on expand()ed text.
SET_COUNTS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "eight": 8, "nine": 9, "ten": 10}
SET_OF = re.compile(r"\bset of (?:all )?(\d{1,2})\b|\bset (\d{1,2}) count\b"
                    r"|\ball (\d{1,2}|two|three|four|five|six|eight|nine|ten)\b")
# What a title says when it sells several of a thing as one: a count, a plural, a bundle, a display, a case.
SEVERAL = re.compile(
    r"\bset of \d{1,2}\b|\b\d{1,2} ?(?:count|ct|pcs?|pieces?|decks|tins|boxes|sets)\b|\b(?:x ?\d{1,2}|\d{1,2} ?x)\b"
    r"|\bbundles?\b|\bdisplay\b|\bcases?\b|\ball (?:\d{1,2}|two|three|four|five|six|eight|nine|ten)\b"
    r"|\b(?:box|pack|lot) of \d{1,2}\b"
    r"|\b(?:complete|full|whole) set\b|\bboth\b|\bpair\b|\b(?:decks|tins|boxes)\b|\b(?:decks?|tins?|box|collection) set\b")


def set_of(text):
    """How many of one product a set is, when the text says so ("set of 4", "all 4 decks"); else None."""
    found = SET_OF.search(expand(text))
    if not found:
        return None
    said = next(group for group in found.groups() if group)
    count = SET_COUNTS.get(said) or int(said)
    return count if count > 1 else None


def unit_conflict(name, title):
    """Why a shop's ``title`` is sold as another unit than our product ``name``, or "": another unit of sale (a
    case, a box, a pack), another number of packs ("3-Pack Blister" on our 1 Pack Blister), another number in a set
    ("Set of 2" on our Set of 4), or one item where ours is a set of several ("Set of 4", "All 4 Decks").

    The part of contradiction a matching barcode cannot settle. A barcode names a product line, not always the
    unit: a shop puts the box's barcode on the pack cut from it, and one barcode covers a set of four scene boxes
    and each box of it (the owner, 4 Dec 2026, of a single box at £64.95 shown as the cheapest "Set of 4": "why
    doesn't it know that's a set of 4"; and the same day of one Twin Suns deck at £27.80 on our "Deck Display (All 4
    Decks)", which a shop sold under the display's barcode: "One is a 4 pack one is 2"). So every way a page joins a
    product asks this, the barcode's too.

    The last rule is the one place a title is judged on what it leaves out. A set of N is the same item N times,
    so a title that says nothing of several (no count, no plural, no bundle, display or case) is the single
    item's own title, and its price a quarter of the set's."""
    mine, theirs = units(name), units(title)
    if ("case" in mine) != ("case" in theirs):
        return "another unit of sale"
    if mine and theirs and not mine & theirs:
        return "another unit of sale"
    # A box that is a bundle too is the bundle: an eBay seller's "Riftbound Radiance Booster Box Vault Bundle" at £45.24
    # was the Booster Box's cheapest price (a visitor's report, 28 Dec 2026), "box" being in both.
    if "box" in mine and "bundle" not in mine and "bundle" in theirs:
        return "another unit of sale"
    ours_count, their_count = pack_count(name), pack_count(title)
    if ours_count is not None and their_count is not None and ours_count != their_count:
        return "another number of packs"
    ours_set, their_set = set_of(name), set_of(title)
    if ours_set and their_set and ours_set != their_set:
        return "another number in the set"
    # Both saying the same number of packs is the title saying several ("4 Booster Packs (All 4 Types)").
    same_packs = ours_count is not None and ours_count == their_count
    if ours_set and not their_set and not same_packs and not SEVERAL.search(expand(title)):
        return "one item, not the set"
    return ""


def sold_as_another_unit(name, title):
    """unit_conflict for a shop's title as it was read, its own name and notes still on it."""
    return unit_conflict(name, shop_title(title)) if title and name else ""


def pack_count(text):
    """How many packs a pack product holds, when it says so and is not a box, case or bundle; else None."""
    expanded = expand(text)
    if re.search(r"\bbox\b|\bdisplay\b|\belite trainer\b|\betb\b|\bcases?\b|\bbundle\b|\bcollection\b|\btin\b", expanded):
        return None
    counts = {int(n) for n in PACK_COUNT.findall(expanded)}
    return counts.pop() if len(counts) == 1 else None


def _code(word):
    """One spelling for Dragon Ball's set codes: "B31" and "BT31" are one set."""
    return re.sub(r"^b(?=\d)", "bt", word)


def codes_conflict(title, name, game=""):
    """True when a title's set codes and our name's have nothing to say for each other: neither holds the
    other's ("OP15" against "OP18", "SV4M" against "SV1S"), or they name two series. A title that adds a code
    to ours ("Starter Decks ST31-ST36 (Blue Kuzan (ST-33))" for "Starter Decks ST31 ST36 (Blue Kuzan)") or
    leaves one of ours out ("OP15" for "OP 15 EB 04") is not plainly another product."""
    first = {_code(code) for code in set_codes(title, game)}
    second = {_code(code) for code in set_codes(name, game)}
    if first and second and not (first <= second or second <= first):
        return True
    first, second = series_of(title, game), series_of(name, game)
    return bool(first and second and not first & second)


def contradiction(name, title, game="", language=None):
    """Why a shop's ``title`` plainly names another product than our product ``name``, or "".

    Only what the title says outright counts, never what it leaves out: another game, another set code
    ("OP15" on our OP18 box, "SV4M" on our SV1S), another language, a Pokémon Center edition against the
    shops' edition, a damaged, opened or unwrapped item against the sealed one, another unit of sale (a
    case, a box, a pack), another number of packs ("3-Pack Blister" on our 1 Pack Blister) or one item where
    ours is a set of several (unit_conflict, the one rule that reads what a title leaves out). ``language``
    is our product's language when known ("" for English). The same rules as same_product, read for a shop's
    title against our name: every way a page joins a product (link, name, barcode not ours, eBay's search,
    the stockist finder) and the hourly tidy ask it.
    """
    from .classify import find_game   # classify reads this module

    if not title or not name:
        return ""
    named = find_game(title)
    if game and named is not None and named != game and find_game(name) is None:
        return "another game"
    clean = shop_title(title)
    if codes_conflict(clean, name, game):
        return "another set code"
    # Our product's language field, or the one its name states: either may be the fuller.
    ours = {languages.language_of(name, game)} | ({language} if language is not None else set())
    theirs = languages.language_of(title, game)
    if languages.mixed(title, game) and not languages.mixed(name, game):
        return "another language"
    if not any(languages.same(code, theirs) for code in ours) and not languages.mixed(name, game):
        if theirs or languages.ENGLISH_WORDS.search(title.lower()):
            return "another language"
    if game == POKEMON and bool(POKEMON_CENTER.search(expand(clean))) != bool(POKEMON_CENTER.search(expand(name))):
        return "Pokémon Center against the shops' edition"
    if conditions(clean) != conditions(name):
        return "another condition"
    if game == RIFTBOUND and VAULT.search(expand(clean)) and not re.search(r"\bvault\b|\bbundle\b", expand(name)):
        return "a Vault, not ours"   # Riftbound's Vault Bundle, however much of its name a seller gives
    return unit_conflict(name, clean)
