"""Plans (web/scenarios.py): what someone wants to do and the one-shop shopping list for it, the links that fill a
Shopify basket, and the picture cards on the home page."""

import re
from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from catalogue import importers
from catalogue.models import Listing, OutboundClick, Product, Retailer, TypeBand
from catalogue.types import product_label
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from web import scenarios, shopping

D = Decimal
T = Product.Type


class PlanCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.game = make_game()
        self.set = make_set(self.game)

    def shop(self, name, delivery="3.99", free_over=None, **kwargs):
        return make_retailer(name, delivery_cost=None if delivery is None else D(delivery),
                             free_delivery_over=None if free_over is None else D(free_over), **kwargs)

    def offer(self, name, shop, price, kind=T.DECK, product_set=None, **kwargs):
        product = Product.objects.filter(name=name).first() or make_product(
            product_set or self.set, name=name, product_type=kind, packs=kwargs.pop("packs", None))
        kwargs.pop("packs", None)
        charge = shop.delivery_for(D(price))
        own = kwargs.pop("own", None)
        if own is not None:
            charge = D(own)
        return make_listing(product, shop, price=price, delivery=str(charge or 0), delivery_known=charge is not None,
                            **kwargs)

    def page(self, slug="first-pokemon-game", **asked):
        return self.client.get(reverse("web:plan_for", args=[slug]), asked)

    def names(self, response):
        found = response.context["found"]
        return None if found is None else [(row.product.name, row.qty) for row in found.listings]


