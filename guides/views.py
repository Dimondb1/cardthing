"""
The Guides pages: the Guides page (/guides/), each guide (/guides/<address>/), its printable checklist and the
Fair Price Checker (/guides/fair-price/). All of them work with JavaScript off.

Nothing here is public until a guide is published in Admin: before that every page is a 404 for visitors,
and staff see each page as it will look, with a note saying what still stops a draft being published.
"""

import hashlib
from collections import defaultdict

from django.conf import settings
from django.core.cache import cache
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_safe

from catalogue import insights
from catalogue.models import Game, Listing, Product, ProductAlias
from catalogue.offers import buyable_prefetch
from catalogue.pricing import MARKETPLACES, shops_compared
from catalogue.search import apply_search
from catalogue.types import type_label
from content import service as copy
from inbox import service as inbox

from . import checker, christmas, figures, state, text
from . import compare as compare_data
from .models import Guide, Section, Vote

CHOICES = 8          # products offered to choose from on the checker
VOTE_HOURS = 24      # one Yes or No per connection per guide in this time


def words(request, key, **values):
    return copy.get(key, store=copy.for_request(request), **values)


def is_staff(request):
    return getattr(request, "user", None) is not None and request.user.is_staff


def open_or_404(request):
    """The Guides pages are open once a guide is published, and to staff before that. One query, which also
    keeps the cached nav link right (guides.state)."""
    if not state.remember()["live"] and not is_staff(request):
        raise Http404("No guides yet.")


def guide_or_404(request, slug):
    guide = Guide.objects.filter(slug=slug).first()
    if guide is None or (not guide.is_published and not is_staff(request)):
        raise Http404("No guide at that address.")
    return guide


EXAMPLES_TRIED = 6   # the best placed products looked at for an example at a good price


def why_line(store, check, item_price=None):
    """Why a price card has its rating, as one line: "Good price: £2.40 under its usual price of £31.90." (fair_price
    .why), or "" for a rating with nothing to say it by. The owner, 30 Nov 2026, of a £39.98 bundle marked High price
    with no reason given: "Don't just bang a high price label on it ... annotate the price"."""
    from catalogue import fair_price
    from web.templatetags.ripraptor import gbp

    said = fair_price.why(check, item_price)
    if said is None:
        return ""
    return copy.get(f"guides.why.{said.basis}.{said.side}", store=store,
                    rating=copy.get(f"product.fair.verdict_{check.key}", store=store),
                    price=gbp(said.price), against=gbp(said.against), gap=gbp(said.gap), percent=said.percent)


def price_cards(product_ids, store=None):
    """{product id: product} with what a guide's price card shows: the cheapest delivered price now at a UK shop
    we track (guide_cheapest, in stock first), how many have it in stock (guide_in_stock), when the prices were
    checked (guide_checked), the Price check of that price with its figures (guide_fair, a fair_price.Verdict, worked
    out for the price the card shows), the rating the card may show (guide_check) and why it has it (guide_why).
    Seven queries at most, however many cards."""
    from catalogue import fair_price

    if not product_ids:
        return {}
    found, prices = {}, {}
    for product in (Product.objects.for_lists().filter(pk__in=list(product_ids))
                    .prefetch_related(buyable_prefetch())):
        uk = [listing for listing in product.offers if listing.retailer.source_type not in MARKETPLACES
              and listing.delivery_known and listing.sanity != Listing.Sanity.DOUBTFUL]
        in_stock = [listing for listing in uk if listing.availability == Listing.Availability.IN_STOCK]
        cheapest = min(in_stock or uk, key=lambda listing: listing.delivered_price, default=None)
        product.guide_cheapest = cheapest.delivered_price if cheapest else None
        product.guide_preorder = bool(cheapest) and not in_stock
        product.guide_in_stock = len({listing.retailer_id for listing in in_stock})
        product.guide_checked = max((listing.last_checked for listing in uk), default=None)
        product.guide_offer = cheapest
        if cheapest is not None:
            prices[product.pk] = (cheapest.delivered_price, cheapest.price)
        found[product.pk] = product
    checks = fair_price.verdicts(list(found.values()), prices)
    for product in found.values():
        check = product.guide_fair = product.guide_check = checks.get(product.pk)
        product.guide_why = why_line(store, check, prices[product.pk][1]) if check is not None else ""
    return found


