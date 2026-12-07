"""
Give each product with no barcode the one its shops sell it under (catalogue/barcodes.py).

    python manage.py learn_barcodes --dry-run
    python manage.py learn_barcodes

Run every hour by tidy_all, before merge_duplicates, so two pages of one product that now share a barcode are paired
the same hour. A product takes a barcode only when every shop that gives one gives the same, it is well formed, and no
other product shown has it or is sold under it.
"""

from django.core.management.base import BaseCommand

from catalogue import barcodes


class Command(BaseCommand):
    help = "Give each product with no barcode the one its shops agree on."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, dry_run=False, **options):
        learned = barcodes.learn(dry_run=dry_run)
        for product, barcode in learned[:50]:
            self.stdout.write(f"{'would learn' if dry_run else 'learned'}: {barcode} for {product.name}")
        if len(learned) > 50:
            self.stdout.write(f"    and {len(learned) - 50} more")
        self.stdout.write(f"{len(learned)} products {'would be' if dry_run else 'were'} given their shops' barcode.")
