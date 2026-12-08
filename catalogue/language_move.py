"""
Another language: a shop's price on one of our products that is the same product in another language, moved to that
language's own product, the site's own if it has one, else a new one made for it.

The owner, 8 Dec 2026, of a doubtful eBay price for "The Dominance Of God Booster Box" that Claude found was the
Japanese box: "the price difference is due to the fact that one is English and the other is Japanese, so different
amounts of cards in each booster. However, these two options do not allow to handle this properly. So the Price is
Right versus hide this one doesn't actually do it. It just needs to be its own separate product." This Price is right
would count a Japanese box's price against the English one; Hide would lose a real price. Moving it keeps both
right: the English page loses the price, and the Japanese page has it.

* Where it goes (find): a product shown on the site, of the same game and kind, in that language, that is this
  product's version (versions.version_key: one set code and size) or has the same name once language words are
  left out, or the very name typed.
* What is made when there is none (make): the name typed, with the language in brackets when the name does not say
  it, so the site reads the language from it as it does every name; the same game and kind; the same set, except for
  Pokémon, whose sets in Japanese, Korean and Chinese are other sets with other cards. No barcode, picture, pack count
  or release date is copied: each differs between languages. Shown on the site at once, since the owner made it, and
  recorded in Django Admin's history as his.
* The move is owner_edits.move_listing's, which every move uses: the shop's linked row and page follow, both products
  are judged again and the days the price set as the cheapest go with it. On the product it moves to the price is
  counted, as This price is right counts one (sanity.trust): the owner has said what it is. An eBay item on one product is never taken
  for another (ebay.iter_ebay_offers), so the English product's next eBay search looks for another item; an Amazon
  item takes its id with it (Product.amazon_asin).
* Kept as an answer under Sorted for you (CheckAnswer.Kind.MOVE), with Undo: the price goes back, and a product made
  for it that holds no other price comes off the site again.
"""

import re

from django.db import transaction
from django.utils import timezone

from . import judge, languages, owner_edits, sanity
from .matching import match_key
from .models import CheckAnswer, Listing, Product, Retailer
from .search import normalise

ENGLISH = "en"   # the form's code for English: a product's own language code for it is ""
# The languages offered, in the order the owner meets them most.
OFFERED = ("ja", "ko", "zh-hans", "zh-hant", "zh", ENGLISH, "th", "id", "de", "fr", "it", "es", "pt", "nl", "pl", "ru")
NAME_MAX = 200
POKEMON = "pokemon"
# A language word in a name, with what usually rides along with it ("(Japanese)", "Japanese Version", "- JP").
_WORDS = "|".join([*languages.LANGUAGE_WORDS.values(), r"english|eng", r"jp|jpn|kr|kor|cn|chs|cht"])
LANGUAGE_IN_NAME = re.compile(rf"[\s,|/-]*[(\[]?\s*(?:{_WORDS})(?:\s+(?:language|version|edition|ver))?\s*[)\]]?",
                              re.I)


class Refused(Exception):
    """A rule says no. The message is the sentence the owner reads."""


def code_of(form_code):
    """A product's language code for the form's: "" for English."""
    return "" if form_code == ENGLISH else form_code


def form_code(code):
    return ENGLISH if code == "" else code


def label(form_value):
    return languages.name(code_of(form_value))


def choices(product):
    """[(form code, name)] of the languages a price on ``product`` can be moved to: every one but its own."""
    own = form_code(product.language)
    return [(code, label(code)) for code in OFFERED if code != own]


def without_language(name):
    """A name with its language words left out: "Japanese 151 Booster Box (JP)" is "151 Booster Box"."""
    text = LANGUAGE_IN_NAME.sub(" ", name or "")
    text = re.sub(r"[(\[]\s*[)\]]", " ", text)
    return " ".join(text.split()).strip(" -,|/")


def guess(listing, ask=None):
    """The form code of the language a price most likely is: its title's when that is not the product's own, else
    the one Claude's reason names (judge: a "language" difference), else Japanese, the one met most."""
    product = listing.product
    game = product.game.slug if product.game_id else ""
    own = product.language
    title = languages.language_of(listing.title or "", game, loose=True)
    if title and not languages.same(title, own):
        return form_code(title)
    if ask is not None and "language" in (getattr(ask, "differences", None) or []):
        reason = languages.plain(getattr(ask, "reason", "") or "")
        found = []
        for code in OFFERED:
            word = languages.plain(label(code))
            at = re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", reason)
            if at and not languages.same(code_of(code), own):
                found.append((at.start(), -len(word), code))
        if found:
            return min(found)[2]
    return "ja" if own != "ja" else ENGLISH


def proposed_name(listing, code):
    """The name a new product would have: this product's, in the other language. Pokémon's sets in other languages
    are other sets, so there it is the shop's own title for the owner to tidy."""
    product = listing.product
    base = (listing.title or product.name) if product.game.slug == POKEMON else without_language(product.name)
    return named(base, code)


def named(name, code):
    """``name`` as a product in the language ``code`` (a form code): with "(Japanese)" after it when it does not say
    its language itself."""
    name = " ".join((name or "").split())[:NAME_MAX]
    if not name:
        return ""
    language = code_of(code)
    if language == "":
        return without_language(name)[:NAME_MAX] or name
    if languages.same(languages.language_of(name), language):
        return name
    suffix = f" ({languages.name(language)})"
    return f"{without_language(name)[:NAME_MAX - len(suffix)]}{suffix}"


def prepare(listing, ask=None):
    """Set what the row's Another language form shows: ``language_choices``, ``language_guess`` and
    ``language_name``, the name a new product would have in the language guessed. No query."""
    listing.language_choices = choices(listing.product)
    listing.language_guess = guess(listing, ask)
    listing.language_name = proposed_name(listing, listing.language_guess)
    return listing