class FirstGameTests(PlanCase):
    def test_the_cheapest_shop_with_everything_wins_delivery_included(self):
        harbour, moor = self.shop("Harbour Games", "0.00"), self.shop("Moor Toys", "4.99")
        self.offer("Miraidon ex Battle Deck", harbour, "13.00")
        self.offer("Victini ex Battle Deck", harbour, "14.00")
        self.offer("Miraidon ex Battle Deck", moor, "12.00")
        self.offer("Victini ex Battle Deck", moor, "12.00")   # 24.00, and 4.99 delivery: 28.99
        response = self.page()
        self.assertEqual(self.names(response), [("Miraidon ex Battle Deck", 1), ("Victini ex Battle Deck", 1)])
        self.assertEqual(response.context["found"].order.retailer, harbour)
        self.assertContains(response, "£27.00")

    def test_a_shop_with_one_kind_of_deck_sells_two_of_it(self):
        self.offer("Miraidon ex Battle Deck", self.shop("Harbour Games"), "13.00")
        self.assertEqual(self.names(self.page()), [("Miraidon ex Battle Deck", 2)])
        self.assertContains(self.page(), "some players get the same one")

    def test_a_box_for_two_is_not_called_a_battle_deck(self):
        self.offer("Pokémon TCG Battle Academy 2024", self.shop("Harbour Games"), "20.00")
        self.assertContains(self.page(), "· Two-player box")
        self.assertNotContains(self.page(), "We cannot fill this shop")   # one thing to buy: nothing to explain
        self.assertContains(self.page(people="4"), "We cannot fill this shop")

    def test_every_box_for_two_is_called_one_however_it_is_filed(self):
        for game, name in (("pokemon", "Battle Academy 2024"), ("lorcana", "Gateway"), ("one-piece", "Learn Together Deck Set"),
                           ("magic-the-gathering", "Foundations Beginner Box")):
            for kind in (T.DECK, T.OTHER, T.GIFT_SET):
                self.assertEqual(product_label(game, kind, name), "Two-player box", (name, kind))
        self.assertEqual(product_label("magic-the-gathering", T.BOOSTER_PACK, "March of the Machine Jumpstart Booster Pack"),
                         "Jumpstart booster pack")
        self.assertEqual(product_label("magic-the-gathering", T.BOOSTER_PACK, "Dominaria United Draft Japanese Booster Pack"),
                         "Draft booster pack")
        self.assertEqual(product_label("lorcana", T.DECK, "Azurite Sea Starter Deck"), "Starter deck")

    def test_more_than_one_box_is_not_called_one(self):
        shop = self.shop("Harbour Games")
        self.offer("Pokémon TCG Battle Academy 2024", shop, "20.00")
        self.offer("Miraidon ex Battle Deck", shop, "13.00")
        self.assertContains(self.page(), "Everything in one box")
        self.assertContains(self.page(people="4"), "2 two-player boxes")
        self.assertNotContains(self.page(people="4"), "Everything in one box")

    def test_both_ways_are_offered_and_either_can_be_chosen(self):
        harbour = self.shop("Harbour Games")
        self.offer("Miraidon ex Battle Deck", harbour, "13.00")
        self.offer("Pokémon TCG Battle Academy 2024", harbour, "18.00", T.OTHER)
        response = self.page()
        self.assertEqual(self.names(response), [("Pokémon TCG Battle Academy 2024", 1)])
        self.assertEqual(response.context["found"].ways, [("box", D("21.99")), ("decks", D("29.99"))])
        self.assertEqual(self.names(self.page(way="decks")), [("Miraidon ex Battle Deck", 2)])
        self.assertEqual(self.names(self.page(people="4", way="box")), [("Pokémon TCG Battle Academy 2024", 2)])

    def test_what_is_not_one_ready_deck_is_left_out(self):
        harbour = self.shop("Harbour Games")
        for name in ("Miraidon ex Battle Deck Display", "V Battle Deck Bundle", "2023 World Championships Deck",
                     "My First Battle Deck", "Battle Deck Case of 6", "Set of 8 Battle Decks", "ex Battle Deck x6",
                     "Prismatic Evolutions Build & Battle Box"):
            self.offer(name, harbour, "5.00")
        self.offer("Battle Academy Display", harbour, "5.00", T.OTHER)
        self.assertIsNone(self.page().context["found"])
        self.assertContains(self.page(), "No one shop has it all right now")

    def test_offers_that_cannot_be_put_forward_are_left_out(self):
        name = "Miraidon ex Battle Deck"
        self.offer(name, self.shop("Caution Cards", trust=Retailer.Trust.CAUTION), "1.00")
        self.offer(name, self.shop("Amazon", source_type=Retailer.Source.AMAZON), "1.00")
        self.offer(name, self.shop("No Delivery Known", None), "1.00")
        self.offer(name, self.shop("Pre Orders"), "1.00", availability="preorder")
        self.offer(name, self.shop("Sold Out"), "1.00", availability="out_of_stock")
        self.offer(name, self.shop("Old Prices"), "1.00", hours_ago=24 * 30)
        self.offer(name, self.shop("Doubtful"), "1.00", sanity=Listing.Sanity.EXCLUDED)
        self.offer("Miraidon ex Battle Deck (Japanese)", self.shop("Imports"), "1.00")
        self.assertIsNone(self.page().context["found"])

    def test_one_ebay_offer_is_never_bought_twice(self):
        ebay = self.shop("eBay", None, source_type=Retailer.Source.EBAY)
        self.offer("Miraidon ex Battle Deck", ebay, "5.00", own="0.00")
        self.assertIsNone(self.page().context["found"])
        self.offer("Pokémon TCG Battle Academy 2024", ebay, "15.00", T.OTHER, own="2.00")
        cache.clear()
        Listing.objects.update(seller_name="cardbarn_uk")
        response = self.page()
        self.assertContains(response, "cardbarn_uk")
        self.assertEqual(self.names(response), [("Pokémon TCG Battle Academy 2024", 1)])
        self.assertEqual(response.context["found"].basket, "")
        self.assertContains(response, "Buy now")

    def test_a_price_that_moved_since_the_offers_were_kept_is_the_one_shown(self):
        listing = self.offer("Miraidon ex Battle Deck", self.shop("Harbour Games", "0.00"), "13.00")
        self.page()
        listing.price = D("14.00")
        listing.save()
        self.assertContains(self.page(), "£28.00")

    def test_an_offer_sold_out_since_is_replaced(self):
        listing = self.offer("Miraidon ex Battle Deck", self.shop("Harbour Games", "0.00"), "13.00")
        self.offer("Miraidon ex Battle Deck", self.shop("Moor Toys", "0.00"), "15.00")
        self.page()
        Listing.objects.filter(pk=listing.pk).update(availability="out_of_stock")
        self.assertEqual(self.page().context["found"].order.retailer.name, "Moor Toys")

    def test_a_cheaper_split_between_shops_is_said(self):
        harbour, moor = self.shop("Harbour Games", "0.00"), self.shop("Moor Toys", "0.00")
        self.offer("Miraidon ex Battle Deck", harbour, "10.00")
        self.offer("Victini ex Battle Deck", harbour, "18.00")
        self.offer("Victini ex Battle Deck", moor, "12.00")
        self.offer("Miraidon ex Battle Deck", moor, "17.00")   # 28.00 at Harbour, 29.00 at Moor, 22.00 between them
        response = self.page()
        self.assertEqual(response.context["found"].order.retailer, harbour)
        self.assertContains(response, "Split between 2 shops, the same list is £22.00 delivered.")

    def test_the_watchlist_takes_the_list_with_how_many(self):
        self.offer("Miraidon ex Battle Deck", self.shop("Harbour Games"), "13.00")
        found = self.page().context["found"]
        slug = found.listings[0].product.slug
        self.assertEqual(found.to_save, f"{slug}~2")
        self.client.post(reverse("web:watchlist_save_all"), {"p": found.to_save}, headers={"Referer": "http://testserver/plan/"})
        self.assertIn(f"{slug}~2", self.client.cookies[shopping.COOKIE].value)

    def test_saving_a_plan_says_what_it_joined(self):
        """Testers, 31 Dec 2026: a saved plan merged into the list without a word, under one total."""
        shop = self.shop("Harbour Games", "3.00", "50.00")
        self.offer("Miraidon ex Battle Deck", shop, "13.00")
        other = self.offer("Surging Sparks Booster Box", shop, "90.00", T.BOOSTER_BOX).product.slug
        plan, headers = self.page().context["found"].to_save, {"Referer": "http://testserver/plan/"}
        save = reverse("web:watchlist_save_all")
        # An empty list: the plan is all there is, so nothing needs saying.
        self.assertEqual(self.client.post(save, {"p": plan}, headers=headers)["Location"], reverse("web:watchlist"))
        self.client.cookies.clear()
        self.client.post(save, {"p": other}, headers=headers)
        page = self.client.post(save, {"p": plan}, headers=headers, follow=True)
        self.assertContains(page, "Added 1 product from your plan. The total now also covers the other 1 on your list.")
        self.assertContains(page, "Saved at £16.00 for one, delivered")
        self.assertContains(page, "Free delivery on orders of £50.00 or more.")
        # An address that does not fit the list says nothing.
        self.assertNotContains(self.client.get("/watchlist/?plan=7&with=9"), "from your plan")
        # One on the list already goes up to what the plan needs, and never down.
        self.client.post(save, {"p": plan.replace("~2", "~5")}, headers=headers)
        self.client.post(save, {"p": plan}, headers=headers)
        self.assertIn(plan.replace("~2", "~5"), self.client.cookies[shopping.COOKIE].value)

    def test_a_price_read_long_ago_makes_no_plan(self):
        old = self.offer("Miraidon ex Battle Deck", self.shop("Harbour Games"), "5.00")
        self.offer("Miraidon ex Battle Deck", self.shop("Quay Games"), "13.00")
        type(old).objects.filter(pk=old.pk).update(last_checked=timezone.now() - timedelta(hours=13))
        self.assertEqual(self.page().context["found"].order.retailer.name, "Quay Games")

    def test_it_says_what_saving_does_and_to_check_delivery(self):
        self.offer("Miraidon ex Battle Deck", self.shop("Harbour Games"), "13.00")
        page = self.page()
        self.assertContains(page, "This adds to anything already on your watchlist.")
        self.assertContains(page, "so check it at the checkout.")

    def test_the_free_delivery_line_is_said(self):
        shop = self.shop("Harbour Games", "3.00", "25.00")
        self.offer("Miraidon ex Battle Deck", shop, "13.00")
        self.assertContains(self.page(), "£26.00 with free delivery. Free delivery on orders of £25.00 or more.")


