"""The compact layout (web/compact.py): a short list at every step, on while the owner's switch is. The owner, 9 Nov 2026,
after using a simpler site: "Can we retain the bottom product search bar we have, but can we emulate their layout as
much as possible please do this a version I can turn on and off in admin"."""

import re
from datetime import date
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from catalogue.models import Listing, Product, SiteLook
from catalogue.testing import make_game, make_listing, make_product, make_retailer, make_set
from content.registry import OWNERS_SLOGAN
from web import compact, look

from .tests import CopyStyleTests

BOX, ETB, PACK, TIN = (Product.Type.BOOSTER_BOX, Product.Type.ELITE_TRAINER_BOX, Product.Type.BOOSTER_PACK,
                       Product.Type.TIN)


def static_text(path):
    from django.contrib.staticfiles import finders

    with open(finders.find(path), encoding="utf-8") as found:
        return found.read()


def section(html, start, end):
    """The part of ``html`` from ``start`` to the first ``end`` after it."""
    begin = html.index(start)
    return html[begin:html.index(end, begin)]


def switch(feed=False, on=True):
    row = SiteLook.load()
    row.feed_home, row.compact = feed, on
    row.save()


class CompactCase(TestCase):
    def setUp(self):
        cache.clear()
        self.pokemon = make_game()
        self.reign = make_set(self.pokemon, name="Mega Evolution—Delta Reign", slug="delta-reign", code="ME03",
                              release_date=date(2026, 11, 14))
        self.older = make_set(self.pokemon, name="Surging Sparks", slug="surging-sparks", code="SSP",
                              release_date=date(2024, 11, 8))
        self.shops = [make_retailer("Harbour Games"), make_retailer("Kestrel Cards"), make_retailer("Moor Toys")]
        self.box = self.item(self.reign, "Pokémon TCG: Mega Evolution Delta Reign Booster Box", BOX, ["180.00", "190.00"],
                             packs=36)
        self.etb = self.item(self.reign, "Pokémon TCG: Mega Evolution Delta Reign Elite Trainer Box", ETB, ["70.00"],
                             packs=9)
        self.tin = self.item(self.reign, "Mega Evolution Delta Reign Mini Tin", TIN, ["12.00"],
                             availability=Listing.Availability.PREORDER)
        self.gone = self.item(self.reign, "Mega Evolution Delta Reign Booster Pack", PACK, ["5.00"],
                              availability=Listing.Availability.OUT_OF_STOCK)
        self.sparks = self.item(self.older, "Surging Sparks Booster Pack", PACK, ["4.50"])
        # Pictures, so the type tiles above a list have products to show (feed.tile_picks skips the unpictured).
        for product in (self.box, self.etb, self.sparks):
            product.image_url = f"https://cdn.example/{product.slug}.jpg"
            product.save()
        switch()

    def item(self, product_set, name, kind, prices, availability=Listing.Availability.IN_STOCK, **fields):
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        product = make_product(product_set, name=name, slug=slug, product_type=kind, **fields)
        for shop, price in zip(self.shops, prices):
            make_listing(product, shop, price=price, availability=availability)
        return product

    def page(self, url, **params):
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()


class SwitchTests(CompactCase):
    def test_it_is_off_until_the_owner_ticks_it_and_wins_over_the_new_home_page(self):
        switch(on=False)
        self.assertNotIn("cx-hero", self.page("/"))
        switch(feed=True, on=True)
        html = self.page("/")
        self.assertIn('<body class="feed-look compact-look"', html)
        self.assertNotIn('class="feed"', html)
        self.assertEqual(look.mode(self.client.get("/").wsgi_request), look.COMPACT)

    def test_staff_can_see_it_before_it_is_on_and_visitors_cannot(self):
        switch(on=False)
        self.assertNotIn("cx-hero", self.page("/", look="compact"))
        staff = get_user_model().objects.create_user("owner", password="pw", is_staff=True)
        self.client.force_login(staff)
        self.assertIn("cx-hero", self.page("/", look="compact"))
        admin = get_user_model().objects.create_user("boss", password="pw", is_staff=True, is_superuser=True)
        self.client.force_login(admin)
        change = self.page(reverse("admin:catalogue_sitelook_change", args=[SiteLook.load().pk]))
        self.assertIn('name="compact"', change)
        self.assertIn("?look=compact", change)


