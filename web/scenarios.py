"""
Plans: "I want to play Pokémon for the first time", and the shopping list for it, from one shop, at the best price.

The owner, 31 Dec 2026: "set up a feature or tool where it's based on a scenario you want to do ... we build based on
the shop that can fulfill what we need and based on the best price ... And then it builds like a shopping list. And if
possible, when you click through, is there any way that we can like push stuff into the basket on that website if it's a
Shopify one?" He chose the address, /plan/, and a row of picture cards on the home page.

* A scenario (SCENARIOS) is what someone wants to do. What it needs is held here as rules on real products' names and
  kinds, from the makers' own pages (each rule says whose): never a product we name but do not list.
* Every answer comes from ONE seller with all of it in stock, delivery included under the shop's own rules, cheapest
  first (or, with a budget, the most packs). Commission never plays a part, as on every list. When splitting the same
  list between shops is cheaper, the page says so (web/shopping.py, the Watchlist's plan).
* Left out: pre-orders, doubtful prices, shops marked Caution, Amazon (its prices show only on a product's page), other
  languages than English, pages nobody has checked, prices older than OLDEST_PRICE, and a shop whose delivery we do not know. An eBay offer counts only
  when one of it is enough, since its seller may have only one.
* The offers a scenario weighs are read once and kept for POOL_SECONDS; the ones chosen are read again for every
  visitor, so a price on the page is never the kept one.
* A Shopify shop's basket can be filled by a link (basket_url): its own /cart/ address with each item's number
  (Listing.basket_variant). Shopify opens it as the visitor's basket, which may replace one they had there.
"""

import re
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from django.db.models import Q
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_safe

from catalogue import clicks, offers
from catalogue.contents import pack_price, verified_packs
from catalogue.models import Game, Listing, Product, Retailer, TypeBand
from content import service as copy

from . import shopping

T = Product.Type
# Barcodes given out in China, Japan and Korea. English Pokémon cards never carry one, so a page with one holds packs
# in another language however its name reads (testers, 31 Dec 2026: "Gem V5", a Chinese pack of 4, headed two plans).
ASIAN_BARCODE = r"^(69[0-9]|45[0-9]|49[0-9]|880)[0-9]{10}$"
POOL_SECONDS = 600
# A plan says one shop is the best, so it never rests on a price older than this, though a product's page still shows one
# with its time (testers, 31 Dec 2026: a list built on a price read 20 hours before).
OLDEST_PRICE = timedelta(hours=12)
POOL_KEY = "plan:pool:v3:{scenario}:{game}"
MOST_OF_ONE = 10          # of one product in a list, as on the watchlist
MOST_PACKS_DRAFT = 24     # single packs of one kind for a draft: eight players' three each
MOST_PACKS_KIDS = 24      # single packs of one kind for children: a shop with one kind still fills the budget
MOST_EACH = 10            # packs for each child
DEARER_PACK = Decimal("1.5")   # a different pack joins a child's pile only up to this many times the shop's cheapest
SHOP_PRODUCTS = 25        # products weighed at one shop, best value first
SPLIT_SAVING = Decimal("1.00")   # said only when splitting the list saves at least this

# Several of something, or something that goes with decks: never one ready deck or one starter box.
SEVERAL = r"\b(display|case|bundle of|box of|set of|lot|assortment|\d+ ?x|x ?\d+)\b"
NOT_A_DECK = SEVERAL + (r"|\b(world championships?|my first battle|build (&|and) battle|deck box|sleeves?|binder|playmat|"
                        r"toolkit|bundle|mini)\b")
# Small packs given away or sold for parties, not booster packs of ten or so cards.
SMALL_PACK = r"\b(trick or trade|mcdonald'?s|promo|sample|fun pack|mini|halloween|party|oversized|jumbo|code)\b"


@dataclass(frozen=True)
class Learn:
    """What a first game needs: a ``box`` with everything for ``serves`` players, or a ready ``deck`` each."""
    box: str = ""
    serves: int = 2
    deck: str = ""


