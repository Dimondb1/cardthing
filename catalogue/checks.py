"""
What the owner should look at, for the Things to check page in admin: prices
the other shops make doubtful or impossible, wrong matches behind impossible
savings, products that look like duplicates, products the stockist finder
may have found at another shop, shops whose delivery charge is not known,
announced sets waiting for a tap, release dates the sources disagree on and
release sources that have stopped answering. Each comes with its fix.

Only rows that change what a visitor sees are listed: a doubtful price that is
dearer than another shop's, or out of stock, never shows as the cheapest, so it
is left as it is. The autopilot (catalogue/autopilot.py) answers the rows the
evidence settles before the owner sees them.
"""

from copy import copy
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db.models import Case, Count, Exists, IntegerField, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from . import offers
from .models import (
    CheckAnswer, Listing, OutboundClick, Product, Release, ReleaseSourceState, Retailer, ShopProduct, fresh,
)
from .pricing import MARKETPLACES

# How many doubtful or excluded prices the page lists at once.
SANITY_ROWS = 50
# Doubtful prices of the products people clicked through for in this many days come first.
CLICK_DAYS = 7
# How many products found at another shop the page lists at once.
FOUND_ROWS = 50
# How many announced sets, and release date disagreements, the page lists at once.
RELEASE_ROWS = 50
# Sources further apart than this on a set's date go to the owner.
DATE_GAP_DAYS = 1
# The autopilot's answers are listed at the top of the page, with Undo, for this long, this many at once.
ANSWERS_DAYS = 7
ANSWER_ROWS = 100
# The hourly merge's own answers are listed after the others and do not count against ANSWER_ROWS: its
# first run after a rule change can make hundreds, and each must keep its Undo.
HOURLY_MERGE_ROWS = 1000


def judged():
    """Listings that are judged and shown: a hidden listing, a switched-off shop or product waits until it is back."""
    return Listing.objects.live().filter(product__is_active=True)


def sanity_counts():
    """{'doubtful': n, 'excluded': n} over every judged listing, in one query, for the section headings."""
    return judged().aggregate(
        doubtful=Count("pk", filter=Q(sanity=Listing.Sanity.DOUBTFUL)),
        excluded=Count("pk", filter=Q(sanity=Listing.Sanity.EXCLUDED)),
    )


def doubtful_waiting(checked=False):
    """Doubtful prices a visitor sees as the product's cheapest: buyable, and no buyable price comes before
    them in the order the product page shows (confirmed delivered prices first, cheapest first, then the
    prices whose delivery is not known).

    A doubtful price that comes after another shop's, or is out of stock, never shows as the cheapest and
    claims no saving, so it waits for nobody. It is listed again if it becomes the cheapest.

    A price checked as the right product (a standing Checked answer for this price and title) waits for
    nobody either; ``checked`` gives those instead.
    """
    buyable = Listing.objects.buyable().filter(product=OuterRef("product_id"))
    known_cheaper = buyable.filter(delivery_known=True, delivered_price__lt=OuterRef("delivered_price"))
    any_known = buyable.filter(delivery_known=True)
    unknown_cheaper = buyable.filter(delivery_known=False, delivered_price__lt=OuterRef("delivered_price"))
    is_checked = Exists(CheckAnswer.objects.filter(
        kind=CheckAnswer.Kind.CHECKED, undone_at__isnull=True, listing=OuterRef("pk"), price=OuterRef("price"),
        title=OuterRef("title"),
    ))
    rows = (
        Listing.objects.buyable().filter(product__is_active=True, sanity=Listing.Sanity.DOUBTFUL)
        .exclude(Q(delivery_known=True) & Exists(known_cheaper))
        .exclude(Q(delivery_known=False) & (Exists(any_known) | Exists(unknown_cheaper)))
    )
    return rows.filter(is_checked) if checked else rows.exclude(is_checked)


def doubtful_count():
    """How many doubtful prices wait for the owner, counted as the page counts them."""
    return doubtful_waiting().count()


def checked_count():
    """How many doubtful prices are checked as the right product and left as shown."""
    return doubtful_waiting(checked=True).count()


def doubtful_prices(now=None, limit=SANITY_ROWS):
    """Doubtful prices that wait for the owner, most clicked products first, then oldest verdict: the first
    ``limit`` (the page's SANITY_ROWS; the Claude judge looks further)."""
    since = (now or timezone.now()) - timedelta(days=CLICK_DAYS)
    clicks = (
        OutboundClick.objects.people().filter(product=OuterRef("product_id"), created_at__gte=since)
        .order_by().values("product").annotate(n=Count("id")).values("n")
    )
    return list(
        doubtful_waiting()
        .annotate(clicks=Coalesce(Subquery(clicks, output_field=IntegerField()), Value(0)))
        .select_related("product__game", "product__product_set", "retailer")
        .order_by("-clicks", "sanity_at", "pk")[:limit]
    )