class HomeTests(CompactCase):
    def test_rips_head_on_todays_best_deals_is_asked_for_with_the_stylesheets(self):
        """The owner's PageSpeed brief, 21 Dec 2026: the largest picture on the home page's first screen is Rip's head on
        Today's best deals, which the browser found only as it read the strip. A preload asks for it at the top, with
        the stylesheets and ahead of the scripts, and only where the strip is drawn."""
        html = self.page("/")
        link = re.search(r'<link rel="preload" href="([^"]+)" as="image" type="image/webp" fetchpriority="high">', html)
        self.assertIsNotNone(link)
        self.assertTrue(link.group(1).endswith(".webp") and "raptor-lg" in link.group(1))
        self.assertIn(f'<image href="{link.group(1)}"', html)        # the picture the strip's raptor is drawn from
        self.assertLess(link.start(), html.index('rel="stylesheet"'))
        self.assertEqual(html.count('rel="preload"'), 2)              # the font and this
        self.assertNotIn('as="image"', self.page(self.pokemon.get_absolute_url()))
        Listing.objects.all().delete()
        cache.clear()
        look.remember()
        html = self.page("/")
        self.assertNotIn('class="cx-strip"', html)
        self.assertNotIn('as="image"', html)

    def test_the_home_page_leads_with_the_numbers_then_the_sets_people_want(self):
        html = self.page("/")
        # The heading is in sight since 16 Dec 2026, small, under the line of figures every compact page opens on,
        # with one short line under it (a test of the site: "Homepage cold visitor: no plain headline"; the owner
        # chose to add one). It was out of sight from 2 Dec 2026, when he took a big one off ("makes it look like every
        # other Claude produced comparison site"; of the desktop's: "I think it cheapens it"), so it wears the classes
        # of a search's heading, never a size of its own.
        self.assertIn('<h1 id="home-title" class="browse-head__title">Compare UK TCG prices including delivery</h1>',
                      html)
        self.assertIn('<p class="browse-head__intro">Sealed boxes, packs and tins from 2 UK shops, cheapest first.</p>',
                      html)
        self.assertLess(html.index('<p class="cx-status">'), html.index('id="home-title"'))
        self.assertNotIn("visually-hidden", html[html.index('id="home-title"'):html.index("</h1>", html.index('id="home-title"'))])
        # One heading on the page, whatever the screen (the owner, 9 Nov 2026: the home page had two).
        self.assertEqual(html.count("<h1"), 1)
        self.assertIn('class="hunt-mark"', html)   # the hunting raptor on Today's best deals
        self.assertRegex(html, r'<p class="cx-status"><span class="cx-checked__dot" aria-hidden="true"></span>4 prices in stock at 2 '
                               r'UK shops<span aria-hidden="true"> · </span><span class="visually-hidden">, </span>'
                               r'<span data-checked="20[^"]+" data-checked-words="Latest check \{ago\}">Latest check 1 hour '
                               r'ago</span></p>')   # make_listing checks an hour back
        hero = html[html.index('class="cx-hero cx-hero--home"'):html.index("</section>", html.index('class="cx-hero'))]
        self.assertNotIn("cx-hero__mark", hero)   # no big mascot beside a headline
        self.assertLess(html.index('class="cx-status"'), html.index('class="cx-strip'))
        sets = html[html.index('class="cx-sets"'):]
        # Only sets with something to buy, the newest first when nobody has looked yet; the cheapest a pack of each
        # among its products in stock: the box's 36 packs at £180 is £5.00, Surging Sparks' pack £4.50.
        self.assertLess(sets.index("Mega Evolution—Delta Reign"), sets.index("Surging Sparks"))
        self.assertIn("From £5.00 a pack", sets)
        self.assertIn("From £4.50 a pack", sets)
        self.assertIn(f'href="{self.reign.get_absolute_url()}"', sets)
        # The search box and the games stay at the foot, as on the feed.
        self.assertIn('class="feed-dock"', html)
        self.assertIn('placeholder="Search any product"', html)

    def test_each_landing_on_the_home_page_hints_at_the_games(self):
        # The owner, 9 Nov 2026: the highlights of the games on landing were gone in this layout; "just want a subtle
        # way of showing someone what to do". feed.js shows it and lights the games one by one.
        html = self.page("/")
        self.assertIn('<span class="feed-hint feed-hint--games" hidden aria-hidden="true">Pick by game</span>', html)
        # The owner, 14 Nov 2026: then "a little tiny text box" pointing at Find with Rip in the header, last.
        rip = html.index('<span class="feed-hint feed-hint--rip"')
        self.assertLess(html.index('class="masthead__find"'), rip)
        self.assertIn("Need help with your shopping, or just want to ask a question? Ask Rip", html[rip:])
        game = self.page(self.pokemon.get_absolute_url())
        self.assertNotIn("feed-hint--games", game)
        self.assertNotIn("feed-hint--rip", game)

    def test_each_landing_on_a_game_page_hints_at_the_sets_then_all_products(self):
        # The owner, 17 Nov 2026: "very subtle, very light ... little highlights to say, select your product or pick
        # all products. Make the animation pretty brief, but make it so you can read it."
        html = self.page(self.pokemon.get_absolute_url())
        head = html[html.index('<div class="cx-section__head">'):html.index('<ul class="cx-sets">')]
        sets = head.index('<span class="feed-hint feed-hint--soft feed-hint--cx-sets" hidden aria-hidden="true" '
                          'data-hint-hold="2000">Pick a set</span>')
        everything = head.index('<span class="feed-hint feed-hint--soft feed-hint--cx-all" hidden aria-hidden="true" '
                                'data-hint-hold="2000" data-hint-glow="1600">Or see all products</span>')
        self.assertLess(head.index('class="cx-section__all"'), sets)
        self.assertLess(sets, everything)
        self.assertEqual(html.count('class="feed-hint '), 2)
        # Hidden until feed.js shows them, so a page without script never has them in the way.
        self.assertIn("js/feed.js", html)
        # A set's own page has none.
        self.assertNotIn("feed-hint", self.page(self.reign.get_absolute_url()))

    def test_a_list_nobody_has_narrowed_hints_at_the_types_then_the_switches(self):
        # The owner, 17 Nov 2026, on All products: "highlight the different types of products line, and then ... say
        # use one of these switches to tailor your search ... short and readable for everyone".
        html = self.page(reverse("web:search") + f"?game={self.pokemon.slug}")
        types = html.index('<span class="feed-hint feed-hint--soft feed-hint--cx-types" hidden aria-hidden="true" '
                           'data-hint-hold="2000">Pick a type</span>')
        switches = html.index('<span class="feed-hint feed-hint--soft feed-hint--cx-tools" hidden aria-hidden="true" '
                              'data-hint-hold="2200" data-hint-glow="900">Use a switch to narrow the list</span>')
        # Each sits with what it points at: the first in the row of types, the second in the row of switches.
        self.assertLess(html.index('class="feed__row feed__tiles"'), types)
        self.assertLess(html.index('class="cx-tools"'), switches)
        self.assertLess(types, switches)
        self.assertEqual(html.count('class="feed-hint '), 2)
        self.assertIn("js/feed.js", html)
        self.assertEqual(self.page(reverse("web:search")).count('class="feed-hint '), 2)
        # A list already narrowed has none: a type, a switch, a search, a set or a sort chosen.
        for asked in ("type=booster_box", "in_stock=on", "rip=on", "great=on", "q=reign", "sort=price"):
            with self.subTest(asked=asked):
                self.assertNotIn("feed-hint", self.page(reverse("web:search") + f"?game={self.pokemon.slug}&{asked}"))

    def test_the_list_hints_are_light_and_light_the_switches_by_opacity_alone(self):
        css = static_text("css/site.css")
        block = css[css.index(".feed-hint.feed-hint--cx-types {"):css.index(".cx-tools .toggle.is-lit::after")]
        self.assertNotRegex(block, r"#[0-9a-fA-F]{3,8}\b|rgb\(|\d+(px|ms|s)\b")
        self.assertEqual(re.findall(r"transition: ([^;]+);", block), ["opacity var(--motion-normal) var(--ease-standard)"])
        self.assertIn(".cx-tools .toggle.is-lit::after { opacity: 1; }", css)
        script = static_text("js/feed.js")
        self.assertIn('"cx-types": ".cx-tiles .feed-tile__well", "cx-tools": ".cx-tools .toggle"', script)

    def test_the_game_page_hints_are_light_and_move_by_opacity_alone(self):
        from django.contrib.staticfiles import finders

        css = open(finders.find("css/site.css"), encoding="utf-8").read()
        block = css[css.index(".feed-hint--soft {"):css.index(".cx-set.is-lit::after")]
        block += css[css.index(".cx-set.is-lit::after"):css.index("\n", css.index(".cx-set.is-lit::after"))]
        # Tokens only, and the light look: a soft orange label with an orange line and ink words.
        self.assertNotRegex(block, r"#[0-9a-fA-F]{3,8}\b|rgb\(|\d+(px|ms|s)\b")
        self.assertIn(".feed-hint--soft { border: var(--border-width) solid var(--color-brand-line); "
                      "background: var(--color-brand-soft); color: var(--color-ink);", block)
        # What lights is a wash behind the words whose opacity alone changes.
        self.assertEqual(re.findall(r"transition: ([^;]+);", block), ["opacity var(--motion-normal) var(--ease-standard)"])
        self.assertIn(".cx-set.is-lit::after, .cx-section__all.is-lit::after { opacity: 1; }", block)
        script = open(finders.find("js/feed.js"), encoding="utf-8").read()
        self.assertIn('"cx-sets": ".cx-sets .cx-set", "cx-all": ".cx-section__head .cx-section__all"', script)
        self.assertIn("at(i * 110 + (glow || 520)", script)
        # Reduced motion: shown without moving, nothing lights.
        self.assertIn("if (reduced || !selector) return;", script)