def dear(product):
    """Whether a card's price is dearer than usual (Above average or High price, shown or not)."""
    from catalogue import fair_price

    return product.guide_fair is not None and product.guide_fair.band <= fair_price.ABOVE


def good_example(store, like=None, skip=(), game=""):
    """A product at a good price that is easy to explain, as a price card (price_cards), or None: one rated Good
    price or Lowest yet against its own usual price, in stock at the most UK shops (two at least), in one of its
    game's sets. ``like`` is a product whose game, type and language it must share (the one it stands in for);
    without it, any English boxed product, of ``game`` (a slug) when one is given. Not one of ``skip``. The stored rating finds the few to look at, and the
    card's own rating, worked out for the price it shows, decides. Eight queries at most.

    The owner, 30 Nov 2026: "pick one with a good price on it and explain the price ... Just try and pick another
    product that is easier to explain"."""
    from django.db.models import Count, Q

    from catalogue import fair_price

    wanted = Product.objects.active().filter(
        price_band__in=(fair_price.GOOD_PRICE, fair_price.LOWEST), price_basis__in=(fair_price.RECORD, fair_price.BOTH),
        product_set__isnull=False, game__is_active=True)
    if like is not None:
        wanted = wanted.filter(game=like.game_id, product_type=like.product_type, language=like.language)
    else:
        wanted = wanted.filter(language="", product_type__in=compare_data.KINDS)
        if game:
            wanted = wanted.filter(game__slug=game)
    in_stock = Q(listings__in=Listing.objects.buyable().filter(
        availability=Listing.Availability.IN_STOCK, delivery_known=True, sanity=Listing.Sanity.OK)
        .exclude(retailer__source_type__in=MARKETPLACES))
    ids = list(wanted.exclude(pk__in=list(skip)).order_by()
               .annotate(shops=Count("listings__retailer", filter=in_stock, distinct=True))
               .filter(shops__gte=fair_price.MIN_SHOPS).order_by("-shops", "pk").values_list("pk", flat=True)[:EXAMPLES_TRIED])
    cards = price_cards(ids, store)
    for pk in ids:
        product = cards.get(pk)
        check = product.guide_check if product is not None else None
        if check is None or product.guide_preorder or check.band < fair_price.GOOD_PRICE:
            continue
        said = fair_price.why(check, product.guide_offer.price)
        if said is not None and said.basis == fair_price.RECORD:
            return product
    return None


def worked_examples(section, store, shown, game=""):
    """Make the price cards of the section that explains the ratings its worked examples: a card dearer than usual
    gives its place to a product of the same kind at a good price (good_example) when there is one, so the rating
    explained is one a shopper is glad to see, and a section with no card gains one. Each then shows its figures
    (price_card.html, ``worked``). ``shown`` is every product on the page already. ``game`` is the game the guide is
    about: the Pokémon guide for parents had a Magic bundle as its example (a test of the site, 23 Dec 2026)."""
    cards = []
    for product in section.cards:
        swap = good_example(store, like=product, skip=shown) if dear(product) else None
        if swap is not None:
            shown.add(swap.pk)
        cards.append(swap or product)
    if not cards:
        example = good_example(store, skip=shown, game=game)
        if example is not None:
            cards.append(example)
    section.cards = cards
    section.worked = True