def find(product, language, name=""):
    """The product shown on the site that is ``product`` in ``language`` (a product language code), or None."""
    from web.versions import version_key

    rows = (Product.objects.filter(is_active=True, game_id=product.game_id, product_type=product.product_type)
            .exclude(pk=product.pk).select_related("game", "product_set").order_by("pk"))
    rows = [row for row in rows if row.language == language]
    if not rows:
        return None
    game = product.game.slug
    typed = normalise(name)
    mine_version = version_key(product)
    # The words that name it, the game's name, a language and filler left out ("Dragon Ball Super The Dominance Of
    # God Booster Box Japanese" is "The Dominance Of God Booster Box"), with its kind.
    mine = match_key(without_language(product.name), game)
    for row in rows:
        if typed and normalise(row.name) == typed:
            return row
    for row in rows:
        theirs = version_key(row)
        if mine_version is not None and theirs is not None and theirs == mine_version:
            return row
    for row in rows:
        if mine and match_key(without_language(row.name), game) == mine:
            return row
    return None


def make(product, language, name, user_id=None):
    """A new product: ``product`` in ``language``, called ``name`` (already named()). Raises Refused."""
    from django.contrib.admin.models import ADDITION

    if not name:
        raise Refused("Type a name for the new product.")
    data = {"game": product.game_id, "name": name, "product_type": product.product_type,
            "product_set": "" if product.game.slug == POKEMON or not product.product_set_id else product.product_set_id,
            "ean": "", "release_date": "", "is_active": True}
    form = owner_edits.ProductAddForm(data, instance=Product(slug=owner_edits.unique_slug(name)))
    if not form.is_valid():
        raise Refused(owner_edits.form_problem(form))
    made = form.save()
    if made.language != language:
        # A set code in the name says another language: nothing is kept.
        raise Refused(f"The name \"{name}\" reads as {languages.name(made.language)}. Change the name so it says "
                      f"{languages.name(language)}.")
    owner_edits.log(user_id, Product.objects.filter(pk=made.pk), ADDITION,
                    f"Made for {product.name}'s price in {languages.name(language)} (Things to check, Another language)")
    if product.game.slug == POKEMON:
        from .releases import attach_sets

        attach_sets(product.game, product_ids=[made.pk])
    return made


def amazon_id(listing):
    from .amazon import asin_of

    return asin_of(listing.url) if listing.retailer.source_type == Retailer.Source.AMAZON else ""


def move(listing, form_value, name="", user_id=None):
    """Move ``listing`` to its product in the language ``form_value`` (a form code), found or made. Returns (the
    answer kept, the product it is on now, whether it was made). Raises Refused."""
    if form_value not in OFFERED:
        raise Refused("Choose the language the shop's product is in.")
    product = listing.product   # the product it leaves: move_listing points the listing at the other
    language = code_of(form_value)
    if language == product.language:
        raise Refused(f"{product.name} is {languages.name(language)} already. Choose the language the shop's product "
                      "is in.")
    wanted = named(name or proposed_name(listing, form_value), form_value)
    with transaction.atomic():
        target = find(product, language, wanted)
        made = target is None
        if made:
            target = make(product, language, wanted, user_id)
        try:
            owner_edits.move_listing(listing, target)
        except owner_edits.Refused as refused:
            raise Refused(str(refused)) from refused
        # The owner has said what it is: on its own language's product its price counts, as This price is right
        # makes it (a lone eBay price is otherwise doubtful for want of a shop to compare it with).
        sanity.trust(listing)
        asin = amazon_id(listing)
        if asin:
            # Amazon's item is the other language's now: the product it left is searched again.
            Product.objects.filter(pk=product.pk, amazon_asin=asin).update(amazon_asin="", amazon_checked_at=timezone.now())
            Product.objects.filter(pk=target.pk, amazon_asin="").update(amazon_asin=asin)
        answer = CheckAnswer.objects.create(
            kind=CheckAnswer.Kind.MOVE, by_owner=True, listing=listing, product=product, other=target,
            price=listing.price, title=(listing.title or "")[:300],
            what=f"Moved {listing.retailer.name}'s price for {product.name} to {target.name}"[:300],
            why=f"Another language: {languages.name(language)}"[:300],
            undo_note={"made": made, "asin": asin},
        )
    # Claude is not asked about this price on that product again: the owner said it is another product.
    judge.note_owner(f"offer:{listing.pk}", "different")
    return answer, target, made


def undo(answer):
    """Put the price back on the product it left; a product made for it that holds no other price comes off the
    site. Returns the message, or "" when it can no longer be undone."""
    listing, home, there = answer.listing, answer.product, answer.other
    if listing is None or home is None or there is None or not home.is_active:
        return ""
    listing = Listing.objects.select_related("retailer", "product").filter(pk=listing.pk).first()
    if listing is None or listing.product_id != there.pk:
        return ""
    # Judged afresh where it goes back, as it was before the move.
    Listing.objects.filter(pk=listing.pk).update(trusted_price=None, trusted_at=None)
    try:
        owner_edits.move_listing(listing, home)
    except owner_edits.Refused:
        return ""
    note = answer.undo_note or {}
    if note.get("asin"):
        Product.objects.filter(pk=there.pk, amazon_asin=note["asin"]).update(amazon_asin="")
        Product.objects.filter(pk=home.pk, amazon_asin="").update(amazon_asin=note["asin"])
    off = ""
    if note.get("made") and not Listing.objects.filter(product=there).exists():
        Product.objects.filter(pk=there.pk).update(is_active=False, updated_at=timezone.now())
        off = f" {there.name}, made for it, is off the site again."
    return f"Undone: {listing.retailer.name}'s price is back on {home.name}.{off}"