class DeskTests(CompactCase):
    """The home page on a desktop screen (the owner, 9 Nov 2026: "Redesign the desktop homepage ... leaving mobile as it
    is"): its own intro and browse bar, the deals as a grid of fuller cards, the sets in a tab for each game, and the
    header's Games menu. The phone's parts stay in the page; CSS shows each set of parts at its own width."""

    def second_game(self):
        magic = make_game(name="Magic: The Gathering", slug="magic-the-gathering", short_name="Magic",
                          search_aliases="mtg")
        tarkir = make_set(magic, name="Tarkir: Dragonstorm", slug="tarkir-dragonstorm", code="TDM",
                          release_date=date(2025, 4, 11))
        self.item(tarkir, "Tarkir: Dragonstorm Play Booster Box", BOX, ["120.00", "125.00"], packs=30)
        return magic

    def test_the_desktop_opens_on_the_quiet_line_with_the_slogan_under_the_logo(self):
        # The owner, 2 Dec 2026, of the desktop's big headline: "I think it cheapens it"; he chose the phone's one
        # quiet line, with his slogan small under the logo on every desktop page.
        html = self.page("/")
        hero = html[html.index('class="cx-hero cx-hero--home"'):html.index("</section>", html.index('class="cx-hero'))]
        for gone in ("dt-intro", "dt-facts", "cx-hero__phone"):
            self.assertNotIn(gone, hero)
        self.assertIn('class="cx-status"', hero)
        # The owner's slogan, word for word and with his exclamation mark (content.registry.OWNERS_SLOGAN), on every
        # page, under the logo with the refresh dots.
        self.assertEqual(OWNERS_SLOGAN, "Ripping Packs, Not Rip-Offs!")
        for url in ("/", self.pokemon.get_absolute_url()):
            self.assertIn(f'<p class="brand__slogan">{OWNERS_SLOGAN}</p></div></div>', self.page(url))
        css = static_text("css/site.css")
        self.assertIn(".brand__slogan { display: none; }", css)
        wide = css[css.index(".brand__slogan { display: none; }"):]
        self.assertIn("@media (min-width: 64rem) {\n  .brand__slogan { display: block;", wide)

    def test_the_menu_and_the_search_line_up_with_the_logo_itself(self):
        # The owner, 2 Dec 2026: "It doesn't look vertically centered". From a tablet up the logo takes the menu's row
        # and the dots and the slogan a row of their own under it, so the row's middle is the logo's middle.
        css = static_text("css/site.css")
        tablet = css[css.index("@media (min-width: 48rem) {\n  .masthead__inner"):]
        self.assertIn(".brand { display: contents; }", tablet)
        self.assertIn('grid-template-areas: "brand . nav" "under . ." "search search search";', tablet)
        desktop = css[css.index("/* The row of places:") - 2000:]
        self.assertIn('grid-template-areas: "brand search nav" "under under ." "more more more";', desktop)
        # The owner, 9 Dec 2026: "Logo dots and slogan could be bigger". The slogan runs on under the search box's
        # column rather than widening the logo's, so the search box keeps its width.
        self.assertIn('.masthead--home .masthead__inner { grid-template-areas: "brand . nav" "under under ." '
                      '"more more more"; }', desktop)
        self.assertIn("font-size: var(--text-sm); font-weight: var(--weight-strong); letter-spacing: "
                      "var(--tracking-caps); text-transform: uppercase;", css)
        self.assertIn("--pulse-dot: 0.45rem;", static_text("css/tokens.css"))
        self.assertIn(".brand__under { margin-top: calc((var(--masthead-logo-wide) - var(--desk-search-height)) / 2); }",
                      desktop)

    def test_the_home_page_has_no_browse_bar_the_row_of_games_is_the_way_in(self):
        # The owner, 26 Nov 2026: "Remove unnecessary duplication between the game navigation and the Browse Products
        # dropdowns. Establish a clear navigation hierarchy of Game, Set, Product Type."
        html = self.page("/")
        self.assertNotIn("dt-browse", html)
        self.assertNotIn("<select", html[html.index('<main id="main"'):html.index("</main>")])
        self.assertIn("1. Choose a game", html)
        self.assertIn(f'<a class="feed-game" href="{self.pokemon.get_absolute_url()}">', html)
        self.assertNotIn("dt-browse", static_text("css/site.css"))
        # What the bar sent, the search page still understands: a list's own filters do that job.
        found = self.page(reverse("web:search"), game="pokemon", type="booster_box", price="100-", in_stock="on")
        self.assertIn("Delta Reign Booster Box", found)
        # In the rows: the footer links the Elite Trainer Boxes page on every page (navigation.footer_kinds).
        self.assertNotIn("Elite Trainer Box", found[found.index("crows"):found.index('<footer class="site-footer"')])

    def test_a_deal_card_names_the_shop_how_many_have_it_and_offers_to_compare(self):
        html = self.page("/")
        strip = html[html.index('class="cx-strip"'):html.index("</section>", html.index('class="cx-strip"'))]
        self.assertIn('<span class="cx-deal__where">Pokémon<span aria-hidden="true"> · </span><span class="visually-hidden">'
                      ', </span>Mega Evolution—Delta Reign</span>', strip)
        self.assertIn("Cheapest at Harbour Games", strip)
        self.assertIn("2 shops", strip)
        self.assertIn('<span class="cx-deal__cta">Compare prices', strip)
        self.assertIn('data-compare="feed"', strip)
        self.assertIn('<small class="cx-deal__delivered"> delivered</small>', strip)

    def test_the_sets_have_a_tab_for_each_game_that_works_without_script(self):
        magic = self.second_game()
        html = self.page("/")
        tabs = html[html.index('<nav class="dt-tabs"'):html.index("</nav>", html.index('<nav class="dt-tabs"'))]
        self.assertIn(f'<a class="dt-tabs__tab" href="{reverse("web:games")}" data-tab="all" aria-current="true">All games</a>',
                      tabs)
        self.assertIn(f'<a class="dt-tabs__tab" href="{self.pokemon.get_absolute_url()}" data-tab="pokemon">Pokémon</a>', tabs)
        self.assertIn(f'href="{magic.get_absolute_url()}" data-tab="magic-the-gathering">Magic</a>', tabs)
        panel = html[html.index('data-panel="magic-the-gathering" hidden'):]
        panel = panel[:panel.index("</div>")]
        self.assertIn("Tarkir: Dragonstorm", panel)
        self.assertNotIn("Surging Sparks", panel)
        self.assertNotIn("cx-set__game", panel)   # one game in the tab: no need to name it
        self.assertIn("All Magic sets", panel)
        everything = html[html.index('data-panel="all"'):html.index('data-panel="pokemon"')]
        self.assertIn("Tarkir: Dragonstorm", everything)
        self.assertIn("Surging Sparks", everything)
        self.assertIn(f'<a class="dt-more__link" href="{reverse("web:games")}">Browse all games</a>', everything)
        self.assertIn('document.querySelector("[data-desk-tabs]")', static_text("js/site.js"))

    def test_the_tabs_cost_no_query_per_game(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.page("/")
        with CaptureQueriesContext(connection) as one_game:
            self.page("/")
        self.second_game()
        cache.clear()
        switch()
        self.page("/")
        with CaptureQueriesContext(connection) as two_games:
            html = self.page("/")
        self.assertIn('data-tab="magic-the-gathering"', html)
        self.assertEqual(len(two_games), len(one_game))

    def test_the_header_lists_the_games_in_a_menu_on_every_page(self):
        # Nothing kept yet: the menu offers All games alone, and costs no query.
        html = self.page(reverse("web:deals"))
        menu = section(html, '<details class="nav-games" data-nav-menu>', "</details>")
        self.assertNotIn("nav-games__list", menu)
        self.assertIn(f'<a class="nav-games__all" href="{reverse("web:games")}">All games</a>', menu)
        self.page("/")   # the home page reads the games anyway and keeps them for the menu
        html = self.page(reverse("web:deals"))
        menu = section(html, '<details class="nav-games" data-nav-menu>', "</details>")
        self.assertIn(f'<li><a href="{self.pokemon.get_absolute_url()}">Pokémon</a></li>', menu)
        # On a game's page the menu is named after the game and marks it.
        html = self.page(self.pokemon.get_absolute_url())
        menu = section(html, '<details class="nav-games" data-nav-menu>', "</details>")
        self.assertIn('<summary class="nav-games__open">Pokémon<svg', menu)
        self.assertIn(f'<a href="{self.pokemon.get_absolute_url()}" aria-current="page">Pokémon</a>', menu)
        places = html[html.index('<nav class="masthead__more"'):html.index("</nav>", html.index('<nav class="masthead__more"'))]
        for name in ("web:deals", "web:drops", "web:deck"):
            self.assertIn(f'href="{reverse(name)}"', places)
        self.assertNotIn(f'href="{reverse("web:shops")}"', places)   # the owner, 9 Nov 2026: "take off the shops we compare bit"

    def test_the_menu_games_come_from_warming_too(self):
        from web import navigation, warming

        cache.clear()
        switch()
        self.assertEqual(navigation.games(), [])
        warming.warm_pages()
        self.assertEqual([game["slug"] for game in navigation.games()], ["pokemon"])

    @override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=300, RIPRAPTOR_LIST_REBUILD_SECONDS=120)
    def test_the_lists_are_built_again_only_when_due(self):
        """1 Dec 2026: the reader looks every half minute and built these at every look, two passes over the whole
        catalogue's prices and one a game, on the loop that tells systemd it is alive: its watchdog restarted it 41
        times and prices were hours old."""
        cache.clear()
        switch()
        look.remember()
        games = [self.pokemon]
        steps = []
        clock = [1_000_000.0]
        with mock.patch("time.time", side_effect=lambda: clock[0]):
            self.assertTrue(compact.warm(games, progress=lambda: steps.append(1)))
            self.assertEqual(len(steps), len(games))   # the watchdog hears after each game
            clock[0] += 30
            self.assertFalse(compact.warm(games))       # the next look, half a minute on: nothing to build
            clock[0] += 91
            self.assertTrue(compact.warm(games))        # two minutes on: built again
            clock[0] += 121
            self.assertFalse(compact.warm(games, patient=True))   # processors busy: the page cache's own time
            clock[0] += 180
            self.assertTrue(compact.warm(games, patient=True))
            # A copy gone (an update, a new game): built at the next look whatever the clock says.
            cache.delete(compact.pagecache.key_for(f"compact/sets/{self.pokemon.pk}"))
            self.assertTrue(compact.warm(games))

    def test_the_page_lists_tell_the_reader_they_are_moving(self):
        from catalogue import worker
        from web import warming

        cache.clear()
        calls = []
        warming.warm_pages(progress=lambda: calls.append(1))
        self.assertGreater(len(calls), 3)   # after each list built
        # The reader passes its watchdog ping, which needs no database.
        reader = worker.Worker(warm=True)
        with mock.patch.object(warming, "warm_pages") as warm, mock.patch.object(worker, "sd_notify") as notify:
            reader.keep_pages_warm(timezone.now())
            self.assertEqual(warm.call_args.kwargs["progress"], reader.alive)
            reader.alive()
            notify.assert_called_once_with("WATCHDOG=1")

    def test_phone_parts_are_unchanged_and_desktop_parts_hidden_below_64rem(self):
        text = static_text("css/site.css")
        block = text[text.index("/* The home page on a desktop screen"):]
        self.assertIn(".dt-tabs, .dt-more, .cx-deal__where, "
                      ".cx-deal__delivered, .cx-deal__shop, .cx-deal__cta, .dt-panel--game { display: none; }", block)
        # The status line shows on every screen now: nothing hides it on a desktop's.
        self.assertNotIn(".cx-status { display: none; }", block)
        self.assertNotIn(".cx-hero--home .cx-status { display: none", block)


