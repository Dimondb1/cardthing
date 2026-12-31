import json
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
from urllib.parse import parse_qsl, urlencode, urlsplit

from django import forms
from django.conf import settings
from django.templatetags.static import static
from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import (Case, Count, Exists, F, IntegerField, Max, OuterRef, Prefetch, Q, Subquery, Value, When,
                              Window)
from django.db.models.functions import Coalesce, RowNumber
from django.http import (Http404, HttpResponse, HttpResponseForbidden, HttpResponsePermanentRedirect, HttpResponseRedirect,
                         JsonResponse)
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_POST, require_http_methods, require_safe

from catalogue import (alerts, clicks, codes, fair_price, images, insights, languages, mail, offers, picks, popularity,
                       pricing, referrals, sports, traffic)
from catalogue.by_id import by_id
from catalogue.contents import cards_total, delivered_card_price, price_a_card
from catalogue.ordering import (CARDS_KNOWN, LANGUAGES, SORTS, apply_languages, best_match_lead, order_products,
                                order_products_default)
from catalogue.models import (
    CrawlerSettings, DailyPageView, DropSpotlight, FeaturedSettings, Game, Listing, OutboundClick, Product, ProductAlias, ProductSet, Referral, ReferralSettings, Referrer, RemovedProduct,
    Retailer, StockAlert, amazon_shown_cutoff,
)
from catalogue.models import fresh as fresh_listing
from catalogue.search import (apply_search, closest, in_order, nearest, read_query, suggest_sets, suggestions, terms_for,
                              understand)
from catalogue.sports import FORMATS, SPORT_KINDS
from catalogue.types import DEFAULT as DEFAULT_TYPES, GAME_TYPES, plural_words, type_choices, type_label
from content import category_text
from content import service as copy
from inbox import corrections, service as inbox
from inbox.models import Conversation

from guides import state as guide_doors
from guides.access import not_for_editors
from ripraptor import csp

from . import answers, askrip, compact, feed, gifts, hubs, listcache, look, pagecache, partners, push_views, refresh, rip_help, rip_list, rips_picks, share, shopping
from . import product_words, versions
from . import find as find_steps
from .pagecache import MONEY_SECONDS, cached_page
from .charts import price_chart
from .templatetags.ripraptor import gbp, short_date



def text(request, key, **values):
    """Site wording for use in a view, sharing the request's single lookup."""
    return copy.get(key, store=copy.for_request(request), **values)


PRICE_BANDS = [
    ("", "Price"),
    ("0-10", "Under £10"),
    ("10-25", "£10 to £25"),
    ("25-50", "£25 to £50"),
    ("50-100", "£50 to £100"),
    ("100-", "£100 and up"),
]


def bare(products):
    """The same products with nothing worked out for them, for a count or a yes or no. A list's own count or
    exists() carries every figure the list shows and the order it is in (the shops' prices grouped by product, the
    pack band's lookups), all worked out for every product before one row is counted."""
    return Product.objects.filter(pk__in=by_id(products.order_by().values("pk")))


def any_of(products):
    return bare(products).exists()


class Kinds:
    """What kinds a list holds (kinds_in): {type: how many products}, {type: the product to picture it}, and the total."""

    def __init__(self, counts, pictures):
        self.counts, self.pictures = counts, pictures
        self.total = sum(counts.values())

    def count(self, kind=""):
        """How many products the list holds of ``kind``, or in all."""
        return self.counts.get(kind, 0) if kind else self.total


def kinds_in(products):
    """How many products of each kind ``products`` holds, and the newest of each with a picture, for the type tiles
    over a list (the owner, 20 Dec 2026: "Could types somehow show the count of product types inside these bubbles";
    and their pictures from the list itself, not a Star Trek box over a Pokémon search). One query, a window over the
    list's products with nothing worked out for them (bare): about what the list's own count costs, which it then
    stands in for (views._browse)."""
    pictured = Case(When(Q(image__gt="") | Q(image_url__gt=""), then=Value(0)), default=Value(1),
                    output_field=IntegerField())
    rows = (bare(products).order_by()
            .annotate(kind_total=Window(Count("pk"), partition_by=[F("product_type")]),
                      kind_place=Window(RowNumber(), partition_by=[F("product_type")],
                                        order_by=[pictured.asc(), F("release_date").desc(nulls_last=True),
                                                  F("pk").desc()]))
            .filter(kind_place=1).select_related("game", "product_set"))
    counts, pictures = {}, {}
    for row in rows:
        counts[row.product_type] = row.kind_total
        if row.image or row.image_url:
            pictures[row.product_type] = row
    return Kinds(counts, pictures)


def kinds_held(request, game, products, whole=False):
    """kinds_in, worked out once for all of a game's pages that one run of the jobs builds (pagecache.warm's
    ``shared``): the tiles over each of a game's pages of one kind count the same whole game (``whole``, with nothing
    chosen in the address). A visitor's page works out its own."""
    shared = getattr(request, "page_shared", None)
    if shared is None or not whole or game is None or request.GET:
        return kinds_in(products)
    key = ("kinds", game.pk)
    if key not in shared:
        shared[key] = kinds_in(products)
    return shared[key]


# Words asking for eBay or Amazon to be left out: "not on eBay", "excluding eBay", "without Amazon", "non-eBay".
MARKETPLACE_LEFT_OUT = re.compile(
    r"\b(?:not|no|without|excluding|exclude|except|minus|ignore|ignoring|apart\s+from|other\s+than|but\s+not|non[\s-]?)"
    r"\s*(?:on\s+|from\s+|at\s+)?(?:ebay|amazon)\b|\b(?:ebay|amazon)\s+(?:excluded|left\s+out|out)\b", re.I)


def page_of(products, page):
    """The products of one page of an ordered list, with their offers, in two queries: the page's products are picked
    by their order alone (ids, which reads only what the order needs), and only those few are then read in full, and put
    in that order here. Asked whole, the database worked out every figure of every product in the list, its pack band's
    two lookups too, before keeping 24: a sort took 5 to 11 seconds on the live site (a test of it, 15 Dec 2026) and two
    to four times as long as this on a copy of the catalogue. The two were one query until 30 Dec 2026, which spelled
    the order out twice and grouped by it (catalogue/by_id.py)."""
    start = max(page.start_index() - 1, 0)
    chosen = list(by_id(products.values_list("pk", flat=True))[start:start + page.paginator.per_page])
    if not chosen:
        return []
    place = {pk: index for index, pk in enumerate(chosen)}
    found = by_id(products.order_by().filter(pk__in=chosen)).prefetch_related(offers.buyable_prefetch())
    return sorted(found, key=lambda product: place[product.pk])


# Every order a list can be in, by name, for the folded Sort and filter button: the menu's, a search's Best match,
# and the Pre-orders tab's own (the next out first), which no menu offers.
SORT_NAMES = {**dict(SORTS), "best": "Best match", "soonest": "Soonest first"}


class FilterForm(forms.Form):
    """Search and filters. Labels here are short functional labels."""

    # "Best match" only means something when there is a search query.
    SEARCH_SORTS = [("best", "Best match")] + SORTS
    BROWSE_SORTS = SORTS

    q = forms.CharField(required=False, max_length=100)
    game = forms.ModelChoiceField(
        label="Game",
        queryset=Game.objects.filter(is_active=True),
        to_field_name="slug",
        required=False,
        empty_label="Game",
    )
    # Several games at once, their slugs comma separated, as Rip reads "ETBs under £50 for Pokémon and Digimon" (the
    # owner, 20 Dec 2026: "filters should be able to match that"). Never shown as a choice: the game menu above picks one,
    # and one picked there is the list's game. Each form on the page carries it.
    games = forms.CharField(required=False, max_length=200)
    type = forms.ChoiceField(
        label="Product type",
        choices=[("", "Type")] + Product.Type.choices,
        required=False,
    )
    sort = forms.ChoiceField(label="Sort by", choices=SEARCH_SORTS, required=False)
    in_stock = forms.BooleanField(label="In stock", required=False)
    # The products you open, the cheapest a card first, each with its Price check (the owner, 9 Nov 2026: "a search
    # filter 'best for ripping' cheapest per card ... colour code based on price rating ... a slider in that row").
    rip = forms.BooleanField(label="Best for ripping", required=False)
    # Only the products the Price check calls Good price or Lowest yet, the green chips on the cards, from each one's own
    # price history (the owner, 15 Nov 2026: "Can we have a great value slider ... along with the other two").
    # Named great: the form's own value() reads its fields.
    great = forms.BooleanField(label="Great value", required=False)
    compared = forms.BooleanField(label="2+ shops", required=False)
    price = forms.ChoiceField(label="Price", choices=PRICE_BANDS, required=False)
    lang = forms.ChoiceField(label="Language", choices=[("", "Language")] + LANGUAGES, required=False)
    # Sports cards by sport (catalogue/sports.py; the owner, 30 Nov 2026: "Sport cards need to filter by sport").
    sport = forms.ChoiceField(label="Sport", choices=[("", "Sport")] + SPORT_KINDS, required=False)
    maker = forms.CharField(label="Maker", max_length=30, required=False)
    sold = forms.ChoiceField(label="Sold as", choices=[("", "Sold as")] + [(code, label) for code, label, _p in FORMATS],
                             required=False)
    # A Christmas gift list (web/gifts.py): the tiles' own filter, never shown as a choice on the page.
    gift = forms.ChoiceField(label="Gift list", choices=[("", "Gift list")] + [(item.key, item.key) for item in gifts.GIFTS],
                             required=False)

    def __init__(self, *args, fixed_game=None, has_query=False, type_options=None, default_sort=None, **kwargs):
        super().__init__(*args, **kwargs)
        if fixed_game is not None:
            del self.fields["game"]
            del self.fields["games"]
        if type_options is not None:
            self.fields["type"].choices = [("", "Type")] + list(type_options)
        if not has_query:
            self.fields["sort"].choices = self.BROWSE_SORTS
        self.default_sort = default_sort or ("best" if has_query else "newest")
        if default_sort:
            # A list with its own order (Cheapest per card) shows it chosen in the sort menu, whether or not the
            # address names a sort.
            self.fields["sort"].initial = default_sort
            if self.is_bound and not self.data.get("sort"):
                self.data = self.data.copy()
                self.data["sort"] = default_sort

    def value(self, name, default=None):
        # cleaned_data holds every valid field even when another field is not.
        if not self.is_bound or not hasattr(self, "cleaned_data"):
            return default
        return self.cleaned_data.get(name) or default


FILTER_MAKERS = 12   # makers offered on the Sports list, the most products first
# ?type=all: every type, chosen on a search whose words name one, so the type is not read from the words again.
ANY_TYPE = "all"


def sports_filter(request, game, chosen=None, base=""):
    """The Sports list's own filters, or None for any other game: {"sports": [...], "makers": [...], "formats":
    [...]}, each [{code, label, url, active}] (a sport's with its icon). Sports are a card shop's own, in its order
    (the owner, 30 Nov 2026: "Sport cards need to filter by sport ... Could we have icons next to the sports names
    and these were easy to miss"), with All sports first; then who made it and what it is sold as, as that shop's
    Manufacturer and Product type filters are. Each row offers only what the rows before it leave: the makers of the
    chosen sport, the formats of the chosen sport and maker. A tap chooses one; a tap on the chosen one clears it.
    ``chosen``: {"sport", "maker", "sold"} in force. With ``base`` (the game's own page) each sport is a link to its
    list. One query, only for the Sports game."""
    from collections import Counter

    from catalogue.sports import FORMAT_LABELS, FORMATS, GAME

    if game is None or game.slug != GAME:
        return None
    chosen = {name: value for name, value in (chosen or {}).items() if value}
    rows = list(Product.objects.active().filter(game=game).order_by().values_list("sport", "maker", "sports_format"))
    sports_there = {sport for sport, _maker, _sold in rows if sport}
    if len(sports_there) < 2:
        return None

    def link(name, value):
        if base:
            return f"{base}&{name}={value}" if value else base
        params = request.GET.copy()
        for gone in ("page", "pane", "tab", name):
            params.pop(gone, None)
        # A new sport leaves the maker and format behind: they belong to the sport they were chosen in.
        if name == "sport":
            params.pop("maker", None)
            params.pop("sold", None)
        if value and chosen.get(name) != value:
            params[name] = value
        return "?" + params.urlencode() if params else request.path

    sport = chosen.get("sport", "")
    sports_row = [{"code": "", "label": text(request, "browse.sport.all"), "icon": "game-all", "url": link("sport", ""),
                   "active": not sport}]
    sports_row += [{"code": code, "label": label, "icon": f"sport-{code}", "url": link("sport", code),
                    "active": code == sport} for code, label in SPORT_KINDS if code in sports_there]
    if base:
        return {"sports": sports_row, "makers": [], "formats": []}
    in_sport = [(maker, sold) for this, maker, sold in rows if not sport or this == sport]
    makers = Counter(maker for maker, _sold in in_sport if maker)
    maker = chosen.get("maker", "")
    makers_row = [{"code": name, "label": name, "url": link("maker", name), "active": name == maker}
                  for name, _n in sorted(makers.items(), key=lambda item: (-item[1], item[0]))[:FILTER_MAKERS]]
    if maker and maker not in makers:
        makers_row.append({"code": maker, "label": maker, "url": link("maker", maker), "active": True})
    formats = {sold for this_maker, sold in in_sport if sold and (not maker or this_maker == maker)}
    sold = chosen.get("sold", "")
    formats_row = [{"code": code, "label": label, "url": link("sold", code), "active": code == sold}
                   for code, label, _pattern in FORMATS if code in formats or code == sold]
    return {"sports": sports_row, "makers": makers_row if len(makers_row) > 1 or maker else [],
            "formats": formats_row if len(formats_row) > 1 or sold else [], "format_labels": FORMAT_LABELS}


def language_chips(request, products, chosen):
    """[{code, label, url, active}] for the languages ``products`` hold, in the filter's order, when there is more
    than one: a tap narrows the list to that language, a tap on the chosen one clears it."""
    from catalogue.languages import filter_code

    present = {filter_code(code) for code in products.order_by().values_list("language", flat=True).distinct()}
    if len(present) < 2:
        return []

    def link(code):
        params = request.GET.copy()
        params.pop("page", None)
        if code == chosen:
            params.pop("lang", None)
        else:
            params["lang"] = code
        return "?" + params.urlencode()

    return [{"code": code, "label": label, "url": link(code), "active": code == chosen}
            for code, label in LANGUAGES if code in present]


GAMES_MOST = 6   # games one list takes at once (?games=)


def chosen_games(text):
    """The active games a list's ?games= names (several at once, their slugs comma separated), in the order named, at
    most GAMES_MOST: [] for none. One query, only when it names any."""
    slugs = [slug for slug in dict.fromkeys(part.strip() for part in (text or "").split(",")) if slug][:GAMES_MOST]
    if not slugs:
        return []
    found = {game.slug: game for game in Game.objects.filter(is_active=True, slug__in=slugs)}
    return [found[slug] for slug in slugs if slug in found]


def named_games(games):
    """Games' short names in a phrase: "Pokémon and Digimon", "Pokémon, Digimon and One Piece"."""
    names = [game.display_short for game in games]
    return " and ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else "".join(names)


def game_choice(request, products):
    """[{label, count, url}] for a list Rip opened without a game when it holds more than one game, the most products
    first: a tap narrows the list to that game, keeping the rest of the request. The owner, 15 Nov 2026: "Korean
    booster boxes" could be any game, so "serve me a choice like pick a game, show all booster boxes". The list
    below stays whole, so nobody waits on a question. Two queries."""
    rows = list(Product.objects.filter(pk__in=products.values("pk")).order_by().values("game")
                .annotate(n=Count("pk")).order_by("-n", "game"))
    if len(rows) < 2:
        return []
    games = Game.objects.in_bulk([row["game"] for row in rows])

    def link(slug):
        params = request.GET.copy()
        for gone in ("page", "pane", "tab"):
            params.pop(gone, None)
        params["game"] = slug
        return "?" + params.urlencode()

    return [{"label": games[row["game"]].display_short, "count": row["n"], "url": link(games[row["game"]].slug)}
            for row in rows if row["game"] in games]


def types_for(game, queryset):
    """The type filter's choices: this game's words, only for types the list holds."""
    present = set(bare(queryset).order_by().values_list("product_type", flat=True).distinct())
    return type_choices(game.slug if game else None, present=present)


def set_types(request, product_set, chosen=""):
    """The row of types on a set page (the owner, 9 Nov 2026: "game (pokemon) - sets (delta reign) - the type"):
    each type the set holds in the language in view, in the game's order, as a link with how many are in stock,
    like the row of sets on a game page. The chosen one is marked and a tap on it shows the whole set again. Keeps
    the language, sort, price and 2+ shops; opens on the first stock tab with products. None for a set of one type.
    One query."""
    in_view = apply_languages(Product.objects.active().filter(product_set=product_set), [request.GET.get("lang", "")])
    stocked = fresh_listing("listings__") & Q(listings__is_active=True, listings__retailer__is_active=True,
                                      listings__availability=Listing.Availability.IN_STOCK,
                                      listings__sanity__in=Listing.COUNTED)
    counts = dict(in_view.order_by().values_list("product_type").annotate(n=Count("pk", filter=stocked, distinct=True)))
    present = [code for code, _label in type_choices(product_set.game.slug, present=set(counts))]
    if len(present) < 2:
        return []
    from web import type_pages

    def link(code):
        # The set's page of that kind (type_pages.set_kind_url), or of the whole set for the one in view: never
        # "?type=" (the owner, 12 Dec 2026).
        params = request.GET.copy()
        for name in ("page", "pane", "tab", "type"):
            params.pop(name, None)
        url = (type_pages.set_kind_url(product_set, code) if code != chosen else "") or product_set.get_absolute_url()
        return url + ("?" + params.urlencode() if params else "")

    return [{"code": code, "label": type_heading(code), "url": link(code), "in_stock": counts[code],
             "active": code == chosen} for code in present]


# The stock tabs on game and set pages, in the order they sit side by side: what can be bought now
# first, then pre-orders, then everything nobody has in stock. Each product is in exactly one.
STOCK_TABS = [("in-stock", "In stock"), ("pre-orders", "Pre-orders"), ("out-of-stock", "Out of stock")]
# Below this many products in the list in view, a game or set page shows no sort or filter choices: a short
# list is read at a glance. From it up, they fold under one Sort and filter button.
FILTERS_FROM = 12
# Products people are opening this week, under a search that found nothing (browse.html).
NO_LUCK_POPULAR = 3
# Sets in the row on a game page, the ones people want most this week first (popularity.set_demand), newest first
# when equal, then the most in stock; All sets opens the game's whole list on the Games page.
GAME_PAGE_SETS = 8
# Sets in the row above the type tiles on a game's page with the new home page on; the rest are under All sets.
FEED_SETS = 8
# A sold-out set page's In stock instead row looks for products like this many of the set's own.
SET_INSTEAD_FROM = 12


def default_tab(counts):
    """The tab a game or set page opens on: the first with products, else In stock."""
    return next((key for key, _ in STOCK_TABS if counts.get(key)), STOCK_TABS[0][0])


def stock_tab(tab, compared=False):
    """The filter for one stock tab. With 2+ shops: two shops in stock, taking pre-orders, or listing it."""
    if tab == "pre-orders":
        return Q(in_stock_count=0, preorder_count__gte=2 if compared else 1)
    if tab == "out-of-stock":
        return Q(in_stock_count=0, preorder_count=0) & (Q(listing_count__gte=2) if compared else Q())
    return Q(in_stock_count__gte=2 if compared else 1)


def _browse(request, template_context, *, base_queryset, fixed_game=None, default_ordering=None, tabs=False,
            template="web/browse.html", structured=None, stock_now=False, default_sort=None, narrow=None,
            page_number=None, page_url=None):
    """Shared by search, game and set pages, and Out now on the drops page (``template``).

    ``structured``, when given, is called with the page of products shown and whether this is the canonical
    view (hub_is_canonical), and returns the page's structured data (a list of schema.org blocks), so a hub's
    ItemList names exactly the products on the page.

    ``stock_now`` (Out now), the In stock tab and the In stock filter lead each card with its cheapest in-stock
    shop (in_stock_offers), so a list about stock never shows a pre-order's price or Dropping soon.

    ``narrow``, when given, is called with the products after the form is built and returns them narrowed (a
    game's page to one set): the form's choices still come from the whole of ``base_queryset``, so the type in the
    address stays a valid choice when the set has none of it, and the list counts as filtered.

    With ``tabs`` (game and set pages) the products are split into STOCK_TABS: the page shows one tab's
    list, counted for every tab in one query, and ``?pane=1`` returns just that tab's list for the
    page's script to swipe to. The In stock toggle gives way to the tabs. The page opens on the first tab
    with products (a tab named in the address still wins), shows only the tabs with products (and the one
    in view), and no tab row at all when that leaves one list. Sort and filters show only for a list of
    FILTERS_FROM products or more, folded under one button, or while one is chosen.

    ``page_number`` is the page its address names (a game's list of every product, /games/<game>/all-products/2/):
    one past the last is not a page. ``page_url``, given a page number, is the clean address of that page of the
    list, which the Next and Previous links use while nothing is chosen.
    """
    has_query = bool(request.GET.get("q", "").strip())
    chosen_game = fixed_game or Game.objects.filter(slug=request.GET.get("game", "")).first()
    scope = base_queryset.filter(game=chosen_game) if chosen_game and fixed_game is None else base_queryset
    # A search as people say it (catalogue.search.read_query; the owner, 14 Nov 2026: "cheap delta booster packs"):
    # "cheap" is the order, "under £5" a limit, "what is the" nothing; the rest is matched. ?exact=1 matches every word.
    is_search = bool(template_context.get("is_search"))
    spoken = read_query(request.GET.get("q", "")) if is_search and has_query and not request.GET.get("exact") else None
    # Best for ripping orders the list cheapest a card first, and the sort menu says so; a sort chosen after the
    # switch is on is used instead. The owner, 12 Nov 2026: the menu said Lowest price over a list in card order.
    # A language the words name ("korean black bolt") is the language filter, unless one is chosen already
    # (catalogue.search.read_language): the owner's What people ask page, 2 Dec 2026, a quarter of the questions.
    data = request.GET
    if spoken is not None and spoken.language and not request.GET.get("lang"):
        data = request.GET.copy()
        data["lang"] = spoken.language
    if request.GET.get("type") == ANY_TYPE:
        # Every type, chosen on a search whose words name one (below): no type to the form.
        data = data.copy()
        data["type"] = ""
    type_options = types_for(chosen_game, scope)

    def filter_form(data):
        made = FilterForm(
            data or None, fixed_game=fixed_game, has_query=has_query, type_options=type_options,
            default_sort=default_sort or ("card" if request.GET.get("rip") else None) or (spoken.sort if spoken else None)
            or ("price" if (spoken is not None and spoken.max_price) or request.GET.get("max") else None),
        )
        made.is_valid()
        return made

    form = filter_form(data)

    query = (form.value("q") or "").strip()
    words = spoken.words if spoken else query
    products = narrow(base_queryset) if narrow else base_queryset
    terms = []
    # A search that finds nothing tries the words it most likely meant (catalogue.search.corrected: "delta rain" said
    # to the phone is "delta reign"), then fewer of them, the kind of product before a name (relaxed), and says so,
    # rather than end on No luck after someone has spoken to the site.
    searched_for = ""
    # And when no product has every word even then, the closest products, best first (catalogue.search.closest): a
    # shop's whole title pasted in found nothing while the product was on the site (the owner, 7 Dec 2026: "Nothing
    # related, there's some keywords in there. Surely something"). Among the language the words or the filter name.
    closest_shown = False
    # A barcode typed or scanned (web/static/js/scan.js), or one word that is a shop's stock code, finds its product
    # (catalogue/codes.py; the owner, 7 Dec 2026: "You should be able to search by barcode and sku"): a barcode
    # before the words are tried, a stock code once they find nothing, so a set's code is still its set.
    coded = codes.by_barcode(codes.barcode(query), products) if query else []
    if coded:
        products, terms = in_order(products, coded), terms_for(query)
    elif words:
        found, terms = apply_search(products, words, named=query)
        # Asked once and kept: each asking read every match with its prices worked out before it could say "yes".
        any_found = any_of(found)
        if not any_found:
            coded = codes.by_sku(query, products)
            if coded:
                found, terms = in_order(products, coded), terms_for(query)
                any_found = any_of(found)
        if spoken is not None and not any_found:
            searched_for = nearest(words, products)
            if searched_for:
                found, terms = apply_search(products, searched_for)
            else:
                within = apply_languages(products, [form.value("lang")]) if form.value("lang") else products
                near = closest(words, within)
                if near:
                    found, terms, closest_shown = in_order(products, near), terms_for(words), True
        products = found
    if spoken is not None and (spoken.changed or searched_for):
        shown = searched_for or words
        heading = text(request, "browse.results.title", query=shown) if shown else text(request, "browse.all.title")
        template_context = {**template_context, "heading": heading, "meta_title": heading}
    # A price limit said ("under £5") or set by Rip (?max=5).
    max_price = spoken.max_price if spoken is not None else None
    try:
        max_price = Decimal(request.GET["max"]) if request.GET.get("max") else max_price
    except (InvalidOperation, ValueError):
        pass
    over_limit = False
    if max_price is not None and not 0 < max_price < 100000:
        max_price = None
    if spoken is not None and spoken.in_stock and not tabs:
        products = products.in_stock()

    game = form.value("game")
    # Several games at once (?games=pokemon,digimon, as Rip opens "ETBs under £50 for Pokémon and Digimon"), unless the
    # game menu picked one.
    several = chosen_games(form.value("games")) if game is None and "games" in form.fields else []
    if game is not None:
        products = products.filter(game=game)
    elif several:
        products = products.filter(game__in=several)
    pool = products   # a search's results before the filters below, for its quick filters
    product_type = form.value("type")
    # A type the words name ("delta reign booster box") is the type filter, as a language they name is the language
    # filter: the search already read it for the trail above the heading (search_path) and still listed every product
    # with those words, a bundle built round the box first (the owner, 4 Dec 2026: "if it knows that it's matched
    # Booster Box ... should it just filter to Booster Box there?"). Only while a product of that type matches, so
    # it never empties a list, and never over a choice made: a type chosen, or All (?type=all), which every link that
    # clears the type on such a search carries (``any_type``) so the list does not snap back.
    named_type = ""
    if is_search and words:
        named = understand(searched_for or words)["type"]
        if named and any_of(pool.filter(product_type=named)):
            named_type = named
    any_type = ANY_TYPE if named_type else ""
    read_type = bool(named_type) and "type" not in request.GET
    if read_type:
        product_type = named_type
        data = data.copy()
        data["type"] = named_type
        form = filter_form(data)   # the Type menu shows it chosen
    sport, maker, sold = form.value("sport"), form.value("maker"), form.value("sold")
    if sport:
        products = products.filter(sport=sport)
    if maker:
        products = products.filter(maker=maker)
    if sold:
        products = products.filter(sports_format=sold)
    if form.value("in_stock") and not tabs:
        products = products.in_stock()
    if form.value("compared") and not tabs:
        products = products.filter(in_stock_count__gte=2)
    band = form.value("price")
    if band:
        low, _, high = band.partition("-")
        products = products.filter(lowest_price__gte=low)
        if high:
            products = products.filter(lowest_price__lt=high)
    # A Christmas gift list (web/gifts.py): its price range, its types and, where no type says it, its names.
    gift = gifts.get(form.value("gift"))
    if gift is not None:
        products = gift.narrow(products, every=game is None and not several)
    rip = bool(form.value("rip"))
    if rip:
        products = products.filter(CARDS_KNOWN)
    if form.value("great"):
        products = products.filter(price_band__gte=fair_price.GOOD_PRICE)
    languages = [form.value("lang")] if form.value("lang") else []
    # A type's list on the new home page (web/feed.py) offers the languages it holds as chips, ready to tap: from the
    # list before the language choice, so a chip never leads to an empty list. One query, only there.
    feed_filtered = bool((template_context.get("feed") or {}).get("filtered"))
    lang_chips = (language_chips(request, products.filter(product_type=product_type) if product_type else products,
                                 form.value("lang")) if feed_filtered else [])
    products = apply_languages(products, languages)
    # Every choice but the kind, for the type tiles' counts and pictures (kinds_in); then the kind.
    untyped = products
    if product_type:
        products = products.filter(product_type=product_type)
    if max_price is not None:
        # Delivered, and known to be: "£49.95 plus delivery" is not under £50 (the owner's test, 15 Dec 2026). Tried on
        # the list every other choice leaves. Until 20 Dec 2026 it was tried before the kind, the game and the stock
        # were, against every product, so "ETBs under £50, in stock" ended on Nothing matches while the cheapest in
        # stock was £60.84 (the owner's What Rip couldn't find).
        within = products.filter(lowest_known__lte=max_price)
        if any_of(within) or not any_of(products):
            products = within
        else:
            # Nothing at that price: the cheapest there are, cheapest first, saying so (the owner, 14 Nov 2026: never
            # end on No luck when there is an obvious near match).
            over_limit = True
    from_rip = bool(template_context.get("said") or template_context.get("asked"))   # a list Rip opened
    games_offered = game_choice(request, products) if from_rip and fixed_game is None and game is None else []
    # The compact layout's type tiles say how many of each kind the list holds, with every other choice and the price
    # limit while it holds (kinds_in, one query), and that count is the list's own where the list is those products.
    compact_on = look.compact_for_request(request)
    held = None
    if compact_on:
        held = kinds_held(request, fixed_game, untyped.filter(lowest_known__lte=max_price)
                          if max_price is not None and not over_limit else untyped,
                          whole=bool(template_context.get("whole_game")))

    tab, tab_counts, opening, asked = "", {}, "", ""
    if tabs:
        compared = bool(form.value("compared"))
        def count_tabs():
            return products.aggregate(**{
                key.replace("-", "_"): Count("pk", filter=stock_tab(key, compared)) for key, _ in STOCK_TABS
            })

        # A game's whole list, only sorted or paged: counted with the numbers its heading quotes and kept as long
        # (shared_for_game), so the page never says 362 in one place and 361 in another (an audit, 26 Dec 2026).
        if template_context.get("whole_game") and not {k for k, v in request.GET.items() if v} - UNFILTERED:
            counted = shared_for_game(f"tabs{request.path}", count_tabs)
        else:
            counted = count_tabs()
        tab_counts = {key: counted[key.replace("-", "_")] for key, _ in STOCK_TABS}
        # Never an empty list while another tab has products, unless the address names that tab.
        opening = default_tab(tab_counts)
        asked = request.GET.get("tab", "")
        asked = asked if asked in dict(STOCK_TABS) else ""
        tab = asked or opening
        products = products.filter(stock_tab(tab, compared))

    unordered = products   # the list before its order is worked out, for its count (bare)
    sort = form.value("sort", form.default_sort)
    if over_limit and not request.GET.get("sort"):
        # "These are the cheapest" reads true only cheapest first, and the Sort menu says so.
        sort = "price"
        data = data.copy()
        data["sort"] = sort
        form = filter_form(data)
    if sort == "best" and not terms:
        sort = "newest"
    if tab == "pre-orders" and sort == "newest":
        # Pre-orders read best soonest out first: newest first would lead with next year's.
        sort = "soonest"
    if default_ordering and sort == "newest":
        products = order_products_default(products, sort, default_ordering)
    else:
        lead = None
        if sort == "best" and closest_shown or sort == "best" and coded:
            lead = "name_rank"      # the closest products, or a barcode's, in their own order
        elif sort == "best":
            products, lead = best_match_lead(products, any_language=bool(
                form.value("lang") or (spoken is not None and spoken.language)))
        products = order_products(products, sort, first=lead)

    paginator = Paginator(products, settings.RIPRAPTOR_PAGE_SIZE)
    if tabs:
        paginator.count = tab_counts[tab]   # counted with the tabs already
    elif held is not None:
        paginator.count = held.count(product_type)   # counted with the tiles' numbers (kinds_in)
    else:
        # Counted bare: asked of the ordered list, the database worked out every figure the order needs for every
        # product before counting them, a quarter of a second of a broad search's second.
        paginator.count = bare(unordered).count()
    if page_number is not None and page_number > paginator.num_pages:
        raise Http404("No such page.")
    if page_number is None and request.GET.get("page") is not None:
        # A page past the end (or one that is no number) showed the last page under an address naming another
        # (a test of the site, 15 Dec 2026: "page=999 URL mismatch"). The address is sent on to the page shown.
        try:
            wanted = int(request.GET["page"])
        except ValueError:
            wanted = 0
        if not 1 <= wanted <= paginator.num_pages:
            params = request.GET.copy()
            del params["page"]
            if wanted > paginator.num_pages > 1:
                params["page"] = str(paginator.num_pages)
            return HttpResponseRedirect(request.path + ("?" + params.urlencode() if params else ""))
    page = paginator.get_page(page_number or request.GET.get("page"))
    page.object_list = page_of(products, page)
    # Not a page of more results, one the browser fetched ahead, or the Ask Rip popup's own suggestions (from=ask,
    # ask_sheet.html), which are our words and are rendered ahead as it opens: only what people searched for. Counted
    # once the page reports it was shown (insights.hold_search, note_search), so a script that only fetches the page
    # is not, nor a list changed in place on it (browse.js fetches the page and sends no report).
    search_note = ""
    if query and not request.GET.get("page") and not clicks.prefetching(request) and request.GET.get("from") != "ask":
        search_note = insights.hold_search(query, paginator.count)
    # A list about stock now (Out now, the In stock tab or filter) leads each card with an in-stock shop.
    if stock_now or tab == "in-stock" or (form.value("in_stock") and not tabs):
        in_stock_offers(page.object_list)
    week_lows = offers.week_low_map([p.pk for p in page.object_list])
    cards = [(product, offers.summarise(product, week_lows)) for product in page.object_list]

    filters_besides_type = bool(
        game or (form.value("in_stock") and not tabs) or form.value("compared") or band or languages or rip
        or sort not in (form.default_sort, "soonest") or narrow is not None or gift is not None
    )
    filters_active = filters_besides_type or bool(product_type)
    # A set page's row of types (set_types) chooses and clears the type itself: Sort and filter leaves it out, and
    # a type alone neither opens the filters on a short list nor needs Clear filters.
    type_row = bool(template_context.get("type_nav"))
    panel_active = filters_besides_type if type_row else filters_active
    # The Alert me form on the watchlist page, filled in with this list's game, type, language and price band.
    alert_url = ""
    if (fixed_game or game) is not None and mail.enabled():
        params = {"game": (fixed_game or game).slug}
        if product_type:
            params["type"] = product_type
        # No language filter is any language: lang= keeps the form from suggesting English.
        params["lang"] = languages[0] if languages else ""
        if band in BAND_TOPS:
            params["max"] = BAND_TOPS[band]
        alert_url = reverse("web:watchlist") + "?" + urlencode(params) + "#alert"
    # The choices in force, named on the folded Sort and filter button so the list says what it holds.
    # The order always, the list's own too: a page of one kind in its usual order read as "unsorted £80.99, £157.95,
    # £253.95" with nothing to say it was newest first (a test of the site, 15 Dec 2026: "lead cheapest or explain
    # sort").
    chosen = []
    if rip:
        chosen.append(form.fields["rip"].label)
    else:
        chosen.append(SORT_NAMES.get(sort))
    # What narrows the list, by name, for the line under an empty one: every choice in force, the game and In stock
    # among them (a test of the site, 15 Dec 2026: "empty summary omits price and in-stock").
    narrowed_by = []
    if game is not None and fixed_game is None:
        narrowed_by.append(game.display_short)
    for name, value in (("type", "" if type_row else product_type), ("price", band), ("lang", form.value("lang"))):
        if value:
            narrowed_by.append(dict(form.fields[name].choices).get(value))
    if form.value("in_stock") and not tabs:
        narrowed_by.append(form.fields["in_stock"].label)
    if form.value("compared"):
        narrowed_by.append(form.fields["compared"].label)
    if form.value("great"):
        narrowed_by.append(form.fields["great"].label)
    narrowed_by = [str(name) for name in narrowed_by if name]
    chosen.extend(narrowed_by)
    # A set link on a game page keeps the language, type and sort: what the visitor was looking for. Not
    # the price or 2+ shops, which could leave the set's page empty (the sets shown follow language and type).
    kept = {"lang": form.value("lang"), "type": product_type,
            "sort": sort if sort not in (form.default_sort, "soonest", "best") else ""}
    kept = {name: value for name, value in kept.items() if value}
    # The row of sets on a game's page (browse.html set-nav) keeps the language and sort; a kind in view is the set's
    # page of that kind, a clean address, never "?type=" (the owner, 12 Dec 2026).
    from web import type_pages

    rest = {name: value for name, value in kept.items() if name != "type"}
    in_view = product_type or template_context.get("desk_kind") or ""   # a game's page of one kind has it in its address
    for item in template_context.get("sets") or []:
        clean = type_pages.set_kind_url(item, in_view) if in_view in Product.Type.values else ""
        item.row_url = (clean or item.get_absolute_url()) + ("?" + urlencode(rest) if rest else "")
    # Clear filters keeps the search words, and the tab only when the address named it.
    clear = {key: value for key, value in (("q", query), ("tab", asked), ("type", any_type)) if value}
    clear_url, show_clear = "?" + urlencode(clear), panel_active
    if gift is not None:
        # A Christmas gift list's Clear filters goes back to the list as its tile opened it (the same game and budget,
        # in stock, best value first), and shows only once something else is chosen. A bare "?" left the list for
        # every product of every game. The owner, 7 Dec 2026, on Under £10 with Booster boxes chosen: "I then tap
        # clear filters, and it doesn't, and it needs to".
        clear_url = gifts.url(gift, fixed_game or game)
        opened = dict(parse_qsl(urlsplit(clear_url).query))
        show_clear = {key: value for key, value in request.GET.items() if value and key not in ("page", "pane")} != opened
    stock_tabs = stock_tab_links(request, tab_counts, opening) if tabs else []
    quick = quick_filters(request, pool, form, game, any_type=any_type) if query and not tabs else []
    # Only the tabs with something in them, and the one in view; one list left needs no tab row.
    shown_tabs = [item for item in stock_tabs if item["count"] or item["key"] == tab]
    context = {
        "alert_url": alert_url,
        "search_note": search_note,
        "form": form,
        "query": query,
        "page": page,
        "cards": cards,
        "total": sum(tab_counts.values()) if tabs else paginator.count,
        "filters_active": filters_active,
        "narrowed_by": ", ".join(narrowed_by),
        "chosen_filters": [label for label in chosen if label],
        "set_query": "?" + urlencode(kept) if kept else "",
        "clear_url": clear_url,
        # A short list on a game or set page needs no sort or filters; a longer one folds them away.
        "show_filters": not tabs or panel_active or paginator.count >= FILTERS_FROM,
        "show_clear": show_clear,
        "type_row": type_row,
        "fold_filters": tabs,
        "no_matches": bool(query) and not filters_active and paginator.count == 0,
        "searched_for": searched_for,
        "closest_shown": closest_shown,
        # The search was a barcode no product carries: the No luck page offers a photo of the front (browse.html).
        "barcode_missed": bool(codes.barcode(query)) and not coded,
        # A browser signed in to Admin (it holds the session cookie, which no visitor's does: public pages start no
        # session): the missed barcode links to Add a barcode. The cookie alone is looked at, never the session.
        "owner_here": settings.SESSION_COOKIE_NAME in request.COOKIES,
        # What the search understood besides its words: the order and limit said ("Cheapest first. Under £5."), and
        # on a list Rip opened (said= or asked=) the language he read from the request, so "cheap Korean booster
        # boxes" says "Korean only." (the owner, 15 Nov 2026: Korean was dropped and every booster box shown).
        "understood": [line for line in (
            text(request, "browse.rip.seen", seen=template_context["seen"], game=game.display_short)
            if template_context.get("seen") and game is not None and fixed_game is None else "",
            text(request, "browse.understood.games", games=named_games(several)) if len(several) > 1 else "",
            text(request, "browse.understood.lang", language=dict(form.fields["lang"].choices)[form.value("lang")])
            if (from_rip or (spoken is not None and spoken.language)) and form.value("lang") else "",
            text(request, f"browse.understood.{spoken.sort}") if spoken is not None and spoken.sort
            and form.value("sort") == spoken.sort and not request.GET.get("sort") else "",
            text(request, "browse.understood.over", price=gbp_text(max_price)) if over_limit else
            text(request, "browse.understood.under", price=gbp_text(max_price)) if max_price is not None else "",
            text(request, "browse.understood.in_stock") if spoken is not None and spoken.in_stock else "",
            text(request, "browse.understood.type", type=type_heading(named_type)) if read_type else "",
            # Asked to leave eBay or Amazon out, which a list cannot: it says so, and where to look instead (a test of
            # the site, 16 Dec 2026: "User asked excluding [eBay], exclude or state cannot").
            text(request, "browse.understood.no_marketplace")
            if from_rip and MARKETPLACE_LEFT_OUT.search(f"{template_context.get('said', '')} "
                                                       f"{template_context.get('asked', '')}") else "",
        ) if line],
        "exact_url": "?" + urlencode({**{key: value for key, value in request.GET.items() if key != "page"},
                                      "exact": "1"}) if searched_for else "",
        "quick": quick,
        "quick_active": any(chip["active"] for chip in quick),
        "games": Game.objects.filter(is_active=True),
        "tab": tab,
        "tab_opening": opening,
        "tab_asked": asked,
        "tab_label": dict(STOCK_TABS).get(tab, ""),
        "stock_tabs": stock_tabs,
        "tab_row": shown_tabs if len(shown_tabs) > 1 else [],
        # One list and no tab row: a list other than In stock says what it is in a heading.
        "single_list": tabs and len(shown_tabs) == 1,
        "soonest": sort == "soonest",
        "rip_on": rip,
        # A list in Cheapest per card order shows each product's price a card, the figure it is ranked by (a test of
        # the site, 15 Dec 2026: the rows showed only the price a pack, so "£2.83 ranked before £2.71").
        "card_sort": sort == "card",
        # Best for ripping with another order chosen in the sort menu: the note under the switch says so.
        "rip_chosen_order": rip and sort != "card",
        "lang_chips": lang_chips,
        "game_choice": games_offered,
        "game_choice_total": sum(item["count"] for item in games_offered),
        # The games asked for, as the first choice's name in place of All games (Pokémon and Digimon).
        "game_choice_named": named_games(several) if len(several) > 1 else "",
        "games_chosen": ",".join(game.slug for game in several) if len(several) > 1 else "",
        # Named on the Filters pill of a type's list: the price band and 2+ shops, the choices its panel holds.
        "feed_chosen": [label for label in (dict(form.fields["price"].choices).get(band) if band else "",
                                            form.fields["compared"].label if form.value("compared") else "",
                                            form.fields["great"].label if form.value("great") else "") if label],
        # The gift list in force, which the page's forms carry on (a hidden field each).
        "gift_list": gift,
    }
    if query and paginator.count == 0:
        # A search that found nothing never ends there: the closest searches that do find something, each with how
        # many products it finds (near_searches). The owner, 4 Dec 2026: "I don't want it to come up with nothing. I
        # want it to match that to something and make a suggestion". On the No luck card, and where a game or a filter
        # is what emptied the list ("egg" from the box on Pokemon's page, which keeps the game). No script, no Rip.
        context["meant_label"], context["did_you_mean"] = near_searches(
            request, searched_for or words or query, narrowed=filters_active or not is_search)
    if context["no_matches"]:
        # A search that found nothing still leads somewhere: the products people are opening this week, with their
        # delivered prices (the Deals page's Trending, from the cache the home page's lists share).
        context["popular"] = [product for product in home_lists()[1] if product.best_offer][:NO_LUCK_POPULAR]
        # And Rip, once the page is shown in a browser (site.js): what he thinks the words meant, with the closest
        # products the site has (web/rip_help.py). The owner, 2 Dec 2026: "rip should kick into any search that ends
        # with no matches and try and help".
        help_game = fixed_game or game
        context["rip_help_url"] = f"{reverse('web:search_help')}?" + urlencode(
            {"q": query, **({"game": help_game.slug} if help_game is not None else {})})
    # The compact layout (web/compact.py): the products as rows, with the search box and the games at the foot.
    context["compact"] = compact_on
    if context["compact"] and context.get("popular"):
        # The same products as the shared rows a desktop screen shows as cards (browse.html): their offers, one query.
        loaded = products_for_slugs([product.slug for product in context["popular"]])
        week_lows = offers.week_low_map([product.pk for product in loaded])
        context["popular_rows"] = [(product, offers.summarise(product, week_lows)) for product in loaded]
    if context["compact"]:
        context["dock"] = compact.dock(request, fixed_game or game)
        context["numbers"] = compact.numbers()
        # The types as small tiles above the rows, then the switches: Best for ripping on every list, In stock where
        # the stock tabs do not do that job.
        # The tile marked is the kind in view: the one chosen (?type=), or on a game's page of one kind the kind in
        # its address (a test of the site, 15 Dec 2026: on /games/pokemon/booster-boxes/ "All highlighted not Booster
        # boxes").
        context["compact_tiles"] = compact.list_tiles(
            request, fixed_game or game, product_type or template_context.get("desk_kind") or "", any_type=any_type,
            kind_pages=bool(template_context.get("kind_pages")), held=held)
        if gift is not None and (gift.types or gift.by_name):
            # A gift list of some types offers those types alone, so no tile leads to an empty list; one kept by
            # its names, or to one type, has no row of types.
            kept = [tile for tile in context["compact_tiles"] if tile.code == feed.ALL or tile.code in gift.types]
            context["compact_tiles"] = kept if len(kept) > 2 else []
        # A desktop screen's step two (compact_set_row.html): the game's sets, keeping the type in view.
        context["set_row"] = compact.set_row(fixed_game or game,
                                             kind=product_type or template_context.get("desk_kind", ""), sport=sport)
        # The Sports game's sports, makers and formats over the types (sports_filter): one query, only there.
        context["sports_filter"] = sports_filter(request, fixed_game or game,
                                                 {"sport": sport, "maker": maker, "sold": sold})
        context["compact_switch"] = True
        context["stock_switch"] = not tabs
        context["in_stock_on"] = bool(form.value("in_stock")) and not tabs
        context["value_on"] = bool(form.value("great"))
        # On landing on a list nobody has narrowed yet (all products, or a game's), light labels under the types and
        # then the switches while they light up (feed.js). The owner, 17 Nov 2026, on All products: "highlight the
        # different types of products line, and then ... say use one of these switches to tailor your search".
        context["list_hints"] = not (query or product_type or template_context.get("desk_kind") or band or rip
                                     or asked or request.GET.get("set") or request.GET.get("sort") or form.value("in_stock") or form.value("great")
                                     or form.value("compared") or form.value("lang") or sport or maker or sold
                                     or gift is not None)
        # What the switches' form carries on: every other choice in force.
        context["compact_keep"] = [
            ("q", query), ("game", game.slug if game is not None and fixed_game is None else ""),
            ("games", ",".join(chosen.slug for chosen in several) if len(several) > 1 else ""),
            ("type", product_type or (any_type if request.GET.get("type") == ANY_TYPE else "")),
            ("sort", request.GET.get("sort", "")), ("price", band),
            ("lang", form.value("lang") or ""), ("compared", "on" if form.value("compared") else ""),
            ("set", request.GET.get("set", "")), ("tab", asked), ("sport", sport or ""),
            ("maker", maker or ""), ("sold", sold or ""), (gifts.PARAM, gift.key if gift is not None else ""),
            # A price limit Rip set (?max=): a live check (16 Dec 2026): "Unticking Great value dropped max=50".
            ("max", request.GET.get("max", "") if max_price is not None else ""),
        ]
    context.update(template_context)
    if not (page.object_list or context.get("set_upcoming")):
        # Nothing listed: an alert for products like these would read as a promise about an empty list.
        context["alert_url"] = ""
    if tabs and request.GET.get("pane"):
        # One tab's list for the page's script, which slots it in beside the others. Never indexed.
        response = render(request, "web/includes/stock_pane.html", {**context, "pane": tab})
        response["X-Robots-Tag"] = "noindex"
        return response
    if page_url is not None and not hub_choices(request):
        # The pager's links at the list's clean addresses (pagination.html), which search engines can follow.
        context["page_prev_url"] = page_url(page.previous_page_number()) if page.has_previous() else ""
        context["page_next_url"] = page_url(page.next_page_number()) if page.has_next() else ""
    if structured is not None:
        canonical = hub_is_canonical(request, page, opening, clean_page=page_number is not None)
        context["structured_json"] = ld_json(structured(page, canonical=canonical))
    response = render(request, template, context)
    if search_note:
        # A search's page kept whole (search_kept) hands each visitor a token of their own for this search, so each
        # is counted once: what the copy was built with, for the page cache to write the next over.
        response.kept_search = {"token": search_note, "query": query, "results": paginator.count}
    return response


QUICK_TYPES = 3   # product types a search's quick filters offer: the commonest in its results


def quick_filters(request, pool, form, chosen_game=None, any_type=""):
    """The quick filters above a search's results: English, In stock and the commonest product types, each a
    plain link that turns its filter on or, when on, off, keeping the search and the rest of the choices. Only
    choices that change the list: English while the results hold other languages too, In stock while some are
    not in stock, types while they hold more than one; one that is on always shows, so it can be taken off.
    ``pool`` is the search's results before any filter but the game. Three queries."""
    everything = Product.objects.filter(pk__in=pool.values("pk"))
    counts = everything.aggregate(total=Count("pk"), english=Count("pk", filter=Q(language=languages.ENGLISH)))
    if not counts["total"]:
        return []
    stocked = everything.in_stock().count()
    kinds, games = {}, set()
    for row in everything.order_by().values("product_type", "game__slug").annotate(n=Count("pk")):
        kinds[row["product_type"]] = kinds.get(row["product_type"], 0) + row["n"]
        games.add(row["game__slug"])
    # The game's own words for its types ("Booster bundles" for Pokémon) when the results are one game's.
    game_slug = chosen_game.slug if chosen_game else (next(iter(games)) if len(games) == 1 else None)
    lang, in_stock, kind = form.value("lang"), bool(form.value("in_stock")), form.value("type")

    def link(name, value):
        params = request.GET.copy()
        for gone in ("page", "pane"):
            params.pop(gone, None)
        if value:
            params[name] = value
        else:
            params.pop(name, None)
        return "?" + params.urlencode()

    chips = []
    if lang == "en" or 0 < counts["english"] < counts["total"]:
        chips.append({"label": dict(LANGUAGES)["en"], "active": lang == "en", "url": link("lang", "" if lang == "en" else "en")})
    if in_stock or 0 < stocked < counts["total"]:
        chips.append({"label": form.fields["in_stock"].label, "active": in_stock,
                      "url": link("in_stock", "" if in_stock else "on")})
    # The commonest first, then in the game's own order of types (Booster box, Elite Trainer Box, ...).
    place = {code: n for n, (code, _label) in enumerate(GAME_TYPES.get(game_slug, DEFAULT_TYPES))}
    common = sorted((code for code in kinds if code != Product.Type.OTHER),
                    key=lambda code: (-kinds[code], place.get(code, len(place)), code))
    shown = common[:QUICK_TYPES] if len(kinds) > 1 else []
    if kind and kind not in shown:
        shown.append(kind)
    for code in shown:
        words = plural_words(game_slug, [code])
        label = words[0] if words else type_label(game_slug, code)
        # Unchoosing the type on a search whose words name one says every type (any_type), or it would be read from
        # the words again.
        chips.append({"label": label[:1].upper() + label[1:], "active": kind == code,
                      "url": link("type", any_type if kind == code else code)})
    return chips


def stock_tab_links(request, counts, opening=STOCK_TABS[0][0]):
    """[{key, label, count, url, pane_url}] for the stock tabs: each keeps the filters and drops the page
    number. The tab the page opens on (``opening``) needs no tab in its address; its list on its own does."""
    links = []
    for key, label in STOCK_TABS:
        params = request.GET.copy()
        for name in ("page", "pane", "tab", "in_stock"):
            params.pop(name, None)
        if key != opening:
            params["tab"] = key
        encoded = params.urlencode()
        params["tab"] = key
        params["pane"] = "1"
        links.append({"key": key, "label": label, "count": counts.get(key, 0), "url": f"?{encoded}" if encoded else "?",
                      "pane_url": f"?{params.urlencode()}"})
    return links


def home_lists(fresh=False, candidates=None):
    """Featured deals and their spares (home page) and trending (deals page), as (featured, trending, spares),
    cached because they read every priced product (web.listcache). ``fresh`` builds them again in place
    (web.warming); ``candidates`` is a shared_candidates() to pick from, when the Deals lists are being built too."""
    from catalogue.signals import HOME_CACHE_KEY

    return listcache.get_or_build(HOME_CACHE_KEY, lambda: build_home_lists(candidates), fresh=fresh,
                                  since=read_since(candidates))


def build_home_lists(candidates=None):
    products = (candidates or deal_candidates)()
    featured, spares = with_list_fields(*featured_pick(products, lows_for(candidates, products)))
    ids = [product.pk for product in pricing.popular(limit=8)] or list(
        Product.objects.active().in_stock().filter(offers.verified()).with_release()
        .order_by(F("release").desc(nulls_last=True)).values_list("pk", flat=True)[:8]
    )
    # Verified products only (offers.verified), as every list that puts a product forward.
    with_offers = {
        product.pk: product
        for product in Product.objects.for_lists().filter(pk__in=ids).filter(offers.verified())
        .prefetch_related(offers.buyable_prefetch())
    }
    previous = pricing.previous_price_map(ids)
    trending = []
    for pk in ids:
        product = with_offers.get(pk)
        # A name the rules refuse now (offers.refused_now) waits for the hourly tidy to take its page down.
        if product is None or offers.refused_now(product.name):
            continue
        product.best_offer = product.offers[0] if product.offers else None
        before = previous.get(pk)
        product.movement = None
        if before is not None and product.lowest_known is not None and before != product.lowest_known:
            product.movement = product.lowest_known - before
        trending.append(product)
    return featured, trending, spares


def deal_candidates():
    """Every verified product (offers.verified) a shop has in stock, with its buyable offers (``product.offers``)
    and its name, for picking deals from. Only what picking needs: the prices of the few picked are loaded afterwards by
    with_list_fields, not worked out for every product in stock."""
    return (Product.objects.active().in_stock().filter(offers.verified())
            .only("pk", "name", "game_id", "price_band").prefetch_related(offers.buyable_prefetch()))


class SharedCandidates:
    """deal_candidates, read once however many callers ask: the home lists and the Deals lists both pick from
    them, so building both reads the offers once. ``read_at`` is when that read began (listcache.now()), or None
    before it: a list built from them dates from then (web.listcache.store), not from when its own build
    began, so a price change saved between the two builds leaves the second list stale."""

    def __init__(self):
        self.rows = None
        self.read_at = None
        self.lows = None

    def __call__(self):
        if self.rows is None:
            self.read_at = listcache.now()
            self.rows = list(deal_candidates())
        return self.rows

    def week_lows(self):
        """offers.week_low_map for the candidates, read once however many lists pick from them."""
        if self.lows is None:
            self.lows = offers.week_low_map([product.pk for product in self()])
        return self.lows


def lows_for(candidates, products):
    """The recent daily lows ``products`` (read from ``candidates``) are judged against: the shared read's, when
    the lists are built together, else read now."""
    if isinstance(candidates, SharedCandidates):
        return candidates.week_lows()
    return offers.week_low_map([product.pk for product in products])


def shared_candidates():
    return SharedCandidates()


def read_since(candidates):
    """For listcache.get_or_build's ``since``: when the shared candidates were read, if they were."""
    return None if candidates is None else (lambda: getattr(candidates, "read_at", None))


def with_list_fields(*groups):
    """Each list of (candidate, summary) from deal_candidates, with the candidate swapped for the product as
    a list shows it (for_lists: game, set, prices, release), in one query for all of them. The offers and
    summary stay the ones the pick was made from. A product gone from the site since is left out."""
    wanted = {product.pk for rows in groups for product, _ in rows}
    full = Product.objects.for_lists().in_bulk(wanted)
    swapped = []
    for rows in groups:
        kept = []
        for candidate, summary in rows:
            product = full.get(candidate.pk)
            if product is None:
                continue
            product.offers = candidate.offers
            for offer in product.offers:
                offer.product = product
            kept.append((product, summary))
        swapped.append(kept)
    return swapped


FEATURED_SLOTS = 8
FEATURED_EARNING = 6   # three in four featured deals go to shops that pay a commission
FEATURED_SPARES = 2    # per side: qualifying deals rendered hidden, for the visitor's own games (interest.js)


def earns(listing):
    return listing.retailer.pays_commission


def featured_deals(products):
    """Good deals for the top of the home page, as (product, summary), three in four from shops that earn.
    The rows of featured_pick, without its spares."""
    return featured_pick(products)[0]


def featured_pick(products, week_lows=None):
    """(rows, spares): the featured deals, and the next qualifying deals on each side, for the home page.

    The rows are the featured deals:

    Only deals with evidence qualify (offers.Summary.is_deal): a verified
    30-day low clearly under the month's average, or a saving of at least
    offers.DEAL_PERCENT on a next shop whose price is in line with the
    market. The strongest come first. Among those, deals whose
    cheapest shop pays a commission take up to six of the eight places and
    the best of the rest take the others; if either side is short, the other
    fills in. The page says that featured deals favour those shops. With
    FeaturedSettings.paying_only only those shops' deals are featured. ``week_lows`` as offers.week_low_map gives
    them, read here when not given.
    """
    if week_lows is None:
        week_lows = offers.week_low_map([p.pk for p in products])
    good = []
    for product in products:
        summary = offers.summarise(product, week_lows)
        if summary.best is None or summary.best.availability != Listing.Availability.IN_STOCK:
            continue
        # Promoted deals need a confirmed delivered price and no sign of a wrong product link.
        if not summary.best.delivery_known or summary.suspect:
            continue
        # Nor a price the Price check calls dearer than usual (Product.dear): a saving on the next shop is no deal
        # when the product page then says High price.
        if not summary.is_deal or product.dear:
            continue
        good.append((product, summary))
    good.sort(key=lambda row: (-row[1].strength, row[0].name))
    paying = [row for row in good if earns(row[1].best)]
    # The owner's choice (Admin, Featured deals settings): only shops that pay, however few deals that leaves.
    other = [] if FeaturedSettings.current().paying_only else [row for row in good if not earns(row[1].best)]
    picked_paying = paying[:FEATURED_EARNING]
    picked_other = other[:FEATURED_SLOTS - len(picked_paying)]
    room = FEATURED_SLOTS - len(picked_paying) - len(picked_other)
    picked_paying += paying[len(picked_paying):len(picked_paying) + room]
    # Interleave so the row reads as one list: three earning, one other, and so on.
    rows, pay, rest = [], list(picked_paying), list(picked_other)
    while pay or rest:
        rows += [pay.pop(0) for _ in range(min(3, len(pay)))]
        if rest:
            rows.append(rest.pop(0))
    rows = rows[:FEATURED_SLOTS]
    # Spares pass the same tests and come next on their side. The page renders them hidden; in the browser,
    # interest.js lets a spare from the visitor's own game take the place of a shown deal from the same side
    # (earning for earning, other for other), so the three in four never changes and nothing is sent anywhere.
    spares = paying[len(picked_paying):][:FEATURED_SPARES] + other[len(picked_other):][:FEATURED_SPARES]
    return rows, spares


# Best prices right now, the home page's first row (the owner, 2 Nov 2026, of the first screen: "you don't even see any
# deals, it's just a load of information"): the strongest deals with evidence (offers.Summary.is_deal) whose cheapest
# shop is a UK shop, whether it pays a commission or not. eBay and Amazon are left to Rip's Deals below it.
BEST_ON_HOME = 8
BEST_SPARES = 12         # qualifying deals rendered hidden, for the visitor's own games (interest.js)
BEST_SPARES_A_GAME = 2
BEST_VIEW_DAYS = 30


def game_view_rank(today=None):
    """{game id: place}: the game whose product pages were opened most in the last BEST_VIEW_DAYS first. A game
    with none is not ranked. One query."""
    from django.db.models import Sum

    today = today or timezone.localdate()
    game = Subquery(Product.objects.filter(slug=OuterRef("key")).values("game_id")[:1])
    totals = (DailyPageView.objects.filter(kind=DailyPageView.Kind.PRODUCT,
                                           date__gte=today - timedelta(days=BEST_VIEW_DAYS - 1))
              .annotate(game=game).filter(game__isnull=False).order_by().values("game").annotate(n=Sum("hits"))
              .values_list("game", "n"))
    ranked = sorted(totals, key=lambda pair: (-pair[1], pair[0]))
    return {game_id: place for place, (game_id, _) in enumerate(ranked)}


def best_pick(products, ranks=None, week_lows=None):
    """(rows, spares) for Best prices right now. A row is in stock at a UK shop (not eBay or Amazon) with a confirmed
    delivered price, no sign of a wrong product link, and evidence that the price is good: a verified 30-day low under
    the month's average, or a saving on the next shop in line with the market. The games people view most come first
    (game_view_rank), the strongest evidence first within each. Spares are the next qualifying deals, at most
    BEST_SPARES_A_GAME a game, so interest.js can bring the visitor's own games in. ``week_lows`` as for
    featured_pick."""
    from collections import Counter

    from catalogue.pricing import MARKETPLACES

    if week_lows is None:
        week_lows = offers.week_low_map([p.pk for p in products])
    good = []
    for product in products:
        summary = offers.summarise(product, week_lows)
        best = summary.best
        if best is None or best.availability != Listing.Availability.IN_STOCK or not best.delivery_known:
            continue
        if summary.suspect or not summary.is_deal or best.retailer.source_type in MARKETPLACES:
            continue
        good.append((product, summary))
    if not good:
        return [], []
    ranks = game_view_rank() if ranks is None else ranks
    good.sort(key=lambda row: (ranks.get(row[0].game_id, len(ranks)), -row[1].strength, row[0].name))
    rows, spares, per_game = good[:BEST_ON_HOME], [], Counter()
    for product, summary in good[BEST_ON_HOME:]:
        if len(spares) < BEST_SPARES and per_game[product.game_id] < BEST_SPARES_A_GAME:
            per_game[product.game_id] += 1
            spares.append((product, summary))
    return rows, spares


def home_best(fresh=False, candidates=None):
    """([(product, summary)], spares) for Best prices right now, cached like the home page's other lists (it reads
    every product in stock). ``fresh`` and ``candidates`` as for home_lists."""
    from catalogue.signals import BEST_CACHE_KEY

    def build():
        products = (candidates or deal_candidates)()
        return tuple(with_list_fields(*best_pick(products, week_lows=lows_for(candidates, products))))

    return listcache.get_or_build(BEST_CACHE_KEY, build, fresh=fresh, since=read_since(candidates))


# Games shown first on the home page, in this order; the rest follow by size.
PINNED_GAMES = ["pokemon", "magic-the-gathering", "sports-cards", "one-piece", "yu-gi-oh", "lorcana"]


NEW_RELEASE_DAYS = 45    # a product counts as a drop while its release is this recent or still to come
NEW_SEEN_DAYS = 14       # or while shops have only just started listing it


def latest_drops_queryset():
    """New sealed products with a price: on pre-order, just released, or just listed by shops.

    Few products carry a release date, so a current pre-order listing is the
    main sign of an upcoming drop. "Just listed" starts two days after the
    catalogue's first product, so the launch import does not make the whole
    catalogue a drop for a fortnight. ``tier`` orders them: upcoming first,
    then recently released, then newly listed.
    """
    today = timezone.localdate()
    seen_since = timezone.now() - timedelta(days=NEW_SEEN_DAYS)
    first = Product.objects.order_by("created_at").values_list("created_at", flat=True).first()
    if first is not None:
        seen_since = max(seen_since, first + timedelta(days=2))
    on_preorder = Exists(
        Listing.objects.filter(
            fresh_listing(), product=OuterRef("pk"), is_active=True, retailer__is_active=True,
            availability=Listing.Availability.PREORDER, sanity__in=Listing.COUNTED,
        )
    )
    upcoming = Q(release__gt=today) | Q(on_preorder=True)
    recent = Q(release__gte=today - timedelta(days=NEW_RELEASE_DAYS))
    fresh = Q(created_at__gte=seen_since)
    return (
        Product.objects.for_lists()
        .priced()
        .annotate(on_preorder=on_preorder)
        .filter(upcoming | recent | fresh)
        .annotate(tier=Case(When(upcoming, then=Value(0)), When(recent, then=Value(1)), default=Value(2),
                            output_field=IntegerField()))
    )


DROPS_ORDER = ("tier", F("release").desc(nulls_last=True), "-created_at", "name")


def home_drops_new(fresh=False):
    """The home page's Out now row, newest release first: the same products as Out now on the drops page (in
    stock; pre-orders are the Coming soon rows above it), so each one is behind its See all. Cached with the
    other lists (web.listcache)."""
    from catalogue.signals import NEW_CACHE_KEY

    def build():
        rows = in_stock_offers(list(out_now_queryset().prefetch_related(offers.buyable_prefetch())
                                    .order_by(*DROPS_ORDER)[:10]))
        for product in rows:
            product.best_offer = product.offers[0] if product.offers else None
        return rows

    return listcache.get_or_build(NEW_CACHE_KEY, build, fresh=fresh)


COMING_SOON_ON_HOME = 3   # the home page is the money page: only sets a visitor can pre-order now, and few


def coming_soon_rows(game=None):
    """Announced sets still to come, soonest first: dated today or later, or undated with a shop taking
    pre-orders and none selling it from stock, since an undated set a shop already sells is out. Each
    carries how many shops take pre-orders and the offer its row leads with (``best_*``): the cheapest
    pre-order, or when no shop takes pre-orders the cheapest shop already selling it from stock (a UK street
    date can come before the published one), so a row never says no pre-orders while a shop is selling it.
    The row's button goes to that listing through /go/.

    Only a current offer at a shop counts: active, checked within the stale window, its price not kept out,
    and never eBay or Amazon, whose pre-orders are resellers' guesses. The cheapest is a confirmed delivered
    price when any shop has one, else an item price shown as plus delivery, the order every list uses.

    Five queries, each read once through: the pre-orders by set, the sets, which undated ones a shop sells from
    stock, which are plainly old, and the offers of the sets left. Until 16 Dec 2026 it was one query that asked eleven questions of every
    listing for every set, 54 seconds on a copy of half the catalogue, and it ran once for the site and once for
    each game whenever the page lists were built: the owner's server spent 47% of its processors on scheduled
    jobs and the reader was held ("scheduled work is starving reader").
    """
    from catalogue.pricing import MARKETPLACES

    # A product with its own later date is not part of the set's drop (catalogue.drops.in_drop), so its
    # pre-order neither makes the set's price nor keeps a released set listed here, as on the drops page.
    in_drop = (Q(product__release_date__isnull=True) | Q(product__product_set__release_date__isnull=True)
               | Q(product__release_date__lte=F("product__product_set__release_date")))
    current = Listing.objects.filter(
        in_drop, fresh_listing(), product__product_set__isnull=False, product__is_active=True, is_active=True,
        retailer__is_active=True, sanity__in=Listing.COUNTED,
    ).exclude(retailer__source_type__in=MARKETPLACES)
    if game is not None:
        current = current.filter(product__product_set__game=game)
    preorder_counts = dict(
        current.filter(availability=Listing.Availability.PREORDER).order_by()
        .values_list("product__product_set_id").annotate(shops=Count("retailer", distinct=True)))
    # A set sold only at events or direct by the publisher is never coming soon to a UK shop.
    sets = ProductSet.objects.filter(game__is_active=True, not_in_shops=False)
    if game is not None:
        sets = sets.filter(game=game)
    today = timezone.localdate()
    rows = list(
        sets.select_related("game")
        .filter(Q(release_date__gte=today) | Q(release_date__isnull=True, pk__in=list(preorder_counts)))
        .order_by(F("release_date").asc(nulls_last=True), "name"))
    undated = [row.pk for row in rows if row.release_date is None]
    sold = set(current.filter(availability=Listing.Availability.IN_STOCK, product__product_set_id__in=undated)
               .order_by().values_list("product__product_set_id", flat=True).distinct()) if undated else set()
    # And the ones a shop was seen selling before, sold out since (drops.sold_before), or plainly old (drops.long_out),
    # and sports cards' (named by season, never announced with a day): an old set is not coming soon, as on the
    # Drops page.
    from catalogue.drops import long_out, sold_before
    from catalogue.sports import GAME as SPORTS_GAME

    sold |= sold_before(pk for pk in undated if pk not in sold)
    sold |= {row.pk for row in rows if row.release_date is None and row.game.slug == SPORTS_GAME}
    sold |= long_out(pk for pk in undated if pk not in sold)
    rows = [row for row in rows if row.pk not in sold]
    best = {}
    offers_of = (
        current.filter(availability__in=Listing.BUYABLE, product__product_set_id__in=[row.pk for row in rows])
        .order_by().values_list("product__product_set_id", "availability", "delivery_known", "delivered_price", "price",
                                "pk", "product__slug", "product__product_type", "product__name", "retailer__name",
                                "last_checked")) if rows else ()
    in_stock = set()
    for set_id, availability, known, delivered, price, pk, slug, kind, name, shop, checked in offers_of:
        if availability == Listing.Availability.IN_STOCK:
            in_stock.add(set_id)
        shown = delivered if known else price
        # A pre-order before a shop selling from stock, then a confirmed delivered price, then the cheapest.
        place = (availability != Listing.Availability.PREORDER, not known, shown, pk)
        if set_id not in best or place < best[set_id][0]:
            best[set_id] = (place, pk, shown, known, slug, kind, name, shop, checked)
    for row in rows:
        row.preorder_count = preorder_counts.get(row.pk, 0)
        row.has_preorder = bool(row.preorder_count)
        row.in_stock = row.pk in in_stock
        _place, row.best_id, row.best_price, row.best_known, row.best_slug, row.best_type, row.best_product, \
            row.best_shop, row.best_checked = best.get(row.pk) or (None,) * 9
    return rows


def coming_soon_sets(game=None, limit=8, fresh=False):
    """Sets still to come, soonest first, for the New page (limit None), a game page or the home page.

    Cached with the other lists under 'web:coming-soon:v2', or ':<game>' for one game's (web.listcache), so
    every clear_list_caches marks them stale. A game's list is that game's rows of the whole list, so building
    every game's costs no query beyond the whole list's.
    """
    from catalogue.signals import COMING_SOON_CACHE_KEY

    if game is None:
        rows = listcache.get_or_build(COMING_SOON_CACHE_KEY, coming_soon_rows, fresh=fresh)
    else:
        rows = listcache.get_or_build(
            f"{COMING_SOON_CACHE_KEY}:{game.slug}",
            lambda: [row for row in coming_soon_sets(limit=None) if row.game_id == game.pk], fresh=fresh)
    return rows if limit is None else rows[:limit]


COMING_SOON_RENDERED = 8   # rendered on the home page; the first COMING_SOON_ON_HOME show, the rest wait hidden


def home_coming_soon(fresh=False):
    """The home page's Coming soon rows: sets a visitor can pre-order now, most popular first
    (catalogue.popularity), COMING_SOON_RENDERED of them. Without script the first COMING_SOON_ON_HOME show;
    interest.js may bring the visitor's own games forward from the rest, in the browser only. Cached with the
    other lists, so the order is the same for everyone and costs one query a cache fill."""
    from catalogue.popularity import rank_sets
    from catalogue.signals import HOME_DROPS_CACHE_KEY

    def build():
        return rank_sets([row for row in coming_soon_sets(limit=None) if row.preorder_count])[:COMING_SOON_RENDERED]

    return listcache.get_or_build(HOME_DROPS_CACHE_KEY, build, fresh=fresh)


def interest_lexicon(games):
    """[[slug, words...], ...] for interest.js: each game's name, short name and search aliases, so a recent
    search or a viewed product's name can be matched to its game in the browser."""
    lexicon = []
    for game in games:
        words = [game.name, game.short_name, *game.search_words()]
        lexicon.append([game.slug, *dict.fromkeys(w.strip().lower() for w in words if w.strip())])
    return lexicon


def date_source_label(product_set):
    """Where a set's date came from, for 'Date from ...': a release source's name, or nothing when the
    owner set it, it predates the sources, or the source is a shop's title. Exclamation marks in a
    source's name are left out, as everywhere in the site's wording."""
    from catalogue.releases import BY_NAME

    source = BY_NAME.get(product_set.release_date_source)
    return source.label.replace("!", "") if source else ""


# The old Latest drops page's filters, carried over when /new/ sends a visitor to Out now.
NEW_PAGE_PARAMS = ("game", "type", "price", "lang", "sort", "compared", "in_stock", "page")


@require_safe
def latest_drops(request):
    """/new/ was the Latest drops page. It is now Out now on the drops page: a permanent redirect, so search
    engines move the old address's standing over. A bare /new/ goes to /drops/ itself; one with filters to Out
    now with those filters kept."""
    params = request.GET.copy()
    for name in list(params):
        if name not in NEW_PAGE_PARAMS:
            del params[name]
    target = reverse("web:drops")
    if params:
        params["show"] = "out"
        target += "?" + params.urlencode()
    return HttpResponsePermanentRedirect(target)


def home_types():
    """Every product type with products, most first, for the Browse by product tiles: (code, label, count, cover),
    the cover being a real product of that type to picture it (type_covers), or None. Two queries, and one more
    at most hourly. The owner, 28 Oct 2026: the tiles looked boring, and should show all the types."""
    rows = (
        Product.objects.active().exclude(product_type=Product.Type.OTHER)
        .values("product_type").annotate(n=Count("id")).order_by("-n", "product_type")
    )
    picks = type_covers()
    covers = Product.objects.active().in_bulk(list(picks.values())) if picks else {}
    if len(covers) < len(set(picks.values())):
        # A product chosen within the hour has gone (merged, switched off): choose again rather than show a gap.
        picks = type_covers(fresh=True)
        covers = Product.objects.active().in_bulk(list(picks.values())) if picks else {}
    return [(row["product_type"], type_label(None, row["product_type"]), row["n"],
             covers.get(picks.get(row["product_type"]))) for row in rows]


TYPE_COVERS_KEY = "web:home-type-covers:v1"
TYPE_COVERS_SECONDS = 60 * 60


def type_covers(fresh=False):
    """{product type: the product of that type with a picture that the most UK shops list now}, as pks: the
    product a shopper is likeliest to know, so its tile looks like what it leads to. Chosen at most hourly, or
    now when ``fresh``."""
    from django.core.cache import cache
    from django.db.models import Window
    from django.db.models.functions import RowNumber

    picks = None if fresh else cache.get(TYPE_COVERS_KEY)
    if not picks:   # none chosen yet, or none had a picture: look again rather than keep an empty choice
        shops = (Listing.objects.current().exclude(sanity=Listing.Sanity.EXCLUDED)
                 .exclude(retailer__source_type__in=pricing.MARKETPLACES).filter(product=OuterRef("pk")).order_by()
                 .values("product").annotate(n=Count("retailer", distinct=True)).values("n"))
        rows = (
            Product.objects.active().exclude(product_type=Product.Type.OTHER).exclude(image="", image_url="")
            .annotate(shops=Coalesce(Subquery(shops), 0))
            .annotate(rank=Window(RowNumber(), partition_by=[F("product_type")], order_by=[F("shops").desc(), F("pk").desc()]))
            .filter(rank=1).values_list("product_type", "pk")
        )
        picks = dict(rows)
        cache.set(TYPE_COVERS_KEY, picks, TYPE_COVERS_SECONDS)
    return picks


# The kinds of product whose box art says most about a game, best first, for its tile on the home page.
COVER_TYPES = ["booster_box", "elite_trainer_box", "collector_booster_box", "bundle", "collection_box", "booster_pack"]


def game_covers(games):
    """Attach ``cover`` to each game: its newest boxed product with a picture, for the game's tile. Two queries."""
    rank = Case(*[When(product_type=kind, then=Value(i)) for i, kind in enumerate(COVER_TYPES)],
                default=Value(len(COVER_TYPES)), output_field=IntegerField())
    newest_with_art = (
        Product.objects.filter(game=OuterRef("pk"), is_active=True).exclude(image="", image_url="")
        .annotate(kind_rank=rank, out=Coalesce("release_date", "product_set__release_date"))
        .order_by("kind_rank", F("out").desc(nulls_last=True), "-created_at")
        .values("pk")[:1]
    )
    ids = dict(Game.objects.filter(pk__in=[g.pk for g in games]).annotate(cover=Subquery(newest_with_art))
               .values_list("pk", "cover"))
    covers = Product.objects.in_bulk([pk for pk in ids.values() if pk])
    for game in games:
        game.cover = covers.get(ids.get(game.pk))
    return games


@require_safe
@cached_page(period=MONEY_SECONDS)
def home(request):
    """The money page kept short: search, the games, the visitor's own picks, deals worth having and new
    releases. Savings, price drops, restocks and trending live on the Deals page; every set on Games. While the
    owner's switch is on (web/look.py), the feed instead (feed_home), or the compact layout (web/compact.py)."""
    if look.compact_for_request(request):
        return compact.home(request, {
            "picks": rips_picks.current(),
            "partners": partners.current(),
            "meta_full_title": text(request, "meta.home.title", site_name=settings.RIPRAPTOR_SITE_NAME),
            "canonical_url": request.build_absolute_uri("/"),
            "structured_json": ld_json(site_json(request)),
        })
    if look.for_request(request):
        return feed_home(request)
    games = list(
        Game.objects.filter(is_active=True)
        .annotate(product_count=Count("products", filter=Q(products__is_active=True)))
        .filter(product_count__gt=0)
        .order_by("-product_count", "name")
    )
    rank = {slug: i for i, slug in enumerate(PINNED_GAMES)}
    games.sort(key=lambda g: (rank.get(g.slug, len(PINNED_GAMES)), -g.product_count, g.name))
    game_covers(games)
    candidates = shared_candidates()   # read only if a list has to be built, and then once for both
    best, best_spares = home_best(candidates=candidates)
    featured, _, featured_spares = home_lists(candidates=candidates)
    # A deal shown in the first row is not repeated in Rip's Deals.
    first = {product.pk for product, _ in best}
    featured = [row for row in featured if row[0].pk not in first]
    featured_spares = [row for row in featured_spares if row[0].pk not in first]
    return render(
        request,
        "web/home.html",
        {
            "games": games,
            "product_types": home_types(),
            "shops_compared": pricing.shops_compared(),
            "picks": rips_picks.current(candidates=candidates),
            "best": best,
            "best_spares": best_spares,
            "featured": featured,
            "featured_spares": featured_spares,
            "featured_paying_only": FeaturedSettings.current().paying_only if featured else False,
            "latest": home_drops_new(),
            "coming_soon": home_coming_soon(),
            "coming_soon_shown": COMING_SOON_ON_HOME,
            "per_card": home_per_card(),
            "interest_games": interest_lexicon(games),
            # The partners' logos, read from the cache with no query (web/partners.py): no partners, no row.
            "partners": partners.current(),
            # Win a keyring: shown while the refer a friend offer is open, read from the cache with no query.
            "keyrings_left": referrals.keyrings_left(),
            "spotlight": drop_spotlight(request),
            "hide_header_search": True,
            "meta_full_title": text(
                request, "meta.home.title", site_name=settings.RIPRAPTOR_SITE_NAME
            ),
            "canonical_url": request.build_absolute_uri("/"),
            "structured_json": ld_json(site_json(request)),
        },
    )


def feed_home(request):
    """The home page as the feed (web/feed.py): the marketing team's design of 4 Nov 2026, while the owner's switch is
    on (web/look.py). The partners' row and the footer stay; the rest of the usual home page is the feed's. The
    header keeps its search box for wide screens; on a phone the dock at the foot has it."""
    return render(
        request,
        "web/home_feed.html",
        {
            "feed": feed.context(request),
            "picks": rips_picks.current(),
            "partners": partners.current(),
            "hide_header_search": False,
            "meta_full_title": text(request, "meta.home.title", site_name=settings.RIPRAPTOR_SITE_NAME),
            "canonical_url": request.build_absolute_uri("/"),
            "structured_json": ld_json(site_json(request)),
        },
    )


# Cheapest per card on the home page: how many. Ordering every priced product by its price per card reads them all, so
# the choice is a cached list like the home page's others (web.listcache, warmed by web.warming); the prices shown
# are always read fresh.
PER_CARD_ON_HOME = 8
PER_CARD_KEY = "home:per-card:v1"


def per_card_ids():
    """The products in stock with the cheapest price per card, cheapest first."""
    from catalogue.ordering import with_card_price

    ranked = (with_card_price(Product.objects.for_lists().in_stock().filter(CARDS_KNOWN))
              .filter(price_per_card__isnull=False).order_by("price_per_card", "pk"))
    return list(ranked.values_list("pk", flat=True)[:PER_CARD_ON_HOME])


def home_per_card(fresh=False):
    """[(product, summary)] for the home page's Cheapest per card row: in stock, cards counted, cheapest per card
    first. Two queries once the choice is cached. ``fresh`` chooses again in place (web.warming)."""
    ids = listcache.get_or_build(PER_CARD_KEY, per_card_ids, fresh=fresh)
    if not ids:
        return []
    found = {product.pk: product for product in
             Product.objects.for_lists().filter(pk__in=ids).prefetch_related(offers.buyable_prefetch())}
    rows = []
    for pk in ids:
        product = found.get(pk)
        summary = offers.summarise(product) if product is not None else None
        if summary is not None and delivered_card_price(summary.best, product) is not None:
            rows.append((product, summary))
    return rows


# The drop spotlight's pictures: the set's products a shop's picture is known for, the boxes first.
SPOTLIGHT_PICTURES = 4
SPOTLIGHT_TYPES = ["elite_trainer_box", "booster_box", "bundle", "collection_box", "collector_booster_box", "tin",
                   "gift_set", "deck", "booster_pack"]


# The series before a set's own name: "Mega Evolution—Delta Reign", "Pokémon TCG: Mega Evolution - Delta Reign".
SERIES_BREAK = re.compile(r"\s*(?:[—–:]|\s-\s)\s*")


def spotlight_name(name):
    """The set's own name for the drop spotlight's big capitals: "Delta Reign" from "Mega Evolution—Delta Reign",
    so the heading is short and carries no dash. A name with nothing after the break is kept whole."""
    last = SERIES_BREAK.split(name.strip())[-1].strip()
    return last or name


def drop_spotlight(request, today=None):
    """The home page's drop spotlight (DropSpotlight, chosen in admin; the owner, 31 Oct 2026: "advertise a feature
    for the upcoming Delta Reign drop ... so they can be ready in one tap"): the set's drop with its day and
    countdown, up to SPOTLIGHT_PICTURES of its products' pictures, and the steps to be ready: every alert, the
    Discord, pre-order or buy at a fair price, and the set's prices. None when no set is chosen or its drop is
    more than RECENT_DAYS past (drops.drop_queryset). A query for the row, and the drop's three."""
    from catalogue import drop_alerts
    from catalogue.drops import build, drop_queryset, in_drop

    today = today or timezone.localdate()
    row = DropSpotlight.current()
    if row.product_set_id is None:
        return None
    loaded = drop_queryset(today).filter(pk=row.product_set_id).first()
    if loaded is None:
        return None
    drop = drop_words(request, build(loaded, today), today)
    rank = {code: index for index, code in enumerate(SPOTLIGHT_TYPES)}
    products = [product for product in loaded.drop_products if in_drop(product, drop.day, drop.month)]
    pictured = sorted((product for product in products if product.image_src),
                      key=lambda product: (rank.get(product.product_type, len(rank)), product.name))
    # One box of each kind first, so a set with three Elite Trainer Boxes still shows its booster box.
    seen = set()
    first = [p for p in pictured if p.product_type not in seen and not seen.add(p.product_type)]
    pictured = first + [p for p in pictured if p not in first]
    stocked = [listing for product in products for listing in product.shop_offers
               if listing.availability == Listing.Availability.IN_STOCK]
    cheapest = min(stocked, key=lambda listing: (not listing.delivery_known, listing.shown_price), default=None)
    restocks = drop.day is not None
    return {
        "drop": drop,
        "set": loaded,
        "name": spotlight_name(loaded.name),
        "out": drop.day is not None and drop.day <= today,
        "pictures": pictured[:SPOTLIGHT_PICTURES],
        "discord": row.discord_invite,
        # Every alert can be asked for while the drop is to come or, with a day, while its restocks run.
        "can_ask": mail.enabled() and not drop.undated and drop_alerts.can_ask(loaded, restocks=restocks),
        "restocks": restocks,
        "restock_days": drop_alerts.RESTOCK_DAYS,
        "stock_shops": len({listing.retailer_id for listing in stocked}),
        "stock_from": cheapest,
        "stock_product": next((p for p in products if cheapest is not None and p.pk == cheapest.product_id), None),
    }


def search_path(query):
    """[(name, url)]: the game, set and type a search names (catalogue.search.understand), as links to the game's
    page, the set's page and that page with the type chosen. Only when it names a game and more: "pokemon delta reign
    etb" leads Pokémon / Delta Reign / ETBs; "pokemon" alone, nothing."""
    found = understand(query)
    game, product_set, kind = found["game"], found["set"], found["type"]
    if game is None:
        return []
    path = [(game["name"], game["url"])]
    if product_set is not None:
        path.append((product_set["name"], product_set["url"]))
    if kind:
        path.append((type_heading(kind), f"{(product_set or game)['url']}?{urlencode({'type': kind})}"))
    return path if len(path) > 1 else []


@require_safe
def search(request):
    """The list page: words searched, a type on its own, or a Christmas gift list. A gift list is the same for
    everyone, so it is served whole from the page cache like a game's page, and the reader builds the home page's
    ahead of a tap (web.pagecache.gift_paths). The owner, 4 Dec 2026, with a video of a tap on Under £10 that took
    three and a half seconds to answer: each tap sorted every product on the site, best value first, for 24 rows."""
    if gifts.is_list(request):
        return search_gift(request)
    if search_is_kept(request):
        return search_kept(request)
    return search_page(request)


# What Rip adds to a search's address (what he heard, was asked or saw, and whether the words missed): each such page
# is one visitor's own, so it is built for them and never kept.
RIPS_OWN = {"said", "asked", "seen", "missed", "photo"}


def search_is_kept(request):
    """Whether this search's page is kept whole like a game's (search_kept): the same for everyone who asks for the
    same words, type, filters and order. Never Rip's own lists, a page the browser fetched ahead (it carries no token
    to count the search with, so its copy would count nobody's), or the owner's, signed in to Admin, whose page links
    a missed barcode to Add a barcode. The owner's server log, 21 Dec 2026: 4.1 searches a minute, most by scripts,
    each built from nothing at 1.3 seconds, a third of all the website's time."""
    return (not RIPS_OWN & set(request.GET) and not clicks.prefetching(request)
            and settings.SESSION_COOKIE_NAME not in request.COOKIES)


# What a search's address may carry and still be only the words: the words, and the box they came from.
PLAIN_SEARCH = {"q", "via"}


def search_page(request):
    query = request.GET.get("q", "").strip()
    # A barcode that is one product's opens that product: someone who scans a box in a shop wants its prices, not a
    # list of one (the owner, 7 Dec 2026: "add a barcode scan button to the search"). Two products with it, or none,
    # are the list below.
    digits = codes.barcode(query)
    if digits and set(request.GET) <= PLAIN_SEARCH:
        found = codes.by_barcode(digits, Product.objects.active())
        if len(found) == 1:
            return HttpResponseRedirect(Product.objects.get(pk=found[0]).get_absolute_url())
    kind = request.GET.get("type", "")
    said = request.GET.get("said", "").strip()[:100]   # what the phone heard, when Rip read it
    asked = request.GET.get("asked", "").strip()[:300]   # what was typed to Rip's list builder
    # A character Rip saw in a photo, or was told, that no product is named after: this is its game's list
    # (rip_list.character_target), and the page says so.
    seen = " ".join(request.GET.get("seen", "").split())[:rip_list.SEEN_MAX] if not query else ""
    # A Christmas gift list (web/gifts.py): its tile's name, and under it what the list holds.
    gift = gifts.get(request.GET.get(gifts.PARAM)) if not query else None
    if query:
        heading = text(request, "browse.results.title", query=query)
    elif gift is not None:
        heading = text(request, f"home.gifts.{gift.word}.title")
    elif kind in Product.Type.values and kind != Product.Type.OTHER:
        # A type on its own (a type tile on the new home page opens one): the page is that type, not "All products".
        heading = type_heading(kind)
    else:
        heading = text(request, "browse.all.title")
    return _browse(
        request,
        {
            "heading": heading, "meta_title": heading, "noindex": True, "is_search": True, "said": said, "asked": asked,
            # The words typed into a search box matched no product, and these are what Rip found instead
            # (voice_search): the page says so, where it said only "Rip found these for" them.
            "asked_missed": bool(asked) and request.GET.get("missed") == "1",
            "seen": seen,
            # Rip read this off a photo (rip_list.found_target): the page offers the barcode, which is exact.
            "from_photo": bool(query) and request.GET.get("photo") == "1",
            **({"intro": text(request, f"home.gifts.{gift.word}.holds")} if gift is not None else {}),
            # A search box sent with nothing in it: the list is every product, and the page says why, where it gave
            # only the heap (the fix list, 15 Dec 2026: "empty search dumps 16,846 products").
            **({"intro": text(request, "browse.all.nothing_typed")}
               if "q" in request.GET and not query and set(request.GET) <= PLAIN_SEARCH else {}),
            # Where the products searched for live, game / set / type, as links (search_path).
            "search_path": search_path(query) if query else [],
            # The sort and filters fold under one button, as on a game's page, so the list is in reach on a phone.
            "fold_filters": True,
            # With the new home page on (web/look.py), a type's list leads with its tiles, the chosen one marked, so a
            # tap on a tile lands on results and not under them (web/feed.py).
            "feed": feed.context(request, kind=kind) if not query and look.for_request(request) and kind in feed.TYPE_LABELS
            else None,
        },
        base_queryset=Product.objects.for_lists(),
    )


# A gift list's page, kept whole by its address (web.pagecache) as a game's page is.
search_gift = cached_page(search_page)
# And a search's, since 21 Dec 2026 (search_is_kept): the page cache gives each visitor of the copy their own token
# for the search (pagecache.own_search), so searches are counted as before.
search_kept = cached_page(search_page)


def type_heading(kind):
    """A product type as a page heading: the short plural the new home page's tiles use ("Booster boxes", "ETBs"),
    else its plural, capitalised."""
    if kind in feed.TYPE_LABELS:
        return feed.TYPE_LABELS[kind]
    words = plural_words(None, [kind])
    word = words[0] if words else kind.replace("_", " ")
    return word[:1].upper() + word[1:]


@require_safe
def cheapest_per_card(request):
    """Cheapest per card: every sealed product in stock whose cards can be counted, ranked by its cheapest delivered
    price shared over them (the owner, 2 Nov 2026: "for those who just like ripping packs"), with the usual filters.
    The counts are the owner's figures or the ones shops' descriptions agree on (catalogue/contents.py)."""
    heading = text(request, "browse.percard.title")
    return _browse(
        request,
        {"heading": heading, "intro": text(request, "browse.percard.intro"), "per_card_page": True,
         "meta_title": text(request, "meta.percard.title"),
         "meta_description": text(request, "meta.percard.description"),
         "canonical_url": request.build_absolute_uri(reverse("web:per_card")),
         "structured_json": ld_json(breadcrumbs_json(request, [(heading, reverse("web:per_card"))]))},
        base_queryset=Product.objects.for_lists().in_stock().filter(CARDS_KNOWN),
        default_sort="card",
    )


# Sets listed under each game on the Games page, newest first; the rest are a tap away on the game's own page.
GAMES_PAGE_SETS = 8


@require_safe
@cached_page
def games(request):
    game_list = (
        Game.objects.filter(is_active=True)
        .annotate(product_count=Count("products", filter=Q(products__is_active=True)))
        .prefetch_related(
            Prefetch(
                "sets",
                # Newest first. Spelled out: a query with a count drops the model's own order.
                queryset=ProductSet.objects.annotate(
                    product_count=Count("products", filter=Q(products__is_active=True))
                ).filter(product_count__gt=0).order_by(F("release_date").desc(nulls_last=True), "name"),
            )
        )
    )
    heading = text(request, "browse.games.title")
    return render(
        request,
        "web/games.html",
        {"games": game_list, "heading": heading, "meta_title": heading, "sets_shown": GAMES_PAGE_SETS,
         "canonical_url": request.build_absolute_uri(reverse("web:games"))},
    )


def moved(request, target):
    """A permanent redirect to ``target`` with the request's query kept: an old address's standing in search
    engines moves to the new one, and a filtered list stays filtered."""
    query = request.META.get("QUERY_STRING", "")
    return HttpResponsePermanentRedirect(f"{target}?{query}" if query else target)


# The choices that make a game's page a filtered list: with any of them, the compact layout draws the usual list as rows
# rather than the game's sets.
COMPACT_LIST_PARAMS = ("type", "set", "lang", "sort", "page", "price", "compared", "tab", "in_stock", "rip", "great",
                       "sport", "maker", "sold")


def shared_for_game(name, build):
    """What every view of a game's page shares and works out over the whole game (its sets with their stock, its
    numbers), kept for as long as a page is (web.pagecache), so a set or a type picked on the page costs only its own
    list. Its row of sets offers every set, and each one's first tap built the game's figures afresh: about five
    seconds on the live site (the owner, 9 Nov 2026: "Ripraptor isn't working now"). The game's own page, which
    warm_pages builds every few minutes, fills them. Built each time while pages are not kept (the tests)."""
    seconds = pagecache.seconds()
    if seconds <= 0:
        return build()
    key = pagecache.key_for(f"game-shared/{name}")
    found = cache.get(key)
    if found is None:
        found = build()
        cache.set(key, found, seconds)
    return found


def game_stats(game):
    """The game's numbers (hubs.HubStats): products listed, in stock, the shops with one in stock, the cheapest. The
    one count its page's line, its search engine description, its questions and llms.txt all quote, so they agree
    (the owner, 9 Nov 2026: the description said 1,901 in stock at 101 shops and the page 535 at 130). Kept with the
    game's other figures (shared_for_game)."""
    return shared_for_game(f"stats/{game.pk}", lambda: hubs.hub_stats(game=game))


UNFILTERED = {"sort", "page", "tab", "pane"}   # what an address may ask for without changing which products are counted
GAME_COUNTS = "game-counts:"


def keep_counts(request, game, stats):
    """Keep the counts the game's own page shows (its address with nothing after it, the copy crawlers are served)
    for llms.txt (game_counts), as that page is built. Before, the copy was kept whenever the numbers were worked out,
    so a filtered list could change llms.txt while the game's page went on showing its earlier copy for up to five
    minutes (the search visibility check, 18 Nov 2026: llms.txt 1,907 in stock, the page 1,914). A tab's list
    (?pane=) has an address with something after it, so never keeps its empty figures."""
    if pagecache.on() and request.get_full_path() == game.get_absolute_url():
        cache.set(f"{GAME_COUNTS}{game.pk}", (stats.products, stats.in_stock, stats.stock_shops), None)


def game_counts(game):
    """(products listed, products in stock, UK shops with one in stock) as the game's own page shows them
    (keep_counts), for llms.txt: it lists every game, and working each one's numbers out afresh there took seconds a
    game on the live site. The kept copy has no end date and is written each time that page is built, every few
    minutes, so llms.txt says what the page says. Worked out here only before the page has been built, and while
    pages are not kept (the tests)."""
    found = cache.get(f"{GAME_COUNTS}{game.pk}") if pagecache.on() else None
    if found is None:
        stats = game_stats(game)
        found = (stats.products, stats.in_stock, stats.stock_shops)
    return found


def game_sets(game, lang):
    """{"sets": the game's sets with products in ``lang``, "products" and "stocked": {(set id, type): how many,
    in stock}, "demand": popularity.set_demand}, for the game page's row of sets in any type: one table each game
    and language, shared by every view of the page (shared_for_game). Five queries, however many sets."""
    def build():
        in_view = apply_languages(Product.objects.active().filter(game=game), [lang])
        grouped = ("product_set_id", "product_type")
        products = {(pk, kind): n for pk, kind, n in in_view.order_by().exclude(product_set=None).values_list(*grouped)
                    .annotate(n=Count("pk"))}
        stocked = {(pk, kind): n for pk, kind, n in in_view.in_stock().order_by().exclude(product_set=None)
                   .values_list(*grouped).annotate(n=Count("pk"))}
        ids = {pk for pk, _kind in products}
        return {"sets": list(ProductSet.objects.filter(pk__in=ids).select_related("game")), "products": products,
                "stocked": stocked, "demand": popularity.set_demand(ids)}

    return shared_for_game(f"sets/{game.pk}/{lang}", build)


@require_safe
@cached_page
def game_detail(request, game_slug):
    if sports.moved_from(game_slug):
        return moved(request, reverse("web:game", args=[sports.GAME]))   # /games/football/ is Sports cards now
    game = get_object_or_404(Game, slug=game_slug, is_active=True)
    return game_page(request, game)


def game_type_moved_to(request, game, asked):
    """Where a game's page with ?type= goes for good, the other choices kept: the game's page of that kind
    (web/type_pages.py), or with ?set= too the set's page of the kind (type_pages.set_kind_url), or the set's or the
    game's own page for every type or a kind with no products. The owner, 12 Dec 2026: "Redirect the old ?type=
    address to the clean one with a 301 ... Same pattern for every game and every product type"."""
    from web import type_pages

    params = request.GET.copy()
    params.pop("type", None)
    asked_set = params.pop("set", [""])[-1]
    product_set = ProductSet.objects.filter(game=game, slug=asked_set).first() if asked_set else None
    live = Product.objects.active()
    if product_set is not None:
        target = product_set.get_absolute_url()
        if asked in Product.Type.values and live.filter(product_set=product_set, product_type=asked).exists():
            target = type_pages.set_kind_url(product_set, asked, game.slug) or target
    elif asked == feed.ALL:
        target = type_pages.all_url(game)   # every type: the game's page of every product
    else:
        target = game.get_absolute_url()
        if asked in Product.Type.values and live.filter(game=game, product_type=asked).exists():
            target = type_pages.url_for(game, asked) or target
    return target + (f"?{params.urlencode()}" if params else "")


def game_page(request, game, type_code=None, page_number=None):
    """A game's page, or with ``type_code`` its page of one kind of product (web/type_pages.py, /games/<game>/<kind>/):
    the same list with the kind fixed, its own heading, title, description, line of figures, About and canonical
    address, and the game's sets that hold the kind. ``type_code`` feed.ALL is its list of every product
    (type_pages.all_url), page ``page_number`` of it from 2 on.
    """
    from web import type_pages

    if type_code == feed.ALL and page_number is None and request.GET.get("page") and set(request.GET) == {"page"}:
        # A later page of every product at its clean address, which search engines can follow.
        return HttpResponsePermanentRedirect(type_pages.all_url(game, request.GET["page"]))
    if type_code is None and "type" in request.GET:
        return HttpResponsePermanentRedirect(game_type_moved_to(request, game, request.GET.get("type", "")))
    # Only the page as people land on it needs the numbers and the sets: a tab's list fetched by script shows
    # none of them.
    pane = bool(request.GET.get("pane"))
    # The compact layout (web/compact.py): the game's sets as a list. A filtered address (a type, a set, a sort) is the
    # usual list, drawn as compact rows.
    if type_code is None and not pane and look.compact_for_request(request) and \
            not any(request.GET.get(name) for name in COMPACT_LIST_PARAMS):
        # Its written answer and questions (web/answers.py) quote the same counts as its description: one HubStats.
        words = hubs.Words(text, request)
        stats = game_stats(game)
        keep_counts(request, game, stats)
        facts = shared_for_game(f"answers/{game.pk}", lambda: answers.game_facts(game))
        meta_title, meta_description = hubs.game_meta(words, game, stats)
        page_url = request.build_absolute_uri(game.get_absolute_url())
        crumbs = breadcrumbs_json(request, [(game.name, game.get_absolute_url())], page_url=page_url)
        return compact.game_page(request, game, {
            "meta_title": meta_title, "meta_description": meta_description, "canonical_url": page_url,
        }, {"words": words, "stats": stats, "facts": facts, "crumbs": crumbs, "page_url": page_url})
    # The sets people want most this week, newest first when equal, each with how many of its products are in
    # stock: a set everyone is after shows even when it has none, so they can see it and look. Newest first,
    # spelled out: a distinct query keeps the model's order only by chance.
    # Only sets with products in the language and type in view: a Korean list offers only Korean sets, and
    # counts only Korean products in stock.
    in_view = apply_languages(Product.objects.active().filter(game=game), [request.GET.get("lang", "")])
    kind = type_code or request.GET.get("type", "")
    kind = kind if kind in Product.Type.values or kind == feed.ALL else ""
    if kind in Product.Type.values:
        in_view = in_view.filter(product_type=kind)
    # The set chosen (?set=, the picker on a type's list below): the list is that set's alone. A set with none of
    # the type in view is honoured all the same, so the chip says why the list is empty and clears it. A set on its
    # own (no type) is the whole set: the All types tile (feed.ALL).
    asked_set = request.GET.get("set", "")
    chosen_set = ProductSet.objects.filter(game=game, slug=asked_set).first() if asked_set else None
    if chosen_set is not None and not kind:
        kind = feed.ALL
    sets = []
    if not pane:
        lang = request.GET.get("lang", "")
        grid = game_sets(game, lang if lang in dict(LANGUAGES) else "")
        wanted = kind if kind in Product.Type.values else None
        # Each set's kinds, found once: looked for through every set's for each set, Pokémon's 2,050 sets took 6.7
        # million comparisons, two seconds before a page of one kind of its products could start (a speed review,
        # 19 Dec 2026).
        kinds_of = {}
        for (pk, product_type), n in grid["products"].items():
            kinds_of.setdefault(pk, []).append((product_type, n))
        for item in grid["sets"]:
            held = [(product_type, n) for product_type, n in kinds_of.get(item.pk, ())
                    if wanted is None or product_type == wanted]
            if not held:
                continue
            item.in_stock = sum(grid["stocked"].get((item.pk, product_type), 0) for product_type, _n in held)
            sets.append(item)
        # Undated sets (sports card lines) with the most in stock first, not by name; then the ones people want most
        # this week first (stable: newest first among equals).
        sets.sort(key=lambda item: item.name)
        sets.sort(key=lambda item: -item.in_stock)
        sets.sort(key=lambda item: item.release_date or date.min, reverse=True)
        sets.sort(key=lambda item: item.release_date is None)
        sets.sort(key=lambda item: -grid["demand"].get(item.pk, 0))
    feed_on = not pane and look.for_request(request)
    # The row of sets above the type tiles with the new home page on (feed_top.html): every set in the language and
    # type in view, the ones people want most first, each with how many of its products are in stock, as links to
    # this page that keep the other choices; the chosen set's chip clears it. The owner, 6 Nov 2026: "a dynamic way to
    # filter by collection without overwhelming the page", and 9 Nov 2026: "Pokemon tap, then collections, then type".
    set_options, set_clear_url = [], ""
    if feed_on:
        by_slug = {item.slug: item for item in sets}

        def set_link(slug):
            params = request.GET.copy()
            for name in ("page", "pane", "set"):
                params.pop(name, None)
            if slug and kind in Product.Type.values and slug in by_slug:
                # With a kind in view, the set's page of it: a clean address, never "?type=" (the owner, 12 Dec 2026).
                url = type_pages.set_kind_url(by_slug[slug], kind, game.slug)
                if url:
                    params.pop("type", None)
                    return url + (f"?{params.urlencode()}" if params else "")
            if slug:
                params["set"] = slug
            return "?" + params.urlencode()

        set_options = [{"name": item.name, "url": set_link(item.slug), "in_stock": item.in_stock} for item in sets]
        set_clear_url = set_link("")
    words = hubs.Words(text, request)
    faq = []
    if type_code == feed.ALL:
        # Every product of the game, at its own clean address (type_pages.all_url): its list is in the page itself, in
        # stock, then pre-orders, then the rest, with no stock tabs, so no product waits for a tap (the owner, 12 Dec
        # 2026: "Google needs to see those product links in the page HTML"), and its later pages at clean addresses.
        stats = hubs.HubStats() if pane else game_stats(game)
        meta_title, heading, meta_description = hubs.all_meta(words, game, stats, page=page_number or 1)
        page_path = type_pages.all_url(game, page_number)
        page_url = canonical_url = request.build_absolute_uri(page_path)
        crumbs = breadcrumbs_json(request, [(game.name, game.get_absolute_url()), (heading, type_pages.all_url(game))],
                                  page_url=page_url)
        intro, about = hubs.intro(words, stats, brief=True), hubs.about(words, stats, game)
        base = Product.objects.for_lists().filter(game=game).annotate(stock_rank=Case(
            When(stock_tab("in-stock"), then=Value(0)), When(stock_tab("pre-orders"), then=Value(1)),
            default=Value(2), output_field=IntegerField()))
    elif type_code:
        kinds = type_pages.search_words(game.slug, type_code)
        heading = type_pages.heading(game, type_code)
        stats = hubs.HubStats() if pane else shared_for_game(
            f"stats/{game.pk}/{type_code}", lambda: hubs.hub_stats(game=game, product_type=type_code))
        meta_title, meta_description = hubs.type_meta(words, game, kinds, stats)
        page_path = type_pages.url_for(game, type_code)
        page_url = canonical_url = request.build_absolute_uri(page_path)
        crumbs = breadcrumbs_json(request, [(game.name, game.get_absolute_url()), (heading, page_path)],
                                  page_url=page_url)
        intro, about = hubs.intro(words, stats, kinds=kinds, game=game), hubs.type_about(words, stats, game, kinds)
        base = Product.objects.for_lists().filter(game=game, product_type=type_code)
        # Its questions, every figure live (hubs.type_faq): the owner's Search Console plan, 10 Dec 2026.
        if not pane and stats.products:
            prices, checked, rrps = shared_for_game(f"typefaq/{game.pk}/{type_code}",
                                                    lambda: hubs.type_figures(game, type_code))
            faq = hubs.type_faq(words, game, kinds, stats, prices, checked, type_code, rrps)
    else:
        heading = game.name
        stats = hubs.HubStats() if pane else game_stats(game)
        keep_counts(request, game, stats)
        meta_title, meta_description = hubs.game_meta(words, game, stats)
        page_url = request.build_absolute_uri(game.get_absolute_url())
        # The game's list of one kind (?type=) is that kind's own page in search engines' eyes (web/type_pages.py).
        kind_path = type_pages.url_for(game, kind) if kind in Product.Type.values and chosen_set is None else ""
        canonical_url = request.build_absolute_uri(kind_path) if kind_path else page_url
        crumbs = breadcrumbs_json(request, [(game.name, game.get_absolute_url())], page_url=page_url)
        intro, about = hubs.intro(words, stats, brief=True), hubs.about(words, stats, game)
        base = Product.objects.for_lists().filter(game=game)
    # The owner's own words for the game's page or its page of one kind (content/category_text.py), under the
    # products: paragraphs after the About, questions after the page's own.
    owner = (category_text.for_page(game.pk, type_code or "")
             if not pane and type_code != feed.ALL and chosen_set is None else None)
    if owner:
        faq = list(faq or []) + owner["questions"]
    return _browse(
        request,
        {
            "heading": heading,
            "game": game,
            "type_page": bool(type_code),
            # Its type tiles link each kind's own page (compact.list_tiles), not this page with ?type=.
            "kind_pages": True,
            "faq": faq,
            "owner_text": owner["paragraphs"] if owner else [],
            # The seasonal Black Friday banner leads to the game's own Black Friday page (web/black_friday.py).
            "bf_game": None if type_code else game,
            "sets": sets[:GAME_PAGE_SETS],
            "more_sets": len(sets) > GAME_PAGE_SETS,
            "intro": intro,
            "about": about,
            "meta_title": meta_title,
            "meta_description": meta_description,
            "canonical_url": canonical_url,
            "coming_soon": coming_soon_sets(game),
            # With the new home page on (web/look.py), the game's page leads with the feed's top (web/feed.py).
            "feed": (feed.context(request, game, kind=kind, keep={"set": chosen_set.slug} if chosen_set else None,
                                  list_title=(chosen_set.name if chosen_set and kind == feed.ALL
                                              else heading if type_code else ""),
                                  product_set=chosen_set)
                     if feed_on else None),
            "chosen_set": chosen_set, "set_options": set_options, "set_clear_url": set_clear_url,
            "whole_game": chosen_set is None,   # its stock tabs count what its heading counts (browse_page)
            "sets_in_row": FEED_SETS,
            # The kind in view, for a desktop screen's row of sets to keep (compact.set_row): a type's own page, or ?type=.
            "desk_kind": type_code if type_code in Product.Type.values else (kind if kind in Product.Type.values else ""),
        },
        base_queryset=base,
        fixed_game=game,
        tabs=type_code != feed.ALL,
        default_ordering=ALL_ORDER if type_code == feed.ALL else None,
        page_number=page_number,
        page_url=(lambda number: type_pages.all_url(game, number)) if type_code == feed.ALL else None,
        narrow=(lambda products: products.filter(product_set=chosen_set)) if chosen_set else None,
        structured=lambda page, canonical: [crumbs] + ([hubs.item_list_json(
            request, page_url, meta_title, meta_description, crumbs["@id"], page.object_list,
        )] if canonical else []) + ([answers.faq_json(page_url, faq)] if canonical and faq else []),
    )


# A game's list of every product: in stock, then pre-orders, then the rest (the stock_rank game_page gives it), each
# newest first, as a game's list orders each stock tab.
ALL_ORDER = ["stock_rank", "has_price", F("release").desc(nulls_last=True), "name"]


@require_safe
@cached_page
def all_products_page(request, game_slug, page):
    """Page ``page`` of a game's list of every product, from 2 on, at /games/<game>/all-products/<page>/
    (type_pages.all_url). Page 1, or a choice made on a later page (a sort, a switch), is the list's own address."""
    from web import type_pages

    game = get_object_or_404(Game, slug=game_slug, is_active=True)
    if page < 2 or hub_choices(request) or "page" in request.GET:
        params = request.GET.copy()
        params.pop("page", None)
        return HttpResponsePermanentRedirect(type_pages.all_url(game) + (f"?{params.urlencode()}" if params else ""))
    if not Product.objects.active().filter(game=game).exists():
        raise Http404("No such page.")
    return game_page(request, game, type_code=feed.ALL, page_number=page)


def set_kind_page(request, game_slug, set_slug, kind_slug):
    """A set's page of one kind of product at /games/<game>/<set>/<kind>/ (web/type_pages.py set_kind_url), or None
    when the address is a product's: its second step is a kind of the game's (no query then, as a product's page is
    the money page), or names no set, or its last no kind. A set with none of the kind sends the address to the set's
    own page: no empty pages (the owner, 12 Dec 2026)."""
    from web import type_pages

    if type_pages.code_for(game_slug, set_slug):
        return None
    code = type_pages.code_for(game_slug, kind_slug)
    if code is None:
        return None
    product_set = (ProductSet.objects.select_related("game")
                   .filter(game__slug=game_slug, game__is_active=True, slug=set_slug).first())
    if product_set is None:
        return None
    if not Product.objects.active().filter(product_set=product_set, product_type=code).exists():
        return moved(request, product_set.get_absolute_url())
    return set_detail(request, game_slug, set_slug, type_code=code)


def type_moved_to(request, product_set, asked):
    """Where a set's page with ?type= goes for good (the owner, 12 Dec 2026: "Redirect the old ?type= address to the
    clean one with a 301"): its page of that kind, or the set's own page for every type or a kind it does not hold,
    the other choices kept."""
    from web import type_pages

    params = request.GET.copy()
    params.pop("type", None)
    target = product_set.get_absolute_url()
    if asked in Product.Type.values and Product.objects.active().filter(product_set=product_set,
                                                                        product_type=asked).exists():
        target = type_pages.set_kind_url(product_set, asked) or target
    return target + (f"?{params.urlencode()}" if params else "")


@require_safe
@cached_page
def set_detail(request, game_slug, set_slug, type_code=None):
    """A set's page, or with ``type_code`` its page of one kind of product (set_kind_page): the same list with the kind
    fixed, its own heading, title, description and canonical address."""
    from web import type_pages

    if sports.moved_from(game_slug):
        return moved(request, reverse("web:set", args=[sports.GAME, set_slug]))
    product_set = (ProductSet.objects.select_related("game")
                   .filter(game__slug=game_slug, game__is_active=True, slug=set_slug).first())
    if product_set is None:
        # A game's page of one kind of product (web/type_pages.py) shares the shape of a set's address; a set with the
        # same slug wins.
        game = Game.objects.filter(slug=game_slug, is_active=True).first()
        if game is not None and set_slug == type_pages.ALL_SLUG and Product.objects.active().filter(game=game).exists():
            return game_page(request, game, type_code=feed.ALL)   # every product of the game
        code = type_pages.code_for(game_slug, set_slug) if game is not None else None
        if code and Product.objects.active().filter(game=game, product_type=code).exists():
            return game_page(request, game, type_code=code)
        raise Http404("No such set.")
    if type_code is None and "type" in request.GET:
        return HttpResponsePermanentRedirect(type_moved_to(request, product_set, request.GET.get("type", "")))
    game = product_set.game
    # A set still to come says when it is out and who said so; an undated one says so only while shops take
    # pre-orders, since an old set entered without a date is not still to come.
    upcoming = any(row.pk == product_set.pk for row in coming_soon_sets(game, limit=None))
    words = hubs.Words(text, request)
    scope = {"product_set": product_set, **({"product_type": type_code} if type_code else {})}
    stats = hubs.HubStats() if request.GET.get("pane") else hubs.hub_stats(**scope)
    out_later = bool(product_set.release_date and product_set.release_date >= timezone.localdate())
    release_shown = short_date(product_set.release_date) if out_later else ""
    meta_title, meta_description = hubs.set_meta(words, product_set, stats, upcoming, date=release_shown)
    heading = product_set.name
    if type_code:
        kinds = type_pages.search_words(game.slug, type_code)
        meta_title, heading, meta_description = hubs.set_kind_meta(words, product_set, kinds, stats)
    # A set's page of one kind with a product or two says little its set's page and the products' own do not, so it
    # asks search engines not to list it and to follow its links (Search Console, 29 Dec 2026: Google kept under half
    # the addresses it knew and dropped the main category pages; about 2,000 of these were in the sitemap). A kind
    # that is all the set holds is the set's own page, and is listed.
    thin = bool(type_code and not request.GET.get("pane") and stats.products < type_pages.PAGE_LEAST
                and type_pages.set_kind_url(product_set, type_code, game.slug) != product_set.get_absolute_url())
    # The line under the heading gives the release date, or says there is none yet, for a set still to come.
    intro_date = release_shown if upcoming else ""
    undated = upcoming and product_set.release_date is None
    date_source = date_source_label(product_set) if upcoming else ""
    facts = set_facts(request, product_set, upcoming, out_later, date_source,
                      dated_above=hubs.intro_gives_date(stats, date=intro_date, undated=undated))
    page_path = type_pages.set_kind_url(product_set, type_code, game.slug) if type_code else product_set.get_absolute_url()
    page_url = request.build_absolute_uri(page_path)
    trail = [(game.name, game.get_absolute_url()), (product_set.name, product_set.get_absolute_url())]
    if type_code and page_path != product_set.get_absolute_url():   # a kind that is all the set holds is the set's page
        trail.append((heading, page_path))
    crumbs = breadcrumbs_json(request, trail, page_url=page_url)
    # A released set nobody has in stock or on pre-order: the closest products that are in stock, so a visitor
    # hunting it has somewhere to go.
    instead = []
    if stats.products and not stats.in_stock and not stats.preorder and not upcoming:
        instead = picks.instead(list(Product.objects.active().filter(product_set=product_set)[:SET_INSTEAD_FROM]))
    # The compact layout (web/compact.py): the set's products as rows under its types. Another choice (a sort, a
    # language) is the usual list, drawn as compact rows.
    if (look.compact_for_request(request) and not request.GET.get("pane")
            and not any(request.GET.get(name) for name in COMPACT_LIST_PARAMS
                        if name not in ("type", "in_stock", "rip", "great"))):
        # The whole set says what it holds in a sentence or two, from the same numbers as its description
        # (hubs.intro), and names its products for search engines (an ItemList).
        return compact.set_page(request, product_set, {
            "meta_title": meta_title, "meta_description": meta_description, "canonical_url": page_url,
            "set_facts": facts, "set_upcoming": upcoming, "instead": instead, "set_heading": heading, "noindex": thin,
            **top_cards_context(product_set=product_set),
        }, {"intro": hubs.intro(words, stats, date=intro_date, undated=undated), "crumbs": crumbs, "page_url": page_url},
            chosen=type_code or "")
    return _browse(
        request,
        {
            "heading": heading,
            "game": game,
            "product_set": product_set,
            "type_chosen": type_code or "",
            "set_upcoming": upcoming,
            "set_facts": facts,
            "instead": instead,
            # One short line, and the cheapest in stock as a small card of its own rather than a second sentence.
            "intro": hubs.intro(words, stats, date=intro_date, undated=undated, brief=True),
            "about": hubs.about(words, stats, game, product_set),
            "cheapest_card": stats.cheapest if stats.in_stock else None,
            # The set's types as a row of links, so a type is one tap from the set (set_types).
            "type_nav": [] if request.GET.get("pane") else set_types(request, product_set, type_code or ""),
            "meta_title": meta_title,
            "meta_description": meta_description,
            "canonical_url": page_url,
            "noindex": thin,
        },
        base_queryset=Product.objects.for_lists().filter(**scope),
        fixed_game=game,
        tabs=True,
        structured=lambda page, canonical: [crumbs] + ([hubs.item_list_json(
            request, page_url, meta_title, meta_description, crumbs["@id"], page.object_list,
        )] if canonical else []),
    )


def set_facts(request, product_set, upcoming, out_later, date_source, dated_above=False):
    """The small print under a set page's heading, in order: its code; for a set sold only at events or by
    the publisher its date and that it is not in UK shops; for a set still to come its date (or that none is
    announced) unless the line above gives it (``dated_above``), and where the date came from; otherwise
    when it was released."""
    facts = [product_set.code] if product_set.code else []
    day = short_date(product_set.release_date) if product_set.release_date else ""
    if product_set.not_in_shops:
        if day:
            facts.append(text(request, "new.coming_soon.out" if out_later else "browse.set.released", date=day))
        facts.append(text(request, "browse.set.not_in_shops"))
    elif upcoming:
        if not dated_above:
            facts.append(text(request, "new.coming_soon.out", date=day) if day else text(request, "new.coming_soon.tbc"))
        if day and date_source:
            facts.append(text(request, "new.coming_soon.source", source=date_source))
    elif day:
        facts.append(text(request, "browse.set.released", date=day))
    return facts


# JSON inside <script>: "<", ">" and "&" as \u escapes, so a name holding "</script>" (from a shop's title or
# the owner's spreadsheet) cannot end the block and run as script. JSON-LD readers decode them as the characters.
SCRIPT_ESCAPES = {ord("<"): "\\u003c", ord(">"): "\\u003e", ord("&"): "\\u0026"}


TRACKING = ("gclid", "fbclid")


def hub_choices(request):
    """The choices in a list's address besides its page and tab: tracking parameters do not count."""
    return {key: value for key, value in request.GET.items()
            if value and key not in ("page", "tab") and not key.startswith("utm_") and key not in TRACKING}


def hub_is_canonical(request, page, opening=STOCK_TABS[0][0], clean_page=False):
    """Whether a game or set page is shown as its canonical address names it: the first page of the tab it
    opens on (``opening``, the first with products) with no filters, or a page whose own clean address names it
    (``clean_page``, a game's list of every product from page 2). Only that view describes the page in
    structured data, since every other view shares its canonical address and @id but lists other products.
    Tracking parameters do not count."""
    return ((page.number == 1 or clean_page) and not hub_choices(request)
            and request.GET.get("tab", "") in ("", opening))


def ld_json(data):
    """``data`` as JSON safe to put inside a <script type="application/ld+json"> block."""
    return json.dumps(data).translate(SCRIPT_ESCAPES)


def breadcrumbs_json(request, crumbs, page_url=None):
    """schema.org BreadcrumbList for [(name, path), ...]. With ``page_url`` it carries an @id (the page's address
    and #breadcrumb), so the page's own WebPage block can point at it."""
    data = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i + 1, "name": name, "item": request.build_absolute_uri(path)}
            for i, (name, path) in enumerate(crumbs)
        ],
    }
    if page_url:
        data = {"@context": data["@context"], "@type": data["@type"], "@id": page_url + "#breadcrumb",
                "itemListElement": data["itemListElement"]}
    return data


# The site's own social accounts, as linked in the footer.
SOCIAL_PROFILES = (
    "https://www.instagram.com/ripraptor_uk/",
    "https://www.facebook.com/profile.php?id=61595165932722",
    "https://www.tiktok.com/@ripraptoruk",
    "https://linktr.ee/Ripraptor",
)


def site_json(request):
    """schema.org WebSite and Organization, with the site search for search engines."""
    home = request.build_absolute_uri("/")
    return [
        {
            "@context": "https://schema.org",
            "@type": "WebSite",
            "@id": home + "#website",
            "name": settings.RIPRAPTOR_SITE_NAME,
            "url": home,
            "description": text(request, "meta.default.description"),
            "potentialAction": {
                "@type": "SearchAction",
                "target": {"@type": "EntryPoint", "urlTemplate": home + "search/?q={query}"},
                "query-input": "required name=query",
            },
        },
        {
            "@context": "https://schema.org",
            "@type": "Organization",
            "@id": home + "#organization",
            "name": settings.RIPRAPTOR_SITE_NAME,
            "url": home,
            "description": text(request, "meta.default.description"),
            "logo": request.build_absolute_uri(static("img/logo.png")),
            "sameAs": list(SOCIAL_PROFILES),
        },
    ]


def search_words(product):
    """What a person would type to find the product: the game first unless the name already says it."""
    game = product.game.display_short
    first = game.lower().split()[0] if game else ""
    return product.name if not first or first in product.name.lower() else f"{game} {product.name}"


# An Amazon product id (ASIN): ten capital letters and digits.
ASIN = re.compile(r"^[A-Z0-9]{10}$")


def amazon_search_url(product, listings):
    """A tagged Amazon link for the product, or None when we have no tag: its own page on Amazon when we know its
    Amazon product id (Product.amazon_asin, which the Amazon reader finds and the owner can type in Admin), else a
    search, which loses people (the owner, 16 Nov 2026). The page shows Amazon's own price instead when we hold a
    current one (amazon_offer)."""
    tag = settings.RIPRAPTOR_AMAZON_PARTNER_TAG
    if not tag:
        return None
    asin = (product.amazon_asin or "").strip().upper()
    if ASIN.match(asin):
        return f"https://www.amazon.co.uk/dp/{asin}?{urlencode({'tag': tag})}"
    query = urlencode({"k": search_words(product), "tag": tag})
    return f"https://www.amazon.co.uk/s?{query}"


# eBay Partner Network's UK rotation id, as in the site's own tracked eBay links.
EBAY_UK_ROTATION = "710-53481-19255-0"


def ebay_search_url(product, listings):
    """A tagged eBay UK search for new, buy-it-now listings of the product, or None.

    Only when eBay has no in-stock listing we already show, since then the
    real eBay price is in the comparison already.
    """
    campaign = settings.RIPRAPTOR_EBAY_CAMPAIGN_ID
    if not campaign or any(
        row.retailer.source_type == Retailer.Source.EBAY and row.is_buyable for row in listings
    ):
        return None
    query = urlencode({
        "_nkw": search_words(product), "LH_BIN": "1", "LH_ItemCondition": "1000", "LH_PrefLoc": "1",
        "mkevt": "1", "mkcid": "1", "mkrid": EBAY_UK_ROTATION, "campid": campaign, "toolid": "10001",
    })
    return f"https://www.ebay.co.uk/sch/i.html?{query}"


MARKET_SEARCHES = {"amazon": amazon_search_url, "ebay": ebay_search_url}


def amazon_offer(rows):
    """The product's Amazon offer for its page, or None: in stock or on pre-order, or sold by invitation only (its
    row then says Invite only, as Amazon's page does), and checked within RIPRAPTOR_AMAZON_SHOW_HOURS, as Amazon's
    rules ask. One that can be bought comes first. On the product page it sits in the price list like any shop's
    and can lead the price box (the owner, 29 Nov 2026: "treat Amazon like everybody else, except it gets its own
    button"), with Amazon's time and notice beside its price. Lists, the record and alerts leave it out
    (models.fresh), as Amazon forbids price tracking and alerts. Rip's Picks, with the notice under the row, is the one
    other place it shows (web.rips_picks.with_amazon; the owner, 28 Dec 2026)."""
    since = amazon_shown_cutoff()
    shown = [row for row in rows
             if (row.availability in Listing.BUYABLE or row.closed_why == Listing.Closed.INVITE)
             and row.last_checked >= since and row.sanity != Listing.Sanity.EXCLUDED]
    return min(shown, key=lambda row: (row.availability not in Listing.BUYABLE, row.delivered_price), default=None)


def search_link(product, market, tracked, button=None):
    """Our address for a marketplace search button, or None when the button is not shown. ``button`` names where the
    link is (OutboundClick.Button), so the clicks say which place works; the market's own name otherwise."""
    return f'{reverse("web:go_search", args=[product.slug, market])}?b={button or market}' if tracked else None


def product_gone(request, gone):
    """410 Gone for a product page tidy_catalogue took down: search engines drop it quickly, and a visitor
    gets its set and game, while they are on the site, and the search box."""
    game = gone.game if gone.game.is_active else None
    product_set = gone.product_set if game is not None and gone.product_set_id else None
    heading = text(request, "errors.410.title", product=gone.name)
    return render(request, "web/product_gone.html", {
        "gone": gone, "gone_game": game, "gone_set": product_set, "heading": heading,
        "meta_title": heading, "noindex": True,
    }, status=410)


def product_held(request, product):
    """Not found (404) for a product on record but off the site for now: waiting for Claude's check or the owner's
    (new_pages), or its game switched off. Search engines are told it is not live, as before, and a visitor gets its
    name, why it is off, the closest products shops have in stock (picks.instead), its set and game while they are on
    the site, and the search box. The owner, 21 Dec 2026, of two products a list had shown that said a bare "Page not
    found" when tapped a few minutes later: "Why? Just randomly looking how many are like this"."""
    game_live = product.game.is_active
    game = product.game if game_live else None
    product_set = product.product_set if game_live and product.product_set_id else None
    heading = text(request, "errors.held.title", product=product.name)
    return render(request, "web/product_held.html", {
        "held": product, "held_game": game, "held_set": product_set, "game_off": not game_live,
        "instead": picks.instead([product]) if game_live else [],
        "heading": heading, "meta_title": heading, "noindex": True,
    }, status=404)


IN_STOCK_FIRST = {Listing.Availability.IN_STOCK: 0, Listing.Availability.PREORDER: 1}


def with_amazon_offer(listings):
    """A product's ``listings`` as its page compares them: every shop's, and Amazon's only when amazon_offer shows
    it (in stock, on pre-order or by invitation, checked within the hours Amazon allows)."""
    listings = list(listings)
    amazon = amazon_offer([row for row in listings if row.retailer.source_type == Retailer.Source.AMAZON])
    return [row for row in listings if row.retailer.source_type != Retailer.Source.AMAZON] + ([amazon] if amazon else [])


def buy_order(listings):
    """The buyable ``listings`` (each with its retailer) in the order a product page gives them: in stock first, then
    the cheapest delivered. The page leads with the cheapest shop that has the product now, as a card and a post do
    (in_stock_offers, share.post_lead), and a cheaper pre-order follows under its own label. The owner, 6 Nov 2026,
    after a card showing a shop's in-stock price opened a page leading with a cheaper pre-order: "I want to click the
    one I just clicked on, otherwise it's confusing." """
    return sorted(
        (listing for listing in listings if listing.is_buyable),
        key=lambda listing: (IN_STOCK_FIRST.get(listing.availability, 2), *offers.offer_order(listing),
                             listing.retailer.name),
    )


OFFER_AVAILABILITY = {
    Listing.Availability.IN_STOCK: "https://schema.org/InStock",
    Listing.Availability.PREORDER: "https://schema.org/PreOrder",
}


def offer_json(listing):
    """One shop's offer on a product page, for its structured data: the price the page shows, in pounds, whether it is
    in stock or a pre-order, new, and the shop by name. No address: the page's link to the shop goes through RipRaptor."""
    return {
        "@type": "Offer",
        "price": str(listing.shown_price),
        "priceCurrency": "GBP",
        "availability": OFFER_AVAILABILITY.get(listing.availability, "https://schema.org/InStock"),
        "itemCondition": "https://schema.org/NewCondition",
        "seller": {"@type": "Organization", "name": listing.retailer.name},
    }


def price_check(product, listings, cheapest, today):
    """The Price check a product page shows (fair_price.Verdict), or None: today's cheapest delivered price against
    our own daily record, which counts only UK shops (not eBay or Amazon searches). None without enough days, when the
    delivery cost is unknown, or when the cheapest price is doubtful: it may not be this product. Ask Rip is given the
    same (web/askrip.py), so what he says and the badge never differ."""
    uk_shops = len({listing.retailer_id for listing in listings if listing.sanity != Listing.Sanity.EXCLUDED
                    and listing.retailer.source_type not in pricing.MARKETPLACES})
    fair = (fair_price.verdict(product, cheapest.delivered_price, today, shops=uk_shops, item_price=cheapest.price)
            if cheapest and cheapest.delivery_known and cheapest.sanity != Listing.Sanity.DOUBTFUL else None)
    # The same for every shop, whether or not it pays a commission (the owner, 1 Dec 2026, after a review said
    # leaving High price off beside such shops "undermines user trust": "Show it for every shop").
    # Its lowest counts today too, as the price history does, so the two name the same day: today at or under the
    # record's lowest is the lowest, today. A review, 13 Nov 2026: "The page gives two different dates for the
    # £99.99 low: 12 Nov in the price check and 13 Nov in the price history".
    if fair is not None and fair.low is not None and fair.price <= fair.low:
        fair.low, fair.low_date = fair.price, today
    return fair


def lead_shop(slug):
    """The id of the shop a product's page leads with now, or None: for a view counted after the page was built
    (a page rendered ahead of a tap, note_api). One query."""
    listings = Listing.objects.filter(product__slug=slug, product__is_active=True).live().select_related("retailer")
    found = buy_order(with_amazon_offer(listings))
    return found[0].retailer_id if found else None


def switched_off(slug):
    """The product at ``slug`` when its page was switched off for good, to answer as a removed page does (410 Gone,
    with its set and game), or None. The audit of 17 Nov 2026: an address Google had shown answered a bare not found.
    A page whose first check is still open (new_pages: waiting for Claude, or for the owner) may yet go up, and a
    page on the site whose game is switched off is not gone, so both stay not found."""
    from catalogue.models import NewPage

    product = Product.objects.filter(slug=slug, is_active=False).select_related("game", "product_set__game").first()
    if product is None:
        return None
    waiting = NewPage.objects.filter(product=product, status__in=(NewPage.Status.WAITING, NewPage.Status.UNSURE)).exists()
    return None if waiting else product


# Products of the same set under a product page: other pages reach them through it, and a search engine reads the
# links as what the page is about (the owner's comparison of 4 Dec 2026: a competitor shows 12, we showed 6).
RELATED_MOST = 12


# The spans the price history chart can show (?history=): days back from today. "all" is every day on record.
HISTORY_SPANS = {"30": 30, "90": 90, "all": 3650}


@require_safe
def product_detail(request, slug, game=None, kind=None):
    """A product's page, at /games/<game>/<kind>/<product>/ (catalogue/product_urls.py). The address it had until
    4 Dec 2026, /products/<product>/, and one whose game or kind is no longer the product's (a product retyped) are
    sent on to it for good, what follows the "?" kept. The same shape of address is a set's page of one kind,
    /games/<game>/<set>/<kind>/ (set_kind_page), where its second step is a set's and not a kind's."""
    if game and kind:
        page = set_kind_page(request, game, kind, slug)
        if page is not None:
            return page
    product = (Product.objects.active().select_related("game", "product_set").with_pack_band().filter(slug=slug)
               .first())
    if product is not None and request.path != product.get_absolute_url():
        query = request.META.get("QUERY_STRING", "")
        return HttpResponsePermanentRedirect(product.get_absolute_url() + (f"?{query}" if query else ""))
    if product is None:
        alias = ProductAlias.objects.filter(slug=slug, product__is_active=True).select_related("product").first()
        if alias is not None:
            return HttpResponsePermanentRedirect(alias.product.get_absolute_url())
        gone = RemovedProduct.objects.filter(slug=slug).select_related("game", "product_set__game").first() \
            or switched_off(slug)
        if gone is not None:
            # The same product still listed under a longer name is where it went (web/old_addresses.py twin).
            from . import old_addresses

            live = old_addresses.gone_twin(slug, gone)
            if live:
                return HttpResponsePermanentRedirect(live)
            return product_gone(request, gone)
        held = Product.objects.filter(slug=slug).select_related("game", "product_set").first()
        if held is not None:
            return product_held(request, held)   # waiting for its first check, or its game off: it may yet go up here
        # No record of it at all: the live page its words name, else its kind's or game's (web/old_addresses.py).
        from . import old_addresses

        return HttpResponsePermanentRedirect(old_addresses.target(slug, game or "", kind or ""))
    listings = list(
        Listing.objects.filter(product=product)
        .live()
        .select_related("retailer")
        .order_by("-delivery_known", "delivered_price", "retailer__name")
    )
    # Amazon's offer is compared like any shop's, with Amazon's time and notice beside its price (amazon_offer).
    amazon_listing = amazon_offer([row for row in listings if row.retailer.source_type == Retailer.Source.AMAZON])
    # Without Amazon's own current price: a link to Amazon (its product page when we know it), from three places.
    amazon_link = None if amazon_listing else amazon_search_url(product, listings)
    listings = with_amazon_offer(listings)
    current = buy_order(listings)
    unavailable = [listing for listing in listings if not listing.is_buyable]   # Amazon's by invitation among them
    # Open draws at shops we read: listed with the prices under their own label, never as stock.
    lotteries = [
        listing for listing in unavailable
        if listing.availability == Listing.Availability.LOTTERY and listing.is_active and listing.retailer.is_active
        and not listing.is_stale and listing.sanity != Listing.Sanity.EXCLUDED
    ]
    invited = amazon_listing if amazon_listing is not None and not amazon_listing.is_buyable else None
    cheapest = current[0] if current else None
    # Nothing to buy now, but a UK shop had it when it was last read, too long ago to say it still does: the page says
    # that it does not know, not that it is sold out.
    unconfirmed = None if cheapest else max(
        (listing for listing in unavailable if listing.is_stale and listing.availability in Listing.BUYABLE
         and listing.retailer.closed_since is None and listing.sanity != Listing.Sanity.EXCLUDED
         and listing.retailer.source_type not in pricing.MARKETPLACES),
        key=lambda listing: listing.last_checked, default=None)
    # The shop the page leads with, its Buy now, counted with the view (web.middleware, insights.record_view).
    request.lead_shop = cheapest.retailer_id if cheapest else None
    # The cheapest pre-order under the lead's price, when the lead is in stock: the page then calls the lead the
    # cheapest in stock, not the cheapest, and the list says it is in stock first.
    cheaper_preorder = next((listing for listing in current if listing.availability == Listing.Availability.PREORDER
                             and offers.offer_order(listing) < offers.offer_order(cheapest)), None) if cheapest else None
    shop_count = len({listing.retailer_id for listing in current})
    # Every UK shop listing it, in stock or not: with one, its price has nothing to be compared with, so no
    # badge or Price check calls it a good one (offers.summarise, fair_price.verdict).
    shops_listing = len({listing.retailer_id for listing in listings if listing.sanity != Listing.Sanity.EXCLUDED})
    product.listing_count = shops_listing
    product.offers = current
    summary = offers.summarise(product, offers.week_low_map([product.pk]))

    in_stock_count = sum(1 for l in current if l.availability == Listing.Availability.IN_STOCK)
    preorder_count = sum(1 for l in current if l.availability == Listing.Availability.PREORDER)
    last_checked = max((l.last_checked for l in listings), default=None)
    if cheapest is None and last_checked is not None:
        # Sold out everywhere. A listing a shop no longer carries keeps the time it went (importers: the shop's read
        # finds nothing to update), so the page said "Last checked 23 Nov" of shops read that morning (the fix list,
        # 15 Dec 2026: "stale price not checked since 23 Nov under out of stock everywhere"). A shop read since, and
        # still without it, is a check: the time is the latest good read of a shop that lists it.
        reads = [l.retailer.last_ok_at for l in listings
                 if l.retailer.last_ok_at and l.retailer.source_type not in pricing.MARKETPLACES]
        last_checked = max([last_checked, *reads])
    alerts_preorder = alerts.preorder_alerts_on()
    alert_hides = Listing.BUYABLE if alerts_preorder else [Listing.Availability.IN_STOCK]
    # Once pre-order emails are on, a shop pre-order hides the form too: the alert would be sent at once.
    alerts_on = mail.enabled() and not any(
        l.availability in alert_hides and l.retailer.source_type not in alerts.MARKETPLACES for l in current
    )
    # What a price alert compares with (alerts.price_listing), from the listings already in hand.
    track_listing = min(
        (l for l in current if l.availability == Listing.Availability.IN_STOCK and l.delivery_known
         and l.retailer.source_type not in alerts.NOT_PRICE_ALERTED),
        key=lambda l: l.delivered_price, default=None,
    )

    today = timezone.localdate()
    # The chart's span: the usual 90 days, or 30 or everything on record when the address asks (?history=30, =all).
    # The links under the chart are plain ones, so the choice works without script (a test of the site, 15 Dec 2026:
    # "Price history no range controls, tooltip, axis dates, data table").
    span = request.GET.get("history", "")
    days = HISTORY_SPANS.get(span, settings.RIPRAPTOR_HISTORY_DAYS)
    chart = price_chart(pricing.history(product, days=days, today=today), days, today)
    history_spans = [
        {"key": key, "current": HISTORY_SPANS[key] == days,
         "url": f"{request.path}{'' if HISTORY_SPANS[key] == settings.RIPRAPTOR_HISTORY_DAYS else '?history=' + key}"
                "#history-title"}
        for key in HISTORY_SPANS
    ]
    month_ago = pricing.previous_price_map([product.pk], days=30, today=today).get(product.pk)
    last_known = None if cheapest else pricing.last_known_price(product)
    restocks = pricing.restock_summary(product) if listings else None
    fair = price_check(product, listings, cheapest, today)

    # Not out yet and nobody has it: dropping soon, not sold out (the owner, 17 Dec 2026: "Should be in a dropping
    # soon state where it still lists the products and then when drop day happens it changes to live").
    drops_on = product.drops_on(today) if not cheapest else None
    # Nothing to buy here: the closest products shops have in stock, so a visitor hunting a sold-out product
    # has somewhere to go. Not for one that is not out yet.
    instead = [] if cheapest or drops_on else picks.instead([product])

    related = []
    if product.product_set_id:
        related = list(
            Product.objects.for_lists()
            .filter(product_set_id=product.product_set_id)
            .exclude(pk=product.pk)
            .order_by("name")[:RELATED_MOST]
        )
    else:
        # Filed under no set (a Japanese box whose set the site has only in English): its nearest relatives, so the
        # page is not a dead end and other pages link to it (web/versions.py).
        related = versions.relatives(product)
    # The same product in another language, when their set codes and kinds match exactly.
    other_languages = versions.language_versions(product)

    page_url = request.build_absolute_uri(product.get_absolute_url())
    structured = {
        "@context": "https://schema.org",
        "@type": "Product",
        "@id": page_url + "#product",
        "name": product.name,
        "url": page_url,
        "category": product.type_name,
        "brand": {"@type": "Brand", "name": product.game.name},
    }
    if product.image_src:
        structured["image"] = request.build_absolute_uri(images.sized_image_url(product.image_src, images.SHARE_WIDTH))
    if product.ean:
        structured["gtin13"] = product.ean
    if current:
        structured["offers"] = {
            "@type": "AggregateOffer",
            "priceCurrency": "GBP",
            "lowPrice": str(min(listing.shown_price for listing in current)),
            "highPrice": str(max(listing.shown_price for listing in current)),
            "offerCount": len(current),
            "availability": "https://schema.org/InStock" if in_stock_count else "https://schema.org/PreOrder",
            # Each shop's own offer, cheapest first, as the page lists them: its price, stock and name (the owner's
            # brief, 1 Dec 2026: "price, price currency GBP, availability, and the shop name").
            "offers": [offer_json(listing) for listing in sorted(current, key=lambda listing: listing.shown_price)],
        }
    elif any(listing.sanity != Listing.Sanity.EXCLUDED for listing in unavailable):
        # Sold out everywhere: Google still needs offers, so give the shops' last prices, marked out of stock.
        # A price kept out of the comparison is not one of them.
        prices = sorted(listing.delivered_price for listing in unavailable if listing.sanity != Listing.Sanity.EXCLUDED)
        structured["offers"] = {
            "@type": "AggregateOffer",
            "priceCurrency": "GBP",
            "lowPrice": str(prices[0]),
            "highPrice": str(prices[-1]),
            "offerCount": len(prices),
            "availability": "https://schema.org/OutOfStock",
        }
    product_json = [structured] if "offers" in structured else []
    crumbs = [(product.game.name, product.game.get_absolute_url())]
    if product.product_set:
        crumbs.append((product.product_set.name, product.product_set.get_absolute_url()))
    crumbs.append((product.name, product.get_absolute_url()))
    words = hubs.Words(text, request)
    # Titles and descriptions name the set's code when the product's name does not, since searchers type it.
    search_name = hubs.name_with_code(product)
    # And the game, when the name does not say it: "Premium Booster Pack" could be any game's.
    game_word = hubs.game_word(product)
    described_name = hubs.with_game(search_name, game_word)
    # The product's name with its game, as the heading and the Product data give it: "Mega Evolution Delta Reign
    # Booster Bundle" alone does not say Pokémon, which the search for it does.
    heading_name = hubs.with_game(product.name, game_word)
    structured["name"] = heading_name
    release = product.effective_release_date
    release_shown = short_date(release) if release and release > today else ""
    if cheapest and cheapest.delivery_known:
        meta_values = {
            "product": described_name,
            "price": gbp(cheapest.delivered_price),
            "retailer": cheapest.retailer.name,
            "count": shop_count,
            "shops": words.count("meta.shops", shop_count),
            # The day the price was checked: a description is read long after the page was (hubs.product_title).
            "checked": short_date(cheapest.last_checked),
        }
        # "Pre-order" in the title only while the product is not out: the quoted price is a pre-order, no shop
        # has it in stock and the release date is unknown or still to come. A shop's stale pre-order flag on a
        # product already out would otherwise tell searchers it is not out yet.
        preorder = (cheapest.availability == Listing.Availability.PREORDER and not in_stock_count
                    and (release is None or release > today))
        meta_title = hubs.product_title(words, search_name, preorder, game=game_word,
                                        cheapest=cheaper_preorder is None,
                                        retailer=meta_values["retailer"], count=shop_count)
        # "Cheapest today" only when the price quoted is in stock and nothing is cheaper. With a cheaper
        # pre-order under it, the description names both; when only pre-orders are left, it says so.
        if cheapest.availability == Listing.Availability.IN_STOCK and cheaper_preorder is not None:
            key = "meta.product.description_stock_preorder_checked"
            meta_values.update(preorder_price=gbp(cheaper_preorder.delivered_price),
                               preorder_retailer=cheaper_preorder.retailer.name)
        elif cheapest.availability == Listing.Availability.IN_STOCK:
            key = "meta.product.description_checked"
        elif release_shown:
            key = "meta.product.description_preorder_dated_checked"
            meta_values["date"] = release_shown
        else:
            key = "meta.product.description_preorder_checked"
        meta_description = hubs.fit_description(hubs.tidy_stops(text(request, key, **meta_values)))
    else:
        meta_title = hubs.unpriced_title(words, search_name, game_word)
        if release_shown:
            # "Prices appear once shops list it" only when no shop lists it at all. A product listed but sold
            # out, or whose cheapest price has no known delivery cost, gets a dated line that does not deny it.
            key = "meta.product.description_dated_listed" if listings else "meta.product.description_dated"
            meta_description = hubs.fit_description(text(request, key, product=described_name, date=release_shown))
        elif last_known and listings:
            # Sold out everywhere: what it last cost and when, as the page says under its heading. Thousands of
            # sold-out pages otherwise share one sentence that differs only in the name (the audit of 17 Nov 2026).
            meta_description = hubs.fit_description(text(
                request, "meta.product.description_last_price", product=described_name,
                price=gbp(last_known.price), date=short_date(last_known.date)))
        else:
            meta_description = hubs.fit_description(text(request, "meta.product.description", product=described_name))
    if product_json:
        structured["description"] = meta_description
    # The page's own paragraph and questions, from the facts in hand (web/product_words.py): no query.
    rrp = fair_price.rrp_line(product, cheapest.price if cheapest else None)
    about = product_words.about(words, product, today, rrp=rrp.rrp if rrp else None, fair=fair)
    faq = product_words.faq(words, product, today, current=current, cheapest=cheapest, in_stock_count=in_stock_count,
                            listed=shops_listing, last_known=last_known, rrp_line=rrp)
    faq_json = [answers.faq_json(page_url, faq)] if faq else []
    from web import type_pages
    breadcrumbs = breadcrumbs_json(request, crumbs, page_url=page_url)
    # The page itself: a page about one item, whose main entity is the Product above (when there is one).
    item_page = {
        "@context": "https://schema.org",
        "@type": "ItemPage",
        "@id": page_url + "#webpage",
        "url": page_url,
        "name": meta_title,
        "description": meta_description,
        "breadcrumb": {"@id": breadcrumbs["@id"]},
    }
    if product_json:
        item_page["mainEntity"] = {"@id": structured["@id"]}
    return render(
        request,
        "web/product.html",
        {
            "product": product,
            # A product with no prices at all carries no Product block: Product data without offers is invalid.
            "structured_json": ld_json(product_json + [breadcrumbs, item_page] + faq_json),
            "heading_name": heading_name,
            "about": about,
            "faq": faq,
            # The page of this kind of product for its game ("Pokémon booster bundles"), linked from its Type.
            "type_url": type_pages.url_for(product.game, product.product_type),
            "meta_type": "product",
            "meta_image": (request.build_absolute_uri(images.sized_image_url(product.image_src, images.SHARE_WIDTH))
                           if product.image_src else ""),
            "current": current,
            # Amazon's price by invitation is in sight with the prices, under its own label, as the price box says
            # it is. A test of the site, 15 Dec 2026: "Product page says Amazon price is in list below, Amazon not in
            # list": it was folded away with the shops that have no current price.
            "unavailable": [listing for listing in unavailable if listing not in lotteries and listing is not invited],
            "invited": invited,
            "lotteries": sorted(lotteries, key=lambda listing: listing.delivered_price),
            "promise": promise_points(request),
            # A shop on the page carries the owner's label (Shop checked, Caution): the price list says what they mean.
            "shop_marks": any(listing.retailer.shop_mark for listing in listings),
            # ?report=<listing> opens the report form under the shops for that offer; ?report_state= says how
            # sending went (report_listing).
            "report_listing": next((listing for listing in listings if str(listing.pk) == request.GET.get("report")), None),
            "report_state": request.GET.get("report_state") if request.GET.get("report_state") in REPORT_STATES else "",
            "report_page": request.GET.get("report") == REPORT_PAGE,
            "report_choices": listings,
            # Ask Rip's box (web/askrip.py), with the answer or what happened when a question came back here.
            "ask": askrip.box(request, product, request.GET.get("ask_state", ""), request.GET.get("ask", "")),
            "cheapest": cheapest,
            "unconfirmed": unconfirmed,
            "cheaper_preorder": cheaper_preorder,
            # The set's most valuable single cards by Cardmarket's price, in its Details (catalogue/cardmarket.py).
            **top_cards_context(product=product),
            # The refresh dots under the logo: the next read of one of this product's shops (web/refresh.py).
            "refresh": refresh.for_product(listings, now=timezone.now()),
            # What one pack costs at the cheapest price, for a product holding two or more (catalogue/contents.py).
            "per_pack": per_pack(cheapest, product),
            "per_card": price_a_card(cheapest.shown_price if cheapest else None, product),
            "per_card_delivered": bool(cheapest and cheapest.delivery_known),
            "cards_total": cards_total(product),
            # The RRP under the price, where one is known, and how far the cheapest offer's item price is from it:
            # an RRP never includes delivery.
            "rrp_line": fair_price.rrp_line(product, cheapest.price)
            if cheapest else None,
            "shop_count": shop_count,
            "summary": summary,
            "in_stock_count": in_stock_count,
            "preorder_count": preorder_count,
            "last_checked": last_checked,
            "has_listings": bool(listings),
            "drops_on": drops_on,
            # The guides linked from here (guides.state, from the cache): the Guides page beside a price, the
            # scams guide on a sold-out page (the Guides page when there is none) and in a High price check.
            "guide_door": guides_line(request, cheapest) if listings else None,
            "scams_door": guide_doors.door("sold_out"),
            "chart": chart,
            "fair": fair,
            "fair_word": text(request, f"product.fair.verdict_{fair.key}") if fair else "",
            "history_days": days,
            "history_all": days == HISTORY_SPANS["all"],
            "history_spans": history_spans,
            "month_ago": month_ago,
            "last_known": last_known,
            "restocks": restocks,
            "alerts_on": alerts_on,
            "alerts_preorder": alerts_preorder,
            "alert_state": request.GET.get("alert") if request.GET.get("alert") in ALERT_STATES else "",
            # Track price: a price alert, next to Save wherever the back-in-stock form is not shown, and beside it
            # when only eBay has it in stock: a price alert follows eBay's price (alerts.NOT_PRICE_ALERTED).
            "track_on": mail.enabled() and bool(current) and (not alerts_on or track_listing is not None),
            # Rip's offer of a price alert (?track=95#track, without script): the price filled in.
            "track_prefill": track_price(request.GET.get("track", "")) if request.GET.get("track") else None,
            "track_now": track_listing.delivered_price if track_listing else None,
            "track_days": alerts.TRACK_DAYS,
            "track_default": alerts.TRACK_DEFAULT_DAYS,
            "track_state": request.GET.get("track") if request.GET.get("track") in TRACK_STATES else "",
            "share": share_links(request, product, page_url, cheapest),
            # Through /go/search/ so only a person's click carries our tag or campaign (go_search).
            "amazon_offer": amazon_listing,
            # Amazon leads the price box: its own Buy on Amazon and notice there, and no second Amazon button.
            "amazon_leads": bool(cheapest and cheapest.retailer.source_type == Retailer.Source.AMAZON),
            # Each place records itself (OutboundClick.Button), so the dashboard shows which one people tap.
            "amazon_search": search_link(product, "amazon", amazon_link, "amazon_list"),
            "amazon_box": search_link(product, "amazon", amazon_link, "amazon_box"),
            "amazon_rip": search_link(product, "amazon", amazon_link, "amazon_rip"),
            "ebay_search": search_link(product, "ebay", ebay_search_url(product, listings)),
            "related": related,
            "other_languages": other_languages,
            "instead": instead,
            "meta_title": meta_title,
            "meta_description": meta_description,
            "canonical_url": request.build_absolute_uri(product.get_absolute_url()),
        },
    )


def save_click(request, reason, product, retailer, listing=None):
    """Save a click to a shop: the page it came from, the button pressed and the day's visitor token
    (catalogue/clicks.py), and whether it is suspect. A robot that says so is not worth a row; every other
    direct hit is kept so Insights can show them. Saved on a best effort basis: a database too busy to save
    it never stops the visitor's trip to the shop."""
    if reason in ("robot", "method"):
        return None
    saved = None
    with pricing.drop_if_locked("Click"):
        saved = pricing.retry_locked(lambda: OutboundClick.objects.create(
            listing=listing, product=product, retailer=retailer, suspect=bool(reason), suspect_why=reason[:8],
            ran_page=True if not reason else None, source=clicks.page_of(request), button=clicks.button_of(request),
            visitor=insights.visitor_token(request, timezone.localdate()),
            via_rip=askrip.was_helped(request),
        ))
    return saved


# Shop links opened away from our pages (catalogue/clicks.py direct hits) are shown a page with a Continue button
# rather than sent on (the owner, 8 Nov 2026: "let's gate it ourselves for now and see how that goes"). Scripts that
# fetch our links for the shops' addresses then find none, and a person presses one button. Only a connection over the
# hour's click limit is sent straight on: it came from our page in a browser that ran it.
GATED = ("method", "robot", "prefetch", "referer", "page")
GATE_SALT = "web.go.gate"
GATE_SECONDS = 3600


def shop_address(listing):
    """The shop's plain address for a listing, with no tracking. An affiliate click address with no shop address
    inside goes to the shop's front page instead."""
    return clicks.plain_url(listing.url) or listing.retailer.website or listing.product.get_absolute_url()


def gate(request, listing, saved):
    """The Continue to the shop page. Its button posts a signed note of the listing and the saved click to
    go_continue; the shop's address is never on it."""
    token = signing.dumps({"l": listing.pk, "c": saved.pk if saved is not None else 0}, salt=GATE_SALT)
    response = render(request, "web/go_gate.html", {
        "listing": listing, "product": listing.product, "retailer": listing.retailer, "token": token,
        "meta_title": text(request, "meta.gate.title"), "noindex": True, "robots": "noindex, nofollow",
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    # The button's answer is a redirect to the shop, which browsers hold to the page's form-action: any https
    # address, so the header names no shop either (http too while developing, for the demo shops).
    response[csp.HEADER] = csp.policy(
        getattr(request, "csp_nonce", ""), form_action="'self' https:" + (" http:" if settings.DEBUG else ""))
    return response


@require_safe
def go(request, listing_id):
    """Send the visitor to the retailer. A click from a person on our pages is counted and carries our
    tracking. Anything else (no link from our pages, a browser that never ran one, a robot, a prefetch) is shown
    the Continue page (gate) and saved as suspect; a connection over the hour's limit is sent to the shop's plain
    address (catalogue/clicks.py)."""
    listing = get_object_or_404(
        Listing.objects.live().select_related("retailer", "product"),
        pk=listing_id,
        product__is_active=True,
    )
    reason = clicks.suspect_reason(request)
    saved = save_click(request, reason, listing.product, listing.retailer, listing)
    if reason in GATED:
        return gate(request, listing, saved)
    if reason:
        target = shop_address(listing)
    else:
        # The click's number goes where the network reports it back, so a sale can be matched to it.
        number = saved.pk if saved is not None else ""
        target = clicks.with_click_ref(listing.retailer.outbound_url(listing.url, click=number), number)
    response = HttpResponseRedirect(target)
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@csrf_exempt   # the signed note is the check, and a browser that keeps no cookie still gets through
@require_POST
def go_continue(request, listing_id):
    """The Continue button on the gate page: sends the visitor to the shop's plain address, without tracking, and
    notes on the saved click that they pressed it. The click stays a direct hit, judged as before
    (catalogue/automated.py), since a script can press a button too. An old or altered note goes to the product
    page, where Buy works as usual."""
    listing = get_object_or_404(
        Listing.objects.live().select_related("retailer", "product"),
        pk=listing_id,
        product__is_active=True,
    )
    try:
        signed = signing.loads(request.POST.get("t", ""), salt=GATE_SALT, max_age=GATE_SECONDS)
    except signing.BadSignature:
        signed = None
    if not isinstance(signed, dict) or signed.get("l") != listing.pk:
        target = listing.product.get_absolute_url()
    else:
        if signed.get("c"):
            with pricing.drop_if_locked("Click"):
                pricing.retry_locked(lambda: OutboundClick.objects.suspects().filter(
                    pk=signed["c"], listing=listing).update(continued=True))
        target = shop_address(listing)
    response = HttpResponseRedirect(target)
    response.status_code = 303
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@require_safe
def go_search(request, slug, market):
    """Send the visitor to an Amazon or eBay search for the product. Like go(): a person on our pages gets our
    tag or campaign, anything else the same search without it. Saved like go()'s clicks, against the site's
    Amazon or eBay shop when there is one (no listing was clicked); without one there is nothing to count it
    against."""
    builder = MARKET_SEARCHES.get(market)
    if builder is None:
        raise Http404("No such marketplace.")
    product = get_object_or_404(Product.objects.active().select_related("game"), slug=slug)
    # No listings: the page decided whether to show the button; a link from an older page still works.
    tracked = builder(product, ())
    if tracked is None:
        raise Http404("No marketplace search.")
    reason = clicks.suspect_reason(request)
    source_type = Retailer.Source.AMAZON if market == "amazon" else Retailer.Source.EBAY
    retailer = Retailer.objects.filter(source_type=source_type).order_by("-is_active", "pk").first()
    if retailer is None and market == "amazon":
        # A switched-off Amazon shop, never read, so the click is counted under Amazon Associates on the dashboard.
        # Until 13 Nov 2026 there was none, and Amazon's clicks were counted only by Analytics.
        from catalogue import amazon

        retailer = amazon.ensure_shop(active=False)
    if retailer is not None:
        save_click(request, reason, product, retailer)
    target = clicks.plain_url(tracked) if reason else tracked
    response = HttpResponseRedirect(target)
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@require_safe
def terms(request):
    return render(
        request,
        "web/terms.html",
        {
            "meta_title": text(request, "terms.title"),
            "canonical_url": request.build_absolute_uri(request.path),
            "amazon": bool(settings.RIPRAPTOR_AMAZON_PARTNER_TAG)
            or Retailer.objects.filter(is_active=True, source_type=Retailer.Source.AMAZON).exists(),
            # The keyring offer's rules and data use, while it runs or anyone's details are still held.
            # A friend's referral and address can outlive the referrer's details, so either counts.
            "refer_terms": ReferralSettings.current().is_on or Referrer.objects.exists() or Referral.objects.exists(),
            "featured_paying_only": FeaturedSettings.current().paying_only,
        },
    )


@require_GET
def product_prices_api(request, slug):
    """Current prices for the product page's refresh control."""
    from .templatetags.ripraptor import ago

    product = get_object_or_404(Product.objects.active(), slug=slug)
    rows = []
    for listing in Listing.objects.filter(product=product).live().select_related("retailer"):
        rows.append({
            "id": listing.pk,
            "total": gbp(listing.delivered_price) if listing.delivery_known
            else text(request, "product.compare.plus_delivery", price=gbp(listing.price)),
            "price": gbp(listing.shown_price),
            "note": price_note(request, listing),
            "checked": ago(listing.last_checked),
            # The line under the main price, for the cheapest offer: whose price was checked, and when.
            "checked_line": text(request, "product.cheapest.checked_old" if listing.check_is_old
                                 else "product.cheapest.checked", retailer=listing.retailer.name,
                                 time=ago(listing.last_checked)),
            "buyable": listing.is_buyable,
        })
    response = JsonResponse({"listings": rows})
    response["Cache-Control"] = "no-store"
    return response


def price_note(request, listing):
    """How a shown price is made up, as the price_note include words it."""
    if not listing.delivery_known:
        return text(request, "product.delivery.unknown_note", price=gbp(listing.price))
    if listing.delivery_cost:
        return text(request, "product.breakdown.delivery", price=gbp(listing.price), delivery=gbp(listing.delivery_cost))
    return text(request, "product.breakdown.free", price=gbp(listing.price))


@require_safe
def about(request):
    page_url = request.build_absolute_uri(request.path)
    faq = about_faq(request)
    return render(
        request,
        "web/about.html",
        {
            "shops_compared": pricing.shops_compared(),
            "why": why_points(request),
            "promise": promise_points(request),
            "figure_intro": figure("intro", copy.for_request(request)),
            "figure_money": figure("money", copy.for_request(request)),
            "faq": faq,
            "contact_email": settings.RIPRAPTOR_CONTACT_EMAIL,
            "stale_hours": settings.RIPRAPTOR_STALE_AFTER_HOURS,
            "meta_title": text(request, "about.title"),
            "canonical_url": page_url,
            "structured_json": ld_json(answers.faq_json(page_url, faq)),
        },
    )


# "search": photo, voice and barcode as well as words (the owner, 11 Dec 2026: "Do we tell AI sites like ChatGPT ... that
# RipRaptor can search by image, it can search by voice note, it's got a barcode scanner").
WHY_POINTS = ("price", "stock", "trust", "deals", "usual", "askrip", "search", "newbuyers", "shops", "alerts", "independent")
# The questions people put to search engines and AI assistants, answered on the how it works page.
# "free" and "search": the owner, 11 Dec 2026, wanted AI assistants told the site has no paywall and searches by photo,
# voice and barcode. He chose to name no other site.
ABOUT_FAQ = ("compare", "gather", "free", "assistant", "search", "usual", "fair", "offered", "newbuyers", "languages", "fresh",
             "wrong", "stock",
             "sells")
# Said only while a guide is published: the guides and the Fair Price Checker are open then, and not before.
NEED_GUIDES = ("newbuyers", "offered")


def said_now(keys):
    """``keys`` without those that hold only while the Guides are live (NEED_GUIDES), when they are not."""
    live = guide_doors.current()["live"]
    return [key for key in keys if live or key not in NEED_GUIDES]


def about_values():
    """What the how it works page's wording is filled with: the live shop count, the hours a price counts for and
    the days the usual UK price is worked out over."""
    return {"shops": pricing.shops_compared(), "hours": settings.RIPRAPTOR_STALE_AFTER_HOURS,
            "days": fair_price.WINDOW_DAYS}


# The RipRaptor promise (web/includes/promise.html): each point is something the site does, never a hope.
PROMISE_POINTS = ("price", "honest", "shops", "ebay")

# The how it works page's pictures and list icons, from the marketing team's drawings (the owner, 27 Nov 2026: "Can
# we update the how it works page to use these graphics"). Each picture is a file in web/static/about/, a 360-wide
# drawing with the text it shows in it, so it holds nothing that goes out of date: no prices, shops or shop counts.
# Its alt text is in the registry (about.figure.<key>.alt). The icons are web/includes/icons/why/<name>.svg, beside
# each point's heading; the heading says what each is, so they are hidden from screen readers.
PROMISE_ICONS = {"price": "delivery", "honest": "price-check", "shops": "shield-check", "ebay": "seller-rating"}
WHY_ICONS = {"price": "delivery", "stock": "box-check", "trust": "checked", "deals": "history", "usual": "average",
             "askrip": "ask", "search": "search", "newbuyers": "guides", "shops": "shop", "alerts": "bell",
             "independent": "scale"}
# key: (file, width, height)
FIGURES = {
    "intro": ("hiw-1-how-it-works.svg", 360, 236),
    "price": ("hiw-2-delivered-price.svg", 360, 266),
    "stock": ("hiw-4-stock-you-can-buy.svg", 360, 306),
    "trust": ("hiw-5-checked-every-hour.svg", 360, 196),
    "usual": ("hiw-3-price-check.svg", 360, 262),
    "alerts": ("hiw-7-alerts.svg", 360, 214),
    "money": ("hiw-6-how-we-make-money.svg", 360, 300),
}
# The prices picture draws a price stopping counting at 72 hours: shown only while that is the setting, so it never
# disagrees with the page's own words, which follow RIPRAPTOR_STALE_AFTER_HOURS.
FIGURE_HOURS = 72


def icon_for(name):
    return f"web/includes/icons/why/{name}.svg"


def figure(key, store, **values):
    """A picture for the how it works page: {src, width, height, alt}, or None when it would not be true today."""
    if key == "trust" and settings.RIPRAPTOR_STALE_AFTER_HOURS != FIGURE_HOURS:
        return None
    name, width, height = FIGURES[key]
    return {"src": static(f"about/{name}"), "width": width, "height": height,
            "alt": copy.get(f"about.figure.{key}.alt", store=store, **values)}


def promise_points(request):
    """The RipRaptor promise as (title, text) points, for the how it works page and product pages. The owner, 27 Nov
    2026: "we should have the ripraptor promise easily available to read". From the request's own copy: no query."""
    store = copy.for_request(request)
    return [{"title": copy.get(f"about.promise.{key}.title", store=store),
             "body": copy.get(f"about.promise.{key}.body", store=store),
             "icon": icon_for(PROMISE_ICONS[key])} for key in PROMISE_POINTS]


def why_points(request):
    """The Why RipRaptor points (title, text), filled with the live shop count and the hours a price counts for,
    for the how it works page and llms.txt."""
    store = copy.for_request(request)
    values = about_values()
    return [{"title": copy.get(f"about.why.{key}.title", store=store),
             "body": copy.get(f"about.why.{key}.body", store=store, **values),
             "icon": icon_for(WHY_ICONS[key]),
             "figure": figure(key, store, **values) if key in FIGURES else None} for key in said_now(WHY_POINTS)]


def about_faq(request):
    """[(question, answer)] for the how it works page, its schema.org FAQPage and llms.txt: what RipRaptor is and
    does, in the words people ask a search engine or an AI assistant (the owner, 20 Nov 2026: "are ai bots and search
    engines going to know about these things"). Every answer is one the site already keeps true: the live shop
    count, and the guides only while one is published."""
    store = copy.for_request(request)
    values = about_values()
    return [(copy.get(f"about.faq.{key}.q", store=store), copy.get(f"about.faq.{key}.a", store=store, **values))
            for key in said_now(ABOUT_FAQ)]


@require_safe
def shops(request):
    """The Shops we compare page was taken down (the owner, 14 Nov 2026: a public list of every shop "means people
    could do the same"). Its address forwards for good to the home page, which still says how many UK shops are
    compared; every product page names the shop beside each price."""
    return HttpResponsePermanentRedirect(reverse("web:home"))


# Ask Rip's page: the one-tap questions he is asked most (askrip.SUGGESTED, each with what he answers from) and
# the questions people ask about him.
ASK_RIP_QUESTIONS = ("inside", "value", "when", "fit", "flags")
ASK_RIP_FAQ = ("what", "find", "list", "free", "source", "price", "flags", "wrong")
# How Rip helps you shop (askrip.shop.*): each point, and the page it links to when it has one.
ASK_RIP_HELPS = (("find", "web:find"), ("say", "web:search_photo"), ("list", "web:find_list"), ("page", ""))


def ask_rip_helps(request, store=None):
    """[{title, body, url}] for How Rip helps you shop: on the Ask Rip page and in llms.txt (the owner, 15 Nov 2026:
    make sure search engines know the site has an AI assistant to help people buy)."""
    store = store or copy.for_request(request)
    return [{"title": copy.get(f"askrip.shop.{key}.title", store=store),
             "body": copy.get(f"askrip.shop.{key}.body", store=store),
             "url": reverse(name) if name else ""} for key, name in ASK_RIP_HELPS]


def ask_rip_about(request):
    """Ask Rip explained, for shoppers and for search engines and AI assistants: what he answers on every product page,
    where his answers come from, what he will not do, and the questions people ask about him, given again as
    schema.org FAQPage. The owner, 12 Nov 2026: "add something in the site that helps Google and other search engines
    and AI pick up the fact that we have an intelligent Ask Rip feature". Wording, and the owner's question count
    (askrip.chosen, from the cache)."""
    store = copy.for_request(request)
    page_url = request.build_absolute_uri(request.path)
    per_person = askrip.chosen().per_person
    values = {"count": per_person}
    questions = [{"question": copy.get(f"product.ask.suggest.{key}", store=store),
                  "answer": copy.get(f"askrip.ask.{key}", store=store)} for key in ASK_RIP_QUESTIONS]
    faq = [(copy.get(f"askrip.faq.{key}.q", store=store), copy.get(f"askrip.faq.{key}.a", store=store, **values))
           for key in ASK_RIP_FAQ]
    title = copy.get("meta.askrip.title", store=store)
    description = copy.get("meta.askrip.description", store=store)
    crumbs = breadcrumbs_json(request, [(copy.get("askrip.title", store=store), request.path)], page_url=page_url)
    page = {
        "@context": "https://schema.org", "@type": "WebPage", "@id": page_url + "#webpage", "url": page_url,
        "name": title, "description": description, "breadcrumb": {"@id": crumbs["@id"]},
        "mainEntity": {"@id": page_url + "#faq"},
    }
    return render(request, "web/ask_rip_about.html", {
        "helps": ask_rip_helps(request, store),
        "questions": questions, "faq": faq, "per_person": per_person, "closed": askrip.closed_reason() != "",
        "meta_title": title, "meta_description": description, "canonical_url": page_url,
        "structured_json": ld_json([page, crumbs, answers.faq_json(page_url, faq)]),
    })


QUICK_RESULTS = 6


@require_GET
def search_api(request):
    """Results for the search box as you type. Plain data, no HTML."""
    from .templatetags.ripraptor import gbp

    query = request.GET.get("q", "").strip()[:100]
    results = []
    if query:
        asked = read_query(query)   # "cheap delta booster packs": the words, cheapest first
        words = asked.words or query
        # "korean black bolt": Korean products only, as the results page lists them (read_language).
        every = apply_languages(Product.objects.for_lists(), [asked.language])
        # The box on a game's page searches that game alone, as its hint and its results page say.
        game = request.GET.get("game", "").strip()[:50]
        pool = every.filter(game__slug=game) if game else every
        # A barcode or a shop's stock code as it is typed finds its product too (catalogue/codes.py).
        coded = codes.by_barcode(codes.barcode(query), every)
        if coded:
            products, terms = in_order(every, coded), terms_for(query)
        else:
            products, terms = apply_search(pool, words)
            if terms and not products.exists():
                coded = codes.by_sku(query, pool)
                if coded:
                    products = in_order(pool, coded)
                else:
                    fixed = nearest(words, pool)
                    if fixed:
                        products, terms = apply_search(pool, fixed)
        if asked.max_price is not None:
            products = products.filter(lowest_known__lte=asked.max_price)
        if terms and asked.sort == "price":
            products = products.order_by(F("lowest_price").asc(nulls_last=True), "name_rank", "name")
        elif terms:
            products = products.order_by("name_rank", F("lowest_price").asc(nulls_last=True), "name")
        store = copy.for_request(request)
        # A set the words name comes first, opening its page (with the type named, if one is): the way from game
        # to set to type as it is typed (catalogue.search.suggest_sets, from a cached index: no query).
        sets, kind = suggest_sets(query, game=game)
        for entry in sets:
            count = entry["products"]
            results.append({
                "name": entry["name"],
                "url": entry["url"] + (f"?{urlencode({'type': kind})}" if kind else ""),
                "meta": copy.get("browse.live.set", store, game=entry["game_short"]),
                "price": "",
                "stock": copy.get("browse.count." + ("one" if count == 1 else "other"), store, count=f"{count:,}"),
                "state": "set",
                "type": "",
            })
        for product in products[:QUICK_RESULTS]:
            if product.in_stock_count:
                stock = copy.get("browse.availability.in_stock." + ("one" if product.in_stock_count == 1 else "other"), store, count=product.in_stock_count)
                state = "in"
            elif product.preorder_count:
                stock = copy.get("browse.availability.preorder." + ("one" if product.preorder_count == 1 else "other"), store, count=product.preorder_count)
                state = "preorder"
            elif product.listing_count:
                stock, state = copy.get("browse.availability.none", store), "out"
            else:
                stock, state = copy.get("browse.no_prices", store), "none"
            results.append({
                "name": product.name,
                "url": product.get_absolute_url(),
                "meta": f"{product.game.display_short} · {product.type_name}",
                "price": gbp(product.lowest_price) if product.lowest_price is not None else "",
                "stock": stock,
                "state": state,
                "type": product.product_type,
            })
    response = JsonResponse({"query": query, "results": results})
    response["Cache-Control"] = "no-store"
    return response


DECK_PAGE = 12


def shown_text(request, listing):
    """A listing's shown price as text, marked "+ delivery" when the charge is not known."""
    if listing.delivery_known:
        return gbp(listing.delivered_price)
    return f"{gbp(listing.price)} {text(request, 'browse.price.plus')}"


def runner_up(request, summary):
    """The swipe card's second shop: its name, its price as shown, whether that is dearer than the first's (red is for
    a dearer price only), and its stock state where that is why it is second though its figure is lower: the ranking
    puts a shop that has it in stock before a pre-order (offers.lead_order). A test of the site, 15 Dec 2026:
    "#1 £34.96, #2 £32.95, not cheapest first"."""
    best, second = summary.best, summary.second
    if second is None:
        return None
    return {
        "retailer": second.retailer.name,
        "price": shown_text(request, second),
        "more": second.shown_price > best.shown_price,
        "state": second.get_availability_display() if second.availability != best.availability else "",
    }


def card_data(request, product, summary):
    """One product as the swipe deck and search cards need it."""
    from .templatetags.ripraptor import ago, gbp

    best = summary.best
    picture = images.responsive(product.image_src, "swipe")
    data = {
        "id": product.pk,
        "name": product.name,
        "url": product.get_absolute_url(),
        "meta": f"{product.game.display_short} · {product.type_name}",
        "type": product.product_type,
        # The deck card's picture at the size it is shown; ``image`` alone is also the saved list's thumbnail.
        "image": picture["src"],
        "srcset": picture["srcset"],
        "sizes": picture["sizes"],
        "full": picture["full"],
        "price": shown_text(request, best) if best else "",
        "retailer": best.retailer.name if best else "",
        "buy": f"{best.get_outbound_url()}?b=swipe" if best else "",
        "game": product.game.display_short,
        "checked": ago(best.last_checked) if best else "",
        "badge": summary.badge or "",
        "second": runner_up(request, summary),
        "saving": gbp(summary.saving) if summary.saving else "",
        "percent": summary.percent or 0,
    }
    return data


def deck_products(request):
    """The deck's products under the page's game, type, budget, language and sort choices."""
    products = Product.objects.for_lists().priced()
    game = request.GET.get("game")
    if game:
        products = products.filter(game__slug=game)
    products = apply_languages(products, request.GET.getlist("lang"))
    kind = request.GET.get("type", "")
    if kind in dict(Product.Type.choices):
        products = products.filter(product_type=kind)
    # A budget, as the list pages' price bands (a review, 1 Dec 2026: let the deck be "pre-filtered by game and max
    # budget").
    band = request.GET.get("price", "")
    if band and band in dict(PRICE_BANDS):
        low, _, high = band.partition("-")
        products = products.filter(lowest_price__gte=low)
        if high:
            products = products.filter(lowest_price__lt=high)
    sort = request.GET.get("sort") or "newest"
    if sort not in dict(SORTS):
        sort = "newest"
    return order_products(products, sort)


@require_GET
def deck_api(request):
    """Cards for the swipe deck, cheapest-first within newest sets."""
    try:
        offset = max(int(request.GET.get("offset", 0)), 0)
    except ValueError:
        offset = 0
    products = deck_products(request)
    batch = list(products.prefetch_related(offers.buyable_prefetch())[offset : offset + DECK_PAGE + 1])
    more = len(batch) > DECK_PAGE
    batch = batch[:DECK_PAGE]
    week_lows = offers.week_low_map([p.pk for p in batch])
    cards = [card_data(request, p, offers.summarise(p, week_lows)) for p in batch]
    response = JsonResponse({"cards": cards, "next": offset + DECK_PAGE if more else None})
    response["Cache-Control"] = "no-store"
    return response


@require_GET
def deck(request):
    products = deck_products(request)
    chosen = request.GET.getlist("lang")[:1]   # the page offers one language at a time
    game = Game.objects.filter(slug=request.GET.get("game", ""), is_active=True).first()
    scope = Product.objects.for_lists().priced()
    if game:
        scope = scope.filter(game=game)
    return render(
        request,
        "web/deck.html",
        {
            "games": Game.objects.filter(is_active=True),
            "product_types": Product.Type.choices,
            "sorts": SORTS,
            "sort": request.GET.get("sort") if request.GET.get("sort") in dict(SORTS) else "newest",
            "types": types_for(game, scope),
            "type": request.GET.get("type", ""),
            "languages": [(code, label, code in chosen) for code, label in LANGUAGES],
            "price_bands": PRICE_BANDS[1:],
            "price": request.GET.get("price", "") if request.GET.get("price", "") in dict(PRICE_BANDS) else "",
            "total": products.count(),
            "meta_title": text(request, "deck.title"),
            "noindex": True,
        },
    )


AI_CRAWLERS = ("GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "anthropic-ai",
               "PerplexityBot", "Google-Extended", "Applebot-Extended", "Bingbot", "CCBot", "Amazonbot")


RESTOCK_WEEK = 7


def deals_lists(fresh=False, candidates=None):
    """Biggest savings, lowest in 90 days, price drops and the restock log for the deals page, cached like the
    home lists.
    ``fresh`` and ``candidates`` as for home_lists."""
    from catalogue.signals import DEALS_CACHE_KEY

    def build():
        savings, = with_list_fields(offers.biggest_savings((candidates or deal_candidates)(), limit=30))
        return {
            "savings": savings,
            "drops": list(pricing.price_drops(limit=12, worth=True)),
            "lowest": fair_price.at_lowest(limit=12, worth=True),
            "restock_log": pricing.restock_log(days=RESTOCK_WEEK),
        }

    return listcache.get_or_build(DEALS_CACHE_KEY, build, fresh=fresh, since=read_since(candidates))


RESTOCK_DAYS_OPEN = 2


@require_safe
@cached_page(period=MONEY_SECONDS)
def deals(request):
    from . import black_friday, page_questions

    candidates = shared_candidates()   # read only if a list has to be built, and then once for both
    lists = deals_lists(candidates=candidates)
    last_checked = Listing.objects.live().aggregate(latest=Max("last_checked"))["latest"]
    # The games with a saving on the page, in the page's order: each leads to that game's own list, biggest saving
    # first, where the game, the type, the price and the order can all be chosen (a test of the site, 15 Dec 2026:
    # "Deals: no game/type/price/sort filters"). No query: the games are the products' own.
    deal_games, seen = [], set()
    for product, _summary in lists["savings"]:
        if product.game_id not in seen:
            seen.add(product.game_id)
            deal_games.append({"name": product.game.display_short,
                               "url": product.game.get_absolute_url() + "?sort=saving"})
    return render(
        request,
        "web/deals.html",
        {
            **lists,
            "deal_games": deal_games,
            # The newest days of restocks open, the rest of the week folded under one button, with the week's total
            # (a live check, 16 Dec 2026: "about 120 restock entries, no total, paginate or collapse").
            "restock_recent": lists["restock_log"][:RESTOCK_DAYS_OPEN],
            "restock_earlier": lists["restock_log"][RESTOCK_DAYS_OPEN:],
            "restock_total": sum(len(events) for _day, events in lists["restock_log"]),
            "restock_earlier_count": sum(len(events) for _day, events in lists["restock_log"][RESTOCK_DAYS_OPEN:]),
            "restock_week": RESTOCK_WEEK,
            "all_savings_url": reverse("web:search") + "?sort=saving&in_stock=on",
            "drop_days": settings.RIPRAPTOR_TRENDING_DAYS,
            # Black Friday's link leads the page only in its season; the rest of the year it is at the foot, where the
            # address every year's deals use is still linked ("Black Friday link on 15 Dec").
            "bf_showing": black_friday.season().showing,
            # The Boxing Day sales' page lists drops in the week before its banner shows: a plain link to it then.
            "boxing_url": black_friday.soon_link(),
            # Only what a shop has in stock: this page is for buying, and a click count alone is no deal. On the
            # Deals page it reads as one, so as the other lists here: never a price the Price check calls dear, nor
            # one a shop marked Caution leads (the owner's brief, 5 Dec 2026, of Team Mystic at £328.99).
            "trending": [product for product in home_lists(candidates=candidates)[1]
                         if product.best_offer and not product.dear
                         and product.best_offer.retailer.trust != Retailer.Trust.CAUTION],
            "last_checked": last_checked,
            "faq": page_questions.deals(request),
            "meta_title": text(request, "meta.deals.title"),
            "meta_description": text(request, "meta.deals.description"),
            "canonical_url": request.build_absolute_uri(reverse("web:deals")),
            "structured_json": ld_json(breadcrumbs_json(request, [(text(request, "deals.title"), reverse("web:deals"))])),
        },
    )


WATCHLIST_MAX = 50
RECENT_MAX = 12


def products_for_slugs(wanted):
    """Products for ``wanted`` slugs in that order, with buyable offers attached and old addresses resolved."""
    found = {p.slug: p for p in Product.objects.for_lists().filter(slug__in=wanted).prefetch_related(offers.buyable_prefetch())}
    missing = [slug for slug in wanted if slug not in found]
    if missing:
        moved = dict(ProductAlias.objects.filter(slug__in=missing, product__is_active=True).values_list("slug", "product__slug"))
        for product in Product.objects.for_lists().filter(slug__in=moved.values()).prefetch_related(offers.buyable_prefetch()):
            for old, new in moved.items():
                if new == product.slug:
                    found[old] = product
    products = []
    for slug in wanted:
        product = found.get(slug)
        if product is not None and product not in products:
            products.append(product)
    return products


def slugs_in(request, limit):
    return [slug for slug in request.GET.get("p", "").split(",") if slug][:limit]


class SearchAlertForm(forms.Form):
    """The watchlist page's Alert me form: what to be emailed about, and where. Labels come from the registry."""

    game = forms.ModelChoiceField(queryset=Game.objects.filter(is_active=True), to_field_name="slug", empty_label=None)
    type = forms.ChoiceField(required=False)
    lang = forms.ChoiceField(required=False)
    max = forms.CharField(required=False, max_length=12)
    email = forms.EmailField(max_length=254)

    def __init__(self, *args, request=None, **kwargs):
        from catalogue.types import DEFAULT

        kwargs.setdefault("auto_id", "alert-%s")
        super().__init__(*args, **kwargs)
        self.request = request
        words = {name: text(request, f"watchlist.alert.{name}") for name in ("game", "type", "lang", "max", "email")}
        for name, label in words.items():
            self.fields[name].label = label
        self.fields["type"].choices = [("", text(request, "watchlist.alert.any_type"))] + [
            (code, label) for code, label in DEFAULT if code != "other"
        ]
        self.fields["lang"].choices = [("", text(request, "watchlist.alert.any_lang"))] + LANGUAGES
        self.fields["game"].label_from_instance = lambda game: game.display_short

    def clean_max(self):
        from catalogue.search_alerts import MAX_PRICE, MIN_PRICE

        raw = self.cleaned_data.get("max", "").replace("£", "").replace(",", "").strip()
        if not raw:
            return None
        try:
            value = Decimal(raw).quantize(Decimal("0.01"))
        except InvalidOperation:
            value = None
        if value is None or not value.is_finite() or not MIN_PRICE <= value <= MAX_PRICE:
            raise forms.ValidationError(text(self.request, "watchlist.alert.price_range", low=f"£{MIN_PRICE}",
                                             high=f"£{MAX_PRICE:,.0f}"))
        return value


class ManageAlertsForm(forms.Form):
    """The Your alerts box: the address to email a link to its alerts. Its label is in the template."""

    email = forms.EmailField(max_length=254)


# What the Your alerts box says after it is sent. "sent" is the answer for every address, with alerts or not.
MANAGE_STATES = ("sent", "busy")
SEARCH_ALERT_STATES = ("sent", "busy", "failed")
# Prefill from a browse page's filters: its price band becomes the band's top as the most to pay.
BAND_TOPS = {"0-10": "10", "10-25": "25", "25-50": "50", "50-100": "100"}


def search_alert_prefill(request):
    """Initial values for the Alert me form from the address (a browse page's link, or after asking)."""
    initial = {"lang": "en"}
    for name in ("game", "type", "lang", "max"):
        if name in request.GET:
            initial[name] = request.GET.get(name, "")[:20]
    return initial


def search_alert_described(values, request):
    """The plain-English summary for cleaned or prefilled values, or "" when they do not make one."""
    from catalogue import search_alerts

    game = values.get("game")
    if isinstance(game, str):
        game = Game.objects.filter(is_active=True, slug=game).first()
    if game is None:
        return ""
    product_type = values.get("type") or ""
    language = values.get("lang") or ""
    if product_type not in [""] + list(Product.Type.values) or language not in [""] + [code for code, _ in LANGUAGES]:
        return ""
    max_price = values.get("max")
    if isinstance(max_price, str):
        try:
            max_price = Decimal(max_price) if max_price else None
        except InvalidOperation:
            return ""
        if max_price is not None and not (search_alerts.MIN_PRICE <= max_price <= search_alerts.MAX_PRICE):
            return ""
    return search_alerts.summary(game, product_type, language, max_price, store=copy.for_request(request))


def watchlist_page(request, alert_form=None, status=200, manage_form=None):
    """The Watchlist (web/shopping.py): the products the visitor saved, led by the cheapest way to buy the lot, each with
    the price it was saved at, then the products no shop has now, then Alert me. The owner, 9 Dec 2026: "Watchlist and
    shopping list should be combined". A link with ?p= (a list someone shared, or Save without script) shows those
    products first, with Save these, as the list is the visitor's own cookie and a link never changes it."""
    entries = shopping.entries(request)
    items = [(slug, count) for slug, count, _saved in entries]
    found = shopping.plan([slug for slug, _count in items], dict(items))
    saved = shopping.saved_prices(request)
    for product in found.products:
        product.saved_at = saved.get(product.listed_as)
        now = getattr(product, "now_single", None)
        product.saved_change = (None if product.saved_at is None or now is None else
                                "down" if now < product.saved_at else "up" if now > product.saved_at else "")
    fewest = request.GET.get("way") == "fewest" and found.fewest is not None
    mine = {slug for slug, _count in items}
    # A shared list, or one product from Save without script: the ones not on the visitor's own list yet.
    mine |= {product.slug for product in found.products}
    linked = [slug for slug in slugs_in(request, WATCHLIST_MAX) if slug not in mine]
    shared = []
    if linked:
        linked_products = products_for_slugs(linked)
        week_lows = offers.week_low_map([product.pk for product in linked_products])
        shared = [(product, offers.summarise(product, week_lows)) for product in linked_products
                  if product.slug not in mine]
    if found.products and not insights.is_bot(request) and request.method == "GET":
        insights.bump_many(DailyPageView, DailyPageView.Kind.WATCHED, [product.slug for product in found.products])
    # Just removed (list_remove): the one product is offered back with how many there were and the price it was saved
    # at. Anything else in the address is ignored, and a price or number that is not one is dropped.
    undo = None
    if request.GET.get("removed") == "1" and len(shared) == 1:
        undo = {"quantity": shopping.quantity(request.GET.get("qty")), "was": ""}
        try:
            was = Decimal(request.GET.get("was", "")).quantize(Decimal("0.01"))
            if Decimal("0") < was < Decimal("100000"):
                undo["was"] = str(was)
        except InvalidOperation:
            pass
    # By each product's address now, for the link to share and for watch.js, whatever address it was saved by.
    current = [product.slug for product in found.products]
    # Just saved from a plan onto a list that held other things (watchlist_save_all): said once, above the total.
    joined, others = (request.GET.get(name, "") for name in ("plan", "with"))
    joined, others = (int(n) if n.isdecimal() and len(n) < 3 else 0 for n in (joined, others))
    context = {
        "joined": joined if others and joined + others == len(items) else 0, "others": others,
        "plan": found, "orders": found.fewest.orders if fewest else found.orders,
        "way": "fewest" if fewest else "cheapest",
        "max_items": shopping.MAX_ITEMS, "max_quantity": shopping.MAX_QUANTITY,
        "shared": shared, "undo": undo, "full": shopping.is_full([slug for slug, _count in items], dict(items), saved),
        "share_url": request.build_absolute_uri(reverse("web:watchlist") + "?p=" + ",".join(current)) if current else "",
        "list_slugs": ",".join(current),
        "meta_title": text(request, "meta.watchlist.title"),
        "noindex": True,
        "alerts_on": mail.enabled(),
    }
    if context["alerts_on"]:
        state = request.GET.get("alert", "")
        state = state if state in SEARCH_ALERT_STATES else ""
        prefill = search_alert_prefill(request)
        if alert_form is None:
            alert_form = SearchAlertForm(initial=prefill, request=request)
        described = search_alert_described(alert_form.cleaned_data if alert_form.is_bound and alert_form.is_valid()
                                           else prefill, request)
        manage_state = request.GET.get("manage", "")
        context.update({
            "alert_form": alert_form,
            "alert_state": state,
            "alert_summary": described,
            "alert_again_url": reverse("web:watchlist") + "#alert",
            "manage_form": manage_form or ManageAlertsForm(),
            "manage_state": manage_state if manage_state in MANAGE_STATES else "",
            "manage_again_url": reverse("web:watchlist") + "#manage",
        })
    response = render(request, "web/watchlist.html", context, status=status)
    response["Cache-Control"] = "private, no-store"   # the visitor's own list
    return response


@require_GET
def watchlist(request):
    """The Watchlist: the visitor's saved products and the cheapest way to buy them, and the Alert me form. The list
    is the visitor's cookie (web/shopping.py), so it works with JavaScript off; ?p= shows a shared list beside it."""
    return watchlist_page(request)


def from_this_site(request):
    """Whether a request came from one of the site's own pages: the browser says so (Sec-Fetch-Site), or its Origin, or
    failing both its Referer, names this site. Save is sent from list pages kept in a shared cache, which cannot carry a
    visitor's own form token, so this stands in for it: another site can never change a visitor's list."""
    site = request.headers.get("Sec-Fetch-Site")
    if site:
        return site == "same-origin"
    here = f"{request.scheme}://{request.get_host()}"
    origin = request.headers.get("Origin")
    if origin:
        return origin == here
    return (request.headers.get("Referer") or "").startswith(here + "/")


def watch_answer(request, slugs, counts, saved, back):
    """The answer to Save, Remove from it and Save these: the new list as JSON for watch.js, else back to ``back``."""
    if "application/json" in request.headers.get("Accept", ""):
        response = JsonResponse({"slugs": slugs, "count": len(slugs), "full": shopping.is_full(slugs, counts, saved)})
    else:
        response = HttpResponseRedirect(back)
        response.status_code = 303
    response["Cache-Control"] = "no-store"
    return shopping.write(response, slugs, secure=request.is_secure(), counts=counts, saved=saved)


def list_state(request):
    entries = shopping.entries(request)
    return ([slug for slug, _count, _saved in entries], {slug: count for slug, count, _saved in entries},
            {slug: price for slug, _count, price in entries if price is not None})


def safe_back(request, fallback):
    """Back to the page the button was on when that is this site's, else ``fallback``."""
    here = f"{request.scheme}://{request.get_host()}"
    referer = request.headers.get("Referer") or ""
    return referer[len(here):] if referer.startswith(here + "/") else fallback


@csrf_exempt
@require_POST
def watchlist_save(request, slug):
    """Save: put a product on the Watchlist, with its cheapest price now as the price it was saved at (worked out
    here, never taken from the page). From watch.js on any page, or the Save button of a shared list without script."""
    if not from_this_site(request):
        return HttpResponseForbidden()
    product = get_object_or_404(Product.objects.active(), slug=slug)
    slugs, counts, saved = list_state(request)
    if shopping.listed_as(slugs, product) is None:
        loaded = products_for_slugs([product.slug])
        best = offers.summarise(loaded[0]).best if loaded else None
        if best is not None:
            saved[product.slug] = best.shown_price
        slugs = shopping.added(slugs, product.slug, counts, saved)
        if product.slug not in slugs:
            saved.pop(product.slug, None)   # full: nothing changes
    return watch_answer(request, slugs, counts, saved, safe_back(request, reverse("web:watchlist")))


@csrf_exempt
@require_POST
def watchlist_unsave(request, slug):
    """Saved, pressed again: take the product off the Watchlist."""
    if not from_this_site(request):
        return HttpResponseForbidden()
    slugs, counts, saved = list_state(request)
    product = Product.objects.filter(slug=slug).first()
    old = shopping.listed_as(slugs, product) if product is not None else None
    return watch_answer(request, shopping.removed(shopping.removed(slugs, slug), old), counts, saved,
                        safe_back(request, reverse("web:watchlist")))


@csrf_exempt
@require_POST
def watchlist_save_all(request):
    """Save these, on a shared list; and watch.js moving a watchlist kept in the browser before 9 Dec 2026 onto the
    list, each with the price it was saved at then (items: slug@price, comma separated), or its cheapest now when it
    has none. Products not on the site are left out."""
    if not from_this_site(request):
        return HttpResponseForbidden()
    wanted, many = [], {}
    for part in (request.POST.get("items") or request.POST.get("p") or "").split(","):
        slug, _at, price = part.strip().partition("@")
        slug, _many, count = slug.partition("~")   # a plan's list says how many of each (web/scenarios.py)
        if shopping.SLUG.match(slug):
            try:
                value = Decimal(price).quantize(Decimal("0.01")) if price else None
            except InvalidOperation:
                value = None
            wanted.append((slug, value if value is not None and Decimal("0") < value < Decimal("100000") else None))
            if count:
                many[slug] = shopping.quantity(count)
    wanted = wanted[:WATCHLIST_MAX]
    # Without a price from then (Save these on a shared list), the price it is saved at is its cheapest now.
    now = {product.slug: offers.summarise(product).best for product in products_for_slugs([slug for slug, _price in wanted])}
    real = set(now)
    # A product renamed since it was saved goes on by its address now.
    moved = dict(ProductAlias.objects.filter(slug__in=[slug for slug, _price in wanted if slug not in real],
                                             product__slug__in=real).values_list("slug", "product__slug"))
    slugs, counts, saved = list_state(request)
    had, joined = len(slugs), 0
    # Put it back, after Remove: the one product goes back with as many as there were (qty).
    again = shopping.quantity(request.POST.get("qty")) if len(wanted) == 1 and request.POST.get("qty") else None
    for slug, price in wanted:
        plan_count = many.get(slug)
        slug = slug if slug in real else moved.get(slug)
        if slug is not None and slug in slugs and plan_count:
            # A plan needs this many: one already on the list goes up to it, never down.
            counts[slug] = max(counts.get(slug, 1), plan_count)
            joined += 1
        elif slug is not None and slug not in slugs:
            if price is None and now[slug] is not None:
                price = now[slug].shown_price
            if price is not None:
                saved[slug] = price
            if again or plan_count:
                counts[slug] = again or plan_count
            slugs = shopping.added(slugs, slug, counts, saved)
            if slug not in slugs:
                saved.pop(slug, None)
                counts.pop(slug, None)
            elif plan_count:
                joined += 1
    # A plan's list says on the page what joined what (testers, 31 Dec 2026: it merged without a word).
    back = reverse("web:watchlist") + (f"?plan={joined}&with={len(slugs) - joined}" if joined and had else "")
    return watch_answer(request, slugs, counts, saved, back)


@require_POST
def search_alert_ask(request):
    """Take the Alert me form. Without JavaScript a good request goes back to the watchlist page, which says
    "Check your inbox" with the alert read back; one with a mistake shows the page again with it marked. With
    JavaScript the form asks for JSON and shows the answer in place. The answer is the same for every address."""
    from catalogue import search_alerts

    wants_json = "application/json" in request.headers.get("Accept", "")
    if request.POST.get("website") or not mail.enabled():
        return HttpResponseRedirect(reverse("web:watchlist"))   # the hidden field is only ever filled by robots
    form = SearchAlertForm(request.POST, request=request)
    if not form.is_valid():
        if wants_json:
            # What is wrong, said in the form (search-alert.js): one line, the price's own when that is it.
            wrong = [str(line) for line in form.errors.get("max", [])]
            if "email" in form.errors:
                wrong.append(text(request, "alerts.form.invalid"))
            return JsonResponse({"state": "invalid", "message": " ".join(wrong)
                                 or text(request, "watchlist.alert.invalid")}, status=400)
        return watchlist_page(request, alert_form=form, status=400)
    data = form.cleaned_data
    if not search_alerts.address_allowed(insights.client_ip(request)):
        state = "busy"
    else:
        try:
            state = search_alerts.ask(data["email"], data["game"], data["type"], data["lang"], data["max"])
        except mail.MailError:
            state = "failed"
    summary = search_alert_described(data, request)
    if wants_json:
        if state == "sent":
            title, message = text(request, "watchlist.alert.done.title"), text(request, "watchlist.alert.done.body", summary=summary)
        else:
            title = text(request, "watchlist.alert.problem")
            message = text(request, "watchlist.alert.busy" if state == "busy" else "alerts.form.failed")
        return JsonResponse({"state": state, "title": title, "message": message, "summary": summary})
    # lang goes in even when empty: without it the page would suggest English again and read it back wrongly.
    params = {"alert": state, "game": data["game"].slug, "lang": data["lang"] or ""}
    if data["type"]:
        params["type"] = data["type"]
    if data["max"] is not None:
        params["max"] = str(data["max"])
    # The list is the visitor's cookie, so the page it goes back to has it already.
    return HttpResponseRedirect(reverse("web:watchlist") + "?" + urlencode(params) + "#alert")


@require_GET
def search_alert_confirm(request, token):
    from catalogue import search_alerts

    alert = search_alerts.confirm(token)
    if alert is None:
        heading, message = text(request, "alerts.gone.title"), text(request, "watchlist.alert.gone.body")
    elif alert.confirmed_at is None:   # the address already has the most confirmed alerts we keep
        heading = text(request, "watchlist.alert.problem")
        message = text(request, "watchlist.alert.full.body", count=search_alerts.MAX_PER_EMAIL)
    else:
        heading = text(request, "watchlist.alert.confirmed.title")
        message = text(request, "watchlist.alert.confirmed.body",
                       summary=search_alerts.alert_summary(alert, store=copy.for_request(request)))
    return render(request, "web/search_alert_done.html", {
        "heading": heading, "message": message, "meta_title": heading, "noindex": True,
        # Notify this device too, once the alert is confirmed (web/push_views.py).
        "push": push_views.box(alert.email) if alert is not None and alert.confirmed_at else None})


@require_GET
def search_alert_stop(request, token):
    from catalogue import search_alerts

    search_alerts.stop(token)
    heading = text(request, "alerts.stopped.title")
    return render(request, "web/search_alert_done.html", {"heading": heading, "message": text(request, "watchlist.alert.stopped.body"),
                                                          "meta_title": heading, "noindex": True})


# Your alerts: one place to see and stop every email alert (catalogue/manage_alerts.py) ---------------

def private_page(response):
    """The Your alerts page names an address: never kept by a cache or indexed, whatever robots.txt says."""
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@require_POST
def manage_ask(request):
    """Take the Your alerts box and email a link to the address if it has alerts. The answer is the same
    whether it has or not. Without JavaScript the visitor goes back to the watchlist page, which says so; an
    address that is not one shows the page again with it marked. With JavaScript (search-alert.js) the box asks
    for JSON and shows the answer in place."""
    from catalogue import manage_alerts

    wants_json = "application/json" in request.headers.get("Accept", "")
    if request.POST.get("website") or not mail.enabled():
        return HttpResponseRedirect(reverse("web:watchlist"))   # the hidden field is only ever filled by robots
    form = ManageAlertsForm(request.POST)
    if not form.is_valid():
        if wants_json:
            return JsonResponse({"state": "invalid"}, status=400)
        return watchlist_page(request, manage_form=form, status=400)
    if manage_alerts.address_allowed(insights.client_ip(request)):
        manage_alerts.ask(form.cleaned_data["email"])
        state = "sent"
    else:
        state = "busy"
    if wants_json:
        if state == "sent":
            return JsonResponse({"state": state, "title": text(request, "watchlist.manage.done.title"),
                                 "message": text(request, "watchlist.manage.done.body")})
        return JsonResponse({"state": state, "message": text(request, "watchlist.manage.busy")})
    return HttpResponseRedirect(reverse("web:watchlist") + "?" + urlencode({"manage": state}) + "#manage")


def manage_groups(request, email):
    """The Your alerts page's groups, in plain words and in this order: back in stock, Track price, drop
    reminders, search alerts, each [{"key", "label", "rows"}] and left out when empty. A row is {"kind", "pk",
    "name", "url", "details", "waiting"}. Three queries however many alerts there are."""
    from catalogue import manage_alerts, search_alerts
    from catalogue.drops import Drop, month_start

    found = manage_alerts.find(email)
    store = copy.for_request(request)
    today = timezone.localdate()

    def row(kind, alert, name, url, details=()):
        return {"kind": kind, "pk": alert.pk, "name": name, "url": url, "details": [d for d in details if d],
                "waiting": alert.confirmed_at is None}

    offered = [days for days, _label in alerts.TRACK_DAYS]

    back, track = [], []
    for alert in found["stock"]:
        product = alert.product
        if alert.max_price is None:
            back.append(row("stock", alert, product.name, product.get_absolute_url()))
            continue
        details = [text(request, "watchlist.manage.price", price=gbp(alert.max_price))]
        if alert.confirmed_at:
            # It looks for the time chosen from the confirmation, and never past the six months any alert is kept.
            ends = alerts.watch_ends(alert) or alert.confirmed_at + timedelta(days=alerts.CONFIRMED_DAYS)
            details.append(text(request, "watchlist.manage.until", date=short_date(ends)))
        # Change opens with the alert's own price and the nearest of the times offered.
        track.append({**row("stock", alert, product.name, product.get_absolute_url(), details),
                      "change": {"price": alert.max_price, "days": min(offered, key=lambda days: abs(
                          days - (alert.watch_days or alerts.CONFIRMED_DAYS)))}})
    reminders = []
    for alert in found["drop"]:
        product_set = alert.product_set
        day = product_set.release_date
        month = month_start(alert.set_month) if day is None and alert.set_month else None
        drop = drop_words(request, Drop(product_set=product_set, day=day, month=month), today)
        reminders.append(row("drop", alert, product_set.name, reverse("web:drops") + f"#drop-{product_set.pk}",
                             [product_set.game.display_short, drop.date_text, drop.when_text]))
    searches = [row("search", alert, search_alerts.alert_summary(alert, store), search_alerts.list_path(alert))
                for alert in found["search"]]
    groups = [("stock", back), ("price", track), ("drops", reminders), ("search", searches)]
    return [{"key": key, "label": text(request, f"watchlist.manage.group.{key}"), "rows": rows}
            for key, rows in groups if rows]


@require_http_methods(["GET", "POST"])
def alerts_manage(request, token):
    """The page a Your alerts link opens: every alert for the link's address, each with a Stop button, and Stop
    all. A stop is a POST with the CSRF token to this same address, and deletes an alert only when it belongs
    to the link's address. It then comes back here with a short line saying what happened. An expired or
    altered link shows the box for a new one. A private link: no third-party script (context_processors), kept
    out of search engines (robots.txt, noindex) and never cached."""
    from catalogue import manage_alerts

    email = manage_alerts.email_for(token)
    if email is None:
        heading = text(request, "watchlist.manage.expired.title")
        return private_page(render(request, "web/alerts_manage.html", {
            "expired": True, "alerts_on": mail.enabled(), "manage_form": ManageAlertsForm(),
            "heading": heading, "meta_title": heading, "noindex": True, "robots": "noindex, nofollow",
        }))
    here = reverse("web:alerts_manage", args=[token])
    if request.method == "POST" and request.POST.get("change"):
        return HttpResponseRedirect(here + change_alert(email, request.POST))
    if request.method == "POST":
        choice = request.POST.get("stop", "")
        if choice == "all":
            done = "all" if manage_alerts.stop_all(email) else ""
        else:
            kind, _, pk = choice.partition("-")
            done = "one" if manage_alerts.stop(email, kind, pk) else ""
        return HttpResponseRedirect(here + (f"?done={done}" if done else ""))
    done = request.GET.get("done", "")
    heading = text(request, "watchlist.manage.title")
    done_keys = {"one": "watchlist.manage.stopped.one", "all": "watchlist.manage.stopped.all",
                 "changed": "watchlist.manage.changed"}
    # A change that was refused opens that alert's Change again, saying why.
    refused = {"price": "alerts.track.price_invalid", "under": "watchlist.manage.change.under"}
    error = request.GET.get("error", "")
    return private_page(render(request, "web/alerts_manage.html", {
        "email": email, "action": here, "groups": manage_groups(request, email),
        "push": push_views.box(email),
        "track_days": alerts.TRACK_DAYS,
        "change_row": request.GET.get("row", "") if error in refused else "",
        "change_error": text(request, refused[error]) if error in refused else "",
        "done": text(request, done_keys[done]) if done in done_keys else "",
        "heading": heading, "meta_title": heading, "noindex": True, "robots": "noindex, nofollow",
    }))


def change_alert(email, data):
    """Change one Track price alert from the Your alerts page's form. Returns where to send the visitor back to on
    the page: what happened, and on a refusal which alert's Change to open again and why."""
    from catalogue import manage_alerts

    pk = data.get("change", "")
    if not str(pk).isdigit():
        return ""
    anchor = f"#alert-stock-{pk}"
    price = track_price(data.get("price", ""))
    if price is None:
        return f"?error=price&row={pk}{anchor}"
    alert = StockAlert.objects.filter(pk=pk, email=manage_alerts.normal(email), max_price__isnull=False).first()
    if alert is None:
        return ""
    listing = alerts.price_listing(alert.product)
    if listing is not None and listing.delivered_price <= price:
        # It is there now: the alert would be sent at once.
        return f"?error=under&row={pk}{anchor}"
    offered = {str(days): days for days, _label in alerts.TRACK_DAYS}
    days = offered.get(data.get("for", ""), alerts.TRACK_DEFAULT_DAYS)
    return f"?done=changed{anchor}" if manage_alerts.change(email, pk, price, days) else ""


@require_GET
def recent_api(request):
    """A row of the products named in ``p`` with live prices, for the home page's recently viewed list.

    The list of what was viewed lives in the browser; the server only prices it.
    """
    from django.template.loader import render_to_string

    products = products_for_slugs(slugs_in(request, RECENT_MAX))
    week_lows = offers.week_low_map([p.pk for p in products])
    rows = [(product, offers.summarise(product, week_lows)) for product in products]
    response = HttpResponse(render_to_string("web/includes/recent_row.html", {"rows": rows}, request=request))
    response["Cache-Control"] = "no-store"
    return response


@require_GET
def picks_api(request):
    """The home page's Picked for you row: in-stock products like those named in ``p`` (viewed and saved)
    and found by the searches in ``s``, the best deals first, each labelled with why it is worth a look.

    What a visitor looked at lives in their browser; the server only ranks and prices, and keeps nothing.
    """
    from django.template.loader import render_to_string

    seen = products_for_slugs(slugs_in(request, RECENT_MAX + WATCHLIST_MAX))
    searches = [term[:80] for term in request.GET.get("s", "").split("|")][:picks.SEARCHES_READ]
    rows = picks.picks(seen + picks.from_searches(searches))
    response = HttpResponse(render_to_string("web/includes/picks_row.html", {"rows": rows}, request=request))
    response["Cache-Control"] = "no-store"
    return response


@require_GET
def note_api(request):
    """Count one home screen event (shown, added, dismissed, opened), or one press of a Compare prices link
    (what=compare, where it was and on which page), so the dashboard can set them beside Buy now and the
    shops' rows; or take a page's report that it was shown (what=here, or what=view for one rendered ahead),
    which marks today's visitor as a browser on that page (insights.mark_browser). Nothing about the visitor is
    kept beyond their row for the day."""
    event = request.GET.get("what", "")
    match = None
    ran = False
    if insights.is_bot(request):
        pass
    elif event in insights.INSTALL_EVENTS:
        insights.bump(DailyPageView, kind=DailyPageView.Kind.INSTALL, key=event)
    elif event == "compare":
        where, page = request.GET.get("where", ""), request.GET.get("page", "")
        if where in clicks.COMPARE_PLACES and page in clicks.PAGES.values():
            insights.bump(DailyPageView, kind=DailyPageView.Kind.TAPS, key=f"{where}:{page}")
    elif event == "view" and not clicks.prefetching(request):
        # A page the browser rendered ahead of a tap (the speculation rules in base.html) was not counted when
        # fetched (web.middleware): the page's script counts it here once it is shown, as the view it is.
        from .middleware import KINDS, kind_and_key

        insights.note_search(request, request.GET.get("search", ""))
        match = page_match(request.GET.get("path", ""))
        if match is not None and match.namespace == "web" and match.url_name in KINDS:
            kind, key = kind_and_key(match)
            lead = (lambda: lead_shop(key)) if kind == KINDS["product"] else None
            insights.record_view(request, kind, key, lead=lead)
            insights.mark_browser(request, kind, key, path=request.GET.get("path", ""))
            ran = True
    elif event == "here" and not clicks.prefetching(request):
        # The page's script reporting in once a page view (site.js): a browser, so a person, on this page now. A
        # search page's report carries its search, counted now (insights.note_search).
        insights.note_search(request, request.GET.get("search", ""))
        from .middleware import KINDS, kind_and_key

        found = page_match(request.GET.get("path", ""))
        if found is not None and found.namespace == "web" and found.url_name in KINDS:
            insights.mark_browser(request, *kind_and_key(found), path=request.GET.get("path", ""))
        else:
            insights.mark_browser(request, path=request.GET.get("path", "") if found is not None else "")
        ran = True
    response = HttpResponse(status=204)
    response["Cache-Control"] = "no-store"
    # The browser ran one of our pages: a click it makes today is a person's (catalogue/clicks.py ran_a_page).
    if ran and request.COOKIES.get(clicks.PAGE_COOKIE) != "1":
        response.set_cookie(clicks.PAGE_COOKIE, "1", max_age=clicks.PAGE_COOKIE_SECONDS, httponly=True,
                            samesite="Lax", secure=request.is_secure())
    # A guide rendered ahead of a tap set no cookie when fetched: its reader is marked once it is shown.
    if match is not None and match.namespace == "web" and match.url_name in insights.GUIDE_READ_PAGES:
        insights.mark_guide_reader(request, response)
    return response


def top_cards_context(product=None, product_set=None):
    """A set's chase cards for a page (top_cards.html, chase_deck.html): {"top_cards": [{"name", "price", "picture"}],
    "top_cards_day", "top_cards_note": which line goes under them, "deck_cards": the ones with a picture, for the
    deck}, from ``product`` (its own Cardmarket set, else its
    set's English one; a Korean product the Japanese set's cards with no prices, cardmarket.chase_cards_for) or
    ``product_set``. Two or three queries."""
    from catalogue import card_sources, cardmarket

    priced = True
    if product is not None:
        cards, row, priced = cardmarket.chase_cards_for(product)
    else:
        cards, row = cardmarket.top_cards_for_set(product_set)
    # Where a card's picture is its English printing: a Pokémon card is marked so (card_pictures), and the other
    # games' sources hold English printings only (card_sources), so every picture of their products in another
    # language is one.
    english = any(card["english"] for card in cards) or bool(
        product is not None and product.language and product.game.slug in card_sources.GAMES
        and any(card["picture"] for card in cards))
    # The line under them: no prices for a Korean product's; where a card's picture is its English printing, said so.
    note = ("product.top_cards.note_unpriced" if not priced and product.language == "ko" else
            "product.top_cards.note_shared" if not priced else
            "product.top_cards.note_english" if english else "product.top_cards.note")
    return {"top_cards": cards, "top_cards_day": row.day if row is not None and cards else None,
            "top_cards_priced": priced, "top_cards_note": note,
            "top_cards_language": product.language_name if product is not None else "",
            "top_cards_like": languages.NAMES["ja"] if product is not None and cardmarket.as_japanese(product)
            and product.game.slug not in cardmarket.ONE_SET else "English",
            # The deck beside a product's name holds only the cards with a picture, so a card never opens blank, and
            # a set with none has no deck: its list in Details has every card (the owner, 3 Dec 2026, of a Digimon
            # card opened as a name on a plain card, chose "Hide the deck, keep the list").
            "deck_cards": [card for card in cards if card["picture"]]}


def page_match(path):
    """The resolved page an address on this site names, or None."""
    from django.urls import Resolver404, resolve

    try:
        return resolve(urlsplit(path)[2])
    except (Resolver404, ValueError):
        return None


def per_pack(cheapest, product):
    """The cheapest price shared over the packs the product holds, or None when it holds fewer than two, the number
    is not known, or the single packs' band does not believe it (catalogue/contents.py believable)."""
    from catalogue.contents import product_price_a_pack

    return product_price_a_pack(cheapest.shown_price if cheapest else None, product)


def guides_line(request, cheapest):
    """The line under the product page's price box leading to the guides, or None before any is published. The
    owner, 28 Oct 2026: it named the parents' guide, and should be for everyone new to this, leading to every
    guide, as more are written. A sold-out page leads to the scams guide when one is set to show there."""
    if not cheapest:
        door = guide_doors.door("sold_out")
        if door:
            return door
    if not guide_doors.current()["live"]:
        return None
    return {"url": reverse("web:guides"), "line": text(request, "product.guides.learn")}


@require_GET
def find(request):
    """Find with Rip (web/find.py): a question a screen, then the list the answers lead to."""
    words = lambda key, **kw: text(request, key, **kw)   # noqa: E731
    found = find_steps.step(request, words)
    if isinstance(found, str):
        return HttpResponseRedirect(found)
    return render(request, "web/find.html", {
        "step": found, "steps": find_steps.STEPS, "meta_title": words("find.title"), "noindex": True,
    })


@require_GET
def voice_search(request):
    """A spoken search (web/rip_list.py hear), from the microphone in every search box, or one typed into the Ask Rip
    popup (via=typed): Rip reads what the phone heard or what was typed
    against the site's sets, so "delta rain" opens Delta Reign. One product opens its search, several the list
    builder's choices; otherwise the plain search runs on the words heard, with its sound-alike fix. Only the
    microphone's script links here; it is never cached or indexed."""
    said = " ".join(request.GET.get("q", "").split())[:300]
    via = request.GET.get("via", "")
    typed = via in ("typed", "box")   # from the Ask Rip popup's box or a search bar: shown as asked, not said
    plain = {"q": said, **({"game": request.GET["game"]} if request.GET.get("game") else {})}
    plain_url = f"{reverse('web:search')}?{urlencode(plain)}"
    made = None
    if not said:
        target = reverse("web:search")
    elif via == "box" and (named_exactly(said) or (not rip_list.reads_as_request(said)
                                                   and plain_finds(said, request.GET.get("game", "")))):
        # A search bar's words that name products the plain search finds ("surging sparks etb"): straight to it,
        # instant and free. Rip reads only the rest (the owner, 15 Nov 2026: "the same ask rip technology in to the
        # search bar"). A product's own name is never a request, whatever words it holds ("... Japanese Booster
        # Box", "... Christmas Gift Set"): the search lists that product first.
        target = plain_url
    else:
        made = rip_list.hear(request, said, row_key="search" if via == "box" else "voice")
        target = rip_list.found_target(made, plain_url, search_box=via == "box", on=rip_list.on_list(request.GET),
                                       **({"asked": said} if typed else {"said": said}))
        if (via == "box" and not rip_list.reads_as_request(said) and made.state == "made"
                and target.startswith(reverse("web:search") + "?") and "asked=" in target):
            # Words that named no product (the plain search found nothing, so Rip was asked): what he found is the
            # closest, not the thing named, and the page says so (a test of the site, 15 Dec 2026: an exact title
            # "returned Crown Zenith bundles" under "Rip found these for" it).
            target += "&missed=1"
        if made.state in RIP_HELPED:
            askrip.mark_helped(request)
    if request.headers.get("X-Rip-Sheet") == "1":
        # The Ask popup's own request (ask-input.js): Rip's reply to small talk, Chirp first, to show in the popup
        # itself (the owner, 15 Nov 2026, from the suggestions), or else where to go.
        chat = rip_list.kept_chat(made.token) if made is not None and made.token else ""
        chirp = text(request, "askrip.chat.chirp") if chat else ""
        response = JsonResponse({"go": target, "chat": f"{chirp} {chat}".strip() if chat else ""})
    else:
        response = HttpResponseRedirect(target)
    askrip.keep_count(request, response)   # a reply to small talk is one of their questions (rip_list.hear)
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


# What Rip did for a visitor that counts as helping them, for the clicks after it (askrip.mark_helped): products or a
# list found, or a reply to small talk.
RIP_HELPED = ("made", "chat")


@require_safe
def search_help(request):
    """Rip on a search that found nothing (web/rip_help.py), asked by the search page's script once the page is shown
    (site.js, rip_help.HEADER): his line and the closest products the site has, as JSON for the page to put in, or
    only why not. Never for robots, nor cached or indexed."""
    from django.template.loader import render_to_string

    from catalogue.response_times import BROWSER, caller_of

    if request.headers.get(rip_help.HEADER) != "1":
        raise Http404
    words = " ".join(request.GET.get("q", "").split())[:300]
    game = request.GET.get("game", "")[:60]
    if caller_of(request.headers.get("User-Agent", "")) != BROWSER:
        helped = rip_help.Helped("closed")
    else:
        helped = rip_help.help_for(request, words, game if game in rip_list.games() else "")
    if helped.products:
        askrip.mark_helped(request)
    html = render_to_string("web/includes/rip_help.html", {"products": helped.products},
                            request=request) if helped.products else ""
    response = JsonResponse({"state": helped.state, "say": helped.say, "html": html})
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def near_searches(request, words, narrowed):
    """What a search that found nothing offers instead, as (label, links): each link a search of the whole site that
    does find something, with how many products it will show.

    ``narrowed``: a game, a filter or the page itself (a game's or a set's) held the search to part of the site. Then
    the same words across the whole site come first, on their own where they find anything: "egg" typed on Pokemon's
    page finds nothing there and thirteen products elsewhere. Otherwise, and where the whole site has nothing for
    the words either, the closest searches that do (catalogue.search.suggestions). One count where the words are on
    the site, at most SUGGEST_TRIES more where they are not, and only ever on a search that found nothing."""
    store = copy.for_request(request)
    everything = Product.objects.for_lists()

    def link(near, count):
        # The number the search will show: words that name a type it holds open on that type alone (_browse).
        named = understand(near)["type"]
        if named:
            count = apply_search(everything, near)[0].filter(product_type=named).count() or count
        return {"words": near, "url": f"{reverse('web:search')}?{urlencode({'q': near})}",
                "count": copy.get("browse.count." + ("one" if count == 1 else "other"), store, count=f"{count:,}")}

    if narrowed:
        count = apply_search(everything, words)[0].count()
        if count:
            return copy.get("browse.no_results.wider", store), [link(" ".join(words.split()), count)]
    return (copy.get("browse.no_results.meant", store),
            [link(near, count) for near, count in suggestions(words, everything)])


def named_exactly(words):
    """Whether typed words are a product's name, whole and as written (any letter case). One query."""
    return Product.objects.active().filter(name__iexact=" ".join(words.split())).exists()


def plain_finds(words, game=""):
    """Whether the plain search finds anything for typed words, as the search page reads them (catalogue.search
    read_query: "cheapest delta booster pack under £5" is "delta booster pack"). Words it reads as nothing but an order
    ("cheapest") find the whole list. One query."""
    asked = read_query(words)
    if not asked.words or codes.barcode(words):
        return True   # a barcode is never a question for Rip: the search finds its product or says it has none
    products = Product.objects.active()
    if game:
        products = products.filter(game__slug=game)
    found, _ = apply_search(products, asked.words)
    return found.exists() or bool(codes.by_sku(words, products))   # or a shop's stock code (catalogue/codes.py)


def gbp_text(value):
    """A price limit as said: £5, £12.50."""
    return f"£{value:,.0f}" if value == value.to_integral_value() else f"£{value:,.2f}"


# Search by photo: what Rip says of each state is its own where the list builder's would not fit.
PHOTO_STATES = ("nothing", "empty", "closed")


# The camera in a search box (ask-input.js) opens the phone's own camera or photos at once and sends what is chosen
# from the page it is on, marked with this header: the owner, 1 Dec 2026: "When you press the photo button make it
# open camera or photo gallery not take to another page yet once you have selected the photo then it can redirect to
# the page if it has too".
PHOTO_SCRIPT = "X-Photo"


@require_http_methods(["GET", "POST"])
def search_photo(request):
    """Search by photo (web/rip_list.py photo_search_target), from the camera in every search box: a photo of a
    product or a list goes to Rip, as one of the visitor's Ask Rip questions. Without script the camera is a plain
    link here, so the form needs no token on the cached pages around it, and the page says what a photo costs. With
    script (PHOTO_SCRIPT) the camera asks here first for the form's token, or none when Rip takes no photo now (the
    script then opens this page, which says why), and sends the photo itself, told where to go next. Nothing here is
    cached or indexed."""
    by_script = request.headers.get(PHOTO_SCRIPT) == "1"
    if request.method == "POST":
        if request.POST.get("website"):
            return HttpResponseRedirect(reverse("web:search_photo"))   # the hidden field is only ever filled by robots
        made = rip_list.make(request, "", photo=request.FILES.get("photo"))
        if made.state in RIP_HELPED:
            askrip.mark_helped(request)
        if by_script:
            response = JsonResponse({"go": rip_list.photo_search_target(made)})
        else:
            response = HttpResponseRedirect(rip_list.photo_search_target(made))
            response.status_code = 303
        askrip.keep_count(request, response)
        response["Cache-Control"] = "no-store"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response
    if by_script:
        box = rip_list.box(request)
        response = JsonResponse({"token": get_token(request) if box["open"] and box["left"] else ""})
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response
    state = request.GET.get("state", "")
    box = rip_list.box(request, state if state in rip_list.STATES else "")
    if not box["open"] and not box["state"]:
        box["state"] = "closed"
    if box["state"] in PHOTO_STATES:
        box["state_key"] = f"find.photo.{box['state']}"
    response = render(request, "web/find_photo.html", {
        "box": box, "meta_title": text(request, "find.photo.title"), "noindex": True,
    })
    response["Cache-Control"] = "private, no-store"
    return response


@require_http_methods(["GET", "POST"])
def find_list(request):
    """Build a shopping list with Rip (web/rip_list.py), on Find. The form posts and the page comes back with the
    products Rip found to choose from (?made=), kept for a day, or what happened instead (?state=). It works without
    script; nothing here is cached or indexed."""
    if request.method == "POST":
        if request.POST.get("website"):
            return HttpResponseRedirect(reverse("web:find_list"))   # the hidden field is only ever filled by robots
        made = rip_list.make(request, request.POST.get("wants", ""), photo=request.FILES.get("photo"))
        if made.state in RIP_HELPED:
            askrip.mark_helped(request)
        response = HttpResponseRedirect(rip_list.list_target(made))
        response.status_code = 303
        askrip.keep_count(request, response)
        response["Cache-Control"] = "no-store"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response
    token = request.GET.get("made", "")[:40]
    found = rip_list.kept(token) if token else None
    browse = rip_list.kept_browse(token) if found else None
    if found and not found[2] and browse:   # a general request alone: its list
        return HttpResponseRedirect(rip_list.browse_url(browse, asked=found[0]))
    state = request.GET.get("state", "")
    state = "gone" if token and found is None else state if state in rip_list.STATES else ""
    wants, photo, wanted = found if found else ("", False, None)
    response = render(request, "web/find_list.html", {
        "box": rip_list.box(request, state), "wants": wants, "photo": photo, "wanted": wanted,
        # Rip's reply to small talk, in his bubble (rip_list.read_chat).
        "chat": rip_list.kept_chat(token) if found else "",
        "browse_url": rip_list.browse_url(browse) if browse else "",
        "max_quantity": shopping.MAX_QUANTITY,
        "meta_title": text(request, "find.list.title"), "noindex": True,
    })
    response["Cache-Control"] = "private, no-store"
    return response


def people_only(view):
    """For what only a person's browser asks for (a share picture, the words of a shared post): a crawler or any
    other bot that names itself is refused at once, before anything is read or drawn. robots.txt asks them not to
    come (NOT_PAGES); this is for the ones that come anyway, and costs them nothing but the asking."""
    from functools import wraps

    from catalogue.response_times import BROWSER, NO_NAME, caller_of

    @wraps(view)
    def guarded(request, *args, **kwargs):
        if caller_of(request.headers.get("User-Agent", "")) not in (BROWSER, NO_NAME):
            response = HttpResponseForbidden("This is made for a person sharing a product, not for crawlers.\n",
                                             content_type="text/plain")
            response["X-Robots-Tag"] = "noindex, nofollow"
            return response
        return view(request, *args, **kwargs)

    return guarded


def post_product(slug):
    """The product a Share as post is about, with its buyable offers and the week's lows (offers.summarise), or 404."""
    product = get_object_or_404(
        Product.objects.active().for_lists().prefetch_related(offers.buyable_prefetch()), slug=slug)
    return product, offers.summarise(product, offers.week_low_map([product.pk]))


@require_GET
@people_only
def product_post(request, slug):
    """Share as post (web/share.py): the caption, and where the picture is."""
    product, summary = post_product(slug)
    response = JsonResponse({
        "caption": share.post_caption(product, summary, copy.for_request(request)),
        "image": request.build_absolute_uri(reverse("web:product_post_image", args=[product.slug])),
        "name": product.name,
    })
    response["X-Robots-Tag"] = "noindex"
    response["Cache-Control"] = "no-store"
    return response


@require_GET
@people_only
def ask_rip_card(request, slug):
    """Rip's answer as a card to share (web/share.py rip_card), PNG, while the answer is kept (?ask=)."""
    product = get_object_or_404(Product.objects.active(), slug=slug)
    kept = askrip.answer_for(product, request.GET.get("ask", ""))
    if kept is None:
        raise Http404("That answer is no longer kept.")
    response = HttpResponse(share.rip_card(product, kept, copy.for_request(request)), content_type="image/png")
    response["X-Robots-Tag"] = "noindex"
    response["Cache-Control"] = f"private, max-age={askrip.ANSWER_SECONDS}"
    return response


@require_GET
@people_only
def product_post_image(request, slug):
    """Share as post: the square picture, PNG."""
    product, summary = post_product(slug)
    response = HttpResponse(share.post_image(product, summary, copy.for_request(request)), content_type="image/png")
    response["X-Robots-Tag"] = "noindex"
    response["Cache-Control"] = f"private, max-age={share.POST_SECONDS}"
    return response


@require_GET
@people_only
def product_story_image(request, slug):
    """Share to story: the tall picture, PNG (web/share.py). The Story button is a link to it that saves it, so it
    works without script; share.js hands it to the phone's share sheet instead."""
    product, summary = post_product(slug)
    # Amazon's offer among the shops, with its notice on the picture when it leads (share.with_amazon).
    share.with_amazon(product)
    # It wears the season that is on (Black Friday, Christmas...; share.story_theme): staff may name one to look ahead.
    png = share.story_image(product, summary, copy.for_request(request), theme=share.story_theme_for(request))
    response = HttpResponse(png, content_type="image/png")
    response["X-Robots-Tag"] = "noindex"
    response["Cache-Control"] = f"private, max-age={share.POST_SECONDS}"
    return response


def share_links(request, product, page_url, cheapest=None):
    """The product page's Share panel. Each network's link names where it was shared (utm_source), so analytics
    shows which one sends visitors; the link to copy by hand is the plain address. Reddit takes a link, a title
    and the post's text (reddit_text); Instagram and TikTok take no link from a web page, so their buttons copy
    one to paste."""
    def tagged(source):
        return f"{page_url}?{urlencode({'utm_source': source, 'utm_medium': 'social', 'utm_campaign': 'product_share'})}"

    return {
        "link": page_url,
        # WhatsApp takes one text: what it is and costs, then the link its preview is drawn from.
        "whatsapp": "https://wa.me/?" + urlencode({
            "text": f"{share.whatsapp_text(product, cheapest, copy.for_request(request))} {tagged('whatsapp')}"}),
        "reddit": "https://www.reddit.com/submit?" + urlencode({
            "url": tagged("reddit"), "title": text(request, "product.share.reddit_title", product=product.name),
            "text": share.reddit_text(cheapest, copy.for_request(request)),
        }),
        "instagram": tagged("instagram"),
        "tiktok": tagged("tiktok"),
        "copy": tagged("copy_link"),
        "native": tagged("share_sheet"),
        # Share to story: the picture to save or share, and the link copied for the story's link sticker.
        "story": tagged("instagram_story"),
        "story_image": reverse("web:product_story_image", args=[product.slug]),
        "story_file": f"{product.slug}-story.png",
    }


# alerts.ask answers "sent" for an address that already has the alert or is at its limit, so the page never tells a
# stranger about one.
ALERT_STATES = ("sent", "invalid", "failed")
# A price alert can also have a price that is not one ("price") or is not below the cheapest now ("under").
TRACK_STATES = ALERT_STATES + ("price", "under")


def track_price(raw):
    """The price typed in the Track price form, in pounds, or None when it is not one the form takes."""
    from catalogue.search_alerts import MAX_PRICE, MIN_PRICE

    try:
        value = Decimal(raw.replace("£", "").replace(",", "").strip()).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    return value if value.is_finite() and MIN_PRICE <= value <= MAX_PRICE else None


@require_GET
def shopping_list(request):
    """The shopping list's old address: the Watchlist is the one list since 9 Dec 2026, so it sends people there for
    good, keeping the way the plan was shown (?way=fewest)."""
    url = reverse("web:watchlist") + ("?way=fewest" if request.GET.get("way") == "fewest" else "")
    return HttpResponsePermanentRedirect(url)


def back_to_list(request):
    """To the Watchlist, keeping the way it was shown (?way=fewest)."""
    url = reverse("web:watchlist") + ("?way=fewest" if request.POST.get("way") == "fewest" else "")
    response = HttpResponseRedirect(url)
    response.status_code = 303
    response["Cache-Control"] = "no-store"
    return response


@require_POST
def list_remove(request, slug):
    """Remove, on the Watchlist: back to the list without it, and with the way to put it back. The address names what
    was removed, how many and the price it was saved at, so the list shows it once more above the rest with Put it
    back (watchlist_page ``undo``): the fix list, 15 Dec 2026, "Watchlist remove no undo". Nothing is kept anywhere
    for it: opened again later, the address only offers the product as any shared link does."""
    slugs, counts, saved = list_state(request)
    response = back_to_list(request)
    if slug in slugs and shopping.SLUG.match(slug):
        undo = {"p": slug, "removed": "1", "qty": counts.get(slug, 1)}
        if saved.get(slug) is not None:
            undo["was"] = saved[slug].quantize(Decimal("0.01"))
        if request.POST.get("way") == "fewest":
            undo["way"] = "fewest"
        response["Location"] = f"{reverse('web:watchlist')}?{urlencode(undo)}"
    return shopping.write(response, shopping.removed(slugs, slug),
                          secure=request.is_secure(), counts=counts, saved=saved)


@require_POST
def list_quantity(request, slug):
    """How many of a product, on the Watchlist: a form with its own Update button, so it works without script."""
    slugs, counts, saved = list_state(request)
    if slug in counts:
        counts[slug] = shopping.quantity(request.POST.get("quantity"))
    return shopping.write(back_to_list(request), slugs, secure=request.is_secure(), counts=counts, saved=saved)


@require_POST
def list_add_many(request):
    """Add the products Rip found (web/rip_list.py) to the list, each with its quantity: pick_<n> names a product and
    qty_<n> how many. A product already on it takes the new quantity. Products that are not on the site are left out."""
    picks = []
    for n in range(rip_list.MAX_ITEMS):
        slug = request.POST.get(f"pick_{n}", "")
        if shopping.SLUG.match(slug):
            picks.append((slug, shopping.quantity(request.POST.get(f"qty_{n}"))))
    # Each with its cheapest price now as the price it was saved at, as Save does.
    real = {product.slug: offers.summarise(product).best for product in products_for_slugs([slug for slug, _count in picks])}
    slugs, counts, saved = list_state(request)
    for slug, count in picks:
        if slug in real:
            if slug not in slugs and real[slug] is not None:
                saved[slug] = real[slug].shown_price
            slugs = shopping.added(slugs, slug, counts, saved)
            if slug in slugs:
                counts[slug] = count
            else:
                saved.pop(slug, None)
    return shopping.write(back_to_list(request), slugs, secure=request.is_secure(), counts=counts, saved=saved)


@csrf_exempt
@require_POST
def list_clear(request):
    """Clear the Watchlist: its own form, or the swipe page's Clear (watch.js), which cannot carry a form token."""
    if not from_this_site(request):
        return HttpResponseForbidden()
    if "application/json" in request.headers.get("Accept", ""):
        response = JsonResponse({"slugs": [], "count": 0, "full": False})
    else:
        response = HttpResponseRedirect(reverse("web:watchlist"))
        response.status_code = 303
    return shopping.write(response, [], secure=request.is_secure())


@require_POST
def ask_rip(request, slug):
    """Ask Rip (web/askrip.py): put a visitor's question about this product to Claude and show the answer. Without
    script the browser is sent back to the product page, which shows the answer from the cache under its code (?ask=)
    or what happened instead (?ask_state=). ask.js sends X-Ask-Rip and gets the box alone, as JSON, to swap in."""
    from django.template.loader import render_to_string

    from . import askrip

    product = get_object_or_404(Product.objects.active().select_related("game", "product_set"), slug=slug)
    back = product.get_absolute_url()
    if request.POST.get("website"):
        return HttpResponseRedirect(back)   # the hidden field is only ever filled by robots
    # A suggested question (the buttons under the box) is sent instead of whatever was typed.
    asked = askrip.ask(request, product, request.POST.get("suggested") or request.POST.get("question", ""))
    if asked.state == "answered":
        askrip.mark_helped(request)
    if request.headers.get("X-Ask-Rip") == "1":
        box = askrip.box(request, product, asked.state, asked.token)
        # The Amazon link under an answer about price or stock, as the product page gives it.
        amazon_rows = list(Listing.objects.filter(product=product, is_active=True,
                                                  retailer__source_type=Retailer.Source.AMAZON).select_related("retailer"))
        amazon_rip = None if amazon_offer(amazon_rows) else search_link(
            product, "amazon", amazon_search_url(product, amazon_rows), "amazon_rip")
        html = render_to_string("web/includes/ask_rip.html", {"ask": box, "product": product, "track_on": True,
                                                              "amazon_rip": amazon_rip}, request=request) if box else ""
        response = JsonResponse({"state": asked.state, "html": html})
    else:
        query = urlencode({"ask": asked.token} if asked.token else {"ask_state": asked.state})
        response = HttpResponseRedirect(f"{back}?{query}#ask")
        response.status_code = 303
    askrip.keep_count(request, response)
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


REPORT_STATES = ("sent", "busy", "reason")
REPORT_PAGE = "page"   # ?report=page: the form for the whole page, with every shop on it to choose from


@require_POST
def report_listing(request, slug):
    """Take a visitor's report that a shop's offer is wrong (Report beside each offer on the product page), or that the
    page itself is (Report a problem in the price box), into the Message us inbox and Reports and corrections
    (inbox.service.report), and send them back to the product with how it went. No name
    or email is asked for; the hidden field and the hourly limit keep robots out. Works without JavaScript."""
    product = get_object_or_404(Product.objects.active(), slug=slug)
    back = product.get_absolute_url()
    pk = request.POST.get("listing", "")
    listing = (Listing.objects.filter(pk=pk, product=product).select_related("retailer", "product").first()
               if pk.isdigit() else None)
    if request.POST.get("website") or listing is None and pk != REPORT_PAGE:
        return HttpResponseRedirect(back)   # the hidden field is only ever filled by robots
    reason = request.POST.get("reason", "")
    if reason not in inbox.REPORT_REASONS:
        return HttpResponseRedirect(f"{back}?report={listing.pk if listing else REPORT_PAGE}&report_state=reason#report")
    try:
        inbox.report(listing, reason, request.POST.get("note", ""), product=product, ip=insights.client_ip(request))
        state = "sent"
    except inbox.Refused:
        state = "busy"
    return HttpResponseRedirect(f"{back}?report_state={state}#report")


@require_POST
def alert_ask(request, slug):
    """Take an email address for a back-in-stock alert, or with ``track`` a price alert (a price and how long
    to keep looking), and send the confirmation. Works without JavaScript."""
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email

    product = get_object_or_404(Product.objects.active(), slug=slug)
    back = product.get_absolute_url()
    if request.POST.get("website") or not mail.enabled():
        return HttpResponseRedirect(back)   # the hidden field is only ever filled by robots
    form = "track" if request.POST.get("track") else "alert"
    max_price = days = None
    if form == "track":
        max_price = track_price(request.POST.get("price", ""))
        if max_price is None:
            return HttpResponseRedirect(f"{back}?track=price#track")
        listing = alerts.price_listing(product)
        if listing is not None and listing.delivered_price <= max_price:
            # It is already there: the alert would be sent at once.
            return HttpResponseRedirect(f"{back}?track=under#track")
        offered = {str(n): n for n, _ in alerts.TRACK_DAYS}
        days = offered.get(request.POST.get("for", ""), alerts.TRACK_DEFAULT_DAYS)
    email = request.POST.get("email", "").strip()
    try:
        validate_email(email)
    except ValidationError:
        state = "invalid"
    else:
        # One connection asks only so often, whoever's address it types (alerts.address_allowed). Past that it is
        # told what it is told when the email could not be sent: try again later.
        if not alerts.address_allowed(insights.client_ip(request)):
            state = "failed"
        else:
            try:
                state = alerts.ask(product, email, max_price=max_price, days=days)
            except mail.MailError:
                state = "failed"
    return HttpResponseRedirect(f"{back}?{form}={state}#{form}")


@require_GET
def alert_confirm(request, token):
    alert = alerts.confirm(token)
    if alert is None:
        heading, message, product = text(request, "alerts.gone.title"), text(request, "alerts.gone.body"), None
    elif alert.confirmed_at is None:   # the address already has the most confirmed alerts we keep
        heading = text(request, "alerts.full.title")
        message = text(request, "alerts.full.body", count=alerts.MAX_PER_EMAIL)
        product = alert.product
    else:
        heading = text(request, "alerts.confirmed.title")
        if alert.max_price is not None:
            ends = alerts.watch_ends(alert) or alert.confirmed_at + timedelta(days=alerts.CONFIRMED_DAYS)
            message = text(request, "alerts.confirmed.price", product=alert.product.name, price=f"£{alert.max_price}",
                           date=short_date(timezone.localtime(ends).date()))
        else:
            message = text(request, "alerts.confirmed.preorder" if alerts.wants_preorder(alert) else "alerts.confirmed.body",
                           product=alert.product.name)
        product = alert.product
    return render(request, "web/alert_done.html", {
        "heading": heading, "message": message, "product": product, "meta_title": heading, "noindex": True,
        # Notify this device too, once the alert is confirmed (web/push_views.py).
        "push": push_views.box(alert.email) if alert is not None and alert.confirmed_at else None})


@require_GET
def alert_stop(request, token):
    product = alerts.stop(token)
    heading = text(request, "alerts.stopped.title")
    message = text(request, "alerts.stopped.body")
    return render(request, "web/alert_done.html", {"heading": heading, "message": message, "product": product,
                                                    "meta_title": heading, "noindex": True})


# Drop tracker ------------------------------------------------------------------------------------

DROP_STATES = ("sent", "invalid", "failed", "busy")
# What a visitor reads after asking for a reminder: (heading, message) keys per state. "sent" is the answer
# for any address, new, already signed up or at its limit, so the page never tells a stranger about one.
DROP_STATE_COPY = {
    "sent": ("drops.done.sent.title", "drops.done.sent.body"),
    "invalid": ("drops.done.problem.title", "alerts.form.invalid"),
    "failed": ("drops.done.problem.title", "alerts.form.failed"),
    "busy": ("drops.done.problem.title", "drops.form.busy"),
}


COUNTDOWN_DAYS = 6   # a live countdown only for drops this week; later ones just say how many days


def drop_words(request, drop, today):
    """Attach the words a drop shows about its date: ``date_text`` ("Fri 23 Oct", "November 2026" for a
    month-only drop, nothing for an undated one) and ``when_text`` ("Out in 5 days", "Out tomorrow", "Out
    today", "Day not announced yet", "Came out 3 days ago"), and ``countdown`` (the drop's start, for a live
    countdown) when it is one to six days away."""
    from django.utils.formats import date_format

    drop.countdown = None
    if drop.undated:
        drop.date_text, drop.when_text = "", text(request, "new.coming_soon.tbc")
        return drop
    if drop.day is None:
        drop.date_text = date_format(drop.month, "F Y")
        drop.when_text = text(request, "drops.when.month")
        return drop
    drop.date_text = date_format(drop.day, "D j M")
    days = (drop.day - today).days
    if days < 0:
        drop.when_text = text(request, "drops.when.out_yesterday" if days == -1 else "drops.when.out", days=-days)
    elif days == 0:
        drop.when_text = text(request, "drops.when.today")
    else:
        drop.when_text = text(request, "drops.when.tomorrow" if days == 1 else "drops.when.days", days=days)
        if days <= COUNTDOWN_DAYS:
            drop.countdown = drop.starts_at.isoformat()
    return drop


def out_now_queryset():
    """Out now on the drops page and the home page: what the old Latest drops page listed (released in the last
    few weeks or just listed by shops) that a shop has in stock now and that is out. A product whose release date
    (its own or its set's) is still to come, by the UK date, stays under Coming soon however a shop marks it: a
    shop taking orders early is not the release. Undated products count by their shops alone."""
    return latest_drops_queryset().in_stock().filter(Q(release__isnull=True) | Q(release__lte=timezone.localdate()))


def in_stock_offers(products):
    """Narrow each product's ``offers`` (buyable_prefetch) to its in-stock ones, for a list that is about stock
    now (Out now, the In stock tab and filter): its card then leads with the cheapest shop that has it, never
    a cheaper pre-order. A product whose cheapest offer was a pre-order is marked ``narrowed``, so the card
    leaves out the Price check, which was worked out on that cheaper price."""
    for product in products:
        offers_now = [offer for offer in product.offers if offer.availability == Listing.Availability.IN_STOCK]
        product.narrowed = bool(product.offers) and (not offers_now or offers_now[0] is not product.offers[0])
        product.offers = offers_now
    return products


def drops_url(show="soon", game=None):
    params = {}
    if show == "out":
        params["show"] = "out"
    if game is not None:
        params["game"] = game.slug
    return reverse("web:drops") + (f"?{urlencode(params)}" if params else "")


@require_safe
@cached_page
def drops(request):
    """The drops page, one place for new sets: Coming soon (every set still to come, soonest first, each with
    its cheapest UK pre-order and one button, Pre-order or Remind me) and Out now (products just out and in
    stock, as product cards, with the sets just out that no shop has in stock yet). ?show=out picks Out now;
    a game chip (?game=) keeps one game's in both. Both are plain links, so the page works without script."""
    from django.utils.formats import date_format

    from catalogue import drop_alerts
    from catalogue import drops as tracker

    show = "out" if request.GET.get("show") == "out" else "soon"
    today = timezone.localdate()
    upcoming, recent = tracker.tracker(today)
    waiting = [drop for drop in recent if not drop.in_stock]   # just out, but no shop has it in stock
    # Out now's count per game, with the game's own fields, so the chips need no query of their own.
    game_fields = ("game", "game__name", "game__short_name", "game__slug", "game__sort_order")
    out_rows = (Product.objects.filter(pk__in=out_now_queryset().values("pk"))
                .order_by().values(*game_fields).annotate(n=Count("pk")))
    known = {}
    out_counts = {}
    for row in out_rows:
        known[row["game"]] = Game(pk=row["game"], name=row["game__name"], short_name=row["game__short_name"],
                                  slug=row["game__slug"], sort_order=row["game__sort_order"], is_active=True)
        out_counts[row["game"]] = row["n"]
    soon_counts, waiting_counts = {}, {}
    for drop in upcoming:
        soon_counts[drop.product_set.game_id] = soon_counts.get(drop.product_set.game_id, 0) + 1
        known[drop.product_set.game_id] = drop.product_set.game
    for drop in waiting:
        waiting_counts[drop.product_set.game_id] = waiting_counts.get(drop.product_set.game_id, 0) + 1
        known[drop.product_set.game_id] = drop.product_set.game
    games = sorted(known.values(), key=lambda game: (game.sort_order, game.name))
    chosen = next((game for game in games if game.slug == request.GET.get("game")), None)
    if chosen is not None:
        upcoming = [d for d in upcoming if d.product_set.game_id == chosen.pk]
        waiting = [d for d in waiting if d.product_set.game_id == chosen.pk]

    def total(counts):
        return counts.get(chosen.pk, 0) if chosen else sum(counts.values())

    soon_total = total(soon_counts)
    out_total = total(out_counts) + len(waiting)
    tab_counts = {"soon": soon_total, "out": out_total}
    chips = [
        {"game": game, "url": drops_url(show, game),
         "count": soon_counts.get(game.pk, 0) if show == "soon" else out_counts.get(game.pk, 0) + waiting_counts.get(game.pk, 0)}
        for game in games
    ]
    # A chip for a game with nothing in this section is a dead end; the chosen one stays so it can be cleared.
    chips = [chip for chip in chips if chip["count"] or chip["game"] == chosen]
    heading = text(request, "drops.title")
    context = {
        "heading": heading,
        "show": show,
        "tabs": [{"key": key, "label": text(request, f"drops.tab.{key}"), "count": tab_counts[key],
                  "url": drops_url(key, chosen)} for key in ("soon", "out")],
        "chips": chips,
        "chosen": chosen,
        "all_url": drops_url(show),
        # Out now has its own address, so its own title and description, not Coming soon's.
        "meta_title": text(request, "meta.drops.out.title" if show == "out" else "meta.drops.title"),
        "meta_description": text(request, "meta.drops.out.description" if show == "out" else "meta.drops.description"),
        "canonical_url": request.build_absolute_uri(drops_url(show, chosen)),
        "structured_json": ld_json(breadcrumbs_json(request, [(heading, reverse("web:drops"))])),
    }
    if show == "out":
        for drop in waiting:
            drop_words(request, drop, today)
        base = out_now_queryset()
        if chosen is not None:
            base = base.filter(game=chosen)
        context.update({"waiting": waiting, "game": chosen})
        return _browse(request, context, base_queryset=base, fixed_game=chosen, default_ordering=DROPS_ORDER,
                       template="web/drops.html", stock_now=True)

    reminders_on = mail.enabled()
    try:
        open_remind = int(request.GET.get("remind", ""))
    except ValueError:
        open_remind = None
    for drop in upcoming:
        drop_words(request, drop, today)
        drop.out = drop.day is not None and drop.day <= today
        drop.remind = reminders_on and not drop.undated and drop_alerts.can_send(drop.day)
        drop.remind_open = drop.remind and drop.pk == open_remind
    labels = {
        tracker.WEEK: text(request, "drops.group.week"),
        tracker.MONTH: text(request, "drops.group.month"),
        tracker.UNDATED: text(request, "drops.group.undated"),
    }
    context["groups"] = [
        {"key": key, "label": labels.get(key) or date_format(month, "F Y"), "drops": rows}
        for key, month, rows in tracker.group(upcoming, today)
    ]
    context["reminders_on"] = reminders_on
    from . import page_questions

    context["faq"] = page_questions.drops(request, upcoming, chosen, today)
    return render(request, "web/drops.html", context)


def ask_for_drop(request, product_set, restocks=False):
    """Take the form's address for this set's reminder, with restock emails after it when ``restocks`` (every
    alert, from the home page's drop spotlight). Returns a state from DROP_STATES."""
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email

    from catalogue import drop_alerts

    email = request.POST.get("email", "").strip()
    try:
        validate_email(email)
    except ValidationError:
        return "invalid"
    if not drop_alerts.address_allowed(insights.client_ip(request)):
        return "busy"
    try:
        return drop_alerts.ask(product_set, email, restocks=restocks)
    except mail.MailError:
        return "failed"


def drop_ask(request, set_id):
    """A reminder for one drop. POST takes the address and, without JavaScript, sends the visitor to this same
    address with ?state= (a page saying what happened, safe to reload); with JavaScript the drop card asks for
    JSON and shows the message in place. GET shows that page."""
    from catalogue import drop_alerts
    from catalogue.drops import upcoming_drop

    product_set = get_object_or_404(ProductSet.objects.select_related("game"), pk=set_id, game__is_active=True)
    # Every alert is asked for from the home page's drop spotlight, and its pages lead back there.
    home = (request.POST if request.method == "POST" else request.GET).get("from") == "home"
    back = reverse("web:home") + "#drop-spotlight" if home else reverse("web:drops") + f"#drop-{product_set.pk}"
    if request.method == "POST":
        if request.POST.get("website") or not mail.enabled():
            return HttpResponseRedirect(back)   # the hidden field is only ever filled by robots
        restocks = request.POST.get("every") == "1"
        upcoming = upcoming_drop(product_set) is not None and drop_alerts.can_send(product_set.release_date)
        if not upcoming and not (restocks and drop_alerts.can_ask(product_set, restocks=True)):
            raise Http404("That drop has passed.")
        state = ask_for_drop(request, product_set, restocks)
        if "application/json" in request.headers.get("Accept", ""):
            title, body = DROP_STATE_COPY[state]
            return JsonResponse({"state": state, "message": text(request, body, set=product_set.name)})
        return HttpResponseRedirect(f"{reverse('web:drop_ask', args=[product_set.pk])}?state={state}"
                                    + ("&from=home" if home else ""))
    if request.method != "GET":
        return HttpResponse(status=405)
    state = request.GET.get("state")
    if state not in DROP_STATES:
        return HttpResponseRedirect(back)
    title, body = DROP_STATE_COPY[state]
    heading = text(request, title)
    return render(request, "web/drop_done.html", {
        "heading": heading, "message": text(request, body, set=product_set.name), "back_url": back,
        "meta_title": heading, "noindex": True,
    })


@require_GET
def drop_confirm(request, token):
    from catalogue import drop_alerts

    alert = drop_alerts.confirm(token)
    if alert is None:
        heading, message, back = text(request, "alerts.gone.title"), text(request, "drops.gone.body"), reverse("web:drops")
    else:
        heading = text(request, "drops.confirmed.title")
        if alert.restocks:
            out = not drop_alerts.can_send(alert.product_set.release_date)
            key = "drops.confirmed.body_out" if out else "drops.confirmed.body_all"
            message = text(request, key, set=alert.product_set.name, days=drop_alerts.RESTOCK_DAYS)
        else:
            message = text(request, "drops.confirmed.body", set=alert.product_set.name)
        back = reverse("web:drops") + f"#drop-{alert.product_set_id}"
    return render(request, "web/drop_done.html", {
        "heading": heading, "message": message, "back_url": back, "meta_title": heading, "noindex": True,
        # Notify this device too, once the reminder is confirmed (web/push_views.py).
        "push": push_views.box(alert.email) if alert is not None and alert.confirmed_at else None})


@require_GET
def drop_stop(request, token):
    from catalogue import drop_alerts

    drop_alerts.stop(token)
    heading = text(request, "drops.stopped.title")
    return render(request, "web/drop_done.html", {"heading": heading, "message": text(request, "alerts.stopped.body"),
                                                  "back_url": reverse("web:drops"), "meta_title": heading,
                                                  "noindex": True})


INBOX_COOKIE = "rr_inbox"


def remember_thread(response, request, conversation):
    response.set_cookie(INBOX_COOKIE, conversation.token, max_age=inbox.KEEP_DAYS * 86400,
                        httponly=True, samesite="Lax", secure=request.is_secure())
    return response


def contact(request):
    """Message us. No account and no email needed: the visitor gets a private link to the thread."""
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email

    values = {"body": "", "name": "", "email": ""}
    error = ""
    if request.method == "POST":
        if request.POST.get("website"):
            return HttpResponseRedirect(reverse("web:contact"))   # the hidden field is only ever filled by robots
        values = {k: request.POST.get(k, "").strip() for k in values}
        try:
            if not values["body"]:
                raise ValueError("empty")
            if values["email"]:
                validate_email(values["email"])
            conversation = inbox.start(values["body"], name=values["name"], email=values["email"])
        except ValueError:
            error = "contact.form.empty"
        except ValidationError:
            error = "contact.form.invalid"
        except inbox.Refused:
            error = "contact.form.busy"
        else:
            response = HttpResponseRedirect(conversation.get_absolute_url() + "?sent=1#reply")
            return remember_thread(response, request, conversation)
    elif request.method != "GET":
        return HttpResponse(status=405)
    existing = Conversation.objects.filter(token=request.COOKIES.get(INBOX_COOKIE, "")).first()
    return render(request, "web/contact.html", {
        "values": values, "error": error, "existing": existing, "max_length": inbox.MAX_LENGTH,
        "meta_title": text(request, "contact.title"), "canonical_url": request.build_absolute_uri(request.path),
    })


def contact_thread(request, token):
    conversation = get_object_or_404(Conversation, token=token)
    state = ""
    if request.method == "POST" and request.POST.get("forget") == "1":
        # A button, not the link itself: mail scanners open links in emails and would delete the address unasked.
        if conversation.email:
            inbox.forget_email(conversation)
            conversation.email = ""
        state = "forgot"
    elif request.method == "POST":
        body = request.POST.get("body", "").strip()
        if request.POST.get("website") or not body:
            return HttpResponseRedirect(conversation.get_absolute_url())
        try:
            inbox.add(conversation, body)
        except inbox.Refused:
            state = "closed" if conversation.closed else "busy"
        else:
            return HttpResponseRedirect(conversation.get_absolute_url() + "?sent=1#reply")
    elif request.method != "GET":
        return HttpResponse(status=405)
    elif request.GET.get("forget") == "1" and conversation.email:
        state = "forget"
    elif request.GET.get("sent") == "1":
        state = "sent"
    messages_list = list(conversation.messages.all())
    response = render(request, "web/contact_thread.html", {
        "conversation": conversation, "thread": messages_list, "state": state, "max_length": inbox.MAX_LENGTH,
        "waiting": bool(messages_list) and messages_list[-1].from_visitor,
        "meta_title": text(request, "contact.thread.title"), "noindex": True,
    })
    response["Cache-Control"] = "no-store"
    if request.user.is_staff:
        return response   # the owner looking from admin should not take the visitor's thread as their own
    return remember_thread(response, request, conversation)


LIST_SHOP_FIELDS = ("name", "shop_url", "email", "discount_code", "discount_terms", "message")


@sensitive_post_parameters("email")
def list_shop(request):
    """A shop asks to be listed (inbox/shops.py): its website goes to the shop checker, and the owner approves it in
    admin. Works without JavaScript; a sent form goes on to the thanks page by redirect, so reloading it sends nothing
    twice. A robot's form, a shop that already asked and a new enquiry all reach the same thanks."""
    from inbox import shops

    values = dict.fromkeys(LIST_SHOP_FIELDS, "")
    error = ""
    if request.method == "POST":
        try:
            length = int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = shops.MAX_BODY + 1
        if length > shops.MAX_BODY:
            # Refused before the fields are looked at. Django's own DATA_UPLOAD_MAX_MEMORY_SIZE caps what the
            # CSRF check reads first.
            return HttpResponse(status=413)
        thanks = HttpResponseRedirect(reverse("web:list_shop_thanks"))
        if request.POST.get("website"):
            return thanks   # the hidden field is only ever filled by robots
        values = {name: request.POST.get(name, "")[:shops.MAX_MESSAGE * 2].strip() for name in LIST_SHOP_FIELDS}
        try:
            cleaned = shops.clean(**values)
            shops.ask(cleaned, insights.client_ip(request))
        except shops.Invalid as exc:
            error = f"listshop.form.{exc.args[0]}_invalid"
        except shops.Refused:
            error = "listshop.form.busy"
        else:
            return thanks
    elif request.method != "GET":
        return HttpResponse(status=405)
    from . import badge

    return render(request, "web/list_shop.html", {
        "values": values, "error": error, "limits": {"name": shops.MAX_NAME, "url": shops.MAX_URL,
                                                     "message": shops.MAX_MESSAGE, "code": shops.MAX_CODE,
                                                     "terms": shops.MAX_TERMS},
        "badges": badge.badges(text(request, "listshop.badge.alt")),
        "meta_title": text(request, "listshop.title"),
        "meta_description": text(request, "meta.listshop.description"),
        "canonical_url": request.build_absolute_uri(reverse("web:list_shop")),
    })


@require_GET
def list_shop_thanks(request):
    heading = text(request, "listshop.thanks.title")
    return render(request, "web/list_shop_thanks.html", {"heading": heading, "meta_title": heading, "noindex": True})


REMOVE_SHOP_FIELDS = ("name", "shop_url", "email", "message")


@require_http_methods(["GET", "POST"])
def remove_shop(request):
    """A shop asks to come off RipRaptor (inbox/shops.py ask_removal), beside List your shop. The owner, 14 Nov 2026:
    "leave a remove shop request next to the list my shop button". Nothing changes until the owner checks it is the
    shop's own request and takes it off in admin. Works without JavaScript; a sent form goes on to the thanks page,
    whatever happened, so the page never says whether a shop already asked."""
    from inbox import shops

    values = dict.fromkeys(REMOVE_SHOP_FIELDS, "")
    error = ""
    if request.method == "POST":
        try:
            length = int(request.META.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = shops.MAX_BODY + 1
        if length > shops.MAX_BODY:
            return HttpResponse(status=413)
        thanks = HttpResponseRedirect(reverse("web:remove_shop_thanks"))
        if request.POST.get("website"):
            return thanks   # the hidden field is only ever filled by robots
        values = {name: request.POST.get(name, "")[:shops.MAX_MESSAGE * 2].strip() for name in REMOVE_SHOP_FIELDS}
        try:
            shops.ask_removal(shops.clean(**values), insights.client_ip(request))
        except shops.Invalid as exc:
            error = f"listshop.form.{exc.args[0]}_invalid"
        except shops.Refused:
            error = "listshop.form.busy"
        else:
            return thanks
    return render(request, "web/remove_shop.html", {
        "values": values, "error": error,
        "limits": {"name": shops.MAX_NAME, "url": shops.MAX_URL, "message": shops.MAX_MESSAGE},
        "meta_title": text(request, "listshop.remove.title"), "noindex": True,
    })


@require_GET
def remove_shop_thanks(request):
    heading = text(request, "listshop.remove.thanks.title")
    return render(request, "web/remove_shop_thanks.html", {"heading": heading, "meta_title": heading,
                                                            "noindex": True})


# The phone's own launch screen when the site is opened from its icon (Android draws it from the manifest), and the
# first colour of the site's opening after it (--launch-ground in tokens.css, site.css The app's opening), so one hands
# over to the other with nothing to see. The site's dark page: the owner, 23 Nov 2026, wanted the launch screen to
# "match the site: dark background". The icons on it have no background of their own, so no box shows round the raptor.
LAUNCH_GROUND = "#14161c"   # the installed app's own colour (android/twa-manifest.json); the page is #141519 since 9 Dec 2026, a shade apart
# The places a long press on the app's icon offers: (the label's key, the page, the icon drawn by android/art.py).
APP_SHORTCUTS = (("site.nav.deals", "deals", "deals"), ("site.nav.drops", "drops", "drops"),
                 ("site.nav.watchlist", "watchlist", "watchlist"), ("site.nav.swipe", "deck", "swipe"))


@require_safe
def manifest(request):
    """The web app manifest, so a phone can pin RipRaptor to its home screen, with the places a long press on its
    icon offers (APP_SHORTCUTS, the Play app's too: android/twa-manifest.json). No push. The service worker
    (web/android_app.py) is for the site opened as an app only."""
    data = {
        "id": "/",
        "lang": "en-GB",
        "categories": ["shopping"],
        "name": settings.RIPRAPTOR_SITE_NAME,
        "short_name": settings.RIPRAPTOR_SITE_NAME,
        "description": text(request, "meta.default.description"),
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": LAUNCH_GROUND,
        "theme_color": LAUNCH_GROUND,
        "icons": [
            {"src": static("img/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("img/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": static("img/icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [
            {"name": text(request, key), "url": reverse(f"web:{name}"),
             "icons": [{"src": static(f"img/app-shortcut-{icon}.png"), "sizes": "192x192", "type": "image/png"}]}
            for key, name, icon in APP_SHORTCUTS
        ],
    }
    response = JsonResponse(data, content_type="application/manifest+json")
    response["Cache-Control"] = "public, max-age=86400"
    return response


@require_GET
def admin_manifest(request):
    """The admin as its own home screen app: opens on the admin home and offers the owner's daily pages as
    shortcuts. Its scope is the whole site, not /admin/ alone: the owner goes from Admin to public pages all day
    (View site, a product, a theme's See it now), and outside an app's scope Android Chrome puts its own bar
    across the top (a cross, the page's title and the address), which he asked to lose on 23 Nov 2026. Public,
    like any manifest: the browser fetches it without a login, and every admin page it names still asks for one."""
    shortcuts = [
        ("Things to check", "Checks", reverse("checks")),
        ("Messages", "Messages", reverse("admin:inbox_conversation_changelist") + "?unread__exact=1"),
        ("Crawl health", "Crawl", reverse("crawl")),
        ("Insights", "Insights", reverse("insights")),
    ]
    icon = [{"src": static("img/admin-icon-96.png"), "sizes": "96x96", "type": "image/png"}]
    data = {
        "id": "/admin/",
        "name": f"{settings.RIPRAPTOR_SITE_NAME} admin",
        "short_name": "RR admin",
        "description": f"Run {settings.RIPRAPTOR_SITE_NAME}: things to check, messages, shops and insights.",
        "start_url": reverse("admin:index"),
        "scope": "/",
        "display": "standalone",
        "background_color": "#1f2430",
        "theme_color": "#417690",   # the admin header, so the status bar runs into it
        "icons": [
            {"src": static("img/admin-icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static("img/admin-icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": static("img/admin-icon-maskable-512.png"), "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [{"name": name, "short_name": short, "url": url, "icons": icon} for name, short, url in shortcuts],
    }
    response = JsonResponse(data, content_type="application/manifest+json")
    response["Cache-Control"] = "public, max-age=86400"
    return response


# Game, set and product pages with anything after a "?": a game or set page's filters, sort and later pages, and a
# product page's report and alert links. Each names the same page without it as its canonical address, so none is
# meant for a search engine. Combined, the filters are without end (sport, maker, box type, price, language, sort,
# stock, the badges...): from 22:31 on 30 Nov 2026, minutes after the sports filters went live, the website answered
# about two requests a second all day and night with three people on at most, a third of the server's processors.
# The owner, 2 Dec 2026: "There's never that many people including bots I don't think". The plain addresses, the
# sitemap and the price lists (/prices/<game>/?type=, each its own canonical page) are untouched.
CRAWL_TRAPS = ["Disallow: /games/*?", "Disallow: /products/*?", "Disallow: /plan/*?"]
# What is left under /products/<product>/ since product pages moved (catalogue/product_urls.py) is no page: the share
# pictures, each drawn when asked for (about two seconds of a processor), the words for a shared post, and the report
# and Ask Rip forms. The morning after the move, 5 Dec 2026, OpenAI's and Anthropic's crawlers read every product at
# its new address and followed the Story link on each: share pictures were 41% of the website's processor time, the
# processors sat at 95% for an hour and the reader was held from reading a single shop. The owner, sent "high at 90
# for a long time" by the server: "Any reason you can see". /products/<product>/ itself stays open, so a crawler can
# follow it to the page.
NOT_PAGES = ["Disallow: /products/*/post", "Disallow: /products/*/story.png", "Disallow: /products/*/rip.png",
             "Disallow: /products/*/ask/", "Disallow: /products/*/report/"]


@require_safe
def gone(request):
    """410 Gone for addresses that were never this site's (web/urls.py): the not-found page a person sees anyway, with
    its search box, and a status that tells search engines to drop the address. Not indexed."""
    response = render(request, "404.html", status=410)
    response["X-Robots-Tag"] = "noindex"
    return response


def robots_txt(request):
    private = ["Disallow: /admin/", "Disallow: /go/", "Disallow: /search/", "Disallow: /api/", "Disallow: /swipe/", "Disallow: /watchlist/",
               "Disallow: /shopping-list/", "Disallow: /alerts/", "Disallow: /contact/c/", "Disallow: /refer/", "Disallow: /r/",
               "Disallow: /dashboard/", *CRAWL_TRAPS, *NOT_PAGES]
    lines = ["User-agent: *", *private, ""]
    # Named so a crawler that only honours its own section still gets the same answer.
    for agent in AI_CRAWLERS:
        lines += [f"User-agent: {agent}", "Allow: /", *private, ""]
    # The parts by kind of page first (sitemap_index), then the whole list: the same addresses either way.
    lines += ["Sitemap: " + request.build_absolute_uri(reverse("web:sitemap_index")),
              "Sitemap: " + request.build_absolute_uri("/sitemap.xml")]
    return HttpResponse("\n".join(lines) + "\n", content_type="text/plain")


@require_safe
def sitemap_whole(request):
    """Every address in one list (web/sitemaps.py), served from its kept copy (web/sitemap_files.py)."""
    from django.contrib.sitemaps.views import sitemap

    from . import sitemap_files
    from .sitemaps import SITEMAPS

    return sitemap_files.serve(request, sitemap_files.WHOLE, lambda: sitemap(request, sitemaps=SITEMAPS))


@require_safe
def sitemap_section(request, section):
    """One kind of page's addresses (sitemap_index), served from its kept copy (web/sitemap_files.py)."""
    from django.contrib.sitemaps.views import sitemap

    from . import sitemap_files
    from .sitemaps import SITEMAPS

    return sitemap_files.serve(request, section, lambda: sitemap(request, sitemaps=SITEMAPS, section=section))


@require_safe
def sitemap_index(request):
    """The sitemap as an index of its parts, one for each kind of page (products, games, sets, types, guides, weekly
    wraps and so on, web/sitemaps.py), each at /sitemap-<kind>.xml. The owner's comparison of 4 Dec 2026 advised
    splitting the one flat list by type: nothing ranks for it, but Search Console then reports how many product pages
    are indexed apart from the rest, which is how the changes of that day are measured. A kind with nothing in it
    (Black Friday out of season, guides before one is published) is left out, so no part is ever empty. Each kind's
    addresses are read once, as /sitemap.xml reads them. Served from its kept copy (web/sitemap_files.py)."""
    from django.contrib.sitemaps.views import index

    from . import sitemap_files

    return sitemap_files.serve(request, sitemap_files.INDEX, lambda: index(
        request, sitemap_files.live_sitemaps(), sitemap_url_name="web:sitemap_section"))


@require_GET
def indexnow_key(request, key):
    """The IndexNow key file (catalogue/indexnow.py): the search engines read it to check the pages sent are ours."""
    from catalogue import indexnow

    if key != indexnow.key():
        raise Http404
    return HttpResponse(key, content_type="text/plain; charset=utf-8")


# How an assistant should repeat one of our prices, in the order llms.txt gives them (Site wording, meta.llms.quote.*).
LLMS_QUOTE_RULES = ("meta.llms.quote.checked", "meta.llms.quote.link", "meta.llms.quote.changes",
                    "meta.llms.quote.shop", "meta.llms.quote.unknown")


@require_safe
def llms_txt(request):
    """A plain description of the site for AI crawlers, with the pages worth reading."""
    games = (
        Game.objects.filter(is_active=True)
        .annotate(product_count=Count("products", filter=Q(products__is_active=True)))
        .filter(product_count__gt=0)
        .order_by("-product_count", "name")
    )
    # The home page's own count: UK shops with a current price, never eBay, Amazon or a shop not being read, so an
    # AI answer repeating it repeats the truth.
    shops = pricing.shops_compared()
    lines = [
        f"# {settings.RIPRAPTOR_SITE_NAME}",
        "",
        f"> {text(request, 'meta.llms.summary')}",
        "",
        text(request, 'about.introduction'),
        "",
        f"Prices are in pounds, include UK delivery, and come from {shops} UK shops. "
        "Each product page lists every shop's price with stock and the time it was checked, "
        "and links to the shop to buy. Nothing is sold here.",
        "",
        # Straight after what the prices are: a price repeated without its time, shop and link is how a stale one
        # gets passed on as ours.
        f"## {text(request, 'meta.llms.quote.title')}",
        "",
        *[f"- {text(request, key)}" for key in LLMS_QUOTE_RULES],
        "",
        f"## {text(request, 'about.why.title')}",
        "",
        *[f"- {point['title']}: {point['body']}" for point in why_points(request)],
        "",
        f"## {text(request, 'askrip.shop.title')}",
        "",
        f"Rip is the site's AI shopping assistant, behind the Ask button on every page. "
        f"[More about Ask Rip]({request.build_absolute_uri(reverse('web:ask_rip_about'))}).",
        "",
        *[f"- {item['title']}: {item['body']}" for item in ask_rip_helps(request)],
        "",
        "## Games",
        "",
    ]
    # Each game's line quotes the numbers its own page does (game_counts: the page's line, its description and its
    # questions read the same count), each named for what it counts.
    for game in games:
        listed, in_stock, stock_shops = game_counts(game)
        if in_stock and stock_shops:
            stock = f"{in_stock:,} in stock now at {stock_shops:,} UK shop{'' if stock_shops == 1 else 's'}"
        elif in_stock:
            stock = f"{in_stock:,} in stock now with an eBay or Amazon seller, none at a UK shop"
        else:
            stock = "none in stock now"
        lines.append(f"- [{game.name}]({request.build_absolute_uri(game.get_absolute_url())}): "
                     f"{listed:,} sealed product{'' if listed == 1 else 's'} listed, {stock}")
    lines += [
        "",
        "Listed counts every sealed product of the game on the site. In stock counts those a seller has now, and the "
        "shops are the UK shops with one in stock (never eBay or Amazon). Each game's page gives the same figures, the cheapest product of "
        "each main kind in stock with its shop, delivered price and the time it was checked, and answers to common "
        "questions about prices, delivery and stock.",
        "",
        "## Pages",
        "",
        f"- [Every game and set]({request.build_absolute_uri(reverse('web:games'))})",
        f"- [Upcoming drops with dates and pre-order prices]({request.build_absolute_uri(reverse('web:drops'))})",
        f"- [How it works]({request.build_absolute_uri(reverse('web:about'))})",
        f"- [{text(request, 'about.compare.title')}]({request.build_absolute_uri(reverse('web:compare'))}): "
        f"{text(request, 'about.compare.description')}",
        f"- [{text(request, 'plan.title')}]({request.build_absolute_uri(reverse('web:plan'))}): "
        f"{text(request, 'meta.plan.description')}",
        f"- [Usual UK prices]({request.build_absolute_uri(reverse('web:prices'))}): "
        f"{text(request, 'browse.prices.intro')}",
        f"- [Ask Rip]({request.build_absolute_uri(reverse('web:ask_rip_about'))}): {text(request, 'meta.askrip.description')}",
        f"- [Terms and disclosures]({request.build_absolute_uri(reverse('web:terms'))})",
        f"- [Sitemap]({request.build_absolute_uri('/sitemap.xml')}): every product on sale, coming soon or priced "
        "in the last month, and every game and set",
        "",
    ]
    # The usual UK price of every product, a page a game: what an assistant asked "what does a booster box usually
    # cost in the UK" should read.
    from .price_list import ON_RECORD

    priced = list(Game.objects.filter(is_active=True, products__is_active=True, products__price_basis__in=ON_RECORD)
                  .distinct().order_by("name"))
    if priced:
        lines += ["## Usual UK prices", "",
                  text(request, "browse.prices.how", days=fair_price.WINDOW_DAYS), ""]
        lines += [f"- [{text(request, 'browse.prices.title', game=game.name)}]"
                  f"({request.build_absolute_uri(reverse('web:prices_game', args=[game.slug]))})" for game in priced]
        lines.append("")
    lines += [f"## {text(request, 'about.faq.title')}", ""]
    for question, answer in about_faq(request):
        lines += [f"### {question}", "", answer, ""]
    # The published guides and the Fair Price Checker: plain advice for parents and new collectors, the pages an
    # assistant asked "is this a fair price" or "what should I buy my child" should point to.
    from guides.models import Guide

    guides = list(Guide.objects.filter(is_published=True).order_by("position", "pk").values_list("slug", "title", "one_line_answer"))
    if guides:
        lines += ["## Guides", ""]
        lines += [f"- [{title}]({request.build_absolute_uri(reverse('web:guide', args=[slug]))}): {answer}"
                  for slug, title, answer in guides]
        lines += [f"- [{text(request, 'guides.compare.title')}]({request.build_absolute_uri(reverse('web:guide_compare'))}): "
                  f"{text(request, 'guides.compare.answer')}"]
        lines += [f"- [{text(request, 'guides.checker.title')}]({request.build_absolute_uri(reverse('web:fair_price'))}): "
                  f"{text(request, 'guides.checker.intro')}", ""]
    return HttpResponse("\n".join(lines), content_type="text/markdown; charset=utf-8")


@staff_member_required
@not_for_editors
def insights_page(request):
    """What visitors look at, search for and click. Staff only, under admin."""
    try:
        days = min(max(int(request.GET.get("days", 30)), 1), 365)
    except ValueError:
        days = 30
    data = insights.report(days)
    why = traffic.explain(store=copy.for_request(request))
    for day in data["by_day"]:
        day["burst"] = day["date"] in why["burst_dates"]
    context = {**admin.site.each_context(request), "title": "Insights", **data, "why": why,
               "click_cap": clicks.CLICKS_PER_HOUR}
    return render(request, "admin/insights.html", context)


def posted_price_moved(request, listing):
    """True when the form posted a price and the listing's (or found row's) price is no longer that price."""
    if "price" not in request.POST:
        return False
    return price_moved(request.POST["price"], listing)


def price_moved(posted, listing):
    """True when the listing's (or found row's) price is no longer the posted one."""
    if listing.price is None:
        return posted != ""
    try:
        return Decimal(posted) != listing.price
    except (InvalidOperation, ValueError):
        return True


# Most rows one tap of Things to check's tick boxes answers.
TICKED_LIMIT = 100
CHANGED = "That {} has changed since the page loaded. Check it again below."


def offer_tap(action, listing):
    """Hide, This price is right or Show it anyway, for one listing. Returns what the page says."""
    from catalogue import autopilot, judge, sanity

    if action == "hide":
        # The other shops were judged against this price: without it they may be fine. The autopilot
        # never answers a price the owner hid.
        autopilot.hide(listing)
        autopilot.owner_hid(listing)
        judge.note_owner(f"offer:{listing.pk}", "hid")
        return (f"Hidden: {listing.product.name} at {listing.retailer.name}. "
                "Tick show on site on the listing to bring it back.")
    sanity.trust(listing)
    judge.note_owner(f"offer:{listing.pk}", "same")
    return (f"Counted: £{listing.price} for {listing.product.name} at {listing.retailer.name}. It stays counted "
            f"while it moves less than {sanity.TRUST_BAND * 100:.0f}% for {sanity.TRUST_DAYS} days.")


def language_tap(request):
    """Another language, for one doubtful or excluded price: it moves to the same product in the language chosen, the
    site's own or one made for it (catalogue/language_move.py). Only at the price the owner looked at."""
    from django.contrib import messages

    from catalogue import language_move
    from catalogue.signals import clear_list_caches

    listing = get_object_or_404(Listing.objects.select_related("product__game", "product__product_set", "retailer"),
                                pk=request.POST.get("listing"), product__is_active=True)
    if posted_price_moved(request, listing):
        messages.warning(request, CHANGED.format("price"))
        return
    home, price, shop = listing.product, listing.price, listing.retailer.name
    try:
        _answer, target, made = language_move.move(listing, request.POST.get("language", ""),
                                                   request.POST.get("name", ""), request.user.pk)
    except language_move.Refused as refused:
        messages.error(request, str(refused))
        return
    clear_list_caches(force=True)
    where = (f"{target.name}, a new product. Set its pack count and picture on its Admin page if they differ"
             if made else f"{target.name}, which the site had already")
    messages.success(request, f"Moved: £{price} at {shop} is on {where}. {home.name} no longer counts it. Undo is "
                              "under Sorted for you.")


def found_tap(action, row):
    """Yes, link it or No, not this, for one page the stockist finder found. Returns what the page says."""
    from catalogue import finder, judge

    if action == "link_found":
        finder.link(row)
        judge.note_owner(f"found:{row.pk}", "same")
        return f"Linked: {row.suggested.name} at {row.retailer.name}. The next read of the shop checks its price and stock."
    finder.ignore(row)
    judge.note_owner(f"found:{row.pk}", "different")
    return f"Noted: {row.retailer.name} is not asked about {row.suggested.name} again."


def apart_tap(keep, other):
    """Not the same, for one pair of possible duplicates. Returns what the page says."""
    from catalogue import autopilot, judge

    autopilot.owner_apart(keep, other)
    judge.note_owner(judge.pair_key(keep, other), "different")
    return f"Noted: {other.name} is not {keep.name}. They are not suggested together again."


def merge_pair_tap(keep, other):
    """Merge one possible duplicate pair the owner ticked, as the Merge these button does for its group."""
    from django.db import transaction

    from catalogue import judge
    from catalogue.management.commands.merge_duplicates import merge_with_undo

    with transaction.atomic():
        merge_with_undo(keep, other, "You ticked Merge ticked", by_owner=True)
        judge.note_owner(judge.pair_key(keep, other), "same")


def pks_in(values):
    """The product ids in posted values such as "12" and "12:34", for checks.duplicates(among)."""
    return sorted({int(part) for value in values for part in str(value).split(":") if part.isdigit()})


def ticked_tap(request):
    """One tap for every ticked row of a list: hide them, count them, link them, say no to them or keep
    pairs apart. Each row is answered as its own button would, and only while it is as the page showed
    it. Returns the ticks answered, for the page to mark without reloading."""
    from django.contrib import messages

    from catalogue import checks
    from catalogue.signals import clear_list_caches

    do, picks = request.POST.get("do", ""), request.POST.getlist("pick")[:TICKED_LIMIT]
    if do not in ("trust", "hide", "link_found", "not_found", "apart", "merge") or not picks:
        messages.warning(request, "Tick at least one row first, then tap what to do with them.")
        return []
    # Only the ticked products are looked at: each pair is offered, or not, on its own two products.
    groups = checks.duplicates(among=pks_in(picks)) if do in ("apart", "merge") else []
    pairs = {f"{keep.pk}:{other.pk}": (keep, other) for keep, others in groups for other in others}
    # Several pairs merged in one tap: confirmed with their count, and never a pair whose names differ or one Claude
    # is not sure is one product (judge.bulk_merge_bar). Those are merged one at a time, by the pair's own button.
    # The owner, 15 Dec 2026: "Never bulk merge fairly sure ... add confirm with count".
    several = do == "merge" and len(set(picks)) > 1
    if several and request.POST.get("confirmed") != "1":
        messages.warning(request, f"Nothing was merged. Tick I checked every ticked pair, then tap Merge ticked, to "
                                  f"merge the {len(set(picks))} ticked pairs.")
        return []
    if several:
        from catalogue import judge

        judge.attach_answers([], [], [], groups)
    done, changed, barred = [], 0, 0
    for pick in dict.fromkeys(picks):
        first, _, second = pick.partition(":")
        if do in ("apart", "merge"):
            pair = pairs.get(pick)
            if pair is None or not pair[0].is_active or not pair[1].is_active:
                changed += 1
                continue
            if several and judge.bulk_merge_bar(pair[1]):
                barred += 1
                continue
            if do == "apart":
                apart_tap(*pair)
            else:
                merge_pair_tap(*pair)
        elif not first.isdigit():
            changed += 1
            continue
        elif do in ("trust", "hide"):
            listing = Listing.objects.select_related("product", "retailer").filter(pk=first, is_active=True).first()
            if listing is None or price_moved(second, listing):
                changed += 1
                continue
            offer_tap(do, listing)
        else:
            row = checks.found_waiting().select_related("retailer", "suggested").filter(pk=first).first()
            if row is None or price_moved(second, row):
                changed += 1
                continue
            found_tap(do, row)
        done.append(pick)
    if done and do != "not_found":
        clear_list_caches(force=True)
    n = len(done)
    rows = f"{n} row{'s' if n != 1 else ''}"
    said = {
        "trust": f"Counted {n} price{'s' if n != 1 else ''}.",
        "hide": f"Hidden {n} price{'s' if n != 1 else ''}. Tick show on site on a listing to bring it back.",
        "link_found": f"Linked {rows}. The next read of each shop checks its price and stock.",
        "not_found": f"Noted {rows}: the shops are not asked about them again.",
        "apart": f"Noted {n} pair{'s' if n != 1 else ''} as not the same.",
        "merge": f"Merged {n} pair{'s' if n != 1 else ''}. The old addresses redirect to the kept products, and each "
                 "merge is listed under Sorted for you, with Undo.",
    }[do]
    if n:
        messages.success(request, said)
    if changed:
        messages.warning(request, f"{changed} ticked row{'s' if changed != 1 else ''} had changed since the page "
                                  "loaded. Check again below.")
    if barred:
        messages.warning(request, f"{barred} ticked pair{'s were' if barred != 1 else ' was'} not merged: the names "
                                  "differ, or Claude is not sure it is one product. Merge each with its own Same "
                                  "button if it is.")
    return done


# Pairs Claude could not tell about, listed on Things to check, the newest first. 30 until 29 Dec 2026, when 238 waited
# and the other 208 could not be reached: whoever cleared them worked from links kept earlier, to products since gone.
UNSURE_SHOWN = 500


def split_by_claude(groups, waits):
    """(the possible duplicate pairs for the owner, how many Claude has still to look at). While Claude is sorting them
    (``waits``, judge.pairs_waiting_reason, is empty) a pair it has not answered yet is not the owner's to do."""
    if waits:
        return groups, 0
    kept, waiting = [], 0
    for keep, others in groups:
        mine = [other for other in others if getattr(other, "claude", None) is not None]
        waiting += len(others) - len(mine)
        if mine:
            kept.append((keep, mine))
    return kept, waiting


SECTION_SHOWN = 100


def duplicate_sections(groups):
    """The possible duplicate pairs in four sections, most certain first: (level label, count, [(keep, other)]).
    A level with no pairs is left out."""
    from catalogue.management.commands.merge_duplicates import CERTAINTY_LABELS

    rows = [(keep, other) for keep, others in groups for other in others]
    # The ones a tap may merge first, and at most SECTION_SHOWN of each: 1,800 pairs with their buttons were too much
    # for a phone's browser.
    rows.sort(key=lambda row: bool(getattr(row[1], "bulk_bar", "")))
    return [(CERTAINTY_LABELS[level], len(found), found[:SECTION_SHOWN]) for level in CERTAINTY_LABELS
            if (found := [row for row in rows if row[1].certainty == level])]


# What Claude sorts on Things to check, one job each, in the order the page lists them: (anchor or admin link, title,
# what Claude does there). The owner, 1 Nov 2026: "It needs to be simpler for me to see what Claude is programmed
# to sort and its progress".
CLAUDE_JOBS = {
    "pages": ("#new-pages", "New pages",
              "Checks each new page a shop read makes, the shop's words and photo, before it goes live. Sealed "
              "products go up, anything else stays off."),
    "prices": ("#doubtful-prices", "Doubtful prices and wrong matches",
               "Checks whether a price far from the other shops is for the same product. The right ones stay as "
               "shown, the others are hidden."),
    "pairs": ("#duplicates", "Possible duplicates",
              "Checks whether two pages are one product. Sure ones are merged, the rest kept apart."),
    "found": ("#found", "Found at another shop",
              "Checks whether a page found at another shop is our product. Sure ones join the comparison."),
    "sets": ("#announced-sets", "Announced sets",
             "Checks new sets on trusted sites, then adds them or files them under a set the site has."),
    "retail": ("", "Sets sold only at events",
               "Checks whether a set due soon that no UK shop lists is sold only at events, so the drop tracker "
               "never promises pre-orders for it."),
    "market": ("", "Cardmarket matches",
               "Picks the Cardmarket product that is ours, so the Price check can use its market price."),
    "rrps": ("", "RRPs",
             "Looks for the RRP of products that have none on the publisher's site and the UK shops' pages. It keeps "
             "one only when a quoted page calls it the RRP of that product."),
    "notprod": ("#not-products", "Not a product",
                "Checks pages already on the site whose names suggest an event entry, an offer or merchandise. "
                "Sure ones come off the site, the rest wait for you. Traded-in and mystery items are always yours."),
}
# Claude's jobs for shoppers rather than the list: on the Claude page with the rest, not in What Claude sorts.
SHOPPER_JOBS = {
    "ask": ("", "Ask Rip",
            "Answers shoppers' questions on product pages from the page's own prices and facts. Questions a day and "
            "the model are under Ask Rip above. Untick to hide the box at once. Only its own limit applies: Switch "
            "Claude off and the shared limit leave it on."),
}


def claude_jobs(counts, set_counts, doubtful_count, wrong, duplicates, found_count, releases):
    """What Claude sorts: for each of CLAUDE_JOBS, how many it has sorted so far (judge.sorted_counts), how many are
    left on the list, and of those how many need the owner and how many wait for Claude, with the share done.
    ``counts`` and ``set_counts`` are what judge.attach_answers and attach_set_answers returned for the rows the
    page shows, so a long list's "needs you" counts the rows shown. A few queries."""
    from catalogue import cardmarket_match, judge, new_pages, not_products, rrp_finder, set_judge, set_retail
    from catalogue.models import ClaudeAsk

    Kind = ClaudeAsk.Kind
    done = judge.sorted_counts()
    market = cardmarket_match.progress()
    pages = new_pages.progress()
    rrps = rrp_finder.progress()
    suspects = not_products.progress()

    def yours(*sections):
        return sum(counts.get(section, {}).get("needs_you", 0) for section in sections)

    # A set of a game with no trusted sites to search is never Claude's.
    unsearchable = sum(1 for row in releases if not set_judge.domains(row.game.slug))
    figures = {
        "pages": (done.get(Kind.PAGE, 0), pages["waiting"] + pages["needs_you"], pages["needs_you"]),
        "prices": (done.get(Kind.OFFER, 0), doubtful_count + 2 * len(wrong), yours("doubtful", "wrong")),
        "pairs": (done.get(Kind.PAIR, 0), sum(len(others) for _, others in duplicates), yours("pairs")),
        "found": (done.get(Kind.FOUND, 0), found_count, yours("found")),
        "sets": (done.get(Kind.SET, 0), len(releases), unsearchable + set_counts["needs_you"]),
        "retail": (done.get(Kind.RETAIL, 0), len(set_retail.candidates()), 0),
        "market": (market["sorted"], market["waiting"] + market["needs_you"], market["needs_you"]),
        "rrps": (done.get(Kind.RRP, 0), rrps["waiting"], 0),
        "notprod": (done.get(Kind.NOT_PRODUCT, 0), suspects["waiting"] + suspects["needs_you"], suspects["needs_you"]),
    }
    jobs = []
    for name, (link, title, does) in CLAUDE_JOBS.items():
        sorted_, left, needs_you = figures[name]
        needs_you = min(needs_you, left)
        share = 100 * sorted_ / (sorted_ + left) if sorted_ + left else 0
        if name == "market":
            link = reverse("admin:catalogue_cardmarketmatch_changelist") + "?status__exact=check"
        jobs.append({
            "name": name, "link": link, "title": title, "does": does, "sorted": sorted_, "left": left,
            "needs_you": needs_you, "waiting": left - needs_you,
            # Never 100 while anything is left, nor 0 once anything is sorted.
            "share": min(99, max(1, round(share))) if sorted_ and left else round(share),
        })
    return jobs


@staff_member_required
@not_for_editors
def claude_page(request):
    """Claude's jobs and spending (the owner, 3 Nov 2026: "control and set what it does in a settings menu"): what
    each job asked and spent this month and today, a switch and a monthly limit of its own for each (judge.JOBS,
    catalogue.ClaudeJob), Ask Rip's settings (askrip.chosen: questions a person and the site may ask a day, and the
    model), and the Sort everything and on or off buttons the Claude box has. The background jobs' model, effort,
    shared limit and key stay under Claude settings and key on Things to check. A few queries, however many asks."""
    from django.db.models import Count, Q, Sum
    from django.shortcuts import redirect

    from catalogue import judge
    from catalogue.models import ClaudeAsk

    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "claude_jobs":
            save_claude_jobs(request)
        elif action == "askrip_settings":
            save_askrip_settings(request)
        elif action in ("claude_sort_on", "claude_sort_off", "claude_on", "claude_off"):
            claude_tap(request, action)
        return redirect("claude")
    now = timezone.now()
    claude = judge.page_status(now)
    start_of_today = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    owner = askrip.chosen(fresh=True)   # one query on every load, and what is saved, not what the cache held

    def by_kind(since):
        """{kind: (questions, micro-dollars with reservations held, input tokens read from the cache, all input
        tokens)} since ``since``. The cache share says whether prompt caching is doing its work."""
        rows = (ClaudeAsk.objects.filter(asked_at__gte=since).order_by().values("kind")
                .annotate(n=Count("pk"), cost=Sum("cost_micros"),
                          held=Sum("reserved_micros", filter=Q(outcome=ClaudeAsk.Outcome.SENT)),
                          read=Sum("cache_read_tokens"), fresh=Sum("input_tokens"), written=Sum("cache_write_tokens")))
        return {row["kind"]: (row["n"], (row["cost"] or 0) + (row["held"] or 0), row["read"] or 0,
                              (row["read"] or 0) + (row["fresh"] or 0) + (row["written"] or 0)) for row in rows}

    month, today = by_kind(judge.month_start(now)), by_kind(start_of_today)
    settings_ = judge.job_settings()
    none = (0, 0, 0, 0)
    jobs = []
    for name, (link, title, does) in {**CLAUDE_JOBS, **SHOPPER_JOBS}.items():
        kinds = judge.JOBS[name][1]
        asked_month = sum(month.get(kind, none)[0] for kind in kinds)
        spent_month = sum(month.get(kind, none)[1] for kind in kinds)
        asked_today = sum(today.get(kind, none)[0] for kind in kinds)
        spent_today = sum(today.get(kind, none)[1] for kind in kinds)
        read = sum(month.get(kind, none)[2] for kind in kinds)
        all_input = sum(month.get(kind, none)[3] for kind in kinds)
        job = settings_[name]
        cap = judge.job_cap_micros(job)
        jobs.append({
            "name": name, "title": title, "does": does, "on": job.on, "cap": job.monthly_budget_usd,
            # Whether shoppers see Ask Rip now, and if not why (the owner, 11 Nov 2026: "Can't actually find where
            # this is meant to be on the site").
            "status": askrip.closed_words(askrip.work_out_closed(now)) if name == "ask" else "",
            "asked_month": asked_month, "spent_month": judge.dollars(spent_month),
            "asked_today": asked_today, "spent_today": judge.dollars(spent_today),
            "cached": round(100 * read / all_input) if all_input else None,
            "at_limit": cap is not None and spent_month >= cap,
            "limit_line": judge.job_state(name, job, spent_month, now, claude["state"].model),
        })
    read = sum(row[2] for row in month.values())
    all_input = sum(row[3] for row in month.values())
    # Does Rip earn his keep (the owner, 15 Nov 2026): people's shop clicks after he helped them that day
    # (OutboundClick.via_rip), beside what Ask Rip cost this month. Two counts.
    from catalogue.models import OutboundClick

    after_rip = OutboundClick.objects.people().filter(via_rip=True)
    rip_clicks = after_rip.filter(created_at__gte=judge.month_start(now)).count()
    rip_spent = sum(month.get(kind, none)[1] for kind in judge.JOBS["ask"][1])
    context = {
        **admin.site.each_context(request), "title": "Claude", "claude": claude, "jobs": jobs,
        "rip_keep": {"month": rip_clicks, "today": after_rip.filter(created_at__gte=start_of_today).count(),
                     "spent": judge.dollars(rip_spent),
                     "per_click": judge.dollars(rip_spent // rip_clicks) if rip_clicks else ""},
        "askrip": askrip_choices(owner, settings_["ask"].monthly_budget_usd),
        "asked_month": sum(job["asked_month"] for job in jobs), "asked_today": sum(job["asked_today"] for job in jobs),
        "spent_today": judge.dollars(sum(row[1] for row in today.values())),
        "cached": round(100 * read / all_input) if all_input else None,
    }
    return render(request, "admin/claude.html", context)


def askrip_choices(owner, limit):
    """Ask Rip's settings for the Claude page: the numbers saved (``owner``, askrip.chosen), and each model with what a
    question costs at most and how many questions its monthly limit (``limit``, dollars or None) covers at that."""
    from catalogue import judge

    models = []
    for model in askrip.MODELS:
        usual = askrip.usual_micros(model)
        dollars = usual / 1_000_000
        models.append({
            "id": model, "label": judge.MODELS[model][0].replace(" (recommended)", ""), "chosen": model == owner.model,
            "cost": f"${dollars:.4f}" if dollars < 0.01 else f"${dollars:.3f}",
            "covers": int(limit * 1_000_000 // usual) if limit else None,
        })
    return {"per_person": owner.per_person, "per_day": owner.per_day, "per_address": owner.per_address,
            "per_person_most": askrip.PER_PERSON_MOST, "per_day_most": askrip.PER_DAY_MOST, "models": models,
            "limit": limit}


def save_askrip_settings(request):
    """The Claude page's Save Ask Rip: the questions a person and the whole site may ask a day, and the model that
    answers, saved together or not at all. The owner, 13 Nov 2026: "Add a way to configure ask rips limit amount
    and chat model. In admin"."""
    from django.contrib import messages

    from catalogue import judge
    from catalogue.models import AskRipSettings

    def whole(name, most):
        try:
            value = int(request.POST.get(name, "").strip())
        except ValueError:
            return None
        return value if 1 <= value <= most else None

    per_person = whole("askrip_per_person", askrip.PER_PERSON_MOST)
    per_day = whole("askrip_per_day", askrip.PER_DAY_MOST)
    model = request.POST.get("askrip_model", "")
    if per_person is None or per_day is None or model not in askrip.MODELS:
        messages.warning(request, f"Ask Rip: give 1 to {askrip.PER_PERSON_MOST} questions a person, 1 to "
                                  f"{askrip.PER_DAY_MOST:,} a day across the site, and choose a model. Nothing was "
                                  "saved.")
        return
    AskRipSettings.objects.update_or_create(pk=1, defaults={"per_person": per_person, "per_day": per_day,
                                                            "model": model})
    askrip.reopen()   # every page uses the new numbers and model at once, not within the hour
    label = judge.MODELS[model][0].replace(" (recommended)", "")
    messages.success(request, f"Ask Rip is saved: {per_person} question{'s' if per_person != 1 else ''} a person "
                              f"a day, {per_day:,} a day across the site, answered by {label}.")


def save_claude_jobs(request):
    """The Claude page's Save jobs: each job's switch and its own monthly limit, saved together or not at all."""
    from django.contrib import messages

    from catalogue import judge
    from catalogue.models import ClaudeJob

    most = settings.RIPRAPTOR_CLAUDE_MAX_MONTHLY_USD
    wanted = {}
    for name in judge.JOBS:
        raw = request.POST.get(f"cap_{name}", "").strip()
        cap = None
        if raw:
            try:
                cap = Decimal(raw).quantize(Decimal("0.01"))
            except (InvalidOperation, ValueError):
                cap = Decimal("-1")
            if not cap.is_finite() or not 0 <= cap <= most:
                messages.warning(request, f"{judge.JOBS[name][0]}: give a monthly limit from 0 to {most} dollars, or "
                                          "leave it empty. Nothing was saved.")
                return
        wanted[name] = (f"on_{name}" in request.POST, cap)
    for name, (on, cap) in wanted.items():
        ClaudeJob.objects.update_or_create(name=name, defaults={"on": on, "monthly_budget_usd": cap})
    askrip.reopen()   # Ask Rip's box shows or hides at once, not within the minute
    off = [judge.JOBS[name][0] for name, (on, _cap) in wanted.items() if not on]
    messages.success(request, "Claude's jobs are saved." + (f" Switched off: {', '.join(off)}." if off else ""))


@staff_member_required
@not_for_editors
def checks_compare(request):
    """Two possible duplicates side by side: each one's picture, facts and cheapest price, and what each shop calls
    it, charges and says of it (catalogue.checks.compare). The owner, 15 Dec 2026: "can I click a compare button and
    it shows both images from each site the description and the price so I can see if it's the same or not".

    Things to check asks for the pairs it opens, several in one request (``pair=keep:other``, COMPARE_MOST at most),
    and gets each panel back by its pair. Opened as a page (no JavaScript) it shows them with the page's own Same and
    Not the same buttons."""
    from django.template.loader import render_to_string

    from catalogue import checks

    pairs = []
    for value in request.GET.getlist("pair")[:checks.COMPARE_MOST]:
        keep, _, other = value.partition(":")
        if keep.isdigit() and other.isdigit():
            pairs.append((int(keep), int(other)))
    found = checks.compare(pairs)
    if request.headers.get("X-Checks-Tap"):
        response = JsonResponse({item["key"]: render_to_string("admin/_checks_compare.html", {"pair": item})
                                 for item in found})
    else:
        response = render(request, "admin/checks_compare.html", {
            **admin.site.each_context(request), "title": "Compare possible duplicates", "pairs": found})
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@staff_member_required
@not_for_editors
@sensitive_post_parameters("claude_key")
def checks_page(request):
    """Things to check: what the autopilot answered, with Undo, then doubtful and excluded prices, wrong
    matches, likely duplicates, products found at another shop and unknown delivery, each with a one-tap fix."""
    from collections import Counter

    from django.contrib import messages
    from django.db import transaction

    from catalogue import autopilot, checks, judge, language_move, mistakes, new_pages, not_products
    from catalogue.management.commands.merge_duplicates import merge_with_undo
    from catalogue.models import CheckAnswer
    from catalogue.signals import clear_list_caches

    if request.method == "POST":
        action = request.POST.get("action", "")
        done = []
        if action == "language":
            language_tap(request)
        elif action in ("hide", "trust", "show"):
            listing = get_object_or_404(Listing.objects.select_related("product", "retailer"), pk=request.POST.get("listing"))
            if posted_price_moved(request, listing):
                # Only the price the owner looked at is acted on, as with a merge.
                messages.warning(request, CHANGED.format("price"))
            else:
                messages.success(request, offer_tap(action, listing))
                clear_list_caches(force=True)
        elif action in ("link_found", "not_found"):
            row = get_object_or_404(checks.found_waiting().select_related("retailer", "suggested"), pk=request.POST.get("row"))
            if posted_price_moved(request, row):
                messages.warning(request, CHANGED.format("price"))
            else:
                messages.success(request, found_tap(action, row))
                if action == "link_found":
                    clear_list_caches(force=True)
        elif action == "ticked":
            done = ticked_tap(request)
        elif action in ("add_set", "not_a_set", "use_release_date", "keep_release_date"):
            release_tap(request, action)
        elif action == "merge":
            # Only a group the page offered, exactly as it stands now, is merged.
            wanted = request.POST.get("keep", ""), sorted(request.POST.getlist("other"))
            for keep, others in checks.duplicates(among=pks_in([wanted[0], *wanted[1]])):
                if (str(keep.pk), sorted(str(o.pk) for o in others)) == wanted:
                    # Each pair can be undone on its own, under Sorted for you.
                    with transaction.atomic():
                        for other in others:
                            row_key = judge.pair_key(keep, other)
                            merge_with_undo(keep, other, "You tapped Merge these", by_owner=True)
                            judge.note_owner(row_key, "same")
                    clear_list_caches(force=True)
                    messages.success(request, f"Merged into {keep.name}. The old addresses redirect to it. Each "
                                              "merge is listed under Sorted for you, with Undo.")
                    break
            else:
                messages.warning(request, "That group has changed since the page loaded. Check it again below.")
        elif action == "apart":
            # Only a pair the page offered is kept apart.
            wanted = request.POST.get("keep", ""), request.POST.get("other", "")
            pair = next(((keep, other) for keep, others in checks.duplicates(among=pks_in(wanted)) for other in others
                         if (str(keep.pk), str(other.pk)) == wanted), None)
            if pair is None:
                messages.warning(request, CHANGED.format("group"))
            else:
                messages.success(request, apart_tap(*pair))
        elif action == "undo":
            pk = request.POST.get("answer", "")
            # The site's and Claude's answers, and the owner's merges: his other answers have their own buttons.
            answer = checks.undoable().filter(pk=pk).first() if pk.isdigit() else None
            message = autopilot.undo(answer) if answer is not None else ""
            if message:
                messages.success(request, message)
            elif answer is not None and answer.kind == CheckAnswer.Kind.MERGE and autopilot.later_merges(answer).exists():
                later = autopilot.later_merges(answer).order_by("-pk").first()
                messages.warning(request, f"A later merge built on this one: {later.what}. Undo that merge first, "
                                          "then this one.")
            elif answer is not None and answer.kind == CheckAnswer.Kind.MERGE and answer.product is not None \
                    and not answer.product.is_active:
                messages.warning(request, f"{answer.product.name} is switched off. Tick show on site on it first, "
                                          "then undo this merge.")
            else:
                messages.warning(request, "That one can no longer be undone. Check it on its own page.")
        elif action in ("page_up", "page_off"):
            from catalogue.models import NewPage

            page = NewPage.objects.filter(pk=request.POST.get("page", "") or 0, status=NewPage.Status.UNSURE) \
                .select_related("product").first()
            if page is None:
                messages.warning(request, CHANGED.format("page"))
            else:
                new_pages.owner_answer(page, sealed=action == "page_up")
                messages.success(request, f"{page.product.name} is on the site." if action == "page_up" else
                                 f"{page.product.name} stays off the site.")
        elif action in ("notprod_keep", "notprod_off"):
            # Only a page the list still offers is answered: one taken down or settled since is left.
            pk = request.POST.get("product", "")
            product = Product.objects.filter(pk=pk, is_active=True).first() if pk.isdigit() else None
            if product is None or product.pk not in not_products.suspects():
                messages.warning(request, CHANGED.format("page"))
            else:
                not_products.owner_answer(product, is_product=action == "notprod_keep")
                messages.success(request, f"{product.name} stays on the site, and is not asked about again."
                                 if action == "notprod_keep" else
                                 f"{product.name} is off the site. Its address answers that the page has gone.")
        elif action == "merge_sure":
            merge_sure(request)
        elif action.startswith("claude_"):
            claude_tap(request, action)
        elif action == "tell_shop":
            # The heads-up about a possible pricing mistake, as the owner read and left it. Only for a price still
            # on the list, at the price he looked at.
            from inbox import sending

            pk = request.POST.get("listing", "")
            row = next((row for row in mistakes.found(limit=None) if str(row.pk) == pk), None)
            if row is None or posted_price_moved(request, row):
                messages.warning(request, CHANGED.format("price"))
            else:
                myself = request.POST.get("how") == "myself"
                try:
                    to = mistakes.tell_shop(row, request.POST.get("subject", ""), request.POST.get("body", ""),
                                            myself=myself, store=copy.for_request(request))
                except sending.SendError as exc:
                    messages.warning(request, str(exc))
                else:
                    messages.success(request, f"Written down as told: {row.retailer.name}, at {to}." if myself else
                                     f"Sent to {row.retailer.name} at {to}. Their reply comes to your inbox.")
        elif action == "find_duplicates":
            if not checks.small_catalogue():
                # In the background (warm_pages): it takes longer than the website waits.
                checks.ask_to_find()
                messages.success(request, "The site looks again in the background. Reload in about ten minutes.")
                return HttpResponseRedirect(reverse("checks"))
            pairs = sum(len(others) for _keep, others in checks.duplicates())
            messages.success(request, f"Looked again just now: {pairs} possible duplicate pair{'s' if pairs != 1 else ''}.")
        elif action == "autopilot_now":
            done = autopilot.run()
            if done:
                messages.success(request, f"Sorted {len(done)} thing{'s' if len(done) != 1 else ''}. Each is listed under Sorted for you, with Undo.")
            else:
                messages.success(request, "Nothing more can be sorted without you. What is left below needs your eye.")
        if request.headers.get("X-Checks-Tap") == "1":
            # A tap sent by the page's script: it marks the row answered in place, with no reload.
            said = [(message.level_tag, message.message) for message in messages.get_messages(request)]
            return JsonResponse({"ok": bool(said) and all(tag == "success" for tag, _ in said),
                                 "said": " ".join(text for _, text in said), "done": done})
        return HttpResponseRedirect(reverse("checks"))
    now = timezone.now()
    counts = checks.sanity_counts()
    doubtful_count = checks.doubtful_count()
    checked_count = checks.checked_count()
    answers = checks.recent_answers(now)
    tally = Counter(answer.kind for answer in answers if answer.undone_at is None)
    doubtful, wrong = checks.doubtful_prices(now), checks.wrong_matches()
    # The duplicates as they were last found (the hourly tidy, the reader, a tap), not found again while the page
    # waits: that read every product on the site, most of the time the page took to open.
    duplicates, duplicates_at = checks.kept_duplicates(now, wait=True)
    duplicates_wait = duplicates is None   # no copy yet and the reader is finding them: the page says so
    if duplicates_wait:
        duplicates = []
    else:
        # The dashboard reads these counts rather than reading the whole catalogue again.
        checks.note_duplicate_counts(duplicates, duplicates_at)
    found = checks.found_stockists(now)
    # Claude's latest answer for each row on the page, while the row is still as Claude saw it.
    claude = judge.page_status(now)
    state = claude["state"]
    claude_counts = judge.attach_answers(doubtful, wrong, found, duplicates, may_act=bool(state and state.may_act))
    duplicate_pairs = 0
    for _keep, others in duplicates:
        for other in others:
            duplicate_pairs += 1
            # Why Merge ticked leaves this pair for its own Same button, or "" (judge.bulk_merge_bar).
            other.bulk_bar = judge.bulk_merge_bar(other)
    for_owner, pairs_for_claude = split_by_claude(duplicates, judge.pairs_waiting_reason(state, now))
    excluded = checks.excluded_prices()
    # When two shops disagree, the other shop's price is shown under the row with buttons of its own: the dearer of
    # the two may be the wrong one (a display of six under the single's title), and it had none.
    checks.attach_partners(doubtful)
    for listing in [*doubtful, *excluded, *(other for row in doubtful for other in row.partners)]:
        # Its Another language form, with the language Claude or the shop's title names chosen.
        language_move.prepare(listing, getattr(listing, "claude", None))
    release_rows = checks.release_candidates(now)
    set_counts = judge.attach_set_answers(release_rows, may_act=bool(state and state.may_act))
    found_count = checks.found_waiting().count()
    mistake_page = mistakes.for_page(copy.for_request(request))
    context = {
        **admin.site.each_context(request), "title": "Things to check",
        "answers": checks.listed_answers(answers), "answers_count": len(answers), "answers_days": checks.ANSWERS_DAYS,
        "tally": [(CheckAnswer.Kind(kind).label, n) for kind, n in tally.most_common()],
        "doubtful": doubtful, "doubtful_count": doubtful_count, "corrections": corrections.waiting(now),
        "doubtful_left": max(0, counts["doubtful"] - doubtful_count - checked_count), "checked_count": checked_count,
        "excluded": excluded, "counts": counts,
        "wrong": wrong, "duplicates": duplicates, "duplicates_at": duplicates_at, "duplicates_wait": duplicates_wait,
        "sure_pairs": judge.sure_pairs(duplicates),
        "duplicate_sections": (sections := duplicate_sections(for_owner)), "pairs_for_claude": pairs_for_claude,
        "tickable": sum(1 for _label, _n, rows in sections for _keep, other in rows if not other.bulk_bar),
        "same_held": judge.same_held(duplicates),
        "unsure_pairs": judge.unsure_by_worth(UNSURE_SHOWN),
        # One count everywhere: pairs, as the sections count them (the heading counted the products kept until 15 Dec
        # 2026: "Heading says 2,093, sections add 2,930").
        "duplicate_pairs": duplicate_pairs,
        "pairs_progress": judge.pairs_progress(duplicate_pairs, claude_counts.get("pairs", {}), state, now),
        "shops": checks.unknown_delivery_shops(),
        "max_percent": offers.MAX_REAL_PERCENT,
        "found": found, "found_count": found_count,
        "claude": claude, "claude_counts": claude_counts,
        "claude_jobs": claude_jobs(claude_counts, set_counts, doubtful_count, wrong, duplicates, found_count,
                                   release_rows),
        "new_pages": new_pages.for_owner(),
        "not_products": not_products.for_owner(),
        # Shop prices that look like a mistake on the right product (catalogue/mistakes.py), the newest first, each
        # with the email to its shop drafted for the owner to read; then the record of them.
        "mistakes": mistake_page["rows"], "mistake_tally": mistake_page["tally"],
        "mistakes_earlier": mistake_page["earlier"], "mistake_sending": mistake_page["sending"],
        "releases": release_rows, "disagreements": checks.release_disagreements(now),
        "stale_sources": checks.stale_release_sources(now),
    }
    # The owner reads a source's name, never its internal key (tcgdex_sets, shop:total-cards).
    checks.name_sources(context["releases"] + [row for group in context["disagreements"] for row in group["rows"]])
    return render(request, "admin/checks.html", context)


def merge_sure(request):
    """The owner's Merge the pairs Claude is sure are the same: each pair the page showed that Claude is
    still sure of is merged so it can be undone, and listed under Sorted for you with Undo."""
    from django.contrib import messages
    from django.db import transaction

    from catalogue import checks, judge
    from catalogue.management.commands.merge_duplicates import merge_undoable
    from catalogue.models import CheckAnswer
    from catalogue.signals import clear_list_caches

    wanted = set(request.POST.getlist("pair"))
    merged = 0
    for keep, other, ask in judge.sure_pairs(checks.duplicates(among=pks_in(wanted))):
        if f"{keep.pk}:{other.pk}" not in wanted or CheckAnswer.objects.filter(ask=ask).exists():
            continue
        with transaction.atomic():
            note = merge_undoable(keep, [other])
            CheckAnswer.objects.create(
                kind=CheckAnswer.Kind.MERGE, what=f"Merged {other.name} into {keep.name}",
                why=f"Claude: {ask.reason} You tapped Merge the pairs Claude is sure are the same",
                product=keep, other=other, ask=ask, undo_note=note,
            )
            judge.note_owner(ask.row_key, "same")
        merged += 1
    if merged:
        clear_list_caches(force=True)
        messages.success(request, f"Merged {merged} pair{'s' if merged != 1 else ''}. Each is listed under Sorted for you, "
                                  "with Undo. The old addresses redirect.")
    else:
        messages.warning(request, "Those pairs have changed since the page loaded. Check them again below.")


def claude_tap(request, action):
    """The Claude box's buttons. Only Save key talks to Anthropic, with one free request."""
    from django.contrib import messages

    from catalogue import checks, judge
    from catalogue.models import ClaudeJudge

    state = ClaudeJudge.load()
    update = {}
    if action == "claude_now":
        update["asked_at"] = timezone.now()
        messages.success(request, "Claude is looking now. Reload this page to see its answers.")
    elif action in ("claude_sort_on", "claude_sort_off"):
        update["sort_all"] = action == "claude_sort_on"
        if update["sort_all"]:
            # Sorting everything means acting: Let Claude act comes with it, and starts a fresh count of undos.
            update.update(may_act=True, acting_since=timezone.now(), asked_at=timezone.now())
            messages.success(request, "Claude now sorts everything, run after run, starting now. Each act has Undo.")
        else:
            messages.success(request, "Claude now looks at 25 rows an hour.")
    elif action in ("claude_on", "claude_off"):
        update["enabled"] = action == "claude_on"
        if not update["enabled"]:
            update["asked_at"] = None
        messages.success(request, "Claude is on. It starts in trial: it suggests and does not act." if update["enabled"] and not state.may_act
                         else "Claude is on." if update["enabled"] else "Claude is off. Nothing is sent and nothing is spent.")
    elif action in ("claude_act_on", "claude_act_off"):
        update["may_act"] = action == "claude_act_on"
        if update["may_act"]:
            # Undos are counted afresh from here: three in a week put Claude back to suggesting.
            update["acting_since"] = timezone.now()
        if not update["may_act"]:
            messages.success(request, "Claude now only suggests. Its answers show under each row.")
    elif action == "claude_settings":
        model, effort = request.POST.get("model", ""), request.POST.get("effort", "")
        try:
            budget = Decimal(request.POST.get("budget", "")).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            budget = None
        if model not in judge.MODELS or effort not in ClaudeJudge.Effort.values or budget is None \
                or not budget.is_finite() or not 0 <= budget <= settings.RIPRAPTOR_CLAUDE_MAX_MONTHLY_USD:
            messages.warning(request, f"Choose a model and effort, and a monthly limit from 0 to "
                                      f"{settings.RIPRAPTOR_CLAUDE_MAX_MONTHLY_USD} dollars.")
        else:
            update.update(model=model, effort=effort, monthly_budget_usd=budget,
                          sort_sure_pairs=request.POST.get("sort_sure_pairs") == "1")
            if state.problem == "model" and model != state.model:
                update.update(problem="", problem_at=None)
            messages.success(request, "Claude's settings are saved.")
    elif action == "claude_key_save":
        saved, message = judge.save_key(request.POST.get("claude_key", ""))
        (messages.success if saved else messages.warning)(request, message)
    elif action == "claude_key_forget":
        if judge.forget_key():
            messages.success(request, "The key is forgotten. Claude sends nothing until a key is saved again.")
        else:
            messages.warning(request, "The server could not delete the key file. Switch Claude off, and delete the key in the Console.")
    if update:
        ClaudeJudge.objects.filter(pk=state.pk).update(**update)
    if action in ("claude_act_on", "claude_now", "claude_sort_on") and not checks.small_catalogue():
        # Never while the page waits: it ran past the website's 60 seconds, so the page failed before the run below was
        # started (27 Dec 2026: "Ask Claude now was pressed twice ... Neither time did anything visibly start").
        if action == "claude_act_on":
            ClaudeJudge.objects.filter(pk=state.pk).update(asked_at=timezone.now())
            messages.success(request, "Claude starts now, and first sorts the answers it has already given, free.")
        judge.start_now()
        return
    if action in ("claude_act_on", "claude_now", "claude_sort_on"):
        # What Claude has already answered, it may act on at once: nothing is sent and nothing is spent.
        earlier = judge.act_on_earlier()
        if earlier:
            messages.success(request, f"Claude sorted {earlier} row{'s' if earlier != 1 else ''} from answers it had "
                                      "already given. Each is under Sorted for you with Undo.")
        elif action == "claude_act_on":
            from catalogue import crawl

            messages.success(request, "Claude starts once Pause all is off." if crawl.all_paused() else
                             "Claude now sorts what it can.")
    if action in ("claude_now", "claude_sort_on"):
        judge.start_now()


def release_tap(request, action):
    """The Things to check buttons for announced sets: Add set, Not a set, Use this date and Keep this date.

    Only a row the page offered, still in the state the page showed, is acted on: Use this date and Keep
    this date post the date the page showed, and nothing is saved when it has changed since.
    """
    from django.contrib import messages
    from django.db import transaction

    from catalogue import checks, releases
    from catalogue.signals import clear_list_caches

    changed = "That row has changed since the page loaded. Check it again below."
    shown = releases.parse_owner_date(request.POST.get("date", ""))
    if action == "keep_release_date":
        pk = request.POST.get("set", "")
        if not pk.isdigit():
            raise Http404("No such set.")
        group = next((g for g in checks.release_disagreements() if g["set"] is not None and g["set"].pk == int(pk)),
                     None)
        if group is None or group["hand_date"] is None or group["hand_date"] != shown:
            messages.warning(request, changed)
            return
        product_set = releases.keep_date(group["set"])
        messages.success(request, f"Kept: {product_set.name} comes out on {product_set.release_date:%-d %B %Y}. "
                                  "No source changes it.")
        return
    pk = request.POST.get("release", "")
    if not pk.isdigit():
        raise Http404("No such announced set.")
    if action == "use_release_date":
        row = next((r for group in checks.release_disagreements() for r in group["rows"] if r.pk == int(pk)), None)
        if row is not None and row.release_date != shown:
            row = None
    else:
        row = next((r for r in checks.release_candidates() if r.pk == int(pk)), None)
    if row is None:
        messages.warning(request, changed)
        return
    from catalogue import judge

    if action == "not_a_set":
        releases.dismiss(row)
        # The owner's tap is final: Claude's answer about the row, if any, is marked as his.
        judge.note_owner(f"set:{row.pk}", "not_set")
        messages.success(request, f"Noted: {row.name} is not a set. {row.game.name} sets called that are not "
                                  "suggested again from this source.")
        return
    if action == "use_release_date":
        with transaction.atomic():
            product_set = releases.use_date(row)
        clear_list_caches(force=True)
        messages.success(request, f"{product_set.name} now comes out on {product_set.release_date:%-d %B %Y}. "
                                  "No source changes it.")
        return
    name = " ".join(request.POST.get("name", "").split())
    if not name or len(name) > 120:
        messages.warning(request, "Give the set a name of up to 120 characters, then tap Add set again.")
        return
    typed = request.POST.get("date", "").strip()
    released = releases.parse_owner_date(typed)
    if typed and released is None:
        messages.warning(request, "That date was not understood. Pick it from the calendar, or leave it empty.")
        return
    with transaction.atomic():
        product_set = releases.add_set(row, name, released)
        judge.note_owner(f"set:{row.pk}", "added")
    clear_list_caches(force=True)
    when = f" It comes out on {product_set.release_date:%-d %B %Y}." if product_set.release_date else ""
    messages.success(request, f"Added the set {product_set.name} to {row.game.name}.{when} Products named after it "
                              "are filed under it.")


HISTORY_SHOWN = 50   # shop notes at the foot of Crawl health; Admin's Shop notes has them all


@staff_member_required
@not_for_editors
def crawl_page(request):
    """Crawl health: whether shops are being read, with one-tap buttons to read a shop now or pause reading."""
    from django.contrib import messages
    from django.db import DatabaseError

    from catalogue import crawl, heat, notify
    from catalogue.models import ShopNote, WorkerState

    # The count boxes at the top filter the shops (the owner, 11 Dec 2026: "Can we also filter by not going going and
    # behind"): up to date, late or not going, kept across the buttons on each shop.
    shown = (crawl.OK, crawl.LATE, crawl.STOPPED)
    show = (request.POST if request.method == "POST" else request.GET).get("show", "")
    show = show if show in shown else ""
    # Or by why a shop is late or not going (crawl.CAUSES), from the groups under the boxes (the owner, 15 Dec 2026).
    cause = (request.POST if request.method == "POST" else request.GET).get("why", "")
    cause = cause if cause in crawl.CAUSE_NAMES and not show else ""
    kept = f"?show={show}" if show else f"?why={cause}" if cause else ""
    if request.method == "POST":
        action = request.POST.get("action")
        if action in ("pause_all", "resume_all"):
            try:
                if action == "pause_all":
                    crawl.pause_all()
                    messages.success(request, "Reading is paused for every shop. No shop is read or stock checked until you tap "
                                              "Resume all; a shop being read now finishes first.")
                else:
                    crawl.resume_all()
                    messages.success(request, "Reading has resumed. Each shop is read on its own schedule.")
            except (DatabaseError, OSError):
                messages.error(request, "The database was busy, so nothing changed. Tap the button again.")
        elif action == "find_now":
            from catalogue import finder

            pk = request.POST.get("product", "")
            if not pk.isdigit():
                raise Http404("No such product.")
            product = get_object_or_404(Product.objects.active(), pk=pk)
            finder.boost(product.pk)
            state = WorkerState.current()
            if state is not None and state.alive() and settings.RIPRAPTOR_FINDER:
                messages.success(request, f"{product.name} will be looked for at the other shops within a few minutes.")
            else:
                messages.warning(request, f"{product.name} is first in line, but the background reader is not running, "
                                          "so the search starts when it is back.")
            return HttpResponseRedirect(reverse("insights"))
        elif action in ("read_all", "fast_on", "fast_off"):
            # Read all, and a drop day's faster reads (crawl.start_fast): the owner, 6 Nov 2026, "read all and an interval
            # override for drop days, so during a drop day we can refresh more frequently".
            state = WorkerState.current()
            soon = "within a few minutes" if state is not None and state.alive() else "at the next hourly read"
            if action == "fast_off":
                crawl.stop_fast()
                messages.success(request, "Faster reads are off. Each shop is read on its own schedule from its next read.")
            else:
                if action == "fast_on":
                    minutes, hours = request.POST.get("minutes", ""), request.POST.get("hours", "")
                    if not (minutes.isdigit() and int(minutes) in crawl.FAST_MINUTES and hours.isdigit()
                            and int(hours) in crawl.FAST_HOURS):
                        raise Http404("No such choice.")
                    made_due, paused = crawl.start_fast(int(minutes), int(hours))
                    note = (f"Faster reads are on for {hours} hours: every shop is read at least every {minutes} minutes, "
                            f"and {made_due} shop{'s' if made_due != 1 else ''} will be read {soon}.")
                else:
                    made_due, paused = crawl.make_all_due()
                    note = f"{made_due} shop{'s' if made_due != 1 else ''} will be read {soon}."
                if paused:
                    note += f" {paused} paused shop{'s stay' if paused != 1 else ' stays'} paused: tap Resume to include {'them' if paused != 1 else 'it'}."
                if crawl.all_paused(state):
                    note += " Reading is paused for every shop: tap Resume all as well."
                if action == "fast_on" and not (state is not None and state.alive()):
                    note += " The background reader is not running, so until it is back the hourly schedule reads the shops."
                messages.success(request, note)
        elif action in ("set_aside", "back_to_normal"):
            # Set a shop aside with a reason, or bring it back (catalogue.ShopNote): the owner, 14 Dec 2026, of shops
            # whose owners go on holiday, block the reader or close down: "So we've got a reason and a timestamp ...
            # then we can look back and see, like, why did I get rid of that shop?"
            pk = request.POST.get("shop", "")
            if not pk.isdigit():
                raise Http404("No such shop.")
            shop = get_object_or_404(
                Retailer.objects.filter(is_active=True).exclude(source_type=Retailer.Source.MANUAL), pk=pk
            )
            by = request.user.get_username()
            if action == "set_aside":
                reason = request.POST.get("reason", "")
                if reason not in ShopNote.ASIDE:
                    raise Http404("No such reason.")
                note = request.POST.get("note", "").strip()[:200]
                shop.reading_paused, shop.aside_reason, shop.aside_note = True, reason, note
                shop.aside_at = timezone.now()
                shop.save(update_fields=["reading_paused", "aside_reason", "aside_note", "aside_at"])
                ShopNote.record(shop, reason, note, by)
                messages.success(request, f"{shop.name} is set aside: {ShopNote.Reason(reason).label.lower()}. It is "
                                          "not read until you tap Back to normal.")
            else:
                ShopNote.record(shop, ShopNote.Reason.BACK, request.POST.get("note", "").strip()[:200], by)
                shop.reading_paused, shop.aside_reason, shop.aside_note, shop.aside_at = False, "", "", None
                shop.save(update_fields=["reading_paused", "aside_reason", "aside_note", "aside_at"])
                crawl.read_now(shop)
                messages.success(request, f"{shop.name} is back to normal and will be read soon.")
        elif action in ("priority_on", "priority_off"):
            # The priority list (crawl.set_priority): read every hour and first in line. The owner, 16 Dec 2026: "Add
            # zatu games to a priority list to be read hourly as they are way behind and an affiliate".
            pk = request.POST.get("shop", "")
            if not pk.isdigit():
                raise Http404("No such shop.")
            shop = get_object_or_404(
                Retailer.objects.filter(is_active=True).exclude(source_type=Retailer.Source.MANUAL), pk=pk
            )
            crawl.set_priority(shop, action == "priority_on", request.user.get_username())
            if action == "priority_on":
                note = (f"{shop.name} is on the priority list: read every {crawl.PRIORITY_EVERY} minutes, before "
                        "every other shop.")
                if shop.reading_paused:
                    note += " It is paused: tap Resume as well."
                elif shop.backoff_until is not None and shop.backoff_until > timezone.now():
                    note += " It asked us to wait, so its next read comes when that wait is over."
                messages.success(request, note)
            else:
                messages.success(request, f"{shop.name} is off the priority list and read on its usual schedule.")
        elif action in ("read_now", "pause", "resume"):
            pk = request.POST.get("shop", "")
            if not pk.isdigit():
                raise Http404("No such shop.")
            shop = get_object_or_404(
                Retailer.objects.filter(is_active=True).exclude(source_type=Retailer.Source.MANUAL), pk=pk
            )
            if action == "read_now":
                crawl.read_now(shop)
                messages.success(request, crawl.asked_words(shop))
            else:
                # Set rather than toggled, so a second tap from a page loaded earlier cannot undo the first. Resume
                # also ends a shop's setting aside, noted in its history like Back to normal.
                shop.reading_paused = action == "pause"
                if action == "resume" and shop.aside_reason:
                    ShopNote.record(shop, ShopNote.Reason.BACK, "", request.user.get_username())
                    shop.aside_reason, shop.aside_note, shop.aside_at = "", "", None
                shop.save(update_fields=["reading_paused", "aside_reason", "aside_note", "aside_at"])
                if shop.reading_paused:
                    messages.success(request, f"{shop.name} is paused. It is not read or stock checked until you tap Resume.")
                else:
                    messages.success(request, f"{shop.name} will be read on its schedule again.")
        return HttpResponseRedirect(reverse("crawl") + kept)
    now = timezone.now()
    last = crawl.last_finished()
    state = WorkerState.current()
    hot, warm = heat.tier_counts(heat.heat_scores(now))
    everything_paused = crawl.all_paused(state)
    rows = crawl.shops(now, state)
    worker = crawl.worker_status(state, now)
    verdict, why = crawl.verdict(rows, worker, everything_paused)
    context = {
        **admin.site.each_context(request), "title": "Crawl health",
        # The owner, 24 Nov 2026: "Crawl health needs to be more simple ... visually show the ones that aren't going".
        "verdict": verdict, "why": why, "lights": crawl.lights(rows),
        "problems": [row for row in rows if row["light"] in ((show,) if show else (crawl.STOPPED, crawl.LATE))
                     and row["light"] != crawl.OK and (not cause or row["cause"] == cause)],
        "waiting": [] if show or cause else [row for row in rows if row["light"] == crawl.WAITING],
        "closed": [] if show or cause else [row for row in rows if row["light"] == crawl.CLOSED],
        "aside": [] if show or cause else [row for row in rows if row["light"] == crawl.ASIDE],
        # The priority list: the shops read every hour and first in line (crawl.set_priority), whatever is filtered.
        "priority": [row for row in rows if row["priority"]], "priority_every": crawl.PRIORITY_EVERY,
        # The late and stopped shops by why (crawl.cause_of), each group a filter; the one chosen, with what it means.
        "causes": crawl.causes(rows), "cause": cause, "cause_name": crawl.CAUSE_NAMES.get(cause, ""),
        "cause_what": next((what for key, _name, what in crawl.CAUSES if key == cause), ""), "kept": kept,
        # The reasons a shop can be set aside for, and every shop's history of them, newest first (catalogue.ShopNote).
        "aside_reasons": [(reason.value, reason.label) for reason in ShopNote.ASIDE],
        "history": list(ShopNote.objects.all()[:HISTORY_SHOWN]),
        "fine": [row for row in rows if row["light"] == crawl.OK] if show in ("", crawl.OK) and not cause else [],
        "show": show, "show_word": crawl.WORDS.get(show, "").lower(),
        "log": crawl.log_text(now, state, rows, worker, everything_paused),
        "all_paused": everything_paused, "last_finished": insights.clock(last, now) if last else None,
        "shops": rows, "worker": worker, "hot": hot, "warm": warm,
        "fast": crawl.fast_read(state, now), "fast_minutes": crawl.FAST_MINUTES, "fast_hours": crawl.FAST_HOURS,
        "ebay_usage": crawl.ebay_usage(state, now),
        # Each shop's Delete shop (crawl_delete), for a login that may delete shops.
        "can_delete": request.user.has_perm("catalogue.delete_retailer"),
        # Retailer.is_quiet: the minutes a quiet shop is read every, from the settings crawl.shops read (0: none).
        "quiet_minutes": (rows[0]["controls"] if rows else CrawlerSettings.current()).quiet_read_every_minutes,
        # The owner's target in words, for the note under the boxes: "hour" / "3 hours", and twice it.
        "fresh_words": crawl.span_words((rows[0]["controls"] if rows else CrawlerSettings.current()).target_minutes()),
        "late_words": crawl.span_words(crawl.spans((rows[0]["controls"] if rows else CrawlerSettings.current())
                                                   .target_minutes())[1].total_seconds() // 60),
        "round": crawl.round_time(rows, state),
        # Whether a problem reaches the owner's phone, so a page with no way to set it up says so.
        "alerts": {"on": settings.RIPRAPTOR_CRAWL_PUSHES, "push": notify.can_push(), "email": notify.can_email()},
    }
    return render(request, "admin/crawl.html", context)


# A read started within this long is taken as still going, so its shop is not deleted under it. An older open run was
# left by a reader that stopped, and is closed when it starts again.
DELETE_WAITS_FOR_READ = timedelta(hours=1)


def shop_to_delete(shop):
    """What goes with a shop when it is deleted, for the confirm page: its prices and the products they are on, its
    reads, and the clicks and sales your reports count. A few small queries."""
    from django.db.models import Sum

    from catalogue.models import AffiliateSale, ImportRun

    sales = AffiliateSale.objects.filter(retailer=shop).aggregate(n=Count("pk"), earned=Sum("commission"))
    return {
        "prices": Listing.objects.filter(retailer=shop).count(),
        "products": Listing.objects.filter(retailer=shop).values("product").distinct().count(),
        "reads": ImportRun.objects.filter(retailer=shop).count(),
        "clicks": OutboundClick.objects.people().filter(retailer=shop).count(),
        "sales": sales["n"], "earned": sales["earned"] or 0,
    }


@staff_member_required
@not_for_editors
def crawl_delete(request, pk):
    """Delete a shop from Crawl health, after a page that says what goes with it. The owner, 11 Dec 2026, of shops that
    no longer answer: "Can we put the option here to delete them entirely". Deleted as Admin deletes one: its prices,
    reads, clicks and sales go with it, and RemovedShop keeps every update from adding it back."""
    from django.contrib import messages
    from django.core.exceptions import PermissionDenied

    from catalogue import crawl
    from catalogue.models import ImportRun, ShopNote

    if not request.user.has_perm("catalogue.delete_retailer"):
        raise PermissionDenied
    # eBay and Amazon are set up on their own pages, with their keys: never deleted from here.
    shop = get_object_or_404(Retailer.objects.exclude(source_type__in=[
        Retailer.Source.MANUAL, Retailer.Source.EBAY, Retailer.Source.AMAZON]), pk=pk)
    # Reached from Add shops (a shop it added that has prices, clicks or sales): Keep it, and the delete, go back there.
    came = "add-shops" if "add-shops" in (request.GET.get("from"), request.POST.get("from")) else ""
    back = reverse("add_shops") if came else f"{reverse('crawl')}#shop-{shop.slug}"
    reading = ImportRun.objects.filter(retailer=shop, finished_at__isnull=True,
                                       started_at__gte=timezone.now() - DELETE_WAITS_FOR_READ).exists()
    if request.method == "POST":
        if reading:
            messages.warning(request, f"{shop.name} is being read now, so it was not deleted. Tap Pause, then delete it "
                                      "once the read ends.")
            return HttpResponseRedirect(back)
        name = shop.name
        gone = shop_to_delete(shop)
        # Why it was deleted is kept after the shop is gone, with when and who (catalogue.ShopNote), and its row on
        # Add shops remembers it (crawl.delete_shop).
        crawl.delete_shop(shop, by=request.user.get_username(), reason=request.POST.get("reason", ""),
                          note=request.POST.get("note", ""))
        messages.success(request, f"{name} is deleted, with its {gone['prices']} price{'s' if gone['prices'] != 1 else ''}. "
                                  "Updates will not add it back; adding it under Retailers brings it back.")
        return HttpResponseRedirect(reverse("add_shops") if came else reverse("crawl"))
    return render(request, "admin/crawl_delete.html", {
        **admin.site.each_context(request), "title": f"Delete {shop.name}", "shop": shop, "back": back,
        "came": came, "gone": shop_to_delete(shop), "reading": reading,
        "reasons": [(reason.value, reason.label) for reason in ShopNote.ASIDE],
    })


# Your data in Excel ---------------------------------------------------------------------------------------
# The owner downloads the catalogue as a workbook, tidies it in Excel and uploads it (catalogue/workbook.py).
# Making, checking, making the changes and undoing them run in the data_files process (catalogue/data_jobs.py),
# never in a request: these pages queue the work, start the runner and show where it has got. A web worker never
# loads openpyxl: an upload is checked here only as a zip.

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
# A download from here unpacks to about 30 MB in about 20 parts. A file far past that is not one of ours, and is
# refused before anything unpacks it.
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
MAX_PARTS = 200
# The part that carries the file number is a few hundred bytes.
MAX_NUMBER_PART = 64 * 1024
# A list of changes is judged against the site as it was when it was checked; after a day it is checked again.
PREVIEW_FRESH = timedelta(hours=24)
LINES_PER_PAGE = 200

NOT_XLSX = "This is not an .xlsx file. Save it as Excel Workbook (.xlsx) and upload that."
TOO_LARGE = "This file is over 10 MB, far bigger than a download from here. Upload the spreadsheet you downloaded."
TOO_MUCH_INSIDE = ("This file unpacks to far more than a download from here, so it was not opened. Upload the "
                   "spreadsheet you downloaded.")
MACROS = ("This file holds macros. Save it as Excel Workbook (.xlsx), not Excel Macro-Enabled Workbook, and upload "
          "that.")
BUSY = "The database was busy, so nothing changed. Tap the button again."
RECHECKED = ("This file was checked again since the page loaded, so nothing was made. Read the list below, then "
             "tap to make the changes.")
MADE_SINCE = ("Another upload of this spreadsheet has made or undone changes since this list was checked, so nothing "
              "was made. Tap Check again, read the list, then make the changes.")
OLD_PREVIEW = ("This list was checked over a day ago, so nothing was made. Tap Check again, read the list, then make "
               "the changes.")


def owner_only(view):
    """The owner alone: staff sign in first (anyone else is sent to the login page), then only a superuser gets
    in, since one upload changes thousands of rows. Never cached, so the back button shows where a file is now
    and a download stays out of shared caches."""

    @wraps(view)
    def owner_view(request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return staff_member_required(never_cache(owner_view))


def megabytes(size):
    return f"{max(size, 100_000) / 1_000_000:.1f} MB"


def when(moment):
    from django.utils.dateformat import format as date_format

    local = timezone.localtime(moment)
    return f"{date_format(local, 'j M')} at {local:%H:%M}"


class ExportForm(forms.Form):
    left_out_shop = forms.ModelChoiceField(
        label="Add the items one shop's latest read left out", required=False, empty_label="No shop",
        queryset=Retailer.objects.filter(is_active=True).exclude(source_type=Retailer.Source.MANUAL).order_by("name"),
    )


class UploadForm(forms.Form):
    file = forms.FileField(
        label="Your edited spreadsheet (.xlsx, up to 10 MB)",
        widget=forms.FileInput(attrs={"accept": f".xlsx,{XLSX}"}),
        error_messages={"required": "Choose your spreadsheet first, then tap Check this file.",
                        "empty": "This file is empty. Upload the spreadsheet you saved in Excel."},
    )

    def clean_file(self):
        upload = self.cleaned_data["file"]
        self.contents, self.reference = opened_upload(upload)
        return upload


def opened_upload(upload):
    """(bytes, file number or None) of an uploaded workbook that passes what can be checked without reading it as
    a workbook: its name and size, that it is a zip holding a workbook's parts and no macros, what it unpacks to,
    and its file number. Raises forms.ValidationError with the sentence he sees. The runner reads the sheets.

    A file that lost its number property is let through: the runner finds the number on its Read me sheet."""
    import zipfile
    import zlib
    from io import BytesIO

    from catalogue import workbook
    from catalogue.models import DataExport

    if not (upload.name or "").lower().endswith(".xlsx"):
        raise forms.ValidationError(NOT_XLSX)
    if upload.size > MAX_UPLOAD_BYTES:
        raise forms.ValidationError(TOO_LARGE)
    data = upload.read()
    if not data.startswith(b"PK\x03\x04"):
        raise forms.ValidationError(workbook.UNREADABLE)
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            parts = archive.infolist()
            # The sizes a zip states are the most its parts unpack to: Python stops there.
            if len(parts) > MAX_PARTS or sum(part.file_size for part in parts) > MAX_UNPACKED_BYTES:
                raise forms.ValidationError(TOO_MUCH_INSIDE)
            names = {part.filename.replace("\\", "/") for part in parts}
            # Excel never writes one part twice; a reader takes the last of the name, a check the first.
            if len(names) != len(parts):
                raise forms.ValidationError(workbook.UNREADABLE)
            if any(name.startswith("/") or ":" in name or ".." in name.split("/") for name in names):
                raise forms.ValidationError(workbook.UNREADABLE)
            if not {"[Content_Types].xml", "xl/workbook.xml"} <= names:
                raise forms.ValidationError(workbook.UNREADABLE)
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                raise forms.ValidationError(MACROS)
            reference = workbook.quick_reference(archive, MAX_NUMBER_PART)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, RuntimeError, NotImplementedError, EOFError, OSError,
            zlib.error) as exc:
        raise forms.ValidationError(workbook.UNREADABLE) from exc
    if reference is not None:
        pk, token = reference
        if not DataExport.objects.filter(pk=pk, token=token, base__isnull=False).exists():
            raise forms.ValidationError(workbook.LOST_NUMBER)
    return data, reference


def make_spreadsheet(request):
    from django.contrib import messages

    from catalogue import data_jobs
    from catalogue.models import DataExport

    form = ExportForm(request.POST)
    if not form.is_valid():
        messages.error(request, "That shop is no longer in the list. Pick another, or none.")
        return
    if DataExport.objects.filter(status__in=[DataExport.Status.QUEUED, DataExport.Status.BUILDING]).exists():
        messages.info(request, "A spreadsheet is being made already. Its Download button appears below when it is "
                               "ready.")
        return
    DataExport.objects.create(created_by=request.user, left_out_retailer=form.cleaned_data["left_out_shop"])
    data_jobs.start_now()
    messages.success(request, "Making the spreadsheet. It takes up to a minute, and its Download button appears "
                              "below when it is ready.")


def take_upload(request):
    """Keep an uploaded file and queue its check. Returns the page to go to: the file's own, or the Your data
    page when the file was refused."""
    import hashlib

    from django.contrib import messages

    from catalogue import data_jobs
    from catalogue.models import DataChange, DataImport

    Status = DataImport.Status
    form = UploadForm(request.POST, request.FILES)
    if not form.is_valid():
        for error in form.errors.get("file", []) or ["Choose your spreadsheet first, then tap Check this file."]:
            messages.error(request, error)
        return reverse("data")
    data, reference = form.contents, form.reference
    sha256 = hashlib.sha256(data).hexdigest()
    # A list of changes whose file is no longer kept cannot be checked again, so this upload takes its place.
    DataImport.objects.filter(sha256=sha256, status=Status.CHECKED, upload__isnull=True).update(
        status=Status.DISCARDED, check_token="")
    # The same file twice is shown where it got to, so it is never made twice. One refused, discarded, failed or
    # undone may be uploaded again, and so may one made without its held changes, to make them: checked again,
    # what was made reads as already so.
    held_left = Exists(DataChange.objects.filter(data_import=OuterRef("pk"), state=DataChange.State.HELD,
                                                 outcome=DataChange.Outcome.NONE))
    earlier = (DataImport.objects.filter(sha256=sha256)
               .exclude(status__in=[Status.REFUSED, Status.DISCARDED, Status.FAILED, Status.UNDONE])
               .exclude(Q(status=Status.APPLIED), held_left)
               .only("pk", "created_at").order_by("-created_at", "-pk").first())
    if earlier is not None:
        messages.info(request, f"You uploaded this file already, on {when(earlier.created_at)}. This is where it "
                               "has got to.")
        return reverse("data_import", args=[earlier.pk])
    upload = DataImport.objects.create(
        created_by=request.user, export_id=reference[0] if reference else None, size_bytes=len(data),
        file_name=form.cleaned_data["file"].name[:200], sha256=sha256, upload=data,
    )
    data_jobs.start_now()
    messages.success(request, "Checking the file. Nothing changes until you have read the list of changes and "
                              "tapped to make them.")
    return reverse("data_import", args=[upload.pk])


@owner_only
def data_page(request):
    """Your data in Excel: make a spreadsheet of the catalogue, download it, and upload it once it is tidied. The
    page refreshes itself while something runs, and starts the runner again when a job waits with none."""
    from django.contrib import messages
    from django.db import DatabaseError
    from django.db.models import BooleanField, ExpressionWrapper

    from catalogue import data_jobs
    from catalogue.models import DataExport, DataImport

    if request.method == "POST":
        target = reverse("data")
        try:
            if request.POST.get("action") == "make":
                make_spreadsheet(request)
            elif request.POST.get("action") == "upload":
                target = take_upload(request)
        except DatabaseError:
            messages.error(request, BUSY)
        return HttpResponseRedirect(target)
    now = timezone.now()
    going = data_jobs.WAITING | data_jobs.RUNNING
    working = [*DataExport.objects.filter(status__in=going).values_list("status", "created_at", "heartbeat_at"),
               *DataImport.objects.filter(status__in=going).values_list("status", "created_at", "heartbeat_at")]
    data_jobs.wake_runner(working, now)
    exports = list(
        DataExport.objects.defer("workbook", "base").select_related("left_out_retailer")
        .annotate(kept=ExpressionWrapper(Q(workbook__isnull=False), output_field=BooleanField()))[:5]
    )
    for export in exports:
        export.size_label = megabytes(export.size_bytes)
        export.rows = ", ".join(f"{name} {count:,}" for name, count in (export.counts or {}).items())
    context = {
        **admin.site.each_context(request), "title": "Your data in Excel", "refresh": bool(working),
        "exports": exports, "imports": list(DataImport.objects.defer("upload")[:10]),
        "export_form": ExportForm(), "upload_form": UploadForm(),
    }
    return render(request, "admin/data.html", context)


@owner_only
@require_GET
def data_download(request, pk):
    from django.contrib import messages

    from catalogue.models import DataExport

    found = (DataExport.objects.filter(pk=pk, status=DataExport.Status.READY)
             .values_list("workbook", "created_at").first())
    if found is None or found[0] is None:
        messages.warning(request, "That spreadsheet is no longer kept. Make a fresh one.")
        return HttpResponseRedirect(reverse("data"))
    data, created_at = found
    response = HttpResponse(bytes(data), content_type=XLSX)
    response["Content-Disposition"] = f'attachment; filename="{DataExport(pk=pk, created_at=created_at).filename}"'
    with pricing.drop_if_locked("Spreadsheet download time"):
        DataExport.objects.filter(pk=pk).update(downloaded_at=timezone.now())
    return response


def import_tap(request, pk):
    """One of the buttons on an uploaded file's page. Each moves the file on only from the state the page showed,
    so a second tap, or a tap from an older page, does nothing."""
    from django.contrib import messages

    from catalogue import data_jobs
    from catalogue.models import DataChange, DataImport

    Status = DataImport.Status
    action = request.POST.get("action", "")
    now = timezone.now()
    jobs = DataImport.objects.filter(pk=pk)
    job = jobs.only("pk", "status", "check_token", "checked_at", "export_id").first()
    if job is None:
        raise Http404("No such upload.")
    made_some = Exists(DataChange.objects.filter(data_import=OuterRef("pk"), outcome=DataChange.Outcome.APPLIED))
    queued = {"heartbeat_at": now, "attempts": 0, "note": "", "error": ""}
    if action in ("apply", "apply_all"):
        token = request.POST.get("check_token", "")
        if job.status in (Status.APPLY_QUEUED, Status.APPLYING, Status.APPLIED):
            messages.info(request, "Its changes are being made already.")
        elif job.status != Status.CHECKED or not token or token != job.check_token:
            messages.warning(request, RECHECKED)
        elif job.checked_at is None or job.checked_at < now - PREVIEW_FRESH:
            messages.warning(request, OLD_PREVIEW)
        elif job.export_id and DataChange.objects.filter(
                Q(applied_at__gt=job.checked_at) | Q(undone_at__gt=job.checked_at),
                data_import__export_id=job.export_id).exclude(data_import_id=job.pk).exists():
            # Its list may count on what the other file has since made or undone, such as a new1 it added.
            messages.warning(request, MADE_SINCE)
        elif jobs.filter(status=Status.CHECKED, check_token=token).update(
                status=Status.APPLY_QUEUED, include_held=action == "apply_all", done=0, **queued):
            data_jobs.start_now()
            messages.success(request, "Making the changes. This page shows how far it has got.")
        else:
            messages.warning(request, RECHECKED)
    elif action == "check_again":
        if jobs.filter(status=Status.CHECKED).update(status=Status.QUEUED, check_token="", **queued):
            data_jobs.start_now()
            messages.success(request, "Checking the file again, against the site as it is now.")
        else:
            messages.warning(request, "Only a checked file whose changes have not been made can be checked again.")
    elif action == "discard":
        if jobs.filter(Q(status=Status.CHECKED) | Q(status=Status.FAILED) & ~made_some).update(
                status=Status.DISCARDED, upload=None, check_token=""):
            messages.success(request, "Discarded. Nothing in this file was made.")
        else:
            messages.warning(request, "Only a file whose changes have not been made can be discarded.")
    elif action == "undo":
        # An undone file with changes left as they were may be undone again, once what stopped them is put right.
        undo_left = Exists(DataChange.objects.filter(data_import=OuterRef("pk"),
                                                     outcome=DataChange.Outcome.UNDO_SKIPPED))
        if jobs.filter(Q(status__in=[Status.APPLIED, Status.FAILED]) & made_some
                       | Q(status=Status.UNDONE) & undo_left).update(status=Status.UNDO_QUEUED, **queued):
            data_jobs.start_now()
            messages.success(request, "Undoing the file, newest change first. Each is undone only while the site "
                                      "still holds what the file left.")
        else:
            messages.warning(request, "This file has no changes to undo.")


# What came of the ready and held changes, as their headings say once the file is made or undone.
CAME_OF = (("applied", "made", "made"), ("undone", "undone", "undone"),
           ("skipped", "left as it was", "left as they were"), ("failed", "could not be made", "could not be made"),
           ("undo_skipped", "not undone", "not undone"), ("", "not made", "not made"))


def came_of(outcomes, going):
    """'2 made, 1 left as it was' from {outcome: count}; "not made yet" while the file is still being made."""
    parts = []
    for outcome, one, many in CAME_OF:
        if outcomes.get(outcome):
            words = one if outcomes[outcome] == 1 else many
            parts.append(f"{outcomes[outcome]:,} {words}{' yet' if going and not outcome else ''}")
    return ", ".join(parts)


def change_sections(job, wanted, page):
    """The preview's sections, each with one page of its lines: one query a section, however long the list."""
    from collections import Counter, defaultdict

    from django.db.models import Count

    from catalogue.management.commands.data_files import SECTIONS
    from catalogue.models import DataChange, DataImport

    Status, State = DataImport.Status, DataChange.State
    states = (job.counts or {}).get("state", {})
    # Once the file is being made or undone, the ready and held headings say what came of them, in one query.
    done = job.status not in (Status.QUEUED, Status.CHECKING, Status.CHECKED, Status.REFUSED, Status.DISCARDED)
    outcomes = defaultdict(Counter)
    if done:
        for state, outcome, count in (DataChange.objects.filter(data_import_id=job.pk, state__in=[State.READY, State.HELD])
                                      .values_list("state", "outcome").annotate(count=Count("pk")).order_by()):
            outcomes[state][outcome] = count
    going = job.status in (Status.APPLY_QUEUED, Status.APPLYING, Status.UNDO_QUEUED, Status.UNDOING)
    sections = []
    for state, heading in SECTIONS:
        count = states.get(state, 0)
        if not count:
            continue
        pages = -(-count // LINES_PER_PAGE)
        number = min(page, pages) if wanted == state else 1
        start = (number - 1) * LINES_PER_PAGE
        # Not job.changes: through the relation each row would load its own upload id again.
        lines = DataChange.objects.filter(data_import_id=job.pk, state=state).order_by("step", "seq").only(
            "sheet", "row", "what", "why", "warning", "state", "kind", "outcome", "outcome_note")[
            start:start + LINES_PER_PAGE]
        result = came_of(outcomes[state], going) if done and state in (State.READY, State.HELD) else ""
        sections.append({
            "state": state, "heading": f"{heading} ({count:,})" + (f": {result}" if result else ""),
            "done": done and state in (State.READY, State.HELD),
            "left": done and state == State.HELD and not job.include_held and bool(outcomes[state].get("")),
            "lines": list(lines), "page": number, "pages": pages,
            "where": f"Lines {start + 1:,} to {min(start + LINES_PER_PAGE, count):,} of {count:,}",
            # What needs his eye is open; what is already so, or changed on the site, is a tap away.
            "open": wanted == state or (not wanted and state in ("ready", "held", "problem")),
        })
    return sections


def plural(count, one, many):
    return f"{count:,} {one if count == 1 else many}"


def result_line(job):
    """What making or undoing the file did, in a sentence or two."""
    from catalogue.models import DataChange, DataImport

    Outcome = DataChange.Outcome
    counts = job.counts or {}
    if job.status == DataImport.Status.APPLIED:
        made = counts.get("outcome", {})
        text = f"Made {plural(made.get(Outcome.APPLIED, 0), 'change', 'changes')}."
        left = [(made.get(Outcome.SKIPPED, 0), "was left as it was", "were left as they were"),
                (made.get(Outcome.FAILED, 0), "could not be made", "could not be made")]
    elif job.status == DataImport.Status.UNDONE:
        undone = counts.get("undo", {})
        text = f"Undid {plural(undone.get(Outcome.UNDONE, 0), 'change', 'changes')}."
        left = [(undone.get(Outcome.UNDO_SKIPPED, 0), "was left as it is", "were left as they are")]
    else:
        return ""
    parts = [plural(count, one, many) for count, one, many in left if count]
    if parts:
        listed = sum(count for count, _one, _many in left)
        text += (f" {' and '.join(parts)}. {'It is' if listed == 1 else 'Each is'} listed below with the reason.")
    return text


@owner_only
def data_import_page(request, pk):
    """One uploaded spreadsheet: being checked, then its changes in plain words with the buttons to make them,
    how far making or undoing them has got, and what was made or left as it was."""
    from django.contrib import messages
    from django.db import DatabaseError
    from django.db.models import BooleanField, ExpressionWrapper

    from catalogue import data_jobs
    from catalogue.models import DataChange, DataImport

    if request.method == "POST":
        try:
            import_tap(request, pk)
        except DatabaseError:
            messages.error(request, BUSY)
        return HttpResponseRedirect(reverse("data_import", args=[pk]))
    Status, Outcome, State = DataImport.Status, DataChange.Outcome, DataChange.State
    job = get_object_or_404(
        DataImport.objects.defer("upload")
        .annotate(kept=ExpressionWrapper(Q(upload__isnull=False), output_field=BooleanField())), pk=pk)
    now = timezone.now()
    data_jobs.wake_runner([(job.status, job.created_at, job.heartbeat_at)], now)
    counts = job.counts or {}
    states = counts.get("state", {})
    ready, held = states.get(State.READY, 0), states.get(State.HELD, 0)
    page = request.GET.get("page", "")
    page = int(page) if page.isdigit() and int(page) > 0 else 1
    listed = job.status not in (Status.QUEUED, Status.CHECKING, Status.REFUSED) and job.checked_at is not None
    made, undone = counts.get("outcome", {}), counts.get("undo", {})
    # A file stopped three times while being made may have made some changes: those can be undone.
    changes = DataChange.objects.filter(data_import_id=job.pk)
    failed_part_made = job.status == Status.FAILED and changes.filter(outcome=Outcome.APPLIED).exists()
    merged = (job.status == Status.APPLIED
              and changes.filter(kind=DataChange.Kind.MERGE, outcome=Outcome.APPLIED).exists())
    left = []
    if job.status == Status.APPLIED and (made.get(Outcome.SKIPPED) or made.get(Outcome.FAILED)):
        left = changes.filter(outcome__in=[Outcome.SKIPPED, Outcome.FAILED])
    elif job.status == Status.UNDONE and undone.get(Outcome.UNDO_SKIPPED):
        left = changes.filter(outcome=Outcome.UNDO_SKIPPED)
    if left:
        left = list(left.order_by("step", "seq").only("what", "outcome", "outcome_note")[:LINES_PER_PAGE])
    progress = ""
    if job.status in (Status.APPLYING, Status.UNDOING):
        doing = "Making" if job.status == Status.APPLYING else "Undoing"
        progress = f"{doing} changes: {job.done:,} of {job.total:,}."
    elif job.status in (Status.APPLY_QUEUED, Status.UNDO_QUEUED):
        progress = f"Waiting to {'make' if job.status == Status.APPLY_QUEUED else 'undo'} the changes."
    if progress and job.note:
        progress += f" {job.note}."
    context = {
        **admin.site.each_context(request), "title": job.file_name, "job": job, "progress": progress,
        "refresh": job.status in data_jobs.WAITING | data_jobs.RUNNING,
        "listed": listed, "summary": counts.get("summary", ""), "unread": counts.get("unread", []),
        "sections": change_sections(job, request.GET.get("section", ""), page) if listed else [],
        "fresh": job.checked_at is not None and job.checked_at >= now - PREVIEW_FRESH,
        "make_label": f"Make {plural(ready, 'change', 'changes')}" if ready else "",
        "make_all_label": (f"Make {plural(ready + held, 'change', 'changes')}, including the {held:,} held for your "
                           "say") if held else "",
        # Made without the held changes: they can still be made from the same file uploaded again.
        "held_left": held if job.status == Status.APPLIED and not job.include_held else 0,
        "can_undo": ((job.status == Status.APPLIED and made.get(Outcome.APPLIED)) or failed_part_made
                     or (job.status == Status.UNDONE and undone.get(Outcome.UNDO_SKIPPED))),
        "can_discard": job.status == Status.CHECKED or (job.status == Status.FAILED and not failed_part_made),
        "result": result_line(job), "left": left, "merges": merged,
    }
    return render(request, "admin/data_import.html", context)
