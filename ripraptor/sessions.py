"""
The admin sign-in, renewed on every page it opens (settings SESSION_SAVE_EVERY_REQUEST), without that write ever
costing the page.

Django answers a save it cannot make with SessionInterrupted: a bare "Bad Request (400)" with nothing on it, in place
of a page that is already made. A database too busy to be written to counts as one. A tester signed in to Admin met it
on /search/voice/ on 23 Dec 2026 and on /weekly/ on 24 Dec, both fine on a reload. Where the page changed nothing in
the session, the renewal is only put off to the next page, so the page is served.
"""

import logging

from django.contrib.sessions import middleware
from django.contrib.sessions.exceptions import SessionInterrupted

logger = logging.getLogger("catalogue.sessions")


class SessionMiddleware(middleware.SessionMiddleware):
    def process_response(self, request, response):
        changed = getattr(getattr(request, "session", None), "modified", False)
        try:
            return super().process_response(request, response)
        except SessionInterrupted:
            if changed:
                raise
            logger.warning("A sign-in was not renewed on %s: the database could not be written", request.path)
            return response
