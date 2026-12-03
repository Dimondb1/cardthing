"""Pictures for the other games' chase cards (catalogue/card_sources.py). The owner, 3 Dec 2026, of a Digimon card that
opened as a name on a plain card: "Need to know how many blanks we have and then work out how can fill them"; he chose
the free sources and asked "could we scrape the rest"."""

import io
import json
import tempfile
import zipfile
from datetime import date, datetime, timedelta, timezone as utc
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import card_pictures, card_prices, card_sources, cardmarket
from .models import CardmarketTopCards, CrawlerSettings, WorkerState
from .testing import make_game
from .tests_card_pictures import png, refused

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=utc.utc)
PICTURE = png(600, 840)


def packed(cards):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as made:
        made.writestr("allCards.json", json.dumps({"cards": cards}))
    return out.getvalue()


class Web:
    """Stands in for the sources: what each address answers. An address not listed answers 404, as a source does
    for a card it does not have; one in ``down`` answers that status instead. ``asked`` is every address asked."""

    def __init__(self, answers=None, down=None):
        self.answers = dict(answers or {})
        self.down = dict(down or {})
        self.asked = []

    def __call__(self, url):
        self.asked.append(url)
        for word, status in self.down.items():
            if word in url:
                raise refused(status)
        if url not in self.answers:
            raise refused("HTTP 404")
        answer = self.answers[url]
        return answer if isinstance(answer, bytes) else json.dumps(answer).encode()


