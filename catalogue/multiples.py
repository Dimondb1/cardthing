"""
A display or case of several, sold under the single item's title.

The owner, 8 Dec 2026, of Kirton Games' display of six Weiss Schwarz trial decks at £97.15 on the single deck's page
beside Zatu's single at £13.28: "Pack of 6 vs a single how are stopping this happening." The shop's title was the
single deck's, word for word, so no title rule could tell: only its description ("50 cards per deck, 6 decks per
display") and its price said so. Either alone proves nothing. Makers print "6 decks per display" on the single deck's
own page too, and a dear price may only be a dear shop. Together they do:

* the page's title or description names N of this kind of product to a display, case or box (named: "6 decks per
  display", "case of 6 boxes", "each display contains 8 decks"; never what the product itself holds, so "36 packs per
  display" on a booster box's page counts for nothing), and
* its price is about N times the cheapest other shop's (reading: from half of N times, and at least twice, to twice
  N times).

Such a price is the display's, not the item's. Every hour (sort, a step of tidy_all) it moves to the display's own
product: the site's own when it has one (find), else one made for it, "<name> Display (6 Decks)" or "<name> Case of 6
Boxes" (make; names the hourly retype and tidy leave as they are). For a booster
pack the several is a booster box, which the site files as its own kind: the price moves to the set's one box when
there is exactly one, and is otherwise left for the owner. The move is every move's (catalogue/moves.py): it is listed
under Sorted for you with Undo, the page stays on the display's product at each read though its title says nothing of
several, and the two products are never paired as duplicates. A price the owner or Claude has answered, or counted
with This price is right, or one moved before (an Undo is the owner saying no), is left alone.

Only shops' pages are read this way, never eBay's or Amazon's: a seller's words there are a stranger's.

The owner's own Another product (web/another_product.py) makes or finds the same products by hand, for what this
cannot read: a count the shop gives nowhere.
"""

import re
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from . import autopilot, moves, owner_edits, sanity
from .matching import match_key, set_of
from .models import CheckAnswer, Listing, Product, Retailer
from .search import normalise

MIN_COUNT, MAX_COUNT = 3, 60
RATIO_FLOOR = Decimal("2")     # never under twice the cheapest other shop
LOW, HIGH = Decimal("0.5"), Decimal("2")   # of N times that shop's price
NAME_MAX = 200
T = Product.Type
PACKS = (T.BOOSTER_PACK, T.COLLECTOR_BOOSTER_PACK)
BOX_OF = {T.BOOSTER_PACK: T.BOOSTER_BOX, T.COLLECTOR_BOOSTER_PACK: T.COLLECTOR_BOOSTER_BOX}
# How each kind of product is counted when several are sold as one, and the word for several of it in a name.
KIND_UNITS = {
    T.DECK: (r"decks?", "Decks"),
    T.TIN: (r"tins?", "Tins"),
    T.BOOSTER_PACK: (r"(?:booster )?packs?|boosters?", "Packs"),
    T.COLLECTOR_BOOSTER_PACK: (r"(?:collector )?(?:booster )?packs?|boosters?", "Packs"),
    T.BOOSTER_BOX: (r"(?:booster )?box(?:es)?|displays?", "Boxes"),
    T.COLLECTOR_BOOSTER_BOX: (r"(?:collector )?(?:booster )?box(?:es)?|displays?", "Boxes"),
    T.ELITE_TRAINER_BOX: (r"(?:elite trainer )?box(?:es)?|etbs?", "Boxes"),
    T.BUNDLE: (r"(?:booster )?bundles?", "Bundles"),
    T.COLLECTION_BOX: (r"(?:collection )?box(?:es)?|collections?", "Boxes"),
    T.GIFT_SET: (r"(?:gift )?sets?", "Sets"),
}
CONTAINERS = r"display box|display|master case|case|carton|outer|inner|box"
# Kinds a bare "display of 6" can only mean several of: a booster box's "display of 36" is its own packs.
BARE_DISPLAY = (T.DECK, T.TIN, T.ELITE_TRAINER_BOX, T.BUNDLE, T.COLLECTION_BOX, T.GIFT_SET)
CONTAINER_NAMES = {"display box": "Display", "display": "Display", "master case": "Case", "case": "Case",
                   "carton": "Case", "outer": "Case", "inner": "Display", "box": "Display"}
