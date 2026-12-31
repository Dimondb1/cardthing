"""
The site's layout and design rules, as data. web/tests_design_rules.py reads this file and fails the build when a
page breaks a rule, so a rule is kept because it cannot be broken quietly, not because someone remembered it. The
owner, 25 Nov 2026, of a page built with a design of its own: "why is it different than everything else. we need
this site to stick to strict layout and design rules and should be implemented and enforced".

The rules, each with its test:

1. Every page has a kind. A page that lists products to choose from is a LIST page; every other page is STANDARD. A
   new address cannot be added without saying which (PAGES, NOT_PAGES).
2. A LIST page wears the look the site is in (web/look.py). In the compact look that is: the compact body, the search
   box and games at the foot of a phone (the dock), the status line or the home page's numbers, and its products as
   compact rows. In the classic look: none of those, and its products as cards. It has no design of its own.
   A STANDARD page in the compact look carries the dock on a phone too (base.html's dock block, feed.site; the owner,
   10 Dec 2026, of the app's testers' "the bottom search bar and game tabs ... disappear on some pages"): the phone's
   bar alone, with no game marked. A product's page keeps its buy bar at the foot instead, and the swipe page, the
   owner's dashboard, the Leaving page and the offline page have neither.
   On a desktop screen (from 64rem; the owner, 26 Nov 2026) the same parts are laid out for the width: the list leads
   with three steps, each a shared part with its label (the dock's games, compact_set_row.html, compact_tiles.html),
   and the compact rows are shown as cards in a grid whose columns follow the space, or as rows with List chosen. The
   markup is the same row on every screen: only site.css lays it out, so a phone is unchanged. The games are a row
   of bordered buttons the width of the page, the less popular behind More (web/feed.py DESK_BAR); where the row has
   room, as many of those as fit join it, each name whole, and More goes once none are left (feed.js; the owner,
   9 Dec 2026: "if they can be shown they should be"). Today's best deals on a desktop screen are two full rows
   however many columns the width gives (feed.js; the same day: "missing deals for no reason leaving a gap"). A
   set's page opens with its banner (cx-sethead): the set's picture and figures on a band warming to a soft orange,
   its chase cards as a small deck from a tablet up, and the picture chosen in Admin for the set or its game at its
   end (ProductSet.banner; the owner, 9 Dec 2026, with a picture of it). A game's page opens with the same banner:
   the newest set's picture, the game's name and figures, and the game's picture (Game.banner; the owner, the same
   day). Its name there is not the page's heading, which stays for search engines and screen readers. From 80rem Ask
   Rip sits beside the page as a column that is part of it (questions, the box, Quick insights), never a card over
   it, and its questions are neutral rows: orange is for what sends and what is chosen.
   A list that sells an event (the Black Friday pages; the owner, 27 Nov 2026, of a head that was a paragraph and a
   line of links over small rows: "just a load of ... text and tiny products") leads with the seasonal banner as
   its head (bf-banner--lead: the heading and the page's real figures), has its shortcuts as chips, and draws the
   same compact rows as picture tiles (crows--tiles: two across a phone, a badge on the picture). Its words come
   after its products. These are modifiers of shared parts, for any such list to use: still no design of its own.
3. A product is only ever shown through one of the shared parts in PRODUCT_PARTS (a row, a card, a table row...), or
   named in a sentence (PROSE). A new way to show a product is a new entry here, which the owner agrees first.
4. Every page has exactly one main heading.
5. The stylesheet holds no values of its own: every colour (web/tests_dark_mode.py), text size, weight, corner and
   font is a token from tokens.css, and it may hold no more bare lengths or timings than it does today (RAW_MOST:
   the numbers only go down). Only the breakpoints in BREAKPOINTS are used.
6. A template styles nothing itself: no style attributes or style blocks beyond the few listed in TEMPLATE_STYLES,
   each of which sets a figure only the page knows (a chart bar's height) or switches on a browser feature.

The product page (a standard page) has its parts on colours of their own, the owner's brief of 9 Dec 2026 ("Separate
sections with colour"): the price box, the shops' table and Product details graphite (--color-panel), Price history
slate blue (--color-panel-history), the Ask Rip button and his column's head warm charcoal (--color-rip-warm), the
main Buy buttons the owner's orange (--color-buy) and Amazon's a neutral outline. From 80rem Ask Rip is in one place at
a time: his column beside the page holds the questions, the one box and the conversation, and the page has only the
button that opens it while it is closed.

Still to bring over (LIST_LATER): pages that list products but keep the usual shell in every look, as they did before
these rules. They are named here so they are not forgotten, and move to LIST with the owner's say.
"""

LIST, STANDARD = "list", "standard"

