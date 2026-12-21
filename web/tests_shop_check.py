"""Shop check (Admin, web/shop_check.py): the owner reads what a search for each shop turned up and gives the shop
his own label. The owner, 27 Nov 2026: "use that to propose our own label per shop: Checked, New or Caution. You
confirm each one in Admin". Nothing is set by a program, and nothing here reaches a visitor."""

import json
import re
from datetime import timedelta
from decimal import Decimal
from unittest import mock
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format

from catalogue import shop_check, shop_lookup
from catalogue.models import Retailer, ShopCheck, ShopEvidence, ShopLookup, ShopNote
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from catalogue.tests_shop_check import finding
from catalogue.tests_shop_lookup import site

URL = "/admin/shop-check/"


@override_settings(RIPRAPTOR_TWO_STEP_REQUIRED=False)
class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.harbour = self.shop("Harbour Games", "harbour-games", "https://harbourgames.example/")
        self.kestrel = self.shop("Kestrel Cards", "kestrel-cards", "https://www.kestrel.example/")
        self.moor = self.shop("Moor Toys", "moor-toys", "https://moortoys.example/")
        self.user = get_user_model().objects.create_superuser("boss", password="x")
        self.client.force_login(self.user)

    def shop(self, name, slug, website):
        shop = make_retailer(name)
        Retailer.objects.filter(pk=shop.pk).update(slug=slug, website=website)
        shop.refresh_from_db()
        return shop

    def findings(self):
        return [finding(),
                finding(slug="kestrel-cards", name="Kestrel Cards", label="caution", rating_seen=2.1,
                        review_count_seen=14, reason="Mostly negative public reviews, including orders not arriving.",
                        complaints="Several reviewers say orders never arrived.", confidence="medium",
                        reviews_url="https://uk.reviews.example/review/kestrel.example",
                        sources=["https://uk.reviews.example/review/kestrel.example", "https://forum.example/t/1"]),
                finding(slug="moor-toys", name="Moor Toys", label="new", review_site="none", rating_seen=None,
                        review_count_seen=None, reviews_url="", sources=[], confidence="low",
                        reason="Too few public reviews for us to say yet.")]

    def load(self, entries=None):
        return self.client.post(URL, {"action": "load", "findings": json.dumps(entries or self.findings())}, follow=True)

    def page(self):
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def trust(self, shop):
        shop.refresh_from_db()
        return shop.trust


class AccessTests(Base):
    def test_staff_only_never_cached_or_indexed_and_linked_from_the_admin_home(self):
        response = self.client.get(URL)
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")
        self.assertIn(f'href="{URL}" class="section">Shop check</a>', self.client.get(reverse("admin:index")).content.decode())
        self.client.logout()
        self.assertEqual(self.client.get(URL).status_code, 302)
        self.assertEqual(self.client.post(URL, {"action": "together", "label": "checked"}).status_code, 302)
        self.assertEqual(self.trust(self.harbour), "")

    def test_a_guides_editor_is_turned_away(self):
        from guides.apps import EDITORS

        editor = get_user_model().objects.create_user("editor", password="pw", is_staff=True)
        editor.groups.add(Group.objects.get_or_create(name=EDITORS)[0])
        self.client.force_login(editor)
        self.assertNotEqual(self.client.get(URL).status_code, 200)
        self.client.post(URL, {"action": "load", "findings": json.dumps(self.findings())})
        self.assertEqual(ShopCheck.objects.count(), 0)


