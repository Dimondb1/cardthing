"""The owner's deep test, 15 Dec 2026, "P1 money wrong": each fault here showed a shopper a wrong figure. One test a
fault, named for what he saw."""

from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from catalogue.importers import Offer, apply_offers
from catalogue.models import Listing
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import rip_list

D = Decimal


class UnderALimitTests(TestCase):
    """ "ETBs under £50 includes £49.95 plus delivery, over £50 delivered." """

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set = make_set(make_game())
        self.shop = make_retailer("Harbour Games", delivery_cost=D("3.99"))
        self.unknown = make_retailer("Quiet Cards", delivery_cost=None)

    def etb(self, name, shop, price, delivery, known=True):
        product = make_product(self.set, name=name, slug=name.lower().replace(" ", "-"))
        make_listing(product, shop, price=price, delivery=delivery, delivery_known=known)
        return product

    def test_under_fifty_means_fifty_delivered_and_known(self):
        within = self.etb("Within Elite Trainer Box", self.shop, "45.00", "3.99")
        over = self.etb("Over Elite Trainer Box", self.shop, "49.00", "3.99")             # 52.99 delivered
        plus = self.etb("Plus Delivery Elite Trainer Box", self.unknown, "49.95", "0.00", known=False)
        page = self.client.get(reverse("web:search"), {"type": "elite_trainer_box", "max": "50"})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, within.name)
        self.assertNotContains(page, over.name)
        self.assertNotContains(page, plus.name)       # £49.95 plus delivery is not known to be under £50


class RipLimitTests(TestCase):
    """ "Ask Rip cheapest booster box under £100 becomes £50 to £100 bucket, excludes under £50, cheapest shown
    £50.44 while £37.99 exists." """

    def test_a_limit_is_never_also_a_band(self):
        found = {"wanted": True, "type": "booster_box", "game": "", "set": "", "language": "", "sort": "price",
                 "price": "50-100", "max_price": 100, "rip": False, "in_stock": True}
        browse = rip_list.read_browse(found, {"pokemon"})
        self.assertEqual((browse["price"], browse["max_price"]), ("", 100))
        self.assertEqual(rip_list.filters_of(browse), {"sort": "price", "max": "100", "in_stock": "1"})
        # A range the shopper named, with no limit said, is still a band.
        browse = rip_list.read_browse({**found, "max_price": 0, "price": "25-50"}, {"pokemon"})
        self.assertEqual((browse["price"], browse["max_price"]), ("25-50", 0))

    def test_rip_is_told_a_limit_is_not_a_band(self):
        self.assertIn('"Under £100", "up to £50" and "cheapest under £20" are never a band', rip_list.SYSTEM_PROMPT)
        self.assertIn('With a "max_price", "price" is "".', rip_list.SYSTEM_PROMPT)
        self.assertNotIn("the band that holds the most they want to pay", rip_list.SYSTEM_PROMPT)