# Each from the maker: what the box holds and how many it is for.
LEARN = {
    # Pokémon Trading Card Game Battle Academy: three 60-card decks, a two-player board and guides (tcg.pokemon.com).
    # An ex, V or League Battle Deck: a 60-card deck ready to play, one for each player (pokemon.com).
    "pokemon": Learn(box=r"\bbattle academy\b", deck=r"\bbattle deck\b"),
    # Lorcana: the Gateway box and the 2-Player Starter Sets hold two decks and what goes with them; a starter deck is one.
    "lorcana": Learn(box=r"\bgateway\b|\b(2|two)[ -]player\b", deck=r"\bstarter deck\b"),
    # Magic: the Foundations Beginner Box and the Starter Kits are each for two (magic.wizards.com).
    "magic-the-gathering": Learn(box=r"\bbeginner box\b|\bstarter kit\b"),
    # Riftbound: Proving Grounds holds four decks for two to four players; a Champion Deck is one player's.
    "riftbound": Learn(box=r"\bproving grounds\b", serves=4, deck=r"\bchampion deck\b"),
    # One Piece: Learn Together holds three decks and a two-player sheet; a Starter Deck is one player's (its own cards
    # and DON!! cards), en.onepiece-cardgame.com.
    "one-piece": Learn(box=r"\blearn together\b", deck=r"\bstarter deck\b"),
}
PACK_GAMES = ("pokemon", "one-piece", "lorcana", "magic-the-gathering", "yu-gi-oh", "riftbound")


@dataclass(frozen=True)
class Scenario:
    slug: str
    key: str               # its wording: plan.<key>.*
    kind: str              # learn, kids, most or draft
    games: tuple
    people: tuple = ()     # how many can be chosen, and the usual number first asked for
    usual: int = 0
    budgets: tuple = ()
    budget: int = 0

    @property
    def picture(self):
        return f"img/plan/{self.slug}.svg"

    def get_absolute_url(self):
        return reverse("web:plan_for", args=[self.slug])


BUDGETS = (10, 20, 30, 50, 75, 100, 150, 200, 300, 500)
SCENARIOS = [
    Scenario("first-pokemon-game", "pokemon", "learn", ("pokemon",), tuple(range(2, 7)), 2),
    Scenario("packs-with-kids", "kids", "kids", PACK_GAMES, tuple(range(1, 7)), 2, BUDGETS, 30),
    Scenario("most-packs", "most", "most", PACK_GAMES, budgets=BUDGETS, budget=50),
    Scenario("learn-lorcana", "lorcana", "learn", ("lorcana",), tuple(range(2, 7)), 2),
    Scenario("magic-draft-night", "draft", "draft", ("magic-the-gathering",), tuple(range(2, 9)), 4),
    Scenario("learn-a-new-game", "learn", "learn", ("magic-the-gathering", "riftbound", "one-piece"),
             tuple(range(2, 5)), 2),
]
BY_SLUG = {scenario.slug: scenario for scenario in SCENARIOS}
PACKS_EACH = {"draft": 3, "sealed": 6}   # Wizards' own numbers for a booster draft and sealed play


# The offers ----------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Offer:
    """One offer a list may use, as small as it can be: it is kept in the cache."""
    pk: int
    product: int
    slug: str
    name: str
    type: str
    set: int | None
    packs: int | None
    price: Decimal
    seller: tuple          # shopping.seller_key: the shop, or one eBay offer
    marketplace: bool
    own_delivery: Decimal | None   # one item's delivery, as the shop's read gave it, or None
    charge: Decimal | None         # the shop's rules: its charge, free from, and the most that charge covers
    free_over: Decimal | None
    up_to: Decimal | None


def delivery(choice, subtotal):
    """The delivery on one order, or None when we do not know it: shopping.order_delivery's rules, on Offers."""
    first = choice[0][0]
    if first.marketplace:
        return first.own_delivery
    if first.free_over is not None and subtotal >= first.free_over:
        return Decimal("0")
    if first.charge is not None and (first.up_to is None or subtotal <= first.up_to):
        return first.charge
    if all(offer.own_delivery is not None for offer, _count in choice):
        return sum((offer.own_delivery * count for offer, count in choice), Decimal("0"))
    return None


