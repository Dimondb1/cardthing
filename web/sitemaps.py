"""
The sitemap: the pages worth a search engine's visit, each with the time its content last really changed.

A product is listed while it is worth finding: a shop has it in stock or on pre-order now, it comes out later,
or a shop priced it in the last RECENT_DAYS days. The long tail that no shop has priced for longer stays on
the site and reachable through its set and game pages, which link every product; it is only left out of the
list, so a crawler spends its visits on pages with a price.

lastmod is the latest of the product's own edits (Product.updated_at, which moves only when a field the page
shows is saved), its set's (ProductSet.updated_at: the set's name, code and date are on the product page too)
and the last change of any shop's price, delivery or stock (Listing.changed_at, which a check that finds
nothing new leaves alone). A hidden listing, or one of a shop switched off, counts by when it was hidden or
switched off: that took a shop off the page, and nothing it does while hidden is stamped. Before changed_at
existed the only such record is the last time a shown shop came back into stock. changefreq and priority are
left out: Google ignores them.

Each section costs two queries per sitemap page, however many products there are: a count and the page.
"""

from datetime import timedelta

from django.contrib.sitemaps import Sitemap
from django.core.cache import cache
from django.db.models import Case, Count, Exists, F, Max, OuterRef, Q, Subquery, When
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone

from catalogue.models import DailyLowestPrice, Game, Listing, Product, ProductSet

# A product priced in this window keeps its place. In the 3 October snapshot a quarter of the products a shop
# priced in the four days before had sold out everywhere by the last day; most UK restocks of sealed product
# come within weeks, and the product page compares with a month ago, so a month keeps a page listed through
# a sell-out without listing what no shop has priced for longer.
RECENT_DAYS = 30


def last_listing_change(listings, group):
    """A subquery: the latest change among ``listings`` (filtered on an OuterRef and all sharing one ``group``
    value), or None when none has a recorded change. Hidden listings count, by when they were hidden; the
    last restock stands in only for a shown listing with no recorded change."""
    restock = Case(When(is_active=True, retailer__is_active=True, then="back_in_stock_at"))
    changed = Max(Coalesce("changed_at", restock))
    return Subquery(listings.order_by().values(group).annotate(at=changed).values("at")[:1])


