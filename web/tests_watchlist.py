"""The Watchlist and the shopping list as one (web/shopping.py). The owner, 9 Dec 2026: "Watchlist and shopping list
should be combined", at /watchlist/, with one Save button, and the cheapest way to buy it all first.

Save is sent from pages kept in a shared cache, which cannot carry a visitor's form token, so the endpoints check the
request came from the site itself instead. These tests say who may change a list and what it keeps."""

from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.urls import NoReverseMatch, reverse

from catalogue.models import ProductAlias
from web import shopping

from .tests_shopping import ListCase

D = Decimal
JSON = {"HTTP_ACCEPT": "application/json"}
SAME_SITE = {"HTTP_SEC_FETCH_SITE": "same-origin"}


class WatchlistCase(ListCase):
    def setUp(self):
        super().setUp()
        self.harbour = self.shop("Harbour Games", delivery="3.00")
        self.offer(self.box, self.harbour, "100.00")
        self.offer(self.etb, self.harbour, "40.00")

    def cookie(self, response):
        return response.cookies[shopping.COOKIE].value


class WhoMayChangeTests(WatchlistCase):
    def test_another_site_cannot_save_remove_or_clear(self):
        self.on_list(self.etb)
        for url in (reverse("web:watchlist_save", args=[self.box.slug]),
                    reverse("web:watchlist_unsave", args=[self.etb.slug]),
                    reverse("web:watchlist_save_all"), reverse("web:list_clear")):
            for headers in ({"HTTP_SEC_FETCH_SITE": "cross-site"}, {"HTTP_ORIGIN": "https://elsewhere.example"},
                            {"HTTP_REFERER": "https://elsewhere.example/page/"}, {}):
                with self.subTest(url=url, headers=headers):
                    response = self.client.post(url, {"p": self.box.slug}, **headers)
                    self.assertEqual(response.status_code, 403)
                    self.assertNotIn(shopping.COOKIE, response.cookies)

    def test_the_site_itself_may_by_any_of_the_three_signs(self):
        for headers in (SAME_SITE, {"HTTP_ORIGIN": "http://testserver"}, {"HTTP_REFERER": "http://testserver/deals/"}):
            with self.subTest(headers=headers):
                self.client.cookies.clear()
                response = self.client.post(reverse("web:watchlist_save", args=[self.box.slug]), **JSON, **headers)
                self.assertEqual(response.json()["slugs"], [self.box.slug])

    def test_a_get_changes_nothing(self):
        self.assertEqual(self.client.get(reverse("web:watchlist_save", args=[self.box.slug]), **SAME_SITE).status_code,
                         405)


class SaveTests(WatchlistCase):
    def test_the_saved_price_is_worked_out_here_not_taken_from_the_page(self):
        response = self.client.post(reverse("web:watchlist_save", args=[self.box.slug]), {"price": "1.00"},
                                    **SAME_SITE, **JSON)
        self.assertEqual(self.cookie(response), f"{self.box.slug}@10300")

    def test_saving_twice_keeps_the_first_price(self):
        self.client.cookies[shopping.COOKIE] = f"{self.box.slug}@9000"
        response = self.client.post(reverse("web:watchlist_save", args=[self.box.slug]), **SAME_SITE, **JSON)
        self.assertEqual(response.json(), {"slugs": [self.box.slug], "count": 1, "full": False})
        self.assertEqual(self.cookie(response), f"{self.box.slug}@9000")

    def test_without_script_save_goes_back_to_the_page_it_was_on(self):
        response = self.client.post(reverse("web:watchlist_save", args=[self.box.slug]), **SAME_SITE,
                                    HTTP_REFERER="http://testserver/deals/?game=pokemon")
        self.assertRedirects(response, "/deals/?game=pokemon", status_code=303, fetch_redirect_response=False)
        response = self.client.post(reverse("web:watchlist_save", args=[self.etb.slug]), **SAME_SITE)
        self.assertRedirects(response, reverse("web:watchlist"), status_code=303, fetch_redirect_response=False)

    def test_a_product_not_on_the_site_is_not_found(self):
        response = self.client.post(reverse("web:watchlist_save", args=["no-such-product"]), **SAME_SITE, **JSON)
        self.assertEqual(response.status_code, 404)

    def test_a_full_list_takes_no_more_and_says_so(self):
        self.client.cookies[shopping.COOKIE] = ".".join(f"p{n}" for n in range(shopping.MAX_ITEMS))
        response = self.client.post(reverse("web:watchlist_save", args=[self.box.slug]), **SAME_SITE, **JSON)
        self.assertNotIn(self.box.slug, response.json()["slugs"])
        self.assertTrue(response.json()["full"])

    def test_remove_takes_it_off_and_keeps_the_rest(self):
        self.client.cookies[shopping.COOKIE] = f"{self.box.slug}~2@9000.{self.etb.slug}@4000"
        response = self.client.post(reverse("web:watchlist_unsave", args=[self.etb.slug]), **SAME_SITE, **JSON)
        self.assertEqual(response.json()["slugs"], [self.box.slug])
        self.assertEqual(self.cookie(response), f"{self.box.slug}~2@9000")

    def test_a_product_saved_by_its_old_address_is_one_product(self):
        ProductAlias.objects.create(slug="old-box", product=self.box)
        self.client.cookies[shopping.COOKIE] = "old-box@9000"
        response = self.client.post(reverse("web:watchlist_save", args=[self.box.slug]), **SAME_SITE, **JSON)
        self.assertEqual(response.json()["slugs"], ["old-box"])
        response = self.client.post(reverse("web:watchlist_unsave", args=[self.box.slug]), **SAME_SITE, **JSON)
        self.assertEqual(response.json()["slugs"], [])

    def test_clear_answers_the_swipe_page_in_json(self):
        self.on_list(self.box, self.etb)
        response = self.client.post(reverse("web:list_clear"), **SAME_SITE, **JSON)
        self.assertEqual(response.json(), {"slugs": [], "count": 0, "full": False})
        self.assertEqual(response.cookies[shopping.COUNT_COOKIE]["max-age"], 0)


