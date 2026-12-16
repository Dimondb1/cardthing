"""
UK prices: a public page for each game listing what each product usually costs delivered from UK shops, today's
cheapest delivered price, the Price check's verdict and the RRP, so the usual UK price can be quoted and linked to.
The owner, 20 Nov 2026, on making RipRaptor the UK price benchmark, choosing to make visible what the site already
knows rather than build anything new: "We kind of have all this stuff already".

The usual UK price is the Price check's own average (catalogue/fair_price.py): the average of the cheapest delivered
price at a UK shop each day over the last WINDOW_DAYS before today, with at least MIN_SHOPS UK shops listing the
product and MIN_DAYS days of prices. The page lists exactly the products whose Price check rests on that record
(Product.price_basis "record" or "both", kept each hour by refresh_bands), so its figure is the one the product page's
Price check names. Cardmarket and the RRP still inform the verdict, but neither is ever shown as the usual price.

/prices/ lists the games with a figure; /prices/<game>/ is the table, newest set first, PAGE_SIZE rows a page, and
/prices/<game>/<kind>/ the same for one kind of product (kind_url: the kind's address words, as the game's page of it
has, web/type_pages.py), for each kind the game's table holds. The owner, 12 Dec 2026: "give those clean addresses too,
for example /prices/pokemon/booster-boxes/ instead of /prices/pokemon/?type=booster_box"; the old ?type= address moves
there for good. A query for the rows and one for the count, however many products. Kept like any
list page (web.pagecache).
"""
from datetime import timedelta
from decimal import Decimal

from django.core.paginator import Paginator
from django.db.models import Avg, Count, DecimalField, F, IntegerField, Max, OuterRef, Q, Subquery
from django.http import Http404, HttpResponsePermanentRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_safe

from catalogue import fair_price
from catalogue.models import DailyLowestPrice, Game, Listing, Product, fresh
from catalogue.types import DEFAULT as DEFAULT_TYPES, GAME_TYPES, type_label
from content import service as copy

from .pagecache import cached_page

PAGE_SIZE = 100
ON_RECORD = (fair_price.RECORD, fair_price.BOTH)
PENCE = Decimal("0.01")


def on_record():
    """Active products whose Price check rests on our own record of UK shops' prices: the ones with a usual UK
    price."""
    return Product.objects.active().filter(price_basis__in=ON_RECORD)


def with_usual(products, today=None):
    """``products`` with ``usual`` (the Price check's average, fair_price.verdict's) and ``usual_days``, keeping only
    those with MIN_DAYS of prices, and ``checked``: when a shop's price for it was last checked."""
    today = today or timezone.localdate()
    window = DailyLowestPrice.objects.order_by().filter(
        product=OuterRef("pk"), date__lt=today, date__gte=today - timedelta(days=fair_price.WINDOW_DAYS),
    ).values("product")
    buyable = (Q(listings__is_active=True, listings__retailer__is_active=True) & fresh("listings__")
               & Q(listings__availability__in=Listing.BUYABLE, listings__sanity__in=Listing.COUNTED))
    return products.annotate(
        usual=Subquery(window.annotate(value=Avg("price")).values("value"),
                       output_field=DecimalField(max_digits=12, decimal_places=4)),
        usual_days=Subquery(window.annotate(value=Count("pk")).values("value"), output_field=IntegerField()),
        checked=Max("listings__last_checked", filter=buyable),
    ).filter(usual_days__gte=fair_price.MIN_DAYS)


def rows_for(game, kind="", today=None):
    """The game's products with a usual UK price, newest set first, then by kind and name. One query."""
    products = on_record().filter(game=game).select_related("game", "product_set").with_prices().with_release()
    if kind:
        products = products.filter(product_type=kind)
    return with_usual(products, today).order_by(F("release").desc(nulls_last=True), "product_set__name",
                                                "product_type", "name")


def kinds_for(game):
    """[(type, the game's name for it)] of the kinds of product the game's list has, in the game's own order. One
    query."""
    found = set(on_record().filter(game=game).order_by().values_list("product_type", flat=True).distinct())
    ordered = [code for code, _label in GAME_TYPES.get(game.slug, DEFAULT_TYPES) if code in found]
    ordered += sorted(found - set(ordered))
    return [(code, type_label(game.slug, code)) for code in ordered]


def kind_url(game, code):
    """A game's UK prices of one kind, /prices/<game>/<kind>/, or "" for a kind with no address."""
    from .type_pages import slug_for

    slug = slug_for(game.slug, code)
    return reverse("web:prices_kind", args=[game.slug, slug]) if slug else ""