def attach_partners(rows):
    """Set ``partners`` on each doubtful price of ``rows``: for one two shops disagree over, the other shop's price
    (doubtful too, and never listed on its own, since it is not the cheapest), with ``times``, how many times the
    row's price it is; and ``several`` on the row and each partner, what the count rule reads of it
    (multiples.reading: "A display of 6: ..."), or "". Two queries, whatever the number of rows.

    The owner, 8 Dec 2026, of a single deck at £13.28 listed as doubtful beside a display of six at £97.15 that had
    no row and no button: "Pack of 6 vs a single how are stopping this happening"."""
    from . import multiples

    for row in rows:
        row.partners, row.several, row.names_several = [], "", False
    wanted = {row.product_id for row in rows}
    if not wanted:
        return rows
    others = {}
    for other in (Listing.objects.buyable().filter(product_id__in=wanted)
                  .select_related("product__game", "product__product_set", "retailer").order_by("delivered_price", "pk")):
        others.setdefault(other.product_id, []).append(other)
    shown = {row.pk for row in rows}
    for row in rows:
        if row.sanity_reason.startswith("the two shops disagree"):
            row.partners = [other for other in others.get(row.product_id, ())
                            if other.pk != row.pk and other.pk not in shown and other.sanity == Listing.Sanity.DOUBTFUL]
    every = [*rows, *(other for row in rows for other in row.partners)]
    texts = dict(Listing.objects.filter(pk__in=[one.pk for one in every]).values_list("pk", "description"))
    for one in every:
        text = texts.get(one.pk) or ""
        found = multiples.reading(one, others.get(one.product_id, ()), text=text)
        one.several = found.why if found is not None else ""
        # Whether its page names a number to a display or case at all, whatever its price: a reason to ask Claude
        # about it (judge.open_rows).
        one.names_several = one.retailer.source_type not in MARKETPLACES and bool(
            multiples.named(one.product.product_type, one.title, text))
    for row in rows:
        mine = row.delivered_price if row.delivery_known else row.price
        for other in row.partners:
            theirs = other.delivered_price if other.delivery_known else other.price
            other.times = (theirs / mine).quantize(Decimal("0.1")) if mine and mine > 0 else None
    return rows


def excluded_prices():
    """Listings kept out of the comparison because they are far from every other shop, newest verdict first."""
    return list(
        judged().filter(sanity=Listing.Sanity.EXCLUDED)
        .select_related("product__game", "retailer")
        .order_by("-sanity_at", "pk")[:SANITY_ROWS]
    )


def wrong_matches(doubtful_too=False):
    """[(product, summary)] where the cheapest confirmed delivered price is more than MAX_REAL_PERCENT under
    the next one: usually a different product matched (a pack against a box). The site already claims no
    saving for these. A product whose cheapest price is doubtful is listed under doubtful prices instead.

    ``doubtful_too`` also lists every product whose cheapest or next price is doubtful, for the
    suspect_savings command, which lists every saving the site holds back.
    """
    candidates = gap_candidates(doubtful_too)
    if not candidates:
        return []
    products = (Product.objects.for_lists().priced().filter(pk__in=candidates)
                .prefetch_related(offers.buyable_prefetch()))
    rows = []
    for product in products.order_by("name"):
        summary = offers.summarise(product)
        best, second = summary.best, summary.second
        if doubtful_too:
            if summary.suspect and best and second:
                rows.append((product, summary))
            continue
        if not (best and second and best.delivery_known and second.delivery_known) or second.delivered_price <= 0:
            continue
        if best.sanity == Listing.Sanity.DOUBTFUL:
            continue
        gap = (second.delivered_price - best.delivered_price) / second.delivered_price * 100
        if gap > offers.MAX_REAL_PERCENT:
            rows.append((product, summary))
    if not rows:
        return rows
    # A cheapest price checked as the right product (by Claude, at this price and title) waits for nobody: the
    # site claims no saving for it already. It comes back when its price or title changes.
    checked = set(CheckAnswer.objects.filter(
        kind=CheckAnswer.Kind.CHECKED, undone_at__isnull=True, listing_id__in=[s.best.pk for _, s in rows],
    ).values_list("listing_id", "price", "title"))
    return [(product, summary) for product, summary in rows
            if (summary.best.pk, summary.best.price, summary.best.title) not in checked]


def gap_candidates(doubtful_too=False):
    """The products wrong_matches need look at: those whose two first offers (in the order offers.buyable_prefetch
    gives them) are far apart, or, ``doubtful_too``, doubtful. Read as plain values in one query, so the full products
    and offers are loaded only for these: loading every priced product to count a handful took two seconds and more
    on every dashboard build (the owner, 7 Nov 2026: "look at why it takes so long to open the dashboard")."""
    rows = (
        Listing.objects.filter(fresh(), is_active=True, retailer__is_active=True,
                               availability__in=Listing.BUYABLE, product__is_active=True)
        .exclude(sanity=Listing.Sanity.EXCLUDED)
        .order_by("product_id", "-delivery_known", "delivered_price", "retailer__name")
        .values_list("product_id", "delivery_known", "delivered_price", "sanity")
    )
    found, first = set(), {}
    taken = {}
    for product_id, known, price, sanity in rows.iterator(chunk_size=5000):
        place = taken.get(product_id, 0)
        taken[product_id] = place + 1
        if place == 0:
            first[product_id] = (known, price, sanity)
            continue
        if place > 1:
            continue
        best_known, best_price, best_sanity = first.pop(product_id)
        doubtful = Listing.Sanity.DOUBTFUL in (best_sanity, sanity)
        far = (best_known and known and price and price > 0
               and (price - best_price) / price * 100 > offers.MAX_REAL_PERCENT)
        if far or (doubtful_too and doubtful):
            found.add(product_id)
    return found