class SaveAllTests(WatchlistCase):
    def test_a_browser_kept_list_moves_on_with_its_saved_prices(self):
        ProductAlias.objects.create(slug="old-etb", product=self.etb)
        response = self.client.post(reverse("web:watchlist_save_all"),
                                    {"items": f"{self.box.slug}@95.50,old-etb,no-such@1,{self.tin.slug}@abc,B!@2"},
                                    **SAME_SITE, **JSON)
        # The ETB by its address now, at its price now as it came with none; the tin has no offer, so no price; the
        # rest are not products.
        self.assertEqual(response.json()["slugs"], [self.box.slug, self.etb.slug, self.tin.slug])
        self.assertEqual(self.cookie(response), f"{self.box.slug}@9550.{self.etb.slug}@4300.{self.tin.slug}")

    def test_what_is_already_on_the_list_keeps_its_price(self):
        self.client.cookies[shopping.COOKIE] = f"{self.box.slug}@8000"
        response = self.client.post(reverse("web:watchlist_save_all"), {"items": f"{self.box.slug}@95.00"},
                                    **SAME_SITE, **JSON)
        self.assertEqual(self.cookie(response), f"{self.box.slug}@8000")

    def test_a_price_out_of_range_is_the_price_now(self):
        response = self.client.post(reverse("web:watchlist_save_all"), {"items": f"{self.box.slug}@0,{self.etb.slug}@999999"},
                                    **SAME_SITE, **JSON)
        self.assertEqual(self.cookie(response), f"{self.box.slug}@10300.{self.etb.slug}@4300")


class PageTests(WatchlistCase):
    def test_the_saved_price_is_green_when_cheaper_now_and_red_when_dearer(self):
        self.client.cookies[shopping.COOKIE] = f"{self.box.slug}@11000.{self.etb.slug}@4000"
        page = self.client.get(reverse("web:watchlist")).content.decode()
        self.assertIn('<p class="watch__saved is-down">Saved at £110.00 for one, delivered</p>', page)
        self.assertIn('<p class="watch__saved is-up">Saved at £40.00 for one, delivered</p>', page)
        css = (Path(settings.BASE_DIR) / "web" / "static" / "css" / "site.css").read_text()
        self.assertIn(".watch__saved.is-down { color: var(--color-price);", css)
        self.assertIn(".watch__saved.is-up { color: var(--color-more);", css)

    def test_the_plan_leads_and_the_link_to_share_follows(self):
        self.on_list(self.box, self.etb)
        page = self.client.get(reverse("web:watchlist")).content.decode()
        self.assertLess(page.index("Cheapest way to buy the lot"), page.index("Harbour Games"))
        self.assertIn("To share your watchlist, or save it on another device, send this link:", page)
        self.assertIn(f'href="http://testserver/watchlist/?p={self.box.slug},{self.etb.slug}" rel="nofollow"', page)
        self.assertIn(f'data-list-slugs="{self.box.slug},{self.etb.slug}"', page)
        self.assertIn(f'data-watch-row="{self.box.slug}" data-watch-id="{self.box.pk}"', page)

    def test_a_shared_link_shows_only_what_is_not_on_the_list(self):
        self.on_list(self.box)
        page = self.client.get(reverse("web:watchlist"), {"p": f"{self.box.slug},{self.etb.slug}"}).content.decode()
        shared = page[page.index('<section class="plan-order watch-shared"'):]
        shared = shared[:shared.index("</section>")]
        self.assertIn(self.etb.name, shared)
        self.assertNotIn(self.box.name, shared)
        self.assertIn("Save it to your watchlist", shared)

    def test_a_shared_link_on_a_full_list_says_it_is_full(self):
        self.client.cookies[shopping.COOKIE] = ".".join([self.box.slug] + [f"p{n}" for n in range(shopping.MAX_ITEMS - 1)])
        page = self.client.get(reverse("web:watchlist"), {"p": self.etb.slug}).content.decode()
        self.assertIn("Your watchlist is full. Remove something to save more.", page)
        self.assertNotIn(reverse("web:watchlist_save_all"), page)

    def test_products_without_stock_wait_under_their_own_heading(self):
        self.on_list(self.box, self.tin)
        page = self.client.get(reverse("web:watchlist")).content.decode()
        self.assertIn("Waiting for stock", page)
        self.assertIn("They stay on your watchlist while we keep checking.", page)
        self.assertIn('<p class="stock stock--none">No prices yet</p>', page)

    def test_a_doubtful_price_never_reads_as_in_stock_while_it_waits(self):
        self.offer(self.tin, self.shop("Wren Games", delivery="0.00"), "1.00", sanity="doubtful")
        self.on_list(self.box, self.tin)
        page = self.client.get(reverse("web:watchlist")).content.decode()
        waiting = page[page.index("Waiting for stock"):]
        self.assertNotIn("In stock", waiting[:waiting.index("</section>")])