class GamePageTests(CompactCase):
    def test_a_game_lists_its_sets_newest_first_and_links_every_product(self):
        html = self.page(self.pokemon.get_absolute_url())
        # The heading says what the page compares, for search engines and screen readers only, and the line at the
        # foot gives the counts its description gives (web/answers.py): products in stock, the shops with one, every
        # product listed and its sets. The owner, 15 Nov 2026: "only the necessary really needed".
        self.assertIn('<h1 class="visually-hidden">Pokémon sealed product prices in the UK</h1>', html)
        self.assertIn('<p class="cx-facts">3 sealed Pokémon products in stock at 2 UK shops, out of 5 listed '
                      'across 2 sets. Prices include UK delivery wherever the shop&#x27;s charge is known.</p>', html)
        self.assertRegex(html, r'<p class="cx-status"><span class="cx-checked__dot" aria-hidden="true"></span>4 prices in stock at 2 '
                               r'UK shops<span aria-hidden="true"> · </span><span class="visually-hidden">, </span>'
                               r'<span data-checked="20[^"]+" data-checked-words="Latest check \{ago\}">Latest check 1 hour '
                               r'ago</span></p>')
        sets = section(html, '<ul class="cx-sets">', "</ul>")
        self.assertLess(sets.index("Mega Evolution—Delta Reign"), sets.index("Surging Sparks"))
        self.assertIn('href="/games/pokemon/all-products/">All Pokémon products</a>', html)   # in the page as served
        self.assertIn('placeholder="Search Pokémon"', html)
        self.assertIn('<link rel="canonical" href="http://testserver/games/pokemon/">', html)

    def test_a_filtered_game_page_is_the_usual_list_drawn_as_rows(self):
        html = self.page("/games/pokemon/booster-boxes/")   # its list of one kind, at the kind's own address
        self.assertNotIn("cx-hero", html)
        self.assertIn('<ul class="crows">', html)
        self.assertIn('<li class="crow">', html)
        self.assertNotIn('<li class="card', html)
        # The stock tabs do the In stock switch's job here, so only Best for ripping is there; the tiles sit above.
        tools = html[html.index('<div class="cx-tools">'):html.index("</div>", html.index('<div class="cx-tools">'))]
        self.assertIn('name="rip"', tools)
        self.assertNotIn('name="in_stock"', tools)
        self.assertIn('class="feed feed--filtered cx-tiles"', html)