def rating_key(store):
    """The five Price check ratings, best first, each with what it means: [{"card_check", "means"}]. ``card_check``
    is the rating as a fair_price.Verdict, named as a product names its own, so the chip is drawn by the part every
    card uses (fair_card.html, which takes anything with a card_check). The shares in the meanings are the Price
    check's own (fair_price.GOOD and HIGH), so the key cannot disagree with the chips. No query."""
    from catalogue import fair_price

    shares = {"good": f"{float(fair_price.GOOD * 100):g}", "high": f"{float(fair_price.HIGH * 100):g}"}
    return [{"card_check": fair_price.Verdict(band, None),
             "means": copy.get(f"guides.ratings.{fair_price.KEYS[band]}", store=store, **shares)}
            for band in sorted(fair_price.KEYS, reverse=True)]


def box_card(request, section):
    """(title, [sentences], link) for a section's "What is in the box" card, from the product type's own explainer
    (the one product pages show), or None. ``link`` is (address, words) of the game's page of that kind
    (web/type_pages.py), Pokémon's when the card names no game as its title does, or None when the game has none of
    that kind: a Search Console review, 3 Dec 2026, asked for the buying guides to link those pages, in words that
    say what they are."""
    from content.registry import REGISTRY
    from web import type_pages
    from web.templatetags.ripraptor import info_keys

    if not section.box_type:
        return None
    game = section.box_game.slug if section.box_game_id else ""
    store = copy.for_request(request)
    lines = [copy.get(key, store=store) for key in info_keys("type", section.box_type, game) if key in REGISTRY]
    lines = [line for line in lines if line]
    if not lines:
        return None
    link = None
    shown = section.box_game if section.box_game_id else Game.objects.filter(slug="pokemon").first()
    if shown is not None and Product.objects.active().filter(game=shown, product_type=section.box_type).exists():
        url = type_pages.url_for(shown, section.box_type)
        link = (url, type_pages.heading(shown, section.box_type)) if url else None
    return type_label(game or "pokemon", section.box_type), lines, link


def shown_sections(request, guide):
    """The guide's sections as the page shows them, with their price cards. Four queries."""
    sections = list(guide.sections.select_related("box_game"))
    through = Section.products.through.objects.filter(section__guide=guide).values_list("section_id", "product_id")
    wanted = defaultdict(list)
    for section_id, product_id in through:
        wanted[section_id].append(product_id)
    store = copy.for_request(request)
    cards = price_cards({product_id for ids in wanted.values() for product_id in ids}, store)
    for section, anchor in zip(sections, text.anchors([section.question for section in sections])):
        section.anchor = anchor
        section.body_html = text.body_html(section.body)
        section.short_html = text.body_html(section.short_answer)
        section.green = text.lines(section.green_flags)
        section.red = text.lines(section.red_flags)
        section.cards = [cards[pk] for pk in wanted.get(section.pk, []) if pk in cards]
        section.cards.sort(key=lambda product: product.name)
        section.box = box_card(request, section)
        section.source_list, _ = text.sources_in(section.sources)
    figures.place(guide, sections, store)
    for section in sections:
        section.ratings, section.worked = None, False
        if section.figure_place == figures.LIST:
            section.body_lead, section.body_rest = text.body_parts(section.body)
    # What the ratings on the price cards mean, once: where the guide checks a price (its Fair Price Checker), else
    # under the first cards that carry one.
    keyed = (next((section for section in sections if section.show_checker), None)
             or next((section for section in sections if any(card.guide_check for card in section.cards)), None))
    if keyed is not None:
        keyed.ratings = rating_key(store)
        worked_examples(keyed, store, {product.pk for section in sections for product in section.cards},
                        state.game_of(guide.slug))
    return sections


def share_image(request, guide):
    """What the head says of the picture a shared link to ``guide`` shows: the one uploaded in Admin, else the
    guide's own from the site's files (figures.SHARE), else nothing, and the site's own is used."""
    if guide.share_image:
        return {"meta_image": request.build_absolute_uri(guide.share_image.url)}
    return figures.share(request, guide.slug, guide.title)


