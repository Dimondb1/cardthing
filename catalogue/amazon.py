"""
Prices from Amazon.co.uk through Amazon's Creators API (it replaced the Product Advertising API).

Amazon publishes no feed. Its Creators API lends an application a token for its credential (an hour, kept and used
again) and then answers item lookups and searches at about one a second. A run reads every product we have already
found on Amazon, ten a request (getItems), then looks up new products by barcode where we have one and otherwise by
name (searchItems), keeping a result only when it matches the product we asked about.

    RIPRAPTOR_AMAZON_CREDENTIAL_ID, RIPRAPTOR_AMAZON_CREDENTIAL_SECRET   from Associates Central, Tools, Creators API
    RIPRAPTOR_AMAZON_PARTNER_TAG                                         the Associates tag, for example ripraptor-21

or saved from Admin, Amazon (web/amazon_admin.py) into a file only the site can read (RIPRAPTOR_AMAZON_KEY_FILE);
what is set in the server's settings wins. The owner, 13 Nov 2026, approved for the Creators API: "We can start
listing products ... I now need you to build it in".

Amazon's own offer comes first, when Amazon itself sells it (OffersV2 gives the featured offer and who sells it, but
no delivery): Amazon's published delivery rates then apply (the shop's rules, setup_shops). Where Amazon itself is
not selling, another seller's offer on Amazon is kept instead (featured_offer), with the seller named on its row and
its delivery marked not known, since that seller's charge would be a guess: its price shows as plus delivery, after
every confirmed delivered price, and is never called the cheapest. The owner, 7 Dec 2026, of a Chinese box only
marketplace sellers had ("Why didn't we get this amazon listing"), chose to show other sellers too. An Amazon price
never joins the comparison, the price history or any alert (models.fresh):
Amazon's rules forbid price tracking and alerting on an Associates site unless Amazon agrees, so it is shown only
as its own row on the product page, with when it was checked and Amazon's disclaimer beside it, for
RIPRAPTOR_AMAZON_SHOW_HOURS (web.views.amazon_offer).

Links keep Amazon's own tracked address (detailPageURL), so no affiliate link format is needed on the retailer.

Which of our products an item is (which_product): the one asked about by its barcode or its name, or another of ours
its title plainly names. Amazon's titles list what is inside after the name ("... Elite Trainer Box (9 Booster Packs,
1 Full-Art Foil Promo Card & Premium Accessories)"), which the name rule read as another product, so that bracket is
left out of the match (amazon_title). A product found is remembered by Amazon's id for it (Product.amazon_asin) whether
or not anybody sells it now: its Amazon button then opens the item's own page, not a search, and its price or
Invite only shows at the first read Amazon gives one. Where Amazon words a name too differently for the name rule,
the owner links the page by hand (Admin, Amazon; asin_of, look_at). The owner, 4 Dec 2026, of a mini tin Amazon listed "Available by
invitation" that RipRaptor showed as "Price not tracked": "Why isn't the Amazon Creators API showing these products?
Even though they're there." Admin, Amazon answers that for any product (explain).
"""

import json
import logging
import os
import re
import tempfile
import time
import urllib.error
import urllib.request
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit
from pathlib import Path

from django.conf import settings
from django.db.models import F
from django.utils import timezone

from .matching import AUTO_LINK
from .models import Listing, Product, Retailer

logger = logging.getLogger(__name__)

# Credential version 3.2 is Europe's: its tokens come from Amazon's UK address. The catalogue is one address for
# every marketplace, which each request names.
TOKEN_URL = "https://api.amazon.co.uk/auth/o2/token"
API_URL = "https://creatorsapi.amazon/catalog/v1/"
SCOPE = "creatorsapi::default"
MARKETPLACE = "www.amazon.co.uk"
BATCH = 10         # items a getItems request, and results a search
NEW_SHARE = 0.2    # of a run's calls kept for products not yet found on Amazon
PAUSE = 1.1        # seconds between calls: new credentials get one a second
TOKEN_MARGIN = 300 # a token is asked for again this many seconds before Amazon says it ends
RESOURCES = [
    "itemInfo.title",
    "itemInfo.externalIds",
    "offersV2.listings.price",
    "offersV2.listings.availability",
    "offersV2.listings.condition",
    "offersV2.listings.merchantInfo",
]
# Only items on Amazon's UK store are kept: a link to another Amazon store (amazon.com) would send a UK shopper to
# a store that cannot deliver at that price. The owner, 13 Nov 2026: "The compare on amazon link is taking uses .com
# instead of co.uk".
UK_HOSTS = {"www.amazon.co.uk", "amazon.co.uk"}
# Amazon's availability types: in stock, or on pre-order; anything else (out of stock, unavailable, a lead time,
# unknown) is out of stock here. Its message is read too, for an item sold by invitation only (invite_only).
SELLER_MAX = 80    # Listing.seller_name
IN_STOCK = {"IN_STOCK", "IN_STOCK_SCARCE"}
PREORDER = {"PREORDER", "AVAILABLE_DATE"}
_token = {"value": "", "until": 0.0, "for": ""}