class BrowserTests(Base):
    """What a real browser sends. The owner, 27 Nov 2026, on the live site: "fail;s to let me upload or paste in the
    json file", with the security check's error. The page carried a page-wide "no-referrer" policy, under which a
    browser sends a form's Origin as "null"; over https the CSRF check refuses that, so no form on the page worked.
    The test client sends no Origin of its own, which is why the other tests never saw it."""

    def browser(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(get_user_model().objects.get(username="boss"))
        page = client.get(URL, secure=True)
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()).group(1)
        return client, token, page.content.decode()

    def test_no_page_wide_policy_turns_a_forms_origin_into_null(self):
        _client, _token, html = self.browser()
        self.assertNotIn('name="referrer"', html)
        # Nor on any other page of ours with a form: the policy is only ever given link by link.
        root = Path(settings.BASE_DIR)
        for template in [*root.glob("web/templates/**/*.html"), *root.glob("*/templates/**/*.html")]:
            self.assertNotIn('content="no-referrer"', template.read_text(), template.name)

    def test_the_file_loads_and_a_label_confirms_as_a_browser_sends_them_over_https(self):
        client, token, _html = self.browser()
        sent = {"HTTP_ORIGIN": "https://testserver", "HTTP_REFERER": f"https://testserver{URL}"}
        upload = SimpleUploadedFile("shop-findings.json", json.dumps(self.findings()).encode(), "application/json")
        response = client.post(URL, {"action": "load", "csrfmiddlewaretoken": token, "file": upload}, secure=True, **sent)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ShopCheck.objects.count(), 3)
        response = client.post(URL, {"action": "confirm", "csrfmiddlewaretoken": token, "shop": self.harbour.pk,
                                     "label": "checked", "note": "Mostly positive public reviews."}, secure=True, **sent)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.trust(self.harbour), "checked")

    def test_an_origin_of_null_is_what_the_security_check_refuses(self):
        # The fault itself, kept so the reason for the rule above stays plain.
        client, token, _html = self.browser()
        response = client.post(URL, {"action": "load", "csrfmiddlewaretoken": token,
                                     "findings": json.dumps(self.findings())}, secure=True, HTTP_ORIGIN="null")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(ShopCheck.objects.count(), 0)


class LoadTests(Base):
    def test_pasted_findings_are_loaded_and_set_no_label(self):
        html = self.load().content.decode()
        self.assertIn("3 shops loaded. Read each one below and confirm its label.", html)
        self.assertEqual(ShopCheck.objects.count(), 3)
        self.assertEqual([self.trust(shop) for shop in (self.harbour, self.kestrel, self.moor)], ["", "", ""])

    def test_a_chosen_file_is_loaded_too(self):
        sent = SimpleUploadedFile("findings.json", ("﻿" + json.dumps(self.findings())).encode(), "application/json")
        html = self.client.post(URL, {"action": "load", "file": sent}, follow=True).content.decode()
        self.assertIn("3 shops loaded.", html)

    def test_what_cannot_be_read_says_so_and_changes_nothing(self):
        for sent, said in (({"findings": "not json"}, "could not be read as JSON"),
                           ({"findings": ""}, "Choose the findings file, or paste what it holds."),
                           ({"file": SimpleUploadedFile("f.json", b"\xff\xfe\x00bad")}, "could not be read as text"),
                           ({"file": SimpleUploadedFile("f.json", b" " * (2 * 1024 * 1024 + 1))}, "too large")):
            with self.subTest(said=said):
                html = self.client.post(URL, {"action": "load", **sent}, follow=True).content.decode()
                self.assertIn(said, html)
        self.assertEqual(ShopCheck.objects.count(), 0)

    def test_entries_for_no_shop_here_or_with_no_label_are_named(self):
        html = self.load([finding(slug="nobody", name="Nobody Cards", website="https://nobody.example/"),
                          finding(label="dodgy")]).content.decode()
        self.assertIn("0 shops loaded.", html)
        self.assertIn("Not a shop here, so left out: Nobody Cards.", html)
        self.assertIn("No label we know, so left out: Harbour Games.", html)