def kept_apart():
    """{frozenset of two product pks} the owner said are not the same product, still standing."""
    return {
        frozenset(pair) for pair in CheckAnswer.objects.filter(
            kind=CheckAnswer.Kind.APART, undone_at__isnull=True, product__isnull=False, other__isnull=False,
        ).values_list("product_id", "other_id")
    }


def held_apart():
    """{frozenset of two product pks} Claude keeps apart for now (a standing Kept apart for now answer), while
    Claude is on: it lifts each hold when what the site holds about the pair changes (judge.lift_holds). With
    Claude off nobody would, so the pairs are the owner's to see again."""
    from .models import ClaudeJudge

    state = ClaudeJudge.current()
    if not (settings.RIPRAPTOR_CLAUDE and state is not None and state.enabled):
        return set()
    return {
        frozenset(pair) for pair in CheckAnswer.objects.filter(
            kind=CheckAnswer.Kind.HELD, undone_at__isnull=True, product__isnull=False, other__isnull=False,
        ).values_list("product_id", "other_id")
    }


def shop_listings(products=None):
    """{product id: {shop id: shown}} for listings at shops, not marketplaces, in one query: ``shown`` is
    False for a listing hidden by the owner, the autopilot or Claude. ``products`` limits it to those
    product ids; by default every product still shown."""
    rows = Listing.objects.exclude(retailer__source_type__in=MARKETPLACES)
    rows = rows.filter(product_id__in=products) if products is not None else rows.filter(product__is_active=True)
    found = {}
    for product_id, retailer_id, shown in rows.values_list("product_id", "retailer_id", "is_active"):
        found.setdefault(product_id, {})[retailer_id] = shown
    return found


def shown_at(listings):
    """The shops of a product's shop_listings that show it."""
    return {shop for shop, shown in listings.items() if shown}


LEAVES_THE_SITE = "a shop's price would leave the site"


def shops_in_the_way(keep, other):
    """Why the shops say two products may not be merged, from their shop_listings, or "".

    A shop that shows both under their own names sells two products. eBay and Amazon search for every
    product, so they say nothing, and nor does a hidden listing (often another product the shop sells).
    A shop whose listing on the kept product is hidden and on the other is shown would lose its price
    from the site, since a merge leaves a shop's second listing on the switched-off product."""
    if shown_at(keep) & shown_at(other):
        return "a shop sells both"
    if {shop for shop, shown in keep.items() if not shown} & shown_at(other):
        return LEAVES_THE_SITE
    return ""


def duplicates(among=None, now=None):
    """[(keep, [others])] of products that may be one product, from the pairs merge_duplicates.duplicate_pairs
    finds: each other is paired with its keep on its own, never through a third product. Strict duplicates
    are merged every hour already; what is left here is for the owner or Claude. Three queries.

    A pair the owner said are not the same is left out, and so is one a shop shows both of: a shop that
    shows both under their own names sells two products (shops_in_the_way: never eBay or Amazon, nor a
    hidden listing), unless their names agree and its two prices are near (listed_twice), which Claude looks at. When a shop shows one and has hidden its listing on the other, the one it shows is
    kept, so its price stays on the site. Two others one shop shows side by side go under their keep
    separately, so Merge these never joins them.

    It reads every product on the site and works out each one's name keys: seconds of processor time at the live
    site's size. So what it finds is kept (keep_duplicates) for the page to open from (kept_duplicates), and a tap
    on the page checks its own pair or group with ``among``, those products' ids: the same answer for them, since
    a pair is offered, kept apart or turned round on its own two products alone, in a fraction of the time.
    ``now`` is the time the copy is kept as found at.
    """
    from .management.commands.merge_duplicates import certainty, duplicate_pairs, sets_remembered, shown_products

    with sets_remembered():
        if among is None:
            pairs = duplicate_pairs()
            found = grouped(pairs, shop_listings(), certainty) if pairs else []
            keep_duplicates(found, now)
            return found
        among = list(among)
        pairs = duplicate_pairs(shown_products().filter(pk__in=among))
        return grouped(pairs, shop_listings(among), certainty) if pairs else []


# A pair one shop shows both of, at prices no further apart than this, is still asked about when the two names agree.
LISTED_TWICE_LOW, LISTED_TWICE_HIGH = Decimal("0.6"), Decimal("1.67")


def shop_rows(product_ids):
    """{product id: {shop id: its listing}} at shops, not marketplaces, for listed_twice. One query."""
    rows = {}
    for listing in (Listing.objects.filter(product_id__in=product_ids).exclude(retailer__source_type__in=MARKETPLACES)
                    .select_related("retailer").only("product_id", "retailer_id", "retailer__name", "title", "price",
                                                     "availability", "is_active").order_by("retailer__name", "pk")):
        rows.setdefault(listing.product_id, {})[listing.retailer_id] = listing
    return rows


