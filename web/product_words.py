"""
A product page's own words: a short paragraph that says what the product is, and the questions people type about
it, answered. The owner, 4 Dec 2026, with a comparison against a competitor whose product pages carry two paragraphs
and three questions each where ours carried none: "ensure we are taking on all advice and 100% actioning these
issues". A search engine matches a page against the words on it, and ours differed from one another mainly in their
numbers.

Nothing here is written by hand or guessed. Every sentence is built from what the catalogue holds for this product
(its game, set, kind, language, release date, what is inside, its RRP, the shops' prices now and its recorded
lowest), in wording from Site wording (content/registry.py, the product.about and product.faq keys), and a sentence
whose fact is missing is left out. A product with too little to say gets no paragraph and no questions rather than
filler. Prices carry the shop and the time they were checked, as a date and a time (answers.stamp), so a sentence
quoted elsewhere later still says when.

The questions are shown on the page and given again as schema.org FAQPage (answers.faq_json), from the same strings.
"""

from catalogue.models import Listing, Product
from catalogue.sports import GAME as SPORTS_CARDS

from . import answers, hubs
from .templatetags.ripraptor import short_date

SHOPS_NAMED = 5          # shops with it in stock that an answer names, cheapest first
QUESTIONS_LEAST = 2      # fewer questions than this are not worth a section


def kind_of(product):
    """The product's kind inside a sentence ("booster bundle", "Elite Trainer Box"), or "" for one filed as Other."""
    if product.product_type == Product.Type.OTHER:
        return ""
    return answers.singular(product.type_name)


def game_of(product):
    """The game's short name for a sentence, or "" for sports cards, which have no one game to name."""
    return "" if product.game.slug == SPORTS_CARDS else product.game.display_short


def what_it_is(words, product):
    """The sentence that says what the product is: its game, kind, language and set."""
    kind, game = kind_of(product), game_of(product)
    language = product.language_name if product.language else ""
    described = " ".join(part for part in (language, game, kind or words("product.about.kind_other")) if part)
    if product.product_set_id:
        return words("product.about.what_set", name=product.name, kind=described,
                     set=hubs.set_labels(words, product.product_set)[0])
    return words("product.about.what", name=product.name, kind=described)


def released(words, product, today):
    """When it came out, or is due, or ""."""
    day = product.effective_release_date
    if not day:
        return ""
    return words("product.about.released" if day <= today else "product.about.due", date=short_date(day))


def inside(words, product):
    """What it holds, as far as the catalogue knows, or ""."""
    packs, cards = product.packs_inside, product.cards_inside
    if packs and packs > 1 and cards:
        return words("product.about.packs_cards", packs=packs, cards=cards)
    if packs and packs > 1:
        return words("product.about.packs", packs=packs)
    if cards and packs == 1:
        return words("product.about.cards", cards=cards)
    return ""


def kind_explained(words, product):
    """What this kind of product is, in the words the ⓘ beside its type gives, or ""."""
    from content.registry import REGISTRY

    key = f"info.type.{product.product_type}"
    return words(key) if key in REGISTRY else ""


def about(words, product, today, rrp=None, fair=None):
    """The paragraph under Product details, as one string, or "" when there is nothing but the name to say."""
    said = [what_it_is(words, product), released(words, product, today), kind_explained(words, product),
            inside(words, product)]
    if rrp is not None:
        said.append(words("product.about.rrp", rrp=hubs.money(rrp)))
    if fair is not None and fair.low is not None and fair.low_date is not None and fair.days:
        said.append(words("product.about.lowest", price=hubs.money(fair.low), date=short_date(fair.low_date)))
    said = [sentence for sentence in said if sentence]
    return hubs.tidy_stops(" ".join(said)) if len(said) > 1 else ""


def price_answer(words, product, cheapest, in_stock_count, last_known, rrp):
    """(question, answer) on what it costs now, or None when no price is known at all."""
    said = []
    if cheapest is not None:
        key = "product.faq.price.a" if cheapest.delivery_known else "product.faq.price.a_basket"
        said.append(words(key, price=hubs.money(cheapest.shown_price), shop=cheapest.retailer.name,
                          checked=answers.stamp(cheapest.last_checked)))
        if cheapest.availability == Listing.Availability.PREORDER and not in_stock_count:
            said.append(words("product.faq.price.a_preorder"))
        elif in_stock_count:
            said.append(words.count("product.summary.stock", in_stock_count))
    elif last_known is not None:
        said.append(words("product.faq.price.a_sold_out", price=hubs.money(last_known.price),
                          date=short_date(last_known.date)))
    else:
        return None
    if rrp is not None:
        said.append(words("product.about.rrp", rrp=hubs.money(rrp)))
    return words("product.faq.price.q", name=product.name), " ".join(said)


def rrp_answer(words, product, cheapest, line):
    """(question, answer) on whether the cheapest is under its RRP, or None without both. An RRP never includes
    delivery, so the price compared is the shop's item price (fair_price.rrp_line)."""
    if cheapest is None or line is None or not getattr(line, "side", ""):
        return None
    return (words("product.faq.rrp.q", name=product.name),
            words(f"product.faq.rrp.a_{line.side}", price=hubs.money(cheapest.price), shop=cheapest.retailer.name,
                  gap=hubs.money(line.gap), rrp=hubs.money(line.rrp)))


def shops_answer(words, product, current, listed):
    """(question, answer) naming the shops with it in stock, cheapest first, or None when no shop lists it."""
    if not listed:
        return None
    names = []
    for listing in sorted((l for l in current if l.availability == Listing.Availability.IN_STOCK),
                          key=lambda l: l.shown_price):
        if listing.retailer.name not in names:
            names.append(listing.retailer.name)
    listed_words = words.count("product.faq.shops.listed", listed)
    if not names:
        return words("product.faq.shops.q", name=product.name), words("product.faq.shops.a_none", listed=listed_words)
    more = len(names) - SHOPS_NAMED
    answer = words("product.faq.shops.a", listed=listed_words, shops=words.join(names[:SHOPS_NAMED]))
    if more > 0:
        answer += " " + words.count("product.faq.shops.a_more", more)
    return words("product.faq.shops.q", name=product.name), answer


def faq(words, product, today, current=(), cheapest=None, in_stock_count=0, listed=0, last_known=None, rrp_line=None):
    """[(question, answer)] for a product's page, as plain text, or [] with fewer than QUESTIONS_LEAST to ask."""
    rrp = rrp_line.rrp if rrp_line is not None else None
    found = [price_answer(words, product, cheapest, in_stock_count, last_known, rrp)]
    when = released(words, product, today)
    if when:
        day = product.effective_release_date
        found.append((words("product.faq.released.q" if day <= today else "product.faq.due.q", name=product.name),
                      when))
    holds = " ".join(part for part in (kind_explained(words, product), inside(words, product)) if part)
    if holds:
        found.append((words("product.faq.inside.q", name=product.name), holds))
    found.append(rrp_answer(words, product, cheapest, rrp_line))
    found.append(shops_answer(words, product, current, listed))
    found = [(question, hubs.tidy_stops(answer)) for question, answer in (item for item in found if item)]
    return found if len(found) >= QUESTIONS_LEAST else []
