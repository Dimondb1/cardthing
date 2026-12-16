"""Load the owner's release schedule from a file (catalogue/schedule.py), as Admin, Release schedule does.

    python manage.py load_release_schedule /path/to/schedule.csv

The file is a spreadsheet saved as CSV with the columns the page names (schedule.COLUMNS). A line already on the
calendar is updated, a new one added, and none is taken away. The owner, 16 Dec 2026: "add these drops to our
calendar ... It needs to be able to do this dynamically as we add to the schedule". The schedule itself is not kept
in the code: it is the owner's research, and the code is public.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from catalogue import schedule


class Command(BaseCommand):
    help = "Add or update the lines of a release schedule file on the calendar, and tell the release radar."

    def add_arguments(self, parser):
        parser.add_argument("path", help="The schedule, a spreadsheet saved as CSV.")

    def handle(self, *args, path, **options):
        file = Path(path)
        if not file.is_file():
            raise CommandError(f"No file at {path}.")
        if file.stat().st_size > schedule.MAX_BYTES:
            raise CommandError("That file is too big to be a schedule.")
        try:
            counts, problems = schedule.load_text(file.read_bytes().decode("utf-8-sig"))
        except UnicodeDecodeError:
            raise CommandError("That file is not text. Save the sheet as CSV (UTF-8).") from None
        except schedule.NotASchedule as error:
            raise CommandError(str(error)) from None
        for what, number in sorted(counts.items()):
            self.stdout.write(f"{what}: {number}")
        for problem in problems:
            self.stdout.write(self.style.WARNING(problem))