def listed_twice(keep, other, level, rows=None):
    """[(shop, its listing of keep, its listing of other)] for the shops that show both products of a pair that may
    still be one product, or [] when it may not: an item a shop lists on two pages (an old page and a new one, one with
    a limit per customer). Only where the two names agree (``level``, merge_duplicates.certainty: strong or close), the
    two are not filed under two sets, and every such shop's two prices are near each other.

    Until 24 Dec 2026 such a pair was dropped here without a word: never merged, never sent to Claude, never shown to
    the owner. "S&V Destined Rivals Booster Box" at £289.98 stood beside the main page's £292.50 for days (the owner:
    "duplicates should be handled by inbuilt Claude AI in RipRaptor, not Ben or Taco manually"). The rules still never
    merge one: only Claude, when sure, or the owner. ``rows`` is shop_rows for the products, read here without it."""
    from .management.commands.merge_duplicates import CERTAIN, LIKELY

    if level not in (CERTAIN, LIKELY) or keep.product_type != other.product_type:
        return []
    if keep.product_set_id and other.product_set_id and keep.product_set_id != other.product_set_id:
        return []
    rows = shop_rows([keep.pk, other.pk]) if rows is None else rows
    ours, theirs = rows.get(keep.pk, {}), rows.get(other.pk, {})
    both = [(ours[shop].retailer, ours[shop], theirs[shop]) for shop in ours if shop in theirs]
    if any(not ours.is_active or not theirs.is_active for _shop, ours, theirs in both):
        return []   # one hidden by the owner, the autopilot or Claude: often another product the shop sells
    for _shop, ours, theirs in both:
        if not ours.price or not theirs.price or not LISTED_TWICE_LOW <= ours.price / theirs.price <= LISTED_TWICE_HIGH:
            return []
    return both


def grouped(pairs, shops, certainty):
    """duplicates() for these pairs and these shop_listings."""
    apart = kept_apart() | held_apart()
    by_keep, twice = {}, []
    for keep, other in pairs:
        if frozenset((keep.pk, other.pk)) in apart:
            continue
        ours, theirs = shops.get(keep.pk, {}), shops.get(other.pk, {})
        if shops_in_the_way(ours, theirs):
            if shops_in_the_way(theirs, ours):
                twice.append((keep, other))
                continue
            keep, other = other, keep
        by_keep.setdefault(keep.pk, (keep, []))[1].append(other)
    found = []
    for keep, others in sorted(by_keep.values(), key=lambda row: (row[0].name, row[0].pk)):
        groups = []
        for other in others:
            theirs = shops.get(other.pk, {})
            group = next((g for g in groups if not shops_in_the_way(g[0], theirs)), None)
            if group is None:
                group = (dict(shops.get(keep.pk, {})), [])
                groups.append(group)
            taken, members = group
            taken.update({shop: shown or taken.get(shop, False) for shop, shown in theirs.items()})
            # Its own copy for each pair: the page hangs Claude's answer about this pair on it.
            member = copy(other)
            member.certainty = certainty(keep, other)
            members.append(member)
        found += [(keep, members) for _, members in groups]
    rows = shop_rows({product.pk for pair in twice for product in pair}) if twice else {}
    for keep, other in twice:
        level = certainty(keep, other)
        if listed_twice(keep, other, level, rows):
            member = copy(other)
            member.certainty = level
            found.append((keep, [member]))   # on its own: never joined with a third product
    return found


DUPLICATES_KEY = "checks:duplicates:v1"
# The hourly tidy finds them again every hour, and warm_pages (cron, a process of its own) when the copy is older than
# this or gone (find_if_due). No page and no turn of the reader ever does: on the live server, 26 Dec 2026, a copy two
# hours old had the dashboard find them as it opened, past the website's 60 seconds ("Dashboard doesnt load anymore"),
# and the reader on its main loop, past its watchdog's three minutes, so it was killed and began again, over and over.
DUPLICATES_OLD = timedelta(hours=2)
FINDING_KEY = "checks:duplicates:finding"
FIND_AT_ONCE = 1000          # products: a catalogue this small (a copy on a laptop) is read at once, by the page itself
FINDING_AGAIN = 30 * 60      # seconds before another try at finding them, when one was stopped part way


def keep_duplicates(groups, now=None):
    """Keep what duplicates() found, and when, in the shared cache: each group as its products' ids, with each
    pair's certainty. The products themselves are read again when the page opens, so a name, a type or a price
    changed since is shown as it is now."""
    from django.core.cache import cache

    cache.set(DUPLICATES_KEY, {
        "found_at": now or timezone.now(),
        "groups": [(keep.pk, [(other.pk, other.certainty) for other in others]) for keep, others in groups],
    }, DUPLICATE_COUNTS_SECONDS)


FIND_ASKED_KEY = "checks:duplicates:asked"


def ask_to_find():
    """Look for duplicates again now, from the page: find_if_due does it at its next turn, within five minutes."""
    from django.core.cache import cache

    cache.set(FIND_ASKED_KEY, 1, DUPLICATE_COUNTS_SECONDS)


