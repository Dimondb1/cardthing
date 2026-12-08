"""
Read the barcodes Shopify shops give on each product's own data (catalogue/shop_barcodes.py).

    python manage.py read_barcodes             # read and save, as cron does every hour
    python manage.py read_barcodes --dry-run   # read and say what was found, saving nothing

Shopify's product list carries no barcode; each product's own data does. A few minutes an hour, one request a second
to a shop at most, products with no barcode first. The hourly tidy then gives each product the barcode its shops agree
on.
"""

from django.core.management.base import BaseCommand

from catalogue import shop_barcodes


class Command(BaseCommand):
    help = "Read the barcodes Shopify shops give on each product's own data."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Say what was found and save nothing.")

    def handle(self, *args, dry_run=False, **options):
        run = shop_barcodes.read(dry_run=dry_run)
        self.stdout.write(run.words() if run.asked else "No product page is waiting to be read for its barcode.")
