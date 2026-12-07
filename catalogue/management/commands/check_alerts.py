"""
Run the server alerts (catalogue/server_alerts.py): every check, each one's state kept for Admin, Server alerts, and
an email to the owner where an alert says to. Cron runs it every five minutes (deploy/crontab), apart from the website
and the background reader, so it still runs when either has stopped.
"""

from django.core.management.base import BaseCommand

from catalogue import server_alerts


class Command(BaseCommand):
    help = "Check the server, the website and the shop reading, and email the owner about anything wrong."

    def handle(self, *args, **options):
        for alert, row, reading in server_alerts.run():
            self.stdout.write(f"{alert.name}: {row.get_state_display()}. {reading.words}")