def find_if_due(now=None):
    """Find the duplicates again when no copy is kept, or only one older than DUPLICATES_OLD, at most every
    FINDING_AGAIN. For a process of its own (warm_pages, from cron), never a page or the reader: it reads every product
    on the site, minutes on a busy server. Returns whether it did."""
    from django.core.cache import cache

    now = now or timezone.now()
    kept = cache.get(DUPLICATES_KEY)
    if kept and cache.get(DUPLICATE_COUNTS_KEY) and now - kept["found_at"] <= DUPLICATES_OLD \
            and not cache.get(FIND_ASKED_KEY):
        return False
    if not cache.add(FINDING_KEY, now, FINDING_AGAIN):
        return False
    note_duplicate_counts(duplicates(now=now), now)
    cache.delete(FINDING_KEY)
    cache.delete(FIND_ASKED_KEY)
    return True


def kept_duplicates(now=None, fresh=False, wait=False):
    """(groups, found_at): duplicates() as it was last found, for the Things to check page to open from. Until
    4 Dec 2026 the page found them again each time it opened, two thirds of its time on a copy of the site at live
    size, and the owner that day: "Things to check in admin is never loading".

    The copy is the hourly tidy's (tidy_all), or warm_pages' after the cache is emptied (find_if_due), or the last
    tap's that found them all. Read from it: every product still on the site, in
    two queries, less the pairs the owner or Claude has kept apart since (two more). A pair merged since has lost a
    product and is dropped, so a tap shows at once. What a kept copy cannot know until the next find: a duplicate
    new since, a pair a rename or a shop's new page has since told apart. A tap checks its own pair as it stands
    (duplicates(among)), so nothing stale is ever merged.

    With no copy, or ``fresh``, they are found now and kept. With ``wait`` (the page) they are not,
    but in a small catalogue (FIND_AT_ONCE): (None, None) says they are being looked for, and warm_pages has them
    within minutes (find_if_due)."""
    from django.core.cache import cache

    from .management.commands.merge_duplicates import shown_products

    now = now or timezone.now()
    kept = None if fresh else cache.get(DUPLICATES_KEY)
    if not kept:
        if wait and not fresh and shown_products().count() > FIND_AT_ONCE:
            return None, None
        return duplicates(now=now), now
    wanted = sorted({pk for keep, others in kept["groups"] for pk in (keep, *(other for other, _ in others))})
    products = {}
    for start in range(0, len(wanted), 500):
        products.update({product.pk: product for product in shown_products().filter(pk__in=wanted[start:start + 500])})
    apart = (kept_apart() | held_apart()) if products else set()
    found = []
    for keep_pk, others in kept["groups"]:
        keep = products.get(keep_pk)
        if keep is None:
            continue
        members = []
        for other_pk, level in others:
            other = products.get(other_pk)
            if other is None or frozenset((keep_pk, other_pk)) in apart:
                continue
            # Its own copy for each pair, as duplicates() gives: the page hangs Claude's answer on it.
            member = copy(other)
            member.certainty = level
            members.append(member)
        if members:
            found.append((keep, members))
    return found, kept["found_at"]


def small_catalogue():
    """Whether there are few enough products to work the duplicates out while something waits (FIND_AT_ONCE)."""
    return Product.objects.filter(is_active=True).count() <= FIND_AT_ONCE


def duplicates_to_ask(now=None):
    """The possible duplicates for Claude's runs (judge.open_rows): as last found, never found again there but in a
    small catalogue. A run asked for them three to five times over before it wrote down that it had begun, so on the
    live server it was stopped at its 15 minutes with nothing sorted and nothing said (27 Dec 2026: "Claude is on and
    says starting, but sorting has not started since 17:25"). Each act checks its own pair as it stands. [] while
    none have been found: the next run has them."""
    if small_catalogue():
        return duplicates(now=now)
    return kept_duplicates(now, wait=True)[0] or []


def still_offered(keep, other, twice=False):
    """Whether Possible duplicates still offers this pair, checked for these two products alone: both shown,
    not kept apart, a key in common and no shop in the way, unless Claude was told that one lists both (``twice``)."""
    from .management.commands.merge_duplicates import share_a_key

    products = {p.pk: p for p in Product.objects.filter(pk__in=[keep.pk, other.pk], is_active=True)
                .select_related("game", "product_set")}
    if len(products) != 2 or frozenset(products) in kept_apart() | held_apart():
        return False
    if not share_a_key(products[keep.pk], products[other.pk]):
        return False
    shops = shop_listings(list(products))
    ours, theirs = shops.get(keep.pk, {}), shops.get(other.pk, {})
    if not (shops_in_the_way(ours, theirs) and shops_in_the_way(theirs, ours)):
        return True
    if not twice:
        return False   # a shop began to list both while Claude was asked: it has not been told
    from .management.commands.merge_duplicates import certainty

    first, second = products[keep.pk], products[other.pk]
    return bool(listed_twice(first, second, certainty(first, second)))


