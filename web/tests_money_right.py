"""The owner's deep test, 15 Dec 2026, "P1 money wrong": each fault here showed a shopper a wrong figure. One test a
fault, named for what he saw."""

import re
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


class PackCeilingTests(TestCase):
    """ "Category says From £43.94 a pack, box price used as pack." A recent set's price a pack is weighed against
    what single packs sell for, from above as well as from below."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_a_recent_sets_pack_is_never_many_times_the_single_packs_band(self):
        from datetime import timedelta

        from django.utils import timezone

        from catalogue import contents

        today = timezone.localdate()
        low = D("5.00")
        new, old = today - timedelta(days=200), today - timedelta(days=365 * 6)
        self.assertIsNone(contents.believable(D("43.94"), low, new))        # a box or a case priced as one pack
        self.assertEqual(contents.believable(D("12.00"), low, new), D("12.00"))   # a dear pack is still a pack
        self.assertEqual(contents.believable(D("43.94"), low, old), D("43.94"))   # long out of print: packs do cost it
        self.assertEqual(contents.believable(D("43.94"), low), D("43.94"))        # no date, nothing to say it is new
        self.assertEqual(contents.believable(D("43.94"), None, new), D("43.94"))  # no band, nothing contradicts it
        self.assertIsNone(contents.believable(D("1.00"), low, new))         # the floor stands as it did

    def test_a_sets_row_passes_over_a_pack_price_the_band_does_not_believe(self):
        from datetime import timedelta

        from django.utils import timezone

        from catalogue.models import TypeBand
        from web import compact

        game = make_game()
        recent = make_set(game, name="Fabled", slug="fabled", release_date=timezone.localdate() - timedelta(days=120))
        shop = make_retailer("Harbour Games")
        wrong = make_product(recent, name="Fabled Booster Pack", slug="fabled-pack", product_type="booster_pack")
        make_listing(wrong, shop, price="43.94")
        TypeBand.objects.create(game=game, product_type="booster_pack", n=20, p10="4.80", median="5.50", p90="9.00",
                                computed_at=timezone.now())
        [row] = compact.set_rows(game)
        self.assertEqual((row["from"], row["pack"]), (D("43.94"), None))
        # A believable pack beside it is the one the row names.
        right = make_product(recent, name="Fabled Sleeved Booster Pack", slug="fabled-sleeved", product_type="booster_pack")
        make_listing(right, shop, price="5.20")
        [row] = compact.set_rows(game)
        self.assertEqual(row["pack"], D("5.20"))


class KindTests(TestCase):
    """ "Lorcana cheapest booster box was Starter Deck Display £18.50. One Piece cheapest booster box was Panini Mega
    Box £25.98." And a set named a collection whose booster box was filed as a collection box."""

    def test_a_display_of_decks_a_makers_box_and_a_collections_booster_box(self):
        from catalogue import classify

        for title, kind in (
            ("Disney Lorcana - Fabled - Starter Deck Display (8 Decks)", "deck"),
            ("Yu-Gi-Oh! Structure Deck Display", "deck"),
            ("One Piece Card Game Starter Deck Display ST-21", "deck"),
            ("Panini One Piece Epic Journey Trading Cards Mega Box", "other"),
            ("Topps Chrome Star Wars 2024 Hobby Box", "other"),
            ("Yu-Gi-Oh! 25th Anniversary Rarity Collection II Booster Box", "booster_box"),
            ("Yu-Gi-Oh! Rarity Collection 2 Booster Pack", "booster_pack"),
            # What must not change.
            ("Pokemon Pikachu Collection with 4 Booster Packs", "collection_box"),
            ("Pokemon Charizard ex Premium Collection", "collection_box"),
            ("Pokemon Surging Sparks Booster Display", "booster_box"),
            ("2025 Topps Chrome Football Hobby Box", "booster_box"),          # Sports cards: the makers' own game
            ("Pokemon Sun & Moon Celestial Storm Leaf Charge Theme Deck", "deck"),
        ):
            found = classify.classify(title)
            self.assertIsNotNone(found, title)
            self.assertEqual(found.product_type, kind, title)

    def test_the_hourly_tidy_refiles_them(self):
        from catalogue import types
        from catalogue.models import Product

        product_set = make_set(make_game())
        display = make_product(product_set, name="Fabled Starter Deck Display 8 Decks", slug="deck-display",
                               product_type="booster_box")
        maker = make_product(product_set, name="Panini Epic Journey Trading Cards Mega Box", slug="mega-box",
                             product_type="booster_box")
        box = make_product(product_set, name="Fabled Booster Box", slug="box", product_type="booster_box")
        self.assertEqual(types.refresh_types(), 2)
        kinds = dict(Product.objects.values_list("pk", "product_type"))
        self.assertEqual((kinds[display.pk], kinds[maker.pk], kinds[box.pk]), ("deck", "other", "booster_box"))
        self.assertEqual(types.refresh_types(), 0)     # and it settles


