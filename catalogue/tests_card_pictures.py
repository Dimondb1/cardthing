"""Chase cards with pictures, and the card prices read on Crawler settings. The owner, 2 Dec 2026: "I want them there
card images that can swiped through like a deck" (he chose the free Pokémon TCG API for the pictures), and of the
Cardmarket read: "Add to the crawler setting to be able to start or stop"."""

import io
import json
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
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

# The data files (github.com/PokemonTCG/pokemon-tcg-data): a list of sets, and a list of cards a set.
SETS = [
    {"id": "sv8pt5", "name": "Prismatic Evolutions", "ptcgoCode": "PRE", "releaseDate": "2025/01/17"},
    {"id": "me6", "name": "Delta Reign", "ptcgoCode": "DLR", "releaseDate": "2026/11/06"},
    {"id": "../evil", "name": "Bad", "ptcgoCode": "BAD", "releaseDate": "2026/01/01"},
]


def card(card_id, name, number, rarity, host="images.pokemontcg.io"):
    return {"id": card_id, "name": name, "number": number, "rarity": rarity,
            "images": {"small": f"https://{host}/{card_id}.png", "large": f"https://{host}/{card_id}_hires.png"}}


PRISMATIC = [
    card("sv8pt5-60", "Umbreon ex", "60", "Double Rare"),
    card("sv8pt5-161", "Umbreon ex", "161", "Special Illustration Rare"),
    card("sv8pt5-55", "Sylveon ex", "55", "Double Rare"),
    card("sv8pt5-99", "Elsewhere", "99", "Rare", host="example.com"),
]
# The newest sets' pictures are on the API's successor's host.
DELTA = [card("me6-138", "Mega Rayquaza ex", "138", "Special Illustration Rare", host="images.scrydex.com")]


def png(width=734, height=1024):
    out = io.BytesIO()
    Image.new("RGBA", (width, height), (200, 50, 50, 255)).save(out, "PNG")
    return out.getvalue()


def refused(why):
    error = cardmarket.CardmarketError(f"could not be read: {why}")
    error.why = why
    return error