class MultiBuyTests(TestCase):
    """ "Buy 3+/6+ variants" listed as the price of one."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set = make_set(make_game())
        self.shop = make_retailer("Kirton Games", delivery_cost=D("3.99"))
        self.etb = make_product(self.set, name="Destined Rivals Elite Trainer Box")
        self.page = "https://kirton.example/products/destined-rivals-etb"

    def offer(self, label, variant, price):
        return Offer(title=f"Pokemon TCG Destined Rivals Elite Trainer Box ({label})", url=f"{self.page}?variant={variant}",
                     price=D(price), variant=label)

    def test_a_multi_buy_variant_never_prices_the_listing(self):
        # A shop has one listing a product: before, whichever variant was read last priced it, the "Buy 3+" one too.
        listing = make_listing(self.etb, self.shop, price="32.95", url=f"{self.page}?variant=3",
                               title="Destined Rivals Elite Trainer Box (Buy 3+)")
        apply_offers(self.shop, [self.offer("Buy 1", 1, "39.95"), self.offer("Buy 3+", 3, "32.95"),
                                 self.offer("Buy 6+", 6, "31.95")], complete=False)
        [now] = Listing.objects.filter(retailer=self.shop)
        self.assertEqual((now.price, now.url), (D("39.95"), f"{self.page}?variant=1"))
        self.assertEqual(now.product_id, listing.product_id)

    def test_a_listing_made_from_a_multi_buy_variant_goes_when_the_page_has_no_price_for_one(self):
        make_listing(self.etb, self.shop, price="32.95", url=f"{self.page}?variant=3",
                     title="Destined Rivals Elite Trainer Box (Buy 3+)")
        apply_offers(self.shop, [self.offer("Buy 3+", 3, "32.95"), self.offer("Buy 6+", 6, "31.95")], complete=False)
        self.assertFalse(Listing.objects.filter(retailer=self.shop).exists())   # it was never the price of one


class TrackPriceFieldTests(TestCase):
    """ "Track price accepts -5, 0, 999999999 targets." The server refused them; the box now does too."""

    def test_the_price_box_refuses_what_the_server_refuses(self):
        import re

        from web.views import track_price

        template = open("web/templates/web/includes/track_form.html").read()
        pattern = re.search(r'pattern="([^"]+)"', template).group(1)
        self.assertIn("title=\"{% copy 'alerts.track.price_invalid' %}\"", template)
        for typed in ["-5", "0", "0.49", "999999999", "5000.01", "abc", ""]:
            self.assertIsNone(re.fullmatch(pattern, typed), typed)
            self.assertIsNone(track_price(typed), typed)
        self.assertIsNone(re.fullmatch(pattern, "6.505"))     # pence only
        for typed in ["0.50", ".5", "6.50", "45", "999.99", "1000", "4999.5", "5000", "5000.00"]:
            self.assertIsNotNone(re.fullmatch(pattern, typed), typed)
            self.assertIsNotNone(track_price(typed), typed)
        self.assertIn(f'pattern="{pattern}"', open("web/templates/web/alerts_manage.html").read())


class SwipeRankTests(TestCase):
    """ "Swipe ranking #1 £34.96, #2 £32.95, not cheapest first." The first is the cheapest in stock; the second was a
    cheaper pre-order, shown in red with nothing to say so."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.product = make_product(make_set(make_game()))
        self.first = make_retailer("Harbour Games")
        self.other = make_retailer("Kestrel Cards")
        make_listing(self.product, self.first, price="34.96")

    def second(self):
        [card] = self.client.get(reverse("web:deck_api")).json()["cards"]
        return card["price"], card["second"]

    def test_a_cheaper_pre_order_in_second_place_says_it_is_one(self):
        make_listing(self.product, self.other, price="32.95", availability=Listing.Availability.PREORDER)
        self.assertEqual(self.second(), ("£34.96", {"retailer": "Kestrel Cards", "price": "£32.95", "more": False,
                                                    "state": "Pre-order"}))

    def test_a_dearer_shop_in_stock_is_red_and_needs_no_word(self):
        make_listing(self.product, self.other, price="36.50")
        self.assertEqual(self.second(), ("£34.96", {"retailer": "Kestrel Cards", "price": "£36.50", "more": True,
                                                    "state": ""}))

    def test_the_deck_draws_the_word_and_keeps_red_for_dearer(self):
        script = open("web/static/js/deck.js").read()
        self.assertIn('"rank__price" + (c.second.more ? " rank__price--more" : "")', script)
        self.assertIn('(c.second.state ? c.second.state + " " : "") + c.second.price', script)


