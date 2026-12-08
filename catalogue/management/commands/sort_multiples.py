"""
Move a shop's price that is a display or case of several, sold under the single item's title, to that product
(catalogue/multiples.py).

    python manage.py sort_multiples --dry-run
    python manage.py sort_multiples

Run every hour by tidy_all, after tidy_listings. Each move is listed under Sorted for you on Things to check, with
Undo.
"""

from django.core.management.base import BaseCommand

from catalogue import multiples


class Command(BaseCommand):
    help = "Move prices that are a display or case of several to that product."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, dry_run=False, **options):
        done = multiples.sort(dry_run=dry_run)
        for listing, found, target, made in done:
            where = target.name if target is not None else "a new product" if made else "no product: left for you"
            self.stdout.write(f"{'would move' if dry_run else 'moved'}: {listing.retailer.name}'s £{listing.price} for "
                              f"{listing.product.name if dry_run else found.named.words} -> {where} ({found.why})")
        self.stdout.write(f"{len(done)} prices {'would be' if dry_run else 'were'} moved to a display or case of several.")