def unknown_delivery_shops():
    """Shops, not marketplaces, with prices whose delivery charge is not known, most affected first."""
    return list(
        Retailer.objects.filter(is_active=True)
        .exclude(source_type__in=MARKETPLACES)
        .annotate(unknown=Count("listings", filter=Q(listings__delivery_known=False, listings__is_active=True)))
        .filter(unknown__gt=0)
        .order_by("-unknown", "name")
    )


def found_waiting():
    """Rows the stockist finder found that wait for the owner, at shops and of products still shown."""
    return ShopProduct.objects.filter(
        source=ShopProduct.Source.FINDER, status=ShopProduct.Status.REVIEW, retailer__is_active=True,
        suggested__isnull=False, suggested__is_active=True,
    )


def found_stockists(now=None, limit=FOUND_ROWS):
    """Products the finder may have found at another shop, the ones visitors want most first, then newest:
    the first ``limit`` (the page's FOUND_ROWS; the Claude judge looks further).

    One query for the rows and the finder's interest queries for the order.
    """
    from .finder import interest_scores

    rows = list(found_waiting().select_related("retailer", "suggested__game", "suggested__product_set")
                .order_by("-last_seen", "-pk"))
    if len(rows) > 1:
        scores = interest_scores(now, visitors_only=True)
        rows.sort(key=lambda row: -scores.get(row.suggested_id, 0))
    return rows[:limit]


def release_candidates(now=None, limit=RELEASE_ROWS):
    """Announced sets no rule could add, waiting for Add set or Not a set, newest first, in one query.

    A row about a set the site has is listed only when it gives a full date and the set has none (a lone
    community source's date for a set added by hand, say): otherwise it has nothing to add, and a date
    that differs from the set's is under release dates to confirm. Rows about sets released long ago are
    recorded but never listed. Nor, while Claude is on, is a row Claude left unadded for now (set_judge): it
    is Claude's until what it was sent changes or set_judge.SET_RECHECK passes (set_judge.lift_holds), or the
    owner undoes it. With Claude off nobody would look again, so those rows are the owner's to see.
    """
    from .models import ClaudeJudge
    from .releases import NAMES_SOURCE, local_today, recent_cutoff

    cutoff = recent_cutoff(local_today(now or timezone.now()))
    undated_set = Q(product_set__release_date__isnull=True, precision=Release.Precision.DAY)
    rows = Release.objects.filter(status=Release.Status.PENDING, game__is_active=True)
    if settings.RIPRAPTOR_CLAUDE:
        # Still one query: whether Claude is switched on is asked inside it.
        held = CheckAnswer.objects.filter(kind=CheckAnswer.Kind.SET_HELD, undone_at__isnull=True, release__isnull=False)
        held = held.filter(Exists(ClaudeJudge.objects.filter(pk=1, enabled=True)))
        rows = rows.exclude(pk__in=held.values("release_id"))
    return list(
        rows
        .filter(Q(product_set__isnull=True) | undated_set)
        .filter(Q(release_date__isnull=True) | Q(release_date__gte=cutoff))
        .select_related("game", "product_set")
        # Codes raised from product names (releases.NAMES_SOURCE) come after the sources' own rows: one tidy can
        # raise dozens, and they must not push an announced set off the list.
        .annotate(from_names=Case(When(source=NAMES_SOURCE, then=Value(1)), default=Value(0), output_field=IntegerField()))
        .order_by("from_names", "-first_seen_at", "-pk")[:limit]
    )


def release_disagreements(now=None):
    """[{'game', 'name', 'set', 'rows', 'hand_date'}] where sources give one set dates more than a day apart.

    Each row is a source's date with its own Use this date button. A date the set had before any source
    was read (typed in admin or imported, with no source recorded) counts as one of the dates, as
    'hand_date' with a Keep this date button, so a lone source that contradicts it is shown too. A set
    whose date the owner chose is left alone: the owner's answer stands. So is a set showing the
    publisher's date that only community sources contradict: the rules keep the publisher's date, and it
    would win anyway. One query.
    """
    from .releases import SHOP_PREFIX, is_official, local_today, name_key, recent_cutoff

    cutoff = recent_cutoff(local_today(now or timezone.now()))
    rows = (
        Release.objects.filter(precision=Release.Precision.DAY, release_date__gte=cutoff, game__is_active=True)
        .exclude(status=Release.Status.DISMISSED).exclude(source__startswith=SHOP_PREFIX)
        .select_related("game", "product_set__game").order_by("game__name", "release_date", "source")
    )
    groups = {}
    for row in rows:
        key = (row.game_id, ("set", row.product_set_id) if row.product_set_id else ("name", name_key(row.name)))
        groups.setdefault(key, []).append(row)
    found = []
    for members in groups.values():
        product_set = next((r.product_set for r in members if r.product_set_id), None)
        if product_set is not None and product_set.release_date_source == "owner":
            continue
        if product_set is not None and product_set.release_date and is_official(product_set.release_date_source):
            shown = product_set.release_date
            if not any(r.official for r in members if abs((r.release_date - shown).days) > DATE_GAP_DAYS):
                continue
        hand_date = None
        if product_set is not None and product_set.release_date and not product_set.release_date_source:
            hand_date = product_set.release_date
        dates = [r.release_date for r in members] + ([hand_date] if hand_date else [])
        if (max(dates) - min(dates)).days <= DATE_GAP_DAYS:
            continue
        found.append({"game": members[0].game, "name": product_set.name if product_set else members[0].name,
                      "set": product_set, "rows": members, "hand_date": hand_date})
    return found[:RELEASE_ROWS]


