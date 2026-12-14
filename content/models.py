from django.db import models
from django.urls import reverse

from .registry import SECTIONS, Kind


class SiteContent(models.Model):
    """A piece of public site wording, looked up by a stable key.

    Rows are created from ``content/registry.py``. Templates read them through
    the ``{% copy %}`` tag, which falls back to the registry default if a row
    is missing or switched off.
    """

    key = models.CharField(max_length=100, unique=True)
    label = models.CharField(max_length=120)
    section = models.CharField(max_length=20, choices=SECTIONS, db_index=True)
    kind = models.CharField("type", max_length=20, choices=Kind.choices)
    content = models.TextField("wording", blank=True)
    default_content = models.TextField("default wording", blank=True)
    description = models.TextField("where it appears", blank=True)
    placeholders = models.CharField(max_length=200, blank=True)
    is_legal = models.BooleanField(
        "legal or disclosure text",
        default=False,
        help_text="Commission and independence statements. Check changes carefully.",
    )
    active = models.BooleanField(
        "use this wording",
        default=True,
        help_text="Untick to show the default wording instead. Your edit is kept.",
    )
    position = models.PositiveIntegerField(
        default=0, editable=False, help_text="Order on the page, from content/registry.py."
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["position", "key"]
        verbose_name = "site text"
        verbose_name_plural = "site text"

    def __str__(self):
        return self.key

    @property
    def allowed_placeholders(self):
        return tuple(name for name in self.placeholders.split(",") if name)

    @property
    def is_edited(self):
        return self.content != self.default_content

    def page_url(self):
        """A page where this text can be seen, used by "View on site"."""
        if self.section == "home" or self.section in {"site", "footer", "meta"}:
            return reverse("web:home")
        if self.section == "browse":
            if self.key.startswith("browse.games"):
                return reverse("web:games")
            return reverse("web:search")
        if self.section == "about":
            return reverse("web:about")
        if self.section == "guides":
            return reverse("web:fair_price") if self.key.startswith("guides.checker") else reverse("web:guides")
        if self.section == "listshop":
            return reverse("web:list_shop")
        if self.section == "product":
            from catalogue.models import Product

            product = Product.objects.filter(is_active=True).order_by("-created_at").first()
            return product.get_absolute_url() if product else None
        return None


class LegalText(SiteContent):
    """Proxy so legal and disclosure wording gets its own admin page."""

    class Meta:
        proxy = True
        verbose_name = "legal and disclosure text"
        verbose_name_plural = "legal and disclosure text"


def kind_choices():
    from catalogue.models import Product

    return Product.Type.choices


class CategoryText(models.Model):
    """The owner's own words for a game's page, or its page of one kind of product (content/category_text.py), shown
    under the products: paragraphs in the page's About, questions with its questions and answers. The owner's growth
    brief, 14 Dec 2026: category content goes below the product grid, never above it."""

    game = models.ForeignKey("catalogue.Game", on_delete=models.CASCADE, related_name="category_texts")
    product_type = models.CharField(
        "kind of product", max_length=30, blank=True, choices=kind_choices,
        help_text="Empty for the game's own page; a kind for the game's page of that kind, such as its booster boxes.",
    )
    text = models.TextField(
        "words", blank=True,
        help_text="Shown under the products, after the page's About. A blank line starts a new paragraph. Plain text: "
                  "no em dashes, exclamation marks, HTML or stock phrases; it is checked when you save.",
    )
    show = models.BooleanField("show on the site", default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["game__sort_order", "game__name", "product_type"]
        constraints = [models.UniqueConstraint(fields=["game", "product_type"], name="one_category_text_a_page")]
        verbose_name = "category text"
        verbose_name_plural = "category text"

    def __str__(self):
        kind = self.get_product_type_display() if self.product_type else ""
        return f"{self.game}: {kind}" if kind else f"{self.game}"

    def get_absolute_url(self):
        from web import type_pages

        if self.product_type:
            return type_pages.url_for(self.game, self.product_type) or self.game.get_absolute_url()
        return self.game.get_absolute_url()


class CategoryQuestion(models.Model):
    """One question and answer of a CategoryText, added to the page's questions and its FAQ data."""

    page = models.ForeignKey(CategoryText, on_delete=models.CASCADE, related_name="questions")
    question = models.CharField(max_length=200)
    answer = models.TextField()
    position = models.PositiveSmallIntegerField(default=0, help_text="Lower comes first.")

    class Meta:
        ordering = ["position", "pk"]

    def __str__(self):
        return self.question