def guide_json(request, guide, page_url, checked=None):
    from web.views import breadcrumbs_json

    image = (share_image(request, guide).get("meta_image")
             or request.build_absolute_uri(static("img/share.png")))
    article = {
        "@context": "https://schema.org", "@type": "Article", "@id": page_url + "#article",
        "headline": guide.title[:110], "description": guide.one_line_answer, "url": page_url,
        "mainEntityOfPage": page_url, "inLanguage": "en-GB", "image": image,
        "author": organisation(request), "publisher": organisation(request),
    }
    if guide.published_at:
        article["datePublished"] = timezone.localtime(guide.published_at).date().isoformat()
    checked = checked or guide.last_reviewed
    if checked:
        article["dateModified"] = checked.isoformat()
    crumbs = breadcrumbs_json(request, [(words(request, "guides.title"), reverse("web:guides")),
                                        (guide.title, guide.get_absolute_url())])
    return [article, crumbs]


def staff_notes(request, guide, sections):
    """What staff are told on a guide's page: a draft and what still stops it, or a review that is due."""
    if not is_staff(request):
        return []
    from .admin import shop_hosts

    today = timezone.localdate()
    notes = []
    if not guide.is_published:
        found = text.problems(guide, sections, shop_hosts(), today)
        notes.append(words(request, "guides.staff.draft"))
        notes += found["style"] + found["publish"]
    if guide.next_review and guide.next_review < today:
        notes.append(words(request, "guides.staff.review_due", day=f"{guide.next_review:%-d %B %Y}"))
    lost = figures.unplaced(guide, sections)
    if lost:
        notes.append(words(request, "guides.staff.picture", addresses=", ".join(f"#{anchor}" for anchor in lost)))
    return notes


def organisation(request):
    return {"@type": "Organization", "name": settings.RIPRAPTOR_SITE_NAME, "url": request.build_absolute_uri("/"),
            "logo": {"@type": "ImageObject", "url": request.build_absolute_uri(static("img/logo.png"))}}


def linked(sentence, marker, product):
    """``sentence`` as safe HTML with ``marker`` (standing in for the product's name) made a link to its page."""
    from django.utils.html import escape, format_html
    from django.utils.safestring import mark_safe

    link = format_html('<a href="{}" data-compare="guide_example">{}</a>', product.get_absolute_url(), product.name)
    return mark_safe(escape(sentence).replace(escape(marker), link))


