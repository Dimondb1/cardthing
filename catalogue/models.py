import re
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import parse_qs, quote, unquote, urlparse, urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Case, Count, F, Min, Q, Value, When
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from . import set_colours
from .languages import product_language
from .search import build_search_text
from .sports import GAME as SPORTS_GAME, described


def stale_cutoff(now=None):
    """Listings checked before this moment are out of date."""
    hours = settings.RIPRAPTOR_STALE_AFTER_HOURS
    return (now or timezone.now()) - timedelta(hours=hours)


# An eBay item sells out in hours, and eBay's own allowance can hold checks back, so its price counts for
# RIPRAPTOR_EBAY_STALE_AFTER_HOURS, not the days a shop's does: unconfirmed for longer, it is not shown as buyable
# until it is checked again. The owner, 12 Nov 2026: "As ebay hasn't updated in 8 hours ... most things become out of
# stock and th site doesn't know ... This sort of time to update is not good enough".
EBAY = "ebay"   # Retailer.Source.EBAY, which is defined below
# An Amazon price never counts at all: not in the comparison, the cheapest price, the price history or any alert.
# Amazon's rules forbid price tracking and alerting on an Associates site unless Amazon agrees, so its price is shown
# only as its own row on the product page, with Amazon's disclaimer (catalogue/amazon.py, web.views.amazon_offer).
AMAZON = "amazon"   # Retailer.Source.AMAZON


def ebay_stale_cutoff(now=None):
    """eBay listings checked before this moment are out of date (never later than stale_cutoff)."""
    hours = min(settings.RIPRAPTOR_EBAY_STALE_AFTER_HOURS, settings.RIPRAPTOR_STALE_AFTER_HOURS)
    return (now or timezone.now()) - timedelta(hours=hours)


def amazon_shown_cutoff(now=None):
    """Amazon listings checked before this moment are out of date: Amazon lets its price show for
    RIPRAPTOR_AMAZON_SHOW_HOURS after it was read."""
    return (now or timezone.now()) - timedelta(hours=settings.RIPRAPTOR_AMAZON_SHOW_HOURS)


def listing_stale_cutoff(listing, now=None, loaded_only=False):
    """The moment before which this listing's last check is out of date: eBay's shorter window for an eBay one. With
    ``loaded_only`` its shop is looked at only when already loaded, so a shop's import, writing hundreds of listings,
    asks for no shop row each (the background reader's eBay checks load it)."""
    if loaded_only and not Listing.retailer.is_cached(listing):
        return stale_cutoff(now)
    return ebay_stale_cutoff(now) if listing.retailer.source_type == EBAY else stale_cutoff(now)


def fresh(prefix="", now=None):
    """A Q for a listing checked recently enough for its price to count: within the shops' window, and an eBay one
    within eBay's, at a shop that is not closed behind its password page (Retailer.closed_since: its stock is left as
    it was, never taken out by a read that failed, and its prices are not shown while it is closed). ``prefix`` is the
    way to the listing ("listings__" from a product). Only positive conditions, so from a product every part of it is
    about the same listing."""
    cutoff, ebay_cutoff = stale_cutoff(now), ebay_stale_cutoff(now)
    shops = [value for value in Retailer.Source.values if value not in (EBAY, AMAZON)]
    open_ = {f"{prefix}retailer__closed_since__isnull": True}
    if ebay_cutoff <= cutoff:
        return Q(**{f"{prefix}last_checked__gte": cutoff, f"{prefix}retailer__source_type__in": shops + [EBAY]},
                 **open_)
    return (Q(**{f"{prefix}last_checked__gte": ebay_cutoff, f"{prefix}retailer__source_type": EBAY}, **open_)
            | Q(**{f"{prefix}last_checked__gte": cutoff, f"{prefix}retailer__source_type__in": shops}, **open_))


def shown_change(at):
    """Listing.changed_at for a queryset update: ``at`` on a listing the page shows, unchanged on a hidden one,
    whose changes the page does not show (hiding it was stamped when it happened)."""
    return Case(When(is_active=True, then=Value(at)), default=F("changed_at"))


# A picture for the right-hand end of a set page's banner (web/templates/web/compact/set.html), uploaded in Admin on a
# game for all its sets, or on a set for itself alone. The owner, 9 Dec 2026, with a banner and the same banner with a
# Pikachu at its end: "Could we add a banner like this ... where the image can be customised in admin a png for
# instance". Kept small, as every visit to a set's page loads it.
BANNER_PICTURE_MAX_BYTES = 2 * 1024 * 1024


def validate_banner_picture(file):
    """A banner picture: at most 2 MB, so a set's page stays quick to open."""
    if file.size > BANNER_PICTURE_MAX_BYTES:
        raise ValidationError("The picture is over 2 MB. Use a smaller file.")


BANNER_PICTURE_HELP = ("Shown at the right-hand end of the banner at the top of {whose} page. A PNG with a see-through "
                       "background suits it best. Under 2 MB. Only use a picture you have the right to use.")

# The owner's own pictures for a game's icon and a set (catalogue/uploads.py; the owner, 9 Dec 2026: "Could the game
# icons be replaced with the png upload, if we tick a box ... or keep the option to upload an icon file also can we
# override set or collection images with our own uploads too?"). Made the size they are shown when saved.
ICON_PICTURE_HELP = ("A picture for this game's button in the row of games, in place of its line icon. When saved its "
                     "empty edges are trimmed and it is made a small square, the same size as every other game's. A "
                     "PNG with a see-through background suits it best. Under 2 MB. Only use a picture you have the "
                     "right to use.")
ICON_FROM_BANNER_HELP = ("With no icon uploaded above, use the banner picture, made small and square the same way, as "
                         "this game's icon.")
BANNER_COLOURS_HELP = ("The colours the banner at the top of its page runs to. Leave empty to take them from its picture "
                       "(found within the hour). Or type one or two of red, orange, gold, green, teal, blue, purple, "
                       "pink and black, the main one first: \"pink black\". \"orange\" keeps the site's own.")

# "30Th Celebration": a name put in title case somewhere (Python's own title() does it) gives the letters after a number
# a capital. The owner, 17 Dec 2026: "Sort out the big Th on 30th looks crap". Each name is saved as "30th".
ORDINAL_CAPITALS = re.compile(r"(?<=\d)(St|Nd|Rd|Th|ST|ND|RD|TH)\b")


def small_ordinals(name):
    """``name`` with the letters after a number small: "30Th Celebration" -> "30th Celebration"."""
    return ORDINAL_CAPITALS.sub(lambda found: found.group(1).lower(), name or "")


SET_PICTURE_HELP = ("Your own picture or logo for this set, shown in place of a shop's product photo wherever the set "
                    "is shown: its tile in the game's sets, the row of sets, and the top of its page and its game's "
                    "page. It always wins over a downloaded logo. Made smaller when saved. Under 2 MB. Only use a "
                    "picture you have the right to use.")
SET_LOGO_URL_HELP = ("The address of the set's official logo on an approved source (Admin, Logo sources), such as the "
                     "image address copied from a publisher's press site. It is downloaded at night, made a small "
                     "see-through WebP and kept here, and checked again weekly; if the address stops working the last "
                     "good copy stays.")
SET_LOGO_LOCK_HELP = ("Ticked, nothing automatic changes or removes this set's logo: no download, logo pack or review. "
                      "Your own picture above always shows first either way.")


class Game(models.Model):
    name = models.CharField(max_length=80, unique=True)
    short_name = models.CharField(
        max_length=40,
        blank=True,
        help_text="Used where space is tight, for example “Magic”. Optional.",
    )
    slug = models.SlugField(max_length=80, unique=True)
    # No limit on its length (the owner, 9 Dec 2026, who had to cut Sports cards' words to save a picture: "remove the
    # character limit"). The words the site files the game's products by (classify.GAMES) are searched as well,
    # whatever is here (search_words), so cutting this never takes them out of search.
    search_aliases = models.TextField(
        blank=True,
        help_text="Other words people search for, separated by commas. For example: mtg, magic. No limit on length. "
        "The words the site files this game's products by are always searched as well, whatever is here.",
    )
    # The words its products' search text was last built from (catalogue/signals.py refresh_search_words).
    search_words_built = models.TextField(blank=True, editable=False)
    sort_order = models.PositiveSmallIntegerField(
        default=0, help_text="Lower numbers are listed first."
    )
    is_active = models.BooleanField("show on site", default=True)
    banner_picture = models.ImageField(
        upload_to="banners/", blank=True, width_field="banner_width", height_field="banner_height",
        validators=[validate_banner_picture],
        help_text=BANNER_PICTURE_HELP.format(whose="this game's page and each of its sets'") + " A set with its own "
        "picture shows that instead.")
    banner_width = models.PositiveIntegerField(null=True, blank=True, editable=False)
    banner_height = models.PositiveIntegerField(null=True, blank=True, editable=False)
    icon_picture = models.ImageField("icon", upload_to="icons/", blank=True, validators=[validate_banner_picture],
                                     help_text=ICON_PICTURE_HELP)
    icon_from_banner = models.BooleanField("use the banner picture as its icon", default=False,
                                           help_text=ICON_FROM_BANNER_HELP)
    # The banner picture made into an icon (catalogue/uploads.py icon), kept for when icon_from_banner is ticked.
    banner_icon = models.ImageField(upload_to="icons/", blank=True, editable=False)

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        """An icon uploaded is made the small square every icon is; the banner picture is made one too, for the tick
        box, when it is uploaded or the box is ticked before it has one."""
        from django.core.files.base import ContentFile

        from . import uploads

        if self.icon_picture and not getattr(self.icon_picture, "_committed", True):
            self.icon_picture = ContentFile(uploads.icon(uploads.read(self.icon_picture)), name=f"{self.slug}.png")
        fresh_banner = bool(self.banner_picture) and not getattr(self.banner_picture, "_committed", True)
        if not self.banner_picture:
            self.banner_icon = ""
        elif fresh_banner or (self.icon_from_banner and not self.banner_icon):
            self.banner_icon = ContentFile(uploads.icon(uploads.read(self.banner_picture)), name=f"{self.slug}-banner.png")
        if fresh_banner:   # kept the size it is drawn, not the size it was uploaded (uploads.banner)
            self.banner_picture = ContentFile(uploads.banner(uploads.read(self.banner_picture)),
                                              name=uploads.webp_name(self.banner_picture.name))
        super().save(*args, **kwargs)

    def search_words(self):
        """The words a search for this game reads: the owner's (search_aliases), then the words the site files its
        products by (classify.GAMES), each once."""
        from .classify import filing_words

        seen, words = set(), []
        for word in [*self.search_aliases.split(","), *filing_words(self.slug)]:
            word = word.strip()
            if word and word.lower() not in seen:
                seen.add(word.lower())
                words.append(word)
        return words

    def icon_url(self):
        """The address of the game's own icon picture: its upload, else its banner's with the box ticked, else ""
        (the line icon)."""
        if self.icon_picture:
            return self.icon_picture.url
        if self.icon_from_banner and self.banner_icon:
            return self.banner_icon.url
        return ""

    @property
    def display_short(self):
        return self.short_name or self.name

    def get_absolute_url(self):
        return reverse("web:game", args=[self.slug])

    def banner(self):
        """The picture at the end of the game's page's banner: {"url", "width", "height"}, or None."""
        if not self.banner_picture:
            return None
        return {"url": self.banner_picture.url, "width": self.banner_width, "height": self.banner_height}


class ProductSet(models.Model):
    game = models.ForeignKey(Game, on_delete=models.PROTECT, related_name="sets")
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=120)
    code = models.CharField(
        max_length=20,
        blank=True,
        help_text="Set code, for example SV8.5 or OP-10. Optional.",
    )
    release_date = models.DateField(null=True, blank=True)
    release_date_source = models.CharField(
        "date from", max_length=20, blank=True,
        help_text="Where the release date came from: a release source, or owner when it was set here. "
        "A date set here is never changed by a source.",
    )
    not_in_shops = models.BooleanField(
        "not sold in UK shops", default=False,
        help_text="Only sold at events or direct by the publisher, so no UK shop will stock it. Kept off the drop "
        "tracker and Coming soon, and takes no drop reminders.",
    )
    not_in_shops_note = models.CharField(
        "why not in shops", max_length=300, blank=True,
        help_text="Where that was found: a page address or a short note. Claude writes its source here.",
    )
    # When a field its page and its products' pages show was last saved (the sitemap's lastmod). Empty for a
    # set last changed before this was recorded: stamped in save(), not auto_now, which would date every set
    # to the day the field was added.
    updated_at = models.DateTimeField(null=True, blank=True, editable=False)
    # The English set in Cardmarket's catalogue that this set is (catalogue/cardmarket.py top_cards): its top cards
    # are shown on this set's page and its English products' pages. Worked out daily, never typed.
    cardmarket_expansion = models.PositiveIntegerField(
        null=True, blank=True, editable=False,
        help_text="Cardmarket's number for the English set this is, for its top cards. Worked out daily.")
    banner_picture = models.ImageField(
        upload_to="banners/", blank=True, width_field="banner_width", height_field="banner_height",
        validators=[validate_banner_picture],
        help_text=BANNER_PICTURE_HELP.format(whose="this set's") + " Leave empty to show its game's picture.")
    banner_width = models.PositiveIntegerField(null=True, blank=True, editable=False)
    banner_height = models.PositiveIntegerField(null=True, blank=True, editable=False)
    picture = models.ImageField("own picture", upload_to="sets/", blank=True, width_field="picture_width",
                                height_field="picture_height", validators=[validate_banner_picture],
                                help_text=SET_PICTURE_HELP)
    picture_width = models.PositiveIntegerField(null=True, blank=True, editable=False)
    picture_height = models.PositiveIntegerField(null=True, blank=True, editable=False)
    banner_colours = models.CharField(
        "banner colours", max_length=30, blank=True, validators=[set_colours.validate_banner_colours],
        help_text=BANNER_COLOURS_HELP)
    # The colours read from the picture its page shows (catalogue/set_colours.py), and that picture's name or address,
    # so it is read again only when it changes. Hourly, never typed.
    colours_found = models.CharField("colours from its picture", max_length=30, blank=True, editable=False)
    colours_from = models.CharField(max_length=1000, blank=True, editable=False)

    # Its official logo (catalogue/set_logos.py; the owner, 17 Dec 2026: "Redesign RipRaptor's set banners and set
    # thumbnails into a consistent, automatically generated system"): the original as it came and a small see-through
    # WebP made from it, from an approved source only, shown after the owner's own picture.
    class LogoStatus(models.TextChoices):
        NONE = "", "No logo"
        WAITING = "waiting", "Waiting to download"
        READY = "ready", "Logo ready"
        FAILED = "failed", "Last download failed"
        REFUSED = "refused", "Address not on an approved source"

    logo = models.ImageField("logo", upload_to="set_logos/", blank=True, editable=False, width_field="logo_width",
                             height_field="logo_height")
    logo_width = models.PositiveIntegerField(null=True, blank=True, editable=False)
    logo_height = models.PositiveIntegerField(null=True, blank=True, editable=False)
    logo_original = models.FileField("logo as it came", upload_to="set_logos/original/", blank=True, editable=False)
    logo_url = models.URLField("logo address", max_length=1000, blank=True, help_text=SET_LOGO_URL_HELP)
    logo_source = models.CharField("logo source", max_length=80, blank=True, editable=False)
    logo_permission = models.CharField(
        "logo usage permission", max_length=300, blank=True,
        help_text="Who allowed this logo's use on RipRaptor, and on what terms. Filled from its source when empty.")
    logo_status = models.CharField(max_length=10, choices=LogoStatus.choices, blank=True, editable=False)
    logo_error = models.CharField("logo problem", max_length=300, blank=True, editable=False)
    logo_downloaded_at = models.DateTimeField("logo last downloaded", null=True, blank=True, editable=False)
    logo_checked_at = models.DateTimeField("logo last checked", null=True, blank=True, editable=False)
    logo_next_try_at = models.DateTimeField(null=True, blank=True, editable=False)
    logo_failures = models.PositiveSmallIntegerField(default=0, editable=False)
    logo_etag = models.CharField(max_length=200, blank=True, editable=False)
    logo_modified = models.CharField(max_length=100, blank=True, editable=False)
    logo_sha256 = models.CharField(max_length=64, blank=True, editable=False)
    logo_locked = models.BooleanField("keep this logo", default=False, help_text=SET_LOGO_LOCK_HELP)

    class Meta:
        ordering = ["game", F("release_date").desc(nulls_last=True), "name"]
        unique_together = [("game", "slug")]
        verbose_name = "set"

    def __str__(self):
        return self.name

    # Fields the set's page and its products' pages show. Saving one with update_fields moves updated_at;
    # saving only where a date came from does not.
    PAGE_FIELDS = {"game", "name", "slug", "code", "release_date", "not_in_shops", "banner_picture", "picture"}

    def save(self, *args, **kwargs):
        from django.core.files.base import ContentFile

        from . import uploads

        self.name = small_ordinals(self.name)
        fresh_picture = bool(self.picture) and not getattr(self.picture, "_committed", True)
        if fresh_picture:
            data = uploads.smaller(uploads.read(self.picture))
            self.picture = ContentFile(data, name=f"{self.slug}.webp")
            # Its banner takes the new picture's colours now, not in the next hour.
            self.colours_found = " ".join(set_colours.colours_of(data))
        if self.banner_picture and not getattr(self.banner_picture, "_committed", True):
            self.banner_picture = ContentFile(uploads.banner(uploads.read(self.banner_picture)),
                                              name=uploads.webp_name(self.banner_picture.name))
        update_fields = kwargs.get("update_fields")
        if update_fields is None or set(update_fields) & self.PAGE_FIELDS:
            self.updated_at = timezone.now()
            if update_fields is not None:
                kwargs["update_fields"] = [*update_fields, "updated_at"]
        super().save(*args, **kwargs)
        if fresh_picture:
            self.colours_from = self.picture.name[:1000]
            ProductSet.objects.filter(pk=self.pk).update(colours_found=self.colours_found,
                                                         colours_from=self.colours_from)

    def get_absolute_url(self):
        return reverse("web:set", args=[self.game.slug, self.slug])

    def colours(self):
        """Its banner's colours (set_colours.PALETTE), the main one first, at most two: the owner's, else those read
        from its picture, else [] (the site's orange)."""
        return set_colours.parse(self.banner_colours) or set_colours.parse(self.colours_found)

    def shown_logo(self):
        """The set's own artwork for its banner and tiles, in the owner's order (the brief, 17 Dec 2026): the owner's
        own upload, else the logo kept from an approved source; {"url", "width", "height", "own"} or None, when a
        product's photo stands in."""
        if self.picture:
            return {"url": self.picture.url, "width": self.picture_width, "height": self.picture_height, "own": True}
        if self.logo:
            return {"url": self.logo.url, "width": self.logo_width, "height": self.logo_height, "own": False}
        return None

    def banner(self):
        """The picture at the end of its page's banner: {"url", "width", "height"} from its own picture, else its
        game's, else None."""
        if self.banner_picture:
            return {"url": self.banner_picture.url, "width": self.banner_width, "height": self.banner_height}
        return self.game.banner()


def listing_delivered_price(prefix=""):
    """A listing's delivered price worked out as Listing.delivered_price is (price plus delivery), for use in
    an aggregate over ``prefix`` (such as "listings__"). SQLite cannot read a generated column from an index,
    so an aggregate over delivered_price reads every listing row; over price and delivery_cost it is
    answered from the listing_offer index alone. The value is the same."""
    return models.ExpressionWrapper(
        F(f"{prefix}price") + F(f"{prefix}delivery_cost"),
        output_field=models.DecimalField(max_digits=9, decimal_places=2),
    )


class ProductQuerySet(models.QuerySet):
    def active(self):
        return self.filter(is_active=True, game__is_active=True)

    def with_prices(self):
        """Annotate the cheapest current delivered price and stock counts."""
        live = Q(listings__is_active=True, listings__retailer__is_active=True)
        buyable = live & fresh("listings__") & Q(
            listings__availability__in=Listing.BUYABLE,
            listings__sanity__in=Listing.COUNTED,
        )
        known = Q(listings__delivery_known=True)
        unknown = Q(listings__delivery_known=False)
        stocked = buyable & Q(listings__availability=Listing.Availability.IN_STOCK)
        ahead = buyable & Q(listings__availability=Listing.Availability.PREORDER)
        delivered = listing_delivered_price("listings__")
        return self.annotate(
            in_stock_known=Min(delivered, filter=stocked & known),
            in_stock_unknown=Min("listings__price", filter=stocked & unknown),
            preorder_known=Min(delivered, filter=ahead & known),
            preorder_unknown=Min("listings__price", filter=ahead & unknown),
            in_stock_count=Count(
                "listings",
                filter=stocked,
                distinct=True,
            ),
            preorder_count=Count(
                "listings",
                filter=buyable & Q(listings__availability=Listing.Availability.PREORDER),
                distinct=True,
            ),
            listing_count=Count("listings", filter=live, distinct=True),
            # Cheapest delivered price any shop has listed, whether or not it is in stock now, leaving out a
            # price kept out of the comparison.
            last_price=Min(delivered, filter=live & Q(listings__sanity__in=Listing.COUNTED)),
        ).annotate(
            # The cheapest price in stock today; a pre-order's only when no shop has it in stock, as the product
            # page leads (the owner, 14 Nov 2026: "It's showing a reserve price as the lowest not the cheapest
            # available price today. It should"). lowest_known is the cheapest confirmed delivered price of those;
            # lowest_price falls back to the cheapest item price of a shop whose delivery is unknown, shown as "plus
            # delivery". Lists sort on what they show, and the daily record and the Price check use the same price.
            lowest_known=Case(When(in_stock_count__gt=0, then=F("in_stock_known")), default=F("preorder_known"),
                              output_field=models.DecimalField(max_digits=9, decimal_places=2)),
            lowest_price=Case(
                When(in_stock_count__gt=0, then=Coalesce(F("in_stock_known"), F("in_stock_unknown"))),
                default=Coalesce(F("preorder_known"), F("preorder_unknown")),
                output_field=models.DecimalField(max_digits=9, decimal_places=2),
            ),
        )

    def with_release(self):
        return self.annotate(release=Coalesce("release_date", "product_set__release_date"))

    def with_pack_band(self):
        """Annotate ``pack_band_low``: the cheapest tenth of single booster packs' prices in the product's set, else
        in its game (a TypeBand, built nightly by catalogue/sanity.py rebuild_bands), or None with no band. What a
        price a pack is weighed against (catalogue/contents.py believable), in the same query."""
        # A band is unique to its game, type and set, so no order is needed (TypeBand's own would join three tables).
        bands = TypeBand.objects.filter(game=models.OuterRef("game"), product_type=Product.Type.BOOSTER_PACK).order_by()
        low = models.DecimalField(max_digits=9, decimal_places=2)
        return self.annotate(pack_band_low=Coalesce(
            models.Subquery(bands.filter(product_set=models.OuterRef("product_set")).values("p10")[:1], output_field=low),
            models.Subquery(bands.filter(product_set__isnull=True).values("p10")[:1], output_field=low),
            output_field=low,
        ))

    def _with_offer(self, *availability):
        """Products with at least one current, counted offer in ``availability``, as a WHERE test.

        The same listings with_prices counts, so ``in_stock()`` holds exactly where ``in_stock_count >= 1``
        does and ``priced()`` where ``lowest_price`` is not null. A list that keeps only those products
        filters with these first: the database then works out the prices of those products alone, not of
        the whole catalogue before dropping the rest.
        """
        return self.filter(models.Exists(
            Listing.objects.order_by().filter(
                fresh(), product=models.OuterRef("pk"), is_active=True, retailer__is_active=True,
                availability__in=availability, sanity__in=Listing.COUNTED,
            )
        ))

    def in_stock(self):
        """Products a shop has in stock now (in_stock_count >= 1)."""
        return self._with_offer(Listing.Availability.IN_STOCK)

    def priced(self):
        """Products with a current price, in stock or on pre-order (lowest_price is not null)."""
        return self._with_offer(*Listing.BUYABLE)

    def for_lists(self):
        """Everything a product row or tile needs, in one query."""
        return (
            self.active()
            .select_related("game", "product_set")
            .with_prices()
            .with_release()
            .with_pack_band()
        )


class ReadPriority(models.IntegerChoices):
    """How much the background reader favours a shop or a product (catalogue/worker.py), set in Admin. The owner's
    brief of 26 Nov 2026: "product and retailer prioritisation"."""

    HIGH = 3, "High"
    NORMAL = 2, "Normal"
    LOW = 1, "Low"


