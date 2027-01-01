"""
What is inside a product: how many packs, and how many cards in each, read from the shops' own descriptions.

The owner, 30 Oct 2026: "we need to know what comes in a pack, for example in a booster box how many booster
packs". The product page shows it with the price per pack, so a box, a bundle and an Elite Trainer Box can be
weighed against each other. Nothing is guessed from the product type: counts differ by game, language and set
(an English Pokémon box has 36 packs, a Japanese one 30, a Magic Play Booster box 30, One Piece 24), so a count is
shown only when shops say it.

Each live UK shop listing's description (kept by every read, importers.clean_description) gives at most one
count of packs and one of cards a pack, and only when it states it plainly and once: a description giving two
different counts, or describing a case of several boxes, gives none. The product's count is the one most of the
shops that give one agree on, more than all the others together. Marketplaces' descriptions are sellers' own words
and are never read. A booster pack is one pack unless its own name counts several ("3 Booster Packs"): a single pack's
description often says what the box it comes from holds ("each display contains 30 packs"). The owner's own figures (Product.packs, cards_per_pack) always win; refresh_contents keeps the
shops' (packs_found, cards_found) each hour from tidy_all.

A price a pack is shown only where the catalogue's own evidence allows it (believable): never under half of what the
cheapest single booster packs of the same set, else game, cost.
"""

import re
from collections import Counter
from decimal import ROUND_HALF_UP, Decimal

# Pack counts a sealed product can hold: a single pack up to the largest boxes. A number outside is something else
# (a set's number, "151", or a count of cards). No pack holds fewer than FEWEST_CARDS cards: "1 code card per pack" is
# an extra, not the pack.
MOST_PACKS = 60
FEWEST_CARDS, MOST_CARDS = 3, 30

# One or two digits standing alone: never part of a price (£2.50), a larger number (a set's 151), a set code (OP-11,
# SV10), a percentage, or an ordinal ("30th Celebration Booster Pack" is one pack, not 30: the owner, 2 Nov 2026,
# "This is not a 30 pack booster").
NUMBER = r"(?<![\w£$€/-])(?<!\d[.,])(\d{1,2})(?![\d%]|[.,]\d|(?i:st|nd|rd|th)\b)"
NUMBER_ALONE = re.compile(NUMBER)
# What a pack is called: booster packs, packs, and Magic's and others' named boosters.
PACK_WORD = re.compile(
    r"\b(?:booster\s+packs?|packs?|(?:play|draft|set|collector|jumpstart|premium|sleeved)\s+boosters?|boosters)\b", re.I)
# Where a clause ends, so a count is only ever read from the clause its pack word is in. Not a colon: "Pokémon TCG:"
# is in the middle of most pack names. Nor the point in a price (£2.50), nor the one in "Vol." and "No.", which name a
# release (NAMES_RELEASE).
BREAK = re.compile(r"(?<!\bno)(?<!\bvol)[.,](?!\d)|[;!?\n•|()\[\]]|\s[-–]\s", re.I)
# Words, never a number, between a count and what it counts.
WORDS = r"(?:[^\W\d][\w'’:-]*\s+)"
# A number that counts something else: cards ("1 full-art foil promo card", "10 cards per pack"), or boxes and the like
# ("1 booster box containing 36 packs").
COUNTS_OTHER = re.compile(r"\s*(?:x|×)?\s*" + WORDS + r"{0,4}?(?:cards?|box|boxes|displays?|tins?|bundles?|blisters?|"
                          r"cases?|sleeves|dice|coins?)\b", re.I)
