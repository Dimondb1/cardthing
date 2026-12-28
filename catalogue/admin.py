import re
from datetime import timedelta

from django import forms
from django.contrib import admin, messages
from django.db import models
from django.db.models import Count
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from . import pricing, sanity
from .models import (
    AffiliateSale, CardmarketMatch, CardmarketProduct, ClaudeAsk, CrawlerSettings, DiscordChannel, DiscordPost, DropAlert, DropSpotlight, KeyringClaim, Partner, SearchAlert, SearchAlertSent, ProductAlias, Referral, ReferralSettings, Referrer, FeaturedSettings, DailyLowestPrice, Game, ImportRun, Listing, OutboundClick, Product, ProductSet, Release,
    PushDevice, ReadPriority, RemovedProduct, RemovedShop, Restock, Retailer, RobotsRecord,
    SeasonalThemes, ShopOptOut, ShopProduct, SiteLook, StockAlert, TypeBand, VisitorCheck,
    ProductBarcode, FairPriceReport, IndexProduct, ShopNote, Helper, HelperRead, ShopEvidence, ScheduledRelease,
    LogoCandidate, LogoSource,
)

# A listing field the product page shows. Changing one here stamps the listing's changed_at, the sitemap's
# record of when the page last changed.
SHOWN_LISTING_FIELDS = {"product", "retailer", "url", "price", "delivery_cost", "delivery_known", "availability", "is_active"}


def stamp_shown_change(form):
    """Stamp a listing form's instance as changed when it is new, hidden or shown, or when a field the page
    shows was changed on a listing the page shows."""
    changed = set(form.changed_data)
    if form.instance.pk is None or "is_active" in changed or (form.instance.is_active and SHOWN_LISTING_FIELDS & changed):
        form.instance.changed_at = timezone.now()


@admin.register(Game)
class GameAdmin(admin.ModelAdmin):
    list_display = ("name", "short_name", "slug", "sort_order", "is_active", "product_count")
    list_editable = ("sort_order", "is_active")
    prepopulated_fields = {"slug": ("name",)}
    search_fields = ("name", "search_aliases")

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(num_products=Count("products"))

    @admin.display(description="Products", ordering="num_products")
    def product_count(self, obj):
        return obj.num_products


@admin.register(ProductSet)
class ProductSetAdmin(admin.ModelAdmin):
    list_display = ("name", "game", "code", "release_date", "release_date_source", "not_in_shops", "logo_state")
    list_editable = ("not_in_shops",)
    list_filter = ("game", "not_in_shops", "logo_status", "logo_locked")
    search_fields = ("name", "code")
    prepopulated_fields = {"slug": ("name",)}
    date_hierarchy = "release_date"
    readonly_fields = ("release_date_source", "colours_found", "logo_preview", "logo_status", "logo_source",
                       "logo_downloaded_at", "logo_checked_at", "logo_error")
    actions = ["refresh_logos"]

    @admin.display(description="logo")
    def logo_state(self, obj):
        """What its banner shows: your own picture, a kept logo, or a product's photo, with a failed download said."""
        if obj.picture:
            return "Your picture"
        if obj.logo:
            return "Logo" + (" (last download failed)" if obj.logo_status == ProductSet.LogoStatus.FAILED else "")
        if obj.logo_url:
            return obj.get_logo_status_display() or "Waiting to download"
        return "-"

    @admin.display(description="shown now")
    def logo_preview(self, obj):
        """The artwork its banner and tiles show now, and where it came from (ProductSet.shown_logo)."""
        logo = obj.shown_logo() if obj.pk else None
        if not logo:
            return "No logo or picture of its own: a product's photo stands in."
        whose = "Your own picture (always shown first)." if logo["own"] else f"Logo from {obj.logo_source or 'a source'}."
        return format_html('<img src="{}" alt="" style="max-width:300px;max-height:140px;display:block;'
                           'background:repeating-conic-gradient(#eee 0 25%, #fff 0 50%) 0 0/16px 16px;padding:8px">'
                           '<span>{}</span>', logo["url"], whose)

    @admin.action(description="Download their logos now (from their logo address)")
    def refresh_logos(self, request, queryset):
        from . import set_logos

        set_logos.ensure_sources()
        done, later = [], 0
        for product_set in queryset.select_related("game"):
            if product_set.logo_locked or not product_set.logo_url:
                continue
            if len(done) >= 5:
                # The rest wait for the night's run, one source's pause apart.
                ProductSet.objects.filter(pk=product_set.pk).update(
                    logo_status=ProductSet.LogoStatus.WAITING, logo_next_try_at=None)
                later += 1
                continue
            outcome = set_logos.refresh(product_set)
            if outcome == "later":
                # Its source's pause has not passed since the one before: it downloads tonight.
                ProductSet.objects.filter(pk=product_set.pk).update(
                    logo_status=ProductSet.LogoStatus.WAITING, logo_next_try_at=None)
                later += 1
                continue
            done.append(f"{product_set.name}: {OUTCOME_WORDS.get(outcome, outcome)}")
        message = "; ".join(done) or "Nothing to download now: no logo address, or the logo is kept as it is."
        if later:
            message += f". {later} more download tonight."
        self.message_user(request, message, messages.INFO)

    def save_model(self, request, obj, form, change):
        if "release_date" in form.changed_data:
            # A date typed here is the owner's, and no release source changes it. Clearing it lets one again.
            from .releases import OWNER

            obj.release_date_source = OWNER if obj.release_date else ""
        if "logo_url" in form.changed_data and obj.logo_url and not obj.logo_locked:
            # A new address is downloaded tonight (refresh_set_logos), or now with the action above.
            obj.logo_status, obj.logo_next_try_at, obj.logo_failures = ProductSet.LogoStatus.WAITING, None, 0
        super().save_model(request, obj, form, change)


OUTCOME_WORDS = {"kept": "logo downloaded and kept", "same": "logo unchanged", "failed": "download failed",
                 "refused": "address not on an approved logo source", "locked": "kept as it is"}


@admin.register(LogoSource)
class LogoSourceAdmin(admin.ModelAdmin):
    """The sources set logos may come from, and who allowed it (catalogue/set_logos.py)."""

    list_display = ("name", "game", "domains", "enabled", "pause_seconds")
    list_filter = ("enabled", "game")


class LogoPackForm(forms.Form):
    game = forms.ModelChoiceField(queryset=Game.objects.order_by("name"))
    pack = forms.FileField(label="Logo pack (.zip)", help_text="A zip of logos, as a press site's download basket "
                                                               "gives them. Each file is matched to a set by its name.")
    source = forms.CharField(max_length=80, initial="Logo pack upload", help_text="Where the logos came from.")
    permission = forms.CharField(max_length=300, required=False,
                                 help_text="Who allowed their use on RipRaptor, and on what terms.")


@admin.register(LogoCandidate)
class LogoCandidateAdmin(admin.ModelAdmin):
    """Logos the site could not place by itself: choose each one's set, save, then Use it; or Turn it away."""

    list_display = ("thumbnail", "file_name", "game", "product_set", "suggestions", "reason", "status", "added_at")
    list_filter = ("status", "game")
    search_fields = ("file_name", "suggestions")
    autocomplete_fields = ("product_set",)
    readonly_fields = ("thumbnail", "file_name", "game", "source", "permission", "reason", "suggestions", "status",
                       "added_at", "decided_at")
    fields = ("thumbnail", "file_name", "game", "product_set", "suggestions", "reason", "source", "permission",
              "status", "added_at", "decided_at")
    actions = ["use", "turn_away"]
    change_list_template = "admin/logo_candidates.html"

    def has_add_permission(self, request):
        return False

    @admin.display(description="logo")
    def thumbnail(self, obj):
        if not obj.file:
            return "-"
        return format_html('<img src="{}" alt="" style="max-width:160px;max-height:70px;'
                           'background:repeating-conic-gradient(#eee 0 25%, #fff 0 50%) 0 0/12px 12px">', obj.file.url)

    @admin.action(description="Use each as its chosen set's logo")
    def use(self, request, queryset):
        from . import set_logos

        outcomes = {"kept": 0, "locked": 0, "no set": 0, "not a logo": 0}
        for candidate in queryset.filter(status=LogoCandidate.Status.WAITING).select_related("product_set__game"):
            try:
                outcomes[set_logos.apply_candidate(candidate)] += 1
            except set_logos.NotALogo:
                outcomes["not a logo"] += 1
        self.message_user(request, f"{outcomes['kept']} used. {outcomes['no set']} have no set chosen yet; "
                                   f"{outcomes['locked']} sets keep their logo as it is (Keep this logo).",
                          messages.SUCCESS if outcomes["kept"] else messages.INFO)

    @admin.action(description="Turn away")
    def turn_away(self, request, queryset):
        count = queryset.filter(status=LogoCandidate.Status.WAITING).update(
            status=LogoCandidate.Status.REJECTED, decided_at=timezone.now())
        self.message_user(request, f"{count} turned away.", messages.SUCCESS)

    def get_urls(self):
        from django.urls import path

        return [path("upload/", self.admin_site.admin_view(self.upload), name="catalogue_logocandidate_upload"),
                *super().get_urls()]

    def upload(self, request):
        """Upload a logo pack: each file whose name surely names a set becomes its logo; the rest wait here."""
        from django.shortcuts import redirect
        from django.template.response import TemplateResponse

        from . import set_logos

        form = LogoPackForm(request.POST or None, request.FILES or None)
        if request.method == "POST" and form.is_valid():
            try:
                result = set_logos.import_pack(form.cleaned_data["pack"], form.cleaned_data["game"],
                                               source_name=form.cleaned_data["source"],
                                               permission=form.cleaned_data["permission"])
            except set_logos.NotALogo as error:
                form.add_error("pack", f"That file could not be read: {error}.")
            else:
                self.message_user(request, (
                    f"{result['kept']} logos placed on their sets; {result['check']} wait here for you to check; "
                    f"{result['skipped']} files were not pictures; {result['locked']} sets keep their logo as it is."
                    + (" Problems: " + "; ".join(result["problems"][:10]) if result["problems"] else "")),
                    messages.SUCCESS)
                return redirect("admin:catalogue_logocandidate_changelist")
        return TemplateResponse(request, "admin/logo_pack.html", {
            **self.admin_site.each_context(request), "form": form, "title": "Upload a logo pack"})