class AmazonError(Exception):
    pass


# Credentials -------------------------------------------------------------------------------------------------------

def key_path():
    return Path(settings.RIPRAPTOR_AMAZON_KEY_FILE)


def saved_keys():
    """{"credential_id", "secret", "tag"} saved from Admin, Amazon, or {}."""
    try:
        found = json.loads(key_path().read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def save_keys(credential_id, secret, tag):
    """Write the keys where only the site's user can read them, whole or not at all. A blank secret keeps the one
    saved before, so the page never has to show it."""
    kept = saved_keys()
    keys = {"credential_id": credential_id.strip(), "secret": secret.strip() or kept.get("secret", ""),
            "tag": tag.strip()}
    path = key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=".amazon-keys-")
    try:
        os.chmod(temp, 0o600)
        os.write(handle, json.dumps(keys).encode())
        os.fsync(handle)
        os.close(handle)
        os.replace(temp, path)
    except BaseException:
        try:
            os.close(handle)
        except OSError:
            pass
        if os.path.exists(temp):
            os.unlink(temp)
        raise
    forget_token()


def keys():
    """(credential id, secret, tag): the server's settings where set, else the ones saved from Admin."""
    saved = saved_keys()
    return (settings.RIPRAPTOR_AMAZON_CREDENTIAL_ID or saved.get("credential_id", ""),
            settings.RIPRAPTOR_AMAZON_CREDENTIAL_SECRET or saved.get("secret", ""),
            settings.RIPRAPTOR_AMAZON_PARTNER_TAG or saved.get("tag", ""))


def partner_tag():
    return keys()[2]


def configured():
    return all(keys())


def credentials():
    credential_id, secret, tag = keys()
    if not (credential_id and secret and tag):
        raise AmazonError("Save the Creators API credential and the Associates tag in Admin, Amazon first.")
    return credential_id, secret, tag


# Calls ---------------------------------------------------------------------------------------------------------------

def forget_token():
    _token.update(value="", until=0.0, **{"for": ""})


def post(url, body, headers, timeout=30):
    """POST JSON, returning (status, decoded JSON or {}, Retry-After seconds or None)."""
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"{}"), None
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "ignore")
        try:
            answer = json.loads(text) if text else {}
        except ValueError:
            answer = {"message": text[:300]}
        retry = exc.headers.get("Retry-After") if exc.headers else None
        return exc.code, answer if isinstance(answer, dict) else {"message": str(answer)[:300]}, retry
    except OSError as exc:
        raise AmazonError(f"Amazon API unreachable: {exc}") from exc


def token(credential_id, secret, send=None, clock=None):
    """An access token for the credential, kept until TOKEN_MARGIN before it ends."""
    send = send or post
    clock = clock or time.monotonic
    if _token["value"] and _token["for"] == credential_id and clock() < _token["until"]:
        return _token["value"]
    status, answer, _retry = send(TOKEN_URL, {"grant_type": "client_credentials", "client_id": credential_id,
                                              "client_secret": secret, "scope": SCOPE}, {})
    if status != 200 or not answer.get("access_token"):
        why = answer.get("error_description") or answer.get("error") or answer.get("message") or f"status {status}"
        raise AmazonError(f"Amazon did not lend a token for the credential: {why}")
    _token.update(value=answer["access_token"], until=clock() + int(answer.get("expires_in") or 3600) - TOKEN_MARGIN,
                  **{"for": credential_id})
    return _token["value"]


