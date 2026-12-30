"""
Catalogue quality: one Admin page that counts what is wrong with the catalogue, with a Log to copy.

The audit of 17 Nov 2026 found duplicate pages, pages that were no product, shop wording in names and products with
no set by reading the live site from outside, because nothing inside showed them in one place. The owner approved
this page ("Yes"): what a search engine is offered, how many products are a real comparison, the possible
duplicates and why each still waits, names that need tidying, products filed under no set or with no picture, the
pages that may be no product, and the old addresses. Each count comes with a few examples, and the whole page is
also plain text in a box to copy and paste.

It only reads: nothing here changes a product, a price or an address. Working it out reads every product on the site
and pairs the possible duplicates, as Things to check does: seconds of processor time on a fast machine at the live
site's size, many more on the server beside the reader. So the hourly tidy works it out every three hours (tidy_all,
"catalogue quality") and keeps it in the shared cache (keep), and the page opens from that copy (kept), saying when it was
worked out, with Work it out again now (?fresh=1) for figures as they are this minute. The owner, 9 Dec 2026:
"Product accuracy takes ages to load". With no copy (an update empties the cache) or one over KEPT_OLD, the page
works it out while it waits and keeps it. Staff only, never for editors, never indexed. A dozen queries to work out,
whatever the number of products.
"""

from collections import Counter
from datetime import timedelta
from decimal import Decimal

from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.core.cache import cache
from django.db.models import Count, Exists, OuterRef, Q
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from catalogue import checks, languages, not_products
from catalogue.classify import tidy_name
from catalogue.management.commands.merge_duplicates import (
    CERTAIN, CERTAINTY_LABELS, LIKELY, certainty, duplicate_pairs, sets_remembered, shown_products, undone_merges,
    why_not_merge,
)
from catalogue.matching import MOJIBAKE, own_name_off, set_codes
from catalogue.models import CheckAnswer, ClaudeAsk, Game, Listing, Product, ProductAlias, ProductSet, RemovedProduct
from catalogue.pricing import MARKETPLACES

from guides.access import not_for_editors

from . import sitemaps

EXAMPLES = 5               # examples shown beside a count
EXAMPLES_PER_REASON = 6    # possible duplicate pairs shown for each reason they wait
SHOP_PAIRS_LISTED = 40     # same-name pairs a shop lists both of, shown with that shop's two listings
KINDS_LISTED = 8           # pairs of product kinds shown for the pairs filed under different kinds
CHUNK = 400                # ids in one query, well inside SQLite's limit
CLOSE_PRICE = Decimal("0.10")   # two prices within a tenth of the dearer one are about the same price
LONG_NAME = 80             # characters past which a name is called long
RECENT_DAYS = 30
# The page's figures as the hourly tidy last worked them out, in the shared cache. A copy older than KEPT_OLD means
# that job has not run: warm_pages (cron) then works them out (keep_if_due). The page never does, but in a small
# catalogue: on the live server it took longer than the website waits, so the page never opened (26 Dec 2026).
KEPT_KEY = "quality:page:v1"
KEPT_OLD = timedelta(hours=4)
# The hourly tidy leaves a copy younger than this as it is, so it works them out every three hours. Every hour took 69
# seconds of processor time each, and the tidy was stopped at its time limit (Server health, 30 Dec 2026).
TIDY_AGAIN = timedelta(hours=2, minutes=30)
KEPT_SECONDS = 7 * 24 * 3600
ASKED_KEY = "quality:asked"        # Work it out again now was tapped
WORKING_KEY = "quality:working"    # and one try at it every WORKING_AGAIN seconds at most
WORKING_AGAIN = 30 * 60

GAME_WORDING = ("tcg", "trading card game")


def examples(rows, most=EXAMPLES):
    """The first ``most`` names of ``rows`` (products), for showing beside a count."""
    return [product.name for product in rows[:most]]