# The LIKE words a listing's text must hold to be worth reading: one query narrows the whole table to a handful.
HINTS = ("per display", "per case", "per box", "per carton", "per outer", "display of", "case of", "display contains",
         "case contains", "in a display", "in each display", "in a case", "in each case", "to a display", "to a case",
         "deck display", "tin display")


@dataclass(frozen=True)
class Named:
    count: int
    container: str     # "Display" or "Case", as a product's name says it
    unit: str          # "Decks", "Tins", "Boxes" and so on
    words: str         # the shop's own words, for saying why


@dataclass(frozen=True)
class Reading:
    named: Named
    times: Decimal       # this price over the cheapest other shop's
    other_shop: str
    other_price: Decimal

    @property
    def why(self):
        return (f"A {self.named.container.lower()} of {self.named.count}: its price is {self.times:.1f} times "
                f"{self.other_shop}'s £{self.other_price:.2f}, and its page says \"{self.named.words}\"")[:300]


def plain(text):
    """Lower case, the multiplication sign as x, hyphens and punctuation as spaces."""
    text = (text or "").lower().replace("×", "x")
    return " ".join(re.sub(r"[^a-z0-9£.]+", " ", text).split())


def patterns(kind):
    units = KIND_UNITS[kind][0]
    found = [
        # "6 decks per display", "8 tins in each case", "10 x boxes to a carton"
        (re.compile(rf"\b(?P<n>\d{{1,2}}) (?:x )?(?P<u>{units}) (?:per|in (?:a|an|each|every|the|one)|to (?:a|an|each|the)) "
                    rf"(?:sealed |full )?(?P<c>{CONTAINERS})\b"), True),
        # "display of 6 decks", "each case contains 10 boxes", "display box holds 8 tins"
        (re.compile(rf"\b(?P<c>{CONTAINERS})s? (?:of|contains?|containing|includes?|including|holds?|holding|has|have|with) "
                    rf"(?P<n>\d{{1,2}}) (?:x )?(?P<u>{units})\b"), True),
        # "6 deck display", "10 tin case"
        (re.compile(rf"\b(?P<n>\d{{1,2}}) (?P<u>{units}) (?P<c>display box|display|master case|case|carton)\b"), True),
    ]
    if kind not in PACKS:
        # "case of 6", with no word after it for what the six are
        found.append((re.compile(r"\b(?P<c>master case|case|carton) of (?P<n>\d{1,2})\b(?! (?:x )?[a-z])"), False))
    if kind in BARE_DISPLAY:
        found.append((re.compile(r"\b(?P<c>display box|display) of (?P<n>\d{1,2})\b(?! (?:x )?[a-z])"), False))
    return found


_PATTERNS = {}


def named(kind, *texts):
    """[Named] for each number of this kind of product a text says go to a display, case or box, in the order
    found, each number once. [] for a kind that is never sold in several, or a text that says none."""
    if kind not in KIND_UNITS:
        return []
    if kind not in _PATTERNS:
        _PATTERNS[kind] = patterns(kind)
    found = {}
    for text in texts:
        text = plain(text)
        if not text:
            continue
        for pattern, _has_unit in _PATTERNS[kind]:
            for match in pattern.finditer(text):
                count = int(match.group("n"))
                if MIN_COUNT <= count <= MAX_COUNT and count not in found:
                    container = match.group("c")
                    if kind in PACKS and container in ("case", "master case", "carton", "outer"):
                        continue   # packs to a case are many boxes: no one product of ours
                    found[count] = Named(count, CONTAINER_NAMES[container], KIND_UNITS[kind][1], match.group(0))
    return list(found.values())


def fits(count, times, confirmed=False):
    """Whether a price ``times`` the cheapest other shop's is a display of ``count``. ``confirmed``, by someone who
    read the page and says it sells several (Claude), it need only be at least twice."""
    return (RATIO_FLOOR if confirmed else max(RATIO_FLOOR, LOW * count)) <= times <= HIGH * count


def figure(listing):
    return listing.delivered_price if listing.delivery_known else listing.price