# A share ("1 of 36 packs", "1 from 4 promo cards"): neither number is the count.
SHARE = re.compile(r"\s+(?:of|from)\s+" + NUMBER, re.I)
# A number that names a release, not a count: "Gem Pack Vol 7 Booster Pack" and "Gym Promo Vol. 10 Booster Pack" are one
# pack each (the owner, 10 Nov 2026: "not 7 packs"), as are "Special Series 15", "Season 3", "Kaiju No. 8". Not
# "Collection": "Ascended Heroes Collection 2 Pack Blister" holds two packs.
# Yu-Gi-Oh's Rarity Collection is numbered too: "Rarity Collection 5 Booster Box" read as five packs, so the box's
# price was shared over five and the game's page said "£20.67 a pack" (a test of the site, 15 Dec 2026).
NAMES_RELEASE = re.compile(
    r"\b(?:vol|volume|series|season|wave|part|chapter|no|rarity\s+collection)\.?\s*#?\s*$|#\s*$", re.I)
LOOK_BACK = 120
# A booster box holds at least this many packs. Fewer in a shop's words is what comes with it or how it is sold ("2 packs
# per person"): shared over that, a Japanese One Piece box read as £48.12 a pack and a Yu-Gi-Oh Rarity Collection box as
# £21.62 (a test of the site, 24 Dec 2026). The owner's own figure may say fewer.
LEAST_IN_BOX = 6
CARDS = (
    # "10 cards per pack", "5 cards in each pack", "14 Magic cards per Play Booster".
    re.compile(NUMBER + r"\s*" + WORDS + r"{0,4}?cards?\s+(?:per|in\s+(?:each|every|a|the)|each|a)\s+" + WORDS +
               r"{0,2}?(?:pack|booster)s?\b", re.I),
    # "Each booster pack contains 10 cards", "Each Play Booster contains 14 Magic: The Gathering cards".
    re.compile(r"\b(?:each|every|per|one)\s+" + WORDS + r"{0,2}?(?:pack|booster)\s+(?:contains|includes|has|holds|"
               r"comes\s+with|features)\s+" + NUMBER + r"\s*" + WORDS + r"{0,4}?cards?\b", re.I),
    # "36 packs of 10 cards", "booster packs with 10 cards each".
    re.compile(r"\b(?:packs?|boosters?)\s+(?:of|with)\s+" + NUMBER + r"\s*" + WORDS + r"{0,2}?cards?\b", re.I),
    # A list that ends in "per pack": "10 cards, 1 Basic Energy and 1 Pokémon TCG Live code card per pack".
    re.compile(NUMBER + r"\s*" + WORDS + r"{0,2}?cards?\s*(?:,|\band\b|\bplus\b|\+)[^.;\n]{0,80}?\b(?:per|in\s+each|"
               r"in\s+every|each)\s+(?:booster\s+)?pack\b", re.I),
)
# Cards that come with a pack but are not its cards: a code card, an Energy, a promo. "1 Pokémon TCG Live code card per
# pack" is not a pack of one card.
EXTRA_CARDS = re.compile(r"\b(?:code|energy|energies|promo|bonus|jumbo|oversized?|guide|rules?|tokens?|online|live)\b",
                         re.I)
# "per pack", "each pack": a rate, never a count of packs ("1 code card per pack").
RATE = re.compile(r"\b(?:per|each|every)\s+$", re.I)
# Several boxes in one product (a case, a display of displays): the pack count given is a box's, not the product's.
BOXES = re.compile(NUMBER + r"\s*(?:x|×)?\s*(?:sealed\s+)?(?:booster\s+)?(?:boxes|box|displays?)\b", re.I)
CASE = re.compile(r"\bcase\s+of\b|\bsealed\s+case\b|\bbooster\s+box\s+case\b", re.I)
# Several blisters, tins or bundles in one product, each with packs of its own: "12 x 2 Pack Blisters" is 24 packs, not
# 12, and "a display of 10 tins, each with 2 booster packs" is 20, not 2. Read as a case is: no count. Only when the
# description multiplies them plainly: a single tin's "collect all 5 mini tins" is not a product of five.
MULTIPLES = re.compile(NUMBER + r"\s*(?:x|×)\s*\d{1,2}\s*-?\s*(?:booster\s+)?packs?\b", re.I)
UNITS = re.compile(NUMBER + r"\s*(?:x|×)\s*" + WORDS + r"{0,2}?(?:blisters?|tins?|bundles?)\b"
                   r"|\b(?:display|case|carton)\s+of\s+" + NUMBER + r"\s*" + WORDS + r"{0,2}?(?:blisters|tins|bundles)\b",
                   re.I)