def cost(choice):
    """What [(Offer, how many)] from one seller costs delivered, or None when that is not known."""
    subtotal = sum((offer.price * count for offer, count in choice), Decimal("0"))
    charge = delivery(choice, subtotal)
    return None if charge is None else subtotal + charge


def wanted(scenario, game):
    """The Q for the products a scenario weighs, and the test of a product's name and kind that follows it."""
    if scenario.kind == "learn":
        rules = LEARN[game]
        words = Q()
        for word in ("academy", "deck", "gateway", "player", "beginner", "starter", "proving", "learn together"):
            words |= Q(product__name__icontains=word)

        def fits(name, kind):
            return kind_of(rules, name, kind) is not None
        return words, fits
    if scenario.kind == "draft":
        def fits(name, kind):
            return bool(re.search(r"\b(play|draft)\b", name, re.I)) and not re.search(SMALL_PACK, name, re.I)
        return Q(product__product_type__in=(T.BOOSTER_PACK, T.BOOSTER_BOX)), fits
    types = ((T.BOOSTER_PACK,) if scenario.kind == "kids" else
             (T.BOOSTER_PACK, T.BOOSTER_BOX, T.BUNDLE, T.ELITE_TRAINER_BOX, T.COLLECTION_BOX, T.TIN, T.GIFT_SET))

    def fits(name, kind):
        return not re.search(SMALL_PACK, name, re.I)
    return Q(product__product_type__in=types), fits


def kind_of(rules, name, kind):
    """"box" for a box with everything in it, "deck" for one ready deck, or None."""
    if kind in (T.BOOSTER_BOX, T.BOOSTER_PACK, T.COLLECTOR_BOOSTER_BOX, T.COLLECTOR_BOOSTER_PACK):
        return None
    if rules.box and re.search(rules.box, name, re.I):
        return None if re.search(SEVERAL.replace(r"|x ?\d+", ""), name, re.I) else "box"
    if rules.deck and kind == T.DECK and re.search(rules.deck, name, re.I) and not re.search(NOT_A_DECK, name, re.I):
        return "deck"
    return None


def read_pool(scenario, game):
    """Every offer the scenario may use for the game: one query, and one for the price bands where packs count."""
    products, fits = wanted(scenario, game)
    rows = (Listing.objects.current().order_by()
            .filter(products, offers.verified("product__"), availability=Listing.Availability.IN_STOCK,
                    last_checked__gte=timezone.now() - OLDEST_PRICE,
                    sanity=Listing.Sanity.OK, product__is_active=True, product__language="", product__game__slug=game,
                    product__game__is_active=True)
            .exclude(product__game__slug="pokemon", product__ean__regex=ASIAN_BARCODE)
            .exclude(retailer__source_type=Retailer.Source.AMAZON).exclude(retailer__trust=Retailer.Trust.CAUTION)
            .values_list("pk", "product_id", "product__slug", "product__name", "product__product_type",
                         "product__product_set_id", "product__packs", "product__packs_found", "price", "delivery_cost",
                         "delivery_known", "retailer_id", "retailer__source_type", "retailer__delivery_cost",
                         "retailer__free_delivery_over", "retailer__delivery_cost_up_to"))
    lows = {}
    if scenario.kind != "learn":
        lows = dict(TypeBand.objects.filter(game__slug=game, product_type=T.BOOSTER_PACK).order_by()
                    .values_list("product_set_id", "p10"))
    found = []
    for (pk, product, slug, name, kind, set_id, packs, packs_found, price, own, known, shop, source, charge, free_over,
         up_to) in rows.iterator(chunk_size=1000):
        if not fits(name, kind):
            continue
        count = None
        if scenario.kind != "learn":
            count = verified_packs(name, packs, packs_found) or (1 if kind == T.BOOSTER_PACK else None)
            # A price a pack no real pack has: the count or the page is wrong, and it would head every list.
            if not count or pack_price(price, kind, count, lows.get(set_id) or lows.get(None)) is None:
                continue
            if scenario.kind == "kids" and count != 1:
                continue
        marketplace = source == Retailer.Source.EBAY
        found.append(Offer(pk, product, slug, name, kind, set_id, count, price,
                           ("offer", pk) if marketplace else ("shop", shop), marketplace, own if known else None,
                           None if marketplace else charge, None if marketplace else free_over,
                           None if marketplace else up_to))
    return sellers_in(scenario, found)


