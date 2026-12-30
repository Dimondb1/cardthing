"""
Keep the cached lists the busiest pages read built, so a visitor rarely builds them.

The home page's deals, the Deals page's savings and drops, Out now and the sets coming soon are cached
(web.views, web.listcache) because each reads every priced product. An import, a tidy or the background
reader marks them stale whenever prices change (catalogue.signals.clear_list_caches); visitors keep being
served the stale copy, and these jobs build them again and replace them in place:

- the background reader (catalogue.worker) looks every half minute and builds whatever is due, and at its next
  turn after the owner's own edit, in a thread of its own so its shop reads never wait for a build;
- tidy_all, import_prices and watch_stock build what is due when they finish;
- cron runs ``manage.py warm_pages --due`` every five minutes, the floor for when the reader is not running;
- ``manage.py warm_pages`` builds them all by hand, and the installer runs it after emptying the cache.

A list is due when it is missing, was cleared by the owner's edit, was cleared by background work and is
RIPRAPTOR_LIST_REBUILD_SECONDS old (web.listcache.is_due), or is nearly RIPRAPTOR_HOME_CACHE_SECONDS old.
Nothing here changes what a list holds: a list is built by the same function a visitor's request would call,
so prices age out of it under the same stale rules.
"""

import logging
import time

from django.core.cache import cache

from web import listcache

logger = logging.getLogger("catalogue")


def cached_keys(games):
    """The cache keys warm_pages fills, for ``games`` (the active games)."""
    from catalogue.signals import (
        BEST_CACHE_KEY, COMING_SOON_CACHE_KEY, DEALS_CACHE_KEY, HOME_CACHE_KEY, HOME_DROPS_CACHE_KEY, NEW_CACHE_KEY,
        PICKS_CACHE_KEY,
    )

    from web.feed import RAILS_KEY
    from web.views import PER_CARD_KEY

    return [BEST_CACHE_KEY, PICKS_CACHE_KEY, HOME_CACHE_KEY, DEALS_CACHE_KEY, NEW_CACHE_KEY, COMING_SOON_CACHE_KEY, HOME_DROPS_CACHE_KEY, PER_CARD_KEY,
            RAILS_KEY, *(f"{COMING_SOON_CACHE_KEY}:{game.slug}" for game in games)]


def active_games():
    from catalogue.models import Game

    return list(Game.objects.filter(is_active=True))


def missing(games=None):
    """The keys of cached_keys not in the cache now, and the game pages not kept (web.pagecache). Reads no
    list: has_key checks the entry alone."""
    from web import pagecache

    games = active_games() if games is None else games
    return ([key for key in cached_keys(games) if not cache.has_key(key)]
            + [f"page:{path}" for path in pagecache.warm_paths(games) if not pagecache.has(path)])


def due(games=None, patient=False):
    """The keys of cached_keys the jobs should build again now (web.listcache.is_due), and the warmed pages that are
    due (web.pagecache.due): none kept, or a copy near enough its end that it is replaced before it runs out, so no
    visitor is ever the one a warmed page is built for. ``patient`` as for listcache.entry_due."""
    from web import pagecache

    games = active_games() if games is None else games
    now, marks = time.time(), listcache.cleared()
    return ([key for key in cached_keys(games) if listcache.is_due(key, now=now, marks=marks, patient=patient)]
            + [f"page:{path}" for path in pagecache.warm_paths(games) if pagecache.due(path)])