# A product whose own name says it holds several tins, bundles, blisters or boxes, each with packs of its own: "Ascended
# Heroes ME2.5 Mini Tin Display (10 Tins)" was "2 packs, £114.98 each" and "White Flare Booster Bundle Display Box" "6
# packs, £158.33 each" on 3 Dec 2026, a single tin's or bundle's count. The owner, the same day, of "Mega Evolution
# Ascended Heroes Mini Tins Assorted Display CDU 10" at "2 packs, £139.98 each": "hide the per-pack price on multi-tin
# displays unless the total pack count is verified". Its shops' counts are a unit's, so it takes none of theirs
# (refresh_contents), and only the owner's own total counts (Product.packs_inside, holds_several). Any tin named with a
# display or a counter display unit (CDU) after it, a counted number of tins ("6 tins", "8 pack mini tins"), a set of
# several ("Mega Forces Tin Set of 3") and a tin bundle are several; one tin at random from an assorted display is one.
UNITS_IN_NAME = re.compile(
    r"\b(?:mini\s+)?(?:tins?|bundles?|blisters?)(?:\s+mini)?\s+(?:sealed\s+)?display\b|"
    r"\btins?\b.*\b(?:display|cdu)\b|"
    r"\bbuild\s*(?:&|and|\+)\s*battle\s+(?:box(?:es)?\s+)?display\b|"
    r"\(\s*\d{1,2}\s*(?:x\s*)?(?:mini\s+)?(?:tins|bundles|blisters|boxes)\s*\)|"
    r"\b(?:display|case)\s+of\s+\d{1,2}\s+(?:mini\s+)?(?:tins|bundles|blisters|boxes)\b|"
    r"\b\d{1,2}\s*(?:x\s*)?(?:pack\s+)?(?:mini\s+)?tins\b|\bset\s+of\s+(?:all\s+)?\d{1,2}\b|"
    r"\b(?:mini\s+)?tins?\s+bundles?\b", re.I)
# One of a display's tins, picked at random ("Mini Tins Assorted Display 30th Celebration 1 At Random"): one tin.
ONE_OF_THEM = re.compile(r"\b(?:1|one)\s+(?:tin\s+)?at\s+random\b|\bsingle\s+(?:mini\s+)?tin\b", re.I)
# How many units such a name counts ("(10 Tins)", "CDU 10", "Set of 5", "6 tins"), when it says.
UNITS_COUNT = re.compile(r"\b(\d{1,2})\s*(?:x\s*)?(?:pack\s+)?(?:mini\s+)?(?:tins|bundles|blisters|boxes)\b|"
                         r"\bcdu\s+(\d{1,2})\b|\bset\s+of\s+(?:all\s+)?(\d{1,2})\b", re.I)


def holds_several(name):
    """(True, how many units it names or None) when a product's own name says it holds several tins, bundles, blisters
    or boxes (UNITS_IN_NAME), else (False, None)."""
    name = name or ""
    if not UNITS_IN_NAME.search(name) or ONE_OF_THEM.search(name):
        return False, None
    found = UNITS_COUNT.search(name)
    units = int(next(group for group in found.groups() if group)) if found else None
    return True, units if units and units >= 2 else None


def verified_packs(name, owner_packs, shop_packs):
    """The packs a product holds, as pages and Rip give it (Product.packs_inside): the owner's figure, else the one
    its shops agree on. A product that holds several units (holds_several) has only the owner's, and only when it is
    at least one pack a unit it names: its shops give one unit's."""
    several, units = holds_several(name)
    if not several:
        return owner_packs or shop_packs
    if owner_packs and (units is None or owner_packs >= units):
        return owner_packs
    return None