def call(operation, payload, credential_id, secret, send=None, retries=2, sleep=None):
    """One catalogue call (getItems, searchItems), returning the decoded JSON. Waits and asks again when throttled,
    and asks for a new token once when Amazon says the one used has ended. Amazon finding none of the items is {}."""
    send = send or post
    sleep = sleep or time.sleep
    renewed = False
    for attempt in range(retries + 2):
        headers = {"Authorization": f"Bearer {token(credential_id, secret, send)}", "x-marketplace": MARKETPLACE}
        status, answer, retry = send(API_URL + operation, payload, headers)
        if status == 200:
            return answer
        kind = answer.get("type", "") or answer.get("error", "")
        reason = answer.get("reason", "")
        if status == 401 and not renewed:
            forget_token()
            renewed = True
            continue
        if status == 429 and attempt < retries:
            wait = answer.get("retryAfterSeconds") or retry or 5 * (attempt + 1)
            try:
                sleep(min(float(wait), 60))
            except (TypeError, ValueError):
                sleep(5)
            continue
        if status == 404 and "ResourceNotFound" in kind:
            return {}
        message = answer.get("message") or answer.get("error_description") or ""
        raise AmazonError(f"Amazon API {status} {kind} {reason}: {message}".replace("  ", " ").strip()[:400])
    raise AmazonError("Amazon API kept throttling us.")


# Reading answers -----------------------------------------------------------------------------------------------------

def items_of(answer, result):
    """The items of a getItems (itemsResult; Amazon's own reference also says itemResults) or searchItems
    (searchResult) answer."""
    holders = [result] if result != "itemsResult" else ["itemsResult", "itemResults"]
    for holder in holders:
        found = (answer.get(holder) or {}).get("items")
        if found:
            return found
    return []


# What Amazon's title adds after a product's name: what is inside it, counted, in brackets. Two parts at least (a comma,
# "&", "and" or a plus) with a count of packs, cards or the like: "(2 Booster Packs, 1 Sticker Sheet & 1 Art Card)".
# Never a bracket that names the product or how many of it are sold: "(Riolu & Darumaka)", "(1 of 5 at random)",
# "(Pack of 2)", "(36 Booster Packs)" (a box's own count, which the name rule reads already).
BRACKET = re.compile(r"\s*[(\[]([^()\[\]]*)[)\]]")
LISTS = re.compile(r",|&|\band\b|\+")
COUNTED_INSIDE = re.compile(
    r"\b\d{1,3}\s+(?:[\w'’-]+\s+){0,4}?(?:booster\s+packs?|boosters?|packs?|cards?|promos?|stickers?|sheets?|coins?|dice|"
    r"sleeves|deck\s+box(?:es)?|play\s?mats?|pins?|figures?|posters?|codes?|dividers?|markers?)\b", re.I)
SEVERAL_SOLD = re.compile(r"\b(?:pack|set|bundle|case|box|lot)s?\s+of\s+\d|\b\d+\s*x\b|\bx\s*\d+\b|×", re.I)


def amazon_title(title):
    """Amazon's title without the bracket that lists what is inside (BRACKET), for matching it to our names."""
    def keep_or_drop(match):
        inside = match.group(1)
        listed = LISTS.search(inside) and COUNTED_INSIDE.search(inside) and not SEVERAL_SOLD.search(inside)
        return " " if listed else match.group(0)
    return " ".join(BRACKET.sub(keep_or_drop, title or "").split())


def item_facts(item):
    """What one item of Amazon's answer says, whoever sells it: {"asin", "title", "url", "uk": whether its link is to
    Amazon's UK store, "ean", "offers": [{"seller", "condition", "price", "stock", "message"}]}."""
    info = item.get("itemInfo") or {}
    url = item.get("detailPageURL", "")
    eans = ((info.get("externalIds") or {}).get("eans") or {}).get("displayValues") or []
    offers = []
    for row in (item.get("offersV2") or {}).get("listings") or []:
        money = (row.get("price") or {}).get("money") or {}
        stock = row.get("availability") or {}
        offers.append({
            "seller": ((row.get("merchantInfo") or {}).get("name") or "").strip(),
            "condition": (row.get("condition") or {}).get("value") or "New",
            "price": f"{money.get('amount', '')} {money.get('currency', '')}".strip(),
            "stock": str(stock.get("type") or ""), "message": str(stock.get("message") or ""),
        })
    return {"asin": item.get("asin", ""), "title": (info.get("title") or {}).get("displayValue", ""), "url": url,
            "uk": (urlsplit(url).hostname or "").lower() in UK_HOSTS, "ean": eans[0] if eans else "", "offers": offers}


