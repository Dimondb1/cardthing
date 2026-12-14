from django.apps import AppConfig
from django.db.models.signals import post_migrate


def _sync(sender, using="default", **kwargs):
    from .service import sync_defaults

    sync_defaults(using=using)


class ContentConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "content"
    verbose_name = "Site wording"

    def ready(self):
        from django.db.models.signals import post_delete, post_save

        from . import category_text
        from .models import CategoryQuestion, CategoryText

        post_migrate.connect(_sync, sender=self, dispatch_uid="content.sync_defaults")
        # An edit to the owner's words for a game's or a kind's page shows at once (content/category_text.py).
        for model in (CategoryText, CategoryQuestion):
            post_save.connect(category_text.forget, sender=model, dispatch_uid=f"content.forget.save.{model.__name__}")
            post_delete.connect(category_text.forget, sender=model,
                                dispatch_uid=f"content.forget.delete.{model.__name__}")