def indexable_products(now=None):
    """Active products worth listing, by pk, with ``listing_changed`` (the last shown listing change, or None)
    and ``set_changed`` (when their set was last edited, or None)."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    buyable = Listing.objects.buyable().filter(product=OuterRef("pk"))
    priced = DailyLowestPrice.objects.filter(product=OuterRef("pk"), date__gte=today - timedelta(days=RECENT_DAYS))
    coming = Q(release_date__gt=today) | Q(release_date__isnull=True, product_set__release_date__gt=today)
    return (
        Product.objects.active()
        .filter(Exists(buyable) | coming | Exists(priced))
        .annotate(
            listing_changed=last_listing_change(Listing.objects.filter(product=OuterRef("pk")), "product"),
            set_changed=F("product_set__updated_at"),
            game_slug=F("game__slug"),   # with its type, the rest of its address (catalogue/product_urls.py)
        )
        .only("slug", "updated_at", "product_type")
        .order_by("pk")
    )


def latest(*moments):
    """The latest of the moments given, ignoring None; None when there are none."""
    return max((moment for moment in moments if moment is not None), default=None)


class ProductSitemap(Sitemap):
    def items(self):
        return indexable_products()

    def lastmod(self, product):
        return latest(product.updated_at, product.set_changed, product.listing_changed)


KIND_CHANGES_KEY = "sitemap:kind-changes:v1"
KIND_CHANGES_SECONDS = 600


def kind_changes():
    """{(game pk, product type): the last change to a page of that kind}: a product's own edit or a shop's change of
    price, delivery or stock, as each product's lastmod counts them (last_listing_change). A game's page and its page
    of one kind changed when one of these did (the owner's Search Console plan, 10 Dec 2026: "Add lastmod dates to hub
    and category entries"). One query, kept for KIND_CHANGES_SECONDS so the games' and kinds' sections share it."""
    found = cache.get(KIND_CHANGES_KEY)
    if found is not None:
        return found
    restock = Case(When(listings__is_active=True, listings__retailer__is_active=True,
                        then="listings__back_in_stock_at"))
    rows = (Product.objects.active().filter(game__is_active=True).order_by()
            .values_list("game_id", "product_type")
            .annotate(edited=Max("updated_at"), changed=Max(Coalesce("listings__changed_at", restock))))
    found = {(game_id, kind): latest(edited, changed) for game_id, kind, edited, changed in rows}
    cache.set(KIND_CHANGES_KEY, found, KIND_CHANGES_SECONDS)
    return found


class GameSitemap(Sitemap):
    """A game's page lists its products with their prices and stock, so it changed when one of them did
    (kind_changes); and its page of every product (type_pages.all_url: the owner, 12 Dec 2026, "make sure that full
    list is crawlable content on a clean address"), for a game with a product, dated the same."""

    def items(self):
        from web import type_pages

        self.changes = kind_changes()
        held = {game_id for game_id, _kind in self.changes}
        found = []
        for game in Game.objects.filter(is_active=True).order_by("pk"):
            found.append((game, game.get_absolute_url()))
            if game.pk in held:
                found.append((game, type_pages.all_url(game)))
        return found

    def location(self, item):
        return item[1]

    def lastmod(self, item):
        game = item[0]
        return latest(*(at for (game_id, _kind), at in self.changes.items() if game_id == game.pk))


class SetSitemap(Sitemap):
    """A set page shows its name, code and date and lists its products with their prices and stock, so it
    changed when it was edited or when one of them changed (a product filed under it included)."""

    def items(self):
        products = Product.objects.active().filter(product_set=OuterRef("pk")).order_by()
        listings = Listing.objects.filter(product__product_set=OuterRef("pk"), product__is_active=True)
        return (
            ProductSet.objects.filter(game__is_active=True)
            .select_related("game")
            .annotate(
                edited=Subquery(products.values("product_set").annotate(at=Max("updated_at")).values("at")[:1]),
                listing_changed=last_listing_change(listings, "product__product_set"),
            )
            .order_by("pk")
        )

    def lastmod(self, product_set):
        return latest(product_set.updated_at, product_set.edited, product_set.listing_changed)


class PageSitemap(Sitemap):
    """The fixed pages. Out now on the drops page (?show=out) has its own title, description and canonical
    address, and lists different products, so it is a page of its own here too."""

    def items(self):
        return ["web:home", "web:deals", "web:per_card", "web:prices", "web:drops", "web:drops?show=out", "web:games",
                "web:about", "web:compare", "web:plan", "web:ask_rip_about", "web:for_shops", "web:list_shop",
                "web:terms"]

    def location(self, name):
        name, _, query = name.partition("?")
        return reverse(name) + (f"?{query}" if query else "")


class PlanSitemap(Sitemap):
    """Each plan's page (web/scenarios.py), for the plans whose game is on the site. One query."""

    def items(self):
        from .scenarios import SCENARIOS

        here = set(Game.objects.filter(is_active=True).values_list("slug", flat=True))
        return [scenario for scenario in SCENARIOS if here.intersection(scenario.games)]


class PricesSitemap(Sitemap):
    """Each game's UK prices page (web/price_list.py), for the games with a usual UK price to list, and its page of each
    kind the list holds (price_list.kind_url; the owner, 12 Dec 2026). Two queries."""

    def items(self):
        from .price_list import ON_RECORD, kind_url, on_record

        games = {game.pk: game for game in Game.objects.filter(is_active=True, products__is_active=True,
                                                                products__price_basis__in=ON_RECORD).distinct()}
        kinds = {}
        for game_id, kind in (on_record().filter(game_id__in=list(games)).order_by()
                              .values_list("game_id", "product_type").distinct()):
            kinds.setdefault(game_id, []).append(kind)
        found = []
        for pk in sorted(games):
            game = games[pk]
            found.append(reverse("web:prices_game", args=[game.slug]))
            found += sorted(url for url in (kind_url(game, kind) for kind in kinds.get(pk, [])) if url)
        return found

    def location(self, path):
        return path


class GuideSitemap(Sitemap):
    """The Guides page, the Fair Price Checker, the guide built from live prices (guides/compare.py) and each
    published guide, once one is published (before that they are not public). A guide's checklist is a printout of
    it, so it is left out."""

    def items(self):
        from guides import state
        from guides.models import Guide

        if not state.current()["live"]:
            return []   # read from the cache: no query before a guide is published
        guides = list(Guide.objects.filter(is_published=True).only("slug", "updated_at"))
        return ["web:guides", "web:fair_price", "web:guide_compare", *guides] if guides else []

    def location(self, item):
        return reverse(item) if isinstance(item, str) else item.get_absolute_url()

    def lastmod(self, item):
        if item == "web:guide_compare":
            # The day its examples' prices were last checked (from its kept copy: no query when it is warm).
            from datetime import datetime, time

            from guides import compare

            day = compare.modified(compare.examples())
            return timezone.make_aware(datetime.combine(day, time.min))
        return None if isinstance(item, str) else item.updated_at


class TypeSitemap(Sitemap):
    """A game's page of one kind of product (web/type_pages.py), for each kind with type_pages.PAGE_LEAST products or
    more, dated by its kind's last change (kind_changes). Two queries, and one more when the games' section has not
    just counted the changes."""

    def items(self):
        from web import type_pages

        self.changes = kind_changes()
        return type_pages.sitemap_pages()

    def location(self, item):
        from web import type_pages

        game, code = item
        return type_pages.url_for(game, code)

    def lastmod(self, item):
        game, code = item
        return self.changes.get((game.pk, code))


class SetKindSitemap(Sitemap):
    """A set's page of one kind of product, /games/<game>/<set>/<kind>/ (web/type_pages.py set_kind_url), for every set
    and kind with a product on the site (the owner, 12 Dec 2026: "Add the clean pages to the sitemap ... No empty
    pages"), dated by the last change to one of them: a product's own edit or a shop's change of price, delivery or
    stock, as kind_changes counts a kind's. A page with fewer than type_pages.PAGE_LEAST products is left out, as it
    tells search engines not to list it (views.set_detail). Two queries."""

    def items(self):
        from web import type_pages

        restock = Case(When(listings__is_active=True, listings__retailer__is_active=True,
                            then="listings__back_in_stock_at"))
        rows = (Product.objects.active().filter(game__is_active=True).exclude(product_set=None).order_by()
                .values_list("product_set_id", "product_type")
                .annotate(edited=Max("updated_at"), changed=Max(Coalesce("listings__changed_at", restock)),
                          held=Count("pk", distinct=True)))
        changes, thin = {}, set()
        for set_id, kind, edited, changed, held in rows:
            changes[set_id, kind] = latest(edited, changed)
            if held < type_pages.PAGE_LEAST:
                thin.add((set_id, kind))
        # Which sets hold one kind alone, Other counted, from the same rows (type_pages.one_kind_sets): no query more.
        kinds = {}
        for set_id, kind in changes:
            kinds.setdefault(set_id, set()).add(kind)
        one_kind = {set_id: next(iter(held)) for set_id, held in kinds.items() if len(held) == 1}
        sets = ProductSet.objects.filter(pk__in={set_id for set_id, kind in changes if kind != Product.Type.OTHER}) \
            .select_related("game").in_bulk()
        found = []
        for (set_id, kind), at in sorted(changes.items()):
            product_set = sets.get(set_id)
            if product_set is None or kind == Product.Type.OTHER or (set_id, kind) in thin:
                continue
            url = type_pages.set_kind_url(product_set, kind, product_set.game.slug, one_kind=one_kind)
            # A kind that is all the set holds is the set's own page, listed in the sets' sitemap (type_pages).
            if url and url != reverse("web:set", args=[product_set.game.slug, product_set.slug]):
                found.append((url, latest(product_set.updated_at, at)))
        return found

    def location(self, item):
        return item[0]

    def lastmod(self, item):
        return item[1]


class BlackFridaySitemap(Sitemap):
    """The Black Friday hub, and each game's Black Friday page while it is published (web/black_friday.py: enough
    genuine price drops now). One query."""

    def items(self):
        from web import black_friday

        return black_friday.sitemap_paths()

    def location(self, path):
        return path


class WeeklySitemap(Sitemap):
    """The weekly price wraps (web/weekly.py): the list of them, and every week's, each dated by when it was
    published. One query."""

    def items(self):
        from catalogue.models import WeeklyWrap

        wraps = list(WeeklyWrap.objects.only("published_on", "published_at"))
        self.newest = max((wrap.published_at for wrap in wraps), default=None)
        return (["web:weekly"] if wraps else []) + wraps

    def location(self, item):
        return reverse(item) if isinstance(item, str) else item.get_absolute_url()

    def lastmod(self, item):
        return self.newest if isinstance(item, str) else item.published_at


class ReportSitemap(Sitemap):
    """The reports (web/reports.py): /reports/, the Fair-Price Index's page and every published month, dated by when
    the newest month's, or each month's, figures were worked out (each morning for the month so far). One query;
    nothing before the first report."""

    def items(self):
        from catalogue.models import FairPriceReport

        reports = list(FairPriceReport.objects.only("month", "published_at", "facts"))
        self.newest = max((report.figures_at for report in reports), default=None)
        return (["web:reports", "web:fair_price_index"] if reports else []) + reports

    def location(self, item):
        return reverse(item) if isinstance(item, str) else item.get_absolute_url()

    def lastmod(self, item):
        return self.newest if isinstance(item, str) else item.figures_at


SITEMAPS = {
    "products": ProductSitemap,
    "games": GameSitemap,
    "types": TypeSitemap,
    "sets": SetSitemap,
    "set-types": SetKindSitemap,
    "pages": PageSitemap, "plans": PlanSitemap,
    "prices": PricesSitemap,
    "guides": GuideSitemap,
    "black-friday": BlackFridaySitemap,
    "weekly": WeeklySitemap,
    "reports": ReportSitemap,
}