class PageTests(Base):
    def test_each_finding_is_a_card_with_what_was_found_and_its_links_cautions_first(self):
        self.load()
        html = self.page()
        self.assertIn("<li>Waiting for you: 3</li>", html)
        self.assertIn("1 proposed Caution, first below. Each is confirmed by itself.", html)
        self.assertLess(html.index("Kestrel Cards"), html.index("Moor Toys"))
        self.assertLess(html.index("Moor Toys"), html.index('id="shop-%d"' % self.harbour.pk))
        card = html[html.index('id="shop-%d"' % self.kestrel.pk):html.index('id="shop-%d"' % self.moor.pk)]
        self.assertIn('<span class="label label--caution">Proposed: Caution</span> <span class="muted">(medium confidence)</span>', card)
        self.assertIn("Mostly negative public reviews, including orders not arriving.", card)
        self.assertIn("Trustpilot: 2.1 from 14 reviews, as the search showed. It may be out of date.", card)
        self.assertIn("<strong>Complaints found:</strong> Several reviewers say orders never arrived.", card)
        # The links open away from Admin without saying where they came from.
        self.assertIn('<a href="https://forum.example/t/1" target="_blank" rel="noopener noreferrer nofollow">', card)
        self.assertIn('<a href="https://harbourgames.example/" target="_blank" rel="noopener noreferrer">', html)
        # The form starts from the proposal: his to change.
        self.assertIn('<option value="caution" selected>Caution</option>', card)
        self.assertIn('name="note" value="Mostly negative public reviews, including orders not arriving."', card)
        self.assertIn('name="reviews_url" value="https://uk.reviews.example/review/kestrel.example"', card)
        self.assertIn('name="hide" value="1"> Also switch this shop off now', card)
        moor = html[html.index('id="shop-%d"' % self.moor.pk):html.index('id="shop-%d"' % self.harbour.pk)]
        self.assertIn("No independent review page was found.", moor)
        self.assertIn("No links.", moor)

    def test_shops_with_no_finding_are_named_and_a_marketplace_is_never_here(self):
        ebay = make_retailer("eBay", source_type=Retailer.Source.EBAY)
        self.load([finding()])
        html = self.page()
        self.assertIn('<li><a href="#not-looked-up">Not looked up yet: 2</a></li>', html)
        self.assertIn("Not checked yet: Kestrel Cards, Moor Toys.", html)
        self.assertNotIn("eBay", html)
        self.client.post(URL, {"action": "confirm", "shop": ebay.pk, "label": "caution"})
        self.assertEqual(self.trust(ebay), "")

    def test_text_from_a_file_is_never_markup(self):
        self.load([finding(reason='<script>alert(1)</script>', notes='"><img src=x onerror=alert(1)>',
                           sources=["https://a.example/?q=<b>"])])
        html = self.page()
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)

    def test_the_same_queries_however_many_shops(self):
        self.load()
        with CaptureQueriesContext(connection) as few:
            self.page()
        for n in range(6):
            shop = self.shop(f"Extra Shop {n}", f"extra-{n}", f"https://extra{n}.example/")
            ShopCheck.objects.create(retailer=shop, label="new", loaded_at=timezone.now())
        with CaptureQueriesContext(connection) as many:
            self.page()
        self.assertEqual(len(many), len(few))


