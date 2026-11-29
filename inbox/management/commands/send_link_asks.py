"""
Send the link request to every shop not yet asked, as many as today's limit allows (inbox/link_asks.py).

    python manage.py send_link_asks             # what the button on Ask every shop for a link does
    python manage.py send_link_asks --dry-run   # list who it would go to, send nothing
"""

from django.core.management.base import BaseCommand

from inbox import link_asks, outreach, sending


class Command(BaseCommand):
    help = "Ask every shop not yet asked for a link to RipRaptor, within today's limit."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="List who it would go to, and send nothing.")

    def handle(self, *args, dry_run=False, **options):
        if dry_run:
            queue = list(outreach.link_queue())
            room = sending.room_today()
            for contact in queue[:room]:
                self.stdout.write(f"would send: {contact.retailer.name} <{contact.email}>")
            self.stdout.write(f"{min(room, len(queue))} would go today, {max(len(queue) - room, 0)} after. "
                              f"{sending.why_not() or 'Sending is set up.'}")
            return
        result = link_asks.run(report=self.stdout.write)
        self.stdout.write("Another run is going." if result is None else result.summary())