class OneListTests(WatchlistCase):
    def test_the_old_address_sends_people_to_the_watchlist_for_good(self):
        response = self.client.get("/shopping-list/")
        self.assertEqual((response.status_code, response["Location"]), (301, "/watchlist/"))
        response = self.client.get("/shopping-list/", {"way": "fewest"})
        self.assertEqual(response["Location"], "/watchlist/?way=fewest")

    def test_there_is_one_button_and_one_link(self):
        with self.assertRaises(NoReverseMatch):
            reverse("web:list_add", args=[self.box.slug])
        page = self.client.get(self.box.get_absolute_url()).content.decode()
        self.assertNotIn("Add to list", page)
        self.assertNotIn("list.js", page)
        footer = page[page.index("<footer"):]
        self.assertIn('<a href="/watchlist/" rel="nofollow">Watchlist</a>', footer)
        self.assertNotIn("Shopping list", footer)
        self.assertFalse((Path(settings.BASE_DIR) / "web" / "static" / "js" / "list.js").exists())

    def test_rip_builds_onto_the_watchlist(self):
        self.assertEqual(self.client.get(reverse("web:find_list")).status_code, 200)
        from content.registry import ENTRIES

        words = {entry.key: entry.default for entry in ENTRIES}
        self.assertEqual(words["find.list.add"], "Add to my watchlist")
        self.assertEqual(words["askrip.sheet.list"], "Your watchlist")
        for gone in ("list.add", "list.see", "list.title", "site.nav.shopping_list", "site.nav.list",
                     "meta.shopping_list.title"):
            self.assertNotIn(gone, words)


class ScriptTests(WatchlistCase):
    """watch.js saves in place, and keeps the copy in this browser that cached pages read for their Save buttons."""

    def read(self, name):
        return (Path(settings.BASE_DIR) / "web" / "static" / "js" / name).read_text()

    def test_it_posts_to_the_addresses_the_server_has(self):
        script = self.read("watch.js")
        self.assertEqual(reverse("web:watchlist_save", args=["x"]), "/watchlist/save/x/")
        self.assertEqual(reverse("web:watchlist_unsave", args=["x"]), "/watchlist/unsave/x/")
        self.assertEqual(reverse("web:watchlist_save_all"), "/watchlist/save-all/")
        self.assertEqual(reverse("web:list_clear"), "/shopping-list/clear/")
        for path in ("`/watchlist/save/${encodeURIComponent(slug)}/`", "`/watchlist/unsave/${encodeURIComponent(slug)}/`",
                     '"/watchlist/save-all/"', '"/shopping-list/clear/"'):
            self.assertIn(path, script)
        self.assertIn('headers: { Accept: "application/json" }', script)

    def test_a_list_kept_only_in_the_browser_moves_once(self):
        script = self.read("watch.js")
        self.assertIn('const MOVED = "ripraptor.saved.moved";', script)
        self.assertIn("if (!load(MOVED, false) && kept.length) {", script)
        self.assertNotIn("location.replace", script)   # the page no longer rewrites its own address

    def test_the_swipe_page_saves_through_it(self):
        deck = self.read("deck.js")
        self.assertIn("window.ripWatch.save(item)", deck)
        self.assertIn("window.ripWatch.clear()", deck)