def compare_sections(request, found):
    """The comparing guide's sections as the page shows them: each question with its short answer and detail from
    Site wording, then what today's prices say (``numbers``, plain text) and one real example (``live``, safe HTML
    with the product linked), each only when the catalogue has it (guides/compare.py)."""
    from web.answers import stamp
    from web.hubs import tidy_stops
    from web.templatetags.ripraptor import gbp

    marker = "\x00product\x00"
    store = copy.for_request(request)

    def say(key, **values):
        return tidy_stops(copy.get(f"guides.compare.{key}", store=store, **values))

    def delivery_words(cost):
        return say("delivery.charge", charge=gbp(cost)) if cost else say("delivery.free")

    numbers, live = {}, {}
    delivery = found["delivery"]
    charges = []
    if delivery["free"]:
        # The total is the count every page quotes (pricing.shops_compared), never the examples' own count, which is
        # kept for an hour (compare_data.KEEP) and so could say another number than the home page (Ben's brief, 14 Dec
        # 2026: one live shop count everywhere).
        charges.append(say("delivered.free", free=delivery["free"], shops=max(shops_compared(), delivery["free"])))
    if delivery["low"] is not None:
        charges.append(say("delivered.one" if delivery["low"] == delivery["high"] else "delivered.range",
                           low=gbp(delivery["low"]), high=gbp(delivery["high"])))
    if charges:
        numbers["delivered"] = " ".join(charges)
    if found["delivered"]:
        example = found["delivered"]
        low, best = example["low"], example["best"]
        live["delivered"] = linked(say(
            "delivered.live", product=marker, low_shop=low["shop"], low_item=gbp(low["price"]),
            low_delivery=delivery_words(low["delivery"]), low_delivered=gbp(low["delivered"]), best_shop=best["shop"],
            best_item=gbp(best["price"]), best_delivery=delivery_words(best["delivery"]),
            best_delivered=gbp(best["delivered"]), saving=gbp(example["saving"])), marker, example["product"])
    elif found["plain"]:
        best = found["plain"]["best"]
        live["delivered"] = linked(say(
            "delivered.plain", product=marker, shop=best["shop"], item=gbp(best["price"]),
            delivery=delivery_words(best["delivery"]), delivered=gbp(best["delivered"])), marker, found["plain"]["product"])
    if delivery["lines"] and delivery["common"] is not None:
        numbers["threshold"] = say("threshold.numbers", lines=delivery["lines"], shops=delivery["shops"],
                                   common=gbp(delivery["common"]))
    if found["threshold"]:
        offer = found["threshold"]["offer"]
        live["threshold"] = linked(say(
            "threshold.live", product=marker, shop=offer["shop"], item=gbp(offer["price"]),
            gap=gbp(found["threshold"]["gap"]), line=gbp(offer["line"]), delivery=delivery_words(offer["delivery"]),
            delivered=gbp(offer["delivered"])), marker, found["threshold"]["product"])
    stock = found["stock"]
    if stock["listed"]:
        lines = [say("stock.numbers", in_stock=f"{stock['in_stock']:,}", listed=f"{stock['listed']:,}",
                     preorder=f"{stock['preorder']:,}")]
        if stock["lottery"]:
            lines.append(say(f"stock.lottery.{'one' if stock['lottery'] == 1 else 'other'}", count=f"{stock['lottery']:,}"))
        numbers["stock"] = " ".join(lines)
    if found["preorder"]:
        offer = found["preorder"]
        live["stock"] = linked(say(
            "stock.live", product=marker, date=f"{offer.product.product_set.release_date:%-d %B %Y}",
            price=gbp(offer.delivered_price), shop=offer.retailer.name), marker, offer.product)
    if found["packs"]:
        packs = found["packs"]
        box, pack = packs["box"], packs["pack"]
        live["packs"] = linked(say(
            "packs.live", product=marker, packs=packs["packs"], price=gbp(box.delivered_price),
            shop=box.retailer.name, each=gbp(packs["each"]), pack=pack.product.name, single=gbp(packs["single"]),
            pack_shop=pack.retailer.name), marker, box.product)
    if found["rrp"]:
        example = found["rrp"]
        best, rrp = example["best"], example["rrp"]
        percent = round(abs(best["delivered"] - rrp) / rrp * 100)
        difference = (say("rrp.same") if not percent
                      else say("rrp.under" if best["delivered"] < rrp else "rrp.over", percent=percent))
        sentence = say("rrp.live", product=marker, rrp=gbp(rrp), price=gbp(best["delivered"]), shop=best["shop"],
                       difference=difference)
        if example["low"] is not None and example["high"] is not None:
            sentence += " " + say("rrp.history", days=compare_data.HISTORY_DAYS, low=gbp(example["low"]),
                                  high=gbp(example["high"]))
        live["rrp"] = linked(sentence, marker, example["product"])
    if found["language"]:
        example = found["language"]
        english, japanese = example["english"], example["japanese"]
        name = example["game"].display_short
        numbers["language"] = say("language.numbers", count=f"{example['count']:,}", listed=f"{example['listed']:,}",
                                  game=name)
        live["language"] = linked(say(
            "language.live", game=name, product=marker, price=gbp(english.delivered_price),
            shop=english.retailer.name, japanese=japanese.product.name, japanese_price=gbp(japanese.delivered_price),
            japanese_shop=japanese.retailer.name), marker, english.product)
    markets = found["marketplaces"]
    numbers["marketplaces"] = say("marketplaces.numbers", feedback=markets["feedback"], ratings=markets["ratings"])
    if markets["ebay"] or markets["amazon"]:
        # Only what is there is counted: never "0 Amazon prices".
        which = "now" if markets["ebay"] and markets["amazon"] else "now_ebay" if markets["ebay"] else "now_amazon"
        numbers["marketplaces"] += " " + say(f"marketplaces.{which}", ebay=f"{markets['ebay']:,}",
                                             amazon=f"{markets['amazon']:,}")
    return {
        "sections": [{"anchor": name, "question": say(f"{name}.q"), "short": say(f"{name}.short"),
                      "body": say(f"{name}.body"), "numbers": numbers.get(name, ""), "live": live.get(name, ""),
                      "figure": figures.figure(name, store, eager=not n) if name in figures.COMPARE else None,
                      "ratings": rating_key(store) if name == "rrp" else None,
                      # A product at a good price with its figures, under the key: what a rating rests on, shown.
                      "example": good_example(store) if name == "rrp" else None}
                     for n, name in enumerate(compare_data.SECTIONS)],
        "checked": stamp(found["checked"]) if found["checked"] else "",
    }