# What a carton holds ("QTY: 12 per Carton", "Carton of 12 blisters"): the description is of the carton the product
# ships in, or of a carton, so its counts are not the product's. The owner's screenshot of 28 Nov 2026 pictured 30th
# Celebration by a carton labelled "2-PACK BLISTER ... QTY: 12 per Carton", beside "From £0.60 a pack".
CARTON = re.compile(r"\bper\s+cartons?\b|\bcartons?\s+(?:of|contains?|holds?)\b", re.I)
# A price a pack under this share of the cheapest tenth of single booster packs (TypeBand p10, the set's else the
# game's) is not believed: the band would call a single pack that cheap doubtful (catalogue/sanity.py BAND_DOUBT_LOW).
# The owner, 28 Nov 2026: 30th Celebration under Sets people want now read "From £0.60 a pack", when its packs sell for
# about £4. A count and a price can each be another unit's: a description counting the carton a blister ships in, a
# case one shop prices at a single blister's price, a pre-order's deposit. With no band nothing contradicts it.
PACK_FLOOR = Decimal("0.5")
# And one over this many times that cheapest tenth is not believed either, in a set out for under PACK_CEILING_YEARS
# years: it is another unit's price, a case or a box filed as one pack ("From £43.94 a pack" on a 2025 set whose
# packs sell for about £5; a sleeved pack at £111.99, the price of a case of 24: a test of the site, 15 Dec 2026).
# An older set is left alone, where a pack long out of print does cost many times a new one, and so is a set with
# no date.
PACK_CEILING = Decimal("8")
PACK_CEILING_YEARS = 3


def one(found):
    """The single value a description states, or None when it states none or more than one."""
    values = set(found)
    return values.pop() if len(values) == 1 else None


def several_boxes(text):
    """Whether ``text`` describes several boxes, blisters, tins or bundles, a case or a carton, whose own counts are
    not the product's."""
    if CASE.search(text) or CARTON.search(text):
        return True
    return any(int(next(found for found in match.groups() if found)) >= 2
               for pattern in (BOXES, MULTIPLES, UNITS) for match in pattern.finditer(text))


def count_before(clause):
    """The first number in ``clause`` that counts packs, or None: counts of other things, shares and a release's number
    ("Vol 7") are passed over."""
    numbers = list(NUMBER_ALONE.finditer(clause))
    skip = set()
    for i, number in enumerate(numbers):
        after = clause[number.end():]
        if SHARE.match(after):
            skip.update({i, i + 1})
        if i in skip or COUNTS_OTHER.match(after) or NAMES_RELEASE.search(clause[:number.start()]):
            continue
        count = int(number.group(1))
        return count if 1 <= count <= MOST_PACKS else None
    return None


def packs_in(text):
    """The number of packs a shop's description says the product holds, or None.

    Each pack word ("booster packs", "Play Boosters") is read with the first count in its own clause, which starts
    after the pack word before it: "9 Pokémon TCG: Scarlet & Violet, 151 booster packs" is 9 (three digits are never
    a count), "Booster Box (36 packs)" is 36. A description that counts packs twice with different numbers, or
    describes several boxes, gives none."""
    if not text or several_boxes(text):
        return None
    found = []
    previous = 0
    for word in PACK_WORD.finditer(text):
        begin = max(previous, word.start() - LOOK_BACK)
        window = text[begin:word.start()]
        previous = word.end()
        if RATE.search(window):
            continue
        clause = window[max((cut.end() for cut in BREAK.finditer(window)), default=0):]
        count = count_before(clause)
        if count is not None:
            found.append(count)
    return one(found)