def comparison():
    """How many products are a real comparison. Two queries."""
    stats = Product.objects.for_lists().aggregate(
        total=Count("id"), in_stock=Count("id", filter=Q(in_stock_count__gte=1)),
        compared=Count("id", filter=Q(in_stock_count__gte=2)))
    buyable = Listing.objects.buyable().filter(product=OuterRef("pk"))
    priced = Product.objects.active().filter(Exists(buyable)).count()
    return [
        ("Products on the site", stats["total"]),
        ("In stock at two shops or more (a real comparison)", stats["compared"]),
        ("In stock at exactly one shop", stats["in_stock"] - stats["compared"]),
        ("With a price to quote now (in stock or on pre-order)", priced),
        ("With no price to quote now", stats["total"] - priced),
    ]


def offered(total):
    """What the sitemap offers search engines, counted as the sitemap counts it. Four queries."""
    from guides.models import Guide

    products = sitemaps.indexable_products().count()
    return [
        ("Product pages the sitemap offers", products),
        (f"Product pages on the site but left out (no shop has priced them for {sitemaps.RECENT_DAYS} days)", total - products),
        ("Set pages", ProductSet.objects.filter(game__is_active=True).count()),
        ("Game pages", Game.objects.filter(is_active=True).count()),
        ("Guides published", Guide.objects.filter(is_published=True).count()),
    ]


SHOP_REASONS = ("a shop sells both", "a shop's price would leave the site")
# How alike the two names of a pair a shop stands in the way of are, as the reason says it.
ALIKE = {CERTAIN: "the names are the same product", LIKELY: "the names are nearly the same"}
SET_ONLY = "the names only share a set or code"


def kept_apart_by():
    """{frozenset of two product pks: whether the owner said so} for the pairs someone said are not the same and
    whose answer stands. Claude's answers are kept apart too, and the page says whose each is. One query."""
    rows = CheckAnswer.objects.filter(kind=CheckAnswer.Kind.APART, undone_at__isnull=True, product__isnull=False,
                                      other__isnull=False).values_list("product_id", "other_id", "by_owner")
    said = {}
    for product_id, other_id, by_owner in rows:
        pair = frozenset((product_id, other_id))
        said[pair] = said.get(pair, False) or by_owner
    return said


def why_it_waits(keep, other, apart, undone, shops):
    """(why a possible duplicate pair has not merged by itself, in the owner's words; whether the rules call the
    two names one product while a shop stands in the way)."""
    pair = frozenset((keep.pk, other.pk))
    if pair in undone:
        return "Its merge was undone", False
    if pair in apart:
        return ("You said they are not the same" if apart[pair] else "Claude said they are not the same"), False
    different = why_not_merge(keep, other)
    if different:
        return f"The names differ: {different}", False
    if languages.product_language(keep) != languages.product_language(other):
        return "Their languages may differ", False
    if keep.product_type != other.product_type:
        return "They are filed under different kinds of product", False
    blocked = checks.shops_in_the_way(shops.get(keep.pk, {}), shops.get(other.pk, {}))
    if blocked:
        level = certainty(keep, other)
        return f"{blocked[0].upper()}{blocked[1:]}, and {ALIKE.get(level, SET_ONLY)}", level in ALIKE
    return CERTAINTY_LABELS[certainty(keep, other)], False


def money(value):
    return f"£{value:,.2f}"


def said_of(listing, now):
    """One shop listing as the log gives it: its price, its stock and how long ago it was checked."""
    days = (now - listing["last_checked"]).days
    checked = "today" if days < 1 else f"{days} day{'s' if days != 1 else ''} ago"
    return f"{money(listing['price'])} {Listing.Availability(listing['availability']).label.lower()}, checked {checked}"