def reading(listing, others, text=None, confirmed=False):
    """The Reading of ``listing`` as a display or case of several, or None. ``others`` are the product's other
    listings (each with its retailer): the shops' current buyable prices among them are what it is compared with.
    ``text`` is the listing's description when the caller loaded it (listings are read without theirs).
    ``confirmed`` as fits takes it."""
    if listing.retailer.source_type in sanity.MARKETPLACES:
        return None
    description = text if text is not None else Listing.objects.filter(pk=listing.pk).values_list("description", flat=True).first()
    counts = named(listing.product.product_type, listing.title, description)
    if not counts:
        return None
    cutoff = sanity.stale_cutoff(timezone.now())
    peers = [other for other in others
             if other.pk != listing.pk and other.retailer_id != listing.retailer_id and other.is_active
             and other.retailer.source_type not in sanity.MARKETPLACES and other.availability in Listing.BUYABLE
             and other.sanity != Listing.Sanity.EXCLUDED and other.last_checked >= cutoff and figure(other) > 0]
    if not peers or figure(listing) <= 0:
        return None
    cheapest = min(peers, key=lambda other: (figure(other), other.pk))
    times = figure(listing) / figure(cheapest)
    fitting = [one for one in counts if fits(one.count, times, confirmed)]
    if len(fitting) != 1:
        return None   # none fits, or two do and the page does not say which it sells
    return Reading(fitting[0], times.quantize(Decimal("0.1")), cheapest.retailer.name, figure(cheapest))


# The product several of one are ---------------------------------------------------------------------------------

SEVERAL_IN_NAME = re.compile(
    r"\s*[-,:]?\s*\(?\b(?:display box|display|master case|case|carton)\b\s*(?:of\s*)?\(?\s*(?:all\s*)?(\d{1,2})?\s*"
    r"(?:x\s*)?(?:decks?|tins?|box(?:es)?|packs?|bundles?|sets?|collections?)?\s*\)?\s*\)?", re.I)
COUNT_IN_NAME = re.compile(r"\b(?:of|all)?\s*\(?\s*(\d{1,2})\s*(?:x\s*)?(?:decks|tins|boxes|packs|bundles|sets|collections|count)\b"
                           r"|\b(?:display|case|carton) of (\d{1,2})\b", re.I)


def count_in_name(name):
    """How many of one product a product's name says it is ("Display (6 Decks)", "Case of 6", "Set of 4"), or None."""
    several = set_of(name)
    if several:
        return several
    found = COUNT_IN_NAME.search(name or "")
    if not found:
        return None
    count = int(next(group for group in found.groups() if group))
    return count if count > 1 else None


def single_name(name):
    """A several-of name as its single item's: "X Deck Display (6 Decks)" is "X Deck"."""
    text = SEVERAL_IN_NAME.sub(" ", name or "")
    text = re.sub(r"\bset of (?:all )?\d{1,2}\b|\(\s*all \d{1,2}[^)]*\)", " ", text, flags=re.I)
    return " ".join(text.split()).strip(" -,:")


def several_name(product, count, container="Display", unit=None):
    """The name of ``count`` of ``product`` sold as one: "<name> Display (6 Decks)"."""
    unit = unit or KIND_UNITS.get(product.product_type, ("", "Items"))[1]
    # "Case of 6 Boxes", never "Case (6 Boxes)": a bare "case" in a name reads as an accessory (classify.NOT_SEALED),
    # and the hourly tidy would take the product down.
    suffix = f" Case of {count} {unit}" if container == "Case" else f" {container} ({count} {unit})"
    return f"{product.name[:NAME_MAX - len(suffix)].rstrip()}{suffix}"


def find(product, count, name=""):
    """The product shown on the site that is ``count`` of ``product`` sold as one, or None. For a booster pack that is
    its set's booster box, when the set has exactly one in the pack's language."""
    kind = product.product_type
    if kind in PACKS:
        if not product.product_set_id:
            return None
        boxes = [row for row in Product.objects.filter(is_active=True, game_id=product.game_id,
                                                       product_set_id=product.product_set_id, product_type=BOX_OF[kind])
                 if row.language == product.language and count_in_name(row.name) is None
                 and "case" not in normalise(row.name).split()]
        return boxes[0] if len(boxes) == 1 else None
    game = product.game.slug
    mine = match_key(product.name, game)
    typed = normalise(name)
    rows = (Product.objects.filter(is_active=True, game_id=product.game_id, product_type=kind)
            .exclude(pk=product.pk).select_related("game").order_by("pk"))
    rows = [row for row in rows if row.language == product.language]
    for row in rows:
        if typed and normalise(row.name) == typed:
            return row
    for row in rows:
        if count_in_name(row.name) == count and mine and match_key(single_name(row.name), game) == mine:
            return row
    return None