def sellers_in(scenario, found):
    """The offers by seller: each product once, its cheapest, and for packs the SHOP_PRODUCTS of the best value."""
    groups = {}
    for offer in sorted(found, key=lambda offer: (offer.price, offer.name)):
        groups.setdefault(offer.seller, {}).setdefault(offer.product, offer)
    if scenario.kind in ("learn", "draft"):
        return [list(group.values()) for group in groups.values()]
    return [sorted(group.values(), key=lambda offer: (offer.price / offer.packs, offer.name))[:SHOP_PRODUCTS]
            for group in groups.values()]


def pool(scenario, game, again=False):
    key = POOL_KEY.format(scenario=scenario.slug, game=game)
    held = None if again else cache.get(key)
    if held is None:
        held = read_pool(scenario, game)
        cache.set(key, held, POOL_SECONDS)
    return held


# Choosing ------------------------------------------------------------------------------------------------------------

def allowed(choice, most=MOST_OF_ONE):
    """Whether one seller can be asked for it: an eBay offer only for one, and never more than ``most`` of anything."""
    return all(count <= (1 if offer.marketplace else most) for offer, count in choice)


def cheapest(choices):
    """The cheapest of the choices with a known cost, or None. Of two at one price, the first by name."""
    priced = [(cost(choice), [offer.name for offer, _count in choice], choice) for choice in choices]
    priced = [row for row in priced if row[0] is not None]
    return min(priced, key=lambda row: (row[0], row[1]))[2] if priced else None


def shared_out(offers_, count):
    """``count`` items from ``offers_``, each a different one first and then round again: [(Offer, how many)]."""
    each, over = divmod(count, len(offers_))
    return [(offer, each + (1 if i < over else 0)) for i, offer in enumerate(offers_) if each or i < over]


