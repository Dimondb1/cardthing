"""
How long a process waits for SQLite's write lock before it gives up with "database is locked" (the busy timeout).

The website, the reader and the cron jobs share one database file, and one writer at a time holds it. A visitor's page
waits 20 seconds at most, well inside gunicorn's 60 second request limit. An update's own steps may wait far longer:
on 21 Dec 2026 the owner's update stopped at its hand-added products step ("django.db.utils.OperationalError: database
is locked") while a scheduled job held the lock beyond 20 seconds. deploy/install.sh sets RIPRAPTOR_DB_WAIT for every
step it runs, so a step waits its turn instead of ending the update.
"""

DEFAULT_WAIT = 20      # seconds: the website, the reader and the cron jobs
LONGEST_WAIT = 600     # seconds: never longer, whatever the environment says


def db_wait(environ):
    """Seconds a writer waits for the database: RIPRAPTOR_DB_WAIT, else DEFAULT_WAIT, from 1 to LONGEST_WAIT."""
    try:
        seconds = int((environ.get("RIPRAPTOR_DB_WAIT") or "").strip() or DEFAULT_WAIT)
    except ValueError:
        return DEFAULT_WAIT
    return min(max(seconds, 1), LONGEST_WAIT)