class PerCardTests(TestCase):
    """ "Cheapest per card shows £/pack not £/card, £2.83 ranked before £2.71, plus delivery item claimed delivered."
    The order was right by the card; the rows showed the price a pack, which orders differently."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.set = make_set(make_game())
        self.shop = make_retailer("Harbour Games")
        self.unknown = make_retailer("Quiet Cards", delivery_cost=None)

    def box(self, name, shop, price, cards, known=True):
        product = make_product(self.set, name=name, slug=name.lower().replace(" ", "-"), product_type="booster_box",
                               packs=36, cards_per_pack=cards)
        make_listing(product, shop, price=price, delivery_known=known)
        return product

    def test_a_list_by_the_card_shows_each_price_a_card_and_ranks_delivered_prices_only(self):
        fewer = self.box("Ten Card Booster Box", self.shop, "97.56", 10)      # £2.71 a pack, 27p a card
        more = self.box("Twelve Card Booster Box", self.shop, "101.88", 12)   # £2.83 a pack, 24p a card
        plus = self.box("Plus Delivery Booster Box", self.unknown, "36.00", 10, known=False)   # 10p a card, if delivered
        page = self.client.get(reverse("web:search"), {"sort": "card"})
        text = page.content.decode()
        self.assertLess(text.index(more.name), text.index(fewer.name))    # the cheaper a card first, dearer a pack
        self.assertLess(text.index(fewer.name), text.index(plus.name))    # a price before delivery is not ranked
        self.assertContains(page, "24p a card")
        self.assertContains(page, "27p a card")
        self.assertNotContains(page, "10p a card")
        # The Cheapest per card page and the home page's row rank the same way.
        page = self.client.get(reverse("web:per_card"))
        text = page.content.decode()
        self.assertLess(text.index(more.name), text.index(fewer.name))
        self.assertLess(text.index(fewer.name), text.index(plus.name))
        self.assertNotContains(page, "10p a card")
        # In the compact look the rows say it too, without Best for ripping switched on.
        from catalogue.models import SiteLook
        from web import look

        SiteLook.objects.update_or_create(pk=1, defaults={"feed_home": True, "compact": True})
        look.remember()
        page = self.client.get(reverse("web:search"), {"sort": "card"})
        self.assertContains(page, '<span class="crow__meta crow__meta--card">24p a card</span>')
        self.assertContains(page, '<span class="crow__meta crow__meta--card">27p a card</span>')
        self.assertNotContains(page, "10p a card")


class CategoryPageTests(TestCase):
    """ "Category page state wrong. /games/pokemon/booster-boxes/ All highlighted not Booster boxes, first results
    unsorted." The tiles were never told the kind in the page's address, and nothing named the list's order."""

    def setUp(self):
        from catalogue.models import SiteLook
        from web import feed, look

        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        self.set = make_set(self.game)
        shop = make_retailer("Harbour Games")
        for kind, name in (("booster_box", "Delta Reign Booster Box"), ("booster_pack", "Delta Reign Booster Pack")):
            product = make_product(self.set, name=name, slug=name.lower().replace(" ", "-"), product_type=kind,
                                   image_url="https://shop.example/picture.png")
            make_listing(product, shop, price="99.00")
        SiteLook.objects.update_or_create(pk=1, defaults={"feed_home": True, "compact": True})
        look.remember()
        feed.tile_picks(fresh=True)

    def test_the_kind_in_the_address_is_the_tile_marked(self):
        import re

        from web import type_pages

        page = self.client.get(type_pages.url_for(self.game, "booster_box"))
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        marked = re.findall(r'class="feed-tile__link" href="[^"]*" data-browse-link aria-current="page">.*?'
                            r'feed-tile__label">([^<]*)<', html, re.S)
        self.assertEqual(marked, ["Booster boxes"])
        self.assertNotIn("feed-hint--cx-types", html)        # no "Pick a type" on a page that has one
        # The order is named on the folded Sort and filter button of a list long enough to have one
        # (web.tests_hub_layout.FilterTests).


class TaxonomyTests(TestCase):
    """ "English Pokemon booster packs under £10 included Japanese Battle Partners pack and Tournament Folios." """

    def test_a_folio_is_a_binder_and_never_a_booster_pack(self):
        from catalogue import classify

        for title in ("Pokemon Tournament Folios 3 Pack - Charizard, Blastoise & Venusaur (Series 1)",
                      "Pokemon Tournament Folio", "Pokemon Binders 2 Pack", "Pokemon Portfolios 4 Pack"):
            self.assertIsNone(classify.classify(title), title)
            self.assertTrue(classify.NOT_SEALED.search(title), title)
        # A pack is still a pack.
        found = classify.classify("Pokemon Surging Sparks Booster Pack")
        self.assertEqual(found.product_type, "booster_pack")

    def test_a_japanese_only_set_is_japanese_however_its_kind_is_joined_on(self):
        from catalogue import languages

        for title in ("Battle Partners Booster Pack", "Battle Partners - Booster Pack",
                      "Pokemon TCG: Battle Partners: Booster Pack", "Battle Partners (Booster Pack)",
                      "Battle Partners Pokemon Card Game Booster Pack", "Wild Force - Booster Box",
                      "Infinity Zone Booster Boxes"):
            self.assertEqual(languages.language_of(title, "pokemon"), "ja", title)
        # The names English uses for other things stay English, and so does another game's.
        for title in ("Pokemon TCG Battle Partners Deluxe Battle Deck", "N's Zoroark ex Battle Partners Deck",
                      "Journey Together Booster Pack", "Battle Partners"):
            self.assertEqual(languages.language_of(title, "pokemon"), "", title)
        self.assertEqual(languages.language_of("Battle Partners - Booster Pack", "one-piece"), "")
