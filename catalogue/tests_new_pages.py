"""Claude checks each new page a shop read makes before it goes live (catalogue/new_pages.py). Winston's Emporium
listed 32 loose Chinese Pikachu cards as "Pikachu Collection 30th Anniversary", and the site made a Collection box
page in English (the owner, 1 Nov 2026: "How did this get through")."""

import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import autopilot, judge, new_pages
from .importers import Offer, apply_offers
from .models import CheckAnswer, ClaudeAsk, ClaudeJudge, Listing, NewPage, Product, Retailer
from .testing import make_game, make_retailer
from .tests_judge import Base, error, usage

PIKACHU = "Pikachu Collection 30th Anniversary"
PHOTO = "https://cdn.shopify.com/s/files/1/1021/0934/8222/files/04279F46.jpg?v=1791294333"


def answer(page, verdict="sealed", confidence="high", language="English", reason="The photo shows a sealed box.",
           photo_language=None):
    body = json.dumps({"page": page, "verdict": verdict, "confidence": confidence, "language": language,
                       "photo_language": language if photo_language is None else photo_language, "reason": reason})
    return SimpleNamespace(stop_reason="end_turn", stop_details=None, model=new_pages.PAGE_MODEL, id="msg_1",
                           content=[SimpleNamespace(type="text", text=body)], usage=usage(1200, 120))


class PageClient:
    """Answers each question through ``reply(page key, params)``."""

    def __init__(self, reply=None):
        self.sent = []
        self.reply = reply or (lambda page, params: answer(page))
        self.messages = SimpleNamespace(create=self.create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **params):
        self.sent.append(params)
        text = next(block["text"] for block in params["messages"][0]["content"] if block["type"] == "text")
        return self.reply(json.loads(text[len("<evidence>"):-len("</evidence>")])["page"], params)