class SetPageTests(CompactCase):
    def rows(self, html):
        return re.findall(r'<span class="crow__name">([^<]+)</span>', html)

    def test_a_set_lists_its_products_as_rows_in_stock_first(self):
        html = self.page(self.reign.get_absolute_url())
        self.assertIn('<h1 class="cx-sethead__title">Mega Evolution—Delta Reign</h1>', html)
        # The whole set says what it holds in a sentence or two (hubs.intro), so the small line gives the price a
        # pack alone; a narrowed list keeps the counts of what it shows.
        self.assertIn('<p class="cx-setintro">4 sealed products compared across 2 UK shops, 2 in stock now. Cheapest '
                      'in stock: <a href="' + self.etb.get_absolute_url() + '">', html)
        self.assertIn('<p class="cx-sethead__meta"><span class="cx-sethead__pack">From £5.00 a pack</span></p>', html)
        narrowed = self.page(self.reign.get_absolute_url() + "booster-boxes/", in_stock="on")
        self.assertNotIn("cx-setintro", narrowed)
        self.assertIn("1 product", narrowed)
        self.assertIn("1 in stock", narrowed)
        self.assertIn(f'href="{self.pokemon.get_absolute_url()}"><span aria-hidden="true">← </span>All Pokémon sets</a>', html)
        # The set's own name comes off each product's: in stock first, the cheapest a pack first (the box at £5.00 a
        # pack before the ETB at £7.78), then the pre-order, then what no shop has.
        self.assertEqual(self.rows(html), ["Booster Box", "Elite Trainer Box", "Mini Tin", "Booster Pack"])
        box = html[html.index("Booster Box</span>"):]
        self.assertIn('<span class="crow__price">£180.00</span>', box)
        self.assertIn("2 shops", box[:box.index("</li>")])
        # How many packs a box holds and the price of each (the owner, 9 Nov 2026: "I would like to see the pack count").
        self.assertIn('<span class="crow__meta">36 packs, £5.00 each</span>', box[:box.index("</li>")])
        self.assertIn("Pre-order", html[html.index("Mini Tin</span>"):html.index("Booster Pack</span>")])
        self.assertIn('<li class="crow crow--none">', html)
        self.assertIn('class="feed-dock"', html)

    def test_its_types_are_small_tiles_pictured_by_its_own_products_all_first(self):
        # The owner, 9 Nov 2026: "product types as icons above".
        html = self.page(self.reign.get_absolute_url())
        tiles = html[html.index('class="feed feed--filtered cx-tiles"'):html.index("</ul>", html.index("cx-tiles"))]
        found = re.findall(r'<a class="feed-tile__link" href="([^"]+)" data-browse-link( aria-current="page")?>'
                           r'<span class="feed-tile__well" aria-hidden="true">(.*?)</span><span class="feed-tile__label">'
                           r'([^<]+)</span>', tiles, re.S)
        self.assertEqual([(url, bool(current), label) for url, current, _well, label in found], [
            (self.reign.get_absolute_url(), True, "All"),
            ("/games/pokemon/delta-reign/booster-boxes/", False, "Booster boxes"),
            ("/games/pokemon/delta-reign/elite-trainer-boxes/", False, "ETBs"),
            ("/games/pokemon/delta-reign/booster-packs/", False, "Booster packs"),
            ("/games/pokemon/delta-reign/tins/", False, "Tins"),
        ])   # the game's own order of types, whatever is in stock, each the set's page of that kind
        self.assertIn("#rr-game-all", found[0][2])            # All: the four tiles icon
        self.assertIn(self.box.image_url, found[1][2])        # each type pictured by one of the set's own
        html = self.page(self.reign.get_absolute_url() + "elite-trainer-boxes/")
        self.assertEqual(self.rows(html), ["Elite Trainer Box"])
        # The chosen tile, marked, leads back to All; the All tile is no longer marked.
        self.assertIn(f'<a class="feed-tile__link" href="{self.reign.get_absolute_url()}" data-browse-link aria-current="page">'
                      '<span class="feed-tile__well" aria-hidden="true"><span class="product-image product-image--tile">', html)
        self.assertIn(f'<a class="feed-tile__link" href="{self.reign.get_absolute_url()}" data-browse-link><span class="feed-tile__well" '
                      'aria-hidden="true"><svg class="feed-ic feed-tile__icon"', html)

    def test_the_in_stock_switch_keeps_only_what_a_shop_has_now(self):
        # The owner, 9 Nov 2026: "I also want a in stock slider".
        html = self.page(self.reign.get_absolute_url())
        tools = html[html.index('<div class="cx-tools">'):html.index("</div>", html.index('<div class="cx-tools">'))]
        self.assertEqual(tools.count('<form method="get" action="" data-autosubmit>'), 3)   # a form for each switch
        self.assertIn('<label class="toggle"><input type="checkbox" name="in_stock" value="on"><span class="toggle__track" '
                      'aria-hidden="true"></span><span>In stock</span></label>', html)
        html = self.page(self.reign.get_absolute_url(), in_stock="on")
        self.assertEqual(self.rows(html), ["Booster Box", "Elite Trainer Box"])
        self.assertIn('<input type="checkbox" name="in_stock" value="on" checked>', html)
        self.assertIn("4 products", html)   # the set's numbers stay the set's
        # On a page of one kind as well, the switch's form needs no type (the address carries it) and the tiles carry
        # the switch to each kind's own page.
        html = self.page(self.reign.get_absolute_url() + "tins/", in_stock="on")
        self.assertEqual(self.rows(html), [])
        self.assertNotIn('name="type"', html)
        self.assertIn('href="/games/pokemon/delta-reign/booster-boxes/?in_stock=on" data-browse-link>', html)
        self.assertIn('href="/games/pokemon/delta-reign/?in_stock=on" data-browse-link aria-current="page">', html)
        self.assertIn("Clear filters", html)