class ConfirmTests(Base):
    def test_confirming_one_sets_the_owners_label_reason_and_link(self):
        self.load()
        response = self.client.post(URL, {"action": "confirm", "shop": self.kestrel.pk, "label": "caution",
                                          "note": "Mostly negative public reviews.",
                                          "reviews_url": "https://uk.reviews.example/review/kestrel.example"})
        self.assertRedirects(response, f"{URL}#shop-{self.kestrel.pk}", fetch_redirect_response=False)
        self.kestrel.refresh_from_db()
        self.assertEqual((self.kestrel.trust, self.kestrel.trust_note, self.kestrel.trust_on),
                         ("caution", "Mostly negative public reviews.", timezone.localdate()))
        self.assertEqual(self.kestrel.reviews_url, "https://uk.reviews.example/review/kestrel.example")
        self.assertTrue(self.kestrel.is_active)                       # not switched off unless he ticks it
        html = self.page()
        self.assertIn("<li>Waiting for you: 2</li>", html)
        self.assertIn("<li>Caution: 1</li>", html)
        self.assertNotIn("Labels to look at again", html)
        confirmed = html[html.index("<h2>Confirmed</h2>"):]
        self.assertIn('<span class="label label--caution">Caution</span>', confirmed)
        self.assertIn("Mostly negative public reviews.", confirmed)

    def test_he_may_give_another_label_than_the_one_proposed_or_none(self):
        self.load()
        self.client.post(URL, {"action": "confirm", "shop": self.kestrel.pk, "label": "new", "note": "Mixed reviews."})
        self.assertEqual(self.trust(self.kestrel), "new")
        self.client.post(URL, {"action": "confirm", "shop": self.kestrel.pk, "label": "", "note": "x"})
        self.kestrel.refresh_from_db()
        self.assertEqual((self.kestrel.trust, self.kestrel.trust_note, self.kestrel.trust_on), ("", "", None))
        self.assertIn("<li>Waiting for you: 3</li>", self.page())          # back among those waiting

    def test_a_shop_can_be_switched_off_in_the_same_tap(self):
        self.load()
        product = make_product(make_set(make_game()), name="Surging Sparks Booster Box")
        make_listing(product, self.kestrel, price="50.00")
        make_listing(product, self.harbour, price="90.00")
        html = self.client.post(URL, {"action": "confirm", "shop": self.kestrel.pk, "label": "caution",
                                      "note": "Mostly negative public reviews.", "hide": "1",
                                      "reviews_url": "https://uk.reviews.example/review/kestrel.example"}, follow=True).content.decode()
        self.assertIn("Kestrel Cards: Caution. Switched off: its prices leave the site within a few minutes.", html)
        self.kestrel.refresh_from_db()
        self.assertFalse(self.kestrel.is_active)
        page = self.client.get(product.get_absolute_url()).content.decode()
        self.assertNotIn("Kestrel Cards", page)
        self.assertIn("Harbour Games", page)

    def test_only_those_proposed_new_can_be_confirmed_together(self):
        # The site says of a Checked shop that its public reviews were read, so each is read by itself.
        self.load()
        html = self.page()
        self.assertIn("Confirm all 1 proposed New, not yet checked</button>", html)
        for label in ("Checked", "Caution"):
            self.assertNotIn(f"proposed {label}</button>", html)
        html = self.client.post(URL, {"action": "together", "label": "new"}, follow=True).content.decode()
        self.assertIn("1 shop confirmed as New, not yet checked.", html)
        self.assertEqual([self.trust(shop) for shop in (self.harbour, self.kestrel, self.moor)], ["", "", "new"])
        for label in ("checked", "caution"):
            html = self.client.post(URL, {"action": "together", "label": label}, follow=True).content.decode()
            self.assertIn("Only shops proposed New can be confirmed together.", html)
        self.assertEqual([self.trust(shop) for shop in (self.harbour, self.kestrel)], ["", ""])

    def test_confirming_together_leaves_a_label_already_given(self):
        self.load()
        shop_check.confirm(self.moor, "checked", "My own reading.", "")
        self.client.post(URL, {"action": "together", "label": "new"})
        self.moor.refresh_from_db()
        self.assertEqual((self.moor.trust, self.moor.trust_note), ("checked", "My own reading."))

    def second_look(self, label, **fields):
        return finding(slug="moor-toys", name="Moor Toys", label=label, **fields)

    def test_a_second_look_that_disagrees_with_his_label_comes_back_first(self):
        self.load()
        self.client.post(URL, {"action": "together", "label": "new"})            # Moor Toys: New
        shop_check.confirm(self.harbour, "checked", "Mostly positive public reviews.", "https://uk.reviews.example/h")
        self.assertNotIn("Looked up again", self.page())
        # Both are looked up again. Harbour Games gets the same answer; Moor Toys does not.
        self.load([finding(), self.second_look(
            "caution", rating_seen=1.9, review_count_seen=31,
            reason="Mostly negative public reviews, including orders not arriving.",
            sources=["https://uk.reviews.example/review/moortoys.example"])])
        self.assertEqual(self.trust(self.moor), "new")                           # his label stays until he changes it
        html = self.page()
        self.assertIn("<li>Waiting for you: 2</li>", html)                       # with the caution he never answered
        self.assertIn("<strong>1 looked up again, with a different answer from the label you gave.</strong>", html)
        self.assertIn("<li>New, not yet checked: 1</li>", html)                  # still counted under his label
        waiting = html[html.index("<h2>Waiting for you</h2>"):html.index("<h2>Confirmed</h2>")]
        confirmed = html[html.index("<h2>Confirmed</h2>"):]
        self.assertLess(waiting.index("Moor Toys"), waiting.index("Kestrel Cards"))
        self.assertIn("<strong>Looked up again.</strong> You labelled this shop New, not yet checked on "
                      f"{date_format(timezone.localdate(), 'j M Y')}. The newer finding proposes otherwise.", waiting)
        self.assertIn('<span class="label label--caution">Proposed: Caution</span>', waiting)
        self.assertNotIn("Moor Toys", confirmed)
        self.assertIn("Harbour Games", confirmed)
        self.assertEqual(html.count(f'id="shop-{self.moor.pk}"'), 1)
        # He reads it and answers: it leaves those waiting whichever label he gives, and is not raised again.
        self.client.post(URL, {"action": "confirm", "shop": self.moor.pk, "label": "new", "note": "Read. Too few to say."})
        self.assertNotIn("Looked up again", self.page())
        self.load([self.second_look("caution")])
        html = self.page()
        self.assertNotIn("Looked up again", html)
        self.assertIn("<li>Waiting for you: 1</li>", html)

    def test_a_shop_looked_up_again_is_never_swept_up_with_the_others(self):
        self.load()
        shop_check.confirm(self.harbour, "checked", "Mostly positive public reviews.", "https://uk.reviews.example/h")
        self.load([finding(label="new")])                                        # Harbour Games, looked up again: New
        html = self.page()
        self.assertIn("Looked up again", html)
        self.assertIn("Confirm all 1 proposed New, not yet checked</button>", html)   # Moor Toys alone
        self.client.post(URL, {"action": "together", "label": "new"})
        self.assertEqual([self.trust(self.harbour), self.trust(self.moor)], ["checked", "new"])

    def test_a_label_reaches_the_site_only_once_he_confirms_it(self):
        # A finding is his to read: nothing of it is shown. His own label and reason are (web/tests_shop_labels.py).
        self.load()
        product = make_product(make_set(make_game()), name="Surging Sparks Booster Box")
        make_listing(product, self.kestrel, price="50.00")
        before = self.client.get(product.get_absolute_url()).content.decode()
        self.assertIn("Kestrel Cards", before)
        for words in ("<strong>Caution</strong>", "Mostly negative public reviews", "orders never arrived",
                      "from 14 reviews"):
            self.assertNotIn(words, before)
        self.client.post(URL, {"action": "confirm", "shop": self.kestrel.pk, "label": "caution",
                               "note": "Mostly negative public reviews.",
                               "reviews_url": "https://uk.reviews.example/review/kestrel.example"})
        cache.clear()
        after = self.client.get(product.get_absolute_url()).content.decode()
        self.assertIn("<strong>Caution</strong>", after)
        self.assertIn("Mostly negative public reviews.", after)
        # Never what the search showed of a review site's own scores, nor the complaints he read.
        for words in ("orders never arrived", "from 14 reviews", "Trustpilot"):
            self.assertNotIn(words, after)