class NewPageTests(Base):
    def setUp(self):
        super().setUp()
        self.shop = make_retailer("Winston's Emporium", source_type=Retailer.Source.SHOPIFY)
        ClaudeJudge.objects.update_or_create(pk=1, defaults={"monthly_budget_usd": Decimal("20")})
        # What PAGE_MODEL's look does. FIRST_MODEL's quick look before it is FirstLookTests'.
        patcher = mock.patch.object(new_pages, "FIRST_MODEL", "")
        patcher.start()
        self.addCleanup(patcher.stop)

    def read(self, title=PIKACHU, description="All chinese 30 Pikachus + 2 x Pikachus EX", url="https://winstons.example/products/pika"):
        offer = Offer(title=title, url=url, price=Decimal("40.00"), image=PHOTO, vendor="Pokémon",
                      tags=("game:pokemon", "set:30th"), description=description)
        apply_offers(self.shop, [offer], complete=False)
        return Product.objects.get(name=title)

    def run_pages(self, reply=None, **kwargs):
        client = PageClient(reply)
        return client, new_pages.run(client=client, **kwargs)

    def test_while_claude_can_act_a_new_page_waits_off_the_site(self):
        self.switch_on()
        product = self.read()
        self.assertFalse(product.is_active)
        self.assertEqual(product.new_page.status, NewPage.Status.WAITING)
        self.assertEqual(self.client.get(product.get_absolute_url()).status_code, 404)

    def test_while_claude_cannot_act_it_goes_up_at_once_and_is_checked_later(self):
        self.switch_on(may_act=False)
        product = self.read()
        self.assertTrue(product.is_active)
        self.assertEqual(product.new_page.status, NewPage.Status.UNCHECKED)
        # A machine with Claude switched off in its settings keeps no record at all.
        with override_settings(RIPRAPTOR_CLAUDE=False):
            other = self.read(title="Ascended Heroes Elite Trainer Box", url="https://winstons.example/products/etb")
        self.assertTrue(other.is_active)
        self.assertFalse(NewPage.objects.filter(product=other).exists())

    def test_a_sealed_answer_puts_the_page_up_with_undo(self):
        self.switch_on()
        product = self.read(title="Ascended Heroes Elite Trainer Box", description="Nine booster packs and sleeves.")
        client, result = self.run_pages()
        product.refresh_from_db()
        self.assertTrue(product.is_active)
        self.assertEqual(product.new_page.status, NewPage.Status.SEALED)
        self.assertEqual((result.asked, result.published), (1, 1))
        done = CheckAnswer.objects.get(kind=CheckAnswer.Kind.PUBLISH)
        self.assertEqual(done.what, "Put Ascended Heroes Elite Trainer Box on the site")
        self.assertTrue(done.why.startswith("Claude: "))
        # Claude was shown the shop's photo, resized, and the shop's own words.
        params = client.sent[0]
        self.assertEqual(params["model"], "claude-sonnet-5-5")
        picture, text = params["messages"][0]["content"]
        self.assertEqual(picture["source"]["url"], PHOTO + "&width=640")
        self.assertIn("Nine booster packs and sleeves.", text["text"])
        # Undo is the owner saying it is not sealed: off, and it stays off.
        self.assertIn("is off the site", autopilot.undo(done))
        product.refresh_from_db()
        self.assertFalse(product.is_active)
        self.assertEqual((product.new_page.status, product.new_page.by_owner), (NewPage.Status.NOT_SEALED, True))
        self.assertEqual(ClaudeAsk.objects.get().owner_answer, "not_sealed")

    def test_the_pikachu_lot_stays_off_and_never_comes_back(self):
        self.switch_on()
        product = self.read()
        _client, result = self.run_pages(lambda page, params: answer(
            page, "not_sealed", "high", "Simplified Chinese", "The description counts 32 Pikachu cards, a lot of singles."))
        product.refresh_from_db()
        self.assertFalse(product.is_active)
        self.assertEqual(product.new_page.status, NewPage.Status.NOT_SEALED)
        self.assertEqual(result.kept_off, 1)
        self.assertEqual(CheckAnswer.objects.get(kind=CheckAnswer.Kind.NOT_SEALED).what,
                         f"Kept {PIKACHU} off the site: not a sealed product")
        # The shop's next read keeps its listing on the page, off the site, and makes no new page.
        self.read()
        self.assertEqual(Product.objects.filter(name=PIKACHU).count(), 1)
        self.assertEqual(Listing.objects.get(retailer=self.shop).product_id, product.pk)
        self.assertFalse(Product.objects.get(pk=product.pk).is_active)

    def test_unsure_low_or_another_language_waits_for_the_owner(self):
        self.switch_on()
        cases = [("unsure", "medium", "English"), ("sealed", "low", "English"), ("sealed", "high", "Simplified Chinese")]
        for i, (verdict, confidence, language) in enumerate(cases):
            with self.subTest(verdict=verdict, confidence=confidence, language=language):
                product = self.read(title=f"Pikachu Collection {i}", url=f"https://winstons.example/products/p{i}")
                self.run_pages(lambda page, params: answer(page, verdict, confidence, language))
                product.refresh_from_db()
                self.assertFalse(product.is_active)
                self.assertEqual(product.new_page.status, NewPage.Status.UNSURE)
        page = NewPage.objects.get(product__name="Pikachu Collection 2")
        self.assertEqual(page.reason, "Claude reads it as Simplified Chinese, and the page says English")
        # On Things to check, with a button each way.
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))
        html = self.client.get(reverse("checks")).content.decode()
        self.assertIn("New pages to check (3)", html)
        self.assertIn('value="Put it on the site"', html)
        response = self.client.post(reverse("checks"), {"action": "page_up", "page": page.pk}, follow=True)
        self.assertContains(response, "Pikachu Collection 2 is on the site.")
        page.refresh_from_db()
        self.assertEqual((page.status, page.by_owner, page.product.is_active), (NewPage.Status.SEALED, True, True))

    def test_a_stock_photo_in_another_language_never_holds_a_page_the_shops_words_name(self):
        """The owner, 2 Nov 2026: "Why is Claude being silly with languages". Titan Cards' Korean Ancient Roar pack
        showed the Japanese pack, and waited for him."""
        self.switch_on()
        title = "Ancient Roar SV4K Korean Booster Pack"
        product = self.read(title=title, description="Korean booster pack, 5 cards.",
                            url="https://titan.example/products/sv4k")
        self.run_pages(lambda page, params: answer(page, language="Korean", photo_language="Japanese",
                                                   reason="The title names a Korean sealed booster pack."))
        product.refresh_from_db()
        self.assertTrue(product.is_active)
        self.assertEqual(product.new_page.status, NewPage.Status.SEALED)
        done = CheckAnswer.objects.get(kind=CheckAnswer.Kind.PUBLISH)
        self.assertEqual(done.why, "Claude: The title names a Korean sealed booster pack. The shop's photo shows the "
                                   "Japanese edition, and its words say Korean.")
        self.assertIn("The writing in the photo decides it only when the shop's words name no language",
                      new_pages.SYSTEM_PROMPT)

    def test_pages_held_for_a_photos_language_before_are_asked_again_once(self):
        self.switch_on()
        product = self.read(title="Snow Hazard Japanese Booster Pack", description="Japanese booster pack.",
                            url="https://emporium.example/products/sv2p")
        NewPage.objects.filter(product=product).update(
            status=NewPage.Status.UNSURE, reason="Claude reads the cards as Traditional Chinese, and the page says Japanese")
        Product.objects.filter(pk=product.pk).update(is_active=False)
        self.run_pages(lambda page, params: answer(page, language="Traditional Chinese", photo_language="Traditional Chinese",
                                                   reason="The description and the box both say Traditional Chinese."))
        page = NewPage.objects.get(product=product)
        self.assertEqual(page.status, NewPage.Status.UNSURE)
        self.assertEqual(page.reason, "Claude reads it as Traditional Chinese, and the page says Japanese")
        # Its reason is the new one, so it is not asked a third time.
        client, _ = self.run_pages(lambda page, params: answer(page))
        self.assertEqual(client.sent, [])
        # The owner sees what decided it, as Claude put it.
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))
        self.assertContains(self.client.get(reverse("checks")),
                            "Claude reads it as Traditional Chinese, and the page says Japanese. Claude: The description "
                            "and the box both say Traditional Chinese.")

    def test_a_photo_anthropic_will_not_take_is_left_out_next_time(self):
        import anthropic

        self.switch_on()
        product = self.read()
        self.run_pages(lambda page, params: (_ for _ in ()).throw(error(anthropic.BadRequestError, 400, "invalid_request_error",
                                                                          "Could not fetch the image")))
        page = NewPage.objects.get(product=product)
        self.assertTrue(page.no_picture)
        self.assertEqual(page.status, NewPage.Status.WAITING)
        client, _ = self.run_pages()
        self.assertEqual([block["type"] for block in client.sent[0]["messages"][0]["content"]], ["text"])

    def test_pages_go_up_unchecked_when_claude_cannot_act_and_are_checked_later(self):
        self.switch_on()
        product = self.read()
        ClaudeJudge.objects.filter(pk=1).update(enabled=False)
        _client, result = self.run_pages()
        product.refresh_from_db()
        self.assertTrue(product.is_active)
        self.assertEqual((product.new_page.status, result.released, result.asked), (NewPage.Status.UNCHECKED, 1, 0))
        # Back on: Claude checks it and takes it off.
        ClaudeJudge.objects.filter(pk=1).update(enabled=True)
        self.run_pages(lambda page, params: answer(page, "not_sealed", "high"))
        product.refresh_from_db()
        self.assertFalse(product.is_active)
        self.assertEqual(CheckAnswer.objects.get().what, f"Took {PIKACHU} off the site: not a sealed product")

    def test_a_page_waiting_too_long_goes_up(self):
        self.switch_on()
        product = self.read()
        NewPage.objects.filter(product=product).update(created_at=timezone.now() - new_pages.HOLD_LIMIT - timedelta(minutes=1))
        self.assertEqual(new_pages.release(), 1)
        product.refresh_from_db()
        self.assertTrue(product.is_active)

    def test_an_answer_that_cannot_be_read_twice_waits_for_the_owner(self):
        self.switch_on()
        product = self.read()
        broken = lambda page, params: SimpleNamespace(stop_reason="end_turn", stop_details=None, model=new_pages.PAGE_MODEL,
                                                      content=[SimpleNamespace(type="text", text="no")], usage=usage())
        for _ in range(new_pages.RETRIES + 1):
            self.run_pages(broken)
        page = NewPage.objects.get(product=product)
        self.assertEqual(page.status, NewPage.Status.UNSURE)
        self.assertFalse(Product.objects.get(pk=product.pk).is_active)

    def test_the_monthly_limit_stops_the_run(self):
        self.switch_on()
        product = self.read()
        # Reached during the run: nothing more is sent, and the page keeps waiting.
        with mock.patch.object(judge, "spent_this_month", side_effect=[0, 19_999_000]):
            client, result = self.run_pages()
        self.assertEqual(client.sent, [])
        self.assertIn("monthly limit", result.note)
        self.assertEqual(NewPage.objects.get(product=product).status, NewPage.Status.WAITING)
        # Reached already: Claude cannot act, so the page goes up unchecked rather than waiting a month.
        with mock.patch.object(judge, "spent_this_month", return_value=19_999_000):
            client, result = self.run_pages()
        self.assertEqual((client.sent, result.released), ([], 1))
        self.assertTrue(Product.objects.get(pk=product.pk).is_active)

    def test_the_command_reports_the_run(self):
        from io import StringIO

        out = StringIO()
        with override_settings(RIPRAPTOR_CLAUDE=False):
            call_command("check_new_pages", stdout=out)
        self.assertIn("New pages: asked 0", out.getvalue())

    def test_what_claude_sorts_lists_new_pages(self):
        self.switch_on()
        self.read()
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))
        html = self.client.get(reverse("checks")).content.decode()
        job = html[html.index('data-job="pages"'):]
        job = job[:job.index("</li>")]
        self.assertIn("<b>New pages</b>", job)
        self.assertIn("Left 1: 1 for Claude.", job)