class Api:
    """Stands in for the data files and the picture hosts: what each address answers, failing ``failures`` times
    first, and never answering those in ``down`` ({a word of the address: the status it gives})."""

    def __init__(self, failures=0, down=()):
        self.failures = failures
        self.down = dict.fromkeys(down, "HTTP 500") if not isinstance(down, dict) else down
        self.asked = []

    def __call__(self, url):
        self.asked.append(url)
        if self.failures:
            self.failures -= 1
            raise refused("HTTP 502")
        for word, why in self.down.items():
            if word in url:
                raise refused(why)
        if url == card_pictures.SETS_URL:
            return json.dumps(SETS).encode()
        if url.endswith("/cards/en/sv8pt5.json"):
            return json.dumps(PRISMATIC).encode()
        if url.endswith("/cards/en/me6.json"):
            return json.dumps(DELTA).encode()
        if "/cards/en/" in url:
            raise refused("HTTP 404")
        if url.endswith("_hires.png"):
            return png()
        raise refused("HTTP 404")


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
        self.assertEqual(api.asked, [card_pictures.SETS_URL])   # the list of sets only: the cards are kept

    def test_a_new_set_is_read_again_each_week(self):
        now = timezone.now()
        newest = PokemonCardSet.objects.create(pk="me6", name="Delta Reign", code="DLR", seen_at=now,
                                               release_date=now.date() - timedelta(days=20), cards_read_at=now,
                                               cards=[{"id": "me6-1", "name": "Bulbasaur", "number": "1",
                                                       "rarity": "Common", "image": "https://images.scrydex.com/x"}])
        self.assertFalse(card_pictures.due(newest, now + timedelta(days=6)))
        self.assertTrue(card_pictures.due(newest, now + timedelta(days=7)))
        newest.release_date = now.date() - timedelta(days=200)
        self.assertFalse(card_pictures.due(newest, now + timedelta(days=30)))
        # Cards kept from the API itself (they carried its last price, and none of the newest sets' pictures), or
        # none at all, are read afresh from the data files.
        newest.cards[0]["trend"] = 1.5
        self.assertTrue(card_pictures.due(newest, now))
        newest.cards = []
        self.assertTrue(card_pictures.due(newest, now))

    def test_a_file_is_tried_again_when_it_fails_waiting_longer_each_time(self):
        done = self.run_pictures(Api(failures=3))
        self.assertEqual((done.matched, done.waiting), (2, 0))
        self.assertEqual(self.waits[:4], [2, 4, 6, card_pictures.PAUSE_SECONDS])
        self.assertEqual(card_pictures.TRIES, 4)

    def test_the_card_lists_are_the_open_data_files_not_the_api(self):
        # The owner's server, 2 Dec 2026: the API's card lists failed for the first three sets asked, five tries
        # each, and it failed two requests in three from anywhere. Its data files answer at once.
        api = Api()
        self.run_pictures(api)
        self.assertEqual(api.asked[:2], [
            "https://raw.githubusercontent.com/PokemonTCG/pokemon-tcg-data/master/sets/en.json",
            "https://raw.githubusercontent.com/PokemonTCG/pokemon-tcg-data/master/cards/en/sv8pt5.json"])
        self.assertFalse(any("api.pokemontcg.io" in url for url in api.asked))

    def test_a_source_that_refuses_us_is_left_alone_for_the_run(self):
        make_set(self.game, name="Mega Evolution—Delta Reign", slug="delta-reign", code="ME03",
                 release_date=date(2026, 11, 6), cardmarket_expansion=6704)
        CardmarketTopCards.objects.create(expansion_id=6704, game=self.game, day=date(2026, 12, 2),
                                          cards=[{"name": "Mega Rayquaza ex", "trend": "227.35"}])
        self.run_pictures()   # the sets are known
        PokemonCardSet.objects.update(cards=[], cards_read_at=None)
        api = Api(down={"/cards/en/": "HTTP 429"})
        done = self.run_pictures(api)
        self.assertEqual(sum("/cards/en/" in url for url in api.asked), 1)   # asked once, told to stop, not again
        self.assertEqual(done.said, "The card lists refused us (HTTP 429), so no more was asked this run.")
        self.assertEqual(done.missing, 0)   # nothing is written off: they wait, with the pictures they have
        self.assertEqual(CardmarketTopCards.objects.get(pk=5000).cards[0]["picture"], "cards/sv8pt5-161.webp")

    def test_a_source_that_is_down_is_left_alone_after_three_files(self):
        for n in range(5):
            make_set(self.game, name=f"Set {n}", slug=f"set-{n}", code=f"S{n}", cardmarket_expansion=7000 + n)
            CardmarketTopCards.objects.create(expansion_id=7000 + n, game=self.game, day=date(2026, 12, 2),
                                              cards=[{"name": "Mew", "trend": "5.00"}])
            PokemonCardSet.objects.create(pk=f"s{n}", name=f"Set {n}", code=f"S{n}", seen_at=timezone.now())
        api = Api(down=("/cards/en/",))
        done = self.run_pictures(api)
        self.assertEqual(sum("/cards/en/" in url for url in api.asked), 3 * card_pictures.TRIES)
        self.assertIn("failed 3 files running (HTTP 500)", done.said)
        self.assertEqual(done.missing, 0)

    def test_a_set_with_no_file_is_not_asked_for_again_and_again(self):
        make_set(self.game, name="Brand New", slug="brand-new", code="NEW", cardmarket_expansion=7100)
        CardmarketTopCards.objects.create(expansion_id=7100, game=self.game, day=date(2026, 12, 2),
                                          cards=[{"name": "Mew", "trend": "5.00"}])
        PokemonCardSet.objects.create(pk="new1", name="Brand New", code="NEW", seen_at=timezone.now())
        api = Api()
        done = self.run_pictures(api)
        self.assertEqual(sum("/cards/en/new1" in url for url in api.asked), 2)   # once, and once more at the end
        self.assertEqual((done.matched, done.waiting), (2, 1))   # Mew waits for its set's file

    def test_pictures_that_will_not_download_stop_the_downloads_for_the_run(self):
        CardmarketTopCards.objects.filter(pk=5000).update(cards=[{"name": "Umbreon ex", "trend": "9.00"}] * 8)
        api = Api(down=("_hires.png",))
        done = self.run_pictures(api)
        self.assertEqual(sum(url.endswith("_hires.png") for url in api.asked), card_pictures.PICTURES_DOWN_AFTER)
        self.assertEqual(done.waiting, 8)
        self.assertIn("5 pictures running could not be downloaded", done.said)

    def test_the_newest_sets_pictures_are_on_the_successors_host(self):
        # Ascended Heroes, the set the owner looked at, has every picture there: the first version took only the
        # API's own host, so its cards would never have had one.
        make_set(self.game, name="Mega Evolution—Delta Reign", slug="delta-reign", code="ME03",
                 release_date=date(2026, 11, 6), cardmarket_expansion=6704)
        CardmarketTopCards.objects.create(expansion_id=6704, game=self.game, day=date(2026, 12, 2),
                                          cards=[{"name": "Mega Rayquaza ex", "trend": "227.35", "nth": 1, "of": 1}])
        done = self.run_pictures()
        self.assertEqual(done.missing, 1)   # Eevee, of Prismatic Evolutions, as before
        self.assertEqual(CardmarketTopCards.objects.get(pk=6704).cards[0]["picture"], "cards/me6-138.webp")
        self.assertEqual(card_pictures.PICTURE_HOSTS, ("images.pokemontcg.io", "images.scrydex.com"))

    def test_a_set_that_cannot_be_read_waits_and_is_tried_once_more_at_the_end(self):
        api = Api(down=("/cards/en/sv8pt5",))
        done = self.run_pictures(api)
        # Nothing to match against, and it may yet come: every card waits, none is written off.
        self.assertEqual((done.matched, done.missing, done.waiting), (0, 0, 3))
        self.assertEqual(done.line(), "Chase card pictures: 0 of 3 cards in 1 sets; 3 still to fetch.")
        # Tried TRIES times, then TRIES more at the end of the run.
        self.assertEqual(sum("/cards/en/sv8pt5" in url for url in api.asked), 2 * card_pictures.TRIES)
        # The next run finds them.
        done = self.run_pictures()
        self.assertEqual((done.matched, done.missing, done.waiting), (2, 1, 0))

    def test_the_set_list_down_at_the_first_run_leaves_every_card_waiting(self):
        done = self.run_pictures(Api(down=("/sets/en.json",)))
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
        self.assertIn("/cards/en/sv8pt5.json", api.asked[1])   # the list of sets, then the newest set
        self.assertFalse(any("/cards/en/base" in url for url in api.asked))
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
        row.cards[1]["sought"] = "1:2026-12-02"   # looked for and not found (card_sources): kept too, not asked again
        row.save()
        cardmarket.import_game(game, files())   # the next morning's read
        again = CardmarketTopCards.objects.get(pk=BLACK_BOLT).cards
        self.assertEqual((again[0]["picture"], again[0]["number"]), ("cards/zsv10pt5-172.webp", "172"))
        self.assertNotIn("picture", again[1])
        self.assertEqual(again[1]["sought"], "1:2026-12-02")
        # Each card carries Cardmarket's own number for its printing. When another printing of the name becomes the
        # dearest, what was found was found for the other card: it is not kept, and is looked for afresh.
        self.assertEqual(again[0]["id"], 200)
        row = CardmarketTopCards.objects.get(pk=BLACK_BOLT)
        row.cards[0]["id"] = 199
        row.save()
        cardmarket.import_game(game, files())
        changed = CardmarketTopCards.objects.get(pk=BLACK_BOLT).cards[0]
        self.assertEqual(changed["id"], 200)
        self.assertNotIn("picture", changed)
        self.assertNotIn("number", changed)

    def test_the_printing_cardmarket_prices_is_the_one_pictured(self):
        # Surging Sparks' four Pikachu ex, as the data has them. On Cardmarket, 2 Dec 2026, they sold for 3.81, 21.10,
        # 221.81 and 62.08 euros in its own order, which follows the cards' numbers: the dearest is the third.
        pikachu = [{"id": "sv8-247", "name": "Pikachu ex", "number": "247", "rarity": "Hyper Rare"},
                   {"id": "sv8-57", "name": "Pikachu ex", "number": "57", "rarity": "Double Rare"},
                   {"id": "sv8-238", "name": "Pikachu ex", "number": "238", "rarity": "Special Illustration Rare"},
                   {"id": "sv8-219", "name": "Pikachu ex", "number": "219", "rarity": "Ultra Rare"}]
        pick = card_pictures.picture_for
        self.assertEqual(pick({"name": "Pikachu ex", "nth": 3, "of": 4}, pikachu)["id"], "sv8-238")
        self.assertEqual(pick({"name": "Pikachu ex", "nth": 1, "of": 4}, pikachu)["id"], "sv8-57")
        # Cardmarket lists more printings than the data (a stamped promo, added later): the place still holds.
        self.assertEqual(pick({"name": "Pikachu ex", "nth": 3, "of": 6}, pikachu)["id"], "sv8-238")
        # It lists fewer, or the place is past the data's: the rarest, where a Special Illustration Rare comes before
        # the gold Hyper Rare whatever their numbers.
        self.assertEqual(pick({"name": "Pikachu ex", "nth": 2, "of": 2}, pikachu)["id"], "sv8-238")
        self.assertEqual(pick({"name": "Pikachu ex", "nth": 5, "of": 6}, pikachu)["id"], "sv8-238")
        self.assertEqual(pick({"name": "Pikachu ex"}, pikachu)["id"], "sv8-238")   # kept before places were
        self.assertIsNone(pick({"name": "Raichu ex", "nth": 1, "of": 1}, pikachu))
        # Rarities it does not know: the later number, as a set's special printings are numbered last, and those
        # with letters (a gallery's TG12) after the plain ones.
        odd = [{"id": "c-2", "name": "Mew", "number": "210", "rarity": "Something Newer"},
               {"id": "c-3", "name": "Mew", "number": "TG12", "rarity": "Something Else"},
               {"id": "c-1", "name": "Mew", "number": "12", "rarity": "Something New"}]
        self.assertEqual(pick({"name": "Mew"}, odd)["id"], "c-3")
        self.assertEqual(pick({"name": "Mew", "nth": 2, "of": 3}, odd)["id"], "c-2")

    def test_cardmarket_says_which_printing_each_chase_card_is(self):
        from .tests_top_cards import BLACK_BOLT, files

        make_set(self.game, name="Scarlet & Violet—Black Bolt", slug="black-bolt", code="BLK")
        cardmarket.import_game(self.game, files())
        cards = {chase["name"]: chase for chase in CardmarketTopCards.objects.get(pk=BLACK_BOLT).cards}
        # Zekrom ex is two of the set's singles, the first the dearer (428.20 against 30.00).
        self.assertEqual((cards["Zekrom ex"]["nth"], cards["Zekrom ex"]["of"]), (1, 2))
        self.assertEqual((cards["Victini"]["nth"], cards["Victini"]["of"]), (1, 1))
        # The set kept in setUp is from before places were kept: while it is there, the prices are read afresh first.
        self.assertTrue(card_pictures.unplaced())
        CardmarketTopCards.objects.filter(pk=5000).delete()
        self.assertFalse(card_pictures.unplaced())

    def test_a_cards_id_is_made_safe_for_a_files_name(self):
        self.assertEqual(card_pictures.picture_path("sv8pt5-161"), "cards/sv8pt5-161.webp")
        self.assertEqual(card_pictures.picture_path("swsh12pt5gg-GG35"), "cards/swsh12pt5gg-gg35.webp")
        self.assertEqual(card_pictures.picture_path("ex10-?"), "cards/ex10-_3f.webp")
        self.assertEqual(card_pictures.picture_path("../../etc/passwd"), "cards/_2e_2e_2f_2e_2e_2fetc_2fpasswd.webp")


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
        WorkerState.objects.create(pk=1, cards_pictures={"at": (early() - timedelta(days=1)).isoformat(), "waiting": 0,
                                                         "v": card_pictures.VERSION})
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

    def test_pictures_last_looked_for_in_an_older_way_are_looked_for_again_at_once(self):
        # The update that changed where the card lists come from: no waiting an hour for the next try.
        WorkerState.objects.create(pk=1, cards_started_at=self.MORNING, cards_prices_done_at=self.MORNING,
                                   cards_pictures={"at": self.MORNING.isoformat(), "waiting": 0, "v": 1})
        self.clock.advance(minutes=5)
        # The prices first: how pictures are found may change which sets' cards are kept.
        self.assertEqual([line.split(":")[0] for line in self.look()], ["Card prices", "Chase card pictures"])
        self.assertEqual(self.state().cards_pictures["v"], card_pictures.VERSION)
        self.clock.advance(minutes=5)
        self.assertEqual(self.look(), [])

    def test_chase_cards_kept_before_they_said_which_printing_have_the_prices_read_first(self):
        game = make_game()
        CardmarketTopCards.objects.create(expansion_id=1, game=game, day=date(2026, 12, 2),
                                          cards=[{"name": "Kept before", "trend": "1.00"}])
        WorkerState.objects.create(pk=1, cards_started_at=self.MORNING, cards_prices_done_at=self.MORNING)
        self.clock.advance(minutes=5)
        self.assertEqual(len(self.look()), 2)   # the prices, then the pictures
        self.assertEqual(len(self.price_runs), 1)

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
                                   cards_pictures={"at": self.MORNING.isoformat(), "waiting": 0,
                                                   "v": card_pictures.VERSION})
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
                                   cards_pictures={"at": now.isoformat(), "waiting": 0, "v": card_pictures.VERSION})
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

    def test_how_many_chase_cards_are_blank_in_each_game(self):
        """The owner, 3 Dec 2026, of a Digimon card opened blank: "Need to know how many blanks we have"."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        pokemon = make_game()
        digimon = make_game(name="Digimon Card Game", slug="digimon")
        magic = make_game(name="Magic: The Gathering", slug="magic-the-gathering")
        (Path(folder.name) / "cards").mkdir()
        (Path(folder.name) / "cards" / "sv8pt5-161.webp").write_bytes(b"picture")
        today = date(2026, 12, 3)
        CardmarketTopCards.objects.create(expansion_id=1, game=pokemon, day=today, singles=180, cards=[
            {"name": "Umbreon ex", "trend": "900.00", "picture": "cards/sv8pt5-161.webp"},
            {"name": "Sylveon ex", "trend": "300.00", "picture": "cards/gone.webp"},   # kept, but its file is not there
            {"name": "Eevee", "trend": "20.00"}])
        CardmarketTopCards.objects.create(expansion_id=2, game=digimon, day=today, singles=120, cards=[
            {"name": "Rubeusdramon (BT27-018)", "trend": "4.90"}, {"name": "Omnimon (BT27-086)", "trend": "30.00"}])
        CardmarketTopCards.objects.create(expansion_id=3, game=digimon, day=today, singles=90, cards=[
            {"name": "Gallantmon (BT26-015)", "trend": "9.00"}])
        CardmarketTopCards.objects.create(expansion_id=4, game=magic, day=today, singles=300, cards=[])
        with override_settings(MEDIA_ROOT=folder.name):
            self.assertEqual(card_pictures.standing(), [
                {"game": "Digimon Card Game", "sets": 2, "cards": 3, "pictured": 0, "blank": 3},
                {"game": "Pokémon", "sets": 1, "cards": 3, "pictured": 1, "blank": 2}])
            with self.assertNumQueries(1):
                card_pictures.standing()
            page = self.client.get(self.change)
        self.assertContains(page, "Every game: 6 chase cards in 3 sets. 1 have a picture and 5 are blank.")
        self.assertContains(page, "Blank, by game: Digimon Card Game 3 of 3; Pokémon 2 of 3.")
        # With no chase cards kept yet, nothing is said of them.
        CardmarketTopCards.objects.all().delete()
        self.assertNotContains(self.client.get(self.change), "Every game:")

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
        self.assertIn('<a class="chase-deck__stack" href="#chase-cards" aria-label="See the 2 chase cards"', intro)
        self.assertIn('<div id="chase-cards"><dt>Chase cards</dt>', html)
        # The small picture for the cards in front; the large one only when a card is opened.
        self.assertIn('src="/media/cards/sv8pt5-161-s.webp"', intro)
        self.assertIn('data-picture="/media/cards/sv8pt5-161.webp"', intro)
        self.assertIn('data-detail="No. 161 · Special Illustration Rare"', intro)
        # A card with no picture is not in the deck, so none opens as a name on a plain card (the owner, 3 Dec 2026,
        # of a Digimon card opened that way, chose "Hide the deck, keep the list"); the list in Details has it.
        self.assertEqual(intro.count("data-chase-card"), 2)
        self.assertNotIn("chase-card--plain", intro)
        self.assertNotIn('data-name="Eevee"', intro)
        details = html[html.index('<div id="chase-cards">'):]
        self.assertIn("Eevee", details[:details.index("</dd>")])
        self.assertIn('<span class="chase-card__price num">£', intro)
        # The price is Cardmarket's for a single card: never green, never a price we compare.
        self.assertNotIn("price--best", intro)
        self.assertIn("No pack is sure to hold any of them.", intro)
        self.assertIn('data-of="{n} of {total}"', intro)

    def test_a_sets_banner_carries_the_deck_and_each_page_loads_its_script_only_with_one(self):
        """The owner, 9 Dec 2026, of the room beside a set's name: "Chase cards could go here". He chose the deck in
        the set's banner, from a tablet up; a phone keeps the list at the foot, which the deck links to."""
        from django.core.cache import cache

        from catalogue.models import SiteLook
        from web import look

        SiteLook.objects.update_or_create(pk=1, defaults={"compact": True})
        cache.clear()
        self.addCleanup(cache.clear)   # the switch is read from the cache: never left on for the tests after
        look.remember()
        html = self.client.get(self.set.get_absolute_url()).content.decode()
        head = html[html.index('<header class="cx-sethead">'):html.index("</header>", html.index('<header class="cx-sethead">'))]
        self.assertLess(head.index('<h1 class="cx-sethead__title">'), head.index("data-chase-deck"))
        self.assertIn('<a class="chase-deck__stack" href="#chase-cards" aria-label="See the 2 chase cards"', head)
        self.assertIn('<section class="cx-section" id="chase-cards" aria-labelledby="top-cards-title">', html)
        self.assertIn("js/chase.js", html)
        self.assertIn("js/chase.js", self.page())   # the product page's deck, from the same file
        from django.contrib.staticfiles import finders

        with open(finders.find("css/site.css"), encoding="utf-8") as handle:
            css = handle.read()
        self.assertIn(".cx-sethead .chase-deck { display: none; }", css)                       # a phone: the list
        self.assertIn("  .cx-sethead .chase-deck { display: grid; grid-column: auto; grid-row: auto; position: static;", css)
        CardmarketTopCards.objects.all().delete()
        cache.clear()
        look.remember()
        html = self.client.get(self.set.get_absolute_url()).content.decode()
        self.assertNotIn("data-chase-deck", html)
        self.assertNotIn("js/chase.js", html)
        self.assertNotIn("js/chase.js", self.page())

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

    def test_a_set_with_no_pictures_has_no_deck_and_keeps_its_list(self):
        """Every game but Pokémon until its pictures are found: the cards and their prices are still in Details."""
        CardmarketTopCards.objects.filter(pk=5000).update(cards=[
            {"name": "Rubeusdramon (BT27-018)", "trend": "4.90"}, {"name": "Omnimon (BT27-086)", "trend": "30.00"}])
        html = self.page()
        self.assertNotIn("data-chase-deck", html)
        self.assertIn('<div class="product-intro">', html)
        details = html[html.index('<div id="chase-cards">'):]
        details = details[:details.index("</dd>")]
        self.assertIn("Rubeusdramon (BT27-018)", details)
        self.assertIn("Rubeusdramon (BT27-018) £4.16", details)   # €4.90 at 0.85

    def test_the_script_swipes_by_transform_and_honours_less_motion(self):
        from django.contrib.staticfiles import finders

        with open(finders.find("js/chase.js"), encoding="utf-8") as handle:
            script = handle.read()
        deck = script[script.index("// The set's chase cards as a small deck"):]
        self.assertIn('front.style.transform = `translateX(${across}px) rotate(${across / TURN}deg)`', deck)
        self.assertIn("if (reduce.matches) return;", deck)
        self.assertIn('area.addEventListener("dragstart"', deck)
        with open(finders.find("css/site.css"), encoding="utf-8") as handle:
            css = handle.read()
        self.assertIn(".chase-card.is-dragging { transition: none; }", css)
        self.assertIn("@media (prefers-reduced-motion: reduce) {\n  .chase-card, .chase-view__frame { transition: none; }", css)