class OtherGameTests(PlanCase):
    def test_each_new_game_has_its_own_box(self):
        shop = self.shop("Harbour Games")
        for slug, name, box in (("magic-the-gathering", "Magic", "Foundations Beginner Box"),
                                ("riftbound", "Riftbound", "Riftbound Proving Grounds"),
                                ("one-piece", "One Piece", "Learn Together Deck Set")):
            game = make_game(name, slug)
            self.offer(box, shop, "25.00", T.OTHER, make_set(game, f"{name} Set", f"{slug}-set"))
        for slug, box in (("magic-the-gathering", "Foundations Beginner Box"), ("riftbound", "Riftbound Proving Grounds"),
                          ("one-piece", "Learn Together Deck Set")):
            self.assertEqual(self.names(self.page("learn-a-new-game", game=slug)), [(box, 1)])
        # Proving Grounds is for four, the others for two.
        self.assertEqual(self.names(self.page("learn-a-new-game", game="riftbound", people="4")), [("Riftbound Proving Grounds", 1)])
        self.assertEqual(self.names(self.page("learn-a-new-game", game="magic-the-gathering", people="4")),
                         [("Foundations Beginner Box", 2)])

    def test_a_plan_whose_game_is_not_on_the_site_is_not_found(self):
        self.assertEqual(self.page("learn-lorcana").status_code, 404)
        self.assertEqual(self.page("no-such-plan").status_code, 404)