@require_safe
def compare_guide(request):
    """How to compare sealed TCG prices in the UK (guides/compare.py): open while the Guides pages are."""
    from web import feed
    from web.views import breadcrumbs_json, ld_json

    open_or_404(request)
    found = compare_data.examples()
    shown = compare_sections(request, found)
    title, answer = words(request, "guides.compare.title"), words(request, "guides.compare.answer")
    page_url = request.build_absolute_uri(reverse("web:guide_compare"))
    shared = figures.share(request, compare_data.SLUG, title)
    article = {
        "@context": "https://schema.org", "@type": "Article", "@id": page_url + "#article",
        "headline": title[:110], "description": answer, "url": page_url, "mainEntityOfPage": page_url,
        "inLanguage": "en-GB", "image": shared["meta_image"],
        "author": organisation(request), "publisher": organisation(request),
        "datePublished": compare_data.PUBLISHED.isoformat(),
        "dateModified": compare_data.modified(found).isoformat(),
    }
    crumbs = breadcrumbs_json(request, [(words(request, "guides.title"), reverse("web:guides")),
                                        (title, reverse("web:guide_compare"))])
    return render(request, "guides/compare.html", {
        **shown,
        "title": title, "answer": answer,
        "games": feed.games_bar(feed.games_with_products()),
        "meta_title": title, "meta_description": answer, "canonical_url": page_url,
        "structured_json": ld_json([article, crumbs]),
        "share_url": page_url,
        **shared,
    })


@require_safe
def hub(request):
    from web.views import breadcrumbs_json, ld_json

    open_or_404(request)
    shown = Guide.objects.all() if is_staff(request) else Guide.objects.filter(is_published=True)
    guides = list(shown.prefetch_related("sections"))
    today = timezone.localdate()
    for item in guides:
        item.minutes = text.reading_minutes(item, list(item.sections.all()))
        # The day its facts were last checked, as its own page gives it: a tile says how fresh the guide is.
        item.checked_day = christmas.checked(item, today)
    return render(request, "guides/hub.html", {
        "guides": guides,
        "meta_title": words(request, "guides.title"),
        "meta_description": words(request, "guides.intro"),
        "canonical_url": request.build_absolute_uri(reverse("web:guides")),
        "structured_json": ld_json(breadcrumbs_json(request, [(words(request, "guides.title"), reverse("web:guides"))])),
    })


@require_safe
def guide(request, slug):
    from web.views import ld_json

    found = guide_or_404(request, slug)
    sections = shown_sections(request, found)
    # This Christmas's posting dates, first, on a guide for parents (guides/christmas.py).
    today = timezone.localdate()
    posting = christmas.section(found, today, lambda key: words(request, key))
    if posting is not None:
        sections.insert(0, posting)
    page_url = request.build_absolute_uri(found.get_absolute_url())
    response = render(request, "guides/guide.html", {
        "guide": found,
        "checked_day": christmas.checked(found, today),
        "sections": sections,
        "sources": list(dict.fromkeys(source for section in sections for source in section.source_list)),
        "minutes": text.reading_minutes(found, sections),
        "staff_notes": staff_notes(request, found, sections),
        "feedback": request.GET.get("feedback", "") if request.GET.get("feedback") in ("thanks", "busy") else "",
        "meta_title": found.search_title or found.title,
        "meta_description": found.one_line_answer,
        **share_image(request, found),
        "canonical_url": page_url,
        "structured_json": ld_json(guide_json(request, found, page_url, christmas.checked(found, today))),
        "share_url": page_url,
    })
    if not found.is_published:
        response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@require_GET
