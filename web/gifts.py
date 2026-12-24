"""
Christmas gifts: the twelve lists behind the tiles on a home page and each game's page while the Christmas theme is
on (includes/season/christmas_gifts.html). The owner's brief, 3 Dec 2026: three tabs, By budget, Who's it for? and
Gift ideas, four tiles in each, every tile opening "matching in-stock product results via the site's existing
browse and filter flow".

A tile opens the list page (web.views.search) with ?gift=<its key>, in stock, the best value first (SORT), and the
game when the shopper is on a game's page. What a list holds is written here once, as data: the list page narrows
by it (Gift.narrow) and the count of which lists have something in stock reads the same rule (Gift.holds, kept in
the cache by web/seasons.py), so a tile and its list cannot disagree. The address works on any day of the year, so
a link someone kept still opens its list in January.

The catalogue has eleven product types and no tags. Where a type is what the brief asks for, the list is that type.
Where none is, the list is a grouping chosen here, from the names products really have on the site (read from its
own search pages, 3 Dec 2026), and README.md says which:

* the budgets are price ranges, each holding its low end. £50 to £100 holds £100.00 too, as the brief asks; the
  list pages' own £50 to £100 band (web.views.PRICE_BANDS) stops a penny short, so the tiles do not use it.
* New to cards: no type means "for a beginner". Decks and sets whose name says so: starter, start deck, trial
  deck, beginner, Battle Academy, trainer kit, intro pack, Pokémon's battle decks and Lorcana's Gateway. Never a
  display or case of them. Over every game it leaves out the games in NICHE, whose anime decks a parent took for the
  usual cards (a test of the site, 24 Dec 2026); on such a game's own page they are its list.
* Loves opening packs: booster packs, collector booster packs and bundles. Three types.
* Plays with friends: decks. One type: every deck is ready to play.
* Already collects: collection boxes and collector booster boxes. Two types.
* Stocking fillers: booster packs and collector booster packs under £10, the stocking filler budget.
* Ready to wrap: gift sets, Elite Trainer Boxes and tins, the three kinds sold as one boxed present. No type is
  called a boxed set.
* For two players: no type says how many play. Products whose name says two players (two player, 2 player), the
  known two-deck products (Battle Academy, trainer kit, duel deck, showdown deck, clash pack, Magic's starter
  kits) and decks named one against another ("Zed vs Shen").
* For the big day: nothing is filed as premium, and a name with "premium" in it is as often a £7 booster. Booster
  boxes, collector booster boxes, Elite Trainer Boxes, collection boxes and gift sets at £100 and over.
"""

from dataclasses import dataclass
from decimal import Decimal
from functools import reduce
from operator import or_

from django.db.models import Q

PARAM = "gift"   # the list page's parameter: ?gift=under-10
SORT = "fair"    # a tile's list, best value first (catalogue/ordering.py)

BUDGET, WHO, IDEAS = "budget", "who", "ideas"
TABS = (BUDGET, WHO, IDEAS)   # in the order shown; each one's name is home.gifts.tab.<tab> in content/registry.py

PACKS = ("booster_pack", "collector_booster_pack")
TWO_PLAYERS = ("two player", "two-player", "2 player", "2-player", "battle academy", "trainer kit", "duel deck",
               "showdown deck", "clash pack")


# Games for someone who already follows the anime: never put to a parent who has named no game.
NICHE = ("weiss-schwarz", "cardfight-vanguard", "union-arena")


@dataclass(frozen=True)
class Group:
    """Products of ``types`` (any when empty) in ``game`` (its slug; any when empty) whose name holds one of
    ``words`` (any name when empty). Words are lower case and plain letters, so the database's own match
    (icontains) and Python's agree."""

    types: tuple = ()
    words: tuple = ()
    game: str = ""

    def holds(self, kind, name, game):
        """Whether a product of type ``kind`` named ``name`` (lower case) in the game with slug ``game`` is one."""
        return ((not self.types or kind in self.types) and (not self.game or game == self.game)
                and (not self.words or any(word in name for word in self.words)))

    def q(self):
        found = Q()
        if self.types:
            found &= Q(product_type__in=self.types)
        if self.game:
            found &= Q(game__slug=self.game)
        if self.words:
            found &= reduce(or_, (Q(name__icontains=word) for word in self.words))
        return found