class RulesTests(Base):
    """The Geek Native brief, 21 Dec 2026: "consistent, evidence-based criteria", "avoid unsupported allegations", and
    "review existing classifications against the updated criteria"."""

    LINK = "https://uk.reviews.example/review/kestrel.example"

    def test_a_caution_needs_a_reason_a_link_and_no_conclusion(self):
        for note, link, why in (("", self.LINK, "needs a reason shoppers can read"),
                                ("Several reviews report orders not received.", "", "needs something a shopper can check"),
                                ("This shop is a scam.", self.LINK, "“scam”, which is a conclusion about the business"),
                                ("Sold fake boxes.", self.LINK, "“fake”, which is a conclusion")):
            html = self.client.post(URL, {"action": "confirm", "shop": self.kestrel.pk, "label": "caution", "note": note,
                                          "reviews_url": link}, follow=True).content.decode()
            self.assertIn("Kestrel Cards: not saved.", html)
            self.assertIn(why, html)
            self.assertEqual(self.trust(self.kestrel), "")
        self.assertFalse(ShopNote.objects.exists())
        self.client.post(URL, {"action": "confirm", "shop": self.kestrel.pk, "label": "caution", "reviews_url": self.LINK,
                               "note": "Several reviews this year report orders not received."})
        self.assertEqual(self.trust(self.kestrel), "caution")

    def test_an_approved_sourced_fact_stands_in_for_the_link(self):
        ShopEvidence.objects.create(retailer=self.kestrel, kind="other", statement="A notice about it was published.",
                                    source_url="https://notice.example/1", checked_on=timezone.localdate(), approved=True)
        shop_check.confirm(self.kestrel, "caution", "An official notice was published about it.", "")
        self.assertEqual(self.trust(self.kestrel), "caution")

    def test_every_label_given_changed_or_taken_off_is_in_the_shops_history(self):
        self.client.post(URL, {"action": "confirm", "shop": self.kestrel.pk, "label": "checked", "reviews_url": self.LINK})
        self.client.post(URL, {"action": "confirm", "shop": self.kestrel.pk, "label": "caution", "reviews_url": self.LINK,
                               "note": "Several reviews report orders not received."})
        self.client.post(URL, {"action": "confirm", "shop": self.kestrel.pk, "label": ""})
        rows = list(ShopNote.objects.filter(reason="labelled").order_by("pk"))
        self.assertEqual([row.note for row in rows],
                         ["no label to Checked.", "Checked to Caution. Several reviews report orders not received.",
                          "Caution to no label."])
        self.assertEqual({row.by for row in rows}, {self.user.get_username()})

    def test_labels_the_rules_no_longer_support_or_long_unread_come_back(self):
        self.load()
        Retailer.objects.filter(pk=self.harbour.pk).update(
            trust="checked", trust_on=timezone.localdate(), reviews_url=self.LINK)   # given before labels were recorded
        html = self.page()
        again = html[html.index("Labels to look at again (1)"):]
        self.assertIn("when labels could be confirmed many at once", again)
        shop_check.confirm(self.harbour, "checked", "Mostly positive public reviews.", self.LINK)
        self.assertNotIn("Labels to look at again", self.page())
        self.harbour.refresh_from_db()
        found, today = self.harbour.shop_check, timezone.localdate()
        self.assertEqual(shop_check.look_again(self.harbour, found, True, today), [])
        self.assertIn("over six months ago", shop_check.look_again(self.harbour, None, True, today + timedelta(days=200))[0])
        found.rating_seen, found.review_count_seen = Decimal("3.4"), 6
        found.newest_review = today - timedelta(days=500)
        why = " ".join(shop_check.look_again(self.harbour, found, True, today))
        for words in ("under the 4 Shop checked needs", "Only 6 reviews were seen", "over a year ago"):
            self.assertIn(words, why)

    def test_a_caution_with_too_little_behind_it_comes_back_but_no_label_never_does(self):
        self.load()
        shop_check.confirm(self.kestrel, "caution", "Mostly negative public reviews.", self.LINK)
        found = ShopCheck.objects.get(retailer=self.kestrel)
        self.assertEqual(shop_check.look_again(self.kestrel, found, True), [])   # 2.1 from 14, with complaints
        found.rating_seen, found.review_count_seen, found.complaints = Decimal("3.6"), 2, ""
        why = " ".join(shop_check.look_again(self.kestrel, found, True))
        self.assertIn("not under 3", why)
        self.assertIn("under the 5 a Caution needs", why)
        self.moor.trust = "new"                      # too little to say: nothing is shown, so nothing to look at again
        self.assertEqual(shop_check.look_again(self.moor, None, False), [])

    def test_whether_a_shop_pays_plays_no_part(self):
        self.load()
        found = ShopCheck.objects.get(retailer=self.harbour)
        plain = [shop_check.look_again(self.harbour, found, False), shop_check.why_not(self.harbour, "caution", "", "")]
        self.harbour.affiliate_url_template = "https://network.example/?u={url}"
        self.assertEqual(plain, [shop_check.look_again(self.harbour, found, False),
                                 shop_check.why_not(self.harbour, "caution", "", "")])


