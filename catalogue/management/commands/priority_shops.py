"""Put shops on the priority list (catalogue/crawl.py set_priority), once each.

    python manage.py priority_shops zatu

Each word names the shops whose name starts with it. A shop whose history already says it was put on the list or
taken off it is left exactly as it is, so an update that runs this again never puts back a shop the owner took off.
The owner, 16 Dec 2026: "Add zatu games to a priority list to be read hourly as they are way behind and an
affiliate". Run by every update for the shops named in deploy/install.sh; Crawl health's Make priority does the rest.
"""

from django.core.management.base import BaseCommand

from catalogue import crawl
from catalogue.models import Retailer, ShopNote

DECIDED = (ShopNote.Reason.PRIORITY, ShopNote.Reason.PRIORITY_OFF)


class Command(BaseCommand):
    help = "Put the shops whose names start with the words given on the priority list, unless that was decided before."

    def add_arguments(self, parser):
        parser.add_argument("names", nargs="+", help="The start of a shop's name, as zatu for Zatu Games.")

    def handle(self, *args, names, **options):
        scheduled = (Retailer.objects.filter(is_active=True)
                     .exclude(source_type__in=[Retailer.Source.MANUAL, Retailer.Source.EBAY, Retailer.Source.AMAZON]))
        for word in names:
            shops = list(scheduled.filter(name__istartswith=word.strip())) if word.strip() else []
            if not shops:
                self.stdout.write(f"No shop's name starts with {word}.")
            for shop in shops:
                if ShopNote.objects.filter(retailer=shop, reason__in=DECIDED).exists():
                    self.stdout.write(f"{shop.name}: left as it is, {'on' if crawl.on_priority(shop) else 'off'} the "
                                      "priority list.")
                elif crawl.set_priority(shop, True, "update"):
                    self.stdout.write(f"{shop.name} is on the priority list.")
                else:
                    # High priority already, set in Admin before the list had a history: noted, so it is decided.
                    ShopNote.record(shop, ShopNote.Reason.PRIORITY, "", "update")
                    self.stdout.write(f"{shop.name} was on the priority list already.")