class NearNameTests(Base):
    """A page whose name comes close to a product already here may be that product under other words. The Geek Native
    brief, 21 Dec 2026: "ambiguous or unsuccessful matches" go to a person, so it is never put up without a check."""

    OURS = "30th Celebration Battle Deck Espeon ex"
    THEIRS = "30th Celebration Tin Battle Deck Espeon ex"

    def setUp(self):
        super().setUp()
        from .testing import make_product

        self.shop = make_retailer("Winston's Emporium", source_type=Retailer.Source.SHOPIFY)
        ClaudeJudge.objects.update_or_create(pk=1, defaults={"monthly_budget_usd": Decimal("20")})
        make_product(self.set, name=self.OURS, slug="espeon-deck", product_type="deck")

    read = NewPageTests.read

    def test_with_claude_unable_to_check_it_waits_for_the_owner_off_the_site(self):
        product = self.read(self.THEIRS, "A tin with the deck inside.", "https://winstons.example/products/espeon-tin")
        self.assertFalse(product.is_active)
        page = product.new_page
        self.assertEqual((page.status, page.near), (new_pages.Status.UNSURE, self.OURS))
        self.assertIn(f"Its name is close to {self.OURS}", page.reason)
        self.assertIn(page, new_pages.for_owner())

    def test_with_claude_stalled_it_goes_to_the_owner_and_not_up_unchecked(self):
        self.switch_on()
        product = self.read(self.THEIRS, "A tin with the deck inside.", "https://winstons.example/products/espeon-tin")
        self.assertEqual(product.new_page.status, new_pages.Status.WAITING)
        plain = self.read()                                       # nothing here is named much like this one
        self.assertEqual(plain.new_page.near, "")
        late = timezone.now() + new_pages.HOLD_LIMIT + timedelta(minutes=1)
        self.assertEqual(new_pages.release(late), 1)              # the plain one alone
        product, plain = (Product.objects.get(pk=page.pk) for page in (product, plain))
        self.assertEqual((product.is_active, product.new_page.status), (False, new_pages.Status.UNSURE))
        self.assertEqual((plain.is_active, plain.new_page.status), (True, new_pages.Status.UNCHECKED))