class MenuTests(PlanCase):
    def test_the_menu_leads_to_the_plans_and_marks_them(self):
        """Testers, 31 Dec 2026: the plans were hard to find with only the home page's row."""
        page = self.client.get(reverse("web:about")).content.decode()
        self.assertIn('<a href="/plan/">Plans</a>', page)
        # Not in a tablet's one row: beside Ask Rip there it shrank the logo.
        self.assertNotIn('<a class="masthead__moves" href="/plan/"', page)
        for response in (self.client.get("/plan/"), self.page("packs-with-kids")):
            self.assertContains(response, '<a href="/plan/" aria-current="page">Plans</a>', html=False)


class PackTests(PlanCase):
    def test_every_child_gets_the_same_and_as_many_as_the_budget_covers(self):
        shop = self.shop("Harbour Games", "2.00")
        for name, price in (("Surging Sparks Booster Pack", "4.00"), ("Journey Together Booster Pack", "4.50"),
                            ("Base Set Booster Pack", "300.00")):
            self.offer(name, shop, price, T.BOOSTER_PACK)
        response = self.page("packs-with-kids", people="2", budget="20")
        self.assertEqual(self.names(response), [("Surging Sparks Booster Pack", 2), ("Journey Together Booster Pack", 2)])
        self.assertEqual(response.context["packs_each"], 2)
        self.assertContains(response, "2 packs each, 4 in all.")
        self.assertLessEqual(response.context["found"].order.total, 20)

    def test_one_kind_of_pack_still_fills_the_budget(self):
        self.offer("Surging Sparks Booster Pack", self.shop("Harbour Games", "0.00"), "3.00", T.BOOSTER_PACK)
        response = self.page("packs-with-kids", people="3", budget="50")
        self.assertEqual(self.names(response), [("Surging Sparks Booster Pack", 15)])
        self.assertContains(response, "One more pack each would go over £50.")
        # At £200 it stops at 24 of one pack, and says so.
        response = self.page("packs-with-kids", people="3", budget="200")
        self.assertEqual(self.names(response), [("Surging Sparks Booster Pack", 24)])
        self.assertContains(response, "We list up to 24 of any one pack.")

    def test_a_dearer_second_pack_never_costs_a_child_a_pack(self):
        shop = self.shop("Harbour Games", "0.00")
        self.offer("Surging Sparks Booster Pack", shop, "4.50", T.BOOSTER_PACK)
        self.offer("Journey Together Booster Pack", shop, "6.50", T.BOOSTER_PACK)
        self.assertEqual(self.names(self.page("packs-with-kids", people="2", budget="20")),
                         [("Surging Sparks Booster Pack", 4)])

    def test_a_pokemon_pack_with_an_asian_barcode_is_left_out(self):
        shop = self.shop("Harbour Games", "0.00")
        self.offer("Shiny Pack", shop, "2.00", T.BOOSTER_PACK)
        Product.objects.filter(name="Shiny Pack").update(ean="6978372717069")
        self.offer("Surging Sparks Booster Pack", shop, "4.00", T.BOOSTER_PACK)
        for plan in ("packs-with-kids", "most-packs"):
            self.assertEqual([name for name, _count in self.names(self.page(plan))], ["Surging Sparks Booster Pack"])

    def test_party_packs_are_not_booster_packs(self):
        shop = self.shop("Harbour Games")
        self.offer("Trick or Trade Booster Pack", shop, "0.50", T.BOOSTER_PACK)
        self.offer("McDonald's Promo Pack", shop, "1.00", T.BOOSTER_PACK)
        self.assertIsNone(self.page("packs-with-kids").context["found"])
        self.assertContains(self.page("packs-with-kids"), "We found nothing for £30 with delivery.")

    def test_the_most_packs_come_from_the_best_value_not_the_cheapest_item(self):
        shop, other = self.shop("Harbour Games", "4.00", "60.00"), self.shop("Moor Toys", "0.00")
        self.offer("Surging Sparks Booster Bundle", shop, "21.00", T.BUNDLE, packs=6)      # 3.50 a pack
        self.offer("Surging Sparks Booster Pack", shop, "4.00", T.BOOSTER_PACK)
        self.offer("Surging Sparks Booster Pack", other, "4.50", T.BOOSTER_PACK)
        response = self.page("most-packs", budget="50")
        self.assertEqual(self.names(response), [("Surging Sparks Booster Bundle", 2), ("Surging Sparks Booster Pack", 1)])
        found = response.context["found"]
        self.assertEqual((found.packs, found.order.total), (13, D("50.00")))
        # Over the shop's free delivery line the whole budget buys packs.
        self.assertEqual(self.page("most-packs", budget="75").context["found"].order.delivery, D("0.00"))

    def test_a_price_no_real_pack_has_never_heads_the_list(self):
        TypeBand.objects.create(game=self.game, product_type=T.BOOSTER_PACK, n=20, p10=D("4.00"), median=D("5.00"),
                                p90=D("8.00"), computed_at=timezone.now())
        self.offer("Surging Sparks Booster Box", self.shop("Harbour Games"), "9.00", T.BOOSTER_BOX, packs=36)
        self.assertIsNone(self.page("most-packs").context["found"])

    def test_a_draft_is_enough_packs_of_one_set_from_one_shop(self):
        magic = make_game("Magic", "magic-the-gathering")
        first, second = make_set(magic, "Foundations", "foundations"), make_set(magic, "Bloomburrow", "bloomburrow")
        shop = self.shop("Harbour Games", "0.00")
        self.offer("Foundations Play Booster", shop, "4.50", T.BOOSTER_PACK, first)
        self.offer("Foundations Play Booster Box", shop, "95.00", T.BOOSTER_BOX, first, packs=36)
        self.offer("Bloomburrow Play Booster", shop, "5.00", T.BOOSTER_PACK, second)
        self.offer("Bloomburrow Collector Booster", shop, "1.00", T.BOOSTER_PACK, second)
        self.assertEqual(self.names(self.page("magic-draft-night", people="4")), [("Foundations Play Booster", 12)])
        response = self.page("magic-draft-night", people="8")       # 24 singles would be 108.00
        self.assertEqual(self.names(response), [("Foundations Play Booster Box", 1)])
        self.assertContains(response, "You need 24 packs. This list has 36, all from one set.")
        self.assertEqual(self.page("magic-draft-night", people="8", format="sealed").context["needed"], 48)

    def test_a_whole_tables_packs_can_be_saved(self):
        magic = make_game("Magic", "magic-the-gathering")
        self.offer("Foundations Play Booster", self.shop("Harbour Games"), "4.50", T.BOOSTER_PACK,
                   make_set(magic, "Foundations", "foundations"))
        response = self.page("magic-draft-night", people="8")
        self.assertContains(response, "Save to my watchlist")
        self.client.post(reverse("web:watchlist_save_all"), {"p": response.context["found"].to_save},
                         headers={"Referer": "http://testserver/plan/"})
        self.assertIn("~24", self.client.cookies[shopping.COOKIE].value)