def name_sources(rows):
    """Give each Release row a source_label the owner can read: the source's own name ("TCGdex"), or "a
    Total Cards product title" for a shop's title. One query for the shops, however many rows."""
    from .releases import BY_NAME, NAMES_SOURCE, OWNER_SCHEDULE, SHOP_PREFIX

    rows = list(rows)
    slugs = {row.source[len(SHOP_PREFIX):] for row in rows if row.source.startswith(SHOP_PREFIX)}
    shops = dict(Retailer.objects.filter(slug__in=slugs).values_list("slug", "name")) if slugs else {}
    for row in rows:
        if row.source in BY_NAME:
            row.source_label = BY_NAME[row.source].label
        elif row.source == OWNER_SCHEDULE:
            row.source_label = "your release schedule"
        elif row.source == NAMES_SOURCE:
            row.source_label = "product names on the site"
        elif row.source.startswith(SHOP_PREFIX):
            slug = row.source[len(SHOP_PREFIX):]
            row.source_label = f"a {shops.get(slug, slug)} product title"
        else:
            row.source_label = row.source
    return rows


def stale_release_sources(now=None):
    """Release sources with no good read in STALE_SOURCE_DAYS days, counted from when first tried."""
    from .releases import BY_NAME, STALE_SOURCE_DAYS

    cutoff = (now or timezone.now()) - timedelta(days=STALE_SOURCE_DAYS)
    from .releases import ACTIVE

    states = ReleaseSourceState.objects.filter(name__in=[source.name for source in ACTIVE]).filter(
        Q(last_ok_at__lt=cutoff) | Q(last_ok_at__isnull=True, created_at__lt=cutoff)
    ).order_by("name")
    return [{"state": state, "source": BY_NAME[state.name]} for state in states]


def undoable():
    """The answers Sorted for you lists with Undo: the autopilot's, Claude's and the hourly merge's, and the
    owner's own merges (Merge these) and moves to another language (Another language), which can be undone like
    any other."""
    return CheckAnswer.objects.filter(Q(by_owner=False) | Q(kind__in=(CheckAnswer.Kind.MERGE, CheckAnswer.Kind.MOVE)))


def hourly_merge(answer):
    """Whether an answer is the hourly merge's: a merge nobody asked Claude about and the owner did not make."""
    return answer.kind == CheckAnswer.Kind.MERGE and not answer.by_owner and answer.ask_id is None


def listed_answers(answers):
    """The answers the page lists: the newest ANSWER_ROWS of everyone else's, then the hourly merge's."""
    others = [answer for answer in answers if not hourly_merge(answer)]
    hourly = [answer for answer in answers if hourly_merge(answer)]
    return others[:ANSWER_ROWS] + hourly[:HOURLY_MERGE_ROWS]


def recent_answers(now=None):
    """What the autopilot, Claude and the hourly merge answered, and what the owner merged, in the last
    ANSWERS_DAYS days, newest first, in one query."""
    since = (now or timezone.now()) - timedelta(days=ANSWERS_DAYS)
    return list(
        undoable().filter(created_at__gte=since)
        .select_related("listing", "shop_product", "product", "release", "ask")
        .order_by("-created_at", "-pk")
    )


# The dashboard (web/dashboard.py) shows how many rows wait in each section. Every section is counted at once,
# except Possible duplicates: duplicates() reads the whole catalogue (2.3 s on a copy of the live database), so
# its counts are kept in the shared cache whenever something counts them anyway (Things to check, the hourly
# tidy_all) and read from there, with the time they were counted.
DUPLICATE_COUNTS_KEY = "checks:duplicate-counts:v1"
DUPLICATE_COUNTS_SECONDS = 24 * 3600


def note_duplicate_counts(groups, now=None):
    """Keep how many possible duplicate pairs ``groups`` (from duplicates()) holds at each certainty, and when,
    in the shared cache. Returns {"levels": [(level, label, pairs)], "pairs": total, "counted_at": time}."""
    from django.core.cache import cache

    from .management.commands.merge_duplicates import CERTAINTY_LABELS

    found = {}
    for _keep, others in groups:
        for other in others:
            found[other.certainty] = found.get(other.certainty, 0) + 1
    counts = {
        "levels": [(level, label, found.get(level, 0)) for level, label in CERTAINTY_LABELS.items()],
        "pairs": sum(found.values()),
        "counted_at": now or timezone.now(),
    }
    cache.set(DUPLICATE_COUNTS_KEY, counts, DUPLICATE_COUNTS_SECONDS)
    return counts


def duplicate_counts(now=None):
    """The counts note_duplicate_counts last kept, however old, and when: nothing is ever found again here, since the
    dashboard and the reader wait for this (find_if_due does it apart). None at all, ``counted_at`` None, until the
    first are kept."""
    from django.core.cache import cache

    return cache.get(DUPLICATE_COUNTS_KEY) or {"levels": [], "pairs": 0, "counted_at": None}