class WithoutClaudeTests(TestCase):
    def test_nothing_changes_for_a_shop_read_on_a_machine_without_claude(self):
        make_game()
        shop = make_retailer("Harbour Games")
        apply_offers(shop, [Offer(title="Pokemon Ascended Heroes Elite Trainer Box", url="https://h.example/etb",
                                  price=Decimal("49.99"))], complete=False)
        product = Product.objects.get()
        self.assertTrue(product.is_active)
        self.assertFalse(NewPage.objects.exists())


def answer_same(page, same_as, confidence="high", reason="The shop's deck is the 30th Celebration Espeon ex deck."):
    body = json.dumps({"page": page, "verdict": "sealed", "confidence": confidence, "language": "English",
                       "photo_language": "English", "same_as": same_as, "reason": reason})
    return SimpleNamespace(stop_reason="end_turn", stop_details=None, model=new_pages.PAGE_MODEL, id="msg_1",
                           content=[SimpleNamespace(type="text", text=body)], usage=usage(1200, 120))


class FirstLookTests(Base):
    """A quick look first, at a twentieth of the price (the owner, 28 Dec 2026: "Is there a more economical way?")."""

    read, run_pages = NewPageTests.read, NewPageTests.run_pages

    def setUp(self):
        super().setUp()
        self.shop = make_retailer("Winston's Emporium", source_type=Retailer.Source.SHOPIFY)
        ClaudeJudge.objects.update_or_create(pk=1, defaults={"monthly_budget_usd": Decimal("20")})
        self.switch_on()

    def by_model(self, quick, careful=None):
        """Replies by the model asked, each as itself."""
        def reply(key, params):
            found = quick(key) if params["model"] == new_pages.FIRST_MODEL else (careful or answer)(key)
            found.model = params["model"]
            return found
        return reply

    def models(self, client):
        return [params["model"] for params in client.sent]

    def etb(self):
        return self.read(title="Ascended Heroes Elite Trainer Box", description="Nine booster packs and sleeves.",
                         url="https://winstons.example/products/etb")

    def test_a_plain_sealed_product_costs_one_quick_look(self):
        product = self.etb()
        client, result = self.run_pages(self.by_model(answer))
        product.refresh_from_db()
        self.assertEqual(self.models(client), ["claude-haiku-5-5"])
        self.assertEqual((product.is_active, result.published, result.second), (True, 1, 0))
        ask = ClaudeAsk.objects.get()
        self.assertEqual((ask.model_asked, ask.action), ("claude-haiku-5-5", ClaudeAsk.Action.ACTED))
        self.assertLess(ask.cost_micros * 15, judge.price_usage(usage(1200, 120), "claude-sonnet-5-5"))

    def test_anything_else_gets_the_careful_look_which_decides(self):
        doubts = (lambda key: answer(key, "not_sealed"), lambda key: answer(key, "unsure", "low"),
                  lambda key: answer(key, confidence="medium"), lambda key: answer(key, language="Japanese"),
                  lambda key: SimpleNamespace(stop_reason="max_tokens", stop_details=None, id="m", content=[],
                                              usage=usage(1200, 120)))
        for n, doubt in enumerate(doubts):
            with self.subTest(n=n):
                Product.objects.filter(name__startswith="Ascended").delete()
                ClaudeAsk.objects.all().delete()
                product = self.etb()
                client, result = self.run_pages(self.by_model(doubt))
                product.refresh_from_db()
                self.assertEqual(self.models(client), ["claude-haiku-5-5", "claude-sonnet-5-5"])
                self.assertEqual((product.is_active, result.published, result.second), (True, 1, 1))

    def test_a_page_like_one_on_the_site_goes_straight_to_the_careful_look(self):
        from .testing import make_product

        make_product(self.set, name="Ascended Heroes Elite Trainer Box Mega Dragonite", slug="ah-dragonite")
        Product.objects.update(product_set=None)
        self.etb()
        client, _result = self.run_pages(self.by_model(answer))
        self.assertEqual(self.models(client), ["claude-sonnet-5-5"])

    def test_with_no_money_for_careful_looks_quick_ones_go_on_and_are_not_paid_for_twice(self):
        from .models import ClaudeJob

        ClaudeJob.objects.create(name="pages", monthly_budget_usd=Decimal("0.10"))
        lot, etb = self.read(), self.etb()
        reply = self.by_model(lambda key: answer(key, "not_sealed" if key == f"page-{lot.pk}" else "sealed"))
        client, result = self.run_pages(reply)
        for product in (lot, etb):
            product.refresh_from_db()
        self.assertEqual((lot.is_active, etb.is_active, set(self.models(client))), (False, True, {"claude-haiku-5-5"}))
        self.assertIn("Quick looks go on", result.note)
        client, _result = self.run_pages(reply)
        self.assertEqual(client.sent, [])
        line = judge.job_state("pages", ClaudeJob.objects.get(), judge.spent_by_job()["pages"], timezone.now(), "")
        self.assertIn("enough for quick looks", line)