def which_product(item, product, catalogue):
    """(pk, how, nearest) for the product of ours an item of Amazon's answer is: ``product`` by its barcode
    ("barcode") or by its name ("name"), another of ours its title plainly names ("other"), else None with why not
    ("not uk", "no title", "no match"). ``nearest`` is (the name of ours its title reads nearest to, the score out of
    AUTO_LINK), for saying why a name did not match."""
    from .importers import ean_key

    facts = item_facts(item)
    if not (facts["asin"] and facts["title"]):
        return None, "no title", ("", 0)
    if not facts["uk"]:
        return None, "not uk", ("", 0)
    if product.ean and facts["ean"] and ean_key(facts["ean"]) == ean_key(product.ean):
        return product.pk, "barcode", (product.name, AUTO_LINK)
    match, value = catalogue.best_match(amazon_title(facts["title"]), game=product.game.slug)
    nearest = (match[1] if match else "", value)
    if match and value >= AUTO_LINK:
        return match[0], "name" if match[0] == product.pk else "other", nearest
    return None, "no match", nearest


def sold_by_amazon(listing):
    name = ((listing.get("merchantInfo") or {}).get("name") or "").strip().lower()
    return name.startswith("amazon")


def seller_of(listing):
    """The name Amazon gives for who sells an offer, or ""."""
    return " ".join(str((listing.get("merchantInfo") or {}).get("name") or "").split())


def featured_offer(listings):
    """(the offer of an item to show, its seller's name or "" for Amazon itself): Amazon's own new-condition offer
    when it has one; else another seller's, the one Amazon features where it says which, and only one whose seller
    Amazon names; else (None, "")."""
    new = [row for row in listings if ((row.get("condition") or {}).get("value") or "New") == "New"]
    own = next((row for row in new if sold_by_amazon(row)), None)
    if own is not None:
        return own, ""
    named = [row for row in new if seller_of(row)]
    other = next((row for row in named if row.get("isBuyBoxWinner") is True), named[0] if named else None)
    return (other, seller_of(other)) if other is not None else (None, "")


def item_offer(item, Offer):
    """An Offer for one item, or None: without a title, a link to Amazon's UK store or a new-condition price in pounds
    (featured_offer). One sold by another seller carries the seller's name and says its delivery is not known."""
    asin = item.get("asin", "")
    title = ((item.get("itemInfo") or {}).get("title") or {}).get("displayValue", "")
    url = item.get("detailPageURL", "")
    listings = (item.get("offersV2") or {}).get("listings") or []
    listing, seller = featured_offer(listings)
    if not (asin and title and url and listing):
        return None
    if (urlsplit(url).hostname or "").lower() not in UK_HOSTS:
        return None
    money = (listing.get("price") or {}).get("money") or {}
    if money.get("currency") != "GBP":
        return None
    try:
        amount = Decimal(str(money.get("amount", ""))).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    kind = ((listing.get("availability") or {}).get("type") or "").upper()
    availability = (Listing.Availability.IN_STOCK if kind in IN_STOCK
                    else Listing.Availability.PREORDER if kind in PREORDER else Listing.Availability.OUT_OF_STOCK)
    eans = (((item.get("itemInfo") or {}).get("externalIds") or {}).get("eans") or {}).get("displayValues") or []
    # No picture: Amazon's policies forbid storing its images, and the site keeps a product's picture for good.
    # Delivery is left to the shop's rules: Amazon's published rates for what it sells itself. Another seller's is
    # not known. The seller's name is set either way, so a row Amazon takes back loses the seller it named before.
    offer = Offer(title=title, url=url, price=amount, ean=eans[0] if eans else "", availability=availability,
                  delivery=None, image="", tags=(asin,), seller=(seller[:SELLER_MAX], None, None),
                  delivery_unknown=bool(seller))
    if invite_only(listing):
        offer.closed = Listing.Closed.INVITE
        offer.availability = Listing.Availability.OUT_OF_STOCK
    return offer


def offer_rank(offer):
    """How much an item's offer is worth keeping: Amazon's own (2), another seller's (1), none (0)."""
    return 0 if offer is None else 1 if offer.delivery_unknown else 2