def warm_pages(fresh=False, only=None, patient=False, progress=None):
    """Build the cached lists the main pages read, in place, and return {list name: seconds taken}.

    Without ``fresh`` only the lists that are due are built (a list already fresh costs a cache read); with
    it every list is built again. ``only`` narrows that to the keys given (warming.missing(), say). The coming
    soon sets go first: the home page's Coming soon rows are made from them. A list another process is
    building just then is left to it. ``patient`` (the reader while the processors are busy) builds only what
    cannot wait (listcache.entry_due). ``progress``, when given, is called after each list and page built: a
    reader that builds them on the loop that tells systemd it is alive (run_once) must not look hung by a long
    build. The reader running for good builds them in a thread of their own and passes none.
    """
    from catalogue.signals import (
        BEST_CACHE_KEY, COMING_SOON_CACHE_KEY, DEALS_CACHE_KEY, HOME_CACHE_KEY, HOME_DROPS_CACHE_KEY, NEW_CACHE_KEY,
        PICKS_CACHE_KEY,
    )
    from web import feed, rips_picks, views

    games = active_games()
    wanted = set(cached_keys(games) if fresh else due(games, patient=patient))
    if only is not None:
        wanted &= set(only)
    candidates = views.shared_candidates()   # the home and Deals lists pick from the same offers, read once
    steps = [("coming soon", COMING_SOON_CACHE_KEY, lambda: views.coming_soon_sets(limit=None, fresh=True))]
    steps += [(f"coming soon: {game.slug}", f"{COMING_SOON_CACHE_KEY}:{game.slug}",
               lambda game=game: views.coming_soon_sets(game, limit=None, fresh=True)) for game in games]
    steps += [
        ("home coming soon", HOME_DROPS_CACHE_KEY, lambda: views.home_coming_soon(fresh=True)),
        ("rip's picks", PICKS_CACHE_KEY, lambda: rips_picks.current(fresh=True, candidates=candidates)),
        ("home best prices", BEST_CACHE_KEY, lambda: views.home_best(fresh=True, candidates=candidates)),
        ("home deals", HOME_CACHE_KEY, lambda: views.home_lists(fresh=True, candidates=candidates)),
        ("out now", NEW_CACHE_KEY, lambda: views.home_drops_new(fresh=True)),
        ("deals", DEALS_CACHE_KEY, lambda: views.deals_lists(fresh=True, candidates=candidates)),
        ("home per card", views.PER_CARD_KEY, lambda: views.home_per_card(fresh=True)),
        # The feed's rails (web.feed), every game's at once, from the same offers as the home and Deals lists.
        ("feed rails", feed.RAILS_KEY, lambda: feed.rails(fresh=True, candidates=candidates)),
    ]
    took = {}
    for name, key, build in steps:
        if key not in wanted:
            continue
        started = time.monotonic()
        build()
        took[name] = time.monotonic() - started
        if progress is not None:
            progress()
    # The count of shops under the home page's headline, so no visitor counts them either (one query when due).
    from catalogue.pricing import shops_compared

    shops_compared()
    # The product the home page's Browse by product tiles picture each type with (one query when due).
    views.type_covers()
    # And the feed's tiles, each type's cheapest product in stock (three queries when due).
    feed.tile_picks()
    # The games in the header's Games menu on a desktop screen (web/navigation.py), one query.
    from web import navigation

    navigation.remember(feed.games_with_products())
    # The compact layout's numbers and set lists, while it is on (web/compact.py).
    from web import compact

    started = time.monotonic()
    if compact.warm(games, patient=patient, progress=progress):
        took["compact"] = time.monotonic() - started
    # Each game's own page, built whole and kept (web.pagecache), so the tap from the home page never waits; and the
    # Black Friday hub while its season shows.
    from web import pagecache

    # The comparing guide's live examples (guides/compare.py), once their kept copy has gone, while the Guides pages
    # are open: no reader waits for them either.
    from django.core.cache import cache

    from guides import compare, state

    if pagecache.on() and state.current()["live"] and cache.get(compare.KEY) is None:
        started = time.monotonic()
        compare.examples(fresh=True)
        took["guide examples"] = time.monotonic() - started
    events = pagecache.event_paths()
    paths = (pagecache.game_paths(games) + pagecache.site_paths() + pagecache.type_paths() + events
             + pagecache.gift_paths())
    wanted_paths = [path for path in paths if (only is None or f"page:{path}" in only) and (fresh or pagecache.due(path))]
    # A game's page of one kind is built again only when what it shows has changed (web/page_changes.py).
    from web import page_changes

    marks = page_changes.marks() if page_changes.on() and set(wanted_paths) & set(pagecache.type_paths()) else {}
    if not fresh:
        wanted_paths = [path for path in wanted_paths
                        if not pagecache.keep_on(path, marks.get(path, ""), page_changes.longest())]
    page_changes.forget_figures(set(wanted_paths) & set(marks))
    shared = {}
    for path in wanted_paths:
        started = time.monotonic()
        if path in events:
            # A sale's hub (Black Friday's, the Boxing Day sales'): its deals are read again first, so the page, and
            # every switch, type and price band flicked on it until the next build, has them
            # (web.black_friday.shared).
            from django.urls import reverse

            from web import black_friday

            sale = next(each for each in black_friday.SALES if reverse(f"web:{each.hub}") == path)
            black_friday.shared(fresh=True, sale=sale)
        pagecache.warm(path, mark=marks.get(path, ""), shared=shared)
        took[f"page: {path}"] = time.monotonic() - started
        if progress is not None:
            progress()
    return took


def warm_quietly(fresh=False):
    """warm_pages for the end of a background job: a failure is logged and never fails the job, whose own
    work is done. Returns the seconds taken, or None when it failed."""
    started = time.monotonic()
    try:
        warm_pages(fresh=fresh)
    except Exception:  # noqa: BLE001 - the next job or visitor builds the lists instead
        logger.exception("Could not build the cached page lists")
        return None
    return time.monotonic() - started
