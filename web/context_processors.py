import re

from django.conf import settings

from catalogue import price_index, referrals
from guides import state as guides

from . import feed, look, navigation, refresh, seasons
from .listed_on import LISTED_ON

# Addresses that are private links: a message thread, the links in stock alert and refer a friend emails (and the
# Your alerts page they and the watchlist page link to), and the owner's dashboard. analytics.js holds the same pattern.
PRIVATE_LINK = re.compile(r"^/(?:contact/c|alerts/(?:confirm|stop|manage)|refer/(?:confirm|claim|address|stop)|r|dashboard)/")
# Pages the refer a friend card and the Trustpilot review card never interrupt: the offer's own pages, the swipe page,
# forms someone is filling in, the Leaving RipRaptor page and admin. Error pages leave them off in their templates.
# Product pages too: on a phone the card would sit over the buy box, and the buy box comes first.
# A product's page is /games/<game>/<kind>/<product>/ (catalogue/product_urls.py), and was /products/<product>/.
NO_REFER_CARD = re.compile(r"^/(?:go|refer|r|products|games/[^/]+/[^/]+/[^/]+|swipe|admin|alerts|drops/remind|contact|"
                           r"list-your-shop|dashboard)/")

# Where the Trustpilot review card sends a visitor: Trustpilot's own Write a review page for the site.
TRUSTPILOT_REVIEW = "https://uk.trustpilot.com/evaluate/ripraptor.com"

GUIDE_PAGES = ("guides", "guide", "guide_compare", "guide_checklist", "fair_price")


def site(request):
    advertised = referrals.advertised()
    private = bool(PRIVATE_LINK.match(request.path))
    nav_games = navigation.games()
    return {
        "site_name": settings.RIPRAPTOR_SITE_NAME,
        # On every script tag: only scripts carrying it run (ripraptor/csp.py).
        "csp_nonce": getattr(request, "csp_nonce", ""),
        "adsense_client": getattr(settings, "RIPRAPTOR_ADSENSE_CLIENT", ""),
        "awin_publisher_id": getattr(settings, "RIPRAPTOR_AWIN_PUBLISHER_ID", ""),
        # Amazon links carry our tag: Amazon's required statement goes on every page and beside its buttons.
        "amazon_associate": bool(settings.RIPRAPTOR_AMAZON_PARTNER_TAG),
        "ga_id": getattr(settings, "RIPRAPTOR_GA_ID", ""),
        "google_verification": settings.RIPRAPTOR_GOOGLE_VERIFICATION,
        # The directories that list the site, each with the badge or link back it asks for (web/listed_on.py).
        "listed_on": LISTED_ON,
        "bing_verification": settings.RIPRAPTOR_BING_VERIFICATION,
        # The Play app's package: a page opened by the app registers the service worker (install.js).
        "android_package": settings.RIPRAPTOR_ANDROID_PACKAGE,
        # No third-party script runs on these, even on a 404 for a mistyped one, and they pass on no address.
        "private_link": private,
        "trending_days": settings.RIPRAPTOR_TRENDING_DAYS,
        # The Refer a friend link, read from the cache alone so no page gains a query.
        "refer_advertised": advertised,
        # The card that now and then invites a visitor to refer a friend (web/static/js/refer-card.js decides when).
        "refer_card": advertised and not private and not NO_REFER_CARD.match(request.path),
        # The card that invites a visitor who went to a shop on an earlier day to review the site on Trustpilot, once
        # (web/static/js/review-card.js decides when), while the owner's switch is on (web/look.py, from the cache).
        "review_card": not private and look.review_card_on() and not NO_REFER_CARD.match(request.path),
        "trustpilot_review": TRUSTPILOT_REVIEW,
        # The Guides link, once a guide is published: read from the cache alone, like the refer link.
        "guides_live": guides.current()["live"],
        # The reports link, once the first Fair-Price Index month is published (catalogue/price_index.py live): from
        # the cache, one query an hour at most.
        "reports_live": price_index.live(),
        "guide_pages": GUIDE_PAGES,
        # Today's seasonal theme (web/seasons.py), from the cache alone; staff can preview one with ?theme=.
        "season": seasons.for_request(request),
        # The Christmas gifts tiles, to Christmas Day (seasons.gifts_showing): the theme itself stays for Boxing Day.
        "gift_season": seasons.gifts_showing(request),
        # Find with Rip in the header (web/find.py) while the new home page or the compact layout is on (web/look.py,
        # from the cache alone).
        "find_link": look.mode(request) in (look.FEED, look.COMPACT),
        # The Ask Rip popup's Today's top deal (web/feed.py today): called only where the popup is drawn, one cache read.
        "ask_today": feed.today,
        # The refresh dots under the logo (web/refresh.py): the lists' next rebuild, from the clock alone; a product
        # page puts its own shops' next read in their place.
        "refresh": refresh.for_lists(),
        # The header's Games menu on a desktop screen (web/navigation.py), from the cache alone.
        "nav_games": nav_games,
        # The search box and games at the foot of a phone, on a page with no dock of its own (web/navigation.py).
        "site_dock": navigation.site_dock(request, nav_games),
        # The footer's links to the main kinds' pages (web/navigation.py footer_kinds), from the same cache.
        "footer_kinds": navigation.footer_kinds(nav_games),
    }
