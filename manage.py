#!/usr/bin/env python
"""Django's command-line utility for administrative tasks."""

import os
import sys


def lower_priority(environ=None, nice=None):
    """Give way to the website: a command started with RIPRAPTOR_NICE set (the server's scheduled jobs set 10,
    deploy/crontab) runs at that much lower priority, so a visitor's page is served first when both want a
    processor. The owner, 26 Nov 2026: "website responsiveness must take priority over background scraping
    activity". Anything but a whole number from 1 to 19 changes nothing, and nothing ever stops the command."""
    value = (os.environ if environ is None else environ).get("RIPRAPTOR_NICE", "")
    if not value.isdigit() or not 1 <= int(value) <= 19:
        return 0
    try:
        (nice or os.nice)(int(value))
    except (AttributeError, OSError):   # no os.nice on Windows; refused by the system
        return 0
    return int(value)


def skip_checks(environ=None):
    """A scheduled job (RIPRAPTOR_NICE set, deploy/crontab) starts without Django's checks of the whole project, which
    load every page's code to look for mistakes. About 90 jobs start an hour, most with nothing to do, and the checks
    were a third of what each start cost (30 Dec 2026). The code changes only with an update, whose own steps run the
    checks (deploy/install.sh), as the tests do. Returns whether they are skipped."""
    if not (os.environ if environ is None else environ).get("RIPRAPTOR_NICE", ""):
        return False
    from django.core.management.base import BaseCommand

    BaseCommand.requires_system_checks = []
    return True


def main():
    """Run administrative tasks."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ripraptor.settings")
    lower_priority()
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    skip_checks()
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