class SourceCase(TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.media = Path(folder.name)
        moved = override_settings(MEDIA_ROOT=str(self.media))
        moved.enable()
        self.addCleanup(moved.disable)
        self.games = {}

    def row(self, slug, cards, expansion=7000):
        game = self.games.get(slug) or make_game(name=slug.replace("-", " ").title(), slug=slug)
        self.games[slug] = game
        return CardmarketTopCards.objects.create(expansion_id=expansion, game=game, day=date(2026, 12, 3), singles=120,
                                                 cards=cards)

    def go(self, web, **kwargs):
        kwargs.setdefault("now", NOW)
        return card_sources.run(read=web, sleep=lambda seconds: None, **kwargs)

    def cards(self, expansion=7000):
        return CardmarketTopCards.objects.get(pk=expansion).cards

    def kept(self, name):
        return (self.media / "cards" / f"{name}.webp").exists() and (self.media / "cards" / f"{name}-s.webp").exists()


class EachSourceTests(SourceCase):
    def test_magic_is_found_by_cardmarkets_own_number_for_the_printing(self):
        self.row("magic-the-gathering", [
            {"name": "Sire of Seven Deaths", "trend": "40.00", "id": 796513, "nth": 2, "of": 3},
            {"name": "Delver of Secrets", "trend": "9.00", "id": 5001, "nth": 1, "of": 1},     # two faces
            {"name": "Not on Scryfall", "trend": "8.00", "id": 5002, "nth": 1, "of": 1},
            {"name": "Elsewhere", "trend": "7.00", "id": 5003, "nth": 1, "of": 1}])
        web = Web({
            "https://api.scryfall.com/cards/cardmarket/796513": {
                "name": "Sire of Seven Deaths", "collector_number": "1", "rarity": "mythic",
                "image_uris": {"normal": "https://cards.scryfall.io/normal/a.jpg", "large": "https://cards.scryfall.io/large/a.jpg"}},
            "https://api.scryfall.com/cards/cardmarket/5001": {
                "name": "Delver of Secrets // Insectile Aberration", "collector_number": "51", "rarity": "uncommon",
                "card_faces": [{"image_uris": {"large": "https://cards.scryfall.io/large/front.jpg"}},
                               {"image_uris": {"large": "https://cards.scryfall.io/large/back.jpg"}}]},
            # A picture's address comes from outside: one that is not on the source's own host is not fetched.
            "https://api.scryfall.com/cards/cardmarket/5003": {"image_uris": {"large": "https://example.com/elsewhere.jpg"}},
            "https://cards.scryfall.io/large/a.jpg": PICTURE, "https://cards.scryfall.io/large/front.jpg": PICTURE})
        done, = self.go(web)
        self.assertEqual((done.game, done.label, done.sets, done.matched, done.missing, done.waiting, done.saved),
                         ("magic-the-gathering", "Scryfall", 1, 2, 2, 0, 2))
        first, second, third, fourth = self.cards()
        self.assertEqual((first["picture"], first["number"], first["rarity"]), ("cards/mtg-796513.webp", "1", "Mythic"))
        self.assertEqual(second["picture"], "cards/mtg-5001.webp")   # the front face
        self.assertTrue(self.kept("mtg-796513") and self.kept("mtg-5001"))
        # Not at the source: marked as looked for, with nothing saved, and nothing asked of another host.
        self.assertEqual(third["sought"], "1:2026-12-03")
        self.assertNotIn("picture", third)
        self.assertEqual(fourth["sought"], "1:2026-12-03")
        self.assertNotIn("https://example.com/elsewhere.jpg", web.asked)
        self.assertEqual(done.line(), "Chase card pictures, magic-the-gathering (Scryfall): 2 of 4 cards in 1 sets, 2 new.")

    def test_magic_cards_kept_before_they_carried_a_number_wait_for_the_prices(self):
        self.row("magic-the-gathering", [{"name": "Sire of Seven Deaths", "trend": "40.00", "nth": 1, "of": 1}])
        self.assertTrue(card_sources.needs_ids())
        web = Web()
        done, = self.go(web)
        self.assertEqual((done.matched, done.missing, done.waiting), (0, 0, 1))
        self.assertEqual(web.asked, [])
        self.assertNotIn("sought", self.cards()[0])
        self.assertIn("have not been read since", done.said)
        CardmarketTopCards.objects.filter(pk=7000).update(cards=[{"name": "Sire of Seven Deaths", "id": 1}])
        self.assertFalse(card_sources.needs_ids())

    def test_yu_gi_oh_is_found_by_name(self):
        self.row("yu-gi-oh", [{"name": "Dark Magician", "trend": "20.00", "id": 1, "nth": 2, "of": 5},
                              {"name": 'Return Journey to the Light ""Zenet""', "trend": "5.00", "id": 2, "nth": 1, "of": 1}])
        web = Web({
            "https://db.ygoprodeck.com/api/v7/cardinfo.php?name=Dark%20Magician": {"data": [{
                "id": 46986414, "name": "Dark Magician",
                "card_images": [{"image_url": "https://images.ygoprodeck.com/images/cards/46986414.jpg"},
                                {"image_url": "https://images.ygoprodeck.com/images/cards/46986415.jpg"}]}]},
            "https://images.ygoprodeck.com/images/cards/46986414.jpg": PICTURE},
            down={"Zenet": "HTTP 400"})   # its way of saying no card has that name
        done, = self.go(web)
        self.assertEqual((done.matched, done.missing, done.saved), (1, 1, 1))
        self.assertEqual(self.cards()[0]["picture"], "cards/ygo-46986414.webp")   # its first picture, the art it is known by
        self.assertEqual(self.cards()[1]["sought"], "1:2026-12-03")

    def test_one_piece_is_found_by_its_code_at_its_place_among_the_printings(self):
        self.row("one-piece", [
            {"name": "Monkey.D.Luffy (OP17-079)", "trend": "600.00", "id": 1, "nth": 3, "of": 3},
            {"name": "Law & Bepo (ST24-004)", "trend": "60.00", "id": 2, "nth": 1, "of": 1},
            {"name": "Monkey.D.Luffy (P-001)", "trend": "30.00", "id": 3, "nth": 1, "of": 4},
            # The API's newest set comes weeks after the cards: the publisher's own card list has them.
            {"name": "Saint Gunko (OP18-065)", "trend": "20.00", "id": 4, "nth": 3, "of": 3},
            {"name": "Nico Robin (OP18-031)", "trend": "15.00", "id": 5, "nth": 2, "of": 2},
            {"name": "Don!! Card", "trend": "5.00", "id": 6, "nth": 1, "of": 1}])
        api = "https://optcgapi.com/media/static/Card_Images"
        official = "https://en.onepiece-cardgame.com/images/cardlist/card"
        web = Web({
            "https://optcgapi.com/api/sets/card/OP17-079/": [
                {"card_name": "Monkey.D.Luffy", "card_image": f"{api}/OP17-079.jpg", "card_image_id": "OP17-079", "rarity": "L"},
                {"card_name": "Monkey.D.Luffy (Parallel)", "card_image": f"{api}/OP17-079_p1.jpg", "card_image_id": "OP17-079_p1", "rarity": "L"},
                {"card_name": "Monkey.D.Luffy (Manga)", "card_image": f"{api}/OP17-079_p2.jpg", "card_image_id": "OP17-079_p2", "rarity": "L"}],
            "https://optcgapi.com/api/decks/card/ST24-004/": [
                {"card_name": "Law & Bepo", "card_image": f"{api}/ST24-004.jpg", "card_image_id": "ST24-004", "rarity": "SR"}],
            "https://optcgapi.com/api/promos/card/P-001/": [
                {"card_name": "Monkey.D.Luffy (Alternate Art)", "card_image": f"{api}/Luffy_Alternate_Art_img.jpg",
                 "card_image_id": "Luffy_Alternate_Art_img", "rarity": "P"}],
            f"{api}/OP17-079_p2.jpg": PICTURE, f"{api}/ST24-004.jpg": PICTURE, f"{api}/Luffy_Alternate_Art_img.jpg": PICTURE,
            f"{official}/OP18-065_p2.png": PICTURE,
            f"{official}/OP18-031.png": PICTURE})   # its alternate art has no file: the plain card stands in
        done, = self.go(web)
        self.assertEqual((done.matched, done.missing, done.waiting, done.saved), (5, 1, 0, 5))
        luffy, bepo, promo, gunko, robin, don = self.cards()
        self.assertEqual((luffy["picture"], luffy["number"], luffy["rarity"]), ("cards/op-op17-079_5fp2.webp", "OP17-079", "L"))
        self.assertEqual(bepo["picture"], "cards/op-st24-004.webp")
        self.assertEqual(promo["picture"], "cards/op-luffy_5falternate_5fart_5fimg.webp")
        self.assertEqual(gunko["picture"], "cards/op-op18-065_5fp2.webp")
        self.assertEqual(robin["picture"], "cards/op-op18-031.webp")
        self.assertIn(f"{official}/OP18-031_p1.png", web.asked)
        # A card with no code in its name is not asked about anywhere.
        self.assertEqual(don["sought"], "1:2026-12-03")
        self.assertFalse([url for url in web.asked if "Don" in url])

    def test_digimon_is_the_publishers_own_picture_file_by_code(self):
        self.row("digimon", [
            {"name": "Rubeusdramon (BT27-018)", "trend": "5.00", "id": 1, "nth": 1, "of": 2},
            {"name": "Jesmon (X Antibody) / Ultimate Seibaken (BT27-016)", "trend": "30.00", "id": 2, "nth": 2, "of": 3},
            {"name": "Gallantmon (EX13-015)", "trend": "297.00", "id": 3, "nth": 4, "of": 4},
            {"name": "Hinukamuy Token", "trend": "9.95", "id": 4, "nth": 1, "of": 1}])
        base = "https://world.digimoncard.com/images/cardlist/card"
        web = Web({f"{base}/BT27-018.png": PICTURE, f"{base}/BT27-016_P1.png": PICTURE, f"{base}/EX13-015.png": PICTURE})
        done, = self.go(web)
        self.assertEqual((done.label, done.matched, done.missing, done.saved), ("Digimon's official card list", 3, 1, 3))
        rubeus, jesmon, gallant, token = self.cards()
        self.assertEqual((rubeus["picture"], rubeus["number"]), ("cards/dgm-bt27-018.webp", "BT27-018"))
        self.assertEqual(jesmon["picture"], "cards/dgm-bt27-016_5fp1.webp")   # the second printing: its first alternate art
        # The alternate art's file is not there: the plain card's.
        self.assertEqual(gallant["picture"], "cards/dgm-ex13-015.webp")
        self.assertEqual(web.asked.count(f"{base}/EX13-015_P3.png"), 1)
        self.assertEqual(token["sought"], "1:2026-12-03")
        # Only the publisher's own site is asked: the fan site's pictures are behind a check for automated visitors.
        self.assertTrue(all(url.startswith("https://world.digimoncard.com/") for url in web.asked))

    def test_dragon_ball_is_fusion_world_by_code_and_masters_stays_without(self):
        self.row("dragon-ball", [
            {"name": "Son Goku (FB10-031)", "trend": "9.00", "id": 1, "nth": 1, "of": 1},
            {"name": "Vegito (FB10-041)", "trend": "70.00", "id": 2, "nth": 2, "of": 2},
            {"name": "Son Goku // Son Goku (FB10-001)", "trend": "5.00", "id": 3, "nth": 1, "of": 2},   # a leader: its front
            {"name": "SS Son Goku, Legend", "trend": "4.00", "id": 4, "nth": 1, "of": 2},              # Masters: no code
            {"name": "Energy Marker (E-157)", "trend": "3.00", "id": 5, "nth": 1, "of": 2}])
        base = "https://www.dbs-cardgame.com/fw/images/cards/card/en"
        web = Web({f"{base}/FB10-031.webp": PICTURE, f"{base}/FB10-041_p1.webp": PICTURE, f"{base}/FB10-001_f.webp": PICTURE})
        done, = self.go(web)
        self.assertEqual((done.matched, done.missing, done.saved), (3, 2, 3))
        goku, vegito, leader, masters, marker = self.cards()
        self.assertEqual(goku["picture"], "cards/dbs-fb10-031.webp")
        self.assertEqual(vegito["picture"], "cards/dbs-fb10-041_5fp1.webp")
        self.assertEqual(leader["picture"], "cards/dbs-fb10-001_5ff.webp")
        self.assertEqual((masters["sought"], marker["sought"]), ("1:2026-12-03", "1:2026-12-03"))
        self.assertFalse([url for url in web.asked if "E-157" in url or "Legend" in url])

    def test_lorcana_is_the_printing_in_its_place_in_the_set_that_holds_its_names(self):
        def card(card_set, number, name, rarity):
            return {"setCode": card_set, "number": number, "fullName": name, "rarity": rarity,
                    "images": {"full": f"https://api.lorcana.ravensburger.com/images/en/set{card_set}/{number}.jpg"}}

        self.row("lorcana", [
            {"name": "Scar - Created by the Vine", "trend": "130.00", "id": 1, "nth": 2, "of": 2},
            {"name": "Mushu - Stealthy Dragon", "trend": "6.00", "id": 2, "nth": 1, "of": 1},
            {"name": "Stitch - Rock Star", "trend": "5.00", "id": 3, "nth": 1, "of": 1},      # in another set of the file
            {"name": "A Card Nobody Has", "trend": "4.00", "id": 4, "nth": 1, "of": 1}])
        image = "https://api.lorcana.ravensburger.com/images/en"
        web = Web({
            "https://lorcanajson.org/files/current/en/allCards.json.zip": packed([
                card("13", 243, "Scar - Created by the Vine", "Enchanted"), card("13", 76, "Scar - Created by the Vine", "Legendary"),
                card("13", 12, "Mushu - Stealthy Dragon", "Special"), card("2", 23, "Stitch - Rock Star", "Super Rare"),
                card("1", 2, "Mushu - Stealthy Dragon", "Rare"),
                {"setCode": "13", "number": 9, "fullName": "No Picture", "images": {"full": "http://example.com/x.jpg"}}]),
            f"{image}/set13/243.jpg": PICTURE, f"{image}/set13/12.jpg": PICTURE, f"{image}/set2/23.jpg": PICTURE})
        done, = self.go(web)
        self.assertEqual((done.matched, done.missing, done.saved), (3, 1, 3))
        scar, mushu, stitch, nobody = self.cards()
        # The second of the set's two Scars by number: the Enchanted one, which is the dear one.
        self.assertEqual((scar["picture"], scar["number"], scar["rarity"]), ("cards/lor-13-243.webp", "243", "Enchanted"))
        self.assertEqual(mushu["picture"], "cards/lor-13-12.webp")   # the list's own set's, not the other set's Mushu
        self.assertEqual(stitch["picture"], "cards/lor-2-23.webp")
        self.assertEqual(nobody["sought"], "1:2026-12-03")
        self.assertEqual(web.asked.count("https://lorcanajson.org/files/current/en/allCards.json.zip"), 1)

    def test_star_wars_is_a_sets_cards_a_file_with_the_foils_left_out(self):
        self.row("star-wars-unlimited", [
            {"name": "Darth Vader, Commanding the First Legion", "trend": "30.00", "id": 1, "nth": 2, "of": 2},
            {"name": "Yoda, A Disturbing Puzzle", "trend": "20.00", "id": 2, "nth": 1, "of": 1}])
        art = "https://cdn.swu-db.com/images/cards/SOR"
        web = Web({
            "https://api.swu-db.com/sets": [{"setId": "SOR", "fullName": "Spark of Rebellion"}, {"setId": "../x"}],
            "https://api.swu-db.com/cards/SOR": {"data": [
                {"Set": "SOR", "Number": "087", "Name": "Darth Vader", "Subtitle": "Commanding the First Legion",
                 "VariantType": "Normal", "Rarity": "Legendary", "FrontArt": f"{art}/087.png"},
                {"Set": "SOR", "Number": "087F", "Name": "Darth Vader", "Subtitle": "Commanding the First Legion",
                 "VariantType": "Foil", "Rarity": "Legendary", "FrontArt": f"{art}/087F.png"},
                {"Set": "SOR", "Number": "351", "Name": "Darth Vader", "Subtitle": "Commanding the First Legion",
                 "VariantType": "Hyperspace", "Rarity": "Legendary", "FrontArt": f"{art}/351.png"},
                {"Set": "SOR", "Number": "045", "Name": "Yoda", "Subtitle": "A Disturbing Puzzle", "VariantType": "Normal",
                 "Rarity": "Legendary", "FrontArt": f"{art}/045.png"}]},
            f"{art}/351.png": PICTURE, f"{art}/045.png": PICTURE})
        done, = self.go(web)
        self.assertEqual((done.matched, done.saved), (2, 2))
        vader, yoda = self.cards()
        self.assertEqual((vader["picture"], vader["number"]), ("cards/swu-sor-351.webp", "351"))   # the Hyperspace one
        self.assertEqual(yoda["picture"], "cards/swu-sor-045.webp")
        self.assertFalse([url for url in web.asked if "../x" in url])   # a set's id goes into an address

    def test_riftbound_is_every_card_over_its_pages(self):
        self.row("riftbound", [{"name": "Vi, Piltover Enforcer", "trend": "200.00", "id": 1, "nth": 2, "of": 2},
                               {"name": "Blade of the Exile", "trend": "40.00", "id": 2, "nth": 1, "of": 1}])
        art = "https://cmsassets.rgpub.io/sanity/images"

        def card(name, number, key, rarity="Rare"):
            return {"name": name, "collector_number": number, "riftbound_id": key, "set": {"set_id": "UNL"},
                    "classification": {"rarity": rarity}, "media": {"image_url": f"{art}/{key}.png"}}

        web = Web({
            "https://api.riftcodex.com/cards?size=100&page=1": {"pages": 2, "items": [card("Vi - Piltover Enforcer", 119, "unl-119")]},
            "https://api.riftcodex.com/cards?size=100&page=2": {"pages": 2, "items": [
                card("Vi - Piltover Enforcer (Signature)", 229, "unl-229", "Epic")]},
            f"{art}/unl-229.png": PICTURE})
        done, = self.go(web)
        self.assertEqual((done.matched, done.missing, done.saved), (1, 1, 1))
        vi, blade = self.cards()
        self.assertEqual((vi["picture"], vi["number"], vi["rarity"]), ("cards/rb-unl-229.webp", "229", "Epic"))
        self.assertEqual(blade["sought"], "1:2026-12-03")   # a set the source does not have yet
        self.assertEqual(len([url for url in web.asked if "riftcodex" in url]), 2)

    def test_every_game_with_a_source_has_one_and_pokemon_is_not_among_them(self):
        self.assertEqual(sorted(card_sources.GAMES), sorted(set(cardmarket.GAMES) - {"pokemon", "flesh-and-blood"}))
        for source in card_sources.SOURCES:
            self.assertTrue(source.hosts and source.label and 0 < source.pause <= 1 and 100 <= source.most <= 700, source)


class OtherLanguageTests(SourceCase):
    """Every source holds English printings: a product in another language says so, as Pokémon's do."""

    def test_a_japanese_products_pictures_are_said_to_be_the_english_printing(self):
        from django.core.cache import cache

        from .models import CardmarketMatch, CardmarketProduct, ExchangeRate
        from .testing import make_listing, make_product, make_retailer, make_set

        cache.clear()
        self.addCleanup(cache.clear)
        ExchangeRate.objects.create(date=date(2026, 12, 3), gbp_per_eur="0.85")
        self.row("one-piece", [{"name": "Monkey.D.Luffy (OP17-079)", "trend": "600.00", "id": 1, "nth": 1, "of": 1}])
        self.go(Web({"https://optcgapi.com/api/sets/card/OP17-079/": [{
            "card_name": "Monkey.D.Luffy", "card_image": "https://optcgapi.com/media/static/Card_Images/OP17-079.jpg",
            "card_image_id": "OP17-079", "rarity": "L"}],
            "https://optcgapi.com/media/static/Card_Images/OP17-079.jpg": PICTURE}))
        game = self.games["one-piece"]
        its_set = make_set(game, name="Emperors in the New World", slug="op17", cardmarket_expansion=7000)
        shop = make_retailer("Harbour Games")
        pages = {}
        for slug, name in (("op17-en", "Emperors in the New World Booster Box"),
                           ("op17-ja", "Emperors in the New World Japanese Booster Box")):
            product = make_product(its_set, name=name, slug=slug, product_type="booster_box")
            make_listing(product, shop, price="90.00")
            theirs = CardmarketProduct.objects.create(pk=900 + len(pages), game=game, name=name, category_id=53,
                                                      category="One Piece Display", expansion_id=7000, seen_at=timezone.now())
            CardmarketMatch.objects.create(product=product, cardmarket=theirs, status=CardmarketMatch.Status.MATCHED)
            pages[product.language] = self.client.get(product.get_absolute_url()).content.decode()
        self.assertEqual(sorted(pages), ["", "ja"])
        for page in pages.values():
            self.assertIn('src="/media/cards/op-op17-079-s.webp"', page)
        self.assertIn("Pictures show each card&#x27;s English printing.", pages["ja"])
        self.assertNotIn("English printing", pages[""])


class RunTests(SourceCase):
    BASE = "https://world.digimoncard.com/images/cardlist/card"

    def digimon(self, count=3, expansion=7000):
        return self.row("digimon", [{"name": f"Card {n} (BT27-{n:03d})", "trend": "5.00", "id": n, "nth": 1, "of": 1}
                                    for n in range(1, count + 1)], expansion)

    def all_there(self, count=3):
        return Web({f"{self.BASE}/BT27-{n:03d}.png": PICTURE for n in range(1, count + 1)})

    def test_a_picture_is_saved_once_and_a_card_not_found_is_not_asked_about_again_for_a_week(self):
        self.digimon()
        web = Web({f"{self.BASE}/BT27-001.png": PICTURE})
        done, = self.go(web)
        self.assertEqual((done.matched, done.missing, done.waiting, done.saved), (1, 2, 0, 1))
        # The next hour: nothing is asked of the source at all.
        again = Web({f"{self.BASE}/BT27-001.png": PICTURE})
        done, = self.go(again, now=NOW + timedelta(hours=1))
        self.assertEqual((done.matched, done.missing, done.saved, again.asked), (1, 2, 0, []))
        # A week on the two it did not have are asked about again, and one has come.
        later = Web({f"{self.BASE}/BT27-002.png": PICTURE})
        done, = self.go(later, now=NOW + timedelta(days=7))
        self.assertEqual((done.matched, done.missing, done.saved), (2, 1, 1))
        self.assertEqual(later.asked, [f"{self.BASE}/BT27-002.png", f"{self.BASE}/BT27-003.png"])
        self.assertNotIn("sought", self.cards()[1])
        # And at once when the way they are found changes.
        with mock.patch.object(card_sources, "VERSION", 2):
            newer = Web()
            self.go(newer, now=NOW + timedelta(days=7, hours=1))
        self.assertEqual(newer.asked, [f"{self.BASE}/BT27-003.png"])

    def test_at_most_a_sources_share_a_run_and_the_newest_sets_first(self):
        self.digimon(3, expansion=7000)
        self.row("digimon", [{"name": "Newest (BT28-001)", "trend": "9.00", "id": 9, "nth": 1, "of": 1}], expansion=7100)
        web = self.all_there()
        web.answers[f"{self.BASE}/BT28-001.png"] = PICTURE
        with mock.patch.object(card_sources.DigimonOfficial, "most", 2):
            done, = self.go(web)
        self.assertEqual((done.sets, done.matched, done.waiting, done.saved), (2, 2, 2, 2))
        self.assertEqual(web.asked, [f"{self.BASE}/BT28-001.png", f"{self.BASE}/BT27-001.png"])
        self.assertEqual(done.line(), "Chase card pictures, digimon (Digimon's official card list): 2 of 4 cards in 2 sets, "
                                      "2 new; 2 still to fetch.")
        # The rest the next run.
        done, = self.go(web)
        self.assertEqual((done.matched, done.waiting), (4, 0))

    def test_a_source_that_refuses_us_is_left_alone_for_the_rest_of_the_run(self):
        self.row("yu-gi-oh", [{"name": f"Monster {n}", "trend": "5.00", "id": n, "nth": 1, "of": 1} for n in range(4)])
        web = Web(down={"ygoprodeck": "HTTP 429"})
        done, = self.go(web)
        self.assertEqual((done.matched, done.missing, done.waiting), (0, 0, 4))
        self.assertEqual(len(web.asked), 1)
        self.assertEqual(done.said, "YGOPRODeck refused us (HTTP 429), so it was asked no more this run.")
        self.assertTrue(all("sought" not in card for card in self.cards()))   # they wait: nothing says it has none

    def test_a_source_that_is_down_is_left_alone_after_a_few_tries_and_its_cards_wait(self):
        self.row("yu-gi-oh", [{"name": f"Monster {n}", "trend": "5.00", "id": n, "nth": 1, "of": 1} for n in range(8)])
        web = Web(down={"ygoprodeck": "HTTP 502"})
        done, = self.go(web)
        self.assertEqual((done.waiting, len(web.asked)), (8, card_sources.DOWN_AFTER))
        self.assertIn("could not be read 4 times running (HTTP 502)", done.said)

    def test_pictures_that_will_not_download_stop_the_run_for_that_game_and_wait(self):
        self.digimon(8)
        web = self.all_there(8)
        web.down = {"world.digimoncard.com": "HTTP 503"}
        done, = self.go(web)
        self.assertEqual((done.matched, done.missing, done.waiting), (0, 0, 8))
        self.assertEqual(len(web.asked), card_pictures.PICTURES_DOWN_AFTER)
        self.assertIn("HTTP 503", done.said)

    def test_a_list_that_cannot_be_read_leaves_the_games_cards_waiting(self):
        self.row("lorcana", [{"name": "Stitch - Rock Star", "trend": "5.00", "id": 1, "nth": 1, "of": 1}])
        done, = self.go(Web(down={"lorcanajson": "HTTP 500"}))
        self.assertEqual((done.matched, done.missing, done.waiting), (0, 0, 1))
        self.assertIn("LorcanaJSON could not be read (HTTP 500)", done.said)
        # Something that is not its file: the same.
        done, = self.go(Web({"https://lorcanajson.org/files/current/en/allCards.json.zip": b"not a zip"}))
        self.assertEqual((done.waiting, done.said), (1, "LorcanaJSON's file could not be read."))

    def test_stop_and_the_runs_time_end_it_with_the_rest_waiting(self):
        self.digimon(3)
        web = self.all_there()
        done, = self.go(web, stop=lambda: len(web.asked) >= 1)
        self.assertEqual((done.matched, done.waiting), (1, 2))
        clock = iter([NOW, NOW, NOW + timedelta(minutes=40)] + [NOW + timedelta(minutes=40)] * 20)
        done, = self.go(web, until=NOW + timedelta(minutes=35), clock=lambda: next(clock))
        self.assertEqual((done.matched, done.waiting), (2, 1))
        # Already past the time: nothing is asked, not even a list.
        self.row("lorcana", [{"name": "Stitch - Rock Star", "trend": "5.00", "id": 1, "nth": 1, "of": 1}], expansion=7200)
        late = Web()
        results = self.go(late, until=NOW, clock=lambda: NOW + timedelta(minutes=1))
        self.assertEqual(late.asked, [])
        self.assertEqual({done.game: done.waiting for done in results}, {"lorcana": 1, "digimon": 1})

    def test_a_game_with_no_chase_cards_is_not_asked_about_and_pokemon_is_left_to_its_own(self):
        self.row("pokemon", [{"name": "Umbreon ex", "trend": "900.00", "id": 1, "nth": 1, "of": 1}])
        web = Web()
        self.assertEqual(self.go(web), [])
        self.assertEqual(web.asked, [])

    def test_a_request_says_who_asks_and_what_it_accepts(self):
        with mock.patch("urllib.request.urlopen") as opened:
            opened.return_value.__enter__.return_value.read.return_value = b"{}"
            self.assertEqual(card_sources.fetch("https://api.scryfall.com/cards/cardmarket/1"), b"{}")
        request = opened.call_args[0][0]
        self.assertEqual(request.get_header("User-agent"), cardmarket.USER_AGENT)
        self.assertIn("application/json", request.get_header("Accept"))


class ScheduleTests(SourceCase):
    """The other games' pictures follow Pokémon's in the card prices read (catalogue/card_prices.py)."""

    def test_they_follow_pokemons_in_the_same_run_and_keep_it_coming_back_while_any_wait(self):
        CrawlerSettings.current()
        calls = []

        def prices(stop=None):
            calls.append("prices")
            return Decimal("0.85"), [], []

        def pokemon(**kwargs):
            calls.append("pokemon")
            return card_pictures.Fetched()

        def others(**kwargs):
            calls.append(("others", kwargs["until"] - kwargs["now"]))
            done = card_sources.Fetched(card_sources.Scryfall)
            done.sets, done.matched, done.waiting, done.saved, done.said = 30, 700, 1060, 700, "Scryfall refused us"
            return [done]

        lines = card_prices.run(now=NOW, clock=lambda: NOW, force=True, prices=prices, pictures=pokemon, others=others)
        self.assertEqual(calls, ["prices", "pokemon", ("others", card_prices.RUN_LIMIT)])
        self.assertIn("Chase card pictures, magic-the-gathering (Scryfall): 700 of 1760 cards in 30 sets, 700 new; "
                      "1060 still to fetch.", lines)
        state = WorkerState.load()
        self.assertEqual(state.cards_pictures["others"], {"saved": 700, "waiting": 1060, "said": "Scryfall refused us"})
        self.assertEqual(state.cards_pictures["waiting"], 0)   # none of Pokémon's wait
        # An hour on the pictures are due again, for the other games' sake alone.
        controls = CrawlerSettings.current()
        self.assertEqual(card_prices.due(controls, state, NOW + timedelta(minutes=59)), (False, False))
        self.assertEqual(card_prices.due(controls, state, NOW + timedelta(hours=1)), (False, True))
        state.cards_pictures["others"]["waiting"] = 0
        self.assertEqual(card_prices.due(controls, state, NOW + timedelta(hours=1)), (False, False))

    def test_magic_cards_without_their_numbers_have_the_prices_read_first(self):
        CrawlerSettings.current()
        now = NOW
        WorkerState.objects.update_or_create(pk=1, defaults={
            "cards_started_at": now - timedelta(hours=2), "cards_prices_done_at": now - timedelta(hours=2),
            "cards_pictures": {"at": (now - timedelta(hours=2)).isoformat(), "v": card_pictures.VERSION - 1}})
        self.row("magic-the-gathering", [{"name": "Sire of Seven Deaths", "trend": "40.00", "nth": 1, "of": 1}])
        calls = []
        card_prices.run(now=now, clock=lambda: now, prices=lambda stop=None: calls.append("prices") or (None, [], []),
                        pictures=lambda **kwargs: calls.append("pokemon") or card_pictures.Fetched(),
                        others=lambda **kwargs: calls.append("others") or [])
        self.assertEqual(calls, ["prices", "pokemon", "others"])

    def test_crawler_settings_says_how_the_other_games_stand(self):
        owner = get_user_model().objects.create_user("owner", password="pw", is_staff=True, is_superuser=True)
        self.client.force_login(owner)
        now = timezone.now()
        WorkerState.objects.create(pk=1, cards_started_at=now, cards_prices_done_at=now, cards_finished_at=now, cards_pictures={
            "at": now.isoformat(), "v": card_pictures.VERSION, "have": 400, "none": 20, "waiting": 0, "tries": 1,
            "others": {"saved": 1240, "waiting": 3100, "said": "YGOPRODeck refused us (HTTP 429), so it was asked no more this run."}})
        page = self.client.get(reverse("admin:catalogue_crawlersettings_change", args=[1]))
        self.assertContains(page, "The other games&#x27; pictures: 1,240 saved in the last run, 3,100 still to fetch. It last "
                                  "said: YGOPRODeck refused us (HTTP 429)")
        WorkerState.objects.filter(pk=1).update(cards_pictures={
            "at": now.isoformat(), "v": card_pictures.VERSION, "have": 400, "others": {"saved": 12, "waiting": 0, "said": ""}})
        page = self.client.get(reverse("admin:catalogue_crawlersettings_change", args=[1]))
        self.assertContains(page, "The other games&#x27; pictures: 12 saved in the last run, none waiting.")