def checklist(request, slug):
    found = guide_or_404(request, slug)
    if not found.checklist_items:
        raise Http404("This guide has no checklist.")
    return render(request, "guides/checklist.html", {
        "guide": found,
        "items": found.checklist_items,
        "meta_title": found.checklist_title or found.title,
        "meta_description": found.one_line_answer,
        "canonical_url": request.build_absolute_uri(reverse("web:guide_checklist", args=[found.slug])),
    })


def product_for(slug):
    if not slug:
        return None
    product = Product.objects.active().select_related("game", "product_set").filter(slug=slug).first()
    if product is None:
        alias = ProductAlias.objects.filter(slug=slug, product__is_active=True).select_related(
            "product__game", "product__product_set").first()
        product = alias.product if alias else None
    return product


@require_GET
def fair_price(request):
    """The Fair Price Checker. With a product and a price it gives the verdict; with words it offers products
    to choose from; with neither, the form."""
    open_or_404(request)
    query = request.GET.get("q", "").strip()[:100]
    price_text = request.GET.get("price", "").strip()[:20]
    product = product_for(request.GET.get("product", "").strip()[:200])
    offered = checker.read_price(price_text) if price_text else None
    choices = []
    if product is None and query:
        found, terms = apply_search(Product.objects.for_lists(), query)
        if terms:
            from django.db.models import F

            found = found.order_by("name_rank", F("lowest_price").asc(nulls_last=True), "name")
        choices = list(found[:CHOICES])
    result = None
    if product is not None and offered is not None:
        result = checker.check(product, offered)
        checker.count(request, result)
    response = render(request, "guides/fair_price.html", {
        "query": query, "price_text": price_text, "product": product, "offered": offered,
        "price_wrong": bool(price_text) and offered is None, "choices": choices, "searched": bool(query),
        "result": result, "scams_door": state.door("sold_out"),
        "meta_title": words(request, "guides.checker.title"),
        "meta_description": words(request, "guides.checker.intro"),
        "canonical_url": request.build_absolute_uri(reverse("web:fair_price")),
    })
    if request.GET:
        response["X-Robots-Tag"] = "noindex, follow"
    return response


def voted_before(request, guide):
    """Whether this connection already said Yes or No to this guide in the last VOTE_HOURS. Only a one-way
    hash of the address is held, in the cache, for that long."""
    secret = f"{settings.SECRET_KEY}:guide-vote:{guide.pk}"
    key = "guide-vote:" + hashlib.sha256(f"{secret}|{insights.client_ip(request)}".encode()).hexdigest()[:24]
    return not cache.add(key, 1, VOTE_HOURS * 3600)


@require_POST
def feedback(request, slug):
    """Was this useful? Yes or No, counted by day (Vote), and what the reader wrote, filed as a message in
    Admin (inbox.service.guide_note). No name or email is asked for; the hidden field keeps robots out."""
    found = Guide.objects.filter(slug=slug, is_published=True).first()
    if found is None:
        raise Http404("No guide at that address.")
    back = found.get_absolute_url()
    useful = request.POST.get("useful")
    if request.POST.get("website") or useful not in ("yes", "no") or insights.is_bot(request):
        return HttpResponseRedirect(back + "#feedback")
    useful = useful == "yes"
    state_word = "thanks"
    if not voted_before(request, found):
        insights.bump(Vote, guide=found, useful=useful)
    note = request.POST.get("note", "").strip()
    if note:
        try:
            inbox.guide_note(found, useful, note)
        except inbox.Refused:
            state_word = "busy"
    return HttpResponseRedirect(f"{back}?feedback={state_word}#feedback")