class SearchTests(CompactCase):
    def test_search_results_are_rows_with_the_search_box_at_the_foot(self):
        html = self.page(reverse("web:search"), q="delta reign")
        self.assertIn('<ul class="crows">', html)
        self.assertIn("Pokémon TCG: Mega Evolution Delta Reign Booster Box", html)   # the full name out of its set
        self.assertIn('class="feed-dock"', html)
        self.assertIn('<body class="feed-look compact-look"', html)
        self.assertIn('<p class="cx-status">', html)
        self.assertNotIn('class="chips quick"', html)   # the tiles and the switch do the quick filters' job

    def test_a_list_has_the_type_tiles_and_the_in_stock_switch_keeping_its_choices(self):
        html = self.page(reverse("web:search"), game="pokemon", sort="price")
        tiles = html[html.index("cx-tiles"):html.index("</ul>", html.index("cx-tiles"))]
        self.assertIn('href="?game=pokemon&amp;sort=price" data-browse-link aria-current="page">', tiles)
        self.assertIn('href="?game=pokemon&amp;sort=price&amp;type=booster_box" data-browse-link>', tiles)
        self.assertIn('href="?game=pokemon&amp;sort=price&amp;type=elite_trainer_box" data-browse-link>', tiles)
        tools = html[html.index('<div class="cx-tools">'):html.index("</div>", html.index('<div class="cx-tools">'))]
        form = tools.split("</form>")[1]   # In stock's own form, after Best for ripping's
        self.assertIn('<input type="hidden" name="game" value="pokemon">', form)
        self.assertIn('<input type="hidden" name="sort" value="price">', form)
        self.assertNotIn('name="q"', form)
        self.assertIn('<input type="checkbox" name="in_stock" value="on">', form)
        # The folded filters keep the switch's choice as a hidden input, not a second switch.
        self.assertEqual(html.count('name="in_stock"'), 1)
        html = self.page(reverse("web:search"), game="pokemon", in_stock="on")
        self.assertIn('<input type="checkbox" name="in_stock" value="on" checked>', html)
        # The switch, and the choice carried by Best for ripping's and Great value's forms and by the folded filters.
        self.assertEqual(html.count('name="in_stock"'), 4)
        self.assertNotIn(self.tin.get_absolute_url(), html)   # a pre-order
        self.assertIn(self.box.get_absolute_url(), html)


class GreatValueTests(CompactCase):
    """The owner, 15 Nov 2026: "Can we have a great value slider on product listings along with the other two
    sliders": on, a list keeps only the products the Price check calls Good price or Lowest yet, the green chips on the
    cards."""

    def setUp(self):
        super().setUp()
        from catalogue import fair_price

        Product.objects.filter(pk=self.box.pk).update(price_band=fair_price.LOWEST)
        Product.objects.filter(pk=self.etb.pk).update(price_band=fair_price.GOOD_PRICE)
        Product.objects.exclude(pk__in=[self.box.pk, self.etb.pk]).update(price_band=fair_price.FAIR)

    def rows(self, html):
        return re.findall(r'<span class="crow__name">([^<]+)</span>', html)

    def test_a_set_page_keeps_only_good_prices_and_the_lowest_yet(self):
        html = self.page(self.reign.get_absolute_url())
        tools = html[html.index('<div class="cx-tools">'):html.index("</div>", html.index('<div class="cx-tools">'))]
        self.assertIn('<label class="toggle"><input type="checkbox" name="great" value="on"><span class="toggle__track" '
                      'aria-hidden="true"></span><span>Great value</span></label>', tools)
        html = self.page(self.reign.get_absolute_url(), great="on")
        self.assertEqual(sorted(self.rows(html)), ["Booster Box", "Elite Trainer Box"])
        self.assertIn('<input type="checkbox" name="great" value="on" checked>', html)
        # The other switches carry it, and it carries them.
        self.assertEqual(html.count('<input type="hidden" name="great" value="on">'), 2)
        html = self.page(self.reign.get_absolute_url(), great="on", in_stock="on")
        tools = html[html.index('<div class="cx-tools">'):html.index("</div>", html.index('<div class="cx-tools">'))]
        great = tools[tools.index('name="great" value="on" checked') - 600:tools.index('name="great" value="on" checked')]
        self.assertIn('<input type="hidden" name="in_stock" value="on">', great)

    def test_a_search_list_filters_in_the_query(self):
        html = self.page(reverse("web:search"), game="pokemon", great="on")
        self.assertIn('<input type="checkbox" name="great" value="on" checked>', html)
        self.assertIn(self.box.get_absolute_url(), html)
        self.assertNotIn(self.tin.get_absolute_url(), html)