class BestMatchTests(TestCase):
    """ "Booster box 953 results, first result acrylic display case out of stock. Japanese and Chinese mixed into
    English search." A search's Best match leads with what is in stock and in English; nothing is hidden."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        product_set = make_set(make_game())
        shop = make_retailer("Harbour Games")

        def box(name, stock="in_stock", **extra):
            product = make_product(product_set, name=name, slug=name.lower().replace(" ", "-"),
                                   product_type="booster_box", **extra)
            make_listing(product, shop, price="100.00", availability=stock)
            return product

        self.sold_out = box("Booster Box Of Delta Reign", stock="out_of_stock")   # its name starts with the words
        self.japanese = box("Delta Reign Japanese Booster Box", language="ja")
        self.english = box("Pitch Black Booster Box")

    def names(self, **query):
        import html
        import re

        page = self.client.get(reverse("web:search"), query).content.decode()
        found = re.findall(r'class="card__name"[^>]*>(?:<a[^>]*>)?([^<]+)<', page) or \
            re.findall(r'class="crow__name">([^<]+)<', page)
        return [html.unescape(name) for name in found]

    def test_in_stock_and_english_lead_and_an_exact_name_still_comes_first(self):
        self.assertEqual(self.names(q="booster box"), [self.english.name, self.japanese.name, self.sold_out.name])
        # A language asked for is not put behind English.
        self.assertEqual(self.names(q="booster box", lang="ja"), [self.japanese.name])
        # The product named exactly leads, in stock or not.
        self.assertEqual(self.names(q="Booster Box Of Delta Reign")[0], self.sold_out.name)

    def test_a_shops_stock_leads_one_only_ebay_has_and_one_box_leads_several(self):
        # Part 2 of the site test, 15 Dec 2026: "Search order: OP-09 £318 eBay first, £67.95 lower, bulk x2/x6 mixed."
        from catalogue.models import Retailer

        game = make_game("One Piece", slug="one-piece")
        product_set = make_set(game, name="Emperors in the New World", slug="op-09", code="OP-09")
        ebay = make_retailer("eBay", source_type=Retailer.Source.EBAY)
        shop = make_retailer("Quay Cards")

        def box(name, seller, price):
            product = make_product(product_set, name=name, slug=name.lower().replace(" ", "-"),
                                   product_type="booster_box")
            make_listing(product, seller, price=price)
            return product

        only_ebay = box("OP-09 Booster Box Anniversary", ebay, "318.00")
        several = box("OP-09 Booster Box x6", shop, "400.00")
        single = box("OP-09 Emperors Booster Box", shop, "67.95")
        self.assertEqual(self.names(q="op-09 booster box"), [single.name, several.name, only_ebay.name])

    def test_a_boxs_clear_case_is_an_accessory(self):
        from catalogue import classify

        for title in ("Pokemon Booster Box Acrylic Display", "Pokemon Booster Box Protector",
                      "Pokemon Elite Trainer Box Magnetic Display"):
            self.assertIsNone(classify.classify(title), title)
        kept = classify.classify("Pokemon Cynthia's Garchomp ex Premium Collection Acrylic Standee Sheet")
        self.assertEqual(kept.product_type, "collection_box")


class FreeDeliveryLineTests(TestCase):
    """ "Delivery threshold nudge missing: £29.99 plus £3.99, free over £30, no add £0.01 nudge. £0.01 delivery
    placeholder seen. Free over £100 plus add £10.01 wording implies £100 qualifies, check strict over logic." The
    site's sums count an order of the amount itself as free, so every wording says "or more" and the gap is exact."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.product = make_product(make_set(make_game()), name="Glass Tide Booster Bundle", slug="glass-tide-bundle",
                                    product_type="bundle")
        self.shop = make_retailer("Harbour Games", delivery_cost=Decimal("3.99"), free_delivery_over=Decimal("30.00"))

    def test_a_price_a_penny_short_of_free_delivery_says_so(self):
        listing = make_listing(self.product, self.shop, price="29.99", delivery="3.99")
        self.assertEqual(listing.free_delivery_gap, Decimal("0.01"))
        page = self.client.get(self.product.get_absolute_url())
        self.assertContains(page, "Spend £0.01 more at Harbour Games and delivery is free: it is free on orders of "
                                  "£30.00 or more.")

    def test_no_line_when_delivery_is_free_unknown_or_the_step_is_far(self):
        from catalogue.models import Listing

        at_line = make_listing(self.product, self.shop, price="30.00", delivery="0.00")
        self.assertEqual(self.shop.delivery_for(Decimal("30.00")), Decimal("0.00"))   # the amount itself is free
        self.assertIsNone(at_line.free_delivery_gap)
        far = make_listing(self.product, make_retailer("Quay Cards", delivery_cost=Decimal("3.99"),
                                                       free_delivery_over=Decimal("100.00")), price="29.99", delivery="3.99")
        self.assertIsNone(far.free_delivery_gap)
        unknown = make_listing(self.product, make_retailer("Moor Toys", free_delivery_over=Decimal("30.00")),
                               price="29.99", delivery="0.00", delivery_known=False)
        self.assertIsNone(Listing.objects.select_related("retailer").get(pk=unknown.pk).free_delivery_gap)
        self.assertNotContains(self.client.get(self.product.get_absolute_url()), "and delivery is free")

    def test_a_feeds_penny_of_delivery_is_a_placeholder(self):
        from types import SimpleNamespace

        from catalogue import importers

        self.assertIsNone(importers.stated_delivery(SimpleNamespace(delivery=Decimal("0.01"))))
        self.assertIsNone(importers.stated_delivery(SimpleNamespace(delivery=None)))
        self.assertEqual(importers.stated_delivery(SimpleNamespace(delivery=Decimal("0.00"))), Decimal("0.00"))
        self.assertEqual(importers.stated_delivery(SimpleNamespace(delivery=Decimal("2.95"))), Decimal("2.95"))

    def test_rip_is_given_the_gap_and_told_the_amount_itself_is_free(self):
        from web import askrip

        make_listing(self.product, self.shop, price="29.99", delivery="3.99")
        offer = askrip.facts(self.product)[0]["offers"][0]
        self.assertEqual((offer["free_delivery_on_orders_of_this_or_more"], offer["more_to_spend_here_for_free_delivery"]),
                         ("£30.00", "£0.01"))
        self.assertIn("that amount itself qualifies", askrip.SYSTEM_PROMPT)

    def test_the_watchlist_words_the_line_the_same_way(self):
        from content import service

        self.assertEqual(service.render("list.order.free_over", threshold="£30.00"),
                         "Free delivery on orders of £30.00 or more.")