def in_words(label):
    """A kind's label as a heading's words: "Booster box" to "booster box"; one with a capital inside ("Elite Trainer
    Box", "ETB") as it is."""
    return label[:1].lower() + label[1:] if label[1:] == label[1:].lower() else label


def finished(row):
    """The row ready to show: its usual price to the penny, as the product page's Price check gives it, today's
    cheapest delivered price, the RRP, and the Price check, the same whichever shop is cheapest."""
    row.usual = Decimal(row.usual).quantize(PENCE) if row.usual is not None else None
    row.today = row.lowest_known
    row.rrp_figure = row.rrp_now[0] if row.rrp_now else None
    row.check = row.card_check
    return row


@require_safe
@cached_page
def prices_index(request):
    """The games with a UK price list, each with how many products it has. One query."""
    store = copy.for_request(request)
    games = list(Game.objects.filter(is_active=True, products__is_active=True,
                                     products__price_basis__in=ON_RECORD)
                 .annotate(listed=Count("products", distinct=True)).order_by("-listed", "name"))
    heading = copy.get("browse.prices.index_title", store=store)
    return render(request, "web/prices_index.html", {
        "games": games, "least_days": fair_price.MIN_DAYS, "heading": heading, "meta_title": heading,
        "meta_description": copy.get("browse.prices.index_intro", store=store),
        "canonical_url": request.build_absolute_uri(reverse("web:prices")),
    })


@require_safe
@cached_page
def prices_for_game(request, game_slug, kind_slug=None):
    """A game's UK price list, or with ``kind_slug`` its list of one kind (kind_url): only a kind the game's list holds,
    any other sent to the game's list. ?type= moves to the kind's own address for good, the other choices kept."""
    from .type_pages import code_for
    from .views import breadcrumbs_json, ld_json

    game = Game.objects.filter(slug=game_slug, is_active=True).first()
    if game is None:
        raise Http404("No game at that address.")
    store = copy.for_request(request)
    kinds = kinds_for(game)
    whole = reverse("web:prices_game", args=[game.slug])
    if kind_slug is None and "type" in request.GET:
        params = request.GET.copy()
        asked = params.pop("type", [""])[-1]
        target = (kind_url(game, asked) if asked in dict(kinds) else "") or whole
        return HttpResponsePermanentRedirect(target + (f"?{params.urlencode()}" if params else ""))
    kind = ""
    if kind_slug is not None:
        kind = code_for(game.slug, kind_slug) or ""
        if kind not in dict(kinds) or kind_url(game, kind) != request.path:
            if not kind:
                raise Http404("No kind of product at that address.")
            return HttpResponsePermanentRedirect(whole)   # none of the kind on the list: no empty pages
    page = Paginator(rows_for(game, kind), PAGE_SIZE).get_page(request.GET.get("page"))
    rows = [finished(row) for row in page.object_list]
    checked = max((row.checked for row in rows if row.checked), default=None)
    title = copy.get("browse.prices.title", store=store, game=game.name)
    trail = [(copy.get("browse.prices.index_title", store=store), reverse("web:prices")), (title, whole)]
    heading, meta_title = title, title
    description = copy.get("browse.prices.description", store=store, game=game.name)
    canonical = whole
    if kind:
        from .hubs import title_words
        from .templatetags.ripraptor import TITLE_MAX

        label = dict(kinds)[kind]
        canonical = kind_url(game, kind)
        heading = copy.get("browse.prices.kind_title", store=store, game=game.name, type=in_words(label))
        meta_title = copy.get("browse.prices.kind_meta_title", store=store, game=game.name, type=title_words(label))
        if len(meta_title) > TITLE_MAX:
            meta_title = copy.get("browse.prices.kind_meta_title_short", store=store, game=game.name,
                                  type=title_words(label))
        description = copy.get("browse.prices.kind_description", store=store, game=game.name, type=in_words(label))
        trail.append((heading, canonical))
    return render(request, "web/prices.html", {
        "game": game, "rows": rows, "page": page, "kind": kind, "checked": checked, "whole_url": whole,
        "kinds": [(code, label, kind_url(game, code) or whole) for code, label in kinds],
        "days": fair_price.WINDOW_DAYS, "least_days": fair_price.MIN_DAYS, "least_shops": fair_price.MIN_SHOPS,
        "heading": heading, "meta_title": meta_title, "meta_description": description,
        "canonical_url": request.build_absolute_uri(canonical),
        "structured_json": ld_json(breadcrumbs_json(request, trail)),
    })