def invite_only(listing):
    """True when Amazon's own words on an offer's stock say it sells the item only to those it invites ("Available by
    invitation", with a Request invite button): it cannot be bought, whatever the stock type says, and its row says
    Invite only. The owner, 28 Nov 2026, with Amazon's page for one: "Can we tell if invitation only". Only the invite
    wording is read here, not the shops' other closed reasons: Amazon's own messages speak of Prime members, which are
    no members-only stock."""
    from .importers import INVITE_ONLY

    message = str((listing.get("availability") or {}).get("message") or "")
    return bool(INVITE_ONLY.search(message))


def search_payload(keywords, tag):
    return {"keywords": keywords[:200], "searchIndex": "All", "itemCount": BATCH, "condition": "New",
            "availability": "IncludeOutOfStock", "partnerTag": tag, "marketplace": MARKETPLACE,
            "resources": RESOURCES}


def items_payload(asins, tag):
    return {"itemIds": list(asins), "itemIdType": "ASIN", "condition": "New", "partnerTag": tag,
            "marketplace": MARKETPLACE, "resources": RESOURCES}


def check(send=None):
    """Ask Amazon for a token and one search, to show the owner on Admin, Amazon whether the keys work: (True, how
    many items the search found) or (False, what Amazon said)."""
    try:
        credential_id, secret, tag = credentials()
        forget_token()
        answer = call("searchItems", search_payload("Pokemon booster box", tag), credential_id, secret, send=send,
                      retries=0)
    except AmazonError as exc:
        return False, str(exc)
    items = items_of(answer, "searchResult")
    stores = {(urlsplit(item.get("detailPageURL", "")).hostname or "").lower() for item in items} - UK_HOSTS - {""}
    if stores:
        return False, (f"Amazon answered from {', '.join(sorted(stores))}, not amazon.co.uk. Check the credential is "
                       "for the UK store (Associates Central on amazon.co.uk) and version 3.2")
    return True, len(items)


def ensure_shop(active):
    """Amazon as a shop, as setup_shops adds it, made if there is none. ``active`` True switches it on (working keys
    were just saved); False makes it switched off when it is new, so a click on an Amazon button has a shop to be
    counted against (web.views.go_search) before Amazon is read. A switched-off shop is never read."""
    from .management.commands.setup_shops import AMAZON as SHOP, CADENCE

    slug, name, website, source_type, delivery, free_over, note = SHOP
    shop = Retailer.objects.filter(source_type=Retailer.Source.AMAZON).order_by("pk").first()
    if shop is None:
        return Retailer.objects.create(slug=slug, name=name, website=website, source_url=website,
                                       source_type=source_type, delivery_cost=Decimal(delivery),
                                       free_delivery_over=Decimal(free_over), delivery_note=note,
                                       read_every_minutes=CADENCE[source_type], is_active=active)
    if active and not shop.is_active:
        shop.is_active = True
        shop.save(update_fields=["is_active"])
    return shop


def forget_other_stores(retailer):
    """Take off the Amazon listings that link to another Amazon store than the UK's, and let their products be
    searched again. Returns how many."""
    if retailer is None:
        return 0
    wrong = [listing for listing in Listing.objects.filter(retailer=retailer, is_active=True)
             .only("pk", "product_id", "url") if (urlsplit(listing.url).hostname or "").lower() not in UK_HOSTS]
    if wrong:
        Listing.objects.filter(pk__in=[listing.pk for listing in wrong]).update(is_active=False)
        Product.objects.filter(pk__in={listing.product_id for listing in wrong}).update(amazon_asin="")
        logger.warning("Amazon: %d listings linked to another Amazon store and were taken off", len(wrong))
    return len(wrong)


# The import ----------------------------------------------------------------------------------------------------------