@admin.register(Release)
class ReleaseAdmin(admin.ModelAdmin):
    """What each release source said. Read only: sets are added from the Things to check page."""

    list_display = ("name", "game", "code", "release_date", "precision", "source", "status", "product_set", "last_seen_at")
    list_filter = ("status", "game", "source", "official")
    search_fields = ("name", "code", "note")
    list_select_related = ("game", "product_set")
    actions = ["hide"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.action(description="Hide: not a set")
    def hide(self, request, queryset):
        count = queryset.exclude(status=Release.Status.DISMISSED).update(status=Release.Status.DISMISSED)
        self.message_user(request, f"{count} hidden. They are not suggested again from their source.", messages.SUCCESS)


@admin.register(ScheduledRelease)
class ScheduledReleaseAdmin(admin.ModelAdmin):
    """One line of the owner's release schedule, to add or correct by hand (Admin, Release schedule takes a whole
    file). Saving tells the release radar, as an upload does."""

    list_display = ("name", "game", "code", "release_date", "date_status", "visibility", "release_type", "language")
    list_filter = ("visibility", "date_status", "game")
    search_fields = ("name", "code", "notes")
    list_select_related = ("game",)
    exclude = ("key", "added_at", "updated_at")

    def save_model(self, request, obj, form, change):
        from . import schedule

        obj.key = schedule.key_for(obj.name, obj.code, obj.language)
        obj.updated_at = timezone.now()
        super().save_model(request, obj, form, change)
        schedule.sync()

    def delete_model(self, request, obj):
        from . import schedule

        schedule.remove(obj)


class BarcodeFilter(admin.SimpleListFilter):
    title = "barcode"
    parameter_name = "barcode"

    def lookups(self, request, model_admin):
        return [("missing", "Missing"), ("set", "Set")]

    def queryset(self, request, queryset):
        if self.value() == "missing":
            return queryset.filter(ean="")
        if self.value() == "set":
            return queryset.exclude(ean="")
        return queryset


class ImageFilter(admin.SimpleListFilter):
    title = "image"
    parameter_name = "image"

    def lookups(self, request, model_admin):
        return [("none", "None"), ("feed", "From a feed"), ("uploaded", "Uploaded")]

    def queryset(self, request, queryset):
        if self.value() == "none":
            return queryset.filter(image="", image_url="")
        if self.value() == "feed":
            return queryset.filter(image="").exclude(image_url="")
        if self.value() == "uploaded":
            return queryset.exclude(image="")
        return queryset


class ListingInline(admin.TabularInline):
    model = Listing
    extra = 0
    fields = ("retailer", "url", "price", "delivery_cost", "delivery_known", "availability", "last_checked", "is_active")
    autocomplete_fields = ("retailer",)


class ProductForm(forms.ModelForm):
    """The product form, with where a switched-off page's address should lead (the audit of 17 Nov 2026: an address
    Google had shown answered not found while the same product was live at another)."""

    send_to = forms.CharField(
        label="Send its address to", required=False,
        widget=forms.TextInput(attrs={"size": 70, "autocapitalize": "off", "spellcheck": "false"}),
        help_text="Only when you untick Show on site. Paste the address of the live page for the same product, and "
                  "anyone who opens this page's address lands there. Left empty, this page's address says the page "
                  "has gone, with links to its game and set.",
    )

    class Meta:
        model = Product
        fields = "__all__"

    def clean(self):
        from .addresses import find

        cleaned = super().clean()
        self.send_to_product = None
        text = (cleaned.get("send_to") or "").strip()
        if not text:
            return cleaned
        target = find(text)["product"]
        if cleaned.get("is_active"):
            self.add_error("send_to", "Untick Show on site first, or leave this empty. A page on the site keeps its own address.")
        elif target is None or not target.is_active:
            self.add_error("send_to", "No page on the site has that address. Paste the address of the live page.")
        elif target.pk == self.instance.pk:
            self.add_error("send_to", "That is this page's own address.")
        else:
            self.send_to_product = target
        return cleaned


class ProductBarcodeInline(admin.TabularInline):
    """A product's other barcodes, one for each market (catalogue/barcodes.py), and those the owner said are not its."""

    model = ProductBarcode
    extra = 0
    fields = ("code", "refused", "source", "added_at")
    readonly_fields = ("source", "added_at")
    verbose_name = "other barcode"
    verbose_name_plural = "Other barcodes (one for each market)"


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    form = ProductForm
    list_display = ("name", "game", "product_set", "product_type", "ean", "has_image", "cheapest", "listing_count", "is_active")
    list_filter = ("game", "product_type", "is_active", "check_priority", BarcodeFilter, ImageFilter)
    list_editable = ("ean",)
    actions = ["check_high", "check_normal", "check_low", "refuse_picture"]
    search_fields = ("name", "ean", "product_set__name", "product_set__code")
    autocomplete_fields = ("product_set",)
    prepopulated_fields = {"slug": ("name",)}
    readonly_fields = ("image_preview", "created_at", "updated_at", "shops_rrp", "claudes_rrp", "shops_contents",
                       "address_now")
    fieldsets = (
        (None, {"fields": ("name", "slug", "game", "product_set", "product_type", "is_active", "address_now", "send_to",
                           "check_priority")}),
        ("Details", {"fields": ("image", "image_url", "image_preview", "ean", "amazon_asin", "release_date")}),
        ("RRP", {"fields": ("rrp", "shops_rrp", "claudes_rrp")}),
        ("What is inside", {"fields": ("packs", "cards_per_pack", "shops_contents")}),
        ("Record", {"fields": ("created_at", "updated_at"), "classes": ("collapse",)}),
    )
    inlines = [ProductBarcodeInline, ListingInline]

    def set_check_priority(self, request, queryset, priority):
        """The stock check priority (Crawler settings, catalogue/worker.py) for the products ticked. The reader uses it
        at its next plan, within a minute."""
        changed = queryset.update(check_priority=priority)
        self.message_user(request, f"{changed} product{'s' if changed != 1 else ''} now {ReadPriority(priority).label.lower()} "
                                   "priority for stock checks.", messages.SUCCESS)

    @admin.action(description="Stock checks: high priority (every 10 minutes)")
    def check_high(self, request, queryset):
        self.set_check_priority(request, queryset, ReadPriority.HIGH)

    @admin.action(description="Stock checks: normal priority (by popularity)")
    def check_normal(self, request, queryset):
        self.set_check_priority(request, queryset, ReadPriority.NORMAL)

    @admin.action(description="Stock checks: low priority (only with whole-shop reads)")
    def check_low(self, request, queryset):
        self.set_check_priority(request, queryset, ReadPriority.LOW)

    @admin.action(description="Picture is no good: use another shop's")
    def refuse_picture(self, request, queryset):
        """The shop's picture of each product ticked is put aside for good (catalogue/pictures.py refuse): a photo of
        the shipping carton, say. The owner, 28 Nov 2026: "I would like images to be better and bigger and not
        crap"."""
        from . import pictures

        done = {"replaced": 0, "outline": 0, "": 0}
        for product in queryset:
            done[pictures.refuse(product)] += 1
        refused = done["replaced"] + done["outline"]
        said = f"{refused} picture{'s' if refused != 1 else ''} put aside for good."
        if done["replaced"]:
            said += f" {done['replaced']} now show{'s' if done['replaced'] == 1 else ''} another shop's picture."
        if done["outline"]:
            said += (f" {done['outline']} show{'s' if done['outline'] == 1 else ''} an outline until another shop's "
                     "next read gives a picture, within the hour.")
        if done[""]:
            said += (f" {done['']} left as {'it is' if done[''] == 1 else 'they are'}: no shop picture to refuse "
                     "(a picture you uploaded is changed on the product's own page).")
        self.message_user(request, said, messages.SUCCESS if refused else messages.WARNING)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("game", "product_set").with_prices()

    @admin.display(description="Cheapest now", ordering="lowest_price")
    def cheapest(self, obj):
        return f"£{obj.lowest_price:,.2f}" if obj.lowest_price is not None else "-"

    @admin.display(description="Listings", ordering="listing_count")
    def listing_count(self, obj):
        return obj.listing_count

    @admin.display(description="Image", boolean=True)
    def has_image(self, obj):
        return bool(obj.image_src)

    @admin.display(description="RRP UK shops give")
    def shops_rrp(self, obj):
        """The RRP at least two UK shops give beside their price, as kept each hour; the RRP above wins over it."""
        if not obj.shop_rrp:
            return "None yet: fewer than two UK shops give the same RRP."
        return f"£{obj.shop_rrp:.2f}, given by {obj.shop_rrp_shops} UK shops"

    @admin.display(description="RRP Claude found")
    def claudes_rrp(self, obj):
        """The RRP Claude found on a cited page (catalogue/rrp_finder.py), used only without the two above. Undo it on
        Things to check, or type the RRP above to replace it."""
        if not obj.found_rrp:
            return "None: Claude has not found one, or it is not needed."
        return format_html('£{} from <a href="{}" rel="noopener noreferrer" target="_blank">{}</a>, found {}',
                           f"{obj.found_rrp:.2f}", obj.found_rrp_url, obj.found_rrp_source,
                           obj.found_rrp_at.strftime("%-d %b %Y") if obj.found_rrp_at else "")

    @admin.display(description="what the shops say")
    def shops_contents(self, obj):
        """The packs and cards a pack the shops' descriptions agree on, as kept each hour; the figures above win."""
        parts = []
        if obj.packs_found:
            parts.append(f"{obj.packs_found} pack{'s' if obj.packs_found != 1 else ''}")
        if obj.cards_found:
            parts.append(f"{obj.cards_found} cards a pack")
        return ", ".join(parts) or "Nothing yet: the shops' descriptions do not agree on it, or do not say."

    @admin.display(description="Its address now")
    def address_now(self, obj):
        """What a visit to the page's address gets: the page, the page it was sent to, or the page saying it has
        gone."""
        if obj.pk is None:
            return "Not saved yet."
        if obj.is_active:
            return f"On the site at {obj.get_absolute_url()}"
        alias = ProductAlias.objects.filter(slug=obj.slug, product__is_active=True).select_related("product").first()
        if alias is not None:
            return f"Switched off. Its address leads to {alias.product.name} ({alias.product.get_absolute_url()})."
        return "Switched off. Its address says the page has gone, or not found while a new page waits for its check."

    @admin.display(description="Current image")
    def image_preview(self, obj):
        if not obj.image_src:
            return "No image yet. Upload one, or a price import may bring one from a retailer feed."
        source = "uploaded" if obj.image else "from a retailer feed"
        return format_html('<img src="{}" alt="" style="max-height: 160px;"><br>{}', obj.image_src, source)

    def save_model(self, request, obj, form, change):
        old_slug = form.initial.get("slug") if change and "slug" in form.changed_data else None
        super().save_model(request, obj, form, change)
        if old_slug and old_slug != obj.slug:
            # A new address: the old one keeps working, as after a merge, so links and search results follow.
            ProductAlias.objects.update_or_create(slug=old_slug, defaults={"product": obj})
            ProductAlias.objects.filter(slug=obj.slug, product=obj).delete()
        target = getattr(form, "send_to_product", None)
        if target is not None and not obj.is_active:
            # Switched off and sent on: its address leads to the live page of the same product from now on.
            from .addresses import send_to

            send_to(obj.slug, target)
        elif obj.is_active and "is_active" in form.changed_data:
            # Back on the site: its address is its own again, wherever it was sent while it was off.
            ProductAlias.objects.filter(slug=obj.slug).delete()

    def save_formset(self, request, form, formset, change):
        if formset.model is Listing:
            for listing_form in formset.forms:
                if listing_form.has_changed():
                    stamp_shown_change(listing_form)
        super().save_formset(request, form, formset, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        pricing.update_daily_lowest(form.instance)


@admin.register(Retailer)
class RetailerAdmin(admin.ModelAdmin):
    list_display = ("name", "website", "source_type", "delivery_cost", "free_delivery_over", "has_affiliate_link",
                    "is_active", "read_every_minutes", "read_priority")
    # Typed as text: a browser changes a focused number box as the page is scrolled over it, a penny a notch, and saving
    # £100 for Free delivery over twice stored £99.75 (a tester, 23 Dec 2026). What is typed is checked as before.
    formfield_overrides = {models.DecimalField: {"widget": forms.TextInput(attrs={"inputmode": "decimal", "size": 8})}}
    # How often each shop is read, and which goes first, can be changed straight from the list. The rest of the reading
    # record is written by the reads themselves.
    list_editable = ("read_every_minutes", "read_priority")
    readonly_fields = ("stock_page", "auto_collection_at", "next_read_at", "last_read_seconds", "last_ok_at", "last_error",
                       "error_streak", "backoff_until", "reading_paused", "collections_polled_at", "collections_ok")
    list_filter = ("is_active", "source_type", "read_priority")
    search_fields = ("name", "website")
    prepopulated_fields = {"slug": ("name",)}
    fieldsets = (
        (None, {"fields": ("name", "slug", "website", "is_active", "stock_page")}),
        ("Delivery", {"fields": ("delivery_cost", "delivery_cost_up_to", "free_delivery_over", "delivery_note")}),
        ("Prices", {"fields": ("source_type", "source_url", "collection", "auto_collection", "auto_collection_at",
                               "default_game", "extra_products", "session_url"),
                    "description": "Run <code>python manage.py import_prices</code> to fetch prices "
                                   "from this source. A shop product is matched to ours by barcode, or by "
                                   "the link of a listing you add by hand under the product (any price; "
                                   "the import corrects it). Unmatched shop products are listed on each "
                                   "price import with their links."}),
        ("Approved product feed", {"fields": ("feed_url", "feed_note"),
                                   "description": "A feed the shop has approved for us: read instead of its own "
                                                  "pages, and its pages are then not checked one by one."}),
        ("Reading", {"fields": ("read_every_minutes", "read_priority", "request_gap_seconds", "read_permission",
                                "next_read_at",
                                "last_read_seconds", "last_ok_at", "error_streak", "backoff_until", "last_error",
                                "reading_paused", "paused_note", "collections_polled_at", "collections_ok")}),
        ("Links", {"fields": ("affiliate_url_template",)}),
        ("Discount code", {"fields": ("discount_code", "discount_terms", "discount_ends"),
                           "description": "Shown beside this shop's prices, in the price box when it leads, on the "
                                          "shopping list and the Shops page, with a Copy button. The prices "
                                          "compared stay without it: the shop decides who it applies to."}),
    )

    @admin.display(description="Stock")
    def stock_page(self, obj):
        """A link to the shop's own Shop stock page (web/shop_stock.py): every product it lists and its stock."""
        if obj is None or not obj.pk:
            return "Shown once the shop is saved."
        return format_html('<a href="{}">See every product it lists and whether it is in stock</a>',
                           reverse("shop_stock_shop", args=[obj.slug]))

    @admin.display(description="Affiliate link", boolean=True)
    def has_affiliate_link(self, obj):
        return bool(obj.affiliate_url_template)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        # New delivery rules apply to the shop's prices at once, not at its next import.
        if change and {"delivery_cost", "delivery_cost_up_to", "free_delivery_over"} & set(form.changed_data):
            pricing.apply_delivery_rules(obj)
        if change and "is_active" in form.changed_data:
            # The shop leaves or joins every page it is listed on: those pages changed (the sitemap's lastmod).
            Listing.objects.filter(retailer=obj, is_active=True).update(changed_at=timezone.now())

    def delete_model(self, request, obj):
        # Deleting a shop takes its prices and its reading with it, and every update leaves it deleted.
        RemovedShop.record(obj)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for shop in queryset:
            RemovedShop.record(shop)
        super().delete_queryset(request, queryset)


@admin.register(RemovedShop)
class RemovedShopAdmin(admin.ModelAdmin):
    """Shops deleted under Retailers, which updates never add back. Delete one to let the next update add it again
    if it is in the shop list; adding the shop under Retailers does the same."""

    list_display = ("name", "slug", "host", "removed_at")
    search_fields = ("name", "slug", "host")
    readonly_fields = ("name", "slug", "host", "removed_at")

    def has_add_permission(self, request):
        return False


@admin.register(ShopOptOut)
class ShopOptOutAdmin(admin.ModelAdmin):
    """Shops that asked not to be on RipRaptor (catalogue/opt_out.py). Taking a shop off from Shops asking to be removed
    adds it here; add one here for a shop that asked by email. While it stands nothing is read from the address and no
    shop there can be switched on or added. Kept for good: to end one, write why in Why it ended."""

    list_display = ("name", "host", "asked_on", "how", "stands", "lifted_at")
    list_filter = (("lifted_at", admin.EmptyFieldListFilter), "how")
    search_fields = ("name", "host", "note", "lifted_note")
    readonly_fields = ("created_at", "lifted_at")

    @admin.display(boolean=True, description="Kept off")
    def stands(self, obj):
        return obj.lifted_at is None

    def get_fields(self, request, obj=None):
        fields = ["name", "host", "asked_on", "how", "note"]
        return fields + ["created_at", "lifted_note", "lifted_at"] if obj else fields

    def get_readonly_fields(self, request, obj=None):
        return ("host", *self.readonly_fields) if obj else self.readonly_fields

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        from . import opt_out

        by = request.user.get_username()
        if not change:
            opt_out.record(obj.name, obj.host, how=obj.how, note=obj.note, asked_on=obj.asked_on, by=by)
            saved = ShopOptOut.objects.get(host=obj.host)
            obj.pk, obj._state.adding = saved.pk, False
        elif "lifted_note" in form.changed_data and obj.lifted_note.strip() and obj.lifted_at is None:
            opt_out.lift(obj, obj.lifted_note, by)
        else:
            super().save_model(request, obj, form, change)


@admin.register(RobotsRecord)
class RobotsRecordAdmin(admin.ModelAdmin):
    """What each shop's robots.txt has said to us and when (catalogue/robots.py). Written by the reads; never edited."""

    list_display = ("origin", "retailer", "outcome", "closes", "delay", "first_at", "last_at", "checks")
    list_filter = ("outcome", ("delay", admin.EmptyFieldListFilter))
    search_fields = ("origin", "retailer__name")
    list_select_related = ("retailer",)
    date_hierarchy = "last_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Listing)
class ListingAdmin(admin.ModelAdmin):
    list_display = ("product", "retailer", "price", "delivery_cost", "delivery_known", "delivered_price", "availability", "sanity", "last_checked", "is_active")
    list_filter = ("availability", "sanity", "retailer", "is_active")
    search_fields = ("product__name", "retailer__name", "url")
    autocomplete_fields = ("product", "retailer")
    list_select_related = ("product", "retailer")
    date_hierarchy = "last_checked"
    # Verdicts are worked out from the other shops' prices; the owner acts on them from Things to check.
    readonly_fields = ("sanity", "sanity_reason", "sanity_ratio", "sanity_at", "last_ok_price", "trusted_price", "trusted_at",
                       "shop_published_at", "first_preorder_at", "deal_quantity", "deal_price", "changed_at")

    def save_model(self, request, obj, form, change):
        stamp_shown_change(form)
        super().save_model(request, obj, form, change)
        # A price, stock or shop typed in here is judged like any check, and so is the product it left.
        moved_from = form.initial.get("product") if change and "product" in form.changed_data else None
        for product_id in {obj.product_id, moved_from} - {None}:
            sanity.judge_product(product_id)
        # Show on site unticked is a Hide, ticked again a Show, and another product a move: the days of price
        # history the listing set go or come back with it (pricing.forget_listing, remember_listing).
        if change and "is_active" in form.changed_data:
            if obj.is_active:
                pricing.remember_listing(obj)
            else:
                pricing.forget_listing(obj)
        if moved_from:
            pricing.remember_listing(obj)
            pricing.forget_listing(obj, product_id=moved_from)
        pricing.update_daily_lowest(obj.product)


@admin.register(ImportRun)
class ImportRunAdmin(admin.ModelAdmin):
    list_display = ("retailer", "started_at", "status", "offers_found", "listings_updated", "unmatched_count")
    list_filter = ("retailer",)
    readonly_fields = ("retailer", "note", "started_at", "finished_at", "offers_found", "listings_updated", "error",
                       "what_happened", "unmatched")
    exclude = ("log",)
    date_hierarchy = "started_at"

    @admin.display(description="What happened")
    def what_happened(self, obj):
        from django.utils.html import format_html

        if not obj.log:
            return "Nothing logged. A read keeps its log only when it fails or warns, for a week."
        return format_html(
            '<pre style="white-space: pre-wrap; overflow-wrap: anywhere; margin: 0; font-size: 12px; line-height: 1.5;">{}</pre>',
            obj.log,
        )

    @admin.display(description="Result")
    def status(self, obj):
        if obj.error:
            return "Failed"
        return "Done" if obj.finished_at else "Running"

    @admin.display(description="Unmatched")
    def unmatched_count(self, obj):
        return obj.unmatched.count("\n") + 1 if obj.unmatched else 0

    def has_add_permission(self, request):
        return False


@admin.register(ShopProduct)
class ShopProductAdmin(admin.ModelAdmin):
    list_display = ("title", "retailer", "price", "suggested", "confidence", "status", "source", "last_seen")
    list_filter = ("status", "source", "retailer")
    search_fields = ("title", "suggested__name")
    autocomplete_fields = ("suggested",)
    list_select_related = ("retailer", "suggested")
    readonly_fields = ("retailer", "title", "url", "price", "availability", "image_url", "confidence", "source", "product", "first_seen",
                       "last_seen")
    actions = ["link_to_suggested", "mark_ignored", "mark_review"]
    list_per_page = 50

    def has_add_permission(self, request):
        return False

    @admin.display(description="Link to our product", ordering="suggested__name")
    def suggested_name(self, obj):
        return obj.suggested

    @admin.action(description="Link to our product (creates the listing)")
    def link_to_suggested(self, request, queryset):
        from . import finder

        made = 0
        for row in queryset.select_related("retailer", "suggested"):
            if finder.link(row) is not None:
                made += 1
        self.message_user(request, f"Linked {made}. The next price import fills in the prices.", messages.SUCCESS)

    @admin.action(description="Not one of ours (hide from now on)")
    def mark_ignored(self, request, queryset):
        from . import finder

        for row in queryset.select_related("retailer"):
            finder.ignore(row)

    @admin.action(description="Put back for review")
    def mark_review(self, request, queryset):
        queryset.update(status=ShopProduct.Status.REVIEW)


@admin.register(DailyLowestPrice)
class DailyLowestPriceAdmin(admin.ModelAdmin):
    list_display = ("product", "date", "price")
    list_filter = ("date",)
    search_fields = ("product__name",)
    list_select_related = ("product",)
    date_hierarchy = "date"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(TypeBand)
class TypeBandAdmin(admin.ModelAdmin):
    """Worked out each night by snapshot_daily_prices (or price_bands); nothing here is edited by hand."""

    list_display = ("game", "product_type", "product_set", "n", "p10", "median", "p90", "computed_at")
    list_filter = ("game", "product_type")
    list_select_related = ("game", "product_set")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(OutboundClick)
class OutboundClickAdmin(admin.ModelAdmin):
    list_display = ("created_at", "product", "retailer", "source", "button", "via_rip", "suspect")
    list_filter = ("suspect", "via_rip", "button", "source", "retailer")
    search_fields = ("product__name",)
    list_select_related = ("product", "retailer")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(CardmarketProduct)
class CardmarketProductAdmin(admin.ModelAdmin):
    """Cardmarket's sealed products, as its daily catalogue lists them (catalogue/cardmarket.py). Read only."""

    list_display = ("name", "category", "game", "latest_trend", "added_on")
    list_filter = ("game", "category")
    search_fields = ("name", "=id")
    list_select_related = ("game",)

    @admin.display(description="Trend (€)")
    def latest_trend(self, obj):
        price = obj.prices.order_by("-date").first()
        return price.trend if price else None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(CardmarketMatch)
class CardmarketMatchAdmin(admin.ModelAdmin):
    """Which Cardmarket product each of ours is, as Claude matched it (catalogue/cardmarket_match.py). Only a
    match Claude was sure of, or one you confirm, is used. Claude never asks again about one you answered."""

    list_display = ("product", "cardmarket", "status", "confidence", "reason", "decided_at")
    list_filter = ("status", "product__game")
    search_fields = ("product__name", "cardmarket__name")
    raw_id_fields = ("product", "cardmarket")
    list_select_related = ("product", "cardmarket")
    actions = ("confirm", "reject")

    @admin.action(description="Confirm: this is the same product")
    def confirm(self, request, queryset):
        done = queryset.filter(cardmarket__isnull=False).update(status=CardmarketMatch.Status.CONFIRMED,
                                                                 decided_at=timezone.now())
        self.message_user(request, f"{done} confirmed. Rows with no Cardmarket product were left as they were.")

    @admin.action(description="Reject: not the same product")
    def reject(self, request, queryset):
        done = queryset.update(status=CardmarketMatch.Status.REJECTED, cardmarket=None, decided_at=timezone.now())
        self.message_user(request, f"{done} rejected. Claude will not ask about them again.")


class SalesImportForm(forms.Form):
    file = forms.FileField(label="Network report (CSV)")
    retailer = forms.ModelChoiceField(
        queryset=Retailer.objects.order_by("name"), required=False, label="Shop, when the file has no shop column",
        help_text="eBay's and Amazon's own reports name no shop: choose eBay or Amazon here.",
    )


@admin.register(AffiliateSale)
class AffiliateSaleAdmin(admin.ModelAdmin):
    """Sales the affiliate programmes reported: what clicks earned. Imported from a network's CSV report, or
    entered by hand. The dashboard reads them for commission per 100 clicks, conversion and revenue."""

    list_display = ("ordered_on", "retailer", "game", "status", "commission", "order_value", "click")
    list_filter = ("status", "retailer", "game")
    date_hierarchy = "ordered_on"
    raw_id_fields = ("click",)
    search_fields = ("reference", "note")
    list_select_related = ("retailer", "game", "click")
    change_list_template = "admin/sales_change_list.html"

    def get_urls(self):
        from django.urls import path

        return [path("import/", self.admin_site.admin_view(self.import_view), name="catalogue_affiliatesale_import")
                ] + super().get_urls()

    def import_view(self, request):
        from django.http import HttpResponseRedirect
        from django.shortcuts import render
        from django.urls import reverse

        from .sales import import_report

        if not self.has_add_permission(request):
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied
        form = SalesImportForm(request.POST or None, request.FILES or None)
        if request.method == "POST" and form.is_valid():
            result = import_report(form.cleaned_data["file"].read(), default_retailer=form.cleaned_data["retailer"])
            messages.success(request, f"{result.added} sales added, {result.updated} updated.")
            for line, reason in result.skipped[:20]:
                messages.warning(request, f"Line {line} skipped: {reason}")
            if len(result.skipped) > 20:
                messages.warning(request, f"{len(result.skipped) - 20} more lines skipped.")
            return HttpResponseRedirect(reverse("admin:catalogue_affiliatesale_changelist"))
        context = {**self.admin_site.each_context(request), "form": form, "opts": self.model._meta,
                   "title": "Import a network report"}
        return render(request, "admin/sales_import.html", context)


@admin.register(Restock)
class RestockAdmin(admin.ModelAdmin):
    list_display = ("at", "product", "retailer", "price")
    list_filter = ("retailer",)
    search_fields = ("product__name",)
    list_select_related = ("product", "retailer")
    date_hierarchy = "at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(StockAlert)
class StockAlertAdmin(admin.ModelAdmin):
    list_display = ("product", "email", "max_price", "watch_days", "created_at", "confirmed_at")
    list_filter = ("confirmed_at",)
    search_fields = ("product__name", "email")
    list_select_related = ("product",)
    readonly_fields = ("product", "email", "token", "created_at", "confirmed_at", "max_price", "watch_days")

    def has_add_permission(self, request):
        return False


@admin.register(PushDevice)
class PushDeviceAdmin(admin.ModelAdmin):
    """The devices that hear alerts as notifications (catalogue/push.py): to see and delete, never to add or edit."""
    list_display = ("email", "service", "created_at", "last_sent_at", "failures")
    search_fields = ("email",)
    readonly_fields = ("email", "endpoint", "p256dh", "auth", "created_at", "last_sent_at", "failures")

    def has_add_permission(self, request):
        return False


@admin.register(DropAlert)
class DropAlertAdmin(admin.ModelAdmin):
    list_display = ("product_set", "email", "created_at", "confirmed_at", "preorder_sent_at", "eve_sent_at", "restocks")
    list_filter = ("confirmed_at", "restocks")
    search_fields = ("product_set__name", "email")
    list_select_related = ("product_set",)
    readonly_fields = ("product_set", "email", "token", "created_at", "confirmed_at", "confirm_sent_at",
                       "preorder_sent_at", "eve_sent_at", "eve_for", "day_sent_at", "restocks_asked", "restocks",
                       "restock_sent_at")

    def has_add_permission(self, request):
        return False


class SearchAlertSentInline(admin.TabularInline):
    model = SearchAlertSent
    fields = ("product", "sent_at", "gone_at")
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(SearchAlert)
class SearchAlertAdmin(admin.ModelAdmin):
    """The watchlist page's search alerts. Read only: each belongs to the visitor who asked for it, and its
    email's stop link deletes it. Deleting one here deletes it at once too."""

    list_display = ("game", "product_type", "language", "max_price", "email", "created_at", "confirmed_at", "sent_at")
    list_filter = ("confirmed_at", "game")
    search_fields = ("email",)
    list_select_related = ("game",)
    readonly_fields = ("email", "token", "game", "product_type", "language", "max_price", "created_at",
                       "confirmed_at", "confirm_sent_at", "sent_at")
    inlines = [SearchAlertSentInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ProductAlias)
class ProductAliasAdmin(admin.ModelAdmin):
    list_display = ("slug", "product", "created_at")
    search_fields = ("slug", "product__name")
    autocomplete_fields = ("product",)


@admin.register(RemovedProduct)
class RemovedProductAdmin(admin.ModelAdmin):
    """Addresses of products tidy_catalogue took down. Each answers 410 Gone with links to its set and game for a
    year. Delete one to make its address an ordinary 404."""

    list_display = ("slug", "name", "game", "product_set", "removed_at")
    list_filter = ("game",)
    search_fields = ("slug", "name")
    list_select_related = ("game", "product_set")
    readonly_fields = ("slug", "name", "game", "product_set", "removed_at")

    def has_add_permission(self, request):
        return False


@admin.register(ClaudeAsk)
class ClaudeAskAdmin(admin.ModelAdmin):
    """What was asked of Claude, what it answered and what it cost. Read only: the judge writes it."""

    list_display = ("asked_at", "row_key", "outcome", "verdict", "confidence", "action", "owner_answer", "cost")
    list_filter = ("kind", "outcome", "verdict", "action")
    date_hierarchy = "asked_at"

    @admin.display(description="Cost")
    def cost(self, obj):
        from .judge import dollars

        return dollars(obj.cost_micros + obj.reserved_micros)

    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# Refer a friend ----------------------------------------------------------------------------------

@admin.register(ReferralSettings)
class ReferralSettingsAdmin(admin.ModelAdmin):
    """The one row of owner controls. The list goes straight to it."""

    fields = ("is_on", "keyrings_left", "ends_on", "max_per_referrer", "summary")
    readonly_fields = ("summary",)

    def has_add_permission(self, request):
        return False   # the list opens the one row, made on first use; checking here would cost every admin page a query

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        from django.http import HttpResponseRedirect
        from django.urls import reverse

        row = ReferralSettings.load()
        return HttpResponseRedirect(reverse("admin:catalogue_referralsettings_change", args=[row.pk]))

    @admin.display(description="Now")
    def summary(self, obj):
        from . import referrals

        counts = Referral.objects.aggregate(
            review=Count("pk", filter=models.Q(status=Referral.Status.REVIEW)),
            complete=Count("pk", filter=models.Q(status=Referral.Status.COMPLETE)),
        )
        to_post = referrals.to_post(KeyringClaim.objects.all()).count()
        state = "open to new people" if referrals.taking_part(obj) else "closed to new people"
        return (f"The offer is {state}. Referrals for review: {counts['review']}. Complete: {counts['complete']}. "
                f"Keyrings to post: {to_post}.")

    def save_model(self, request, obj, form, change):
        from . import referrals

        super().save_model(request, obj, form, change)
        referrals.refresh_flag(obj)


@admin.register(DropSpotlight)
class DropSpotlightAdmin(admin.ModelAdmin):
    """The one row for the home page's drop spotlight. The list goes straight to it."""

    fields = ("product_set", "discord_invite", "now")
    readonly_fields = ("now",)
    autocomplete_fields = ("product_set",)

    def has_add_permission(self, request):
        return False   # the list opens the one row, made on first use

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        from django.http import HttpResponseRedirect
        from django.urls import reverse

        row = DropSpotlight.load()
        return HttpResponseRedirect(reverse("admin:catalogue_dropspotlight_change", args=[row.pk]))

    @admin.display(description="Now")
    def now(self, obj):
        from . import drop_alerts
        from .drops import RECENT_DAYS

        if obj.product_set_id is None:
            return "Nothing shows. Choose a drop to put it at the top of the home page."
        day = obj.product_set.release_date
        alerts = DropAlert.objects.filter(product_set=obj.product_set, confirmed_at__isnull=False)
        counts = alerts.aggregate(all=Count("pk"), every=Count("pk", filter=models.Q(restocks=True)))
        when = f"out {day:%a %-d %b %Y}" if day else "no release day yet, so no restock emails"
        until = drop_alerts.restocks_until(day)
        shown = ("showing on the home page" if day is None or timezone.localdate() <= day + timedelta(days=RECENT_DAYS)
                 else "no longer showing: its release day was over 14 days ago")
        tail = f" Restock emails run until {until:%-d %b}." if until else ""
        return (f"{obj.product_set.name}, {when}, {shown}. Confirmed reminders: {counts['all']}, of them with every "
                f"alert: {counts['every']}.{tail}")


@admin.register(Partner)
class PartnerAdmin(admin.ModelAdmin):
    """The partners shown by their logos on the home page (web/partners.py). Nothing shows until one is added."""

    list_display = ("display_name", "retailer", "position", "is_shown")
    list_editable = ("position", "is_shown")
    autocomplete_fields = ("retailer",)
    fields = ("retailer", "name", "website", "logo", "preview", "position", "is_shown")
    readonly_fields = ("preview",)

    @admin.display(description="Name")
    def display_name(self, obj):
        return obj.display_name or f"Partner {obj.pk}"

    @admin.display(description="How it looks")
    def preview(self, obj):
        if not obj.pk or not obj.logo:
            return "Save to see the logo as visitors do."
        return format_html('<img src="{}" alt="" width="{}" height="{}" style="width:120px;height:auto;padding:20px;'
                           'border:1px solid var(--hairline-color);background:#fff">',
                           obj.logo.url, obj.logo_width or 120, obj.logo_height or 120)


@admin.register(VisitorCheck)
class VisitorCheckAdmin(admin.ModelAdmin):
    """The one row for the visitor check (web/botcheck.py). The list goes straight to it."""

    fields = ("on", "mode", "countries", "busy_percent")
    radio_fields = {"mode": admin.VERTICAL}

    def has_add_permission(self, request):
        return False   # the list opens the one row, made on first use

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        from django.http import HttpResponseRedirect
        from django.urls import reverse

        return HttpResponseRedirect(reverse("admin:catalogue_visitorcheck_change", args=[VisitorCheck.load().pk]))


@admin.register(ShopEvidence)
class ShopEvidenceAdmin(admin.ModelAdmin):
    """Dated, sourced facts about a shop for its scorecard (web/scorecard.py). Anyone with Admin can add and edit them;
    only the owner (a superuser) approves one to show, and an edit after approval takes it off the page until he
    approves it again. Ben's handover, 14 Dec 2026: "Taco gathers evidence and drafts, Ben approves anything published
    about a named shop"."""

    list_display = ("retailer", "kind", "statement", "checked_on", "approved", "shop_reply_given", "scorecard")
    list_filter = ("approved", "kind", "retailer")
    list_select_related = ("retailer",)
    search_fields = ("statement", "retailer__name")
    autocomplete_fields = ("retailer",)
    actions = ["approve", "withdraw"]

    @admin.display(boolean=True, description="Shop replied")
    def shop_reply_given(self, obj):
        return bool(obj.shop_reply)

    @admin.display(description="Scorecard")
    def scorecard(self, obj):
        return format_html('<a href="{}">Open</a>', reverse("web:shop_scorecard", args=[obj.retailer.slug]))

    def get_readonly_fields(self, request, obj=None):
        return () if request.user.is_superuser else ("approved",)

    def save_model(self, request, obj, form, change):
        if obj.approved and not request.user.is_superuser:
            obj.approved = False
        if change and not request.user.is_superuser and form.changed_data:
            obj.approved = False   # changed since it was approved: off the page until approved again
        if obj.approved and (not change or "approved" in form.changed_data):
            obj.approved_on = timezone.localdate()
        super().save_model(request, obj, form, change)

    def get_actions(self, request):
        actions = super().get_actions(request)
        if not request.user.is_superuser:
            actions.pop("approve", None)
        return actions

    @admin.action(description="Approve to show on the shop's scorecard")
    def approve(self, request, queryset):
        if not request.user.is_superuser:
            return
        done = queryset.filter(approved=False).update(approved=True, approved_on=timezone.localdate())
        messages.success(request, f"{done} approved.")

    @admin.action(description="Take off the shop's scorecard")
    def withdraw(self, request, queryset):
        done = queryset.filter(approved=True).update(approved=False)
        messages.success(request, f"{done} taken off.")


HELPER_FILES = ("ripraptor_helper.py", "Start RipRaptor helper.bat", "Read me.txt")


@admin.register(Helper)
class HelperAdmin(admin.ModelAdmin):
    """Laptop helpers (catalogue/helper.py): computers of the owner's that read Shopify shops for the reader, several
    at once. Adding one makes its key, shown once; only its hash is kept. Make a new key replaces a lost one, and the
    helper itself is downloaded from here, ready for this site."""

    list_display = ("name", "is_active", "max_shops", "requests_per_second", "last_seen_at", "reading_now")
    list_editable = ("is_active", "max_shops", "requests_per_second")
    readonly_fields = ("setup", "last_seen_at", "version")
    actions = ["make_new_key"]

    def get_fields(self, request, obj=None):
        fields = ["name", "is_active", "max_shops", "requests_per_second", "setup"]
        return fields + ["last_seen_at", "version"] if obj is not None else fields

    @admin.display(description="Reading now")
    def reading_now(self, obj):
        return obj.reads.filter(status=HelperRead.Status.READING).count()

    @admin.display(description="Setting it up")
    def setup(self, obj=None):
        return format_html(
            "1. Install Python from python.org on the laptop (free; tick “Add python.exe to PATH”).<br>"
            "2. <a href=\"{}\">Download the helper</a> and unzip it.<br>"
            "3. Double-click “Start RipRaptor helper.bat” and paste this helper's key when it asks. The key is shown "
            "once, when the helper is added or given a new key.",
            reverse("admin:catalogue_helper_download"))

    def save_model(self, request, obj, form, change):
        key = None
        if not obj.key_hash:
            from . import helper

            key, obj.key_hash = helper.new_key()
        super().save_model(request, obj, form, change)
        if key:
            self.show_key(request, obj, key)

    def show_key(self, request, obj, key):
        messages.warning(request, format_html(
            "The key for {}: <code>{}</code> Copy it now and paste it into the helper when it asks: it is not shown "
            "again.", obj.name, key))

    @admin.action(description="Make a new key (the old one stops working)")
    def make_new_key(self, request, queryset):
        from . import helper

        for obj in queryset:
            key, obj.key_hash = helper.new_key()
            obj.save(update_fields=["key_hash"])
            self.show_key(request, obj, key)

    def get_urls(self):
        from django.urls import path

        return [path("download/", self.admin_site.admin_view(self.download_view), name="catalogue_helper_download"),
                *super().get_urls()]

    def download_view(self, request):
        """The helper as a zip: the script, set to this site's address, its Windows launcher and its read me."""
        import io
        import zipfile

        from django.conf import settings
        from django.core.exceptions import PermissionDenied
        from django.http import HttpResponse

        if not self.has_view_permission(request):
            raise PermissionDenied
        folder = settings.BASE_DIR / "helper"
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in HELPER_FILES:
                data = (folder / name).read_bytes()
                if name.endswith(".py"):
                    site = getattr(settings, "RIPRAPTOR_SITE_URL", "").rstrip("/") or "https://ripraptor.com"
                    data = data.replace(b'SITE = "https://ripraptor.com"', f'SITE = "{site}"'.encode(), 1)
                archive.writestr(f"RipRaptor helper/{name}", data)
        response = HttpResponse(buffer.getvalue(), content_type="application/zip")
        response["Content-Disposition"] = 'attachment; filename="RipRaptor helper.zip"'
        response["Cache-Control"] = "no-store"
        return response


@admin.register(HelperRead)
class HelperReadAdmin(admin.ModelAdmin):
    """Each shop read a laptop helper took, the last two days of them (catalogue/helper.py)."""

    list_display = ("retailer", "helper", "status", "claimed_at", "pages", "fetch_seconds", "note")
    list_filter = ("status", "helper")
    list_select_related = ("retailer", "helper")
    readonly_fields = [field.name for field in HelperRead._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(CrawlerSettings)
class CrawlerSettingsAdmin(admin.ModelAdmin):
    """The one row of crawler settings (catalogue/worker.py reads them every few seconds). The list goes straight to it;
    what the reader is doing now is at the top, with Pause all or Resume all beside the title (crawl.pause_all, the same
    switch as on Crawl health)."""

    readonly_fields = ("now", "cards_now")
    # One figure to set, the target; the rest is fine tuning, folded away, that Use the recommended settings sets in
    # one tap (CrawlerSettings.RECOMMENDED). The owner, 15 Dec 2026: "simplify the configuration so that it is the best
    # it can be. With the aim of having all shops read no longer than 3 hours and the website still being usable".
    fieldsets = (
        ("Now", {"fields": ("now",)}),
        ("The target", {
            "fields": ("read_at_least_every_minutes",),
            "description": "The one figure to set: how long a shop may go unread. The reader takes the shop unread "
                           "longest first, as many at once as the fine tuning below allows, and holds back whenever "
                           "the website needs the processors. Use the recommended settings, beside the title, sets "
                           "this and the fine tuning for every shop within 3 hours on this server. It leaves the "
                           "bots and card prices as they are.",
        }),
        ("Fine tuning: how much runs at once", {
            "classes": ("collapse",),
            "fields": ("max_jobs", "one_read_memory_percent", "job_gap_seconds"),
        }),
        ("Fine tuning: when the server is busy", {
            "classes": ("collapse",),
            "fields": ("cpu_pause_percent", "cpu_resume_percent", "cpu_window_seconds", "cpu_max_percent", "slow_seconds"),
            "description": "The website always comes first. While the processors are busy, the reader starts no new "
                           "shop reads or checks; the ones running finish safely.",
        }),
        ("Fine tuning: quiet shops", {
            "classes": ("collapse",),
            "fields": ("quiet_read_every_minutes",),
            "description": "Each shop's own Read every and Reading priority are in the Retailers list, where both can be "
                           "changed for many shops at once. Products checked more or less often are set on each product, "
                           "or with the Stock checks actions in the Products list.",
        }),
        ("Bots on the website", {
            "classes": ("collapse",),
            "fields": ("bots_search_share", "bots_search_busy", "bots_other_share", "bots_other_busy",
                       "pages_per_address"),
            "description": "How much of the server the bots may take. A bot over its share, or asking while the server "
                           "is busy, is told to come back in two minutes. Server health counts them as Bots asked to "
                           "come back later. A script calling itself a browser has no bot's name, so it is held to the "
                           "pages one address may open in a minute instead, far more than any person reads; Server "
                           "health counts those as Addresses over the page limit.",
        }),
        ("Card prices", {
            "classes": ("collapse",),
            "fields": ("cards_daily", "cards_now"),
            "description": "Cardmarket's sealed prices and each set's chase cards, with their pictures. "
                           "Read on their own schedule, apart from the shops, so they never slow the reading of "
                           "prices. Pause all does not stop them: Stop does.",
        }),
    )

    def has_add_permission(self, request):
        return False   # the list opens the one row, made on first use

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        from django.http import HttpResponseRedirect

        return HttpResponseRedirect(reverse("admin:catalogue_crawlersettings_change", args=[CrawlerSettings.load().pk]))

    def get_urls(self):
        from django.urls import path

        return [path("pause/", self.admin_site.admin_view(self.pause_view), name="catalogue_crawlersettings_pause"),
                path("recommended/", self.admin_site.admin_view(self.recommended_view),
                     name="catalogue_crawlersettings_recommended"),
                path("cards/", self.admin_site.admin_view(self.cards_view), name="catalogue_crawlersettings_cards"),
                path("panel/", self.admin_site.admin_view(self.panel_view), name="catalogue_crawlersettings_panel"),
                path("next/", self.admin_site.admin_view(self.next_view), name="catalogue_crawlersettings_next"),
                *super().get_urls()]

    def next_view(self, request):
        """Top of queue on a shop in the reader's slots (crawl.read_now, as Read now on Crawl health): the owner, 16
        Dec 2026, "Add a button crawler settings on each shop that adds it to top of queue". Posted only."""
        from django.core.exceptions import PermissionDenied
        from django.db import DatabaseError
        from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect

        from . import crawl

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_change_permission(request):
            raise PermissionDenied
        pk = request.POST.get("shop", "")
        shop = (Retailer.objects.filter(is_active=True).exclude(source_type=Retailer.Source.MANUAL)
                .filter(pk=pk).first() if pk.isdigit() else None)
        if shop is None:
            raise Http404("No such shop.")
        try:
            crawl.read_now(shop)
            self.message_user(request, crawl.asked_words(shop), messages.SUCCESS)
        except (DatabaseError, OSError):
            self.message_user(request, "The database was busy, so nothing changed. Tap the button again.", messages.ERROR)
        return HttpResponseRedirect(
            reverse("admin:catalogue_crawlersettings_change", args=[CrawlerSettings.load().pk]) + "#reader-panel")

    def panel_view(self, request):
        """The reader's slots on their own (catalogue/reader_panel.py), for the page's script to swap in every 10
        seconds. Never kept."""
        from django.core.exceptions import PermissionDenied
        from django.shortcuts import render

        from . import reader_panel

        if not self.has_view_permission(request):
            raise PermissionDenied
        response = render(request, "admin/reader_panel.html", {"panel": reader_panel.build()})
        response["Cache-Control"] = "no-store"
        return response

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        """Each setting says the figures it may take, from its own limits: "Allowed: 1 to 8." The owner, 14 Dec 2026:
        "Should show processor and the acceptable ranges"."""
        from django.core.validators import MaxValueValidator, MinValueValidator

        field = super().formfield_for_dbfield(db_field, request, **kwargs)
        if field is None or not getattr(db_field, "validators", None):
            return field
        low = next((v.limit_value for v in db_field.validators if isinstance(v, MinValueValidator)), None)
        high = next((v.limit_value for v in db_field.validators if isinstance(v, MaxValueValidator)), None)
        if high is not None:
            field.help_text = f"{field.help_text} Allowed: {low if low is not None else 0} to {high}.".strip()
        elif low is not None:
            field.help_text = f"{field.help_text} At least {low}.".strip()
        return field

    def recommended_view(self, request):
        """Use the recommended settings (CrawlerSettings.RECOMMENDED), from the button beside the title. Posted only.
        The reader takes them up within seconds, as any change."""
        from django.core.exceptions import PermissionDenied
        from django.db import DatabaseError
        from django.http import HttpResponseNotAllowed, HttpResponseRedirect

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_change_permission(request):
            raise PermissionDenied
        row = CrawlerSettings.load()
        changed = row.off_recommended()
        try:
            if changed:
                CrawlerSettings.objects.filter(pk=row.pk).update(**CrawlerSettings.RECOMMENDED)
                self.log_change(request, row, "Used the recommended settings: " + "; ".join(
                    f"{name} {was} to {now}" for name, was, now in changed))
                self.message_user(request, "The recommended settings are in use: " + "; ".join(
                    f"{name} was {was}, now {now}" for name, was, now in changed)
                    + ". The reader follows them within 15 seconds, with no restart.", messages.SUCCESS)
            else:
                self.message_user(request, "Every setting is already as recommended.", messages.SUCCESS)
        except (DatabaseError, OSError):
            self.message_user(request, "The database was busy, so nothing changed. Tap the button again.", messages.ERROR)
        return HttpResponseRedirect(reverse("admin:catalogue_crawlersettings_change", args=[row.pk]))

    def cards_view(self, request):
        """Read card prices now, or Stop, from the buttons in Card prices (catalogue/card_prices.py). Posted only."""
        from django.core.exceptions import PermissionDenied
        from django.db import DatabaseError
        from django.http import HttpResponseNotAllowed, HttpResponseRedirect

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_change_permission(request):
            raise PermissionDenied
        CrawlerSettings.load()
        try:
            if request.POST.get("action") == "stop":
                CrawlerSettings.objects.filter(pk=1).update(cards_stop_at=timezone.now())
                self.message_user(request, "The card prices read stops within a minute, and nothing more is read on "
                                           "its own until tomorrow morning. Prices and pictures already saved are "
                                           "kept.", messages.SUCCESS)
            else:
                CrawlerSettings.objects.filter(pk=1).update(cards_asked_at=timezone.now())
                self.message_user(request, "Card prices start reading within 5 minutes. The prices take a minute or "
                                           "two; the pictures follow, the newest sets first.", messages.SUCCESS)
        except (DatabaseError, OSError):
            self.message_user(request, "The database was busy, so nothing changed. Tap the button again.", messages.ERROR)
        return HttpResponseRedirect(reverse("admin:catalogue_crawlersettings_change", args=[CrawlerSettings.load().pk]))

    def pause_view(self, request):
        """Pause all or Resume all (crawl.pause_all), from the button beside the title. Posted only."""
        from django.core.exceptions import PermissionDenied
        from django.db import DatabaseError
        from django.http import HttpResponseNotAllowed, HttpResponseRedirect

        from . import crawl

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        if not self.has_change_permission(request):
            raise PermissionDenied
        try:
            if request.POST.get("action") == "pause_all":
                crawl.pause_all()
                self.message_user(request, "Reading is paused for every shop. Jobs running now finish first; no new one "
                                           "starts until you tap Resume all.", messages.SUCCESS)
            else:
                crawl.resume_all()
                self.message_user(request, "Reading has resumed. Each shop is read on its own schedule, within these "
                                           "settings.", messages.SUCCESS)
        except (DatabaseError, OSError):
            self.message_user(request, "The database was busy, so nothing changed. Tap the button again.", messages.ERROR)
        return HttpResponseRedirect(reverse("admin:catalogue_crawlersettings_change", args=[CrawlerSettings.load().pk]))

    def change_view(self, request, object_id, form_url="", extra_context=None):
        from . import crawl

        from . import reader_panel

        CrawlerSettings.load()   # the one row, made on first use, whichever way the page is opened
        return super().change_view(request, object_id, form_url, {**(extra_context or {}), "paused": crawl.all_paused(),
                                                                  "panel": reader_panel.build()})

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if form.changed_data:
            self.message_user(request, "The background reader uses the new settings within 15 seconds, with no restart.",
                              messages.INFO)

    @admin.display(description="The background reader")
    def now(self, obj):
        """What the reader is doing, from its last heartbeat (every 30 seconds)."""
        from django.conf import settings
        from django.utils.html import format_html_join

        from . import crawl
        from .insights import clock
        from .models import WorkerState
        from .server_health import live

        now = timezone.now()
        state = WorkerState.current()
        differ = obj.off_recommended()
        advice = ("Every setting is as recommended for every shop within 3 hours." if not differ else
                  "Not as recommended: " + "; ".join(f"{name} is {was} (recommended {best})" for name, was, best in differ)
                  + ". Use the recommended settings, beside the title, sets them.")
        if state is None or not state.alive(now):
            return format_html('<p>Not running, so nothing is read and these settings wait for it. <a href="{}">Crawl '
                               "health</a> says why.</p><p>{}</p>", reverse("crawl"), advice)
        lines = []
        if crawl.all_paused(state):
            lines.append("Pause all is on: no shop is read or checked until you tap Resume all.")
        window = obj.cpu_window_seconds
        cpu, read_at = live(state, now)
        busy = "" if cpu is None else (f"{cpu:.0f}% busy over the last {window} seconds, read at "
                                       f"{timezone.localtime(read_at):%H:%M:%S}")
        if state.held_since:
            lines.append(f"New jobs held since {clock(state.held_since, now)}: the processors are {busy or 'busy'}. Jobs "
                         f"start again under {obj.cpu_resume_percent}%.")
        elif busy:
            lines.append(f"Processors {busy}: jobs start as usual. New jobs are held only at {obj.cpu_pause_percent}% or over.")
        if state.slowed:
            lines.append(f"Running jobs are slowed by {obj.slow_seconds} seconds a request.")
        threads = getattr(settings, "RIPRAPTOR_WORKER_THREADS", 6)
        if obj.max_jobs > threads:
            lines.append(f"The reader has {threads} threads, so at most {threads} jobs run at once.")
        lines.append(advice)
        running = [f"{job.get('label', '')} ({job.get('minutes', 0)} min)" for job in state.running or []]
        lines.append(f"Running now: {', '.join(running)}." if running else "Running now: nothing.")
        return format_html(
            '{}<p>As of {}. <a href="{}">Server health</a> shows the last 24 hours of the processors, the website\'s '
            'speed and the reading; <a href="{}">Crawl health</a> shows each shop.</p>',
            format_html_join("", "<p>{}</p>", ((line,) for line in lines)),
            clock(state.heartbeat_at, now), reverse("server_health"), reverse("crawl"))

    @admin.display(description="Now")
    def cards_now(self, obj):
        """The card prices read (catalogue/card_prices.py): going or not, the last one and what it did, how the
        chase cards' pictures stand, and Read card prices now or Stop. The buttons belong to the form beside the title
        (change_form.html), as a form cannot sit inside this one."""
        from django.utils.html import format_html_join

        from . import card_pictures, card_prices
        from .insights import clock
        from .models import WorkerState

        now = timezone.now()
        state = WorkerState.current()
        lines = []
        going = card_prices.running(state, now)
        started = state.cards_started_at if state is not None else None
        if going:
            lines.append(f"Reading now, since {clock(state.cards_since, now)}.")
        if state is not None and state.cards_prices_done_at is not None:
            lines.append(f"Prices last read {clock(state.cards_prices_done_at, now)}: "
                         f"{state.cards_note or 'no word on it.'}")
        elif state is not None and state.cards_note:
            lines.append(f"Last read: {state.cards_note}")
        elif not going:
            lines.append("Not read yet.")
        pictures = (state.cards_pictures if state is not None else None) or {}
        looked = card_prices.moment(pictures.get("at"))
        if looked is not None:
            have, none, waiting = (pictures.get(key) or 0 for key in ("have", "none", "waiting"))
            line = f"Pictures, looked for {clock(looked, now)}: {have} of {have + none + waiting} Pokémon chase cards have one."
            if waiting:
                again = (pictures.get("tries") or 0) < card_prices.PICTURE_TRIES and obj.cards_daily
                line += (f" {waiting} are still to fetch" + (", tried again each hour." if again else
                                                             ", tried again with the next read."))
            if none:
                line += f" {none} have none at the source."
            if pictures.get("error") and waiting:
                line += f" It last said: {pictures['error']}"
            lines.append(line)
        # The other games' pictures, each from its own source (catalogue/card_sources.py): what the last run saved,
        # what still waits, and what a source said where one would not answer.
        rest = pictures.get("others") or {}
        if rest:
            line = f"The other games' pictures: {rest.get('saved') or 0:,} saved in the last run"
            line += f", {rest['waiting']:,} still to fetch." if rest.get("waiting") else ", none waiting."
            if rest.get("said"):
                line += f" It last said: {rest['said']}"
            lines.append(line)
        # Every game's chase cards, pictured and blank (the owner, 3 Dec 2026, of a Digimon card opened blank: "Need
        # to know how many blanks we have").
        games = card_pictures.standing()
        if games:
            cards, blank = sum(row["cards"] for row in games), sum(row["blank"] for row in games)
            lines.append(f"Every game: {cards:,} chase cards in {sum(row['sets'] for row in games):,} sets. "
                         f"{cards - blank:,} have a picture and {blank:,} are blank.")
            lines.append("Blank, by game: " + "; ".join(
                f"{row['game']} {row['blank']:,} of {row['cards']:,}" for row in games) + ".")
        if obj.cards_asked_at and (started is None or obj.cards_asked_at > started) and not going:
            lines.append("Read card prices now was tapped: it starts within 5 minutes.")
        if obj.cards_stop_at and started is not None and obj.cards_stop_at >= started and not going:
            lines.append("Stopped: nothing more is read on its own until tomorrow morning, or Read card prices now.")
        button = (format_html('<button type="submit" form="cards-form" name="action" value="stop" class="button">'
                              "Stop</button>") if going else
                  format_html('<button type="submit" form="cards-form" name="action" value="read" class="button">'
                              "Read card prices now</button>"))
        return format_html("{}<p>{}</p>", format_html_join("", "<p>{}</p>", ((line,) for line in lines)), button)


@admin.register(SiteLook)
class SiteLookAdmin(admin.ModelAdmin):
    """The one row for the site's look (web/look.py): the new home page's switch, and the Trustpilot review card's
    (web/static/js/review-card.js). The list goes straight to it."""

    fields = ("feed_home", "compact", "preview", "review_card")
    readonly_fields = ("preview",)

    def has_add_permission(self, request):
        return False   # the list opens the one row, made on first use

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        from django.http import HttpResponseRedirect
        from django.urls import reverse

        return HttpResponseRedirect(reverse("admin:catalogue_sitelook_change", args=[SiteLook.load().pk]))

    @admin.display(description="See it first")
    def preview(self, obj):
        from django.urls import reverse
        from django.utils.html import format_html

        return format_html(
            '<a href="{}?look=compact" target="_blank" rel="noopener">The compact layout</a>, '
            '<a href="{}?look=feed" target="_blank" rel="noopener">the new home page</a> and '
            '<a href="{}?look=classic" target="_blank" rel="noopener">the usual one</a>, whichever is switched on. '
            "Only staff see a preview; visitors see the one ticked above.",
            reverse("web:home"), reverse("web:home"), reverse("web:home"))


@admin.register(SeasonalThemes)
class SeasonalThemesAdmin(admin.ModelAdmin):
    """The one row for the seasonal themes (web/seasons.py): the On switch, and each theme's dates with a link to
    see it now. The list goes straight to it."""

    fields = ("on", "themes")
    readonly_fields = ("themes",)

    def has_add_permission(self, request):
        return False   # the list opens the one row, made on first use

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        from django.http import HttpResponseRedirect
        from django.urls import reverse

        row = SeasonalThemes.load()
        return HttpResponseRedirect(reverse("admin:catalogue_seasonalthemes_change", args=[row.pk]))

    @admin.display(description="Themes")
    def themes(self, obj):
        from django.urls import reverse
        from django.utils.html import format_html_join

        from web import seasons

        today = timezone.localdate()
        showing = seasons.theme_for(today) if obj.on else None
        rows = []
        # Soonest first: the one showing now, then the next to come.
        for theme in sorted(seasons.THEMES, key=lambda theme: theme.next_window(today)):
            first, last = theme.next_window(today)
            if theme.is_on(today):
                state = "showing now" if obj.on else "would be showing now, but themes are off"
            else:
                state = f"next from {first:%a %-d %b %Y}"
            rows.append((theme.name, f"{first:%-d %b} to {last:%-d %b}", state,
                         f"{reverse('web:home')}?{seasons.PREVIEW}={theme.key}"))
        lead = (f"Showing now: {showing.name}." if showing
                else "Nothing showing today." if obj.on else "Themes are off: the site has its usual look.")
        listed = format_html_join(
            "", '<li><strong>{}</strong>, {}: {}. <a href="{}" target="_blank" rel="noopener">See it now</a></li>',
            rows,
        )
        return format_html('<p>{}</p><ul style="margin-left: 1.5em">{}</ul><p>See it now shows a theme only to people '
                           "signed in to Admin, on any page. Easter moves with Easter Sunday each year.</p>",
                           lead, listed)


@admin.register(FeaturedSettings)
class FeaturedSettingsAdmin(admin.ModelAdmin):
    """The one row for the home page's Rip's Picks and Featured deals. The list goes straight to it."""

    fields = ("rips_picks", "paying_only", "paying_shops")
    readonly_fields = ("paying_shops",)

    def has_add_permission(self, request):
        return False   # the list opens the one row, made on first use

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        from django.http import HttpResponseRedirect
        from django.urls import reverse

        row = FeaturedSettings.load()
        return HttpResponseRedirect(reverse("admin:catalogue_featuredsettings_change", args=[row.pk]))

    @admin.display(description="Shops that count as paying")
    def paying_shops(self, obj):
        """The shops whose deals count as paying now: an affiliate link format on the retailer, or eBay or Amazon."""
        names = list(Retailer.objects.filter(is_active=True).filter(
            ~models.Q(affiliate_url_template="")
            | models.Q(source_type__in=[Retailer.Source.EBAY, Retailer.Source.AMAZON])
        ).order_by("name").values_list("name", flat=True))
        if not names:
            return "None yet. Add a shop's affiliate link format under Retailers and it counts from then on."
        return ", ".join(names) + ". Add a shop's affiliate link format under Retailers to add it."

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        from .signals import clear_list_caches

        clear_list_caches(force=True)   # the home page's cached row is built again with the new choice


# A Discord webhook's address: https://discord.com/api/webhooks/<id>/<token> (older ones say discordapp.com).
DISCORD_WEBHOOK = re.compile(r"^https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+$")


class DiscordChannelForm(forms.ModelForm):
    """The webhook address is typed as a password: never shown again once saved, and an empty box keeps it."""

    webhook_url = forms.CharField(
        label="Webhook address", required=False, widget=forms.PasswordInput(render_value=False),
        help_text="In Discord: Edit Channel, Integrations, Webhooks, New Webhook, Copy Webhook URL. Paste it here. "
                  "Leave empty to keep the one saved.",
    )
    send_test = forms.BooleanField(
        label="Send a test post", required=False,
        help_text="Tick and save to post one hello to this channel, with the name and picture above.",
    )

    class Meta:
        model = DiscordChannel
        fields = "__all__"
        widgets = {"games": forms.CheckboxSelectMultiple}   # tick boxes: a phone can use them

    def clean_webhook_url(self):
        typed = self.cleaned_data.get("webhook_url", "").strip()
        if not typed:
            if not self.instance.webhook_url:
                raise forms.ValidationError("Paste the channel's webhook address from Discord.")
            return self.instance.webhook_url
        if not DISCORD_WEBHOOK.match(typed):
            raise forms.ValidationError("That is not a Discord webhook address. It starts https://discord.com/api/webhooks/")
        return typed

    def clean(self):
        cleaned = super().clean()
        if not any(cleaned.get(name) for name in ("restocks", "preorders", "price_drops", "drop_days")):
            raise forms.ValidationError("Tick at least one update for this channel.")
        return cleaned


@admin.register(DiscordChannel)
class DiscordChannelAdmin(admin.ModelAdmin):
    """The channels RipRaptor posts to on the owner's Discord (catalogue/discord.py), one page each: its webhook,
    which updates and games, how often, and how its posts look."""

    form = DiscordChannelForm
    list_display = ("label", "updates", "every_minutes", "is_active", "last_post")
    list_filter = ("is_active",)
    fieldsets = (
        (None, {"fields": ("label", "webhook_url", "webhook_saved", "is_active")}),
        ("Updates for this channel", {"fields": ("restocks", "preorders", "price_drops", "drop_days", "games", "sets",
                                                 "min_drop_percent")}),
        ("How often", {"fields": ("every_minutes", "per_post")}),
        ("How it looks", {"fields": ("username", "use_logo", "send_test")}),
    )
    readonly_fields = ("webhook_saved",)
    autocomplete_fields = ("sets",)   # type a set's name: hundreds of sets are too many to tick

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("sets")   # the list names each channel's sets

    @admin.display(description="Saved webhook")
    def webhook_saved(self, obj):
        return obj.webhook_hint if obj and obj.pk else "not set"

    @admin.display(description="Updates")
    def updates(self, obj):
        names = [label for field, label in (("restocks", "Back in stock"), ("preorders", "Pre-orders"),
                                            ("price_drops", "Price drops"), ("drop_days", "Out today"))
                 if getattr(obj, field)]
        sets = [product_set.name for product_set in obj.sets.all()]
        return (", ".join(names) or "None") + (f" ({', '.join(sets)} only)" if sets else "")

    @admin.display(description="Last post")
    def last_post(self, obj):
        from . import discord

        last = obj.posts.exclude(kind=discord.NOTED).order_by("-posted_at").values_list("posted_at", flat=True).first()
        return timezone.localtime(last).strftime("%d %b %H:%M") if last else "Nothing yet"

    def save_model(self, request, obj, form, change):
        from . import discord

        super().save_model(request, obj, form, change)
        if form.cleaned_data.get("send_test"):
            try:
                discord.test(channels_to=[obj])
            except discord.DiscordError as exc:
                self.message_user(request, f"Test not posted: {exc}. Check the webhook address.", messages.ERROR)
            else:
                self.message_user(request, f"Test posted to {obj.label}.")


@admin.register(DiscordPost)
class DiscordPostAdmin(admin.ModelAdmin):
    """What has been posted to Discord, newest first, so each piece of news goes once. Read only."""

    list_display = ("key", "kind", "posted_at")
    list_filter = ("kind",)
    search_fields = ("key",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Referrer)
class ReferrerAdmin(admin.ModelAdmin):
    list_display = ("email", "created_at", "confirmed_at")
    list_filter = ("confirmed_at",)
    search_fields = ("email",)
    readonly_fields = ("email", "email_key", "code", "token", "connection", "network", "created_at",
                       "confirm_sent_at", "confirmed_at")

    def has_add_permission(self, request):
        return False


class ClaimInline(admin.TabularInline):
    model = KeyringClaim
    fields = ("role", "submitted_at", "posted_at")
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Referral)
class ReferralAdmin(admin.ModelAdmin):
    list_display = ("__str__", "status", "review_reason", "created_at", "completed_at", "emails_sent_at")
    list_filter = ("status",)
    list_select_related = ("referrer",)
    readonly_fields = ("referrer", "friend_email", "friend_key", "token", "connection", "network", "status",
                       "review_reason", "created_at", "confirm_sent_at", "completed_at", "emails_sent_at", "cancelled_at")
    inlines = [ClaimInline]
    actions = ["approve", "cancel"]

    def has_add_permission(self, request):
        return False

    # Deleting puts any keyring still promised back in stock, as Cancel does.
    def delete_model(self, request, obj):
        from . import referrals

        referrals.delete_referrals(Referral.objects.filter(pk=obj.pk))

    def delete_queryset(self, request, queryset):
        from . import referrals

        referrals.delete_referrals(queryset)

    @admin.action(description="Approve: email both people for their address")
    def approve(self, request, queryset):
        from . import referrals

        done = sum(referrals.approve(referral) for referral in queryset.filter(status=Referral.Status.REVIEW))
        self.message_user(request, f"Approved {done}. Referrals not held for review were left alone.")

    @admin.action(description="Cancel: no more emails, keyrings back to stock")
    def cancel(self, request, queryset):
        from . import referrals

        done = sum(referrals.cancel(referral) for referral in queryset)
        self.message_user(request, f"Cancelled {done}. Nobody was emailed.", messages.WARNING)


class ToPostFilter(admin.SimpleListFilter):
    title = "state"
    parameter_name = "state"

    def lookups(self, request, model_admin):
        return [("to_post", "To post"), ("waiting", "Address not sent yet"), ("posted", "Posted")]

    def queryset(self, request, queryset):
        from . import referrals

        if self.value() == "to_post":
            return referrals.to_post(queryset)
        if self.value() == "waiting":
            return queryset.filter(submitted_at__isnull=True)
        if self.value() == "posted":
            return queryset.filter(posted_at__isnull=False)
        return queryset


@admin.register(KeyringClaim)
class KeyringClaimAdmin(admin.ModelAdmin):
    list_display = ("name", "address", "check_first", "role", "status", "submitted_at", "posted_at")
    list_filter = (ToPostFilter, "same_postcode")
    search_fields = ("name", "postcode")
    list_select_related = ("referral",)
    readonly_fields = ("referral", "role", "token", "created_at", "name", "line1", "line2", "town", "postcode",
                       "address_key", "same_postcode", "submitted_at", "posted_at")
    actions = ["mark_posted"]

    def has_add_permission(self, request):
        return False

    @admin.display(description="Address")
    def address(self, obj):
        """Every line, ready to copy onto an envelope."""
        return ", ".join(part for part in (obj.line1, obj.line2, obj.town, obj.postcode) if part)

    @admin.display(description="Check first", boolean=True, ordering="same_postcode")
    def check_first(self, obj):
        return obj.same_postcode

    @admin.display(description="Referral", ordering="referral__status")
    def status(self, obj):
        return obj.referral.get_status_display()

    # Deleting puts a keyring still promised back in stock, so Keyrings left matches the drawer.
    def delete_model(self, request, obj):
        from . import referrals

        referrals.delete_claims(KeyringClaim.objects.filter(pk=obj.pk))

    def delete_queryset(self, request, queryset):
        from . import referrals

        referrals.delete_claims(queryset)

    @admin.action(description="Mark as posted")
    def mark_posted(self, request, queryset):
        from . import referrals

        done = referrals.mark_posted(queryset)
        self.message_user(request, f"Marked {done} as posted. Their addresses are deleted 60 days from now. "
                                   f"Addresses not sent yet, already posted or of a cancelled referral were left alone.")


@admin.register(IndexProduct)
class IndexProductAdmin(admin.ModelAdmin):
    """The UK Sealed Fair-Price Index's basket (catalogue/price_index.py): chosen once by the written rule, then kept
    fixed. Add a product, or set a day it leaves; past reports keep what they held."""

    list_display = ("product", "game", "kind", "joined", "left", "by_rule")
    list_filter = ("product__game", "by_rule")
    list_editable = ("left",)
    search_fields = ("product__name",)
    autocomplete_fields = ("product",)
    fields = ("product", "joined", "left", "why", "by_rule")
    readonly_fields = ("by_rule",)

    def has_delete_permission(self, request, obj=None):
        """Never deleted: every change to the basket is listed on the index's page with its day, so a product is taken
        out by setting the day it left."""
        return False

    @admin.display(description="game", ordering="product__game__sort_order")
    def game(self, obj):
        return obj.product.game.display_short

    @admin.display(description="kind")
    def kind(self, obj):
        return obj.product.type_name

    def get_queryset(self, request):
        return super().get_queryset(request).select_related("product__game")


@admin.register(FairPriceReport)
class FairPriceReportAdmin(admin.ModelAdmin):
    """Each published month of the Fair-Price Index, as it was published. Never edited: a quoted figure stays."""

    list_display = ("month_name", "index", "fair", "products", "published_at", "page")
    fields = ("month", "published_at", "page")
    readonly_fields = ("month", "published_at", "page")

    @admin.display(description="month", ordering="month")
    def month_name(self, obj):
        return f"{obj.month:%B %Y}"

    @admin.display(description="against RRP (%)")
    def index(self, obj):
        return obj.facts.get("headline", {}).get("index")

    @admin.display(description="in stock at or below RRP (% of days)")
    def fair(self, obj):
        return obj.facts.get("headline", {}).get("fair")

    @admin.display(description="products")
    def products(self, obj):
        return obj.facts.get("headline", {}).get("products")

    @admin.display(description="page")
    def page(self, obj):
        from django.utils.html import format_html

        return format_html('<a href="{}">Open the report</a>', obj.get_absolute_url())

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(ShopNote)
class ShopNoteAdmin(admin.ModelAdmin):
    """Every time a shop was set aside, brought back or deleted on Crawl health, with why, when and who: kept after a
    shop is deleted. Read only: the history stays as it happened."""

    list_display = ("at", "shop_name", "reason", "why_deleted", "note", "by")
    list_filter = ("reason", "why_deleted")
    search_fields = ("shop_name", "shop_slug", "note")
    date_hierarchy = "at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