class ChoosingTests(TestCase):
    """The rules on their own, against every answer on small made-up shops."""

    def offer(self, pk, price, packs=1, charge="3.00", free_over=None):
        return scenarios.Offer(pk, pk, f"p{pk}", f"Pack {pk:02d}", T.BOOSTER_PACK, 1, packs, D(price), ("shop", 1), False,
                               None, D(charge), None if free_over is None else D(free_over), None)

    def test_the_most_packs_is_never_over_the_budget(self):
        import random

        chance = random.Random(3)
        for _ in range(60):
            group = [self.offer(pk, f"{chance.randint(300, 6000) / 100:.2f}", chance.randint(1, 18),
                                free_over=chance.choice([None, "40.00"])) for pk in range(1, 8)]
            group.sort(key=lambda offer: offer.price / offer.packs)
            budget = D(chance.choice(scenarios.BUDGETS))
            choice = scenarios.most_packs([group], budget)
            if choice:
                self.assertLessEqual(scenarios.cost(choice), budget)
                # Never worse than as many as fit of any one product.
                for offer in group:
                    alone = [count for count in range(1, 11) if scenarios.cost([(offer, count)]) <= budget]
                    if alone:
                        self.assertGreaterEqual(scenarios.packs_in(choice), offer.packs * alone[-1])

    def test_sharing_out(self):
        one, two = self.offer(1, "4.00"), self.offer(2, "5.00")
        self.assertEqual(scenarios.shared_out([one, two], 3), [(one, 2), (two, 1)])
        self.assertEqual(scenarios.shared_out([one, two], 1), [(one, 1)])


