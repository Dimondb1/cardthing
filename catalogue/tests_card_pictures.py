"""Chase cards with pictures, and the card prices read on Crawler settings. The owner, 2 Dec 2026: "I want them there
card images that can swiped through like a deck" (he chose the free Pokémon TCG API for the pictures), and of the
Cardmarket read: "Add to the crawler setting to be able to start or stop"."""

import io
import json
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from . import card_pictures, card_prices, cardmarket
from .models import CardmarketTopCards, CrawlerSettings, ExchangeRate, PokemonCardSet, WorkerState
from .testing import make_game, make_set
from .tests_worker import FakeClock

SETS = {"data": [
    {"id": "sv8pt5", "name": "Prismatic Evolutions", "ptcgoCode": "PRE", "releaseDate": "2025/01/17"},
    {"id": "me6", "name": "Delta Reign", "ptcgoCode": "DLR", "releaseDate": "2026/11/06"},
    {"id": "../evil", "name": "Bad", "ptcgoCode": "BAD", "releaseDate": "2026/01/01"},
]}


def card(card_id, name, number, rarity, trend, host="images.pokemontcg.io"):
    return {"id": card_id, "name": name, "number": number, "rarity": rarity,
            "images": {"small": f"https://{host}/{card_id}.png", "large": f"https://{host}/{card_id}_hires.png"},
            "cardmarket": {"prices": {"trendPrice": trend}}}


PRISMATIC = {"totalCount": 4, "data": [
    card("sv8pt5-60", "Umbreon ex", "60", "Double Rare", 12.0),
    card("sv8pt5-161", "Umbreon ex", "161", "Special Illustration Rare", 1100.0),
    card("sv8pt5-55", "Sylveon ex", "55", "Double Rare", 9.0),
    card("sv8pt5-99", "Elsewhere", "99", "Rare", 1.0, host="example.com"),
]}


def png(width=734, height=1024):
    out = io.BytesIO()
    Image.new("RGBA", (width, height), (200, 50, 50, 255)).save(out, "PNG")
    return out.getvalue()


class Api:
    """Stands in for the API: what each address answers, failing ``failures`` times first."""

    def __init__(self, failures=0, down=()):
        self.failures = failures
        self.down = down    # words of the addresses that never answer
        self.asked = []

    def __call__(self, url):
        self.asked.append(url)
        if self.failures:
            self.failures -= 1
            raise cardmarket.CardmarketError("HTTP Error 502")
        if any(word in url for word in self.down):
            raise cardmarket.CardmarketError("HTTP Error 500")
        if url.startswith(card_pictures.SETS_URL):
            return json.dumps(SETS).encode()
        if "set.id:sv8pt5" in url:
            return json.dumps(PRISMATIC).encode()
        if "set.id:" in url:
            return json.dumps({"totalCount": 0, "data": []}).encode()
        if url.endswith("_hires.png"):
            return png()
        raise cardmarket.CardmarketError(f"not here: {url}")