class Product(models.Model):
    class Type(models.TextChoices):
        BOOSTER_BOX = "booster_box", "Booster box"
        ELITE_TRAINER_BOX = "elite_trainer_box", "Elite Trainer Box"
        BUNDLE = "bundle", "Bundle"
        COLLECTION_BOX = "collection_box", "Collection box"
        DECK = "deck", "Deck"
        TIN = "tin", "Tin"
        BOOSTER_PACK = "booster_pack", "Booster pack"
        GIFT_SET = "gift_set", "Gift set"
        COLLECTOR_BOOSTER_BOX = "collector_booster_box", "Collector booster box"
        COLLECTOR_BOOSTER_PACK = "collector_booster_pack", "Collector booster pack"
        OTHER = "other", "Other"

    game = models.ForeignKey(Game, on_delete=models.PROTECT, related_name="products")
    product_set = models.ForeignKey(
        ProductSet,
        on_delete=models.PROTECT,
        related_name="products",
        null=True,
        blank=True,
        verbose_name="set",
    )
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True)
    product_type = models.CharField(max_length=30, choices=Type.choices, db_index=True)
    image = models.ImageField(
        upload_to="products/",
        blank=True,
        help_text="Square or portrait image on a plain background works best. "
        "Without one, an outline of the product type is shown.",
    )
    image_url = models.URLField(
        "image from a retailer feed",
        max_length=1000,
        blank=True,
        help_text="Filled in by price imports when no image has been uploaded. An uploaded "
        "image always takes priority.",
    )
    # The picture check (catalogue/pictures.py): when the shop's picture was last looked at, and the last address
    # found gone, which no read puts back.
    image_checked_at = models.DateTimeField("picture checked", null=True, blank=True, editable=False)
    image_failed = models.URLField("picture found gone", max_length=1000, blank=True, editable=False)
    # Shops' pictures of it the owner said are no good (catalogue/pictures.py refuse), an address a line: a photo of
    # the shipping carton, say. No read and no picture check gives the product one of them again.
    image_refused = models.TextField("pictures refused", blank=True, editable=False)
    ean = models.CharField("barcode", max_length=20, blank=True, db_index=True)
    amazon_asin = models.CharField(
        "Amazon product id", max_length=20, blank=True,
        help_text="Found by the Amazon import. Clear it to make the import look again.",
    )
    amazon_checked_at = models.DateTimeField(null=True, blank=True, editable=False)
    ebay_checked_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Which of the eBay searches for this product found it last time ("gtin" or the words), tried first next time,
    # so a product searched every few hours costs one search rather than two or three (ebay.search_order).
    ebay_query = models.CharField(max_length=120, blank=True, editable=False)
    # When the stockist finder (catalogue/finder.py) last looked for this product at the other shops.
    finder_checked_at = models.DateTimeField(null=True, blank=True, editable=False, db_index=True)
    release_date = models.DateField(
        null=True, blank=True, help_text="Leave empty to use the set's release date."
    )
    is_active = models.BooleanField("show on site", default=True)
    check_priority = models.PositiveSmallIntegerField(
        "stock check priority", choices=ReadPriority.choices, default=ReadPriority.NORMAL,
        help_text="High: each shop's listing of it is checked every 10 minutes, as the most popular products are. "
        "Normal: as often as its popularity says. Low: only when its shops are read in full, never on its own.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    search_text = models.TextField(editable=False, blank=True)
    # Worked out from the name and the set whenever the product is saved (catalogue/languages.py). To
    # correct it, put the language in the name, for example "(Japanese)".
    language = models.CharField(max_length=7, blank=True, editable=False, db_index=True, help_text="Blank for English.")
    # Which sport a sports card product is of (catalogue/sports.py sport_of), kept from its name on every save so the
    # Sports list can be narrowed to one. Blank for every other game.
    sport = models.CharField(max_length=20, blank=True, editable=False, db_index=True,
                             help_text="For sports cards: the sport. Blank for every other game.")
    # Who made a sports card product and what it is sold as (sports.maker_of, format_of), for the Sports list's
    # Maker and Box filters. Blank for every other game, and where its name does not say.
    maker = models.CharField(max_length=30, blank=True, editable=False, db_index=True,
                             help_text="For sports cards: the maker, such as Topps or Panini.")
    sports_format = models.CharField("sold as", max_length=20, blank=True, editable=False, db_index=True,
                                     help_text="For sports cards: hobby box, blaster box, tin and so on.")
    # The Price check's band for the cheapest delivered price now (catalogue/fair_price.py: 5 lowest yet to 1 high),
    # and what it rests on, kept by fair_price.refresh_bands each hour so lists can sort by it and show it at no
    # cost. Empty while there is no verdict. The product page works its own out fresh.
    price_band = models.PositiveSmallIntegerField("Price check", null=True, blank=True, editable=False)
    price_basis = models.CharField("Price check from", max_length=6, blank=True, editable=False,
                                   help_text="record (our own daily prices), market (Cardmarket) or both.")
    # The recommended retail price. The owner's, typed in Admin, always wins; without it, the RRP UK shops give
    # for it (Listing.list_price) when at least fair_price.RRP_SHOPS of them give the same one, kept each hour by
    # fair_price.refresh_bands with how many do. The Price check never lets a price far over it look fair.
    rrp = models.DecimalField(
        "RRP", max_digits=8, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0.01"))],
        help_text="The recommended retail price, if you know it. It always wins over the RRP UK shops give. "
        "Leave empty to use theirs.",
    )
    rrp_note = models.CharField(
        "where that RRP is from", max_length=120, blank=True,
        help_text="Where you found the RRP you typed, for example “The publisher's price list, December 2026”. Shown "
        "in the Fair-Price Index, which says where each RRP comes from.")
    shop_rrp = models.DecimalField("RRP UK shops give", max_digits=8, decimal_places=2, null=True, blank=True,
                                   editable=False)
    shop_rrp_shops = models.PositiveSmallIntegerField("shops giving that RRP", null=True, blank=True, editable=False)
    # The RRP Claude found on the web for it (catalogue/rrp_finder.py), only where neither of the two above is known:
    # a page of the publisher or of a UK shop the owner added, whose quoted words give the price as the RRP. Used
    # after the owner's and the shops'. Undo on Things to check clears it for good.
    found_rrp = models.DecimalField("RRP Claude found", max_digits=8, decimal_places=2, null=True, blank=True,
                                    editable=False)
    found_rrp_source = models.CharField("where Claude found the RRP", max_length=120, blank=True, editable=False)
    found_rrp_url = models.URLField("the page that gives it", max_length=500, blank=True, editable=False)
    found_rrp_at = models.DateTimeField("when Claude found it", null=True, blank=True, editable=False)
    # What is inside (catalogue/contents.py): the owner's figures win over the ones the shops' descriptions agree on,
    # which refresh_contents keeps each hour.
    packs = models.PositiveSmallIntegerField(
        "packs inside", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(500)],
        help_text="How many packs it holds, if you know it. It always wins over what the shops' descriptions say. "
        "Leave empty to use theirs.",
    )
    cards_per_pack = models.PositiveSmallIntegerField(
        "cards in each pack", null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="If you know it. It always wins over what the shops' descriptions say. Leave empty to use theirs.",
    )
    packs_found = models.PositiveSmallIntegerField("packs the shops give", null=True, blank=True, editable=False)
    cards_found = models.PositiveSmallIntegerField("cards a pack the shops give", null=True, blank=True, editable=False)

    objects = ProductQuerySet.as_manager()

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def clean(self):
        if self.product_set_id and self.game_id and self.product_set.game_id != self.game_id:
            raise ValidationError({"product_set": "This set belongs to a different game."})

    # Fields the product page shows. Saving one moves updated_at, the time the page's own content last changed
    # (the sitemap's lastmod with its listings' changed_at); saving only the record of a lookup does not.
    PAGE_FIELDS = {"name", "game", "product_set", "product_type", "image", "image_url", "ean", "release_date"}

    def save(self, *args, **kwargs):
        self.name = small_ordinals(self.name)
        if not self.slug:
            self.slug = slugify(self.name)[:220]
        self.language = product_language(self)
        is_sports = bool(self.game_id) and self.game.slug == SPORTS_GAME
        self.sport, self.maker, self.sports_format = described(self.name) if is_sports else ("", "", "")
        self.search_text = build_search_text(self)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            fields = set(update_fields) | {"search_text", "language", "sport", "maker", "sports_format"}
            if fields & self.PAGE_FIELDS:
                fields.add("updated_at")
            kwargs["update_fields"] = list(fields)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        """/games/<game>/<kind>/<product>/ (catalogue/product_urls.py), built with no query."""
        from .product_urls import product_path

        return product_path(self)

    @property
    def type_name(self):
        """The product type in the words this game's players use."""
        from .types import product_label

        return product_label(self.game.slug, self.product_type, self.name)

    @property
    def price_check(self):
        """The stored Price check (price_band) as a fair_price.Verdict, for its key and signal bars, or None."""
        if not self.price_band:
            return None
        from .fair_price import Verdict

        return Verdict(self.price_band, None)

    @property
    def dear(self):
        """The stored Price check calls the cheapest price dearer than usual (Above average or High price), so the
        product is never a deal on any list, whatever the next shop charges. The owner, 6 Nov 2026, after a box on
        Today's best deals opened to a High price chip: "what am I supposed to believe?"."""
        from .fair_price import ABOVE

        return bool(self.price_band) and self.price_band <= ABOVE

    @property
    def packs_inside(self):
        """How many packs it holds: the owner's figure, else the one the shops agree on, else None. A display of
        several tins or bundles has only the owner's total (contents.verified_packs): its shops give one unit's."""
        from .contents import verified_packs

        return verified_packs(self.name, self.packs, self.packs_found)

    @property
    def cards_inside(self):
        """How many cards each pack holds: the owner's figure, else the one the shops agree on, else None."""
        return self.cards_per_pack or self.cards_found

    @property
    def contents_from_shops(self):
        """True when what the page says is inside rests on the shops' descriptions rather than the owner's figures."""
        return bool((self.packs_inside and not self.packs) or (self.cards_inside and not self.cards_per_pack))

    @property
    def rrp_now(self):
        """(RRP, how many UK shops give it) the Price check measures against: the owner's with no count, else the
        one UK shops agree on as kept each hour, else the one Claude found with no count, else None."""
        if self.rrp:
            return self.rrp, None
        if self.shop_rrp:
            return self.shop_rrp, self.shop_rrp_shops
        if self.found_rrp:
            return self.found_rrp, None
        return None

    @property
    def rrp_from(self):
        """Where the RRP rrp_now gives comes from, for the line under the price: ("owner", ""), ("shops", count),
        ("found", the site's name), or None without one."""
        if self.rrp:
            return "owner", ""
        if self.shop_rrp:
            return "shops", self.shop_rrp_shops
        if self.found_rrp:
            return "found", self.found_rrp_source
        return None

    @property
    def card_check(self):
        """The Price check a product card shows: the stored one, unless the card leads with another price than the
        one it was worked out on (web.views.in_stock_offers marks that ``narrowed``). The same for every shop, whether
        or not it pays a commission, as on the product page."""
        if getattr(self, "narrowed", False):
            return None
        return self.price_check

    @property
    def language_name(self):
        """The product's language when it is not English ("Japanese"), else ""."""
        from .languages import name

        return name(self.language) if self.language else ""

    @property
    def image_src(self):
        """Address of the best image we have, or an empty string."""
        if self.image:
            return self.image.url
        return self.image_url

    def pictures_not_to_use(self):
        """The shop picture addresses this product must not be given: the one found gone and those the owner
        refused."""
        return {self.image_failed, *self.image_refused.split()} - {""}

    @property
    def effective_release_date(self):
        if self.release_date:
            return self.release_date
        return self.product_set.release_date if self.product_set else None

    def drops_on(self, today=None):
        """Its day when that is still to come (dropping soon), else None. A list's product reads the day for_lists
        worked out (``release``), with no query of its own."""
        today = today or timezone.localdate()
        day = self.release if hasattr(self, "release") else self.effective_release_date
        return day if day and day > today else None

    @property
    def dropping_on(self):
        """drops_on(today), for a template."""
        return self.drops_on()


class Retailer(models.Model):
    name = models.CharField(max_length=120, unique=True)
    slug = models.SlugField(max_length=120, unique=True)
    website = models.URLField()
    affiliate_url_template = models.CharField(
        "affiliate link format",
        max_length=500,
        blank=True,
        help_text="Leave empty to link straight to the retailer. Otherwise put {url} "
        "where the product link goes, for example "
        "https://network.example/click?id=123&url={url}. The link is encoded for you. Add {click} where the "
        "network takes your own reference (Awin: &clickref={click}) and its sales report then names the click, "
        "so each sale can be matched to its product and game on the dashboard.",
    )
    delivery_note = models.CharField(
        max_length=120,
        blank=True,
        help_text="Shown on the how it works page, for example “Free delivery over £50”.",
    )
    delivery_cost = models.DecimalField(
        "standard delivery",
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        default=None,
        help_text="Charge to deliver one item to a UK address. Used for imported prices. 0 for free delivery. "
        "Leave empty when not known: prices then show as plus delivery and never count as the cheapest delivered.",
    )
    delivery_cost_up_to = models.DecimalField(
        "standard charge only up to",
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="When the standard charge is only known for orders under a value (larger orders cost an "
        "unpublished amount), that value. Items above it show as plus delivery. Leave empty otherwise.",
    )
    free_delivery_over = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Orders of this value or more are delivered free. Leave empty if never.",
    )
    # A discount code the shop gave for RipRaptor shoppers, shown beside its prices (never taken off them: a code's
    # terms, such as a first order only, are the shop's to apply). The owner, 11 Nov 2026, adding Topaz Cards with
    # RIPRAPTOR5: "include compatability for discount codes".
    discount_code = models.CharField(
        max_length=40, blank=True,
        help_text="A code the shop gave for RipRaptor shoppers, shown beside its prices, for example RIPRAPTOR5. "
                  "To stop showing one, set its last day below rather than emptying it: a code the shop list sets "
                  "comes back when emptied.")
    discount_terms = models.CharField(
        max_length=120, blank=True,
        help_text="What the code gives, as the shop puts it, for example “5% off your first order”. Shown after the "
                  "code.")
    discount_ends = models.DateField(
        null=True, blank=True,
        help_text="The last day the code works, if the shop gave one. It disappears from the site after that day.")

    class Trust(models.TextChoices):
        """The owner's label for a shop (trust), from its public record."""
        CHECKED = "checked", "Checked"
        NEW = "new", "New, not yet checked"
        CAUTION = "caution", "Caution"

    class Source(models.TextChoices):
        MANUAL = "manual", "Entered by hand"
        SHOPIFY = "shopify", "Shopify store"
        FEED = "feed", "Product feed (CSV or Google Shopping XML)"
        AMAZON = "amazon", "Amazon (Product Advertising API)"
        EBAY = "ebay", "eBay (Browse API)"
        WEBSITE = "website", "Website (sitemap and product pages)"

    source_type = models.CharField(
        "price source", max_length=20, choices=Source.choices, default=Source.MANUAL
    )
    source_url = models.URLField(
        "source address",
        max_length=500,
        blank=True,
        help_text="Shopify: the shop address, for example https://shop.example/. "
        "Feed: the CSV or Google Shopping XML address. Website: the shop address; product pages are found through "
        "its sitemap and read for schema.org product data. Leave empty for a local file "
        "passed to import_prices.",
    )
    # A product feed the shop has approved for us (importers.read_offers): read instead of the shop's own pages, and
    # its pages are then never checked one by one. The owner, 14 Dec 2026: "Support retailer-approved alternative
    # product feeds".
    feed_url = models.URLField(
        "approved product feed",
        max_length=500,
        blank=True,
        help_text="A product feed the shop has approved for us (CSV with Google Merchant or Awin columns, or Google "
        "Shopping XML). When set, the shop is read from it instead of its own pages, and its pages are not checked one "
        "by one. Leave empty to read the shop as usual.",
    )
    feed_note = models.CharField(
        "feed approved by",
        max_length=200,
        blank=True,
        help_text="Who at the shop approved the feed, and when, so it is clear why it is read.",
    )
    # The shop's own wait between requests (shop_limits.pace), for a shop that asked for one.
    request_gap_seconds = models.DecimalField(
        "wait between requests (seconds)",
        max_digits=4,
        decimal_places=1,
        default=Decimal("0"),
        validators=[MinValueValidator(Decimal("0")), MaxValueValidator(Decimal("60"))],
        help_text="Every request to this shop waits at least this long after the last one began. 0: the usual for its "
        "kind (a Shopify shop, one a second). Set more for a shop that asked us to go slower.",
    )
    # A shop whose robots.txt asks robots to stay out, and whose owner told us in words that we may read it
    # (catalogue/robots.py permitted). Who and when is written down, so it is clear why it is read.
    read_permission = models.CharField(
        "permission to read it, given by",
        max_length=200,
        blank=True,
        help_text="Only for a shop whose robots.txt asks robots to stay out and who has told you RipRaptor may read its "
        "prices: who said so, and when. While anything is written here its robots.txt no longer stops us; then tap Read "
        "now on Crawl health. Empty: its robots.txt is obeyed.",
    )
    collection = models.CharField(
        "Shopify collections",
        max_length=300,
        blank=True,
        help_text="Shopify only: read these collections instead of the whole shop, their handles separated by "
        "spaces, for example trading-card-games football for a board game shop with card sections. The shop's "
        "newest products are read too, and any of them that are our kind of product but sit outside these "
        "collections are kept below and read from then on.",
    )
    default_game = models.ForeignKey(
        Game,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="game when the name does not say",
        help_text="For a shop that sells one game and leaves it out of its product names, as Clifford TCG's "
        "\"Surging Sparks Booster Box\" does: a product whose name, type and tags name no game is read as this "
        "game's. Leave blank for a shop that sells more than one game.",
    )
    # A Shopify shop with more products than Shopify lists (25,000, the newest first) is read from its sealed sections
    # instead, picked by the reader from the shop's own collection list (importers.sealed_sections). The owner, 23 Nov
    # 2026, of twelve card shops whose older sealed stock was never seen: "Read their sealed sections".
    auto_collection = models.TextField(
        "sealed sections picked by the reader",
        blank=True,
        help_text="Shopify only, filled in by reads: for a shop with more than 25,000 products, which Shopify will "
        "not list in full, the sealed sections the reader found in the shop's collection list (booster boxes, elite "
        "trainer boxes, bundles, tins, pre-orders and so on), read instead of the whole shop with its newest "
        "products. Picked again every week. Shopify collections above, when set, are read instead. Empty it to "
        "have them picked again at the next read.",
    )
    auto_collection_at = models.DateTimeField("sealed sections picked", null=True, blank=True)
    extra_products = models.TextField(
        "products read one by one",
        blank=True,
        help_text="Filled in by reads: our kind of products the shop listed outside the collections above, one "
        "product handle a line. Each is read on its own every time the shop is read; one the shop deletes, or "
        "that later appears in a collection, drops off by itself.",
    )
    session_url = models.URLField(
        "visit first",
        max_length=500,
        blank=True,
        help_text="An address the importer opens before reading product pages, keeping the cookies it "
        "sets. For a shop that shows each visitor their own currency, this is its link to switch "
        "to pounds, for example https://shop.example/changecurrency/3?returnUrl=%2F.",
    )
    is_active = models.BooleanField("show on site", default=True)

    # The shop check: the owner's own label for the shop, from its public record, confirmed by him on the Shop check
    # page in Admin (web/shop_check.py) from what a search for the shop turned up (ShopCheck holds that). The owner,
    # 27 Nov 2026, told a shop leading the deals was badly reviewed: "it just opens a question about giving the user
    # a bit more confidence in what they're buying and what shop they're buying from". Empty until he confirms one:
    # a label is a statement about a business, so none is ever set by a program.
    trust = models.CharField(
        "shop check", max_length=10, blank=True, default="", choices=Trust.choices,
        help_text="Your label for this shop from its public record. Set on the Shop check page.")
    trust_note = models.CharField(
        "shop check: the reason", max_length=200, blank=True,
        help_text="One factual sentence a shopper could read, for example “Mostly positive public reviews over "
                  "several years.”")
    trust_on = models.DateField("shop check: confirmed on", null=True, blank=True)
    reviews_url = models.URLField(
        "public reviews", max_length=300, blank=True,
        help_text="This shop's page on an independent review site, for a shopper to read the reviews there.")

    # When and how often the shop is read. The hourly import and the background reader follow the same rules.
    read_every_minutes = models.PositiveIntegerField(
        "read every (minutes)",
        default=60,
        help_text="How often to read this shop's prices. Crawler settings says how long any shop may go unread (an "
        "hour unless changed there): a longer setting here counts as that. A shop that takes a long time to read is "
        "read less often: never more than a third of the time.",
    )
    read_priority = models.PositiveSmallIntegerField(
        "reading priority", choices=ReadPriority.choices, default=ReadPriority.NORMAL,
        help_text="When several shops are due at once, High ones are read first and Low ones last, and their single "
        "listings are checked in the same order. eBay's hourly search always goes first.",
    )
    next_read_at = models.DateTimeField("next read", null=True, blank=True, db_index=True)
    # Whether the last read that worked found the shop quiet (is_quiet), so its next read was set by Crawler settings'
    # quiet interval. The Crawl health page judges the shop against that interval.
    read_quiet = models.BooleanField("read as a quiet shop", default=False, editable=False)
    last_read_seconds = models.PositiveIntegerField("last read took (seconds)", null=True, blank=True)
    last_ok_at = models.DateTimeField("last read that worked", null=True, blank=True)
    last_error = models.CharField(max_length=300, blank=True)
    error_streak = models.PositiveSmallIntegerField("failed reads in a row", default=0)
    backoff_until = models.DateTimeField("waiting after errors until", null=True, blank=True)
    # When the failed reads that have not yet been followed by a good one began, so the owner can be told
    # once a shop has kept failing for a day. Cleared by a read that works.
    failing_since = models.DateTimeField("failing since", null=True, blank=True)
    reading_paused = models.BooleanField("reading paused", default=False)
    paused_note = models.CharField(
        "why reading is paused",
        max_length=300,
        blank=True,
        help_text="Why the shop's reading was paused for you, when it was not paused here: kept after it is unpaused, "
        "so it is never paused again for the same reason.",
    )
    # Set aside on Crawl health (ShopNote): why the owner stopped reading a shop that went quiet, with when. The
    # owner, 14 Dec 2026: "click a drop down which is like temporarily closed ... family emergency, or bot blocked ...
    # website closed down. So we've got a reason and a timestamp". Empty while the shop is read as usual.
    aside_reason = models.CharField("set aside because", max_length=20, blank=True, editable=False)
    aside_note = models.CharField("set aside: note", max_length=200, blank=True, editable=False)
    aside_at = models.DateTimeField("set aside on", null=True, blank=True, editable=False)
    # The pre-order pulse (importers.poll_collections): when the shop's collection list was last looked at,
    # and whether it has one. A Shopify shop without /collections.json is looked at once a week.
    collections_polled_at = models.DateTimeField("collections last looked at", null=True, blank=True)
    collections_ok = models.BooleanField("has a collection list", null=True, blank=True)
    # The stockist finder asks a Shopify shop's /search/suggest.json. A shop that answers it with a 404 or
    # something that is not JSON is not asked again for a week; its last full read is still searched.
    suggest_ok = models.BooleanField("search answers", default=True)
    suggest_failed_at = models.DateTimeField("search last failed", null=True, blank=True)
    # When the shop was found closed behind its password page (closed_for_now); cleared by a read that works. While
    # set, its prices are not shown (fresh), and their stock is left as it was: a read that failed never takes
    # anything out of stock (the owner, 14 Dec 2026: "Never mark products as out of stock following an unsuccessful
    # import").
    closed_since = models.DateTimeField("closed since", null=True, blank=True, editable=False)

    # A failed read waits 5 minutes, then 10, 20 and so on up to 6 hours. A shop that says it is being
    # asked too often (HTTP 429) waits at least 30 minutes at once.
    BACKOFF_FIRST = timedelta(minutes=5)
    BACKOFF_LONGEST = timedelta(hours=6)
    BACKOFF_TOO_MANY = timedelta(minutes=30)
    # A shop closed behind its password page is looked at again a day later (closed_for_now).
    # Amazon refuses its price data to an Associates account below its sales bar, "AssociateNotEligible" (10 qualified
    # sales in the last 30 days, Amazon's Creators API documents say): asked again this much later, and not counted as
    # failing (waiting_for_access). The owner, 25 Nov 2026, of the red line it made: "Amazon still failing"; then "can
    # change to 3 hours checks please" (it was 6). The owner is emailed when the wait ends (notify.amazon_open).
    ACCESS_WAIT = timedelta(hours=3)
    NOT_ELIGIBLE = "AssociateNotEligible"
    CLOSED_WAIT = timedelta(hours=24)
    # A shop whose robots.txt asks us not to read its products is looked at again this much later (robots_refused),
    # when its robots.txt is read afresh (robots.KEEP).
    ROBOTS_WAIT = timedelta(hours=24)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @classmethod
    def due(cls, now=None, next_by=None):
        """Shops whose next read has come and that are not waiting after errors or paused.

        ``next_by`` lets a caller that runs on a fixed clock take a shop whose next read is a little
        ahead of ``now``. It never shortens a wait after errors, which is always judged at ``now``.
        Marketplaces come first (they have a daily allowance), then the shop waiting longest, shops never
        read before any other, then by name.
        """
        now = now or timezone.now()
        next_by = max(next_by or now, now)
        return (
            cls.objects.filter(is_active=True, reading_paused=False)
            .exclude(source_type=cls.Source.MANUAL)
            .filter(Q(next_read_at__isnull=True) | Q(next_read_at__lte=next_by))
            .filter(Q(backoff_until__isnull=True) | Q(backoff_until__lte=now))
            .alias(
                marketplace=models.Case(
                    models.When(source_type__in=[cls.Source.EBAY, cls.Source.AMAZON], then=0),
                    default=1,
                    output_field=models.IntegerField(),
                )
            )
            .order_by("marketplace", F("next_read_at").asc(nulls_first=True), "name")
        )

    # The pre-order pulse looks at a Shopify shop's collection list this often, or once a week when the
    # shop has none: one small request per shop is the cheapest early sign of a new pre-order.
    PULSE_EVERY = timedelta(minutes=15)
    PULSE_WITHOUT_COLLECTIONS = timedelta(days=7)

    @classmethod
    def pulse_due(cls, now=None):
        """Shopify shops whose collection list is due a look: not paused, not waiting after errors, never
        looked at first, then the one waiting longest."""
        now = now or timezone.now()
        return (
            cls.objects.filter(is_active=True, reading_paused=False, source_type=cls.Source.SHOPIFY)
            .exclude(source_url="")
            # A shop read from the feed it approved is not looked at page by page (importers.reads_feed).
            .filter(feed_url="")
            .filter(Q(backoff_until__isnull=True) | Q(backoff_until__lte=now))
            .filter(
                Q(collections_polled_at__isnull=True)
                | Q(collections_polled_at__lte=now - cls.PULSE_EVERY) & ~Q(collections_ok=False)
                | Q(collections_polled_at__lte=now - cls.PULSE_WITHOUT_COLLECTIONS, collections_ok=False)
            )
            .order_by(F("collections_polled_at").asc(nulls_first=True), "name")
        )

    # Every shop is read at least this often unless Crawler settings says otherwise (the owner, 24 Nov 2026: "all
    # stores must update at least every hour").
    READ_AT_LEAST_EVERY = 60

    def clean(self):
        from . import opt_out

        host = opt_out.covers(self.website, self.source_url) if self.is_active else ""
        if host:
            raise ValidationError({"is_active": f"{host} asked not to be on RipRaptor, so it cannot be switched on. If "
                                                "it has asked to come back, say so under Shops that asked to stay off."})

    def save(self, *args, **kwargs):
        """A shop that asked not to be on RipRaptor is never switched on, whatever saves it (catalogue/opt_out.py)."""
        from . import opt_out

        if self.is_active and opt_out.covers(self.website, self.source_url):
            self.is_active = False
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "is_active"}
        super().save(*args, **kwargs)

    def read_every(self, longest):
        """How often the shop is read with ``longest`` as Crawler settings' longest gap (none when 0): its setting, never
        longer. For a list of shops, read the settings once and ask each shop this."""
        own = self.read_every_minutes or self.READ_AT_LEAST_EVERY
        return min(own, longest) if longest else own

    @property
    def every_minutes(self):
        """How often the shop is read (read_every with the settings now). One query."""
        return self.read_every(CrawlerSettings.current().read_at_least_every_minutes)

    def shown_every(self, controls):
        """How often the shop is being read, for the Crawl health page, with ``controls`` the Crawler settings: the
        quiet interval while its last read found it quiet (read_quiet), else read_every."""
        minutes = self.read_every(controls.read_at_least_every_minutes)
        quiet = controls.quiet_read_every_minutes
        return quiet if self.read_quiet and quiet > minutes else minutes

    # A quiet shop (is_quiet): none of its prices or stock changed in QUIET_AFTER, and nobody was shown its price
    # first on a product page or went to it from RipRaptor in LOOKED_AT_WITHIN. The owner, 11 Dec 2026, with shops 4
    # hours behind because a round of every shop took far longer than the hour: busy shops and the ones people look at
    # every 45 to 60 minutes, quiet ones less often, never less than every 3 hours (CrawlerSettings).
    QUIET_AFTER = timedelta(hours=6)
    LOOKED_AT_WITHIN = timedelta(days=2)

    def is_quiet(self, now):
        """Whether nothing says this shop needs reading often (QUIET_AFTER, LOOKED_AT_WITHIN). Never for a High priority
        shop, eBay or Amazon, or a shop with no listings on the site yet (a new one). At most four small queries."""
        if self.read_priority == ReadPriority.HIGH or self.source_type in (self.Source.EBAY, self.Source.AMAZON):
            return False
        listings = Listing.objects.filter(retailer=self, is_active=True)
        if not listings.exists() or listings.filter(changed_at__gte=now - self.QUIET_AFTER).exists():
            return False
        since = now - self.LOOKED_AT_WITHIN
        if OutboundClick.objects.people().filter(retailer=self, created_at__gte=since).exists():
            return False
        return not DailyPageView.objects.filter(kind=DailyPageView.Kind.LEAD, date__gte=since.date(),
                                                key__startswith=f"{self.pk}:").exists()

    def read_minutes(self, now):
        """(minutes, quiet): how long after a read at ``now`` the next comes, and whether that is the quiet interval.

        The shop's own setting, never longer than Crawler settings' longest gap. A quiet shop (is_quiet) is read every
        Crawler settings' quiet minutes instead, when that is longer. A drop day (WorkerState.fast_until, the Crawl
        health page) reads every shop at least every fast minutes, quiet or not, while it lasts.
        """
        controls = CrawlerSettings.current()
        minutes = self.read_every(controls.read_at_least_every_minutes)
        fast = WorkerState.fast_read_minutes(now)
        if fast:
            return min(minutes, fast), False
        quiet = controls.quiet_read_every_minutes
        if quiet > minutes and self.is_quiet(now):
            return quiet, True
        return minutes, False

    def cadence_for(self, finished, seconds, since=None, minutes=None):
        """When to read next after a read that ended at ``finished`` and took ``seconds``.

        ``minutes`` (read_minutes when not given), counted from ``since`` (the start of the run the read belonged to,
        so a shop read late in an hourly run is still due at the next one) or from ``finished``. Never sooner than three
        times the read time after it ended, so a slow shop is never being read more than a third of the time.
        """
        if minutes is None:
            minutes = self.read_minutes(finished)[0]
        interval = (since or finished) + timedelta(minutes=minutes)
        return max(interval, finished + timedelta(minutes=3 * (seconds or 0) / 60))

    def read_ok(self, now, seconds, ok_at=None, since=None):
        """Record a read that worked: errors forgotten, next read set by the cadence."""
        self.error_streak = 0
        self.backoff_until = None
        self.failing_since = None
        self.closed_since = None
        self.last_error = ""
        self.last_ok_at = ok_at or now
        self.last_read_seconds = int(seconds)
        minutes, self.read_quiet = self.read_minutes(now)
        self.next_read_at = self.cadence_for(now, seconds, since=since, minutes=minutes)
        self.save(update_fields=[
            "error_streak", "backoff_until", "failing_since", "closed_since", "last_error", "last_ok_at",
            "last_read_seconds", "next_read_at", "read_quiet",
        ])

    def closed_for_now(self, now, error):
        """Record a shop closed behind its password page (importers.SHOP_CLOSED): read again CLOSED_WAIT later, its
        pre-orders and single listings left alone until then, and not counted as failing, so the owner is not told
        each day of a shop that has simply shut. A read that works clears it."""
        self.backoff_until = self.next_read_at = now + self.CLOSED_WAIT
        self.error_streak = 0
        self.failing_since = None
        self.closed_since = self.closed_since or now
        self.last_error = error[:300]
        self.save(update_fields=["backoff_until", "next_read_at", "error_streak", "failing_since", "closed_since",
                                 "last_error"])

    def robots_refused(self, now, error):
        """Record a shop whose robots.txt asks us not to read its products (importers.RobotsRefused): nothing is asked
        of it until its robots.txt is looked at again ROBOTS_WAIT later. Not counted as failing: nothing is broken, on
        either side. A read that works clears it."""
        self.backoff_until = self.next_read_at = now + self.ROBOTS_WAIT
        self.error_streak = 0
        self.failing_since = None
        self.last_error = error[:300]
        self.save(update_fields=["backoff_until", "next_read_at", "error_streak", "failing_since", "last_error"])

    @property
    def awaiting_access(self):
        """True while Amazon's last word was that this account may not have its price data yet (NOT_ELIGIBLE)."""
        return self.source_type == self.Source.AMAZON and self.NOT_ELIGIBLE in (self.last_error or "")

    def waiting_for_access(self, now, error):
        """Record Amazon's refusal to an account below its sales bar: asked again ACCESS_WAIT later, not counted as
        failing, so neither Crawl health nor the owner's phone calls it a fault. A read that works clears it."""
        self.backoff_until = self.next_read_at = now + self.ACCESS_WAIT
        self.error_streak = 0
        self.failing_since = None
        self.last_error = error[:300]
        self.save(update_fields=["backoff_until", "next_read_at", "error_streak", "failing_since", "last_error"])

    def read_failed(self, now, status=None, error=""):
        """Record a failed read and wait longer after each one in a row. A cooldown the shop is already in (a 429 or
        403 seen during the read, shop_limits.start) is never shortened."""
        self.error_streak = min(self.error_streak + 1, 32767)
        wait = min(self.BACKOFF_FIRST * 2 ** min(self.error_streak - 1, 20), self.BACKOFF_LONGEST)
        if status == 429:
            wait = max(wait, self.BACKOFF_TOO_MANY)
        until = now + wait
        if self.pk is not None:
            kept = type(self).objects.filter(pk=self.pk).values_list("backoff_until", flat=True).first()
            if kept is not None and kept > until:
                until = kept
        self.backoff_until = until
        if self.failing_since is None:
            self.failing_since = now
        if error:
            self.last_error = error[:300]
        self.save(update_fields=["error_streak", "backoff_until", "failing_since", "last_error"])

    @property
    def shop_mark(self):
        """The owner's label as a visitor is shown it where this shop sells from: "checked" or "caution". "" for a
        shop with no label and for one not yet checked: until someone has looked, the site says nothing."""
        return self.trust if self.trust in (self.Trust.CHECKED, self.Trust.CAUTION) else ""

    @property
    def held_back(self):
        """True for a shop the owner marked Caution. Its prices are still listed and compared, with the label beside
        them, but a product it is cheapest for is never put forward as a deal (offers.Summary.held_back)."""
        return self.trust == self.Trust.CAUTION

    @property
    def discount(self):
        """(code, terms) to show beside the shop's prices now, or None: no code, or one past its last day."""
        if not self.discount_code or (self.discount_ends and self.discount_ends < timezone.localdate()):
            return None
        return self.discount_code, self.discount_terms

    def delivery_for(self, price):
        """Delivery charge for one item at ``price`` under this retailer's rules, or None when not known.

        Never guessed: a missing charge is unknown, not free.
        """
        if self.free_delivery_over is not None and price >= self.free_delivery_over:
            return Decimal("0.00")
        if self.delivery_cost_up_to is not None and price > self.delivery_cost_up_to:
            return None
        return self.delivery_cost

    @property
    def domain(self):
        host = urlparse(self.website).netloc
        return host.removeprefix("www.")

    @property
    def pays_commission(self):
        """Whether a sale through this shop can earn a commission: an affiliate link, or a marketplace search."""
        return bool(self.affiliate_url_template.strip()) or self.source_type in (self.Source.AMAZON, self.Source.EBAY)

    def outbound_url(self, product_url, click=""):
        """The tracked link to ``product_url``: the affiliate link format filled in with the shop's own address, with
        the click's number where it has {click} (empty when there is no click)."""
        template = self.affiliate_url_template.strip()
        if not template:
            return product_url
        # The shop's own address inside it: another network's link unwrapped and the tags a network or campaign
        # added on the way in left off (clicks.plain_url), so only this network's tracking reaches the shop. A
        # network's click with no shop address inside is wrapped as it is.
        from .clicks import plain_url

        shop = plain_url(product_url) or product_url
        return template.replace("{url}", quote(shop, safe="")).replace("{click}", str(click or ""))


