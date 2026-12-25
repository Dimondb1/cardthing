"""
The card prices read: Cardmarket's sealed prices and each set's chase cards (catalogue/cardmarket.py), then the
Pokémon chase cards' pictures (catalogue/card_pictures.py), started and stopped from Crawler settings. The owner,
2 Dec 2026: "Add to the crawler setting to be able to start or stop".

Cron runs `manage.py read_card_prices` every five minutes, on its own lock, and this works out what is due:

* the prices, then the pictures: once a morning from PRICES_AT while "Read card prices every morning" is on, and
  whenever Read card prices now was tapped since the last read began;
* the pictures alone: each hour while some still wait to be fetched, PICTURE_TRIES times after each read of the
  prices at most, and at once where they were never looked for, or last looked for in an older way
  (card_pictures.VERSION). Chase cards kept before each said which printing it is, or before each carried
  Cardmarket's number for it, have the prices read first. Pokémon's pictures first (card_pictures), then the other
  games', each from its own source (card_sources), all within the one run's time;
* a read of the prices that began and never ended (the server restarted, cron's timeout) is begun again an hour on.

Stop (CrawlerSettings.cards_stop_at) ends a run between games, sets and pictures, and nothing more is read on its own
until the next morning or Read card prices now. What is due and what was done is kept on WorkerState, which Crawler
settings shows.

It runs outside the background reader, on purpose. For one evening (2 Dec 2026) the reader ran it as a job of its own,
inside the reader's service: held to that service's half a processor, which reading shops already fills, a read that
takes a minute took so long that ten minutes after an update no picture had been saved, and it took the time from
reading shops' prices. The owner, of a deck of blank cards: "Is this expected no image". Measured outside the reader,
on a full-size day's files: four games and their pictures in 52 seconds, 136 MB at most.
"""

import logging
from datetime import datetime, timedelta
from datetime import time as day_time

from django.utils import timezone

from . import card_pictures, card_sources, cardmarket
from .models import CrawlerSettings, WorkerState

logger = logging.getLogger(__name__)

PRICES_AT = day_time(6, 44)                # the morning read starts from this time, local: after Cardmarket's own update
PICTURES_EVERY = timedelta(hours=1)
PICTURE_TRIES = 8                          # goes at the pictures still waiting, after each read of the prices
CUT_SHORT_WAIT = timedelta(hours=1)
RUN_LIMIT = timedelta(minutes=35)          # the pictures stop themselves here; cron's timeout (45 minutes) is past it
STALE = timedelta(minutes=50)              # "reading since" older than this is a run that died, not one going on


def moment(text):
    """A time kept as text in cards_pictures, or None."""
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def due(controls, state, now):
    """(whether the prices should be read now, whether the pictures should be looked for now)."""
    started = state.cards_started_at if state is not None else None
    asked, stopped = controls.cards_asked_at, controls.cards_stop_at
    if asked is not None and (started is None or asked > started) and (stopped is None or stopped < asked):
        return True, True
    if not controls.cards_daily:
        return False, False
    local = timezone.localtime(now)
    if local.time() >= PRICES_AT and (started is None or timezone.localtime(started).date() < local.date()):
        return True, True
    if stopped is not None and started is not None and stopped >= started:
        return False, False   # stopped: nothing more on its own until the next morning
    done = state.cards_prices_done_at if state is not None else None
    if started is not None and (done is None or done < started) and now - started >= CUT_SHORT_WAIT:
        return True, True   # the last read of the prices never ended
    pictures = (state.cards_pictures if state is not None else None) or {}
    last = moment(pictures.get("at"))
    if last is None or pictures.get("v") != card_pictures.VERSION:
        return False, True   # never looked for, or not in the way they are found now
    waiting = (pictures.get("waiting") or 0) + ((pictures.get("others") or {}).get("waiting") or 0)
    more = waiting > 0 and (pictures.get("tries") or 0) < PICTURE_TRIES
    return False, more and now - last >= PICTURES_EVERY