class NamesTests(CompactCase):
    def test_a_products_name_in_its_sets_list(self):
        self.assertEqual(compact.short_name(self.box), "Booster Box")
        self.assertEqual(compact.short_name(self.sparks), "Booster Pack")
        odd = make_product(self.older, name="Surging Sparks", slug="odd", product_type=BOX)
        self.assertEqual(compact.short_name(odd), "Surging Sparks")   # nothing left: the whole name
        # However the set's name is punctuated (the live site, 9 Nov 2026: "Mega Evolution - Delta Reign" against
        # "Mega Evolution Delta Reign Booster Box"), and by the set's last words alone.
        self.reign.name = "Mega Evolution - Delta Reign"
        self.reign.save()
        self.box.refresh_from_db()
        self.assertEqual(compact.short_name(self.box), "Booster Box")
        tin = make_product(self.reign, name="Delta Reign Mini Tin: Charizard", slug="tin-2", product_type=TIN)
        self.assertEqual(compact.short_name(tin), "Mini Tin: Charizard")
        other = make_product(self.reign, name="Pokemon Delta Set 3", slug="other-2", product_type=TIN)
        self.assertEqual(compact.short_name(other), "Pokemon Delta Set 3")   # not the set's words in a row

    def test_an_ampersand_or_an_accent_before_the_sets_name_never_moves_the_cut(self):
        # The owner's phone, 8 Dec 2026: "Product name cut off?" under Twilight Masquerade, "ster Box" for the booster
        # box and "f Booster Box" for the half box. "&" was read as " and ", four letters longer than itself.
        masquerade = make_set(self.pokemon, name="Twilight Masquerade", slug="twilight-masquerade", code="TWM")
        for name, short in (
                ("Pokemon TCG: Scarlet & Violet - Twilight Masquerade Booster Box", "Booster Box"),
                ("Scarlet & Violet Twilight Masquerade Half Booster Box", "Half Booster Box"),
                ("Pokémon TCG Scarlet & Violet & Twilight Masquerade Elite Trainer Box", "Elite Trainer Box"),
                ("Scarlet and Violet Twilight Masquerade FUN Pack", "FUN Pack"),
                ("Pokémon Twilight Masquerade Booster Pack", "Booster Pack")):
            with self.subTest(name=name):
                product = make_product(masquerade, name=name, slug=f"masquerade-{len(short)}-{name[:3].lower()}",
                                       product_type=BOX)
                self.assertEqual(compact.short_name(product), short)
        # A set whose own name has an "&" in it is found in a name that spells it either way.
        both = make_set(self.pokemon, name="Black & White", slug="black-and-white", code="BLW")
        for name in ("Pokemon Black & White Booster Pack", "Pokemon Black and White Booster Pack"):
            with self.subTest(name=name):
                product = make_product(both, name=name, slug=f"bw-{len(name)}", product_type=BOX)
                self.assertEqual(compact.short_name(product), "Booster Pack")