def pack_cards(match):
    """The count a CARDS match gives, or None when the cards it counts come with the pack rather than make it up (a
    code card, an Energy, a promo)."""
    between = match.string[match.end(1):match.end()]
    counted = re.split(r"cards?\b", between, maxsplit=1, flags=re.I)[0]
    return None if EXTRA_CARDS.search(counted) else int(match.group(1))


def cards_in(text):
    """The number of cards in each pack a shop's description gives, or None."""
    if not text:
        return None
    found = [pack_cards(match) for pattern in CARDS for match in pattern.finditer(text)]
    return one(count for count in found if count is not None and FEWEST_CARDS <= count <= MOST_CARDS)


def agreed(values):
    """The value most shops give, when more give it than all the others together; else None."""
    counted = Counter(value for value in values if value is not None)
    if not counted:
        return None
    (best, votes), *others = counted.most_common()
    return best if votes > sum(n for _value, n in others) else None


def found_for(descriptions):
    """(packs, cards a pack) the shops' descriptions agree on, each None when they do not."""
    descriptions = list(descriptions)
    return agreed(packs_in(text) for text in descriptions), agreed(cards_in(text) for text in descriptions)


def price_a_pack(price, packs):
    """``price`` shared over ``packs``, to the penny, or None for fewer than two packs or an unknown count."""
    if price is None or not packs or packs < 2:
        return None
    return (Decimal(price) / packs).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def recent(released, today=None):
    """Whether ``released`` (a date, or None) is within PACK_CEILING_YEARS years: a set whose packs are still sold
    new."""
    from django.utils import timezone

    if released is None:
        return False
    today = today or timezone.localdate()
    return (today - released).days <= 365 * PACK_CEILING_YEARS


def released_of(product):
    """When ``product`` came out: its own date, else its set's (for_lists carries it as ``release``), or None."""
    found = getattr(product, "release", None) or getattr(product, "release_date", None)
    if found is None and getattr(product, "product_set_id", None):
        found = product.product_set.release_date
    return found


def believable(each, low, released=None):
    """``each``, a price a pack, unless it is under PACK_FLOOR of ``low``, the cheapest tenth of single booster packs'
    prices (band_low), or, for a set out since ``released`` and still recent, over PACK_CEILING times it: None then,
    and when ``each`` is None. Without a band it stands."""
    if each is None:
        return None
    if low and Decimal(each) < low * PACK_FLOOR:
        return None
    if low and recent(released) and Decimal(each) > low * PACK_CEILING:
        return None
    return each


def band_low(product):
    """The cheapest tenth of single booster packs' prices in ``product``'s set, else its game, or None: the
    pack_band_low that for_lists (ProductQuerySet.with_pack_band) carries, else read with one query and kept on it."""
    if not hasattr(product, "pack_band_low"):
        from .models import Product

        pk = getattr(product, "pk", None)
        product.pack_band_low = None if pk is None else (
            Product.objects.filter(pk=pk).with_pack_band().order_by().values_list("pack_band_low", flat=True).first())
    return product.pack_band_low


def each_pack(price, product_type, packs):
    """What one pack costs at ``price``: a booster pack's own price, else the price shared over the ``packs`` it holds,
    or None. Not yet weighed against the band: pack_price and product_pack_price do that."""
    if price is None:
        return None
    if product_type == "booster_pack" and (packs or 1) <= 1:
        return price
    return price_a_pack(price, packs)


def pack_price(price, product_type, packs, low, released=None):
    """each_pack, or None when it is not believable against ``low`` (band_low) for a set out since ``released``: for
    rows read as values."""
    return believable(each_pack(price, product_type, packs), low, released)


def product_pack_price(price, product):
    """each_pack for ``product`` at ``price``, or None when not believable. The band is looked for only when there is a
    figure to weigh, so a product without a count costs no query."""
    each = each_pack(price, product.product_type, product.packs_inside)
    return believable(each, band_low(product), released_of(product)) if each is not None else None