class LookButtonTests(Base):
    """The owner, 4 Dec 2026: "a button that says check shops that haven't been checked yet, and then it can go onto
    each of those shops and check if it can find the Trustpilot review or not. And if it can, then I'll manually
    accept or not"."""

    PAGES = {"https://harbourgames.example/": '<a href="https://uk.trustpilot.com/review/harbourgames.example">Trustpilot</a>',
             "https://www.kestrel.example/": "<p>Sealed cards.</p>",
             "https://moortoys.example/robots.txt": "User-agent: *\nDisallow: /\n"}

    def test_the_button_puts_the_unchecked_shops_in_line_and_reads_nothing_itself(self):
        html = self.page()
        self.assertIn('<input type="hidden" name="action" value="look"><p><button type="submit" class="button default">'
                      "Check shops not checked yet (3)</button>", html)
        self.assertIn("Trustpilot itself is not read", html)
        # At the top, beside the counts, never under the list of shops confirmed (the owner, 4 Dec 2026: "I can't
        # see the button", with 143 confirmed shops above it).
        self.assertLess(html.index("Check shops not checked yet"), html.index("Load a findings file"))
        self.assertEqual(html.count("Check shops not checked yet"), 1)
        with mock.patch("catalogue.shop_adding.public_get") as reader:
            response = self.client.post(URL, {"action": "look"})
            reader.assert_not_called()                     # the page only asks: the reader does the looking
        self.assertEqual(response["Location"], URL + "#not-looked-up")
        self.assertEqual(ShopLookup.objects.filter(status=ShopLookup.Status.WAITING).count(), 3)
        html = self.page()
        self.assertIn("<strong>Looking at 3 shops now.</strong>", html)
        self.assertNotIn("Check shops not checked yet", html)   # nothing left to ask for
        self.assertNotIn('http-equiv="refresh"', html)          # never reloads over a reason he is typing

    def test_what_the_reader_found_is_his_to_accept_or_not(self):
        self.client.post(URL, {"action": "look"})
        shop_lookup.look_waiting(get=site(self.PAGES))
        html = self.page()
        # A link found: among those waiting, proposed New, with the link to open. No label is set.
        card = html[html.index('id="shop-%d"' % self.harbour.pk):]
        card = card[:card.index("</form>")]
        self.assertIn("Proposed: New, not yet checked", card)
        self.assertIn('<a href="https://uk.trustpilot.com/review/harbourgames.example" target="_blank" '
                      'rel="noopener noreferrer nofollow">', card)
        self.assertIn("Its reviews have not been read", card)
        self.assertIn('name="reviews_url" value="https://uk.trustpilot.com/review/harbourgames.example"', card)
        self.assertEqual(self.trust(self.harbour), "")
        # No link: listed with where its page would be, for him to open himself.
        self.assertIn("<h3>No Trustpilot link on its home page</h3>", html)
        self.assertIn('<a href="https://uk.trustpilot.com/review/kestrel.example" target="_blank" '
                      'rel="noopener noreferrer nofollow">Open where its Trustpilot page would be</a>', html)
        # Not read: listed with why.
        self.assertIn("<h3>Could not be read</h3>", html)
        self.assertIn("Its website asks readers like ours to stay out. Nothing is worked round.", html)
        self.assertIn('<li><a href="#not-looked-up">Not looked up yet: 2</a></li>', html)
        # A shop with no link can still be given his label there, once he has looked for himself: New unless he says.
        kestrel = html[html.index('id="shop-%d"' % self.kestrel.pk):]
        kestrel = kestrel[:kestrel.index("</li>")]
        self.assertIn("<summary>Label this shop</summary>", kestrel)
        self.assertIn('<option value="new" selected>New, not yet checked</option>', kestrel)
        self.assertIn('name="reviews_url" maxlength="300">', kestrel)     # never filled in with a guess
        self.client.post(URL, {"action": "confirm", "shop": self.kestrel.pk, "label": "checked",
                               "note": "Mostly positive public reviews.", "reviews_url": ""})
        self.assertEqual(self.trust(self.kestrel), "checked")
        # He accepts the one found, after reading it.
        self.client.post(URL, {"action": "confirm", "shop": self.harbour.pk, "label": "checked",
                               "note": "Mostly positive public reviews.",
                               "reviews_url": "https://uk.trustpilot.com/review/harbourgames.example"})
        self.assertEqual(self.trust(self.harbour), "checked")

    def test_the_shops_with_no_link_are_only_read_again_when_he_asks(self):
        self.client.post(URL, {"action": "look"})
        shop_lookup.look_waiting(get=site(self.PAGES))
        self.client.post(URL, {"action": "look"})
        self.assertFalse(ShopLookup.objects.filter(status=ShopLookup.Status.WAITING).exists())
        self.assertIn('<input type="hidden" name="action" value="look_again"><p><button type="submit" class="button">'
                      "Check these 2 again</button>", self.page())
        self.client.post(URL, {"action": "look_again"})
        self.assertEqual(set(ShopLookup.objects.filter(status=ShopLookup.Status.WAITING).values_list("retailer", flat=True)),
                         {self.kestrel.pk, self.moor.pk})

    def test_a_shop_switched_off_is_named_and_never_put_in_line(self):
        Retailer.objects.filter(pk=self.moor.pk).update(is_active=False)
        self.assertIn("Check shops not checked yet (2)", self.page())
        self.assertIn("Switched off, so not read: Moor Toys.", self.page())
        self.client.post(URL, {"action": "look"})
        self.assertFalse(ShopLookup.objects.filter(retailer=self.moor).exists())

    def test_the_page_costs_the_same_queries_with_looks_kept(self):
        with CaptureQueriesContext(connection) as before:
            self.page()
        self.client.post(URL, {"action": "look"})
        shop_lookup.look_waiting(get=site(self.PAGES))
        with CaptureQueriesContext(connection) as after:
            self.page()
        self.assertEqual(len(after), len(before))