class ProductBarcode(models.Model):
    """Another barcode of the same product, besides its own (Product.ean): makers give one product a barcode for each
    market. The owner, 8 Dec 2026, of the English Delta Reign booster pack, 196214144590 in the UK and Europe and
    196214165847 in the US and Australia: "We need to be able to handle this as well. It's a bloody nightmare." With
    only one barcode a product, the two counted as its shops disagreeing and neither was learned (catalogue/barcodes.py).
    A shop page with either is matched to the product, a scan of either opens it, and two pages one of them names are
    one product."""

    class Source(models.TextChoices):
        SHOPS = "shops", "Learned from its shops"
        OWNER = "owner", "Added by the owner"
        MERGE = "merge", "From a product merged into it"

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="other_barcodes")
    code = models.CharField("barcode", max_length=20)
    key = models.CharField(max_length=20, db_index=True, editable=False,
                           help_text="The barcode without leading zeros, as barcodes are compared.")
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.SHOPS)
    refused = models.BooleanField(
        "not this product's", default=False,
        help_text="The owner said this barcode is not this product's: a shop that gives it is not asked about again, "
                  "and it is never learned for this product.")
    added_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "other barcode"
        verbose_name_plural = "other barcodes (one per market)"
        constraints = [models.UniqueConstraint(fields=["product", "key"], name="one_barcode_once_a_product")]

    def save(self, *args, **kwargs):
        from .importers import clean_ean

        self.code = clean_ean(self.code)
        self.key = self.code.lstrip("0")
        super().save(*args, **kwargs)

    def __str__(self):
        return self.code


class ProductAlias(models.Model):
    """An old product address that now points at a merged product, so links keep working."""

    slug = models.SlugField(max_length=220, unique=True)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="aliases")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "old product address"
        verbose_name_plural = "old product addresses"

    def __str__(self):
        return f"{self.slug} -> {self.product.slug}"


class RemovedProduct(models.Model):
    """The address of a product page tidy_catalogue took down, so a visit answers 410 Gone with links to its
    set and game rather than a bare 404: search engines drop the page sooner and a visitor is not stranded.
    Kept for a year (catalogue/housekeeping.py)."""

    slug = models.SlugField(max_length=220, unique=True)
    name = models.CharField(max_length=200)
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="removed_products")
    product_set = models.ForeignKey(
        ProductSet, on_delete=models.SET_NULL, null=True, blank=True, related_name="removed_products",
        verbose_name="set",
    )
    removed_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-removed_at"]
        verbose_name = "removed product address"
        verbose_name_plural = "removed product addresses"

    def __str__(self):
        return self.slug

    @classmethod
    def record(cls, product, now=None):
        """Note the product's address, and every old address that led to it, as removed. Call before deleting
        it: its old addresses go with it."""
        now = now or timezone.now()
        slugs = [product.slug, *ProductAlias.objects.filter(product=product).values_list("slug", flat=True)]
        for slug in slugs:
            cls.objects.update_or_create(slug=slug, defaults={
                "name": product.name, "game_id": product.game_id, "product_set_id": product.product_set_id,
                "removed_at": now,
            })
        return slugs


class ListingQuerySet(models.QuerySet):
    def live(self):
        return self.filter(is_active=True, retailer__is_active=True)

    def current(self):
        return self.live().filter(fresh())

    def buyable(self):
        """Current, in stock or on pre-order, and not kept out of the comparison as impossible."""
        return self.current().filter(availability__in=Listing.BUYABLE).exclude(sanity=Listing.Sanity.EXCLUDED)


class ListingManager(models.Manager.from_queryset(ListingQuerySet)):
    """Listings without the shop's description: lists, pages and the reader never load it, so a long
    description costs nothing where it is not read. ``.defer(None)`` loads it where it is."""

    def get_queryset(self):
        return super().get_queryset().defer("description")


class Listing(models.Model):
    """One retailer's offer for one product."""

    class Availability(models.TextChoices):
        IN_STOCK = "in_stock", "In stock"
        PREORDER = "preorder", "Pre-order"
        OUT_OF_STOCK = "out_of_stock", "Out of stock"
        # Sold by a draw the shop runs (importers.says_lottery): entering is not buying, so never stock.
        LOTTERY = "lottery", "Lottery"

    BUYABLE = [Availability.IN_STOCK, Availability.PREORDER]

    class Closed(models.TextChoices):
        """Why the shop's own words say it cannot be bought online now (importers.closed_reason): the listing is out
        of stock, and its row says this in place of "Out of stock"."""
        MEMBERS = "members", "Shop members only"
        INVITE = "invite", "Invite only"
        COLLECTION = "collection", "Collection only"
        CLOSED = "closed", "Draw closed"

    class Sale(models.TextChoices):
        """A sale of the shop's own that a listing is in (catalogue/sale_days.py)."""
        BLACK_FRIDAY = "black_friday", "Black Friday"
        BOXING_DAY = "boxing_day", "Boxing Day"

    # A mark found by a read this long ago or longer is stale: the shop has taken the product out of its sale, or the
    # sale is over. Shops are read at least hourly and a mark is stamped again every importers.SALE_STAMP.
    SALE_FRESH = timedelta(hours=24)

    class Sanity(models.TextChoices):
        OK = "ok", "OK"
        DOUBTFUL = "doubtful", "Doubtful"
        EXCLUDED = "excluded", "Excluded"

    # Verdicts that still count in the comparison; an excluded price is kept out of it.
    COUNTED = [Sanity.OK, Sanity.DOUBTFUL]
    # Every reason the band of products of the same kind gives for keeping a price out starts with this
    # (catalogue/sanity.py), so the product page can say why without claiming other shops were compared.
    BAND_KEPT_OUT = "far below every "
    # And for being far above them, in a kind that is never honestly that dear: a case of boxes priced as one box.
    BAND_KEPT_OUT_HIGH = "far above every "

    class SellerNote(models.TextChoices):
        """What eBay itself says of an eBay listing's item or seller, the strongest first (ebay.seller_note). The
        owner, 3 Nov 2026: "Do we acknowledge verified sellers on ebay or ones who authenticate?" Shown as a plain
        label on the eBay row; never set for a shop, and never from anything but eBay's own answer."""
        NONE = "", "None"
        AUTHENTICITY = "authenticity", "Authenticity Guarantee"
        TOP_RATED = "top_rated", "Top Rated Plus"
        BUSINESS = "business", "Business seller"

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="listings")
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="listings")
    url = models.URLField("product link", max_length=1000)
    title = models.CharField(max_length=300, blank=True, help_text="The shop's own name for it, kept so a match can be re-judged when the rules change.")
    shop_ean = models.CharField(
        "shop's barcode", max_length=20, null=True, blank=True,
        help_text="The barcode the shop gives, blank when it gives none. Empty (None) until a read records it, "
        "and never recorded for eBay or Amazon, whose barcode is our own.",
    )
    barcode_read_at = models.DateTimeField(
        "barcode read from the shop's product data", null=True, blank=True,
        help_text="When the shop's own data for this page was last read for its barcode (catalogue/shop_barcodes.py): "
        "Shopify's product list carries none, each product's own data does.",
    )
    # The shop's own stock code (SKU) for it, as the shop writes it, and the same without spaces or punctuation in
    # lower case, which a search is matched to (catalogue/codes.py). The owner, 7 Dec 2026: "You should be able to
    # search by barcode and sku". Kept from the last read that gave one; never recorded for eBay or Amazon.
    shop_sku = models.CharField("shop's SKU", max_length=60, blank=True, default="")
    shop_sku_key = models.CharField(max_length=60, blank=True, default="", db_index=True, editable=False)
    # A Shopify shop's number for exactly this item and its page's handle ("123@surging-sparks-box"), from its reads:
    # what a link that fills the shop's basket needs (basket_variant).
    shop_variant = models.CharField(max_length=200, blank=True, default="", editable=False)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    delivery_cost = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        default=0,
        help_text="Standard delivery for one item to a UK address. 0 for free delivery.",
    )
    delivery_known = models.BooleanField(
        default=True,
        help_text="Untick when the delivery charge is not known. The price then shows as plus delivery, "
        "is listed after confirmed delivered prices and never counts as the cheapest.",
    )
    delivered_price = models.GeneratedField(
        expression=F("price") + F("delivery_cost"),
        output_field=models.DecimalField(max_digits=9, decimal_places=2),
        db_persist=True,
    )
    seller_note = models.CharField(
        max_length=12, blank=True, default="", choices=SellerNote.choices,
        help_text="eBay listings only: what eBay says of the item or seller (Authenticity Guarantee, Top Rated Plus, a "
                  "business seller). Set by each eBay read.")
    # The seller and their standing, as eBay's own answer gives them (ebay.item_offer), shown on the row so a buyer
    # can see who they are buying from. The owner, 12 Nov 2026: "make sure that, you know, we're making people feel
    # good about buying from those links". On an Amazon listing, the name of the seller when it is not Amazon itself
    # (amazon.item_offer), with no feedback: Amazon gives none.
    seller_name = models.CharField("seller on eBay or Amazon", max_length=80, blank=True, default="")
    seller_feedback = models.DecimalField("seller's positive feedback (%)", max_digits=4, decimal_places=1, null=True,
                                          blank=True)
    seller_ratings = models.PositiveIntegerField("seller's feedback ratings", null=True, blank=True)
    closed_why = models.CharField(
        max_length=10, blank=True, default="", choices=Closed.choices,
        help_text="Why the shop's own description, tags or title say it cannot be bought online now, though its "
                  "stock flag says it can. Set by each read; such a listing is out of stock.")
    availability = models.CharField(
        max_length=20, choices=Availability.choices, default=Availability.IN_STOCK, db_index=True
    )
    last_checked = models.DateTimeField(default=timezone.now, db_index=True)
    back_in_stock_at = models.DateTimeField(
        null=True, blank=True, db_index=True,
        help_text="When this shop last went from not having it to having it in stock.",
    )
    sold_out_at = models.DateTimeField(
        null=True, blank=True,
        help_text="When this shop last went from having it in stock to not having it.",
    )
    # When what the product page shows for this shop last changed: its price, delivery or stock, whether it is
    # shown or kept out of the comparison, or the product it is listed under. A check that finds nothing new
    # leaves it alone, so the sitemap can tell search engines when a page really changed (web/sitemaps.py).
    # Hiding the listing, or switching its shop off, stamps it; while hidden, its changes do not.
    # Empty for a listing not changed since the field was added.
    changed_at = models.DateTimeField("price or stock changed", null=True, blank=True, editable=False)
    is_active = models.BooleanField("show on site", default=True)
    # The verdict from the other shops' prices (catalogue/sanity.py). Written only when it changes.
    sanity = models.CharField(
        "price verdict", max_length=10, choices=Sanity.choices, default=Sanity.OK, db_index=True,
        help_text="Excluded prices are kept out of the comparison; doubtful ones are listed under Things to check.",
    )
    sanity_reason = models.CharField("verdict reason", max_length=160, blank=True)
    sanity_ratio = models.DecimalField(
        "price against the others", max_digits=7, decimal_places=2, null=True, blank=True,
        help_text="This price divided by what the other shops charge.",
    )
    sanity_at = models.DateTimeField("verdict changed", null=True, blank=True)
    last_ok_price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    trusted_price = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True,
        help_text="A price the owner confirmed on Things to check. It counts while it moves less than 10% for 30 days.",
    )
    trusted_at = models.DateTimeField(null=True, blank=True)
    # The days of its product's price history this listing set the low of, kept aside while it is hidden or moved
    # away (pricing.forget_listing), so Show or Undo puts them back: {"product": pk, "days": [[date, price, set]]}.
    forgotten_lows = models.JSONField(default=dict, blank=True, editable=False)
    # When the shop says it published the product (Shopify's published_at), kept from the first read that
    # gave it, and when this listing was first seen on pre-order here: together they say how fast a
    # pre-order reached the site.
    shop_published_at = models.DateTimeField("shop published it", null=True, blank=True)
    first_preorder_at = models.DateTimeField("first seen on pre-order", null=True, blank=True)
    # A multi-buy the shop runs on it ("2 for £50"), read from the shop's own collection of that name on every
    # read and cleared when it goes. Shown beside the price; the comparison stays on buying one.
    deal_quantity = models.PositiveSmallIntegerField("multi-buy quantity", null=True, blank=True, editable=False)
    deal_price = models.DecimalField(
        "multi-buy price", max_digits=8, decimal_places=2, null=True, blank=True, editable=False,
        help_text="What the shop charges for the multi-buy quantity together, read from the shop.",
    )

    # The shop's own sale this listing is in, as the shop itself marks it (its Black Friday collection, a tag or the
    # product's name: importers.sale_handles, says_sale), and when a read last found it there. Looked for only on the
    # days of that sale (catalogue/sale_days.py); a mark not found again lately is stale and counts for nothing
    # (in_sale). It says the shop calls it a deal, never that it is one: the sale's pages check each against the
    # price record. The owner, 27 Nov 2026: "Can also the crawlers look for any black Friday deals".
    shop_sale = models.CharField(
        "shop's own sale", max_length=20, blank=True, default="", choices=Sale.choices, editable=False,
        help_text="The sale the shop itself has put this in, read from the shop.")
    shop_sale_at = models.DateTimeField("last seen in the shop's sale", null=True, blank=True, editable=False)

    # The RRP or before-sale price the shop gives beside its price (Shopify's compare-at price, a schema.org
    # ListPrice, MSRP or SRP), from each read that carries it. Products take theirs from it (Product.shop_rrp).
    list_price = models.DecimalField(
        "shop's RRP", max_digits=8, decimal_places=2, null=True, blank=True, editable=False,
        help_text="The RRP or price before a sale that the shop gives beside its own price.",
    )

    # The shop's own description as plain text (at most importers.DESCRIPTION_CHARS), from what each read
    # already fetches, written only when it changes. Never shown to visitors: the Claude judge reads it.
    description = models.TextField(
        "shop's description", blank=True, editable=False,
        help_text="The shop's own description, kept as plain text for Claude's checks. Never shown on the site.",
    )

    objects = ListingManager()

    def in_sale(self, now=None):
        """The shop's own sale this listing is in now (Sale), or "": a mark a read has found again lately."""
        if not self.shop_sale or self.shop_sale_at is None:
            return ""
        return self.shop_sale if (now or timezone.now()) - self.shop_sale_at < self.SALE_FRESH else ""

    class Meta:
        ordering = ["delivered_price"]
        unique_together = [("product", "retailer")]
        indexes = [
            # Every list asks, per product, which of its listings are current offers and at what price
            # (ProductQuerySet.with_prices, in_stock and priced). This index holds all those columns, so the
            # answer comes from the index without reading the listing rows, which carry the shop's
            # description and are many times larger. Price and delivery are here rather than
            # delivered_price, which SQLite cannot read from an index because it is a generated column.
            models.Index(
                fields=["product", "availability", "last_checked", "is_active", "sanity", "delivery_known",
                        "retailer", "price", "delivery_cost"],
                name="listing_offer",
            ),
        ]

    def __str__(self):
        return f"{self.product} at {self.retailer}"

    @property
    def total(self):
        """Delivered price, also correct on an instance that has not been reloaded."""
        return self.price + self.delivery_cost

    @property
    def shown_price(self):
        """The price a visitor compares: delivered when delivery is known, the item price otherwise."""
        return self.delivered_price if self.delivery_known else self.price

    @property
    def has_deal(self):
        return bool(self.deal_quantity) and self.deal_price is not None

    @property
    def deal_delivery(self):
        """Delivery on the whole multi-buy under the shop's rules, or None when not known or no deal.

        Free on one item is free on the multi-buy: a kept deal always costs more than one item."""
        if not self.has_deal:
            return None
        if self.delivery_known and not self.delivery_cost:
            return Decimal("0.00")
        return self.retailer.delivery_for(self.deal_price)

    # A free delivery line further off than this is no help to someone buying one product.
    FREE_NUDGE_MOST = Decimal("10.00")

    @property
    def free_delivery_gap(self):
        """How much more spent at the shop makes delivery free, when that is a small step: the shop charges delivery
        on this price, delivers free once an order reaches an amount (Retailer.delivery_for: the amount itself
        qualifies), and the price is within FREE_NUDGE_MOST of it. None otherwise. A test of the site, 15 Dec 2026:
        "£29.99 plus £3.99, free over £30, no add £0.01 nudge"."""
        line = self.retailer.free_delivery_over
        if line is None or not self.delivery_known or not self.delivery_cost or self.price >= line:
            return None
        gap = line - self.price
        return gap if gap <= self.FREE_NUDGE_MOST else None

    @property
    def deal_each(self):
        """One item's share of the multi-buy, delivery included when known, or None without a deal."""
        if not self.has_deal:
            return None
        total = self.deal_price + (self.deal_delivery or 0)
        return (total / self.deal_quantity).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    @property
    def is_stale(self):
        if self.retailer.source_type == AMAZON:
            # Amazon's price counts on its product page, with Amazon's notice beside it, for as long as Amazon lets
            # it show (web.views.amazon_offer). Lists, the record and alerts still leave it out (fresh).
            return self.last_checked < amazon_shown_cutoff()
        # A shop closed behind its password page sells nothing, whatever it had when it was last read (fresh says the
        # same of it for the lists).
        return self.retailer.closed_since is not None or self.last_checked < listing_stale_cutoff(self)

    # A price checked longer ago than this still counts until it is stale, but says how old its check is wherever it is
    # shown (price_age.html), so it is never taken for one just read.
    CHECK_IS_RECENT = timedelta(hours=24)

    @property
    def check_is_old(self):
        return timezone.now() - self.last_checked > self.CHECK_IS_RECENT

    @property
    def is_buyable(self):
        return (
            self.is_active
            and self.retailer.is_active
            and not self.is_stale
            and self.availability in self.BUYABLE
            and self.sanity != self.Sanity.EXCLUDED
        )

    @property
    def kept_out_by_band(self):
        """Kept out for being far below products of the same kind, not for being far from other shops."""
        return self.sanity == self.Sanity.EXCLUDED and self.sanity_reason.startswith(self.BAND_KEPT_OUT)

    @property
    def kept_out_above_band(self):
        """Kept out for being far above products of the same kind: several sold as one (catalogue/sanity.py)."""
        return self.sanity == self.Sanity.EXCLUDED and self.sanity_reason.startswith(self.BAND_KEPT_OUT_HIGH)

    @property
    def basket_variant(self):
        """The Shopify variant number a basket link adds for this listing, or "". The one its address names, else the
        one its last read gave, and that only while the listing still links to the page it was read from: a listing
        moved to another page by hand must never put the old item in a basket."""
        if self.retailer.source_type != Retailer.Source.SHOPIFY:
            return ""
        parts = urlsplit(self.url)
        named = parse_qs(parts.query).get("variant", [""])[0]
        if named.isdigit():
            return named
        number, _, handle = self.shop_variant.partition("@")
        path = unquote(parts.path).rstrip("/")
        return number if number.isdigit() and handle and path.endswith(f"/products/{unquote(handle)}") else ""

    def get_outbound_url(self):
        return reverse("web:go", args=[self.pk])