def waiting_counts(now=None):
    """How many rows wait in each Things to check section, counted as the page counts them, one query each.
    Possible duplicates are counted by duplicate_counts. ``excluded`` prices wait for nobody: the site set them
    aside itself, and the page lists them for a look."""
    now = now or timezone.now()
    sanity = sanity_counts()
    return {
        "doubtful": doubtful_count(),
        "wrong": len(wrong_matches()),
        "found": found_waiting().count(),
        "releases": len(release_candidates(now, limit=None)),
        "disagreements": len(release_disagreements(now)),
        "stale_sources": len(stale_release_sources(now)),
        "unknown_delivery": len(unknown_delivery_shops()),
        "excluded": sanity["excluded"],
    }


# Compare ------------------------------------------------------------------------------------------------------
# The owner, 15 Dec 2026, of the possible duplicates on Things to check: "can I click a compare button and it shows
# both images from each site the description and the price so I can see if it's the same or not ... I want to be able
# to rapidly sort these, so maybe an expand all button is needed too, think about speed".
COMPARE_MOST = 12      # pairs compared in one request
COMPARE_SHOPS = 4      # shops shown under each product, the cheapest first
COMPARE_WORDS = 260    # characters of a shop's description shown
FAR_APART = 1.5        # the dearer of two cheapest prices is this many times the cheaper: said as a difference


def compare(pairs):
    """What the Compare panel shows for each (keep id, other id) in ``pairs``: [{"key": "keep:other", "sides": [the
    kept product, the other], "differs": [plain statements], "same": [what matches]}], in the order asked, leaving
    out a pair with a product that is gone. Each side: the product, its picture, its facts, its cheapest price, how
    many shops sell it and, for up to COMPARE_SHOPS of them, the shop's own name for it, its price and the start of
    its description. Two queries however many pairs."""
    from .models import Listing, Product

    pairs = list(pairs)[:COMPARE_MOST]
    ids = {pk for pair in pairs for pk in pair}
    products = {product.pk: product for product in
                Product.objects.filter(pk__in=ids).select_related("game", "product_set")}
    listings = {}
    for listing in (Listing.objects.filter(product_id__in=ids, is_active=True, retailer__is_active=True)
                    .defer(None).select_related("retailer").order_by("price", "pk")):
        listings.setdefault(listing.product_id, []).append(listing)
    found = []
    for keep_pk, other_pk in pairs:
        keep, other = products.get(keep_pk), products.get(other_pk)
        if keep is None or other is None:
            continue
        sides = [compare_side(keep, listings.get(keep.pk, [])), compare_side(other, listings.get(other.pk, []))]
        differs, same = compare_differs(*sides)
        found.append({"key": f"{keep_pk}:{other_pk}", "keep": keep, "other": other, "sides": sides,
                      "differs": differs, "same": same})
    return found


def compare_side(product, listings):
    """One product of a compared pair (compare)."""
    shops = []
    for listing in listings[:COMPARE_SHOPS]:
        words = " ".join((listing.description or "").split())
        shops.append({
            "shop": listing.retailer.name, "title": listing.title, "price": listing.price, "url": listing.url,
            "stock": listing.get_availability_display(),
            "words": words[:COMPARE_WORDS] + ("..." if len(words) > COMPARE_WORDS else ""),
        })
    facts = [("Set", product.product_set.name if product.product_set_id else "No set"),
             ("Type", product.get_product_type_display()),
             ("Language", product.language_name or "English"),
             ("Barcode", product.ean or "None")]
    if product.release_date:
        facts.append(("Out", product.release_date.strftime("%-d %b %Y")))
    return {"product": product, "image": product.image_src, "facts": facts,
            "price": listings[0].price if listings else None, "sellers": len(listings), "shops": shops,
            # The cheapest shop is shown at once; ``rest`` are a tap away and ``more`` are not listed.
            "rest": max(0, len(shops) - 1), "more": max(0, len(listings) - COMPARE_SHOPS)}


def compare_differs(one, two):
    """(what differs between two sides, in sentences; what is the same, in words), for a glance before the detail."""
    a, b = one["product"], two["product"]
    differs, same = [], []

    def weigh(name, first, second, known=True):
        if not known:
            return
        if first == second:
            same.append(name)
        else:
            differs.append(f"Different {name}: {first} and {second}.")

    weigh("set", a.product_set.name if a.product_set_id else "no set", b.product_set.name if b.product_set_id else "no set")
    weigh("type", a.get_product_type_display(), b.get_product_type_display())
    weigh("language", a.language_name or "English", b.language_name or "English")
    weigh("barcode", a.ean, b.ean, known=bool(a.ean and b.ean))
    low, high = sorted([one["price"], two["price"]], key=lambda price: (price is None, price))
    if low is not None and high is not None and low > 0:
        if high >= low * Decimal(str(FAR_APART)):
            differs.append(f"Prices far apart: \u00a3{low} and \u00a3{high}.")
        else:
            same.append("price range")
    return differs, same