class CompactStyleTests(CompactCase):
    def test_every_compact_page_keeps_the_house_style(self):
        for url in ("/", self.pokemon.get_absolute_url(), self.reign.get_absolute_url(),
                    reverse("web:search") + "?q=delta"):
            html = self.page(url)
            visible = re.sub(r"<[^>]*>", " ", re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", html)).lower()
            # Set names are the publisher's own (Mega Evolution—Delta Reign): data, not our words.
            visible = visible.replace("mega evolution—delta reign", "")
            for phrase in CopyStyleTests.BANNED:
                with self.subTest(url=url, phrase=phrase):
                    self.assertNotIn(phrase, visible)
            # But for the owner's slogan on the home page, his to punctuate (content.registry.OWNERS_SLOGAN).
            self.assertNotIn("!", visible.replace(OWNERS_SLOGAN.lower(), ""))


class RipTests(CompactCase):
    """Best for ripping, the switch beside In stock (the owner, 9 Nov 2026: "a search filter 'best for ripping' cheapest
    per card ... could we colour code based on price rating? ... a slider in that row ... so users can slide it on to
    see if they are picking a good one"): the products you open, the cheapest a card first, each with its Price
    check."""

    def setUp(self):
        super().setUp()
        for product, cards in ((self.box, 10), (self.etb, 10), (self.gone, 10), (self.sparks, 10)):
            product.cards_per_pack = cards
            product.save()
        Product.objects.filter(pk=self.box.pk).update(price_band=4)       # Good price
        Product.objects.filter(pk=self.etb.pk).update(price_band=1)       # High price

    def rows(self, html):
        return re.findall(r'<span class="crow__name">([^<]+)</span>', html)

    def test_a_list_keeps_what_you_open_cheapest_a_card_first_with_its_price_check(self):
        url = reverse("web:search")
        html = self.page(url, game="pokemon")
        self.assertIn('<input type="checkbox" name="rip" value="on"><span class="toggle__track" aria-hidden="true">'
                      '</span><span>Best for ripping</span>', html)
        # The chips only with the switch on: without it a row carries its chip for a desktop screen's card alone, hidden
        # on a phone (crow__check--desk).
        self.assertNotIn('<span class="crow__check">', html)
        self.assertEqual(html.count("fair--small"), html.count("crow__check crow__check--desk"))
        html = self.page(url, game="pokemon", rip="on")
        self.assertIn('<input type="checkbox" name="rip" value="on" checked>', html)
        # The tin holds no cards anyone has counted, so it goes; the pack at 45p a card, the box at 50p, the ETB at
        # 78p, then the pack no shop has.
        names = re.findall(r'<span class="crow__name">([^<]+)</span>', html)
        self.assertEqual(names, [self.sparks.name, self.box.name, self.etb.name, self.gone.name])
        self.assertIn('<span class="crow__meta crow__meta--card">50p a card</span>', html)
        self.assertIn('<span class="crow__meta crow__meta--card">45p a card</span>', html)
        box = html[html.index(f'<span class="crow__name">{self.box.name}</span>'):]
        box = box[:box.index("</li>")]
        self.assertIn('class="fair fair--good fair--small"', box)
        self.assertIn("Good price", box)
        etb = html[html.index(f'<span class="crow__name">{self.etb.name}</span>'):]
        self.assertIn('class="fair fair--high fair--small"', etb[:etb.index("</li>")])
        self.assertIn("Products you open, cheapest a card first.", html)
        # The folded filters carry the switch, and the switch's form the other choices.
        self.assertIn('<input type="hidden" name="rip" value="on">', html)
        self.assertIn("Best for ripping", html[html.index("filter-bar"):])

    def test_a_set_page_ripping_order(self):
        html = self.page(self.reign.get_absolute_url(), rip="on")
        self.assertEqual(self.rows(html), ["Booster Box", "Elite Trainer Box", "Booster Pack"])
        self.assertIn('<input type="checkbox" name="rip" value="on" checked>', html)
        self.assertIn('<input type="checkbox" name="in_stock" value="on">', html)
        self.assertIn("Good price", html)
        # With In stock as well, the pack no shop has goes.
        html = self.page(self.reign.get_absolute_url(), rip="on", in_stock="on")
        self.assertEqual(self.rows(html), ["Booster Box", "Elite Trainer Box"])
        # A game's page with the switch on is its list, as with any other choice.
        html = self.page(self.pokemon.get_absolute_url(), rip="on")
        self.assertNotIn("cx-hero", html)
        self.assertIn('<input type="checkbox" name="rip" value="on" checked>', html)


class RipSortTests(RipTests):
    """The sort menu says what Best for ripping does, and a sort chosen after it is on is used. The owner, 12 Nov 2026,
    with the switch on and the menu saying Lowest price: "Filter and switch aren't putting best for ripping products
    in lowest to highest order"."""

    def selected(self, html):
        return re.search(r'<option value="(\w+)" selected>', html[html.index('name="sort"'):]).group(1)

    def by_price(self, html):
        """The rows' names put in order of the price each row shows, the ones no shop has last."""
        rows = re.findall(r'<span class="crow__name">([^<]+)</span>.*?(?:<span class="crow__price">[^£]*£([\d,.]+)|</li>)',
                          html, re.S)
        return [name for name, _price in sorted(rows, key=lambda row: (not row[1], float(row[1].replace(",", "") or 0)))]

    def test_the_menu_says_cheapest_per_card_while_the_switch_orders_the_list(self):
        html = self.page(reverse("web:search"), game="pokemon", rip="on")
        self.assertEqual(self.selected(html), "card")
        self.assertEqual(self.rows(html), [self.sparks.name, self.box.name, self.etb.name, self.gone.name])
        self.assertIn("Products you open, cheapest a card first.", html)

    def test_turning_it_on_leaves_an_earlier_sort_behind(self):
        html = self.page(reverse("web:search"), game="pokemon", sort="price")
        switches = html[html.index('class="cx-tools"'):html.index("</div>", html.index('class="cx-tools"'))]
        rip_form, stock_form = switches.split("</form>")[:2]
        self.assertIn('name="rip"', rip_form)
        self.assertNotIn('name="sort"', rip_form)
        # The In stock switch keeps it.
        self.assertIn('name="in_stock"', stock_form)
        self.assertIn('<input type="hidden" name="sort" value="price">', stock_form)

    def test_a_sort_chosen_with_the_switch_on_is_used_and_kept_when_it_goes_off(self):
        # Three times the cards in each of the box's packs: the cheapest a card now, though the pack costs less.
        Product.objects.filter(pk=self.box.pk).update(cards_per_pack=30)
        html = self.page(reverse("web:search"), game="pokemon", rip="on")
        by_card = self.rows(html)
        self.assertEqual(by_card[:2], [self.box.name, self.sparks.name])
        html = self.page(reverse("web:search"), game="pokemon", rip="on", sort="price")
        self.assertEqual(self.selected(html), "price")
        names = self.rows(html)
        self.assertEqual(sorted(names), sorted([self.sparks.name, self.box.name, self.etb.name, self.gone.name]))
        self.assertEqual(names, self.by_price(html))
        self.assertNotEqual(names, by_card)
        self.assertEqual(names[0], self.sparks.name)
        self.assertIn("Products you open, in the order you chose.", html)
        self.assertNotIn("cheapest a card first", html)
        # Still only the products you open, each with its Price check.
        self.assertIn("Good price", html)
        rip_form = html[html.index('class="cx-tools"'):]
        rip_form = rip_form[:rip_form.index("</form>")]
        self.assertIn('<input type="hidden" name="sort" value="price">', rip_form)


class EverySetTests(CompactCase):
    """A game's page lists its newest sets and brings the rest when asked (web/compact.py SETS_SHOWN). Pokémon's page
    listed all 2,050 of its sets, 1.07 MB of its 1.2 MB (the owner, 19 Dec 2026: "I want it to feel extra snappy in all
    aspects of the navigation")."""

    def test_full_rows_at_every_width(self):
        # One a row on a phone, three on a tablet, four and more on a desktop screen: the last row is never short.
        self.assertTrue(all(compact.SETS_SHOWN % across == 0 for across in range(1, 7)))

    def test_the_newest_sets_then_show_all(self):
        with mock.patch.object(compact, "SETS_SHOWN", 1):
            html = self.page(self.pokemon.get_absolute_url())
        sets = section(html, '<ul class="cx-sets">', "</ul>")
        self.assertIn("Mega Evolution—Delta Reign", sets)
        self.assertNotIn("Surging Sparks", sets)
        self.assertIn('<p class="dt-more dt-more--all"><a class="dt-more__link" href="/games/pokemon/?sets=all#cx-sets-title" '
                      'data-every-set>Show all 2 Pokémon sets</a></p>', html)
        # The page's counts are the game's, not the list's.
        self.assertIn("out of 5 listed across 2 sets.", html)

    def test_the_page_with_every_set(self):
        with mock.patch.object(compact, "SETS_SHOWN", 1):
            html = self.page(self.pokemon.get_absolute_url(), sets="all")
        sets = section(html, '<ul class="cx-sets">', "</ul>")
        self.assertLess(sets.index("Mega Evolution—Delta Reign"), sets.index("Surging Sparks"))
        self.assertNotIn("data-every-set", html)
        # The same page for search engines, which robots.txt keeps off any game address with a query.
        self.assertIn('<link rel="canonical" href="http://testserver/games/pokemon/">', html)
        self.assertIn("Disallow: /games/*?", self.page("/robots.txt"))

    def test_a_game_with_no_more_sets_has_no_link(self):
        self.assertNotIn("data-every-set", self.page(self.pokemon.get_absolute_url()))

    def test_the_page_with_every_set_is_kept_warm_while_a_game_has_more(self):
        from web import pagecache, warming

        with override_settings(RIPRAPTOR_PAGE_CACHE_SECONDS=300), mock.patch.object(compact, "SETS_SHOWN", 1):
            self.assertEqual(pagecache.game_paths([self.pokemon]), ["/games/pokemon/"])   # not counted yet
            compact.game_sets(self.pokemon)
            self.assertEqual(compact.sets_count(self.pokemon), 2)
            self.assertEqual(pagecache.game_paths([self.pokemon]), ["/games/pokemon/", "/games/pokemon/?sets=all"])
            warming.warm_pages(only={"page:/games/pokemon/?sets=all"})
            self.assertTrue(pagecache.has("/games/pokemon/?sets=all"))
            host, scheme = pagecache.warm_host()   # kept for the site's own address (pagecache.keepable)
            response = self.client.get("/games/pokemon/", {"sets": "all"}, HTTP_HOST=host, secure=scheme == "https")
            self.assertEqual(response[pagecache.HEADER], "cached")
            self.assertIn("Surging Sparks", response.content.decode())
            with mock.patch.object(compact, "SETS_SHOWN", 2):
                self.assertEqual(pagecache.game_paths([self.pokemon]), ["/games/pokemon/"])
            switch(on=False)
            self.assertEqual(pagecache.game_paths([self.pokemon]), ["/games/pokemon/"])

    def test_show_all_adds_the_rest_in_place(self):
        script = static_text("js/feed.js")
        handler = script[script.index('closest("a[data-every-set]")'):]
        handler = handler[:handler.index("if (!placed) location.assign(link.href)")]
        # After the sets on screen, never in their place, so nothing moves under the finger, and Back from a set
        # comes back to every set.
        self.assertIn("list.appendChild(added)", handler)
        self.assertNotIn("replaceWith", handler)
        self.assertIn('history.replaceState(history.state, "", address)', handler)
        self.assertIn('new CustomEvent("ripraptor:content", { detail: list })', handler)
        # Each picture is set up once, though the whole list is sent again.
        site = static_text("js/site.js")
        self.assertIn("if (settledImages.has(img)) return;", site)