def shop_evidence(pairs, now):
    """For the pairs the rules call one product but a shop lists both of: what that shop's two listings say, so
    the owner can see whether it is one item listed twice or two items. {"kinds": [(label, pairs)], "listed":
    [{"keep", "other", "shop", "first", "second"}]}. One query for each CHUNK products."""
    ids = sorted({product.pk for pair in pairs for product in pair})
    listings = {}
    for start in range(0, len(ids), CHUNK):
        rows = (Listing.objects.filter(product_id__in=ids[start:start + CHUNK], is_active=True)
                .exclude(retailer__source_type__in=MARKETPLACES)
                .values("product_id", "retailer_id", "retailer__name", "price", "availability", "last_checked"))
        for row in rows:
            listings.setdefault(row["product_id"], {})[row["retailer_id"]] = row
    kinds, listed = Counter(), []
    for keep, other in pairs:
        ours, theirs = listings.get(keep.pk, {}), listings.get(other.pk, {})
        for shop in sorted(set(ours) & set(theirs)):
            first, second = ours[shop], theirs[shop]
            on_sale = [row["availability"] in Listing.BUYABLE for row in (first, second)]
            low, high = sorted((first["price"], second["price"]))
            close = high - low <= high * CLOSE_PRICE
            if all(on_sale):
                kind = "Both on sale at about the same price" if close else "Both on sale at different prices"
            elif any(on_sale):
                kind = "One on sale, the other sold out"
            else:
                kind = "Both sold out"
            kinds[kind] += 1
            if len(listed) < SHOP_PAIRS_LISTED:
                listed.append({"keep": keep, "other": other, "shop": first["retailer__name"], "kind": kind,
                               "first": said_of(first, now), "second": said_of(second, now)})
            break   # one shop is enough to say why the pair waits
    return {"kinds": kinds.most_common(), "listed": listed}


def duplicates(products, now):
    """The possible duplicate pairs among ``products`` and why each waits, with a few examples of each reason, what
    the shops say of the pairs the rules call one product, and the merges of the last RECENT_DAYS days. A handful
    of queries."""
    apart, undone, shops = kept_apart_by(), undone_merges(), checks.shop_listings()
    reasons, by_reason, kinds, same_name = Counter(), {}, Counter(), []
    with sets_remembered():
        pairs = duplicate_pairs(products)
        waits = [why_it_waits(keep, other, apart, undone, shops) for keep, other in pairs]
    for (keep, other), (why, held_by_shop) in zip(pairs, waits):
        reasons[why] += 1
        some = by_reason.setdefault(why, [])
        if len(some) < EXAMPLES_PER_REASON:
            some.append({"keep": keep, "other": other})
        if held_by_shop:
            same_name.append((keep, other))
        if keep.product_type != other.product_type and why.startswith("They are filed"):
            kinds[" and ".join(sorted((keep.type_name, other.type_name)))] += 1
    merges = CheckAnswer.objects.filter(kind=CheckAnswer.Kind.MERGE, created_at__gte=now - timedelta(days=RECENT_DAYS))
    made = merges.aggregate(
        hourly=Count("pk", filter=Q(by_owner=False, ask__isnull=True)), claude=Count("pk", filter=Q(ask__isnull=False)),
        owner=Count("pk", filter=Q(by_owner=True, ask__isnull=True)), undone=Count("pk", filter=Q(undone_at__isnull=False)))
    # A pair you or Claude kept apart is settled: it waits on nobody. Counted apart, so Pairs waiting only goes down as
    # pairs are settled (the owner, 14 Dec 2026: "why dont we get this number down?").
    kept = sum(count for why, count in reasons.items() if why.endswith("said they are not the same"))
    return {
        "pairs": len(pairs) - kept,
        "kept_apart": kept,
        "reasons": [{"why": why, "count": count, "some": by_reason[why]} for why, count in reasons.most_common()],
        "kinds": kinds.most_common(KINDS_LISTED),
        "same_name": len(same_name),
        "shops": shop_evidence(same_name, now),
        "merges": [(f"Merged by the hourly tidy in the last {RECENT_DAYS} days", made["hourly"]),
                   ("Merged by Claude", made["claude"]), ("Merged by you", made["owner"]),
                   ("Of those, undone", made["undone"])],
    }