# Every address in web/urls.py that answers with a page, by its name.
PAGES = {
    # Products to choose from: these wear the look.
    "home": LIST, "search": LIST, "game": LIST, "set": LIST, "per_card": LIST, "all_products_page": LIST,
    "black_friday": LIST, "black_friday_game": LIST,
    "boxing_day": LIST, "boxing_day_game": LIST,   # the Boxing Day sales: Black Friday's page (the owner, 19 Dec 2026)
    # Everything else keeps the usual shell in every look.
    "product": STANDARD, "deals": STANDARD, "drops": STANDARD, "prices": STANDARD, "prices_game": STANDARD,
    "prices_kind": STANDARD,
    "games": STANDARD, "deck": STANDARD, "find": STANDARD, "find_list": STANDARD, "search_photo": STANDARD,
    "watchlist": STANDARD, "about": STANDARD, "ask_rip_about": STANDARD,
    "guides": STANDARD, "fair_price": STANDARD, "guide_compare": STANDARD, "guide": STANDARD,
    "guide_checklist": STANDARD, "contact": STANDARD, "contact_thread": STANDARD, "list_shop": STANDARD,
    "list_shop_thanks": STANDARD, "remove_shop": STANDARD, "remove_shop_thanks": STANDARD, "terms": STANDARD,
    "refer": STANDARD, "refer_confirm": STANDARD, "refer_claim": STANDARD, "refer_address": STANDARD,
    "refer_stop": STANDARD, "refer_friend": STANDARD, "alert_ask": STANDARD, "alert_confirm": STANDARD,
    "alert_stop": STANDARD, "alerts_manage": STANDARD, "manage_ask": STANDARD, "drop_ask": STANDARD,
    "drop_confirm": STANDARD, "drop_stop": STANDARD, "search_alert_ask": STANDARD,
    "search_alert_confirm": STANDARD, "search_alert_stop": STANDARD, "report_listing": STANDARD,
    "ask_rip": STANDARD, "product_post": STANDARD, "go": STANDARD, "go_continue": STANDARD,
    "dashboard": STANDARD, "offline": STANDARD, "weekly": STANDARD, "weekly_wrap": STANDARD,
    "for_shops": STANDARD, "for_shops_thanks": STANDARD,   # how shops are read, labelled and corrected (web/for_shops.py)
    "shop_scorecard": STANDARD,   # a shop's scorecard (web/scorecard.py; Ben's handover, 14 Dec 2026)
    "compare": STANDARD,   # what RipRaptor compares and how, laid out as a guide (web/compare_page.py; Ben's brief, 14 Dec 2026)
    "plan": STANDARD, "plan_for": STANDARD,   # shopping lists for what someone wants to do (web/scenarios.py; 31 Dec 2026)
    # Reports (web/reports.py; the owner chose them, 14 Dec 2026): figures in the shared table of figures.
    "reports": STANDARD, "fair_price_index": STANDARD, "fair_price_report": STANDARD,
    # A product's price box for other sites (web/embed.py; the owner chose it, 14 Dec 2026): the code to paste.
    "embed": STANDARD,
}

# Addresses that are not pages: data for scripts, pictures, files, form posts and redirects.
NOT_PAGES = {
    "search_api", "deck_api", "recent_api", "picks_api", "note_api", "product_prices_api", "voice_search", "search_help",
    "product_post_image", "product_story_image", "ask_rip_card", "robots", "sitemap", "sitemap_index", "sitemap_section", "llms", "indexnow_key", "product_old", "set_old",
    "manifest", "service_worker", "feed_deals", "feed_game", "feed_chatgpt", "dashboard_report", "dashboard_layout", "guide_feedback",
    "shopping_list", "watchlist_save", "watchlist_unsave", "watchlist_save_all",
    "list_remove", "list_clear", "list_quantity", "list_add_many", "go_search", "new", "shops",
    "push_on", "push_off", "yandex_verification", "fair_price_csv",
    "fair_price_record_csv", "fair_price_index_csv",
    "plan_basket",   # opens the shop's basket with a plan's list in it (web/scenarios.py), as go does a product
    "embed_box",   # a product's price box in another site's frame (web/embed.py): a document of its own, not a page
    "helper_claim", "helper_plan", "helper_pages", "helper_hand_back",   # a laptop helper's reads (web/helper_api.py)
    "gone",   # addresses that were never the site's (the domain's earlier /en/ pages): the not-found page, answered 410
}

# Pages that list products but keep the usual shell for now (see the notes above).
LIST_LATER = {"deals", "drops", "prices_game", "prices_kind", "watchlist"}