class BasketTests(PlanCase):
    def shopify(self, **kwargs):
        return self.shop("Harbour Games", source_type=Retailer.Source.SHOPIFY, **kwargs)

    def listing(self, shop, name="Miraidon ex Battle Deck", handle="miraidon", variant="111", **kwargs):
        return self.offer(name, shop, "13.00", url=f"https://harbour.example/products/{handle}",
                          shop_variant=f"{variant}@{handle}", **kwargs)

    def press(self, href, **headers):
        return self.client.get(href, headers={"Referer": "http://testserver/plan/first-pokemon-game/", **headers})

    def test_the_button_opens_the_shops_basket_and_is_counted(self):
        shop = self.shopify()
        self.listing(shop)
        self.listing(shop, "Victini ex Battle Deck", "victini", "222")
        response = self.page()
        self.assertContains(response, "Fill my basket at Harbour Games")
        href = response.context["found"].basket
        with mock.patch("catalogue.clicks.suspect_reason", return_value=""):
            answer = self.press(href)
        self.assertEqual(answer.status_code, 302)
        self.assertEqual(answer["Location"], "https://harbour.example/cart/111:1,222:1?storefront=true")
        self.assertIn("noindex", answer["X-Robots-Tag"])
        click = OutboundClick.objects.get()
        self.assertEqual((click.button, click.source, click.retailer), ("plan_basket", "plan", shop))

    def test_the_basket_goes_through_the_shops_affiliate_link_for_a_person_only(self):
        self.listing(self.shopify(affiliate_url_template="https://net.example/c?u={url}&s={click}"))
        href = self.page().context["found"].basket
        with mock.patch("catalogue.clicks.suspect_reason", return_value=""):
            tracked = self.press(href)["Location"]
        self.assertTrue(tracked.startswith("https://net.example/c?u=https%3A%2F%2Fharbour.example%2Fcart%2F111%3A2"), tracked)
        self.assertEqual(self.press(href, **{"User-Agent": "SomeBot/1.0"})["Location"],
                         "https://harbour.example/cart/111:2?storefront=true")

    def test_no_basket_without_every_items_number(self):
        shop = self.shopify()
        self.listing(shop)
        listing = self.listing(shop, "Victini ex Battle Deck", "victini", "222")
        Listing.objects.filter(pk=listing.pk).update(shop_variant="")
        response = self.page()
        self.assertEqual(response.context["found"].basket, "")
        self.assertNotContains(response, "Fill my basket")
        self.assertContains(response, "?b=plan\"")

    def test_a_listing_moved_to_another_page_loses_its_number(self):
        listing = self.listing(self.shopify())
        self.assertEqual(listing.basket_variant, "111")
        listing.url = "https://harbour.example/products/another"
        self.assertEqual(listing.basket_variant, "")
        listing.url = "https://harbour.example/products/another?variant=999"
        self.assertEqual(listing.basket_variant, "999")
        listing.retailer.source_type = "feed"
        self.assertEqual(listing.basket_variant, "")

    def test_a_basket_that_cannot_be_filled_goes_back_to_the_plans(self):
        listing = self.listing(self.shopify())
        address = reverse("web:plan_basket")
        for query in ("", "?l=", "?l=abc", "?l=999999~1", f"?l={listing.pk}~0", f"?l={listing.pk}~1.999999~1",
                      f"?l={'9' * 40}~1"):
            self.assertEqual(self.press(address + query)["Location"], reverse("web:plan"), query)

    def test_a_shopify_read_keeps_each_items_number(self):
        product = {"handle": "surging-sparks-box", "title": "Surging Sparks Booster Box",
                   "variants": [{"id": 4567, "price": "120.00", "available": True, "title": "Default Title"}]}
        offer = next(iter(importers.product_offers("https://harbour.example", product)))
        self.assertEqual(offer.basket, "4567@surging-sparks-box")
        self.assertEqual(importers.basket_item(None, "x"), "")
        self.assertEqual(importers.basket_item(1, "x" * 300), "")

    def test_an_unchanged_listing_learns_its_number_without_being_marked_changed(self):
        shop = self.shopify()
        listing = self.offer("Miraidon ex Battle Deck", shop, "13.00", url="https://harbour.example/products/miraidon",
                             title="Miraidon ex Battle Deck")
        before = Listing.objects.get(pk=listing.pk).changed_at
        for _ in range(2):
            importers.apply_offers(shop, [importers.Offer(
                title="Miraidon ex Battle Deck", url="https://harbour.example/products/miraidon", price=D("13.00"),
                availability="in_stock", basket="111@miraidon", product_pk=listing.product_id)])
        now = Listing.objects.get(pk=listing.pk)
        self.assertEqual((now.shop_variant, now.changed_at), ("111@miraidon", before))