class PictureCase(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.media = Path(folder.name)
        moved = override_settings(MEDIA_ROOT=self.media)
        moved.enable()
        self.addCleanup(moved.disable)
        self.game = make_game()
        self.set = make_set(self.game, cardmarket_expansion=5000)   # Prismatic Evolutions, PRE
        self.row = CardmarketTopCards.objects.create(expansion_id=5000, game=self.game, day=date(2026, 12, 2), cards=[
            {"name": "Umbreon ex", "trend": "1050.00"}, {"name": "Sylveon ex", "trend": "80.00"},
            {"name": "Eevee", "trend": "40.00"}])
        self.waits = []

    def run_pictures(self, api=None, **kwargs):
        return card_pictures.run(read=api or Api(), sleep=self.waits.append, **kwargs)


class PictureTests(PictureCase):
    def test_each_chase_card_gets_its_dearest_printings_picture_saved_here(self):
        done = self.run_pictures()
        self.assertEqual((done.sets, done.matched, done.missing, done.waiting, done.saved), (1, 2, 1, 0, 2))
        self.assertEqual(done.line(), "Chase card pictures: 2 of 3 cards in 1 sets, 2 new.")
        cards = CardmarketTopCards.objects.get(pk=5000).cards
        # The Special Illustration Rare, not the Double Rare of the same name.
        self.assertEqual(cards[0], {"name": "Umbreon ex", "trend": "1050.00", "picture": "cards/sv8pt5-161.webp",
                                    "number": "161", "rarity": "Special Illustration Rare"})
        self.assertNotIn("picture", cards[2])   # no Eevee in the API's list: no picture, still a chase card
        # Kept here, 500 wide, so visitors never load the API's own.
        with Image.open(self.media / "cards" / "sv8pt5-161.webp") as saved:
            self.assertEqual((saved.format, saved.width), ("WEBP", 500))
        with Image.open(self.media / "cards" / "sv8pt5-161-s.webp") as small:
            self.assertEqual((small.format, small.width), ("WEBP", 160))   # the deck's small card
        # Prices stay Cardmarket's own: the API's only told the printings apart.
        self.assertEqual(cards[0]["trend"], "1050.00")

    def test_the_page_gets_the_picture_with_the_price(self):
        self.run_pictures()
        ExchangeRate.objects.create(date=date(2026, 12, 2), gbp_per_eur="0.85")
        shown = cardmarket.shown_cards(CardmarketTopCards.objects.get(pk=5000), cardmarket.latest_rate())
        self.assertEqual(shown[0]["picture"], "/media/cards/sv8pt5-161.webp")
        self.assertEqual(shown[0]["thumb"], "/media/cards/sv8pt5-161-s.webp")
        self.assertEqual((shown[0]["number"], shown[0]["rarity"]), ("161", "Special Illustration Rare"))
        self.assertEqual(shown[2]["picture"], "")

    def test_a_picture_is_saved_once_and_the_cards_are_read_once(self):
        self.run_pictures()
        api = Api()
        done = self.run_pictures(api)
        self.assertEqual((done.matched, done.saved), (2, 0))
        self.assertEqual(api.asked, [card_pictures.SETS_URL])   # the set list only: the cards are kept

    def test_a_new_set_is_read_again_each_week(self):
        now = timezone.now()
        newest = PokemonCardSet.objects.create(pk="me6", name="Delta Reign", code="DLR", seen_at=now,
                                               release_date=now.date() - timedelta(days=20), cards_read_at=now)
        self.assertFalse(card_pictures.due(newest, now + timedelta(days=6)))
        self.assertTrue(card_pictures.due(newest, now + timedelta(days=7)))
        newest.release_date = now.date() - timedelta(days=200)
        self.assertFalse(card_pictures.due(newest, now + timedelta(days=30)))

    def test_the_api_is_tried_again_when_it_fails_waiting_longer_each_time(self):
        # Two requests in three came back 500 or 502 when measured (2 Dec 2026).
        done = self.run_pictures(Api(failures=3))
        self.assertEqual((done.matched, done.waiting), (2, 0))
        self.assertEqual(self.waits[:4], [2, 4, 6, card_pictures.PAUSE_SECONDS])
        self.assertEqual(card_pictures.TRIES, 8)

    def test_a_set_that_cannot_be_read_waits_and_is_tried_once_more_at_the_end(self):
        api = Api(failures=1 + card_pictures.TRIES)   # the set list at the second try, then the set's cards never
        api.failures = 0
        api.down = ("set.id:sv8pt5",)
        done = self.run_pictures(api)
        # Nothing to match against, and it may yet come: every card waits, none is written off.
        self.assertEqual((done.matched, done.missing, done.waiting), (0, 0, 3))
        self.assertEqual(done.line(), "Chase card pictures: 0 of 3 cards in 1 sets; 3 still to fetch.")
        # Tried TRIES times, then TRIES more at the end of the run.
        self.assertEqual(sum("set.id:sv8pt5" in url for url in api.asked), 2 * card_pictures.TRIES)
        # The next run finds them.
        done = self.run_pictures()
        self.assertEqual((done.matched, done.missing, done.waiting), (2, 1, 0))

    def test_the_set_list_down_at_the_first_run_leaves_every_card_waiting(self):
        done = self.run_pictures(Api(down=("/sets?",)))
        self.assertEqual((done.matched, done.missing, done.waiting), (0, 0, 3))

    def test_the_api_down_keeps_the_pictures_found_before(self):
        self.run_pictures()
        done = self.run_pictures(Api(failures=1000))
        self.assertTrue(done.errors)
        self.assertEqual(CardmarketTopCards.objects.get(pk=5000).cards[0]["picture"], "cards/sv8pt5-161.webp")
        self.assertEqual((done.matched, done.missing), (2, 1))   # the cards kept from the last read still serve

    def test_a_picture_that_cannot_be_downloaded_waits(self):
        done = self.run_pictures(Api(down=("_hires.png",)))
        self.assertEqual((done.matched, done.missing, done.waiting), (0, 1, 2))
        self.assertNotIn("picture", CardmarketTopCards.objects.get(pk=5000).cards[0])

    def test_the_newest_sets_first_and_what_is_not_reached_waits(self):
        # The owner looked at Ascended Heroes, a new set, minutes after the first read: the oldest sets had been first.
        make_set(self.game, name="Base Set", slug="base-set", code="BS", release_date=date(1999, 1, 9),
                 cardmarket_expansion=1000)
        CardmarketTopCards.objects.create(expansion_id=1000, game=self.game, day=date(2026, 12, 2),
                                          cards=[{"name": "Charizard", "trend": "300.00"}])
        self.set.release_date = date(2025, 1, 17)
        self.set.save()
        api = Api()
        seen = []

        def stop():
            seen.append(len(api.asked))
            return len(seen) > 2   # after the first set and its first picture

        done = self.run_pictures(api, stop=stop)
        self.assertIn("set.id:sv8pt5", api.asked[1])   # the set list, then the newest set
        self.assertFalse(any("set.id:base" in url for url in api.asked))
        self.assertEqual(done.sets, 2)
        self.assertGreaterEqual(done.waiting, 1)   # Base Set's card, and what the stop cut off

    def test_a_run_stops_itself_at_its_time_limit(self):
        now = timezone.now()
        done = self.run_pictures(now=now, until=now, clock=lambda: now)
        self.assertEqual((done.matched, done.saved, done.waiting), (0, 0, 3))

    def test_the_daily_cardmarket_read_keeps_a_cards_picture(self):
        from .tests_top_cards import BLACK_BOLT, files

        game = self.game
        make_set(game, name="Scarlet & Violet—Black Bolt", slug="black-bolt", code="BLK")
        cardmarket.import_game(game, files())
        row = CardmarketTopCards.objects.get(pk=BLACK_BOLT)
        self.assertEqual(row.cards[0]["name"], "Zekrom ex")
        row.cards[0].update(picture="cards/zsv10pt5-172.webp", number="172", rarity="Black White Rare")
        row.save()
        cardmarket.import_game(game, files())   # the next morning's read
        again = CardmarketTopCards.objects.get(pk=BLACK_BOLT).cards
        self.assertEqual((again[0]["picture"], again[0]["number"]), ("cards/zsv10pt5-172.webp", "172"))
        self.assertNotIn("picture", again[1])

    def test_printings_with_no_price_fall_back_on_rarity_then_number(self):
        cards = [{"id": "a-10", "name": "Mega Dragonite ex", "number": "152", "rarity": "Double Rare", "trend": None},
                 {"id": "a-11", "name": "Mega Dragonite ex", "number": "271", "rarity": "MEGA_ATTACK_RARE", "trend": None},
                 {"id": "a-12", "name": "Mega Dragonite ex", "number": "295", "rarity": "Mega Hyper Rare", "trend": None}]
        self.assertEqual(card_pictures.picture_for("Mega Dragonite ex", cards)["id"], "a-12")
        self.assertEqual(card_pictures.picture_for("Mega Dragonite ex", cards[:2])["id"], "a-11")
        # A gold Hyper Rare sells for less than the Special Illustration Rare, whatever their numbers.
        pikachu = [{"id": "b-238", "name": "Pikachu ex", "number": "238", "rarity": "Special Illustration Rare"},
                   {"id": "b-247", "name": "Pikachu ex", "number": "247", "rarity": "Hyper Rare"}]
        self.assertEqual(card_pictures.picture_for("Pikachu ex", pikachu)["id"], "b-238")
        # Rarities it does not know: the later number, as a set's special printings are numbered last.
        odd = [{"id": "c-1", "name": "Mew", "number": "12", "rarity": "Something New"},
               {"id": "c-2", "name": "Mew", "number": "210", "rarity": "Something Newer"}]
        self.assertEqual(card_pictures.picture_for("Mew", odd)["id"], "c-2")

    def test_only_the_apis_own_picture_host_and_safe_ids(self):
        self.run_pictures()
        kept = PokemonCardSet.objects.get(pk="sv8pt5").cards
        self.assertEqual([card["id"] for card in kept], ["sv8pt5-60", "sv8pt5-161", "sv8pt5-55"])
        self.assertFalse(PokemonCardSet.objects.filter(pk="../evil").exists())

    def test_matched_by_name_where_the_codes_differ(self):
        delta = make_set(self.game, name="Mega Evolution—Delta Reign", slug="delta-reign", code="ME03")
        found = card_pictures.sets_for([delta], [PokemonCardSet(pk="me6", name="Delta Reign", code="DLR",
                                                                seen_at=timezone.now())])
        self.assertEqual([card_set.pk for card_set in found], ["me6"])

    def test_names_match_whatever_their_apostrophes_and_accents(self):
        self.assertEqual(card_pictures.plain("Lillie\u2019s Clefairy ex"), card_pictures.plain("Lillie's Clefairy ex"))
        self.assertEqual(card_pictures.plain("Flabébé"), "flabebe")
        self.assertEqual(card_pictures.plain("Mega Evolution—Delta Reign"), "mega evolution delta reign")

    def test_other_games_are_left_alone(self):
        magic = make_game(name="Magic: The Gathering", slug="magic-the-gathering")
        CardmarketTopCards.objects.create(expansion_id=6000, game=magic, day=date(2026, 12, 2),
                                          cards=[{"name": "Black Lotus", "trend": "9.00"}])
        self.run_pictures()
        self.assertNotIn("picture", CardmarketTopCards.objects.get(pk=6000).cards[0])


class Pictures:
    """Stands in for card_pictures.run: what it found, and what it was asked."""

    def __init__(self, matched=0, missing=0, waiting=0, saved=0, errors=()):
        self.found = card_pictures.Fetched()
        self.found.sets, self.found.matched, self.found.missing = 1, matched, missing
        self.found.waiting, self.found.saved, self.found.errors = waiting, saved, list(errors)
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return self.found


class CardPricesTests(TestCase):
    """What cron's five-minute look reads (card_prices.run), outside the background reader."""

    MORNING = timezone.make_aware(datetime(2026, 12, 3, 7, 0))

    def setUp(self):
        self.clock = FakeClock(self.MORNING)
        self.price_runs = []
        self.pictures = Pictures(matched=9, missing=1)

    def prices(self, stop=None):
        self.price_runs.append(stop)
        row = cardmarket.Imported("pokemon")
        row.prices, row.top_sets = 4514, 214
        return object(), [row], []

    def look(self, **kwargs):
        return card_prices.run(clock=self.clock, prices=self.prices, pictures=self.pictures, **kwargs)

    def state(self):
        return WorkerState.objects.get(pk=1)

    def test_the_morning_read_runs_once_a_day_from_6_44_then_the_pictures(self):
        early = FakeClock(timezone.make_aware(datetime(2026, 12, 3, 6, 30)))
        WorkerState.objects.create(pk=1, cards_pictures={"at": (early() - timedelta(days=1)).isoformat(), "waiting": 0})
        self.assertEqual(card_prices.run(clock=early, prices=self.prices, pictures=self.pictures), [])
        self.assertEqual(self.price_runs, [])
        lines = self.look()
        self.assertEqual(lines, ["Card prices: 1 games read, 4,514 sealed prices, chase cards for 214 sets.",
                                 "Chase card pictures: 9 of 10 cards in 1 sets."])
        state = self.state()
        self.assertEqual((state.cards_since, state.cards_started_at, state.cards_prices_done_at),
                         (None, self.MORNING, self.MORNING))
        self.assertEqual(state.cards_pictures["have"], 9)
        self.clock.advance(hours=3)
        self.assertEqual(self.look(), [])   # once a day, and it says nothing when nothing is due
        self.assertEqual(len(self.price_runs), 1)

    def test_pictures_still_waiting_are_tried_again_each_hour_a_few_times(self):
        self.pictures = Pictures(matched=4, waiting=6, errors=["The Pokémon card list could not be read: 502"])
        self.look()
        self.assertEqual(self.state().cards_pictures["tries"], 1)
        self.clock.advance(minutes=30)
        self.assertEqual(self.look(), [])
        for tries in range(2, card_prices.PICTURE_TRIES + 1):
            self.clock.advance(hours=1)
            self.assertEqual(self.look(), ["Chase card pictures: 4 of 10 cards in 1 sets; 6 still to fetch."])
            self.assertEqual(self.state().cards_pictures["tries"], tries)
        self.clock.advance(hours=1)
        self.assertEqual(self.look(), [])   # then left for the next read of the prices
        self.assertEqual(len(self.price_runs), 1)   # the prices themselves were read once

    def test_pictures_never_looked_for_are_looked_for_at_once(self):
        # The server the evening this was written: prices read that day, no picture yet.
        WorkerState.objects.create(pk=1, cards_started_at=self.MORNING, cards_prices_done_at=self.MORNING)
        self.clock.advance(minutes=5)
        self.assertEqual(self.look(), ["Chase card pictures: 9 of 10 cards in 1 sets."])
        self.assertEqual(self.price_runs, [])

    def test_off_nothing_on_its_own_but_read_now_still_works(self):
        CrawlerSettings.objects.create(pk=1, cards_daily=False)
        self.assertEqual(self.look(), [])
        CrawlerSettings.objects.filter(pk=1).update(cards_asked_at=self.clock())
        self.clock.advance(minutes=3)
        self.assertEqual(len(self.look()), 2)
        self.clock.advance(minutes=5)
        self.assertEqual(self.look(), [])   # one tap, one read

    def test_stop_ends_a_read_and_nothing_more_is_read_on_its_own_that_day(self):
        self.pictures = Pictures(matched=1, waiting=9)

        def prices(stop=None):
            CrawlerSettings.objects.update_or_create(pk=1, defaults={"cards_stop_at": self.clock()})   # tapped mid-read
            self.price_runs.append(stop())
            return None, [], []

        lines = card_prices.run(clock=self.clock, prices=prices, pictures=self.pictures)
        self.assertEqual(self.price_runs, [True])   # the read is told to stop between games
        self.assertEqual(lines, ["Card prices: Stopped at 07:00, as asked."])
        self.assertEqual(self.pictures.calls, [])
        self.clock.advance(hours=2)
        self.assertEqual(self.look(), [])
        # Read card prices now starts it again; so does the next morning.
        CrawlerSettings.objects.filter(pk=1).update(cards_asked_at=self.clock())
        self.assertEqual(len(self.look()), 2)

    def test_the_pictures_are_given_the_stop_and_a_time_limit(self):
        self.look()
        asked = self.pictures.calls[0]
        self.assertEqual(asked["until"], self.MORNING + card_prices.RUN_LIMIT)
        self.assertFalse(asked["stop"]())

    def test_a_read_that_died_is_begun_again_an_hour_on_not_every_five_minutes(self):
        WorkerState.objects.create(pk=1, cards_since=self.MORNING, cards_started_at=self.MORNING,
                                   cards_pictures={"at": self.MORNING.isoformat(), "waiting": 0})
        self.clock.advance(minutes=20)
        self.assertEqual(self.look(), [])
        self.assertIsNone(self.state().cards_since)   # its mark is cleared: we hold the lock, so none is going
        self.assertEqual(self.price_runs, [])
        self.clock.advance(minutes=45)
        self.assertEqual(len(self.look()), 2)
        self.assertEqual(len(self.price_runs), 1)

    def test_an_error_is_said_and_never_leaves_it_reading(self):
        def broken(stop=None):
            raise OSError("disk full")

        lines = card_prices.run(clock=self.clock, prices=broken, pictures=self.pictures)
        self.assertEqual(lines, ["Card prices: It ended with an error (OSError: disk full)."])
        self.assertIsNone(self.state().cards_since)

    def test_whether_one_is_going_now(self):
        now = self.clock()
        self.assertFalse(card_prices.running(None, now))
        self.assertTrue(card_prices.running(WorkerState(cards_since=now - timedelta(minutes=10)), now))
        self.assertFalse(card_prices.running(WorkerState(cards_since=now - timedelta(hours=2)), now))   # it died

    def test_cron_reads_them_outside_the_reader(self):
        from django.conf import settings

        base = Path(settings.BASE_DIR)
        crontab = (base / "deploy" / "crontab").read_text()
        self.assertIn("3-59/5 * * * * cd /srv/ripraptor && set -a && . ./.env && set +a && flock -n "
                      "/tmp/ripraptor-cards.lock timeout -k 60 2700 .venv/bin/python manage.py read_card_prices", crontab)
        self.assertNotIn("import_cardmarket", crontab)
        # The reader is held to half a processor, which reading shops fills: it never runs the card prices.
        reader = (base / "catalogue" / "worker.py").read_text()
        self.assertNotIn("cardmarket", reader)
        self.assertNotIn("card_prices", reader)

    def test_the_command_says_nothing_when_nothing_is_due(self):
        from io import StringIO

        from django.core.management import call_command

        now = timezone.now()
        WorkerState.objects.create(pk=1, cards_started_at=now, cards_prices_done_at=now,
                                   cards_pictures={"at": now.isoformat(), "waiting": 0})
        out = StringIO()
        call_command("read_card_prices", stdout=out)
        self.assertEqual(out.getvalue(), "")


class AdminTests(TestCase):
    def setUp(self):
        owner = get_user_model().objects.create_user("owner", password="pw", is_staff=True, is_superuser=True)
        self.client.force_login(owner)
        self.change = reverse("admin:catalogue_crawlersettings_change", args=[1])
        self.cards = reverse("admin:catalogue_crawlersettings_cards")

    def test_read_now_and_stop(self):
        page = self.client.get(self.change)
        self.assertContains(page, "Read card prices every morning")
        self.assertContains(page, "Not read yet.")
        self.assertContains(page, 'form="cards-form" name="action" value="read"')
        self.assertContains(page, f'<form id="cards-form" method="post" action="{self.cards}">')
        self.assertEqual(self.client.get(self.cards).status_code, 405)
        response = self.client.post(self.cards, {"action": "read"}, follow=True)
        self.assertContains(response, "Card prices start reading within 5 minutes")
        self.assertIsNotNone(CrawlerSettings.objects.get(pk=1).cards_asked_at)
        self.assertContains(response, "Read card prices now was tapped: it starts within 5 minutes.")
        now = timezone.now()
        WorkerState.objects.create(pk=1, cards_since=now, cards_started_at=now)
        page = self.client.get(self.change)
        self.assertContains(page, "Reading now, since")
        self.assertContains(page, 'form="cards-form" name="action" value="stop"')
        response = self.client.post(self.cards, {"action": "stop"}, follow=True)
        self.assertContains(response, "stops within a minute")
        self.assertIsNotNone(CrawlerSettings.objects.get(pk=1).cards_stop_at)

    def test_the_last_read_and_how_the_pictures_stand(self):
        now = timezone.now()
        WorkerState.objects.create(
            pk=1, cards_started_at=now, cards_prices_done_at=now, cards_finished_at=now,
            cards_note="10 games read, 9,120 sealed prices, chase cards for 214 sets.",
            cards_pictures={"at": now.isoformat(), "have": 412, "none": 23, "waiting": 37, "tries": 2,
                            "error": "The Pokémon card list could not be read: HTTP Error 502"})
        page = self.client.get(self.change)
        self.assertContains(page, "chase cards for 214 sets")
        self.assertContains(page, "412 of 472 Pokémon chase cards have one.")
        self.assertContains(page, "37 are still to fetch, tried again each hour.")
        self.assertContains(page, "23 have none at the source.")
        self.assertContains(page, "It last said: The Pokémon card list could not be read")

    def test_a_read_that_died_is_not_shown_as_reading(self):
        long_ago = timezone.now() - timedelta(hours=3)
        WorkerState.objects.create(pk=1, cards_since=long_ago, cards_started_at=long_ago)
        page = self.client.get(self.change)
        self.assertNotContains(page, "Reading now")
        self.assertContains(page, 'name="action" value="read"')


class DeckTests(PictureCase):
    """The chase cards as a small deck beside a product's name (chase_deck.html), from the owner's screenshot."""

    def setUp(self):
        super().setUp()
        from .testing import make_listing, make_product, make_retailer

        self.box = make_product(self.set, name="Prismatic Evolutions Booster Bundle", slug="pre-bundle",
                                product_type="booster_bundle")
        make_listing(self.box, make_retailer("Harbour Games"), price="40.00")
        ExchangeRate.objects.create(date=date(2026, 12, 2), gbp_per_eur="0.85")
        self.run_pictures()

    def page(self):
        from django.core.cache import cache

        cache.clear()
        return self.client.get(self.box.get_absolute_url()).content.decode()

    def test_the_deck_sits_beside_the_name_with_small_pictures(self):
        html = self.page()
        intro = html[html.index('<div class="product-intro product-intro--deck">'):html.index('class="product-media"')]
        self.assertLess(intro.index('class="product-title"'), intro.index('data-chase-deck'))
        # Without script, a link to the list in Product details; read out as what it opens.
        self.assertIn('<a class="chase-deck__stack" href="#chase-cards" aria-label="See the 3 chase cards"', intro)
        self.assertIn('<div id="chase-cards"><dt>Chase cards</dt>', html)
        # The small picture for the cards in front; the large one only when a card is opened.
        self.assertIn('src="/media/cards/sv8pt5-161-s.webp"', intro)
        self.assertIn('data-picture="/media/cards/sv8pt5-161.webp"', intro)
        self.assertIn('data-detail="No. 161 · Special Illustration Rare"', intro)
        # A card with no picture is its name on a plain card, still with its price.
        self.assertIn('<span class="chase-card chase-card--plain" data-chase-card data-pos="2" data-name="Eevee"', intro)
        self.assertIn('<span class="chase-card__price num">£34.00</span>', intro)   # €40 at 0.85
        # The price is Cardmarket's for a single card: never green, never a price we compare.
        self.assertNotIn("price--best", intro)
        self.assertIn("No pack is sure to hold any of them.", intro)
        self.assertIn('data-of="{n} of {total}"', intro)

    def test_cards_past_the_third_wait_to_load(self):
        CardmarketTopCards.objects.filter(pk=5000).update(cards=[
            {"name": f"Card {n}", "trend": "10.00", "picture": f"cards/sv8pt5-{n}.webp"} for n in range(5)])
        intro = self.page()
        self.assertEqual(intro.count(' src="/media/cards/sv8pt5-'), 3)
        self.assertEqual(intro.count('data-src="/media/cards/sv8pt5-'), 2)
        self.assertEqual(intro.count('data-pos="rest"'), 2)

    def test_no_chase_cards_no_deck(self):
        CardmarketTopCards.objects.all().delete()
        html = self.page()
        self.assertNotIn("data-chase-deck", html)
        self.assertIn('<div class="product-intro">', html)

    def test_the_script_swipes_by_transform_and_honours_less_motion(self):
        from django.contrib.staticfiles import finders

        with open(finders.find("js/product.js"), encoding="utf-8") as handle:
            script = handle.read()
        deck = script[script.index("// The set's chase cards as a small deck"):]
        self.assertIn('front.style.transform = `translateX(${across}px) rotate(${across / TURN}deg)`', deck)
        self.assertIn("if (reduce.matches) return;", deck)
        self.assertIn('area.addEventListener("dragstart"', deck)
        with open(finders.find("css/site.css"), encoding="utf-8") as handle:
            css = handle.read()
        self.assertIn(".chase-card.is-dragging { transition: none; }", css)
        self.assertIn("@media (prefers-reduced-motion: reduce) {\n  .chase-card, .chase-view__frame { transition: none; }", css)