def names(products):
    """Names that need tidying, each a (label, count, examples). One query (the shops listing each product)."""
    shops = {}
    for product_id, shop in (Listing.objects.exclude(retailer__source_type__in=MARKETPLACES)
                             .filter(product__is_active=True).values_list("product_id", "retailer__name").order_by()):
        shops.setdefault(product_id, set()).add(shop)
    waiting, shop_named, game_worded, english, long_names, no_kind, damaged = [], [], [], [], [], [], []
    for product in products:
        name = product.name
        lowered = name.lower()
        if tidy_name(name) != name:
            waiting.append(product)
        if any(own_name_off(name, shop) != name for shop in shops.get(product.pk, ())):
            shop_named.append(product)
        if any(f" {wording} " in f" {lowered} " for wording in GAME_WORDING):
            game_worded.append(product)
        if " english " in f" {lowered} ":
            english.append(product)
        if len(name) > LONG_NAME:
            long_names.append(product)
        if not not_products.KIND_WORDS.search(name):
            no_kind.append(product)
        if MOJIBAKE.search(name):
            damaged.append(product)
    return [
        ("Names the hourly tidy will rewrite at its next run", waiting),
        ("Names carrying the name of a shop that lists them", shop_named),
        ('Names with "TCG" or "Trading Card Game" in them', game_worded),
        ('Names with the word "English"', english),
        (f"Names over {LONG_NAME} characters", long_names),
        ("Names with no word for a kind of product", no_kind),
        ("Names with damaged text from a shop's feed", damaged),
    ]


def filing(products):
    """Products with no set or no picture, each a (label, count, examples), the products by language, and why the
    hourly filing leaves each one whose name has a set code (unfiled)."""
    no_set = [product for product in products if not product.product_set_id]
    could_file = [product for product in no_set if len(set_codes(product.name, product.game.slug)) == 1]
    no_picture = [product for product in products if not product.image and not product.image_url]
    by_language = Counter(languages.name(product.language) for product in products)
    return {
        "rows": [("Filed under no set", no_set),
                 ("Of those, with one set code in the name", could_file),
                 ("With no picture", no_picture)],
        "languages": by_language.most_common(),
        "unfiled": unfiled(could_file),
    }


# Why the hourly filing (catalogue/releases.py choose_set_why) leaves a product, in the owner's words.
UNFILED_WORDS = {
    "codes of two sets": "Two sets on the site share its code",
    "names no set the site has": "Its code and name match no set on the site",
    "a run of sets": "It names a run of sets",
    "two sets fit": "Two sets fit its name",
    "the name is in more than one set": "Its name is in more than one set",
    "a product the publisher lists apart from its sets": "A product the publisher lists apart from its sets",
}


def unfiled(products, now=None):
    """Why the hourly filing (catalogue/releases.py attach_sets, a step of tidy_all) leaves each of ``products``
    under no set, though its name carries a set code: [(why, count, examples)], commonest first. The owner chose,
    8 Dec 2026, to file the 1,134 his Catalogue quality log counted; the filing already files every one whose code is
    a set of its own language on the site, so what is left says which sets the site lacks. A few queries a game."""
    from catalogue import releases

    now = now or timezone.now()
    today = releases.local_today(now)
    by_game = {}
    for product in products:
        by_game.setdefault(product.game, []).append(product)
    found = {}
    for game, rows in by_game.items():
        rules, listed = releases.filing_rules(game, today)
        for product in rows:
            chosen, why = releases.choose_set_why(product.name, rules, game.slug) if rules else (None, "no sets")
            if isinstance(chosen, tuple):
                why = "A set a release source lists lately: filed once it is past the release rules"
            elif chosen is not None:
                why = "Filed at the next hourly tidy"
            elif why.startswith("no set in "):
                why = f"No {why.removeprefix('no set in ')} set on the site with its code or name"
            else:
                why = UNFILED_WORDS.get(why, why[:1].upper() + why[1:])
            found.setdefault(why, []).append(product)
    return [(why, len(rows), examples(rows)) for why, rows in sorted(found.items(), key=lambda item: -len(item[1]))]


def not_a_product(now):
    """Pages that may be no product: who they wait for, and what has been taken down. A few queries."""
    waiting = not_products.progress()
    since = now - timedelta(days=RECENT_DAYS)
    by_claude = CheckAnswer.objects.filter(kind=CheckAnswer.Kind.NOT_SEALED, ask__kind=ClaudeAsk.Kind.NOT_PRODUCT,
                                           created_at__gte=since, undone_at__isnull=True).count()
    return [
        ("May not be products, waiting for you", waiting["needs_you"]),
        ("May not be products, waiting for Claude", waiting["waiting"]),
        (f"Taken off the site by Claude in the last {RECENT_DAYS} days", by_claude),
        (f"Pages the hourly tidy removed in the last {RECENT_DAYS} days", RemovedProduct.objects.filter(removed_at__gte=since).count()),
    ]