class ImportRun(models.Model):
    """One run of import_prices for one retailer."""

    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="import_runs")
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    offers_found = models.PositiveIntegerField(default=0)
    listings_updated = models.PositiveIntegerField(default=0)
    unmatched = models.TextField(
        blank=True,
        help_text="Shop products that matched nothing. To include one, open our product in admin, "
        "add a listing for this retailer and paste the link shown here.",
    )
    error = models.TextField(blank=True)
    # Set on a run that read only part of a shop, such as the pre-order pulse reading changed collections.
    # Such a run is not a read of the whole shop, so it never counts as the shop's last read.
    note = models.CharField(max_length=200, blank=True)
    log = models.TextField(
        blank=True,
        help_text="What the read logged, kept only when it failed or warned (catalogue/runlog.py).",
    )

    class Meta:
        ordering = ["-started_at"]
        verbose_name = "price import"

    def __str__(self):
        return f"{self.retailer} at {self.started_at:%d %b %H:%M}"

    @property
    def ok(self):
        return self.finished_at is not None and not self.error


class ShopProduct(models.Model):
    """A product a retailer sells that price imports could not match by barcode or link.

    The importer suggests one of our products from the name. Confident matches
    are linked automatically; the rest wait here for a person to confirm. The
    stockist finder (catalogue/finder.py) adds rows too: a shop product that may
    be one of ours that no other shop sells, waiting on the Things to check page.
    """

    class Status(models.TextChoices):
        REVIEW = "review", "Needs a decision"
        LINKED = "linked", "Linked"
        IGNORED = "ignored", "Not one of ours"

    class Source(models.TextChoices):
        IMPORT = "import", "Price import"
        FINDER = "finder", "Stockist finder"

    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="shop_products")
    title = models.CharField(max_length=300)
    url = models.URLField(max_length=1000)
    price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    availability = models.CharField(
        "stock when seen", max_length=12, choices=Listing.Availability.choices, blank=True,
        help_text="What the shop said about stock when this row was written. Blank when it was not recorded.",
    )
    image_url = models.URLField(max_length=1000, blank=True)
    shop_ean = models.CharField(
        "shop's barcode", max_length=20, null=True, blank=True,
        help_text="The barcode the shop's page gave, blank when it gave none. Empty (None) when the page was not read.",
    )
    suggested = models.ForeignKey(
        Product, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="our product",
        help_text="The importer's best guess. Change it if it is wrong, then use the Link action.",
    )
    confidence = models.PositiveSmallIntegerField(default=0, help_text="0 to 100.")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.REVIEW, db_index=True)
    source = models.CharField("found by", max_length=10, choices=Source.choices, default=Source.IMPORT)
    product = models.ForeignKey(
        Product, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
        verbose_name="looked for", help_text="The product the stockist finder was looking for.",
    )
    first_seen = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now)
    description = models.TextField(
        "shop's description", blank=True, editable=False,
        help_text="The shop's own description from the read that wrote this row, as plain text, for Claude's checks.",
    )

    class Meta:
        ordering = ["-confidence", "title"]
        unique_together = [("retailer", "url")]
        verbose_name = "shop product to review"
        verbose_name_plural = "shop products to review"

    def __str__(self):
        return f"{self.title} ({self.retailer})"


class StockistSearch(models.Model):
    """When the stockist finder last looked for one product at one shop, and what it found.

    A shop is not asked about the same product again for 14 days (7 when people want it), and never
    after the owner said a found product was not this one.
    """

    class Outcome(models.TextChoices):
        LINKED = "linked", "Linked"
        REVIEW = "review", "Waiting for a tap"
        NONE = "none", "Not found"
        IGNORED = "ignored", "Owner said no"
        ERROR = "error", "Could not ask"

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="stockist_searches")
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="stockist_searches")
    searched_at = models.DateTimeField(default=timezone.now)
    outcome = models.CharField(max_length=10, choices=Outcome.choices)
    url = models.URLField(max_length=1000, blank=True)
    confidence = models.PositiveSmallIntegerField(default=0)

    class Meta:
        unique_together = [("product", "retailer")]
        verbose_name = "stockist search"

    def __str__(self):
        return f"{self.product} at {self.retailer}: {self.get_outcome_display()}"


class ShopPage(models.Model):
    """A page a website shop's sitemap lists, and when it was last read.

    Kept so each read fetches the pages never read or changed since, then the longest unread,
    instead of the same pages every hour. The address words let a search find a shop's pages
    without fetching them.
    """

    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="pages")
    url = models.URLField(max_length=1000)
    slug_words = models.CharField(max_length=300, blank=True)
    lastmod = models.DateTimeField(null=True, blank=True, help_text="When the shop's sitemap says the page last changed.")
    last_fetched_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(default=timezone.now, help_text="When the page was last in the shop's sitemap.")
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        unique_together = [("retailer", "url")]
        indexes = [models.Index(fields=["retailer", "last_fetched_at"])]

    def __str__(self):
        return self.url


class DailyLowestPrice(models.Model):
    """The cheapest delivered price seen for a product on one day, and which shop's listing set it."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="daily_prices")
    date = models.DateField()
    price = models.DecimalField(max_digits=9, decimal_places=2)
    # The listing whose price this is (its pk, not a link: a listing deleted later leaves the number, and deleting
    # one never has to search the whole record). Empty for days recorded before 6 Dec 2026. A wrong match found
    # later takes the days it set out of the record (pricing.forget_listing).
    set_by = models.PositiveIntegerField("set by listing", null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-date"]
        unique_together = [("product", "date")]
        verbose_name = "daily lowest price"

    def __str__(self):
        return f"{self.product} on {self.date}: £{self.price}"


class TypeBand(models.Model):
    """The usual price range of one kind of product in one game, or in one set of it.

    Worked out each night from the shops' counted prices (catalogue/sanity.py rebuild_bands), so a
    price with no other shop to compare against can still be judged against products like it. A row
    with no set is the band for the whole game.
    """

    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="type_bands")
    product_type = models.CharField(max_length=30, choices=Product.Type.choices)
    product_set = models.ForeignKey(
        ProductSet, on_delete=models.CASCADE, null=True, blank=True, related_name="type_bands", verbose_name="set"
    )
    n = models.PositiveIntegerField("products")
    p10 = models.DecimalField("cheapest tenth", max_digits=9, decimal_places=2)
    median = models.DecimalField(max_digits=9, decimal_places=2)
    p90 = models.DecimalField("dearest tenth", max_digits=9, decimal_places=2)
    computed_at = models.DateTimeField()

    class Meta:
        ordering = ["game", "product_type", "product_set"]
        unique_together = [("game", "product_type", "product_set")]
        verbose_name = "price band"

    def __str__(self):
        where = self.product_set or self.game
        return f"{self.get_product_type_display()} in {where}: £{self.p10} to £{self.p90}"


class OutboundClickQuerySet(models.QuerySet):
    def people(self):
        """Clicks from a person on our pages: the ones that carried our tracking and that every count uses, less any
        found afterwards to be a script's (catalogue/automated.py)."""
        return self.filter(suspect=False, automated=False)

    def suspects(self):
        """Direct hits sent on to the shop without tracking (catalogue/clicks.py)."""
        return self.filter(suspect=True)


class OutboundClick(models.Model):
    """A visit to a retailer from RipRaptor: the affiliate click. No personal data is stored.

    Each says which page it came from and which button was pressed (catalogue/clicks.py), and carries the day's
    one-way visitor token (insights.visitor_token, as on DailyVisitor), so the dashboard can count the visits
    that ended at a shop. The token changes every day and cannot be traced back to anyone.
    """

    class Button(models.TextChoices):
        RIPS_PICKS = "rips_picks", "Buy on a Rip's Picks card, top of the home page"
        BUY_NOW = "buy_now", "Buy now on a product page"
        BUY_BAR = "buy_bar", "Buy now on the bar at the foot of a phone's product page"
        PRICE_LIST = "price_list", "A shop in a product's price list"
        LOTTERY = "lottery", "Enter lottery in a price list"
        CARD = "card", "Buy on a product card"
        DEAL = "deal", "Buy on a Deals page saving"
        DROP = "drop", "Buy on a drop card"
        DROP_OFFER = "drop_offer", "A shop on a drop card"
        COMING = "coming", "Buy on a Coming soon row"
        WATCHLIST = "watchlist", "Buy on the watchlist"
        SHOPPING_LIST = "list", "Buy on the shopping list"
        SWIPE = "swipe", "Buy on the swipe page"
        AMAZON = "amazon", "Amazon search button"
        AMAZON_BOX = "amazon_box", "Check the price on Amazon, in a product's price box"
        AMAZON_LIST = "amazon_list", "Amazon's row in a product's price list"
        AMAZON_RIP = "amazon_rip", "Amazon link under Rip's answer"
        EBAY = "ebay", "eBay search button"
        PLAN = "plan", "Buy on a plan"
        PLAN_BASKET = "plan_basket", "Fill my basket on a plan"

    listing = models.ForeignKey(Listing, on_delete=models.SET_NULL, null=True, blank=True)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="outbound_clicks")
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="outbound_clicks")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    # The page the click came from (clicks.PAGES), from the address it was on: "product", "home", "watchlist".
    source = models.CharField("page", max_length=12, blank=True)
    button = models.CharField(max_length=12, blank=True, choices=Button.choices)
    visitor = models.CharField(max_length=32, blank=True, help_text="The day's one-way visitor token.")
    via_rip = models.BooleanField(
        "after Rip helped", default=False,
        help_text="Rip answered a question, found products or a list, or replied to this visitor earlier the same day "
                  "(web.askrip.mark_helped). The owner, 15 Nov 2026: does Rip earn his keep.",
    )
    suspect = models.BooleanField(
        default=False,
        help_text="A direct hit (no link from our pages, a browser that never ran one of our pages, a prefetch or too "
        "many in an hour): sent on without tracking and left out of every click count.",
    )
    # Why a direct hit was one (catalogue/clicks.py suspect_reason: referer, page, prefetch, cap), empty on a
    # person's click and on direct hits from before 7 Nov 2026.
    suspect_why = models.CharField("why it was a direct hit", max_length=8, blank=True)
    # The click passed the check that its browser had run one of our pages (from 7 Nov 2026); empty on older clicks,
    # which catalogue/automated.py checks against the day's visitors instead.
    ran_page = models.BooleanField(null=True, blank=True, default=None)
    # A direct hit is shown a page asking the visitor to continue to the shop rather than sent straight there (from 8
    # Nov 2026, web.views.go_continue): set when they pressed Continue.
    continued = models.BooleanField(
        default=False, help_text="A direct hit whose visitor pressed Continue on the page shown in its place.",
    )
    automated = models.BooleanField(
        default=False,
        help_text="Sent with tracking, but found afterwards to be a script's: its visitor never ran one of our pages, "
        "or was marked automated (catalogue/automated.py). Left out of every click count.",
    )

    objects = OutboundClickQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "click to retailer"
        verbose_name_plural = "clicks to retailers"

    def __str__(self):
        return f"{self.product} to {self.retailer}"


class AffiliateSale(models.Model):
    """One sale an affiliate programme reported: what a click to a shop earned. Entered, or imported from the
    network's report in admin (catalogue/sales.py). No personal data: no customer, only the order's value, the
    commission and its status.

    A sale is matched to the click that led to it by the click reference the network reports back (the {click}
    in a shop's affiliate link format, or eBay's custom id), and through that to its product and game. A sale
    with no click reference keeps the game entered for it, or none."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        DECLINED = "declined", "Declined"

    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="sales")
    click = models.ForeignKey(OutboundClick, on_delete=models.SET_NULL, null=True, blank=True, related_name="sales")
    game = models.ForeignKey(Game, on_delete=models.SET_NULL, null=True, blank=True, related_name="sales",
                             help_text="Filled in from the click when there is one.")
    ordered_on = models.DateField("order date", db_index=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    commission = models.DecimalField(max_digits=9, decimal_places=2, help_text="What the sale earns RipRaptor, in pounds.")
    order_value = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    reference = models.CharField(max_length=80, blank=True,
                                 help_text="The network's own number for the sale, so an import never adds it twice.")
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-ordered_on", "-pk"]
        constraints = [models.UniqueConstraint(fields=["retailer", "reference"], condition=~models.Q(reference=""),
                                               name="sale_reference_once_per_shop")]
        verbose_name = "affiliate sale"

    def __str__(self):
        return f"{self.retailer} {self.ordered_on}: £{self.commission} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        if self.click_id and self.game_id is None:
            self.game_id = Product.objects.filter(pk=self.click.product_id).values_list("game_id", flat=True).first()
        super().save(*args, **kwargs)


class CardmarketProduct(models.Model):
    """A sealed product in Cardmarket's public catalogue (its daily download), for a game we compare.

    Read by catalogue/cardmarket.py. Only sealed products ("non-singles") are kept: RipRaptor compares sealed.
    The id is Cardmarket's own (idProduct), so a product keeps its prices whatever its name becomes."""

    id = models.PositiveIntegerField(primary_key=True)
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="cardmarket_products")
    name = models.CharField(max_length=255)
    category_id = models.PositiveIntegerField()
    category = models.CharField(max_length=120, help_text="Cardmarket's kind, such as Pokémon Display.")
    expansion_id = models.PositiveIntegerField(default=0)
    added_on = models.DateField(null=True, blank=True, help_text="When Cardmarket added it.")
    seen_at = models.DateTimeField(default=timezone.now, help_text="The last catalogue that held it.")

    class Meta:
        ordering = ["name"]
        verbose_name = "Cardmarket product"

    def __str__(self):
        return f"{self.name} ({self.category})"


class CardmarketTopCards(models.Model):
    """The most valuable single cards of one Cardmarket set (an "expansion": one set in one language), by Cardmarket's
    trend price that day, kept from its daily download (catalogue/cardmarket.py top_cards). The owner, 2 Dec 2026,
    asked how to show a set's chase cards without making the product page messy, and chose the top cards by real
    market price, with no odds: no maker but a few publishes them. Prices are Cardmarket's in euros, for single cards
    on its European market: a guide to what a card sells for, never a price for anything we compare."""

    expansion_id = models.PositiveIntegerField(primary_key=True)
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="cardmarket_top_cards")
    cards = models.JSONField(default=list, blank=True,
                             help_text='[{"name": the card, "trend": its trend price in euros, "nth" of "of": which '
                                       'printing of that name in the set it is, "picture", "number", "rarity": its '
                                       'picture where one was found}], the most valuable first.')
    singles = models.PositiveIntegerField(default=0, help_text="Single cards Cardmarket lists in it, code cards left out.")
    day = models.DateField(help_text="The price guide's day.")

    class Meta:
        verbose_name = "Cardmarket top cards"
        verbose_name_plural = "Cardmarket top cards"

    def __str__(self):
        return f"Cardmarket set {self.expansion_id}: {len(self.cards)} cards"


class PokemonCardSet(models.Model):
    """One English Pokémon set with its cards, for the chase cards' pictures (catalogue/card_pictures.py), from the
    Pokémon TCG API's open data files. The owner, 2 Dec 2026, wanted the chase cards as pictures to swipe through, and
    chose this free source. Only names, numbers, rarities and picture addresses are kept: the chase cards and their
    prices are Cardmarket's (CardmarketTopCards)."""

    id = models.CharField(primary_key=True, max_length=40, help_text="The set's id in the data, as sv8pt5.")
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=20, blank=True, help_text="Its short code, as PRE: matched to our sets' codes.")
    release_date = models.DateField(null=True, blank=True)
    cards = models.JSONField(default=list, blank=True,
                             help_text='[{"id", "name", "number", "rarity", "image": its large picture\'s address}]')
    cards_read_at = models.DateTimeField(null=True, blank=True)
    seen_at = models.DateTimeField()

    class Meta:
        verbose_name = "Pokémon card set"

    def __str__(self):
        return f"{self.name} ({self.id})"


class CardmarketPrice(models.Model):
    """Cardmarket's price guide for one sealed product on one day, in euros, kept as our own copy so the
    history stays whatever happens to the download. trend is Cardmarket's trend price, avg the average sale
    price, low the lowest listing (often an odd one)."""

    product = models.ForeignKey(CardmarketProduct, on_delete=models.CASCADE, related_name="prices")
    date = models.DateField(db_index=True)
    trend = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    avg = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    low = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)

    class Meta:
        ordering = ["-date"]
        unique_together = [("product", "date")]
        verbose_name = "Cardmarket price"

    def __str__(self):
        return f"{self.product} on {self.date}: €{self.trend}"


class NewPage(models.Model):
    """A page a shop read made (importers.create_from_offer), and Claude's check that it is a sealed product before
    it goes live (catalogue/new_pages.py). While Claude may act a new page waits off the site (WAITING); otherwise it
    goes up at once and Claude checks it once it can (UNCHECKED). A product made any other way has none."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting for Claude, off the site"
        UNCHECKED = "unchecked", "On the site, not checked yet"
        SEALED = "sealed", "Sealed: on the site"
        NOT_SEALED = "not_sealed", "Not sealed: kept off"
        UNSURE = "unsure", "Claude was not sure: waiting for you, off the site"

    product = models.OneToOneField(Product, on_delete=models.CASCADE, related_name="new_page")
    status = models.CharField(max_length=10, choices=Status.choices)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    by_owner = models.BooleanField(default=False)
    reason = models.CharField(max_length=200, blank=True)
    # What Claude was last asked, so an unchanged page is not asked again, and answers that could not be read.
    fingerprint = models.CharField(max_length=64, blank=True)
    tries = models.PositiveSmallIntegerField(default=0)
    # Anthropic would not take the shop's picture (it could not fetch it): asked again without it.
    no_picture = models.BooleanField(default=False)
    # The product already on the site whose name is close to this one's without being surely it (matching.NEAR_NAME). Such
    # a page is never put up without a check: with Claude unable to, it waits for the owner.
    near = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "new page check"

    def __str__(self):
        return f"{self.product}: {self.get_status_display()}"


class CardmarketMatch(models.Model):
    """Which Cardmarket product one of ours is, as Claude matched it (catalogue/cardmarket_match.py) or the
    owner set it. ``cardmarket`` is empty when there is none. Only a MATCHED or CONFIRMED one is used."""

    class Status(models.TextChoices):
        MATCHED = "matched", "Matched by Claude"
        CHECK = "check", "Claude was not sure: check it"
        NONE = "none", "No Cardmarket product"
        CONFIRMED = "confirmed", "Confirmed by you"
        REJECTED = "rejected", "Not this one (you)"

    USED = (Status.MATCHED, Status.CONFIRMED)

    product = models.OneToOneField(Product, on_delete=models.CASCADE, related_name="cardmarket_match")
    cardmarket = models.ForeignKey(CardmarketProduct, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="matches")
    status = models.CharField(max_length=10, choices=Status.choices)
    confidence = models.CharField(max_length=6, blank=True)
    reason = models.CharField(max_length=200, blank=True)
    candidates = models.JSONField(default=list, blank=True, help_text="The Cardmarket products Claude chose from.")
    fingerprint = models.CharField(max_length=64, blank=True, help_text="What was asked: asked again when it changes.")
    decided_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-decided_at"]
        verbose_name = "Cardmarket match"
        verbose_name_plural = "Cardmarket matches"

    def __str__(self):
        return f"{self.product} = {self.cardmarket or 'none'} ({self.get_status_display()})"


class ExchangeRate(models.Model):
    """The European Central Bank's reference rate for a day: pounds to one euro, to set Cardmarket's euro
    prices beside ours."""

    date = models.DateField(unique=True)
    gbp_per_eur = models.DecimalField(max_digits=8, decimal_places=5)

    class Meta:
        ordering = ["-date"]

    def __str__(self):
        return f"{self.date}: £{self.gbp_per_eur} to €1"

    @classmethod
    def latest(cls):
        return cls.objects.order_by("-date").first()


class Restock(models.Model):
    """One time a shop went from not having a product to having it in stock.

    Written by ``pricing.record_check``. A listing that flips back and forth
    within two hours counts once, and marketplaces (eBay, Amazon) are left
    out because their stock is many sellers, not one shop restocking.
    """

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="restocks")
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="restocks")
    listing = models.ForeignKey(Listing, on_delete=models.SET_NULL, null=True, blank=True, related_name="restocks")
    at = models.DateTimeField(default=timezone.now, db_index=True)
    price = models.DecimalField(max_digits=9, decimal_places=2, help_text="Delivered price when it came back.")
    delivery_known = models.BooleanField(default=True, help_text="Off when the price is the item price alone.")
    out_since = models.DateTimeField(
        null=True, blank=True,
        help_text="When the shop had sold out before this, so how long it was gone. Empty when not seen.",
    )

    class Meta:
        ordering = ["-at"]
        verbose_name = "restock"

    def __str__(self):
        return f"{self.product} at {self.retailer}, {self.at:%d %b %H:%M}"


class RetailerCollection(models.Model):
    """One Shopify collection the pre-order pulse watches: its size and change time when last read.

    A collection whose count or change time moves is read again; one that has not moved costs nothing.
    """

    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="watched_collections")
    handle = models.CharField(max_length=200)
    products_count = models.IntegerField(default=0)
    updated_at = models.DateTimeField(null=True, blank=True)
    last_read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("retailer", "handle")]
        verbose_name = "watched shop collection"

    def __str__(self):
        return f"{self.retailer} {self.handle}"


class ShopToAdd(models.Model):
    """A shop address pasted on the Add shops page (web/add_shops.py), checked by the background reader and added as
    a Retailer when it passes (catalogue/shop_adding.py). Each address is checked once, so one the owner later
    deletes is not added back by it. The row remembers that: REMOVED, with when it was deleted, why and how many times
    (the owner, 15 Dec 2026: "it always remembers if you've added it in the past and just says that you've added this
    in the past, didn't work. Do you want to try again"), and Try again on the page checks it afresh.

    A shop that asked on the List your shop page (inbox/shops.py) is checked the same way but held: one that passes
    waits for the owner to approve it (PASSED) and is added then, with the name and kind of shop the check found."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting to be checked"
        PASSED = "passed", "Passed: waiting for your approval"
        ADDED = "added", "Added"
        ALREADY = "already", "Already on RipRaptor"
        NOT_ADDED = "not_added", "Not added"
        REMOVED = "removed", "Added before, then deleted"

    host = models.CharField(max_length=200, unique=True, help_text="The address's host without www.")
    address = models.URLField(max_length=300)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.WAITING, db_index=True)
    note = models.CharField(max_length=300, blank=True, help_text="What the check found, or why it was not added.")
    retailer = models.ForeignKey(Retailer, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    hold = models.BooleanField(
        "wait for approval", default=False, editable=False,
        help_text="From a shop's own request on the List your shop page: checked with the reader that refuses private "
                  "addresses, and added only when you approve it.")
    found_name = models.CharField(max_length=120, blank=True, editable=False,
                                  help_text="The shop's name as the check found it, used when it is added.")
    found_source = models.CharField(max_length=20, blank=True, editable=False,
                                    help_text="How the shop is read, as the check found it (Shopify or Website).")
    created_at = models.DateTimeField(default=timezone.now)
    checked_at = models.DateTimeField(null=True, blank=True)
    # What the page remembers of a shop that was on RipRaptor and deleted, kept through every later try.
    removed_at = models.DateTimeField("deleted", null=True, blank=True, editable=False)
    removed_why = models.CharField("why it was deleted", max_length=300, blank=True, editable=False)
    removed_times = models.PositiveSmallIntegerField("times deleted", default=0, editable=False)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "shop to add"
        verbose_name_plural = "shops to add"

    def __str__(self):
        return self.host

    @staticmethod
    def why_removed(retailer, said=""):
        """Why a shop was deleted, in a line: what the owner said, then what its reading was doing."""
        parts = [said.strip().rstrip(".")] if said and said.strip() else []
        if retailer.error_streak and retailer.last_error:
            parts.append(f"Its last read said: {retailer.last_error.strip().rstrip('.')}")
        elif retailer.last_ok_at is None:
            parts.append("It was never read")
        return (". ".join(parts) + "." if parts else "")[:300]

    @classmethod
    def remember_removed(cls, retailer, said="", now=None):
        """The shop is being deleted: its address's row, if it was ever pasted on Add shops, says so from now on."""
        hosts = {RemovedShop.host_of(retailer.website), RemovedShop.host_of(retailer.source_url)} - {""}
        if not hosts:
            return 0
        return cls.objects.filter(host__in=hosts).update(
            status=cls.Status.REMOVED, retailer=None, removed_at=now or timezone.now(),
            removed_why=cls.why_removed(retailer, said), removed_times=F("removed_times") + 1)


class ShopCheck(models.Model):
    """What a search for a shop's public record turned up, and the label proposed from it, for the owner to read
    and confirm on the Shop check page (web/shop_check.py): he sets Retailer.trust, never this. Loaded from a file
    of findings (catalogue/shop_check.py), which is kept out of the code: it is research about named businesses.
    Nothing here is shown to visitors. ``rating_seen`` and ``review_count_seen`` are what the search results showed
    for the review site named, for his judgement only: a review site's scores are not ours to publish."""

    retailer = models.OneToOneField(Retailer, on_delete=models.CASCADE, related_name="shop_check")
    label = models.CharField("proposed label", max_length=10, choices=Retailer.Trust.choices)
    reason = models.CharField(max_length=300, blank=True, help_text="One factual sentence a shopper could read.")
    review_site = models.CharField(max_length=40, blank=True)
    rating_seen = models.DecimalField(max_digits=2, decimal_places=1, null=True, blank=True)
    review_count_seen = models.PositiveIntegerField(null=True, blank=True)
    newest_review = models.DateField("newest review seen", null=True, blank=True)
    reviews_url = models.URLField(max_length=300, blank=True)
    company = models.CharField(max_length=200, blank=True)
    complaints = models.TextField(blank=True)
    sources = models.JSONField(default=list, blank=True, help_text="The links the findings rest on.")
    confidence = models.CharField(max_length=10, blank=True)
    notes = models.TextField(blank=True)
    loaded_at = models.DateTimeField(default=timezone.now)
    answered = models.BooleanField(
        default=False,
        help_text="The owner has given the shop his label since this finding was loaded. A finding loaded later is "
                  "not answered, so one that proposes a different label is put in front of him again.")

    class Meta:
        ordering = ["retailer__name"]

    def __str__(self):
        return f"{self.retailer.name}: {self.get_label_display()}"


class ShopLookup(models.Model):
    """A look at a shop's own website for a link to its page on a review site (catalogue/shop_lookup.py), asked for
    with the button on the Shop check page and done by the background reader. Only the shop's own home page is read:
    the review site is never read by a program. A link found becomes the shop's ShopCheck for the owner to open,
    read and label; nothing here sets a label or is shown to visitors."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting to be looked at"
        FOUND = "found", "Link found"
        NONE = "none", "No link found"
        UNREAD = "unread", "Could not be read"

    retailer = models.OneToOneField(Retailer, on_delete=models.CASCADE, related_name="shop_lookup")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.WAITING)
    link = models.URLField(max_length=300, blank=True, help_text="The review page the shop's own website links to.")
    note = models.CharField(max_length=200, blank=True)
    asked_at = models.DateTimeField(default=timezone.now)
    looked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["retailer__name"]

    def __str__(self):
        return f"{self.retailer.name}: {self.get_status_display()}"


class ShopEvidence(models.Model):
    """A dated, sourced fact about a shop, for its scorecard (web/scorecard.py): only what can be stood up, each with
    when it was checked and where, shown only once the owner has approved it, with the shop's reply beside it while it
    is checked again. Ben's handover, 14 Dec 2026: "Dated, checkable evidence only ... no opinion dressed as fact ...
    right of reply ... Ben approves anything published about a named shop". He chose a page per shop, reached from its
    label beside its prices, and no page listing every shop (his reason for taking that down, 14 Nov 2026: a public
    list "means people could do the same")."""

    class Kind(models.TextChoices):
        REGISTRATION = "registration", "Company registration"
        DISPATCH = "dispatch", "Dispatch and delivery"
        REFUNDS = "refunds", "Refunds and returns"
        PREORDERS = "preorders", "Pre-order terms"
        OTHER = "other", "Other"

    retailer = models.ForeignKey("Retailer", on_delete=models.CASCADE, related_name="evidence")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    statement = models.CharField(
        max_length=300, help_text="One factual sentence anyone can check, for example “Registered at Companies House "
        "as Example Cards Ltd, company number 01234567.” No opinion, no score.")
    source_url = models.URLField("where to check it", max_length=500, blank=True,
                                 help_text="The page that shows it: the shop's own terms, Companies House and so on.")
    source_note = models.CharField("source, when there is no page", max_length=200, blank=True,
                                   help_text="For example “The shop's email to us of 12 Dec 2026”.")
    checked_on = models.DateField("checked on")
    approved = models.BooleanField("approved to show", default=False,
                                   help_text="Shown on the shop's scorecard only once ticked. Only the owner can tick it.")
    approved_on = models.DateField(null=True, blank=True, editable=False)
    shop_reply = models.CharField("the shop's reply", max_length=500, blank=True,
                                  help_text="What the shop says about it, shown beside it while it is checked again.")
    reply_on = models.DateField("reply received on", null=True, blank=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["retailer", "kind", "position", "pk"]
        verbose_name = "shop evidence"
        verbose_name_plural = "shop evidence"

    def __str__(self):
        return f"{self.retailer}: {self.get_kind_display()}"

    def clean(self):
        if not self.source_url and not self.source_note:
            raise ValidationError("Say where it can be checked: a page, or a note of where it was found.")
        if self.shop_reply and not self.reply_on:
            raise ValidationError({"reply_on": "Give the day the shop's reply came."})


class ShopNote(models.Model):
    """Each time the owner set a shop aside on Crawl health, brought it back or deleted it, or put it on the priority
    list or took it off, with the reason and when: the shop's history, kept after the shop is deleted (its name and
    slug are copied), so "why did I get rid of that shop?" always has an answer. The owner, 14 Dec 2026."""

    class Reason(models.TextChoices):
        CLOSED_FOR_NOW = "closed_for_now", "Temporarily closed"
        AWAY = "away", "Holiday or family emergency"
        BLOCKED = "blocked", "Blocks our reader (bot protection)"
        BROKEN = "broken", "Website does not work"
        CLOSED_DOWN = "closed_down", "Closed down"
        OTHER = "other", "Something else"
        BACK = "back", "Back to normal"
        DELETED = "deleted", "Deleted"
        PRIORITY = "priority", "Added to the priority list"
        PRIORITY_OFF = "priority_off", "Taken off the priority list"
        OPTED_OUT = "opted_out", "Asked not to be on RipRaptor"
        OPTED_BACK = "opted_back", "Asked to come back"
        LABELLED = "labelled", "Shop check label set"

    retailer = models.ForeignKey(Retailer, on_delete=models.SET_NULL, null=True, blank=True, related_name="notes")
    shop_name = models.CharField("shop", max_length=120)
    shop_slug = models.SlugField(max_length=120, db_index=True)
    reason = models.CharField(max_length=20, choices=Reason.choices)
    why_deleted = models.CharField("deleted because", max_length=20, choices=Reason.choices, blank=True,
                                   help_text="For a deletion: the reason chosen with it.")
    note = models.CharField(max_length=200, blank=True)
    at = models.DateTimeField("when", default=timezone.now, db_index=True)
    by = models.CharField("who", max_length=150, blank=True)

    # The reasons a shop can be set aside for, in the order the menu offers them.
    ASIDE = [Reason.CLOSED_FOR_NOW, Reason.AWAY, Reason.BLOCKED, Reason.BROKEN, Reason.CLOSED_DOWN, Reason.OTHER]

    class Meta:
        ordering = ["-at", "-pk"]
        verbose_name = "shop note"

    def __str__(self):
        return f"{self.shop_name}: {self.get_reason_display()}"

    @classmethod
    def record(cls, retailer, reason, note="", by="", why_deleted=""):
        return cls.objects.create(retailer=retailer, shop_name=retailer.name, shop_slug=retailer.slug, reason=reason,
                                  note=note[:200], by=by[:150], why_deleted=why_deleted)


class ShopOptOut(models.Model):
    """A shop that asked not to be on RipRaptor, by its web address (catalogue/opt_out.py). Kept for good: nothing at
    this address is read, added or switched on while it stands. It names the business, never the person who asked."""

    class How(models.TextChoices):
        FORM = "form", "The Remove my shop page"
        EMAIL = "email", "An email"
        OTHER = "other", "Another way"

    host = models.CharField("web address", max_length=200, unique=True,
                            help_text="The shop's address without www, for example examplecards.co.uk. Addresses inside "
                                      "it (shop.examplecards.co.uk) are covered too.")
    name = models.CharField("shop", max_length=120)
    asked_on = models.DateField("asked on", default=timezone.localdate)
    how = models.CharField("how they asked", max_length=10, choices=How.choices, default=How.EMAIL)
    note = models.CharField(max_length=300, blank=True, help_text="Anything worth keeping. Never shown to anyone else.")
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    lifted_at = models.DateTimeField("ended", null=True, blank=True, editable=False)
    lifted_note = models.CharField(
        "why it ended", max_length=300, blank=True,
        help_text="Only when the shop asks to come back: who asked, and when. Writing this ends the opt-out; the shop "
                  "stays off until you switch it on or add it.")

    class Meta:
        ordering = ["-asked_on", "name"]
        verbose_name = "shop that asked to stay off"
        verbose_name_plural = "shops that asked to stay off"

    def __str__(self):
        return f"{self.name} ({self.host})"

    def clean(self):
        from . import opt_out

        self.host = opt_out.host_of(self.host)
        if "." not in self.host or self.host in opt_out.SHARED:
            raise ValidationError({"host": "Give the shop's own address, for example examplecards.co.uk."})


class RobotsRecord(models.Model):
    """What a shop's robots.txt said to us, and when: one row for each answer that differs from the one before, with the
    first and the last day it was seen and how often it was looked at (catalogue/robots.py). The audit trail the owner's
    brief of 21 Dec 2026 asked for: "Maintain an audit trail of crawling restrictions, checks and retailer exclusions"."""

    class Outcome(models.TextChoices):
        OPEN = "open", "Lets us read its products"
        CLOSED = "closed", "Asks us not to read its products"
        NONE = "none", "Has no robots.txt"
        REFUSED = "refused", "Turned us away"
        UNREADABLE = "unreadable", "Could not be read"

    origin = models.CharField("address", max_length=250, db_index=True)
    retailer = models.ForeignKey(Retailer, on_delete=models.SET_NULL, null=True, blank=True, related_name="robots_records",
                                 verbose_name="shop")
    outcome = models.CharField("what it said", max_length=12, choices=Outcome.choices, db_index=True)
    closes = models.CharField("closed to us", max_length=200, blank=True,
                              help_text="Of the pages RipRaptor would ask for, the ones it closes.")
    delay = models.DecimalField("seconds it asks between requests", max_digits=5, decimal_places=1, null=True, blank=True)
    said = models.TextField("the rules that apply to us", blank=True)
    first_at = models.DateTimeField("first seen", default=timezone.now)
    last_at = models.DateTimeField("last checked", default=timezone.now, db_index=True)
    checks = models.PositiveIntegerField("times checked", default=1)

    class Meta:
        ordering = ["-last_at", "-pk"]
        verbose_name = "robots.txt check"

    def __str__(self):
        return f"{self.origin}: {self.get_outcome_display()}"


class RemovedShop(models.Model):
    """A shop the owner deleted in Admin, so the shop list in setup_shops (run by every update) does not add it
    back. Adding a shop with the same slug or address again, in Admin or with discover_shops, forgets it."""

    slug = models.SlugField(max_length=120, unique=True)
    name = models.CharField(max_length=120)
    host = models.CharField(max_length=200, blank=True, db_index=True)
    removed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @staticmethod
    def host_of(website):
        """The address's host without www., so https://www.shop.co.uk/ and http://shop.co.uk match."""
        return (urlparse(website or "").hostname or "").removeprefix("www.")

    @classmethod
    def matching(cls, slug, website):
        host = cls.host_of(website)
        return cls.objects.filter(Q(slug=slug) | Q(host=host) if host else Q(slug=slug))

    @classmethod
    def record(cls, retailer, why=""):
        """Remember that the owner deleted ``retailer``, and tell its row on Add shops (ShopToAdd.remember_removed)."""
        now = timezone.now()
        cls.objects.update_or_create(slug=retailer.slug, defaults={
            "name": retailer.name, "host": cls.host_of(retailer.website), "removed_at": now,
        })
        ShopToAdd.remember_removed(retailer, why, now)

    @classmethod
    def covers(cls, slug, website):
        return cls.matching(slug, website).exists()

    @classmethod
    def forget(cls, retailer):
        cls.matching(retailer.slug, retailer.website).delete()