# A tile's picture is drawn at most 38px wide (tokens.css --gift-art): these copies cover 1x and up to 3x screens
# (make_sized_pictures writes them; the owner's PageSpeed brief, 21 Dec 2026, of the 256px pictures).
SIZED_WIDTHS = (64, 128)


def sized_art(art, width):
    """The static path of picture ``art`` (a file in web/static/img/gifts/) ``width`` pixels wide."""
    return f"img/gifts/sized/{art.rsplit('.', 1)[0]}-{width}.png"


@dataclass(frozen=True)
class Gift:
    """One tile and its list: products priced from ``low`` (held) to ``high`` (held only with ``high_in``) that are
    in one of ``groups`` (any product when there are none)."""

    key: str            # the word in the address, and in its wording's keys (word)
    tab: str
    art: str            # its picture, a file in web/static/img/gifts/
    low: Decimal = None
    high: Decimal = None
    high_in: bool = False
    groups: tuple = ()
    without: tuple = ()     # words that keep a product out, lower case and plain letters
    niche: bool = True      # whether the list over every game holds the games in NICHE

    @property
    def word(self):
        """Its part of a wording key: home.gifts.<word>.title, .note and .holds in content/registry.py."""
        return self.key.replace("-", "_")

    @property
    def types(self):
        """The product types its list can hold, or () when it is not kept to any."""
        if not self.groups or any(not group.types for group in self.groups):
            return ()
        return tuple(dict.fromkeys(kind for group in self.groups for kind in group.types))

    @property
    def by_name(self):
        """Whether what it holds turns on a product's name, not only its type and price."""
        return any(group.words for group in self.groups)

    def priced(self, price):
        if price is None:
            return False
        price = Decimal(str(price))
        if self.low is not None and price < self.low:
            return False
        if self.high is not None and (price > self.high if self.high_in else price >= self.high):
            return False
        return True

    def holds(self, price, kind, name, game, every=True):
        """Whether a product at ``price`` of type ``kind`` named ``name`` in the game with slug ``game`` is in the
        list over ``every`` game, else in its own game's: the same rule as narrow, in Python."""
        name = (name or "").lower()
        if any(word in name for word in self.without) or (every and not self.niche and game in NICHE):
            return False
        return self.priced(price) and (not self.groups or any(group.holds(kind, name, game) for group in self.groups))

    def narrow(self, products, every=True):
        """``products`` (carrying for_lists' lowest_price) kept to the list; ``every`` when no game was chosen."""
        if every and not self.niche:
            products = products.exclude(game__slug__in=NICHE)
        for word in self.without:
            products = products.exclude(name__icontains=word)
        if self.low is not None:
            products = products.filter(lowest_price__gte=self.low)
        if self.high is not None:
            products = products.filter(**{"lowest_price__lte" if self.high_in else "lowest_price__lt": self.high})
        if self.groups:
            products = products.filter(reduce(or_, (group.q() for group in self.groups)))
        return products