def addresses():
    """Old addresses and pages switched off. Three queries."""
    return [
        ("Old addresses that redirect to a live page", ProductAlias.objects.filter(product__is_active=True).count()),
        ("Removed addresses that say the page has gone", RemovedProduct.objects.count()),
        ("Pages switched off (they say the page has gone, or wait for a first check)", Product.objects.filter(is_active=False).count()),
    ]


def gather(now=None):
    """Everything the page and its log show."""
    now = now or timezone.now()
    products = list(shown_products())
    total = len(products)
    name_rows = names(products)
    filed = filing(products)
    return {
        "at": now,
        "comparison": comparison(),
        "offered": offered(total),
        "duplicates": duplicates(products, now),
        "names": [(label, len(rows), examples(rows)) for label, rows in name_rows],
        "filing": [(label, len(rows), examples(rows)) for label, rows in filed["rows"]],
        "unfiled": filed["unfiled"],
        "languages": filed["languages"],
        "not_products": not_a_product(now),
        "addresses": addresses(),
    }


def keep(now=None):
    """Work the page's figures out now (gather) and keep them in the shared cache for the page to open from. Returns
    them. The hourly tidy calls it every three hours (keep_for_tidy), and a small catalogue's page with no usable
    copy."""
    data = gather(now)
    cache.set(KEPT_KEY, data, KEPT_SECONDS)
    return data


def keep_for_tidy(now=None):
    """keep(), from the hourly tidy: only when the copy is TIDY_AGAIN old, missing or asked for. Returns the new
    figures, or None when the copy was left as it is."""
    now = now or timezone.now()
    data = cache.get(KEPT_KEY)
    if data is not None and now - data["at"] < TIDY_AGAIN and not cache.get(ASKED_KEY):
        return None
    data = keep()
    cache.delete(ASKED_KEY)
    return data


def kept(now=None, fresh=False):
    """(the page's figures or None, whether they were worked out just now): the copy last kept, however old. ``fresh``
    asks for a new one, which keep_if_due makes within minutes; a small catalogue's are worked out here."""
    now = now or timezone.now()
    data = cache.get(KEPT_KEY)
    if (fresh or data is None or now - data["at"] > KEPT_OLD) and checks.small_catalogue():
        return keep(now), True
    if fresh:
        cache.set(ASKED_KEY, now, KEPT_SECONDS)
    return data, False


def keep_if_due(now=None):
    """Work the figures out when they were asked for, are missing or are older than KEPT_OLD, in a process of its own
    (warm_pages). Returns whether it did."""
    now = now or timezone.now()
    data = cache.get(KEPT_KEY)
    if data is not None and now - data["at"] <= KEPT_OLD and not cache.get(ASKED_KEY):
        return False
    if not cache.add(WORKING_KEY, now, WORKING_AGAIN):
        return False
    keep()
    cache.delete(ASKED_KEY)
    cache.delete(WORKING_KEY)
    return True