def running(state, now):
    """Whether a run is going on now, by what it wrote as it began. One that died leaves its mark: past STALE it is
    not believed."""
    return state is not None and state.cards_since is not None and timedelta(0) <= now - state.cards_since < STALE


def prices_note(rate, done, errors):
    sets = sum(row.top_sets or 0 for row in done)
    note = (f"{len(done)} games read, {sum(row.prices for row in done):,} sealed prices, chase cards for {sets} sets"
            f"{'' if rate is not None else ', no exchange rate'}.")
    return " ".join([note, *(f"Not read: {error}." for error in errors[:2])])


def run(now=None, clock=None, force=False, prices=None, pictures=None, others=None):
    """Read what is due (everything with ``force``) and note it on WorkerState. Returns the lines to print: none when
    nothing was due. The caller holds cron's lock, so no other run is going. ``pictures`` are Pokémon's
    (card_pictures.run) and ``others`` the other games' (card_sources.run), which follow them in the same run."""
    clock = clock or timezone.now
    now = now or clock()
    prices = prices or cardmarket.run
    pictures = pictures or card_pictures.run
    others = others or card_sources.run
    controls = CrawlerSettings.current()
    state = WorkerState.load()
    want_prices, want_pictures = (True, True) if force else due(controls, state, now)
    if want_pictures and not want_prices and (
            card_pictures.unplaced() or card_sources.needs_ids()
            or (state.cards_pictures or {}).get("v", card_pictures.VERSION) != card_pictures.VERSION):
        # The chase cards do not say which printing each is yet, or Cardmarket's number for it, or an update changed
        # how they are found, and so maybe which sets are kept: the prices first, which put that right.
        want_prices = True
    if state.cards_since is not None and not (want_prices or want_pictures):
        # A run that died left its mark (we hold the lock, so none is going): cleared, and due() reads the prices
        # again an hour after they began.
        WorkerState.objects.filter(pk=1).update(cards_since=None)
    if not (want_prices or want_pictures):
        return []
    WorkerState.objects.filter(pk=1).update(cards_since=now, **({"cards_started_at": now} if want_prices else {}))

    def stop():
        asked = CrawlerSettings.objects.filter(pk=1).values_list("cards_stop_at", flat=True).first()
        return asked is not None and asked >= now

    lines, fields = [], {}
    try:
        if want_prices:
            rate, done, errors = prices(stop=stop)
            if stop():
                fields["cards_note"] = f"Stopped at {timezone.localtime(clock()):%H:%M}, as asked."
            else:
                fields.update(cards_note=prices_note(rate, done, errors)[:500], cards_prices_done_at=clock())
            lines.append(f"Card prices: {fields['cards_note']}")
        if want_pictures and not stop():
            found = pictures(now=now, stop=stop, until=now + RUN_LIMIT, clock=clock)
            before = state.cards_pictures or {}
            fields["cards_pictures"] = {
                "at": clock().isoformat(), "v": card_pictures.VERSION, "have": found.matched, "none": found.missing,
                "waiting": found.waiting, "saved": found.saved,
                "tries": 1 if want_prices else (before.get("tries") or 0) + 1, "error": found.said[:300],
            }
            lines.append(found.line())
            if not stop():
                # The other games', each from its own source, in what is left of the run's time.
                rest = others(now=now, stop=stop, until=now + RUN_LIMIT, clock=clock)
                fields["cards_pictures"]["others"] = {
                    "saved": sum(done.saved for done in rest), "waiting": sum(done.waiting for done in rest),
                    "said": next((done.said for done in rest if done.said), "")[:300],
                }
                lines.extend(done.line() for done in rest)
    except Exception as exc:  # noqa: BLE001 - said on Crawler settings; the next run goes on from what was saved
        logger.exception("The card prices read failed")
        fields["cards_note"] = f"It ended with an error ({exc.__class__.__name__}: {exc})."[:500]
        lines.append(f"Card prices: {fields['cards_note']}")
    finally:
        WorkerState.objects.filter(pk=1).update(cards_since=None, cards_finished_at=clock(), **fields)
    return lines