class DiscordChannel(models.Model):
    """One channel on the owner's Discord that RipRaptor posts to (catalogue/discord.py), set up in admin: its
    webhook address, which updates and games it gets, how often, and the name and picture its posts show.

    Anyone holding a webhook address can post to its channel, so admin never shows more than its last
    characters. It is in the database and so in its backups."""

    EVERY = [(10, "Every 10 minutes"), (30, "Every 30 minutes"), (60, "Every hour"), (180, "Every 3 hours"),
             (360, "Every 6 hours"), (1440, "Once a day")]

    label = models.CharField("channel", max_length=80, help_text="For you, for example #restocks.")
    webhook_url = models.CharField("webhook address", max_length=300)
    is_active = models.BooleanField("posting", default=True, help_text="Off stops this channel's posts.")
    restocks = models.BooleanField("back in stock", default=False, help_text="A UK shop has a product in stock again.")
    preorders = models.BooleanField("pre-orders open", default=False, help_text="A UK shop opens pre-orders.")
    price_drops = models.BooleanField("price drops", default=False,
                                      help_text="A product's cheapest delivered price falls below yesterday's.")
    drop_days = models.BooleanField("out today", default=False, help_text="A set's release day, from 8am.")
    games = models.ManyToManyField(Game, blank=True, related_name="+",
                                   help_text="Only these games. None ticked means every game.")
    sets = models.ManyToManyField(
        "ProductSet", blank=True, related_name="+",
        help_text="Only these sets, for example 30th Celebration: type a set's name to add it. Chosen, only their "
                  "products post here, whatever the games above. None means every set. Swap them when another set "
                  "is the one people want.",
    )
    min_drop_percent = models.PositiveSmallIntegerField(
        "smallest price drop (%)", default=5, validators=[MinValueValidator(1), MaxValueValidator(50)],
        help_text="How far below yesterday's cheapest delivered price a price must fall to be posted.",
    )
    every_minutes = models.PositiveSmallIntegerField(
        "how often", choices=EVERY, default=10,
        help_text="Each update posts here at most this often, with what happened since in one post. Restocks still "
                  "in stock and pre-orders still open are kept for the next post; older news is left out.",
    )
    per_post = models.PositiveSmallIntegerField(
        "products per post", default=8, validators=[MinValueValidator(1), MaxValueValidator(10)],
        help_text="1 to 10, newest first. More than that wait for the next post.",
    )
    username = models.CharField("name shown", max_length=80, blank=True,
                                help_text="Empty: the name you gave the webhook in Discord.")
    use_logo = models.BooleanField("RipRaptor logo as the picture", default=True,
                                   help_text="Off: the picture you gave the webhook in Discord.")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["label"]
        verbose_name = "Discord channel"

    def __str__(self):
        return self.label

    @property
    def webhook_hint(self):
        """The address's last characters, enough to tell two apart and never enough to post with."""
        return f"ends ...{self.webhook_url[-4:]}" if self.webhook_url else "not set"


class DiscordPost(models.Model):
    """One piece of news catalogue/discord.py has posted to one channel, so it is posted there once. Its key
    starts with the channel ("3:" or "env:"); "<channel>:seeded-<kind>" marks that the channel's first run for a
    kind has noted what was already there (kind "noted"). Kept 30 days."""

    key = models.CharField(max_length=120, unique=True)
    kind = models.CharField(max_length=20)
    channel = models.ForeignKey(DiscordChannel, on_delete=models.CASCADE, null=True, blank=True, related_name="posts",
                                help_text="Empty for the address in .env.")
    posted_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-posted_at"]
        verbose_name = "Discord post"

    def __str__(self):
        return self.key


class PreorderOpen(models.Model):
    """One time a shop opened pre-orders on a product it already listed as out of stock.

    Written by ``pricing.record_check``, like Restock: a listing that flips back and forth within two
    hours counts once, marketplaces are left out, and a listing seen for the first time never counts,
    because the first read of a shop is not a shop opening anything.
    """

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="preorder_opens")
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="preorder_opens")
    listing = models.ForeignKey(Listing, on_delete=models.SET_NULL, null=True, blank=True, related_name="preorder_opens")
    at = models.DateTimeField(default=timezone.now, db_index=True)
    price = models.DecimalField(max_digits=9, decimal_places=2, help_text="Delivered price when pre-orders opened.")
    delivery_known = models.BooleanField(default=True, help_text="Off when the price is the item price alone.")

    class Meta:
        ordering = ["-at"]
        verbose_name = "pre-order opening"

    def __str__(self):
        return f"{self.product} at {self.retailer}, {self.at:%d %b %H:%M}"


class Release(models.Model):
    """One set a release source announced: a publisher's page, a community database or a shop's title.

    Written by catalogue/releases.py. A set is added and its date published only when the source is
    official with a full date, or two sources agree on the day; everything else waits for the owner on
    the Things to check page. One row per game, source and name, so a row the owner dismissed stays
    dismissed however often the source repeats it.
    """

    class Precision(models.TextChoices):
        DAY = "day", "Day"
        MONTH = "month", "Month only"
        NONE = "none", "No date"

    class Status(models.TextChoices):
        PENDING = "pending", "Waiting for a tap"
        ACCEPTED = "accepted", "Set added"
        DISMISSED = "dismissed", "Not a set"

    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="releases")
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=20, blank=True)
    release_date = models.DateField(null=True, blank=True)
    precision = models.CharField(max_length=5, choices=Precision.choices, default=Precision.NONE)
    source = models.CharField(max_length=40, help_text="The release source, or shop:<shop> for a shop's title.")
    source_url = models.URLField(max_length=500, blank=True)
    official = models.BooleanField(default=False, help_text="On when the source is the game's publisher.")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    product_set = models.ForeignKey(
        ProductSet, on_delete=models.SET_NULL, null=True, blank=True, related_name="releases", verbose_name="set",
    )
    note = models.CharField(max_length=300, blank=True, help_text="The shop's title, for a row from a shop.")
    first_seen_at = models.DateTimeField(default=timezone.now)
    last_seen_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-first_seen_at"]
        unique_together = [("game", "source", "name")]
        verbose_name = "announced set"

    def __str__(self):
        return f"{self.name} ({self.source})"


class ScheduledRelease(models.Model):
    """One line of the owner's release schedule (catalogue/schedule.py): a set, a product or an event, with the
    day it is due and how sure that day is. The owner, 16 Dec 2026, with a list of 36 drops: "add these drops to our
    calendar so we ensure the shop is ready to sync and display them. It needs to be able to do this dynamically as
    we add to the schedule".

    A line goes on the site by itself VISIBLE_DAYS before its day (catalogue/schedule.py bring_on): its set, dated,
    with the products the file lists, shown as dropping soon until the day. The owner, 17 Dec 2026: "I add the
    release schedule then the set gets added with the products all by itself ... Sets should only be visible 60
    days in advance to allow for Google to find the new urls". A line marked hidden never goes on the site.
    """

    class DateStatus(models.TextChoices):
        OFFICIAL = "official", "Official"
        REPORTED = "reported", "Reported"
        TBA_MONTH = "tba_month", "Month only"
        TBA_QUARTER = "tba_quarter", "Quarter only"
        TBA = "tba", "Not announced"

    class Visibility(models.TextChoices):
        ADMIN = "admin", "Admin only"
        PUBLIC = "public", "Public"
        HIDDEN = "hidden", "Never on the site"

    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="scheduled")
    name = models.CharField(max_length=120)
    code = models.CharField(max_length=20, blank=True)
    key = models.CharField(max_length=160, help_text="What makes it the same line at the next upload.")
    release_type = models.CharField(max_length=40, blank=True)
    language = models.CharField(max_length=30, blank=True)
    region = models.CharField(max_length=30, blank=True)
    release_date = models.DateField(null=True, blank=True)
    prerelease_start = models.DateField(null=True, blank=True)
    prerelease_end = models.DateField(null=True, blank=True)
    date_status = models.CharField(max_length=12, choices=DateStatus.choices, default=DateStatus.REPORTED)
    source_name = models.CharField(max_length=80, blank=True)
    source_url = models.URLField(max_length=500, blank=True)
    source_checked = models.DateField(null=True, blank=True)
    visibility = models.CharField(max_length=6, choices=Visibility.choices, default=Visibility.ADMIN)
    notes = models.CharField(max_length=300, blank=True)
    added_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["release_date", "name"]
        unique_together = [("game", "key")]
        verbose_name = "scheduled release"

    def __str__(self):
        return f"{self.name} ({self.game})"


class ScheduledProduct(models.Model):
    """A product the owner's release schedule lists for one of its lines (a product_name in the file), with the
    barcode and picture the file gives and how sure it says they are. It becomes a product on the site when its
    line does (catalogue/schedule.py bring_on), and keeps the product it became."""

    release = models.ForeignKey(ScheduledRelease, on_delete=models.CASCADE, related_name="products")
    name = models.CharField(max_length=200, help_text="As the file names it, such as Booster Box 36 packs.")
    barcode = models.CharField(max_length=20, blank=True)
    barcode_status = models.CharField(max_length=200, blank=True)
    image_url = models.URLField(max_length=1000, blank=True)
    image_page_url = models.URLField(max_length=500, blank=True)
    image_status = models.CharField(max_length=200, blank=True)
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name="scheduled_as")
    problem = models.CharField(max_length=200, blank=True, help_text="Why it is not on the site yet, if it is not.")
    added_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["release", "name"]
        unique_together = [("release", "name")]
        verbose_name = "scheduled product"

    def __str__(self):
        return f"{self.name} ({self.release.name})"


class ReleaseSourceState(models.Model):
    """When one release source was last read, what it gave and when it is read next."""

    name = models.CharField(max_length=40, unique=True)
    last_ok_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=200, blank=True)
    signals_found = models.PositiveIntegerField(default=0)
    next_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    # Web pages fetched from this source today, so every page-reading source together stays under its daily cap.
    pages_day = models.DateField(null=True, blank=True)
    pages_today = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["name"]
        verbose_name = "release source"

    def __str__(self):
        return self.name


def alert_token():
    import secrets

    return secrets.token_urlsafe(24)


class StockAlert(models.Model):
    """One email address waiting to hear when one product is back in stock, or, with a price (Track price on
    the product page), in stock at a shop for that price or less delivered.

    The address is kept for this and nothing else. It is confirmed by a link
    before anything else is sent, deleted as soon as its one email has gone,
    and deleted unconfirmed after a week, confirmed after six months, or once
    the time the visitor chose to keep looking has passed. Every email carries
    a link that deletes it at once.
    """

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="stock_alerts")
    email = models.EmailField(max_length=254)
    token = models.CharField(max_length=40, unique=True, default=alert_token)
    created_at = models.DateTimeField(default=timezone.now)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    max_price = models.DecimalField(
        "most it will pay, delivered", max_digits=7, decimal_places=2, null=True, blank=True,
        help_text="A price alert: sent when a shop has it in stock for this or less, delivered. Empty for back in stock.",
    )
    watch_days = models.PositiveSmallIntegerField(
        "keep looking for (days)", null=True, blank=True,
        help_text="Counted from the confirmation. Empty: up to six months.",
    )

    class Meta:
        unique_together = [("product", "email")]
        ordering = ["-created_at"]
        verbose_name = "stock or price alert"

    def __str__(self):
        return f"{self.product} for {self.email}"


class DropAlert(models.Model):
    """One email address waiting to hear about one set's drop (the drop tracker, catalogue/drops.py).

    Kept like a StockAlert: for this and nothing else, confirmed by a link before anything else is sent,
    and every email carries a link that deletes it at once. Up to three emails, each sent once: when a shop
    opens pre-orders before the drop, the morning before a day-dated drop (again if the day moves) and on its
    morning. It is deleted after the drop-day email, when the drop has passed, unconfirmed after a week, or
    after a year.
    """

    product_set = models.ForeignKey(ProductSet, on_delete=models.CASCADE, related_name="drop_alerts", verbose_name="set")
    email = models.EmailField(max_length=254)
    token = models.CharField(max_length=40, unique=True, default=alert_token)
    created_at = models.DateTimeField(default=timezone.now)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirm_sent_at = models.DateTimeField("confirmation sent", null=True, blank=True)
    preorder_sent_at = models.DateTimeField("pre-order email sent", null=True, blank=True)
    eve_sent_at = models.DateTimeField("day-before email sent", null=True, blank=True)
    eve_for = models.DateField(
        "day-before email was for", null=True, blank=True,
        help_text="The drop day the day-before email named. When the set's date moves, it is sent again for the new day.",
    )
    day_sent_at = models.DateTimeField("drop-day email sent", null=True, blank=True)
    restocks_asked = models.BooleanField(
        "restock emails asked for", default=False,
        help_text="Asked for every alert (the home page's drop spotlight): restock emails after the drop too. They "
                  "start when the confirm link is pressed.",
    )
    restocks = models.BooleanField(
        "restock emails", default=False,
        help_text="For 30 days after the drop, an email when one of its products comes into stock at a UK shop at a "
                  "fair price (catalogue/drop_alerts.py). Kept after the drop-day email while on.",
    )
    restock_seen = models.JSONField(
        "in stock when last looked", null=True, blank=True, editable=False,
        help_text="The drop's products in stock at a fair price when last emailed or looked at: only others are new.",
    )
    restock_sent_at = models.DateTimeField("last restock email", null=True, blank=True)

    class Meta:
        unique_together = [("product_set", "email")]
        ordering = ["-created_at"]
        verbose_name = "drop reminder"

    def __str__(self):
        return f"{self.product_set} for {self.email}"


class SearchAlert(models.Model):
    """One email address waiting to hear when products it described come into stock (catalogue/search_alerts.py).

    The description is a game, and optionally a product type, a language and the most the visitor will pay
    delivered. Kept like a StockAlert: for this and nothing else, confirmed by a link before anything else is
    sent, and every email carries a link that deletes it at once. Deleted unconfirmed after a week and six
    months after it was confirmed. Its emails name products and RipRaptor's pages for them, never a shop.
    """

    email = models.EmailField(max_length=254)
    token = models.CharField(max_length=40, unique=True, default=alert_token)
    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="search_alerts")
    product_type = models.CharField("product type", max_length=30, choices=Product.Type.choices, blank=True,
                                    help_text="Empty for any type.")
    language = models.CharField(max_length=8, blank=True, help_text="A language filter code (catalogue/languages.py "
                                "FILTER), or empty for any language.")
    max_price = models.DecimalField("most it will pay, delivered", max_digits=7, decimal_places=2, null=True,
                                    blank=True, help_text="Empty for any price.")
    created_at = models.DateTimeField(default=timezone.now)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirm_sent_at = models.DateTimeField("confirmation sent", null=True, blank=True)
    sent_at = models.DateTimeField(
        "last match email", null=True, blank=True,
        help_text="Also the claim: a run sets it before sending, so a second run at the same moment sends nothing.",
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "search alert"
        indexes = [models.Index(fields=["email"])]

    def __str__(self):
        return f"{self.game} {self.product_type or 'any type'} for {self.email}"


class PushDevice(models.Model):
    """One phone or computer that hears an email address's alerts as push notifications (catalogue/push.py), beside
    their emails. The owner, 30 Nov 2026: "could it send push notifications for all alerts?".

    ``endpoint`` is the notification address the device's browser gave when its owner pressed Notify this device
    too: an address at the browser maker's push service, with the two keys a message to it is encrypted with. It
    names a browser, not a person. Kept for alerts and nothing else, and deleted when its owner turns notifications
    off, when the push service says it no longer works, or when its email address has no alert left."""

    email = models.EmailField(max_length=254, db_index=True, help_text="The address whose alerts this device hears.")
    endpoint = models.CharField("notification address", max_length=600, unique=True)
    p256dh = models.CharField("device key", max_length=120)
    auth = models.CharField("device secret", max_length=40)
    created_at = models.DateTimeField(default=timezone.now)
    last_sent_at = models.DateTimeField(null=True, blank=True)
    failures = models.PositiveSmallIntegerField("sends failed in a row", default=0)

    class Meta:
        verbose_name = "notification device"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.email} on {self.service}"

    @property
    def service(self):
        """The push service the device's address is at, which says the browser: Google's for Chrome and the app."""
        from urllib.parse import urlsplit

        return urlsplit(self.endpoint).hostname or ""


class SearchAlertSent(models.Model):
    """One product a search alert has emailed about, so it is not emailed again while it keeps matching.

    ``gone_at`` is set when it stops matching (sold out, or over the price). It is emailed again only after
    that and at least SEND_AGAIN_DAYS after the last time. Deleted with its alert."""

    alert = models.ForeignKey(SearchAlert, on_delete=models.CASCADE, related_name="sent")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="+")
    sent_at = models.DateTimeField()
    gone_at = models.DateTimeField("stopped matching", null=True, blank=True)

    class Meta:
        unique_together = [("alert", "product")]
        verbose_name = "search alert product sent"

    def __str__(self):
        return f"{self.product_id} for alert {self.alert_id}"


