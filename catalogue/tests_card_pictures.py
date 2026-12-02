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

from . import card_pictures, cardmarket, worker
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

    def __init__(self, failures=0):
        self.failures = failures
        self.asked = []

    def __call__(self, url):
        self.asked.append(url)
        if self.failures:
            self.failures -= 1
            raise cardmarket.CardmarketError("HTTP Error 502")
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

    def run_pictures(self, api=None):
        return card_pictures.run(read=api or Api(), sleep=self.waits.append)


class PictureTests(PictureCase):
    def test_each_chase_card_gets_its_dearest_printings_picture_saved_here(self):
        done = self.run_pictures()
        self.assertEqual((done.sets, done.matched, done.missing, done.saved), (1, 2, 1, 2))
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

    def test_the_api_is_tried_again_when_it_fails(self):
        done = self.run_pictures(Api(failures=3))
        self.assertEqual(done.matched, 2)
        self.assertEqual(self.waits, [card_pictures.WAIT_SECONDS] * 3)

    def test_the_api_down_keeps_the_pictures_found_before(self):
        self.run_pictures()
        api = Api(failures=100)
        done = self.run_pictures(api)
        self.assertTrue(done.errors)
        self.assertEqual(CardmarketTopCards.objects.get(pk=5000).cards[0]["picture"], "cards/sv8pt5-161.webp")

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


class FakeRun:
    """Stands in for the card prices read's process (worker.CardsRun)."""

    def __init__(self, code=None, output=""):
        self.code, self.text, self.stopped = code, output, False

    def poll(self):
        return self.code

    def stop(self):
        self.stopped = True

    def output(self):
        return self.text


class ReaderTests(TestCase):
    MORNING = timezone.make_aware(datetime(2026, 12, 3, 7, 0))

    def setUp(self):
        self.clock = FakeClock(self.MORNING)
        self.runs = []

    def spawn(self):
        run = FakeRun()
        self.runs.append(run)
        return run

    def reader(self):
        return worker.Worker(clock=self.clock, sleep=self.clock.sleep, cards=self.spawn)

    def test_the_morning_read_starts_once_a_day_from_6_44(self):
        early = FakeClock(timezone.make_aware(datetime(2026, 12, 3, 6, 30)))
        reader = worker.Worker(clock=early, cards=self.spawn)
        reader.keep_cards(early())
        self.assertEqual(self.runs, [])
        reader = self.reader()
        reader.keep_cards(self.clock())
        self.assertEqual(len(self.runs), 1)
        self.assertEqual(WorkerState.objects.get(pk=1).cards_since, self.clock())
        self.runs[0].code, self.runs[0].text = 0, "Rate...\nChase card pictures: 9 of 10 cards in 1 sets.\nDone: 1 games."
        self.clock.advance(minutes=4)
        reader.keep_cards(self.clock())
        state = WorkerState.objects.get(pk=1)
        self.assertIsNone(state.cards_since)
        self.assertEqual(state.cards_note, "Chase card pictures: 9 of 10 cards in 1 sets. Done: 1 games.")
        self.clock.advance(hours=3)
        reader.keep_cards(self.clock())
        self.assertEqual(len(self.runs), 1)   # once a day

    def test_off_no_morning_read_but_read_now_still_works(self):
        CrawlerSettings.objects.create(pk=1, cards_daily=False)
        reader = self.reader()
        reader.keep_cards(self.clock())
        self.assertEqual(self.runs, [])
        CrawlerSettings.objects.filter(pk=1).update(cards_asked_at=self.clock())
        self.clock.advance(seconds=20)   # the settings are read again every 15 seconds
        reader.keep_cards(self.clock())
        self.assertEqual(len(self.runs), 1)

    def test_stop_ends_a_read_that_is_running(self):
        reader = self.reader()
        reader.keep_cards(self.clock())
        self.clock.advance(minutes=1)
        CrawlerSettings.objects.update_or_create(pk=1, defaults={"cards_stop_at": self.clock()})
        self.clock.advance(seconds=20)
        reader.keep_cards(self.clock())
        self.assertTrue(self.runs[0].stopped)
        self.assertIn("as asked", WorkerState.objects.get(pk=1).cards_note)

    def test_a_read_past_its_limit_is_ended(self):
        reader = self.reader()
        reader.keep_cards(self.clock())
        self.clock.advance(minutes=41)
        reader.keep_cards(self.clock())
        self.assertTrue(self.runs[0].stopped)
        self.assertIn("past its limit", WorkerState.objects.get(pk=1).cards_note)

    def test_it_waits_while_new_jobs_are_held(self):
        reader = self.reader()
        reader.held_since = self.clock()
        reader.keep_cards(self.clock())
        self.assertEqual(self.runs, [])

    def test_a_read_cut_short_by_a_restart_reads_again(self):
        WorkerState.objects.create(pk=1, cards_since=self.clock(), cards_started_at=self.clock())
        self.reader().begin()
        state = WorkerState.objects.get(pk=1)
        self.assertEqual((state.cards_since, state.cards_started_at), (None, None))
        self.assertIn("cut short", state.cards_note)

    def test_an_error_says_so(self):
        self.assertEqual(worker.cards_note("Traceback...\nOSError: disk full", 1),
                         "It ended with an error (OSError: disk full).")

    def test_cron_no_longer_reads_cardmarket(self):
        from django.conf import settings

        crontab = (Path(settings.BASE_DIR) / "deploy" / "crontab").read_text()
        self.assertNotIn("import_cardmarket", crontab)
        self.assertIn("cards=worker.spawn_cards", (Path(settings.BASE_DIR) / "catalogue" / "management" / "commands"
                                                   / "run_worker.py").read_text())


class AdminTests(TestCase):
    def setUp(self):
        owner = get_user_model().objects.create_user("owner", password="pw", is_staff=True, is_superuser=True)
        self.client.force_login(owner)
        self.change = reverse("admin:catalogue_crawlersettings_change", args=[1])
        self.cards = reverse("admin:catalogue_crawlersettings_cards")

    def test_read_now_and_stop(self):
        page = self.client.get(self.change)
        self.assertContains(page, "Read card prices every morning")
        self.assertContains(page, 'form="cards-form" name="action" value="read"')
        self.assertContains(page, f'<form id="cards-form" method="post" action="{self.cards}">')
        self.assertEqual(self.client.get(self.cards).status_code, 405)
        response = self.client.post(self.cards, {"action": "read"}, follow=True)
        self.assertContains(response, "starts reading card prices within 15 seconds")
        self.assertIsNotNone(CrawlerSettings.objects.get(pk=1).cards_asked_at)
        self.assertContains(response, "Read card prices now was tapped")
        now = timezone.now()
        WorkerState.objects.create(pk=1, heartbeat_at=now, cards_since=now, cards_started_at=now)
        page = self.client.get(self.change)
        self.assertContains(page, "Reading now, since")
        self.assertContains(page, 'form="cards-form" name="action" value="stop"')
        self.client.post(self.cards, {"action": "stop"})
        self.assertIsNotNone(CrawlerSettings.objects.get(pk=1).cards_stop_at)

    def test_the_last_read_is_shown(self):
        now = timezone.now()
        WorkerState.objects.create(pk=1, heartbeat_at=now, cards_finished_at=now,
                                   cards_note="Done: 4 games read, 9,120 sealed prices, chase cards for 214 sets.")
        self.assertContains(self.client.get(self.change), "chase cards for 214 sets")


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