class OtherLanguageTests(PictureCase):
    """Japanese, Chinese and Korean products. The owner, 2 Dec 2026, of a Korean 151 pack with no chase cards: "Does
    it not do it for Korean cards then?" Cardmarket lists no Korean cards at all; he chose the Japanese set's cards
    with their pictures and no prices for Korean products, and the English printing's picture for the others."""

    JAPANESE = 5328   # Cardmarket's set for the Japanese version, reached through a matched product

    def setUp(self):
        super().setUp()
        from django.core.cache import cache

        from .models import CardmarketMatch, CardmarketProduct
        from .testing import make_listing, make_product, make_retailer

        cache.clear()
        self.addCleanup(cache.clear)
        ExchangeRate.objects.create(date=date(2026, 12, 2), gbp_per_eur="0.85")
        CardmarketTopCards.objects.create(expansion_id=self.JAPANESE, game=self.game, day=date(2026, 12, 2), cards=[
            {"name": "Umbreon ex", "trend": "200.00", "nth": 2, "of": 2},
            {"name": "Sylveon ex", "trend": "100.00", "nth": 1, "of": 1}])
        shop = make_retailer("Harbour Games")
        self.japanese = make_product(self.set, name="Terastal Festival ex Japanese Booster Box", slug="tf-ja",
                                     product_type="booster_box")
        self.korean = make_product(self.set, name="Terastal Festival ex Korean Booster Box", slug="tf-ko",
                                   product_type="booster_box")
        for product in (self.japanese, self.korean):
            make_listing(product, shop, price="60.00")
        theirs = CardmarketProduct.objects.create(pk=900, game=self.game, name="Terastal Festival ex Booster Box",
                                                  category_id=53, category="Pokémon Display",
                                                  expansion_id=self.JAPANESE, seen_at=timezone.now())
        CardmarketMatch.objects.create(product=self.japanese, cardmarket=theirs, status=CardmarketMatch.Status.MATCHED)
        self.assertEqual((self.japanese.language, self.korean.language), ("ja", "ko"))

    def page(self, product):
        return self.client.get(product.get_absolute_url()).content.decode()

    def test_another_languages_cards_get_the_english_printings_picture(self):
        done = self.run_pictures()
        self.assertEqual(done.sets, 2)
        cards = CardmarketTopCards.objects.get(pk=self.JAPANESE).cards
        # The English set holding its names (Prismatic Evolutions), and of its two Umbreon ex the second, as
        # Cardmarket's order places it. No number or rarity is kept: they would be the English card's.
        self.assertEqual(cards[0], {"name": "Umbreon ex", "trend": "200.00", "nth": 2, "of": 2,
                                    "picture": "cards/sv8pt5-161.webp", "english": True})
        self.assertEqual(cards[1]["picture"], "cards/sv8pt5-55.webp")
        # Our own English set's cards are not marked so, and keep their number.
        ours = CardmarketTopCards.objects.get(pk=5000).cards[0]
        self.assertEqual((ours.get("english"), ours["number"]), (None, "161"))

    def test_every_sets_cards_are_read_to_find_the_twin(self):
        api = Api()
        self.run_pictures(api)
        self.assertTrue(any(url.endswith("/cards/en/me6.json") for url in api.asked))   # no set of ours

    def test_no_english_set_stands_out_no_picture(self):
        twin = card_pictures.english_twin
        sets = [PokemonCardSet(pk="a", cards=[{"name": "Pikachu"}, {"name": "Mew"}]),
                PokemonCardSet(pk="b", cards=[{"name": "Pikachu"}, {"name": "Mew"}, {"name": "Eevee"}]),
                PokemonCardSet(pk="c", cards=[{"name": "Pikachu"}])]
        names = card_pictures.card_names(sets)
        row = CardmarketTopCards(cards=[{"name": "Pikachu"}, {"name": "Mew"}, {"name": "Eevee"}])
        self.assertEqual(twin(row, sets, names).pk, "b")
        # Two sets hold as many of its names: a guess could show another card of the same name.
        row.cards = [{"name": "Pikachu"}, {"name": "Mew"}]
        self.assertIsNone(twin(row, sets, names))
        # Fewer than seven in ten of its names in any one set.
        row.cards = [{"name": "Pikachu"}, {"name": "Snorlax"}, {"name": "Ditto"}]
        self.assertIsNone(twin(row, sets, names))

    def test_a_set_shared_out_between_english_sets_finds_each_card_in_its_own(self):
        """Primordial Arts - Overgrow is Battle Styles and Chilling Reign (the owner, 25 Dec 2026)."""
        def held(pk, released, *names, name=""):
            return PokemonCardSet(pk=pk, name=name or pk, release_date=released, cards=[{"name": each} for each in names])

        reign = held("reign", date(2021, 6, 18), "Celebi V", "Blissey V", "Phoebe")
        styles = held("styles", date(2021, 3, 19), "Tyranitar V", "Phoebe")
        promos = held("promos", date(2021, 1, 1), "Celebi V", "Tyranitar V", "Venusaur VMAX", "Phoebe", name="Black Star Promos")
        later = held("later", date(2025, 1, 1), "Celebi V", "Blissey V", "Phoebe", "Snorlax V")
        sets = [promos, styles, reign, later]
        names = card_pictures.card_names(sets)
        row = CardmarketTopCards(cards=[{"name": each} for each in
                                        ("Tyranitar V", "Celebi V", "Blissey V", "Phoebe", "Venusaur VMAX")])
        family = [each.pk for each in card_pictures.english_family(row, sets, names)]
        self.assertEqual(family[0], "reign")
        self.assertEqual(family[-1], "promos")       # a promo's picture only where no set has the card
        self.assertIn("styles", family)
        self.assertNotIn("later", family)            # the same names years on are other cards
        row.cards = [{"name": "Phoebe"}, {"name": "Unknown"}]
        self.assertEqual(card_pictures.english_family(row, sets, names), [])

    def test_a_japanese_product_shows_its_own_prices_and_says_the_pictures_are_english(self):
        self.run_pictures()
        html = self.page(self.japanese)
        self.assertIn('data-chase-deck', html)
        self.assertIn('<span class="chase-card__price num">£170.00</span>', html)   # €200 at 0.85: the Japanese card's
        self.assertIn('src="/media/cards/sv8pt5-161-s.webp"', html)
        self.assertIn("Pictures show each card&#x27;s English printing.", html)
        self.assertIn("What each card sells for on its own on Cardmarket", html)
        self.assertNotIn('data-detail="No.', html)   # the English card's number is not a Japanese card's

    def test_a_korean_product_shows_the_japanese_sets_cards_with_no_prices(self):
        self.run_pictures()
        cards, row, priced = cardmarket.chase_cards_for(self.korean)
        self.assertEqual((row.pk, priced), (self.JAPANESE, False))   # by the words that name the set, in both names
        self.assertEqual([(card["name"], card["price"]) for card in cards], [("Umbreon ex", None), ("Sylveon ex", None)])
        html = self.page(self.korean)
        deck = html[html.index("data-chase-deck"):html.index("</dialog>")]
        self.assertIn('src="/media/cards/sv8pt5-161-s.webp"', deck)
        self.assertNotIn("£", deck)                      # no price on a card, a pill or the open card
        self.assertNotIn("chase-card__price", deck)
        self.assertIn('data-price=""', deck)
        self.assertIn("We have no prices for Korean cards.", deck)
        details = html[html.index('<div id="chase-cards">'):]
        details = details[:details.index("</div>")]
        self.assertIn("Umbreon ex<span aria-hidden", details)
        self.assertNotIn("£", details)
        # Rip is given none of it: the Japanese card's price is not a Korean card's.
        self.assertEqual(cardmarket.top_cards_for(self.korean), ([], None))

    def test_a_korean_product_with_no_japanese_twin_shows_nothing(self):
        from .testing import make_listing, make_product, make_retailer

        other = make_product(self.set, name="Mask of Change Korean Booster Box", slug="moc-ko", product_type="booster_box")
        make_listing(other, make_retailer("Kestrel Cards"), price="40.00")
        self.assertEqual(cardmarket.chase_cards_for(other), ([], None, False))
        self.assertNotIn("data-chase-deck", self.page(other))

    def test_the_words_that_name_a_set(self):
        named = cardmarket.set_words
        self.assertEqual(named("151 Korean Booster Pack", "pokemon"), (frozenset({"151"}), frozenset()))
        self.assertEqual(named("Pokémon Card 151 sv2a Japanese Booster Box", "pokemon"),
                         (frozenset({"151"}), frozenset({"sv2a"})))
        self.assertEqual(named("Scarlet & Violet Black Bolt Japanese Booster Pack", "pokemon")[0],
                         named("Black Bolt Korean Booster Box", "pokemon")[0])

    def test_the_script_hides_an_empty_price(self):
        from django.contrib.staticfiles import finders

        with open(finders.find("js/chase.js"), encoding="utf-8") as handle:
            self.assertIn('words("price").hidden = card.dataset.price === "";', handle.read())

    def test_an_unmatched_japanese_product_has_its_matched_siblings_cards_with_prices(self):
        # The live site, 2 Dec 2026: of three Japanese 151 products only the booster box was matched to Cardmarket's,
        # so the pack and the unwrapped box of the same set showed no chase cards.
        from .testing import make_listing, make_product, make_retailer

        pack = make_product(self.set, name="Terastal Festival ex sv8a No Shrink Japanese Booster Pack", slug="tf-ja-pack",
                            product_type="booster_pack")
        make_listing(pack, make_retailer("Kestrel Cards"), price="6.00")
        cards, row = cardmarket.top_cards_for(pack)
        self.assertEqual(row.pk, self.JAPANESE)
        self.assertEqual(cards[0]["price"], Decimal("170.00"))   # the Japanese card's own price
        self.assertEqual(cardmarket.chase_cards_for(pack)[2], True)

    def test_which_names_are_one_set(self):
        def same(mine, theirs):
            return cardmarket.same_set(cardmarket.set_words(mine, "pokemon"), cardmarket.set_words(theirs, "pokemon"))

        box = "Scarlet & Violet 151 (sv2a) Japanese Booster Box"
        self.assertTrue(same("151 Korean Booster Pack", box))
        self.assertTrue(same("151 sv2a No Shrink Japanese Booster Box", box))
        self.assertTrue(same("Abyss Eye (Pitch Black) Booster Box Korean", "Abyss Eye M5 Japanese Booster Box"))
        self.assertTrue(same("Abyss Eye M5 Korean Booster Box (30 Booster Packs)", "Abyss Eye M5 Japanese Booster Box"))
        self.assertTrue(same("30th Celebration Booster Pack (Korean)", "30th Celebration m6a Japanese Booster Box"))
        self.assertFalse(same("Black Bolt Korean Booster Box", "White Flare Japanese Booster Box"))
        self.assertFalse(same("151 Korean Booster Pack", "Terastal Festival ex sv8a Japanese Booster Box"))
        self.assertFalse(same("Korean Booster Box", "Japanese Booster Box"))   # no word names a set: never the same