def make(product, name, user_id=None):
    """A new product for several of ``product`` sold as one, called ``name``: the same game, kind and set. No barcode,
    picture or pack count is copied: a display has its own. Shown on the site at once. Raises moves.Refused."""
    from django.contrib.admin.models import ADDITION

    name = " ".join((name or "").split())[:NAME_MAX]
    if not name:
        raise moves.Refused("Type a name for the new product.")
    data = {"game": product.game_id, "name": name, "product_type": product.product_type,
            "product_set": product.product_set_id or "", "ean": "", "release_date": "", "is_active": True}
    form = owner_edits.ProductAddForm(data, instance=Product(slug=owner_edits.unique_slug(name)))
    if not form.is_valid():
        raise moves.Refused(owner_edits.form_problem(form))
    made = form.save()
    if made.language != product.language:
        raise moves.Refused(f"The name \"{name}\" reads as another language than {product.name}. Change the name.")
    owner_edits.log(user_id, Product.objects.filter(pk=made.pk), ADDITION, f"Made for several of {product.name} sold as one")
    return made


def target_for(product, named_as, name="", user_id=None):
    """(the product ``named_as.count`` of ``product`` is, whether it was made), found else made. (None, False) for a
    booster pack whose set has no one booster box: nothing is made there."""
    wanted = name or several_name(product, named_as.count, named_as.container, named_as.unit)
    found = find(product, named_as.count, wanted)
    if found is not None:
        return found, False
    if product.product_type in PACKS:
        return None, False
    return make(product, wanted, user_id), True


# The hourly rule -------------------------------------------------------------------------------------------------

def candidates():
    """The shops' listings whose title or description may name several to a display or case: shown, buyable, on a
    product shown on the site and of a kind sold in several. One query, the descriptions loaded."""
    hint = Q()
    for words in HINTS:
        hint |= Q(description__icontains=words) | Q(title__icontains=words)
    return (Listing.objects.defer(None).buyable()
            .filter(hint, product__is_active=True, product__product_type__in=list(KIND_UNITS), trusted_price__isnull=True)
            .exclude(retailer__source_type__in=(Retailer.Source.AMAZON, Retailer.Source.EBAY))
            .select_related("product__game", "product__product_set", "retailer").order_by("pk"))


def sort(dry_run=False):
    """Move every shop's price that reads as a display or case of several (reading) to that product. Returns
    [(listing, reading, the product it went to or would, whether that product is new)]. A price anyone has answered,
    or that was moved before, is left alone."""
    from django.db import transaction

    rows = list(candidates())
    if not rows:
        return []
    answered = autopilot.answered_listings() | set(
        CheckAnswer.objects.filter(kind=CheckAnswer.Kind.MOVE, listing__isnull=False).values_list("listing_id", flat=True))
    rows = [row for row in rows if row.pk not in answered]
    others = {}
    for other in (Listing.objects.filter(product_id__in={row.product_id for row in rows}, is_active=True)
                  .select_related("retailer")):
        others.setdefault(other.product_id, []).append(other)
    done = []
    for listing in rows:
        found = reading(listing, others.get(listing.product_id, ()), text=listing.description)
        if found is None:
            continue
        product = listing.product
        if dry_run:
            target = find(product, found.named.count)
            done.append((listing, found, target, target is None and product.product_type not in PACKS))
            continue
        try:
            with transaction.atomic():
                target, made = target_for(product, found.named)
                if target is None:
                    continue
                moves.move(listing, target, why=found.why, made=made, by_owner=False)
        except moves.Refused:
            continue
        # Its place among the product's other prices has gone: the next listing of that product is read without it.
        others[product.pk] = [other for other in others.get(product.pk, ()) if other.pk != listing.pk]
        done.append((listing, found, target, made))
    if done and not dry_run:
        from .signals import clear_list_caches

        clear_list_caches(force=True)
    return done