def amazon_offers(retailer, limit=None, call_api=None, pause=PAUSE, asked=None):
    """Offers from up to ``limit`` calls (RIPRAPTOR_AMAZON_DAILY_LIMIT shared over the day's runs,
    importers.AMAZON_EVERY_HOURS apart): first the products already known on Amazon, ten a call, the one refreshed
    longest ago first, with all but NEW_SHARE of the calls; then new lookups with the rest. Known products left over
    go first next time. Until 24 Nov 2026 every known product was refreshed each run whatever the limit, which a run
    every hour could not afford.

    ``asked``, a list, is filled with the known products this run asked Amazon about: only those can be out of stock
    for want of an offer (importers.apply_offers, ``covered``). Before 29 Nov 2026 a product left for the next run
    was marked out of stock too, so an Amazon listing could say sold out while Amazon had it.

    ``call_api(operation, payload)`` can replace the real call in tests.
    """
    from .finder import interest_first
    from .importers import AMAZON_EVERY_HOURS, Catalogue, Offer

    credential_id, secret, tag = credentials()
    forget_other_stores(retailer)
    if limit is None:
        limit = max(1, settings.RIPRAPTOR_AMAZON_DAILY_LIMIT * AMAZON_EVERY_HOURS // 24)
    api = call_api or (lambda operation, payload: call(operation, payload, credential_id, secret))
    catalogue = Catalogue(Product.objects.filter(is_active=True).values_list("pk", "name", "game__slug"))
    products = Product.objects.filter(is_active=True).select_related("game")
    # Each product's barcode and whether Amazon's id for it is known already: a search's results may name another
    # product of ours than the one asked about.
    held = {pk: (ean, asin) for pk, ean, asin in products.values_list("pk", "ean", "amazon_asin")}
    # One Amazon item is one product: an item already another product's is never taken for a second (a price the owner
    # moved to its own language's product, catalogue/language_move.py, is not found again for the one it left).
    asin_owner = {asin: pk for pk, (_ean, asin) in held.items() if asin}
    offers = []
    calls = 0

    known = list(products.exclude(amazon_asin=""))
    # Longest unrefreshed first: the Amazon listing's last check, a product never priced before any.
    checked_at = dict(Listing.objects.filter(retailer__source_type=Retailer.Source.AMAZON, product__in=known)
                      .values_list("product_id", "last_checked"))
    epoch = timezone.now() - timedelta(days=3650)
    known.sort(key=lambda product: (checked_at.get(product.pk) or epoch, product.pk))
    known_calls = limit - max(1, int(limit * NEW_SHARE)) if limit > 1 else limit
    known = known[:max(0, known_calls) * BATCH]
    for start in range(0, len(known), BATCH):
        batch = known[start:start + BATCH]
        answer = api("getItems", items_payload([p.amazon_asin for p in batch], tag))
        calls += 1
        if asked is not None:
            asked.extend(p.pk for p in batch)
        by_asin = {p.amazon_asin: p for p in batch}
        for item in items_of(answer, "itemsResult"):
            product = by_asin.get(item.get("asin"))
            offer = item_offer(item, Offer)
            if product and offer:
                offer.ean = product.ean or ""
                offer.product_pk = product.pk
                offers.append(offer)
        time.sleep(pause)

    budget = max(0, limit - calls)
    # The products visitors want most first (unless searched in the last three days), then never tried,
    # then the longest ago; products with a barcode ahead of the rest.
    fresh = products.filter(amazon_asin="").order_by(F("amazon_checked_at").asc(nulls_first=True), "-ean", "-pk")
    checked = []
    found = {}
    for product in interest_first(fresh, budget, "amazon_checked_at"):
        keywords = product.ean or product.name
        answer = api("searchItems", search_payload(keywords, tag))
        checked.append(product.pk)
        # Every product of ours the results name (which_product), each once: the item Amazon itself sells where
        # there are two, then one another seller sells, else the first. Kept with no offer too, so the product is
        # known on Amazon from now on.
        picked = {}
        for item in items_of(answer, "searchResult"):
            pk, _how, _nearest = which_product(item, product, catalogue)
            if pk is None or pk in found or (held.get(pk) or ("", ""))[1]:
                continue
            if asin_owner.get(item.get("asin"), pk) != pk:
                continue
            offer = item_offer(item, Offer)
            if pk not in picked or offer_rank(offer) > offer_rank(picked[pk][1]):
                picked[pk] = (item.get("asin"), offer)
        for pk, (asin, offer) in picked.items():
            found[pk] = asin
            if offer is not None:
                offer.ean = (held.get(pk) or ("", ""))[0] or ""
                offer.product_pk = pk
                offers.append(offer)
        time.sleep(pause)
    now = timezone.now()
    Product.objects.filter(pk__in=checked).update(amazon_checked_at=now)
    for pk, asin in found.items():
        Product.objects.filter(pk=pk).update(amazon_asin=asin)
    logger.info("Amazon: %d known products refreshed, %d looked up and %d found, %d offers, %d of them by invitation "
                "only", len(known), len(checked), len(found), len(offers),
                sum(1 for offer in offers if offer.closed == Listing.Closed.INVITE))
    return offers


ASIN = re.compile(r"[A-Z0-9]{10}")
ASIN_IN_PATH = re.compile(r"/(?:dp|gp/product|gp/aw/d|product|d)/([A-Z0-9]{10})(?=[/?#]|$)", re.I)
UK_PAGES = UK_HOSTS | {"m.amazon.co.uk", "smile.amazon.co.uk"}


def asin_of(text):
    """Amazon's id for an item from what the owner pasted: the id itself (ten letters and digits), or the address of
    its page on Amazon's UK store. "" for anything else: another Amazon store, a short link, a search's address."""
    text = (text or "").strip()
    if ASIN.fullmatch(text.upper()):
        return text.upper()
    if not text or " " in text:
        return ""
    parts = urlsplit(text if "://" in text else f"https://{text}")
    if (parts.hostname or "").lower() not in UK_PAGES:
        return ""
    found = ASIN_IN_PATH.search(parts.path)
    return found.group(1).upper() if found else ""


def look_at(asin, call_api=None):
    """What Amazon answers for one item by its id (one getItems call): item_facts' with "ours", "seller" and
    "invite" as explain gives them, or None when its UK store has no such item. Raises AmazonError."""
    from .importers import Offer

    credential_id, secret, tag = credentials()
    api = call_api or (lambda operation, payload: call(operation, payload, credential_id, secret))
    for item in items_of(api("getItems", items_payload([asin], tag)), "itemsResult"):
        facts = item_facts(item)
        if facts["asin"] == asin and facts["title"] and facts["uk"]:
            offer = item_offer(item, Offer)
            return {**facts, "ours": offer_rank(offer) == 2,
                    "seller": offer.seller[0] if offer is not None and offer.delivery_unknown else "",
                    "invite": offer is not None and offer.closed == Listing.Closed.INVITE}
    return None


def explain(product, call_api=None):
    """What Amazon answers when asked about ``product`` as a read asks (one searchItems call), and what a read makes
    of each result: {"keywords", "results": [{"asin", "title", "url", "offers": item_facts', "how": which_product's,
    "is": the name of ours it is, "nearest", "score", "ours": whether Amazon itself sells it new, "seller": the
    other seller whose offer is kept, "invite"}],
    "linked": Amazon's id for the product, now or already, or ""}. A result that is the product is remembered at
    once, as a read would, so its Amazon button opens that page and the next read asks Amazon for its price. Raises
    AmazonError. The owner, 4 Dec 2026: "Why isn't the Amazon Creators API showing these products?"."""
    from .importers import Catalogue, Offer

    credential_id, secret, tag = credentials()
    api = call_api or (lambda operation, payload: call(operation, payload, credential_id, secret))
    catalogue = Catalogue(Product.objects.filter(is_active=True).values_list("pk", "name", "game__slug"))
    keywords = product.ean or product.name
    answer = api("searchItems", search_payload(keywords, tag))
    results, mine = [], None
    for item in items_of(answer, "searchResult"):
        facts = item_facts(item)
        pk, how, (nearest, score) = which_product(item, product, catalogue)
        offer = item_offer(item, Offer)
        results.append({**facts, "how": how, "is": catalogue.names.get(pk, "") if pk else "", "nearest": nearest,
                        "score": score, "ours": offer_rank(offer) == 2,
                        "seller": offer.seller[0] if offer is not None and offer.delivery_unknown else "",
                        "invite": offer is not None and offer.closed == Listing.Closed.INVITE})
        if pk == product.pk and (mine is None or offer_rank(offer) > mine[1]):
            mine = (facts["asin"], offer_rank(offer))
    linked = (product.amazon_asin or "").strip()
    if not linked and mine is not None:
        linked = mine[0]
        Product.objects.filter(pk=product.pk, amazon_asin="").update(amazon_asin=linked, amazon_checked_at=timezone.now())
    return {"keywords": keywords, "results": results, "linked": linked, "new": bool(mine) and not product.amazon_asin}
