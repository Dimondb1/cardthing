"""What the Deals page, the weekly wrap and Discord put forward, tested with the three listings in the owner's brief
of 5 Dec 2026: "a price can be a 90-day low and still be a bad deal".

- Pokémon GO Team Mystic Special Collection was in Deals at £328.99, its listing flagged High price and its seller
  Caution: no deal list takes a dear price (Above average or High) or a Caution shop's.
- Mega Evolution 3 Pack Blister Golduck led the wrap of 1 Dec with a fall from £87.99 to £29.44 on an RRP of
  £13.99: the wrap keeps the drop and shows today's Price check beside it; the Deals page leaves it out.
- A Newcastle United FC car air freshener reached the Deals page's restocks as a sports card pack: restocks are of
  verified sealed products only, and the rules now refuse an air freshener."""

from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from catalogue import fair_price, offers, pricing
from catalogue.classify import classify
from catalogue.models import DailyLowestPrice, NewPage, Product, Restock, Retailer, WeeklyWrap
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set

from . import weekly
from .views import deals_lists

TEAM_MYSTIC = "Pokémon GO Team Mystic Special Collection"
GOLDUCK = "Mega Evolution 3 Pack Blister Golduck"
AIR_FRESHENER = "Newcastle United FC 3pk Retro Air Freshener"


def history(product, prices, today):
    """One daily lowest a day, the last of ``prices`` yesterday."""
    for back, price in enumerate(reversed(prices), start=1):
        DailyLowestPrice.objects.create(product=product, date=today - timedelta(days=back), price=Decimal(price))


class PutForwardCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.today = timezone.localdate()
        self.pokemon = make_game()
        self.go = make_set(self.pokemon, name="Pokémon GO", slug="pokemon-go", code="PGO")
        self.mega = make_set(self.pokemon, name="Mega Evolution", slug="mega-evolution", code="MEG")
        self.harbour = make_retailer("Harbour Games")
        self.northgate = make_retailer("Northgate Cards")
        self.caution = make_retailer("Quayside Collectables", trust=Retailer.Trust.CAUTION)

    def at_its_lowest(self, name, slug, rrp=None, cheapest_at=None, price="328.99"):
        """A product at the lowest of its 90 days and well under its average, listed by two shops."""
        product = make_product(self.go, name=name, slug=slug, product_type=Product.Type.COLLECTION_BOX, rrp=rrp)
        history(product, ["399.99"] * 20, self.today)
        make_listing(product, cheapest_at or self.harbour, price=price, delivery="0.00")
        make_listing(product, self.northgate, price="409.99", delivery="0.00")
        fair_price.refresh_bands(self.today)
        product.refresh_from_db()
        return product


class LowestInNinetyDaysTests(PutForwardCase):
    def test_team_mystic_a_high_price_at_a_caution_shop_is_no_deal(self):
        mystic = self.at_its_lowest(TEAM_MYSTIC, "pokemon-go-team-mystic-special-collection", rrp=Decimal("109.99"),
                                    cheapest_at=self.caution)
        self.assertEqual(mystic.price_check.key, "high")
        self.assertNotIn(mystic, fair_price.at_lowest(today=self.today, worth=True))
        self.assertNotIn(mystic, fair_price.at_lowest(today=self.today))     # a Caution shop's lead, anywhere
        self.assertNotIn(TEAM_MYSTIC, self.client.get("/deals/").content.decode())

    def test_either_one_alone_keeps_it_off_the_deals_page(self):
        high = self.at_its_lowest("High At A Good Shop", "high-good-shop", rrp=Decimal("109.99"))
        caution = self.at_its_lowest("Fair At A Caution Shop", "fair-caution-shop", cheapest_at=self.caution)
        fine = self.at_its_lowest("Fair At A Good Shop", "fair-good-shop")
        self.assertEqual((high.price_check.key, caution.price_check.key, fine.price_check.key),
                         ("high", "lowest", "lowest"))
        self.assertEqual(fair_price.at_lowest(today=self.today, worth=True), [fine])
        # Where every low is shown with its Price check (the weekly wrap), a dear one stays; a Caution shop's never.
        self.assertEqual(set(fair_price.at_lowest(today=self.today)), {high, fine})
        page = self.client.get("/deals/").content.decode()
        self.assertIn("Fair At A Good Shop", page)
        self.assertNotIn("High At A Good Shop", page)
        self.assertNotIn("Fair At A Caution Shop", page)

    def test_still_one_query(self):
        self.at_its_lowest("Fair At A Good Shop", "fair-good-shop")
        with self.assertNumQueries(1):
            fair_price.at_lowest(today=self.today, worth=True)


