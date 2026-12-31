from django.urls import path, re_path

from guides import views as guides

from . import (android_app, black_friday, chatgpt_feed, compare_page, dashboard, embed, for_shops, helper_api, old_addresses, price_list,
               push_views, refer_views, report, reports, scenarios, scorecard, site_verification, views, weekly_views)
from .feeds import DealsFeed

app_name = "web"

urlpatterns = [
    path("", views.home, name="home"),
    path("search/", views.search, name="search"),
    path("api/search/", views.search_api, name="search_api"),
    path("api/deck/", views.deck_api, name="deck_api"),
    path("api/recent/", views.recent_api, name="recent_api"),
    path("api/picks/", views.picks_api, name="picks_api"),
    path("api/note/", views.note_api, name="note_api"),
    # A laptop helper's reads (web/helper_api.py, catalogue/helper.py): its key, never a visitor.
    path("api/helper/claim/", helper_api.claim, name="helper_claim"),
    path("api/helper/<int:read_id>/plan/", helper_api.plan, name="helper_plan"),
    path("api/helper/<int:read_id>/pages/", helper_api.pages, name="helper_pages"),
    path("api/helper/<int:read_id>/hand-back/", helper_api.hand_back, name="helper_hand_back"),
    path("swipe/", views.deck, name="deck"),
    path("deals/", views.deals, name="deals"),
    path("black-friday/", black_friday.hub, name="black_friday"),
    path("black-friday/<slug:game_slug>/", black_friday.game_page, name="black_friday_game"),
    # The Boxing Day sales, on the same pages (web/black_friday.py; the owner chose them, 19 Dec 2026).
    path("boxing-day/", black_friday.boxing_hub, name="boxing_day"),
    path("boxing-day/<slug:game_slug>/", black_friday.boxing_game_page, name="boxing_day_game"),
    path("find/", views.find, name="find"),
    path("find/list/", views.find_list, name="find_list"),
    path("find/photo/", views.search_photo, name="search_photo"),
    path("search/voice/", views.voice_search, name="voice_search"),
    path("search/help/", views.search_help, name="search_help"),
    path("new/", views.latest_drops, name="new"),
    path("drops/", views.drops, name="drops"),
    path("drops/remind/<int:set_id>/", views.drop_ask, name="drop_ask"),
    path("cheapest-per-card/", views.cheapest_per_card, name="per_card"),
    # The weekly price wrap (web/weekly.py): every week's, and each one at its own dated address, kept up.
    # Reports (web/reports.py): the UK Sealed Fair-Price Index, each month at its own address with its figures as CSV.
    # A product's price box for other sites (web/embed.py): the code to paste, and the box in their frame.
    path("embed/<int:pk>/", embed.page, name="embed"),
    path("embed/<int:pk>/box/", embed.box, name="embed_box"),
    path("reports/", reports.reports, name="reports"),
    path("reports/sealed-fair-price-index/", reports.fair_price_index, name="fair_price_index"),
    path("reports/sealed-fair-price-index/index.csv", reports.fair_price_index_csv, name="fair_price_index_csv"),
    path("reports/sealed-fair-price-index/<str:month>/", reports.fair_price_report, name="fair_price_report"),
    path("reports/sealed-fair-price-index/<str:month>/data.csv", reports.fair_price_csv, name="fair_price_csv"),
    path("reports/sealed-fair-price-index/<str:month>/price-record.csv", reports.fair_price_record_csv,
         name="fair_price_record_csv"),
    path("weekly/", weekly_views.weekly_index, name="weekly"),
    path("weekly/<str:day>/", weekly_views.weekly_wrap, name="weekly_wrap"),
    path("prices/", price_list.prices_index, name="prices"),
    path("prices/<slug:game_slug>/", price_list.prices_for_game, name="prices_game"),
    path("prices/<slug:game_slug>/<slug:kind_slug>/", price_list.prices_for_game, name="prices_kind"),
    # The Watchlist (web/shopping.py): the visitor's cookie, changed only by these. One list since 9 Dec 2026, when the
    # shopping list joined it: its old address sends people here, and its forms keep their addresses.
    path("watchlist/", views.watchlist, name="watchlist"),
    path("watchlist/alert/", views.search_alert_ask, name="search_alert_ask"),
    path("watchlist/manage/", views.manage_ask, name="manage_ask"),
    path("watchlist/save/<slug:slug>/", views.watchlist_save, name="watchlist_save"),
    path("watchlist/unsave/<slug:slug>/", views.watchlist_unsave, name="watchlist_unsave"),
    path("watchlist/save-all/", views.watchlist_save_all, name="watchlist_save_all"),
    path("shopping-list/", views.shopping_list, name="shopping_list"),
    path("shopping-list/remove/<slug:slug>/", views.list_remove, name="list_remove"),
    path("shopping-list/clear/", views.list_clear, name="list_clear"),
    path("shopping-list/quantity/<slug:slug>/", views.list_quantity, name="list_quantity"),
    path("shopping-list/add-many/", views.list_add_many, name="list_add_many"),
    # Under /alerts/confirm/, /alerts/stop/ and /alerts/manage/, so they are private links like the stock
    # alerts' (no third-party script, kept out of search engines by robots.txt).
    path("alerts/manage/<str:token>/", views.alerts_manage, name="alerts_manage"),
    path("alerts/confirm/drop/<str:token>/", views.drop_confirm, name="drop_confirm"),
    path("alerts/stop/drop/<str:token>/", views.drop_stop, name="drop_stop"),
    path("alerts/confirm/search/<str:token>/", views.search_alert_confirm, name="search_alert_confirm"),
    path("alerts/stop/search/<str:token>/", views.search_alert_stop, name="search_alert_stop"),
    path("alerts/<slug:slug>/", views.alert_ask, name="alert_ask"),
    path("alerts/confirm/<str:token>/", views.alert_confirm, name="alert_confirm"),
    path("alerts/stop/<str:token>/", views.alert_stop, name="alert_stop"),
    path("refer/", refer_views.refer, name="refer"),
    # Private links from the refer a friend emails, like the alerts' (no third-party script, not indexed).
    path("refer/confirm/<str:token>/", refer_views.refer_confirm, name="refer_confirm"),
    path("refer/claim/<str:token>/", refer_views.refer_claim, name="refer_claim"),
    path("refer/address/<str:token>/", refer_views.refer_address, name="refer_address"),
    path("refer/stop/<str:token>/", refer_views.refer_stop, name="refer_stop"),
    path("r/<str:code>/", refer_views.refer_friend, name="refer_friend"),
    path("contact/", views.contact, name="contact"),
    path("contact/c/<str:token>/", views.contact_thread, name="contact_thread"),
    # How a shop is read and labelled, and how it puts something right (web/for_shops.py; the Geek Native brief).
    path("for-shops/", for_shops.for_shops, name="for_shops"),
    path("for-shops/thanks/", for_shops.for_shops_thanks, name="for_shops_thanks"),
    path("list-your-shop/", views.list_shop, name="list_shop"),
    path("list-your-shop/thanks/", views.list_shop_thanks, name="list_shop_thanks"),
    path("list-your-shop/remove/", views.remove_shop, name="remove_shop"),
    path("list-your-shop/remove/thanks/", views.remove_shop_thanks, name="remove_shop_thanks"),
    path("games/", views.games, name="games"),
    path("games/<slug:game_slug>/", views.game_detail, name="game"),
    path("games/<slug:game_slug>/<slug:set_slug>/", views.set_detail, name="set"),
    # A game's list of every product goes on at clean addresses, page 2 on (web/type_pages.py all_url).
    path("games/<slug:game_slug>/all-products/<int:page>/", views.all_products_page, name="all_products_page"),
    # A product's page, under its game and its kind (catalogue/product_urls.py): each step of the address is a page.
    path("games/<slug:game>/<slug:kind>/<slug:slug>/", views.product_detail, name="product"),
    # Where product pages were until 4 Dec 2026: sent on to the page for good.
    path("products/<slug:slug>/", views.product_detail, name="product_old"),
    # Set pages' address before /games/<game>/<set>/, which Google still asks for (web/old_addresses.py old_set).
    path("sets/<slug:slug>/", old_addresses.old_set, name="set_old"),
    # The Report link's form on a product page posts here; it sends the visitor back to the product.
    path("products/<slug:slug>/report/", views.report_listing, name="report_listing"),
    path("products/<slug:slug>/ask/", views.ask_rip, name="ask_rip"),
    # Share as post: the caption and the picture's address, and the picture itself (web/share.py).
    path("products/<slug:slug>/post/", views.product_post, name="product_post"),
    path("products/<slug:slug>/post.png", views.product_post_image, name="product_post_image"),
    # Share to story: the tall picture (web/share.py).
    path("products/<slug:slug>/story.png", views.product_story_image, name="product_story_image"),
    # Rip's answer as a card to share (web/share.py), while the answer is kept.
    path("products/<slug:slug>/rip.png", views.ask_rip_card, name="ask_rip_card"),
    path("go/<int:listing_id>/", views.go, name="go"),
    path("go/<int:listing_id>/continue/", views.go_continue, name="go_continue"),
    path("go/search/<slug:slug>/<str:market>/", views.go_search, name="go_search"),
    path("about/", views.about, name="about"),
    # What RipRaptor compares and how, for "the best UK website to compare sealed trading card prices" (Ben's brief,
    # 14 Dec 2026; web/compare_page.py).
    # What someone wants to do and the one-shop shopping list for it (web/scenarios.py; the owner chose /plan/, 31 Dec 2026).
    path("plan/", scenarios.plans, name="plan"),
    path("plan/basket/", scenarios.plan_basket, name="plan_basket"),
    path("plan/<slug:slug>/", scenarios.plan_for, name="plan_for"),
    path("compare-sealed-trading-card-prices-uk/", compare_page.compare, name="compare"),
    path("shops/", views.shops, name="shops"),
    # A shop's scorecard (web/scorecard.py), reached from its label beside its prices; no page lists every shop.
    path("shops/<slug:slug>/", scorecard.shop_scorecard, name="shop_scorecard"),
    path("ask-rip/", views.ask_rip_about, name="ask_rip_about"),
    path("guides/", guides.hub, name="guides"),
    path("guides/fair-price/", guides.fair_price, name="fair_price"),
    # The guide built from live prices (guides/compare.py), before the guides written in Admin.
    path("guides/compare-sealed-tcg-prices-uk/", guides.compare_guide, name="guide_compare"),
    path("guides/<slug:slug>/", guides.guide, name="guide"),
    path("guides/<slug:slug>/checklist/", guides.checklist, name="guide_checklist"),
    path("guides/<slug:slug>/feedback/", guides.feedback, name="guide_feedback"),
    # The owner's dashboard: staff only, a private page like the alert links (no third-party script, not indexed).
    path("dashboard/", dashboard.dashboard, name="dashboard"),
    path("dashboard/layout/", dashboard.dashboard_layout, name="dashboard_layout"),
    # The dashboard as a text file to attach to a message (web/report.py).
    path("dashboard/report.txt", report.download, name="dashboard_report"),
    path("terms/", views.terms, name="terms"),
    path("api/products/<slug:slug>/prices/", views.product_prices_api, name="product_prices_api"),
    path("robots.txt", views.robots_txt, name="robots"),
    # Never RipRaptor's: the domain's earlier site, whose Twitch video download pages under /en/ were still in Google's
    # index (Search Console, 18 Dec 2026). Gone, so Google drops them, never redirected to the home page.
    re_path(r"^en(?:/.*)?$", views.gone, name="gone"),
    # Each served from a copy built in the background (web/sitemap_files.py).
    path("sitemap.xml", views.sitemap_whole, name="sitemap"),
    # The same addresses split by kind of page, and the index that lists the parts (views.sitemap_index), so Search
    # Console reports each kind's indexing by itself. The whole list above stays for everything that reads it.
    path("sitemap-index.xml", views.sitemap_index, name="sitemap_index"),
    path("sitemap-<slug:section>.xml", views.sitemap_section, name="sitemap_section"),
    path("llms.txt", views.llms_txt, name="llms"),
    # Yandex Webmaster's proof the site is ours (web/site_verification.py).
    path(site_verification.YANDEX_FILE, site_verification.yandex, name="yandex_verification"),
    # The IndexNow key file (catalogue/indexnow.py), after every other .txt address.
    path("<str:key>.txt", views.indexnow_key, name="indexnow_key"),
    path("manifest.webmanifest", views.manifest, name="manifest"),
    # The Android app's service worker and the offline page it keeps (web/android_app.py).
    path("sw.js", android_app.service_worker, name="service_worker"),
    # Push notifications for alerts, turned on and off from an alert's own page (web/push_views.py).
    path("alerts/push/on/", push_views.push_on, name="push_on"),
    path("alerts/push/off/", push_views.push_off, name="push_off"),
    path("offline/", android_app.offline, name="offline"),
    # The product file for ChatGPT's merchant portal, in each form it may take (web/chatgpt_feed.py).
    re_path(r"^feeds/chatgpt-products\.(?P<form>jsonl|csv)(?P<packed>\.gz)?$", chatgpt_feed.feed, name="feed_chatgpt"),
    path("feeds/deals.xml", DealsFeed(), name="feed_deals"),
    path("feeds/<slug:game_slug>.xml", DealsFeed(), name="feed_game"),
]