class PageTests(PlanCase):
    def test_a_page_costs_a_few_queries_however_much_is_on_it(self):
        shop = self.shop("Harbour Games")
        self.offer("Miraidon ex Battle Deck", shop, "13.00")
        self.page()
        with CaptureQueriesContext(connection) as few:
            self.page()
        for number in range(12):
            self.offer(f"Deck {number} ex Battle Deck", shop, f"{5 + number}.00")
        cache.clear()
        self.page(people="6")
        with CaptureQueriesContext(connection) as many:
            self.page(people="6")
        self.assertLessEqual(len(many), len(few) + 3, [q["sql"][:120] for q in many])   # the watchlist's plan
        self.assertLessEqual(len(many), 14, [q["sql"][:120] for q in many])

    def test_only_the_page_as_it_opens_is_for_search_engines(self):
        response = self.page()
        self.assertNotContains(response, 'content="noindex')
        asked = self.page(people="3")
        self.assertContains(asked, 'content="noindex, follow"')
        self.assertContains(asked, '<link rel="canonical" href="http://testserver/plan/first-pokemon-game/">')
        robots = self.client.get("/robots.txt").content.decode()
        self.assertIn("Disallow: /plan/*?", robots)

    def test_answers_that_are_not_offered_are_the_usual_ones(self):
        response = self.page("packs-with-kids", people="999", budget="-5", game="nope")
        asked = response.context["asked"]
        self.assertEqual((asked.people, asked.budget, asked.game), (2, 30, self.game))

    def test_the_plans_are_on_the_home_page_the_footer_the_sitemap_and_llms(self):
        home = self.client.get(reverse("web:home"))
        self.assertContains(home, "What do you want to do?")
        for scenario in scenarios.SCENARIOS:
            self.assertContains(home, f'href="{scenario.get_absolute_url()}"')
        self.assertContains(self.client.get(reverse("web:about")), f'href="{reverse("web:plan")}"')
        sitemap = self.client.get("/sitemap.xml").content.decode()
        self.assertIn("/plan/first-pokemon-game/", sitemap)
        self.assertNotIn("/plan/learn-lorcana/", sitemap)   # the game is not here
        self.assertIn("/plan/", self.client.get("/llms.txt").content.decode())

    def test_the_row_is_on_the_home_page_in_every_look(self):
        from web import look

        for key in (look.KEY, look.COMPACT_KEY):
            cache.clear()
            cache.set(key, True, None)
            home = self.client.get(reverse("web:home"))
            self.assertContains(home, 'class="scene-card"', count=len(scenarios.SCENARIOS), msg_prefix=key)

    def test_every_plan_has_its_words_and_its_picture(self):
        from django.contrib.staticfiles import finders

        from content.registry import REGISTRY

        keys = set(REGISTRY)
        for scenario in scenarios.SCENARIOS:
            for part in ("card", "line", "title", "intro", "meta", "extras"):
                self.assertIn(f"plan.{scenario.key}.{part}", keys)
            needs = ([f"plan.learn.need.{game.split('-')[0]}" for game in scenario.games] if scenario.key == "learn"
                     else [f"plan.{scenario.key}.need"])
            self.assertLessEqual(set(needs), keys)
            self.assertTrue(finders.find(scenario.picture), scenario.picture)

    @override_settings(RIPRAPTOR_AMAZON_PARTNER_TAG="tag-21")
    def test_amazon_is_a_link_without_a_price(self):
        self.offer("Miraidon ex Battle Deck", self.shop("Harbour Games"), "13.00")
        response = self.page()
        self.assertContains(response, "Check on Amazon")
        self.assertTrue(re.search(r'href="/go/search/[^"]+/amazon/\?b=amazon"', response.content.decode()))
