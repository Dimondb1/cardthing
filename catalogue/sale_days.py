"""
The days of the year's big sales, worked out, never typed in.

Black Friday is the day after the fourth Thursday of November and Cyber Monday the Monday after it. Boxing Day is
26 December, and its sales run to New Year's Day (the owner, 19 Dec 2026, chose "26 Dec to 1 Jan"): a sale that
begins in one year and ends on the first day of the next, named for the year it begins in.

Two things follow them. The site's sale pages and banner (web/black_friday.py, which serves both), and the readers,
which on those days note which products a shop has put in its own sale (importers.sale_handles, says_sale: its sale
collection, a product's tag or its name), so the pages can list each with what our price record says of it. The
owner, 27 Nov 2026: "Can also the crawlers look for any black Friday deals in their searches". Shops' Boxing Day
sales are looked for from Christmas Eve, as some start early.
"""

from datetime import date, timedelta

from django.utils import timezone

SEASON_FROM = 14                # the banner shows, and shops' sales are looked for, this many days before Black Friday
BLACK_FRIDAY = "black_friday"   # the sale a listing is in (Listing.Sale)
BOXING_DAY = "boxing_day"
BOXING_FROM = 2                 # shops' Boxing Day sales are looked for this many days before it: from Christmas Eve
BOXING_EARLY = 1                # the site's own Boxing Day sale is on from this many days before it: Christmas Day (the
                                # owner, 25 Dec 2026: "can it show today now that Christmas is day is underway")
BOXING_SOON = 7                 # and the site's Boxing Day pages list today's drops this many days before it


def black_friday(year):
    """Black Friday of ``year``: the day after the fourth Thursday of November."""
    first = date(year, 11, 1)
    thursday = first + timedelta(days=(3 - first.weekday()) % 7)
    return thursday + timedelta(weeks=3, days=1)


def cyber_monday(year):
    return black_friday(year) + timedelta(days=3)


def boxing_day(year):
    return date(year, 12, 26)


def boxing_last(year):
    """The last day of the sales that begin on ``year``'s Boxing Day: New Year's Day."""
    return date(year + 1, 1, 1)


def boxing_year(today):
    """The year of the Boxing Day sales ``today`` belongs to: on New Year's Day, the year before."""
    return today.year - 1 if today <= date(today.year, 1, 1) else today.year


def current(today=None):
    """The sale shops' own sales are looked for today: BLACK_FRIDAY from SEASON_FROM days before Black Friday to the
    end of Cyber Monday (the days the site's own banner shows), BOXING_DAY from BOXING_FROM days before Boxing Day to
    New Year's Day, else ""."""
    today = today or timezone.localdate()
    if black_friday(today.year) - timedelta(days=SEASON_FROM) <= today <= cyber_monday(today.year):
        return BLACK_FRIDAY
    year = boxing_year(today)
    if boxing_day(year) - timedelta(days=BOXING_FROM) <= today <= boxing_last(year):
        return BOXING_DAY
    return ""


def on(today=None):
    """Whether shops' own sales are looked for today (current)."""
    return bool(current(today))