class DailyPageView(models.Model):
    """How many times a kind of page was opened on one day. No personal data."""

    class Kind(models.TextChoices):
        HOME = "home", "Home"
        PRODUCT = "product", "Product"
        GAME = "game", "Game"
        SET = "set", "Set"
        SEARCH = "search", "Search"
        SWIPE = "swipe", "Swipe"
        DEALS = "deals", "Deals"
        NEW = "new", "Latest drops"
        WATCHLIST = "watchlist", "Watchlist"
        WATCHED = "watched", "Watchlist rows"   # one per product on a loaded watchlist, keyed by slug
        INSTALL = "install", "Home screen"     # keyed by event: shown, added, dismissed, opened
        ALERTS = "alerts", "Stock alerts"     # keyed by event: asked, confirmed, sent, stopped
        TAPS = "taps", "Compare taps"         # keyed "where:page": a Compare prices link pressed (catalogue/clicks.py)
        GUIDE = "guide", "Guides"             # keyed by guide address; "" the Guides page (guides/views.py)
        # The shop a counted product page led with, its Buy now (from 11 Nov 2026), keyed "shop id:product slug", for
        # the Shop performance report (web/shop_report.py). The owner: "how much our affiliate stores products are
        # being shown, clicked on, clicked buy".
        LEAD = "lead", "Shown first"
        OTHER = "other", "Other"

    date = models.DateField(db_index=True)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    key = models.CharField(max_length=220, blank=True)   # product, game or set slug
    hits = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("date", "kind", "key")]
        verbose_name = "page views for a day"
        verbose_name_plural = "page views by day"

    def __str__(self):
        return f"{self.date} {self.kind} {self.key}: {self.hits}"


class DailySearch(models.Model):
    """How often a search was made on one day and how many products it found."""

    date = models.DateField(db_index=True)
    query = models.CharField(max_length=100)
    results = models.PositiveIntegerField(default=0)
    hits = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = [("date", "query")]
        verbose_name = "searches for a day"
        verbose_name_plural = "searches by day"

    def __str__(self):
        return f"{self.date} {self.query!r}: {self.hits}"


class DailyVisitor(models.Model):
    """One visitor on one day, known only by a token that cannot be traced back.

    The token is a hash of the address and browser with a secret that changes
    every day, so the same person is one visitor for the day and a stranger
    again tomorrow. The country comes from the address and is all that is kept.
    ``returning`` says only that the browser had visited before: the cookie
    behind it holds a single "1" and nothing that identifies anyone.
    """

    date = models.DateField(db_index=True)
    token = models.CharField(max_length=32)
    country = models.CharField(max_length=2, blank=True)
    device = models.CharField(max_length=8, blank=True)    # mobile, tablet or desktop
    source = models.CharField(max_length=80, blank=True)   # the site that sent them, domain only; empty means typed or bookmarked
    returning = models.BooleanField(default=False)         # their browser carried the "been here before" cookie
    guide_reader = models.BooleanField(default=False)      # and the "read a guide before" one (guides/), from 27 Oct 2026
    views = models.PositiveIntegerField(default=0)         # pages they opened that day, so a scraper can be capped
    # When their first counted page of the day was opened (empty on rows from before 18 Oct 2026), so part of
    # a day can be compared with the same hours of another day, and the kind of that page with its slug, for
    # example "product:prismatic-evolutions-etb", "game:pokemon" or "home". Neither says who they are.
    first_seen = models.DateTimeField(null=True, blank=True)
    landing = models.CharField(max_length=120, blank=True)
    # Their browser ran the page's own script (site.js reports in once a page view, from 31 Oct 2026). Scanners and
    # scripts that only fetch pages never do, so from then on these are the people the dashboard counts. With it,
    # when they last opened a page and which (kind and slug, as ``landing``), for the dashboard's On the site now.
    browser = models.BooleanField(default=False)
    last_seen = models.DateTimeField(null=True, blank=True, db_index=True)
    last_page = models.CharField(max_length=120, blank=True)
    # Whether they opened a product page that day, so the dashboard can say how many who land on the home page go on
    # to a product (the owner, 2 Nov 2026: "Is that maybe a reason why people leave the site?"). Empty on rows from
    # before it was kept, which the dashboard leaves out.
    opened_product = models.BooleanField(null=True, blank=True, default=None)
    # Found to be a script though its browser ran the page (catalogue/automated.py), and left out of people: it sent
    # a shop link without our page, or was one of a flood of one-page visits from abroad with no link to us. The
    # owner, 7 Nov 2026, after 11,000 such "people" in a day: "fix the bot clicks and burst detection".
    automated = models.BooleanField(default=False)
    automated_why = models.CharField(max_length=8, blank=True, choices=[
        ("direct", "Sent a shop link without coming from our page"),
        ("flood", "One of a flood of short visits with no link to us"),
    ])

    class Meta:
        unique_together = [("date", "token")]
        verbose_name = "visitor for a day"
        verbose_name_plural = "visitors by day"

    def __str__(self):
        return f"{self.date} {self.country or '??'}"


class LiveVisitor(models.Model):
    """Someone on the site in the last few minutes, for the owner's Who is online page (web/online.py): their internet
    address, country, device, the site that sent them and the page they are on. Unlike DailyVisitor it holds the
    address, so it is kept only while they are here: a row is deleted LIVE_KEEP minutes after their last page
    (catalogue/online.py forget, run by the background reader every few minutes and hourly by tidy_all). Never in a
    report, an export or Insights. The owner, 7 Nov 2026: "so I can see the IP address and the location and how
    many people are online at any given point"."""

    date = models.DateField()
    token = models.CharField(max_length=32, unique=True)   # the day's visitor token, as DailyVisitor's
    ip = models.GenericIPAddressField(null=True, blank=True)
    country = models.CharField(max_length=2, blank=True)
    device = models.CharField(max_length=8, blank=True)
    source = models.CharField(max_length=80, blank=True)
    agent = models.CharField(max_length=200, blank=True)
    page = models.CharField(max_length=120, blank=True)    # kind and slug, as DailyVisitor.last_page
    path = models.CharField(max_length=200, blank=True)    # the address on our site, without its query
    browser = models.BooleanField(default=False)           # its browser ran the page
    first_seen = models.DateTimeField()
    last_seen = models.DateTimeField(db_index=True)

    class Meta:
        verbose_name = "visitor on the site now"
        verbose_name_plural = "visitors on the site now"

    def __str__(self):
        return f"{self.ip or '?'} {self.page}"


class OnlineCount(models.Model):
    """How many were on the site at a moment, taken every five minutes by the background reader (catalogue/online.py
    sample): people, and visits found or fetched automated. Counts only. Kept for ONLINE_DAYS days."""

    at = models.DateTimeField(unique=True)
    people = models.PositiveIntegerField(default=0)
    automated = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["at"]
        verbose_name = "count of people online"
        verbose_name_plural = "counts of people online"

    def __str__(self):
        return f"{self.at:%d %b %H:%M} {self.people}"


class AccuracyDay(models.Model):
    """The product accuracy score for one day, as the hourly tidy last measured it (catalogue/accuracy.py): the share of
    the products shown on the site with nothing wrong found. The owner, 8 Dec 2026: "Can we provide a product accuracy
    rating the higher the percentage the more accurate we are. The more duplicates products and other messed up ...
    score it down"."""

    date = models.DateField(unique=True)
    shown = models.PositiveIntegerField("products with a price now", default=0,
                                        help_text="Products shown on the site with a price to quote now (in stock or "
                                                  "on pre-order at a shop): what the score counts.")
    accurate = models.PositiveIntegerField("products with nothing wrong", default=0)
    complete = models.PositiveIntegerField(
        "products with a barcode and a set", null=True, blank=True,
        help_text="Empty on the days before 14 Dec 2026, when a missing barcode or set still scored accuracy down.")
    counts = models.JSONField(default=dict, blank=True,
                              help_text="{reason: products it counts} (catalogue/accuracy.py REASONS and GAPS). A "
                                        "product with several reasons counts once in the score.")
    measured_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-date"]
        verbose_name = "product accuracy for a day"
        verbose_name_plural = "product accuracy by day"

    @property
    def score(self):
        return self.accurate * 100 / self.shown if self.shown else None

    @property
    def completeness(self):
        """The share of the products counted with a barcode and a set, or None."""
        return self.complete * 100 / self.shown if self.shown and self.complete is not None else None

    def __str__(self):
        return f"{self.date}: {self.score:.1f}%" if self.shown else f"{self.date}: no products"


class ServerSample(models.Model):
    """One minute of the server: how busy its processors were, which programs used them, its memory and disk, as
    the background reader sampled it (catalogue/server_health.py). Kept for server_health.KEEP_DAYS."""

    at = models.DateTimeField(db_index=True)
    cpu = models.FloatField("processors busy (%)")
    cpus = models.PositiveSmallIntegerField("processors", default=1)
    load = models.FloatField("load average over a minute", default=0)
    memory_used_mb = models.PositiveIntegerField(default=0)
    memory_total_mb = models.PositiveIntegerField(default=0)
    disk_used_percent = models.PositiveSmallIntegerField(default=0)
    programs = models.JSONField(default=dict, blank=True, help_text="{program: percent of all the processors}")
    reader_work = models.JSONField(
        "the reader's processor time", default=dict, blank=True,
        help_text="{kind of work: seconds of processor time the background reader spent on it in the minute} "
                  "(catalogue/worker.py WORK).")
    held = models.BooleanField("new jobs held", default=False,
                               help_text="Whether the background reader was starting no new jobs, the processors "
                                         "being over Crawler settings' limit.")
    jobs = models.PositiveSmallIntegerField("jobs running", default=0)
    shop_requests = models.PositiveIntegerField("requests to shops in the minute", default=0)
    pages = models.PositiveIntegerField("pages served", default=0,
                                        help_text="Pages the website served in the minute before, Admin left out.")
    page_ms = models.PositiveIntegerField("average time to serve a page (ms)", null=True, blank=True)
    page_ms_slowest = models.PositiveIntegerField("slowest page (ms)", null=True, blank=True)
    pages_slow = models.PositiveIntegerField("pages over a second", default=0)
    requests = models.JSONField(
        "who the pages went to", default=dict, blank=True,
        help_text='{"who": {caller: [pages, ms]}, "what": {kind of page: [pages, ms]}, "by": {caller|kind: [pages, '
                  'ms]}, "other": {shape of address: [pages, ms]}} in the minute before '
                  "(catalogue/response_times.py).")

    class Meta:
        ordering = ["-at"]

    def __str__(self):
        return f"{self.at:%d %b %H:%M}: {self.cpu:.0f}%"


class WorkerState(models.Model):
    """The one row the background reader (run_worker) keeps: whether it is alive, paused and busy.

    The Crawl health page reads it and writes ``paused``; the worker writes the rest. There is no job
    table: the worker works out what to do from the shops and listings themselves.
    """

    # A heartbeat older than this means the worker has stopped: the hourly cron reads the shops instead.
    STALE_AFTER = timedelta(minutes=10)

    paused = models.BooleanField(default=False, help_text="Pause all: no shop is read or stock checked.")
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    jobs_done = models.PositiveIntegerField(default=0)
    last_job = models.CharField(max_length=120, blank=True)
    requests_last_hour = models.PositiveIntegerField(default=0)
    errors_last_hour = models.PositiveIntegerField(default=0)
    note = models.CharField(max_length=300, blank=True)
    memory_mb = models.PositiveIntegerField("memory used (MB)", null=True, blank=True)
    memory_limit_mb = models.PositiveIntegerField("memory limit (MB)", null=True, blank=True)
    # The shop reads in progress, as {"retailer": pk, "since": iso time}, written before each read so a
    # restart can close the runs they left open.
    in_flight = models.JSONField(default=list, blank=True)
    # When each owner notice was last sent, {subject: iso time}, so one is sent at most once a day.
    notices = models.JSONField(default=dict, blank=True)
    # A drop day (the Crawl health page): until this moment every shop is read at least every fast_minutes, so new
    # listings and stock show within minutes; after it each shop's own schedule applies again.
    fast_until = models.DateTimeField("faster reads until", null=True, blank=True)
    fast_minutes = models.PositiveSmallIntegerField("faster reads every (minutes)", default=15)
    # What eBay last said was left of the day's allowances, {"searches", "lookups", "reset", "asked_at"}, written
    # whenever a run or a check asks (ebay.allowances), for the Crawl health page.
    ebay_usage = models.JSONField(default=dict, blank=True)
    # The crawler controls (CrawlerSettings), written with each heartbeat: since when new jobs have been held for the
    # processors (empty while they are not), the processors' average over the settings' window, whether running jobs
    # are slowed, and every job running, as {"label", "since"}.
    held_since = models.DateTimeField("new jobs held since", null=True, blank=True)
    cpu_now = models.FloatField("processors busy over the window (%)", null=True, blank=True)
    slowed = models.BooleanField("running jobs slowed", default=False)
    running = models.JSONField(default=list, blank=True)
    # The card prices read (CrawlerSettings.cards_daily; catalogue/card_prices.py, kept here with the reader's own
    # state though cron runs it): a run going since, when the prices were last begun and last read to the end, when
    # the last run of any kind ended, what the last read of the prices said, and how the chase cards' pictures stand.
    cards_since = models.DateTimeField("card prices reading since", null=True, blank=True)
    cards_started_at = models.DateTimeField("card prices last started", null=True, blank=True)
    cards_prices_done_at = models.DateTimeField("card prices last read to the end", null=True, blank=True)
    cards_finished_at = models.DateTimeField("card prices last finished", null=True, blank=True)
    cards_note = models.CharField("card prices last read", max_length=500, blank=True)
    cards_pictures = models.JSONField(
        default=dict, blank=True,
        help_text='{"at": when pictures were last looked for, "have", "none", "waiting": chase cards with a picture, '
                  'with none at the source, and still to fetch, "saved": new that run, "tries": runs since the prices '
                  'were last read, "error": the first thing that went wrong}')

    class Meta:
        verbose_name = "background reader"

    def __str__(self):
        return "Background reader"

    @classmethod
    def current(cls):
        """The row, or None before the worker or Pause all has ever written it. Never writes."""
        return cls.objects.filter(pk=1).first()

    @classmethod
    def load(cls):
        """The row, created on first use."""
        return cls.objects.get_or_create(pk=1)[0]

    def alive(self, now=None):
        """True while the heartbeat is younger than ``STALE_AFTER``."""
        now = now or timezone.now()
        return self.heartbeat_at is not None and now - self.heartbeat_at < self.STALE_AFTER

    @classmethod
    def fast_read_minutes(cls, now=None):
        """The minutes every shop is read at least every while a drop day is on (fast_until ahead of ``now``), else 0."""
        now = now or timezone.now()
        return cls.objects.filter(pk=1, fast_until__gt=now).values_list("fast_minutes", flat=True).first() or 0

    @classmethod
    def beating_within(cls, minutes, now=None):
        """True when the worker's heartbeat is younger than ``minutes``: the cron fallback then stands aside."""
        now = now or timezone.now()
        return cls.objects.filter(pk=1, heartbeat_at__gt=now - timedelta(minutes=minutes)).exists()