def product_price_a_pack(price, product):
    """``price`` shared over ``product``'s packs (price_a_pack), as its page, rows and cards show it, or None when the
    single packs' band contradicts it (believable). The band is looked for only when there is a figure to weigh."""
    each = price_a_pack(price, product.packs_inside)
    return believable(each, band_low(product), released_of(product)) if each is not None else None


def packs_counted(product):
    """The packs a product holds for counting its cards: its count, else one for a booster pack no shop gives a count
    for, else None."""
    from .ordering import PACK_TYPES

    return product.packs_inside or (1 if product.product_type in PACK_TYPES else None)


def cards_total(product):
    """How many cards a product holds: its packs (one for a booster pack no shop gives a count for) times the cards in
    each, or None when either is not known. The same rule as ordering.with_card_price."""
    packs = packs_counted(product)
    cards = product.cards_inside
    return packs * cards if packs and cards else None


def price_a_card(price, product):
    """``price`` shared over the product's cards, or None when they cannot be counted or the price a pack it rests on is
    not believable: a card is never cheap because a pack is wrongly so. Unrounded: the page rounds it once (pence). A box
    at 25.497p a card was first rounded to 25.5p and so read as 26p (the owner, 1 Jan 2027: "price per card seems off")."""
    total = cards_total(product)
    if price is None or not total:
        return None
    if believable(Decimal(price) / packs_counted(product), band_low(product), released_of(product)) is None:
        return None
    return Decimal(price) / total


def delivered_card_price(listing, product):
    """``listing``'s delivered price shared over the product's cards (price_a_card), or None when its delivery charge
    is not known: a list ranked by price per card ranks delivered prices, as its words say, and a price before
    delivery is never set beside them."""
    if listing is None or not listing.delivery_known:
        return None
    return price_a_card(listing.shown_price, product)


def names_several_packs(name, packs):
    """Whether a booster pack's own name counts ``packs`` packs: "Surging Sparks 3 Booster Packs" or "Booster Pack x3".
    A name with no count ("30th Celebration Booster Pack") is one pack, whatever its shops' descriptions say."""
    from .classify import MULTI_PACK

    if not packs or packs < 2:
        return False
    counted = packs_in(name)
    return counted == packs if counted is not None else bool(MULTI_PACK.search(name or ""))


def refresh_contents(dry_run=False):
    """Keep each active product's packs_found and cards_found from its live UK shop listings' descriptions. One read
    of the descriptions, streamed, and one write for the products that changed. Returns how many changed."""
    from .models import Listing, Product
    from .pricing import MARKETPLACES

    by_product = {}
    rows = (Listing.objects.live().exclude(retailer__source_type__in=MARKETPLACES).exclude(description="")
            .filter(product__is_active=True).order_by().values_list("product_id", "description"))
    for product_id, description in rows.iterator(chunk_size=2000):
        by_product.setdefault(product_id, []).append((packs_in(description), cards_in(description)))
    from .ordering import PACK_TYPES

    changed = []
    for product in Product.objects.active().only("pk", "name", "product_type", "packs_found", "cards_found"):
        given = by_product.get(product.pk, [])
        now = (agreed(packs for packs, _cards in given), agreed(cards for _packs, cards in given))
        if product.product_type in PACK_TYPES and not names_several_packs(product.name, now[0]):
            now = (None, now[1])
        if product.product_type == "deck" or (product.product_type == "booster_box" and (now[0] or 0) < LEAST_IN_BOX):
            now = (None, now[1])   # a deck is bought for its deck: a Commander deck read as £50.24 a pack
        if holds_several(product.name)[0]:
            now = (None, now[1])   # a display of tins or bundles: its shops count a unit's packs, not its own
        if (product.packs_found, product.cards_found) != now:
            product.packs_found, product.cards_found = now
            changed.append(product)
    if not dry_run:
        Product.objects.bulk_update(changed, ["packs_found", "cards_found"], batch_size=500)
    return len(changed)