GIFTS = (
    # By budget. Each holds its low end; the last holds its high end too.
    Gift("under-10", BUDGET, "budget-under-10.png", high=Decimal(10)),
    Gift("10-to-25", BUDGET, "budget-10-to-25.png", low=Decimal(10), high=Decimal(25)),
    Gift("25-to-50", BUDGET, "budget-25-to-50.png", low=Decimal(25), high=Decimal(50)),
    Gift("50-to-100", BUDGET, "budget-50-to-100.png", low=Decimal(50), high=Decimal(100), high_in=True),
    # Who's it for?
    Gift("new-to-cards", WHO, "recipient-new-to-cards.png", groups=(
        Group(types=("deck", "collection_box", "gift_set", "bundle", "other"),
              words=("starter", "start deck", "trial deck", "beginner", "battle academy", "trainer kit", "intro pack")),
        Group(types=("deck",), words=("battle deck",), game="pokemon"),
        Group(words=("gateway",), game="lorcana"),
    ), without=("display", "case of"), niche=False),
    Gift("opening-packs", WHO, "recipient-loves-opening-packs.png", groups=(Group(types=PACKS + ("bundle",)),)),
    Gift("plays-with-friends", WHO, "recipient-plays-with-friends.png", groups=(Group(types=("deck",)),)),
    Gift("already-collects", WHO, "recipient-already-collects.png",
         groups=(Group(types=("collection_box", "collector_booster_box")),)),
    # Gift ideas.
    Gift("stocking-fillers", IDEAS, "idea-stocking-fillers.png", high=Decimal(10), groups=(Group(types=PACKS),)),
    Gift("ready-to-wrap", IDEAS, "idea-ready-to-wrap.png",
         groups=(Group(types=("gift_set", "elite_trainer_box", "tin")),)),
    Gift("two-players", IDEAS, "idea-two-players.png", groups=(
        Group(words=TWO_PLAYERS),
        Group(words=("starter kit",), game="magic-the-gathering"),
        Group(types=("deck",), words=(" vs ", " vs. ")),
    )),
    Gift("big-day", IDEAS, "idea-big-day.png", low=Decimal(100), groups=(
        Group(types=("booster_box", "collector_booster_box", "elite_trainer_box", "collection_box", "gift_set")),
    )),
)
BY_KEY = {gift.key: gift for gift in GIFTS}
ALL_GAMES = "all"   # stocked's key for the lists over every game, the home page's


def get(key):
    """The gift list an address names, or None."""
    return BY_KEY.get(key or "")


def url(gift, game=None):
    """The address a tile opens: the list page with the gift's key, in stock, best value first, and ``game``'s slug
    on a game's page. The page cache keeps a list under this address (web.pagecache.gift_paths)."""
    from urllib.parse import urlencode

    from django.urls import reverse

    query = ({"game": game.slug} if game is not None else {}) | {PARAM: gift.key, "in_stock": "on", "sort": SORT}
    return f"{reverse('web:search')}?{urlencode(query)}"


def is_list(request):
    """Whether this request is for a gift list and nothing personal: a gift named, no words searched, nothing Rip
    heard or was asked. Such a page is the same for everyone and is served from the page cache like a game's page."""
    return (request.method == "GET" and get(request.GET.get(PARAM)) is not None
            and not any(request.GET.get(name, "").strip() for name in ("q", "said", "asked")))


def stocked():
    """{game's pk: [the keys of the GIFTS with at least one of its products in stock]}, and under ALL_GAMES the same
    over every game: one query, a game, a price, a type and a name for each product in stock."""
    from catalogue.models import Product

    found = {ALL_GAMES: set()}
    rows = (Product.objects.for_lists().in_stock().order_by()
            .values_list("game_id", "game__slug", "lowest_price", "product_type", "name"))
    for game_id, slug, price, kind, name in rows:
        for gift in GIFTS:
            if gift.holds(price, kind, name, slug, every=False):
                found.setdefault(game_id, set()).add(gift.key)
            if gift.holds(price, kind, name, slug):
                found[ALL_GAMES].add(gift.key)
    return {key: [gift.key for gift in GIFTS if gift.key in keys] for key, keys in found.items()}


def tabs(have=None):
    """[(tab, [its gifts])] in the order shown, only the gifts whose key is in ``have`` (every one when None), and no
    tab left with none."""
    rows = [(tab, [gift for gift in GIFTS if gift.tab == tab and (have is None or gift.key in have)]) for tab in TABS]
    return [(tab, gifts) for tab, gifts in rows if gifts]