class Helper(models.Model):
    """A computer of the owner's that reads shops for the background reader (catalogue/helper.py): it takes due
    Shopify shops, reads each one at the shop's own pace, several shops at once, and sends the pages back; the reader
    saves them through the importer it uses for its own reads. Known by a key made in Admin and shown once: only its
    SHA-256 is kept. The owner, 14 Dec 2026: "The idea is that a laptop could do way more shops at the same time"."""

    MOST_SHOPS = 20
    # Pages a second across every shop, at most. Shopify counts what one internet address asks of all its shops
    # together: at 4 a second the owner's laptop was refused by every shop it tried (HTTP 429) on 15 Dec 2026, some 80
    # of them in two hours. The server itself asks at most 3 a second of every kind of shop together.
    MOST_RATE = 3
    # After a shop tells a helper to slow down (HTTP 429) it is given no shop for REST_FIRST, twice as long for each
    # time after that up to REST_LONGEST, and reads at SLOW_RATE; each hour without one takes one off the count.
    REST_FIRST = timedelta(minutes=5)
    REST_LONGEST = timedelta(hours=1)
    REST_FORGET = timedelta(hours=1)
    SLOW_RATE = 1

    name = models.CharField(max_length=60, unique=True, help_text="Which computer this is, for example “Laptop”.")
    key_hash = models.CharField(max_length=64, unique=True, editable=False)
    is_active = models.BooleanField("reading", default=True, help_text="Untick to stop giving this computer shops.")
    max_shops = models.PositiveSmallIntegerField(
        "shops at once", default=8, validators=[MinValueValidator(1), MaxValueValidator(MOST_SHOPS)],
        help_text=f"How many different shops it reads at the same time, at most {MOST_SHOPS}. Each shop is still asked "
                  "one page at a time, at its own pace.")
    requests_per_second = models.PositiveSmallIntegerField(
        "pages a second, all shops together", default=2, validators=[MinValueValidator(1), MaxValueValidator(MOST_RATE)],
        help_text=f"The most pages it asks for each second across every shop, at most {MOST_RATE}. Each shop gets one "
                  "page a second at most, or less when it asked for a longer wait. After a shop asks it to slow down "
                  "(HTTP 429) it rests, then reads at one page a second for an hour or more.")
    # Kept by catalogue/helper.py (throttled): until when it is given no shop, how many times in a row it was asked to
    # slow down, and when it last was.
    rest_until = models.DateTimeField("resting until", null=True, blank=True, editable=False)
    throttled_streak = models.PositiveSmallIntegerField(default=0, editable=False)
    throttled_at = models.DateTimeField("last asked to slow down", null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField("last heard from", null=True, blank=True, editable=False)
    version = models.CharField(max_length=20, blank=True, editable=False)

    class Meta:
        ordering = ["name"]
        verbose_name = "laptop helper"

    def __str__(self):
        return self.name

    def slowed(self, now=None):
        """How many times in a row it has been asked to slow down, as it counts now: one comes off for each
        REST_FORGET since the last time."""
        if not self.throttled_streak or self.throttled_at is None:
            return 0
        now = now or timezone.now()
        return max(0, self.throttled_streak - int((now - self.throttled_at) / self.REST_FORGET))

    def resting(self, now=None):
        """Until when it is given no shop, or None."""
        now = now or timezone.now()
        return self.rest_until if self.rest_until is not None and self.rest_until > now else None

    def rate_now(self, now=None):
        """Pages a second it may ask now: its own setting (never over MOST_RATE), SLOW_RATE while it counts as slowed."""
        return self.SLOW_RATE if self.slowed(now) else max(1, min(self.requests_per_second, self.MOST_RATE))


class HelperRead(models.Model):
    """One shop read a helper took (catalogue/helper.py): handed out, its pages sent back, then saved by the reader.
    Its pages wait on disk (RIPRAPTOR_HELPER_DIR) until then and are deleted once saved."""

    class Status(models.TextChoices):
        READING = "reading", "Reading"
        WAITING = "waiting", "Waiting to be saved"
        SAVING = "saving", "Saving"
        SAVED = "saved", "Saved"
        FAILED = "failed", "Failed"
        HANDED_BACK = "handed_back", "Handed back"
        TIMED_OUT = "timed_out", "Timed out"
        THROTTLED = "throttled", "Asked to slow down"   # HTTP 429: nothing saved, the shop rests, so does the helper

    OPEN = (Status.READING, Status.WAITING, Status.SAVING)

    helper = models.ForeignKey(Helper, on_delete=models.CASCADE, related_name="reads")
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="helper_reads")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.READING, db_index=True)
    claimed_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    uploaded_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    parts = models.PositiveSmallIntegerField(default=0)
    bytes_sent = models.PositiveIntegerField("bytes sent (compressed)", default=0)
    bytes_read = models.PositiveBigIntegerField("bytes of pages", default=0)
    pages = models.PositiveIntegerField(default=0)
    fetch_seconds = models.PositiveIntegerField("reading took (seconds)", null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)
    run = models.ForeignKey(ImportRun, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-claimed_at"]
        verbose_name = "laptop helper read"

    def __str__(self):
        return f"{self.retailer} by {self.helper}"


class CrawlerSettings(models.Model):
    """The one row of the owner's controls for the background reader (catalogue/worker.py), edited in Admin and read by
    the reader every few seconds, so a change works within seconds, with no restart. The owner, 26 Nov 2026: the
    server ran at about 90% while the shops were read and 38% with reading paused, and "website responsiveness must
    take priority over background scraping activity".

    - At most ``max_jobs`` jobs (shop reads, stock checks, pre-order looks, the stockist finder, release scans) run at
      once. A scheduled command reading shops (the delivery check) counts as one.
    - The processors are measured every few seconds and averaged over ``cpu_window_seconds``. At ``cpu_pause_percent``
      or over, no new job starts; the jobs running finish as usual. Under ``cpu_resume_percent``, jobs start again.
    - At ``cpu_max_percent`` or over, each request a running job makes waits ``slow_seconds`` more, so they use less.
    - After a job starts, the next waits ``job_gap_seconds`` (a job ending does not start the wait again).
    - A shop goes unread for at most ``read_at_least_every_minutes`` (0: as long as its own setting says).
    """

    # What this server is best run with for the owner's aim (15 Dec 2026): "all shops read no longer than 3 hours and
    # the website still being usable". Admin's Use the recommended settings sets them in one tap; each can still be
    # changed by hand. Five jobs is four shops read at once and a slot for stock checks, with eBay's and Amazon's
    # hourly reads in a lane of their own (worker.MAX_MARKETPLACE_READS); the processor figures keep the website first.
    RECOMMENDED = {
        "read_at_least_every_minutes": 180, "quiet_read_every_minutes": 180,
        "max_jobs": 5, "one_read_memory_percent": 60, "job_gap_seconds": 1,
        "cpu_pause_percent": 85, "cpu_resume_percent": 70, "cpu_window_seconds": 60, "cpu_max_percent": 90,
        "slow_seconds": 2,
    }
    # The target when Read every shop at least every is 0 (each shop's own setting decides): the hour the lights on
    # Crawl health went by before the target was the owner's to set.
    TARGET_UNSET = 60

    max_jobs = models.PositiveSmallIntegerField(
        "Most jobs at once", default=1, validators=[MinValueValidator(1), MaxValueValidator(8)],
        help_text="Shop reads and stock checks running at the same time. 1 is gentlest on the website; more read the "
                  "shops sooner but take more of the processor. One is kept for stock checks, so 5 is four shops read "
                  "at once, the most. eBay and Amazon read in a lane of their own, on top. Never more than the "
                  "reader's threads (6 unless set).",
    )
    # The owner, 15 Dec 2026: the reader idled at about 55% of its memory, over the half then built in, so it read one
    # shop at a time whatever Most jobs at once said, and the laptop helper's reads queued to be saved.
    one_read_memory_percent = models.PositiveSmallIntegerField(
        "One shop at a time above (% of the reader's memory)", default=60,
        validators=[MinValueValidator(30), MaxValueValidator(70)],
        help_text="While the reader uses more than this share of its memory, it reads (or saves a laptop helper's "
                  "read of) one shop at a time, so two big reads never fill its memory together. Below it, up to "
                  "Most jobs at once less one. At 75% it restarts itself to hand the memory back, so this stays at "
                  "70 or under.",
    )
    cpu_pause_percent = models.PositiveSmallIntegerField(
        "Hold new jobs at (% busy)", default=75, validators=[MinValueValidator(10), MaxValueValidator(100)],
        help_text="When the processors are this busy or more, on average over the time below, no new job starts. "
                  "Jobs already running finish as usual.",
    )
    cpu_resume_percent = models.PositiveSmallIntegerField(
        "Start again under (% busy)", default=55, validators=[MinValueValidator(5), MaxValueValidator(95)],
        help_text="Held jobs start again once the processors are less busy than this. Keep it well under the figure "
                  "above, so jobs do not stop and start every few seconds.",
    )
    cpu_window_seconds = models.PositiveSmallIntegerField(
        "Measured over (seconds)", default=60, validators=[MinValueValidator(10), MaxValueValidator(600)],
        help_text="How long the processors' use is averaged over before it counts. Shorter reacts sooner; longer "
                  "ignores a moment's spike.",
    )
    cpu_max_percent = models.PositiveSmallIntegerField(
        "Slow running jobs at (% busy)", default=90, validators=[MinValueValidator(10), MaxValueValidator(100)],
        help_text="When the processors are this busy or more, jobs already running slow down, so the website gets "
                  "more of them.",
    )
    slow_seconds = models.PositiveSmallIntegerField(
        "Slow down by (seconds a request)", default=2, validators=[MaxValueValidator(30)],
        help_text="How much longer each request to a shop waits while running jobs are slowed. 0 never slows them.",
    )
    job_gap_seconds = models.PositiveSmallIntegerField(
        "Wait between jobs (seconds)", default=5, validators=[MaxValueValidator(600)],
        help_text="After one job starts, the next waits at least this long, so the slots fill one at a time. A job "
                  "ending does not start the wait again. 0 starts the next at the reader's next look, within 5 "
                  "seconds.",
    )
    # Card prices (catalogue/card_prices.py): Cardmarket's sealed prices and each set's chase cards with their
    # pictures, read once a morning when switched on, or when Read card prices now is tapped; Stop ends a read that is
    # running (the owner, 2 Dec 2026: "Add to the crawler setting to be able to start or stop"). Cron looks every
    # five minutes for what is due (read_card_prices) and runs it outside the background reader.
    cards_daily = models.BooleanField(
        "Read card prices every morning", default=True,
        help_text="Cardmarket's sealed prices and each set's chase cards with their pictures, read once a morning "
                  "from 06:44, with missing pictures tried again each hour. Off: nothing is read on its own; Read "
                  "card prices now still works.",
    )
    cards_asked_at = models.DateTimeField(null=True, blank=True, editable=False)   # Read card prices now
    cards_stop_at = models.DateTimeField(null=True, blank=True, editable=False)    # Stop
    read_at_least_every_minutes = models.PositiveIntegerField(
        "Read every shop at least every (minutes)", default=60, validators=[MaxValueValidator(7 * 24 * 60)],
        help_text="The target. No shop should go unread for longer than this: Crawl health calls a shop up to date "
                  "inside it, late up to twice it and not going after that, and a shop set to be read less often is "
                  "read this often anyway, unless it is quiet. The reader always takes the shop unread longest "
                  "first. 0 lets each shop's own Read every setting decide.",
    )
    quiet_read_every_minutes = models.PositiveIntegerField(
        "Read quiet shops every (minutes)", default=180, validators=[MaxValueValidator(24 * 60)],
        help_text="A shop is quiet when none of its prices or stock changed in the last 6 hours and nobody was shown "
                  "its price first or went to it from RipRaptor in the last 2 days. Quiet shops are read this often, "
                  "so the reader has more time for the busy ones; a change found makes it busy again. High priority "
                  "shops, eBay and Amazon are never quiet, and a drop day reads every shop faster. 0: no shop is "
                  "quiet. A change counts from each shop's next read.",
    )
    # What the bots may take of the website (web/bot_limit.py). The owner, 7 Dec 2026: "Can we not allocate a maximum
    # amount of resource for crawlers etc. Google is important as we need our new urls to be read but we can't break
    # the server". People are never limited.
    bots_search_share = models.PositiveSmallIntegerField(
        "Search engines' share (% of the processors)", default=25,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Google, Bing and the other search engines together use at most this much of the processors' time, "
                  "over a minute. Past it they are asked to come back in two minutes, which slows their reading "
                  "without losing any pages from search.",
    )
    bots_search_busy = models.PositiveSmallIntegerField(
        "Search engines wait at (% busy)", default=85, validators=[MinValueValidator(10), MaxValueValidator(100)],
        help_text="While the processors are this busy or more, over the last 30 seconds, search engines are asked "
                  "to come back later, so people and the reader come first.",
    )
    bots_other_share = models.PositiveSmallIntegerField(
        "Other bots' share (% of the processors)", default=10,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="Meta, OpenAI, Amazon, the SEO tools and every other bot or script, together.",
    )
    bots_other_busy = models.PositiveSmallIntegerField(
        "Other bots wait at (% busy)", default=70, validators=[MinValueValidator(10), MaxValueValidator(100)],
        help_text="While the processors are this busy or more, every other bot is asked to come back later.",
    )
    # A script calling itself Chrome is not a bot by its name (web/bot_limit.py, one address). The owner, 13 Dec 2026,
    # with Server health showing "Browsers" reading 225 product pages a minute and price checking held: "What is
    # killing the processors is it bots?".
    pages_per_address = models.PositiveSmallIntegerField(
        "Pages a minute from one address", default=60, validators=[MaxValueValidator(1000)],
        help_text="A visitor calling itself a browser that opens more pages than this in a minute, from one internet "
                  "address, is asked to come back in two minutes. No person reads this fast; a script reading the "
                  "whole site does. Search engines and other bots keep their own shares above. 0: no limit.",
    )

    class Meta:
        verbose_name = "crawler settings"
        verbose_name_plural = "crawler settings"

    def __str__(self):
        return "Crawler settings"

    def clean(self):
        if self.cpu_resume_percent is not None and self.cpu_pause_percent is not None \
                and self.cpu_resume_percent >= self.cpu_pause_percent:
            raise ValidationError({"cpu_resume_percent": "Make this lower than the figure new jobs are held at."})

    @classmethod
    def current(cls):
        """The row, or the defaults (unsaved) before it is first saved. One query, never writes."""
        return cls.objects.filter(pk=1).first() or cls(pk=1)

    @classmethod
    def load(cls):
        """The row, created on first use."""
        return cls.objects.get_or_create(pk=1)[0]

    def target_minutes(self):
        """The longest a shop should go unread, in minutes (Read every shop at least every; TARGET_UNSET at 0)."""
        return self.read_at_least_every_minutes or self.TARGET_UNSET

    def off_recommended(self):
        """[(the setting's name, its figure, the recommended one)] for each setting that is not as RECOMMENDED."""
        return [(str(self._meta.get_field(name).verbose_name), getattr(self, name), value)
                for name, value in self.RECOMMENDED.items() if getattr(self, name) != value]

    def summary(self):
        """The settings in one line, for the reader's log when they change."""
        quiet = f"quiet shops every {self.quiet_read_every_minutes}" if self.quiet_read_every_minutes else "no quiet shops"
        return (f"at most {self.max_jobs} job{'s' if self.max_jobs != 1 else ''} at once, one shop read at a time "
                f"over {self.one_read_memory_percent}% of its memory; new jobs held at "
                f"{self.cpu_pause_percent}% over {self.cpu_window_seconds}s, again under {self.cpu_resume_percent}%; "
                f"running jobs slowed {self.slow_seconds}s a request at {self.cpu_max_percent}%; "
                f"{self.job_gap_seconds}s between jobs; every shop at least every "
                f"{self.read_at_least_every_minutes or 'its own'} minutes, {quiet}; search engines up to "
                f"{self.bots_search_share}% of the processors, waiting at {self.bots_search_busy}%; other bots up to "
                f"{self.bots_other_share}%, waiting at {self.bots_other_busy}%; one address up to "
                f"{self.pages_per_address or 'any number of'} pages a minute")


class CheckAnswer(models.Model):
    """An answer to a Things to check row that the autopilot gave (catalogue/autopilot.py), or the owner's
    Not the same for products the loose duplicate rule pairs. Kept so the page can say what was done and
    why, and so the owner can undo it with one tap."""

    class Kind(models.TextChoices):
        LINK = "link", "Linked a shop's page"
        REFUSE = "refuse", "Not this product"
        HIDE = "hide", "Hid a price"
        TRUST = "trust", "Counted a doubtful price"
        MERGE = "merge", "Merged duplicates"
        APART = "apart", "Not the same product"
        ADD_SET = "add_set", "Added an announced set"
        CHECKED = "checked", "Checked, left as shown"
        HELD = "held", "Kept apart for now"
        # Claude's answers about an announced set (judge.act_set), each with Undo. ADD_SET above is Claude's too
        # when the answer has an ask.
        SAME_SET = "same_set", "Filed under a set the site has"
        NOT_SET = "not_set", "Not a set"
        SET_HELD = "set_held", "Set left unadded for now"
        # Claude's check of a new page a shop read made (new_pages.act), each with Undo.
        PUBLISH = "publish", "Published a new page"
        NOT_SEALED = "not_sealed", "Kept a new page off: not sealed"
        # An RRP Claude found on a cited page (rrp_finder.act), with Undo.
        FOUND_RRP = "found_rrp", "Found an RRP"
        # A price moved to the product it really is (catalogue/moves.py), with Undo: the owner's Another language or
        # Another product, the count rule's display or case of several, or Claude's.
        MOVE = "move", "Moved to another product"

    kind = models.CharField(max_length=10, choices=Kind.choices)
    by_owner = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    undone_at = models.DateTimeField(null=True, blank=True)
    what = models.CharField(max_length=300)
    why = models.CharField(max_length=300, blank=True)
    price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    # The shop's title when the answer was given: a Checked answer stands only while price and title are unchanged.
    title = models.CharField(max_length=300, blank=True)
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    other = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    listing = models.ForeignKey(Listing, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    shop_product = models.ForeignKey(ShopProduct, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    release = models.ForeignKey(Release, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    # A set the answer created, so undoing it can take the set away again.
    product_set = models.ForeignKey(ProductSet, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    # The Claude answer behind it, when Claude's judgement decided it.
    ask = models.OneToOneField("ClaudeAsk", on_delete=models.SET_NULL, null=True, blank=True, related_name="answer")
    # What a merge moved, so Undo can put it back (merge_duplicates.unmerge).
    undo_note = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "check answer"

    def __str__(self):
        return self.what


class ClaudeJudge(models.Model):
    """The one row of settings and state for the Claude judge (catalogue/judge.py), set from Things to check.

    The key itself is never stored here: it lives in a file only the site can read (judge.key_path), or in
    RIPRAPTOR_CLAUDE_API_KEY. Only its last four characters are kept, so the page can say which key it is.
    """

    class Effort(models.TextChoices):
        LOW = "low", "Low"
        MEDIUM = "medium", "Medium"
        HIGH = "high", "High"

    enabled = models.BooleanField(default=False)
    may_act = models.BooleanField("acts when sure", default=False)
    acting_since = models.DateTimeField(null=True, blank=True, help_text="When the owner last tapped Let Claude act.")
    # The owner, 15 Dec 2026, of possible duplicates Claude had rated and left on his list: "Auto-sort safe ones
    # yourself: same sure merge, different sure keep apart, do not leave them for me."
    sort_sure_pairs = models.BooleanField(
        "sorts the duplicate pairs it is sure of", default=True,
        help_text="Even while Claude only suggests: a pair it is sure is one product is merged when every rule "
                  "allows it, and a pair it is sure is two products is kept apart. Each has Undo. Switched off when "
                  "you undo several of Claude's acts in a week.",
    )
    sort_all = models.BooleanField(
        "sort everything", default=False,
        help_text="Claude works through every waiting row, run after run, rather than 25 an hour. Each act has Undo.",
    )
    model = models.CharField(max_length=40, default="claude-opus-5-5")
    effort = models.CharField(max_length=8, choices=Effort.choices, default=Effort.MEDIUM)
    monthly_budget_usd = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("100.00"))
    asked_at = models.DateTimeField(null=True, blank=True, help_text="When the owner tapped Ask Claude now.")
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_run_note = models.CharField(max_length=200, blank=True)
    problem = models.CharField(max_length=10, blank=True, help_text="key, credit, model, busy or bug.")
    problem_at = models.DateTimeField(null=True, blank=True)
    key_hint = models.CharField(max_length=4, blank=True)
    key_saved_at = models.DateTimeField(null=True, blank=True)
    key_checked_at = models.DateTimeField(null=True, blank=True, help_text="When Anthropic last accepted the key.")
    # The run going now, so the page can say how far it has got.
    running_since = models.DateTimeField(null=True, blank=True)
    # Cardmarket matching's last run (catalogue/cardmarket_match.py), for the dashboard.
    market_run_at = models.DateTimeField(null=True, blank=True)
    market_run_note = models.CharField(max_length=200, blank=True)
    run_asked = models.PositiveIntegerField(default=0)
    run_total = models.PositiveIntegerField(default=0)
    # What the run going now is doing before it asks anything, and what the last fault said, for the Claude page.
    run_stage = models.CharField(max_length=80, blank=True)
    problem_detail = models.CharField(max_length=200, blank=True)
    # The last few runs, newest first: {"at", "asked", "sorted", "suggested", "left", "spent", "note"}.
    runs = models.JSONField(default=list, blank=True)

    class Meta:
        verbose_name = "Claude judge"

    def __str__(self):
        return "Claude judge"

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    @classmethod
    def current(cls):
        """The row, or the defaults unsaved: a page that only shows it never writes."""
        return cls.objects.filter(pk=1).first() or cls(pk=1)


class ClaudeJob(models.Model):
    """One of Claude's jobs (judge.JOBS) as the owner set it on the Claude page (web/views.py claude_page): switched
    on or off, and with a monthly limit of its own within the judge's shared one. A job with no row is on, with no
    limit of its own. The owner, 3 Nov 2026, with Sort everything through $67 in three days: "control and set what it
    does in a settings menu"."""

    name = models.CharField(max_length=10, unique=True)
    on = models.BooleanField(default=True)
    monthly_budget_usd = models.DecimalField(
        "own monthly limit", max_digits=6, decimal_places=2, null=True, blank=True,
        help_text="US dollars this job alone may spend in a month. Empty: only the shared monthly limit applies, "
                  "except Ask Rip, which then stops at the server's ceiling (RIPRAPTOR_CLAUDE_MAX_MONTHLY_USD).")
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Claude job"

    def __str__(self):
        return self.name


class EbaySettings(models.Model):
    """The one row of owner settings for eBay (catalogue/ebay.py seller_rules), set on the eBay health page: the
    least positive feedback and number of ratings a seller needs for their item to be listed. Until it is saved, the
    defaults below, which were ebay.MIN_FEEDBACK and MIN_RATINGS. The owner, 15 Nov 2026: "Maybe add a seller rating
    config button"."""

    min_feedback = models.DecimalField("least positive feedback (%)", max_digits=4, decimal_places=1,
                                       default=Decimal("95.0"))
    min_ratings = models.PositiveIntegerField("least feedback ratings", default=50)
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "eBay setting"

    def __str__(self):
        return "eBay"

    @classmethod
    def current(cls):
        """The row, or the defaults unsaved: a page that only reads it never writes."""
        return cls.objects.filter(pk=1).first() or cls(pk=1)


class AskRipSettings(models.Model):
    """The one row of owner settings for Ask Rip (web/askrip.py), set on the Claude page: how many questions each
    person may ask a day, how many the whole site takes in a day, and the model that answers. Its switch and monthly
    limit are its ClaudeJob row. The owner, 13 Nov 2026: "Add a way to configure ask rips limit amount and chat
    model. In admin. As I need to be able to change this"."""

    per_person = models.PositiveSmallIntegerField("questions per person a day", default=5)
    per_day = models.PositiveIntegerField("questions a day across the site", default=500)
    model = models.CharField(max_length=40, default="claude-haiku-5-5")
    changed_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Ask Rip setting"

    def __str__(self):
        return "Ask Rip"

    @classmethod
    def current(cls):
        """The row, or the defaults unsaved: a page that only reads it never writes."""
        return cls.objects.filter(pk=1).first() or cls(pk=1)


class ClaudeAsk(models.Model):
    """One question put to Claude about one Things to check row, and its answer, cost and use.

    ``evidence`` is exactly what was sent. A row is asked again only when its evidence changes, at most
    three times. ``reserved_micros`` holds the most a request could cost until its real cost is known, so a
    request cut short still counts against the month's limit.
    """

    class Kind(models.TextChoices):
        FOUND = "found", "Found at another shop"
        OFFER = "offer", "A shop's price"
        PAIR = "pair", "Possible duplicates"
        SET = "set", "Announced set"
        RETAIL = "retail", "Set sold in shops"
        MARKET = "market", "Cardmarket match"
        PAGE = "page", "New page"
        RRP = "rrp", "RRP"
        ASK = "ask", "Ask Rip question"
        NOT_PRODUCT = "notpro", "Not a product"

    class Outcome(models.TextChoices):
        SENT = "sent", "Sent"
        ANSWERED = "answered", "Answered"
        REFUSED = "refused", "Declined"
        CUT_OFF = "cut_off", "Cut off"
        INVALID = "invalid", "Not understood"
        REJECTED = "rejected", "Refused by Anthropic"
        ERROR = "error", "Not sent"

    class Action(models.TextChoices):
        ACTED = "acted", "Acted"
        SUGGESTED = "suggested", "Suggested"
        STALE = "stale", "Row changed"
        NONE = "none", "Nothing"

    asked_at = models.DateTimeField(default=timezone.now, db_index=True)
    kind = models.CharField(max_length=6, choices=Kind.choices)
    row_key = models.CharField(max_length=60)
    fingerprint = models.CharField(max_length=64)
    model_asked = models.CharField(max_length=40)
    model_answered = models.CharField(max_length=40, blank=True)
    fallback = models.BooleanField(default=False, help_text="Part of the answer came from a model other than the one asked.")
    effort = models.CharField(max_length=8)
    outcome = models.CharField(max_length=8, choices=Outcome.choices, default=Outcome.SENT)
    refusal_category = models.CharField(max_length=40, blank=True)
    verdict = models.CharField(max_length=10, blank=True)
    confidence = models.CharField(max_length=6, blank=True)
    differences = models.JSONField(default=list, blank=True)
    reason = models.CharField(max_length=200, blank=True)
    evidence = models.JSONField(default=dict, blank=True)
    input_tokens = models.PositiveIntegerField(default=0)
    cache_write_tokens = models.PositiveIntegerField(default=0)
    cache_read_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    reserved_micros = models.PositiveBigIntegerField(default=0)
    cost_micros = models.PositiveBigIntegerField(default=0, help_text="US dollars times a million.")
    request_id = models.CharField(max_length=80, blank=True)
    batch_id = models.CharField(
        max_length=80, blank=True, db_index=True,
        help_text="The Message Batch it was sent in at half price, if any. Still Sent: it waits there.",
    )
    action = models.CharField(max_length=10, choices=Action.choices, default=Action.NONE)
    owner_answer = models.CharField(max_length=10, blank=True, help_text="same, different or hid: what the owner did.")
    shop_product = models.ForeignKey(ShopProduct, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    listing = models.ForeignKey(Listing, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    other = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    # An announced set (kind set): the row asked about; what Claude found for it (name, code, date, the set the
    # site has that it is the same as, and which of those a cited source states); the web searches it ran; and
    # the pages it cited, each {"url", "title", "cited_text", "official"}.
    release = models.ForeignKey(Release, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    set_answer = models.JSONField(default=dict, blank=True)
    web_searches = models.PositiveSmallIntegerField(default=0)
    sources = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-asked_at", "-pk"]
        indexes = [models.Index(fields=["row_key", "fingerprint"])]
        verbose_name = "Claude answer"

    def __str__(self):
        return f"{self.row_key}: {self.verdict or self.get_outcome_display()}"

    RESULT_WORDS = {
        Action.ACTED: "acted, listed under Sorted for you", Action.SUGGESTED: "suggested, waiting for you",
        Action.STALE: "the row changed meanwhile, so it was left", Outcome.REFUSED: "Claude declined to answer",
        Outcome.CUT_OFF: "the answer was cut off", Outcome.INVALID: "the answer was not understood",
        Outcome.REJECTED: "Anthropic refused the request", Outcome.ERROR: "not sent", Outcome.SENT: "no reply came back",
    }

    @property
    def subject(self):
        """What the question was about, in the owner's words, from what was sent: no extra query."""
        e = self.evidence or {}
        if self.kind == self.Kind.PAIR:
            return f"{(e.get('first') or {}).get('name', '')} and {(e.get('second') or {}).get('name', '')}"
        if self.kind == self.Kind.SET:
            return f"the announced set {e.get('announced_name', '')} for {e.get('game', '')}"
        if self.kind == self.Kind.RETAIL:
            return f"whether UK shops sell {e.get('set_name', '')} for {e.get('game', '')}"
        if self.kind == self.Kind.RRP:
            return f"the RRP of {e.get('name', '')}"
        if self.kind == self.Kind.ASK:
            return f'a shopper asked about {e.get("product", "")}: "{e.get("question", "")}"'
        ours =(e.get("ours") or {}).get("name", "")
        if self.kind == self.Kind.PAGE:
            shops = ", ".join(shop.get("shop", "") for shop in e.get("shops") or [])
            return f"the new page {ours} from {shops}" if shops else f"the new page {ours}"
        if self.kind == self.Kind.FOUND:
            return f'"{e.get("shop_title", "")}" at {e.get("shop", "")} for {ours}'
        return f"{ours} at {e.get('shop', '')}, £{e.get('price', '')}"

    @property
    def result(self):
        """What came of it."""
        if self.outcome == self.Outcome.ANSWERED:
            if self.kind == self.Kind.RETAIL and self.action == self.Action.ACTED:
                return "acted, the set is marked as not sold in UK shops"
            if self.kind == self.Kind.RRP and self.action == self.Action.ACTED:
                return "acted, the RRP is on the product page"
            if self.kind == self.Kind.PAGE and self.action == self.Action.ACTED:
                return ("acted, the page is on the site" if self.verdict == "sealed"
                        else "acted, the page is kept off the site")
            return self.RESULT_WORDS.get(self.action, "answered")
        return self.RESULT_WORDS.get(self.outcome, self.get_outcome_display())

    @property
    def found_date(self):
        """The release date an announced set's sources state, as a date, or None."""
        from datetime import date

        try:
            return date.fromisoformat((self.set_answer or {}).get("release_date") or "")
        except ValueError:
            return None

    VERDICT_WORDS = {"same": "same product", "different": "a different product", "unsure": "cannot tell",
                     "new": "a new set", "existing": "a set the site has", "not_a_set": "not a set",
                     "shops": "sold in shops", "not_shops": "sold only at events or direct",
                     "sealed": "a sealed product", "not_sealed": "not a sealed product",
                     "found": "found an RRP", "not_found": "found no RRP"}
    CONFIDENCE_WORDS = {"high": "sure", "medium": "fairly sure", "low": "not sure"}

    @property
    def summary(self):
        """"same product, sure", as the page shows Claude's answer under a row."""
        verdict = self.VERDICT_WORDS.get(self.verdict, self.verdict)
        if self.verdict == "unsure":
            return verdict
        return f"{verdict}, {self.CONFIDENCE_WORDS.get(self.confidence, self.confidence)}"


# The owner's catalogue as a spreadsheet (catalogue/workbook.py): a download, the file he sends back,
# and each change that file makes. Made, checked, applied and undone by `manage.py data_files`, never in
# a web request.

def data_token():
    import secrets

    return secrets.token_hex(6)


class DataExport(models.Model):
    """One spreadsheet made for the owner, and the values it was made with, so his upload is compared with
    what he downloaded rather than with what the site holds now."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Waiting"
        BUILDING = "building", "Being made"
        READY = "ready", "Ready"
        FAILED = "failed", "Failed"

    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED, db_index=True)
    token = models.CharField(max_length=12, default=data_token)
    # The one shop whose left-out items go in the file, when the owner chose one.
    left_out_retailer = models.ForeignKey(Retailer, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    started_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    downloaded_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    counts = models.JSONField(default=dict, blank=True)   # rows per sheet
    size_bytes = models.PositiveIntegerField(default=0)
    workbook = models.BinaryField(null=True, editable=False)
    # Gzipped JSON of the editable values as written: {"v": 1, "sheets": {sheet: {key: {column: value}}}}.
    base = models.BinaryField(null=True, editable=False)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "spreadsheet download"

    def __str__(self):
        return self.reference

    @property
    def reference(self):
        """The file number written into the workbook, so an upload finds the download it came from."""
        return f"RR-{self.pk}-{self.token}"

    @property
    def filename(self):
        return f"ripraptor-data-{timezone.localtime(self.created_at):%Y-%m-%d}-RR{self.pk}.xlsx"


class DataImport(models.Model):
    """One spreadsheet the owner uploaded: checked into a list of changes, then applied, discarded or undone."""

    class Status(models.TextChoices):
        QUEUED = "queued", "Waiting to be checked"
        CHECKING = "checking", "Being checked"
        CHECKED = "checked", "Checked"
        REFUSED = "refused", "Could not be read"
        APPLY_QUEUED = "apply_queued", "Waiting to make the changes"
        APPLYING = "applying", "Making the changes"
        APPLIED = "applied", "Changes made"
        UNDO_QUEUED = "undo_queued", "Waiting to undo"
        UNDOING = "undoing", "Being undone"
        UNDONE = "undone", "Undone"
        DISCARDED = "discarded", "Discarded"
        FAILED = "failed", "Failed"

    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    export = models.ForeignKey(DataExport, on_delete=models.SET_NULL, null=True, blank=True, related_name="imports")
    file_name = models.CharField(max_length=200)
    size_bytes = models.PositiveIntegerField(default=0)
    sha256 = models.CharField(max_length=64, db_index=True)
    upload = models.BinaryField(null=True, editable=False)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.QUEUED, db_index=True)
    # New on every check: an apply sent from an older preview is refused.
    check_token = models.CharField(max_length=12, blank=True)
    include_held = models.BooleanField(default=False)
    checked_at = models.DateTimeField(null=True, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    total = models.PositiveIntegerField(default=0)
    done = models.PositiveIntegerField(default=0)
    counts = models.JSONField(default=dict, blank=True)   # by state, by kind, and the sheets and columns not read
    note = models.CharField(max_length=300, blank=True)
    error = models.CharField(max_length=300, blank=True)
    backup_name = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "spreadsheet upload"

    def __str__(self):
        return self.file_name


class DataChange(models.Model):
    """One change an uploaded spreadsheet makes, in plain words, with what the site held when it was checked
    so it is made only if nothing changed since, and what undoing it needs."""

    class Kind(models.TextChoices):
        NEW_SET = "new_set", "New set"
        SET_FIELDS = "set_fields", "Set change"
        NEW_PRODUCT = "new_product", "New product"
        PRODUCT_FIELDS = "product_fields", "Product change"
        TAKE_OFF = "take_off", "Not this product"
        MOVE = "move", "Move a shop's page"
        HIDE = "hide", "Hide"
        SHOW = "show", "Show"
        MERGE = "merge", "Merge"
        APART = "apart", "Not the same"
        LINK = "link", "Link a shop's item"
        IGNORE = "ignore", "Not ours"
        REVIEW = "review", "Look again"
        LEFT_LINK = "left_link", "Link a left-out item"
        LEFT_IGNORE = "left_ignore", "Left-out item not ours"

    class State(models.TextChoices):
        READY = "ready", "Ready"
        HELD = "held", "Held for your say"
        PROBLEM = "problem", "Not made"
        CONFLICT = "conflict", "Changed on the site since your download"
        SAME = "same", "Already so"

    class Outcome(models.TextChoices):
        NONE = "", "Not made yet"
        APPLIED = "applied", "Made"
        SKIPPED = "skipped", "Left as it was"
        FAILED = "failed", "Failed"
        UNDONE = "undone", "Undone"
        UNDO_SKIPPED = "undo_skipped", "Not undone"

    data_import = models.ForeignKey(DataImport, on_delete=models.CASCADE, related_name="changes")
    step = models.PositiveSmallIntegerField()   # 1 to 7, the order changes are made in
    seq = models.PositiveIntegerField()
    sheet = models.CharField(max_length=20)
    row = models.PositiveIntegerField(default=0)   # the Excel row number
    kind = models.CharField(max_length=15, choices=Kind.choices)
    state = models.CharField(max_length=10, choices=State.choices, db_index=True)
    object_id = models.PositiveIntegerField(null=True, blank=True)
    target_id = models.PositiveIntegerField(null=True, blank=True)
    ref = models.CharField(max_length=40, blank=True)   # new1, new2 and so on, or the left-out key
    fields = models.JSONField(default=dict, blank=True)   # {field: [base, file, seen, new]}
    data = models.JSONField(default=dict, blank=True)   # a new row's values; a left-out item's title, link and barcode
    what = models.CharField(max_length=300)
    why = models.CharField(max_length=300, blank=True)
    warning = models.CharField(max_length=300, blank=True)
    outcome = models.CharField(max_length=12, choices=Outcome.choices, default=Outcome.NONE, blank=True)
    outcome_note = models.CharField(max_length=300, blank=True)
    answer = models.ForeignKey(CheckAnswer, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    undo = models.JSONField(default=dict, blank=True)
    applied_at = models.DateTimeField(null=True, blank=True)
    undone_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["step", "seq"]
        unique_together = [("data_import", "seq")]
        indexes = [models.Index(fields=["data_import", "state", "step", "seq"])]
        verbose_name = "spreadsheet change"

    def __str__(self):
        return self.what


# Refer a friend --------------------------------------------------------------------------------------
# The keyring promotion (catalogue/referrals.py). Email and postal addresses are kept only while they are
# needed and deleted by tidy_referrals; what stops one person claiming twice after that is PromoMark, a
# one-way fingerprint that cannot be turned back into an address.


def referral_code():
    import secrets

    return secrets.token_urlsafe(8)


class ReferralSettings(models.Model):
    """The one row of owner controls for the promotion."""

    is_on = models.BooleanField(
        "promotion on", default=False,
        help_text="Off ends the promotion at once: the pages say it has ended and every link in old emails stops "
                  "working, address forms included.",
    )
    keyrings_left = models.PositiveIntegerField(
        "keyrings left", default=0,
        help_text="Keyrings you still have to give. Each completed referral takes two (one each), and a cancelled one "
                  "gives them back. Under two left, nobody new can take part, but people already promised one can "
                  "still send their address.",
    )
    ends_on = models.DateField(
        "last day", null=True, blank=True,
        help_text="Optional. No new sign-ups or referrals after this day. People already promised a keyring can "
                  "still send their address.",
    )
    max_per_referrer = models.PositiveSmallIntegerField(
        "keyrings per person", default=1,
        help_text="Completed referrals one person can earn a keyring for.",
    )

    class Meta:
        verbose_name = "refer a friend setting"
        verbose_name_plural = "refer a friend settings"

    def __str__(self):
        return "Refer a friend"

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    @classmethod
    def current(cls):
        """The row, or the defaults unsaved: a page that only reads it never writes."""
        return cls.objects.filter(pk=1).first() or cls(pk=1)


class FeaturedSettings(models.Model):
    """The one row of owner controls for the home page's Featured deals (web/views.py featured_pick)."""

    paying_only = models.BooleanField(
        "only shops that pay", default=False,
        help_text="Ticked: Featured deals show only deals at shops that pay a commission (an affiliate link format "
                  "on the retailer, eBay or Amazon), so the row can hold fewer than eight deals, or none and then "
                  "it is not shown. Not ticked: up to six of the eight go to those shops and the best deals from "
                  "the rest take the others. The line under the heading and the Terms page say which, by "
                  "themselves.",
    )
    rips_picks = models.BooleanField(
        "Rip's Picks at the top of the home page", default=True,
        help_text="Ticked: the home page starts with a row of up to eight large cards, each a product where eBay, "
                  "Amazon or Zatu Games has the cheapest delivered price in stock, the ones people look at most "
                  "first. It chooses them by itself, never a High price or a shop marked Caution, and is left out "
                  "when fewer than three products pass. Not ticked: no row.",
    )

    class Meta:
        verbose_name = "featured deals setting"
        verbose_name_plural = "featured deals settings"

    def __str__(self):
        return "Featured deals"

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    @classmethod
    def current(cls):
        """The row, or the defaults unsaved: a page that only reads it never writes."""
        return cls.objects.filter(pk=1).first() or cls(pk=1)


class DropSpotlight(models.Model):
    """The one row of owner controls for the home page's drop spotlight (web/views.py drop_spotlight): the drop the
    home page gets people ready for, with its prep list, and the invite to its Discord channel."""

    product_set = models.ForeignKey(
        ProductSet, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="drop",
        help_text="The set to get people ready for, for example Delta Reign. It shows at the top of the home page "
                  "until 14 days after its release day. Empty: nothing shows.",
    )
    discord_invite = models.URLField(
        "Discord invite link", blank=True,
        help_text="The invite to the Discord channel RipRaptor posts this set's restocks to (Discord channels), "
                  "for example https://discord.gg/abc123. Empty: no Discord step.",
    )

    class Meta:
        verbose_name = "drop spotlight"
        verbose_name_plural = "drop spotlight"

    def __str__(self):
        return "Drop spotlight"

    def clean(self):
        from urllib.parse import urlsplit

        host = (urlsplit(self.discord_invite).hostname or "").lower() if self.discord_invite else ""
        if self.discord_invite and (not self.discord_invite.startswith("https://")
                                    or host not in ("discord.gg", "discord.com", "www.discord.com")):
            raise ValidationError({"discord_invite": "Use a Discord invite link: https://discord.gg/ followed by its code."})

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    @classmethod
    def current(cls):
        """The row with its set and game, or the defaults unsaved: a page that only reads it never writes."""
        return cls.objects.select_related("product_set__game").filter(pk=1).first() or cls(pk=1)


LOGO_MAX_BYTES = 2 * 1024 * 1024
LOGO_MIN_WIDTH = 240   # drawn at 120px: twice that stays sharp on a phone's screen


def validate_logo(file):
    """A partner's logo: at most 2 MB, and wide enough to stay sharp when it is drawn at its set size."""
    from django.core.files.images import get_image_dimensions

    if file.size > LOGO_MAX_BYTES:
        raise ValidationError("The logo is over 2 MB. Use a smaller file.")
    width, _height = get_image_dimensions(file)
    if width and width < LOGO_MIN_WIDTH:
        raise ValidationError(f"The logo is {width} pixels wide. Use one at least {LOGO_MIN_WIDTH} wide so it stays sharp.")


class Partner(models.Model):
    """A shop or brand RipRaptor works with, shown by its logo in a row on the home page (web/partners.py). The
    owner, 3 Nov 2026, with Zatu Games' logo and brand rules: "add a partners section on the website so that we can
    ask the same back". Nothing shows until the owner adds one, so no relationship is claimed that they did not
    choose to show; each logo is drawn as its owner's rules ask (whole, undistorted, in full colour, with clear space
    round it)."""

    retailer = models.ForeignKey(
        Retailer, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name="shop",
        help_text="Pick the shop if RipRaptor lists it: its name and website then fill in, unless you give your own below.",
    )
    name = models.CharField(max_length=120, blank=True, help_text="Leave empty to use the shop's name.")
    website = models.URLField(blank=True, help_text="Where the logo links to. Leave empty to use the shop's website.")
    logo = models.ImageField(
        upload_to="partners/", width_field="logo_width", height_field="logo_height", validators=[validate_logo],
        help_text="The logo exactly as the partner gave it, at least 240 pixels wide and under 2 MB. It is shown whole, "
                  "at its own proportions, in full colour and with clear space round it, as partners' rules usually "
                  "ask (Zatu Games': do not stretch it, fade it, cut any of it off or show it under 17 mm). Do not edit it.",
    )
    logo_width = models.PositiveIntegerField(null=True, blank=True, editable=False)
    logo_height = models.PositiveIntegerField(null=True, blank=True, editable=False)
    position = models.PositiveSmallIntegerField(default=0, help_text="Lowest first. Partners with the same number go in the order added.")
    is_shown = models.BooleanField("show on the home page", default=True,
                                   help_text="Only add a partner who has agreed to be shown.")

    class Meta:
        ordering = ["position", "pk"]

    def __str__(self):
        return self.display_name or f"Partner {self.pk}"

    @property
    def display_name(self):
        return self.name or (self.retailer.name if self.retailer_id else "")

    @property
    def link(self):
        return self.website or (self.retailer.website if self.retailer_id else "")

    def clean(self):
        if not self.display_name:
            raise ValidationError({"name": "Give a name, or pick the shop."})
        if not self.link:
            raise ValidationError({"website": "Give the website the logo links to, or pick a shop that has one."})


class SeasonalThemes(models.Model):
    """The one row of owner controls for the seasonal themes (web/seasons.py). With it on, each theme dresses the
    site by itself during its dates and comes off after: the raptor in the logo wears the season's hat, its
    decorations hang along the top of every page and its pictures stand either side of the home page's headline
    on wide screens. The owner, 2 Nov 2026: "make sure that the themes automatically enable via an on on the
    admin"."""

    on = models.BooleanField(
        "On", default=True,
        help_text="Ticked: each theme below dresses the site by itself during its dates and comes off after. "
                  "Unticked: the site keeps its usual look all year.",
    )

    class Meta:
        verbose_name = "seasonal themes"
        verbose_name_plural = "seasonal themes"

    def __str__(self):
        return "Seasonal themes"

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]


class VisitorCheck(models.Model):
    """The one row of the owner's switch for the visitor check (web/botcheck.py): a first visit from outside the
    countries named here does a second of work in the browser before a page shows, which a person does once and a
    crawler renting thousands of addresses must do for every one. Search engines and AI assistants are let through.
    The owner, 9 Nov 2026: "I thought we could prevent these bots ourselves"."""

    on = models.BooleanField(
        "Check visitors from abroad", default=True,
        help_text="Ticked: a first visit from outside the countries below sees a short check (a second of work in "
                  "the browser) before the page, once a week per address. Google, Bing, ChatGPT and the other search "
                  "engines and AI assistants are never checked. Untick to let everyone straight in.",
    )
    countries = models.CharField(
        "Countries never checked", max_length=200, default="GB, IE",
        help_text="Two-letter country codes, separated by commas. Visitors from these see no check. A visitor whose "
                  "country cannot be told is never checked either.",
    )

    class Mode(models.TextChoices):
        TAP = "tap", "Work it out, then tap Continue"
        WORK = "work", "Work it out only"
        AWAY = "away", "Turn away"

    # On 9 Nov 2026 the flood's browsers passed the sum alone (80 of 91 checks in its first minutes): they run pages
    # by themselves, so a button they have never seen stops them where a second of work did not.
    mode = models.CharField(
        "What a first visit from abroad does", max_length=4, choices=Mode.choices, default=Mode.TAP,
        help_text="Work it out, then tap Continue: a second of work in the browser and one tap, once a week. Scripts "
                  "that open pages by themselves stop here. Work it out only: the second of work, then straight on; "
                  "the flood of 9 Nov 2026 passed this. Turn away: visitors from abroad see a short page saying "
                  "RipRaptor is for UK shoppers, with no way on. Search engines, AI assistants and link previews come "
                  "in whichever you pick.",
    )
    # The owner, 13 Dec 2026, choosing to check UK visitors too while a script calling itself Chrome floods the site.
    busy_percent = models.PositiveSmallIntegerField(
        "Check everyone while the processors are this busy (%)", default=85, validators=[MaxValueValidator(100)],
        help_text="While the processors are this busy or more over 30 seconds, and for ten minutes after, visitors "
                  "from the countries above without a pass do the second of work too, then go straight on (no tap), "
                  "once a week. A script that floods the site from a UK address and does not run pages gets no page. "
                  "Search engines, AI assistants and link previews are never checked. 0: never.",
    )

    class Meta:
        verbose_name = "visitor check"
        verbose_name_plural = "visitor check"

    def __str__(self):
        return "Visitor check"

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]

    def country_codes(self):
        return {code.strip().upper()[:2] for code in self.countries.replace(";", ",").split(",") if code.strip()}


class ServerAlert(models.Model):
    """One of the server's alerts (catalogue/server_alerts.py), with the owner's settings for it and what the last
    check found. The owner, 7 Dec 2026: "I want all stuff about the functionality and the online ... statuses of the
    server in one manageable area, and whether or not it needs to send ... an email if these things go wrong. And
    maybe we need to include like a threshold". Rows are made from server_alerts.ALERTS on first use; the page is
    Admin, Server alerts."""

    OK, WATCHING, PROBLEM, UNKNOWN = "ok", "watching", "problem", "unknown"
    STATES = [(OK, "OK"), (WATCHING, "Watching"), (PROBLEM, "Problem"), (UNKNOWN, "Can't tell")]

    key = models.CharField(max_length=40, unique=True)
    email = models.BooleanField("Email me", default=True)
    threshold = models.PositiveIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])
    minutes = models.PositiveIntegerField("for at least (minutes)", null=True, blank=True,
                                          validators=[MinValueValidator(1)])
    state = models.CharField(max_length=10, choices=STATES, blank=True)
    words = models.CharField("what the last check found", max_length=300, blank=True)
    since = models.DateTimeField("wrong since", null=True, blank=True)
    checked_at = models.DateTimeField(null=True, blank=True)
    emailed_at = models.DateTimeField("last emailed", null=True, blank=True)

    class Meta:
        verbose_name = "server alert"
        verbose_name_plural = "server alerts"

    def __str__(self):
        return self.key


class SiteLook(models.Model):
    """The one row of owner switches for how the site looks (web/look.py). The new home page (the marketing team's
    feed of 4 Nov 2026: today's best prices, product type tiles, a rail of deals and the next drop, with the search
    box and the games fixed to the foot of a phone; web/feed.py) is off until the owner switches it on here, and comes
    off again the same way, so a look can be tried and rolled back without a deploy. The owner, 4 Nov 2026: "can we
    easily roll this back if I don't like it". The compact layout (web/compact.py) is the owner's of 9 Nov 2026, after
    a simpler site: "can we emulate their layout as much as possible ... a version I can turn on and off in admin"."""

    feed_home = models.BooleanField(
        "New home page", default=False,
        help_text="Ticked: the home page and each game's page lead with the feed (today's best prices, product "
                  "types, the next drop) with search and the games at the foot of a phone. Unticked: the usual home "
                  "page. Staff can see either any time by adding ?look=feed or ?look=classic to the address.",
    )
    compact = models.BooleanField(
        "Compact layout", default=False,
        help_text="Ticked: the simple layout, a short list at every step: the home page leads with the numbers, "
                  "today's deals in a strip and the sets people want, each game's page lists its sets, each set its "
                  "products as plain rows, with search and the games at the foot of a phone. It wins over the new "
                  "home page while ticked. Untick to go back. Staff can see it any time by adding ?look=compact to "
                  "the address.",
    )
    review_card = models.BooleanField(
        "Trustpilot review card", default=False,
        help_text="Ticked: a visitor who went to a shop through RipRaptor and comes back on a later day sees a small "
                  "card, once, inviting an honest review on Trustpilot. Never on product pages. Tick it once "
                  "ripraptor.com is claimed on a free Trustpilot Business account.",
    )

    class Meta:
        verbose_name = "site look"
        verbose_name_plural = "site look"

    def __str__(self):
        return "Site look"

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]


class Referrer(models.Model):
    """Someone who asked for a link to share. Their own email address, given by them and confirmed."""

    email = models.EmailField(max_length=254)
    email_key = models.CharField(max_length=64, unique=True, help_text="One-way fingerprint of the address.")
    code = models.CharField(max_length=16, unique=True, default=referral_code)
    token = models.CharField(max_length=40, unique=True, default=alert_token)
    connection = models.CharField(max_length=32, blank=True, help_text="One-way fingerprint of the connection.")
    network = models.CharField(max_length=32, blank=True, help_text="One-way fingerprint of the internet address.")
    created_at = models.DateTimeField(default=timezone.now)
    confirm_sent_at = models.DateTimeField("confirmation sent", null=True, blank=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "referrer"

    def __str__(self):
        return self.email or "Deleted address"


class Referral(models.Model):
    """A friend who followed a referrer's link and gave their own email address. Complete once confirmed."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting for the friend to confirm"
        REVIEW = "review", "For review"
        COMPLETE = "complete", "Complete"
        CANCELLED = "cancelled", "Cancelled"

    referrer = models.ForeignKey(Referrer, on_delete=models.SET_NULL, null=True, blank=True, related_name="referrals")
    friend_email = models.EmailField(max_length=254, blank=True)
    friend_key = models.CharField(max_length=64, unique=True, help_text="One-way fingerprint of the address.")
    token = models.CharField(max_length=40, unique=True, default=alert_token)
    connection = models.CharField(max_length=32, blank=True)
    network = models.CharField(max_length=32, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.WAITING, db_index=True)
    review_reason = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    confirm_sent_at = models.DateTimeField("confirmation sent", null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True, db_index=True)
    emails_sent_at = models.DateTimeField("address emails sent", null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "referral"

    def __str__(self):
        return f"Referral {self.pk}"


class KeyringClaim(models.Model):
    """One keyring promised to one person, and the address they gave for it."""

    class Role(models.TextChoices):
        REFERRER = "referrer", "Referrer"
        FRIEND = "friend", "Friend"

    referral = models.ForeignKey(Referral, on_delete=models.CASCADE, related_name="claims")
    role = models.CharField(max_length=10, choices=Role.choices)
    token = models.CharField(max_length=40, unique=True, default=alert_token)
    created_at = models.DateTimeField(default=timezone.now)
    name = models.CharField(max_length=80, blank=True)
    line1 = models.CharField("address line 1", max_length=100, blank=True)
    line2 = models.CharField("address line 2", max_length=100, blank=True)
    town = models.CharField(max_length=60, blank=True)
    postcode = models.CharField(max_length=10, blank=True)
    address_key = models.CharField(max_length=64, blank=True)
    same_postcode = models.BooleanField(
        "check first", default=False,
        help_text="Another address at this postcode has had a keyring. Check it is a different household before "
                  "posting; cancel the referral if not.",
    )
    submitted_at = models.DateTimeField("address sent", null=True, blank=True, db_index=True)
    posted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ["submitted_at"]
        unique_together = [("referral", "role")]
        verbose_name = "keyring to post"
        verbose_name_plural = "keyrings to post"

    def __str__(self):
        return f"Keyring for the {self.get_role_display().lower()} of referral {self.referral_id}"


class PromoMark(models.Model):
    """A one-way fingerprint of an email or postal address that has had a keyring. Kept after the address itself
    is deleted, so the same person cannot take part again. It cannot be turned back into the address."""

    class Kind(models.TextChoices):
        EMAIL = "email", "Email address"
        ADDRESS = "address", "Postal address"
        POSTCODE = "postcode", "Postcode"

    kind = models.CharField(max_length=8, choices=Kind.choices)
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(fields=["kind", "digest"])]
        verbose_name = "used address fingerprint"

    def __str__(self):
        return f"{self.get_kind_display()} {self.digest[:8]}"


class DashboardLayout(models.Model):
    """How one staff login has arranged the owner's dashboard (/dashboard/): the order of its sections and the ones it
    has hidden, so the page opens the same way on every device that login uses. Section names only, as
    web/dashboard.py CARDS lists them; a name it no longer knows is passed over."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="dashboard_layout")
    order = models.JSONField(default=list, blank=True)
    hidden = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "dashboard layout"

    def __str__(self):
        return f"Dashboard layout for {self.user}"


class AndroidApp(models.Model):
    """The one row for the Android app on Google Play (web/android_app.py): the fingerprints of the keys the app is
    signed with, as Play Console shows them. The site names them at /.well-known/assetlinks.json, which is how
    Android checks the app and the site have one owner; until it does, the app shows the browser's address bar, and
    Chrome counts a failed check as the app crashing. The owner, 30 Nov 2026: "Produce the best app experience we
    can quickly so we can get on the google play store". A fingerprint is public (it is served to anyone), never a
    secret."""

    fingerprints = models.TextField(
        "App signing fingerprints", blank=True,
        help_text="Paste what Play Console shows under App signing: the SHA-256 certificate fingerprint, or the whole "
                  "Digital Asset Links JSON. Every fingerprint found in it is kept, one a line.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Android app"
        verbose_name_plural = "Android app"

    def __str__(self):
        return "Android app"

    @classmethod
    def load(cls):
        return cls.objects.get_or_create(pk=1)[0]


class WeeklyWrap(models.Model):
    """One week's price wrap (web/weekly.py): the biggest price drops, new 90-day lows, restocks and releases of the
    week before it was published, kept as published, so an old week reads as it did. The owner's brief, 1 Dec 2026:
    "publish the weekly wrap every week on the same day ... and keep old weeks live on the site"."""

    published_on = models.DateField(unique=True)
    published_at = models.DateTimeField(default=timezone.now)
    facts = models.JSONField(default=dict, help_text="The week's figures as published (web/weekly.py gather).")

    class Meta:
        ordering = ["-published_on"]
        verbose_name = "weekly wrap"

    def __str__(self):
        return f"Weekly wrap {self.published_on:%d %b %Y}"

    def get_absolute_url(self):
        return reverse("web:weekly_wrap", args=[self.published_on.isoformat()])


class DailyStock(models.Model):
    """What UK shops had of a product on one day (catalogue/stock_record.py), sampled by the hourly tidy: how many had
    it in stock and on pre-order at the day's busiest sample, and the cheapest confirmed delivered price in stock
    (lowest of the day). Marketplaces (eBay, Amazon) are left out: their stock is many sellers, not a shop's. Begun 14
    Dec 2026 for the UK Sealed Fair-Price Index (catalogue/price_index.py), whose stock figures rest on it: the daily
    lowest price (DailyLowestPrice) holds pre-orders and marketplaces and says nothing of stock."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="daily_stock")
    date = models.DateField(db_index=True)
    in_stock_shops = models.PositiveSmallIntegerField(default=0)
    preorder_shops = models.PositiveSmallIntegerField(default=0)
    cheapest = models.DecimalField("cheapest in stock", max_digits=9, decimal_places=2, null=True, blank=True)
    # The cheapest price in stock before delivery, at any UK shop, whether or not its charge is known. Kept from 21 Dec
    # 2026, so earlier days have none (never worked out after the fact).
    cheapest_item = models.DecimalField("cheapest in stock, before delivery", max_digits=9, decimal_places=2, null=True,
                                        blank=True)
    samples = models.PositiveSmallIntegerField(default=0)

    class Meta:
        unique_together = [("product", "date")]
        ordering = ["-date"]
        verbose_name = "daily stock"
        verbose_name_plural = "daily stock"

    def __str__(self):
        return f"{self.product} on {self.date}: {self.in_stock_shops} in stock"


class IndexProduct(models.Model):
    """A product in the UK Sealed Fair-Price Index's basket (catalogue/price_index.py). Chosen once by the written rule
    (price_index.basket_by_rule) and kept fixed, so one month compares fairly with the next; the owner adds or takes
    one out in Admin, each dated. The owner's growth brief, 14 Dec 2026: a "fixed list of well-known sealed products
    that stay in stock most of the time"."""

    product = models.OneToOneField(Product, on_delete=models.CASCADE, related_name="index_entry")
    joined = models.DateField(default=timezone.localdate, help_text="It counts from this day.")
    left = models.DateField(null=True, blank=True, help_text="Set a day to take it out from then. Past reports keep it.")
    why = models.CharField("why it was added or taken out", max_length=200, blank=True,
                           help_text="Shown on the index's page beside the date, so anyone can see what changed and why.")
    by_rule = models.BooleanField("chosen by the rule", default=False, editable=False)

    class Meta:
        ordering = ["product__game__sort_order", "product__name"]
        verbose_name = "Fair-Price Index product"
        verbose_name_plural = "Fair-Price Index basket"

    def __str__(self):
        return str(self.product)


class FairPriceReport(models.Model):
    """One month of the UK Sealed Fair-Price Index (catalogue/price_index.py), kept as published once the month is
    over, so a figure someone has quoted never changes when a wrong match is put right later. The owner's growth brief,
    14 Dec 2026: "one archived page per month ... so old reports keep their links". While its month runs it is the
    month so far, worked out again each morning (so_far)."""

    month = models.DateField(unique=True, help_text="The first day of the month it covers.")
    published_at = models.DateTimeField(default=timezone.now)
    facts = models.JSONField(default=dict, help_text="The month's figures as published (price_index.gather).")

    class Meta:
        ordering = ["-month"]
        verbose_name = "Fair-Price Index report"

    def __str__(self):
        return f"Fair-Price Index {self.month:%B %Y}" + (" so far" if self.so_far else "")

    def get_absolute_url(self):
        return reverse("web:fair_price_report", args=[f"{self.month:%Y-%m}"])

    @property
    def so_far(self):
        """Whether its month was still running when its figures were worked out, so they change each morning."""
        return not self.facts.get("complete", True)

    @property
    def figures_at(self):
        """When its figures were last worked out."""
        from datetime import datetime

        checked = self.facts.get("checked")
        return datetime.fromisoformat(checked) if checked else self.published_at


class PricingMistake(models.Model):
    """One possible pricing mistake at a UK shop, from when the site spotted it to how it ended
    (catalogue/mistakes.py keep_record). The owner, 4 Dec 2026, with a booster box at £5.99 that had been £59.99,
    35 in stock: "we could offer a service where people sign up ... if RipRaptor spots any price problems". He chose
    to prove it free first: this is the record that says how many are spotted, how many shops were told and how
    fast each put its price right. Only what the site read from the shop's public page and the times are kept."""

    class Ended(models.TextChoices):
        CORRECTED = "corrected", "The shop put the price up"
        SOLD_OUT = "sold_out", "Sold out at that price"
        TRUSTED = "trusted", "You said the price is right"
        HIDDEN = "hidden", "You hid it"
        GONE = "gone", "No longer listed"

    listing = models.ForeignKey(Listing, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="pricing_mistakes")
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="+")
    retailer = models.ForeignKey(Retailer, on_delete=models.CASCADE, related_name="pricing_mistakes",
                                 verbose_name="shop")
    price = models.DecimalField(max_digits=8, decimal_places=2, help_text="The shop's price when it was spotted.")
    usual = models.DecimalField(max_digits=9, decimal_places=2, null=True, blank=True,
                                help_text="What it was measured against: the other shops' price, else its own last one.")
    spotted_at = models.DateTimeField(default=timezone.now, db_index=True)
    told_at = models.DateTimeField("shop told", null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    ended = models.CharField(max_length=10, choices=Ended.choices, blank=True)

    class Meta:
        ordering = ["-spotted_at", "-pk"]
        verbose_name = "pricing mistake"

    def __str__(self):
        return f"{self.product} at {self.retailer}: £{self.price}"

    @property
    def took(self):
        """How long it stood, from spotted to ended, or None while it stands."""
        return self.ended_at - self.spotted_at if self.ended_at else None


class LogoSource(models.Model):
    """A source set logos may be downloaded from (catalogue/set_logos.py): the hosts of its pictures, who allowed
    their use, and how often it may be asked. Only an address on an enabled source is downloaded."""

    name = models.CharField(max_length=80, unique=True)
    game = models.ForeignKey(Game, on_delete=models.CASCADE, null=True, blank=True, related_name="logo_sources",
                             help_text="Its game, or empty for a source that may serve any game.")
    domains = models.CharField(
        max_length=500, help_text="The hosts its logos are downloaded from, separated by commas or spaces: "
                                  "imgeucdn.gamespress.com. An address on any other host is never downloaded.")
    permission = models.TextField(help_text="Who confirmed RipRaptor may use its logos, when, and on what terms.")
    enabled = models.BooleanField(default=True)
    pause_seconds = models.PositiveIntegerField(
        default=10, help_text="The least time between two requests to it, in seconds: its own crawl delay or more.")
    next_request_at = models.DateTimeField(null=True, blank=True, editable=False)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    def hosts(self):
        return {host.strip().lower() for host in re.split(r"[\s,]+", self.domains or "") if host.strip()}


class LogoCandidate(models.Model):
    """A logo the site could not place on a set by itself (a logo pack's file whose name fits no set, or several):
    kept for the owner to choose its set or turn it away (Admin, Logos to check)."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting for you"
        APPLIED = "applied", "Used"
        REJECTED = "rejected", "Turned away"

    game = models.ForeignKey(Game, on_delete=models.CASCADE, related_name="logo_candidates")
    product_set = models.ForeignKey(ProductSet, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="logo_candidates", verbose_name="set",
                                    help_text="The set it is the logo of: choose one, save, then use it.")
    file = models.FileField(upload_to="set_logos/review/")
    file_name = models.CharField(max_length=300)
    source = models.CharField(max_length=80, blank=True)
    permission = models.CharField(max_length=300, blank=True)
    reason = models.CharField(max_length=200)
    suggestions = models.CharField("possible sets", max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.WAITING)
    added_at = models.DateTimeField(auto_now_add=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["status", "-added_at"]
        verbose_name = "logo to check"
        verbose_name_plural = "logos to check"

    def __str__(self):
        return self.file_name