# The shared parts a product may be shown through, by the class on the part: the link to a product's page sits
# inside one of these on every page, in every look.
PRODUCT_PARTS = {
    "crow",             # a compact row (compact_row.html); a picture tile in a crows--tiles list. Its badge and
                        # line are green for a saving and plain for anything else (row_plain)
    "card",             # a product card (product_card.html)
    "feed-card",        # a card on the feed's rails (feed_card.html)
    "cx-deal",          # a deal in the compact strip (compact_strip.html)
    "pick-card",        # a large card in Rip's Picks at the top of the home page (rips_picks.html; the owner asked
                        # for it, 28 Dec 2026: "nice big images with genuinely good reasons to buy")
    "trending__item",   # a tile in a row that scrolls sideways: featured deals, picks, recently viewed
    "saving",           # a Deals page saving
    "drop",             # a slim row with one figure (Deals: price drops, lows and restocks)
    "price-table",      # a row of a table of figures (UK prices, Black Friday's figures)
    "ask-pick",         # a pick in the Ask sheet and the empty search
    "hub-answer__row",  # a game page's cheapest of each kind
    "result",           # a related product on a product page (product_row.html)
    "cheapest-card",    # a set's cheapest product, under its heading
    "watch__item",      # a watchlist row
    "drop-card",        # a drop's card on the Drops page, with its shops' offers
}
# Shared parts that show something other than our products (the owner agreed each first): a set's most valuable
# single cards by Cardmarket's price, on its product pages and its page (top_cards.html; 2 Dec 2026), and the same
# cards as a small deck of pictures beside a product's name, swiped through and tapped open (chase_deck.html; the
# owner, 2 Dec 2026, with a screenshot: "card images that can swiped through like a deck keep them small tap they
# expand and tap gain it makes them small"), and in a set's banner from a tablet up (the owner, 9 Dec 2026: "Chase
# cards could go here").
CARD_PARTS = {"top-cards", "chase-deck"}
# Shared parts that lead to lists of products rather than show one (the owner agreed each first): Christmas gifts on a
# home page and each game's page, three tabs (By budget, Who's it for?, Gift ideas) over panels of four tiles that
# swipe from one to the next, every tile a list of what is in stock (season/christmas_gifts.html, web/gifts.py; the
# owner's brief of 3 Dec 2026, "Implement the approved Christmas gifts concept"). Its heading is the one heading on
# the site drawn as a banner: a band of its own colour (--gift-band) with a present between two sparks at its right
# (the owner, the same day, with a picture: "The Christmas gifts header looks sad, can you do this"). It is still a
# section-head with a section-head__title. The one other heading on a band is a set's page's own (cx-sethead: the
# owner, 9 Dec 2026, with a picture: "Could we add a banner like this"); no other takes one without the owner's say.
# A game's page wears the same band with the game's name on it, which is not a heading there (the owner chose the band
# for the game's page, 9 Dec 2026).
# The plans' picture cards (plan_card.html, web/scenarios.py) lead to a shopping list for something someone wants to do,
# in a row on the home page and a grid on the plans' own page (the owner, 31 Dec 2026: "a window carousel ... little
# images to show the scenarios").
LIST_PARTS = {"gifts", "scene-card"}
# A product named in a sentence: a plain link in running text.
PROSE = {"hub-about__text", "browse-head__intro", "cx-setintro", "hub-faq__a", "prose", "guide"}

# The breakpoints the stylesheet may use, in rem (a max-width one stops a hair under the next min-width).
BREAKPOINTS = {"14.99", "15.99", "18.99", "22.5", "39.99", "40", "47.99", "48", "59.99", "60", "64", "74", "75", "80"}

# The most bare lengths and timings the rules of site.css may hold: what they held on 25 Nov 2026. A breakpoint is not
# counted (a custom property cannot stand in a media query). New rules use tokens, so these only go down; lower them
# when they do.
RAW_MOST = {"px": 159, "rem": 105, "time": 12}
# Properties whose every value is a token (or one of PLAIN), with the few bare values there are.
TOKEN_ONLY = {"font-size": {"1.5rem"}, "font-weight": set(), "border-radius": set(), "font-family": set()}
PLAIN = {"inherit", "none", "0", "50%", "100%", "initial", "unset", "normal"}

# Templates that set a style themselves: {template: (style attributes, style blocks)}, the most each may hold.
TEMPLATE_STYLES = {
    "web/browse.html": (0, 1), "web/compact/_scripts.html": (0, 1), "web/home_feed.html": (0, 1),   # page transitions
    "web/product.html": (0, 1), "web/find.html": (1, 1),
    "web/dashboard.html": (1, 0), "web/includes/dash/claude.html": (1, 0), "web/includes/dash/clicks.html": (1, 0),
    "web/includes/dash/money.html": (1, 0), "web/includes/dash/shops.html": (1, 0),
    "web/includes/dash/visitors.html": (1, 0),                                                     # a bar's own width
    "web/includes/price_chart.html": (3, 0), "web/includes/mark_hunt.html": (1, 0),
    "web/includes/season/easter_scene.html": (1, 0), "web/includes/spotlight.html": (1, 0),
}