class PaidOnceTests(NewPageTests):
    """The owner, 28 Dec 2026, of $49.76 and 13,450 questions in a month: "Do we need to check every new page as it
    rinses the api"."""

    def read_again(self, price="1.50"):
        offer = Offer(title="Pokemon Ruler of the Black Flame Japanese Booster Pack", price=Decimal(price),
                      url="https://jk.example/products/flame", description="One pack.")
        apply_offers(self.shop, [offer], complete=False)
        return Product.objects.get(name__startswith="Ruler of the Black Flame")

    def test_a_cheap_pack_is_not_taken_down_each_hour_and_made_again(self):
        from django.core.management import call_command

        self.switch_on()
        first = self.read_again()
        self.run_pages(lambda key, params: answer_japanese(key))
        call_command("tidy_catalogue", verbosity=0)
        self.assertEqual(self.read_again().pk, first.pk)
        # Anything else that cheap is still loose parts, and so is a pack under the least a pack costs.
        Product.objects.filter(pk=first.pk).update(product_type="tin")
        call_command("tidy_catalogue", verbosity=0)
        self.assertFalse(Product.objects.filter(pk=first.pk).exists())

    def test_a_page_made_again_is_settled_from_the_answer_already_paid_for(self):
        self.switch_on()
        first = self.read_again("3.50")
        self.run_pages(lambda key, params: answer_japanese(key))
        self.assertEqual(ClaudeAsk.objects.count(), 1)
        first.delete()
        again = self.read_again("3.75")
        self.assertFalse(again.is_active)
        client, result = self.run_pages(lambda key, params: answer_japanese(key))
        again.refresh_from_db()
        self.assertEqual((len(client.sent), result.asked, result.published, again.is_active), (0, 0, 1, True))
        # Undone by the owner since, the answer is not used again.
        CheckAnswer.objects.update(undone_at=timezone.now())
        again.delete()
        self.read_again("3.75")
        client, result = self.run_pages(lambda key, params: answer_japanese(key))
        self.assertEqual(len(client.sent), 1)


