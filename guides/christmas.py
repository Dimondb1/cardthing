"""
Christmas posting dates on the parents' guide, for this Christmas only.

The owner's plan, 10 Dec 2026: add "When do I need to order by for Christmas?" to /guides/parents/, which the Google
Business Profile post links to, and take it off after 23 December or keep it clearly dated, so it never goes stale.
Royal Mail's first last posting date was Friday 18 December. A guide's sections are written in Admin, so this one is
the site's own: its words are in the registry (guides.christmas.*), edited in Admin like any wording, and it shows
on every published guide for parents from now until UNTIL, first, as a section of the guide's own look. While it
shows, the guide's checked line gives the day these dates were checked (CHECKED), when that is the later.

The dates are Royal Mail's recommended last posting dates for UK addresses, as the owner's plan gives them from
Royal Mail's page: 2nd Class Friday 18, Tracked 48 Saturday 19, 1st Class and Tracked 24 Monday 21, Special Delivery
Guaranteed Wednesday 23 December. Royal Mail's and the Post Office's pages refused this project's reader on 10 Dec
2026; several published guides to this Christmas's dates gave the same four. Next year's go in the registry with new
UNTIL and CHECKED dates.
"""

from datetime import date
from types import SimpleNamespace

from . import text
from .models import Guide

UNTIL = date(2026, 12, 23)     # the last day it shows: Special Delivery's last posting date
CHECKED = date(2026, 12, 10)   # when the dates were checked
ANCHOR = "christmas-posting-dates"


def shows(guide, today):
    return guide.audience == Guide.Audience.PARENTS and today <= UNTIL


def section(guide, today, words):
    """The section as the guide page shows its own (guides.views.shown_sections), or None. ``words(key)`` gives a
    registry entry's words for this request."""
    if not shows(guide, today):
        return None
    short, body = words("guides.christmas.short"), words("guides.christmas.body")
    sources, _problems = text.sources_in(words("guides.christmas.sources"))
    return SimpleNamespace(
        pk=None, anchor=ANCHOR, question=words("guides.christmas.question"), short_answer=short, body=body,
        short_html=text.body_html(short), body_html=text.body_html(body), green_flags="", red_flags="", green=[],
        red=[], cards=[], box=None, show_checker=False, ratings=None, worked=False, figure=None, figure_place="",
        source_list=sources, states_facts=True, sources=words("guides.christmas.sources"))


def checked(guide, today):
    """The day the guide's checked line gives: its last check, or CHECKED while the dates show, whichever is later."""
    if not shows(guide, today):
        return guide.last_reviewed
    return max(guide.last_reviewed, CHECKED) if guide.last_reviewed else CHECKED