class SecurityTests(TestCase):
    """The fix list's security section, 15 Dec 2026, with the owner's answers of 16 Dec."""

    def test_security_txt_names_the_contact_and_an_expiry_ahead(self):
        from datetime import datetime, timezone as tz

        page = self.client.get("/.well-known/security.txt")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page["Content-Type"], "text/plain; charset=utf-8")
        lines = dict(line.split(": ", 1) for line in page.content.decode().splitlines())
        self.assertEqual(lines["Contact"], "mailto:info@ripraptor.com")
        self.assertEqual(lines["Canonical"], "http://testserver/.well-known/security.txt")
        expires = datetime.strptime(lines["Expires"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=tz.utc)
        self.assertGreater((expires - datetime.now(tz.utc)).days, 300)

    def test_every_page_says_what_it_may_ask_the_browser_for(self):
        for url in (reverse("web:home"), reverse("web:search"), "/admin/login/"):
            header = self.client.get(url)["Permissions-Policy"]
            self.assertIn("camera=(self), microphone=(self), geolocation=()", header)

    def test_admin_signs_out_after_twelve_hours_unused(self):
        from django.conf import settings

        self.assertEqual(settings.SESSION_COOKIE_AGE, 12 * 60 * 60)
        self.assertTrue(settings.SESSION_SAVE_EVERY_REQUEST)       # counted from the last use, not the sign-in
        self.assertTrue(settings.SESSION_COOKIE_HTTPONLY)
        self.assertEqual(settings.SESSION_COOKIE_SAMESITE, "Lax")

    def test_the_reader_says_where_to_find_us(self):
        from catalogue import importers

        self.assertEqual(importers.USER_AGENT, "RipRaptor price check (+https://ripraptor.com)")


class FourLinksTests(TestCase):
    """The four pages the tester sent on 16 Dec 2026 as examples of faults in the fix list."""

    def test_a_naruto_box_is_never_filed_under_a_shops_own_game(self):
        from catalogue import classify

        # No game's name in the title, so the shop's category decided: Magic's cheapest play booster box at £53.50.
        for title in ("Naruto TCG Konoha Shidai Booster Box", "Naruto Tcg Konoha Shido First Set 2Nd Edition Booster Box",
                      "Boruto Card Game Booster Pack", "Kayou Naruto Tier 4 Wave 5 Booster Box"):
            self.assertIsNone(classify.classify(title, shop_type="Play Booster Box", vendor="Magic: The Gathering",
                                                tags=("Magic The Gathering",), price=53.50), title)
        # Union Arena's Naruto set is a set of a game the site lists.
        kept = classify.classify("Union Arena Naruto Booster Box", price=80)
        self.assertEqual(kept.product_type, "booster_box")

    def test_a_number_in_a_sets_name_is_not_a_count_of_packs(self):
        from catalogue import contents

        # "Rarity Collection 5" read as five packs made one pack £20.67 on Yu-Gi-Oh's page.
        self.assertIsNone(contents.packs_in("Rarity Collection 5 Booster Pack"))
        self.assertIsNone(contents.packs_in("Yu-Gi-Oh! Rarity Collection 5 Booster Packs"))
        # Its box is read as several boxes, so it gives no count rather than a wrong one.
        self.assertIsNone(contents.packs_in("Rarity Collection 5 Booster Box: 24 booster packs"))
        self.assertEqual(contents.packs_in("Booster Box: 24 booster packs"), 24)
        self.assertEqual(contents.packs_in("Bundle of 5 booster packs"), 5)


class WhoRunsItTests(TestCase):
    """The owner's answers of 16 Dec 2026: the company, its contact, the law, and suppliers by what they do."""

    def setUp(self):
        cache.clear()
        self.html = self.client.get(reverse("web:terms")).content.decode()

    def section(self, name):
        """One section of the page: from its heading to the next section's."""
        begin = self.html.index(f'<h2 id="{name}">')
        end = self.html.find('<h2 id="terms-', begin + 1)
        return self.html[begin:end if end > 0 else len(self.html)]

    def test_the_terms_open_with_who_runs_the_site(self):
        who = self.section("terms-who")
        self.assertIn("RipRaptor Ltd", who)
        self.assertIn("company number 17568644", who)
        self.assertIn("info@ripraptor.com", who)
        firsts = [found.start() for found in re.finditer(r'<h2 id="terms-', self.html)]
        self.assertEqual(firsts[0], self.html.index('<h2 id="terms-who">'))

    def test_the_data_section_names_the_controller_the_rights_and_no_supplier(self):
        data = self.section("terms-data")
        self.assertIn("data controller", data)
        self.assertIn("Information Commissioner", data)
        self.assertLess(data.index("data controller"), data.index("ask us what we hold"))
        for name in ("Anthropic", "Claude", "DigitalOcean", "Cloudflare", "Mailgun", "Brevo", "Postmark", "SendGrid"):
            self.assertNotIn(name, data, name)

    def test_the_data_section_says_what_the_footers_badges_pass_on(self):
        # A test of the site, 15 Dec 2026: the footer's directory badges load from other sites, "not mentioned in
        # Your data". They stay on those sites, since each directory checks for its own picture (web/listed_on.py),
        # so the Terms say so. The site passes on its own name alone, never the page (Referrer-Policy).
        data = self.section("terms-data")
        self.assertIn("Each badge is a picture loaded from that directory&#x27;s own site", data)
        self.assertIn("We do not tell it which page you were on.", data)
        self.assertLess(data.index("affiliate network"), data.index("The footer shows badges"))
        with open("ripraptor/settings.py", encoding="utf-8") as source:
            self.assertIn('SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"', source.read())

    def test_the_terms_end_with_the_law_and_the_date_they_took_effect(self):
        law = self.section("terms-law")
        self.assertIn("law of England and Wales", law)
        self.assertIn("Nothing in these terms limits the rights the law gives you as a consumer", law)
        self.assertIn("These terms took effect on 16 December 2026.", law)

    def test_the_legit_answer_names_the_company(self):
        from content.registry import REGISTRY

        self.assertIn("RipRaptor Ltd, a UK registered company (number 17568644)",
                      REGISTRY["about.compare.faq.legit.a"].default)


class PriceOptionTests(TestCase):
    """The owner, 16 Dec 2026, of a set page listing "Booster Bundle (Standard price)", "30th Anniversary Elite Trainer
    Box (Standard price)", "Knock Out Collection ... (Standard price)" and "Eevee 2 Pack Blister (Standard price)",
    each from one shop beside the same product at 16: "Stop this happening". The shop's page offers a price option,
    and its name was glued onto the product's, so no product matched and each made a page of its own."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        from catalogue.models import Game

        self.game = make_game() if not Game.objects.filter(slug="pokemon").exists() else Game.objects.get(slug="pokemon")
        self.set = make_set(self.game, name="30th Celebration")
        self.bundle = make_product(self.set, name="30th Celebration Booster Bundle", product_type="bundle")
        make_listing(self.bundle, make_retailer("Harbour Games"), price="34.71")
        self.shop = make_retailer("Pull House Cards")
        self.page = "https://pullhouse.example/products/30th-celebration-booster-bundle"

    def shopify(self, *variants):
        return {"title": "Pokemon TCG: 30th Celebration Booster Bundle", "handle": "30th-celebration-booster-bundle",
                "product_type": "Pokemon", "variants": [
                    {"id": n, "title": label, "price": price, "available": True} for n, (label, price) in enumerate(variants, 1)]}

    def test_a_standard_price_option_is_the_product_itself(self):
        from catalogue.importers import product_offers

        offers = list(product_offers("https://pullhouse.example", self.shopify(("Standard price", "24.95"))))
        self.assertEqual([o.title for o in offers], ["Pokemon TCG: 30th Celebration Booster Bundle"])
        self.assertEqual(offers[0].variant, "")
        apply_offers(self.shop, offers, complete=False)
        [listing] = Listing.objects.filter(retailer=self.shop)
        self.assertEqual((listing.product_id, listing.price), (self.bundle.pk, D("24.95")))
        self.assertEqual(Listing.objects.filter(retailer=self.shop).count(), 1)
        from catalogue.models import Product

        self.assertFalse(Product.objects.filter(name__icontains="standard price").exists())

    def test_a_members_price_beside_it_prices_nothing(self):
        from catalogue.importers import product_offers

        offers = list(product_offers("https://pullhouse.example", self.shopify(("Standard price", "24.95"),
                                                                                ("Member price", "22.45"))))
        self.assertEqual([o.variant for o in offers], ["Standard price", "Member price"])
        apply_offers(self.shop, offers, complete=False)
        [listing] = Listing.objects.filter(retailer=self.shop)
        self.assertEqual((listing.product_id, listing.price), (self.bundle.pk, D("24.95")))

    def test_a_listing_made_from_a_members_price_goes(self):
        make_listing(self.bundle, self.shop, price="22.45", url=f"{self.page}?variant=2",
                     title="30th Celebration Booster Bundle (Member price)")
        from catalogue.importers import product_offers

        offers = list(product_offers("https://pullhouse.example", self.shopify(("Standard price", "24.95"),
                                                                                ("Member price", "22.45"))))
        apply_offers(self.shop, offers, complete=False)
        self.assertEqual(list(Listing.objects.filter(retailer=self.shop).values_list("price", flat=True)), [D("24.95")])

    def test_the_labels_read_as_meant(self):
        from catalogue.classify import restricted_price_label, standard_price_label, variant_differs

        for label in ("Standard price", "Regular Price", "RRP", "Non-member price", "Full price"):
            self.assertTrue(standard_price_label(label), label)
            self.assertEqual(variant_differs("Booster Bundle", label), "", label)
        for label in ("Member price", "Members Price", "VIP price", "Club price", "Trade price", "Price for members"):
            self.assertTrue(restricted_price_label(label), label)
            self.assertEqual(variant_differs("Booster Bundle", label), "a price only some customers can pay", label)
        # "Standard" alone can be an edition beside a deluxe one: it stays a part of the name.
        self.assertFalse(standard_price_label("Standard"))

    def test_30th_anniversary_is_the_30th_celebration(self):
        from catalogue.importers import product_offers
        from catalogue.matching import match_key
        from catalogue.models import Product

        self.assertEqual(match_key("30th Anniversary Elite Trainer Box", "pokemon"),
                         match_key("30th Celebration Elite Trainer Box", "pokemon"))
        etb = make_product(self.set, name="30th Celebration Elite Trainer Box", slug="30th-celebration-etb")
        make_listing(etb, make_retailer("Quay Cards"), price="49.95")
        product = {"title": "30th Anniversary Elite Trainer Box", "handle": "30th-anniversary-etb", "product_type": "Pokemon",
                   "variants": [{"id": 9, "title": "Standard price", "price": "39.95", "available": True}]}
        apply_offers(self.shop, list(product_offers("https://pullhouse.example", product)), complete=False)
        [listing] = Listing.objects.filter(retailer=self.shop)
        self.assertEqual(listing.product_id, etb.pk)
        self.assertEqual(Product.objects.filter(product_type="elite_trainer_box").count(), 1)

    def test_the_tidy_merges_the_pages_already_made_into_the_product_they_meant(self):
        from io import StringIO

        from django.core.management import call_command

        from catalogue.models import Product

        exact = make_product(self.set, name="30th Celebration Booster Bundle (Standard price)", product_type="bundle")
        loose = make_product(self.set, name="Pokemon TCG 30th Celebration Booster Bundle (Standard price)",
                             product_type="bundle", slug="pokemon-tcg-30th-celebration-booster-bundle-standard-price")
        alone = make_product(self.set, name="Eevee 2 Pack Blister (Standard price)", product_type="booster_pack",
                             slug="eevee-2-pack-blister-standard-price")
        knock = make_product(self.set, name="30th Celebration Knock Out Collection", product_type="collection_box",
                             slug="30th-celebration-knock-out-collection")
        make_listing(knock, make_retailer("Quay Cards"), price="9.99")
        unset = make_product(self.set, name="Knock Out Collection POKÉMON English (Standard price)",
                             product_type="collection_box", slug="knock-out-collection-pokemon-english-standard-price")
        for product, n in ((exact, 1), (loose, 2), (alone, 3), (unset, 4)):
            make_listing(product, self.shop, price="24.95", url=f"{self.page}?variant={n}")
        call_command("tidy_catalogue", stdout=StringIO())
        self.assertFalse(Product.objects.filter(pk__in=[exact.pk, loose.pk], is_active=True).exists())
        # A shop's name without the set it was filed under is matched with the set in front.
        self.assertFalse(Product.objects.filter(pk=unset.pk, is_active=True).exists())
        self.assertTrue(Listing.objects.filter(product=knock, retailer=self.shop).exists())
        # The shop's price is on the bundle (one listing a shop: the two pages were the same product to it).
        self.assertTrue(Listing.objects.filter(product=self.bundle, retailer=self.shop).exists())
        self.assertFalse(Product.objects.filter(is_active=True, name__icontains="standard price").exists())
        # One with no product of its name is renamed, never left carrying the option.
        self.assertEqual(Product.objects.get(pk=alone.pk).name, "Eevee 2 Pack Blister")