def log_text(data, accuracy=None):
    """The whole page as plain text, for the owner to copy and paste. No key, token or address of a person is in
    it: product names and counts only. ``accuracy`` is accuracy_view()'s section, first on the page and in the log
    (the owner pasted the log on 8 Dec 2026 without it, having asked where the score was)."""
    out = [f"RipRaptor catalogue quality, {timezone.localtime(data['at']):%a %d %b %Y %H:%M} UK time"]
    if accuracy:
        day, change = accuracy["day"], accuracy["change"]
        moved = ("" if change is None else ", no change since yesterday" if not change
                 else f", {'up' if change > 0 else 'down'} {abs(change):.1f} points since yesterday")
        out.extend(["", "PRODUCT ACCURACY",
                    f"Score: {day.score:.1f}% ({day.accurate} of {day.shown} products with a price now have nothing "
                    f"wrong found){moved}",
                    "What scores it down (a product with several counts once in the score):"])
        out.extend(f"    {reason['label']}: {reason['count']}" for reason in accuracy["reasons"])
        out.append(f"Completeness: {day.completeness:.1f}% ({day.complete} of {day.shown} have a barcode and a set). "
                   "Not in the score:")
        out.extend(f"    {gap['label']}: {gap['count']}" for gap in accuracy["gaps"])

    def section(title, rows):
        out.extend(["", title.upper()])
        out.extend(f"{label}: {count}" for label, count in rows)

    def listed(title, rows):
        out.extend(["", title.upper()])
        for label, count, some in rows:
            out.append(f"{label}: {count}")
            out.extend(f"    {name}" for name in some)

    section("A real comparison", data["comparison"])
    section("What search engines are offered", data["offered"])
    duplicate = data["duplicates"]
    section("Possible duplicates", [("Pairs waiting", duplicate["pairs"]),
                                    ("Kept apart by you or Claude", duplicate.get("kept_apart", 0)),
                                    *duplicate["merges"]])
    out.append("Why each pair waits, with a few of each:")
    for reason in duplicate["reasons"]:
        out.append(f"    {reason['count']} x {reason['why']}")
        out.extend(f"        {pair['keep'].name}  |  {pair['other'].name}" for pair in reason["some"])
    if duplicate["kinds"]:
        out.append("Filed under different kinds, the commonest:")
        out.extend(f"    {count} x {kinds}" for kinds, count in duplicate["kinds"])
    out.extend(["", "SAME PRODUCT BY THE RULES, BUT A SHOP LISTS BOTH",
                f"Pairs: {duplicate['same_name']}"])
    out.extend(f"{kind}: {count}" for kind, count in duplicate["shops"]["kinds"])
    if duplicate["shops"]["listed"]:
        out.append(f"The first {len(duplicate['shops']['listed'])}, with what that shop says of each page:")
        for pair in duplicate["shops"]["listed"]:
            out.append(f"    {pair['keep'].name}  |  {pair['other'].name}")
            out.append(f"        {pair['shop']}: {pair['first']}  |  {pair['second']}  ({pair['kind']})")
    listed("Names", data["names"])
    listed("Filing", data["filing"])
    if data.get("unfiled"):
        out.append("Why the hourly filing leaves those with a set code:")
        for why, count, some in data["unfiled"]:
            out.append(f"    {count} x {why}")
            out.extend(f"        {name}" for name in some)
    out.append("By language: " + ", ".join(f"{language} {count}" for language, count in data["languages"]))
    section("Not products", data["not_products"])
    section("Addresses", data["addresses"])
    return "\n".join(out)


def accuracy_view():
    """The product accuracy section (catalogue/accuracy.py): the score, its change, its line over the last days and
    what scores it down, each with where to put it right. None before the hourly tidy has first measured it."""
    from django.urls import reverse

    from catalogue import accuracy

    found = accuracy.summary()
    if found is None:
        # Never measured (just after the update that brought it, before the hourly tidy): measured now, from the
        # duplicates the site keeps found (checks.kept_duplicates), so the page does not find them all again. The owner,
        # 8 Dec 2026, looking for it straight after updating: "Can't find". Measured once, the latest is shown, with
        # when (the owner, 9 Dec 2026: "Product accuracy takes ages to load").
        groups, _found_at = checks.kept_duplicates(wait=True)
        if groups is None:
            return None   # the duplicates are still being found: measured once they are
        accuracy.record(groups)
        found = accuracy.summary()
        if found is None:
            return None   # no products shown on the site
    day = found["day"]

    def rows(reasons):
        shown = [{"label": label, "count": day.counts.get(key, 0), "url": reverse(page) + anchor,
                  "share": day.counts.get(key, 0) * 100 / day.shown if day.shown else 0}
                 for key, label, page, anchor in reasons]
        return sorted(shown, key=lambda row: -row["count"])

    return {**found, "reasons": rows(accuracy.REASONS), "gaps": rows(accuracy.GAPS), "line": accuracy.line(found["days"])}


@staff_member_required
@not_for_editors
@require_GET
def quality_page(request):
    data, worked_now = kept(fresh=request.GET.get("fresh") == "1")
    accuracy = accuracy_view()
    response = render(request, "admin/catalogue_quality.html", {
        **admin.site.each_context(request), "title": "Catalogue quality", "data": data,
        "log": log_text(data, accuracy) if data else "", "working": cache.get(ASKED_KEY) is not None,
        "accuracy": accuracy, "worked_now": worked_now,
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