def learn(sellers, rules, people):
    """{"box": choice, "decks": choice}: a first game for ``people``, each the cheapest way of its kind, where a seller
    has it: enough boxes with everything in, or a ready deck each, different ones where the shop has them."""
    boxes, decks = [], []
    for group in sellers:
        mine = []
        for offer in group:
            kind = kind_of(rules, offer.name, offer.type)
            if kind == "box":
                choice = [(offer, -(-people // rules.serves))]
                if allowed(choice):
                    boxes.append(choice)
            elif kind == "deck":
                mine.append(offer)
        if mine:
            choice = shared_out(mine[:people], people)
            if allowed(choice):
                decks.append(choice)
    found = {"box": cheapest(boxes), "decks": cheapest(decks)}
    return {way: choice for way, choice in found.items() if choice}


def kids(sellers, children, budget):
    """The same packs for each child, as many each as the budget covers, delivered: from the seller that gives the
    most each, the cheapest of those. As many different packs as that number each still leaves within the budget, while
    none costs much more than the shop's cheapest."""
    best = None
    for group in sellers:
        near = [offer for offer in group if offer.price <= group[0].price * DEARER_PACK]
        for each in range(MOST_EACH, 0, -1):
            if best and each < best[0]:
                break
            found = None
            for different in range(min(each, len(near)), 0, -1):
                choice = [(offer, count * children) for offer, count in shared_out(near[:different], each)]
                total = cost(choice) if allowed(choice, MOST_PACKS_KIDS) else None
                if total is not None and total <= budget:
                    found = (each, total, choice)
                    break
            if found:
                if best is None or (-each, found[1]) < (-best[0], best[1]):
                    best = found
                break
    return best[2] if best else None


def left_over(choice, children, budget):
    """Why a children's list leaves money: "budget" when one more pack each of its cheapest would pass the budget, or
    "most" when we stopped at the most of one pack we list."""
    total = cost(choice)
    if total is None:
        return ""
    more = min(offer.price for offer, _count in choice) * children
    return "budget" if total + more > budget else "most"


def filled(group, limit):
    """The most packs from one seller's offers for ``limit`` before delivery, found by starting from each offer in turn
    and filling up with the best value of the rest: [(Offer, how many)]."""
    best, most = None, (0, Decimal("0"))
    for lead in group:
        left, choice, packs = limit, [], 0
        for offer in [lead, *(other for other in group if other is not lead)]:
            count = min(int(left // offer.price), 1 if offer.marketplace else MOST_OF_ONE)
            if count:
                choice.append((offer, count))
                left -= offer.price * count
                packs += offer.packs * count
        if (packs, left) > most:
            best, most = choice, (packs, left)
    return best


def packs_in(choice):
    return sum(offer.packs * count for offer, count in choice)


def most_packs(sellers, budget):
    """The most packs one seller gives for ``budget``, delivered, and the cheapest of those."""
    best = None
    # The seller whose best value would give the most first: once no other could beat what is found, the rest are left.
    ranked = sorted(sellers, key=lambda group: group[0].price / group[0].packs)
    for group in ranked:
        if best and int(budget * group[0].packs / group[0].price) < best[0]:
            break
        first = group[0]
        for limit in {budget, budget - (first.own_delivery if first.marketplace else first.charge or Decimal("0"))
                      if (first.own_delivery if first.marketplace else first.charge) is not None else budget}:
            choice = filled(group, limit) if limit > 0 else None
            total = cost(choice) if choice else None
            if total is not None and total <= budget:
                packs = packs_in(choice)
                if best is None or (-packs, total) < (-best[0], best[1]):
                    best = (packs, total, choice)
    return best[2] if best else None


def draft(sellers, packs):
    """At least ``packs`` play or draft boosters of one set from one seller: single packs, boxes, or both."""
    choices = []
    for group in sellers:
        sets = {}
        for offer in group:
            if offer.set:
                sets.setdefault(offer.set, []).append(offer)
        for same in sets.values():
            single = next((offer for offer in same if offer.packs == 1), None)
            for box in [None, *(offer for offer in same if offer.packs > 1)]:
                for boxes in range(0 if box is None else 1, 1 if box is None else -(-packs // box.packs) + 1):
                    left = max(packs - (box.packs * boxes if box else 0), 0)
                    if left and single is None:
                        continue
                    choice = ([(box, boxes)] if boxes else []) + ([(single, left)] if left else [])
                    if choice and allowed(choice, MOST_PACKS_DRAFT):
                        choices.append(choice)
    return cheapest(choices)


# The page ------------------------------------------------------------------------------------------------------------

@dataclass
class Asked:
    """What the visitor chose, each kept to what the scenario offers."""
    game: Game
    people: int = 0
    budget: int = 0
    format: str = ""
    way: str = ""


def number(raw, allowed_, usual):
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return usual
    return value if value in allowed_ else usual


def choices_for(scenario, asked, again=False):
    """{way: [(Offer, how many)]}: the lists that answer what was asked, one for each way of doing it."""
    sellers = pool(scenario, asked.game.slug, again)
    if scenario.kind == "learn":
        return learn(sellers, LEARN[asked.game.slug], asked.people)
    if scenario.kind == "kids":
        found = kids(sellers, asked.people, Decimal(asked.budget))
    elif scenario.kind == "most":
        found = most_packs(sellers, Decimal(asked.budget))
    else:
        found = draft(sellers, asked.people * PACKS_EACH[asked.format])
    return {"": found} if found else {}


@dataclass
class ShoppingList:
    """The list the page shows: one order, from the rows as they are now."""
    order: shopping.Order
    packs: int = 0
    way: str = ""
    boxes: int = 0                              # how many boxes the box way takes
    ways: list = field(default_factory=list)    # [(way, total)] when there is more than one way to do it
    split: object = None                        # the Watchlist's plan for the same products, when it is cheaper
    left_over: str = ""                         # why a children's list stops short of the budget
    basket: str = ""                            # the address that fills the shop's basket, where it can

    @property
    def listings(self):
        return self.order.listings

    @property
    def oldest(self):
        return min(listing.last_checked for listing in self.listings)

    @property
    def newest(self):
        return max(listing.last_checked for listing in self.listings)

    @property
    def many(self):
        return any(listing.qty > 1 for listing in self.listings)

    @property
    def only(self):
        """The one product on it, or None."""
        return self.listings[0].product if len(self.listings) == 1 else None

    @property
    def to_save(self):
        """The Watchlist's form value, or "" when it holds more of one thing than the watchlist can."""
        if any(listing.qty > shopping.MAX_QUANTITY for listing in self.listings):
            return ""
        return ",".join(f"{listing.product.slug}~{listing.qty}" for listing in self.listings)


def rows_now(choice):
    """The chosen offers as they are now, or None when one can no longer be bought: one query, with each product's
    page parts, and one for the products."""
    counts = {offer.pk: count for offer, count in choice}
    found = {listing.pk: listing for listing in Listing.objects.current().select_related("retailer").filter(
        pk__in=counts, availability=Listing.Availability.IN_STOCK, sanity=Listing.Sanity.OK, product__is_active=True)}
    if len(found) < len(counts):
        return None
    products = {product.pk: product for product in Product.objects.for_lists().filter(
        pk__in=[listing.product_id for listing in found.values()])}
    rows = []
    for offer, count in choice:
        listing = found[offer.pk]
        if listing.product_id not in products:
            return None
        listing.product = products[listing.product_id]
        listing.qty = count
        rows.append(listing)
    return rows


def build(scenario, asked):
    """The ShoppingList for what was asked, or None when no one seller has it all. When a chosen offer has gone since
    the pool was read, the pool is read again once."""
    for again in (False, True):
        ways = choices_for(scenario, asked, again)
        if not ways:
            return None
        way = asked.way if asked.way in ways else min(ways, key=lambda name: cost(ways[name]))
        rows = rows_now(ways[way])
        if rows:
            break
    else:
        return None
    order = shopping.Order(rows, shopping.order_delivery(rows))
    packs = {offer.pk: offer.packs or 0 for offer, _count in ways[way]}
    result = ShoppingList(order, sum(packs[row.pk] * row.qty for row in rows), way)
    result.boxes = sum(count for _offer, count in ways.get("box", ()))
    if len(ways) > 1:
        result.ways = [(name, order.total if name == way else cost(ways[name])) for name in ("box", "decks")]
    if order.total is not None and len(rows) > 1 and result.to_save:
        split = shopping.plan([row.product.slug for row in rows], {row.product.slug: row.qty for row in rows})
        if not split.unknown and not split.missing and split.shops > 1 and split.total <= order.total - SPLIT_SAVING:
            result.split = split
    if scenario.kind == "kids":
        result.left_over = left_over(ways[way], asked.people, Decimal(asked.budget))
    if basket_url(rows):
        result.basket = reverse("web:plan_basket") + "?b=plan_basket&l=" + ".".join(f"{row.pk}~{row.qty}" for row in rows)
    return result


def basket_url(rows):
    """The address that opens the shop's basket with ``rows`` in it, or "" when it cannot: one Shopify shop, and the
    shop's own number known for each. Shopify's documented /cart/ link; storefront=true opens the basket, where the
    visitor sees it all, rather than the checkout."""
    hosts = {urlsplit(clicks.plain_url(row.url) or "").hostname for row in rows}
    items = [(row.basket_variant, row.qty) for row in rows]
    if len({row.retailer_id for row in rows}) != 1 or len(hosts) != 1 or None in hosts or not all(v for v, _n in items):
        return ""
    return f"https://{hosts.pop()}/cart/" + ",".join(f"{variant}:{count}" for variant, count in items) + "?storefront=true"


def cards(but=None):
    """The scenarios as the picture cards show them (includes/plan_card.html), without ``but``. No query."""
    return [{"scenario": scenario, "title": f"plan.{scenario.key}.card", "line": f"plan.{scenario.key}.line"}
            for scenario in SCENARIOS if scenario is not but]


@require_safe
def plans(request):
    from .views import ld_json, site_json

    store = copy.for_request(request)
    return render(request, "web/plans.html", {
        "cards": cards(),
        "meta_title": copy.get("meta.plan.title", store=store),
        "meta_description": copy.get("meta.plan.description", store=store),
        "canonical_url": request.build_absolute_uri(reverse("web:plan")),
        "structured_json": ld_json(site_json(request)),
    })


@require_safe
def plan_for(request, slug):
    scenario = BY_SLUG.get(slug)
    if scenario is None:
        raise Http404("No such plan.")
    games = {game.slug: game for game in Game.objects.filter(slug__in=scenario.games, is_active=True)}
    games = [games[name] for name in scenario.games if name in games]
    if not games:
        raise Http404("The plan's game is not on the site.")
    get = request.GET.get
    asked = Asked(
        game=next((game for game in games if game.slug == get("game")), games[0]),
        people=number(get("people"), scenario.people, scenario.usual),
        budget=number(get("budget"), scenario.budgets, scenario.budget),
        format=(get("format") if get("format") in PACKS_EACH else "draft") if scenario.kind == "draft" else "",
        way=get("way") or "",
    )
    store = copy.for_request(request)
    key = f"plan.{scenario.key}"
    found = build(scenario, asked)
    each = PACKS_EACH.get(asked.format, 0)
    # What a first game needs differs by game where the scenario has several.
    need = f"{key}.need.{asked.game.slug.split('-')[0]}" if scenario.key == "learn" else f"{key}.need"
    return render(request, "web/plan.html", {
        "scenario": scenario, "asked": asked, "games": games, "found": found,
        "title_key": f"{key}.title", "intro_key": f"{key}.intro", "need_key": need, "extras_key": f"{key}.extras",
        "ways_label": {"box": "plan.way.box", "decks": "plan.way.decks"},
        "needed": asked.people * each,
        "packs_each": found.packs // asked.people if found and scenario.kind == "kids" else each,
        "pack_cost": found.order.total / found.packs if found and found.packs and found.order.total else None,
        "left_over": found.left_over if found else "",
        "most_of_one": MOST_PACKS_KIDS,
        "same_deck": bool(found and scenario.kind == "learn" and found.way == "decks" and found.many),
        "amazon": bool(settings.RIPRAPTOR_AMAZON_PARTNER_TAG),
        "cards": cards(but=scenario),
        "meta_title": copy.get(f"{key}.meta", store=store),
        "meta_description": copy.get(f"{key}.intro", store=store),
        "canonical_url": request.build_absolute_uri(scenario.get_absolute_url()),
        # The page as it opens is the one to find in a search; every choice made on it is the same page.
        "noindex": bool(request.GET),
    })


@require_safe
def plan_basket(request):
    """Open the shop's basket with the list in it (basket_url). Counted and tracked as go() does; a visit that is not
    a person's from our pages goes on to the shop's plain address, and one whose offers have gone back to the plans."""
    from .views import save_click

    counts = {}
    for part in request.GET.get("l", "").split(".")[:SHOP_PRODUCTS]:
        pk, _, count = part.partition("~")
        if pk.isdigit() and count.isdigit() and len(pk) < 12 and 1 <= int(count[:4]) <= MOST_PACKS_DRAFT:
            counts[int(pk)] = int(count[:4])
    rows = list(Listing.objects.live().select_related("retailer", "product")
                .filter(pk__in=counts, product__is_active=True).order_by("pk"))
    for row in rows:
        row.qty = counts[row.pk]
    target = basket_url(rows) if rows and len(rows) == len(counts) else ""
    if not target:
        response = HttpResponseRedirect(reverse("web:plan"))
    else:
        reason = clicks.suspect_reason(request)
        saved = save_click(request, reason, rows[0].product, rows[0].retailer, rows[0])
        if not reason:
            target = rows[0].retailer.outbound_url(target, click=saved.pk if saved is not None else "")
        response = HttpResponseRedirect(target)
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = "private, no-store"
    return response