def answer_japanese(page):
    found = answer_same(page, "")
    found.content[0].text = found.content[0].text.replace("English", "Japanese")
    return found


class AlreadyOnTheSiteTests(NewPageTests):
    """A new page for a product already on the site. The owner, 30 Nov 2026, of three pages for one 30th Celebration
    deck: "What is Claude checking if it's letting this shit go... I need it to be better than this"."""

    def setUp(self):
        super().setUp()
        from .testing import make_listing, make_product, make_set

        self.game = self.set.game
        self.thirty = make_set(self.game, name="30th Celebration", slug="30th-celebration")
        self.deck = make_product(self.thirty, name="30th Celebration Battle Deck Espeon ex", slug="espeon-deck",
                                 product_type="deck")
        self.umbreon = make_product(self.thirty, name="30th Celebration Battle Deck Umbreon ex", slug="umbreon-deck",
                                    product_type="deck")
        self.tin = make_product(self.thirty, name="30th Celebration Espeon ex Tin", slug="espeon-tin",
                                product_type="tin")
        self.etb = make_product(self.thirty, name="30th Celebration Elite Trainer Box", slug="thirty-etb")
        for n, product in enumerate((self.deck, self.umbreon, self.tin, self.etb)):
            make_listing(product, make_retailer(f"Cards & Games {n}"), price="22.48")

    def espeon_page(self):
        """The page a shop's read made for "Espeon ex" (JK Games' title, its category a deck), waiting off the site
        for Claude as importers.create_from_offer leaves one."""
        from .testing import make_listing, make_product

        product = make_product(self.thirty, name="Espeon ex", slug=f"espeon-ex-{Product.objects.count()}",
                               product_type="deck", is_active=False)
        make_listing(product, self.shop, price="23.49", title="Espeon ex",
                     url=f"https://jk.example/products/espeon-ex-{product.pk}",
                     description="30th Celebration Battle Deck: a ready to play 60 card deck.")
        new_pages.note_new(product, new_pages.Status.WAITING)
        return product

    def test_claude_is_shown_the_likeliest_products_already_up(self):
        self.switch_on()
        page = self.espeon_page()
        client, _result = self.run_pages()
        text = next(block["text"] for block in client.sent[0]["messages"][0]["content"] if block["type"] == "text")
        evidence = json.loads(text[len("<evidence>"):-len("</evidence>")])
        shown = [row["name"] for row in evidence["on_site"]]
        # Espeon's own products first; never one sharing no word with it, but for one of its kind where it has none.
        self.assertEqual(shown[:2], ["30th Celebration Battle Deck Espeon ex", "30th Celebration Espeon ex Tin"])
        self.assertNotIn("30th Celebration Battle Deck Umbreon ex", shown)
        self.assertNotIn(page.name, shown)
        self.assertEqual(evidence["on_site"][0]["key"], f"product-{self.deck.pk}")
        self.assertEqual(evidence["on_site"][0]["cheapest_gbp"], "22.48")
        self.assertIn('"same_as" is the key of the one the shop', client.sent[0]["system"][0]["text"])

    def test_sure_it_is_one_already_up_its_shop_joins_that_page_with_undo(self):
        self.switch_on()
        page = self.espeon_page()
        shop_listing = Listing.objects.get(product=page)
        _client, result = self.run_pages(lambda key, params: answer_same(key, f"product-{self.deck.pk}"))
        self.assertEqual((result.joined, result.published), (1, 0))
        page.refresh_from_db()
        self.assertFalse(page.is_active)
        self.assertEqual(Listing.objects.get(pk=shop_listing.pk).product, self.deck)
        self.assertEqual(page.new_page.status, NewPage.Status.SEALED)
        self.assertIn("Already on the site as 30th Celebration Battle Deck Espeon ex", page.new_page.reason)
        merged = CheckAnswer.objects.get(kind=CheckAnswer.Kind.MERGE)
        self.assertEqual((merged.product, merged.other), (self.deck, page))
        self.assertTrue(merged.why.startswith("Claude: "))
        # The page's address leads to the deck.
        self.assertRedirects(self.client.get(page.get_absolute_url()), self.deck.get_absolute_url(),
                             status_code=301, fetch_redirect_response=False)
        # Undo is the owner saying they are two products: the page goes up on its own with its shop.
        autopilot.undo(merged)
        page.refresh_from_db()
        self.assertTrue(page.is_active)
        self.assertEqual(Listing.objects.get(pk=shop_listing.pk).product, page)

    def test_only_a_sure_answer_naming_a_product_it_was_shown_joins(self):
        self.switch_on()
        for same_as, confidence in ((f"product-{self.tin.pk}", "medium"), ("product-999999", "high"),
                                    (f"product-{self.umbreon.pk}", "high")):
            with self.subTest(same_as=same_as, confidence=confidence):
                Product.objects.filter(name="Espeon ex").delete()
                CheckAnswer.objects.all().delete()
                page = self.espeon_page()
                _client, result = self.run_pages(lambda key, params: answer_same(key, same_as, confidence))
                page.refresh_from_db()
                self.assertEqual((result.joined, result.published), (0, 1))
                self.assertTrue(page.is_active)
                self.assertFalse(CheckAnswer.objects.filter(kind=CheckAnswer.Kind.MERGE).exists())

    def test_fairly_sure_joins_when_the_names_kind_and_price_agree(self):
        """The owner, 26 Dec 2026: "Duplicates and stupid descriptions making new products again"."""
        self.switch_on()
        page = self.espeon_page()
        _client, result = self.run_pages(lambda key, params: answer_same(key, f"product-{self.deck.pk}", "medium"))
        page.refresh_from_db()
        self.assertEqual((result.joined, result.published, page.is_active), (1, 0, False))
        # Another Pokémon, or a price that is not one product's, never joins on a fairly sure answer.
        waiting = SimpleNamespace(product=self.espeon_page())
        self.assertTrue(new_pages.rules_agree(f"product-{self.deck.pk}", waiting))
        self.assertFalse(new_pages.rules_agree(f"product-{self.umbreon.pk}", waiting))
        Listing.objects.filter(product=waiting.product).update(price=Decimal("90"))
        self.assertFalse(new_pages.rules_agree(f"product-{self.deck.pk}", waiting))

    def test_none_of_them_and_a_page_with_nothing_like_it_go_up_as_before(self):
        self.switch_on()
        page = self.read(title="Ascended Heroes Elite Trainer Box", description="Nine booster packs and sleeves.")
        client, result = self.run_pages(lambda key, params: answer_same(key, ""))
        self.assertEqual((result.joined, result.published), (0, 1))
        text = next(block["text"] for block in client.sent[0]["messages"][0]["content"] if block["type"] == "text")
        self.assertNotIn("30th Celebration", text)
        page.refresh_from_db()
        self.assertTrue(page.is_active)