class GolduckTests(PutForwardCase):
    def setUp(self):
        super().setUp()
        self.golduck = make_product(self.mega, name=GOLDUCK, slug="mega-evolution-3-pack-blister-golduck",
                                    product_type=Product.Type.BUNDLE, rrp=Decimal("13.99"))
        DailyLowestPrice.objects.create(product=self.golduck, date=self.today - timedelta(days=7),
                                        price=Decimal("87.99"))
        make_listing(self.golduck, self.harbour, price="26.45", delivery="2.99")
        make_listing(self.golduck, self.northgate, price="34.99", delivery="2.99")
        fair_price.refresh_bands(self.today)
        self.golduck.refresh_from_db()

    def test_a_real_fall_that_leaves_the_price_far_over_its_rrp_is_no_deal(self):
        self.assertEqual(self.golduck.price_check.key, "high")    # £26.45 before delivery on an RRP of £13.99
        self.assertIn(self.golduck, pricing.price_drops(limit=10, days=7, today=self.today))
        self.assertNotIn(self.golduck, pricing.price_drops(limit=10, days=7, today=self.today, worth=True))
        self.assertNotIn(self.golduck, deals_lists(fresh=True)["drops"])
        self.assertNotIn(GOLDUCK, self.client.get("/deals/").content.decode())

    def test_the_wrap_keeps_the_drop_and_shows_todays_price_check_beside_it(self):
        facts = weekly.gather()
        self.assertEqual([row["name"] for row in facts["drops"]], [GOLDUCK])
        self.assertEqual((facts["drops"][0]["was"], facts["drops"][0]["now"]), ("87.99", "29.44"))
        wrap = WeeklyWrap.objects.create(published_on=self.today, published_at=timezone.now(), facts=facts)
        page = self.client.get(wrap.get_absolute_url()).content.decode()
        row = page[page.index(GOLDUCK):]
        row = row[:row.index("</li>")]
        self.assertIn("£29.44", row)
        self.assertIn('<span class="fair fair--high fair--small">', row)
        self.assertIn("High price", row)
        self.assertIn("The prices are the week&#x27;s. Beside each product is its Price check today.", page)

    def test_an_old_wrap_shows_the_rating_the_product_has_now(self):
        """A wrap is kept as published; its Price check is today's, so a price that has come down since says so."""
        wrap = WeeklyWrap.objects.create(published_on=self.today, published_at=timezone.now(), facts=weekly.gather())
        Product.objects.filter(pk=self.golduck.pk).update(price_band=fair_price.GOOD_PRICE)
        page = self.client.get(wrap.get_absolute_url()).content.decode()
        row = page[page.index(GOLDUCK):]
        self.assertIn('<span class="fair fair--good fair--small">', row[:row.index("</li>")])


class RestockTests(PutForwardCase):
    def setUp(self):
        super().setUp()
        self.sports = make_set(make_game("Sports cards", "sports-cards"), name="Premier League 2025/26",
                               slug="premier-league-2025-26", code="PL26")
        self.shop = make_retailer("Terrace Collectables")

    def restocked(self, name, slug, shop=None, page=None):
        product = make_product(self.sports, name=name, slug=slug, product_type=Product.Type.BOOSTER_PACK)
        if page is not None:
            NewPage.objects.create(product=product, status=page)
        listing = make_listing(product, shop or self.shop, price="9.99", delivery="0.00")
        Restock.objects.create(product=product, retailer=listing.retailer, listing=listing, price=Decimal("9.99"))
        return product

    def shown(self):
        return [restock.product.name for _day, rows in pricing.restock_log(days=7) for restock in rows]

    def test_the_air_freshener_is_refused_and_never_shown_as_a_restock(self):
        self.assertIsNone(classify(AIR_FRESHENER, shop_type="Football"))
        self.assertTrue(offers.refused_now(AIR_FRESHENER))
        self.restocked(AIR_FRESHENER, "newcastle-united-fc-3pk-retro-air-freshener")
        pack = self.restocked("Topps Match Attax 2025/26 Booster Pack", "match-attax-pack")
        self.assertEqual(self.shown(), [pack.name])
        self.assertNotIn(AIR_FRESHENER, self.client.get("/deals/").content.decode())
        self.assertEqual([row["name"] for row in weekly.gather()["restocks"]], [pack.name])

    def test_only_verified_products_and_never_a_caution_shop(self):
        self.restocked("Unchecked Booster Pack", "unchecked", page=NewPage.Status.UNCHECKED)
        sealed = self.restocked("Checked Booster Pack", "checked", page=NewPage.Status.SEALED)
        by_hand = self.restocked("Added By Hand Booster Pack", "by-hand")
        self.restocked("Caution Shop Booster Pack", "caution-shop", shop=self.caution)
        self.assertEqual(sorted(self.shown()), sorted([sealed.name, by_hand.name]))
        page = self.client.get("/deals/").content.decode()
        self.assertNotIn("Unchecked Booster Pack", page)
        self.assertNotIn("Caution Shop Booster Pack", page)
        self.assertIn("Checked Booster Pack", page)

    def test_an_unchecked_page_is_no_deal_either(self):
        unchecked = self.at_its_lowest("Unchecked Collection", "unchecked-collection")
        NewPage.objects.create(product=unchecked, status=NewPage.Status.UNCHECKED)
        self.assertNotIn(unchecked, fair_price.at_lowest(today=self.today, worth=True))
        NewPage.objects.filter(product=unchecked).update(status=NewPage.Status.SEALED)
        self.assertIn(unchecked, fair_price.at_lowest(today=self.today, worth=True))
