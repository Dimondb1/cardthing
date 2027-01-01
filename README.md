# RipRaptor

Compare UK prices for sealed trading card game products. Django 5.2, SQLite by
default, no JavaScript framework.

## Run it locally

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate          # also creates all default site wording
python manage.py seed_catalogue   # real games, sets and products, no prices yet
python manage.py createsuperuser
python manage.py runserver
```

Site: http://127.0.0.1:8000/ Admin: http://127.0.0.1:8000/admin/

Project rules for anyone (or any AI) working on the code are in `CLAUDE.md`.

For a design review without real retailers, `python manage.py seed_demo`
loads fictional retailers on `.example` domains with generated prices. It only
runs with `DJANGO_DEBUG` on, and `--flush` replaces what is there.

## Running it on your own computer

The quick way: double-click `start.command` (Mac) or `start.bat` (Windows).
It installs what it needs, loads the catalogue, asks you to create an admin
login the first time, and opens the site. `check_shop.command` /
`check_shop.bat` asks for a shop address and reports whether it can be
imported.

The manual way:

You need Python 3.11 or newer (python.org, or `brew install python` on a
Mac). Then, in a terminal, inside the project folder:

```sh
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_catalogue
python manage.py createsuperuser
python manage.py runserver
```

Open http://127.0.0.1:8000/ in a browser, and http://127.0.0.1:8000/admin/
for admin. To see it on your phone, run
`python manage.py runserver 0.0.0.0:8000`, add your computer's local IP
address (for example `192.168.1.20`) to `DJANGO_ALLOWED_HOSTS`, and open
`http://192.168.1.20:8000/` on the phone while both are on the same wifi.

Prices only update while the importer runs, so on a local machine run
`python manage.py import_prices` by hand, or leave a terminal running:

```sh
while true; do python manage.py import_prices; sleep 3600; done
```

## Adding products in bulk

```sh
python manage.py import_products products.csv
```

takes columns `name`, `game`, `type` (booster_box, elite_trainer_box, bundle,
collection_box, deck, tin, booster_pack, gift_set, other, or ETB) and
optionally `set`, `set_code`, `ean`, `release_date` (YYYY-MM-DD) and
`image_url`. Loading the same file again updates the details. A game the
classifier knows is created if no shop has brought one of its products in
yet. A product given a release date in the file is kept while no shop lists
it, so eBay, Amazon and the stockist finder can look for it: `tidy_catalogue`
only removes products that shops brought in. `catalogue/data/union_arena.csv`
holds the Union Arena products a visitor asked for; the installer loads it
on every update, so a product added to that file reaches the site with the
next update.

`scripts/browser_sweep.py` drives every public page in a real browser and
reports script errors, horizontal overflow, unlabelled controls and tap
targets under 24px, at 320, 375, 768 and 1280px wide. It needs
`pip install playwright` and a running dev server.

**The narrowest phone is 320px** (`web/tests_narrow_phones.py`). The Play
app's testers (10 Dec 2026) used an Android phone 320px wide, and every
change until then had been checked at 375px and up. What their report
changed, all in `site.css`:

- A phone's product row (under 640px): the price column is no wider than the
  price (`--crow-offer`), its small lines ("9 packs, £12.65 each", a
  pre-order's price, "plus delivery") wrap under it, and the name runs to
  three lines, four at 360px and under. One long line there had squeezed
  every name to "Elite Trainer B...".
- The search box at the foot of a phone hides the microphone, the scanner
  and the camera once something is typed (`:has(input:not(:placeholder-shown))`),
  so the words can be read; they return when the box is emptied.
- The menu of results above that box is no taller than the room over the
  box while the keyboard is up (`--live-most`, set by `site.js` from the
  visual viewport), so its first lines are not under the status bar.
- At 360px and under the switches (Best for ripping, In stock, Great value)
  put their words under the switch; Buy now's arrow column is only the
  arrow; and the bar at the foot of a product page gives Compare prices only
  the room its words need. That bar's shop line wraps to a second line
  rather than be cut ("Buy now at e...").
- Ask Rip's box is one grid column no wider than its sheet, and under 640px
  a deal's "Checked ... ago" has a line of its own so the shop's name is
  never squeezed out.

**The rest of the testers' report** (`web/tests_app_testers.py`):

- **Back and the search menu.** The menu of results under a search box takes
  the phone's Back (and Escape) through the browser's `CloseWatcher`, where
  there is one (Chrome on Android, so the Play app): Back shuts the menu
  before it leaves the page. A page left with its menu open comes back from
  the browser's page cache shut and emptied (`pagehide`, `pageshow`).
- **Cards from the foot of the screen.** The refer a friend and Trustpilot
  review cards come up 0.3 seconds after a page opens, or not on that page:
  a tap, a key or a scroll first puts them off to a later page. They used to
  wait eight seconds or half a scroll, and slid in under a thumb. On a phone
  every such card, the analytics question included, sits above the search
  bar and games at the foot (`--card-bottom` on `body.feed-look`).
- **The barcode scanner.** When the camera does not start (refused, or its
  question dismissed) the empty picture goes, the line says "The camera did
  not start" and **Try the camera again** asks for it again.
- **When prices were checked.** The line under the header says "Latest check
  18 minutes ago": the latest check of any shop, not of every price (eBay's
  are checked once a day, and each offer carries its own time on its
  product's page). `site.js` counts the time on from the moment itself
  (`data-checked`), every half minute and when a page is shown again, and
  keeps the latest one named this visit, so a page kept by the page cache
  never says an older time than the page before it.
- **Ask Rip** shows a line under its box from the moment a question is sent
  ("Rip is reading your question and checking the prices").
- **A Double Pack Set is a bundle** (`classify.SETTLED_KINDS`), whatever the
  shop files it under; the hourly tidy retypes the ones already filed as
  booster boxes or packs.
- **The watchlist** gives one time ("checked on 9 Dec 2026 at 05:42") when
  its first and last check are the same minute.

- **The bar at the foot of a phone, on every page.** The watchlist, Find with
  Rip, the deals and drops pages, the guides and the rest had the search box
  in the header and no games; the testers found the navigation moving
  between screens. `base.html` now has a `dock` block that draws the dock
  (`feed_dock.html`, `feed.site`) for any page in the compact layout with
  none of its own, from the games already kept for the header's menu
  (`navigation.site_dock`: no query). It is the phone's bar alone (hidden
  from 768px, where those pages keep the header's search and Games menu) and
  marks no game as the one in view. A list page empties the block and draws
  its own; a product's page empties it because the buy bar has the foot; the
  swipe page, the dashboard, the Leaving page and the offline page have none.

Two findings needed no change to the site. The "Running in Chrome" notice
is drawn by Chrome for an app of this kind, not by the site. The visitor
check on first launch is shown only to a first visit from outside the
countries named in Admin, Visitor check; the testers were abroad.

Claude Code has Cloudflare's security audit skill in
`.claude/skills/security-audit` (from `cloudflare/security-audit-skill`, MIT,
its licence beside it), added on 24 Nov 2026 with `npx skills add
https://github.com/cloudflare/security-audit-skill --skill security-audit`;
`skills-lock.json` records the exact version. Ask Claude Code for a security
audit of the codebase to use it; `npx skills update security-audit` brings
the newest. It reads the code only and never probes the live site. Its
reports go to a folder outside the repository and are never committed: the
repository is public, and a list of unfixed holes would help an attacker.

A Shopify shop that sells far more than cards (Zatu: board games, puzzles,
books, about 660,000 product pages) can be read from some of its
collections instead of the whole store: set "Shopify collections" on the
retailer to their handles, separated by spaces, and the import reads
`/collections/<handle>/products.json` for each, a product in two of them
once. `setup_shops` sets Zatu's to `trading-card-games
top-5000-trading-card-games football`: a check of all of Zatu on 13 Oct 2026
found 49 buyable card products outside `trading-card-games` alone, among
them the Topps football tins, and none worth having outside these three.

Shopify lists at most 100 pages of 250 products (25,000) in a shop's
`/products.json`; page 101 answers HTTP 400. A shop with more (Japan2UK,
Total Cards) is read whole once; when that read meets the limit, the reader
picks the shop's sealed sections from its `/collections.json` list and reads
by them from the next read. A section is kept when its handle or title names
a sealed product type (booster box, elite trainer box, tin, bundle and so on,
or "sealed" or "pre-order") and names one of our games or no game at all;
one named for singles, sleeves, playmats, other accessories or another game
(One Piece, Digimon) is left. Empty sections are skipped and the biggest 60
kept. They are shown under "sealed sections picked by the reader" on the
shop's Prices in Admin, picked again every seven days, and read with the
shop's newest two pages, as for owner-set collections. Every product of
ours already listed from the shop outside those sections is read on its own,
so nothing known drops out. "Shopify collections" set by the owner always
wins: the picked sections are then not read.

A shop that sells one game and leaves it out of its product names (Clifford
TCG, a Pokémon shop: "Surging Sparks Booster Box", with no game in the
name, type, vendor or tags either) has "game when the name does not say"
set on the retailer. A product of that shop whose name, type and tags name
no game is read as that game's; one that names a game keeps it (Clifford's
few Lorcana boxes). Leave it blank for a shop that sells several games:
there a name with no game is left unmatched, as before. `setup_shops` sets
Clifford TCG's to Pokémon, and reads only its four sealed collections
(`booster-boxes booster-blister-packs etbs special-collection-boxes`): they
held all 188 of its sealed products on 27 Oct 2026, beside about 2,700
single and graded cards. A product type of "Single" is never sealed, as
"Single Card" and "Singles" were not, and a "Single Pack Blister" (one
booster pack in a blister) is.

A shop's feed is read page by page until an empty page. Some shops answer
a request past their last page with an error instead, so a later page
failing ends the read too; it is still not the whole shop, so the products
the read never reached keep their last state (a complete read would have
marked every one of them out of stock), and the run's log says which page
was lost and why.

So nothing new is missed, a shop read this way is also read from its
newest products (the first two pages of `/products.json`, about a week of
new listings at Zatu). Any of them that are our kind of product but sit
outside the collections are kept under "Products read one by one" on the
retailer and read from `/products/<handle>.js` on every read from then on.
One the shop deletes, or that later joins a collection, drops off by itself;
a busy answer keeps it for the next read. At most 300 are kept.

Insights shows how much this covers: "Shops read from part of their site"
lists the collections, how many products are listed and buyable, and how
many are read one by one. "Look sealed, left out" lists items any shop
sells that look like a sealed product of a game we list but were not
listed, from each shop's latest good read: a kind the rules do not know
yet, or one ours by name but turned away by the shop's category, its price
or the matching. What the rules leave out on purpose (cases, sleeves,
singles, figures) is not listed. It is counted by the hourly `tidy_all`,
one shop's list at a time, and the page shows the last count and when it
was made: counting while the page loaded took the one-processor server past
gunicorn's 60 seconds and out of memory. "Products where a paying shop is cheapest"
gives the share of buyable products whose cheapest shop pays a commission,
and the shops that are cheapest most often without paying. Both lead
"What to do next" when they matter.

The rules take a booster pack from 50p when its title plainly says booster
pack (Japanese and Korean packs sell under £2), a "[Pre Order]" or
"(Pre-Order)" tag before the name, and MTG Scene Boxes and Draft Nights,
holiday calendars, tuck boxes, Pokemon Center special boxes, Topps hanger
and full boxes, and "Starter Decks". A Pokemon promo number ("SVP 066") or a
plain "Holo" marks a single card. One Piece Illustration Boxes stay out: their
names are only a code, which names lose, so two would merge.

Live rips and breaks are left out too (`classify.LIVE_RIP`, part of the
not-sealed rules and read by eBay's matching): a seller opening packs on a
stream and posting the hits is not a sealed product. "Live rip", "live
break", "live opening", "rip and ship" (or "rip n ship", "rip & ship"), a box,
pack, case or group break, a break slot, a pack opening, YouTube, Twitch,
Whatnot or TikTok Live, "on stream" and "opened live" each mark one. A
shop's read refuses it, and the hourly tidy-ups take one already listed off
(its page answers 410 Gone) and drop such a listing from a real product.
"Breaking News" (a Magic set) and "Live Grand Prix" stay. The owner, 9 Nov
2026, after "Vivian's Collectible's YouTube Live Rips" showed among Delta
Reign's products: "catch the live rip listings automatically". Checked
against 13,536 product and shop titles before it went in: none caught that
should not be.

A clear plastic case to stand a box in ("Acrylic Booster Box Display",
which led Booster boxes at £19.98 on 9 Nov 2026) is not a box either: an
"acrylic" display, case, stand, holder or frame is not sealed, unless it
comes after a plus or "with" (a box sold with one, which "case" already
marks).

Stationery, homeware and model kits that card shops sell beside their
cards are not sealed either (10 Nov 2026: "Center Japan Pikachu Desktop
File" showed as a booster box): a desktop, clear, A4 or A5 file, a
notebook, a plate collection, melamine, a display stand, a model kit or
plastic model, and Bandai's Grand Ship Collection. A card file set stays.
A shop category with storage, stationery, accessories, merchandise,
homeware, apparel or clothing in it is not cards (`NOT_SEALED_CATEGORY`;
Japan2UK's "Storage File Display" is how the file came in), and "display"
names booster boxes only as a whole category ("Display", "Booster
Displays"), not inside a longer one. Checked against the live sitemap
before it went in: 37 pages go, all model kits, notebooks, the plate
collection and the file.

FANDROP, Moose Toys' blind box figures, is not cards either: a shop's
"FANDROP Star Wars ... Display" read as a Star Wars Unlimited booster box
and led Booster boxes at £13.98 on 15 Nov 2026. Any name with "fandrop" in
it is refused, and the hourly tidy-up takes off the pages already made.

Anime figures are refused by their makers and lines, as their titles never
say figure. The owner, 8 Dec 2026, of "Jewelry Bonney (Most Free Future
Ver.) Battle Record Collection Banpresto" at £22.99 on the site and on his
Christmas post: "Shouldn't have made it on". The shop filed it under One
Piece, and "Collection" made it a collection box. A name with a figure
maker (Banpresto, Bandai Spirits, Good Smile, Kotobukiya, MegaHouse, Max
Factory, Tamashii Nations, FuRyu) or line (Battle Record Collection, DXF,
Grandista, King of Artist, Glitter & Glamours, Ichibansho, Figuarts,
Nendoroid, figma, Pop Up Parade, Q Posket, Portrait of Pirates, World
Collectable Figure and others) is refused, so is anything those makers
sell, and the hourly tidy-up takes off the pages already made. "Figure
Collection" (a Pokémon box with a figure in it) stays a product.

Football boots and trainers are left out the same way: a sports shop that
sells cards too names them "adidas F50 ... World Cup Pack UK 10", and on 9
Nov 2026 they were 332 pages, one for each shoe size, read as booster
packs. A name led by a sportswear maker (adidas, Nike, New Balance, Puma, A
Bathing Ape and others) with no box, booster, tin, deck, collection,
display or bundle in it, "laceless", "football boots" or a shoe size with
its EU size marks one, and those makers and shoe categories are refused as
vendors and product types.

Some shops add the same mark to every name, which made a second page for a
product already listed (`matching.shop_marks_off`; the owner, 9 Nov 2026,
with "Delta Reign Booster Pack (MARKET)" at Impact beside the same pack at
eight shops: "Other duplicates are getting through probably"). Matching and
new names leave them out: a shop's web address (TCG Shop UK's page titles
end "tcgshopuk.co.uk": 350 pages, 128 with a twin), a marketplace tag
("(MARKET)") and a till's "One Size" with the year and game it puts in
front ("2026 Pokemon Mega Evolution Pitch Black Elite Trainer Box One
Size"; a year with no such mark stays, so 2024's holiday calendar is not
2025's). Series names some shops put in front go too, within their game:
Pokémon's "Base Set" after a series ("Mega Evolution Base Set Booster Box";
1999's Base Set stays), "Star Wars" in front of a Star Wars Unlimited set,
and Vanguard's DivineZ, overDress and will+Dress. The hourly tidy-up renames
the pages already listed and folds each into its twin, whose address the
old one redirects to, and each merge can be undone under Things to check.
"Delta Reign 3 Pack Blister Seel" stays apart from "Delta Reign 3 Pack
Blister": Seel names the promo card inside, which a shop that leaves it out
may or may not mean.

An audit of the live site on 17 Nov 2026 found six more ways one product
became two pages, and the owner approved closing all six ("Approve all").
Each is tested with the pages the audit found
(`catalogue/tests_name_gaps.py`):

- **A name written joined or split.** "Marvel Super Heroes Gift Bundle"
  and "Marvel Superheroes Gift Bundle", "Knockout" and "Knock Out",
  "Jumpstart" and "Jump Start", "LT-01" and "LT01": sixteen pairs were
  live. The key of whole words never pairs them, so there is a second key,
  the name's letters with the spaces out (`matching.squash_key`). Every
  letter and number must be the same: a pack count or a volume, which the
  words' key sets aside, stays here, so "1 Pack Blister" is not "3 Pack
  Blister" and "Vol 1 2" is not "Vol 12". (The first version read the
  words' cleaned text and would have merged those blisters; a dry run over
  the live sitemap's 6,847 product addresses and the existing tests both
  caught it.) A shop read joins such a title to the page
  (`Catalogue.by_letters`), the hourly merge joins two such pages, and a
  pair it holds back is listed as Certain.
- **A shop's own name on its titles.** Page titles end with it ("Girls
  Band Cry Premium Booster Box | Topaz Cards": 72 pages carried that
  shop's name) and some tills put it in front ("Northumbrian Tin Soldier
  One Piece: ...", which was then filed as a tin). A read takes the shop's
  own name off the end or start of its titles (`matching.own_name_off`),
  never another shop's and never a marketplace's. Left alone: a shop
  whose name is made of the words products are named in (Display Box, TCG
  Box, The Game Collection), a mystery box or pack (the shop's own make),
  and a name with neither a separator nor a kind of product before it
  ("Pokemon Cosmic Eclipse Cards" at Eclipse Cards). The hourly
  `tidy_catalogue` takes it off pages already made, by the shops that list
  each, and folds a page into its twin.
- **Sales wording** (`classify.tidy_name`): "Buy" in front with the year
  such a shop ends its titles with ("Buy Lorcana Reign of Jafar Booster
  Box 2026"), "Official Factory" and "Factory Sealed" at the end, "Card
  Game" left in front once the game's name has gone, and a language as a
  heading in front of a name that says it again ("Japanese TCG: ...
  Japanese Booster Box"). A year without "Buy" stays ("Holiday Calendar
  2025"), and so does an offer ("Buy 2 ... Save 10"), which is no product.
- **One Piece's "Extra Booster"**, the name of its EB sets, which shops add
  or leave out: "Heroines Edition Vol.2 Booster Box Extra Booster" is the
  set's Booster Box (it was a second page saying from £204.99 beside one
  saying from £119.95). Only for One Piece: Vanguard's Extra Boosters are
  sets of their own. A Premium Booster box no longer reads as a pack.
- **Damaged text** (`matching.mend`): "PokÃ©mon" and "â€“" are read back
  the way they were written, and "â??", where the feed has already lost
  the character, becomes a dash between words or an apostrophe inside one
  ("Commander Deck â?? Tyranid Swarm" was a page's heading).
- **A name all in small letters** gets capitals (`classify.proper_case`),
  with set codes in capitals and Pokémon's "ex" left small. A name with
  any capital in it is left as the shop wrote it.

None of these changes a page's address: a rename never does, and a merge
leaves the old address redirecting.

Since Impact League TCG joined (15 Oct 2026): a price of nothing but nines
(£999, £999.99, £9,999) means not for sale and the offer is left out;
second-hand stock ("trade in", a bracketed "(TRADE)" or "(TRADE/IMPORT)"
tag, "pre-owned", "second hand") is left out; and "NEW SHOP STOCK" before a
name and "(Margin)" after it are dropped. Impact League TCG sells about
10,000 products, mostly graded and single cards, so only its sealed
collections are read (`COLLECTIONS` in `setup_shops`), with its newest
products; delivery is £5.99 (basket check), with no free threshold published.

Shop titles are matched with the game prefix taken off and the separators
collapsed, so "Disney Lorcana: Shimmering Skies - Booster Box" is judged
on "Shimmering Skies Booster Box" and counts as a full match for our
product of that name. The game itself still comes from the whole title.

A feed retailer accepts a Google Shopping XML feed (RSS or Atom with the
`g:` namespace) as well as CSV: barcode (`g:gtin`) first, title second,
with `g:sale_price` over `g:price`, `g:availability` and `g:shipping`.

## Your data in Excel

The whole catalogue can be downloaded as one Excel workbook, checked and
tidied in Excel, and uploaded again to make the changes. It is done from
**Your data in Excel** in admin (`/admin/data/`, a box on the admin home),
which only a superuser can open, and which works with JavaScript off:

1. **Make a spreadsheet.** The file is made in the background and the page
   refreshes itself until **Download spreadsheet** appears, usually within
   a minute. Pick a shop first to add the items its latest read left out.
2. **Edit it in Excel.** Change only the orange columns and save it as
   Excel Workbook (.xlsx).
3. **Check this file.** Upload it. Nothing changes yet: the page lists every
   change it would make in plain words, with how many there are of each.
4. **Make the changes.** One tap makes them; a second button also makes the
   ones held for your say. The page shows how far it has got.
5. **Undo this file** takes them all back if something looks wrong.

### What is in the file

A Read me with the file's number and how to edit it, then:

| Sheet | Rows | Orange (editable) columns |
|---|---|---|
| Products | every product, except ones merged away | Name, Type, Set, Language, Barcode, Release date, Show on site, Same as product id, Not the same as |
| Listings | every shop's page, hidden ones too | Product id, Show on site, Not this product |
| Shop items | items waiting for a decision, ones marked not ours, and linked items not shown, at shops switched on | Link to product id, Decision |
| Left out | one shop's items its latest read left out, when a shop was picked | Link to product id, Decision |
| Sets | every set | Name, Code, Release date |

Grey columns (prices, stock, shop titles, the start of each shop's
description, links, counts, Look-alike group, Kept apart from) come from the
shops or the site and are ignored on upload.
Look-alike group numbers products that may be one product on two pages (the
loose duplicate key, a Chinese set code or a shared barcode, whatever their
types). Products merged away are left out, and their listings say "Merged
into" the product kept.

Nothing personal or secret goes in: the sheets are built from an allowlist
of catalogue columns, never from alerts, messages, visitors, searches,
clicks, users, the admin log, Claude's answers, the import logs, or a
retailer's affiliate format, source address or session address. eBay and
Amazon links lose their query string. Every text is written as text, so a
shop title starting with = is never a formula, and barcodes stay text, so
Excel cannot turn them into 5.05E+12.

### What each edit does

- **Name, Type, Set, Language, Barcode, Release date** change the product,
  through the same form as Django Admin, with an admin history line. A type
  set here is kept from the hourly retype. A language is added to the name
  ("(Japanese)"), as the site reads language from the name and set.
- **Name, Code, Release date** on Sets change the set. A new name or code
  can change the language of every product in the set at once, as the site
  reads language from the name and set: the preview says how many products
  change, and the change is not made when one of them would then be joined
  to its twin by the hourly merge.
- **Show on site** No hides a product, or one shop's price on Listings; Yes
  shows it again.
- **Same as product id**: put the id of the product to keep, and this row is
  merged into it. It is an undoable merge, listed under Sorted for you on
  Things to check with its own Undo, and its address redirects.
- **Not the same as**: one or more ids of look-alikes that differ, so they
  are never suggested as duplicates again.
- **new1, new2** and so on in Product id (or Set id) add a row, with a game,
  a name, a type and a release date. Other rows and sheets can use new1 as a
  product id.
- **Product id** on Listings moves a shop's page to another product. **Not
  this product** Yes takes it off and marks the item not ours, so the next
  read never matches it by name again.
- **Decision** on Shop items and Left out: Link (to the suggested product,
  or the id typed in Link to product id), Not ours, or (Shop items only)
  Look again. A link keeps the price the shop showed and when it was seen,
  so an old price stays hidden until the shop's next read checks it, and an
  item with no price waits for that read. No price is made up.

### Held, not made, already so

Each cell is compared three ways: with the download, with the file and with
the site now. Only a cell that was edited counts, and a cell the site
changed since the download is left as the site has it ("Changed on the site
since your download"). Sorting whole rows, deleting rows, moving columns and
adding columns change nothing, and nor does Find and Replace changing a grey
column; an Address or Link that is another row's means the ids were moved.

A change is **not made** when the hourly tidy-up would undo it, a shop's
next read would put it back, or Excel mixed the file up: a name that would
merge with another product, a barcode already on another product, a page
moved to a product that already has that shop, a set cleared when the name
names one, a formula, an id twice, an id not in the download, ids sorted on
their own, or a Name or Barcode column sorted on its own. A change is
**held for your say** when it is probably right but worth a look: a merge
where a shop sells both on separate pages, or the barcodes differ, or you
said before they differ; a page move, link, rename or merge that leaves a
shop's address contradicting its product's name, which the hourly tidy
would delete (an address saying Japanese on a name that no longer does);
hiding a product, clearing its date, or taking off or moving its last
shop page, when the hourly tidy would then remove it (a link to an item
with no price makes no listing until the shop's next read, so it does not
count); or a column with 50 or more
edits on more than a quarter of its rows, in case a sort mixed them up.
Every change is judged against the site as it will be once the whole file
is made, so the order of rows never changes a verdict. The first button
makes the ready changes without the held ones, so a change that only works
once a held one is made (a barcode a held merge frees, or a link that lands
on the product kept by a held merge) is held with it.

A list of changes is made only from the page it was read on: Check again
reads the file against the site as it is now and gives a new list, and a
list over a day old must be checked again, as must a list checked before
another upload of the same download made or undid changes (so a new1 both
add is added once). The same file uploaded twice
goes to where the first got to, so it is never made twice; once discarded
or undone it can be uploaded again, and so can a file made without its
held changes, to make them (what was made then reads as already so). Once
a file is made, each section's heading says what came of its changes
("Ready (12): 11 made, 1 left as it was"). An upload must be an .xlsx of 10 MB or
less with no macros. Each change is made in its own short transaction
through `catalogue/owner_edits.py`, the code paths the owner's own buttons
use, and only while the site still holds what it held at the check: one
changed since is left as it was and listed with the reason. A file waits
while a shop read holds the import lock (downloads and checks, which need
no lock, are made meanwhile), and a copy of the database is made
first when it merges, takes pages off or makes more than 200 changes,
unless the newest copy is under six hours old.

**Undo this file** takes the changes back newest first, each only while the
site still holds what the file left; one changed again since is left as it
is and listed. Once what stopped it is put right (a later merge undone
first, say), Undo this file can be tapped again to try those once more.

### How long files are kept

A file can be uploaded for 90 days after it was made (not downloaded: a
file made on 1 March and downloaded on 14 March is refused from 30 May);
after that the page asks for a fresh download. `tidy_all` clears old files every hour: a
download's workbook after 14 days, the values it was made with after 90
days, an upload's file once its changes are made or it is discarded (or
after a week), and its list of changes after 180 days, when the file can no
longer be undone (its merges can still be undone on Things to check).

### The command

```sh
python manage.py data_files                         # run what the page queued
python manage.py data_files --export data.xlsx      # write the workbook to a file
python manage.py data_files --export data.xlsx --left-out zatu-games
python manage.py data_files --check edited.xlsx     # print what it would change
```

With no arguments it runs whatever the page queued (downloads to make,
uploads to check, files to make or undo). The page starts it at once in its
own process and starts it again when a job waits 30 seconds with nobody
taking it, or its heartbeat stops, unless a runner is going already. A lock
file in the cache folder keeps a second copy from running. It runs at a lower priority than the site and is
first in line for the memory killer (score 1000, ahead of the shop reader's
500), so visitors and fresh prices come first on the 1 GB server. A runner that is stopped is taken up again where it stopped,
without making any change twice; after three stops the file is given up,
with what to tap next (for a file part made, upload it again to make the
rest, or undo it).
A database another process holds for longer than SQLite waits is waited
for, about two and a half minutes, and then left to the runner's next
start; the change is not counted as failed, nor the wait as a stop.
An update (`deploy/install.sh`) waits for a file being made before it
touches the database or restarts the site, which would stop the runner
with it. If a runner is stopped part way all the same (the memory killer,
a crash), the hourly `tidy_all` leaves the products alone for that hour,
since it could remove or join what the rest of the file counts on, and
starts the runner to finish the file, so it is finished within the hour
even with the page closed. Its log, with the details of any change that
could not be made, goes to the web app's log on the server
(`journalctl -u ripraptor`), or to `/var/log/ripraptor-import.log` when
the hourly tidy-up started it.
`--export` makes a file that can be uploaded on the page like one made
there. `--check` prints every change in plain words and changes nothing;
changes are made only from the page, after its preview. The code is
`catalogue/workbook.py` (the sheets, one spec for both directions),
`catalogue/workbook_plan.py` (the comparison and guards),
`catalogue/owner_edits.py`, `catalogue/data_jobs.py` and the views in
`web/views.py`.

`openpyxl` was added for this, the one new dependency: it writes and reads
real .xlsx files, which keep barcodes as text and dates as dates and hold
several sheets with dropdowns. A CSV cannot, and Excel damages barcodes in
one. It is loaded only by `data_files`, never by a web worker (a test checks
this). Making the file takes about 9 seconds and 140 MB on a copy of the
October catalogue (7,626 products, 13,220 listings), or 22 seconds and 210
MB with the left-out items of the shop with the longest list (capped at
5,000 rows), so it never runs in a web request. No new settings are needed.

## Adding several shops at once

```sh
python manage.py discover_shops https://shop-one.co.uk https://shop-two.com
```

works out how each shop can be read, adds it as a retailer, imports its
prices and matches products by barcode or name. Then run `check_delivery`
(below) and sort the uncertain matches under Shop products to review.

The shops RipRaptor reads are listed in `setup_shops`, which every update
runs: a new entry is added switched on and read within the hour, a shop
already there (matched by its address with or without www., its slug or its
name) keeps what was changed in Admin, and one deleted in Admin is never
added back. On 8 Nov 2026 42 shops found by searching the web were added
(138 in the list). Each was checked first: priced in pounds, sealed trading
card products listed, its robots.txt lets our reader in and no bot challenge
turned it away; shops that blocked the check were left out rather than worked
round. Their delivery came from each shop's delivery page or a test basket;
those still unknown show as "plus delivery" until the daily `check_delivery
--unknown` finds them.

**Shops we compare** was a public page listing every shop compared. The
owner took it down on 14 Nov 2026: a public list "means people could do the
same". `/shops/` now forwards permanently (301) to the home page, so old links
and search results still land somewhere. It is out of the sitemap, the
footer, the How it works page and `llms.txt`, and the desktop home's shop
count is plain text. The count itself stays (`pricing.shops_compared`: shops
switched on, not a marketplace, with at least one listing checked inside the
stale cutoff and not kept out as impossible). Every product page still names
the shop beside each price, so nothing that matters to a shopper is lost.
Hiding the page from people while showing it to search engines would be
cloaking, which Google penalises, so it is gone outright.

**Why RipRaptor** (the How it works page, first after the introduction):
short points on what the site does that a plain price list does not
(delivered prices, only stock you can buy, prices you can trust, honest
deals, searching by words, voice, photo or barcode, UK shops side by side,
alerts, independence), each a title and a line
in Site wording (`about.why.*`), filled with the live shop count and the
hours a price counts for (`web.views.why_points`). llms.txt carries the same
points, so AI assistants can quote them. Every claim is one the code makes
true; change a point's wording only if the behaviour behind it still holds.

**Add shops** (Admin, owner only, `/admin/add-shops/`, `web/add_shops.py`):
paste shop addresses, one per line. Each is saved once (`ShopToAdd`) and the
background reader checks waiting shops every 30 seconds in a thread of its
own (`catalogue/shop_adding.py`), so a slow shop never holds up price reads.
A shop already on RipRaptor (same host, with or without www.) is left as it
is; one deleted in Admin is not added back; one whose robots.txt keeps
readers like ours out, or that answers with a 401, 403 or 429, is not added
and nothing is worked round. A Shopify shop must price in pounds and list a
sealed trading card product in its first 1,000 products; any other shop
must list product pages in its sitemap whose data carries a price in pounds
(the Website source). A shop that passes is added switched on, named from
its own data, with its delivery unknown until the daily delivery check reads
it. The page lists every shop pasted with the result and why, refreshes
itself while any wait, and a shop not added can be checked again.

**Delete, and the page remembers** (the owner, 15 Dec 2026: "if a shop, once
we've added it, is shit and won't connect for whatever reason, we should be
able to just delete it again ... it always remembers if you've added it in
the past and just says that you've added this in the past, didn't work. Do
you want to try again"):

- an added shop's row says what its reading is doing
  (`shop_adding.reading_words`): not read yet, read how long ago with how many
  prices, or in red "Not connecting" with the failed reads and the last
  error, or read with no prices found;
- **Delete** sits on each shop this page added. One that has no prices,
  clicks or sales goes at one tap; any other goes to the delete page that
  says what goes with it (the one behind Crawl health, which returns here).
  Both use `crawl.delete_shop`, so why is kept in the shop's history and
  updates leave it deleted. Not while the shop is being read, and only for
  staff who may delete shops;
- the row stays, as **Deleted** (`ShopToAdd.Status.REMOVED`), with when it
  was deleted, how many times and why (`removed_at`, `removed_times`,
  `removed_why`: the reason and note given, then what its last read said).
  That is written however the shop is deleted (`RemovedShop.record` calls
  `ShopToAdd.remember_removed`): here, on Crawl health or under Retailers.
  A shop added another way and pasted here after it was deleted is shown the
  same, from its history (`shop_adding.deleted_before`);
- **Try again** on a deleted row checks it afresh and adds it back if it
  passes (`shop_adding.try_again` forgets the deletion for updates; the row
  keeps what it remembers, and says "Added again");
- pasting an address already on the list changes nothing. The rows pasted
  again are shown at the top under **Pasted before** with what happened then
  and their Try again or Check again button.

**Shop check** (Admin, owner only, `/admin/shop-check/`, `web/shop_check.py`,
`catalogue/shop_check.py`): the owner's own label for each shop, from its
public record: Checked, New (not yet checked) or Caution. The owner, 27 Nov
2026, told that a shop leading the deals was badly reviewed: "it just opens
a question about giving the user a bit more confidence in what they're
buying and what shop they're buying from", then: "Look each shop up the way
a person would (search, read what comes back) ... and use that to propose
our own label per shop ... You confirm each one in Admin".

- **The findings.** A search for each shop's reviews is read by a person or
  an assistant, never a scraper: review sites' pages are not read by a
  program, and their scores are not ours to publish. What it turned up is
  one entry a shop in a JSON file: the label proposed, a one-sentence
  reason, the review site and the rating and count the search showed, any
  complaints, and the links it rests on. The rules for the proposal are
  fixed (`catalogue/shop_check.py`): Caution for mostly negative reviews (an
  average under 3 from at least 5), two or more independent reports of
  orders not arriving, refunds not paid or fake goods, or an official
  warning; Checked for an average of 4 or more from at least 20 reviews, or
  a long-established retailer with no pattern of complaints; New for
  everything else.
- **The file is never part of the code.** It is research about named
  businesses, so it is loaded on the page (choose the file, or paste it) and
  kept in the database (`ShopCheck`), matched to a shop by its slug, else
  its website. Only plain web addresses are kept as links, and loading sets
  no label.
- **Confirming.** Each shop with a finding waiting is a card, the Cautions
  first: what was found, with its links to open and read, then the label,
  the reason in words a shopper could read and the link to its public
  reviews, all his to change. Confirm saves them on the shop
  (`Retailer.trust`, `trust_note`, `trust_on`, `reviews_url`). A shop can be
  switched off in the same tap. Those proposed New can be confirmed
  together, as the site shows nothing for them. A Checked and a Caution are
  each read and confirmed by itself (Checked could be confirmed together
  until 21 Dec 2026, though the site says its reviews were read).
- **What a label must rest on** (the Geek Native brief, 21 Dec 2026). The
  figures are constants in `catalogue/shop_check.py` and `/for-shops/`
  prints them, so what is published is what is used. A Caution cannot be
  saved without a factual reason and a link a shopper can check (or an
  approved, sourced fact), nor with a word that is a conclusion about the
  business ("scam", "fake"): say what was reported. Every label given,
  changed, confirmed again or taken off is in the shop's history
  (`ShopNote`, Shop check label set). Whether a shop pays plays no part.
- **Labels to look at again** head the page: any the rules no longer
  support (from the last finding's average, count and `newest_review`, or a
  missing reason or link), any not looked at for six months, and every one
  given before labels were recorded one by one. Each says why. It stays on
  the site as it is until you confirm it again, change it or take it off.
- **Looked up again.** A shop loaded again takes the newer finding. When
  that proposes a different label from the one he gave, the shop goes back
  to the top of those waiting, saying what he chose and when, so a second
  look is never hidden behind his first answer. His label stays until he
  changes it, such a shop is never confirmed together with others, and a
  proposal he has already read and chosen against is not raised again
  (`ShopCheck.answered`).
- **Check shops not checked yet** (`catalogue/shop_lookup.py`; the owner,
  4 Dec 2026: "a button that says check shops that haven't been checked
  yet, and then it can go onto each of those shops and check if it can find
  the Trustpilot review or not. And if it can, then I'll manually accept or
  not"). The button under Not looked up yet puts every shop that is switched
  on, with no label and no finding, in line (`ShopLookup`). The background
  reader then opens each shop's own home page, in the thread that checks
  shops to add (`worker.check_shops`, up to 30 a turn, 15 seconds a shop),
  and looks for a link to its Trustpilot page (`REVIEW_LINK`: a review or
  "review us" link, in a widget, a footer or the page's data).
  - **Only the shop's own website is read**, after its robots.txt allows
    it, and only to addresses on the public internet. A shop that asks
    readers like ours to stay out, or turns the reader away, is listed under
    Could not be read and nothing is worked round. A shop switched off is
    never read: it may be off because it asked not to be. Trustpilot is
    never read by a program, so no score is fetched and nothing knows the
    page exists, only that the shop links to it.
  - **A link found** becomes the shop's finding, proposed New, with the
    link to open: it joins Waiting for you, where he reads the page and
    accepts it with his own label, or not. A link for another address (a
    supplier's badge) is kept too and said to be someone else's. A finding
    or label the shop already has is never written over.
  - **No link** is listed with a link to where the shop's Trustpilot page
    would be, for him to open himself, and a fold to label the shop there.
    Such a shop is read again only with Check these again.
  - The page asks and never reads: it shows how many shops are in line and
    does not reload itself, so a reason being typed is never lost.
  - The button sits at the top, under the counts, and the Not looked up yet
    list comes before Confirmed (the owner, 4 Dec 2026: "I can't see the
    button", with 143 confirmed shops above it).
  Tests are `catalogue/tests_shop_lookup.py` and `LookButtonTests` in
  `web/tests_shop_check.py`.
- **On the site** (the owner, 27 Nov 2026: "build it").
  `web/includes/shop_trust.html` shows a confirmed label beside the shop's
  price on a product page, and under Buy now when it is the cheapest,
  through the trust line the eBay seller already uses: "Shop checked", or
  "Caution" with his reason, then a Reviews link where he gave one
  (`rel="nofollow noopener noreferrer"`, never a counted or sponsored
  link). A shop with no label, or one not yet checked, shows nothing. No
  colour: green and red are for prices. A review site's own scores are
  never shown. One line under the price list says what the labels mean and
  links to the new Shop labels section of the Terms, which also tells a
  shop how to ask for another look. The wording is in the registry
  (`product.shop.*`, `terms.shops.*`).
- **Never put forward.** A product whose cheapest price is at a shop marked
  Caution is still listed and compared, with the label beside the price,
  but is never a deal: `offers.Summary.held_back` (so `is_deal`, the home
  rails, featured deals and Best prices), `offers.biggest_savings` and
  `pricing.price_drops` (the Deals page, the feeds, Discord),
  `catalogue/picks.py` (Picked for you), the Black Friday pages and the
  shop sales on them, and Story deals. Lists built in the database use
  `offers.without_caution_lead`, which costs one small query when no shop
  is marked Caution. Rip is told the label as a warning sign or a trust
  sign for the offer (`web/askrip.py`).

**Product page: the picture, ways around and the promise** (the owner, 27
Nov 2026: "the layout on a product is crazy the image doesnt need to be
this big", "some navi buttons to move around the page ... another one down
and another back up again", and "we should have the ripraptor promise
easily available to read").

- **The desktop layout** follows the proportions of a marketplace product
  page (the owner, 27 Nov 2026, with an eBay page beside ours: "still looks
  unbalnced ... it is all in far better proprotion"). The picture takes the
  larger share of the golden split. The name and the price box are a narrow
  rail, so the price and the buttons read at a comfortable width on any
  screen. Since 9 December 2026 the picture's well spans the name and the
  price box and ends level with the price box (the owner, with a red line
  under a picture that ended above it): it is never smaller than the square
  that fits the first screen (`--product-media-desk`), and where the rail is
  shorter than that the price box stretches down to it instead. Ask Rip's
  conversation is the last part of the head, outside the price box: under
  the price box on a phone, and on a desktop in a row of its own under the
  picture, so the well never grows with it. The chase cards sit in the
  picture's top right corner (placed in the head's grid). With Ask Rip's side
  column open, the rail does not repeat the questions that column already
  gives.
- **Jump chips** (`web/includes/page_jumps.html`): a row of the shared chips
  under the price box, again under the price list and at the foot of the
  page: Prices, Price history, Details, Our promise, More like this, and Top
  on the rows below the price box. Plain links to the parts' headings, so
  they work without script; `product.js` scrolls there smoothly and moves
  focus. A part the page does not have gets no chip.
- **The RipRaptor promise** (`web/includes/promise.html`,
  `views.promise_points`): four short points, each something the site does
  (delivery in every price, the Price check, the shop labels, the eBay
  seller minimums), on the how it works page (`/about/#promise`, linked from
  every footer) and on product pages. The wording is in the registry
  (`about.promise.*`); change a point only if the site still does it.

**How it works pictures** (the owner, 27 Nov 2026: "Can we update the how
it works page to use these graphics"). The marketing team's drawings:
seven pictures on `/about/` (`web/static/about/hiw-*.svg`, placed by
`views.FIGURES`, drawn by `web/includes/explain_figure.html`) and an icon
in a soft orange circle beside every point of the promise and Why RipRaptor
(`web/includes/icons/why/`, chosen by `views.PROMISE_ICONS` and
`WHY_ICONS`; on product pages too, where the promise is). The page's words
are unchanged. Each picture's alt text is in the registry
(`about.figure.<key>.alt`); the icons are hidden from screen readers, as
the heading beside each says what it is. The pictures hold no prices,
shops or shop counts, so nothing in them goes out of date, except the
prices picture, which draws 72 hours: it shows only while
`RIPRAPTOR_STALE_AFTER_HOURS` is 72. On a wide screen the list with
pictures stays one column, so each picture shows at its own size. To
change a picture, replace its SVG with a new drawing at the same size;
the drawings carry their own font, so a hand edit to their words would not
match.

**Discount codes** (Admin, a shop's page, Discount code: `discount_code`,
`discount_terms`, `discount_ends`; `Retailer.discount`): a code a shop gives
for RipRaptor shoppers is shown beside its prices in the price list, in the
price box when it leads and on the watchlist, with a
Copy button where the browser can copy. It disappears after its last day.
The prices compared stay without it, since the shop decides who it applies
to (a first order only, say); the Terms say so, and Ask Rip is told the
code with its terms. A code in `setup_shops.DISCOUNTS` is set on a shop
with no code, terms or last day; one changed in Admin stays. To stop
showing a code, set its last day to yesterday rather than emptying it: an
emptied code from the list comes back at the next update. The owner,
11 Nov 2026, adding Topaz Cards (Squarespace, read as a Website shop, £3.99
one fee per order) with RIPRAPTOR5, 5% off a first order: "include
compatability for discount codes".

## Server health

**Server health** (Admin home, under Shops; `web/server_health.py`,
`/admin/server/`) shows how busy the server's processors are, which program
is using them (the website, the background reader, the scheduled jobs, the
web server, everything else), memory, disk, the load, what the background
reader is doing about them, and the last 24 hours as three charts side by
side: the processors (with the hold figure as a dashed line and the times
new jobs were held shaded), how long the website took to make a page, and
how many requests a minute went to shops. Each hour is in a table and the
lot in a log to copy. The owner, 25 Nov 2026: "the server is running at 99%
cpu how do we ensure that we monitor this from the ripraptor admin"; 26 Nov
2026: "historical CPU usage, scraping activity and website response times".

The background reader takes the samples, once a minute
(`catalogue/server_health.py`, the `ServerSample` table, kept 7 days). It
reads Linux's own files (`/proc/stat`, each process's `/proc/<pid>/stat`,
`/proc/meminfo`, `/proc/loadavg`), so nothing is installed. Each sample also
holds whether new jobs were held, how many jobs ran, the requests to shops
in the minute and the website's pages from the minute before. A sample that
fails never stops the reader. With no sample for 5 minutes the page says
the reader is not running.

- **Busy**: the processors at 90% or more in every sample for 15 minutes.
  The owner gets the push and email every crawl warning uses (at most once a
  day), and Admin home says so under Needs you until it calms down.
- **Website speed** (`catalogue/response_times.py`,
  `web.middleware.ResponseTimeMiddleware`): each website process times every
  page it makes (Admin, static files and pictures left out), adds them up a
  minute at a time in its own memory and, when the minute is over, appends
  one line to `response-times.log` in `RIPRAPTOR_CACHE_DIR`. No page waits on
  the database for it. The reader collects the lines each minute. The time is
  the website's own work on a page; time spent waiting for a free website
  process is not in it.
- The reader runs with `CPUWeight=20` as well as `Nice=10`
  (`deploy/ripraptor-worker.service`): when both want the processors, the
  website gets about five times the reader's share.
- **The reader's ceiling**: `CPUQuota=50%` in the same file. The reader can
  never use more than half of one processor (a quarter of a server with
  two), free or not. Reading shops is mostly waiting for them to answer, so
  it reads as many; its heavy work between reads takes a little longer.
  `RIPRAPTOR_WORKER_CPU_PERCENT` in `.env` (a whole number, 10 to 400,
  percent of one processor) sets another figure at the next update.
- **What the reader's share went on**: the reader counts its own processor
  time by kind of work (reading shops, stock checks and other short jobs,
  building the page lists, planning, upkeep; `Worker.spent` in
  `catalogue/worker.py`) and each sample keeps the minute's figures
  (`ServerSample.reader_work`). The page shows the last 15 minutes in
  seconds a minute; a minute of one processor is 60.
- **Who asked the website**: every page, picture and data call the website
  answers is counted by who asked for it, by the name the request gives
  (Google, Bing, OpenAI, Anthropic, Meta, Amazon, ByteDance and other named
  crawlers, other bots and scripts, or a browser), and by what kind of page
  it was (product pages, game and set pages, the same with filters, the
  pages' own data calls, shop links, share pictures, the rest), with the
  time each took (`catalogue/response_times.py`, kept in
  `ServerSample.requests`). The page shows the last 15 minutes and the
  last 24 hours, each with requests a minute and its share of the
  website's time, and so does the log to copy. The owner, 2 Dec 2026, of
  two requests a second all day while Who is online showed three people at
  most: "There's never that many people including bots I don't think".
  Who is online leaves out anything calling itself a bot, so it could not
  say. A person's browser and a script passing as one give the same name.
  Under those two it gives **who asked for what** (each caller with each
  kind of page, "OpenAI: Share pictures", the 15 that took the most of the
  website's time) and **what Everything else was**, by the shape of its
  address ("/products/<slug>/post/", "/search/", "No such address"). The
  shape is the pattern the site's own list of addresses matched, never the
  address a caller wrote, so the names stay as few as the site's kinds of
  address (`response_times.shape_of`, the "by" and "other" counts). The
  owner, 5 Dec 2026, of a morning at 90% when the log said OpenAI's crawler
  asked the most and share pictures cost the most, but not that the one
  was fetching the other, nor what 113 requests a minute of Everything
  else were; told the log lacked both: "Why don't you add it then". Both
  start with the reader's first sample after the update; older samples are
  left out of them.
- **The hourly tidy**: `tidy_all` counts the processor time of each of its
  steps and keeps the last run's figures in the cache; the page lists them,
  heaviest first, with how long the run took and how long shop reads waited for it.
  Only its middle part holds them (`tidy_all --part products`), every three hours.
- **The log** gives each ten minutes' share of the processors by program
  (reader, website, scheduled jobs) after its other figures, so a busy
  spell can be put down to one of them after the fact.

### Why the processors were busy (28 Nov 2026)

The owner, with a second processor added: "here we are cpu sitting at 99
percent again". His log showed the reader using 26% of both processors in
a quiet quarter of an hour (half of one processor), and peaks of 97 to 99%
in the first ten to twenty minutes of every hour, when `tidy_all` runs.
Measured on a full-size copy (6,000 products, 139 shops, 60,000 listings):

- over four fifths of the reader's processor time was building the page
  lists, not reading shops: it built every list after every job and every
  30 seconds between, 17 builds in 5 minutes. Now a list that background
  work changed is built again once it is two minutes old (ten from 1 Dec
  2026; below, Shared cache), and the reader holds even that back while
  the processors are busy;
- two thirds of the hourly tidy was reading every listing whole and judging
  it against its product afresh, for an answer that could not differ. Now
  a listing found fine is judged again only when what it was judged on
  changes (`tidy_listings.Judged`: its address, title or barcode, its
  product's name, game, language or barcode, or the rules in the code, so
  the first tidy after an update still judges them all);
- scheduled jobs ran at the website's own priority. Now each starts 10
  lower (`RIPRAPTOR_NICE=10` at the top of the crontab, read by
  `manage.py`), so a visitor's page is served first.

On that copy the same five minutes of reading (19 jobs against 18) took 22
seconds of processor time in place of 77, and the hourly tidy 10 in place
of 27. The reader's ceiling (above) holds whatever else changes.

### Why scheduled jobs took half the processors (16 Dec 2026)

The owner's log: scheduled jobs at 47% of both processors from 05:13 to
05:28 and at peaks every hour, the reader at its ceiling and holding new
jobs, the home page 7.3 seconds a visit. "Name scheduled job ... profile it
... cap CPU ... scheduled work is starving reader."

Measured on a copy of half the catalogue (8,900 products, 56,000 listings,
2,400 sets), the hourly tidy took 204 seconds under the profiler and 132 of
them were its last step, building the page lists. Inside that, one list:
**the sets coming soon**. It was a single query that asked eleven questions
of every set, and the database answered each by reading every listing: 54
seconds for the whole site, 44 for Pokémon alone, and it ran once for the
site and once for each of 14 games at every build. The cost grows with sets
times listings, so the live catalogue pays about four times that.

Everything that builds the page lists ran it: the hourly tidy (5 past), the
five-minute `warm_pages --due` (killed by its four-minute limit part way and
started again five minutes later, for as long as the reader was holding
back), and the reader itself, inside its ceiling, in place of reading
shops. Once a list's copy was 20 minutes old a visitor built it in their
own request, which is the slow home page.

- **The query** (`web.views.coming_soon_rows`) is now four plain queries
  whose work does not grow with sets times listings, and each game's list
  is that game's rows of the whole list, at no query. On the copy: 56.6
  seconds to 0.14, with the same rows, order and figures (checked row for
  row against the old query). A full build of every page list went from
  about two minutes to 5 seconds, and the hourly tidy to 35 seconds.
- **Server health names the job.** Each sample keeps every scheduled job's
  own share beside the programs' (`server_health.job_for`, `JOB_PREFIX`:
  `job:tidy_all` in `ServerSample.programs`). The page lists them under
  What is using the processors, the log says "scheduled jobs by command",
  and each ten-minute line of the log ends with the job that used most. A
  job that starts and ends inside a minute is not seen.
- **A ceiling for the scheduled jobs.** They run under cron, so the update
  sets `CPUQuota=60%` and `CPUWeight=20` on cron's service
  (`deploy/install.sh`, `systemctl set-property cron.service`): together
  they never use more than 60% of one processor, under a third of a server
  with two, and the website is served first. `RIPRAPTOR_JOBS_CPU_PERCENT`
  in `.env` (a whole number, 10 to 400) sets another figure at the next
  update. With the reader's 50%, the website always has at least 90% of one
  processor to itself.
- **The timetable** was already spread: no two hourly jobs start in the
  same minute, and the peaks were one job, the tidy at 5 past, not several
  at once. It is left as it is.

**The Drops page** had the same fault in a smaller way: whether a shop
takes pre-orders for a set was asked of each set inside the sets' query,
and answered by reading every pre-order listing each time. 3.7 seconds a
visit on the owner's server, 40 on the copy. It is asked once, on its own
(`drops.preorder_sets`): 0.04 seconds, the same sets.

**Saving what the laptop read** was slow for the same reason, not in
itself. The owner's reader page that morning: 146 laptop reads waiting, one
save at "6 minutes of its usual 10". A save asks no shop anything; it is
processor work, and the reader's whole allowance (half of one processor)
was going on the page lists. Timed on the copy with a stand-in shop of
4,000 products, 400 of them ours, served from memory: 7 seconds the first
time and 2.7 seconds every time after. Nothing in the save needed changing.

## Crawler settings

**Crawler settings** (Admin home, under Shops;
`catalogue.admin.CrawlerSettingsAdmin`, the `CrawlerSettings` row) holds the
owner's controls for the background reader. The reader reads them again
every 15 seconds, so a change works without a restart or a code change. The
owner, 26 Nov 2026: the server ran at about 90% while the shops were read
and 38% with reading paused, and "website responsiveness must take priority
over background scraping activity".

**One figure to set: the target** (the owner, 15 Dec 2026: "simplify the
configuration so that it is the best it can be. With the aim of having all
shops read no longer than 3 hours and the website still being usable"). The
page leads with **Read every shop at least every**, the target; everything
else is fine tuning, folded away under four headings. **Use the recommended
settings**, beside the title, sets the reader's figures in one tap
(`CrawlerSettings.RECOMMENDED`, `recommended_view`): target and quiet shops
180 minutes, 5 jobs at once, one shop at a time above 60% of memory, 1
second between jobs, new jobs held at 85% and started again under 70% over
60 seconds, running jobs slowed 2 seconds at 90%. The bots' shares and card
prices are not the reader's and stay as set. The panel at the top says
whether the settings are as recommended and names each one that is not. The
target also decides the lights on Crawl health (below).

| Setting | Default | What it does |
| --- | --- | --- |
| Most jobs at once | 1 | Shop reads, stock checks, pre-order looks, the stockist finder and release scans running together. One is kept for stock checks, so 5 is four shops read at once, the most (`worker.MAX_READS`). eBay and Amazon read in a lane of their own, on top. Never more than the reader's threads (`RIPRAPTOR_WORKER_THREADS`, 6). |
| One shop at a time above (% of the reader's memory) | 60 | While the reader uses more than this share of its memory (MemoryMax), it reads or saves one shop at a time. 30 to 70; at 75% it restarts itself. The owner, 15 Dec 2026: it idled at about 55%, so the old fixed 50% held it to one shop at a time whatever Most jobs at once said. |
| Wait between jobs | 5 s | After a job starts, the next waits this long, so the slots fill one at a time. A job ending does not start the wait again (the owner, 14 Dec 2026: with it, quick checks ending kept free slots empty). |
| Read card prices every morning | on | Cardmarket's prices and the chase cards with their pictures, from 6:44, and missing pictures each hour. Read card prices now and Stop are beside it. Read by cron, not the reader (see Card prices: Crawler settings). |
| Hold new jobs at | 75% | At this average or over, no new job starts and nothing is planned. Jobs already running finish as usual. |
| Start again under | 55% | Held jobs start again below this. Must be lower than the hold figure. |
| Measured over | 60 s | The window the processors are averaged over. They are looked at every 5 seconds (`server_health.CpuMeter`, one small read of `/proc/stat`), from a thread of their own so a busy database never stops it. A page shows a reading under a minute old or takes one as it opens, with its time; jobs are never held on one over 2 minutes old. |
| Slow running jobs at | 90% | At this or over, every request a running job makes waits the next setting longer. |
| Slow down by | 2 s | 0 never slows them. |
| Read every shop at least every | 60 min | The target: no shop should go unread for longer. A shop set to be read less often is read this often anyway, unless it is quiet (next row). 0 lets each shop's own Read every decide, and Crawl health's lights then go by an hour. |
| Read quiet shops every | 180 min | A quiet shop is read this often instead (see Quiet shops below). 0: no shop is quiet. Never makes a shop read more often than its own setting. |
| Search engines' share | 25% | Bots on the website (below): Google, Bing, Yandex, DuckDuckGo and Apple together use at most this much of the processors' time over a minute. |
| Search engines wait at | 85% | While the processors are this busy or more over the last 30 seconds, search engines are asked to come back later. |
| Other bots' share | 10% | Meta, OpenAI, Amazon, the SEO tools and every other bot or script, together. |
| Other bots wait at | 70% | As above, for every other bot. |

Each setting's help ends with the range it accepts ("Allowed: 1 to 8."),
taken from the field's own validators.

### The reader now

The owner, 14 Dec 2026, wanted to see the slots "and who is being read" under
the settings, with a reason when nothing more is reading. **The reader now**
sits below the settings form (`catalogue/reader_panel.py`,
`admin/reader_panel.html`) and refreshes itself every 10 seconds
(`web/static/js/reader-panel.js`, from
`admin:catalogue_crawlersettings_panel`, no-store); with JavaScript off it
is as of the page load.

- **Slots**: one box per job the reader may run (Most jobs at once, capped by
  the threads), each free or holding a shop read or another job, from the
  reader's heartbeat (`WorkerState.running` and `in_flight`).
- **Progress** of a shop read is an estimate: the time it has run against how
  long its last good read took (`Retailer.last_read_seconds`), kept between 1%
  and 99%. A read past its usual time turns orange and says so. The reader
  cannot know a shop's pages until it has read them.
- **Why it is not reading more**: the reader not running, Pause all, held for
  busy processors, slowed, every slot in use or shop reads at their most at
  once (3; the rest are kept for stock checks), the import lock, then what is
  due and when the next shop is.
- **Processors**: a bar with the start, keep-going and hold bands from the
  settings, the slow mark and where the processors are now, the last minute's
  sample by program, memory, and requests to shops in the last hour.
- **Next in line** (the owner, 14 Dec 2026: "show a list of sites that are in
  the queue"): the first 12 shop reads and checks of the reader's own queue at
  its last plan (`Worker.note_plan`, `next_reads` and `next_checks`), each read
  with how long it has been due, and how many more wait.
- **When each shop was last read** ("a visual ... where I can see easily the
  last time a shop was updated"): a bar for every shop of the time since its
  last good read, full at 6 hours, coloured by its Crawl health light, the
  longest since first. It can be folded away and stays folded as the panel
  refreshes.

The reader writes its jobs whenever one starts or ends (`Worker.note_jobs`,
checked each turn, written only on a change), not only at its 30-second
heartbeat, and a new reader clears the last one's jobs, processors and hold as
it starts (`Worker.begin`): just after an update the slots showed the old
process's one job while the new one had three reads going. The reasons also
say when the reader has just started, when memory has it reading one shop at a
time or about to restart, when a command reading shops outside it takes a
slot, and when free slots are waiting on the Wait between jobs.

### Quiet shops

The owner, 11 Dec 2026, with shops four hours behind: one round of every shop
needed about 370 minutes of reading and the reader had 180 an hour, so the busy
shops waited behind the quiet ones. Since then a shop is **quiet**
(`Retailer.is_quiet`) when none of its listings' prices or stock changed in the
last 6 hours (`Listing.changed_at`, `Retailer.QUIET_AFTER`), nobody went to it
from RipRaptor in the last 2 days (`OutboundClick.people()`,
`Retailer.LOOKED_AT_WITHIN`) and no product page anyone opened in that time led
with its price (`DailyPageView` kind `lead`). A quiet shop is read every
**Read quiet shops every** minutes (180) instead of hourly; the first read that
finds a change makes it busy again. High priority shops, eBay, Amazon and a
shop with no listings yet are never quiet, a drop day (faster reads) reads
every shop faster, quiet or not, and a slow shop still waits three times its
read. Each read that works works it out again (`Retailer.read_minutes`, at most
six small queries) and keeps the answer (`Retailer.read_quiet`).

Crawl health judges each shop against its own timetable: a quiet shop is Up to
date until its 180 minutes and a quarter of an hour have passed, Late until
twice that, and its row says "a quiet shop". The log to copy marks it
"(quiet)" in the every column and says how many minutes of reading an hour the
timetable needs. The shop report on Insights says "Quiet: ...".

The hourly duplicate checks (`checks.duplicates`, the quality report and the
merge) read each set's other set names once a walk
(`merge_duplicates.sets_remembered`), where they read them once for every pair
of boxes compared.

### Server alerts

**Server alerts** (Admin home, Server; `/admin/alerts/`, `web/server_alerts.py`,
`catalogue/server_alerts.py`, a `ServerAlert` row each) puts every alert about
the server, the website and the shop reading on one page. The owner, 7 Dec
2026: "I want all stuff about the functionality and the online, and the
functionality and statuses of the server in one manageable area, and whether or
not it needs to send ... an email if these things go wrong. And maybe we need
to include like a threshold". Each alert shows what the last check found, its
threshold, how long it waits ("For at least", where it has one) and an Email me
switch, all saved with one button. **Check now** looks again without emailing;
**Send a test email** shows the alerts reach you. Admin home's Needs you lists
any alert that is wrong.

`check_alerts` runs from cron every five minutes from 4 past, on its own lock,
apart from the website and the reader so it still runs when either stops. When
an alert is wrong for as long as it waits, you get an email (and a push, when
ntfy is set; the push is only a title and a link), a reminder every 24 hours
while it lasts, and a "back to normal" email when it clears.
`RIPRAPTOR_CRAWL_PUSHES=0` stops every alert email.

| Alert | Default | What it checks |
| --- | --- | --- |
| Website not answering | 10 s, 5 min | `robots.txt` through the site's own address, from the server. Not on a development copy or in tests. |
| Website slow | 1000 ms, 15 min | The average page time from the server samples (needs 20 pages). |
| Search engines turned away | 25%, 60 min | The share of Google's and Bing's requests asked to come back later (Bots on the website). |
| Security certificate ending | 14 days | Days left on the site's certificate. Caddy renews from 30 days before. |
| Server busy | 80%, 15 min | Every processor sample in the time at or over the figure, with what is using them. |
| Memory nearly full | 90%, 10 min | Every memory sample in the time at or over the figure. |
| Disk nearly full | 85% | The disk the database is on. |
| Nightly backup missing | 36 hours | The newest copy in `backups/` beside the database. |
| Security updates waiting | 3 days | Ubuntu's own list (`/var/lib/update-notifier/updates-available`) and a restart waiting (`/var/run/reboot-required`). |
| Background reader stopped | 10 min | No heartbeat. The email carries the last 30 lines of the reader's own log (`reader.log`, secrets and addresses taken out) and what it last planned. |
| No prices read | 90 min | No shop read has worked. Never while Pause all is on. |
| Shops failing | 24 hours | Shops failing every read; the email names them with their last errors. |
| Prices to check | 10 | More doubtful prices than this on Things to check. |

A server that is switched off or unreachable cannot email anyone, so the page
says that needs an outside uptime check, set up in that service. Other emails
(messages, shops asking to be listed, Claude's checks, Amazon, possible pricing
mistakes) are set where they live.

### Bots on the website

The owner, 7 Dec 2026, with Google reading product pages at 73 a minute (its
daily average was 11) and the processors at 86%: "Can we not allocate a
maximum amount of resource for crawlers etc. Google is important as we need
our new urls to be read but we can't break the server". `web/bot_limit.py`
(`BotLimitMiddleware`, right after the page timer) holds any request whose
User-Agent names a bot (`response_times.caller_of`: anything but a browser's
name, a request with no name included) to two rules from the settings above:

- **Its share.** The processor time each bot request took in the website
  (`time.process_time`) is added up by group in `bot-time.json` in the cache
  folder, in 5-second slots over the last minute; both website processes
  write it under a lock. A group past its share of all the processors is
  asked to come back.
- **The server's load.** Each website process reads `/proc/stat` at most
  every 2 seconds while bots ask (`server_health.CpuMeter`), averaged over
  30 seconds. Search engines wait from 85%, other bots from 70%, so people
  and the reader come first.

A search engine asking for a page that is kept ready is given the copy however
busy the server is (`bot_limit.kept_ready`, 23 Dec 2026).
A bot asked to come back gets `503` with `Retry-After: 120` and
`Cache-Control: no-store`, answered before anything is looked up: the answer
Google documents for slowing its crawl. It comes back, and a short spell
does not take pages out of search. `robots.txt`, the verification files, the IndexNow key file,
`/.well-known/`, `/static/` and `/media/` are always answered, as a failing
`robots.txt` stops Google reading the whole site and a failing key file has
Bing refuse the pages sent to it. Server health counts the answers as "Bots
asked to come back later (server busy, or over their share)", by who asked. A
change in Admin works within 15 seconds. `RIPRAPTOR_BOT_LIMIT=0` switches it
off, with the two guards below.

**One address** (the owner, 13 Dec 2026, with Server health showing
"Browsers" reading 225 product pages a minute, the processors full and every
shop read held: "What is killing the processors is it bots?"). A script that
calls itself Chrome has no bot's name, so the rules above never touch it. A
request with a browser's name is counted against its address (the whole of
an IPv4 one, the /64 of an IPv6 one), and an address that opens more than
**Pages a minute from one address** (Crawler settings, 60; 0 for no limit) in
a minute gets the same `503` and is held for two minutes. No person reads
that fast. `/api/` (every page's own script calls it), the admin, the
check's answer and the always-answered files above are not counted. The
address is kept only as a one-way hash in the shared cache, for two minutes
(`bot_limit.over_pages`). Server health counts these answers as "Addresses
over the page limit, asked to come back later". While the site is flooded the
visitor check covers UK visitors too (see Visitor check).

The site's own checks are not bots. The owner, 8 Dec 2026, a day after the
limit went on, of Search visibility saying "18 of 93 checks failed": every
one was "answers 200 (GPTBot, ClaudeBot, PerplexityBot): status 503, 30
bytes", the limit's answer to the page's own reads of the site as each
crawler, and "Key file: not served by the site" was the same answer. No page
was at fault. A read the checks make of the machine's own copy carries a mark
no request from outside can (`response_times.OWN_CHECK`, a WSGI key, where a
header always arrives as `HTTP_...`): the limit lets it through, its time is
nobody's share, and Server health does not count it as the crawler's.
Search visibility has a **Bots on the website** section instead
(`bot_limit.state`, `visibility.turned_away`): what the limit is telling
search engines and other bots this moment and by which figure, and how many
of Google's, Bing's, OpenAI's, Anthropic's and Perplexity's requests were
asked to come back in the last 24 hours.

- **Priorities**: each shop has a Reading priority (High, Normal, Low;
  editable in the Retailers list beside Read every). Due reads go eBay
  first, then Amazon (`worker.READ_FIRST`: each is a few minutes once an
  hour, spending a share of a day's allowance that is lost when its hour
  passes), then High, Normal and Low, the one unread longest first in each
  (`worker.line_key`, see The line under Background reader); a
  shop's checks and pre-order looks are weighted the same way. Each product
  has a Stock check priority (on its page, or the Stock checks actions in
  the Products list): High checks each of its listings every 10 minutes, as
  the most popular products are; Low leaves it to its shops' whole reads.
- **Taking turns**: with one job at a time, a whole-shop read is followed
  by a short job (a check or a pre-order look) when one is waiting, so
  neither kind waits for hours behind the other. With more, three reads at
  most run at once, two of website shops, and one slot is kept for checks.
- **No overlaps**: one job per shop, one reader (`/tmp/ripraptor-worker.lock`),
  and the import lock between the reader's reads and the cron commands, as
  before. A command reading shops outside the reader (the delivery check)
  leaves a note beside the import lock while it runs
  (`catalogue/crawl_gate.py`, `ripraptor-reading.<name>` with its process
  id): the reader counts it as a job, and the command waits while new jobs
  are held and stops at Pause all. Claude's page reads for Things to check
  wait the same way. A note left by a command that died is removed.
- **Pause all and Resume all** are beside the page's title, the same switch
  as on Crawl health; each shop's own Pause and Resume stay on Crawl health.
  The page's Now panel says what the reader is doing from its last heartbeat
  (every 30 seconds): the processors over the window, since when new jobs
  have been held, whether running jobs are slowed and every job running.
  Crawl health and Server health say so too.

With one job at a time the shops may take longer than an hour to go round
on a busy day: Crawl health shows any that are late. Raising Most jobs at
once to 2 reads them sooner and takes more of the processor.

## Shop stock

**Shop stock** (Admin home, See its stock on each Crawl health row, or the
Stock line on a shop's own settings page; `web/shop_stock.py`,
`/admin/shop-stock/`) lists every shop with how many products it lists, has
in stock and has on pre-order, switched-off shops last, with a box to find
one by name or address. Each shop's page (`/admin/shop-stock/<shop>/`) leads
with "N in stock of M listed", then filters for All listed, In stock,
Pre-order, Out of stock, and, when there are any, Sold by draw, Not checked
lately and Hidden. Every row has the product (linked to its page), the
shop's own name for it, its link and the listing's Admin page, its stock,
the delivered price with the item price and delivery under it, when it was
last checked and last changed, and which shop is cheapest for it now ("This
shop", or the price and shop that is). In stock comes first, then
pre-order, out of stock, by draw, and not checked lately; 100 rows a page,
with a box to find a product by our name or the shop's.

Shops say whether a product can be bought, not how many they hold, so stock
is a state, not a number. A listing not checked within its window
(`RIPRAPTOR_STALE_AFTER_HOURS`, `RIPRAPTOR_EBAY_STALE_AFTER_HOURS` for eBay)
shows the stock it was last read with under Not checked lately, and is not
counted as in stock; a listing switched off, or whose product is hidden or
merged away, shows only under Hidden. A price kept out of the comparison or
doubted says so. The queries are fixed whatever the shop's size: the counts,
the page and the cheapest shops of its rows (`shop_report.lead_rows`). Staff
only, never for Guide editors. The owner, 25 Nov 2026: "Is there a place in
admin to view a shops inventory and current stock levels? If not can you
create it?".

## Delivery charges

**Shop delivery** (Admin home, or Set their delivery on the dashboard's Shops
health card; `web/delivery.py`, `/admin/shop-delivery/`) lists every shop
whose prices lack a delivery charge, most prices first, with two boxes each:
the standard UK charge for one item (0 or "free" for free delivery) and the
order value it goes free from. One Save sets every shop typed in and applies
the charges to their prices at once (`pricing.apply_delivery_rules`, as a
save on the shop's own page does); a box left empty changes nothing, and a
typing slip ("3.9.9", or a charge over £50) is named and saves nothing for
that shop. eBay and Amazon are left out: their delivery comes with each
listing. The dashboard's Shops health card says how many shops and prices
lack a charge (one query), in red, with the link. The owner, 9 Nov 2026: "I
need an easy way on dashboard to see how many shops don't have delivery and
an easy way to update them at once". The daily check below fills in what it
can read first; the page holds what it could not.

```sh
python manage.py check_delivery            # report what each shop says
python manage.py check_delivery --apply    # and save it
python manage.py check_delivery --apply --unknown   # only shops whose standard charge is not known
```

reads each shop's UK delivery charges from the shop itself, two ways. Its
delivery page (found through the "Delivery" or "Shipping" link on the home
page, or the usual addresses) gives the free-delivery threshold and, when
written out, the standard charge. A page with one threshold for single
cards and another for sealed products gives the sealed one ("FREE Royal
Mail 48h Tracked delivery on single card orders over £20 and on sealed
product orders over £30": £30, Unicorn Cards); one only for single cards
never counts. For a Shopify shop the command also puts one cheap product
in a basket, priced in pounds for the UK (a shop that sells abroad
otherwise prices it in the server's currency), asks for its UK delivery
options, takes the cheapest posted one and empties the basket. The basket
stays under the page's threshold; one that comes back free is tried again
with a cheaper product, since it may be over a threshold no page gave, and
a product the basket refuses gives way to the next (up to five). A boxed
sealed product is priced before a booster pack: a lone pack often goes as
a letter (Hammerhead TCG, 24 Oct 2026: £2.00 for a pack, £3.75 for a
booster box), and the comparison is mostly of boxes. Nothing but sealed
products is tried, since a single card or an accessory goes cheaper still,
so a shop with no sealed product in stock keeps its charge unknown (Tier
Zero Games, 25 Oct 2026: £2.50 for a single card). A basket that comes
back free under the threshold the shop's own page gives is not believed
either: an option such as collection has slipped through (Pixel and Block,
free over £200, answered £0.00 for a £57.50 box). When the
page gave a threshold, a basket just over it is priced too, to confirm it
is free. Every figure saved carries its source and the date in the
retailer's delivery note, so it can be checked. A shop that gives nothing
readable is listed with its address for checking by hand. The server
checks every shop on Sundays at 3:30 and, at 4:30 every day, the shops
whose standard charge is still unknown. (For a few hours on 24 Oct 2026
every run would have stopped before it began: a method of the command
named `check` replaced Django's system checks, which the tests skip.
`tests_ops` now fails on any command method named like one of Django's.) Shops with an unknown charge go
first, one shop's fault is reported and never stops the rest, and no shop
is started after 40 minutes, so the cron's limit never cuts a run short.

Not every shop can be read this way. Magic Madhouse (BigCommerce) shows
its charge only at its own checkout, whose delivery options refuse
anything but its own pages, and Card Empire's basket refuses every
product; Monarch Cards (Wix) and Shiny Vault publish no charge. Apla
Cards (Wix) publishes only its free thresholds (free over £49), so its
smaller orders show "+ delivery". For those,
type the charge from the shop's checkout into the retailer's "standard
delivery" in admin: a charge you set is kept, and the daily check skips it.

A charge nobody has confirmed is unknown, never free. Leave "standard
delivery" empty in admin when you do not know it (and set "standard charge
only up to" when a shop publishes its charge only for small orders). Those
prices show as "£21.50 + delivery" with "Delivery charge not confirmed",
are listed after confirmed delivered prices, never count as the cheapest,
never make a saving, a badge, a featured deal or a price drop, and stay out
of the price history. Changing a shop's delivery in admin re-prices its
listings at once. `setup_shops` turns a £0 charge the shop list marks as
unknown into an empty one; a charge you set yourself is kept.

Everywhere a price is shown, the big number is the delivered total when
delivery is known ("£24.44 delivered", then "£21.50 plus £2.94 delivery
at eBay"), and the item price with "+ delivery" when it is not. Lists sort
on the number they show.

## Checking a shop before adding it

```sh
python manage.py check_shop https://www.example-cards.co.uk/
```

reports whether the shop publishes Shopify product data, how many products
carry barcodes, and how many look like sealed TCG. If it is not Shopify, ask
the retailer or your affiliate network for a CSV feed instead.

**robots.txt, obeyed on every read** (`catalogue/robots.py`; the owner, 21 Dec 2026: "How does the ripraptor
crawler respect robots.txt", then "Check every read"). Until then a shop's robots.txt was looked at when it was added,
before Claude opened a page and before a Trustpilot link was looked for, and never again.

- Every request to a shop asks it first (`importers.open_with_retries`): whole reads, single stock checks, pre-order
  looks, the stockist finder, barcodes, delivery pages and picture checks. A closed page is never sent for.
- The file is read once a day for each address and kept in the shared cache. The group naming `RipRaptor` is
  followed, else the one for every robot; the longest rule wins, and `*` and `$` in a rule are understood. No file
  (404) allows everything. A 401 or 403 is the shop turning us away. A file that cannot be read is tried again after
  15 minutes, with the last rules (up to a week old) used meanwhile; with none, the shop is not read.
- A `Crawl-delay` is waited between requests, up to 30 seconds, when it is longer than the shop's own wait. A website
  shop that asks for one has fewer pages read at a time.
- A shop that closes its product list is not read. Its stock is left as it was and its prices leave the site when they
  reach the usual age limit. Crawl health files it under **Its robots.txt says no**, and it is looked at again once a
  day. It is not counted as failing. Read now looks at the file afresh.
- To read such a shop, ask it for a product feed (Approved product feed), or for its permission: write who gave it and
  when in **permission to read it, given by** on the shop in Retailers, then tap Read now. A shop can also add
  `User-agent: RipRaptor` and `Allow: /` to its robots.txt.
- A laptop helper is given a shop only once the server has looked at its robots.txt that day, and only the pages it
  leaves open. The helper's own script is unchanged. An update empties the kept rules, so for a while after one the
  laptop's window may say shops wait for the server to look at their robots.txt first.
- The delivery check's test basket is held to it too (`delivery.CartSession`; the Geek Native brief, 21 Dec 2026).
  Most Shopify shops close `/cart/`, so no basket is made there: `check_delivery` reads the shop's delivery page
  instead. A charge that was read from a basket before stands for 180 days, with the day it was read in its note, then
  the delivery page is all that is used.
- Not asked: a feed a shop approved for us, and a picture someone asks to share.
- What each shop's file said is kept (`RobotsRecord`, Admin > What shops' robots.txt said, read only): open, closed,
  none, refused or unreadable, which of the pages we read it closes, the wait it asks for, when that was first and
  last seen, and how many times it has been looked at. A changed answer is a new line, so the old one stays. The
  closed and refused lines are the shops that need to be asked for permission or a feed.

Checked on 21 Dec 2026 against the 139 Shopify and website shops in `setup_shops`: 129 gave their robots.txt, and none
of those closes its product list or product pages. One closes its collections (its pre-orders are then known only by
their own words) and four their search (the stockist finder uses the last read instead). Eight answered 403 and two did
not answer, from a development machine, which says nothing of what they answer the live server. Not verified: shops
added since on Add shops, which were checked when they were added.

**A shop that asks to be left out stays out** (`catalogue/opt_out.py`, `ShopOptOut`; the Geek Native brief,
21 Dec 2026). Taking a shop off at its own request (Admin > Remove my shop requests, or Admin > Shops that asked to be
left out for one that writes in) records its web address. From then on nothing is sent to that address or any address
under it: the check is in the same place as robots.txt, before any request. Add shops, `discover_shops`, `setup_shops`
and a shop saved by hand in Retailers all refuse it, and `setup_shops` never puts it back. Only a person lifts it, in
Admin, with a reason, and both the opt-out and the lifting are kept in the shop's history (`ShopNote`). An address
many shops share (myshopify.com, eBay, Amazon) is refused as an opt-out: use the shop's own address. An update makes
the opt-outs of removals that were made before this existed.

**Where a shop's reads may go.** Every address a shop gives (its feed, robots.txt and sitemaps, the pages they
list, its redirects, its pictures) is read only over http or https, on ports 80 and 443, from an address on the
public internet: never a file on the server, the server itself or a private network (`importers.web_address`,
`importers.public_opener`). The address is checked as the connection is made, and the connection goes to the
address that was checked; every redirect is held to the same, and no proxy from the environment is used. A
robots.txt or sitemap lists only the shop's own site (its host, with or without www, or one inside the other),
and robots.txt is read up to 512 KB, as search engines read it. One answer is read up to 64 MB
(`importers.MAX_BODY_BYTES`), a List your shop check up to 8 MB and a share picture up to 8 MB. Only an http or
https picture address is ever kept (`importers.web_image`).

## What we do for a shop

```sh
python manage.py shop_report              # one line per shop
python manage.py shop_report jet-cards    # the full picture for one shop
```

prints how many of a shop's products we list, how many are in stock, on
how many it is the cheapest UK shop, which shops it beats, and the clicks we
sent it in the last 30 days. Use the figures when asking a shop to start an
affiliate programme. Shopify shops can turn on Shopify Collabs for free.

## Amazon

Amazon publishes no feed, so prices come from its Creators API (which
replaced the Product Advertising API), granted to Associates accounts with
recent sales. In Associates Central open Tools, Creators API, create an
application and a credential (version 3.2 for the UK), then open Admin,
**Amazon** (`/admin/amazon/`) and type the Credential ID, the Credential
Secret and the tracking tag (`ripraptor-21`). They are saved into a file only
the site can read (`RIPRAPTOR_AMAZON_KEY_FILE`, beside the database), never
typed into a message or the server's settings; the secret is never shown
back, and an empty box keeps the saved one. Each save asks Amazon for a token
and one test search and says whether the keys work (Amazon says access can
take up to 48 hours after a credential is made), and adds Amazon as a shop.
`RIPRAPTOR_AMAZON_CREDENTIAL_ID` and `RIPRAPTOR_AMAZON_CREDENTIAL_SECRET` in
`.env` win over the saved ones; `setup_shops` adds Amazon whenever a
credential and tag are set either way.

How it reads (`catalogue/amazon.py`): a token from
`https://api.amazon.co.uk/auth/o2/token` (client credentials, scope
`creatorsapi::default`, kept for its hour), then `getItems` (ten ASINs a
request) and `searchItems` at `https://creatorsapi.amazon/catalog/v1/`
with `x-marketplace: www.amazon.co.uk`, about one call a second. A 429
waits as Amazon asks, an ended token is renewed once, and Amazon's own
error type and reason are shown in admin. Only items on Amazon's UK store
(an `amazon.co.uk` link and a price in pounds) are kept; an Amazon listing
linking to another store is taken off at the next read and its product
searched again, and the keys' test on the Amazon page says so when Amazon
answers from another store (the owner, 13 Nov 2026: "The compare on amazon
link is taking uses .com instead of co.uk"). Amazon's own offer comes
first, when Amazon itself sells it: the API gives the featured offer and its
seller but no delivery, so Amazon's published rates (the shop's delivery
rules) apply. Where Amazon itself is not selling, another seller's
new-condition offer is kept instead (`amazon.featured_offer`: the one Amazon
features, and only a seller Amazon names), since 7 Dec 2026: see "Other
sellers on Amazon" below. That seller's charge would be a guess, so none is
kept.

**Amazon on the product page is compared like any shop** (the owner, 29 Nov
2026: "treat Amazon like everybody else, except it gets its own button").
Its offer (`views.amazon_offer`: in stock, on pre-order or by invitation,
checked within `RIPRAPTOR_AMAZON_SHOW_HOURS`, 24) is a row of the price list
in price order (`offer_row.html`), and leads the price box when it is the
cheapest a visitor can buy. Its buttons say Buy on Amazon (or Pre-order on
Amazon, Request invite on Amazon), through `/go/`, and Amazon's time and
disclaimer and the Associates statement sit beside its price in the box and
on its row, as Amazon's rules ask. With no current Amazon price, a "Price
not tracked" row links to Amazon instead (`offer_amazon.html`).

Everywhere else but Rip's Picks Amazon's price still never counts (`models.fresh`): not in
lists, cards, the watchlist's plan, the price history, the Price check's
record, deals, alerts or Ask Rip. Amazon's Associates policies allow its
prices in a comparison but forbid price tracking and alerting without its
written agreement, and only the product page and Rip's Picks carry Amazon's notice
with its price (`rips_picks.with_amazon`: the price now, never a 30-day low or a
Good price, which come from our record). Amazon is read every hour since 24 Nov 2026
(`importers.AMAZON_EVERY_HOURS`; every 6 before), each run spending its
hour's share of `RIPRAPTOR_AMAZON_DAILY_LIMIT` calls on a share of the known
products, longest unrefreshed first. Only the products a read asked about
can go out of stock for want of an offer (`amazon_offers(asked=)`,
`apply_offers(covered=)`), so a product left for a later hour keeps what
Amazon last said. To stop showing Amazon prices, untick Active on Amazon's
shop page. RipRaptor still has price tracking and
alerts for the UK shops, so ask Amazon Associates to confirm in writing
that this is allowed (the Amazon page says so too).

**Sold by invitation only.** Amazon sells some products only to those it
invites ("Available by invitation", with a Request invite button). The
reader reads Amazon's own words on each offer's stock (`amazon.invite_only`,
the same invite wording the shops' descriptions are read for, and nothing
else: Amazon's messages about Prime members are no members-only stock).
Such an offer is out of stock, whatever its stock type says, and keeps its
row with Amazon's price: the row says Invite only and its button, and the
price box's Amazon button, say Request invite on Amazon (the owner, 28 Nov
2026: "Can we tell if invitation only"). An offer Amazon sells outright
comes first. Admin, Amazon's log lists the products sold by invitation now.
Rip is still told nothing of Amazon.
**Waiting for Amazon** (the owner, 25 Nov 2026: "Amazon still failing what's going
on?"). Amazon shares its prices through the Creators API only with an Associates
account that has 10 qualified sales in the last 30 days (Amazon's Creators API
error codes page); below that every call is refused with `AssociateNotEligible`,
though the keys work. That answer is a wait, not a failure
(`Retailer.waiting_for_access`, `awaiting_access`): Amazon is asked again every 3
hours (`Retailer.ACCESS_WAIT`; 6 until the owner asked for 3), its failed tries are not counted, so it never
turns red on Crawl health or reaches the owner's phone, and Crawl health shows it
grey under **Waiting**, not counted as behind. The Amazon page says so in plain
words, and **Save and test** with working keys switches Amazon on and starts the
wait. A read that works ends it, and Amazon prices show by themselves; if sales
drop below the bar again, the wait comes back the same way. When a wait ends the
owner is emailed at `RIPRAPTOR_INBOX_NOTIFY_EMAIL` ("Amazon now shares its prices
with RipRaptor", `notify.amazon_open`, at most once a day; the owner, 25 Nov 2026:
"Can I be emailed when the amazon api finally accepts").

**Why is a product not on Amazon?** (the owner, 4 Dec 2026, of a mini tin
Amazon listed "Available by invitation" and RipRaptor showed as "Price not
tracked": "Why isn't the Amazon Creators API showing these products? Even
though they're there."). Three things had to hold for a product to show
Amazon, and each could fail unseen: Amazon's title had to match our name,
Amazon itself had to be selling it, and the product's turn to be searched
had to have come. What changed (`catalogue/amazon.py`):

- **Amazon's titles are read as Amazon writes them.** They list what is
  inside after the name ("... Elite Trainer Box (9 Booster Packs, 1 Full-Art
  Foil Promo Card & Premium Accessories)"), which the name rule read as
  another product (59 of the 100 needed). That bracket is left out of the
  match (`amazon_title`: two parts at least, with a count of packs, cards or
  the like). A bracket that names the product or how many are sold stays:
  "(Riolu & Darumaka)", "(1 of 5 at random)", "(Pack of 2)".
- **A product found is remembered whether or not Amazon sells it now**
  (`Product.amazon_asin`). Before, an item with no offer of Amazon's own (a
  marketplace seller's, or one by invitation with only "See options") was
  dropped before its name was even looked at. Now its Amazon button opens
  the item's own page instead of a search, and its price, or Invite only,
  shows at the first read Amazon gives one. Where two results are the
  product, the one Amazon itself sells is kept.
- **A search's other results count too.** A result that is plainly another
  of our products (`which_product`: "other") is remembered for that
  product, at no extra call, unless it is known on Amazon already.
- **Admin, Amazon, "Why is a product not on Amazon?"**
  (`amazon_admin.why_not`, `amazon.explain`): paste a product page's link
  and the site asks Amazon once, as a read does, then lists each result
  with its title, who sells it at what price, Amazon's stock word and
  message, and what the site made of it: this product by barcode or name,
  another of ours, or the nearest name and its score. A result that is the
  product is linked there and then.

**Other sellers on Amazon, and linking a page by hand** (the owner, 7 Dec
2026, of "Pokémon Collect 151 Chinese Dream Figure Box Vol.2", which
Amazon's sellers list as "Dream Painting 151 Vol.2 Figurine Blind Box": "Why
didn't we get this amazon listing", then "Other sellers too"). Two things
kept it off: the name rule scored Amazon's title 62 of the 100 needed, and
only Amazon's own offers were shown.

- **Another seller's price shows when Amazon itself is not selling.** Its
  listing carries the seller's name (`Listing.seller_name`, the field an
  eBay seller's name is in) and its delivery as not known
  (`Offer.delivery_unknown`, whatever Amazon's own rates say). The row is
  the price list's own: "Sold by ...", the price as "+ delivery", "Not
  confirmed" in the delivery column, Amazon's time and notice, Buy on
  Amazon. It sits after every confirmed delivered price and is never called
  the cheapest; with no shop at all it leads the price box as the lowest
  item price, plus delivery. The line under the Amazon button says "A
  seller on Amazon has this" (`product.amazon.note_seller`). It is in no
  list, record or alert, as no Amazon price is. Once Amazon itself sells
  the item, its own price and delivery rules take over and the seller's
  name goes. A used offer, or a seller Amazon does not name, is never
  shown.
- **Admin, Amazon, "Link a product to its Amazon page"**
  (`amazon_admin.link_by_hand`, `amazon.asin_of`, `amazon.look_at`): paste
  the product page's link and the item's address on Amazon.co.uk, or its
  ASIN. The site asks Amazon about that item once and says what Amazon
  calls it and who sells it; the next hourly read asks for its price by
  that id. Under "Why is a product not on Amazon?", each result the name
  rule refused has **This is the product: link it**, which does the same in
  one tap. Refused: an address that is not an item on Amazon's UK store
  (another store, a short link, a search), an id Amazon does not have, and
  a page another product is linked to (naming it). Linking another page
  than the one before hides the old page's price until a read gives the new
  one's. The name rule itself is unchanged: loosening it would link wrong
  products.

The Amazon page ends with a **Log to copy** (`amazon_admin.log_text`; the owner,
24 Nov 2026: "Need to ensure Amazon health area has a log"): whether the keys are
set (never their values), Amazon's shop row, the prices shown and products found,
the day's calls and a read's share, the last 6 reads with the end of each one's
log, and the background reader's own lines about Amazon.

Clicks on the Amazon buttons are counted on the dashboard under Amazon
Associates, like any shop's (`go_search` saves them against the Amazon
shop). With the tag but no working credential, Amazon is a switched-off
shop, never read, made by `setup_shops` or the first click
(`amazon.ensure_shop`), so the clicks still have a shop to be counted
against; until 13 Nov 2026 there was none and only Analytics counted them
(the owner: "do we record how many amazon button clicks we make on our
dashboard"). Working keys saved on the Amazon page switch it on.

Without a credential, set just the tag: every product page's price list then ends with
an Amazon row, "Amazon · Price not tracked · Check price". A product with no
prices at all still gets the list with that one row. It goes once we have
Amazon's current price for the product, which then sits on its own row.

Since 16 Nov 2026 (a review the owner passed on: "most people will never
scroll to it", and the owner: "Make it so that people click it easily I need
the money") Amazon in the price box sits straight under Compare prices,
"Check the price on Amazon", with "We don't track Amazon's price for this yet.
Tap to see today's price." and the Associate line as small print under it.
Before, it was the last thing in the box, under Ask Rip and the guides, said
"Compare on Amazon" and "Often in stock with Prime delivery" on every product,
which we cannot back up.

The button itself is the one the owner drew the same day ("That button doesn't
look inviting"): `.amazon-cta`, an ink button with an orange and gold ring that
turns every 4 seconds, a band of light that sweeps across, a glow that swells
and an arrow that nudges, every 3.6 seconds. These loops break two design
rules at the owner's ask (they run longer than 400ms and never stop, and the
ring adds a gold); they keep the rest. Only transforms and opacity move: the
ring is a conic gradient on a square wider than the button, turned behind the
ink face and clipped to the rim, and the glow is a shadow whose opacity
swells, so a phone does no layout or repaint work for it. Its colours, sizes
and timings are the `--amazon-*` tokens in `tokens.css`. With reduced motion
it stands still and the band of light is gone. The same button says "Buy on
Amazon" when we hold Amazon's price. Also:

- When only one or two retailers have it in stock, a line above it: "Only 2
  retailers have this in stock. Check Amazon too." With none in stock, Amazon
  is the main button, as before, now in the site's own orange.
- Every Amazon link opens the product's own Amazon page when we know its
  Amazon product id (`Product.amazon_asin`, which the Amazon reader finds and
  the owner can type on a product in Admin; anything not ten letters and
  digits is ignored), and an Amazon search otherwise (`views.amazon_search_url`).
- Under Rip's answer to a question about price, stock or delivery
  (`askrip.PRICE_TALK`: "Is it good value?", "Buy now or wait?", and typed
  questions with those words), a link: "Amazon isn't in our list for this
  yet. Check the price on Amazon."
- Each place records itself on the click (`OutboundClick.Button`:
  `amazon_box`, `amazon_list`, `amazon_rip`; `amazon` for links from older
  pages), so the clicks show which spot people use. We do not record how far
  people scroll. Amazon is read every hour, before every shop's read but
after eBay's (the owner, 28 Nov 2026, the day Amazon opened to us: "Why does
amazon only show 18 products?"; its read had waited its turn behind shops
seven hours late, so only a few batches had been looked up), each read spending an hour's share of
`RIPRAPTOR_AMAZON_DAILY_LIMIT` calls (about 83 of 2,000): the products already
found there are refreshed ten a call, the one refreshed longest ago first, with
all but a fifth of the calls (`amazon.NEW_SHARE`; the rest go first next time),
then new products are looked up with what is left, by barcode where we have
one and otherwise by name. A read asked for within 45 minutes of one that
fetched anything (`importers.AMAZON_AGAIN`, a hand-run import) spends nothing. The products visitors want most go first
(clicks, views, watchlists, alerts and the owner's "Search other shops
now" tap; being new or on pre-order does not count here), then those never
tried, then those tried longest ago. A wanted product searched in the last
three days waits its normal turn, so the same one is not searched every
day ahead of products never tried. A result is kept only when it matches one
of our products (see "Why is a product not on Amazon?" above). Amazon's own tracked link is stored on each listing,
so the shop needs no affiliate link format. Amazon removes API
access from accounts with no sales in their first months; the import then
reports the error in admin until access is restored.

**Amazon Associates rules the site keeps.** While the tag is set, Amazon's
required statement ("As an Amazon Associate, RipRaptor earns from
qualifying purchases.") is on the Terms page, in the footer line of every
page and beside the Amazon buttons in the product price box. Amazon links go
straight to amazon.co.uk with the tag (no redirect), and the site sends its
address as the referrer. The footer links "Privacy" to the Your data part of
the Terms page, which says shops and their affiliate networks set their own
cookies. No Amazon picture is asked for or stored: Amazon forbids keeping
its images.

Amazon prices (the Creators API) bring three more rules. Amazon's UK
policies say a site with Amazon links "must not have price tracking and/or
price alerting functionality" unless Amazon agrees: RipRaptor has price
history, lowest-in-90-days badges and stock alerts for the UK shops, so get
Amazon's agreement in writing; meanwhile no Amazon price is ever tracked,
compared or alerted on (above). Amazon prices may be shown only when
refreshed recently, with the time they were checked and Amazon's disclaimer
("Product prices and availability are accurate as of the date/time
indicated and are subject to change...") beside them: Amazon is read every
6 hours, its price shown for 24 hours after a check, always with the time,
the disclaimer and the statement on its row.

## eBay

eBay gives affiliates a free price API straight away. Join eBay Partner
Network, note the Campaign ID under Campaigns, then at developer.ebay.com
create an application and copy its production App ID and Cert ID. Put the
three values in the server's `.env`:

```sh
RIPRAPTOR_EBAY_APP_ID=...
RIPRAPTOR_EBAY_CERT_ID=...
RIPRAPTOR_EBAY_CAMPAIGN_ID=...
```

then run `setup_shops`, which adds eBay as a shop only when the keys are
set. eBay is read every hour (since 16 Nov 2026; once a day before), each
read searching its share of the day's allowance (`ebay.hourly_searches`:
what is left above `KEEP_BACK` shared over the hours to eBay's reset, at
most `RIPRAPTOR_EBAY_DAILY_LIMIT` spread over the day): first the products
already on eBay that are due (`ebay.due_known`: Story deals' eBay deals
after 2 hours, with at most a quarter of the hour's searches, then every one
unchecked for 20 hours, the longest unchecked first, then the ones visitors
look at after 4 hours, the most looked at first), then the rest with a fifth of the hour's
searches, by barcode where we have one and otherwise by name. Until 24 Nov
2026 the popular products went first and could take every search, so the
rest slipped past the 24 hours a price counts for and were hidden. An eBay
item on a product taken off the site is marked out of stock at the start of
each hourly run, since nothing searches for it again. Since 23 Nov 2026 (the owner's eBay log: reads four hours
apart behind overdue shops, about 1,200 of the 4,800 searches spent, and
1,663 of 2,076 eBay items in stock over a day old) eBay's read goes before
every shop read in the background reader's queue, and a read that comes
more than an hour after the last good one (`Retailer.last_ok_at`) takes the
share of every hour since, never more than is left, so the day's searches
are spent. Prices are kept fresh by these searches alone. eBay refuses this
application its bulk item lookup (`getItems`, twenty at once, a limited
release for partners eBay chooses), and since 24 Nov 2026 the site no longer
asks it. eBay's one-item lookup is no way round that: it counts against the
same allowance as the searches (the `buy.browse` resource), so each would be
a search fewer; it is used only by the judge and Test eBay now. Only eBay
can raise the allowance or open the bulk lookup (its Application Growth
Check).
The search that found a product last time is tried first
(`Product.ebay_query`), so searching it again costs one search, not two or
three. A run stops
starting lookups after 45 minutes (`RUN_SECONDS` in `catalogue/ebay.py`) and
finishes as a good read with what it found, inside the background reader's
60 minute limit for a marketplace and the hourly import's 55; the products
it did not reach go first the next day. Cut off by either limit, a run would
count as failed, be tried again and spend more of the day's searches. Of the
rest, the products visitors want most go first (counted as for Amazon
above, and waiting their normal turn for three days after a search), then
those never tried or tried longest ago, then those most shops stock. The
"Not looked up yet" estimate on Insights leaves out the searches that go
back to wanted products. For
each product it asks for new, buy-it-now items in Britain delivered to a
London postcode, cheapest first including postage, from sellers with at
least 95 percent feedback and at least 50 ratings (`MIN_RATINGS`; a seller
eBay gives no count for is judged on the percentage alone), and keeps the
cheapest whose title matches the product. Postage is stored as the delivery
charge.

What eBay says of the item or its seller is kept on the listing
(`Listing.seller_note`) and shown in plain words beside eBay on the product
page's price list, the strongest only: Authenticity Guarantee (eBay's
`qualifiedPrograms`), Top Rated Plus (`topRatedBuyingExperience`: a 30 day
return, posted within a day, a top rated seller) or Business seller
(`seller.sellerAccountType`, given on eBay UK). Each eBay read sets or clears
it, and nothing is shown that eBay did not say. It never changes which
listing is kept: the cheapest delivered price still wins.

The seller's eBay name, positive feedback and number of ratings, as eBay's
answer gives them (`ebay.seller_standing`; `Listing.seller_name`,
`seller_feedback`, `seller_ratings`), are kept too and shown on the eBay
row, "Sold by pikachu_cards · 99.6% positive from 4,210 ratings"
(`ebay_seller.html`), and under Buy now with eBay's note when eBay is the
cheapest. Ask Rip is told them as well. Only sellers with at least 95%
positive and 50 ratings are listed at all (`MIN_FEEDBACK`, `MIN_RATINGS`).
The owner, 12 Nov 2026: "are we putting the seller reputation in the list
so that people feel happy ... we're making people feel good about buying
from those links".

eBay sellers pad titles with the game's name and selling words, so a
result counts as our product when every word of our name is in its title,
it is the same kind of product in the same language, it is one of it (not
a lot, a case, sleeves, a play mat, tokens or "deck only"), and no more
specific product of ours fits it better. A booster display counts as a
booster box. A listing priced under 40% of the cheapest shop's price for
the same product is refused, because it is always something else (stickers,
a single pack, a part), and names with only one identifying word, such as
"151 Booster Pack", only match the strict way. Products with a barcode are searched by barcode first and by
name when that finds nothing; a name search that finds nothing is retried
without shop words such as "Official" or "(Soccer)". The daily limit
counts searches, not products. Each eBay price is saved the moment it is
found and progress is recorded every 100 products, so a run that is
stopped part-way (an update, a restart) keeps what it found and the next
run carries on from where it stopped.

    python manage.py ebay_report

prints how much of the catalogue eBay covers: products looked up, matched,
in stock, cheapest on eBay, still waiting, and the widely stocked products
it has no match for. The same figures are on the Insights page.

    python manage.py ebay_check https://ripraptor.com/products/<slug>/

shows one product's saved eBay listing and eBay's results right now, with
the price delivered, which one the import would pick, and why each other
is refused (too cheap, a different product, no UK postage). It uses one or
two searches and saves nothing. Links are eBay's own
affiliate links for the campaign, so the shop needs no affiliate link
format. Listings we already have are refreshed by searching for their
product again (above). The run asks eBay how many searches are left today and
stays inside that; when the allowance is used up it stops and keeps what
it found, and the hourly import tries again after the reset at 08:00 UK
time. A product whose listing has gone is searched again and marked out
of stock if nothing matches; products not reached in a run keep their
last state. The searches left, as eBay last reported them, show on Crawl
health as eBay today. A higher allowance is eBay's to grant, free, through
its Application Growth Check on the developer site, once usage shows the
need; a second developer account to double it breaks eBay's rules and
risks the affiliate account with it.

## Real prices from UK shops

`start.bat` / `start.command` run `setup_shops`, which adds the UK shops
in its list (among them Total Cards, Gathering Games, Magic Madhouse, The Card Vault, Lvl Up
Gaming, Zatu Games, Goblin Gaming, Travelling Man, JET Cards, Titan Cards,
Buy Any Cards, The TCG Shop, Double Sleeved, The Gamers Lodge,
Kongs Cards, MaxOnCards, Japan2UK, Iconic Trading Cards, Card Empire,
Griffins Gaming, Tayler TCG, Shiny Vault, Monarch Cards, Castle Comics, 120HP,
Ancient Warrior, Unicorn Cards and Sports Cards Direct) with the delivery rules read from their delivery pages and baskets,
and `remove_demo`, which deletes the fictional demo retailers. Shops that
cannot be read automatically, and why, are listed under "Shops we cannot
read" below. A Shopify shop that prices in another currency is refused
(Poke-Collect turned out to be a US shop pricing in dollars, so it is
hidden). Then `update_prices` (double-click) or
`python manage.py import_prices` pulls every product from each shop.

To remove a shop, delete it in Admin > Retailers. Its prices, listings and
reading go with it, and Admin > Removed shops remembers it, so the
`setup_shops` that every update runs never adds it back. Adding the shop
again under Retailers (or with `discover_shops`), or deleting its row under
Removed shops, lets it back in. Packrat was put back by updates before
this existed, so `setup_shops` deletes it once (`REMOVED`).

Shops publish tens of thousands of items, almost all single cards. The
importer classifies each one (`catalogue/classify.py`): sealed products
(booster boxes, Elite Trainer Boxes, bundles, collections, decks, tins,
packs, gift sets) for the ten games it knows become RipRaptor products
automatically, with the shop's photo; singles, accessories, events, cases
and multipacks are skipped. The same product from two shops lands on one
page by name. Nothing under two pounds is treated as sealed. `tidy_catalogue`
re-checks products the importer created: it removes any that a later,
stricter version of the rules would not have created, tidies names (HTML
entities, a set name repeated after the product) and merges the duplicates
that shows up. Run it with `--dry-run` first to see what it would do.
A rename never changes a product's address. A tidied name that is already
another product's of the same game, type and language is merged into it
the way `merge_duplicates` merges, so the old address redirects there for
good and its price history, restocks, clicks and stock alerts move across.
A product of another type, or one switched off in admin, is never merged
into: the product is renamed in place instead. A removed product's address
answers 410 Gone, not 404, with the search box and links to its set and
game when it had them, so Google drops it quickly and a visitor is not
stranded (see "Sitemap and removed pages").

A single card whose set's own name has a word for a sealed product is the
hard case: the set's word gives the card a type. "Gem Pack" made cards
booster packs (30 Nov 2026), and "Collection" made cards collection boxes
(the owner, 3 Dec 2026, of "Pikachu RC29/RC32 Generations Radiant
Collection" at £92.90: "Cards are getting through again"). Ten such
pages were live that day: two Radiant Collection cards and eight First
Partners Collection promos sold "Ungraded". The title rules now also
refuse a gallery's card number with its letters (`classify.GALLERY_NUMBER`:
RC29/RC32, TG05/TG30, GG44/GG70, SV49/SV94; the same letters both sides
and 20 cards or more, so "Starter Deck Bundle ST12/ST13" stays), a
Radiant Collection, Trainer Gallery or Galarian Gallery named with no word
for anything sealed, and "ungraded". The hourly `tidy_catalogue` takes
down the ones already on the site (410 Gone).

Only Total Cards publishes barcodes, so most offers are matched by name.
An offer links to an existing product automatically only when it is a
sealed product of the same game and its title and our name agree both
ways (every meaningful word of ours in the title, and most of the title's
own words in ours), or when both boil down to the same matching key (the
identifying words plus the kind of thing: box, pack, bundle, deck) in the
same language, with the same numbers, set codes and booster kind. Before a
read makes a new product it looks for one it already has under other
shops' words: the same key, or the same set code with the same box size and
kind when only one product carries that code ("Eeveelutions Terastal
Festival ex High Class sv8a Japanese Booster Box" joins "(JAPANESE) Pokemon
SV8a High Class Terastal Festival ex Booster Box", and Solent's "Chasing
Glory Together Slim Booster Box (csv10)" joins "Pursue Glory Together csv10
C Slim"). An unwrapped box, a case, another size or language never joins.
Anything less certain gets a page of its own rather than another product's
price, and Claude checks each new page before it goes up. A name close to a
product already here (`matching.NEAR_NAME`) that Claude cannot check waits
for you under New pages to check, off the site. Shops mark
pre-orders in a pre-order collection, which the importer reads, so a
pre-order never shows as in stock.

A variant that is a multi-buy price ("Buy 3+", "Buy 6+", "3 or more":
`classify.multi_buy_label`) is never the price of one: it is not listed, and
a listing an earlier read made from one is removed. "Buy 1" is the product
itself (`one_label`). The owner's test, 15 Dec 2026: "Buy 3+ £32.95" ranked
as the price of a single box.

Multi-buys look after themselves the same way. When a Shopify shop has a
collection named like "2 for £50" or "Any 3 for £100", every read marks
its products with that deal and clears it when the collection or the
product goes. The product page shows it under that shop's price ("2 for
£50.00 here, £25.00 each delivered"), and the cheapest-price box and the
product cards add "Or 2 for £50.00 at ..." when the deal costs less per
item than buying one at the cheapest shop. Delivery is worked out on the
whole multi-buy, so a deal that reaches free delivery counts as free. The
ranking stays on buying one. A deal that saves nothing, or costs under
half the single price per item, is ignored as a mistake. A read that
cannot see the shop's collections leaves the deal as it was. Nothing to
set up: the deal shows read-only on the listing in Django Admin.

Five cleanup commands keep the catalogue honest after the rules improve
(`tidy_all` runs them in order; `start.bat` and `update_prices` run it
after their import, and the server's cron runs it at five past every hour,
when it also forgets removed product addresses older than a year):
`tidy_catalogue` (products that no longer pass; their addresses answer 410
Gone, and a name tidied onto another product's merges with a redirect),
`sort_multiples` (a display or case of several under the single item's title
moves to its own product), `learn_barcodes` (a product with no barcode takes
the one its shops agree on),
`merge_duplicates` (one product under two names) and `tidy_listings` (a shop item linked to the
wrong product: a shop's category page, a kept shop title that plainly names another product by the
rule every read uses (see "Wrong links" below), one shop link on several of our products where the
shop's title names exactly one of them in full, or the words in its shop address; a language word in
the address counts against the product only when it names another language
than the product's, so "...-simplified-chinese-gem-4-booster-box" stays on
"Chinese Gem Pack Vol 4 Booster Box"; it also hides an
eBay listing priced under 40% of the cheapest any shop last showed, in
stock or not, and removes one whose title is plainly another thing: a
multi-buy, a code, a sampling pack, another language, or single cards
(`classify.SINGLE_CARD`: a card number such as "133/165", a promo number,
a rarity, a grade or a card's condition; "2025 Holiday Calendar Eevee
133/165 Pikachu 025/165" was the calendar's cheapest price on 24 Oct 2026).
A removed listing leaves no row on the page, the next eBay search can find
the product itself, and the days its price set as the product's lowest go
from the price history. A shop's single card named after the product it
comes from ("My First Battle Deck: Pikachu Deck / Electabuzz" at £2.45,
Magic Madhouse, 24 Oct 2026) is caught from what the shop's own page says
(`importers.not_sealed_reason`): an offer marked used (schema.org
UsedCondition, DamagedCondition or RefurbishedCondition), a breadcrumb
under single cards ("Pokémon Singles", not "Sealed"), or a description
that opens with the item's own title and calls it "a ... card from" a
product. Such a page never becomes a listing; one linked before is removed
when its page is read again, and this command removes those whose stored
description says so. When no other shop lists the product, its eBay and
Amazon listings go too, and `tidy_catalogue` retires the page (410 Gone).
Listings keep the shop's own
title for this, so a new rule applies at the next hourly import rather
than the next eBay run; an eBay listing saved before titles were kept is
judged once its product is next searched, which saves its title). Each takes
`--dry-run`. No page ever shows a saving or a price drop above 70%, because
a gap that large is a wrong link, not a bargain, and such a product gets no
badge and is never featured. Savings name the shop they are measured
against ("Save £3 vs Zatu"), and only compare confirmed delivered prices.

```sh
python manage.py suspect_savings
```

lists those products with both links, so you can untick "show on site" on
whichever listing is the wrong product.

Every price check that changes a price or its stock is also judged against
the other shops' prices for the same product (`catalogue/sanity.py`). A
price under a third of, or over four times, what two or more other shops
charge is kept out of every comparison and shown on the product page as not
counted. A price well under or over twice the others, or two shops more than
70% apart, is doubtful: still shown, but never claimed as a saving, a badge
or a price drop, and listed for you to look at. Marketplaces are judged but
never judge anyone. An excluded price stays out while fewer than two other
shops are left to judge it, so it never becomes the cheapest just because the
others sold out. It comes back without them only when the shop changes the
price and the new price's own evidence (below) says it is right. Nothing is
deleted, and the verdict is worked out again on
the next change, on every read while it is not OK, when a shop comes back
from being out of date, when your confirmation runs out, when you hide a
price, and when you save a listing in admin.

A price with fewer than two other shops to compare against is also judged
against its own evidence. Under 35% or over three times the shop's last good
price, or under 30% of the product's lowest price in the 90 days before today
(once there are 7 days of history), is doubtful, never excluded: old history
can hold prices from listings since deleted. A price that is not OK is judged
only by the history from before it stopped being OK, so a doubtful price that
reached the daily history cannot clear itself the next day. Each kind of product in each
game, and in each set, has a usual price range once 8 or more products have
an OK delivered shop price (Admin > Price bands). Under a quarter of the
cheapest tenth is excluded, under half of it doubtful, and over four times
the dearest tenth doubtful. A set's range is used before the game's. When one
other shop charges much the same, the range can only make both prices
doubtful, since two shops agreeing may mean the product is filed under the
wrong kind. The product page says a price the range kept out is far below the
usual price for its kind, not far from other shops.
`snapshot_daily_prices` rebuilds the ranges every night. To look at them or
rebuild them at once:

```sh
python manage.py price_bands            # rebuild now and print the table
python manage.py price_bands --dry-run  # print without saving
```

**It is another language** (`catalogue/language_move.py`; the owner, 8 Dec
2026, of a Japanese box's eBay price on the English "The Dominance Of God
Booster Box": "the Price is Right versus hide this one doesn't actually do
it. It just needs to be its own separate product"). This price is right
would count a Japanese box's price against the English one, and Hide would
lose a real price. Under each doubtful and each excluded price the form
asks the language (chosen ready from the shop's title, else from Claude's
reason when it named a language difference, else Japanese) and a name for a
new product. The price moves to this product in that language:

- to the site's own product when it has one: same game and kind, that
  language, and the same set code and size (`versions.version_key`) or the
  same naming words once the game's name and language words are left out
  (`matching.match_key`);
- else to a new product, made there and then: the name typed, with the
  language in brackets when the name does not say it (so the site reads the
  language from the name, as it does every name), the same game and kind,
  and the same set, except for Pokémon, whose sets in other languages are
  other sets, so the name starts as the shop's own title to tidy. No
  barcode, picture, pack count or release date is copied: each differs
  between languages. It is on the site at once and in Django Admin's
  history as the owner's.

On its new product the price counts, as This price is right counts one. The
move itself, and what keeps the price there, are every move's: see "A moved
price stays put" below.

**How a shop's item is sorted, and where a display of six got through**
(the owner, 8 Dec 2026, of Kirton Games' display of six Weiss Schwarz trial
decks at £97.15 on the single deck's page beside Zatu's single at £13.28:
"Pack of 6 vs a single how are stopping this happening. Please study the
full code responsible for this and map out the process"). The process:

1. A read cleans the shop's title and refuses what is no sealed product
   (`importers.apply_offers`, `classify`).
2. It picks the product: a page a move placed, then the barcode, then a
   link already held, then the name, every word of ours in the title
   (`Catalogue.best_match`), else a new product.
3. It refuses a title that plainly says another product: another set code,
   language, condition or unit (`matching.contradiction`).
4. Each price is judged against the other shops (`sanity.judge_product`).
5. Every hour the tidy judges kept titles again, sorts displays of several,
   learns barcodes and merges duplicates (`tidy_all`).
6. Things to check lists what is left, for the owner and for Claude.

Kirton's title was the single deck's, word for word (100 of 100, no word
for a display or a count); "6 decks per display" was only in its
description, which was read for "single card", "pre-order" and "members
only", never for how many are sold; with two shops the price check marks
both doubtful and cannot say which is wrong; Things to check listed only
the cheaper of the two, the right one; Claude was asked about that one
alone; and there was no display's page to move the other to. Four fixes,
all chosen by the owner:

**1. The count rule** (`catalogue/multiples.py`, `sort_multiples`, an hourly
step of `tidy_all` after `tidy_listings`). A shop's price is a display or
case of several, not the item, when both of these hold: its title or
description names N of this kind of product to a display, case or box ("6
decks per display", "case of 10 boxes", "each display contains 8 decks";
never what the product itself holds, so "36 packs per display" on a booster
box's page counts for nothing), with N from 3 to 60; and its price is about
N times the cheapest other shop's (from half of N times, and at least
twice, to twice N times). Neither alone is enough: makers print "6 decks
per display" on the single deck's own page, and a dear price may only be a
dear shop. The price then moves to the several's own product: the site's
own when it has one, else one made for it, named "<name> Display (6 Decks)"
or "<name> Case of 6 Boxes" (names the hourly retype and tidy leave alone;
a bare "case" reads as an accessory and would be taken down), with the same
game, kind and set and no barcode, picture or pack count copied. For a
booster pack, several is a booster box: the price moves to the set's one
box when there is exactly one, and nothing is made. Only shops' pages are
read this way, never eBay's or Amazon's. A price the owner counted, or
anyone answered, or that was moved before (an Undo is the owner's No), is
left alone. `python manage.py sort_multiples --dry-run` lists what it
would move. Not covered: a product where most shops sell the display and
one the single, where the single is the odd one out.

**2. Both prices are shown** when two shops disagree (`checks.
attach_partners`): under the row, the other shop's price, how many times
the row's price it is, what the count rule reads of it, and buttons of its
own. It was on no list, being the dearer, so no button reached it.

**3. It is another product** (`/admin/move/?listing=`,
`web/another_product.py`), linked beside It is another language on every
price there: **Several sold as one** (how many, a display or a case, and a
name, ready filled when the shop's page names a count) finds or makes that
product; **Another product on the site** searches and moves the price to
the one chosen.

**4. Claude** (`catalogue/judge.py`): it is asked about the other shop's
price of a two-shop disagreement when that shop's page names a number to a
display or case (without one it has no more to go on than for the cheaper
price, and every such row would be asked about twice); its evidence holds
`several_named_on_page` and `price_times_cheapest_other_shop` (neither is
part of a row's fingerprint, and the prompt's version is unchanged, so no
earlier answer is asked for again); rule 16 of the prompt says the words
alone prove nothing; and a "different" naming quantity, on a page that
names one count at a price at least twice the cheapest other shop's, moves
the price to that product, where it was hidden before. Without a count on
the page it is hidden, as before.

**A moved price stays put** (`catalogue/moves.py`). The title rules judge a
page by its title, every read and every hour, and would send a moved price
straight back: a Japanese box whose eBay title does not say Japanese reads
as the English one (the hourly tidy deleted such a price as "another
language" within the hour of the first version of It is another language,
and eBay's next search would have put the same item back on the English
box), and a display whose title is the single's reads as the single. So
every move (the owner's two buttons, the count rule's, Claude's) is kept as
an answer (`CheckAnswer.Kind.MOVE`, under **Sorted for you** with **Undo**)
and, while it stands: the hourly tidy does not judge the price by its title
or address; a shop's read brings the page to that product before its
barcode or name is looked at and does not refuse it for what its title
leaves out; eBay's search keeps the item on the product it was put on and
never gives it back to the one it left; an Amazon item takes its id with
it; and the two products are kept apart, so the duplicate finder never
pairs or merges them. Undo puts the price back, judged afresh, lifts all of
that, and takes a product made for the move off the site when it holds no
other price.

All of this can be done from a phone, without the server console: admin
has a **Things to check** page (`/admin/checks/`) that lists doubtful prices
with "This price is right" (it then counts while it moves less than 10% for
30 days), "Hide this one", "It is another language" and "It is another
product" (both below), the other shop's price too where two shops disagree,
the prices excluded automatically with "Show it anyway", the wrong matches with a Hide button under each price, the possible duplicates
(see "Possible duplicates" below) with a Merge these button for each group
(only the group exactly as shown is merged, the undoable kind, each pair
listed under Sorted for you with Undo) and "Not the same" beside each
product (the pair is never suggested again), the products the stockist finder may have
found at another shop with "Yes, link it" and "No, not this" (see
"Stockist finder" below), the ones visitors want most first, and the shops
whose delivery charge is not known with a link to fill it in.

**Possible pricing mistakes** leads the page (`catalogue/mistakes.py`; the
owner, 4 Dec 2026: "find a product that is probably so accidentally
discounted that it was a mistake"). It picks out of the doubtful and excluded
prices the ones that look like a shop's own slip and not a wrong match:

- a UK shop the site reads (never eBay or Amazon), in stock or on pre-order,
  on a product that is on the site;
- doubted or kept out for being too low;
- the right product for sure: the shop gives our barcode for it, or the same
  link had a good price before and is now at most 70% of it
  (`mistakes.DROP`). A link that was always this cheap is a wrong match and
  is left to the other lists;
- and the shop's own words do not say otherwise (`mistakes.wrong_product`).
  The first notice, 4 Dec 2026, named two shop pages for a single booster
  pack filed under our booster boxes, 87% and 89% under; the owner: "Ones a
  booster box ones a booster pack quite clearly". Both carried our barcode:
  a shop puts the box's barcode on the pack cut from it, and the barcode is
  how the page was filed under the box. So a page whose title or address
  plainly names another kind of product, another set's code or another
  language is never listed (`autopilot.contradiction`, the rule that hides
  a wrong match; the address is read too, since a shop that renames a page
  often leaves its address), and on a barcode alone a box, a pack, an Elite
  Trainer Box or a bundle must be named as that by the shop
  (`mistakes.names_our_kind`). A link with a good price behind it needs no
  kind named: its own history says what it is.
- and the shop's own words are our name (`mistakes.names_ours`): its title,
  else the last part of its page's address, names nothing our product's
  name does not, or names every word of ours. A shop may add its game's
  name, an edition, a count or a plural ("YuGiOh Valiant Smashers (1st
  Edition) Booster Box", "Scene Boxes (All 4)"), or leave words of ours out
  ("(24 Count)"). The third wrong notice, 4 Dec 2026, was one deck ("Twin
  Suns Deck - Master and Apprentice") at £27.80 on our "Twin Suns Deck
  Display (All 4 Decks)", 77% under, with the display's barcode and a link
  whose price "fell" from the display's when the shop changed the page. The
  owner: "One is a 4 pack one is 2. Why are we still getting these". A
  barcode and a fall are no proof on their own: each wrong notice had a
  title that named something ours does not. A real mistake on a page whose
  title names something more is now missed; it is still doubted on the
  site and on Wrong links.

Each row gives the price and shop (the link opens the shop's page), how far
under it is, what the other shops charge delivered (their median, and how
many), what this shop charged before, why it is taken as the right product
and when it was seen. Five or more at one shop at once are marked as more
likely a sale. It can only say probably: a real clearance looks the same,
and shops often cancel orders placed at a mistaken price. None of them
counts on the site until you tap **This price is right**; **Hide this one**
takes the listing off. The row also leaves when the shop puts the price
right. The list reads only what the site already holds, in two queries,
and asks the database only for the low prices that could qualify (an
earlier good price they have fallen under, or a barcode on both sides): the
rest, most of them wrong matches, are never loaded. At most the 500 newest
verdicts are looked at (`mistakes.CANDIDATES`).

**Tell the shop** (the owner, 4 Dec 2026, with a booster box at £5.99 that
had been £59.99, 35 in stock: "we could offer a service where people sign up
for X amount of money per month, and if RipRaptor spots any price problems
... we could let them know". Asked whether to build a paid sign-up now, he
chose a free heads-up first, to prove it: "But I want to review any at first
before they are sent"). Each row has **Tell the shop**, which opens the email
drafted for that price: the shop's own title, its price now, its earlier
price and what other shops charge when we hold them, and its page. Nothing is
sent until you press **Send this email to the shop**; you can change the
subject and the message first, and the sign-off and the line on how to ask
for no more are added after it. It goes as every shop email goes
(`inbox/outreach.py`, the Sending page): from your address, to the business
address saved for the shop on Shop outreach, never to a shop marked Do not
email, within the day's limit, and it is listed with the shop's other emails.
A shop is told once about a price. With no address saved the row links to
Shop outreach to add one; with sending from RipRaptor switched off it gives
the email to open in your mail app and **I have sent this myself** to write
it down. The wording is in Site wording (`outreach.mistake.*`).

**The record** (`catalogue.PricingMistake`, `mistakes.keep_record`): the
reader writes down each mistake when it first spots it and, when it leaves
the list, how it ended: the shop put the price up, it sold out at that price,
you said the price is right, you hid it, or it is no longer listed. Under the
list the page gives the figures since the first one (spotted, shops told, put
right by the shop and how many of those after you told it, sold out at that
price) and **Earlier ones**, the last 30 with their times. These are the
numbers to price and sell a paid alert with, and nothing is charged or
promised to a shop until you decide. Only what the site read from the shop's
public page and the times are kept: no new personal data.

The reader looks every 10 minutes and tells you of the ones it has not told
you about at that price: one notice for all that are new, at most 4 in any
24 hours, through the same phone app and email address as crawl problems.
The push says only "Possible pricing mistake" (or how many) and links to the
list; the email names each with its prices, the shop's link and our page.
Never while Pause all is on, and `RIPRAPTOR_CRAWL_PUSHES=0` turns it off
with the reader's other notices.

Only rows that change what a visitor sees are listed. A doubtful price is
listed only while it is the product's cheapest buyable price: one that is
dearer than another shop, or out of stock, never shows as the cheapest and
is left as it is (the page says how many). A product whose second price is
doubtful is not a wrong match. Two products a shop shows side by side are
never suggested as duplicates. A set showing its publisher's date is not
listed because a community source says otherwise.

### Possible duplicates

**The page opens from the duplicates as they were last found**
(`checks.kept_duplicates`; the owner, 4 Dec 2026: "Things to check in admin
is never loading"). Finding them reads every product on the site and works
out each one's name keys. On a made-up copy at the live site's size (the
live product names with invented shops and prices: 8,900 products, 56,000
prices, 775 groups) that was 3 of the 4 seconds the page took on a fast
machine, on every open, and the server ends any page at 60 seconds. It could
not be made to hang there, so this removes the largest cost without proof
that it was the cause. Now:

- `checks.duplicates()` keeps what it finds, as product ids, in the shared
  cache. The hourly tidy (`tidy_all`) finds them every hour. The background
  reader finds them when no usable copy is kept: it asks for the dashboard's
  counts every few minutes, and `checks.duplicate_counts` finds, keeps and
  counts them when the copy is missing (an update empties the cache) or over
  2 hours old (`DUPLICATES_OLD`: the hourly job has not run).
- The page reads the copy: the products as they are now, in two queries, less
  any pair kept apart since. A pair merged since has lost a product and is
  dropped, so a tap shows at once. The page took 1.5 seconds on the same copy.
- The section says when the site last looked, with **Look for duplicates
  again now**. A duplicate new since the last look shows after the next one.
- With no copy and the reader running, the page says the site is looking in
  the background and does not look itself. If no copy has come 10 minutes
  after it first said so (`DUPLICATES_WAIT`), or the reader is not running,
  the page finds them as it did before.
- A tap (Merge these, Not the same, the ticked pairs, Merge the pairs Claude
  is sure of) checks its own products as they stand now
  (`checks.duplicates(among)`), never the whole catalogue: milliseconds, and
  the same answer, since a pair is offered, kept apart or turned round on its
  own two products alone. Nothing stale is merged.

Each pair is filed by how close the two names are, from the names alone. The headings say what was matched, never
that the pair is the same (until 15 Dec 2026 they read Certain, Likely, Possible and Different, and Certain held
pairs Claude had rated "different, sure", a pack and a box of one set; the owner: "Certain is misleading"):
- **Strong name match** (was Certain): the same strict name, numbers and language, or the same name with a space or
  a hyphen in another place ("Super Heroes" and "Superheroes"). The hourly merge joins these itself.
- **Close name match** (was Likely): the same product words, with one detail (such as a word like "Exclusive") to check.
- **Loose match** (was Possible): shares only a code or set.
- **Names differ** (was Different): a number, language, edition or kind differs. Never merged.

**One count, and progress** (the owner, 15 Dec 2026: "Heading says 2,093, sections add 2,930" and "Report
progress: left, merged, kept apart, cannot tell, and when it will finish at current rate"). The heading counts
pairs, as the sections do; it counted the products kept, and one product can have several pairs. Under it one
line (`judge.pairs_progress`): how many pairs are left and how Claude has answered them (the same, different,
could not tell, not asked yet), how many were merged, kept apart for good and kept apart for now in the last 7
days, and when the list ends at the last 24 hours' rate. When the answered pairs are not being sorted, a line in
bold says why (`judge.pairs_waiting_reason`): Claude off, Pause all, only suggesting with the sure pairs switched
off, or stopped for a key or credit.

**The sure ones sort themselves** ("Auto-sort safe ones yourself: same sure merge, different sure keep apart, do
not leave them for me"):
- even while Claude only suggests, a pair it is sure is one product is merged when every rule allows it, and a
  pair it is sure is two products, for a difference that makes another product, is kept apart
  (`ClaudeJudge.sort_sure_pairs`, on unless you untick it in Claude settings; `judge.sure_pair_only`). Nothing
  else acts in trial. Undoing several of Claude's acts in a week switches it off with Let Claude act;
- the answers Claude has given are acted on each hour even when it cannot ask (no key, out of credit, a model
  the key cannot use): nothing is sent, so nothing is needed (`judge.free_pass`). Before, a stopped Claude left
  every pair it had already answered on your list.

**Merge ticked cannot merge by a slip** ("Never bulk merge fairly sure ... add confirm with count"). Several
pairs merged in one tap are confirmed with their count (a dialog, or the I checked every ticked pair box without
JavaScript), and a pair whose names differ, or one Claude calls different, cannot tell or is only fairly sure of,
is never merged that way (`judge.bulk_merge_bar`): it is merged by its own Same button or not at all. Tick all
ticks only the pairs Merge ticked may merge. Each pair says in plain words what its two buttons do: Same, the
first page goes, its address redirects to the second and its prices move there, with Undo for 7 days; Not the
same, both pages stay.

The page lists them in those four sections, most certain first. Tick the pairs you have
checked and tap **Merge ticked**; each is merged on its own and listed under Sorted for you with Undo.
Claude's rating sits beside each pair. Labels come from the rules, not from Claude, so a
percentage is never taken as proof. `python manage.py certainty_sample` prints a random sample
of each level, for checking by hand before trusting a level.

**Compare** (the owner, 15 Dec 2026: "can I click a compare button and it
shows both images from each site the description and the price so I can see
if it's the same or not. Same merges, not the same sets them as separate
listings", then "I want to be able to rapidly sort these, so maybe an expand
all button is needed too, think about speed"). Each pair has a **Compare**
button that opens the two products side by side, the one kept on the left
(`catalogue.checks.compare`, `admin/_checks_compare.html`): each one's
picture, name, cheapest price and how many shops sell it, its set, type,
language and barcode, and what the cheapest shop calls it, charges and says
of it (the first 260 characters of the shop's own description, kept for
checks and never shown to visitors), with the other shops a tap away. Under
them one line says what differs (set, type, language, barcode, or prices one
and a half times apart) and what is the same. Then **Same: merge them** or
**Not the same**, the pair's own buttons, which answer in place.

Built to sort fast. **Compare all** opens every pair at once; a panel is
asked for only as it nears the screen, up to 12 pairs in one request
(`checks_compare`, `COMPARE_MOST`), each request two queries however many
pairs, so a list of hundreds opens at once and the pictures load as they are
reached. On a phone a pair fits about one screen. Without JavaScript Compare
holds a link to the same comparison as a page, with the same two buttons.

Possible duplicates are pairs, each a product to keep and one to merge into
it, found by any key two names of one product share in one game and
language (`merge_duplicates.duplicate_pairs`):

- the same words once shop wording is set aside (the `--loose` key below),
  whatever type each is filed under, since shops file one product under two
  ("Booster Display" as an Elite Trainer Box, "Gift Set" and "Gift Box");
- one set code with the box size and kind of product ("Triple Beat sv1a
  Booster Box" and "Triplet Beat sv1a Japanese Booster Box");
- for Pokémon, one Simplified Chinese set code ("Pursue Glory Together" and
  "Chasing Glory Together csv10");
- for products filed under a set, the words that are not the set's ("SV10
  Booster Box" and "Destined Rivals Booster Box", both under Destined
  Rivals);
- the first four letters of each naming word, with the product's type
  (`merge_duplicates.stem_key`): one name with a slip or a plural in another
  place ("Scene Box Hero's United" and "Scene Box Heroes Unite");
- the same barcode: the product's own, or the one its shops agree on
  (`catalogue/barcodes.py`; see "A product's own barcode").

A trademark or copyright sign is no part of a name (`search.MARKS`): it
was read as the letters "tm" glued to the word before, so "The Hobbit™ Play
Booster Box" and "The Hobbit Play Booster Box" were two pages and a search
for "hobbit" missed the first. Numbers are read as numbers: "Set 05" is "5" (`matching.LEADING_ZEROS`). A
volume only one name says is no difference when both carry the same set
code (`matching.numbers_differ`: "EB05 Heroines Edition Vol.2" and "Extra
Booster Pack EB-05"). Until 28 Nov 2026 both made a pair Different, so not
even Claude's sure "same" could merge it, and the Dragon Ball B32 box and
One Piece's EB-05 pack each had two pages splitting Google's searches (the
owner, from Search Console). A pair Claude called the same that a rule held
back is merged at no cost once the rule is mended (`judge.lift_holds`).

A pair found only by a set code or a set must also agree on numbers, set
codes, booster kinds, the words that mark another product ("Collector's
Edition", "Case"), size and wrapping ("No Shrink", "Half"). Each pair stands
alone: a product is never pulled in because it looks like a third. A pair
you said are not the same is left out, and so is one a shop shows both of.
eBay and Amazon search for every product and a hidden listing is not shown,
so neither counts. When a shop shows one product and has its listing on the
other hidden, the one it shows is kept, so its price stays on the site. Two
products one shop shows side by side are listed under their kept product
separately, so Merge these never joins them.

### The autopilot

Every hour (`tidy_all`), and when you tap **Sort what you can now**, the
autopilot (`catalogue/autopilot.py`) answers the rows the evidence settles.
It uses only what the site already holds: the shop's own title and the
prices the other shops charge. It answers each row once, never merges and
never counts a doubtful price on its own say-so.

- **Found at another shop: No** when the shop's title plainly names another
  kind of product (a single pack against a box, an ETB against a bundle; a
  bare "Booster", "Box Set", "Gift Set", "Display" or "3-Pack" is never
  taken as another kind) or only another set's code (OP-10 against OP-09,
  also EB, PRB, ST, FB and BT codes), or its price is under 0.3 or over 3.33
  times the median of two or more other shops' prices (one other shop may be
  the wrong one). **Yes** when the names agree word for word both ways, the
  shop does not list the product already, and the price is within 0.75 to
  1.33 of the other shops' median. A likely name, or a page with no other
  shop to compare, waits for you. A page whose barcode is not ours, or not
  recorded yet while we hold one, is never linked on its name: the finder
  sent it to you for that reason.
- **Doubtful prices and wrong matches: Hide**, for the product's cheapest
  price or either price of a wrong match, when the shop's title plainly
  names another kind of product or another set's code. A dearer doubtful
  price is left alone: hiding it could leave a wrong price as the cheapest.
  **Checked**, for a cheapest doubtful price whose shop gives our barcode
  (never eBay or Amazon, whose barcode is our own copied in): the price stays
  exactly as shown, with no saving claimed, and leaves your list until its
  price or title changes.
- **Announced sets: Add set**, with no date, when a community source names a
  set that products on the site already name, none of them is filed under
  another set, and the game has a publisher source that can give the date
  later (Pokémon, Magic, One Piece, Dragon Ball, Vanguard, Weiss Schwarz,
  Flesh and Blood). For Yu-Gi-Oh, Lorcana and Star Wars Unlimited the set
  waits for you, so you can give its date.

Each answer is listed at the top of the page under **Sorted for you** for 7
days, with what was done, why, and an **Undo** button. Undo puts it back the
other way: a linked page is unlinked and that shop is not asked about it
again; a refused page is linked; a hidden price is shown; an added set is
taken away (unless it has since gained a date or another source) and the
source is not asked about it again. After an answer, undone or not, the
autopilot leaves that row to you, and it never touches a price you hid
yourself. A row that changed between the autopilot reading it and acting
on it is left for the next run. `RIPRAPTOR_AUTOPILOT=0` stops the hourly
run; the button still works. `python manage.py tidy_all --dry-run` lists
what it would answer.

### The Claude judge (paid)

What the free checks leave, Claude can answer (`catalogue/judge.py`). It is
a paid Anthropic service, so it does nothing until you save a key and
switch it on in the **Claude** box at the top of Things to check.

**Rows Claude cannot leave waiting** (29 Nov 2026, from the first Claude
report: 223 doubtful prices and 89 pairs waiting). An eBay or Amazon price
never waits for a barcode, as theirs is our own and never recorded
(`autopilot.check_bars`). A row asked `ASK_LIMIT` (5) times, its evidence
having moved each time, takes the safe choice from Claude's latest answer
at the next run, free: a doubtful price checked (or hidden on a
"different"), a found page refused, a pair kept apart for now for good,
never a merge or a link (`judge.settle_asked_out`). A row you answered
after Claude stays yours as it was, but once it changes it is a new
question for Claude (`judge.owner_saw`). And a price that moves and comes
back gets Claude's answer for that exact price (`judge.answers_for`).

**Claude report** (Admin, Claude, **Claude report to copy**, or Open the
Claude report on the dashboard's Things to correct; `/admin/claude/report/`,
`web/claude_report.py`): Claude's settings, its last runs, what it asked
and settled in the last day and week, and for every row waiting on Things
to check why it is still there (not asked yet, in a batch, asked as often as
it may be, changed since its answer, or answered and left for you or for
Claude's next look, in the rule's own words), with a few examples of each
and Claude's answer. It ends with the lists Claude has no part in. Built
fresh on each visit, with a Copy button, to paste into a message. It never
asks Claude anything.

**Claude's jobs and spending** (Admin, **Claude**, `/admin/claude/`;
`web/views.py claude_page`, `catalogue.ClaudeJob`, `judge.JOBS`): Claude has
ten jobs: new pages, doubtful prices and wrong matches, possible
duplicates, found at another shop, announced sets, sets sold only at events,
Cardmarket matches, RRPs, not a product (pages on the site that may be
something else, below; it starts with a limit of $3 a month of its own) and
Ask Rip (shoppers' questions, below). The page shows what each asked and spent this
month and today, and lets you switch each off or give it a monthly limit of
its own within the shared one (empty means none of its own; Ask Rip, which the shared limit never stops, then
stops at the server's ceiling, `RIPRAPTOR_CLAUDE_MAX_MONTHLY_USD`, $100 unless set). Every run asks
the same gate before each question (`judge.job_room`): a job switched off is
skipped, and one at its own limit waits for next month, while the other jobs
carry on. A batch already out at Anthropic still comes back and is acted on,
free. The page's From cache column (and the report's) is the share of each
job's input read from Anthropic's prompt cache this month, at a twentieth
of the input price: every job but the set retail check already marks its
system prompt for caching (the retail prompt is under the 512 token minimum
and would not be cached), so the rest of the spend is each row's own
evidence and the answer, which the cache cannot hold. The model setting is
what changes the price. Sort everything, and Claude itself, can be switched
off from the same page; the model, effort, shared limit and key stay under Claude settings and
key on Things to check. The owner, 3 Nov 2026, with Sort everything through
$67 in three days: "control and set what it does in a settings menu".

**Ask Rip** (`web/askrip.py`, `/products/<slug>/ask/`, `web:ask_rip`): a
question box in the price box of every product page. A shopper types a
question, or taps a suggested one, and Claude Haiku 5.5 (or the model
chosen under Ask Rip on the Claude page) answers in Rip's voice, in up to four short sentences, from that page's facts alone: each
shop's price, delivery, total, price per pack and stock with when it was
checked, free delivery thresholds, multi-buys and discount codes, what is
inside, the RRP, our own price record, the cheapest about 30 days ago, the
page's **Price check** with its numbers (`views.price_check`, the same
verdict the badge shows, so Rip never contradicts it), and the rest of the
set for sale with each one's price per pack. He leads with the answer ("Yes,
that's a Good price ...") and points out what saves money. No account is
needed. The owner,
11 Nov 2026: "limit to 5 queries per user per 24 hours ... I don't want it
to spend anymore than £25 at the start ... Make sure we can disable it when
we need to."

- Settings: the **Ask Rip** section of the Claude page (`/admin/claude/`,
  `catalogue.AskRipSettings`, read through `askrip.chosen()`, cached for an
  hour and cleared on Save) sets the questions per person a day (1 to 50,
  default 5), the questions a day across the site (1 to 5,000, default
  500) and the model: Haiku 5.5 (the default, cheapest), Sonnet 5.5 or
  Opus 5.5, each shown with what a question costs at most and how many its
  monthly limit covers. A new model answers afresh (the model is part of
  each kept answer's fingerprint). Sonnet and Opus are sent with the
  server-side fallback, as the background jobs are; Haiku never is. The
  owner, 13 Nov 2026: "Add a way to configure ask rips limit amount and
  chat model. In admin."
- Each person gets 5 questions a day (or the number saved); the same question on the same
  product, while its prices are unchanged, is answered free from the cache
  and does not count. A question that fails on our side does not count.
  Every request sent to Anthropic under Ask Rip's job (a question, a list, a photo of a list, a voice search
  or a search-bar reading) counts toward the questions a day across the site, whatever comes back
  (`askrip.take_paid_call`), and none is ever given back. A failed request, or a list or photo with nothing to
  buy, gives the shopper their own question back, but the address's backstop and the site's day keep it, so
  blank photos or voice searches cannot run the monthly limit down. The owner's are not counted.
  A person is their browser: a signed cookie (`rip_asked`) holds only how
  many they asked and when their day ends, so a phone getting a new
  internet address keeps its count (the owner, 12 Nov 2026: "the 5 uses
  resets every time I change browser or reopen the page"). Their internet
  address (kept only as a one-way hash in the cache for 24 hours) is a
  backstop of 15 a day for everyone on it (`PER_ADDRESS`, or three people's
  questions when more than 5 a person are saved): many people
  share one, a phone network or an office, and counting by it took a
  person's 5 (a review, 13 Nov 2026: "The page offered 5 questions, but
  after the first one it said only 1 was left"). A new browser gets its
  own 5 until its address has used 15; no limit without accounts stops
  that, and the daily and monthly limits below cap what it can cost. The
  Terms page says what the cookie holds.
- Spending: it is the Claude page's **Ask Rip** job, with a monthly limit
  of its own of $30 until you save another (`judge.JOB_DEFAULT_LIMITS`),
  under £25 while a pound buys more than $1.20. That is its only limit: the
  background jobs' shared monthly limit does not hide it, so a busy month of
  sorting never takes it off the site. Each answer costs about a fiftieth of
  a US cent (thinking off, at most 400 output tokens), so $30 is over
  100,000 answers on Haiku (about 1,100 at most on Opus). The site also
  stops at 500 questions a day (or the number saved), whoever asks them.
- Switching it off: untick **Ask Rip** on the Claude page and Save jobs; the
  box goes from every product page at once. **Switch Claude off** does not
  stop it (that switch is for the background jobs). It also hides itself
  with no key, with `RIPRAPTOR_CLAUDE=0`, at its own limit, and while
  Anthropic refuses the key or reports no credit (a background job's own
  fault does not hide it). The Ask Rip row on the Claude page says whether
  shoppers see it now and, if not, why (`askrip.CLOSED_WORDS`).
- Where: two places on every product page. At the top, under the
  product's name, "Not sure? Ask Rip" and five one-tap questions
  (`ask_strip.html`, `askrip.SUGGESTED`, worded in the registry under
  `product.ask.suggest.*`): "What's inside?", "Is it good value?", "Buy now
  or wait?", "Is it right for me?" and "Any red flags?". Showing them costs nothing; a tap
  asks Rip, and the page scrolls to his box in the price box, under Save,
  Track price and Share, where the answer comes (without script the form
  posts and the page comes back at the answer). Under an answer the box
  offers the others as follow-ups. On a phone the picture gives up the
  row's height (`--product-media-rip`), so the price and Buy now stay on
  the first screen. The row goes once the day's questions are used. The
  owner, 11 Nov 2026: "ask rip in its current location is pointless I want
  it incorporated in a more visible place", and 12 Nov: "bring Ask Rip to
  the forefront of that page ... giving people prompts as to what they could
  use it for ... is this the right product for me? What is this product?".
- For those questions Rip is also told what this kind of product is, in
  the site's own words (the ⓘ card after the type, `info.type.*`), and one
  shop's own description of it (the cheapest's that has one, its prices
  taken out, at most 600 characters), and his instructions say how to
  answer each: what is inside from the packs, cards and those words, naming
  the shop for anything from its description; whether to buy now from
  today's Price check, record, price 30 days ago and stock, never guessing
  what will happen; and who it suits, with another product of the set for
  another budget.
- Any red flags? Our own code finds the warning signs and Rip states them
  (`askrip.warning_signs`, sent as each offer's `warning_signs`): an item
  price (without delivery) more than 25% over the RRP, a delivered price
  more than 35% over the
  cheapest UK shop we read, words in a marketplace or shop listing's own
  title such as repack, resealed, unsealed, replica, custom or proxy
  (`DODGY_WORDS`; not when the seller denies it, "not resealed", or the
  product's own name has it, Magic's Mystery Booster), another language
  named in the title, an eBay seller with fewer than 200 ratings or under
  98% positive (sellers under 50 or 95% are never shown), in stock before
  the release date, and a doubtful price. For the product he is told how
  many UK shops we read list it and whether Cardmarket sells the same
  product; a product only marketplace sellers list carries "no shop
  confirms it". Marketplace offers also send the seller's own title, its
  prices taken out. He never calls a shop, seller or listing a scam, fake
  or a scalper, and never says a purchase is safe: with no signs he says
  nothing we check looks wrong and to check the listing. This applies to
  eBay listings too. The owner, 12
  Nov 2026: "Can ask rip check if the product is a scam or likely to be a
  scalper ... Is the product a real produxt is the listing name dodgy?".
- Is it good value? always has an answer. With the page's Price check he
  gives its verdict. Without one he gives the quick value check our own
  code works out (`askrip.quick_value`): today's cheapest delivered price
  against the RRP, Cardmarket, the other UK shops with it in stock, and
  the typical price a pack of at least 5 other products of the same game,
  kind and language at UK shops we read (one query), with a lean: looks
  good value (at least 5% under the RRP and Cardmarket, or 10% under the
  typical price a pack when neither is known), looks dear (more than 15%
  over either, or 20% over the typical price a pack) or about usual. He is
  also told the page's own badges (cheaper than the next shop, Lowest in
  30 days, Best in 7 days) and why the Price check is missing (too few
  days or shops, delivery unknown). A doubtful cheapest price gets no
  quick check. Each comparison opens with the price and the seller it is
  about ("£82.38 at eBay is 29% under the average of the 2 UK shops with
  it in stock, £117.34"), and an eBay seller is set against all the UK
  shops, never "the other" ones: worded without them, Rip once gave eBay's
  29% to the cheapest UK shop, whose own price was 11% under (19 Nov 2026).
  Rip opens with a short sentence of at most 10 words saying the verdict
  (the line shown large on a shared card), names eBay like any shop when
  its seller has the price he means (the owner, 19 Nov 2026: "Rip should
  talk about eBay, we just don't talk about Amazon"), never compares a
  price with Amazon's, and never names the site's workings, such as the
  quick value check. `ANSWER_FORM` 3 keeps answers in the older form from
  being shown again. The owner, 12 Nov 2026: "it needs to be able to find out
  if something's good value ... This has to be a useful tool, otherwise
  we'll get rid of it".
- With no red flags he still says something useful (`red_flag_check`):
  how many offers were checked, what backs the product (how many UK shops
  list it, Cardmarket, where the RRP comes from, out now), each offer's
  own trust signs (a UK shop we check, Top Rated Plus or Authenticity
  Guarantee, 99% positive from 1,000 ratings or more, at or under the RRP
  with delivery) and the offer with the fewest doubts: the cheapest
  without a warning sign from a UK shop we check, else one eBay vouches
  for.
- Every answer opens with a verdict as a badge, the answer under it in at
  most three short sentences and 50 words (a review, 13 Nov 2026: "Start
  every answer with a one-word verdict. Show something like FAIR PRICE or
  2 WARNING SIGNS as a coloured badge"). Rip writes a `VERDICT:` line
  first (`askrip.split_verdict`); for the value and buy now or wait
  questions the badge is the site's own value verdict (the Price check's,
  or the quick value check's lean), and for red flags the site's own
  count ("2 warning signs", "No warning signs"), whatever his line says
  (`askrip.badge_for`), so the red flags answer can no longer open "No"
  over two warning signs. Colours are the Price check's: green good, grey
  about usual or a plain fact, dark yellow dearer or a warning. A verdict
  naming a price the page does not show is not shown, like an answer.
  Answers kept before the badge are not reused (`ANSWER_FORM`).
- Under an answer whose price is not a good one yet, "Tell me if it drops
  to £x" opens Track price with that price filled in (`ask.js`; without
  script `?track=x#track`): where the Price check would call it good (5%
  under our record's average), or 5% under today's price, in whole pounds
  (`askrip.alert_price`). A review: "It turns a no into a sign-up instead
  of someone leaving."
- Share Rip's answer: a square card of Rip himself at the top right (glad
  at a good verdict, puzzled at a warning, his usual face otherwise, from
  the owner's pack rendered to `img/rip/avatars/card_*.png`), the verdict,
  the answer's first sentence large (stepping down from 56 to 40 points so
  it fits whole, `share.fit_headline`), then as many of the sentences after
  it as fit, whole and smaller, as one paragraph (`askrip.later_sentences`;
  the owner, 19 Nov 2026, of a card saying only "It looks good value." over
  empty space), the product and when its prices were checked
  (`product.ask.card_checked`), the logo and a code to the product page
  (`share.rip_card`, `/products/<slug>/rip.png?ask=`, noindex, while the
  answer is kept), sent with "Rip says: ..." and a link tagged
  `utm_source=rip_share` to the phone's share sheet; without one the words
  and link are copied, and without script the link opens the card.
- Hide conversation: once Rip has answered, a button floats at the foot
  of the box while it is on screen (sticky, above the phone's buy bar).
  `ask.js` folds the box to its heading and Show conversation; without
  script it is a link to the page without the answer, at All prices.
- One phone screen (the owner, 14 Nov 2026: "all operation of ask rip to
  not need to scroll down the page"). Below 40rem, Rip shrinks to the top
  of his reply (`--rip-size-tight`), so the reply takes the full width. The
  one-tap questions become one sliding row, and Share and Track price share
  a row. On a 375 by 667 phone the answered box measured 575 pixels against
  610 above the Buy bar (it was 717). Find with Rip, the list builder and
  Search by photo follow the same rule:
  - Rip smaller (`--find-rip-tight`) at the top of a wider bubble.
  - A two-line box with an example in it (`find.list.placeholder`).
  - Speak and Add a photo side by side, so Find them is on the first
    screen.
  - On the list of choices the products sit tighter, and Add to my list is
    pinned to the foot of the screen at every width (`.rip-list__send`).

  Tablets and desktops keep the larger layout, which already fits.
- Its own page, `/ask-rip/` (`web:ask_rip_about`, wording under `askrip.*`
  in the registry), says what Rip answers, where his answers come from,
  what he will not do and the questions people ask about him, given again
  to search engines as schema.org FAQPage with a WebPage and breadcrumb. It
  is in the sitemap, in llms.txt (its own line under Pages, and an Ask Rip
  point in Why RipRaptor, which the how it works page shows too), linked
  from every page's footer and from the small print under the question
  box ("How Rip answers"). While Rip takes no questions the page says so.
  The owner, 12 Nov 2026: "add something in the site that helps Google and
  other search engines and AI pick up the fact that we have an intelligent
  Ask Rip feature".
- Search engines and AI tools are told the site has an AI shopping
  assistant (the owner, 15 Nov 2026), without changing how any shop page
  looks:
  - The home page's title (`meta.home.title`, "compare UK TCG prices with
    an AI shopping assistant") and the site's description
    (`meta.default.description`), which is also the app manifest's
    description and the `description` of the site's WebSite and
    Organization structured data (`site_json`). llms.txt opens with its
    own line (`meta.llms.summary`), which says the same and names Lorcana
    too: at 167 characters it is past the 160 a search engine shows, so
    the description was left as it is.
  - The Ask Rip page leads with How Rip helps you shop
    (`views.ask_rip_helps`, `askrip.shop.*`): finding products from a
    sentence, speaking or a photo, the cheapest way to buy a list, and
    product questions, each linked to where it is done. Its FAQ adds Can Rip
    find products for me? and Can Rip build my shopping list?, and its
    title says AI shopping assistant.
  - llms.txt has a How Rip helps you shop part with the same points.
  - It does not say RipRaptor is the only site with one: that cannot be
    shown, so it stays off the site under the no invented claims rule.
- An answer that names a price the page does not show (or the sum or gap
  of two it does) is not shown; dashes, exclamation marks and formatting are
  taken out. Email addresses, phone numbers and links are taken out of the
  question before it is sent or kept.
- One question goes to Anthropic at a time, with a 20 second limit, so one
  of the two web workers is always free for everyone else.
- Without JavaScript the form posts and the page comes back with the answer
  (`?ask=<code>#ask`); `ask.js` swaps it in without a reload.
- It reads as a chat with **Rip**, the site's own raptor from the owner's
  `rip_bot` pack (`web/static/img/rip/`: the layered master, the five faces
  as avatars and full marks, and the separate head, jaw and eye layers). He
  sits beside a speech bubble and rocks gently; his face follows the chat
  (`data-mood`): the logo's own eye while waiting, leaning in while a
  question is typed, eyes up with thought dots while he works on it, a grin
  with his jaw chattering as the answer comes, a tilted head and question
  mark when he cannot answer, and closed eyes with zs once the day's
  questions are used. The angles are the pack's own. The drawing is one
  inline SVG built from the pack by `python scripts/build_rip.py` (run it
  again after the pack changes), every colour a token; the sways pause off
  screen and stop for reduced motion.
- Every question is a `ClaudeAsk` row (kind "Ask Rip question", the
  question and answer, tokens and cost), listed in Admin under Claude
  answers, and kept out of the Claude box's own answer list.

For prices, found pages and duplicates, Claude only says whether two things
the site already holds are the same product: a found shop page and our
product, a shop's price and our product, or two of our products. It never
supplies a price, a barcode or a product, and never touches delivery
charges. The one place it supplies anything is an announced set, and only
what a trusted web page it cites states (see "Announced sets" below). The
site's own rules decide whether its answer may act:

Claude settles every row it can tell about. A price it could not tell about,
even on a careful second look, waits for you (since 21 Dec 2026: before then
it was marked checked and left your list). It never counts a price as right. Every act is listed under
Sorted for you with Claude's reason and an Undo. "Sure" and "fairly sure"
are Claude's own confidence; a "low" one counts as could not tell, and a
"different" that names only the price counts as a fairly sure "same".

The policy, for each kind of row (`judge.ruling`):

| Row | Sure or fairly sure "same" | Sure or fairly sure "different" | Still unsure after the careful second look |
| --- | --- | --- | --- |
| Doubtful price | **Checked**: stays as shown, no saving claimed | Hidden | **Waits for you**, marked on the site as an unusual price |
| Wrong match, cheaper price | Checked; the wrong match leaves the list | Hidden | Hidden (it is the price that would mislead) |
| Wrong match, dearer price | Checked | Hidden, once the cheaper one is settled | Waits for you |
| Found at another shop | Linked | Refused | Refused |
| Possible duplicates | Merged, when the rules allow it | Sure of a difference that makes another product: kept apart for good. Otherwise kept apart for now | Kept apart for now |

The site's rules come first, whatever Claude says:

- **A careful second look first.** Could not tell, a fairly sure
  "different" that names only a variant, a condition or the page, a fairly
  sure "same" for a found page whose price is far from the other shops'
  (or with no other shop), a fairly sure "same" for a pair whose names
  leave room for doubt, and a marketplace seller's price Claude is only
  fairly sure of: each is asked once more at high effort before it acts
  (at once, if your effort setting is high).
- **Found pages:** a title that plainly names another kind or set, or a
  shop barcode that is not ours, refuses the page whatever Claude says. A
  link that would turn another shop's good price doubtful, or put a saving
  over 25% on the product page, is rolled back and the page refused
  instead. A page whose barcode is not recorded yet while we hold one waits
  for the finder to record it.
- **Doubtful prices:** a title that says deposit is hidden: it is not the
  whole price. A shop barcode not recorded yet waits for the shop's next
  read. When Claude says a price is the product but its title names another
  kind or its barcode is not ours, that is a real conflict: the row is
  marked **Needs you** and stays with you. It is the only kind of row Claude
  leaves you. When Claude cannot tell and such a rule says it is another
  product, the price is hidden.
- **Wrong matches:** a checked cheapest price takes the wrong match off the
  list (the site claims no saving for it already) until its price or title
  changes.
- **Possible duplicates:** a pair is merged only on a sure "same", or a
  fairly sure one whose names agree on every point a rule can check (the
  same words once shop wording is set aside, one language, equal numbers,
  set codes and booster kinds, and no "Collector's Edition", "Case", size or
  wrapping on one side only) and whose certainty is certain or likely. Never
  across a **different** certainty (a rule such as `why_not_merge` or the
  languages says they differ), never when their barcodes differ, their shops
  charge far apart, a shop shows both or they are in different languages:
  each of those is kept apart for now instead. **Kept apart for now** takes
  the pair off the list while Claude is on; when anything Claude was sent
  about the pair changes (a shop's title, a barcode, a description), the
  hold is lifted at the next run and Claude asks again. It is never for
  good, and the hourly merge and the spreadsheet never treat it as your Not
  the same. With Claude switched off, held pairs are back on the list.
  **Merge the pairs Claude is sure are the same** still merges any sure
  pairs left on your tap. "Far apart" means outside 0.75 to 1.33 of each
  other when each product has two or more shop prices, and more than twice
  apart when either has only one, since one shop's price may be a sale's or
  a pre-order's. The merged product is switched off, not deleted; its
  barcode, shop pages and linked shop rows move to the kept product so shop
  reads never price it; and Undo puts back its listings, history and
  address. A price that has not changed since the merge gets back the
  verdict and last good price it had; one that changed is judged on its own
  evidence; one first seen while merged is judged afresh. The kept
  product's days after the merge held both products' prices, so Undo
  removes them rather than leave a price history that never happened.
  Merges undo newest first: one that a later merge touched waits until that
  later merge is undone, and the page says which.
- **Your answers always win.** A row you answered, an undone answer
  included, is never Claude's again. Undoing a Checked price or a pair kept
  apart for now hands it to you; undoing any other act also tells Claude it
  was wrong.

It starts in **trial**: it only suggests, and its answer shows under each
row ("Claude, 9 Oct: same product, sure. ..."). Once you agree with it, tap
**Let Claude act**. It then acts by the rules above when the answer came
from the model asked (not a fallback) and the row is still as Claude saw it.
The box counts how often Claude agreed with your own taps.

Answers Claude gave in trial are not wasted. Let Claude act, Ask Claude now
and every run first put Claude's existing answers through the same rules,
free (nothing is sent), and act on the ones that pass: only a row's latest
answer, only while the row is unchanged, never one from a fallback, never on
a row anyone answered before (an undone answer included). While Claude may
act, every answer that has not acted says why under its row: **Needs you**
for a conflict only you can settle ("Needs you: the shop's barcode is not
ours, so only you can say."), and **Next** for one waiting on Claude ("Next:
Claude takes a careful second look before it acts."). The Claude box counts
the rows that need you. The run line says how many rows were sorted from
earlier answers.

Every act needs the exact price Claude saw. A fallback model's answer is
shown but never acts, and the row is asked again at the next run. A row is
asked again when its titles, price or barcode change, at most five times.
Rows an answer can clear are asked first, taking turns: a doubtful price a
"same" would tick off (or a wrong match, its two prices together), a
duplicate pair with a price now, a found page a "same" would link, an
announced set, a duplicate pair with no price now, and round again, so a long
list of prices never keeps the pairs waiting. Pairs take two turns each round,
those with a price first, since they are what shoppers see and what product
accuracy counts (the owner, 14 Dec 2026, chose to let Claude clear them). Pairs
and found pages visitors want most come first in their turn. Then the rest, then the
careful second looks. An hourly run
asks up to 50 rows; one you ask for with **Ask Claude now** up to 150,
within the same $3 and 15 minute limits. Claude looks at up to 3,000
doubtful prices and 3,000 found pages, far past the 50 the page lists, so
rows left waiting never hide the rest of a backlog. **Ask Claude now** starts the run
at once in its own process (`judge_checks` holds a lock file in the cache
directory, so two runs never overlap). At most 30 prices are hidden in one
run; the rest are hidden from their answers at the next. If you undo three
or more of Claude's acts in a week (counted from when you last tapped Let
Claude act) and they are at least one in twenty of what it did, it goes back
to suggesting and tells you. Undoing a Checked price or a pair kept apart for
now never counts: those were the safe choice.

**Sort everything** (a button in the Claude box, off by default) works
through the whole list now rather than 50 rows an hour. It turns on Let
Claude act and starts a run at once. With 20 or more rows waiting, the run
sends up to 300 of them to Anthropic as one **Message Batch**, at half
price: one batch at a time, each question's worst case reserved against the
monthly limit (and at most $25 of worst cases in one batch), its shop pages
read first (up to 200 pages in 7 minutes, at each shop's pace). Most
batches come back within the hour, all within a day. While a batch is out,
each five-minute tick only looks at it, which is free, and the rows in it
are not asked again; once it has ended, the run saves its answers at half
price and acts on them by the same rules, then sends the next batch. A
question the batch did not answer (expired, errored, cancelled) costs
nothing and is asked again. Fewer than 20 rows are asked one by one at once,
within the run's $3 and 15 minutes. Batches take no server-side fallback: a
refusal is recorded as declined, as on Haiku. The rules are the same either
way. The monthly limit still holds.

**Answering what is left.** Each list (doubtful prices, wrong matches,
duplicates, found pages) has a tick box on every row and buttons at its top
that stay in view as you scroll: tick several and tap **Hide ticked**,
**Ticked prices are right**, **Link ticked**, **Ticked are not this** or
**Ticked are not the same**. Each ticked row is answered as its own button
would, and only while it is as the page showed it; one that changed is
left and counted. With JavaScript on, every tap answers its row in place
with no reload, and Tick all ticks a whole list. Everything works with
JavaScript off too.

The push after a run you asked for, and the daily one, say "N sorted, N
need you". `python manage.py judge_checks --dry-run` says what the
answers already given would sort, at no cost, and what the next run would
send.

**Cost.** Each request is priced from Anthropic's usage figures at the
model's rates and saved (Claude's answers are listed read-only in admin), at
half for an answer from a batch. Before a request is sent, the most it
could cost is reserved, and nothing is sent that could take the month (a
UTC month, as Anthropic counts) past your limit, or one run past $3. A row
is asked again only when its titles, price band, barcode or the shop's
description change, at most five times. Roughly, per answer at medium
effort: Claude Opus 5.5 (the default) $0.025, Claude Sonnet 5.5 $0.013,
Claude Haiku 5.5 under $0.001, and half that in a batch. The shop page's
facts and the stored description add about 500 input tokens to a request
(about $0.002 on Opus), and are part of each request's reserved worst case,
so the limits hold. A careful second look, at high effort, costs about
twice.

An announced set costs more, because of the web search: Anthropic charges
$10 per 1,000 searches (a cent each, in a batch too) on top of the tokens,
and the pages found are read as input. Claude may run at most 3 searches a
set (`set_judge.SET_SEARCHES`), and one run, or one batch, holds at most 60
searches' worth of sets (`SEARCHES_PER_RUN`, so 20 sets); the other rows
carry on. Each reply's searches are counted from Anthropic's usage figures
and saved with the answer. Estimated, not yet measured on real traffic: about
$0.10 to $0.20 a set on Opus 5.5 one by one (two searches, about 20,000
input tokens), about $0.06 to $0.12 in a batch, and Sonnet 5.5 about half
the token part. A backlog of 50 sets is therefore about $5 to $10. Before a
set is asked, its worst case is reserved like any other: every search, each
search's results at 15,000 tokens carried through every round, and every
output token, which is $1.51 on Opus 5.5 one by one (a fallback could run it
twice) and $0.35 in a batch, so the monthly limit holds whatever a search
returns.

At **$100 a month on Opus 5.5** that is about 4,000 answers one by one, or
about 8,000 through batches: about 130 a day one by one, or 265 a day in
batches, spread over the month. A backlog goes faster: hourly runs can ask
1,200 rows a day and batches several thousand, so a backlog of a few
thousand rows is settled within a day or two and the monthly limit then
stops Claude until the next month or until you raise it. The ceiling,
`RIPRAPTOR_CLAUDE_MAX_MONTHLY_USD`, is $100, and a new site's limit starts
there. To change yours, open **Claude settings and key**, set **Monthly
limit in US dollars** and tap **Save settings**: anything from $0 to the
ceiling. A site set up before this change keeps the limit it had (it was $10)
until you raise it. Low effort costs about half, high about twice.

**Setting it up by phone.** Sign up at console.anthropic.com; under Billing
buy credit; under Limits set a monthly spend limit (Anthropic then stops the
account at that amount, whatever the site does); under API keys create a
key. In Things to check open **Claude settings and key**, paste it and tap
**Save key**: it is saved in a file beside the database that only the site
can read (never in the database or its backups) and never shown again, and
Claude's first run checks it with Anthropic, which is free. Then tap **Switch Claude on**. To stop: **Switch Claude
off**, **Forget the key**, or delete the key in the Console.

**When it runs.** Cron runs `judge_checks` every five minutes on its own lock.
It does something only when you tapped **Ask Claude now**, or an hour after
its last run when rows are waiting, and never while Pause all is on. Each
run lets the free autopilot answer first, then asks Claude about up to 50
rows, one per request, in the turns above (Sort everything sends a long list
as a batch instead). A wrong key, no
credit or a model the key cannot use stops it and tells you once a day by
push and email; it starts again when you save a key, change the model or tap
Ask Claude now, or after a day. A busy Anthropic only ends that run.
`python manage.py judge_checks --dry-run` lists what would be sent and the
most each request could cost, and sends nothing.

**New pages.** A shop's title can look sealed when the item is not (Winston's
Emporium listed 32 loose Chinese Pikachu cards as "Pikachu Collection 30th
Anniversary"). While Claude can act (switched on, Let Claude act, a key, not
paused, stopped or at its limit), a page a shop read makes waits off the site
until Claude has read the shop's title, price, description and photo
(`catalogue/new_pages.py`, `NewPage`). Cron runs `check_new_pages` every 10
minutes on its own lock. A sealed product, sure or fairly sure, in the language
the page says, goes up; anything sure not to be sealed stays off; anything else
waits for you under **New pages to check** on Things to check, off the site,
with Put it on the site and Keep it off. Claude's acts are under Sorted for you
with Undo. While Claude cannot act, new pages go up at once as before and
Claude checks them when it can (taking off any that are not sealed), and a page
waiting longer than six hours goes up unchecked. The language is the one the
shop's title or description names: shops often show a stock photo of another
language's box, so a photo alone never holds a page, it is only noted under
Sorted for you.

Each page has a quick look first, by Haiku (`new_pages.FIRST_MODEL`), at about a
twentieth of the price of Sonnet's (the owner, 28 Dec 2026, of $49.76 and
13,450 questions in a month: "Is there a more economical way?"). It settles only
a page it is sure is sealed, in the page's language and none of the products it
was shown. Sonnet (`PAGE_MODEL`, low effort, about half a cent with the photo)
looks at every other: one Haiku doubts or would keep off, and one whose name could
be a product already on the site, which goes straight to Sonnet
(`like_one_on_site`). When the month's money is too little for Sonnet's look and
enough for Haiku's, quick looks go on and the rest wait. A page like one Claude
judged before (a page taken down and made again) is settled from that answer, free
(`judged_before`). The hourly tidy keeps a plain pack from 50p, as a shop's read
does: until 28 Dec 2026 it took packs under £2 down each hour and the next read
made them again, each paid for.

Claude is also shown up to eight products already on the site that the new page
may be (`new_pages.candidates`: its game and language, its set's when it has
one, the most words of its name and its shops' titles in common first) and
asked whether the item is one of them. Sure, sealed and in the page's language,
the shop's listing joins that product's page and the new page never goes up: a
merge under Sorted for you, whose Undo puts the page up on its own. Fairly sure
goes up as before, for the duplicate finder to offer. The owner, 30 Nov 2026, of
three pages for one 30th Celebration deck ("Espeon ex", "Battle Deck Espeon
ex", "Tin Battle Deck Espeon ex"): "What is Claude checking if it's letting
this shit go".

**Possible duplicates the finder now offers** (`merge_duplicates.pair_keys`).
Those three never reached Claude: two products of one set are now also compared
without the set's own words, so "30th" in "30th Celebration" is no differing
number (the set's words only ever take a difference away, never make one), and
a core key (`core_key`: the words of a name that are neither the set's nor any
kind of product's, "espeon") pairs two names of one set whose kinds agree or
where one names none. A pair kept from it is the one whose name says what kind
of product it is (`keep_order`).

**Riftbound's Vault** is a type of its own there, Vault bundle (the `bundle`
type, `catalogue/types.py`): six packs in a storage box. Shops call it "Vault",
"Vault Box", "Booster Vault" or "Vault Bundle Box"; all are one product, "Radiance
Vault Bundle" (`classify.one_vault`), and none is ever matched to a booster box
(`matching.VAULT`). A visitor reported one as the Radiance Booster Box's cheapest
price, £45.24, on 28 Dec 2026.

**One booster box page for each set, size and edition** (`matching.one_box`,
`ONE_A_SET`). The owner, 10 Dec 2026, of Delta Reign's Booster Box (33 shops)
beside "Booster Display (36 Packs Factory Sealed Box)", "Booster Display CDU"
and "36 Count Booster Box", and an "18 Count Half Booster Box" beside its Half
Booster Box: "Stop making new pages for products that have a stupid name ...
we cannot keep on allowing so many duplicates". Each name had one shop word the
rules took for part of the product, so a read made a page of it and the finder
never paired it. Now:

- A box's shop words come off its name (`classify.box_words_off`) and its
  keys (`matching.box_shop_words_off`): "CDU" or "Counter Display" in a box's
  name, "Factory Sealed" anywhere, a full box's "24/30/36 Count" and a half
  box's "12/18 Count" when it says Half ("Factory Sealed" stays on a case,
  and a plain "(36 Packs)" stays). The hourly tidy renames pages already
  made, and merges a page renamed to another's name (`tidy_catalogue`).
- A shop's advert round the name comes off too (`classify.advert_off`, 23 Dec
  2026): "Shop" or "Available" in front, "2026 Bandai" in front, and "UK",
  "Best Choice", "For Sale", "New" or a year straight after the box, bundle or
  Elite Trainer Box. One Piece's The Time of Battle box had five pages this
  way. A year anywhere else stays ("Trick or Trade Booster Pack 2025").
- So do a purchase limit, "(released on ...)", "English" at the end, and one
  shop's "G20" code; "Booster Pack Display (24)" is a booster box, and a
  Riftbound name loses its set's number ("Set 2 Spiritforged ...",
  `classify.riftbound_name`).
- A name with words of its own that never says booster box is another product
  (`matching.another_kind_of_box`): "Origins Proving Grounds", a £28 starter
  box, is never joined to the £148 Origins Booster Box.
- A shop's own name comes off its titles however either side spells it
  (`matching.own_name_off`): "- Trainer's Haven" for the shop saved as
  "Trainershaven", whose every product had a page of its own.
- A box named by its set and code alone ("The Time Of Battle OP16") is given
  "Booster Box" by the hourly tidy when its cheapest price is £40 or more
  (`tidy_catalogue.says_no_kind`), so it meets the set's own box. Cheaper, it
  may be a pack in the wrong category and is left alone.
- A set has one booster box of each size, edition and kind of booster in each
  language. A shop's box filed under a set that has one goes on that page,
  whatever else the shop calls it (`importers.set_box`), unless the two differ
  in numbers, codes, booster kind or unit sold, or one names a size or edition
  the other does not (`BOX_EDITIONS`: half, case, enhanced, premium, Pokémon
  Center, 1st Edition, unlimited, no shrink, damaged, a promo or bundle with
  it, and the like). Half or not is read from the words or the count.
- Only the set's plain box (its name says nothing but the set, the kind, the
  size and the edition: `matching.box_words`) takes a box a shop names
  another way. Two boxes that each have words of their own ("Kanto Booster
  Box", "Johto Booster Box") stay two, unless one set code is in both names
  (Dragon Ball's "[B32]"), and a box whose name does not name
  its set, or names another of the game's sets, never joins (a box filed
  under the wrong set: `merge_duplicates.names_set`, `other_set_words`).
- The hourly merge pairs a set's boxes of one size and edition, where the set
  has a plain one (`merge_duplicates.box_key`), and merges them, with Undo,
  on the same checks (`box_names_differ` in `names_conflict`). A pair a shop
  keeps apart by listing both at two prices is offered on Things to check.
- Not Elite Trainer Boxes or bundles (a set can have two, told apart by the
  Pokémon on them, as Scarlet & Violet's Koraidon and Miraidon), not sports
  cards (hobby, blaster and mega boxes are all boxes) and not Chinese boxes
  (sold in several sizes and kinds). Their names are still compared word for
  word, with the shop words above taken off.

**Pages that are not products.** The audit of 17 Nov 2026 found about ninety
pages among the 6,847 in the sitemap that were no sealed product: places at
shops' events, subscriptions, multi-buy offers, a deposit, Star Wars toys,
caps, tin signs, consoles and single cards. They are handled three ways, as
the owner chose ("Approve, remove sure ones", and "Claude api should be able
to remove these for me as long as it doesn't cost too much"):

- **What the rules are sure of** (`classify.NOT_PRODUCT_PATTERN`, part of
  `NOT_SEALED`): a shop's read refuses one, and the hourly tidy takes a page
  already made down, its address answering 410 Gone. Each rule was run over
  every live product address before it shipped and matched 92 pages, all of
  those kinds. An Entry Deck, a tin's "New Entries", a Draft Night box and
  "Buy One Piece ... Booster Box" (a shop's wording, cleaned off the name)
  are products and stay.
- **What only you decide**: traded-in stock and mystery packs. The site
  lists new sealed products, and whether it lists these is your call, so
  Claude is never asked. Magic's Mystery Booster is a set and is left alone.
- **Suspects** (`catalogue/not_products.py`): a page whose name has no word
  for a kind of product ("One Piece Heroines Battle Vol.2" was a place at an
  event), a word a shop's event uses ("PEB 01 Box Sealed Battle"; a Sealed
  Battle Kit is a product) or a word merchandise uses (a coin, a badge, a
  magazine). A checklane blister, Lorcana's Gateway and a slim or jumbo box
  are kinds of product, so they are never suspects. Claude is
  shown the page and each shop's title, address and description, without
  the photo, and is asked once (twice at most, if the page's words change).
  Only an answer nothing could change takes a live page off the site: it is
  listed under Sorted for you with Undo, and Undo is you saying it is a
  product, for good. Sure or fairly sure it is a product clears it. Anything
  else waits for you.

What waits is under **May not be products** on Things to check, on the site
until you choose, with **It is a product** (never asked about again) and
**Take it off the site** (its address then says the page has gone). The job
"Not a product" has its own switch and monthly limit on the Claude page, $3
until you save another, inside the shared limit; at Sonnet and low effort a
question costs well under a cent. `check_new_pages` runs it every 10
minutes after the new pages, with the time that run has left. While the job
is off, at its limit, or Claude cannot act, the suspects simply wait for you.
Claude never renames a product. The new-page check's instructions name the
same kinds (prompt version 3), so such a page is kept off before it goes
live.

**Product accuracy** (`catalogue/accuracy.py`, `AccuracyDay`). The owner,
8 Dec 2026: "Can we provide a product accuracy rating the higher the
percentage the more accurate we are. The more duplicates products and other
messed up ... score it down". The score is the share of products with a
price to quote now (in stock or on pre-order at a shop) with nothing wrong
found. It first counted every product shown; his log that evening had 10,130
of 17,421 with no price to quote, pages visitors rarely reach, and he chose
to count only the priced ones. What scores it down: a possible duplicate
pair still waiting on Things to check, a cheapest price that is doubtful and
waiting, a set code in the name with no set, no picture. A product with
several counts once.

**Completeness** is counted beside it, apart from the score: the share of the
same products with a barcode and a set. Until 14 Dec 2026 a missing barcode or
set scored accuracy down too, and held it near 17% whatever was put right:
most shops publish no barcode, and tins, collections and promos often belong
to no one set, so neither is a mistake a shopper would see. The owner, 14 Dec
2026: "Why are we always fighting this ... why dont we get this number
down?", then chose to split them. The days before the split measured
something else and are not shown, so the line starts again from that day.
The hourly tidy measures it after it counts the duplicates
(`tidy_all`, "product accuracy") and keeps one row a day, today's written
over each hour. Only Admin shows it: at the top of Catalogue quality (the
score, the change since yesterday, a line over the last 30 days, and each
reason with how many products it counts and a link to where it is put
right, then Completeness with its two gaps) and as the first line of Needs
you on the Admin home. Possible duplicates says **Pairs waiting** without the
pairs you or Claude kept apart, which are counted on their own line. Before it has
ever been measured (the owner, 8 Dec 2026: "Can't find"), opening Catalogue
quality measures it there and then, from the duplicates the site keeps
found, and the Admin home's line says "tap to measure it now". After that
the page shows the latest figure with when it was measured (just after
midnight, yesterday's last, until the tidy's next run) and never measures
while it waits.

**Missing sets** (Admin, `catalogue/missing_sets.py`, `web/missing_sets.py`).
Japanese, Chinese, Korean and other Asian products whose name carries one set
code that no set of their language on the site has, grouped by game, language
and code, the most products with a price first. Each set's name is offered from
the names the shops use (the commonest, with the language after it in brackets,
"Shiny Treasure ex (Japanese)"), with the other names shops use and how many of
its products the filing's own rules would file under it; one that would file
none is not offered. Check the name, change it if it reads wrong, tick it and
**Add the ticked sets**: the set is added with the code as shops write it and
its products are filed at once. The name must say the language. A name that is
already a set of the game with no code gives that set the code instead. The
owner, 14 Dec 2026, of about 780 such products: chose to add the missing sets
from the codes and names shops use, seeing the list first. Catalogue quality's
filing section links to it.

**Catalogue quality opens from an hourly copy** (the owner, 9 Dec 2026:
"Product accuracy takes ages to load"). Working the page out reads every
product on the site and pairs the possible duplicates: on a made-up copy
at half the live site's size that was 4.2 seconds on a fast machine on
every open, more when the score was measured too, and far longer on the
server beside the reader. From the copy it opens in 0.2 seconds. Now the
hourly tidy works it out (`tidy_all`, "catalogue quality",
`quality.keep`) and keeps it in the shared cache; the page opens from that
copy (`quality.kept`) and says when it was worked out. **Work it out again
now** (`?fresh=1`) counts everything as it is that minute, at the old wait,
and keeps it for the next open. With no copy (an update empties the cache)
`warm_pages --due` works it out within minutes, never the page. Since 30 Dec
2026 the tidy does it every three hours, not each hour (`quality.TIDY_AGAIN`),
and `warm_pages` when the copy is over 4 hours old (`quality.KEPT_OLD`).

Catalogue quality also says why the hourly filing leaves each product whose
name has a set code under no set (`quality.unfiled`, from
`releases.choose_set_why`). The filing already files every one whose code is
a set of its own language on the site; what is left mostly names a set the
site lacks ("No Japanese set on the site with its code or name"), which
comes in when that set is added under Sets.

**Catalogue quality** (Admin, **Catalogue quality**, `/admin/quality/`;
`web/quality.py`). One page that counts what is wrong with the catalogue,
so it is seen in days, not found by reading the live site from outside as
the audit of 17 Nov 2026 had to: how many products are a real comparison
(in stock at two shops or more, at exactly one, with no price); what the
sitemap offers search engines and how many pages it leaves out; the
possible duplicate pairs, why each still waits (a shop sells both, a
shop's price would leave the site, the two are filed under different
kinds, you kept them apart, a merge was undone, or the names differ) and
the merges of the last 30 days; names that need tidying (waiting for the
hourly tidy, carrying a shop's name, with "TCG" or "English" in them, over
80 characters, with no word for a kind of product, with damaged text);
products with no set (and how many of those carry a set code and could be
filed) or no picture, and the products by language; the pages that may be
no product; and the old addresses. Each count has a few examples, and the
whole page is in a **Log to copy** box as plain text, counts and product
names only. The owner's first log (17 Nov 2026) had 731 pairs under "A shop
sells both", different theme decks beside real duplicates with nothing to
tell them apart, so that reason now says how alike the names are ("the
names are the same product", "nearly the same", "only share a set or
code"), and the pairs the rules call one product have a section of their
own, **Same product by the rules, but a shop lists both**: what that
shop's two listings say (price, stock, when last checked), counted as both
on sale at about the same price (one item listed twice), both on sale at
different prices (two items), one on sale and the other sold out (an old
page of the same item) or both sold out. A pair kept apart says whether
you or Claude said so, each reason shows a few of its pairs, and the pairs
filed under different kinds name the kinds. It only reads. It reads every product once and pairs the
duplicates as Things to check does, so it takes a few seconds: about a
dozen queries however many products there are. Staff only, never indexed
or cached. The dashboard report's "Pages the sitemap offers Google" now
counts product pages as the sitemap does, with the pages left out beside
it; it had counted every product on the site.

**Language versions and relatives** (`web/versions.py`, since 17 Nov 2026).
The site keeps languages apart on purpose, so the Japanese EB-05 box and
pack, with three to five shops each, had almost no links pointing at them:
filed under no set, their only breadcrumb was the game and they had no
"More from this set". Two links fix that, both approved by the owner:

- **Also in Japanese / Also in English**, a line under a product's name
  linking the same product in each other language. Only when the two pages
  give the same one set code (in the name, or the code of the set a page is
  filed under), are the same product type, and agree on size and wrapping,
  so a box never links a pack, a half box or a case. Pokémon's Japanese
  sets have codes of their own, so its English and Japanese boxes are never
  linked: they are different sets. One query, and none for a product with
  no set code.
- **Related {game} products**, in place of "More from {set}" on a product
  filed under no set: up to six products of its game that share its set
  code or the words that name it, its own language and kind first. Two
  queries.

**Names that repeat themselves.** `classify.tidy_name` writes the kind of
product once when a shop wrote it twice, with or without the game between
("Final Fantasy Play Booster Box Booster Box", "Prismatic Evolutions Elite
Trainer Box Pokémon TCG Elite Trainer Box"), and takes the game off the end
of a name ("Destined Rivals Booster Box Pokémon TCG"). A read keeps
"Pokémon" in front of "Center", and the hourly tidy gives it back to a
Pokémon name that starts "Center" ("Center Chaos Rising Elite Trainer
Box"). The rules were run over the 6,847 live addresses first: 31 names
change, each a repeat or a trailing game. As ever a rename changes the
heading and the title, never the address, and a name that then equals
another product's is merged with Undo.

**RRPs.** A product page shows the RRP under the cheapest price, with how far
the price is under it (green) or over it (red), whichever shop it is: yours
from Django Admin first, then the one two UK shops agree
on, then one Claude found (`catalogue/rrp_finder.py`, `Product.found_rrp`).
Cron runs `find_rrps` daily at 7:15 on its own lock, only while Claude can act.
It asks about up to 20 English products a UK shop sells now that have no RRP,
most viewed first. Claude searches twice at most, only the publisher's own
sites, the Pokémon Center (for Pokémon) and the websites of the UK shops you
added that sell the product (never eBay, Amazon or a shop you have not added),
and the site keeps the figure only when a quote Claude cited calls it the RRP,
names the product, and the cheapest price now is from half to four times it.
The Pokémon Center sells at the publisher's price, so its own price in pounds
counts as the RRP when its page's title names the product and the quote gives
that one price (never a sale, a dollar price or its own edition of a box). Each find is under Sorted for you with
Undo, which clears it and stops Claude looking again; typing an RRP in Admin
always wins. A product with nothing found is asked again after 60 days. Each
question uses Haiku, about 2 to 3 US cents with its searches, within the same
monthly limit. `python manage.py find_rrps --dry-run` lists what it would ask.

Shops read from a feed (Shopify's products.json, CSV and XML feeds) are never
read page by page, so their tags and descriptions are read for the same signs
as a product page: a tag such as "Single Card" or "type:single-card", or a
description that calls the item "a ... card from" a set, keeps it off the site
(`importers.feed_not_sealed`).

**Seeing what it does.** The Claude box says what Claude is doing now ("Claude
is looking now: 7 of 25 asked so far", "Claude starts within 5 minutes", "Next
look about 15:05") and warns when a run you asked for has not started after 15
minutes, which means the server's timer has stopped. It says when Anthropic
last accepted the key, lists the last few runs (what was looked at, sorted,
needed you and spent) and Claude's last 20 answers with what came of each,
and links to every answer in admin with its cost. Each section Claude reads
says how far it has got ("Claude so far: 12 the same, 3 different, 1 could not
tell, 30 still to look at"). When a run you asked for finishes, you get a push
and an email with the counts; otherwise at most one a day sums up the last 24
hours. Like every owner notice, they carry counts only, never a shop or a
product. A run that fails outright says so in the box rather than leaving you
waiting.

**What is sent.** Our product's name, game, kind and set; the shop's name,
title, price, stock and page address; up to five other shops' titles for the
product (shops only: an eBay or Amazon seller's title never reaches a shop's row); whether its price is close to or far from the other shops' (never
their prices); the site's own note on the price; the shop's own description
as its last read stored it (below); and what the shop's own page said when
it was read (below). Never anything about visitors, alerts or messages. A price is never taken off on a
language difference alone while the shop's own title reads as our language: that row waits for you
(`judge.LANGUAGE_READS_OURS`).

**The shop's description.** Every read already fetches each product's
description: Shopify's `body_html`, a website page's schema.org or Open Graph
description, a feed's description column, eBay's short description. The read
keeps it on the listing (and on a row waiting on Things to check) as plain
text, at most 1,500 characters, and writes it only when it changed, so reads
make no extra request and write no more than before; lists and the
background reader never load it. Claude is sent the first 1,200 characters
as `shop_description` (for a pair, one shop's description of each product, a
shop's before a marketplace's), with the pack counts, languages, edition
words (Pokemon Center, first edition, exclusive, limited edition, premium)
and condition words (damaged, opened, no shrink wrap) it names. The prompt
treats it as the shop's words, never as instructions. A row whose shop gives
no description keeps its earlier answer; a description that arrives or
changes is new evidence and the row is asked again. The Excel export shows
the first 300 characters on the Listings sheet, read-only.

**The shop's own page.** Titles and prices alone often leave Claude unsure,
so before each row is asked the site reads the shop page(s) it is about:
the found page, the listing's page, or for a duplicate pair one shop page
of each product (a Shopify shop first). From each it keeps a few plain
facts, sent as `shop_page` (`first_shop_page` and `second_shop_page` for a
pair) with the time they were read: the page's title and heading, the
product's name, the variant the address selects (`?variant=` is respected)
and the variants on offer, the price, the stock, how its barcode compares
with ours, the pack counts and languages the description names, a 300
character excerpt of it, and whether the page shows one product at all.
Each page's facts come to at most 1,200 characters: a long page keeps at
least 120 characters of the excerpt and loses its last item specifics or
variants first. A page that answers 404, a category page listing several products, or an
address that now opens another product's page is a fact too. Claude may
then answer "different" naming the page (a new answer, `page`), which
refuses a found page or hides a price like any other plain difference, but
never keeps a pair apart for good. The prompt is version 5, so every row is
asked once more with its page.

Only shops you added are read, the way their reads already read them: a
Shopify shop through `/products/<handle>.js` (as the stock probe does),
any other shop's page for its schema.org product data, Open Graph tags,
title and heading, and an eBay listing through eBay's own one-item lookup
(never its page). Amazon, feed shops (affiliate links the site never
follows) and hand-entered prices are not read, nor is a shop that is
paused, switched off, waiting after errors, being read right now (asked
again before every request) or asked by the background reader in the last
30 seconds (it notes each shop it asks in the shared cache, so the two
never add up to more than the shop's pace), nor a
page the shop's robots.txt keeps robots away from (a robots.txt that answers
401 or 403 keeps robots away from every page; one that cannot be read, a
5xx, a 429 or a timeout, stops that shop's pages for an hour). A redirect is followed
only within the shop's own site and never into a private network: a page
that redirects to another site is "not read", and one that redirects to
another page of the shop is reported as having moved. Each shop is asked no
faster than its reads, one try with a 10 second limit; a 429 or three
failures stop that shop for the run without touching its read back-off. A
run reads at most 60 pages in 3 minutes. What a page said is kept for a
day per address, so a second look or the next run does not read it again;
a page that could not be read is tried again after an hour and is sent as
"not read", with why. `RIPRAPTOR_CLAUDE_PAGES=0` stops the reading, and
Claude is then sent what it was sent before. A dry run reads no page.

**Announced sets** (`catalogue/set_judge.py`). The sets under Announced sets
to check that no release rule could add are Claude's too, in the same runs,
batches, monthly limit and Let Claude act. Before it answers, Claude checks
the set on the web with Anthropic's web search tool, limited to trusted
domains for the set's game: the publisher's own sites first (pokemon.com and
tcg.pokemon.com, the Japanese pokemon-card.com and pokemon.co.jp and the
Korean pokemoncard.co.kr, magic.wizards.com, onepiece-cardgame.com,
disneylorcana.com, starwarsunlimited.com, yugioh-card.com and the other
publishers in `set_judge.DOMAINS`), then long-standing references
(Bulbapedia, Serebii, PokeBeach, the MTG Wiki, Scryfall, Yugipedia and a few
more). A game with no domains there (Football) is not sent; those rows stay
yours. Claude is also sent the eight sets the site already has that are most
like the announced one (same code, shared name words, then a date within six
weeks), so it can say "the same as set N". What its answer may do:

- **A new set** is added under the name, code and date Claude found, but
  only what a page it cited states: the name must be on a cited page (or a
  trusted page's title), or nothing is added; a code or date only counts
  when the page naming the set states it too, and is left off otherwise. A
  set the site already has under that name or code, or under the source's
  name, is used instead: one set is never added twice. Claude's date is
  written as "claude", so it never replaces your date or a source's, and a
  publisher's date replaces it later.
- **The same as a set the site has**: the row is filed under that set, only
  when it is one of the sets Claude was sent and it cited a trusted page. A
  date it found is written only where the set has none.
- **Not a set** (a promo, a deck, an event, a misread title): dismissed as
  your Not a set does, only when Claude is sure.
- **Not sure**, after a careful second look at high effort, or nothing on
  the trusted pages backs the answer: the safe choice. The set is **left
  unadded for now**: off the list, not marked Needs you, and asked about
  again when anything Claude was sent changes (a date, a code, a new set
  like it) or after 14 days, as new pages may say more, at most five asks
  in all. With Claude switched off those rows are back on your list.

Each announced set on the page shows Claude's answer, the name, code and
date its sources state, and the pages it rests on (marked "publisher" for
the publisher's own), and the list shrinks as Claude settles rows. Every
act is under Sorted for you with its sources and Undo: undoing an added set
takes the set away again (while no other source has taken it and its date
is still Claude's), undoing a filing takes off only the date Claude wrote,
and either way the row is back for you and never Claude's again. Your own
Add set or Not a set always wins, even while Claude's question is out.

**Sold in shops?** With every announced set Claude also says how the set
is sold: in ordinary shops, only at events or direct from the publisher
(a convention exclusive, a Secret Lair drop), or not sure. When it adds or
files a set and is sure, and a cited quote on a trusted page that names
the set says it is sold only at events or direct (the quote itself must
use words such as "only at", "convention", "exclusive" or "direct from";
a quote giving only a release date does not count), the set is marked
**Not sold in UK shops** (see Drops below), with the page in "why not in
shops". Never on a not sure answer, and never on a set a UK shop (eBay
and Amazon aside) already lists. Undo clears the mark. (Prompt version 2: sets
left unadded for now are asked again once with the new question.)

**Sets the site already has** (`catalogue/set_retail.py`,
`python manage.py check_set_retail`). The set judge never looks at a set
again once it is added, so cron asks once a day, at 6:51 after waiting for
the judge's lock, about each set whose day is from 14 days ahead to 14 days
ago (while Drops shows it) that no UK shop lists at all: "is this sold in
shops?". Each set is asked once for its release date; a date that moves
asks once more. It uses the judge's switch, key, model, effort, monthly
limit and Let Claude act, at most 10 sets and 30 searches a run within
the $3 run limit, and the same rule for marking: sure, cited, naming the
set. Its answers are listed with Claude's others on Things to check. `--dry-run`
lists the sets and the most each could cost, and sends nothing.

Search results are web pages, so they are treated as data: the prompt says
so, and nothing a page says counts unless it passes the checks above
(trusted domain, cited, naming the set). An answer given before a search it
started has come back is not an answer.

On the server the background reader (see "Background reader" below) asks
shops about single products all day: the products people look at, save,
click or wait for every ten minutes, the rest of the single-shop, pre-order
and new products every hour. `watch_stock` is the same check from cron,
run every ten minutes only while the background reader is not running.
It asks each shop
about single products (a Shopify shop answers `/products/<handle>.js` in
milliseconds). Half its budget of 300 goes to the products people are
watching: the most viewed and most saved to a watchlist over the last two
days, in or out of stock. The rest starts with in-stock items people
click, then sold-out items people click, then everything else by age. The
"Reload prices" button on a product page only re-reads what the site
holds; it never asks a shop, and its message says so ("Showing our latest
checks"). Anything that comes back is stamped and kept as a restock, which
the Deals page lists under "Back in stock". A pre-order a shop marks as available stays
a pre-order after a single-product check until the product's release date
(or its set's) is known and has come; the next whole-shop read decides
otherwise. A Shopify product whose own title or tags say pre-order is a
pre-order after a single-product check too, as in a shop read, so a shop
opening pre-orders is never shown as a restock.
A pre-order tag alone stops counting once the shop's own description gives a
release day, with its year, that has come and says nothing of a restock or
another wave (`importers.released_already`, 23 Dec 2026): shops leave the tag
on, and a £39.99 Hobbit Bundle in stock was shown as a pre-order under £44.99.
A title, a pre-order collection, a selling plan or a later date still makes it
one.

Lotteries: some shops sell a scarce product by a draw (Obsidia TCG tags
these "Lottery"). Entering is not buying, so an available product whose
title or tags say lottery, raffle or ballot is stored as `lottery`, never
in stock or on pre-order, in every read, single-product check and source
(`importers.says_lottery`, applied when an `Offer` is made). It is never
the cheapest, never counted as stock, and never a deal, restock, alert or
search engine price. The product page lists it in All prices under the
label "Lottery", with the price, a short note and an "Enter lottery" button
through `/go/` like any other shop link. When the shop drops the tag and
sells it normally, it is stock again (and counts as a restock). A draw that
is not open (sold out) is out of stock as usual.

The shop's own words win over its button (`importers.closed_reason`,
`description_says_preorder`, applied when an `Offer` is made from any
source, on the description every read carries): a description that says
the raffle, lottery, ballot or draw is closed, ended or over makes the
listing out of stock though the shop still says available; so does one
that keeps the product for the shop's VIP or members, or says it will not
be available to purchase; and a description that calls the product itself
a pre-order ("this is a pre-order product") makes an "in stock" listing a
pre-order. "Pre-order now" or "pre-order bonus" in passing does not. The
owner, 6 Nov 2026, with a closed raffle and a VIP-only box shown as stock:
"otherwise we're advertising old stuff". A listing already wrong is put
right at the shop's next read. The ten-minute stock probe (`probe.ask`,
`/products/<handle>.js`, which carries the description too) reads the same
words, so it never puts such a listing back in stock between reads: for a
day it did, every ten minutes after each hourly read took Eclipse's
VIP-only Delta Reign ETB out. The owner, 6 Nov 2026: "VIP product is back
messing up listings".

**Pre-order signs** (the owner, 17 Dec 2026, with four shops' Flowing Fists
pages: "We need to pick out these indicators of a pre order"). An "in stock"
offer from any source, eBay's included, is a pre-order when its own words
show it (`importers.shows_preorder`): its title says pre-order ("... Elite
Trainer Box PRE ORDER", but not "not a pre order"), or its title,
description or tags give a release day still to come (`release_ahead`:
"Expected Release: 06/02/2027", "Pre-order · out Sat 6 Feb", "Release date:
6th February", "release-date:2027-02-06"; dates day first, a date with no
year the coming one). Dispatch, posting and arrival dates never count: a
shop's Christmas posting note is on every page in December. A page read
also takes the shop's own buy button (`buy_button_preorder`: Shopify's and
WooCommerce's add-to-cart button reading "Pre-order"; a "Pre-orders" link in
the menu never counts), and the ten-minute probe a Shopify pre-order plan
(`selling_plan_preorder`, from the product's `.js`). A page that shows none
of these (Bad Wolf's "Add to cart" at £75) is still held as a pre-order
while its product's day is to come (`drops.unreleased_products`).

**Members and collection only** (`closed_reason` reads the description, then
the shop's tags, then the title): a tag such as `tier1_only_pokemon`,
`vip_only`, `members-only`, `collection only`, `instore_only` or `click &
collect only` (an underscore or hyphen joins words as a space does), or
words such as "collection in store only", "in-store pick-up only", "not
available for delivery" or "cannot be posted", make the listing out of
stock, as a VIP-only description does; "Premium Collection" as a kind of
box never counts. **Invite only** is its own reason (the owner, 27 Nov 2026,
of another site showing invite-only boxes as deals): words such as "invite
only", "by invitation", "only available to invited customers" or "an invite
is required", a tag such as `invite_only`, or "(Invite Only)" in the title,
make the listing out of stock; "not invite only", "invite your friends" and
"invitation to the hobby" do not (`importers.INVITE_ONLY`). The reason is
kept on the listing (`Listing.closed_why`) and its row says "Shop members
only", "Invite only", "Collection only" or "Draw closed" in place of "Out of
stock". The site says so where people and machines look: one line under
every product page's prices (`product.compare.only_buyable`), a question and
answer on the how it works page that goes into its FAQPage and llms.txt
(`about.faq.stock`), the Only stock you can buy point, and Rip, who is told
the rule and which shops a product's comparison leaves out and why
(`askrip.facts` `left_out_of_the_comparison`), without their prices. The first read to find it takes that price out of
the daily record (`pricing.forget_low`: its past days removed, today worked
out again from what anyone can buy), so no "Lowest yet" or chart rests on
a price no visitor could pay; the probe reads tags and title too. TCG
Group, 11 Nov 2026: its Delta Reign booster box, tagged `tier1_only_pokemon`
with nothing in its description, led the page at £150 as "Lowest yet". The
owner: "This product is collection only".

A listing for one variant of a Shopify product (an address
ending `?variant=...`, for example a case rather than a box) takes that
variant's price and stock, never the cheapest on the page, and is left as
it is when the shop no longer has that variant. In a whole-shop read, a
variant that is another product than its page ("1 Pack", "18 Packs", "Half
Box" or "Case" on a booster box page) is left out before any matching, so it
never prices the box; "English", "Japanese" or the page's own count ("36
Packs" on a "(36x Packs)" page) are not left out. A box title counts its packs
only in brackets straight after the box ("Booster Box (36x Packs)"); any other
"36x" is read as a multi-buy and refused. A shop's note of what a pack or
box holds ("| 5 Cards Per Pack", "(5 Cards)", "Booster Box | 30 Packs") is
not part of the name, so the shop's pack joins everyone else's product
instead of becoming a second one (Titan Cards, Oct 2026); the hourly tidy
takes the note off names already in the catalogue. So with a shop's word that
it picks the design ("(Random)", "(One at Random)", "(Assorted Designs)",
"(Random Design)") and an "English" after a comma, a dash or in brackets,
English being every name's default: "Ascended Heroes Mini Tin (Random),
English" was a second page beside "Ascended Heroes Mini Tin" (the owner, 28
Oct 2026), and the hourly tidy renames such a page and joins it to the one
of that name. "random" and "assorted" are also words matching ignores. A
design the shop names ("Mini Tin (Pikachu)") is still another product. eBay and Amazon
listings are never checked this way, and nor are feed shops: their prices
come from the feed agreed with them, and their links are affiliate clicks
a server must never follow.

Price history starts the day a product first gets a price and is kept for
ever; the product page charts the last 90 days and, after 30 days, says
what the cheapest price was a month ago. `snapshot_daily_prices` runs
nightly on the server to record each day's cheapest price.

A whole read takes a few minutes for a Shopify shop and up to about 25
minutes for a website shop, so leave it to the server rather than a
laptop. On the server the background reader and the cron fallback share a
lock, so a read by hand never overlaps one of theirs.

### Shops we cannot read

Probed and not added, so nobody repeats the work. A feed from an affiliate
network is the way in for all of these.

- **Chaos Cards, Big Orbit Cards, Plus Cards, Legacy TCG, TCG Shop UK**:
  a bot challenge (Cloudflare or similar) answers every scripted request.
- **The Brotherhood Games, Bath TCG, Card Catcher Shop** (Square Online),
  **Azgard Collectibles** (GoHighLevel), **Hills Cards**: product pages are
  JavaScript shells with no price in the HTML.
- **TCG Globe**: readable, but a challenge page appears after a few
  requests and every product seen was sold out (new shop).
- **Trading Card Games (Newmarket)**: closed until it reopens; every product
  sold out. **Hobby Quarter**: every product sold out, prices are RRP.
  **AJ-TCG**: dormant, every product unavailable.
- **Troll Trader, Cob and Pip, Evolution Trading Cards, Mage Cards,
  Findablez**: singles shops. **Sports Trading Cards
  UK, P Commando Cards, Fanter, 3rd Down**: sports cards (Sports Cards
  Direct is connected for its football ranges). **Battleground
  Gaming, 7th City Collectables, Get Decked Games, Hidden Chest, Full Moon
  Gaming, Quirky and the Geek**: no sealed TCG stock online.
- **Cardarium**: looked like a fabricated storefront with below-market
  prices; not added on purpose.
- **PokeUK**: blocks its sitemaps. **Poke-Collect**: a US shop in dollars.
  **Zardo Cards**: a Canadian shop in dollars. **Shop Rurob**: registered in
  the US, three sealed products. **Cisul**: a Birmingham gift shop whose
  card items are hidden from its product feed and are collection-only.
  **Ancient Warrior**: connected, but sells no sealed card products.
  **Asmodee UK**: the distributor's own store; the owner chose not to compare it.
- Probed on 25 Oct 2026, when twelve shops were added (`setup_shops`):
  **Element Games, Firestorm Games**: product pages carry no price data
  the reader can use. **Wayland Games**: mostly wargaming, and its sitemap
  reaches only part of its card range. **PokePiece TCG**: every page gives
  the same other product's data, and its boxes are "live rip and ship".
  **Collecterz TCG**: mostly articles, a dozen card products. **Monster
  Card Corner, Go Cards UK**: mostly single cards, and their sealed ranges
  were sold out (1 of 70 boxes, 1 of 51 sealed products). **The Awesome
  Card Shop**: Las Vegas, in dollars. **Manaleak, Spirit Games, Dark
  Sphere**: no sitemap to read.
- Probed the same day among the shops a UK stock tracker follows, when 27
  more were added: **Incom Gaming, Loaded Dice**: single cards, almost no
  sealed stock. **365 Games**: wargaming; its Star Wars Shatterpoint packs
  were read as Star Wars Unlimited boosters, which the classifier now
  refuses. **Mythic Cardboard, Endo Collects, NJ Cards UK**: sealed ranges
  sold out. **Just Play Games**: its sealed products are pre-orders for
  local events, for collection. **Game On Games**: a US shop in dollars.
  **Ravensburger UK**: the publisher's own store, left out as Asmodee UK
  is. No shop site found for The Game Collection, Endgame, Trainer's
  Haven, Deck Market, Gamers at Hart, The Chase, Alchemists Workshop or
  Pulse Collective.

## Getting real prices in

1. **Products.** `seed_catalogue` loads the current sets and products. Check
   the release dates and add each product's **barcode** (EAN) in
   Admin > Products. Barcodes are how imported prices are matched. Upload a
   product image on the same page.
2. **Retailers.** Add each retailer in Admin > Retailers with its standard
   delivery charge and free delivery threshold, then choose a price source:
   - **Shopify store**: enter the shop address. Most UK card shops run on
     Shopify and publish their products at `/products.json`. Check the shop's
     terms allow automated price checks before using this.
   - **Website**: for shops that are not on Shopify. Enter the shop address;
     the importer reads the shop's sitemap and each product page's schema.org
     data (price, stock, barcode, image), which most Magento, WooCommerce,
     BigCommerce and custom shops publish. It pauses half a second between
     pages. A big shop can list 100,000 pages, so pages whose address reads
     as a sealed product come first, pages whose address reads as a single
     card or accessory are skipped, and the game is taken from the address
     when the page title leaves it out. Up to 3,000 pages a shop are kept in
     a page index (see "Website shop pages" below) and each read fetches 600
     of them.
   - A shop that shows each visitor their own currency (Unicorn Cards shows
     dollars to an American address) gets a "visit first" address on the
     retailer: the importer opens it before reading pages and keeps the
     cookie it sets, so every page is read in pounds. Pick a server in the
     UK for the same reason; a German or Finnish server is shown euros by
     such shops unless the switch address is set.
   - **Product feed (CSV)**: enter the feed address from your affiliate
     network or the retailer. Columns `ean`, `url`, `price` are needed;
     `title`, `availability` and `delivery` are used if present. Common
     column names from Awin and Google Merchant feeds are recognised.
   - **Entered by hand**: add listings yourself under the product.
   Shops that publish no barcodes are matched by name. The importer links
   a shop product automatically when every word of our product's name is in
   the shop's title and nothing suggests a different item (a case, a pack, a
   playmat). Anything less certain gets a new page of its own, checked before
   it goes up (see "New pages" below); with `RIPRAPTOR_AUTO_CATALOGUE=0` it
   goes to Admin > Shop products to review instead, with a suggested match:
   correct it if needed, tick the rows, and choose "Link to our product". Mark anything that is not a sealed product as "Not
   one of ours" and it stays hidden. Linked products are matched by link on
   every later import.
3. **Import.** `python manage.py import_prices` fetches every retailer with a
   source, or `import_prices <retailer-slug>` for one, or `--feed file.csv`
   for a local file. Run it from cron, hourly is sensible. With `--due` it
   reads only the shops whose turn has come (see "Reading schedule" below);
   the server's cron uses that. Each run is
   recorded in Admin > Price imports with the retailer products that could
   not be matched, so you can add the missing barcodes.
4. **Images.** Price imports keep the retailer's product image for any
   product without one (`RIPRAPTOR_USE_FEED_IMAGES`, on by default). An
   uploaded image always wins. The picture is the shop's own, linked, so a
   shop that deletes or renames the file leaves it dead: every hour
   `tidy_all` asks shops whether their pictures are still there (HEAD
   requests, those on sale first, each again after a week; `catalogue/pictures.py`,
   `RIPRAPTOR_CHECK_PICTURES`). A picture the shop says is gone (404 or 410,
   or a page in its place) is taken off and kept aside, another shop's
   picture of the product goes in when one is known and loads, and otherwise
   the next read of any shop that lists it gives it that shop's picture now,
   never the gone one. Meanwhile, and for any picture that will not load in
   a visitor's browser, `site.js` shows the product type's outline (from
   `picture_outlines.html`, once a page) instead of a broken picture: a small
   copy the shop cannot make falls back to the original first. The owner,
   11 Nov 2026, found broken pictures on two sets on the home page.
   **Single cards and shop names** (the owner, 28 Nov 2026, from Search
   Console): a title that calls itself a TCG card, names a rarity or an art
   in brackets ("(Rare) (Alternative Art)"), or a card number followed by a
   rarity ("OP01-033 Izo Uncommon Alt Art") is a single card, never a
   product (`classify.NOT_PRODUCT_PATTERN`); the hourly tidy takes such a
   page down (410 Gone). A product's address is made once, from its first
   shop's title, and did not follow a later rename: the hourly tidy now
   gives each address that carries a shop's web address or its own name
   ("...-tcgshopukcouk", "northumbrian-tin-soldier-...") a clean one, and the
   old address leads there for good (`addresses.clean_shop_addresses`). A
   clean address another page has, or had, is left alone: that is a
   duplicate pair to settle, not a page to move.
   **A picture that loads but is no good** (a shop's photo of the shipping
   carton in place of the product; the owner, 28 Nov 2026: "I would like
   images to be better and bigger and not crap"): in Admin > Products, tick
   the product and choose "Picture is no good: use another shop's". Its
   address is put aside for good (`Product.image_refused`,
   `pictures.refuse`), so no read and no picture check gives it back, and
   the product takes another shop's picture at once when one is known,
   else at the next read of a shop that lists it. A picture you upload
   still wins over any shop's.
   **The picture that stands for a set** (`web.compact.cover_rank`): a
   product with a picture; your own upload first; not a product sold by
   the case, the carton or the counter display (`pictures.carton_named`:
   its picture is as often the carton) when another has one; a product
   three or more shops list before one or two shops' own; then a booster
   box, an Elite Trainer Box and so on, the most shops first. A type's
   tile on a set's page passes over a case the same way
   (`feed.set_tile_rows`). On a phone a set's picture is 6rem (4rem before)
   and a product row's 4.5rem (3.5rem), and each asks the shop for a copy
   sharp at that size (`catalogue/images.py`, `set_grid` and `crow`).
   Admin > Products can be filtered by image and
   by barcode, and barcodes can be edited in the list or loaded in bulk with
   `python manage.py import_barcodes barcodes.csv` (columns `ean` and `slug`
   or `name`).
5. **History.** `python manage.py snapshot_daily_prices` once a day keeps the
   price history complete.

Retailer products the site no longer lists are marked out of stock at that
retailer after an import. Nothing on the public site is invented: a product
with no listings says so.

## Terms and disclosures

The full commission, independence, price and data statements live on
`/terms/`. Every page's footer carries one short line and a link to it. All
of that wording is under Admin > Site wording > Legal and disclosure text. The footer also has "Follow us" with Instagram (`ripraptor_uk`), Facebook (`ripraptor`) and TikTok (`@ripraptoruk`) icons. They are drawn in `includes/social/` and take their size from `--icon-social`; they open in a new tab.

## Swipe page

`/swipe/` shows one product at a time with its cheapest price, retailer and
runner-up. Swipe right (or press the right arrow) to add it to the
watchlist, which the swipe page shares and says so ("Add to watchlist",
"Your watchlist"), left to skip, tap to open the product. Above the deck,
next to game, type, sort and language, a budget (`?price=`, the list pages'
price bands) narrows the cards. Cards come from
`/api/deck/` twelve at a time and the next batch loads before it is needed.

The gesture (`js/deck.js`): a swipe may start anywhere on the card, Buy now
included; only a touch that never moved more than six pixels is a tap (the
card opens the product, Buy now its shop), and after a drag any click the
browser fires is swallowed. A card goes once dragged 30% of its width, or
flicked at half a pixel a millisecond with 8% behind it; the velocity is
smoothed over the last few moves. The card takes every gesture
(`touch-action: none`), so a sideways swipe with a little lift is never
turned into a scroll, and a gesture the browser does take back settles the
card and opens nothing. The pointer is not captured: the moves and the
release are read on the window, so a finger that strays off the card still
drives it and a tap on Buy now stays the link's own click. The owner, 7
Nov 2026: "as soon as you swipe right it takes you to the site on another
tab... it's hard to dismiss a card. It doesn't swipe either way nicely."
Let go past the threshold, the card is thrown clear of the screen the way
it was going, whole and still turning, in 160 to 260 ms depending on how
hard it was flung, and removed only once it is off; it takes no taps on
the way, so the next card is usable at once. Let go short of it, the card
springs back to the centre in 220 ms and its stamp fades. The card behind
is already at full colour and grows to full size as the top card leaves,
so nothing fades in. The owner's note of 7 Nov 2026, from stills of a
recording: "the cards don't fly off, they hang at the screen edge and then
vanish... the new top card flashes faded for a frame".

## Search results

**A game's search words.** A game's **Search aliases** in Admin (Games) take
any length (a text box since 9 December 2026: the owner had to cut Sports
cards' words to save a picture, as the old box took 200 characters and the
site had stored more). Search always reads those words and also the words
the site files the game's products by (`classify.GAMES`, `Game.search_words`),
so cutting the box never takes those out of search. Which products are a
game's, and their sets, never came from this box: that is `classify.GAMES`
and, for Sports cards, the product lines in `catalogue/sports.py`. The hourly
tidy-up ("search words") rebuilds a game's products' search text whenever
its words change (`refresh_search_words`, `Game.search_words_built`), as
does saving the game.

**Best match.** A product named exactly what was typed leads every other
(`apply_search`'s `named`: the owner's test, 15 Dec 2026, "Exact title
first"; before, a longer name that only started with the same words could
lead when more shops listed it). Then what a shop has in stock now, then
English unless a language is asked for (`ordering.best_match_lead`: the same
test, of a search that led with an accessory nobody had in stock). Then the words as typed (a name that starts with them, then
one that holds them), then the products with more of the words whole, so "set
3" leads with Set 3 and not Set 30, then products with a price, then everyday products ahead
of bulk lots, then the products more shops list, then the newest. A bulk lot
is a display of bundles, tins or ETBs, a case, or a count such as "(10
Bundles)" or "6x Booster Box" (`catalogue/search.py`, `BULK_PHRASES` and
`BULK_COUNTS`); "Booster Display" (a booster box) and "Case of 36" (one box)
are not. A search that names one ("151 bundle display", "etb case") ranks
bulk lots as any other product. So "151" leads with the booster bundle, the
ETB and the pack, not a £2,150 display of ten bundles.

**The closest products** (the owner, 7 Dec 2026, of a shop's title pasted in,
"[Chinese] Pokémon TCG Gem Pack Vol.7 CBB7C Featuring Misty & Psyduck", which
found nothing while Gem Pack Vol 7 was on the site: "Nothing related, there's
some keywords in there. Surely something"). A search needs every word in a
product; when none has them all, even with a spelling put right and the kind
of product dropped (`nearest`), `catalogue/search.py` `closest` lists the
products nearest to it, best first, under "No product has every word you
searched for. These are the closest, best match first." (`browse.closest.note`).
Each word is weighed by how few products have it, so "gem", "vol" and
"psyduck" count for far more than "pokemon" or "pack", and a word no product
has ("featuring") counts for nothing; a product scores the share of that
weight its words cover. The best must cover 30% and each one listed at least
25%, and 40% of the best one's, 48 at most. Only for a search of five words or
more (`CLOSEST_FROM`), which a pasted title is: a shorter one keeps Did you
mean, a respelling or each word on its own. A code matches with or without a
space ("cbb7c" finds "CBB7 C"), and a number only as a whole word. Two
queries, and only on a search that found nothing: one counts the products
with each word, one gathers those with the rarest words to score. The exact
search (`?exact=1`) still means every word. Every search now reads its first
20 words (`MAX_TERMS`; it was 8, then 12, each of which dropped the last
words of a long title, the ones that say which product). When a title names two types as fully, what a number counts is left
out and the type read again (`contents`): "Booster Display Box (36 Packs)"
is a booster box, where it had listed a bundle.

**Barcodes and stock codes** (the owner, 7 Dec 2026: "You should be able to
search by barcode and sku. Also add a barcode scan button to the search";
`catalogue/codes.py`). A search that is a barcode (8, 12, 13 or 14 digits,
with or without spaces) finds the product that carries it as ours
(`Product.ean`) or that a shop sells under it (`Listing.shop_ean`), compared
without leading zeros, so a 12-digit UPC and its 13-digit EAN are one. One
product with it opens that product's page (`search_page`, only for a plain
search); two are listed; none is the usual No luck. One search word that is a
shop's stock code finds its product once the words find nothing, so a set's
code is still its set: each listing keeps the code its shop's feed or page
gives (`Listing.shop_sku`, and `shop_sku_key` without spaces, punctuation or
capitals, which is what is matched; Shopify's variant `sku`, a page's `sku`
or `mpn`, a feed's `mpn`, a CSV's `sku`). Codes fill in as each shop is next
read; eBay and Amazon give none. Only a listing that is shown counts. Search
as you type finds both too, and neither is ever sent to Rip.

**The scan button** in the header's and the phone's search boxes
(`data-scan`; `web/static/js/scan.js`, `includes/scan_sheet.html`) opens the
phone's camera in the Share sheet's shape and reads the barcode with the
browser's own reader (`BarcodeDetector`), then searches for the number. It
stays hidden where the browser has no reader or camera, which today is
iPhones and most desktops: the number can be typed there. No picture is
taken or sent, only the number searched for, and the camera is let go when
the sheet closes. Wording: `site.search.scan`, `site.scan.*`.

Where the scan button shows, a search box keeps room for three buttons
(`--search-tools-scan`), so what is typed, and the hint running past, stop
short of the microphone: the owner's screenshots, 7 Dec 2026, showed the
hint running under it.

Made easier to read with (the owner, the same day, after trying it on a tin:
"it was hard to get it to do it. Maybe, is there a tap to refresh camera?"):
a 1920 by 1080 picture asked for, where the camera first gave a small one;
focus that keeps adjusting and a 2x zoom where the camera takes them, so the
box can be held far enough away to be in focus; a tap on the picture to focus
again, or to start the camera again where it cannot be told to; and after
eight seconds without a barcode, a line saying to try further away or take a
photo. **Take a photo of the front** under the picture lets the camera go and
opens the phone's own (`data-photo-search="camera"`, `ask-input.js`), and Rip
finds the product from the photo, as one Ask Rip question. A barcode no
product carries says so on the No luck page and offers the same photo, and
Use a photo I have (`barcode_missed`, `browse.barcode.*`).

**A product's own barcode** (the owner, 7 Dec 2026, of a common tin the
scanner did not know, shown as three pages: "We must have a record of
barcode to stop this"; `catalogue/barcodes.py`). A product's barcode
(`Product.ean`) was only filled in when its page was first made, from the
shop it was made for, so a product first seen at a shop that gives no
barcode never had one, whatever its shops gave later. Now, every hour
(`learn_barcodes`, a step of `tidy_all` before `merge_duplicates`; run it by
hand with `python manage.py learn_barcodes`, or `--dry-run` to only list), a
product shown that has no barcode takes the one its shops give, when they
are shops we read (not eBay or Amazon), the barcode is a whole one with the
right check digit, every shop that gives one gives the same, and no other
product shown has it or is sold under it. A product's own barcode is never
changed by this. The duplicate finder reads the same record
(`barcodes.known`: the product's own barcode, else the one its shops agree
on), so two pages of one game and language with one barcode are a pair even
before the barcode is saved. A barcode alone never merges: shops put a box's
barcode on its pack and a display's on its tin. The pair merges on its own
when one name's words are all within the other's ("30th Celebration Mini Tin
Mewtwo" within "Mini Tins Mewtwo & Scraggy 30th Celebration";
`merge_duplicates.names_nest`), and goes to Things to check otherwise.
Since 8 Dec 2026 it also merges, with Undo under Sorted for you, two of one
kind whose names differ only in how the shop shows the box ("Surprise Box
Random Design" and "Surprise Box Assorted Artwork";
`barcode_names_agree`, `SHOWN_WORDS`), never two mini tins (a row of them
can share one barcode) and never two whose names conflict. The owner chose
this, of a row of duplicate tins: "can't we at least do barcode or SKU or
something that's a unique identifier". A character, an edition or a number
one name gives and the other does not ("Mega Charizard X" and "Mega
Charizard ex Tin Artwork 1") still waits on Things to check.

Three more merges the owner chose the same evening from his Catalogue
quality log, each with Undo (`duplicate_groups`): a name that leaves its
set's code out meets one that gives it ("Dark Crystal Blaze (CSV5C) Booster
Box" and "Dark Crystal Blaze Booster Box", `uncoded_key`; a name with no
code only, so two different codes never meet through it); two products of
one set whose names differ only in the set's own name and code ("Surging
Sparks Pikachu ex Collection Box" and "SV08 Pikachu ex Collection Box",
`in_set_keys`, as certainty() already compared them); and "Chinese" that
says no more is Simplified Chinese (`language_family`). A group's members
are now checked against each other as well as against the page kept, so
"cs1a" and "cs1b" never merge through a "Dynamax Clash" with no code.

**A barcode for each market** (`ProductBarcode`, "other barcodes"). The
owner, 8 Dec 2026, of the English Delta Reign booster pack, 196214144590 in
the UK and Europe and 196214165847 in the US and Australia: "We need to be
able to handle this as well. It's a bloody nightmare." With one barcode a
product, the two read as its shops disagreeing and neither was learned. Now
a product holds its own barcode and any number of others. He chose how they
come: learned on their own when clear, otherwise asked (`barcodes.plan`).
A barcode its shops give is clear when at least two shops give it, every
one of those shops' titles agrees on how many the product is (a shop that
puts the pack's barcode on its box of 36 says so in its title,
`matching.unit_conflict`), no other product has it or is sold under it, and
it starts with the same maker's number as the product's own (the first
seven digits of the 13-digit form: 0196214 is the Pokémon Company's). A
product with none takes the one most shops give as its own and the rest
beside it, when every one is clear and from one maker. The rest wait on the
Barcodes page under **Barcodes to confirm**: **Also this product's**, or
**Not this product's** (kept as a refused barcode, never learned or asked
again). A product whose shops disagree gets **Use all, one for each market**
beside each barcode's Use. Add a barcode saves a second beside a product's
own instead of refusing it. Every barcode a product holds is used: a shop
page with any is matched to it (`importers.barcode_owners`), a scan of any
opens it (`codes.by_barcode`), Claude's evidence and the stockist finder
call it the same barcode, the duplicate finder pairs two pages by any
barcode they share, and a merge carries the other page's barcodes to the
kept one (Undo takes them back). The product's own page in Admin lists them
under Other barcodes, where one can be removed or marked not its own. eBay
is still searched by the product's own barcode only.

**Shopify shops' barcodes are read from each product's own data**
(`catalogue/shop_barcodes.py`, `manage.py read_barcodes`, cron at 35 past
each hour on its own lock). The owner, 8 Dec 2026: "Barcodes appear on most
tcg products they get printed on the box by the manufacturer. We need to
find these they must exist." They did. A Shopify shop's whole read is its
`/products.json`, and that list carries no barcode at all (Zatu's, checked
that day: sku, price and stock, no barcode key on any variant), while the
same product's own data, `/products/<handle>.js`, gives it (Zatu's Surging
Sparks booster pack, 820650859281). So the Shopify shops, most of the shops
read, had given the site no barcode. Now, for up to six minutes an hour, the
listings of Shopify shops with no shop barcode held are read one product at a
time: at most one request a second to a shop and two a second in all, the
shops taking turns, products with no barcode first, up to 600 a run. What a
page gives is the listing's shop barcode (the variant its address names, or
the page's only one; nothing when several variants differ and none is
named), and the hourly tidy then gives the product the barcode its shops
agree on, as above. A page with none is asked again after 60 days. It keeps
to Crawler settings as the delivery check does (the reader counts it as a
job; nothing while Pause all is on; it waits while new jobs are held), leaves
out a shop paused, off or waiting after errors, and leaves a shop that fails
three requests in a row for the rest of the run, its listings asked again the
next hour. A whole read keeps a shop barcode it does not carry
(`apply_offers`), and writes the field only when it changed, so a read that
began before the barcode was saved never writes the blank back. And it
matches each page by the barcode it gave before, the same at every shop,
ahead of its link and its name: a page a shop renames, or lists again under
a new title, still comes to its product (the owner, 8 Dec 2026, of a row of
duplicate tins: "can't we at least do barcode or SKU or something that's a
unique identifier that Shopify has?"). A shop's SKU is its own code, different
at every shop, so it finds a shop's page in a search but never ties two shops
together; the maker's barcode does.
`check_shop` looks at five products' own data for barcodes when the list has
none, where it said "No barcodes" of every Shopify shop. On the Barcodes page
such products are **Being read from the shops** until their pages are read.

**Add a barcode** (Admin, under Catalogue; `/admin/barcode/`,
`web/barcode_admin.py`) is for the product no shop gives a barcode for: type
the number under the bars, search for the product and tap This one. Signed
in to Admin, a scan or a search for a barcode no product has links there
with the number filled in (`browse.barcode.owner`; shown only to a browser
holding the Admin session cookie, which a visitor's never does). It refuses
a number that is not a whole barcode, one another product has (naming it:
merge them, or one is wrong), and a product that has a different barcode.

**Barcodes** (Admin, under Catalogue; `/admin/barcodes/`,
`barcode_admin.barcodes_page`) goes the other way, from the products to
their barcodes. The owner, 8 Dec 2026: "Do we have a barcode for everything
now? If not why not. And please explain how we will. Do. It." A barcode only
ever comes from a shop that gives it or from the owner, so the page says how
many products shown have one and, for the rest, why not
(`barcodes.gap`, three queries), each a count to tap:

- **Being read from the shops**: a Shopify shop sells it and that page
  has not yet been read for its barcode (above).
- **Waiting for the next hourly tidy**: their shops all give one barcode
  that no other product has; exactly what `barcodes.learn` takes that hour.
- **Another product has the same barcode**: usually one product on two
  pages (merge them), now and then a shop's mistake.
- **Their shops disagree**: two or more different barcodes, so none is
  taken.
- **No shop gives one**: sold by shops whose pages carry none.
- **Only on eBay or Amazon**: neither teaches a product its barcode. eBay's
  listings carry our own back. Amazon's terms (the UK Associates IP licence,
  which covers the Creators API) let a site keep its data other than ASINs
  for 24 hours only, so a barcode from Amazon is compared and never saved.
- **No price at the moment**.

Under the counts, the products of the reason tapped (or all of them), the
most opened in the last 30 days first, 50 to a page: each with the barcodes
its shops give as Use buttons, naming the shops (none where another product
has it: saving would be refused), and a box for the number on the box.
Saving is Add a barcode's, with the same refusals. Eleven queries however
many products there are.

**The camera in a search box** asks on a phone whether to take a photo or
choose one (`includes/photo_sheet.html`, `site.photo.*`). The owner, 1 Dec
2026: "make it open camera or photo gallery", which the phone's own chooser
gave; newer Android phones open their photos alone, with no camera (the
owner, 7 Dec 2026: "it won't let you take a picture. It will only let you go
into your photos, which is wrong"). Take a photo is the file field with
`capture`, Choose from your photos the same field without. A computer opens
its file chooser as before.

**Collectors' short forms** (the owner's dashboard, 28 Nov 2026, with
searches that found nothing about seventy times a week): "bb" finds a set's
booster box and its booster bundle, as collectors use it for both, beside
"etb" and "display" (`TYPE_ALIASES`). A search naming an edition the
catalogue has not got ("destined rivals pokemon center etb") drops
"center" after the kind of product and shows the set's own, saying so
(`EDITION_WORDS`). The hourly tidy brings every product's search text up to
the rules (`languages.refresh_languages`), so a new short form works for
products saved before it. A Poster Collection or Figure Collection is a
sealed product; a poster or a figure alone is still not.

**Words that sound alike or are misspelt** (`catalogue/search.py`
`corrected`; the owner, 14 Nov 2026: voice search heard "delta rain" for
Delta Reign and found nothing, "people will give up after that"). This only
runs when a search finds nothing, so a search that works costs one quick
extra check and nothing more. Each word of four letters or more that is not
a word of any product on sale is swapped for the product word it most
likely meant: one that sounds the same (`sounds`: rain and reign, lorkana
and lorcana), else one spelt nearly the same (obsidan and obsidian, boosters
and booster). Only a swap that finds a product with the search's other words
is kept. Codes and numbers (sv08, 151) are never guessed at. The products'
words are kept in the shared cache for ten minutes (`vocabulary`). The
results page then heads with the words it used and says "Showing results
for ‘delta reign’", with a link to search exactly what was typed (`?exact=1`).
Results as you type do the same. Free and instant, with no AI. Wording is
`browse.fix.*`.

**Searches as people say them** (`catalogue/search.py` `read_query`; the
owner, 14 Nov 2026: people say "cheap delta booster packs", not a product's
name). The search page and results as you type both read it this way:

- Plurals match: each word also matches its singular (`apply_search`), so
  "packs" finds a Booster Pack and "boxes" a Booster Box.
- Price words become the order: "cheap", "cheapest" and "best price" are
  Lowest price, and "best value" is Fairest price (the sort menu shows it;
  a sort chosen by hand wins).
- "Under £5", "below £10" and "£20 or less" are a price limit (also `?max=`,
  which Rip sets). When nothing is that cheap, the cheapest are shown with
  "Nothing under £5 right now, so these are the cheapest" rather than no
  results.
- "In stock" keeps only what is in stock.
- Words that only make the sentence ("what is the", "can I get", "for
  me", "price of") are ignored. Every other word is kept, so a name such
  as "pikachu" is never dropped to show something else.
- What was understood shows under the heading ("Cheapest first. Under
  £5.", `browse.understood.*`).
- A search that still finds nothing tries the nearest search (`nearest`):
  the words it most likely meant, then the same with the kind of product
  and the like dropped (`relaxed`, generic words only), with "Showing
  results for", so "rain of jafar booster box english sealed" is Reign of
  Jafar's box, not No luck.

**A search never ends on nothing** (`catalogue/search.py` `suggestions`,
`web/views.py` `near_searches`; the owner, 4 Dec 2026: "I don't want it to
come up with nothing. I want it to match that to something and make a
suggestion"). Where a search with words still lists no product, the page
offers searches that do find something, each a link with how many products
it shows, on the page at once with no script and before Rip:

- **Across the whole site.** The search box at the foot of a game's page
  keeps that game (`feed_dock.html`), so "egg" typed on Pokemon's page found
  nothing there and ended on "Nothing matches these filters", though the
  whole site has products for it. Where a game, a filter or the page itself
  held the search to part of the site and the same words find products
  elsewhere, that one link is offered: "Across the whole site: egg (13
  products)". One count.
- **Did you mean.** Where the whole site has nothing for the words either:
  first a word respelt as a product's word, including a real word that was
  the wrong one ("dawn peace booster" is "dawn piece booster"); else a word
  left out, the kind of product before a name, then single words, the most
  particular first. Up to three (`SUGGESTIONS`), found with at most 14
  counts (`SUGGEST_TRIES`), and only ever on a search that found nothing.

The number beside a link is the number its search shows: words that name a
type open on that type alone, so the link counts that type. It shows on the
No luck card and under "Nothing matches these filters" on a list
(`includes/did_you_mean.html`). A list with filters and no words offers
nothing, as there are no words to match. Wording is
`browse.no_results.meant` and `browse.no_results.wider`. Not done: the box
on a game's page still searches that game first and offers the link, rather
than jumping to the whole site's results unasked. Tests are
`web/tests_did_you_mean.py`.

**Quick filters** above the results: English, In stock and the three
commonest product types in the game's own words (Booster bundles, ETBs),
each a plain link that turns its filter on or off, keeping the search and
the other choices, with Clear filters once one is on. Only choices that
change the list show: English while the results hold other languages too,
In stock while some are not in stock. The full Sort and filter choices stay
below. Every result card names its language, English too.

**Game, set and type** (the owner, 9 Nov 2026: "We should search game
(pokemon) - sets (delta reign) - the type"). `catalogue/search.py`
`understand` reads what a search names: a game when every word of its name,
short name or an alias is in it; a type by its name, the words people use for
it (ETB, display) or its tile's name; a set when the words left over are all
whole words of exactly one set's name or code (of the named game, if any).
Above the results, small links lead to each: "pokemon delta reign etb" shows
Pokémon / Delta Reign / ETBs, the last the set's page with
ETBs chosen. Nothing shows for a game alone. The sets and games are read once
into a cached index (`set_index`, ten minutes, dropped when a set or game is
saved), so understanding a search costs no query.

**Set pages** have a row of their types under the heading, styled like the
row of sets on a game page: each type the set holds in the language in view,
in the game's order, with how many are in stock (`web/views.py` `set_types`,
one query). A tap chooses the type; a tap on the chosen one shows the whole
set again. The type then leaves the Sort and filter panel, and a type alone
needs no Clear filters. So Pokémon, Delta Reign, ETBs is three taps: the game
bar, the game page's row of sets, the set page's row of types.

**Cards.** A card shows the two cheapest shops as rows only when there are
two: one shop's row repeated the price line above it. One link leads to the
comparison: Compare N shops when more than one shop lists it, else Check
prices.

Not done yet: mini tin artworks and other cosmetic variants are still one
result each. Grouping them needs a "variant of" link between products.

### Search Console coverage, checked against a crawl (21 Dec 2026)

The owner's coverage export of 21 Dec (data to 18 Dec): 19,033 indexed, 13,318
not. It held counts only, no addresses, and the server's logs are not readable
from a development machine, so a copy of the site was crawled the way Google
reads it: every sitemap address and every link Google may follow, as
Googlebot, in-process with the site's own check mark (22,231 pages).

What the crawl found:

- Every sitemap page answered 200, named itself as its canonical address, had
  no noindex and was not kept out by robots.txt. Product pages showed prices.
  No page answered a server error, and no link on the site led to a redirect.
- **Twin pages** (fixed). A set whose products are all of one kind had a page
  of that kind listing exactly what the set's own page lists, both in the
  sitemap, each naming itself: 1,395 of the 3,333 set and kind pages. Google
  chooses between such twins ("Duplicate, Google chose different canonical
  than user", 172). That kind's address is now the set's own page
  (`web/type_pages.py` `one_kind_sets`, `set_kind_url`): every link to it, its
  canonical address and the sitemap name the set's page (set and kind sitemap
  3,333 to 1,951 on the copy). The kind's page still answers for a link someone
  kept, naming the set's page as its canonical address. A set with an Other
  product as well keeps its kind pages, as their lists differ.
- **A broken link** (fixed). A game with no product on the site linked to its
  page of every product, which answers 404 (`web/compact.py`).

Left alone, as meant: robots.txt keeps out filtered and sorted lists, search,
the watchlist, shop links and the report link on product pages (most of the
6,356 blocked); old addresses redirect (2,980); the embed boxes and the photo
search say noindex; `/deals/?game=` and `/cheapest-per-card/?type=` name the
plain page as canonical; `/en/` answers 410 (live, checked 21 Dec).

Not verified: which 37 addresses answered 5xx and which 1,142 answered 404.
The site answers search engines 503 by design while the processors are 85%
busy or more (`web/bot_limit.py`) and while a search engine's address cannot be
confirmed in 2 seconds (`web/botcheck.py`); an update's restart and a locked
database answer errors for a moment too. Search Console's export of each
issue's addresses would show which.

### A product off the site for now says so (21 Dec 2026)

The owner tapped two products on Cheapest per card (Booster Double Diamond BT06
and Vendetta Booster Box) and both said "Page not found". Ten minutes later both
pages were back with their prices. At a product's own address the site says not
found only when the product is off the site at that moment, waiting for Claude's
check or the owner's (`catalogue/new_pages.py`), or when its game is switched
off. A list loaded a little earlier can still show it.

Such an address still answers 404, so search engines leave it out, but the page
now says what it is (`web.views.product_held`, `web/product_held.html`): the
product's name, why it is off ("We are checking this page" or "Its game is off
the site for now"), up to four products in stock closest to it (the In stock
instead row a sold-out product's page shows, `catalogue.picks.instead`), its set
and game while they are on the site, and the search box. In the app the page
shows as it is (the service worker hands a 404 on with its own words). A product
taken down for good still says it is no longer listed (410), and an address
with no product behind it still goes to the closest page. The wording is under
Copy in Admin: `errors.held.title`, `errors.held.body`, `errors.held.game_off`.

Not done: the site keeps no count of the not found answers. The owner chose the
page over a count on Server alerts.

### What people search for, without filling the pages with words (22 Dec 2026)

The owner brought a list of 365 searches ("cheapest pokemon tin uk", "where to buy lorcana cards at rrp uk") and asked
for them on the site without text everywhere. So nothing is added above or among the products:

- **The site's own search** leaves out the words that only ask (`catalogue/search.py` `ASKING_WORDS`: uk, rrp, deals, to,
  at) when a search finds nothing with them, then "card", "cards" and "game". A name that has one still matches whole.
- **Folded questions**, in the question part the pages already had. A game's page answers where to buy at RRP, and a page
  of one kind what a fair price is ("booster box (BB)" said once), both from `hubs.at_rrp`: how many in stock at UK shops
  have an RRP and how many are at or under it. Both answer restock alerts, only while the site can send email. Deals and
  Drops have three each (`web/page_questions.py`). With fewer than three RRPs known, nothing is said.
- **Folded on phones too** (`site.js`), where only a desktop screen folded them before.
- **Three guides** (`guides/data/*.txt`): cards at RRP, box or Elite Trainer Box or bundle, and cards for kids by age. The
  update publishes each once (`manage.py load_guides`); after that they are edited in Admin, and one deleted there stays
  deleted. Pack counts and contents are from Pokémon's own pages, refunds from Citizens Advice; the age advice is ours.
- **Guides are linked** under the questions on their game's pages (`guides/state.py` `FOR_GAME`) and from each other, not
  from the Guides page alone.
- **The "no longer here" line** (`#moved`) is drawn by the stylesheet from `data-note`. It was hidden text on every page,
  so anything reading the HTML was told that each page was gone.
- **Not done:** no page for a set with nothing in stock, and no wording for shops the site does not compare.

### PageSpeed: the page drawn once, lighter files (21 Dec 2026)

The owner's PageSpeed brief (desktop): real visitors' layout shift 0.13 and
first byte 1.3 s, with the stylesheets, pictures, the largest picture, a console
error and two links named alike to look at. Measured on a copy of the site.

**Layout shift.** Three things moved after the first paint:

- Grid or List on a desktop list page appeared when `site.js` ran and pushed
  the switches aside (0.111 on a desktop list page). It is now drawn
  from the first paint wherever script runs (`html.has-js`, set in
  `theme_head.html` before anything is drawn).
- The microphone and the barcode buttons were hidden until their scripts showed
  them, so a search box narrowed by 40px as the page settled. `theme_head.html`
  now says before the first paint whether the browser can listen (`can-listen`)
  or read a barcode with a camera (`can-scan`), and they are drawn from the
  start there, and never elsewhere, without script too. `scan.js` takes
  `can-scan` off where the reader knows no shop barcode.
- The web font arriving late redrew a product page's head (0.061 on a slow
  load). Arial now stands in drawn to DM Sans's size ("DM Sans Fallback" in
  `tokens.css`: size, ascent and descent from the two fonts' own tables), so
  the swap moves nothing (0 on the copy). Windows and macOS have Arial; Android
  phones fall back to their own font as before.

A desktop list page went from 0.111 to 0.005 on the copy, a product page from
0.061 to 0. Each directory badge in the footer now carries its width and height
too, so none moves as it loads.

**Lighter files.** collectstatic now writes the site's own stylesheets without
their comments (`ripraptor/staticstorage.py`, the storage in `settings.py`);
the files in `web/static/css` keep every note. site.css goes from 85 KB to
46 KB gzipped, tokens.css from 18 KB to 6 KB: half of what a browser loads
before it can draw any page. Pages drawn with both versions were compared
pixel for pixel (home, list, product, set, Deals, Games, search and How it
works, at 320, 768 and 1280px, light and dark): the same, apart from what moves
by itself (a rotating hint, a picture still decoding).

The logo, drawn about 126px wide, was the 1,200px file (35 KB) on every page:
pages now offer 170, 340 and 540px copies (4 to 14 KB) and a browser takes the
one sharp on its screen. The twelve gift pictures, drawn at most 38px, were
256px (116 KB together): 64 and 128px copies are 20 and 28 KB together.
`python manage.py make_sized_pictures` makes both sets from the artwork; run it
after changing `logo.png` or a gift picture (`web/tests_sized_pictures.py`
fails until then). A partner's logo uploaded in Admin (Zatu's is 500px, drawn
120px) gets 120, 240 and 360px copies the first time the partners row is built
(`web/partners.py`, in `media/partners/sized/`), scaled and never recoloured.

**Largest picture.** On the home page it is Rip's head on Today's best deals
(`raptor-lg.webp`), which the browser found only as it read the strip. The
home pages now ask for it at the top, with the stylesheets
(`{% block preload %}` in `base.html`), only when the strip is drawn.

**The console error.** PageSpeed counts as a bot, and the bot limit answered
its page's "shown" note (`/api/note/`) 503 while the processors were busy,
which PageSpeed reports as a console error. That note is now never refused
(`web/bot_limit.py` ALWAYS); it is a tiny write that costs nothing to answer.

**Two links named alike.** The header's Ask Rip (Rip himself) and the footer's
link to the page that explains him were both "Ask Rip". The footer's now says
"About Ask Rip" (`site.nav.askrip` under Copy in Admin).

**First byte, profiled on the copy.** The home page kept whole answers in about
5 ms. Built again when its two minutes are up, from the kept lists, it takes
65 to 190 ms. After the owner edits something, an update or a theme change, the
kept lists go too (`pagecache.forget`, the static files' version in the key)
and the first visitor's home page takes 0.5 to 1 s (4 s once, when every list
was cold), most of it the popular sets rows (`compact.set_rows`) until
warm_pages runs, within five minutes. A product page (never kept) takes about
60 ms. So the site's own work is a small part of a 1.3 s first byte most of
the time; the rest is the way to the server, redirects (counted in first byte)
and the two web workers waiting while the reader keeps the processors busy.

Not done: brotli for the static files (a new dependency, and Caddy's own
compression); the affiliate network's script (`dwin2`), which needs a real tap
on a buy link to check after any change; Trusted Types; smaller search and bag
icons (the 96px masks are what sharp phone screens need). Not verified: the
real visitors' figures, which Google reports over 28 days.

### Nobody waits for a page, and updates that do not stall the site (21 Dec 2026)

The owner, of the live site: "it feels like it runs like shit", then "still
running a bit choppy, slow loading, not responding". His Server health log of
that day showed five things, each fixed here.

- **Kept pages ran out before the next visit.** The home page was opened less
  than once a minute and its copy was good for two minutes, so most visitors
  had it built for them: 0.4 to 1.1 seconds on the live server, a list page
  0.75. Now a copy past its time is still given at once and a fresh one is
  built behind the visitor, in a thread of the same web worker
  (`pagecache.refresh_behind`), for the next. A copy is never given older
  than 12 minutes (`pagecache.OLDEST` of `RIPRAPTOR_PAGE_CACHE_SECONDS`).
  Only a person's visit starts a build, one at a time in a worker and one at
  a time for a page; a bot is given the copy and no more. The jobs now warm
  the home page and Deals as well and build each warmed page again from 8
  minutes (`pagecache.due`), so those never run out. The owner chose it,
  told that prices on these pages can be about ten minutes behind our
  records; a product's page is never kept. `RIPRAPTOR_PAGE_REFRESH_BEHIND`
  turns it off; the tests run with it off.
- **Every cache write listed the whole cache folder.** Django's file cache
  lists its folder before each write, to see whether it is full, and deletes
  an entry that has run out only when it is read again. Most of this site's
  entries never are, so the folder sat at its 20,000 and each write cost
  about 20 ms on a development machine: a Page not found, which asks the
  database nothing, took 116 ms on the live server. Now a process looks at
  how full the folder is at most once a minute, and `warm_pages` deletes
  what has run out every ten minutes (`ripraptor/filecache.py`). A write
  costs about 0.1 ms whatever the folder holds. Server health's log now says
  how many entries the folder holds.
- **Addresses that do not exist built the whole page.** 14.7 a minute, a
  tenth of the website's time. The Page not found for an address the site
  has nothing like is now kept and given as a copy (`web/errors.py`). A
  product or set that has gone still gets its own helpful page, as before.
- **Searches were a third of the website's time**, 4.1 a minute at 1.3
  seconds, most by scripts passing as browsers. A search's page is now kept
  like a game's (`views.search_kept`), and each person given the copy still
  counts once: the copy's token is swapped for one of their own
  (`pagecache.own_search`). Rip's own lists, a page fetched ahead of a tap
  and the signed-in owner's are built as before.
- **Each update stalled the site for twenty minutes.** New code must never
  read what old code kept, so an update restarted the site, emptied the
  cache and only then built every list and page again, with visitors
  waiting on two web workers. Now each update keeps its entries in a folder
  of its own (`ripraptor/caching.py`, `releases/<name>` in the cache
  folder). `install.sh` builds the new version's lists and pages there
  first, at low priority, while the old version still answers from its own;
  then names the release (`manage.py cache_release use`), restarts the web
  server and deletes what the old version kept (`cache_release prune`). If
  the release cannot be named the update empties and fills the cache as it
  did before.

Measured on the large test copy, on a development machine (the live server is
several times slower): the first visits after an update took 4.4 s (home),
3.0 s (Deals), 2.7 s (Drops) and 1.1 s (a game) the old way, and 0.01 s each
the new way, with the old version answering in 0.01 s throughout the build.
A person's visit to a copy past its time was answered in 0.03 s and the copy
was fresh within four seconds. A repeated search fell from 0.84 s to 0.015 s,
a repeated Page not found from 0.06 s to 0.006 s.

Not done: the query that sorts a search's matches by price is still the slow
part of a first search (it reads every shop's price of every match), and a
script that never asks for the same words twice is not helped by a kept
page. Stopping scripts searching at all needs a check that only a real
browser passes, which is the owner's call. The update's other steps still
use a processor for some minutes, so the bot limit can turn bots away while
one runs. Not verified: the live server's own figures, until the owner sends
Server health's log after the update.

### Lists that answer at once (20 Dec 2026)

The owner, with phone screenshots of the switches and type bubbles above a
list: "Sliders take too long to respond and maybe the results should show
that they are responding/loading somehow until its search is complete. Can
filters react quicker? Could types somehow show the count of product types
inside these bubbles".

- **It shows it is loading** (`static/js/browse.js`, site.css
  `.list-progress`). When a switch, type bubble or filter changes a list in
  place, a thin orange bar along the top of the screen starts at once,
  creeps on while the list comes and fills as it lands. The list fades
  further while it waits (`--opacity-waiting`, now 0.4). The bar moves only
  by transform, on the motion tokens. Under reduced motion it stands full
  width, still, until the list is in.
- **Lighter loads** (`web/browse_part.py`). browse.js asks with the header
  `X-Browse-Part: list` and gets back only the title, the list
  (`<div data-browse>`), the parts that follow it (`data-browse-also`) and
  the dock. That is about 8 KB on the wire instead of 31 KB, and less to
  parse on a phone. The templates mark each part with a pair of comments
  (`<!--rr-browse-->`, `<!--rr-dock-->`, `<!--rr-also-->`), so the parts are
  cut from the page as rendered, or as the page cache keeps it, without
  parsing it. Every page with a list says `Vary: X-Browse-Part`. Without the
  header (no script, a crawler, a full load), nothing changes.
- **Counts and pictures in the type bubbles** (`web/views.py` `kinds_in`).
  Each bubble says how many products of its kind the list holds with every
  other choice, so "Booster packs 26" follows the switches. A kind the list
  holds none of stays in its place, faded. All shows the whole list. Each
  bubble's picture is the list's own newest product of that kind with a
  picture, so a Pokémon search no longer shows a Star Trek box. It is one
  query, a window over the list's products, and it stands in for the list's
  own count, so a list costs no more queries than before. The type filter
  now comes last in the list's chain of choices, so the counts can see every
  other one.

### What people asked Rip for, made findable (20 Dec 2026)

From the owner's What Rip couldn't find page. Most of the products it listed
as missing were on the site under other words.

- **One word, two spellings, and collectors' short names**
  (`catalogue/search.py` `WRITTEN_ALSO`). "Pokémon Centre ETB" found 9
  products and "Pokémon Center ETB" 65, as shops write it both ways. Now a
  search word also matches its other ways of being written: centre and
  center, LOTR (The Lord of the Rings), UPC (Ultra Premium Collection), SPC
  (Super Premium Collection), SWU (Star Wars Unlimited), PC (Pokémon
  Center) and FF (Final Fantasy). "lotr food" finds the Food and Fellowship
  Commander deck. Only the search's words are read this way, so no product
  is built again. The spelling fix never swaps such a word for another.
- **Rip offers the closest products** (`web/rip_list.py`
  `closest_matches`). Rip's list builder said "I couldn't find this" for
  "Gem Pack Vol.7 CBB7C Misty Psyduck" and "Marvel Super Heroes Commander Kit
  Wakanda Forever", both on the site. When no product has every word, a row
  now offers the closest, as the search page does: the kind of product
  dropped first, then the products with most of the rarest words. It says
  so, and none is ticked, as the nearest can be another edition. Rip writes
  names as they are spelt, so he never respells one ("Pokémon Lego" is not
  "Pokémon Legion"). An alert ("tell me when it drops") still takes only the
  product named.
- **The cheapest over a budget** (`web/views.py` `_browse`). "ETBs under
  £50, in stock" ended on Nothing matches while the cheapest in stock was
  £60.84: the price limit was tried against every product before the kind,
  the game and the stock were. It is now tried last, so a list with nothing
  under the limit shows its cheapest, cheapest first, saying "Nothing under
  £50 right now, so these are the cheapest." A sort chosen is kept.
- **Several games in one request** (`?games=pokemon,digimon`). The owner:
  "If someone asks for ETBs under £50 on Pokemon and Digimon, then filters
  should be able to match that." Rip reads every game named, and the list
  holds those games only, says "Pokémon and Digimon only.", and keeps them
  through every sort and filter. Its first game choice names them, then
  each game on its own. A game picked from the Game menu is the list's game.
  At most six games at once (`views.GAMES_MOST`).

## Search as you type

The search box shows results while the visitor types, with the cheapest
delivered price and stock for each, from `/api/search/`. The form still
submits to the full results page, so search works with JavaScript off. The
"Checking lowest prices" message and the "All results" link are editable in
admin. A set the words name comes first (`suggest_sets`, two at most, from the
same cached index): "pokemon delta re" offers the Delta Reign set, and
"delta reign etb" opens its page with ETBs chosen. A set needs a word of its
own name, three letters at least while half typed, so "pokemon" alone offers
no sets.

## Project layout

| App         | What it holds |
|-------------|---------------|
| `catalogue` | Games, sets, products, retailers, listings (one retailer's offer for one product), daily lowest prices and click counts. Price queries live in `catalogue/pricing.py`, search in `catalogue/search.py`. |
| `content`   | Editable site wording (`SiteContent`), its defaults in `content/registry.py`, and the `{% copy %}` template tag. |
| `web`       | Public views, templates, CSS, the font and the favicon, the owner's dashboard, and the admin pages Things to check, Crawl health, Insights and Your data in Excel. |
| `inbox`     | Message us, shop enquiries and shop outreach. |
| `guides`    | Guides and the Fair Price Checker: guides written in Admin, their checks, pages and counts. |
| `twostep`   | Admin sign-in security: two-step login with an authenticator app, and the block after 10 wrong tries. |

Checks before a commit: `python manage.py test` and
`python -m pyflakes ripraptor catalogue content web inbox guides twostep`.

## Editing site wording

Almost every sentence, heading and button label on the public site is stored in
the database and edited in **Admin > Site wording**.

- **Site text** lists everything except legal wording, in the order it appears
  on each page. Filter by page, by type (heading, short text, paragraphs,
  button label) or by whether it has been edited. Search by key or wording.
- **Legal and disclosure text** holds the commission and independence
  statements and the price disclaimer. They are kept apart so they are not
  changed by accident, can't be left empty and are always shown.

Each item shows where it appears, the default wording, and any placeholders it
supports. Placeholders such as `{price}` or `{retailer}` are filled in when the
page is shown, for example `Buy for {price}` becomes "Buy for £44.99".

To undo an edit, tick **Restore default wording** and save, or select several
rows and use the **Restore default wording** action. Unticking **Use this
wording** shows the default but keeps your edit for later.

Saving checks the wording and explains any problem: em dashes, unknown
placeholders, HTML, or line breaks in one-line text are rejected.

Edits show on the next page load. There is no cache to clear.

### Category text: your own words under a game's or a kind's page

**Admin > Site wording > Category text** (also on the Admin home under Site
text; `content.models.CategoryText`, `content/category_text.py`) holds your
own words for a game's page, or for a game's page of one kind such as its
booster boxes: paragraphs (a blank line starts a new one) and questions with
their answers. The owner's growth brief, 14 Dec 2026: category content goes
below the product grid, never above it. So the paragraphs show under the
products, in the page's About after the site's own line of figures (on the
compact game page, an About of their own after the cheapest of each kind), and
the questions follow the page's own, in its FAQ data for search engines too.
One entry a page; untick **Show on the site** to keep it without showing it.

Saving checks the words, questions and answers against the house style
(`guides.text.style_problems`): no em dashes, exclamation marks, HTML or the
phrases the site never uses. A save or delete shows at once: the cached words
and every kept page are dropped (`category_text.forget`).

**Links** are written `[the words](/the/page/)`, to the site's own pages only,
by their address (`/games/pokemon/booster-boxes/`) or in full
(`https://ripraptor.com/...`). Saving refuses a link to another site or to an
address with no page. In a question's answer a link shows as its words alone.
Ben's handover, 14 Dec 2026: the category copy comes "with link markers for
you to wire to live pages". Once the Fair-Price Index is published, the About
section also links to it, below the products.

**The written copy.** `content/data/category_copy.json` holds the copy
written for eight pages on 14 Dec 2026: Pokémon booster boxes, Elite Trainer
Boxes, booster packs and tins, and the booster boxes of Digimon, Dragon Ball,
Cardfight Vanguard and Weiss Schwarz. Each has three paragraphs, a line of
links and four questions.

```sh
python manage.py load_category_copy
```

adds each page's text and questions, and the update runs it. It only ever
adds: a page that already has a Category text entry is left exactly as it
is, shown or not, so your edits in Admin are never written over. To take one
off the site, untick **Show on the site**: an entry you delete comes back
with the written copy at the next update. A link to a page that is not live
(a game with no page of that kind, a guide not yet published) is left out of
the line of links, and the rest still show.

### What is not editable in admin

Short functional labels tied to data stay in code: stock statuses (In stock,
Pre-order, Out of stock) and product types in `catalogue/models.py`, filter and
sort labels in `web/views.py`, relative times ("18 minutes ago") in
`web/templatetags/ripraptor.py`, screen reader hints such as "(opens in a new
tab)", and the static `500.html` page, which must work when the database does
not.

### Adding a new piece of wording

1. Add an `Entry` to `content/registry.py` with a key starting with its page,
   for example `product.delivery_note`.
2. Use it in a template: `{% load sitecopy %}{% copy "product.delivery_note" %}`.
   For numbers, `{% copy_count "browse.count" total %}` picks the `.one` or
   `.other` key.
3. Run `python manage.py sync_site_content` (it also runs after every
   `migrate`). Existing edits are never overwritten.

The test suite fails if a template uses a key that is missing from the
registry, or if any default contains an em dash or an exclamation mark.

## Changing the look

Every colour, size, radius and spacing value is a CSS custom property in
`web/static/css/tokens.css`. `site.css` uses nothing else.

**Dark mode** (the owner, 23 Nov 2026: "make sure it doesn't leave shit
looking products ... make sure it looks amazing"). The last block of
`tokens.css` gives every colour token a second value with
`light-dark(light, dark)`. The page follows the phone or computer by itself
(`color-scheme: light dark`), with script on or off. The footer's Appearance
choice (System, Light, Dark; `site.js`) overrides it either way: the
choice is kept in the browser as `ripraptor.theme` and put on `<html>` as
`data-theme` by the small script in the head (`includes/theme_head.html`)
before the first paint, so no page flashes the other look. A browser too old
for `light-dark()` skips the block and stays light, and is never shown the
choice.

On a phone the header has a **Light or Dark button** where Swipe used to be
(the owner, 1 Dec 2026: "remove the swipe icon from mobile and use the space
for a light/dark mode toggle"). It shows the moon and Dark on a light page and
the sun and Light on a dark one; a tap switches and keeps the choice exactly
as the footer's Light or Dark does. `site.css` picks which of the two buttons
shows, from the choice or the device, so the right one is there before the
first paint. It only shows where the head script finds the browser can switch
(`can-theme` on `<html>`), so without script there is nothing to tap. Swipe
is in the footer for phones, and stays in the menu from a tablet up. Wording:
`site.theme.dark`, `site.theme.light`, and what a screen reader hears,
`site.theme.to_dark` and `site.theme.to_light`.

- To change a dark colour, change the second value of its token. The first
  value is the light look and must match the token's value further up
  (`web/tests_dark_mode.py` fails when they differ, and when a dark word
  colour falls under 4.5:1 on the dark page).
- **Product photos stay on a light ground.** Shops' photos have white
  backgrounds, which the picture wells blend away (`mix-blend-mode:
  multiply`); on a dark well that blend turns a photo to mud. So every well
  a photo sits in takes `--color-well` (light in both modes, a shade softer
  in the dark) and is marked `color-scheme: light` in `site.css`, which keeps
  everything drawn on it light too. A new place that shows a product photo
  must be added to that rule; the test checks every blended well is in it.
- The ink panels (the drop spotlight, the watchlist poster, Amazon's button)
  and the orange deals poster are marked light for the same reason: they are
  dark or orange with their own words in both modes.
- The share pictures, emails and Django Admin are not part of it: Admin has
  its own dark mode.

| To                           | Change |
|------------------------------|--------|
| Reduce the corner radius     | `--radius`, `--radius-tag` |
| Make pages denser or roomier | `--density` (1 is the default, 0.875 is denser) |
| Change the accent colour     | `--color-accent`, `--color-accent-soft` |
| Make product titles bigger   | `--text-product-title` |
| Widen the page               | `--page-width` |
| Change heading or price width | `--stretch-display`, `--stretch-price` |
| Change every gap at once      | `--space-1` to `--space-8` and the `--rhythm-*` tokens |

Spacing follows the golden ratio (`--phi`, 1.618). The scale steps from a
1rem base by phi in both directions (0.25, 0.375, 0.625, 1, 1.625, 2.625,
4.25 and 6.875rem). Every page uses the same four gaps: `--rhythm-section`
between sections and before the footer (2.625rem on phones, 4.25rem from
tablet width), `--rhythm-title` from a heading to its content (1rem),
`--rhythm-page-top` from the header to a page's first heading, and
`--rhythm-control` between the stacked controls on game and search pages.
Gaps are measured glyph to glyph: a section heading's box starts at its
capitals and a line of text that ends a section stops at its descenders
(CSS `text-box`), so the gap after a line of text looks the same as the gap
after a card. Browsers without `text-box` show a few pixels more.
Where two columns sit side by side (the product picture beside the price
box, the price history beside the details, a card's picture beside its
text column) they split 61.8 to 38.2 (`--split-major`, `--split-minor`).
On a card the Save button keeps its own width outside that split.
The price box keeps to what helps a decision (the owner, 12 Nov 2026: "make
sure there's not too much clutter on there ... as long as it looks nice and
tidy"): the price and its Price check, delivery, the RRP, one line for the
packs, the price of each and the price a card ("36 packs, £4.23 each · 42p
a card"), Buy now, the shop's code, Compare prices, stock and when the price
was checked, then Save, Track price, Share and Add to list as one row of
equal buttons, each its icon over its word, and Ask Rip. The second shop is
not ranked again in the box (the price list under Compare prices has every
shop), and the packs are said under the product's name only when the box
cannot say them (no shop prices it now).

Every rounded card, the price box included, has the same inner edge
(`--card-pad`).

The header puts the logo at the content's left edge on every page and at
every width, with the menu on the right. There is no back arrow: browsers
have their own. Under 60rem the search box has its own row under them.

The typeface is DM Sans (the owner's choice, 30 Oct 2026; Archivo before),
self-hosted from `web/static/fonts/` (SIL Open Font License), so there are no
requests to Google Fonts. The file is Google Fonts' Latin one, with every
weight and optical size: small text is drawn a little wider and looser,
headings tighter. DM Sans has one width, so nothing on the site is condensed,
and no tabular figures, so the drop countdown keeps each two-digit part two of
the widest digit wide (`--countdown-digits`) to stop the line moving as it
ticks. Change it in `tokens.css` (`@font-face` and `--font-sans`), the font
preload in `web/templates/web/base.html` and the emails' fallback list in
`web/templates/web/email/base.html`, then redraw the badge ("The RipRaptor badge").

The logo is `web/static/img/logo.png`, served as `logo.webp` (the same
pixels, lossless, half the bytes) to browsers that take WebP, through
`web/templates/web/includes/wordmark.html`. Replace both files to change the
logo everywhere. Since 8 Nov 2026 it carries a TM (the owner applied to
register RipRaptor as a UK trade mark): the owner's artwork, flat orange on
white, with the white turned transparent and cropped to the same 1200 by 304
as before. The footer reads "RipRaptor" with a TM too, and the Terms page's
"Using RipRaptor" section (`terms.use.body`) asks others not to copy the
prices or pages in bulk or collect them with scripts, and not to use the name
or logo as their own. Only switch TM to (R) once the mark is registered. The favicon is
`web/static/img/favicon.png`. The home screen icons (`icon-192.png`,
`icon-512.png`, `icon-maskable-512.png` and `apple-touch-icon.png`) are
made from `web/static/img/mark.png` by `python manage.py make_icons`; run
it again after changing the mark and commit the files.

## Prices

**A corrected match clears the history it made (6 Dec 2026).** Each day's
row of the daily record (`DailyLowestPrice`) says which shop listing set
it (`set_by`, a plain number so deleting a listing never searches the
record). When a wrong match is corrected, by any Hide (the owner's tap,
Things to check, Claude, the autopilot, a data file), Not this product,
Move to another product, unticking show on site or moving it in Admin,
undoing an automatic link, the eBay tidy-up or a listing found not sealed
after all, the past days it set go from the record, and today is worked
out again (`pricing.forget_listing`). Days recorded before 6 Dec 2026 say
nothing about who set them, so those whose price is one the listing is
known to have had (its own now and at each restock) go too, as
`forget_low` does for a members-only price. A day goes rather than taking
another shop's price, since no one knows what the next shop charged that
day; a day another shop set at the same price stays. A hidden or moved
listing keeps its days (`Listing.forgotten_lows`), and Show, Undo or a
move back puts them back (`remember_listing`, `restore_days`); Not this
product keeps them in its undo. The owner, answering a press question on
"what happens to the affected prices and price history when an error is
corrected", when only today's low was worked out again. Tests are
`catalogue/tests_history_fix.py`.

**Usual UK prices** (`/prices/` and `/prices/<game>/`, `web/price_list.py`;
the owner, 20 Nov 2026, choosing to make visible what the site already knows
so RipRaptor can be the UK price benchmark). The usual UK price is the Price
check's own average: the cheapest delivered price we recorded each day
(`DailyLowestPrice`), averaged over the last `fair_price.WINDOW_DAYS` days,
given once at least `MIN_SHOPS` UK shops list the product and there are
`MIN_DAYS` days of prices. Cardmarket and the RRP still inform the Price
check's verdict but are never shown as the usual price.

- On a product page it is one line under the cheapest price, "Usual UK price
  £x" (`usual_line.html`), with "Check a price you were offered" opening the
  Fair Price Checker with the product chosen, while the Guides are live.
- `/prices/<game>/` lists every product whose Price check rests on that
  record (`price_basis` record or both, kept hourly by `refresh_bands`): the
  usual UK price, today's cheapest delivered price, the Price check chip and
  the RRP, newest set first, 100 a page, with when today's prices were
  checked and how the figure is worked out. Each kind the game has products
  of has its own page at a clean address, `/prices/<game>/<kind>/` (such as
  `/prices/pokemon/booster-boxes/`, `price_list.kind_url`; the owner, 12 Dec
  2026), with its own title ("Pokémon Booster Box Prices, cheapest delivered
  in the UK", `browse.prices.kind_*`), heading, description, breadcrumbs and
  canonical address, in `sitemap-prices.xml`. The old `?type=` address
  answers with a 301 to it, the page number kept, and a kind the game has
  none of goes to the game's list. The chip is
  the same whichever shop is cheapest. A table from a tablet up, labelled blocks on a phone. One
  query for the rows and one for the count, however many products.
- `/prices/` lists the games with a list. Both are in the sitemap and the
  footer links to them as "Usual UK prices".
- **What search engines and AI assistants are told** (the owner, 20 Nov 2026:
  "are ai bots and search engines going to know about these things"). The
  how it works page has two more Why RipRaptor points, The usual UK price
  and Help for new buyers, and a Questions people ask section
  (`views.about_faq`, `about.faq.*` in the registry) in the words people put
  to a search engine or an AI assistant: where to compare UK sealed prices,
  a comparison site with an AI assistant, what a box usually costs, whether a
  price is fair, other languages, freshness and that nothing is sold here.
  The same questions are given as schema.org FAQPage, word for word, and in
  `llms.txt`, which also lists each game's usual UK prices page. The points
  and questions about the guides and the Fair Price Checker are said only
  while a guide is published (`NEED_GUIDES`). Nothing claims to be the only
  or the first: a claim about other sites must be checked before it is made.
  The owner, 11 Dec 2026 ("Do we tell AI sites like ChatGPT ... that
  RipRaptor can search by image, ... voice note, ... a barcode scanner, ...
  there's no paywall"), chose to say both and name no other site: a Search
  your way point (type, say, photograph, or scan where the phone can read
  barcodes) and two questions, Is RipRaptor free to use? (no subscription,
  paywall or account) and Can I search by photo, voice or barcode?, on the
  page, in its FAQPage and in `llms.txt`. llms.txt's first line stays in the
  owner's own words of 4 Dec 2026.

- A **listing** is one retailer's offer: product link, item price, delivery
  charge for one item to a UK address, stock status and when it was last
  checked. The delivered price is worked out by the database.
- The **cheapest delivered price** only uses listings that are in stock or on
  pre-order and were checked within `RIPRAPTOR_STALE_AFTER_HOURS` (72 by
  default). Older listings still appear on the product page, marked as not
  checked recently.
- Custom importers should call `catalogue.pricing.record_check(listing,
  price=..., delivery_cost=..., availability=...)` after checking a retailer.
  It updates the listing and today's lowest price. The built-in Shopify and
  CSV importers are in `catalogue/importers.py`.
- Unchanged offers are stamped, not rewritten. When a shop read finds the
  same price, delivery, stock state and link a listing already holds, only
  its last checked time moves, 500 listings to one short write, before each
  progress note on the run (every 250 offers), at the end, and when the read
  fails part way. Only offers that change something go through
  `record_check`, so a read of a large shop writes a few dozen rows instead
  of thousands.
- A product with several offers in one read (a page's variants, or two pages
  that share a barcode) has its listing written once, from the best offer:
  the cheapest in stock or on pre-order, else the cheapest. A page's offers
  are held until the read moves to the next page, and an offer from another
  page than the one the listing links to waits for the end of the read
  while that page is still to come. So a dearer first variant never prices
  the listing for a moment, never records a false restock, and a read that
  finds what the last one did changes nothing. eBay's offers name their
  product and are written as they come. The run counts each product once.
- Wrong links. A shop's link keeps the Shopify variant it selects
  (`?variant=...`), so each variant of one page is its own listing and one
  variant never takes over another's. A link to the bare page is taken by a
  variant only when the variant's title names that product in full. A shop's
  category page (`/collections/...` without `/products/`, or a section such
  as `/shop/pokemon/japanese/booster-boxes`) and a page whose data names
  several products are never a listing. And whichever way a page reaches a
  product (its link, a Yes waiting for a price, its name, eBay's search, the
  stockist finder), a title that plainly names another product never prices
  it: another game, another set code ("OP15" on our OP18 box), another
  language, a Pokémon Center edition against the shops' edition, a damaged,
  opened or unwrapped item ("Damaged", "Dent", "No Shrink", "Cut Seal")
  against the sealed one, another unit of sale (a case, a box, a pack, an
  Elite Trainer Box) or another number of packs ("3-Pack Blister" on a 1 Pack
  Blister). Only the shop's own barcode settles it the other way, when it is
  ours and a valid GTIN, and never on the unit a page is sold as
  (`matching.unit_conflict`). A barcode names a product line, not always the
  unit: a shop puts the box's barcode on the pack cut from it, and one barcode
  covers a set of four scene boxes and each box of it. The owner, 4 Dec 2026,
  of a single box at £64.95 shown as the cheapest price of our "Set of 4"
  (whose real prices were £150 and £180, both out of stock): "why doesn't it
  know that's a set of 4". So another unit of sale, another number of packs,
  another number in a set ("Set of 2" on our Set of 4) or one item where
  ours is a set of several refuses a page whatever its barcode, in the read
  and in the hourly tidy, which takes off the ones already filed. A title is
  a single pack when it ends on "Booster", whatever the shop writes after
  that (`matching.units`, `TAIL`: the game's name, a language, "Pre-Order",
  "Sealed"). The owner, 10 Dec 2026, of a shop's "The Hobbit Play Booster |
  Magic: The Gathering" at £12 on our Play Booster Box beside 17 shops at
  about £180: "it consistently gets booster box and booster pack messed up".
  Every title of that shop ends with the game, so none of its packs read as
  a pack. A count or a plural after the word ("Booster x30", "Boosters") is
  still no single pack. The game also comes off a title's end before it is
  scored or named (`GAME_SUFFIX`, only after a separator or in brackets), so
  the shop's box matches ours by name and a new product is not named after
  the game. When the tidy takes such a listing off, the days it set as the
  product's lowest go from the price history and today is worked out again
  (`pricing.forget_listing` with `at_most`): only the days at or under its
  price now, since a shop's box listing that took its pack's page set dearer
  days while it was the box. The last is
  the one rule that reads what a title leaves out: for a product named "Set
  of N", "All N" or "Set of all N" ("Twin Suns Deck Display (All 4 Decks)",
  added 4 Dec 2026 after one deck was shown as that display's cheapest
  price) the title must say several in some way (a count, a plural, all
  four, a box of six, a bundle, a display, a case), since a set of N is the
  same item N times and a title that says nothing of several is the single
  item's own. A page whose
  barcode is set aside this way is matched as one with no barcode, by its
  link or its name, so it can reach the product its title names. The
  pricing mistakes list and the autopilot's Checked follow the same rule.
  A barcode two products shown on the site carry names
  neither of them: a read matches such a page by its link or name instead. The rule is `matching.contradiction`; such offers are
  in the run's unmatched list with the reason. One eBay listing is only ever
  on one product.
- A price of £0.00 or less is not a price, whatever the stock state says (a
  shop opening a pre-order before pricing it, a deposit variant, or a page
  that lost its price). Such an offer can only take an existing listing out
  of stock. It never makes a listing buyable, never moves its last checked
  time otherwise (so an old price ages out as usual), never changes its link
  or title, and writes no restock or price history. When a product has
  priced and unpriced variants in the same read, only the priced ones count,
  whatever order the shop lists them in. No new listing is made from such an
  offer; it appears in the run's unmatched list ending "(no price)".
- Run `python manage.py snapshot_daily_prices` once a day (for example from
  cron) so price history and "Price drops this week" have no gaps.
- Retailer affiliate links: set **Affiliate link format** on the retailer, for
  example `https://network.example/click?id=123&url={url}`. All outbound links
  go through `/go/<listing id>/`, which counts the click (no personal data is
  stored) and redirects. Formats for programmes the owner has joined are also
  in `AFFILIATE` in `setup_shops`, set on a shop that has none so one changed
  in admin is kept. Zatu pays through Impact since 2 Dec 2026, when its
  programme left Rakuten Advertising: its format is Impact's tracked deep link,
  `https://zatugamesltd.onepath.io/c/7918262/4136553/59855?u={url}`, the
  product's whole address (its query string too) encoded in `u`. A shop whose
  format is still one its programme left behind (`AFFILIATE_LEFT`, Zatu's
  Rakuten link) gets the new one at the next update; one the owner changed in
  admin is kept. The address wrapped is the shop's own: another network's
  link stored for a listing is unwrapped and the tags a network or campaign
  adds on the way in (Rakuten's `ranMID`, `ranEAID`, `utm_source=RAd` and so
  on, `clicks.LANDING_TAGS`) are left off, so only Impact's tracking reaches
  Zatu (the owner, 7 Dec 2026, of a test that landed with both). To check
  it: a Zatu offer passes through zatugamesltd.onepath.io and lands on
  zatu.com with `irclickid` in the address and no `ranMID`. The home page's Partners row links a shop's logo through its
  format too (`web/partners.py` `tracked`), so Zatu's logo is tracked.
- Clicks from people and direct hits (`catalogue/clicks.py`). A click through
  `/go/` is counted and carries our tracking (the affiliate format, eBay's
  campaign id, the Amazon tag) only when it is a GET with a Referer from our
  own site (ripraptor.com, www, the host in `RIPRAPTOR_SITE_URL`, the request's
  own host, and localhost when `DJANGO_DEBUG` is on), the browser does not say
  it is a robot or is prefetching (`Purpose`, `Sec-Purpose`, `X-Moz`), and the
  connection has made no more than 30 such clicks this hour (a one-way hash of
  the address, held in the cache for an hour, never stored with a click), and
  the browser has run one of our pages today: it carries the `rr_page` cookie
  (holding only "1", set for a day by the page's report that it was shown,
  `/api/note/?what=here`), or that day's visitor row says its browser ran a
  page. On 4 and 5 Nov 2026 thousands of clicks came from scripts that fetched
  our pages and followed their links with our page as the Referer, never
  running a page; these are now direct hits too (reason `page`). Each direct
  hit keeps why it was one (`OutboundClick.suspect_why`: `referer`, `page`,
  `prefetch` or `cap`). Anything else is never tracked. A connection over
  the hour's limit (`cap`: it came from our page in a browser that ran it)
  gets a 302 to the shop's plain address. Every other direct hit (no Referer
  from our pages, a browser that never ran one, a robot, a prefetch, a HEAD)
  is shown the **Continue page** instead (`web.views.gate`, from 8 Nov 2026):
  "Continue to {shop}", one button and a link back to the product's prices,
  with no shop address anywhere on it, `noindex` and never cached. Scripts
  that fetch our links to collect the shops' addresses then find none. The
  button posts a signed note (the listing and the saved click, good for an
  hour) to `/go/<listing>/continue/` (`go_continue`), which sends the
  visitor to the plain address with a 303 and ticks the click's
  **continued**; an old or altered note goes to the product page. The click
  stays a direct hit and is judged as before (`catalogue/automated.py`),
  since a script can press a button too. The dashboard shows how many
  pressed Continue each day beside the direct hits. The plain address:
  eBay's `mkevt`,
  `mkcid`, `mkrid`, `campid`, `customid`, `toolid` and similar are removed
  (the item id is kept), Amazon's `tag` likewise, and no affiliate format is
  applied. These are saved with **suspect** ticked, left out of every click
  count (Insights, popularity, heat, Trending now, the traffic explainer,
  `shop_report`), and shown on Insights as "Direct hits sent on without
  tracking" beside "Clicks from people" for the last 7 days. Robots that say
  so and HEAD requests are not saved at all. The trade-off: a person whose
  browser sends no Referer (strict privacy settings, some extensions), or
  who has JavaScript off, presses Continue once and reaches the shop, but
  without our tracking, so such a sale earns nothing.
  That is the price of sending eBay only clicks that could become sales.
  Emails therefore never link to `/go/`: the drop reminders link each price
  to the product page, where the reader presses Buy.
- A feed link that is itself an affiliate network's click (Awin's
  `aw_deep_link`, a CJ or Rakuten deep link) is followed only for a person's
  click. A direct hit goes to the shop address inside it (Awin's `ued`, CJ's
  `url`, Rakuten's `murl`) or, for Awin's `pclick.php` which has none, to the
  shop's front page.
- The Amazon and eBay search buttons on a product page go through
  `/go/search/<product slug>/amazon/` and `/go/search/<product slug>/ebay/`
  with the same check: a person gets the search with our tag or campaign,
  anything else the same search without it. They are saved as clicks
  against the site's Amazon or eBay shop when there is one (no listing was
  clicked); with none there is nothing to count them against.
  No public page carries the tag or the campaign id itself.
- Every click says where it came from and what was pressed (the affiliate
  click). `OutboundClick` keeps the **page** (`source`: home, product, game,
  set, search, deals, new, drops, watchlist, swipe or games, read from the
  Referer the click already needs), the **button** (`button`, from the
  link's `?b=`: `buy_now`, `price_list`, `lottery`, `card`, `deal`, `drop`,
  `drop_offer`, `coming`, `watchlist`, `swipe`, `amazon`, `ebay`), the
  product, the shop (and so the game) and the day's one-way visitor token
  (`visitor`, the same as the visit's `DailyVisitor` row, which changes
  every day and cannot be traced back), so the dashboard can count the
  visits that ended at a shop. Every link to a shop is drawn by the
  `go_link` template tag, which also gives Analytics its affiliate_click
  details (`data-click`, `data-click-shop`, `data-click-product`,
  `data-click-game`). Admin lists clicks by page and button.
- Presses on Compare prices (the product page's button, a card's "Compare N
  shops", a row card's Compare prices: `data-compare`) are counted on our
  own server too, as `DailyPageView` kind "taps" keyed `where:page`
  (`/api/note/?what=compare`, nothing about the visitor), so Buy now,
  Compare prices and a shop's row in the price list can be set side by side.
- **Sales.** A shop's affiliate link format can carry `{click}` where the
  network takes our own reference (Awin: `&clickref={click}`), and an eBay
  link with our campaign gets the click's number as its `customid`; the
  network's report then names the click. Admin, Affiliate sales, Import a
  network report takes the network's CSV of transactions
  (`catalogue/sales.py`): columns are found by heading (date, shop or
  advertiser, commission, status, order value, transaction id, click ref or
  custom id), a report with no shop column takes the shop chosen on the
  form, a sale already imported (same shop and transaction id) is updated
  rather than added, so importing again after approvals is safe, and a sale
  with a click reference is matched to that click and so its product and
  game. Only clicks from people can be matched. Nothing about the customer
  is read or kept.

## Putting it on a server

Quickest: a fresh Ubuntu 24.04 server, the domain's A records pointing at
it, then as root:

```sh
curl -fsSL https://raw.githubusercontent.com/Dimondb1/cardthing/claude/compassionate-edison-aot3li/deploy/install.sh | sudo bash -s ripraptor.com ripraptor.co.uk
```

The first address is the site. Any after it are other domains whose DNS
points at the same server: each one, with and without `www.`, on http and
https, forwards permanently to the site in one hop. Until 28 Nov 2026 only
ripraptor.com was named, so https://ripraptor.co.uk had no certificate and
every browser showed a connection error. Leave the extra names off and they
stop working.

The address is checked before anything changes: letters, numbers, dots and
hyphens only. On 26 Nov 2026 an update typed with a stray `~` after the
address wrote Caddy's settings for `ripraptor.com~`, and every visitor got a
blank page until `/etc/caddy/Caddyfile` was mended by hand; a mistyped
address now stops the update with a plain message. The website starts
gunicorn with `--no-control-socket`: gunicorn 25.1 added a control socket,
made in a folder the site may not write, which logged "Control server error:
Permission denied" at every start.

`deploy/install.sh` installs Python and Caddy, clones the code to
`/srv/ripraptor`, writes `.env` with a generated secret key, migrates,
collects static files, sets up the shops, starts the app and the
background reader as services, configures HTTPS for the domain (with
`www.` forwarding permanently to the address without it, so Google sees one
site rather than two copies; `http://www.` goes there in one hop, not two;
and request bodies over 25 MB refused before
they reach the site, which reads a whole upload before it can refuse one)
and schedules the cron jobs. The reader reads every shop on its first start. It also turns on Ubuntu's
automatic updates (`unattended-upgrades`: Ubuntu's security and ordinary fixes, installed each night at
02:10 UTC, and a restart at 02:40 only when one needs it, about a minute offline; the site and the reader
start again by themselves. 02:40 falls between the backup at 00:40 and the delivery checks at 03:30 and
04:30. Moving to a new Ubuntu release, such as 26.04, is never done automatically)
and a firewall (`ufw`) that lets in only the web (80, and 443 over TCP and UDP) and SSH (22 and any port
`sshd` is set to, allowed before the firewall goes on); a server that cannot run a firewall is told so and
the update carries on. Run the same command again to update. The repository must be
public (or the server needs a token) for the clone to work.

**Uploaded pictures come from Caddy (22 Dec 2026).** The owner, of the games' logos: "they are loading slowly".
A page asks for 60 to 90 uploaded pictures (game icons, banners, set logos, card pictures), and each one waited its
turn at one of the two web workers, behind the pages they were building. The update now writes Caddy's settings so
Caddy hands out any file that is there under `media/` itself, kept by the browser for a week as before. A file that
is not there, a folder and anything outside `media/` still go to Django (`web/media.py`), which answers as it did.
The update first makes `media/` readable by everyone and checks that Caddy's own user can read it and that Caddy
accepts the lines (`caddy adapt`). If either fails, the lines are left out and Django serves the pictures as before.
Banner pictures (a game's, a set's) are also kept the size they are drawn: when saved they are made WebP, at most
720 pixels on their longest side (`catalogue/uploads.py`), where they were kept as uploaded, up to 2 MB. The update
runs `manage.py shrink_banners` once for the ones uploaded before; it is safe to run again, and the old files stay
for any kept page that names them.

**Updating from Admin (22 Dec 2026).** Admin, Update the site has two buttons, Update the site and Restart the site,
with a progress bar, the last lines of the log and the log to download. Only a superuser sees it. The site itself
still can change nothing root runs: a button makes an empty file in `/run/ripraptor-control`, systemd sees it
(`ripraptor-control@.path`) and runs `deploy/control.sh` as root, which never reads what is in the file. It fetches
`deploy/install.sh` from GitHub, as the console command does, for the branch and domains the last console update
wrote to `/etc/ripraptor-update.conf`. So a break-in to the site or the owner's sign-in could start an update to the
code on GitHub, or a restart, and nothing else. The logs are in `/var/log/ripraptor-update` (root's, read by the
site). `install.sh` prints `== Step 4 of 10: ...` as it goes, which the bar reads; a new long stage gets its own
`step` line and `STEPS` goes up. One update runs at a time, from Admin or the console. The buttons are set up by one
update from the console.

**Who owns what.** The update runs as root; the site, the reader and the cron jobs run as `ripraptor`. Root
runs nothing `ripraptor` can change: the code, its history (`.git`) and the Python packages (`.venv`) belong to
root, and `.env` belongs to root with the `ripraptor` group allowed to read it (mode 640). `ripraptor` writes only
its data: `/var/lib/ripraptor` (the database, the shared cache, saved keys, backups), `media/` and `staticfiles/`.
Every `manage.py` step of the update runs as `ripraptor`, and root reads the few settings it needs from `.env` as
text rather than running it. Both services also run with `ProtectSystem=strict`, so they can write only
`/var/lib/ripraptor`, `media/` and `/tmp`. The first update after 24 Nov 2026 moved an existing server over by
itself: it made `.git` and `.venv` again as root (the new packages are built beside the old ones and moved into
place, so the site keeps running), set the ownership above and dropped root's old git exception
(`safe.directory`). Python's compiled files are made by root on each update, as `ripraptor` cannot write them
beside the code. The site starts gunicorn as `python -m gunicorn`, which a moved package folder still runs. The
site refuses to start with debug off and the secret key from `.env.example`, or one under 50 characters, and the
update replaces such a key with a long random one (staff then sign in again).

**Memory.** On a 1 GB server the site, the reader and the cron jobs share
very little room. On 14 October 2026 the server ran out, with no swap, and
the kernel killed the site's gunicorn: visitors could not load it for
about 30 seconds, and pages hung for a few minutes after. So the update:
adds a 1 GB swap file at `/swapfile` when the server has no swap (made
once, kept in `/etc/fstab`, with `vm.swappiness=10` so the site stays in
memory while there is room); has the kernel stop the reader before the
site when memory runs out (`OOMScoreAdjust` in both unit files; the reader
may use 100 MB of swap past its limit, then it is restarted); runs the
reader with two jobs at once on a server under 1.5 GB; and starts the
stock alerts at 3 past the tens, the search alerts at 4 past the
quarters and the Claude judge at 2 past the fives,
so no more than two cron commands start in the same minute. A 2 GB server
removes the squeeze altogether.

If the site was down, this prints a short read-only report: reboots, code
updates, restarts and crashes of the site, the reader and Caddy, when Caddy
could not reach the site, out-of-memory kills, locked-database errors,
memory, disk and what is running now, all in UK time. It changes nothing.

```sh
curl -fsSL https://raw.githubusercontent.com/Dimondb1/cardthing/claude/compassionate-edison-aot3li/deploy/why_down.sh | bash
```

An update that changes the database (a migration is waiting), or that
finds no copy from the last six hours, first shrinks the database and copies
it to `/var/lib/ripraptor/backups/` with `backup_db` (the newest five are
kept; see "Backups, timeouts and runs cut short" below). Other updates skip
both: each runs both processors hard for minutes, and an evening of updates
once met the hourly tidy and held the server at 100%. The nightly copy runs
whatever happens. While an update runs, the hourly tidy (`tidy_all`) leaves
its hour alone: it sees the update's mark, `/run/ripraptor-updating`, kept
fresh every half minute, and ignores one over ten minutes old. To roll back, stop the site and the cron jobs, copy the
backup over the live database and check out the previous code. The `-wal`
and `-shm` files belong to the database being replaced, so they go too;
left in place they would be applied to the restored copy.

```sh
sudo systemctl stop ripraptor ripraptor-worker cron
sudo rm -f /var/lib/ripraptor/db.sqlite3-wal /var/lib/ripraptor/db.sqlite3-shm
sudo cp /var/lib/ripraptor/backups/db.sqlite3.YYYYMMDD-HHMM.bak /var/lib/ripraptor/db.sqlite3
sudo chown ripraptor:ripraptor /var/lib/ripraptor/db.sqlite3
cd /srv/ripraptor && sudo git checkout <previous commit>
sudo systemctl start ripraptor ripraptor-worker cron
```

The manual steps:

The `deploy/` folder has everything for a small Linux server (a £4 to £6 a
month VPS is enough):

1. Clone the repository to `/srv/ripraptor` and run `sudo deploy/setup.sh`.
   It creates a virtualenv, installs requirements, writes `.env` from
   `.env.example` with a long random `DJANGO_SECRET_KEY`, sets who owns what
   as above, applies migrations, collects static files, loads the catalogue,
   installs systemd services for the app and the background reader, and the
   crontab.
2. Edit `/srv/ripraptor/.env`: your domain in `DJANGO_ALLOWED_HOSTS` and
   `DJANGO_CSRF_TRUSTED_ORIGINS`, then `sudo systemctl restart ripraptor`.
3. Install Caddy, put `deploy/caddy.Caddyfile` at `/etc/caddy/Caddyfile`
   with your domain, and reload it. Caddy fetches the HTTPS certificate.
4. Create an admin user: `sudo -u ripraptor bash -c 'set -a; . ./.env; set +a; .venv/bin/python manage.py createsuperuser'`.

Static files are served by the app itself (WhiteNoise) with hashed names
and long cache headers, so no separate static hosting is needed. Uploaded
product images live in `media/`; back that folder and the database up.

## SQLite

The database is one SQLite file shared by the web app, the cron jobs and any
command you run by hand. It runs in WAL mode (write-ahead log), so readers
never wait for a writer and a writer never waits for readers; only two
writers queue, and the busy timeout is 20 seconds, so a short write waits
rather than failing with "database is locked". The three tidy commands
commit after each product or group rather than holding one transaction
across the whole table. The few writes a visitor's request makes (page
counts, clicks) are best effort: if the file is still locked after one busy
wait, the count is dropped and logged, and the page or the trip to the shop
goes ahead.

Two extra files sit beside the database: `db.sqlite3-wal` holds changes
not yet folded into the main file and `db.sqlite3-shm` is its index. Never
copy the database with `cp` while anything is running: the copy misses
whatever is still in the `-wal` file. Stop the site and the cron jobs
first, or use SQLite's own backup (`sqlite3 db.sqlite3 ".backup copy.sqlite3"`),
which reads a consistent snapshot. Never delete the `-wal` file by hand.

## Reading schedule

Each shop carries its own reading schedule, shown under Reading on the
shop's page in Admin > Retailers:

- **Read every (minutes)** is how often the shop is read. It can be changed
  straight from the Retailers list. `setup_shops` sets Shopify shops to 45
  minutes and everything else to 60, once: only shops never read on a
  schedule and still on the default are changed, so a value you set stays.
  The hourly run rounds it to whole hours: up to 75 minutes is every hour,
  76 to 135 every two hours, and so on. A shop that takes a long time to
  read is read less often, never more than a third of the time: a read that
  took 30 minutes is next due 90 minutes after it ended.
- **Next read** is when its turn comes. The background reader and
  `import_prices --due` stamp it before reading, so a read that crashes is
  not retried in a loop.
- **Failed reads in a row** and **waiting after errors until**: after a
  failed read the shop waits 5 minutes, then 10, 20 and so on up to 6
  hours, and is read again once both that wait and its usual interval have
  passed. A shop that says it is being asked too often (HTTP 429) waits at
  least 30 minutes, and longer when the doubling has gone past that. A read
  that stops on an error nobody foresaw counts as a failed read too, and the
  run carries on with the next shop. One read that works clears both.
- **Reading paused** keeps the shop out of every scheduled read and out of
  the ten-minute stock checks. Reading it by name (`import_prices <slug>`)
  still works. **Why reading is paused** is a note beside it.
  `setup_shops` pauses a shop listed in its `PAUSE` once, with the note, and
  never again: Goblin Gaming, paused on 23 Nov 2026 because its Cloudflare
  check sometimes blocks the reads. Untick Reading paused to try it again.
- **Closed for now**: a Shopify shop whose website is behind its password
  page answers HTTP 401. That read takes the shop's prices off the site
  (`Retailer.closed_since` keeps its listings out of the prices shown; their
  stock is left as it was, since a read that failed never takes anything out
  of stock) and the shop is looked at again in 24
  hours, without counting as a failing shop: no growing wait, no daily
  warning, the log says so once as a warning. Its Crawl health row says
  "Closed for now: the shop's website is behind its password page, looked
  at again" with the time, and a paused shop's row shows its note. The
  first read that works once it reopens brings the prices back.

### Asking shops politely: limits, backoff, cooldowns and approved feeds

The owner, 14 Dec 2026: "implement retailer-specific rate limiting, exponential
backoff and persistent cooldowns. Respect Retry-After headers. Log the response
headers and first 500 characters of sanitised error responses for HTTP 403 and
429 errors. Never mark products as out of stock following an unsuccessful
import. Support retailer-approved alternative product feeds."

- **Trying again** (`importers.open_with_retries`, used by every shop request):
  a busy shop (429 or a 5xx) or a dropped connection is asked again after 2
  seconds, then 4, doubling up to a minute, each wait a random 50 to 100% of
  that so readers that failed together do not return together. A shop's
  **Retry-After** (seconds or a date) is waited out when it is 30 seconds or
  less; a longer one is not spent holding a slot: the request fails at once and
  the shop cools down for that long. A **403** is never asked again.
- **Logged**: a 403 or 429 writes a warning with the address, the answer's
  headers (none that may carry a cookie, session, key or token) and the first
  500 characters of the answer, scripts, styles and tags taken out, addresses,
  email addresses and long tokens blanked. A read's warnings are kept on its
  run (Admin, Import runs).
- **Cooldowns** (`catalogue/shop_limits.py`): a 429, a 403 or a Retry-After
  over 30 seconds from a shop's own address (or its approved feed's; never a
  picture's CDN or another site) starts one at once, for the Retry-After when the shop gave
  one, else 30 minutes after a 429 or an hour after a 403, doubled for each
  failed read in a row before it (four doublings at most), between a minute
  and 12 hours. It is kept on the shop (**waiting after errors until**, so no
  read, stock check or pre-order look is planned for it, across restarts) and
  in the shared cache by the shop's web address, so a request to it from
  anywhere (a read part way through, a stock check, the delivery check, the
  stockist finder) is refused before it is sent. A failed read never shortens
  one. **Read now** on Crawl health ends it.
- **A shop's own wait between requests** (Retailer, Reading: **Wait between
  requests**, 0 by default): for a shop that asked us to go slower, on top of
  the usual one request a second for a Shopify shop.
- **Stock is never taken out by a read that failed.** Only a read that reached
  every page of the shop and found something marks what it no longer lists as
  out of stock. A page, the newest products or a product read on its own that
  could not be read (a 429, a cooldown, a timeout) leaves the products it would
  have shown as they were, and so does an answer with no products at all.
- **Approved product feeds** (Retailer, **Approved product feed** and **Feed
  approved by**): a feed the shop has approved for us (CSV with Google Merchant
  or Awin columns, or Google Shopping XML) is read instead of a Shopify or
  website shop's own pages, as its whole range, and the shop's pages are then
  never asked one by one: no stock checks, pre-order looks, barcode reads or
  stockist searches.

The background reader reads each shop when its next read comes. When it is
not running, the hourly cron runs `import_prices --due`. A shop's next read is counted
from the start of the run that read it, and each run also reads a shop
whose next read falls within 15 minutes of its start, so a run that starts
a few minutes late (waiting for the stock watch, say) does not push a shop
read every 45 or 60 minutes to every other hour. A shop still waiting after
errors is never read early. The run checks again after each shop so one
that comes due during the run is read too. eBay and Amazon keep their own
once-a-day limit inside the import: their hourly turn only retries a read
that failed. `import_prices` with no slug and no `--due` reads every shop,
as before. Insights shows each shop's schedule under Shop health, and a
shop counts as not updating when its last good read is older than 6 hours
or two of its intervals, whichever is longer.

### Laptop helpers: reading many shops at once from another computer

The owner, 14 Dec 2026: "is there any way if the server gets too busy if this
laptop is available this laptop could speed read the sites instead and feed
ripraptor to help out", then "The idea is that a laptop could do way more shops
at the same time".

A Shopify read spends most of its time waiting politely between pages, and the
server has three read slots to wait in. A laptop helper waits for many shops at
once and sends the pages back; the server only saves them, through the same
importer as its own reads (`catalogue/helper.py`, `web/helper_api.py`,
`helper/ripraptor_helper.py`).

**Setting one up.**

1. Admin, **Laptop helpers**, Add. Give it a name. The key shows once at the
   top of the page: copy it.
2. Install Python on the laptop from python.org (free, tick "Add python.exe to
   PATH").
3. On the helper's Admin page, **Download the helper**, unzip it and
   double-click **Start RipRaptor helper.bat**. Paste the key when it asks. It is
   kept on that computer only (`AppData\Roaming\RipRaptor\helper-key.txt`).
4. Leave the window open while it helps. Close it to stop: the shops it was
   reading go back to the server within 10 minutes.

**Shops at once** (8 by default, 20 at most) and **pages a second, all shops
together** (2 by default, 3 at most, the server's own ceiling; 4 and 10 until
15 Dec 2026, see Asked to slow down below) are set on the helper in Admin and take
effect within a minute. **Reading** unticked stops it being given shops. **Make
a new key** replaces a lost key. The old one stops working at once, and the helper forgets it, so its next
start asks for the new one.

**What it is given.** Due Shopify shops the server reads well from their own
pages, High reading priority first, then the one unread longest
(`helper.eligible`; a shop this helper could not reach, or was refused by, in
the last 6 hours is left to the server). Never a shop that
needs a session, is read from an approved feed, is closed behind its password
page, failed its last read, is cooling down or waiting after errors, or has
never had a read that worked. Those, website shops, Amazon and eBay stay with
the server. A shop the helper takes has its next read moved on, as the server
does when it starts a read, so the two never read it at once.

**How a read goes.**

1. The helper reads the shop's `/meta.json` and collection list and sends them.
2. The server works out from them, with the importer's own functions, which
   collections, sections and single products the importer will want.
3. The helper reads those and sends them back, in parts of at most 9 MB,
   well under the web server's 25 MB limit.
4. The reader saves the read, every page served from what was sent. It counts
   as a read for the limits, and the reader's slots take turns: a laptop read
   to save, then the server's own most overdue read, and so on
   (`worker.take_turns`). Until 15 Dec 2026 every save went first, so the
   laptop's steady stream of small shops kept the slots busy while the big
   shops it cannot read waited 15 to 22 hours. A shop resting because it asked
   to be asked more slowly keeps its last read's light on Crawl health, with
   "resting until" and the time, rather than a red "Waiting".

**The save queue** (the owner, 16 Dec 2026, with 146 of the laptop's reads
waiting, a dozen shops 11 to 13 hours unread and others saved twice: "Why
isn't doing these instead of one's that have already been done recently",
and "the massive queue of laptop reads waiting to be saved was a problem").
A read not saved within two hours is thrown away as too old
(`helper.WAITING_LONGEST`), and saves went in the order the laptop sent
them. With more waiting than the server could save, which shop lost its
read was chance, and the same shops lost it again and again. Now:

- **Saves go in the reader's own line** (`worker.line_key`): a shop you
  asked for with Read now or Top of queue, then a priority shop, then the
  shop unread longest. A read thrown away is the read of a shop saved
  lately, never the one that has waited longest.
- **The laptop is given no more shops while 12 of its reads wait to be
  saved** (`helper.WAITING_MOST`), so it reads only as fast as the server
  saves and nothing is read to be thrown away. Its window says so: "12
  shops it has read are waiting for RipRaptor to save them".
- **The laptop is handed shops in the same order** (`helper.eligible`): one
  you asked for first.

The tests check that the helper asks a shop for exactly the pages the server's
own read would.

**Politeness is the same as the server's.** Each shop is asked one page at a
time, no faster than one a second or the shop's own **Wait between requests**,
with the same user agent, the same backoff and the same Retry-After rules (see
Asking shops politely). A shop that cuts the connection off (Windows'
error 10054) is asked once more after 15 seconds, then handed to the server; every other shop carries on. The
owner's laptop, 14 Dec 2026: the same shops cut it off every time, even with one shop open, so slowing every
shop for them (version 1.1) only stalled it.
A shop that refuses (403, 429, or a Retry-After over 30 seconds) is asked
nothing more. The helper sends what it has, the refusal is logged with its
headers and the start of its answer, sanitised, and the shop cools down on the
server exactly as if the server had been refused. A refused shop is never read
from another address. Only https addresses on the public internet are read,
never the home network, and only the pages the server names.

**Asked to slow down (HTTP 429).** The owner's log, 15 Dec 2026: 80 shops
"Waiting", every one with "HTTP 429" on the first page of its list, minutes
apart. Shopify counts requests by the internet address they come from, across
every shop it hosts, and the laptop asked at 4 pages a second where the server
never passes 3 and mostly asks under 1. Each 429 then counted as a failed
read, which took the shop from the laptop and put it in the server's line.
Since that day:

- a 429 to the helper is about that computer, not the shop. The read is closed
  as **Asked to slow down** (`HelperRead.Status.THROTTLED`, `helper.throttled`),
  none of its pages are saved, the shop keeps its prices and its place in line,
  and it is not counted as a failed read. The shop still rests on the server
  for as long as it would had the server been told (a refusal is never read
  round from another address);
- the helper rests: 5 minutes the first time, doubling to an hour while 429s
  keep coming (`Helper.rest_until`, `throttled_streak`), given no shops
  meanwhile. For an hour after, it reads at 1 page a second
  (`Helper.rate_now`), then at its own figure again;
- from version 1.3 the helper paces itself too (`Pace` in
  `ripraptor_helper.py`): it starts at 1 page a second, adds a quarter of a
  page a second for each clean minute up to the figure in Admin, and on a 429
  halves its pace and asks no shop anything for a minute, doubling to ten
  minutes while they keep coming. Version 1.2 takes its pace from the server at each claim, so it is
  slowed without a new download;
- **The reader now** shows each helper's reads asked to slow down, "Resting
  until" and the pace it reads at for now.

**When something goes wrong.** A page the helper did not read counts as a page
that could not be read, so the products it would have shown keep their stock.
A shop the helper cannot reach at all is handed back for the server to read, and is not given to that
helper again for 6 hours (before, it came due at once and the laptop took it again, so nobody read it). A
read not heard of for 10 minutes (the laptop closed or asleep) goes back to the
server on its own. Pages sent but not saved within 2 hours are dropped. A save
cut short by a restart is read again by the server.

**The window never goes quiet, and keeps a log** (the owner, 15 Dec 2026, of a
window that had said nothing since it started: "Does the new laptop helper not
actually provide any logs anymore? Because it used to"). It said a line for
each shop it took and each it sent, so with nothing to take it said nothing,
and resting, switched off, caught up and broken all looked the same. Now:

- when a helper asks for shops, holds none and is given none, the server says
  why in one sentence (`helper.idle_words`, sent as the claim's `message`):
  how many shops it reads are up to date and in how many minutes the next is
  due, how many are waiting to be saved, how many are left to the server
  (resting after a 429 or an error, or not read yet), or that it is resting,
  switched off, or Pause all is on. The sentence names minutes left, so it
  changes each minute and every version of the helper prints it as it changes.
  The reader now shows the same sentence beside a helper that is running
  (heard from in the last 2 minutes) with nothing in hand;
- version 1.4 says something at least once a minute (`STATUS_EVERY`,
  `status_words`): the shops in hand and the pages read of each, with its
  pace, or the server's sentence again. It says each 429 once, with how long
  every shop waits and the new pace;
- version 1.4 keeps every line, with the date, in **RipRaptor helper log.txt**
  in the helper's own folder (`Journal`; beside the key if that folder cannot
  be written). Past 2 MB the file is renamed "RipRaptor helper log
  (older).txt" and a new one starts. The key is never written to it.

**Reads left behind, and one window a key** (the owner, 15 Dec 2026, of
version 1.4 saying "Nothing to read right now" minute after minute, then "why
the 429 still?" of the afternoon's failed reads). Three faults:

- a window closed with shops in hand left them down as being read. Every
  claim keeps the reads a helper holds for another ten minutes, so a window
  started again inside ten minutes kept the last window's reads for ever, and
  they took its slots: with as many left as Shops at once it was given
  nothing. From version 1.5 the helper names the reads it holds with every
  claim (`holding`) and the rest go back at once (`helper.claim`,
  `LEFT_BEHIND`). An older helper cannot say, so a read of its still down as
  being read 30 minutes after it was taken goes back (`READ_LONGEST`), and
  when it asks for shops and gets none it is told how many it is down for
  (`in_hand_words`);
- the rule that leaves a shop to the server for 6 hours after it refused a
  helper also counted reads failed on a 429, so after an afternoon of them the
  laptop was kept from most Shopify shops until late evening. A 429 is about
  how fast that computer asked, not about the shop, and the helper rests for
  it: only a shop it could not reach, or that refused it with HTTP 403, is
  left to the server now (`helper.barred`);
- a helper that says what it holds would take a second window's reads for
  left behind, and the two would undo each other. So each window names itself
  with every claim (`run`: when it started and a random part,
  `ripraptor_helper.new_run`), the window started last reads, and any other is
  answered 409 and told to close (`helper.window`, kept in the shared cache
  for 150 seconds after its last claim). A second computer needs a helper of
  its own in Admin.

**Version 1.6: one refusal, one request** (the owner, 15 Dec 2026, of a log
with ten shops refused inside a minute: "Global pace across all Shopify shops,
honour Retry-After, stop shop on 429 no retry loop, log code/shop/time. Test
with 5 shops first, then full run only if clean"). What changed between the
versions was checked first: the user agent, the headers (`web_get`), the pages
asked for (`helper.job`, `page_plan`) and the retries were the same in every
version from 1.0, and the 429s began under 1.2, the build that had read all
morning, at the 4 pages a second then set in Admin. Every version since asks
more slowly. So nothing was put back, and 1.6 changes what was never right:

- a 429 is never asked again (`RETRY_STATUSES` no longer holds it; until 1.6
  it was asked up to twice more, as the server's own reader does);
- every other shop in hand stops at once and is handed back without another
  request (`Pace.episode`, `AskedToSlowDown`); before, each walked into a 429
  of its own;
- the wait after a 429 is the shop's own Retry-After when that is longer than
  a minute, and the server rests the helper for at least as long
  (`helper.throttled`, 12 hours at most);
- the window and the log say the code, the shop, the page and the Retry-After
  of each refusal (`Shop.refusal_line`; `say` adds the time);
- it starts with a test (`Staged`, `TEST_SHOPS`): five shops, one at a time,
  and several at once only when all five read with no refusal. A 429 at any
  time starts the test again. The pace is still one for every shop together
  (`Pace`): 1 page a second to start, a quarter more each clean minute up to
  the figure in Admin (3 at most), halved on a 429.

**Where to see it.** Crawler settings, **The reader now**, Laptop helpers:
each helper's shops being read, waiting to be saved, and the last 24 hours'
saved, failed and handed back. Admin, **Laptop helper reads** lists each read
for two days. The pages wait in `RIPRAPTOR_HELPER_DIR` until saved, then are
deleted.

## Website shop pages

A website shop has no product list to read in one go, so each read takes a
slice of its sitemap. Every page the sitemap lists that is worth fetching
(up to 3,000 a shop, sealed products first) is kept as a shop page with the
words of its address, when the sitemap says it last changed, when it was
last fetched and, once a price from it is linked, the product it sells.
Each read fetches at most 300 pages (`importers.PAGES_PER_READ`; 600 until 24 Nov 2026), about ten minutes, so a
website shop can be read every hour, in this order:

1. pages never fetched, up to 60 a read (`importers.NEW_PAGES_ROOM`), then the
   pages of listings in stock or on pre-order not fetched for an hour
   (`RECHECK_LIVE`), longest unread first, then the rest never fetched. So a
   price people can buy at is read again on every read of its shop, whatever
   the sitemap says. Until 31 Dec 2026 it waited a day when the sitemap called
   its page unchanged, and a plan showed a price 20 hours old (the owner: "no
   one should ever be 20 hours");
2. pages not fetched for a day, longest unread first, so no price nears the
   72 hour stale cutoff even when a shop dates hundreds of pages as changed
   on every read;
3. pages the sitemap dates after their last fetch, longest unread first;
4. pages the sitemap does not date, longest unread first.

Any other page the sitemap dates before its last fetch waits until it has not
been fetched for a day, so a stock change the shop does not date is still caught.
A date in the future, or one that cannot be read, counts as no date.

A shop whose sitemap carries no dates is read round the whole index in
turn: 300 pages a read, so 3,000 pages are all refreshed within ten reads.
A page that fails to load counts as fetched, so it cannot hold the front of
every read. Pages a shop's sitemap has not listed for 30 days are removed
by `tidy_all`. A website read never marks unseen products out of stock.

A shop with more pages in stock than one read takes, or a listing whose page
the sitemap leaves out, is caught by the stock checks: a website shop's
listing in stock and not checked for 4 hours (`heat.COLD_EVERY`) is checked on
its own, however few people look at it, after everything else that is due.

## Crawl health

Admin, Crawl health (`/admin/crawl/`, linked from the admin home page and
from each shop under Shop health on Insights) shows whether every shop is
being read within the target and lets you change it with one tap, from a phone. Made
plain on 24 Nov 2026 (the owner: "Crawl health needs to be more simple as well
all stores must update at least every hour ... visually show the ones that
aren't going ... nothing feels like it works"):

- **At the top**, one verdict (`crawl.verdict`): All shops up to date, Behind
  (how many shops were not read in the last hour) or Not reading (Pause all
  on, or the background reader stopped), then three counts with a coloured
  dot: up to date (green), late (amber) and not going (red). Each shop has the
  same light (`crawl.light_for`), by the owner's target (Crawler settings,
  Read every shop at least every; `crawl.spans`): **Up to date** when its last
  read that worked is younger than the target and a quarter of an hour,
  **Late** until twice the target, **Not going** when it is paused, failing
  (waiting after errors, or its last read failed), never read, or not read for
  twice the target. With the target at 3 hours that is 3 hours 15 minutes and 6
  hours; at an hour, the 75 minutes and 3 hours the page had until 15 Dec 2026,
  when it called a shop late after 75 minutes whatever the aim. The verdict
  and the note under it name the target ("not read in the last 3 hours"). Amazon waiting to share its prices with the
  account (see Waiting for Amazon) is grey, under **Waiting**, and not counted.
- **The three counts filter the shops** (the owner, 11 Dec 2026: "Can we also
  filter by not going going and behind"): tap up to date, late or not going
  for only those shops (`?show=ok`, `late` or `stopped`), and **Show all
  shops** for every one. The buttons on each shop keep the filter.
- **Why, in groups** (the owner, 15 Dec 2026: "Can the crawler health page
  dynamically place shops into categories based on rejection error
  messages"). Under the counts, one chip for each reason a late or not going
  shop has, with how many shops (`crawl.CAUSES`, `cause_of`, `causes`): Asked
  us to slow down (HTTP 429), Refuses our reader (403), Closed behind a
  password (401), Address not found (404 or 410), The shop's website is
  failing (5xx), Could not be reached, Its read ran out of time, Another
  error, Paused, Never read yet, Waiting its turn. The group comes from the
  shop's state and the HTTP status in its last error, worked out each time the
  page is opened, so a new error files itself. Tap a chip for only those shops
  (`?why=slow-down` and so on), with a line saying what the reason means and
  what to do. Each shop shows its group beside its light, and the crawl log
  lists them under LATE OR NOT GOING, BY CAUSE.
- **How long a round takes** (`crawl.round_time`): the minutes every shop's
  last good read took, added up, over the shop reads that run at once, beside
  the target, and a plain warning when a round is longer than the target.
- **Closed** (grey, not counted, its own group under Need a look): a Shopify
  shop whose own website is behind its password page (`importers.SHOP_CLOSED`,
  `crawl.is_closed`). Its prices are already off the site and it is looked at
  once a day (`Retailer.closed_for_now`); the first read that works brings it
  back. Each says when it was last open. The owner, 11 Dec 2026, of two such
  shops in red: "What's this password message", then "Just grey them".
- **Read all** and **Pause all** / **Resume all** sit right under the counts.
- **Need a look**: the shops that are not up to date, not going first (failing,
  then paused), then late, each with its light, why ("Read 2 hours ago",
  "Failing: waiting after 3 failed tries", "Never read"), what it is doing now
  ("Reading now", "2nd in line", or when its next read is), how long its last
  read took, its last error with **See what happened**, and **Read now**,
  **Pause** or **Resume**. The shops up to date are folded under **Up to
  date**, open when nothing needs a look.
- **Read now** puts the shop first in line (`crawl.read_now`: its next read is
  set a day back, which no schedule does, so the reader knows you asked,
  `crawl.asked_for`) and forgets its errors and its wait. It goes before
  every shop, a priority one included, after eBay's and Amazon's hourly
  reads in their own lane; when the laptop's read of it is waiting, that is
  saved next instead of the shop being read a second time. A read in
  progress is never cut short, so it starts when one of the reads running
  ends, and the message says how many are running (`crawl.asked_words`;
  the owner, 16 Dec 2026, told "first in line" while every slot was 20 to
  40 minutes into a read: "the read now button on crawl health does
  nothing"). The same button is on each shop under **When each shop was
  last read** on Crawler settings, as **Top of queue**. Until 24 Nov
  2026 it made the shop due now, which put it behind every shop already
  overdue: with many waiting, hours later. **Pause** and **Resume** set the
  shop's Reading paused box, which stops its stock checks too.
- **Delete shop** (red, on each shop; the owner, 11 Dec 2026, of shops that no
  longer answer: "Can we put the option here to delete them entirely") opens
  a page (`/admin/crawl/delete/<id>/`, `web.views.crawl_delete`) that says what
  goes with the shop: its prices and the products they are on (the products
  stay), its reads, the clicks to it and any sales it earned, which leave the
  click and earnings figures. **Delete <shop>** deletes it as Admin does
  (`RemovedShop.record`, so updates never add it back; adding it under
  Retailers again does), and **Keep it** goes back. A shop with a read that
  started in the last hour is not deleted: tap Pause and delete it once the
  read ends. Only a login allowed to delete shops sees it, and never on eBay
  or Amazon, which are set up on their own pages.
- **The priority list** (the owner, 16 Dec 2026: "Add zatu games to a
  priority list to be read hourly as they are way behind and an
  affiliate"). **Make priority** on a shop puts it on the list at the top of
  the page; **Take off priority** removes it. A priority shop is read every
  60 minutes whatever the target is, goes before every other shop when it
  is due (after eBay's and Amazon's hourly reads), has the laptop helper's
  read of it saved before the others', is never read as a quiet shop, and
  shows Late here once it has gone over its hour unread. It is the shop's
  Reading priority set to High with Read every at 60 (`crawl.set_priority`),
  and each change is in the shop's history with who made it. A wait the
  shop itself asked for after a 429 or 403 still stands: priority is the
  site's own order, never a reason to ask a shop sooner than it said. Keep
  the list short, since every shop on it pushes the others back. The update
  puts Zatu Games on it once (`python manage.py priority_shops zatu`, in
  `deploy/install.sh`); once a shop's history says it was put on or taken
  off, the command leaves it as it is.
- **Set aside with a reason** (the owner, 14 Dec 2026, of shops whose owners
  go on holiday, block the reader or close down: "So we've got a reason and a
  timestamp ... why did I get rid of that shop?"). A shop that needs a look,
  or is closed, has a menu (Temporarily closed, Holiday or family emergency,
  Blocks our reader, Website does not work, Closed down, Something else), an
  optional note and **Set aside**: it is paused, keeps the reason, note and
  time (`Retailer.aside_*`), and moves to its own grey **Set aside** list, not
  counted as late or not going and never alerted about (`crawl.ASIDE`).
  **Back to normal** (or Resume) reads it again. Every change is kept in
  `catalogue.ShopNote` with when and who, shown as **Shop history** at the
  foot of Crawl health and in full under Admin, Shop notes; the delete page
  asks why too, and the note is kept after the shop is gone.
- **Read all** puts every shop that is not paused in line at once and forgets
  its errors; paused shops stay paused and the message says how many.
- **Pause all** stops every scheduled read and stock check until you tap
  **Resume all**: the background reader starts no new job (the ones running
  finish, and its heartbeat goes on), `import_prices --due` and `watch_stock`
  read nothing, and a run already reading stops before its next shop. Runs
  left open by a crash or a timeout are still closed. Reading a shop by name
  still works. Shops you paused one by one stay paused when you resume. The
  switch is a row in the database (the background reader's), so the site, the
  reader and the cron all see the same thing and a deploy that empties the
  cache leaves it alone. A `crawl-paused` file left in the cache folder by the
  earlier version still counts as paused until Resume all removes it. If the
  database is busy the page says so and nothing changes.
- Folded below: **Drop day** (**Turn on faster reads** makes every shop be read
  at least every 10, 15 or 30 minutes for 6, 12 or 24 hours, every shop put in
  line at once, then back to every hour; `WorkerState.fast_until`,
  `fast_minutes`, applied in `Retailer.cadence_for`; a slow shop is still never
  read more than a third of the time; **Turn off faster reads** ends it
  early), **Background reader** (whether it is running, when the last read
  finished, requests and errors in the last hour, jobs done, memory, why it
  last restarted, how many products are checked one by one, what eBay last
  said was left of the day's searches, and how crawl problems reach you: by
  push, email or both, turned off with `RIPRAPTOR_CRAWL_PUSHES=0`, or in red
  when neither `RIPRAPTOR_NTFY_TOPIC` nor `RIPRAPTOR_INBOX_NOTIFY_EMAIL` with
  ZeptoMail is set), and **Log to copy**.
- **Log to copy** (`crawl.log_text`): the verdict and counts, the background
  reader, its limits and what it last planned, the import lock and who is
  waiting for it now, how long each kind of shop took to read against the
  reading time the reader has an hour, the reads of the last hour, every shop
  worst first (light, kind, why, what it is doing, last good read, time taken,
  how often, errors, last error), and the reader's own warnings. No key or
  address of a person is in it (`worklog.scrub`).

### What a failed read logged

Every read, by the background reader or the hourly import, collects what it
logs in its own thread (`catalogue/runlog.py`): pages read, retries, eBay's
progress, warnings and errors. A read that fails or warns keeps its last 200
lines on its run (`ImportRun.log`), shown under What happened on the run's
admin page (Price imports); a clean read keeps nothing. The lines are saved
every 30 seconds while the read runs and at once on an error, so a read the
background reader cuts off at its time limit still shows how far it got,
followed by the cut-off note; a read that crashes gets its traceback added.
Keys and tokens in addresses (`apikey=`, `/apikey/...`, `token=`) are blanked
first. Logs are cleared after a week by `tidy_all`. The run's list of
unmatched titles says why each was left out; a page an earlier No (the
owner's, the autopilot's or Claude's) keeps off a product it now names
word for word is listed as "an earlier No for <product>", so a No that
keeps a shop's price off the site for good can be found in admin (Shop
products to review, filtered by the shop and "Not one of ours") and undone.

## Background reader

`python manage.py run_worker` is one long-running process (systemd unit
`deploy/ripraptor-worker.service`, installed and started by `install.sh`)
that keeps prices fresh all day:

- **Whole shops** when their next read comes, by the same rules as the
  hourly cron (Reading schedule above): Shopify shops every 45 minutes,
  website shops and feeds every hour, eBay and Amazon tried hourly under
  their once-a-day limit.
- **Single listings** of the products that matter (`catalogue/heat.py`):
  points for page views today (4 each, at most 20), a watchlist in the
  last two days (6), clicks in the last week (3 each, at most 15), a
  confirmed back-in-stock alert waiting (8), one shop or none selling it
  (5), any pre-order (6), being new in the last fortnight (5), and 10
  while it is in its drop window: out in the last 7 days or due in the next
  14, by its own release date or else its set's (the owner, 16 Dec 2026:
  "stock levels being up to date as frequently as can be especially when
  it's a drop"). With 10
  points a product's listings are checked every ten minutes (at most 600
  listings; the rest wait their turn hourly), with 3 every hour, otherwise
  only by its shop's whole read. So every product of a set in its drop
  window is checked every ten minutes at every shop that lists it, by the
  cheap check of one listing; whole-shop reads, the costly kind, are not
  made more often for it. In a week with more than 600 such listings the
  ones with most points go first and the rest are checked hourly. A listing checked in the last 8 minutes,
  or at a shop being read, is skipped. Feed shops and Amazon are never
  asked about single listings, and since 24 Nov 2026 neither is eBay
  (`probe.NEVER_CHECKED`). Its checks went through eBay's bulk item
  lookup, twenty a request, which eBay refuses this application; every
  eBay price is now kept fresh by the hourly search alone (above).
- **An eBay price counts for 24 hours** (`RIPRAPTOR_EBAY_STALE_AFTER_HOURS`),
  not the 72 a shop's does: an eBay item sells out in hours. It was four
  until 16 Nov 2026, when it turned out eBay refuses this application the
  item checks between searches: with only the search to refresh a price,
  roughly once a day for most products, four hours hid eBay for most of each
  day. The owner chose 24 ("Spread out, show 24h"); each eBay row still says
  when it was checked. Unconfirmed for longer, it is not
  buyable, not the cheapest and not Buy now anywhere on the site
  (`models.fresh`, used wherever a current price is chosen, and
  `Listing.is_stale`); its row on the product page says "Not checked since"
  until a check brings it back. If eBay ever refuses us for hours, its
  offers drop off the site for that time rather than send people to items
  that have sold.
- **The pre-order pulse** for each Shopify shop every 15 minutes (see
  Pre-order pulse below).
- **Release sources**, one at a time, every 6 hours (Scryfall once a day),
  for announced sets and release dates (see Release radar below). A source
  read has two minutes and leaves one thread free, like the stockist finder.

There is no job list: every minute it works out what is due from the shops
and listings themselves, so a crash or a deploy loses only the jobs that
were running. A due whole-shop read starts before anything else whenever
there is room for one, and the next read starts within seconds of the last
ending, since one read sees every listing a shop has while a single-listing
check sees one. Until 24 Oct 2026 reads queued by priority with the
single-listing checks, which outweighed them once listings were an hour old,
so on a two-thread server shops went two hours or more between reads.
It is polite: one job per shop at a time; at most one request
a second to a Shopify shop (three at once), one every two seconds to a
website shop and one every ten seconds to a feed; three a second in all;
half a second between Shopify product pages; at most four whole-shop
reads at once and two of website shops, with eBay's or Amazon's read in a
lane of its own beside them, so of its six threads one is always free for
single listings (four threads and three reads until 15 Dec 2026; see The line,
the lanes and memory below). Every shop is read at least every
hour, whatever its own setting says (`Retailer.every_minutes`, at most
`Retailer.READ_AT_LEAST_EVERY`, 60), unless it is quiet (Quiet shops, under
Crawler settings), and never more than a third of the time. A shop waiting after errors or paused is
not asked about single listings either. A shop that answers a single-listing
check with 429 (asked too often), or fails three checks in a row (a listing
it no longer has does not count), waits exactly as after a failed read: 30
minutes after a 429, otherwise 5, 10, 20 and so on, with no single-listing
checks and no whole read until the wait is over. Its Crawl health row says
"Checking single listings: ..." with the error.

### The line, the lanes and memory

The owner, 15 Dec 2026, with 78 shops unread for 15 to 25 hours while others
were read hourly: "optimise this crawler process from the top down ... all
shops read no longer than 3 hours and the website still being usable". Five
causes were measured on a copy of the catalogue, and each has its fix:

- **The line goes by how long a shop has gone unread** (`worker.line_key`):
  eBay and Amazon, then a shop you asked for with Read now or Top of queue
  (before the priority shops since 16 Dec 2026), then High, Normal and Low
  priority, and in each one never read, then the oldest last good read. It went by how long a shop had been due, so whatever made a shop due
  afresh (the laptop handing it back, a failed read, Read all) sent it to the
  back, and the same shops were sent back all day.
- **eBay and Amazon have a lane of their own** (`MAX_MARKETPLACE_READS`, one
  at a time, not counted in Most jobs at once). Each is calls to an API with
  waits between, and eBay's takes about half of every hour: in a shops' lane
  it left the shops two of three.
- **Four shop reads at once** (`MAX_READS`) on six threads (`THREADS`,
  `RIPRAPTOR_WORKER_THREADS`), when Most jobs at once is 5.
- **Fewer restarts.** The reader restarts itself at 75% of its memory. The
  twelve caches of shop titles (`languages.CACHED_TITLES`, in `matching` and
  `languages`) each held 65,536 titles: about 200 MB when full, which sent it
  past the line every hour or so, losing the reads in flight. They hold 16,384
  now, about 41 MB at most; a repeat read of a 3,000 product shop takes 1.5
  seconds of processor warm against 2.1 cold, so the size bought little.
- **The top of the hour.** Cron's hourly `import_prices --due
  --if-worker-dead 30` waited in `flock` for the import lock before it looked
  whether the reader was alive, so every hour the reader saw a command
  waiting, started no read and let its reads drain, for a command that then
  did nothing. It now looks first and takes the lock itself only when it has
  shops to read (`--lock 1800`, `take_import_lock`). The hourly tidy still
  needs the lock for its 7 or 8 minutes; while it waits, a read that should
  end before the longest read in flight does (going by half as long again as
  each took last time) may still start (`Worker.ends_before_the_rest`), so
  the other lanes are not left empty behind one long website read.

Safety: only one reader runs (`/tmp/ripraptor-worker.lock`). It holds the
import lock (`/tmp/ripraptor-import.lock`) only while a whole-shop read is
running, so `import_prices` run by hand, the nightly snapshot and the weekly
delivery check wait only for reads in flight; after 20 minutes of holding it
without a break it starts no new read until it has let go, so they always
get a turn, but only while one of them is waiting (`worker.lock_waiters`): a
cron line waiting in `flock` shows in the kernel's list of locks
(`/proc/locks`), and an uploaded spreadsheet's changes, which ask again and
again, leave `/tmp/ripraptor-import.wanted.data-files` beside the lock while
they wait. Until 24 Nov 2026 it let go every 20 minutes whatever, and a
reading slot stood empty until the longest read in flight ended. Each job has a
time limit: 20 minutes for a shop read, 45 for a website shop (300 pages at one
every two seconds), 60 for eBay and Amazon,
or twice the shop's last healthy read when that is longer (at most two
hours), and a minute for a single-listing check, where each request is
given up after 10 seconds however slowly the shop sends it. A job past its
limit marks its shop "Stuck, restarting" (which counts as a failed read, so
the shop waits before it is asked again), closes its run with "Stopped
before it finished.", closes the other reads in flight and makes those
shops due again at once, and ends the process; systemd starts a new one
ten seconds later, and on start the reader closes the runs it had in flight
and any older than three hours, and makes the shops of the runs it had in
flight due at once. A stop (an update restarts the reader) hands back the
reads in flight; when a read is still writing and the database is busy, the
log notes that the next start closes them, as a warning, not an error. It writes a heartbeat every 30 seconds to
the database (Crawl health reads it) and to systemd's watchdog, which
restarts it after three minutes without one. A heartbeat the database will
not take closes the reader's connection so the next starts clean, and six
in a row (three minutes) end the reader for systemd to start afresh
(`worker.BEAT_FAILURES`): until 30 Nov 2026 it went on telling the watchdog
it was well while every write failed, so Crawl health showed a heartbeat
from the night before and nothing restarted it. The read-only report
(`deploy/why_down.sh`) shows the reader's last errors and the last
heartbeat the database holds. It is capped at 32% of the
server's memory (`MemoryMax`: about 300 MB on a "1 GB" server, 600 MB on a
2 GB one) and runs at a lower priority than the site.

**Memory** (the owner, 19 Nov 2026, after it passed `MemoryMax` four times
on 18 Nov and was killed part way through its reads: "look at the memory
too"). Each shop read builds an index of every product (about 30 MB and 4
seconds for 10,000), and one whole read peaked near 250 MB, so two together
neared the limit. Now:

- its threads share two memory pools (`MALLOC_ARENA_MAX=2` in the unit);
- after jobs it hands freed memory back to the system (`free_memory`:
  Python's cycles collected, then glibc's `malloc_trim`), at most once a
  minute;
- past half its limit it runs one whole-shop read at a time;
- past three quarters (`MEMORY_SHARE`) it starts no new job, lets those
  running finish (15 minutes at most, then hands them back) and ends itself
  cleanly, and systemd starts a fresh one ten seconds later. Crawl health's
  Last restart line says so ("Restarted at ... to free memory").

The limit is read from the service's own cgroup (`memory_limit`), only by
`run_worker`. Crawl health shows its memory against the limit (written with
each heartbeat, `WorkerState.memory_mb`), the eBay health log has the same,
and after each shop read the reader's own log says its memory ("Memory after
Read ...: 312 MB of its 630 MB limit"), so the heavy shops show in the Log to
copy.

**An update never leaves it stopped.** `install.sh` stops the reader before
the steps that move data and starts it at its very end. Right after the stop,
a `trap ... EXIT` starts it again however the script ends: a step failing,
the console closed or reconnected, Ctrl+C. On 18 Nov 2026 an update cut
short in between left it stopped overnight, with only the hourly fallback
reading the shops.

**It starts itself again when left stopped** (`deploy/heal.sh`; the owner,
22 Nov 2026, after it stayed stopped from 18:15 until the next morning:
"This needs to self heal or recover or not break as much"). systemd restarts
a reader that exits or whose heartbeat stops, but never one that was stopped
on purpose, and an update stops it. The trap above cannot run when the
update hangs or is killed outright. So `install.sh` installs a check of its
own, `/usr/local/sbin/ripraptor-heal`, which root's cron
(`/etc/cron.d/ripraptor-heal`) runs every five minutes: a reader found not
running is started, and the import log says so ("heal: the background reader
was not running (inactive); started it"). It depends on neither the update,
the site nor the reader's code. It leaves the reader alone while it is
running or systemd is already starting it, while an update is under way
(`install.sh` touches `/run/ripraptor-updating` when it stops the reader,
again every half minute while it is still running, and removes it on the way
out; a mark over 3 minutes old is an update that died and no longer counts),
and when the reader was switched off for good. So an update killed outright
leaves it stopped for about 8 minutes at most. Until 1 Dec 2026 the check
waited 20 minutes for a mark, and two updates killed that day each left the
reader stopped for 25.

**The watchdog and the main loop.** The reader tells systemd it is alive from
its main loop (`WatchdogSec=180`), and that loop also builds the cached page
lists (`keep_pages_warm`, every half minute when due). On 1 Dec 2026 the
live reader had been restarted by its watchdog 41 times and prices were 6 to
20 hours old: the compact layout's numbers and set lists (`compact.warm`) were
built again at every look, two passes over the whole catalogue's prices and
one for each game, whether due or not. They are now built only once the last
build is `RIPRAPTOR_LIST_REBUILD_SECONDS` old (the page cache's time while the
processors are busy) or a copy is missing, and `warm_pages` tells systemd the
loop is moving after each list and page it builds (`progress`, the reader's
`alive`), so a long build on busy processors is not taken for a hang. A
single step that truly hangs for three minutes still has the reader
restarted.

**The lists have a thread of their own.** That fix stopped the restarts, and
prices were still 6 to 11 hours old. The owner, 1 Dec 2026: "Is the crawler
not working still?" His Server health page showed one job running of the
four allowed, 59% of the reader's processor time on the page lists against
35% reading shops, and a sample only every three or four minutes where there
should be one a minute. The main loop starts one job a turn (the settings'
gap between jobs), and a turn lasted as long as a build of the lists: held
to half a processor, three or four minutes. The lists were due again two
minutes after each build, so the loop did little else and started about one
shop read every four minutes, against some 140 shops due every 90. Now:

- while the reader runs for good the lists are built in a thread of their
  own (`page-lists`, `Worker.keep_pages_warm`), one build at a time, so the
  main loop turns every five seconds and starts jobs as slots come free.
  `run_once` and the tests build them where they stand. The thread never
  tells systemd the reader is alive: the main loop does. A build still going
  after 30 minutes (`LIST_BUILD_LIMIT`) is stuck, and the reader restarts as
  it does for a job past its deadline;
- the lists, the compact layout's numbers and the whole pages kept are built
  every ten minutes, not every two (five for the pages): the owner chose
  lists up to ten minutes behind so the shops are read
  (`RIPRAPTOR_LIST_REBUILD_SECONDS` and `RIPRAPTOR_PAGE_CACHE_SECONDS`, 600).
  A list nothing cleared waits as long (`listcache.refresh_age`): at four
  minutes it would still have been built every four. A visitor builds a list
  only past twenty minutes (`RIPRAPTOR_LIST_MAX_STALE_SECONDS`, 1200), which
  is the ceiling for when no job is running, not the usual age. The product
  page is never cached and always shows the latest price.

Measured on the full-size copy (6,000 products, 139 shops, 60,000
listings) with each build made to take 90 seconds, a cautious stand-in for
the live server's, five minutes of the real loop finished 6 shop reads with
the lists on the main loop every two minutes and 17 with the new timings
and thread. With builds forced every 45 seconds, three ran in the lists'
thread in 200 seconds while 16 shop reads finished beside them.

- Every step `install.sh` runs while the reader is stopped has a time limit
  (`$STEP`, 15 minutes): one that hangs is ended, which ends the script and
  starts the reader on the way out.
- A reader that starts ten minutes or more after its last heartbeat says how
  long it was not running, on Crawl health's Last restart line and in its
  log ("Started at 08:05 after 13 hours 50 minutes not running, since 21 Nov
  18:15."), so an outage that mended itself is still seen. Its own restarts
  (a stuck read, memory) are back within seconds and keep their own note.
- `why_down.sh` section 5 says whether the safety net is installed, when it
  last started the reader, an update's mark, and any update step or scheduled
  command still running after 30 minutes.

To stop it for a moment, start it or read its log on the server (stopped
this way it comes back within five minutes):

```sh
sudo systemctl stop ripraptor-worker
sudo systemctl start ripraptor-worker
journalctl -u ripraptor-worker -f
```

To keep it stopped, switch it off, and on again later. Pause all on the
Crawl health page is the everyday way to stop its reads.

```sh
sudo systemctl disable --now ripraptor-worker
sudo systemctl enable --now ripraptor-worker
```

`run_worker --once` plans once, runs every job due in the calling thread
and stops. It runs `RIPRAPTOR_WORKER_THREADS` jobs at once (6 unless set; 4 until 15 Dec 2026);
`install.sh` writes 2 in `.env` on a server with under 1.5 GB of memory (a
"1 GB" server reports about 960 MB), and takes that 2 out again at the
first update after the server is resized to 1.5 GB or more, so a resized
server runs six threads with no edit (a 2 typed by hand on a big server
goes too; any other value stays). `install.sh` copies the unit file on
every update, so the setting belongs in `.env`, not in the unit. `--max-threads` overrides it for one run.
With 2 threads one whole-shop read runs at a time, so a long website read
(Magic Madhouse takes about half an hour) holds every other shop's read
until it ends; 3 threads allow a second read beside it.
`check_worker` prints how old the heartbeat is and exits with code 1 when
it is over ten minutes old or there has never been one; cron runs it hourly
so the log shows when the reader stopped. Insights lists "Worker not
running" first among the things to improve while the heartbeat is stale.

Crawl problems (the reader stopped or never started, no prices read, a
shop failing every read for a day, more than 10 doubtful prices waiting)
are Server alerts (see "Server alerts"), which email you with your own
figures; `check_worker` and the reader only say so in their logs.
Insights also lists "N doubtful prices waiting" while any wait.
"Possible pricing mistake" goes the same way but up to 4 times a day, since
a shop puts one right within hours (see "Possible pricing mistakes" under
Things to check).

What cron still does: if the reader stops or never starts, the hourly
`import_prices --due --if-worker-dead 30 --lock 1800` and the ten-minute
`watch_stock --if-worker-dead 30` read the shops as before once its
heartbeat is 30 minutes old; while it runs they exit at once. Between 10
and 30 minutes after the heartbeat stops, Crawl health and `check_worker`
already say the reader has stopped but cron has not taken over yet, so
nothing reads the shops; systemd normally restarts the reader within that
time. `tidy_all` runs at five past every hour on its own lock and then waits
up to 30 minutes for the import lock, so it never merges or moves products
while a shop read is saving offers (its timeout starts once it holds the
lock; no new read starts while its first part runs, single-listing checks go on). Since 23 Dec
2026 that is only `--part products`, which moves, merges and removes products,
at the website's own priority; `--part ready` judges the listings before it, and
what it judges is kept every 20 seconds, so a run stopped at its limit is gone
on with rather than begun again (it was, every hour of 23 Dec 2026, and no
duplicate was joined). Both run every three hours, not every hour
(`PRODUCTS_EVERY`, since 24 Dec 2026): the lock was held about 20 minutes of
each hour, a third of all the reading there is, and 106 shops had waited more
than three hours. In the hours between, `--part ready` fails at once and only
`--part rest` runs. A run that is stopped says so on Server health and in
Crawl health's log;
`--part rest` (pictures, scores, counts, the autopilot, the page lists) runs
after it with the lock free, beside the reads. The whole run had held the
reader still for 15 to 25 minutes of every hour. The back-in-stock emails
every ten minutes whatever the reader is doing, the price history and a
backup (`backup_db --keep 5`) nightly, and the delivery check weekly.

### What a save costs (16 Dec 2026)

The owner, of shops 6 to 15 hours unread while the laptop helper waited for
the server to save its reads: "how do we offset cpu use to speed up these
reads". A save was profiled on a copy of the site, a shop's whole read with
nothing changed in it:

| Read | Before | After |
|---|---|---|
| 9,716 products, 8,216 ours | 19.5 s | 5.0 s |
| 942 products, 342 ours | 1.5 s | 0.4 s |

Two things took most of it, and neither changed anything:

- **One lookup a listing.** Each offer fetched its listing from the database
  to see whether anything had changed. The shop's listings are now read once
  as the read starts, and an offer that changes nothing is told from that
  (`importers.apply_offers`, `quiet`) and only stamped as checked. Any other
  offer loads its listing afresh, as before, so what is written never comes
  from the older copy.
- **The product index, built every read.** Every read worked out three keys
  for every product's name. It is now built once and kept in the reader while
  the products are the same (`importers.shared_catalogue`); a product added,
  renamed or taken off builds it again. The reader's slots are threads, so
  each read is handed its own fork, and a product one read makes never
  reaches another read's.

A listing whose price or stock did change still costs 13 to 20 ms (its
product's prices judged again, its price history), as before.

Memory (the reader panel the same evening: "The reader uses 525 MB of its
630 MB"). The shop's listings are held as a few fields each, with the shop's
description only as a fingerprint (`importers.held_listings`, `HeldListing`),
never whole rows, and the kept index holds plain tuples. Measured on a copy,
a read of 8,216 listings with 4,000-character descriptions peaked at 173 MB
before the change, 172 MB with whole rows held, and 144 MB now. The kept
index costs about 23 MB for 9,000 products, and each read's fork about 1 MB
more.

Why the laptop does not write to the database itself: the database is one
file on the server (SQLite), which only programs on that machine can write
safely. A laptop writing straight to it would need another kind of database
open to the internet, every save would make thousands of round trips over a
home connection, and whoever had the laptop could change anything on the
site.

## Pre-order pulse

A pre-order shows on the site within about 15 minutes of a Shopify shop
opening it, without reading the whole shop. Every 15 minutes the background
reader asks each Shopify shop for its collection list (`/collections.json`,
one small request) and compares the size and change time of the
collections it watches: any named for pre-orders or coming soon, and new
releases or new arrivals (but not one named for leaving pre-orders out).
Only a watched collection that changed, or is new, has its products read
(up to 20 pages), and they are saved like a shop read that covers part of
the shop: nothing it does not list is marked out of stock. A product in a
pre-order or coming soon collection is a pre-order while the shop has it
available; one in a new releases or arrivals collection is taken only when
its own title or tags say pre-order, because new says nothing about stock.
Tags that count: pre-order, pre-orders, Pre-Orders-Live and Coming Soon,
in any case. Pre-release event tickets are never products.

Each pulse that reads something leaves a price import noted "Pre-order
pulse: <collections>". It is not a read of the shop, so it never counts as
the shop's last read on Insights or Crawl health. A shop without a
collection list (404 or not JSON) is asked once a week; a paused shop or
one waiting after errors is not asked; a shop that answers 429 waits 30
minutes like a failed read. Pulses start at least 0.3 seconds apart. A
shop being read is not pulsed; a shop having single listings checked that
minute is pulsed at the next plan, unless its pulse is already 15 minutes
late, when the pulse goes first and the checks wait a minute. A pulse has a
minute: it starts no new request after 40 seconds. Pre-order and coming
soon collections are read before new arrivals, and one it had no time for
is read at the next pulse; a new arrivals collection read part way counts
as read, so a large one cannot take every pulse. A collection that cannot
be read is noted on the import and the others are still read. A shop that
prices in another currency has nothing applied.

Bookkeeping: a listing records when the shop published the product (from
Shopify, kept from the first read that gives it) and when it was first
seen arriving on pre-order here (a listing that was already a pre-order
before this was recorded is left blank, so it is never timed). A listing already known as out of stock that goes
on pre-order is kept as a pre-order opening (like a restock: once per two
hours, never for eBay or Amazon, never for a listing seen for the first
time, never for a price kept out of the comparison). Insights shows
"Pre-orders: N listed, median M minutes from a shop publishing a pre-order
to it appearing here (last 7 days)", the median only once 5 pre-orders
published and listed in the week can be timed, and each Shopify shop's
pre-orders and last pulse in Shop health.

`python manage.py poll_preorders` runs the pulse by hand for every shop due
one, and `--shop <slug>` for one shop now.

## Stockist finder

Products that one shop sells, or none, are looked for at every other
Shopify or website shop you have added. Nothing else is ever asked: no shop you have
not added, no search engine. Every 5 minutes the background reader takes
the 30 such products people want most (5 points per click to a shop in 7
days, 3 per product page view and 3 per watchlist row in 2 days, 10 per
confirmed stock alert, 2 for a pre-order, 2 for a product added in the
last 14 days; then pre-orders and new products, then the one looked for
longest ago) and, for each, every active Shopify or website shop that has
no listing for it, is not paused and is not waiting after errors. Shops that earn
from clicks are asked first.

At a Shopify shop it first looks again at the shop's last whole read: a line
it could not match that names the same game and kind of product, with a
name that agrees with ours word for word both ways, is the shop's page.
Otherwise it asks the shop's own search (`/search/suggest.json`), first
with the game and our name, then, when that finds nothing, with the set
code and kind, and judges the titles as a shop read judges them. The best
page found is read once (`/products/<handle>.js`) for its barcode, price
and stock. The same barcode as ours, or a name that agrees both ways when
neither side has a barcode, adds the listing like a shop read would: the
price is judged against the other shops and its history starts. A
different barcode never links. A likely match (60 to 99, or a sure name
with a barcode on one side only) is listed on Things to check as
"<our product> might be at <shop> as "<the shop's title>" for £<price>"
with "Yes, link it" and "No, not this". Yes adds the listing with the
price and stock the finder saw, dated when it saw them, and the shop's
next read checks both; a row that did not record its stock is added as
out of stock until that read. No means that shop is never asked about that
product again; the No is about that product only, so the same page can
still be matched to another of our products by a shop read or the finder.

A website shop has no search to ask, so its page index (the pages its
reads have listed, see "Website shop pages") is searched instead, with no
request: the words in the address of each page no product holds yet are
judged as a title would be. The best page at 60 or more is read once, and
only when reading it can make a sure match: its address agrees with our
name both ways, or we have a barcode to compare. The same rules then
decide, and a sure match without barcodes also needs the page's own title
to agree. A likely address that reading could not make sure is listed on
Things to check with the address words as its title and no price (or with
what an earlier read of the page saw, and when), so the shop is not asked.
Yes adds it with what was seen, and when. When no price was seen, Yes adds
nothing to the site yet: the page goes to the front of the shop's next read,
and that read adds the listing once it has priced the page. On equal scores
a page whose address names our kind of product is read first. A page whose
row you have already answered (Yes, or No for another product) is never
offered again, so the answer stands. A website shop not read yet has no
index: it is noted as not found and not asked.

A title must carry at least half of the words that name our product beyond
its kind, so another set's Elite Trainer Box is never offered for ours. A
variant of another kind on the page ("1 Pack" on a booster box page) is
never offered, and one with a count our name does not carry ("3 Packs")
only ever waits for a tap.

A shop is not asked about the same product again for 14 days (7 when it
has 10 or more interest points), the next day after a request failed, and
never after a No. The finder makes at most 20 requests to one shop and 200
in all each hour, one second apart at one shop, and never more than a
fifth of the background reader's requests, so whole-shop reads come
first. The caps hold across processes: the background reader and a
hand-run `find_stockists` count every request under one lock
(`/tmp/ripraptor-finder.lock`) in the shared cache. A shop whose search
answers 404, 429 (a bot check) or not with JSON is not searched for a
week (its last read is still looked at), and a shop that answers 429 to
any finder request is not asked again in that batch. The finder never
touches a shop's read back-off, so its errors cannot hold back the
shop's whole reads. Every product looked for is stamped, found or not. A
batch has two minutes and starts no new request after 90 seconds, and it
leaves one of the reader's threads free for single-product checks.

On Insights, each "Popular with only one shop" row says how many shops
were searched and when, with a "Search other shops now" button: the
product goes first for the next hour, in the finder and in the eBay and
Amazon lookups, and shops searched before the tap are asked again. `RIPRAPTOR_FINDER=0` stops the background reader looking.

```sh
python manage.py find_stockists                      # one batch of 30 products now
python manage.py find_stockists --requests 20        # ask the shops at most 20 times
python manage.py find_stockists --budget-seconds 60  # start nothing new after a minute
```

It prints "N products searched, M listings added, K to check".

## Release radar

Announced sets and release dates come from free publisher and community
sources, never from a shop you have not added and never from a paid
service (`catalogue/releases.py`). The background reader reads one source at
a time when its turn comes; `scan_releases` does the same by hand.

| Source | Game | Kind | Read every | Terms we keep to |
|---|---|---|---|---|
| Scryfall sets API | Magic | official data | 24 hours | an accurate User-Agent and Accept header, at most 10 requests a second, cached a day |
| TCGdex | Pokémon | community | 6 hours | no published limit; the newest 40 sets, at most 40 set pages a read, 100 ms apart (`file_sets --backfill`: every set, once) |
| YGOPRODeck card sets | Yu-Gi-Oh! | community | 6 hours | one request; filtered on our side; set images are never shown from their server |
| Lorcast | Lorcana | community | 6 hours | 100 ms between requests |
| SWU-DB | Star Wars Unlimited | community | 6 hours | one request |
| One Piece Card Game products | One Piece | official | 6 hours | pages 1 and 2 |
| Dragon Ball Super Fusion World products | Dragon Ball | official | 6 hours | page 1 |
| Digimon Card Game products (world.digimoncard.com) | Digimon | official | 24 hours | one page, which lists every English product |
| Riftbound site (riftbound.leagueoflegends.com, now answering from playriftbound.com) | Riftbound | official | 24 hours | the card gallery, the news page and at most 2 set overview articles a read |

**Retired sources** (29 Nov 2026, from the Claude report: none had ever had
a good read from the server). pokemon.com UK news and the Flesh and Blood
coming soon page answered 403 at every read; the Flesh and Blood one answers
only a browser's name, and RipRaptor never poses as one. The Cardfight!!
Vanguard and Weiss Schwarz products pages answered our server 404 at every
read, though they answer elsewhere and their readers still understand them.
A retired source (`Source.retired`, `releases.ACTIVE`) is never planned,
never listed as not answering, and dates nothing, but keeps its name so the
sets it dated say where from; Insights lists it as not read any more. Their
games' announced sets go to Claude's announced set check, which dates them
from trusted pages. Retiring them also left the day's 25 web pages enough
for the daily Digimon and Riftbound reads, which the six-hourly ones had
used up before their turn every day.

The Digimon page gives each product's kind, title, code and dates. Boosters
(BT, EX, RB, AD), starter and advanced decks (ST) and the Limited Card Packs
(LM) are sets; the other Premium Bandai products, sleeves, gift and adventure
boxes are not. The set takes the "Release date" (for regions outside the US),
never the pre-release date a week earlier or the US shipping date. A month
("March 2026") is kept on the release and never written to a set. Names drop
"Extra Booster", "Theme Booster", "Advanced Booster" and "Limited Card Pack",
as shops do ("EX14 Malevolent VII"); codes are kept as published ("BT-27",
"BT15", "ST-9"). The site writes titles in capitals, so names are title
cased, except two Digimon whose published names keep inner capitals
("UlforceVeedramon", "RagnaLoardmon"). EX14 and other Japanese-only sets are not on the English
site, so they wait under "Announced sets to check".

Riot's Riftbound pages carry their content as JSON inside the page. The card
gallery lists every set with its three-letter code (OGN Origins, OGS Proving
Grounds, SFD Spiritforged, UNL Unleashed, VEN Vendetta, RAD Radiance) but no
dates. A set's English release date comes from a line on the news page that
names that set alone ("Spiritforged ... releases on 2/13") or else from its
overview article ("The Vendetta Overview": "Release: July 31 for English and
Chinese"). A date written without a year takes the year of the article it is
in (the next year when that would put it more than 60 days before the
article), and a release in another language or country is never taken. A
set already dated is not looked up again. When a news line links off the site
(a video or the merch store), the release row points at the news page the
date was read from instead. Riot never numbers sets "RB 03";
that is a shop's product number, so it files nothing.

Web pages are fetched a second apart and no more than 25 a day across all
of them, dry runs included; each page is counted as it is fetched, so the
background reader and `scan_releases` run at the same time cannot go over
together. A source that would go over waits for the next day. Sets released
more than 180 days ago are recorded, off Things to check, and become sets only
through the back catalogue below.

pokemon.com articles are read only when their heading names an expansion
and nothing else: an article about one product of it (a Booster Bundle,
Mini Tins, a Premium Collection) gives that product's date, so it is never
opened. Once an expansion has a date from one article, other articles about
it are not opened either.

What is published, and when:

- A set is added, with its date, when the source is the game's publisher
  (marked official above) and gives a full date, or when two different
  sources give the same day.
- A month-only date ("Delivery Month November 2026") is kept on the
  announced set and never shown as a set's date.
- A lone community source waits on Things to check under "Announced sets
  to check", with Add set (a small form with the name and date filled in
  where known) and Not a set. Not a set is final for that game, name and
  source. A full date for a set the site already has without a date waits
  there too, and Add set gives that set the date.
- Shops add evidence too: a pre-order whose title carries a set code no set
  of that game has (OP-18, EB-05, FB11, VGE-DZ-BT16, SV9, ME03, Set 6, each
  counted only for its own game, and never "Gift Set 2" or "Starter Set 3"), and
  any "Pre-Release Event" ticket, waits under "Announced sets to check"
  with the shop's title. A ticket is never a product.
- A date you type on a set in admin is yours: no source changes it. A
  source may move a date it set itself, and a publisher may replace a
  community source's date.
- When sources are more than a day apart on a set, "Release dates to
  confirm" lists each source's date with Use this date. A date the set had
  before any source was read (typed in admin or imported) is one of the
  dates too, with Keep this date, so a publisher that disagrees with it is
  shown rather than ignored. Your choice is final. A button acts only if the
  date it showed is still the date, so a source moving it in the meantime
  saves nothing.
- A source with no good read for 14 days is listed under "Release sources
  not answering". Insights has a "Release sources" table with each
  source's last read, sets found and last error.
- No product is ever created from an announced set, and a game you have
  not added is skipped.

### Filing products under sets

A product with no set is filed under one only when its name says which, and
only one set fits (`catalogue/releases.py`, Filing products under sets):

- **By code first.** A code in the name that is the code of exactly one set of
  the game. Codes compare in one spelling: "BT 15", "BT-15" and "BT15" are one
  code, and "ST9" is "ST09" (Pokémon keeps its zeros, since a bare SV8 is as
  often the Japanese set as the English one). A run of sets such as
  "Special Booster Ver.2.0 (BT18 19)" or "BT01-03" is never filed by its codes
  (a set whose own code is a run, such as Digimon's "Special Booster Ver.2.0"
  [BT18-19], takes only products with its whole name), and a name with two
  sets' codes, or a code two sets share, is left alone. Riftbound's three-letter
  codes (OGN, SFD) file products; no other game's letters-only codes do, since
  "BRO" or "WAR" is also a word.
- **Then by name.** The set's whole name as a phrase, filler words left out.
  A one-word set name ("Origins", "Fabled", "Morningtide") files a product only
  when the name starts with it (after the game's name and a "Set 3:") and goes
  on with the kind of product: "Origins Booster Box", never "Deoxys VMAX Battle
  Box" or "Mega Evolutions". A set whose name another set's holds ("Final
  Fantasy" and "Final Fantasy Commander", "Team Rocket" and "Team Rocket
  Returns") files a name only when a booster word follows it, and never when
  any other word of the longer name is in the product's ("Star Trek Collector
  Commander Deck", "D&D Battle for Baldurs Gate Commander Legends").
- **Never** when two sets fit (unless one's name holds the other's), when the
  product is in another language from the set, or when it already has a set: a
  filed product is never moved.
- **Never** a reprint ("Reprint", "2025 European Print") under a set that is
  not itself a reprint edition, a "Commander" or "25th Anniversary" product
  under a set without that word while the game has sets with it ("Ikoria
  Commander Deck" is not Ikoria), a name that says "Series" after the set's
  name, a manga or a pin badge, or a Pokémon "Radiant Collection" card (that
  name is printed in both Legendary Treasures and Generations).
- **Never** a Digimon product the publisher lists apart from its sets: one with
  a Premium Bandai, gift box, adventure box, double pack or premium deck code
  (PB-25 "Digimon Story Time Stranger Set" is not the Time Stranger booster) or
  a name that ends in "Set" ("Digimon Liberator Debuggers Set").
- A Riftbound shop number ("RB 03", "RB 02PC01") is taken out of the name before
  its words are matched, so "Unleashed RB 03 English Booster Pack" files under
  Unleashed by its name.

**A run of edits in Admin** (29 Dec 2026). The owner's own edit throws every
kept page and list away so it shows at once. Further edits within
`RIPRAPTOR_HARD_CLEAR_SECONDS` (300) only mark them stale, so visitors keep
the kept copies while the jobs rebuild: merging duplicates one after another
had the home page taking nearly seven seconds.

**Settling duplicate pairs** (29 Dec 2026). Things to check lists every pair
Claude could not tell about, pairs with both pages priced first
(`judge.unsure_by_worth`). Merge two products (`web/merge_box.py`) opens such
a pair keeping the page with more shops, offers Swap, shows set code, barcode,
packs, release date and picture for both, warns of telling words (half, case,
display, Pokémon Center), and has Not the same product with a reason.

**Thin pages and Google** (Search Console, 29 Dec 2026). A set's page of one
kind of product with fewer than three products (`type_pages.PAGE_LEAST`)
asks search engines not to list it (`noindex, follow`) and is left out of the
sitemap. Visitors still get the page.

**Old addresses and Google** (Search Console, 29 Dec 2026). A search engine
asking for `/products/<product>/` or `/sets/<set>/` is always told where the
page went, however busy the server is (`bot_limit.OLD_ADDRESS`), and
`/sets/<set>/` now goes to the set's page, or its game's
(`old_addresses.old_set`).

**Magic's sets** (the owner, 28 Dec 2026: "do we stock all mtg sets"). Scryfall's
core sets, Un-sets and Portal sets are read as well as its expansions,
Commander, Masters and draft sets (`SCRYFALL_TYPES`, `SCRYFALL_ALSO`). A core
set is found by any name shops give it ("Core 2021", "Magic 2015", "10th
Edition"; `core_codes`). A Commander deck that names both a set and its
Commander set goes under the Commander set, and Fallout and Doctor Who, which
are Commander decks without saying so, take theirs (`COMMANDER_SETS`). Duel
Decks, From the Vault, Secret Lair and other one-product releases get no set
of their own.

**Korean sets** (Pokémon, `releases.KOREAN_MIRRORS`). Korean Pokémon sets are
the Japanese sets, printed in Korean and released in Korea later, under the
same names and codes. No release source lists them, and a Korean product never
files under the Japanese set (its date is Japan's), so Korean products had no
set and a Korean list offered none. Now a Korean product that names a
Japanese set the site has, by code or by name ("25th Anniversary Collection
s8a Korean Booster Box"), files under that set's Korean twin, added with the
first one: "25th Anniversary Collection (Korean)", the Japanese code, and no
release date, since Korea's is not Japan's and nothing says what it is. You
can give one a date in Admin. English sources never take a twin as the set
they speak of. The hourly tidy files them.

**The back catalogue.** Every set a release source lists is recorded, the
old ones too. A set released before the radar's 180 days becomes a set only
when a product on the site names it by those rules, with its source's date
(as that source's, so a publisher or your own date stands over it); nothing
is added that would stand empty, and no set ever comes from product names
alone (sports cards aside, below). Sets the sources list but the site does not have also stop a product
being filed under a set whose name is only part of the product's ("Black &
White" in "Black & White Dragons Exalted"). TCGdex's set ids are not the
codes shops write, so sets from it carry no code; nor does a set whose code a
source gives to another set as well (YGOPRODeck's SRL is both "Spell Ruler"
and "Spell Ruler (25th Anniversary Edition)"), so each keeps its own date. A
back-catalogue set you delete in Admin stays deleted.

**Sports cards by product line** (`catalogue/sports.py`). No release source
lists sports card releases, so the sports game (Sports cards, at
`/games/sports-cards/`) takes its sets from its products' names: brand, line and
league, such as "Panini Prizm Premier League", "Topps Match Attax Extra" or
"Panini Donruss Optic NFL". Every season of a line is one set, and each
product's own name keeps its season; a set per season would leave most sets
holding one product. Basketball, baseball and racing lines carry NBA, MLB or
NASCAR, and a line made for several sports carries "Football" for its
football sets. Topps's Champions League lines, renamed UEFA Club Competitions
in 2022/23, are one line. A line whose name is an everyday word ("One",
"Select", "Limited") counts only beside its brand's name. A name that names
no line the file knows (a new brand, a club's own box) is left with no set
rather than guessed at: add the line to `LINES` (or a league to `LEAGUES`).
A set's name or a product moved in Admin stays; a renamed set keeps its
address, which is how new products still find it. The hourly tidy files new
products, and `python manage.py file_sports_cards`, which `install.sh` runs
once after an update, files them straight away.

Its sets (the "Pick a set or collection" row and the list on its page) stand
with stock first, most in stock first as every game's undated sets do, but
never more than two in a row from one maker while another's set is still to
come (`compact.mixed_makers`, `MOST_FROM_ONE_MAKER`; the maker is the brand
the set's name starts with). The owner, 9 Dec 2026, saw eleven Topps sets
in the first twelve, as Topps had the most in stock: "everything is topps on
collections now". He chose "Mix the makers".

The game was Football cards at `/games/football/` until 22 Oct 2026.
`file_sports_cards` moves it to its sports address and name (a name you give
it in Admin stays) and moves its page view counts with it. `install.sh` runs
it straight after `migrate`, with the background reader stopped, so neither
the old code nor the new ever meets the other's address. Every old address,
`/games/football/`, a line under it and `/feeds/football.xml`, sends visitors
and search engines to the same page at the new address for good (a 301,
filters kept), once the game has moved.

**Set codes no source lists.** For Digimon, Riftbound and Dragon Ball Super
Masters the hourly `tidy_all` puts each set code in the names of products
still without a set that no set or release source has (a Japanese-only
Digimon EX14, a Masters B24) under "Announced sets to check", from "product
names on the site". Claude checks
them on the publisher's site when it is on (digimoncard.com,
riftbound.leagueoflegends.com, dbs-cardgame.com); otherwise tap Add set with
the set's name, and its products file by the code. These rows are listed
after the sources' own announced sets, so they never push one off the list.
Football has no sets.

Filing runs when a set is added, when an import creates a product, after each
release source read, and in `tidy_all`. To file everything once and see what
happened:

```sh
python manage.py file_sets --dry-run      # what would be filed per game, with examples and reasons
python manage.py file_sets --backfill     # read each source's whole list once (the publishers' booster
                                          # lists and every TCGdex set too), then file
```

`--backfill` reads the One Piece booster list (3 pages), the Dragon Ball
Fusion World booster list (2 pages), the Digimon products page (1 page) and
the Riftbound gallery, news page and up to 2 overviews (4 pages), which count
against the 25 web pages a day, and every TCGdex set (about 200 requests,
100 ms apart). Run it once after updating, or one source at a time with
`--source digimon_products` or `--source riftbound_sets`.

`RIPRAPTOR_RELEASES=0` stops the background reader reading these sources.

```sh
python manage.py scan_releases                         # every source that is due
python manage.py scan_releases --source scryfall_sets  # one source, when it is due
python manage.py scan_releases --dry-run               # what the due sources say; writes nothing but the pages it used
```

The parsers are tested against trimmed copies of each source's real
answer in `catalogue/fixtures/releases/`. pokemon.com refused requests
from the machine that saved them, so its three files are rebuilt from what
was read there by hand and say so at the top.

## Backups, timeouts and runs cut short

`python manage.py backup_db` copies the database with SQLite's own backup,
which reads a consistent snapshot while the site and the cron jobs keep
writing. The copy is named after the database and the time, for example
`db.sqlite3.20261008-0040.bak`, and goes in `backups/` beside the database
unless you pass `--dir`. Only the newest `--keep` copies (5 by default) are
kept; other files in the folder are left alone, so the older
`db-YYYYMMDD-HHMMSS.sqlite3` copies from earlier installs stay until you
delete them. `install.sh` runs `backup_db --keep 5` before an update that
migrates the database, or when the newest copy is over six hours old.

`snapshot_daily_prices` runs a checkpoint after the nightly snapshot: it
folds the `-wal` file back into the database and empties it, so the file
cannot keep growing. If another process is busy at that moment it says so
in the log and tries again the next night.

Every cron line runs its command under `timeout`, set to the command's
budget plus five minutes: the hourly import 55 minutes, `tidy_all` 25,
the stock watcher, the stock alerts, the drop reminders and the search
alerts 9, `check_worker` 10, the nightly
snapshot and backup 30 each, the weekly delivery check 50 and the monthly
GeoIP download 30. Without it a
command that hangs while holding a lock would make every later run behind
the lock give up without a word. A command still running after its limit is
stopped, and killed a minute later (30 seconds for the ten-minute jobs) if
it has not stopped. `deploy/install.sh` and `deploy/crontab` carry the same
lines and both load `.env` first; a test fails when they differ.

The nightly snapshot and the weekly delivery check wait for the import
lock for as long as it takes (`tidy_all` for up to 30 minutes), and their timeout starts only once they hold
it (`flock ... timeout ...`). A full import can still be running at 00:15,
and a wait counted against the snapshot's 30 minutes would stop it before
it started, so that night's price history and checkpoint would be lost.
The hourly import keeps `timeout` outside its 30 minute lock wait, so
the whole line, wait included, ends before the next hour's import starts.

A price import that is stopped part way (a timeout, a deploy, a restart)
cannot record that it ended, so admin would show it as running for ever.
Each `import_prices` run first closes every run that started more than
three hours ago and never finished, with the error "Stopped before it
finished." The prices it saved before it stopped are kept. Because it has
an error, such a run never counts as the day's eBay or Amazon read, so
the next hourly import reads them again. Three hours is longer than the
longest real read (Amazon, about 37 minutes).

## Shared cache

The home lists, the deals page, the newest drops, the sets coming soon and
the feeds are kept in a cache because they read every priced product. The cache is a folder of files, `RIPRAPTOR_CACHE_DIR`,
shared by the web app's workers and every command, so when an import or the
stock watcher finds a restock or a new pre-order, the site shows it on the
next page load once the background jobs rebuild the lists, seconds later while the reader runs. On a server the folder
is `/var/lib/ripraptor/cache` (`install.sh` creates it, owned by
`ripraptor`); on your own computer it is `.cache` beside the code. Deleting
the cache files (`*.djcache`) is always safe. The folder also holds
`listcache/`, the times of the last clears and the build locks for the page
lists (safe to delete too), and
`crawl-paused` while Pause all is on: deleting it resumes reading. The folder outlives a restart, so `install.sh`
empties it once the site has restarted on the new code: lists saved by the
old code can lack a field a migration added.

If the folder cannot be created or written, the site still runs: it logs
"Cache folder ... cannot be used" and each process keeps its own cache, as
before, so changes from imports take up to ten minutes to show. Fix the
folder's owner and restart the site.

Every saved listing or product clears the cached lists. A clear no longer
deletes them: it notes the time in a small file (`listcache/cleared.json`),
and every list built before it is stale (`web/listcache.py`). Each kind of
clear keeps its own time, written under a file lock and only ever raised, so
two processes clearing at once never undo each other's. Visitors keep being served the
stale copy, with the time each of its prices was checked, while the
background jobs build it again and replace it in place, so after the first
fill the cache is never empty and a visitor never waits for a list because
prices changed:

- a list is built by a visitor only when there is none (an emptied cache) or
  its build started more than `RIPRAPTOR_LIST_MAX_STALE_SECONDS` (twenty
  minutes) ago. That build holds a lock file (`flock`, which the system
  lets go of if the process dies): other visitors and workers who need the
  same list wait for it (up to 20 seconds, then build their own) instead of
  all building it at once. Django's own cache cannot be the lock: its file
  cache checks and writes in two steps, so two workers could both take it;
- the end of every import, a restock found by the stock watcher,
  `tidy_listings` hiding eBay prices, a delivery rule change and an
  ordinary save all clear the lists, and the jobs build a cleared list
  again once its copy is ten minutes old (`RIPRAPTOR_LIST_REBUILD_SECONDS`,
  600; two minutes until 1 Dec 2026), not sooner. Until 28 Nov 2026 a forced
  clear was built at the reader's next turn and an ordinary one after 30
  seconds; every job ends with a forced clear, so the reader built every
  list several times a minute, over four fifths of the processor time it
  used. A price change now shows on the lists within about ten minutes; the
  product page itself is never behind;
- the owner's own changes clear hard: any form the owner sends while
  signed in (a save in Django Admin, a hide or a merge on Things to check)
  stops the copies built before it being served at all
  (`web.middleware.OwnerEditsMiddleware`). The reader builds them on its
  next turn, and a visitor who comes first builds them, so a hidden product
  or a corrected price is gone at once rather than after up to a minute;
- a clear waits until the change is committed, so another process cannot
  rebuild the lists from the rows as they were. The home and Deals lists
  read the same offers once; each is dated from when those offers were read,
  so a change saved between the two builds leaves the second one stale;
- the cache keeps up to 20,000 files. Past Django's default of 300, which
  the Claude judge's entries (one per shop page it read) can pass, Django
  deletes a random third of the files, the page lists among them.

The feeds, which no job builds, are still deleted by a clear, at most once
every 30 seconds per process unless forced. The tests keep a cache of their
own, so they never read or clear your development site's cache, and as they
run no background jobs they build a cleared list on the next request
(`RIPRAPTOR_SERVE_STALE` is off in the tests only).

The background jobs that build the lists again (`web/warming.py`):

- the background reader looks at the start of its loop (every 5 seconds)
  for the owner's own edit or a missing list, and every 30 seconds for
  lists that are due (ten minutes old, cleared or not), and builds only
  those, in a thread of their own so its shop reads never wait for a build
  (Background reader, above). While it holds new jobs because the
  processors are busy (Crawler settings), it builds only what cannot wait:
  the owner's edits, missing lists and lists ten minutes old that nothing
  cleared;
- `tidy_all`, `import_prices` and `watch_stock` build what is due when they
  finish;
- cron runs `python manage.py warm_pages --due` every five minutes on its
  own lock. Since 24 Dec 2026 it is what builds a list that is only due: a
  build took the reader from 55 MB to 235 MB and left it about 90 MB heavier,
  so within the hour it read one shop at a time and then restarted. The
  reader now starts a build in a process of its own (`lists_command`), and
  only for the owner's edits and missing lists;
- since 30 Dec 2026 a game's page of one kind (and its list of every product),
  when due, is built again only if what it shows has changed
  (`web/page_changes.py`): a price, stock, a product, or a price beside the
  list. Until then all 132 were built every ten minutes whatever had happened,
  three quarters of what `warm_pages` cost. A changed price reaches the page
  as soon as before. A page with nothing new is still built again every 30
  minutes (`RIPRAPTOR_PAGE_UNCHANGED_SECONDS`; 0 builds every page every
  time). On a full-size copy, with 20 prices changing every five minutes,
  half an hour of runs took 70 seconds of processor time in place of 120;
- scheduled jobs start without Django's checks of the whole project
  (`manage.py` `skip_checks`), a third of the cost of each of the 90 or so
  starts an hour. An update still runs them;
- `install.sh` runs `python manage.py warm_pages` for the new version's own
  cache folder before the site switches to it (since 21 Dec 2026; it ran
  after emptying the cache before).

Visitors' requests never build a list in the background. The site runs two
gunicorn sync workers on a small server: a build is seconds of Python, and a
thread in a web worker would slow every page that worker serves meanwhile
and die whenever the worker restarts. The reader is already a separate
process, so it does the building.

Run `python manage.py warm_pages` to build them all by hand,
`python manage.py warm_pages --due` for only those cleared, missing or
nearly expired, or `python manage.py warm_pages --missing` for only those
not in the cache. A list is built by the same code a page would run, so
prices age out of it under the usual stale rules at its next build, and no
list is served more than ten minutes after its build started.

The lists read only what they need: the products in stock are picked from
their offers first, and the full rows (game, set, prices) are loaded for the
few picked. Every list works out prices per product from the `listing_offer`
index on listings (product, stock, check time, shop, verdict, price and
delivery), so it never reads the listing rows themselves, which carry the
shop's description. That is why the lists add price and delivery rather than
reading `delivered_price`: SQLite cannot read a generated column from an
index.

## Settings

| Environment variable           | Default | Notes |
|--------------------------------|---------|-------|
| `DJANGO_DEBUG`                 | on      | Set to `0` in production. |
| `DJANGO_SECRET_KEY`            |         | Required when debug is off: 50 characters or more, never the one in `.env.example`. |
| `DJANGO_ALLOWED_HOSTS`         | `localhost,127.0.0.1` | Comma separated. |
| `DJANGO_CSRF_TRUSTED_ORIGINS`  |         | Comma separated, with scheme. |
| `DJANGO_SQLITE_PATH`           | `db.sqlite3` | |
| `RIPRAPTOR_CONTACT_EMAIL`      |         | Shows the "Report a problem" section on the how it works page, and is emailed when a refer a friend referral completes (see "Refer a friend"). When set, List your shop enquiries are emailed here instead of to `RIPRAPTOR_INBOX_NOTIFY_EMAIL`. |
| `RIPRAPTOR_STALE_AFTER_HOURS`  | 72      | |
| `RIPRAPTOR_EBAY_STALE_AFTER_HOURS` | 24  | How long an eBay price counts before it must be checked again to be shown as buyable. Never more than `RIPRAPTOR_STALE_AFTER_HOURS`. Was 4 until 16 Nov 2026, when eBay's item checks turned out to be refused to this application. |
| `RIPRAPTOR_USE_FEED_IMAGES`    | on      | Keep retailer images for products without one. |
| `RIPRAPTOR_CHECK_PICTURES`     | on      | Ask shops every hour whether product pictures are still there, and take gone ones off (off in the tests). |
| `RIPRAPTOR_HOME_CACHE_SECONDS` | 300     | How long a feed is kept, and how old a cached page list nothing cleared may grow before the background jobs build it again, when that is longer than `RIPRAPTOR_LIST_REBUILD_SECONDS`. |
| `RIPRAPTOR_PAGE_CACHE_SECONDS` | 600     | How long a built game or set page (each tab and set of filters under its own address) is served whole from the shared cache. 0 turns it off. |
| `RIPRAPTOR_PAGE_UNCHANGED_SECONDS` | 1800 | How long the jobs may keep a game's page of one kind on without building it again while nothing it shows has changed (`web/page_changes.py`). A changed price never waits for this. 0 builds every page every time. |
| `RIPRAPTOR_PAGE_REFRESH_BEHIND` | on | While on, a kept page past its time is still given to the visitor at once and built again behind them, and no copy older than 1.2 times `RIPRAPTOR_PAGE_CACHE_SECONDS` is given. Off: a page past its time is built for the visitor who asks. Always off in the tests. |
| `RIPRAPTOR_CACHE_RELEASE` | unset | The update's own name for the cache entries it builds before the site switches to them (`deploy/install.sh`). Leave it unset in `.env`: every other process reads the name from the `release` file in `RIPRAPTOR_CACHE_DIR`, which `manage.py cache_release use` writes. |
| `RIPRAPTOR_BROWSER_CACHE_SECONDS` | 60 | How long a visitor's own browser may reuse a page served from that cache without asking again (`Cache-Control: private, max-age`). 0 says nothing. |
| `RIPRAPTOR_LIST_REBUILD_SECONDS` | 600 | A cached page list is built again once its copy is this old, and no sooner, whether background work changed it (a shop read, a stock check, a tidy) or not. Lower shows price changes on the lists sooner and costs the reader processor time it would spend reading shops; the owner's own edits are never held to it. |
| `RIPRAPTOR_WORKER_CPU_PERCENT` | 50 | The most of one processor the background reader may use, as a whole number (10 to 400). `deploy/install.sh` writes it into the reader's service as `CPUQuota` at each update. |
| `RIPRAPTOR_JOBS_CPU_PERCENT` | 60 | The most of one processor the scheduled jobs may use together, as a whole number (10 to 400). `deploy/install.sh` sets it on cron's service as `CPUQuota` at each update. |
| `RIPRAPTOR_LIST_MAX_STALE_SECONDS` | 1200 | A cached page list is never served once its build started longer ago than this: the visitor who finds it builds it first. Keep it at twice `RIPRAPTOR_LIST_REBUILD_SECONDS` or more, so the jobs reach a list before a visitor must build it. |
| `RIPRAPTOR_CACHE_DIR`          | `/var/lib/ripraptor/cache` (`.cache` with `DJANGO_DEBUG` on) | The cache folder the site and every command share. Must be writable by the user the site runs as. |
| `RIPRAPTOR_DB_WAIT`            | 20      | Seconds a process waits for the database while another writes, before it gives up with "database is locked" (1 to 600, `ripraptor/database.py`). Leave it unset in `.env`: the website, the reader and the scheduled jobs keep 20, inside gunicorn's 60 second limit. `deploy/install.sh` sets 300 for its own steps, so an update waits for a busy scheduled job instead of stopping (21 Dec 2026). |
| `RIPRAPTOR_WORKER_THREADS`     | 6       | Threads the background reader has: four shop reads, eBay's or Amazon's, and one for stock checks. Most jobs at once (Crawler settings) decides how many are used. 2 suits a server with under 1.5 GB of memory, and `deploy/install.sh` writes 2 on such a server when the setting is missing, and removes that 2 once the server has 1.5 GB or more. Restart `ripraptor-worker` after changing it. |
| `RIPRAPTOR_HELPER_DIR`         | `helper-reads` in the cache folder | Where the pages a laptop helper sent wait until the reader saves them (then they are deleted). The website and the reader must both be able to write there. |
| `RIPRAPTOR_AMAZON_CREDENTIAL_ID` |       | Creators API Credential ID from Amazon Associates. Usually typed in Admin, Amazon instead; set here, it wins. |
| `RIPRAPTOR_AMAZON_CREDENTIAL_SECRET` |   | Its Credential Secret. |
| `RIPRAPTOR_AMAZON_PARTNER_TAG` |         | The Associates tracking tag, for example `ripraptor-21`. Alone, it tags the Amazon search links; with a credential, Amazon is read every 6 hours. |
| `RIPRAPTOR_AMAZON_KEY_FILE`    | `amazon-keys` beside the database | Where the keys typed in Admin, Amazon are kept, readable by the site's user only. |
| `RIPRAPTOR_AMAZON_DAILY_LIMIT` | 2000    | New products looked up on Amazon a day, shared over its runs. |
| `RIPRAPTOR_AMAZON_SHOW_HOURS`  | 24      | How long an Amazon price is shown on its product page after it was checked. |
| `RIPRAPTOR_EBAY_APP_ID`        |         | Production App ID (Client ID) from developer.ebay.com. |
| `RIPRAPTOR_EBAY_CERT_ID`       |         | Its Cert ID (Client Secret). |
| `RIPRAPTOR_EBAY_CAMPAIGN_ID`   |         | eBay Partner Network campaign id. All three set means eBay is read every hour. |
| `RIPRAPTOR_EBAY_DAILY_LIMIT`   | 4800    | eBay searches a day at most, spread evenly over the hourly reads. |
| `RIPRAPTOR_GEOIP_DB`           |         | Path of the DB-IP country database for visitor countries. Empty means countries are not recorded. |
| `RIPRAPTOR_AWIN_PUBLISHER_ID`  | 3111686 | Awin publisher id; loads Awin's MasterTag on every public page. Empty means no Awin script. |
| `RIPRAPTOR_ZEPTOMAIL_TOKEN`    |         | Send Mail token from a Zoho ZeptoMail Mail Agent. With `RIPRAPTOR_MAIL_FROM` set, turns on back-in-stock emails, drop reminders, search alerts and the Your alerts box. |
| `RIPRAPTOR_ZEPTOMAIL_URL`      | `https://cpaas.zoho.com/v1.1/email` | The API address shown on the Mail Agent's API page (Zoho CPaaS, formerly ZeptoMail). |
| `RIPRAPTOR_MAIL_FROM`          | `alerts@ripraptor.com` | The sending address, on a domain verified in ZeptoMail. |
| `RIPRAPTOR_ZOHO_MAIL_FILE`     | `zoho-mail` beside the database | Where the Zoho Mail connection saved from Admin, Email sending is kept (Client ID and Secret, refresh token, mailbox, From address, and whether every site email goes through it). Empty in tests. |
| `RIPRAPTOR_OUTREACH_TOKEN_FILE` | `outreach-zeptomail-token` beside the database | Where a ZeptoMail token for shop emails alone is kept, saved from Admin, Sending shop emails. Without one, shop emails use `RIPRAPTOR_ZEPTOMAIL_TOKEN`. |
| `RIPRAPTOR_OUTREACH_PASSWORD_FILE` | `outreach-mail-password` beside the database | Where the Zoho mailbox's app password is kept, saved from the same page, for sending shop emails through the mailbox. |
| `RIPRAPTOR_SITE_URL`           | `https://ripraptor.com` | Used for links in emails. |
| `RIPRAPTOR_DISCORD_WEBHOOK`    |         | Optional. A Discord channel's webhook address that gets every update until the first channel is added in admin (Discord channels). Keep it secret. |
| `RIPRAPTOR_PREORDER_ALERTS_FROM` | written by install.sh | ISO date or date and time (UK time without a zone). Alerts asked for from then on are also emailed when a shop opens pre-orders. `deploy/install.sh` adds it with the install moment when it is missing and never moves it. Empty means no pre-order emails. A value that does not parse stops the site starting. |
| `RIPRAPTOR_INBOX_NOTIFY_EMAIL` |         | Your own address. Each new Message us message is emailed to it through ZeptoMail with a link to reply in admin, and so are crawl problems (see below). Never shown on the site. |
| `RIPRAPTOR_NTFY_TOPIC`         |         | A long, unguessable ntfy topic name. Each new message, and each crawl problem, sends a push to the free ntfy phone app subscribed to it. The push holds only a title and a link to admin, never a name, the words, a shop, a product or a price. |
| `RIPRAPTOR_NTFY_URL`           | `https://ntfy.sh` | The ntfy server, if you run your own. |
| `RIPRAPTOR_AUTO_CATALOGUE`     | on      | Shop reads add sealed products they find that the catalogue does not have yet. `RIPRAPTOR_AUTO_CATALOGUE=0` adds none: a close match waits under Shop products to review and the rest are listed as unmatched on the run. |
| `RIPRAPTOR_FINDER`             | on      | The background reader looks for other shops selling products that one shop sells, or none (see "Stockist finder"). `RIPRAPTOR_FINDER=0` turns it off; `find_stockists` still runs by hand. |
| `RIPRAPTOR_RELEASES`           | on      | The background reader reads free publisher and community sources for announced sets and release dates (see "Release radar"). `RIPRAPTOR_RELEASES=0` turns it off; `scan_releases` still runs by hand. |
| `RIPRAPTOR_AUTOPILOT`          | on      | Every hour the site answers the Things to check rows its evidence settles, each listed with Undo (see "The autopilot"). `RIPRAPTOR_AUTOPILOT=0` stops the hourly run; Sort what you can now still runs it. |
| `RIPRAPTOR_BOT_LIMIT`          | on      | Bots are held to their share of the processors and wait while the server is busy (see "Bots on the website"). `RIPRAPTOR_BOT_LIMIT=0` switches it off. |
| `RIPRAPTOR_CLAUDE`             | on      | The Claude judge may run (see "The Claude judge"). It still sends nothing until a key is saved and it is switched on in Things to check. `RIPRAPTOR_CLAUDE=0` stops it whatever the page says. |
| `RIPRAPTOR_CLAUDE_API_KEY`     |         | An Anthropic API key. Leave empty and save the key from Things to check instead; set here, it wins over the saved one. |
| `RIPRAPTOR_CLAUDE_KEY_FILE`    | `claude-key` beside the database | Where a key saved from the page is kept, readable only by the site's user. Never in the database or its backups: save the key again after restoring onto a new server. |
| `RIPRAPTOR_CLAUDE_MAX_MONTHLY_USD` | `100` | The highest monthly limit the page accepts, in US dollars. |
| `RIPRAPTOR_CLAUDE_PAGES`       | on      | Before Claude is asked about a row, read the shop page(s) it is about for evidence (see "The shop's own page"). `0` sends only what the site holds. |
| `RIPRAPTOR_CRAWL_PUSHES`       | on      | Server alerts may email and push you (see "Server alerts", where each is switched and tuned). Also a possible pricing mistake at a shop, at most 4 times a day. `RIPRAPTOR_CRAWL_PUSHES=0` turns them off; new messages are still sent. |
| `RIPRAPTOR_ADSENSE_CLIENT`     |         | Google AdSense publisher id (`ca-pub-...`). Empty means no adverts and no Google script. Pages marked noindex never carry it. |
| `RIPRAPTOR_TWO_STEP`           | on on the server; off with `DJANGO_DEBUG` on | Admin and the dashboard take an authenticator app's code as well as the password (see "Admin sign-in security"). `0` switches it off. |
| `RIPRAPTOR_GOOGLE_VERIFICATION` |       | The content of Google Search Console's HTML tag. Empty means no tag. |
| `RIPRAPTOR_BING_VERIFICATION`  |         | The content of Bing Webmaster Tools' HTML tag (`msvalidate.01`). Empty means no tag. |
| `RIPRAPTOR_ANDROID_PACKAGE`    | `com.ripraptor.app` | The Play app's package name (see "Android app on Google Play"). It can never change once the app is published. |
| `RIPRAPTOR_INDEXNOW`           | on on the server; off with `DJANGO_DEBUG` on | Each hour, send the product pages that changed to IndexNow (Bing and others), and once a day the game, set and guide pages that did. `0` stops it. |
| `RIPRAPTOR_GA_ID`              | `G-TZW5ZVM9H8` on the server; empty with `DJANGO_DEBUG` on | Google Analytics 4 measurement id. Each visitor is asked first; see "Google Analytics". Empty means no card and no Google script. |

A sample email for ZeptoMail (their account review, or Templates on a Mail
Agent) is in `docs/zeptomail/`: the price alert shoppers ask for on a product
page, as HTML and plain text, with ZeptoMail merge fields (`{{product_name}}`,
`{{price}}`, `{{max_price}}`, `{{product_image_url}}`, `{{product_url}}`,
`{{unsubscribe_url}}`) where the site puts the live values
(`web/templates/web/email/price_drop.html`). The site sends its own HTML, so
the template is not used for sending.

## Games

The games the classifier recognises are listed in `catalogue/classify.py`
(`GAMES`): Pokémon, Magic, One Piece, Lorcana, Yu-Gi-Oh, Star Wars
Unlimited, Flesh and Blood, Digimon, Dragon Ball Super, Riftbound,
Cardfight!! Vanguard, Weiss Schwarz, Union Arena and sports cards (football,
American football, basketball, baseball and racing, filed by product line:
see Filing products under sets). A game is created
in the database the first time a shop product of it is imported, so adding
one means adding its words there, its filter labels in
`catalogue/types.py`, its eBay search word in `catalogue/ebay.py` and its
prefix to `GAME_PREFIX` in `catalogue/matching.py`. Pick games several
shops stock: one shop's price is a listing, not a comparison.

## Languages

Every product's language is read from its name, and failing that its set's
name and code, by one set of rules (`catalogue/languages.py`), and stored on
the product. The language filter (English, Japanese, Chinese, Korean, Other
languages) uses it, the product page says it beside the product type and in
its details, and search finds it ("japanese 151"). It is set when a product
is saved, by `python manage.py set_languages` (the update runs it), and every
hour by `tidy_all`. To correct one, put the language in the product's name,
for example "(Japanese)".

What counts, in order:

- **Guards first:** "not Japanese", "rulebook in Dutch", "made in Japan",
  "Chinese New Year" and "Asian English" say nothing about the cards.
- **Stated:** a language word in English or the language itself
  (Japanese, Korean, Simplified Chinese, Deutsch, Japonais), a product
  named in another language (Top-Trainer-Box, Coffret Dresseur d'Elite,
  Bustine), a script (kana, Hangul, Thai, Cyrillic, Chinese characters,
  Simplified or Traditional where a character says which), or a seller's
  code where it cannot be a word: "(JP)", "[DE]", "- FR" at the end, "JP
  Version", and the tokens JPN, CHN and KR. eBay titles are also read
  loosely: an upper-case JP, KOR, CHS or CHT on its own counts there. A bare
  JP in a shop's title does not (it may be a player's country on an English
  deck), and neither do "SC", "It" in Wreck It Ralph, "De" in Cruella De
  Vil, Magic's "Kor" or "Germany". For Pokémon, the codes only a stated
  language has: Simplified Chinese (CSV8C, CBB3, Gem Pack, 151C), a letter
  after a Japanese code ("s7D F" Traditional Chinese, "SV8-T" Thai), and
  the Thai and Indonesian sets (sv9s, MA2); for One Piece, OPC and OPK.
- **English** ("English", "Eng", "(EN)") then outweighs what is implied.
- **Implied, Pokémon only:** a set code with a letter after the number,
  which only Asian editions have (sv2a, sv5M, s12a, SM12a, M2a); a
  Japanese-only kind of product (High Class Pack, Deck Build Box, Premium
  Trainer Box) or set name (Terastal Festival, VSTAR Universe, Eevee
  Heroes, Ninja Spinner). These mean Japanese, because Korean and
  Traditional Chinese reuse the codes but say so. English numbering (SV3.5,
  SV08, SWSH12.5), bare codes English shares (SV8, SM6, M2) and set names
  English shares (Black Bolt, White Flare, 151) say nothing. A kind or set
  name only mainland China has means Simplified Chinese the same way:
  Mid-Autumn Festival boxes, and the sets Terastal Grand Gathering, Pursue
  (or Chasing) Glory Together, Black (or Dark) Crystal Blaze, Blade
  Awakening, Brilliant Illusions, Paradox Veil, Stellar Crystal and
  Storming Emergence (`SIMPLIFIED_SETS`). A shop that leaves the language
  out of one of these then joins the other shops' Simplified Chinese page
  at the next hourly merge, instead of standing apart as English.

"Chinese" with something that says which Chinese ("Chinese Gem Pack Vol 4",
"(csv9C) Slim Booster Box Chinese") is that one, here Simplified Chinese.

Union Arena's set codes say the edition: UA53BT is the Japanese release,
UE53BT (and UEX) the English one, so a title with only a UA code is
Japanese. Its names drop the game's name, "English Version", the set code
and "Vol 1" (`union_arena_name` in `catalogue/classify.py`), so "Jujutsu
Kaisen Union Arena English Version Booster Box" at Collectors Kingdom and
"UE03BT Jujutsu Kaisen Booster Box" at Transcendent Cards are one product.
A title that is only a code and a set gets its kind from the code (BT a
booster box, ST a starter deck). Collectors Kingdom, Transcendent Cards and
Attic Cards were added on 13 Oct 2026 for Union Arena.

Football boxes are read by language words and scripts only: JPN, KOR and
GER are team codes there. A title that states two languages, or joins a
Japanese-only set to another ("Destined Rivals / Glory of Team Rocket"), is
mixed: it never matches by name and the autopilot never acts on it.

A shop or eBay title in another language never matches a product by name
(a title naming no language counts as English, so it only suggests our
Japanese product, never links it),
two products in different languages are never duplicates (so never merged),
a product is filed only under a set of its own language, the autopilot says
no to a found page or hides a price whose title is plainly in another
language, and Claude is told both languages. New products from a shop title
that gives only a code ("151 (sv2a) Booster Box") are named with the
language in words ("... (Japanese)").

## Product types per game

`catalogue/types.py` lists, for each game, which product types it has and
what its players call them: Play booster box and Commander deck for
Magic, Structure deck for Yu-Gi-Oh, Illumineer's Trove for Lorcana, Hobby
or retail box for sports cards, and so on. The type filter on game, set,
search and swipe pages offers only the types that game's catalogue holds,
in the game's words, and product pages use the same words. Magic's
collector boosters are their own types, and `tidy_catalogue` retypes any
that were filed as play boosters. Browsing also filters by price band and
by products compared at two or more shops.

The type filter is exact, so a product's type must be right. A shop's
category can be wrong (a pack filed under "Booster Boxes"), so a name that
plainly says another type wins (`plain_type` in `catalogue/classify.py`):
booster pack, booster box, Elite Trainer Box, bundle or tin. Names that
say two types, or that no rule reads safely (checklane, double pack set,
starter pack, mystery box), keep their type. A few names settle their own
type whatever else they say (`SETTLED_KINDS`): a mini tin is a tin, even
from a shop's "display" of them, and a single pack blister (one pack and a
promo) is a booster pack, not a bundle. The owner, 11 Nov 2026, found
"Mini Tins Assorted Display 30th Celebration 1 At Random" among the booster
boxes and "Pitch Black Single Pack Blister (Slowpoke)" among the bundles.
This is applied when a
product is made from a shop title, by `python manage.py set_types` (the
update runs it; `--dry-run` lists what would change), and every hour by
`tidy_all`. A type you set in Django Admin is never changed, and a product
is only given a type its game uses.

## Release schedule (the owner's calendar of drops)

The owner, 16 Dec 2026, with a spreadsheet of 36 drops across eleven games:
"add these drops to our calendar so we ensure the shop is ready to sync and
display them. It needs to be able to do this dynamically as we add to the
schedule". `catalogue/schedule.py`, `ScheduledRelease`, Admin, **Release
schedule** (`/admin/schedule/`, `web/schedule_admin.py`), tests in
`catalogue/tests_schedule.py`.

**The file.** A spreadsheet saved as CSV with the columns `game, set_name,
set_code, release_type, language, region_basis, release_date,
prerelease_start, prerelease_end, date_status, source_name, source_url,
source_checked, public_visibility, notes`, and, for its products, `product_name,
barcode_ean_upc, barcode_status, image_url, image_page_url, image_status`: one
product a row, the line's columns repeated on each (the owner's file, 17 Dec
2026). Days are written `2027-01-29` (or `29/01/2027`); `date_status` is
`official`, `reported`, `TBA month`, `TBA quarter` or `TBA`;
`public_visibility` is `admin only`, `public` or `hidden`. Upload it on the page
as often as it grows, or load it on the server:

```bash
python manage.py load_release_schedule /path/to/schedule.csv
```

A line already on the calendar is updated (the same set code, else the same
name, in the same game and language), a new one is added, and a line or product
the file leaves out stays. A line whose game the site does not have is left out
and named. **Download the schedule as it is now** gives the same kind of file
back, to add to. One line can also be added or corrected by hand under Admin,
Scheduled releases.

**The schedule is not kept in the code.** It is the owner's research and the
code is public. Nothing loads it at an update.

**On the site by itself, 60 days ahead** (the owner, 17 Dec 2026: "I add the
release schedule then the set gets added with the products all by itself.
Should be in a dropping soon state where it still lists the products and then
when drop day happens it changes to live ... Sets should only be visible 60 days
in advance to allow for Google to find the new urls"). `schedule.bring_on`
runs after each upload and every hour in `tidy_all`. A line whose day (or the
first of its announced month) is 60 days away or nearer, and not more than 30
days past, goes on:

- **Its set** is found by its code, its name, or the site's set under a shorter
  or longer form of it ("Flowing Fists" for "Mega Evolution Flowing Fists", with
  no day or a day within 45 days of the line's; a series long out, such as
  "Mega Evolution", is never taken), else added. It is dated with the file's
  day where it has none of the owner's or a publisher's.
- **Its products**, as the file lists them, named as the file names them with
  the set's name in front ("Mega Evolution Flowing Fists Elite Trainer Box").
  Each is looked for first among the products the site has (by its barcode,
  then by the importer's own matching, `importers.already_listed`), so a product
  shops list already is used, never made twice. One filed under a set whose name
  is only part of this set's ("Mega Evolution") moves to this set, and the
  shops' products with no set that name it are filed under it at once. A deck
  or collection line the file lists no product for is one product of its own
  name ("HERO Force Structure Deck", "Valentine's Box"). A set the file lists no
  products for goes on alone; its products come as shops list them. A product
  name the site cannot tell is a sealed product is named on the page, not made.
- **Barcodes and pictures** from the file are used only where the file is sure
  of them: a barcode whose status says conflict, another code, not found or
  unverified is not used (a barcode is how a shop's page finds its product), nor
  one another product carries; a picture whose status says replace, shared or
  not found is not used.
- **Dropping soon.** Until its day a product no shop has yet says "Dropping
  soon" with its day in lists ("Out 6 Feb") and "Dropping soon: out 6 February
  2027." in its price box, never sold out, with no "In stock instead". As shops
  take pre-orders their prices show as usual; on the day it is live like any
  other. The set leads its game's set list, newest first, and its pages go into
  the sitemap.
- **Coming soon, and pre-order only** (the owner, 17 Dec 2026). A set still to
  come sits with the others in every list of sets, its card marked **Coming
  soon** until its day (the `upcoming` template filter), and opens on its
  products. Until a product's day (its own, else its set's) a shop's "in stock"
  for it is written as a pre-order: by each read (`importers.apply_offers`, one
  query a read for `drops.unreleased_products`), by the ten-minute stock checks
  (`probe.record_probe`), and by the hourly tidy's "pre-orders until drop day"
  section for anything written before its set had a day. On the day the next
  read finds it in stock. A set with no product listed yet stays out of the
  lists (a card would lead to nothing); its page says it is coming soon and
  that its products show as soon as a shop takes pre-orders.
- A line marked **hidden** (in the file, or **Keep off the site** on the page)
  never goes on by itself, nor one whose set the owner marked Not a set under
  Announced sets to check. Events (pre-releases) stay on the calendar.
- A line with a **stand-in name** ("Universes Beyond unnamed Aug 2027": the
  words unnamed, untitled, unannounced, TBA, TBC, TBD, to be announced,
  confirmed or named) waits for its real name, and the radar is not told of
  it. A page's address comes from its name, and one that changed later would
  lose what search engines had found (the owner, 17 Dec 2026). A file that
  gives the real name adds it as a new line, which goes on as usual; remove
  the stand-in line from the page.

**The release radar** still hears of every English set line as one more
source, `owner_schedule`. Marked public, inside its window its day counts as a
publisher's would. The schedule's day never replaces the owner's own date or a
publisher's, a publisher's replaces it later, and no public page says a date
came from the schedule.

**Its products are checked like a drop's** from `heat.DROP_BEFORE` (14) days
before its first day (its pre-release, where it has one) to `heat.DROP_AFTER`
(7) days after its last: every ten minutes at every shop
(`schedule.due_products`, read by `heat.heat_scores`).

**The page** lists the lines by day (Next two weeks, Later, No day yet, Out
already), each with a light and one sentence: ready (products on the site, on
sale at N shops), waiting, or nothing on the site yet; what the site shows for
the set and its day, or the day it goes on by itself; the file's products, each
linked once it is on the site or with why it is not; when the stock checks step
up; the source and notes; and **Keep off the site** (or **Let it go on the
site**) and **Take off the schedule**. Keeping a line off puts nothing more on
from it; a set already on the site stays until the set is changed under Sets.
Taking a line off removes its waiting note from Announced sets to check and
never removes a set.

## Set logos and the set banner (17 Dec 2026)

The owner's brief: "Redesign RipRaptor's set banners and set thumbnails into a
consistent, automatically generated system across all supported trading card
games." One banner for every game (`compact/set.html`): the set's logo on the
left with no box round it, a fine line, then its game, its name, its price a
pack (or its cheapest pre-order) and its day, all written by the page, never
drawn into a picture; on the set's colours (`set_colours`) with fine diagonal
lines, in light and dark. Long names wrap. The game's picture at the end only
shows where the set has no artwork of its own. Tiles in the lists of sets use
the same picture.

**Which picture shows** (`ProductSet.shown_logo`, the `set_picture` tag):

1. The owner's own upload (the set's **own picture** in Admin). Nothing
   automatic ever changes it.
2. The logo kept from an approved source (`ProductSet.logo`, a WebP made from
   the original, which is kept too in `media/set_logos/original/`).
3. A product's photo, as before.
4. The game's placeholder outline.

**Where logos come from** (`catalogue/set_logos.py`):

- **Logo sources** (Admin): the hosts a logo may be downloaded from, who
  allowed their use, and the pause between requests. Only an `https` address on
  an enabled source is ever asked for. The Pokémon press site's
  (`imgeucdn.gamespress.com`, ten seconds apart as its robots.txt asks) is
  added by itself, with the owner's note that its use was confirmed.
- **Logo address** on a set: an image address on an approved source, such as one
  copied from a press site. Downloaded at night by `refresh_set_logos` (cron,
  05:45, its own lock), checked again weekly with the last copy's ETag and date
  so an unchanged logo is not sent again. A reply that is not a picture, over
  8 MB or under 64 pixels is turned away. A failed download keeps the last good
  logo and waits longer each time (1 hour, 6 hours, a day, 3 days, a week).
  **Download their logos now** in the set list does up to five at once.
- **Upload a logo pack** (Admin, Logos to check): a zip of logos as a press
  site's download basket gives them. Each file whose name surely names one set
  becomes its logo (`set_logos.match`: the set's own words; or its words after
  a series the game's other sets name, "Mega Evolution Ascended Heroes"; or two
  or more words ending one set's name, "Delta Reign"; or a set's code alone).
  Japanese and English never match each other. Anything less certain waits in
  **Logos to check** with the sets it might be: choose its set, save, then
  **Use each as its chosen set's logo**, or **Turn away**. The zip is read in
  memory, never unpacked to disk: at most 400 files and 200 MB.
- **Keep this logo** on a set stops every automatic change to it.

Each kept logo is trimmed of empty edges, made at most 600 pixels wide, and
saved as a see-through WebP at the best quality under 50 KB (lower steps only
when needed). No background, price, date or name is drawn into it.

**Not automatic, on purpose.** The Pokémon press site fills its logos tab with
its own script, from addresses its robots.txt asks robots to stay out of
(`/Files/AjaxThumbnailFetch`, `/Files/Download`), and it has no page per set.
So no robot looks for logos there: they come as a pack the owner downloads, or
as one logo's image address. No source for the other games is approved yet; one
is added in Logo sources once its terms are confirmed, and the same pack upload
and logo address work for every game.

**Backups.** Logos live in the site's media folder on the server, which updates
keep. The nightly backup (`backup_db`) copies the database only, not media.

## Drops

`/drops/` is the one page for new sets (Drops in the header and every
footer). It has two sections, plain links that work without script, and
game chips (`?game=pokemon`) that apply to both:

- **Coming soon** (the default): every set still to come that has a date
  the site trusts, soonest first under This week, This month and one heading
  per later month, then "Date not announced yet" for undated sets a UK shop
  already takes pre-orders for. A set's own date is always a full day (the
  release radar writes one only from the publisher or two sources that
  agree, or you type it); an accepted month-only announcement shows its
  month, never a day. Announcements still waiting on Things to check are
  never read.
- **Out now** (`?show=out`): what the old Latest drops page listed (released
  in the last 45 days or first listed by a shop in the last 14) that a shop
  has in stock, as product cards with Buy now, with sort and filters folded
  under "Sort and filter". Below them, "Just out, not in stock yet" lists
  sets out in the last 14 days that no shop has in stock, saying so, with
  Pre-order when a shop still takes pre-orders and never a reminder.

Each Coming soon card is short: the date tile, the set, "Out in 5 days"
(with a live countdown only within the week), one line with the best offer
("Pre-orders from £x delivered at 3 shops", or "In stock from £x" when a
shop sells it early) and which product and shop that is with when it was
checked, and one main button: Pre-order or Buy now to that shop through
`/go/`, or Remind me when no UK shop has it, or See the set (its own page)
when neither can be offered (emails not set up, or out today after the 9pm
cut-off). Remind me is a second, quiet button otherwise. The best offer is
the cheapest UK pre-order across the set's products, counting a product's
pre-order even when another shop sells it from stock for less, the same
listing the Coming soon rows pick; the product list shows that pre-order
beside the product's cheapest offer. A product with its own later release
date is left out of both, as it is out of the reminder emails. Remind me and "See all N products" (each product's
cheapest shop, its checked time and its own button) are `details`
elements, so they open without script. Offers are UK shops only, never eBay
or Amazon. A set whose day has come with no shop listing it says "It is
out, but no UK shop we check lists it yet". Remind me is only offered while
a reminder could still be sent (`drop_alerts.can_send`: not after the day,
nor on the day after the 9pm email window), and the sign-up refuses it
otherwise; undated sets take no reminder. On a set out today the form says
only one email can still go. A Remind me link from another page opens that
form with the email box focused.

### Sets not sold in UK shops

Some real sets never reach a UK shop: they are sold only at events or
direct from the publisher (Magic's Mystery Booster Commander Edition is a
Festival in a Box and a Secret Lair presale). Such a set is marked **Not
sold in UK shops** on the set in Django Admin (Catalogue, Sets: a tick box
in the list, a filter, and "why not in shops" on the set's form for the page
that says so). Tick it yourself, or Claude ticks it (see "Sold in shops?"
under The Claude judge). A marked set is left off Drops (both tabs), the
Coming soon rows on the home page, and the reminder sign-up
(it answers not found); reminders already waiting for it are deleted at
the next reminder run without an email. Its own page still shows, with
"Sold at events or direct by the publisher, not in UK shops." under the
heading where the date line is (`browse.set.not_in_shops` in Site wording).
Untick it to put the set back.

`/new/` (the old Latest drops page) answers a permanent redirect to
`/drops/`, or to `/drops/?show=out` with its filters when it had any, and
is out of the sitemap. Out now has its own title and description
(`meta.drops.out.*`). Views of `/drops/` count under the Latest drops kind
in Insights, so its history carries on.

Queries: Coming soon is six with an empty cache (the three drop queries in
`catalogue/drops.py`, Out now's count per game, the first product's date and
the wording), and Out now about fourteen, however many drops there are.

### Coming soon rows

The home page has one Drops section, the drops page in small: up to 3
Coming soon rows (only sets a shop takes pre-orders for, most popular
first, see "Your games first" below) under a "Coming
soon" heading that opens `/drops/`, then an "Out now" row of products just
out and in stock (the same products as `/drops/?show=out`, which its heading
opens), so everything it shows is behind its link. Out now holds only products
that are out by the UK date: one whose own or set's release date is still to
come stays under Coming soon, however a shop marks it (a shop taking orders
early is not the release), and a date that has passed is never taken as stock.
An undated product counts by its shops alone. Out now cards, and cards in the
In stock tab or with the In stock filter on, lead with the cheapest shop that
has it in stock, never a cheaper pre-order (`views.in_stock_offers`), and then
leave out the Price check, which was worked out on that other price. A game's lists had the
rows too until 1 Jan 2027 (the owner, of All Pokémon products: "Don't want preorders or coming
soon drops on this page"): they lead with products, and Drops holds what is to come. The home page shows sets
still to come as compact rows: the set, game, date, best price with when it
was checked, and one button, Pre-order (or Buy now) to the cheapest shop
through `/go/`, or Remind me, which opens that set's reminder on the drops
page (`/drops/?remind=<id>#drop-<id>`), or See the set when no reminder
can be taken. "See all" goes to `/drops/`. A set page says when it is out
in the line under its heading ("due out on <date>", or "Release date not
announced yet."), and the small print under that names the release source
that gave the date.

A set marked Not sold in UK shops never counts. Otherwise a set counts when
its date is today or later, or when it has no date but a
shop (never eBay or Amazon) has one of its products on pre-order, checked
within the stale window, and no shop already sells one from stock. The list
is one query (`web/views.py` `coming_soon_sets`), cached under
`web:coming-soon:v2` and `web:coming-soon:v2:<game>`, and cleared with the
other lists, including whenever a set is saved. The wording is under "Coming
soon sets" and "Drop tracker and drop reminders" in Site wording.

Reminders (`catalogue/drop_alerts.py`, model `DropAlert`) work like back in
stock emails and need the same ZeptoMail settings; without them the form
does not appear. The form works without JavaScript (it posts, then shows a
"Check your inbox" page); with it the answer replaces the form. A confirm
email goes first and nothing else is sent until it is pressed. Then up to
three emails, each once and each listing the cheapest offers with their
prices, shops, checked times and a "See prices" link to the product page
(never `/go/`: an email sends no Referer, so a click from it would reach the
shop untracked):

1. Pre-orders open: a UK shop opens pre-orders on one of the drop's products
   after the reminder was confirmed and before the day before the drop, and
   still takes them. The email names the shops that opened and always lists
   their prices, then the cheapest others.
2. Out tomorrow: from 8am UK time on the day before a dated drop. If the
   set's date moves after it went, it is sent again the day before the new
   date (the reminder keeps the day it was for in `eve_for`).
3. Out today: from 8am on the day, after which the address is deleted.

A product with its own later release date (a collection that follows the
set) is not part of the drop: it is left off the card and out of the emails.
A month-only set a shop already sells from stock counts as out, as on the
Coming soon list: it is not listed as still to come and takes no reminder.

The day-before and drop-day emails go only between 8am and 9pm; a window
missed is skipped, never sent late. A month-only drop hears only about
pre-orders until its day is published. Reminders are deleted unconfirmed
after a week, once their drop has passed, and after a year in any case.
Every email has an unsubscribe link that deletes the reminder at once. One
address can wait on 30 confirmed drops; one internet connection can ask ten
times an hour, and one email address is sent at most three confirmation
emails a day across every set, however many connections ask (both counted
in the shared cache under a one-way hash); asking again within ten minutes
sends no second confirmation. The form answers "Check your inbox" for every
address, so it never tells a stranger whether an address already has a
reminder. The Terms page says all this.

`send_drop_alerts` sends what is due. It is safe to run at any time and from
two processes at once (each email is claimed before it is sent and handed
back if ZeptoMail fails). Cron runs it every 15 minutes at 9, 24, 39 and 54
past, minutes no other command starts on, on its own lock
(`/tmp/ripraptor-drops.lock`). `deploy/install.sh` installs the line; run
`deploy/install.sh` again after updating, or add it by hand from
`deploy/crontab`. Reminder events are recorded with the alert counts
(`drop_asked`, `drop_confirmed`, `drop_sent_<stage>`, `drop_stopped`) but are
not yet shown on Insights; drops page views count with Latest drops.

`seed_demo` adds five fictional "(demo)" sets dated from today so the page
has something to show locally.

### Drop spotlight and every alert

For a big release (the owner, 31 Oct 2026, for Delta Reign: "so they can be
ready in one tap"), Admin, Drop spotlight puts one set at the top of the
home page, under the search box, until 14 days after its release day. Pick
the set, and add the invite link of the Discord channel RipRaptor posts its
restocks to (Admin, Discord channels; choose the set there under Sets), and
save. Empty the set to take it down. The row's Now line says whether it is
showing and how many people have every alert.

The panel is in the poster style: up to four of the set's boxes with a
picture, fanned out, the set's name in capitals ("Delta Reign is coming.
Be ready."), its day with a live countdown in its last week, and a list of
numbered steps to be ready:

1. **Get every alert** (when email is set up and the drop has a date): one
   email address and one confirm link for the drop reminder's emails
   (pre-orders open, the day before, release day) and then **restock
   emails** for 30 days after the day (`drop_alerts.RESTOCK_DAYS`): when one
   of the set's products comes into stock at a UK shop, never eBay or
   Amazon, at a fair price, no more than a quarter over its RRP when the RRP
   is known (`FAIR_MARKUP`). Only products not in stock when it last looked
   are news, so a product that sells out and comes back is news again. At
   most one email an hour, between 7am and 11pm UK time, listing the
   products that came back, cheapest first, with links to their pages. Once
   the drop is out the step offers restocks alone, and it can still be
   asked for while they run.
2. **Join the Discord**, when an invite link is set.
3. **Pre-order at a fair price** while UK shops take pre-orders (to the
   drop on the drops page), or **Buy at a fair price** once it is out and in
   stock (to the set's page).
4. **Know the fair price**: the set's page with every product's price.

The panel is a details element whose summary is its bar: the game and "The
next big drop" beside Hide while open, and once folded a slim dark bar with
the set's first box, its name, its day and Show. It folds without
JavaScript too. With it, a panel hidden on a device stays folded there on
every visit until it is shown again, and once every alert is asked for the
panel folds by itself (after the form's "check your inbox" shows for a
moment) and its bar says "Check your inbox to confirm", then "Alerts set"
on later visits (`spotlight_state.js`, inlined after the panel so it folds
before it is painted). The heading uses the set's own name without its
series: "Mega Evolution—Delta Reign" is "Delta Reign" (`spotlight_name`),
so it is short and carries no dash. The pictures take one box of each kind
first, so three Elite Trainer Boxes do not crowd out the booster box.

Every step works without JavaScript. With it (`web/static/js/spotlight.js`)
the steps done on this device are ticked and counted ("2 of 4 done", then
"You are ready for Delta Reign."), kept in that browser's storage as step
names only. The boxes rise into place one after another as the page opens
and spread a little under the pointer; neither moves with reduced motion.

Every alert is a drop reminder with restocks (`DropAlert.restocks_asked`,
turned on as `restocks` by the confirm link), so the drops page's own Remind
me is unchanged, every email has the same link that deletes the address,
and asking for every alert with an address that already has a reminder
sends a confirmation again: only its link turns restocks on. The reminder
is deleted when its restock days are up. The wording is in Site wording
under the home page ("Drop spotlight") and the drop reminder emails.

## Desktop browsing

The owner's brief of 26 Nov 2026: make better use of a desktop screen without
changing the site's look or a phone's layout. Everything here is the shared
parts laid out by `site.css` from 64rem (a laptop) up; a phone and a tablet are
unchanged, pixel for pixel.

- **Width**: from 80rem the header, footer and every list in the compact layout
  grow to `--page-wide` (112rem, about 1,800px, `tokens.css`) with the usual
  outer margins. Every other page (a product, a guide, About) keeps
  `--page-standard` (80rem) inside it, so nothing is stretched. The page sits in
  a frame (`base.html .frame`) that holds Ask Rip beside it on a wide screen.
  The header's search box takes the room between the logo and the links
  (`--desk-search`, 60rem at most).
- **Three steps** at the top of every list, each an existing part with its label
  from the registry (`compact.step.*`): 1. Choose a game (the dock's game bar
  as a row of bordered buttons the width of the page, each game's icon beside
  its name; the row shows All and the first five games, `feed.DESK_BAR`, and
  the less popular ones (marked `data-later`) open under More, a fold that
  needs no script. Where the row has room for more of them (a wide screen, or
  Ask Rip folded away), `games-fit.js` measures each button's own width and
  brings in as many as fit with every name whole, and drops More once none
  are left (the owner, 9 Dec 2026: "if they can be shown they should be").
  It is inlined straight after the row (`inline_static`), so the row is laid
  out before the page is first drawn and never opens with five games that
  then grow (the owner, the same day: "really clunky changes between games");
  the buttons' widths are kept in the browser (`ripraptor.gamesFit`) so the
  next page fits from them before its fonts are in, and the row is fitted
  again when the fonts arrive or its width changes. Without script the row is
  as before. A phone's bar scrolls through every game as
  before), 2. Pick a set or collection
  (`compact_set_row.html`: All sets, then the game's newest 12 sets with their
  pictures, the one in view marked, each a link to the set's own page: never
  with `?type=` after it, which robots.txt closes to search engines; the
  owner, 12 Dec 2026, of `/games/pokemon/ascended-heroes/?type=booster_box` on
  the booster boxes page),
  3. Choose a product type (the type tiles; on a game's own page they link to
  each type's page). Plain links throughout, so they work without script and
  search engines follow them. The sets come from the cached set list
  (`compact.set_row`), with one query for their pictures.
- **Cards**: the compact rows (`compact_row.html`) show as cards in a grid whose
  columns follow the space (`--desk-card`, 15rem at least): the picture in a
  well, the name, the shop, why it is a deal (the same evidence a deal card
  gives), the Price check, the delivered price, the shops, the price a pack,
  Compare prices at the foot and Watch in the corner. A phone still sees the
  row, with the Price check only with Best for ripping on. The deals and sets
  grids take as many columns as fit from 80rem too. The picture well is
  `--desk-deal-well` (10rem), kept short so the words under it have room.
- **The home page** on a desktop screen leads with the row of games, then the
  quiet status line a phone has, today's deals and the sets. It has no browse
  bar: its game and product type choices repeated the steps (the owner, 26 Nov
  2026), and a list's own filters hold the price bands and In stock.
- **Spacing**: the lines between the steps and the list sit closer on a desktop
  screen, so products start about a third higher than they did.
- **Grid or List**: buttons at the end of the switches (`compact_switch.html`,
  `site.js`) show the rows again; the choice is kept in the browser
  (`ripraptor.view`) and put on `<html>` before the first paint
  (`theme_head.html`). Without script the buttons stay hidden and a desktop
  screen shows the grid.
- **Ask Rip beside the page**: from 80rem (about 1,280px) Ask Rip is a column
  on the right (`--rip-side`: 352px on a laptop, up to 380px where there is
  room), sticky as the page scrolls, instead of the blurred popup. It is part
  of the page, with a rule down its left and no card of its own. Top to bottom:
  its heading, the questions, what was asked in the tab, the box that asks Rip
  anything, then Quick insights and the ways in. The questions are quiet rows
  (neutral ground, a thin border); orange is kept for the button that sends and
  for what is chosen. The column is never taller than the screen: on a product
  page Rip's answers scroll in their own space between the product and the
  questions (since 9 December 2026, when a long answer pushed the box under
  the screen and over the footer), and each new answer opens at its question
  with the whole column brought into view; elsewhere only the part under the
  box scrolls, and only on a screen too short to show it all. Either way the
  box is always in reach. It is the same popup
  (`ask_sheet.html`, now in the frame after `<main>`) and the same Rip: the
  page holds its parts in a phone's order and `site.css` orders them beside the
  page, nothing new is asked of Claude, and nothing is fetched ahead while it
  sits there. Ask in the header and its cross open and
  close it; the page takes the space back when it is closed. Open is the
  default; a closed choice is kept in the browser (`ripraptor.rip` in
  localStorage) and read before the first paint (`theme_head.html`), so the
  page never jumps. What was asked in the tab and what Rip did are kept while
  you browse (`ripraptor.chat` in sessionStorage, the last six). Narrower
  screens and phones keep the popup exactly as before.
- **Questions about the list in view** (`web/rip_side.py`, `ask_side.html`):
  on a game, set, type, search or home list, a few one-tap questions named for
  what is in view (best value, cheapest per card, lowest in 90 days; a set's
  page has no sort, so no lowest) and the Deals page. Each is a plain link to
  the list with that switch on, so it costs no Claude call. Beside the page
  they take the place of the popup's own suggestions, so nothing is said twice;
  a page that is not a list shows the popup's. A product page keeps its own
  questions. A question keeps the list's own choices (`KEPT`: its words, game,
  kind, language, price limit or band, and in stock) and only adds its switch,
  and the Ask box sends the same choices with what is typed (`in_view`, as
  `on_<name>` fields), so a request that names nothing of its own ("show me
  the best value") narrows the list it was asked on (`rip_list.browse_url`).
  The owner's test, 15 Dec 2026: on "ETBs under £50", best value "gave 878 all
  products including £153 and pre-orders".
- **Quick insights** under the box (`ask_insights.html`): Today's top deal,
  the strongest saving after it, the lowest price a pack among today's deals,
  the set most wanted this week, and the shops with the most deals. Each says
  its name and figure in full; nothing is cut with dots. All of them come from caches the
  background reader already fills (`feed.insights`, `compact.peek`), so
  showing them runs no database query; when a cache is empty the line is left
  out.
- **Steps on pages with no sets**: where a list has no row of sets (Black
  Friday, a search across every game), the types are step 2, not 3
  (`compact.step.type_next`), so the numbers never skip.
- **Questions that fold**: the questions under a game's list and the Black
  Friday pages (`hub-faq`) are folds (`<details data-fold>`), sent open. A
  phone, a search engine and a browser without script read every answer as
  before; on a desktop screen `site.js` folds them to their questions. The
  FAQPage structured data is unchanged and still matches them word for word
  (`web/proof.py`).
- **Deals on a desktop screen**: a page of products, so it takes the wider page
  (`page--wide`) and its own parts follow the space: the biggest savings as
  rounded cards in as many columns as fit (`--desk-row`, 32rem at least), the
  lowest prices, drops and restocks as slim rows in columns (`--desk-list`).
  Every section and its order are kept, and a phone sees the page as before.
  Deals is still a standard page under the layout rules (`LIST_LATER`), as
  moving it to the compact rows would change it on a phone.
- **The Black Friday banner** shows only in the season, as before (two weeks
  before Black Friday to Cyber Monday); there is no permanent banner, and out
  of season the content simply starts higher. On a desktop screen it is one
  slim band, its words at the left and its button at the right.
- **The slogan** is the owner's, "Ripping Packs, Not Rip-Offs!"
  (`content.registry.OWNERS_SLOGAN`, the wording `site.slogan`), in small
  capitals under the logo and its refresh dots on every page on a desktop
  screen (`.brand__slogan`, hidden below 64rem). Until 2 Dec 2026 it was the
  desktop home page's big headline, with a line and the live numbers; the
  owner: "I think it cheapens it", and he chose this from three mock-ups. It
  is the one sentence allowed an exclamation mark: the copy tests take it
  out, word for word, before they look, so every other sentence is still
  held to the rule. Since 9 December 2026 the slogan is at the small text
  size (14px, was 11px) and the refresh dots are half as big again
  (`--pulse-dot`; the owner: "Logo dots and slogan could be bigger"); the
  slogan runs on under the search box's column, below it, so it never
  narrows the search box.
- **The header lines up on the logo**: from a tablet up, the menu and the
  search box share the logo's own middle, not the middle of the logo with
  the dots and slogan under it (the owner, 2 Dec 2026: "It doesn't look
  vertically centered"). The brand's box gives way (`.brand { display:
  contents; }`) and its parts take two rows of the header grid: the logo
  beside the menu, and `.brand__under` (dots and slogan) under it, risen
  into the room the taller search box leaves under the logo. A phone keeps
  the box: there the words under the menu's icons hang as far as the dots,
  so the icons already line up. A tablet keeps the search box on its own
  row until 64rem (between 60rem and 64rem the menu left it a sliver).

## The owner's deep test, 15 Dec 2026 ("P1 money or answer wrong")

Each fault showed a shopper a wrong figure or a wrong answer. What was
changed, with a test for each in `web/tests_money_right.py` unless another
file is named:

- **A price limit means delivered.** "Under £50" (`?max=`, Rip's limits, a
  spoken "under £5") keeps only products whose cheapest price is known with
  delivery in it and is at or under the limit (`lowest_known`): "£49.95 plus
  delivery" is not under £50. With a limit, Rip's reading never also sets a
  price band ("under £100" had become "£50 to £100" and hid a £37.99 box).
- **Cheapest per card** ranks delivered prices only (`ordering.with_card_price`
  on `lowest_known`; `contents.delivered_card_price`), and a list in that
  order shows each product's price a card (`card_sort`), where it had shown
  only the price a pack, which orders differently. A price before delivery
  comes after those that can be ranked, with no price a card.
- **The swipe card's second shop** (`views.runner_up`) is red only when it is
  dearer, and says "Pre-order" when that is why a lower figure is second: the
  ranking puts a shop that has it in stock first (`offers.lead_order`).
- **A game's page of one kind** marks that kind's tile (it marked All), shows
  no "Pick a type" hint, and its folded Sort and filter button always names
  the order the list is in ("Newest first"), the usual one too
  (`views.SORT_NAMES`, `web/tests_hub_layout.py`).
- **Words in a search box that match no product** and that Rip then finds
  something for land under "No product matches ‘…’ exactly. Rip found these
  instead." (`browse.rip.missed`, `?missed=1`), where the page had said only
  "Rip found these for". Small talk typed there opens the search's own no
  results page, never the list builder. A product's own name, typed whole,
  always goes to the plain search, whatever words it holds ("Japanese",
  "Christmas"): `views.named_exactly` (`web/tests_ask_voice_photo.py`).
- **Folios are binders** (`classify.NOT_SEALED`: folio, folios, binders,
  portfolios): "Tournament Folios 3 Pack" was a booster pack. **A
  Japanese-only set name is Japanese however its kind is joined on**
  (`languages.JAPANESE_SETS_WITH_KIND`): "Battle Partners - Booster Pack" was
  read as English.
- **The Track price box** refuses in the browser what the server refuses
  (a pattern for 0.50 to 5,000, with the server's own message).
- **The cheapest a hub names is weighed** (`hubs.believable_cheapest`): the
  cheapest of a kind is very often the one product filed under it by mistake,
  which is why it is so cheap ("Lorcana cheapest booster box was Starter Deck
  Display £18.50"). The offer named is the cheapest in stock whose product is
  English (any language only when the hub has none in English), whose name
  does not plainly say another kind, whose price the Price check counts
  without doubt, and that is not under 60% of the cheapest tenth of its kind
  in its game (`CHEAPEST_FLOOR`, the price bands). Such a product is still
  listed; it is only never called the cheapest. None believable, none named,
  and a kind's price range starts at the cheapest believable price too.
- **Kinds** (`catalogue/classify.py`; `types.refresh_types` refiles pages
  already made, each hour): a display of decks is a deck ("Starter Deck
  Display"), a sports card maker's box under a card game is Other
  (`CARD_MAKERS`: "Panini One Piece ... Mega Box"; under Sports cards their
  boxes are the booster boxes), and a set named a collection keeps its
  booster box and pack ("Rarity Collection II Booster Box"). An acrylic
  display, a box protector and a magnetic holder are accessories, not listed.
- **A price a pack has a ceiling** (`contents.believable`, `PACK_CEILING`): in
  a set out for under three years, over eight times the cheapest tenth of
  single packs is another unit's price (a case or a box filed as one pack:
  "From £43.94 a pack") and is not shown; an older set is left alone, where a
  pack long out of print does cost that.
- **Best match leads with what can be bought** (`ordering.best_match_lead`):
  a product named exactly what was typed, then what a shop has in stock, then
  English unless the search or a filter names a language, then how well the
  words sit in the name. Nothing is hidden.
- **A page of a sorted list is one cheaper query** (`views.page_of`): the
  page's products are picked by their order alone in an inner query of ids,
  and only those are read in full. Asked whole, the database worked out every
  figure of every product in the list before keeping 24. Measured on a copy of
  half the catalogue: lowest price 0.58 s to 0.14 s, newest 0.58 to 0.25,
  biggest saving 0.72 to 0.27, cheapest per card 0.77 to 0.41.

### The four example pages, 16 Dec 2026

The tester sent four pages as examples. What each showed:

- **A Naruto box as Magic's cheapest play booster box.** Its title names no
  game the site lists, so it took the game of the shop's own category. A
  title that says Naruto, Boruto or Kayou is now refused, unless it says
  Union Arena, whose Naruto set is a set of a game the site lists
  (`classify.NOT_PRODUCT_PATTERN`). The hourly tidy takes the page down.
- **"Rarity Collection 5" at £20.67 a pack.** The 5 in the set's name was
  read as five packs. A number after "Rarity Collection" names the release
  (`contents.NAMES_RELEASE`), as one after Vol, Series or Wave does.
- **A shop's members-only box with a Buy button.** The shop says so only on
  its product page. Its feed says the box is available and carries no such
  wording, and the reader reads feeds, not pages, so no rule here can see
  it. Left for the owner to decide: set the shop aside, or leave it.
- **A search for a product the site does not have** returned its nearest
  set. Not checked on the live site: it answered busy to the check.

### The owner's answers, 16 Dec 2026

- **Who runs the site.** The Terms page opens with RipRaptor Ltd, its
  company number and info@ripraptor.com, names it as the data controller,
  says why details are used and what a person may ask for, describes the
  companies that handle data by what they do and never by name, and ends
  with the law that applies (England and Wales) and the day the terms took
  effect. All of it is Site wording, marked legal (`terms.who.*`,
  `terms.data.controller`, `terms.data.rights`, `terms.law.*`,
  `terms.updated`). Change `terms.updated` whenever the terms change. No
  street address and no ICO number, by the owner's choice.
- **`/.well-known/security.txt`** gives info@ripraptor.com as the contact
  for a security report, with an expiry a year ahead worked out on each
  request (`web/android_app.py` `security_txt`).
- **A Permissions-Policy header** on every page (`ripraptor/csp.py`
  `PERMISSIONS`): the camera and microphone for the site's own pages only
  (the barcode scanner, photo search and voice search), and location,
  payment, USB, Bluetooth and the motion sensors for nobody.
- **Admin signs out after 12 hours unused** (`SESSION_COOKIE_AGE`), counted
  from the last use. It was two weeks. Two-step login was already required
  for every staff login on the server.
- **The reader's address** in what it tells a shop it is
  (`importers.USER_AGENT`) is ripraptor.com. It said ripraptor.example.
- **The category copy** of 14 Dec 2026 (eight pages) is in
  `content/data/category_copy.json`, and `python manage.py
  load_category_copy` adds it: see "Category text".
- **The home page's headline is in sight** in the compact look: "Compare UK
  TCG prices including delivery" with one short line under it, below the
  line of figures (`compact.home.title`, `compact.home.lead`, in Site
  wording). A test of the site as a new visitor found no plain statement of
  what the site is. The owner took a big headline off on 2 Dec 2026 ("makes
  it look like every other Claude produced comparison site"), so this one
  wears the classes of a search's heading and is that size on every screen.
  Ask Rip stays open beside the page, as he chose.
- **A list's cards are shorter on a desktop screen** (`--desk-row-well`, 6rem
  where it was 10): the owner's "Keep the grid, shorten the cards". On a
  screen 900 pixels high the first row now shows its price, shop and shop
  count. On a shorter laptop screen (720 to 800 high) the price is still
  just below: 580 pixels of header, steps and filters stand above the grid,
  and a card's own lines put the price 235 pixels down it. Bringing it onto
  those screens needs the card laid out again, the price straight under the
  name, which is the owner's to see first. A deal card and a Black Friday
  tile keep the taller picture.
- **The footer's directory badges stay on the directories' own sites.** The
  owner first chose to host the pictures here, then, reminded of his brief
  of 5 Dec 2026 (each directory checks for its own picture and can pull
  the listing, `web/listed_on.py`), chose to keep them and say so: the
  Terms page's Your data section has `terms.data.badges`. The site's
  Referrer-Policy already passes on its own name alone, never the page.

## Layout rules

The site's layout and design rules are strict and enforced. `CLAUDE.md`
states them, `web/design.py` holds them as data, and
`web/tests_design_rules.py` fails when a page breaks one. The owner, 25 Nov
2026, of the Black Friday page's first design: "why is it different than
everything else. we need this site to stick to strict layout and design
rules and should be implemented and enforced".

- **Every page has a kind.** A new address in `web/urls.py` fails the tests
  until `web/design.py` says it is a list page, a standard page or not a page.
- **A list page wears the look.** Home, search, a game, a set, a game's kind,
  Cheapest per card and the Black Friday pages: in the compact look each must
  have the compact body, the search box and games at the foot, the status
  line (the home page: its numbers) and compact rows, never cards or a
  standard page's big heading. In the classic look, none of those.
- **A standard page keeps the usual shell** in every look. Deals, Drops, UK
  prices and the watchlist list products but are standard
  pages for now (`LIST_LATER`): moving one over is the owner's call.
- **Products only through shared parts.** On every page, in every look, a
  link to a product's page must sit inside one of the parts in
  `PRODUCT_PARTS` (a compact row, a card, a table row and so on), or in a
  sentence. A new way of showing a product fails until it is added there.
- **One main heading a page.**
- **The stylesheet holds no values of its own.** Every text size, weight,
  corner and font is a token (colours already were: `web/tests_dark_mode.py`),
  `site.css` may hold no more bare lengths and timings than on 25 Nov 2026
  (`RAW_MOST`, numbers that only go down), and only the listed breakpoints.
- **Templates style nothing.** No style attributes or blocks beyond the few
  listed, each a figure only the page knows (a chart bar's height) or a
  browser feature switched on.

## Black Friday pages

**Black Friday** (`/black-friday/` and `/black-friday/<game>/`, such as
`/black-friday/pokemon/`; `web/black_friday.py`) lists the genuine price
drops at UK shops under the message "Real Black Friday deals. Not inflated
discounts." The addresses stay all year and serve every year: the year in
the titles is the current one, Black Friday is worked out as the day after
the fourth Thursday of November and Cyber Monday as the Monday after it.
The owner, 25 Nov 2026 (a brief for Black Friday and Cyber Monday 2026).

A product is listed only when all of these hold, from our own daily record
of each product's cheapest delivered price (`DailyLowestPrice`):

- a UK shop has it in stock now at a confirmed delivered price that is not
  doubtful;
- its Price check rests on our own record (at least two UK shops list it,
  with 14 days of prices) and calls today's price a good price or the
  lowest yet. That check looks at the whole year, Cardmarket and the RRP,
  so a price pushed up in November and then "cut" is not called good;
- today's price is at least 5% (and 50p) under its average over the last
  30 days, with 14 of those days recorded, or at or below the lowest we
  have recorded;
- the fall is under 70%: a larger one is a wrong product link, as on the
  Deals page.

The pages are list pages like a game's, built from the shared parts (see
Layout rules), and made to sell (the owner, 27 Nov 2026, of a page that led
with a paragraph, a line of links and small rows: "just a load of ... text
and tiny products"). From the top:

- the look the site is in and its status line;
- the seasonal banner as the page's own head (`bf-banner--lead`): a short
  line saying whether the weekend is on, the heading, and the page's real
  figures as three blocks: how many genuine drops, the biggest drop in
  percent and the biggest saving in pounds, each against the product's own
  30-day average (`black_friday.headline`, from the deals before the page's
  filters; no query, and none shown when there are no deals);
- shortcuts as chips: each published game's own page with its count (the
  hub only), the product types as tiles (chips in the classic look), then
  price bands for a budget (`?price=under-25`, `25-50`, `50-100`,
  `over-100`; only the bands that hold a deal, each with its count);
- two switches, plain forms: Biggest £ saving first (`?sort=pounds`; the
  list is biggest % first without it) and Lowest recorded only
  (`?lowest=on`). A type is `?type=`. A filtered address keeps the page's
  own canonical;
- the products as picture tiles (`crows crows--tiles`: the shared compact
  row, drawn two across a phone with the first the width of the screen,
  three across a tablet, the desktop grid's cards from 64rem, and rows again
  with List chosen). Each has a green badge on its picture ("−16%", or
  "Lowest yet" for one listed for that alone) and one green line with the
  saving in pounds ("£5.83 under 30-day average"). The classic look shows
  the usual cards;
- then the words: How these deals are chosen (the introduction and the
  dates), the questions and the figures.

The hub shows the top 60, a game's page the top 120, and says so under the
list when there are more.

**In shops' own Black Friday sales** (the owner, 27 Nov 2026: "Can also the
crawlers look for any black Friday deals in their searches that could show
up here", and of how to show them: "New section, each one checked"). The
readers already check every product's price at every shop at least hourly,
so a real cut reaches the list above by itself. What they add on the sale's
days (`catalogue/sale_days.py`: from two weeks before Black Friday to Cyber
Monday, the days the banner shows) is a note of which products a shop has
put in its own sale:

- a Shopify shop's collections named for Black Friday or Cyber Monday
  (`importers.sale_handles`: "black-friday-deals", "Cyber Monday", "BFCM"),
  read from the list of collections every read already fetches, so a shop
  with no such collection costs nothing more;
- any shop's product whose tags or own name say so (`importers.says_sale`).

The listing is marked (`Listing.shop_sale`, `shop_sale_at`), stamped again
every 6 hours while a read still finds it there, and unmarked when a read
that could tell finds it gone. A mark not found again for 24 hours is stale
and counts for nothing (`Listing.in_sale`), so an old one never returns next
year. A marketplace listing is never marked. The mark says the shop calls it
a deal, never that it is one.

The page lists them in their own section under the deals, as the same
picture tiles with the Price check on each (`crows--checked`), with what our
price record says (`black_friday.sale_verdict`):

- **a real drop**: the shop's sale price is today's cheapest and the product
  is a genuine drop by the page's own rules. The page's green badge, and
  "A real drop, in the sale at Harbour Games";
- **Cheaper elsewhere**: another shop has it in stock for less, delivered.
  The tile shows the cheaper shop and price, and the line gives the sale
  price;
- **No real drop**: today's cheapest, but about its 30-day average, above
  it, or under it without the Price check calling it a good price (a price
  raised and then cut);
- **Too new to check**: too few days of prices on our record.

Green is only for a real drop: every other badge and line is plain
(`crow__badge--plain`, `crow__note--plain`). The line over the tiles counts
how many products are in a sale and how many are confirmed. Real drops come
first, biggest first; the page shows 24 and says when there are more. The
head links to the section. It is read with the page's deals and kept with
them, so a switch reads none of it again; out of season nothing is read and
there is no section.

**Choosing is quick and the page stays put** (the owner, 27 Nov 2026, of the
switches: "It moves the page up and takes ages to respond"). A switch, a
type or a price band loads in place: `browse.js` fetches the page it names
and swaps in the region marked `data-browse` (the shortcuts, the switches,
the count and the list) and the table of figures at the foot
(`data-browse-also`, swapped by its id), so nothing scrolls, the head stays
and Back goes through the lists seen. The rows dim while their replacement
comes. Without script each is still a plain link or form. On the server a
page's deals are read once and kept for twice the time a page is
(`black_friday.shared`, with the shops and box figures its questions use);
every choice is then made from those rows in Python
(`black_friday.chosen_rows`), and only the offers of the tiles shown are
read. While the season shows, `warm_pages` keeps the hub and its deals
built (`pagecache.event_paths`), so neither the first visitor nor a switch
waits for them.

Under the questions, the figures behind each drop are a table like the UK
prices pages' (`price-table`, with `price-table--wide` so it stays labelled
blocks until a wide screen): today's delivered price, the 30-day average,
the change on 7 and 30 days (green when it fell, red when it rose), the
lowest recorded price and day, how much dearer the next shop is today (a
difference between shops, never called a reduction), how many shops have it
in stock and when the price was checked.

The questions at the foot (cheapest cards this Black Friday, whether booster
boxes are cheaper, which UK shops have the most deals, how a genuine drop is
picked, and when Cyber Monday is) are answered with the page's own figures,
and given again as FAQPage in its structured data with its breadcrumbs. The
hub's name Pokémon; a game's page names its own game. eBay and Amazon are
never counted among the shops.

A game's page is published (indexed, in the sitemap's `black-friday`
section, linked from the hub) while it has 3 genuine drops or more; below
that it still answers but asks search engines not to index it. The hub is
always indexed. `robots.txt` is unchanged: `/search/` stays disallowed.

The banner (`web/includes/black_friday_banner.html`, the
`black_friday_banner` tag; no query) shows on every home page layout, the
Deals page and each game's page from two weeks before Black Friday to the
end of Cyber Monday, leading to the hub or the game's own page. The Deals
page links to `/black-friday/` all year. Every sentence is in Site wording
under Black Friday pages; the pages are kept like any list page.

**Cyber Monday** (the owner, 30 Nov 2026: "The site should now be showing
for cyber Monday now Can we theme it slightly differently"). On the Monday
itself, the sale's last day (`Season.cyber`), the banner and the pages' head
say Cyber Monday ("Real Cyber Monday deals. Not inflated discounts.", "Ends
tonight", "See Cyber Monday deals", the heading "Cyber Monday 2026 TCG
deals in the UK") and wear `bf-banner--cyber`: the banner's tint, edge and
small words in a cool blue (`--color-cyber-soft`, `-line`, `-text`), where
Black Friday's are the brand's. Buttons stay orange and savings green. A
story's picture is Cyber Monday's too. The addresses, the deals, the
questions and the titles search engines keep are Black Friday's, so nothing
is lost for a day's wording. Its sentences are in Site wording under Black
Friday pages (`blackfriday.cyber.*`). The day after, the banner is gone as
before.

## Deals page

`/deals/` is the page to link from social posts: the biggest savings
between the cheapest shop and the next, the biggest price drops this
week, "Trending now" (the most clicked products, with how far each price
moved this week) and what came back in stock over the last seven days,
server rendered and in the sitemap. These used to sit on the home page;
they moved here so the home page stays short. Its lists are cached like
the home page's and cleared by imports.

**No waffle at the top** (the owner, 15 Nov 2026: "Talk about waffle
central. Minimise ai guff text to only the necessary really needed", and
of the headings, "Kill them"). The Deals page and a game's page (the
compact layout) show no heading: it is still there for search engines and
screen readers (`visually-hidden`), and the browser tab's title is
unchanged. The Deals page keeps one small line, "Delivered prices, checked
{time} · Cheapest per card" (every price must say when it was checked),
and its sections have no notes under their headings. A game's page counts
sentence ("1,816 sealed Pokémon products in stock at 106 UK shops, out of
...") is at its foot (`.cx-facts`), where `web/proof.py` reads it to check
the counts agree with the description and llms.txt.

**Lowest in 90 days** sits under the savings: products whose
cheapest confirmed delivered price now is at or below the lowest we recorded
in the 90 days before today, with at least 14 of those days, and at least 5%
under their average over them (a price that never moved is not news). Each
row shows that average above today's price, biggest saving on it first. A
fall over 70% is left out as a wrong product link, and a doubtful cheapest
price waits until it is confirmed, as with price drops. It is built from the
same daily record as the Price check (`fair_price.at_lowest`, one query) and
covers the same games.

**What the Deals page puts forward (5 Dec 2026).** The owner's brief: "a
price can be a 90-day low and still be a bad deal". Pokémon GO Team Mystic
Special Collection was on the Deals page at £328.99 while its own page
called the price High and its seller Caution, and a Newcastle United car
air freshener was in the restocks as a sports card pack. Every list on the
page now keeps the same rules:

- Biggest savings, Lowest in 90 days, price drops and Trending never show
  a price the Price check calls dear (Above average or High price;
  `Product.dear`, `offers.not_dear`), nor one whose leading offer is at a
  shop marked Caution (`offers.lead_not_caution`, in the same query, and
  `without_caution_lead`). Biggest savings already kept both rules; the
  others now do too, and so does the deals feed (`price_drops(worth=True)`,
  `at_lowest(worth=True)`).
- Every list, the restocks, the weekly wrap and the Discord posts show
  verified products only (`offers.verified`): a page a shop read made
  counts once Claude or the owner found it one sealed product
  (`NewPage` sealed); one made any other way (by hand, or before new pages
  were checked) counts as it always did. A page that went up unchecked
  while Claude was off waits until it is checked.
- Restocks and pre-order openings (the Deals page, the wrap, Discord) are
  never at a shop marked Caution (`pricing.put_forward`), and never of a
  product whose name the keep-out rules refuse now (`offers.refused_now`),
  which the hourly tidy then takes down. Car air fresheners are now one of
  those rules (`classify.NOT_PRODUCT_PATTERN`).

Tests use the three listings from the brief (`web/tests_put_forward.py`).

## Shop scorecards

Ben's handover, 14 Dec 2026: a scorecard for each shop we compare, with "dated, checkable evidence only ... no
opinion dressed as fact ... right of reply ... Ben approves anything published about a named shop". He chose a page per
shop, reached from its label, and no page listing every shop (he took the public shop list down on 14 Nov 2026: it
"means people could do the same"). `/shops/` still goes to the home page.

- **The page** (`/shops/<shop>/`, `web/scorecard.py`): your label (Shop checked or Caution) with your reason and the
  day you confirmed it (Shop check), since when we have compared the shop's prices (the day of its first read), the
  facts you approved by kind (company registration, dispatch and delivery, refunds and returns, pre-order terms,
  other), each with where to check it and when it was checked, the shop's reply beside a fact while it is checked
  again, when the shop was last reviewed, that its label is being checked again when the shop has questioned it, what
  a label is not, the rules for each, and how a shop replies (the form on `/for-shops/`). A shop with neither a label
  nor an approved fact has no page; eBay and Amazon have none. Kept out of the sitemap and out of search engines.
- **Reached from** the shop's label under Buy now ("How we checked"). The comparison rows keep just the label: at
  320px there is no room for another link.
- **The facts** are in Admin, **Shop evidence** (`ShopEvidence`): one factual sentence, where to check it (a page,
  or a note of where it was found: one of the two is required), the day it was checked, and the shop's reply with its
  date. Anyone with Admin can add and edit them; only you (a superuser) can approve one to show, from its page or with
  the **Approve** action, and anyone else's edit takes it off the page until you approve it again. **Take off the
  shop's scorecard** withdraws one at once.

## Plans: a shopping list for what someone wants to do

`/plan/` (`web/scenarios.py`; the owner, 31 Dec 2026) asks what someone wants to do and builds the list for it from one
shop at the lowest delivered price. The same picture cards are a row on the home page, under Rip's Picks. Plans is in the
computer menu, and in the footer everywhere.

- **The plans**: a first Pokémon game, a first Lorcana game, a new game (Magic, Riftbound or One Piece), packs with the
  kids, the most packs for a budget, and a Magic draft night. What each needs is a rule in `LEARN` and `SCENARIOS`, taken
  from the maker's pages; its words are in Site text under Plans. A new plan is an entry there, its words
  (`plan.<key>.*`) and a picture in `web/static/img/plan/`.
- **One seller** has all of it in stock, delivery included under its own rules. Commission never plays a part. Left out:
  pre-orders, doubtful prices, prices over 12 hours old (`OLDEST_PRICE`), shops marked Caution, Amazon's prices, other languages, and shops whose delivery is not
  known. An eBay offer counts only when one of it is enough. A cheaper split between shops is said under the total.
- **Fill my basket** opens a Shopify shop's own `/cart/` address with the items in it (`basket_url`), through the shop's
  affiliate link when it has one. It needs Shopify's number for each item (`Listing.shop_variant`), which each read of the
  shop keeps, so the button appears for a shop after its first read. Other shops have a Buy button on each item. Taps are
  counted as "Fill my basket on a plan" and "Buy on a plan". Whether an affiliate network pays on a basket link is for
  each network to say: test one before counting on it.
- **Choosing**: the list changes in place as a choice does, and "Show my list" goes to it (`site.js`); without script it
  is a plain form. Children share up to 24 of any one pack, and the page says why a list stops short of the budget.
- **English only**: a Pokémon page whose barcode was given out in China, Japan or Korea is left out, whatever its name.
- The offers a plan weighs are kept ten minutes; the chosen ones are read again for every visitor. Choices in the address
  are kept out of search engines (robots.txt and noindex).

## Compare page

Ben's brief, 14 Dec 2026: in an AI test ChatGPT named RipRaptor first for the cheapest delivered price but left it out
of "What is the best UK website to compare prices for sealed trading cards?", and Gemini left it out of all three
questions asked without the site's name. One page now answers that question in plain words, for search engines and AI
answers to find and cite.

- **The page** (`/compare-sealed-trading-card-prices-uk/`, `web/compare_page.py`): what RipRaptor is, the live count
  of UK shops compared and of prices in stock, what it covers, how the comparison works, what to check before you buy
  (with the published guide for parents, when there is one), restocks and price drops (the Deals page and the
  Discord), the Fair-Price Index once a report is published, six questions and answers, then links to the Pokémon
  category pages in the footer, Deals, every game and the guide to comparing prices. Laid out as the guides are. It is
  not that guide (`/guides/compare-sealed-tcg-prices-uk/`, which shows how with today's examples); each links to the
  other.
- **One shop count everywhere**: the page, the home page, the how it works page, llms.txt and the guide to comparing
  prices all quote `pricing.shops_compared()` (UK shops with a current price, never eBay, Amazon or a price kept out),
  counted at most every 10 minutes. It moves through the day as shops are read, so two answers quoting the site hours
  apart can differ, but two pages read at once never do. The guide to comparing prices kept its own count for an hour
  until now; it uses this one. The prices in stock are the line under the header's (`compact.numbers`).
- **For search engines**: in the sitemap (pages), llms.txt and IndexNow's daily batch. Its FAQ data holds the six
  questions word for word with the answers the page shows, beside the site's WebSite and Organization data (with the
  social profiles as `sameAs`), which now carry ids (`/#website`, `/#organization`) shared with the home page, and a
  WebPage about the Organization.
- **Linked from** the footer (About RipRaptor, Compare UK prices), the Guides page, the guide to comparing prices, and
  the About part at the foot of every game's and kind's page, below the products.
- **Its words** are in Site wording, How it works page section, `about.compare.*`. In the steps, the restocks text and
  the index text, `[words](/page/)` is a link to a page of this site, as in the category text. The answer on how
  RipRaptor makes money is the how it works page's disclosure. "Is RipRaptor legit?" names the company that runs the
  site and its number (`about.compare.faq.legit.a`; the owner gave them on 16 Dec 2026).

## Price box for other sites

The owner's growth brief, 14 Dec 2026, asked for an embed widget, and the owner
chose it. Low on a product's page, under its details and never at the top
(Ben's handover, 14 Dec 2026: "Prices first"), **Embed this price on your site**
opens `/embed/<product id>/` (`web/embed.py`, never indexed): the box as it
shows on another site, the code to paste and a Copy the code button.

- **The box** (`/embed/<product id>/box/`, `web/templates/web/embed_box.html`,
  `web/static/css/embed.css` over the site's tokens) shows the product's name,
  its cheapest delivered price in stock (a pre-order only when nobody has it in
  stock, a doubtful price never), the shop, its usual price and RRP when known,
  how many UK shops have it in stock, when it was checked, and the commission
  line with a link to the Terms. Nothing in stock says so plainly, with no price. The
  whole box opens the product's page in a new tab; no shop is linked from it. A
  product that has gone says so rather than breaking someone's page.
- **The code** is the frame (320 by 280) and one plain text link under it, to
  the product's page in the product's name, then "UK prices compared on
  RipRaptor". That link is the one that counts for search: a link inside a frame
  belongs to the frame's own page. There is only one, as Google's spam rules
  count stuffed or hidden widget links as a link scheme. Discord does not show
  frames; it shows the product page's own link preview.
- **Cheap for the server**: each box is kept whole for 5 minutes and told to
  browsers for as long, and runs no script. Its policy lets any site frame it
  (`frame-ancestors *`); every other page keeps `frame-ancestors 'self'`. The
  visitor check never holds it (`botcheck.OPEN_PREFIXES`), since a frame cannot
  show the check; the pages-a-minute cap still counts it.

## Reports: the UK Sealed Fair-Price Index

The owner's growth brief, 14 Dec 2026: original, dated, downloadable UK data is what other sites cite, so each month
the site publishes whether a fixed basket of popular sealed products could be bought from UK shops at a fair price.
The owner chose UK shops only: eBay and Amazon are left out (`catalogue/price_index.py`, `web/reports.py`).

- **The daily stock record** (`catalogue.DailyStock`, `catalogue/stock_record.py`): the hourly tidy samples every
  active product a UK shop lists (its "stock record" step): the most shops in stock and on pre-order seen that day,
  the lowest confirmed delivered price in stock, and how many samples. Marketplaces are left out. It began on the day
  of this change: the daily lowest price (`DailyLowestPrice`) is kept for good but holds pre-orders and marketplaces
  and no stock, so stock figures start here. A merge carries a product's days to the kept product
  (`merge_duplicates.carry_index`).
- **The basket** (`catalogue.IndexProduct`, Admin, Fair-Price Index): chosen once by a written rule
  (`price_index.basket_by_rule`): English booster boxes, Elite Trainer Boxes, bundles and booster packs with an RRP,
  in stock at a UK shop and listed by at least 3 of them, the most listed first, up to 10 a game, for a game with at
  least 4. Then fixed; the owner adds one, or sets the day one leaves. A merge moves its place to the kept product.
- **A month's figures** (`price_index.gather`): each product's median daily cheapest in-stock price and its share of
  RRP (`Product.rrp_now`), its days in stock and at or below RRP, whole days sold out at every UK shop, and the shops'
  own restocks (`Restock`). The index is the median share of RRP across the basket; the fair figure the share of
  product-days in stock at or below RRP. A product never in stock that month has no price and is left out, never
  given one. Rises and falls compare with the last published month. The cheapest Elite Trainer Box, booster box and
  booster pack of the basket in stock when the report is made.
- **Since tracking began** (`price_index.back_series`; the owner, 14 Dec 2026: "we've been tracking prices for more
  than a month now. Why are you only saying 1 month?"). The daily lowest price record (`DailyLowestPrice`) is kept
  since tracking began, so each report also gives the index's price figure for every month of it, for the same
  basket: each product's median daily lowest price as a share of RRP, when it has at least 7 days of prices in the
  month, and the median across the basket. It counts eBay and pre-orders (never Amazon) and has no stock figures, so it is
  shown apart from the index, said so in words, in its own table on the report and the index page and its own CSV
  (`.../<YYYY-MM>/price-record.csv`).
- **Public as the month runs, kept once it is over** (`catalogue.FairPriceReport`). The owner, 14 Dec 2026: "a
  December-so-far report published now, clearly dated, would be far more useful" than nothing until 1 January, with
  Christmas the peak of buying and press interest. So the running month is a public report too
  (`price_index.publish_so_far`, `FairPriceReport.so_far`): named "December 2026 so far" in its heading, title,
  summary and the table of months, with a line saying the day its figures run to, that they are worked out again
  each morning and the day the whole month is kept, and a citation carrying that day; its CSV's file name carries it
  as well. Once the month is over `price_index.publish` works it out a last time and keeps it as published, so a
  quoted figure never changes. `manage.py fair_price_index` (cron each morning at 6:45, and once on an update)
  chooses the basket when there is none, keeps the month just ended, then brings the month so far up to date;
  `--show YYYY-MM` prints a month to date. Nothing is published before the basket has a day of stock in the month.
  December 2026 is the first month and says its stock figures start on the day the record began (14 Dec 2026);
  January 2027 is the first whole month.
- **Pages**: `/reports/`, `/reports/sealed-fair-price-index/` (every month in a table) and
  `/reports/sealed-fair-price-index/<YYYY-MM>/` (the month's figures by measure and by game, rises and falls, sell-outs
  and restocks, the cheapest when checked, every product of the basket, how it is worked out and a Cite this report
  box with a Copy button and a ready-made link to paste into a web page), and `.../<YYYY-MM>/data.csv`, one row a
  product. `/reports/sealed-fair-price-index/index.csv` is the index itself, one row a month (its three figures,
  basket size, shops and when worked out), labelled apart from each month's products and the price record (Ben's
  handover, 14 Dec 2026). The method names the month's basket, its shops and when it was checked, with a link to the
  table of every product. Article and Dataset structured data, in
  `sitemap-reports.xml` (dated by when each month's figures were worked out), and a footer link (Fair-Price Index)
  once the first report is out (`price_index.live`, from the cache). Before that the pages are not found, except by
  staff, who see the month so far as a draft: never
  indexed, never kept, as these views do not use the page cache. All wording is under Reports in Site text. The
  pages use the shared table of figures (`price-table`), so they add no styles.

**The method, and its versions** (the Geek Native brief, 21 Dec 2026). `price_index.METHODS` numbers each version of the
sums, a report keeps the one it was worked out with (`facts["method"]`), and the index's page lists them
(`reports.method.*`). Changing the sums means a new number and a new entry, never an edited one; a finished month is
never worked out again. Version 2 left the index, the fair share and the stock share exactly as they were and added,
beside them:

- **The price before delivery** (`DailyStock.cheapest_item`, `price_index.price_only`): the same sum on the cheapest
  shelf price at any UK shop. Kept from the update that brought it, never filled in for earlier days, and shown once
  products have seven days of it.
- **Where each RRP comes from** (`price_index.rrp_from`): typed in Admin, how many UK shops agree, the publisher's own
  site, or one shop's page. **Where that RRP is from** on a product in Admin says where you found one you typed.
- **Changes to the basket**, dated, with the reason typed beside the product in Admin. A product can no longer be
  deleted from the basket, only given a day it left, so the list is complete.

The new CSV columns come after the old ones. The pages also say what the figures do not mean, and how postage and
needing an RRP each lean them.

## Weekly price wrap

`/weekly/` lists every weekly price wrap, newest first, and each week's
has its own dated address (`/weekly/2026-12-07/`) that stays up: the
owner's SEO brief, 1 Dec 2026, "add a weekly dated wrap page that links to
that week's products ... publish the weekly wrap every week on the same
day ... and keep old weeks live on the site". A wrap shows the biggest
price drops over the week (the Deals page's rule), the products at their
lowest in 90 days, what came back in stock (once a product, newest first),
the sets out that week and those due the next, ten rows a section with the
full counts in its summary line. Every row links to its product or set.

Every figure is the site's own, as checked when the wrap was published,
and the line under the heading says when and at how many shops. A wrap is
kept as published (`WeeklyWrap.facts`), so an old week reads as it did; its
products are looked up when it is shown, so links and pictures follow a
renamed or merged product, and a product gone since keeps its name without
a link. Each wrap carries Article structured data with the day it was
published, links to the weeks either side, and is in the sitemap with that
date. The footer links to `/weekly/`.

Beside each product a wrap shows its Price check today (the shared chip,
`fair_card.html`), under a line saying the prices are the week's. A drop
that left the price dear stays in the wrap, as it was a real movement, but
says so: Mega Evolution 3 Pack Blister Golduck fell from £87.99 to £29.44
in the wrap of 1 Dec, on an RRP of £13.99 (the owner's brief, 5 Dec 2026).
The Deals page leaves such a drop out. A wrap's lows and restocks follow
the Deals page's rules for verified products and Caution shops.

Cron publishes one every Monday at 7:14
(`python manage.py publish_weekly_wrap`; running it again the same day
does nothing). An update publishes the first when there is none
(`--first`), so the first wrap is dated the day of that update and the
next is the following Monday. The wording is in Site wording under
Weekly price wraps (`weekly.*`). Four queries to show a wrap (it, the dates of
the others, its products and its sets) and one for the
list, whatever their size (`web/weekly.py`, `web/weekly_views.py`).

## Restock record

Every time a shop goes from not having a product to having it in stock,
`pricing.record_check` keeps a `Restock` row (product, shop, time,
delivered price). A listing that flips out and back within two hours
counts once, and eBay and Amazon are left out because their stock is many
sellers rather than one shop restocking. The deals page shows the last
seven days as a log by day, marking restocks whose shop has since sold out
again, and each product page says how often it has come back in the last
30 days and where, or when it last did. Once a product has six or more
restocks in 90 days the line adds the two-hour window most of them landed
in. `backfill_restocks` turns the stamps listings already carried into
rows; the installer runs it, and it is safe to run again.

## Partners

Admin, **Partners** (also on Admin's home page), is where a partner's logo is
added to the foot of the home page (the owner, 3 Nov 2026, with Zatu Games'
logo and brand rules: "add a partners section on the website so that we can
ask the same back"). Each has a logo, a name and a website, or pick the shop
RipRaptor lists and its name and website fill in; Position puts them in
order and **Show on the home page** hides one without deleting it. **Nothing
shows until one is added**, so the page claims no relationship that was not
chosen: only add a partner who has agreed to be shown.

The logo is drawn as such rules usually ask, and Zatu Games' own do: whole
(never cropped), at its own proportions (never stretched), in full colour
(never faded or tinted), never under 17 mm wide and with at least 5 mm of
clear space round it. The logo is 120px wide (31.8 mm) in a tile with 20px
(5.3 mm) of padding, set by `--partner-logo`, `--partner-logo-min` and
`--partner-clear` in `tokens.css`; `web/tests_partners.py` fails if they fall
under those sizes or the styles add opacity, a filter, a crop or a stretch.
Upload the logo exactly as the partner supplied it, at least 240 pixels wide
and under 2 MB (Admin refuses others); do not edit it. The link is as any
shop link on the site, `rel="sponsored nofollow noopener"`, so a partner row
is not a link exchange search engines would discount, and asking a partner
to show the badge in return stays a request, never a condition.

The row is read from the shared cache (`web/partners.py`), so the home page
gains no query: it is built when a partner is saved or deleted and by
`warm_pages` every five minutes.

Uploaded pictures (these logos, product and guide images) live in `media/`
and are served at `/media/` by `web/media.py`, with a week's browser cache.
Caddy sends every request to Django and WhiteNoise only serves the static
files, so until 3 Nov 2026 nothing served that folder outside development
and an image uploaded in Admin did not show. A missing file, a folder or a
path out of the folder answers 404. Back `media/` up with the database.

## The footer on a phone, and Google Play's badge (28 Dec 2026)

On a phone the footer's six groups of links are rows a tap opens (`details`, so they work without JavaScript and
search engines still read every link); from a tablet up they are open columns. Google's badge
(`web/static/img/google-play-badge.png`, from play.google.com/intl/en_us/badges, used unchanged with its trademark
line) is above Terms, and is not shown inside the app.

## Claude's sorting that never seemed to start (27 Dec 2026)

- A run (`judge_checks`) writes down that it has begun before it does anything, and what it is doing; it takes the
  duplicates as last found (`checks.duplicates_to_ask`) rather than finding them three to five times over; it ends
  itself after `judge.RUN_SECONDS` (600), inside cron's 900. One the server stops says so (`judge.interrupted`), and a
  fault says what it was and is tried again after an hour, not a day.
- Ask Claude now, Sort everything and Let Claude act start the run and never do its work while the page waits, but in
  a small catalogue.
- Every limit is for the UTC month and begins again on the 1st. A question is sent only when its worst case fits, so a
  job stops a little before its limit: the Claude page and the Admin home say so (`judge.job_state`, `wrong_now`).
- Catalogue quality always opens from its kept copy; `warm_pages --due` works a new one out (`quality.keep_if_due`).
- The Admin home says what would move the accuracy score most (`accuracy.moves`).

## Insights counts people, not every visit (30 Dec 2026)

Insights' By day table, countries, devices and sources count people as the dashboard does (`traffic.people_q`), with
the scripts left out in a column of their own. Until then they counted every visit that did not say it was a bot. The
lists of products and pages opened come from `DailyPageView`, which counts pages as they are served, so scripts are
still in some of them.

## A lighter hourly tidy and faster searches (30 Dec 2026)

- The hourly tidy was stopped at its 25 minutes in its last step. It counts the items left out only for shops with a
  new good read (`insights.count_left_out`, each shop's part kept by its read), and works Catalogue quality out every
  three hours.
- A list's query groups the products by their id alone (`catalogue/by_id.py`), not by every field and every expression
  of its order, and a page's products are picked first and then read in full (`views.page_of`). The same products in
  the same order; the broadest searches take about a third less processor time.

## The accuracy audit (26 Dec 2026)

- Deals, Boxing Day and Black Friday, the feed and Discord put a price forward only when it was read within a day
  (`pricing.read_lately`); the sale pages only when it is at a UK shop, not only an eBay or Amazon seller. Elsewhere
  a price still counts for `RIPRAPTOR_STALE_AFTER_HOURS`, with its age shown after a day.
- A day's low under half the median, for three days or fewer, is a wrong price and leaves the history
  (`pricing.WRONG_SHARE`, a quarter before).
- Two pages for one product now merge although a shop's listing is hidden on one of them, when it was hidden for another
  of the shop's pages (`merge_duplicates.hidden_is_another_page`).
- Star Wars sleeving packs, movement tools and dial packs are not sealed products.
- A game's list counts its stock tabs with the numbers its heading quotes, so one page never gives two counts.

## A shop's extra words never make a page (26 Dec 2026)

Two of 30th Celebration's boxes were on eight pages. `catalogue/matching.py` now sets aside "(Standard box)",
"(PRESALE)" and the "Premium" some shops put before Figure Collection; a dented, B grade or ripped box is refused as
damaged ones were; and no page is made for a name offering either of two products (`classify.EITHER`). Claude's fairly
sure "already on the site" joins the page when the site's own rules agree (`new_pages.rules_agree`). Two names in one set
that differ only by "Premium" or "Standard" are asked about, not passed over. The hourly tidy clears the pages already
made, each merge with Undo.

30th Celebration's ten mini tins are known by design, whichever of a tin's Pokémon or its day or night scene a shop
names (`matching.one_tin_name`, 27 Dec 2026). In any other set a mini tin named by one Pokémon joins the one tin that
has it (`merge_duplicates.tin_twins`, `importers.set_tin`); one on two tins is left for a person.

## The dashboard that would not open (26 Dec 2026)

The owner: "Dashboard on ripraptor admin doesn't load anymore". Finding the
possible duplicates reads every product, minutes on the busy server, and it
was done again wherever a copy two hours old was met: by the dashboard as it
opened (the website cuts a page off at 60 seconds) and by the reader for the
dashboard, on its main loop, where its watchdog restarts it after three
minutes. The reads it was making were lost each time.

- **No page and no turn of the reader finds them.** The hourly tidy does,
  first in its second part, and `warm_pages --due` (cron, a process of its
  own) when that copy is over two hours old or gone (`checks.find_if_due`).
  The dashboard shows the last count and when it was made.
- **The dashboard opens with what it has.** Parts are kept for a day, and a
  page builds old ones for 10 seconds at most (`dashboard.BUILD_SECONDS`).
- **Shorter waits for the database.** Clearing old import records and filing
  products under sets find their rows first and then write a few at a time;
  each did both holding the one write lock.

## Boxing Day sales (19 Dec 2026)

The owner: "Can we add in a section for boxing day sales. Does it need to do
anything different than say the Christmas one currently?" It does: the
Christmas section is a gift finder (gifts by budget, who it is for, last
posting days), of no use after Christmas Day, and Boxing Day is a sale. He
chose "Full page like Black Friday", running "26 Dec to 1 Jan".

- **The pages** are Black Friday's, on the same engine (`web/black_friday.py`,
  a `Sale` for each): `/boxing-day/` and `/boxing-day/<game>/`, the same
  rules for a genuine drop, the same parts, the same page kind (a list page).
  The addresses stay all year; out of season they say when the sales start
  and list nothing, and a game's page with nothing on it asks not to be
  indexed.
- **The dates** are worked out (`catalogue/sale_days.py`): Boxing Day to New
  Year's Day, named for the year they begin in, so New Year's Day 2027 is
  still "Boxing Day 2026". The pages list today's drops from a week before
  (`BOXING_SOON`), saying when the sales start, so search engines find them
  with something on them.
- **Shops' own sales.** From Christmas Eve (`BOXING_FROM`) to New Year's Day
  the readers note which products a shop has put in a collection, tag or name
  that says Boxing Day, Boxing Week, a January or winter sale, or a New Year
  sale (`importers.BOXING_WORDS`; "New Year" alone is a product's name). Each
  is marked `Listing.Sale.BOXING_DAY` and shown under the deals with what the
  price record says of it, exactly as Black Friday's: a label is never a
  saving. Each sale's pages list only their own marks.
- **The banner** (`includes/black_friday_banner.html`) shows on the home,
  Deals and game pages from Christmas Day (`BOXING_EARLY`) to New Year's Day,
  in the place the Christmas gifts held, and the pages say the sale is on. In the week before, the Deals page has a plain
  link to the page.
- **Discounts only** (the owner, 25 Dec 2026). A product is listed at 10% and
  £2 or more under its own 30-day average (`black_friday.BOXING_DAY`, its
  `drop` and `least`), never for its lowest recorded price alone, and its line
  gives the average beside the saving. Black Friday's stays at 5% and 50p.
- **The Christmas gifts come down on Christmas Day**
  (`seasons.gifts_showing`, `gift_season` in every page's context): the tiles
  and the last posting day show to 24 December; the wrap and the hat stay for
  Boxing Day as before. A staff preview (`?theme=christmas`) shows the gifts
  on any day.
- **Wording.** Only the sentences that name the sale are Boxing Day's own, in
  Admin under "Boxing Day sales pages" (`boxingday.*`, `meta.boxingday.*`).
  The rest (the table's headings, the switches, what a real drop is) is Black
  Friday's, which both share (`black_friday.SaleWords`): a change there
  changes both.
- The sitemap lists the hub all year and each game's page while it has
  `PUBLISH_LEAST` deals; `warm_pages` keeps the hub ready while it lists
  drops. Tests: `web/tests_boxing_day.py`.

## Snappier browsing (19 Dec 2026)

The owner: "Can you look at optimising the speed when browsing on ripraptor.
I want it to feel extra snappy in all aspects of the navigation." Measured on
a copy of the live catalogue (8,926 products), in Chrome on a phone slowed
four times with a mobile network, before and after:

- **A game's page lists its newest 60 sets, then Show all**
  (`compact.SETS_SHOWN`, `compact/game.html`). Pokémon's page held all 2,050
  of its sets: 1.07 MB of its 1.2 MB and 16,400 of its 17,800 elements. As
  the next page of a visit it was ready in 3.9 s and now in 1.1 s (working
  out its styles took 1.5 s, now 0.2 s; laying it out 1.0 s, now 0.15 s).
  Show all fetches the page with every set (`?sets=all`, kept warm while a
  game has more than 60) and adds the rest after the sets on screen, in
  about 0.7 s on the copy. The address follows, so Back from a set comes back
  to the whole list; without script the link opens that page at the list.
  Every set's page is still linked from the Games page, from its products
  and from the sitemap, and robots.txt keeps search engines off "?"
  addresses as before. 60 fills whole rows at one to six across.
- **A game's pages of one kind build in a third of the time.** The page
  (`/games/pokemon/booster-boxes/`) compared every set with every set's
  kinds to find the ones that hold its kind: 6.7 million comparisons for
  Pokémon, 2.2 s before the page could start. Each set's kinds are found
  once now: 0.7 s.
- **Those pages and each game's All products page are built ahead of a
  visit** (`pagecache.type_paths`), like the game pages: most were asked for
  less than once in the ten minutes a copy is kept, so most visitors waited
  for a build. On the copy that is 64 pages, about 18 s of building every ten
  minutes.
- **No page waits for Awin.** Awin's script (`RIPRAPTOR_AWIN_PUBLISHER_ID`)
  sat in the page's way, so every one of the site's own scripts waited for
  Awin's server to answer. It is deferred now: the site's scripts run first.
- **No early layout.** Four scripts measured the page as it loaded (the search
  box's hint, the Christmas gift tabs, the filter pills, the reveals under
  the fold), each making the browser lay the whole page out early, the
  pills once a pill. They measure once the browser has laid the page out
  anyway (`ResizeObserver`), or all at once; the deals strip likewise.
- **Pictures.** Each is set up once, however often a list is sent again
  (`settledImages` in `site.js`), and the outlines are looked up once. The
  raptor masks are WebP (`raptor.webp`, `raptor-lg.webp`: the PNGs' pixels,
  27 KB instead of 70 KB; the PNGs stay for the share pictures and badges),
  and the Christmas gift tiles' pictures load when near the screen.
- **Back was instant already.** Chrome's own report shows every kind of page
  restored whole from its memory; nothing on the site stops it.
- **One version's pages, one version's web server** (20 Dec 2026). The next
  morning the Christmas gift tiles opened unstyled pages in the app. The
  update had stopped before the web server was restarted: the reader came
  back on the new code and kept pages naming the new stylesheet, which the
  old web server could not send. Two guards now. Every kept page's key holds
  the stylesheet's own address (`pagecache.static_version`), so a page is
  only ever served by the version that built it. And an update that stops
  once the new static files are in restarts the web server as it starts the
  reader again (`WEB_BEHIND` in `install.sh`). If it ever happens again,
  `systemctl restart ripraptor` puts it right at once.

Not done: the stylesheet is 408 KB (85 KB compressed), fetched once and then
kept by the browser; splitting it would be a large change for the first visit
alone. A search is built for each search (0.4 to 0.6 s on the copy), as before,
so it is counted once its page is shown. Tests: `web/tests_compact.py`
(`EverySetTests`), `web/tests_speed.py`.

## The search box while a search is found (20 Dec 2026)

The owner, with a design, of the search box at the foot of a phone saying
"Rip is looking" over the whole bar: "The rip Is looking looks rubbish."
From the moment a search is sent, typed, spoken or a photo, until its
results open, the box is now a card (`feed_dock.html`,
`.feed-search__status`): the searching picture (`#rr-finding`, the search
glass with rays) on a soft orange square, "Finding your product match",
"Searching the RipRaptor catalogue…" (`feed.search.finding`,
`feed.search.finding_line` in Admin), a bar that creeps along, then a line
and the microphone and scanner, locked until the results come.

- The bar (`site.js`, `data-search-progress`) follows the box's
  `is-searching` mark, whichever search set it: a step every 400 ms, each
  smaller than the last, towards 92%, and back to nothing when the mark
  goes. With reduced motion it waits at 15%, still.
- The words heard and the spinner that sat over the box give way to the
  card; while listening the words heard still grow over the box as before.
  Screen readers hear the box's own status line, as before.
- Both lines fit on one line each from 390 pixels wide; on narrower phones
  they wrap and the card grows. The header's search box on a wider screen
  keeps its spinner. Tests: `web/tests_feed.py`.

## Seasonal themes

Admin, **Seasonal themes** (also on Admin's home page), has one switch, **On**.
With it ticked, each theme switches itself on during its dates and off after,
with nothing else to do:

- **Easter**: the Friday before Palm Sunday to Easter Monday (it moves with
  Easter Sunday each year, `web/seasons.py` `easter_sunday`).
- **Summer holidays**: 20 July to 31 August.
- **Halloween**: 17 to 31 October.
- **Christmas**: 1 to 26 December.

While a theme is on, the raptor in the logo wears its hat on every page (a
Santa hat, a witch's hat, the top of its eggshell, sunglasses), its
decorations hang along the top of every page (bats and pumpkins, painted
eggs, bunting) and, on screens 74rem (1184px) and wider, its
pictures stand either side of the home page's headline. The artwork is drawn
as vector art in `web/templates/web/includes/season/` (one file each for the
hat, the decorations and the pictures), every colour a `--season-*` token in
`tokens.css`, kept away from prices so green still means cheapest and red
dearer. None of it moves and none of it has words. Unticking On gives the usual
look all year. The Admin page lists each theme's next dates, soonest first,
with **See it now**: a link that shows that theme on any page, only to people
signed in to Admin (`?theme=christmas`, `halloween`, `easter` or `summer`).

### Christmas

Christmas is a look of its own, not decorations (the owner, 23 Nov 2026, of
the fairy lights it first had: "not just adding some bullshit lights"). The
site is wrapped as a foil booster pack:

- The header, the usual home page's headline and search box with it, and the
  footer turn midnight blue (`--season-wrap`) with a faint gold sparkle
  printed on. Each ends in a pack's crimped edge, a pressed band over a row
  of teeth. The raptor keeps its Santa hat. There are no lights, no pictures
  and no snow, and nothing moves.
- Orange stays the one bright colour. No red or green is added, because here
  they mean dearer and cheapest.
- It is the same in the light and the dark look. Inside the wrap everything
  takes its dark colours (`color-scheme: dark`); what belongs to the page, a
  search box with its results and the Games menu, keeps the page's own look
  (`--page-scheme` in `tokens.css`).
- On a phone the browser's own bar turns the same blue (`bar` on the theme in
  `web/seasons.py`, which a test holds equal to `--season-wrap`).
- It is all CSS (`site.css`, "The Christmas wrap"): the print and the teeth
  are shapes cut from a token's colour, so there is no artwork file and no
  extra request. A browser too old for the dark colours keeps the usual
  header with the hat.

While it is on, every home page layout also shows **Christmas gifts**
(`includes/season/christmas_gifts.html`), and so does each game's own page,
in every look, before its deals. The owner, 1 Dec 2026: "a Christmas gift
search on each game page. Best value stocking fillers, gifts by budget"; and
his brief of 3 Dec 2026, with the artwork: "Replace the current Gifts by
budget section with Christmas gifts in the same position".

- The heading is a banner (the owner, 3 Dec 2026, of the plain heading: "The
  Christmas gifts header looks sad, can you do this", with a picture): a band
  the colour of mulled wine in the dark and a warm blush in the light
  (`--gift-band`, the colour of his picture), a little wider than the tiles,
  with the heading on the left and the wrapped present from the artwork
  between two sparks on the right. The present and the sparks are decoration,
  hidden from screen readers. No other heading on the site has a band.
- Three tabs, **By budget**, **Who's it for?** and **Gift ideas**, each over
  a panel of four tiles, two across a phone and four across from a tablet up.
  A tile has its name, a second line and one of the owner's twelve outline
  pictures (`web/static/img/gifts/`; decoration, so their alt text is empty,
  and their size is set in the page so nothing shifts as they load). They
  are his drawings with heavier lines, shown at 38px on most phones
  (`--gift-art`, 33px on a phone 360 wide). As supplied the lines were 9 or
  10 pixels of the 256 across, which at tile size is about one pixel: faint.
  Shown three versions, he chose the heavier and larger one (3 Dec 2026:
  "The images are supposed to be orange outlined icons not like that"). The
  files are the supplied ones with each line grown by 3 pixels a side, the
  colour and the drawing unchanged; the files as supplied are in commit
  `a2c7857`. New artwork with lines that fine needs the same done, or it will
  look faint again, and `web/tests_gifts.py` fails on lines under 13 pixels.
- The panels sit side by side and the browser's own scrolling moves between
  them, snapping to one panel at a time and stopping at the first and last,
  the way the stock tabs on a game's page do. So a swipe is as smooth as the
  phone's own scrolling, up and down the page still scrolls from anywhere on
  the tiles, and it all works without JavaScript, where each tab is a link to
  its panel. `site.js` (`giftTabs`) makes the row a set of tabs: the one in
  view is marked (the page's ink and the orange line under its words), a tap
  brings its panel in (at once with reduced motion), the arrow keys, Home and
  End move along the row and stop at its ends, and the panels out of view are
  inert, so their tiles are out of the tab order. Nothing moves until the
  shopper swipes, taps or keys. Every panel is as tall as the tallest, so the
  page under them stays put from tab to tab.
- A tile opens the search page with its list, only what is in stock, best
  value first (the Price check's fairest prices, then the rest, the cheaper
  first within each): `/search/?gift=new-to-cards&in_stock=on&sort=fair`. On
  a game's page the heading names the game ("Pokémon Christmas gifts",
  `home.gifts.game_title`) and each tile opens that game's list
  (`?game=pokemon&gift=...`); from the home page a list is over every game,
  though New to cards leaves out Weiss Schwarz, Cardfight!! Vanguard and Union
  Arena there (`web/gifts.py` `NICHE`) and never holds a display of decks.
  The list page is headed by the tile's name with a line saying what it
  holds, and stays that list while it is sorted, switched or paged. The
  address works all year, so a link someone kept still opens. Clear filters
  goes back to the list as its tile opened it (the same game and budget, in
  stock, best value first) and shows only once something else is chosen; it
  used to leave the list for every product (the owner, 7 Dec 2026, on Under
  £10 with Booster boxes chosen).
- A gift list is served whole from the page cache like a game's page
  (`gifts.is_list`, `views.search_gift`), and the reader builds the home
  page's tiles' lists before anyone taps (`pagecache.gift_paths`, while the
  Christmas theme shows). The owner, 4 Dec 2026, with a video of a tap on
  Under £10 that took three and a half seconds to answer: each tap sorted
  every product on the site best value first for 24 rows, about a second on
  a fast machine at the live site's size and longer on the server. From the
  cache it answers in milliseconds; a tap to the list took under half a
  second in a browser on a copy at live size. Building the twelve takes
  about seven seconds of the reader's time every ten minutes. A game's own
  tiles are kept once someone opens one. Words searched, or what Rip heard
  or was asked, are never kept.
- A list with nothing in stock has no tile, a tab with no tile is not there,
  and a game with nothing in any list shows no section: the lists, over
  every game and for each, are counted with the switch every five minutes
  (`gifts.stocked`, one query, only at Christmas) and read from the cache, so
  no page gains a query.

**What each of the twelve lists holds** is written once, in `web/gifts.py`,
and both the list page and the count of which tiles to show read it. The
catalogue has eleven product types and no tags, so where a type is what the
tile means the list is that type, and where none is the list is a grouping
chosen from the names products really have on the site (read from its own
search pages on 3 Dec 2026):

| Tile | Its list |
|---|---|
| Under £10 | Every product under £10 (£9.99 and below). |
| £10 to £25 | From £10.00 to £24.99. |
| £25 to £50 | From £25.00 to £49.99. |
| £50 to £100 | From £50.00 to £100.00, £100 itself included. The list pages' own £50 to £100 filter stops at £99.99, so the tiles have a filter of their own. |
| New to cards | Grouping. Decks, collection boxes, gift sets and bundles whose name says starter, start deck, trial deck, beginner, Battle Academy, trainer kit or intro pack; Pokémon's battle decks; Lorcana's Gateway. Never a shop's display of starter decks. |
| Loves opening packs | Types: booster packs, collector booster packs and bundles. |
| Plays with friends | Type: decks, every one of which is ready to play. |
| Already collects | Types: collection boxes and collector booster boxes. |
| Stocking fillers | Types with a price: booster packs and collector booster packs under £10. |
| Ready to wrap | Grouping of types, as none is called a boxed set: gift sets, Elite Trainer Boxes and tins. |
| For two players | Grouping. Names that say two player or 2 player, the known two-deck products (Battle Academy, trainer kit, duel deck, showdown deck, clash pack, Magic's starter kits), and decks named one against another ("Zed vs Shen"). |
| For the big day | Grouping, as nothing is filed as premium: booster boxes, collector booster boxes, Elite Trainer Boxes, collection boxes and gift sets at £100 and over. |

To change a list, change its line in `GIFTS` in `web/gifts.py`; the tests in
`web/tests_gifts.py` hold each list to real product names and each budget to
its exact pennies.

- One line under them with Royal Mail's next last posting day, for example
  "Royal Mail's last posting day for 2nd Class is Fri 18 Dec. Shops need time
  to pack, so order sooner." The days are in `LAST_POST` in `web/seasons.py`,
  copied from the Post Office's published list (postoffice.co.uk, last
  posting dates). They are days for posting, not any shop's last day for
  orders, which is why the second sentence is there. The line moves to the
  next service as each day passes and goes after the last. **Each year, add
  that year's days to `LAST_POST` once the Post Office publishes them**; a
  year that is not there shows no line, never a guess.

The words are in Admin, Site text, under Home (`home.gifts.*`).

**Snow** (the owner, 1 Dec 2026: "Could we add snowy themes to the Christmas
theme"): while Christmas is on, snow lies in a drift under each section
heading on the list pages ("Today's best deals", a game's sets). Beside a
raptor, the drift lies under the heading's words only. It is all CSS
(`site.css`, "Snow"): a shape cut from two tokens, `--season-drift` and
`--season-drift-shade`, a cold white with a shaded underside that shows on the
white page and is bright on the dark one. Nothing falls or moves, it takes no
room, so nothing shifts when the season starts or ends, and it never touches
a product, a price or the product page. It first capped the gift tiles too;
the brief of 3 Dec 2026 took it off them and off their heading ("The pack and
box illustrations provide the decoration").

**The foot of a phone** (the same brief: "Keep the search field and game tabs
visually distinct within the bottom controls"): the search box is a raised
panel (`--color-raised`, lighter than the page in the dark) and the games
stand on a shelf of their own (`--color-shelf`) that runs to the bottom edge
of the screen, under the phone's own bar (`env(safe-area-inset-bottom)`). Both
are colours the theme already had, so light and dark follow by themselves.
The box and its buttons sit a little closer, so "Search any product" shows
whole on a phone 360 wide; narrower than that, the hint still runs past.

The switch is read from the shared cache, so no page gains a query: it is put
there when it is saved and by `warm_pages` every five minutes. Game and set
pages kept whole (`web/pagecache.py`) are kept per theme, so a theme's art
never outlives it, and a See it now page is never kept.

## Home page and product cards

The home page opens with a compact hero: a short line above the headline
(optional), the headline on one line with its last sentence in orange
(`accent_last` in `web/templatetags/ripraptor.py`), one line saying how
many UK shops the site compares and that every price includes delivery,
not just the basket price ("Sealed TCG prices from 87 UK shops, ..."), then
the large search
box (its corners the cards' 16px, not a pill), with the game tiles
(Find your game) straight under it and Best prices right now after them.
The game tiles took the place of the row of jump buttons on 2 Nov 2026 at
the owner's request. The line saying when a shop's price was last checked
went on 31 Oct 2026 at the owner's request; each product page still says
when its own prices were. The number of shops
(`pricing.shops_compared`) counts the UK shops with a current price on the
site, so it moves as shops are added, stop being read or come back: eBay
and Amazon are searches and never count, nor a price kept out of the
comparison. It is counted at most every ten minutes, and the background
reader counts it with the cached page lists, so no visitor waits for it.
The wording is `home.hero.subtitle` in Site wording, with `{shops}` where
the number goes; wording you have edited there keeps your text until you
add `{shops}` to it. Then "Find your game": a short
tile per game, its box art small beside its name and product count (a big
count written short, "4.1k products", `compact_count`, never rounded up),
every game in one row that swipes sideways (two and a bit on a phone, so the
next tile peeks in; five and a half on a computer), then "More games". The
home and Deals pages' sections sit 20px apart on a phone and 24px wider
(`--rhythm-home`). Each tile shows the box art of one of the game's own products, the
newest booster box with a picture, or else an elite trainer box, bundle and
so on (`game_covers` in `web/views.py`), so no game logo is borrowed; a
game with no pictures yet shows the booster box outline. After that come
Hunted for you and Follow your tracks (for a browser with history; until 31
Oct 2026 Picked for you and Pick up where you left off), Rip's Deals (until
then Featured deals, with the raptor beside its name as the section's
mascot), Drops and Coming soon, a card leading to the
watchlist, and "Hunt by product" (until then Browse by product): a tile for every product type with
products, most first, linking to the search page filtered to it. Each is
pictured by a real product of its kind, the one with a picture that the
most UK shops list now (`type_covers` in `web/views.py`, chosen at most
hourly), so a tile looks like what it leads to; a type with no picture
anywhere keeps its outline drawing. Each tile has its ⓘ card in its top
corner, and so does each game tile. That is all:
savings, price drops, trending and restocks are on the Deals page and every
set is on the Games page. Every product card in a row ends with the same
"Compare prices" button.

### Your games first (Drops and Featured deals)

The home page's Coming soon rows and Featured deals are put in one order
for everyone on the server, cached like the other lists, and then each
browser puts its own games first. Nothing about the visitor is sent or kept.

On the server, Coming soon is ordered by popularity
(`catalogue/popularity.py`), from counts the site already keeps for the last
seven days, none of them about a person:

    interest = views + 4 x clicks + 8 x reminders + 3 x shops
    soonness = 0.5 ^ (days until the drop / 21)   (undated counts as 28 days)
    score    = (1 + interest) x soonness

Views are product page views of the set's products (robots are never
counted), clicks are clicks through to a shop for them, reminders are the
confirmed drop reminders waiting for the set, and shops are the UK shops
taking pre-orders. Soonness halves every three weeks, so a set six weeks
away needs about four times the interest of one out this week to rank above
it. Ties go to the sooner date. The home page renders the top 8
(`COMING_SOON_RENDERED`) and shows 3; the rest are `hidden`, so without
script the page shows the three most popular. The order is cached under
`web:home-drops:v1` and costs one query a cache fill. Game pages and the
drops page keep their soonest-first order.

Featured deals keep their rules exactly (`featured_pick` in
`web/views.py`): the same eight deals in the same order without script.
Up to two spares on each side (shops that pay a commission and shops that
do not) are the next qualifying deals, rendered hidden.

In the browser, `web/static/js/interest.js` (included inline straight after
those rows, so it runs before they are painted and nothing visibly moves)
reads this browser's own history: game and set pages visited, saved
products, recently viewed products and recent searches, matched to games
by name, short name and search aliases. It puts the visitor's games first,
keeping the server's order within each, shows the top 3 drops, and lets a
spare deal from the visitor's game take the place of the last shown deal
from the same side that is not (in Rip's Deals alone, `data-interest-sides`:
in every other row, which is any shop's, a side is not looked at), so three
in four featured deals still go to
shops that pay a commission. It makes no network calls. Clear history on
the home page forgets the games too.

### The raptor

The head from the logo appears where it has something to say, as the owner
drew it, and never beside section headings or in the footer. On a product
page it appears only inside the Buy now button, holding a shopping bag (see
"The product page" below). The whole logo stays in the masthead on every page.

- "Prices. Dropped.": an orange panel on the home page after Featured
  deals, leading to the Deals page, with the head in paper on the right.
- "Keep an eye on it.": a dark card leading to the watchlist, with the head
  in orange coming in from the left.
- "No luck. Yet.": a search that finds nothing shows a card with the head in
  ink and an orange question mark, the search it tried, a Browse games button
  and a link to each game. On a desktop screen in the compact look it is a
  list page like any other since 9 December 2026 (the owner: "this looks
  weird on desktop"): no card, Rip's line and "No products match ‘…’" at a
  list's heading size at the left, the line of help, and Popular right now
  as the shared rows, drawn as cards (`popular_rows`). The header's search
  box already holds the words, so the second box shows there only after a
  spoken search, and the games are not listed again under Choose a game. A
  phone keeps its card.
- In ink above the heading on a broken link (with the question mark), the
  empty watchlist and the end of the swipe deck, each with a short line of
  its own in a grey bubble beside it (the owner, 30 Oct 2026: the site lacked
  character): "Sniffed every shelf. This page is not here.", "Not a scrap on
  my shelves by that name.", "Save one and I'll watch its price." and "Back
  tomorrow with fresh prices." The lines are in Site wording
  (`*.raptor`); empty one to hide it. The head stays hidden from screen
  readers, the line is read.
- On every buy button (Buy now, the cards' Buy and Pre-order, the buy bar)
  the raptor lifts its head towards the shop on hover and snaps its jaws once
  when pressed (`.is-chomping`, added by `site.js`), turning about its neck
  with the bag: 340ms, transforms only, none with reduced motion. The ⓘ cards
  have no raptor: most are on product pages, which keep the head to Buy now.

The two panels use the owner's poster style: heavy capitals in lines of even
length (`--text-poster`, `--weight-poster`, `text-wrap: balance`, which also
keeps the line under the heading clear of the head) and the head
cropped by the panel's edge, hung from the top on wider screens so its eye
always shows. Their wording is under Home page in Site wording; the last
sentence of each heading goes on its own line. The orange panel is the one
place orange is a surface rather than a button or link, at the owner's request.

The head is `web/static/img/raptor.png` (the head from the 512px app icon
with the white removed) drawn through a CSS mask, like the search and bag
icons, so it takes any token colour at any size; the panels use
`raptor-lg.png`, the same shape enlarged three times with its edge
re-sharpened, so it stays crisp at panel size. `mark.png` stays the source
`make_icons` builds the home screen icons from. Sizes are the `--mark-*`
tokens; `--mark-sm` is the floor, below which the crest smudges.

### The product page

On a phone the first screen holds the product's name, its picture, the
cheapest delivered price and Buy now, in that order: the breadcrumb, name
and a short details line (type and language) above the picture, the price
straight under it, then the buttons. The header and search box are compact
on phones for the same reason. The picture's height is whatever the first
screen leaves (`--product-media-phone`, measured against the screen with the
browser's bars showing), with a smaller allowance for names over 60
characters and for an unconfirmed delivery charge, which adds a line. Wide
screens put the picture beside the name and the price box.

- **Buy now** is one wide orange button: the raptor head holding a shopping
  bag, the words "Buy now", the shop it goes to ("at Harbour Games") and an
  arrow. It links through `/go/` to the cheapest offer a visitor can buy now,
  the first row of the price list, so clicks are counted and the shop's
  affiliate link applies. The mark is `includes/buy_mark.svg`: the site's own
  raptor head (`img/raptor.png` through the same mask as the logo marks) with a
  small shopping bag hooked on its lower jaw. The bag is a separate drawing, so
  it can swing from the top of its handle; its place and size are the
  `--buy-bag-*` tokens.
- The same mark, smaller (`--buy-mark-card`), is on the Buy now and
  Pre-order buttons of product cards and watchlist rows, so every buy button
  looks the same. It does not swing there: a list has no reason for motion.
  On a card the price and the button share one row and one centre line.
- **Compare prices ↓** is an outlined button under it: a plain link to the
  price list's heading, so it works without JavaScript. With it
  (`js/product.js`) the page glides there, or jumps when the visitor asks for
  less motion, lands the heading clear of anything stuck to the top of the
  screen, and moves keyboard focus to it.
- On arrival, once per page view and only when motion is allowed, the
  picture fades in, a soft orange sweep runs from it to Buy now, the bag
  swings once and settles, then (the owner, 30 Oct 2026: subtle motion so a
  visitor knows what to press) a thin orange ring spreads once from Buy now
  and the Compare prices arrow nods once: about a second and a half in all,
  each step under 400ms, opacity and transforms only. The price and button
  are readable and pressable throughout; with reduced motion the page simply
  appears finished. Hovering Compare prices nods its arrow too, and every
  button on the site shrinks a touch (scale 0.97) while pressed.
- **The buy bar.** On a phone (under 60rem wide) the cheapest price, Buy now
  and Compare prices also sit in a bar fixed to the foot of the screen
  (`.buy-bar`, last in the page so Tab order is untouched), because in some
  apps' browsers the price box's own Compare prices button fell below the
  fold (the owner, 30 Oct 2026). `js/product.js` shows the bar while neither
  the price box's Compare prices button nor the price list is on screen (the
  part under the bar does not count), and hides it otherwise; without script
  it is always shown. It slides up (reduced motion: appears), its arrow nods
  once each time, and off screen it is out of the Tab order. The footer and
  the cards that come up from the foot of the screen (analytics, home
  screen) leave room for it. Its presses are counted as `buy_bar`, beside
  `buy_now` and `buy_box`, in Clicks to retailers and the dashboard's
  Compare taps. Reload prices updates the bar's price too. Beside the
  picture on a wide screen the price box is always in view, so there is no
  bar.

The wording ("Compare prices", "{count} shops, cheapest delivered first",
"{count} shops" on the bar, "at {retailer}") is under Product page in Site
wording.

### What is inside

How many packs a product holds, and how many cards each pack has, so a box,
a bundle and an Elite Trainer Box can be weighed against each other (the
owner, 30 Oct 2026). Under the cheapest price the product page says "24 packs
inside, £3.63 a pack" (the cheapest price shared over the packs, for a
product holding two or more), and Product details has an Inside row ("24
packs of 12 cards"), marked "(from the shops' descriptions)" unless the
figures are your own.

Nothing is guessed from the product type: counts differ by game, language
and set (an English Pokémon box has 36 packs, a Japanese one 30, a Magic Play
Booster box 30, One Piece 24). `catalogue/contents.py` reads each live UK
shop listing's own description (kept by every read) for a count it states
plainly: a number before a pack word in the same clause ("Contains 36
booster packs", "9 Pokémon TCG: Scarlet & Violet, 151 booster packs" is 9),
and "10 cards per pack" or "Each pack contains 10 cards". A count of cards,
a share ("1 of 36 packs"), a description giving two different counts, or one
describing several boxes (a case), several blisters or tins multiplied out
("12 x 2 Pack Blisters", "display of 10 tins") or a carton ("QTY: 12 per
Carton") gives nothing. The product's figure is the
one most of the shops that give one agree on, more than all the others
together. eBay and Amazon descriptions are sellers' words and are never
read. `tidy_all` keeps the figures each hour (`refresh_contents`, also run
once by each update); you can set your own under the product in admin
(What is inside), which always wins, beside what the shops say. Product cards in lists say it
too: "Booster box · 36 packs" under the name and "£2.42 a pack" after the
shop under the price (`per_pack` filter, `contents.price_a_pack`).

A price a pack is shown only where the catalogue's own evidence allows it
(`contents.believable`). A count and a price can each belong to another unit:
a description counting the carton a blister ships in, a case one shop prices
at a single blister's price, a pre-order's deposit. On 28 Nov 2026 a set
under Sets people want now read "From £0.60 a pack" when its packs sell for
about £4. So a price a pack under half the cheapest tenth of single booster
packs' prices (the booster pack price range of the same set, else of the game,
under Real prices from UK shops above) is left out: a set's row takes the next product's, or
says "From" its cheapest price; a product's row, card, page, the deals' Quick
insights, the game page's box-or-packs question, the guides and Ask Rip give
none, and its price a card goes with it (Cheapest per card leaves it out).
With no range for the game there is nothing to weigh it against, and it shows
as before. Lists read the range in their one query (`for_lists`,
`with_pack_band`), so no page gains a query.

### Price check

Beside "delivered" on a product page, a small chip says whether
today's cheapest delivered price is a good one for that product
(`catalogue/fair_price.py`). It is judged against RipRaptor's own record of
the cheapest delivered price each day (the same rows as the price history),
up to a year back and not counting today:

| Band | Shown as | When |
| --- | --- | --- |
| 5 | Lowest yet | at least 5% under the average and at or below the lowest recorded |
| 4 | Good price | at least 5% under the average, or within 2% of the lowest recorded and at least 2.5% under the average |
| 3 | Fair price | within 5% of the average |
| 2 | Above average | up to 15% over it |
| 1 | High price | more than 15% over it |

A High price chip carries Rip off Rex, the owner's own character
(`web/static/img/rex-small.svg` on the chips, `rex.svg` on the Price check
sheet), drawn through a mask in the chip's ink like every other icon on
the site, in place of the arrows. It shows the same whether or not the
cheapest shop pays a commission (an affiliate link, eBay or Amazon): until
1 Dec 2026 it was left off beside such a shop, at the owner's request, and a
review that said this "undermines user trust" led the owner to choose "Show
it for every shop". The how it works page says so.

- No price check shows until a product has 14 days of prices before today,
  or when the cheapest shop's delivery cost is unknown. Nothing is guessed.
- No price check shows for a product only one UK shop lists (in stock or
  not, `MIN_SHOPS`): one shop's price measured against its own past says
  nothing about the market. A lone £1,199.99 Ultra Shiny GX box was being
  called "Lowest yet" because its price had never moved; it now gets no
  verdict, and no badge (see Featured deals). eBay and Amazon are searches,
  not shops, so they never count towards the two.
- No price check shows on a doubtful cheapest price: it may not be this
  product. A price that only eBay or Amazon sellers give, for a product no
  UK shop we read lists in stock or not, is doubtful ("found by a search,
  and no shop we read lists it to compare with"): shown, never called a
  low, a saving or a deal, and put to Claude, who hides it when the
  listing is not the product. The hourly `tidy_listings` judges such
  products again, so one left alone when its last shop listing went is
  checked within the hour. On 24 Oct 2026 two promo cards from the Holiday
  Calendar 2025 were its only price, as "Lowest yet".
- A price that has never moved is its own lowest every day. That is a fair
  price, never "Lowest yet": the lowest band also needs the price to be 5%
  under the average.
- A few pence over the lowest is a good price when the price is also
  clearly under the average (`NEAR_LOW`). A box at £36.99 against a lowest
  of £36.94 and an average of £38.86 was called fair for being 4.8% under
  the average, not 5%. "Lowest yet" still means at or below the lowest. A
  price that barely moves, always near its own lowest but never 2.5% under
  its average, stays fair.
- The sheet's Lowest counts today too, as the price history does: today at
  or under the record's lowest is the lowest, today, so the two name the
  same day (`views.price_check`). The chart starts on the first day
  recorded, not 90 days back, so its axis and the words under it agree (a
  review, 13 Nov 2026: "two different dates for the £99.99 low ... The
  chart also starts on 16 Aug, while the text says the record began on 20
  Oct").
- A wrong price does not stay in the record. A day's low under a quarter
  of the median of the product's lows in the window, lasting at most three
  recorded days before a normal price follows, was a wrong price (a pack
  filed as the box, a typo at a shop), not a low: the hourly
  `refresh_price_checks` removes it (`pricing.prune_wrong_prices`) before the
  bands are stored, and `install.sh` runs that after an update. A real fall
  stays, since the price does not go straight back up, and a run still going
  is left until a later day says what it was. The owner, 6 Nov 2026, with a
  £230 One Piece box whose Price check said "Lowest £13.99" from one wrong
  day, its chart diving to it: "which is pretty unlikely". Since 24 Dec
  2026 a spike over six times the median goes by the same rule: a £5.49
  booster's chart said "Highest £111".
- A product the Price check calls dearer than usual (Above average or High
  price, `Product.dear`) is never a deal anywhere, whatever the next shop
  charges: not on Today's best deals, Featured deals (Rip's Deals) or the
  Deals page's biggest savings. The owner, 6 Nov 2026, after a box on
  Today's best deals opened to a High price chip: "what am I supposed to
  believe?".
- The record is ours: it lives in the database whatever happens to any shop
  or source, so the price check keeps working if a source stops. The
  outside references are Cardmarket's European price (see The European
  market below) and the RRP (below).
- **RRP**: the recommended retail price is a ceiling, never a reason to
  praise a price. It is set against the item price, never the delivered
  total, since no RRP includes postage (the owner, 16 Nov 2026: a £5.99
  pack with £2.99 delivery read "£4.69 over RRP" against £4.29 and High
  price). Up to 25% over it changes nothing, and is Fair price when nothing
  else measures the product; up to 50% over it is at best Above average;
  more is High price, however low the price is against our record or
  Cardmarket. Our record and Cardmarket still use the delivered price.
  On the product page the RRP line says how far the cheapest offer's item
  price is from the RRP, "(excl. delivery)", with an up arrow in red over
  it, a down arrow in green under it, and "At RRP (excl. delivery)" on it;
  a single pack's cost a card says "a card delivered" when its delivery is
  known. The RRP is the one you type on the
  product in Admin (RRP box), which always wins; otherwise the one UK
  shops give beside their own price, when at least two give the same
  figure (to the pound) and more give it than any other. Each read keeps
  the shop's figure on its listing (`Listing.list_price`): a Shopify
  shop's compare-at price, or a page's schema.org ListPrice,
  StrikethroughPrice, MSRP or SRP. A shop's figure more than twice its own
  price, or under half of it, is not believed. Nor is a figure the shops
  agree on that is more than one and a half times the dearest tenth of the
  RRPs of its kind of product in its game (the owner's and Claude's, or with
  fewer than five of those the shops' agreed ones too;
  `fair_price.rrp_ceilings`): a "was" price, not the RRP. The owner, 12 Dec
  2026: the 30th Celebration Elite Trainer Box showed "RRP £149.99 from 4 UK
  shops" where its RRP is £49.99; Pokémon's Elite Trainer Boxes have RRPs of
  about £50 to £65, so above about £97 is not believed, while an Ultra
  Premium Collection's £119.99 sits within its own kind's. Every product's
  shop RRP is worked out again each hour, so all such figures go at the
  next run. The hourly
  `refresh_price_checks` keeps the product's (`Product.shop_rrp`, with how
  many shops give it), shown read-only under the RRP box in Admin. The
  Price check sheet shows the RRP and who gives it. Shops tend to show an
  RRP only when they sell under it, so a product every shop sells over
  RRP needs yours typed in. The dashboard's Price check card shows the
  share of products on sale with an RRP.
- Tapping it opens the Price check sheet (`js/product.js`): the verdict,
  today against the average and the lowest, the price chart, and the date
  the record starts. Without JavaScript it is a link to the price history,
  which shows the same three figures above the chart.
- The chip is the owner's design (`includes/fair_price.html`), beside the
  price: on a narrow box "delivered" drops under the price instead of the
  chip dropping under both and leaving a gap. Four signal
  bars, a divider, an icon and the verdict, the whole chip one colour.
  Green for Lowest yet and Good price, grey for Fair price, dark yellow for
  Above average and High price. Never red, which stays for a dearer shop's
  price. Lit bars: 4 for Lowest yet down to none for High price
  (`Verdict.signal`). Icons: a crown, a tick, an equals sign, one arrow up,
  two arrows up (`includes/fair/*.svg`).
- The colours are the `--color-fair-{good,even,bad}-{bg,ink,rule}` tokens,
  the one place outside prices and savings with colour, at the owner's
  request. Each ink reads at 4.5:1 or more on its tint.
- Every game has it: it began as a Pokémon trial and was switched on for
  all games at your request once Cardmarket covered them. A game Cardmarket
  does not cover (Football) has only our own record to go on. The
  thresholds are `GOOD`, `HIGH`, `MIN_DAYS` and `WINDOW_DAYS` in the same file.

**In lists.** Each product's band is also stored, with what it rests on
(`Product.price_band`, `price_basis`: record, market or both), by
`fair_price.refresh_bands`: six or seven queries for the whole catalogue, the
same rules as the product page. `tidy_all` runs it each hour
(`refresh_price_checks`), and `install.sh` once after each update. From it:

- **Fairest price** in Sort and filter (`sort=fair`): lowest yet first, then
  good, fair, above average and high, then products with no Price check, the
  cheaper first within each.
- **Product cards** show the same chip, smaller, beside the badge
  (`includes/fair_card.html`), at no query of their own. A card's chip can
  lag the product page by up to an hour; the page works its own out fresh.

The wording is under Product page in Site wording (`product.fair.*`).

**The European market.** Once a product is matched to Cardmarket (see
Cardmarket market prices), Cardmarket's trend price for it, in pounds at the
day's ECB rate, is a second reference: at or under it is a good price (its
prices are before post to the UK and import costs, so a UK price with
delivery at or under them is good value), up to 115% fair, up to 135% above
average, more is high. It works for a product only one UK shop lists, so the
lone £1,199.99 Ultra Shiny GX box against Cardmarket's £577.70 is called a
high price. With both references the verdict is the lower band of the two,
so neither can make a dear price look good, except that the market never
says "Lowest yet" by itself: when our record says lowest yet and the market
says good, the verdict is Lowest yet. Until 31 Oct 2026 a good price had to
be 5% under the market and the lower band always won, so no product with a
market price could be the lowest yet (the owner's mini tin at the lowest we
had recorded, 21% under its average, was called fair for being 4p over). The
sheet shows "European market £577.70, Cardmarket, 22 Oct" and says what that
price is.

### When a price was checked

A product page's headline price says which shop it is from and when that
shop's price was checked ("Price checked at Harbour Games 2 hours ago"),
never the newest check of some other shop, and each row in the price list
carries its own time. Reload prices updates the line with the rest. Only a
sold-out product shows "Last checked", the newest check across its shops.

Search, game and set pages share one card (`includes/product_card.html`):
the picture, the language when it is not English, the name, the type, the
badge and a bookmark to save it; the cheapest delivered price with the shop
and Buy now; the two cheapest shops as rows, the cheapest flagged; then
"Compare N shops" and "Check prices", both opening the product's price list.
The filters above are one select each for sort, game, type, price and
language, and two switches, In stock and 2+ shops (an even grid of equal
widths: two to a row on a phone, as many as fit wider). A game page lists 8
sets as chips with no heading on screen (screen readers hear "Sets";
one row that scrolls sideways on a phone): the sets people want most this
week first (`popularity.set_demand`: product page views plus four for each
click to a shop, over seven days), newest first when equal, so a set
everyone is hunting leads the row even when it is sold out. Each chip shows
how many of the set's products are in stock in the language and type chosen,
after a dot in the in-stock colour (grey at none; screen readers hear "12
in stock"),
ending in "All sets" when it has more, which opens the game's whole list on
the Games page (`/games/#game-<slug>`: the Games page shows a game's 8 newest
sets and keeps the rest in the page, shown by CSS once the address names that
game, so it needs no script). The chips follow the language and type chosen:
with Korean picked, only sets with Korean products show (Korean Pokémon
products file under Korean twins of the Japanese sets, see Korean sets). Each chip keeps the
language, type and sort in its link, so the set page opens on what the
visitor was looking for; not the price band or 2+ shops, which could leave
that page empty. A set page lists no other sets; under its
heading it gives its code and dates in small print and one link, "All
<game> products".

Game and set pages are kept short. The line under the heading says what
the page holds (see the hubs below), so there is no second product count
unless a filter narrows the list, and none beside the stock tabs, which
count their own lists. While anything is in stock it is one short line
("4,179 sealed products compared across 53 UK shops.", `browse.hub.brief`):
the In stock tab gives that count. A set page then shows its cheapest
product in stock as a small card under the small print ("Cheapest in
stock", the picture, the name, the delivered price in green and the shop;
`includes/cheapest_card.html`), rather than a second sentence, at your
request. The whole card opens the product's page and counts as
`hub_cheapest` among the Compare taps. Sort and filters show only for a list of
12 or more products (`FILTERS_FROM`), folded under one "Sort and filter"
button (a `<details>`); a shorter list has none unless something is chosen.
The panel loads closed even while a filter is chosen, so a page reached
from a set chip opens on its list: the button names the choices ("Sort and
filter · Booster box · Korean") and Clear filters sits beside it. The form
carries the stock tab only when the address named one, so a filter that
empties the tab in view opens on the first tab with products.

On a phone (under 48rem) the space above the list closes up so the products
start on the first screen (the owner, 30 Oct 2026: "too much wasted space,
products are not centre stage"): less room above and below the heading, the
line under it in small type, each stock tab's count beside its name rather
than under it, and Sort and filter's choices in one sideways row, as on the
swipe page, rather than a grid two wide. A choice there is as wide as what
it shows where the browser can size it so (`field-sizing`), and never wider
than `--filter-pill-max`. On a 375px screen the first product now starts
about 110px higher, and with the filters open about 220px higher.

A change in the filters, a quick filter chip or Clear filters changes the
list in place (`js/browse.js`, on game, set and search pages): the page the
change names is fetched and the part under `<div data-browse>` (everything
but the share sheet) takes the place of the one on screen, under the
browser's own short cross-fade where it has view transitions and motion is
not reduced. Nothing scrolls away, the folded panel stays open, the select
keeps its focus, the address follows (`pushState`) and Back and Forward go
through the lists seen, fetched again. The newest choice wins (the owner's
test, 15 Dec 2026: "second change before landing is lost, dropdown, header,
URL and results disagree"): each request has a number, only the newest may
land, the address changes at the moment its list goes onto the page, and
once a request has fallen back to a full page load a later choice loads its
own page in its place. While the new list is on its way the
old one dims a touch, only once the wait is long enough to notice. The
scripts that enhance a list hear `ripraptor:content` (images, Save links,
the filter form) and `ripraptor:page` (the stock tabs set up again) and
take the new markup on. A page of results is still a page load, so the
top of the new page is in view, and other pages' links are theirs. Without
the script, or when the fetch fails, the form or link loads its page in
full, and the panel the change was made in opens on it (remembered for that
browser tab only).

Moving between pages cross-fades too (`@view-transition { navigation:
auto; }` in `site.css`): a short fade in place of a flash of white, with
the masthead staying put (`view-transition-name: masthead`), in browsers
with cross-document view transitions (Chrome 126+, Safari 18.2+; the rest
load as before). Both fades last `--motion-normal` and are off under
reduced motion.

### Pages ready before the tap

Three things make a tap feel instant. Game and set pages are built once
and kept whole in the shared cache for `RIPRAPTOR_PAGE_CACHE_SECONDS`
(`web/pagecache.py`): every visitor sees the same page, so the next one is
served the copy, each tab's list and each set of filters under its own
address. Prices on a list can be that many seconds behind the shops; the
product page is never cached, and an edit of the owner's (a hard clear of
the lists, `web.listcache.mark_stale`) forgets every kept page at once.
`warm_pages` builds each game's own page before anyone asks (the tap from
the home page), and at Christmas the gift lists the home page's tiles open,
and `--due` builds any whose copy has gone, so the first
visitor never pays either; a page served from the cache says
`X-RipRaptor-Page: cached`. A page's own links (canonical, share, breadcrumbs) carry the address it was asked
at, so a page is kept per host and only when asked at one of `DJANGO_ALLOWED_HOSTS` as named, or the host pages
are warmed for (`pagecache.keepable`): asked at another port, it is built for that visitor alone. The tests run with the cache off
(`RIPRAPTOR_PAGE_CACHE_SECONDS` is 0 under `manage.py test`) and its own
tests turn it on.

A button kept for phones without script (each switch's Show results, and
the filters' Apply: `data-autosubmit-hide`) is never drawn where script runs:
`theme_head.html` puts `has-js` on the page before its first paint and the
stylesheet hides them there. site.js hid them only once it had run, and in
the compact look each switch and its button share the row, so for that
moment the switches' labels were drawn over the buttons (the owner's video,
4 Dec 2026: "the switches go funny"). Without script each switch's form is
one part of the row, its Show results button under it.

In Chrome, a link touched or hovered is rendered in the background before
it is tapped (speculation rules in `base.html`, `eagerness: moderate`), so
the page is there the moment it is. Never a shop link (`/go/` counts a
click), the admin, search (it records the search), the swipe page, the
watchlist or a private page. A page fetched or rendered this way is not
counted as a view when fetched (`web.middleware` skips a request marked
`Sec-Purpose: prefetch`, and a tab's list fetched by script, `?pane=1`);
`site.js` counts it through `/api/note/?what=view` once it is shown, and
`history.js` and `install.js` wait until then to remember anything, so the
dashboard counts visits, not the browser's guesses. Every tap answers at
once (`touch-action: manipulation`), and a list's cards no longer fade in
as they scroll into view: a list is there as soon as the page is. "Email me when products like these are in stock" sits under
the list, only while the list has products or the set is still to come.

Game and set pages split their products into three tabs instead of the In
stock switch. The page opens on the first tab with products (a tab named in
the address still wins), only tabs with products show (and the one in view),
and when that leaves one list there is no tab row at all: just the list,
under "On pre-order" or "Out of stock" when it is not the In stock one. The
tabs are **In stock**, **Pre-orders** (soonest out
first unless another sort is chosen) and **Out of stock** (everything nobody has in stock or takes
pre-orders for, including products no shop lists yet). Each product is in
exactly one, and each tab shows its count, all counted in one query.
2+ shops means two shops in stock, taking pre-orders or listing it,
for the tab in view. The tab row stays at the top of the screen as the list
scrolls. Without JavaScript each tab is a link to its own page
(`?tab=pre-orders`, `?tab=out-of-stock`); with it (`js/tabs.js`) the other
tabs' lists are fetched one at a time once the page is idle
(`?tab=...&pane=1` returns just the list, marked noindex) and sit beside the
first, so a swipe or a tap moves between them at once. When a swipe settles,
the tab, the address, the filters' hidden tab and the height follow, and a
page scrolled past the top of the list goes back to it. The swipe page uses
the same selects for game, type, sort and language, without the price select
or the switches.

## Best prices right now, featured deals and sold-out pages

**Rip's Picks** is the row of up to eight large cards at the top of the home
page in every look, above the seasonal banner (the owner, 28 Dec 2026). A phone
shows one whole card at a time, its picture beside the words. Each is
a product where eBay, Amazon or Zatu Games has the cheapest delivered price in
stock against at least one other shop, passing the rules every deal passes
(price read within a day, nothing doubtful, never a High price or a Caution
shop, no cheaper pre-order) and with a picture. The green badge is the
strongest true reason: a 30-day low, a saving of 5% or more on the next shop,
under the RRP, a Good price, or that it is the cheapest of three or more shops.
The products people viewed and clicked most this week come first, with no
game, type, set or shop taking the whole row. Fewer than three and the row is
left out. It is on by default: **Admin, Rip's Picks and featured deals** turns
it off. `web/rips_picks.py`, cached under `web:rips-picks:v1`, built by
`warm_pages`. The line under its heading, the About, Compare and Terms pages
and the footer say these shops pay a commission. A product in it is left out of
Today's best deals below while enough others remain, and clicks on its buttons
are counted as `rips_picks`.

**Best prices right now** is the home page's first row of deals, straight
under the game tiles (since 2 Nov 2026, when the first screen showed mostly
words and eBay imports): up to eight deals with
the same evidence as below, whose cheapest shop is a UK shop, whether it pays a
commission or not (eBay and Amazon are left to Rip's Deals). The games whose
product pages were opened most in the last 30 days come first, the strongest
evidence first within each (`web/views.py` `best_pick`, cached under
`web:home-best:v1` and built by `warm_pages`). A deal shown there is not
repeated in Rip's Deals. On a phone only the headline, the search box and the
game tiles come above it, and the analytics question is a slim bar at the foot of the screen.
The dashboard's visitors part shows the share of people who landed on the home
page and went on to open a product (`DailyVisitor.opened_product`, kept from
2 Nov 2026).

"Featured deals" (Rip's Deals) is the next deal row on the home page: up to eight in-stock products
with evidence that today's price is a good one (`offers.Summary.is_deal`),
never one the Price check calls dearer than usual (`Product.dear`, see Price
check), strongest first, each card naming its evidence:

- **Lowest in 30 days**, verified from our own daily record: today's
  cheapest delivered price is at or below every day's cheapest over the
  last 30 days, with at least 14 days recorded, and at least 3% under the
  month's average (a price that never moved is always its own low, so it
  is not a deal).
- **Save £X vs Shop**, a saving of at least 5% on the next shop, and only
  when that shop's price is in line with the market: no more than half as
  much again as the cheapest, or matched within 10% by a third shop. One
  unusually dear listing (£250 against a lone £699.95) says that shop is
  dear, not that £250 is a bargain, so no saving is claimed against it
  anywhere on the site: cards, the Deals page's biggest savings, picks.

The same 30-day low shows as a "Lowest in 30 days" badge on product pages
and cards, ahead of the week's badges, and only when it is that 3% under the
month's average. "Best in 7 days" needs the week to have been dearer at some
point. A card or price box shows one price history label: the Price check
gauge when the product has one, else one of these two badges. Which shop is
cheapest today is the price list's own "Cheapest" mark; there is no "Lowest
today" badge (it sat beside "Above average" and read as a contradiction). A product only one UK shop lists gets no badge at all, and is never a
featured deal or on Lowest in 90 days: there is no other price to judge it
against. A pick on Picked for you is labelled with a saving only when it
is 15% on a shop in line with the market (see "Picked for you").
The rules and their numbers are at the top of `catalogue/offers.py`.

Six of the eight places go to deals whose cheapest shop pays a
commission (an affiliate link format, eBay or Amazon), the best of the
rest take the other two, and either side fills in when the other is
short. To feature only shops that pay, tick **Only shops that pay** in Admin under
Products and prices -> Featured deals settings (off by default). The page lists the
shops that count as paying now; a shop counts once its retailer has an
affiliate link format, and eBay and Amazon always do. Ticked, the row can
hold fewer than eight deals, or none, and then it is not shown; the line
under the heading and the Terms page switch to "Featured deals come only
from shops that pay us a commission" by themselves. Saving rebuilds the
home page's row at once. A line under the Featured deals heading says so too, beside
the row it is about, and that price comparisons are always cheapest
delivered first and no shop can pay to move up, with a How it works link
(`home.featured.disclosure`). The footer line on every page says featured deals favour shops
that pay, and the Terms page explains how they are chosen. Product
pages and their price order are unchanged.

The product page leads with the cheapest shop that has the product in
stock, as the cards and a post do: a cheaper pre-order follows in the
list under its own Pre-order label. The owner, 6 Nov 2026, after a card
showing a shop's in-stock price opened a page leading with a cheaper
pre-order: "I want to click the one I just clicked on, otherwise it's
confusing." With such a pre-order further down, the price label reads
"Cheapest in stock" (`product.cheapest.label_stock`), the Compare prices
line says "in stock first" (`product.compare.jump_note_mixed`), no row is
marked Cheapest, and the search description names both prices
(`meta.product.description_stock_preorder`). The Price check and the
title quote the in-stock price. Only when no shop has it in stock does
the cheapest pre-order lead, with the Pre-order button and Dropping soon.

Every list follows the same rule (the owner, 14 Nov 2026, on Delta Reign's
booster pack showing a £5.49 pre-order while shops had it in stock: "It's
showing a reserve price as the lowest not the cheapest available price
today"). `offers.buyable_prefetch` puts offers in stock first, so a card,
a compact row and a feed card lead with the cheapest in stock, and
`Product.objects.with_prices()` gives `lowest_known` and `lowest_price`
from the offers in stock, or from the pre-orders only when no shop has it
in stock. Sorting by price, the daily price record (`snapshot_all`), the
Price check, Discord posts and the dashboards all use that price. A
cheaper pre-order is said under the price on cards and compact rows
("Pre-order from £5.49", `browse.preorder_from`, `Summary.cheaper_preorder`);
lists about stock (In stock, Out now) leave pre-orders out as before.

When no shop has a product in stock, the price box leads with "Compare on
Amazon" and "Search eBay": a tagged Amazon search and an eBay UK search
for new, buy it now listings carrying the eBay Partner Network campaign,
both through `/go/search/` so only a person's click carries the tracking.
The eBay search is left out when an eBay price is already in the list.

## Back in stock emails

On a product no shop has in stock (eBay and Amazon do not count), the
price box offers "Email me when it is back in stock". The form works
without JavaScript. The address is stored with the product and a
confirmation email goes out through Zoho ZeptoMail; nothing else is sent
until the visitor presses the link in it. `send_stock_alerts` runs every
ten minutes after `watch_stock`: for each confirmed alert whose product a
shop now has in stock, it sends one email naming the cheapest shop and
linking to the product page, then deletes the address. Unconfirmed
requests are deleted after a week, confirmed ones after six months, and
every email has a link that deletes the request at once. One address can
wait on 30 products: only confirmed alerts count, since anyone can type an address, and a confirm link past
the 30 leaves the alert unset and says so ("Alert not set", `alerts.full.*`). The form answers "check your
inbox" whatever it knows about the address, as the drop and search alerts do: an address that already has the
alert, or is at its 30, is sent nothing more and the visitor is not told which. One address is sent at most 10
confirmation emails a day across every product (`alerts.CONFIRMS_PER_EMAIL_DAY`). The Terms page says all of this. Insights counts
requests, confirmations, emails sent and stops.

Setting up ZeptoMail: add and verify the domain (the DNS records it gives),
create a Mail Agent, copy its Send Mail token into `.env` as
`RIPRAPTOR_ZEPTOMAIL_TOKEN` (the address and sender have working defaults), restart, and check with
`python manage.py send_stock_alerts --test you@example.com`. Without the
token the form does not appear.

ZeptoMail sends nothing from the site until it has reviewed the account
(its code `SM_128`), whatever its trial allowance says, and the site now
says so in plain words (`mail.REFUSALS`: also `SM_133` trial used up,
`SMI_115` daily limit, `SM_151` Mail Agent limit). Until then, or any time,
every email the site sends (alerts, drop reminders, search alerts, referral
emails, shop emails and the new message note) can go through the owner's
own Zoho mailbox instead, over Zoho Mail's web API
(`catalogue/zoho_mail.py`). That uses the web, which the server's host
does not block, unlike the mail ports SMTP needs. Set it up on **Admin,
Email sending** (`/admin/email/`, `web/email_admin.py`): choose where the
Zoho account is (the ending of Zoho Mail's address: zoho.eu, zoho.uk or
zoho.com), make a Self Client in Zoho's API Console with the same ending,
copy its Client ID and Client Secret, generate a code there with the scopes
`ZohoMail.messages.CREATE,ZohoMail.accounts.READ`, and paste all three into
the page within the code's few minutes. The site swaps the code for a
refresh token that does not expire, reads the mailbox's account and the
addresses it may send from, and keeps it all in `RIPRAPTOR_ZOHO_MAIL_FILE`
(only the site can read it; the page never shows the secret again). The
page then switches every site email between ZeptoMail and Zoho Mail,
picks the From address (`RIPRAPTOR_MAIL_FROM` when the mailbox may send
from it), and sends a test that says which way it went and, if it failed,
why in plain words. Through Zoho Mail there is no Reply-To, tracking or
List-Unsubscribe header (the API takes none): the sender name is the one
set for that address in Zoho Mail, replies come back to it, each email is
in the Sent folder, and every email's own unsubscribe link still works.
Disconnect deletes the file and goes back to ZeptoMail.

Pre-orders too: an alert asked for on or after `RIPRAPTOR_PREORDER_ALERTS_FROM`
is also sent, once, when a shop opens pre-orders and no shop has the product
in stock ("Pre-orders open: <product>, £x at <shop>"), and is then deleted
like any other. Alerts asked for before then were promised back in stock
only and hear only that. While the setting is on, the form reads "Tell me
when a shop has it or opens pre-orders" and hides once a shop (not eBay or
Amazon) has the product in stock or on pre-order, since the email would go
at once. `deploy/install.sh` writes the moment it first runs this code into
`.env`, so nothing needs doing by hand; without the setting no pre-order
email is sent and the form and emails read as before.

Track price: on a product a shop has in stock or on pre-order, a "Track
price" button sits next to Save. It opens a form (in place with
JavaScript, by the link's `#track` without it) for a price, delivered, and
how long to keep looking: 1 week, 1 month (the default), 3 months or 6
months. It is the same alert (`StockAlert` with `max_price` and
`watch_days`), confirmed by email the same way, and one address can wait
on 30 products across both kinds. A price that is not below the cheapest
in stock now (at a shop, delivery known) is turned back, since the email
would go at once. `send_stock_alerts` sends it once when a shop or eBay
has the product in stock for that price or less with its delivery known
("Under your price: <product>, £x delivered"). eBay counts at your request
(its listings are new, buy it now, UK sellers with good feedback); Amazon
never does, since its Associates rules forbid price alerts on its prices
(`alerts.NOT_PRICE_ALERTED`). Like the
search alerts, the email names the price and links to the product page,
never the shop. The alert is deleted after that email, or unsent when its
time is up (counted from the confirmation). Insights counts those as
"expired". While no shop has the product, the back-in-stock form shows;
Track price shows beside it only when eBay has it in stock with a known
delivery cost.

## The ⓘ cards

For people new to card games (parents buying a present, say): a small grey ⓘ
after a label opens two plain sentences about it, and nothing on the page
grows. It is the browser's own popover (the `info` tag in
`web/templatetags/ripraptor.py`), so it needs no script: up from the bottom
on a phone like the other sheets, a small card in the middle from tablets
up; a tap outside or Esc closes it. A browser too old for popovers shows no
ⓘ at all rather than one that does nothing.

Where they are, and only there:

- **Product type** on the product page (Booster box, Elite Trainer Box,
  Collector booster box and the rest): what it is and what is in it.
- **Language** on the product page and on a product card's language label
  (Japanese, Korean, Chinese, any other but English): who it is made for
  and that packs often hold fewer cards. Pokémon adds a line: a Japanese or
  Korean booster pack usually has 5 cards, an English one 10.
- **The badge** beside the cheapest price (Lowest in 30 days, Best in 7
  days, Dropping soon): what it means.
- **The price check sheet** says how to read the gauge.
- **Product types on the home page**, on each Browse by product tile, with
  the same words as on the product page.
- **Games**, on each game tile on the home page, beside each game on the
  Games page and beside the game's name on its own page: what the game is,
  then a tip worth remembering about it (`info.game.<game>` and
  `info.game.<game>_tip`, with the game's address in place of `<game>` and
  dashes as underscores). Every game the site knows has both; a test fails
  for a new game without them.

The words are under "Info cards (the ⓘ buttons)" in Site wording
(`info.*`, and `product.fair.how`). Blank one and its ⓘ goes. A game whose
products need their own line can have one: `info.lang.ko_<game>` with the
game's address in place of `<game>` and dashes as underscores, added to the
registry. Each card is written into the page once however many buttons
open it, under an id new for every request, so a list fetched by script
never repeats one. Exact pack and card counts for one product wait for
"What's inside" (not built yet), so no card states one as fact for a
product it has not checked.

## Share on product pages

Next to Save and Track price, "Share" (with the usual share icon) opens a
row of round logos, as a phone's share sheet lays them out (in place with
JavaScript, by the link's `#share` without it; opening one panel closes
the other):

- Reddit: Reddit's own post form (`reddit.com/submit`) with the product's
  link, a title ("<product>: UK prices compared",
  `product.share.reddit_title`) and the post's text filled in, so it reads
  as a post rather than a bare link: "Cheapest UK price right now: £85.00
  delivered, checked Tue 27 Oct, 07:05. The link compares every UK shop's
  price with delivery included." It says plus delivery when the charge is
  not known, pre-order when the cheapest is one, and that no shop has it
  when none does (`product.share.reddit_text*`, `reddit_price*`, in
  `web/share.py`). Like the Discord posts it never names the shop. The
  visitor can change any of it before posting. Product cards' share sheets
  fill in the same text for their own product. A plain link, so it works
  without JavaScript.
- Instagram and TikTok: neither app takes a link from a web page, so their
  logos copy the link and say where to paste it (a story's link sticker, a
  message or a bio).
- Copy link, and More (the phone's own share sheet, where the browser has
  one).

The logos are the official marks from Simple Icons (CC0), in
`web/templates/web/includes/share/`, in each brand's own colour (tokens
`--color-reddit`, `--color-instagram`, `--color-tiktok`), used only here.
Without JavaScript or a clipboard, the page's plain address sits in a box
to copy by hand instead of the copy buttons.

Product cards (game, set and search pages, and Out now on the drops page)
have a share icon under their bookmark. It opens one Share sheet for the
page (`share_dialog.html`, a `<dialog>`: up from the bottom on a phone, a
small box from tablets up) with the same logos, filled by `share.js` with
that card's product. Close, Escape or a tap on the page around it closes
it. Without JavaScript the icon is a link to the product page's Share
panel (`/products/<slug>/#share`).

Every link a logo shares carries `utm_source` (reddit, instagram, tiktok,
copy_link or share_sheet), `utm_medium=social` and
`utm_campaign=product_share`, so Google Analytics shows which network
sends visitors. The page's canonical address stays the plain one, so
search engines see one page. The previews Reddit and messaging apps draw
come from the page's Open Graph tags (name, price and picture).

## Cardmarket market prices

Cardmarket publishes its whole catalogue and a daily price guide as free
downloads (https://www.cardmarket.com/Data/Download). The card prices read
(each morning; see Card prices below), reads the sealed products ("non-singles": boxes,
packs, elite trainer boxes, tins, decks) and today's prices for every game
Cardmarket covers that we do (`cardmarket.GAMES`: Pokémon, Magic, Yu-Gi-Oh,
One Piece, Lorcana, Flesh and Blood, Digimon, Dragon Ball Super, Star Wars
Unlimited, Riftbound), and keeps one row a day per product
(`CardmarketPrice`: trend, average and lowest, in euros), so the history is
ours whatever happens to the download. Singles are left out. It also keeps
the European Central Bank's daily pound rate (`ExchangeRate`). A run takes
seconds; a game that fails to download never stops the others.

**Matching.** `match_cardmarket`, every 15 minutes from 7 past on its own
lock (a run still going skips the next; it never waits behind the judge),
asks Claude which
Cardmarket product each of ours is: Pokémon first, then the other games,
products a shop sells now first, and of those the ones viewed most in the
last 7 days, so the pages people look at get their Price check soonest. The site shortlists up to eight
Cardmarket products of a kind that can be ours sharing the set's words
(the box itself, and the near misses: the 18-booster box, the case, the
Pokémon Center edition), and Claude picks one or none
(`catalogue/cardmarket_match.py`). A sure answer is used (Matched by
Claude); a less sure one, or a match whose Cardmarket price is under a
third or over four times ours (more often a pack against a box), waits for
you (Claude was not sure: check it). A product with no candidate is noted
without asking. Admin, Cardmarket matches lists them all with Confirm and
Reject; Claude never asks again about one you answered, and asks again
about any other only when our product or the candidates change.

Speed and cost: picking one of a few shortlisted products is a narrow
question, so it always asks Claude Sonnet 5.5 at low effort
(`MATCH_MODEL`, `MATCH_EFFORT`), whatever the judge uses for Things to
check, six questions at a time (`WORKERS`). It answers in seconds for
roughly half a cent a product. It began on the judge's own Opus at medium
effort, one product at a time, once an hour behind the judge's lock, and had
matched 8 products in its first three hours; now a run gets through up to 600 products, $3 or 13 minutes,
whichever comes first, so the whole catalogue takes hours, not weeks. A run
that Anthropic keeps answering "busy" (12 times) stops and the next carries
on. It uses the judge's key and monthly limit, and spends only while Claude
is switched on in Things to check. Each question is a ClaudeAsk of kind
"Cardmarket match", priced and counted with the judge's, so the monthly
limit covers both. An answer that could not be read (cut off, declined, or
not naming a candidate) is asked again once; after two (`RETRIES`) the
product waits for you in Admin, Cardmarket matches, rather than being asked
every run.

**Seeing how it is going.** The dashboard's Price check coverage part shows,
for each game with a price, how many products Claude has looked at and
matched, how many of Cardmarket's sealed products the morning read holds
for the game and when their prices were last read (or that the game's list
has not been read, or that Cardmarket does not list the game at all), and
under Claude matching Cardmarket what the last run did and what stopped
it ("Asked 312, matched 40, to check 120, none 150, spent $1.60. Reached
the limit for one run."), kept on the judge's row (`ClaudeJudge.market_run_at`,
`market_run_note`). A run stopped by the monthly limit says how much of it
went on Things to check and how much on matching, since the two share it.

What it is not: Cardmarket's prices are European, in euros, before post to
the UK and import costs. They are a reference for the Price check (see
Price check), never shown beside the UK shops' prices or as a price you
can buy at. Cardmarket states no licence for the files beyond publishing
them for everyone, so the site uses them to judge prices and does not
republish the price list.

### A set's top cards

The owner, 2 Dec 2026, asked how to show "odds and chase cards" without
making the product page messy (the What people ask page: What's inside? is
the most tapped question but one). He chose the top cards by real market
price, with no odds: Pokémon, One Piece and most makers publish no pull
rates, and a guess is not shown as fact.

The same read also takes Cardmarket's public
catalogue of single cards (`products_singles_<game>.json`, the same kind of
file as the sealed one), for each card's name and set, and takes their trend
prices from the price guide it reads already (`cardmarket.top_cards`). For
every Cardmarket set ("expansion") one of our sets or matched products
belongs to, it keeps the ten most valuable cards (`CardmarketTopCards`): a
card is named once, at its most valuable printing, without the attacks
Cardmarket adds in brackets; code cards for the online game are left out,
and a "set" of fewer than 40 cards (a bucket of promos) is not a set. A
card with no trend price counts at its average. If the singles cannot be
read, the sealed prices are kept and the top cards wait for the next day.

Which Cardmarket set is ours (`ProductSet.cardmarket_expansion`, worked
out daily, never typed): Cardmarket keeps each language's version of a set
apart, with other cards. For an English set, the matches Claude made
(Cardmarket matches, confirmed or matched) of its English products vote;
a set with none is found by its own name ("Scarlet & Violet—Black Bolt" is
"black bolt") among Cardmarket's sealed products named in no other language
(not "JP", "S-Ch" and the like). The set most votes name is taken when it
holds at least 60% of them, and, found by name alone, at least two
products. A name too short to trust ("151") waits for matches. A product
in another language shows the top cards of the Cardmarket set it was
matched to, and none without a match.

Where they show, in pounds at the day's ECB rate, never green (they are
not a price we compare), each with "What each card sells for on its own on
Cardmarket in Europe, in pounds, {date}. No pack is sure to hold any of
them.":

- beside a product's name: the chase card deck (below);
- a product page's Details: a Chase cards row with the first three in a
  line, the rest behind See all (a details element, so it works without
  script);
- a set's page in the compact look: Chase cards in this set, all ten,
  after its products;
- Rip's facts (`top_cards_in_this_set`, the first five): asked about chase
  cards or what is worth pulling, he names up to three with their prices,
  says what they are, and that no pack is sure to hold any. He still never
  gives odds.

`top_cards.html` and `chase_deck.html` are the shared parts
(`web/design.py` CARD_PARTS). The wording is in Site wording
(`product.details.top_cards`, `product.top_cards.*`, `product.chase.*`,
`compact.set.top_cards`). They were called Top cards until the owner, 2 Dec
2026, called them chase cards.

### The chase card deck

The owner, 2 Dec 2026, with a screenshot of the room beside a product's
name: "card images that can swiped through like a deck keep them small tap
they expand and tap gain it makes them small".

- **On the page** (`chase_deck.html`, `product.js`): the set's chase cards
  lie on each other beside the name, the two behind fanned out, the front
  one's Cardmarket price under it (never green). A swipe left sends the
  front card to the back, right brings the last to the front; only the
  front card's transform moves with the finger. A tap opens the front card
  large, grown from where it lies, with its name, number, rarity, price,
  "2 of 9" and where the price comes from; a tap on it, Close, Escape or a
  tap on the dimmed page shrinks it back, and a swipe or the arrows go
  through the cards while it is open. Less motion asked for: nothing grows
  or flies. Without script the deck is a link to the Chase cards row in
  Product details. On a desktop screen (from 60rem), where the name sits
  in a narrow rail, the deck takes the picture well's top right corner.
- **Pictures** (`catalogue/card_pictures.py`), for Pokémon sets, from the
  free Pokémon TCG API project, which the owner chose from three sources.
  The API closes on 1 March 2027 (it points to Scrydex, paid, from $29 a
  month), so a paid source is to be decided before then; pictures already
  saved keep working. The other games' are under Pictures for the other
  games, below.
- **Only cards with a picture are in the deck**, and a set with none has no
  deck (the owner, 3 Dec 2026, of a Digimon card that opened as a name on a
  plain card, chose "Hide the deck, keep the list"). The Chase cards row in
  Product details still lists every card with its price, pictured or not.
  How many cards are blank in each game is on Crawler settings, Card prices.
- **The card lists come from the project's open data files**
  (github.com/PokemonTCG/pokemon-tcg-data: `sets/en.json` and a file of
  cards a set), not from the API. The API answered two requests in three
  with a 500 or 502 when measured, and on the live server its card lists
  failed for the first three sets asked, five tries each; the files answer
  at once and were still kept up (Delta Reign, 8 Nov 2026). Only names,
  numbers, rarities and picture addresses are taken: no prices.
- **Two picture hosts** (`PICTURE_HOSTS`): the API's own
  (`images.pokemontcg.io`), and for the seven newest sets (Ascended Heroes
  on) its successor's (`images.scrydex.com`), whose own guidance is to
  download card images and host them yourself. The first version took only
  the first host, so the newest sets, the ones people look at, would never
  have had a picture. If Scrydex objects or the links stop, those sets go
  back to having no deck until a paid plan.
- **Which set**: ours is matched to the data's by its code ("PRE"), else
  its name. **Which printing**: a name can be on four cards of a set
  (Surging Sparks' Pikachu ex: a Double Rare at £3, an Ultra Rare, a
  Special Illustration Rare at £185, a gold Hyper Rare at £50). Cardmarket
  lists a set's cards in the order of their numbers, so the Cardmarket
  read keeps, with each chase card, which of the set's printings of that
  name was the dearest (`"nth"` of `"of"`), and the picture is that place
  among the data's cards of the name, by number. Where the two do not line
  up, the rarest printing is taken (`card_pictures.RARITY`), then the
  highest number.
- Each picture is saved once, 500 wide and a 160 wide one for the deck
  (`media/cards/`, about 130 KB a card), served by the site, so visitors
  never load anything from elsewhere. The front three small ones load with
  the page and the rest as they come to the front.
- **The newest sets first**, at most 500 new pictures a run.
- **When the source fails**: a file is tried four times, waiting longer
  each time, and the sets still unread at the end are gone through once
  more. A source that refuses us (429, 403) or fails three files running
  is left alone for the rest of the run, and so are the picture hosts
  after five failed downloads running. A card whose picture may yet be
  found is "waiting", never written off, and the read below tries again
  each hour, up to eight times after each read of the prices. A card keeps
  the picture it has while its set cannot be read, and from one day's
  Cardmarket read to the next. A set's cards are read once, and weekly
  while the set is under 60 days old.

### Pictures for the other games

The owner, 3 Dec 2026, of a Digimon card that opened as a name on a plain
card: "Need to know how many blanks we have and then work out how can fill
them". Every game but Pokémon was blank: up to about 5,800 cards, ten a set
for the 580 or so sets the other games' pages listed that day. Shown what
each game could have, free and paid, he chose the free sources and asked
"could we scrape the rest".

`catalogue/card_sources.py` finds each card's picture from one source a
game. Each was asked by hand that day, with a plain request that says who is
asking, and answered. The share found is from a trial on two real sets a
game (20 chase cards), each picture looked at:

| Game | Source | Found by | In the trial |
| --- | --- | --- | --- |
| Magic: The Gathering | Scryfall's API | Cardmarket's own number for the printing | 20 of 20 |
| Yu-Gi-Oh! | YGOPRODeck's API | the card's name | 19 of 20 |
| One Piece | the OPTCG API, then the publisher's card list | the code in the name ("OP17-079") | 13 of 20 before the publisher's list was added for the newest set |
| Digimon | the publisher's card list (world.digimoncard.com) | the code in the name ("BT27-018") | 20 of 20 |
| Dragon Ball | the publisher's card list, Fusion World only | the code in the name ("FB10-031") | 10 of 10 in the Fusion World set |
| Disney Lorcana | LorcanaJSON's file of every card | name, in the set holding the list's names | 20 of 20 |
| Star Wars: Unlimited | SWU-DB's API | name and subtitle, the same way | 20 of 20 |
| Riftbound | Riftcodex's API | name, the same way | 9 or 10 of 10 in sets it has |

Flesh and Blood has no source yet: its game page listed no sets that day.
Crawler settings' count of blank cards shows whether it has any.

- **What "scrape the rest" came to.** Digimon, Dragon Ball Fusion World and
  One Piece's newest set have no free API with pictures we may fetch, so
  their pictures are the publishers' own picture files, one request a card,
  once, a second apart, at most 120 or 150 a run. Those files are served to
  anyone, with no check for automated visitors and no robots file against
  it. No page is read and nothing is got round: the Digimon fan site that
  has an API (digimoncard.io) keeps its pictures behind such a check, so it
  is not used.
- **The "SAMPLE" mark.** The publishers' files for Digimon and One Piece
  carry the word SAMPLE across the card. It is left as it is.
- **What stays blank.** Dragon Ball Masters cards (Cardmarket's names for
  them carry no code, and no free source knows them by name); cards whose
  name has no code in One Piece and Digimon (tokens, Don cards); a set the
  source does not have yet (Riftbound's newest on the day). A card not
  found is marked `"sought"` and asked about again after seven days
  (`AGAIN_AFTER`), so new sets fill in as the sources add them.
- **Which printing.** Magic's is exact: each chase card now carries
  Cardmarket's number for its dearest printing (`"id"`, kept by
  `cardmarket.top_cards`), which Scryfall knows cards by. Elsewhere the
  card's place among Cardmarket's printings of the name (`"nth"`) picks the
  same place among the source's: the second of two is the alternate art
  (`OP17-079_p1`, `BT27-016_P1`), and the plain card stands in where that
  file is not there. A card keeps its picture from one day's read to the
  next only while its dearest printing is the one the picture was found
  for.
- **Only the source's own picture host** is fetched from (`hosts` on each
  source), over https: an address comes from outside.
- **Kindness to the sources.** A pause after every answer (0.12 to 1
  second), a cap on new pictures a run (`most`: 700 for Magic and
  Yu-Gi-Oh!, 150 for One Piece, 120 for the others), the newest sets first,
  each picture fetched once and served from here. A source that refuses us
  (429, 403) or cannot be read four times running is left alone for the
  rest of the run and its cards wait for the next.
- **Order in a run**: the small games first (minutes), then Magic and
  Yu-Gi-Oh!, which take the rest of the run and the runs after it. The
  cards fill over the day's hourly runs (nine a day at most): Digimon's 690
  or so take about six of them, Magic's and Yu-Gi-Oh!'s three or four.
- **Size**: about 45 KB a card for both sizes, about 260 MB if every card
  were found.
- **Taking a game's pictures down** (a publisher or a source asks): each
  game's files begin with its own letters (`lor-`, `swu-`, `rb-`, `op-`,
  `dgm-`, `dbs-`, `mtg-`, `ygo-`). Take its source out of
  `card_sources.SOURCES` and delete those files from `media/cards/`; its
  cards go back to a name and a price in the list, with no deck.
- **Paid sources looked at and not taken**: API TCG ($19 a month, 21
  games, no published terms), Scrydex ($29 a month, 5 of the 10 games).
  Either would need the owner's say first.

### Chase cards in other languages

The owner, 2 Dec 2026, of a Korean 151 pack with no chase cards: "Does it
not do it for Korean cards then?"

- **Japanese and Chinese products** show their own language's set's chase
  cards with its own real prices: Cardmarket keeps each language's set
  apart. The set is the one the product was matched to (Cardmarket
  matches), else the one most of the site's products of that language and
  the same set were matched to (`cardmarket.sibling_row`). On the live
  site that day one of three Japanese 151 products was matched, so the
  other two showed nothing.
- **The same set by name** (`cardmarket.set_words`, `same_set`): the words
  of a product's name once the game, the kind of product, the language and
  pack counts are taken out ("151 Korean Booster Pack" and "Scarlet &
  Violet 151 (sv2a) Japanese Booster Box" are both "151"). Two products
  are of one set when those words are the same, when both names carry one
  set code, or when one's words are within the other's and are two at
  least ("Abyss Eye" and "Abyss Eye (Pitch Black)").
- **Korean products**: Cardmarket lists no Korean cards at all, so there
  are no Korean prices, and none are shown or given to Rip. Korean sets
  are the Japanese sets' cards in Korean, so a Korean product shows the
  Japanese set's chase cards with their pictures and **no prices**
  (`cardmarket.chase_cards_for`), with "We have no prices for Korean
  cards." under them. He chose that over showing the Japanese version's
  prices, which beside an £11 Korean pack would read as what the Korean
  card is worth. The Japanese set is found as above, among the site's
  Japanese products. With no matched Japanese product of that set on the
  site, a Korean product shows no chase cards. Kept an hour a product.
- **Pictures**: the data has English cards only, so a card in another
  language has the picture of the English printing of the same card (his
  choice over plain cards), and the line under the cards says so
  ("Pictures show each card's English printing."). The English set is the
  one holding the most of the list's ten names, seven at least and more
  than any other set (`card_pictures.english_twin`: Japanese 151 is 151,
  Terastal Festival ex is Prismatic Evolutions); where none stands out the
  cards stay plain, since a guess could show another card of the same
  name. To find it every English set's cards are read once (177 files,
  a few seconds), then only new sets weekly. Such a card keeps no number
  or rarity, which would be the English card's.
- **The other games**: every source above holds English printings, so a
  product of theirs in another language shows the same line under its
  chase cards wherever a card has a picture (`top_cards_context`).

The wording is `product.top_cards.note_english` and
`product.top_cards.note_unpriced`.

Since 25 Dec 2026 (the owner, with a Simplified Chinese box: "Can we get
chase card on foreign cards too?") more of them are found:

- **By name, with no match made** (`cardmarket.named_set`): a Simplified
  Chinese set by the code printed on its box, which Cardmarket's names begin
  with ("CS3aC: Primordial Arts - Overgrow") and shops' names carry ("cs3a
  C"); a Japanese one by its set's own name. The morning's read keeps the
  chase cards of every set our foreign products name (`foreign_sets`).
- **Traditional Chinese, Thai and Indonesian** Pokemon products show the
  Japanese set's cards, as Korean ones do, and German, French and other
  European ones the English set's (`AS_JAPANESE`, `AS_ENGLISH`), with no
  prices and a line saying so (`product.top_cards.note_shared`).
- **Pictures** (`card_pictures.english_family`): a set that shares its cards
  out between two or three English ones of the same time finds each card in
  its own. Measured on that day's files, 63 of 65 Chinese sets and 202 of 225
  Japanese ones have pictures; it was 13 and 93. The first five-minute run
  after the update reads the prices again and starts on them, 500 new
  pictures an hour.

### Card prices: Crawler settings

The owner, 2 Dec 2026: "Add to the crawler setting to be able to start or
stop". Cron runs `read_card_prices` every five minutes (3 past, on its own
lock, `catalogue/card_prices.py`), which reads what is due and says nothing
otherwise:

- **the prices, then the pictures**: each morning from 6:44 while **Read
  card prices every morning** is on (Crawler settings, Card prices), and
  within five minutes of **Read card prices now**, whether the morning
  read is on or not. Pokémon's pictures first, then the other games'
  (`card_sources.run`), all within the one run's 35 minutes;
- **the pictures alone**: each hour while some are still waiting, in any
  game, and at once where they were never looked for or last looked for in
  an older way (`card_pictures.VERSION`), so an update that changes how
  they are found fills them within five minutes. Chase cards kept before
  each said which printing it is, or before each carried Cardmarket's
  number for it, have the prices read first;
- a read of the prices that died part way (the server restarted) is begun
  again an hour on, never every five minutes.

**Stop** ends a run between games, sets and pictures, within a minute, and
nothing more is read on its own until the next morning or Read card prices
now. What was saved is kept. Pause all is for shops and does not stop it.

Crawler settings shows whether it is reading, what the last read of the
prices did ("10 games read, 9,120 sealed prices, chase cards for 214
sets."), and how the pictures stand ("412 of 472 Pokémon chase cards have
one. 37 are still to fetch, tried again each hour. 23 have none at the
source.", with what the API last said), then the other games' ("The other
games' pictures: 1,240 saved in the last run, 3,100 still to fetch.", with
what a source said where one would not answer). Under that it counts **every
game's chase cards, pictured and blank** (the owner, 3 Dec 2026, of a
Digimon card opened blank: "Need to know how many blanks we have"): "Every
game: 3,410 chase cards in 341 sets. 1,020 have a picture and 2,390 are
blank." and "Blank, by game: Yu-Gi-Oh! 980 of 980; Magic: The Gathering
860 of 860; ...", the game with the most blanks first
(`card_pictures.standing`, one query; a card counts as pictured when its
file is on the server, as a page would show it). That count is how to see
the other games filling in after an update.

`python manage.py read_card_prices --now` reads everything at once.
`import_cardmarket` is still there for a run by hand without the schedule.

**Not in the background reader, on purpose.** For one evening (2 Dec 2026)
the reader ran this read as a job of its own. The reader's service is held
to half a processor, which reading shops already fills, so a read that
takes under a minute took so long that ten minutes after the update not
one picture had been saved, the oldest sets were first in line, and the
time came out of reading shops' prices. The owner, of a deck of blank
cards: "Is this expected no image". Measured outside the reader on the
real files: four games and 40 pictures in 49 seconds, 136 MB at most, and
1 second when nothing is due (22 seconds with the card lists from the data
files). The reader's code is as it was before.

## Guides and the Fair Price Checker

Plain advice for parents and new collectors, wired to the site's live prices
(marketing's build spec, 27 Oct 2026). Nothing is public until a guide is
published in Admin: before that every Guides page is a 404 for visitors, and
staff see each page as it will look, a draft saying what still stops it.

**Pages.** `/guides/` lists the published guides and holds the checker.
`/guides/<address>/` is a guide. `/guides/<address>/checklist/` is its
printable checklist, laid out for one A4 page (a dozen items fit) with the
site's header and footer left off when printed. `/guides/fair-price/` is the Fair Price Checker. The addresses
`fair-price`, `gift-finder`, `scalper-watch` and the game names are kept for
pages of their own. Once a guide is published, Guides joins the header after
Drops and the footer; the flag is read from the shared cache
(`guides/state.py`), refreshed on every guide save and by `warm_pages`, so no
page gains a query.

**Christmas posting dates** (`guides/christmas.py`). Every published guide for
parents opens, until 23 December 2026, with "When do I need to order by for
Christmas?": Royal Mail's recommended last posting dates for UK addresses (2nd
Class Friday 18, Tracked 48 Saturday 19, 1st Class and Tracked 24 Monday 21,
Special Delivery Guaranteed Wednesday 23 December), what they mean, and Royal
Mail's page as its source. The owner's plan, 10 Dec 2026, asked for it on
`/guides/parents/` (the Google Business Profile post links there) and for it
to come off after 23 December. Its words are in Site wording
(`guides.christmas.*`); while it shows, the checked line gives 10 December
2026 when the guide's own last check is earlier. Next year: new words, and new
`UNTIL` and `CHECKED` dates.

**Pictures** (`guides/figures.py`, the drawings in `web/static/guides/`; the
owner, 30 Nov 2026). Each picture shows what the short answer beside it says
and holds no price, shop or count, so it never goes out of date. They use the
how it works page's picture part (`explain_figure.html`), with alt text in
Site wording (`guides.figure.<key>.alt`); the first on a page loads with it
and the rest when scrolled to. The comparing guide has one under each short
answer. A guide written in Admin has its pictures placed by its questions'
addresses (`PLACED`), which come from the questions' words: reword a question
and its picture is left out, and staff see a note on the guide's page saying
which. Each guide also has its own 1200 by 630 share image (`SHARE`) for link
previews; one uploaded in Admin (Search and sharing) is used in its place.
The checklist has no pictures.

**Ask Rip and the price ratings** (the owner, 30 Nov 2026: "It doesn't mention
ask rip ... Or it doesn't have our price ratings badges"). Both are put in by
the site, so a guide written in Admin has them with nothing retyped. Under
each guide's list of questions a box says what Rip does
(`guides/includes/ask_rip.html`), shown wherever the header has Ask; its
button opens him as the header's does (`data-ask-also` in `ask-input.js`) and
is a link to the Find page without script. It asks him nothing. The key to the
Price check's five ratings (`guides/includes/rating_key.html`,
`views.rating_key`) draws the chips with the part every card uses and takes
its percentages from `catalogue/fair_price.py`. It sits once a guide: where
the guide has its Fair Price Checker, else under the first price cards that
carry a rating, and in the comparing guide's RRP question.

**A rating always comes with its reason** (the owner, 30 Nov 2026, of a
£39.98 bundle marked High price in the parent's guide: "Don't just bang a
high price label on it ... pick one with a good price on it and explain the
price"). A guide's price card works its rating out for the price it shows
(`fair_price.verdicts`, a handful of queries however many cards) and says in
one line which comparison settles it (`fair_price.why`, worded by the
`guides.why.*` keys): "Good price: £2.77 under its usual price of £33.26."
Where a guide explains the ratings its cards are worked examples: each also
shows the figures the rating rests on (`fair_facts.html`, as the Price
check's own sheet does), and a pick that is dearer than usual gives its place
to a product of the same game, kind and language at a good price, the one in
stock at the most UK shops (`views.good_example`), when there is one. Picks
elsewhere in a guide stay as chosen in Admin, each with its reason. The
comparing guide shows one such example under its key.

**The comparing guide's examples** (`guides/compare.py`) name the product most
UK shops have in stock, never the cheapest of its kind, which is too often
something filed wrongly; its single pack is from the box's own set. Amazon's
prices are counted as a product page shows them, since they are in no list.

**Importing a guide** (Admin, Guides, Import a guide) is how marketing adds and
updates guides, without the Admin form (`guides/importer.py`). They download
the template, a whole example guide as a Word file or plain text
(`guides/template.py`), replace its words, and upload the file: Word
(.docx, which Google Docs downloads too), Markdown or text, or paste it. The
title is Heading 1, each question Heading 2, and labels such as
`Short answer:`, `Good signs:`, `Warning signs:`, `Prices:` (product page
addresses), `What is in the box:`, `Price checker: yes` and `Sources:` (the
page's name, its full https address and the date read, or `none` for advice)
say what each part is; a `Checklist` heading holds the printable checklist.
A guide pasted from a chat with its code block fences (` ``` `) reads the
same, the fences left out. Check shows, before anything is saved, each question and what it carries,
what stops it being saved (the house style below, a missing title, short
answer or source date), what stops it being published, and what is worth a
look (a product address not found, a type not known). Save as a draft or
Save and publish; importing the same web address again replaces that guide,
questions and all, and a published guide stays published only when the new
version passes. A Word file is read paragraph by paragraph from its XML (no
extra library): heading styles, lists and links are kept, deleted tracked
changes left out, and it is refused over 5 MB.

**Logins for marketing.** Every migrate keeps a `Guide editors` group with
just what guides need (add and change guides and their questions, see the
checker's uses, look up products for price cards). Give a login Staff status
and that group, and Admin shows it Guides and nothing else to change. The
owner's own pages (Dashboard, Insights, Things to check with its Claude key,
Crawl health) stay closed to it although it has Staff status, and its admin
home shows only Guides (`guides/access.py`); a superuser is never kept out.

**Writing a guide** (Admin, Guides). A guide is a list of questions in the
reader's words. Each has a short answer, shown first in a quiet panel, then
optional detail, green and red flags (one per line, each with a tick or a
cross and its words), live price cards for chosen products, a "What is in the
box" card (the product type's own ⓘ explainer), the checker, and its sources,
one per line as `title | address | date read`. Detail is plain text: a blank
line starts a paragraph, lines starting `- ` or `1. ` are lists, and
`[words](address)` is a link to a RipRaptor page or an https page that is not
a shop or a marketplace (a shop's price goes in as a price card, so every
price is live and dated and shop links stay marked as sponsored).

The Admin hints ask for the reason behind every piece of advice and every
green or red flag, and for a search title under 50 characters, since
" | RipRaptor" is added after it and Google cuts long titles.

**Checks** (`guides/text.py`). Any save is refused with an em dash, an
exclamation mark, HTML, a stock phrase the site never uses, "guaranteed",
"the best price" or "every shop in the UK", or ETB before Elite Trainer Box
has been written out. Publishing is refused while a question marked as
stating facts has no source, while a "linked from" place has no link words,
or while the next review is missing, not after the last check, or more than
92 days after it. A published guide whose review date has passed stays up:
staff see a note on the page, the Guides list filters it, the admin home
counts it, and the dashboard marks it.

**Live price cards** name no shop and have no buy button: the cheapest
delivered price now at a UK shop we track (in stock first, eBay, Amazon and
doubtful prices left out), how many have it in stock, when the prices were
checked, the stored Price check chip (the same whichever shop it is, as
everywhere), Compare prices to the product page, and
Watch the price to its price alert (its back in stock alert when sold out),
the strongest reason for a parent reading in November to come back.
All the cards on a guide cost two queries, however many.

**The Fair Price Checker** (`guides/checker.py`) uses the product pages' own
Price check (`catalogue/fair_price.py`) on the price someone was offered, so
the two never disagree. It shows the cheapest delivered price today at a UK
shop we track and how many have it in stock, the usual price with where it
comes from (our record's average, Cardmarket's European price or the RRP),
and one next step with its reason: buy, paying by card or PayPal so the
money can be claimed back; compare, because stock and delivery times differ;
shop around; or, at twice the usual price or more (`SCALPER_TIMES`), "Scalper
price" with Rip off Rex, what a scalper is, and do not pay it. Every result
offers Watch the price. Sold out at every UK shop we track points to Watch the
price and Drops, never to a marketplace. Without script it is a GET form:
words list products to choose from, then the price is checked; with script
(`checker.js`) the products are offered as you type. Each check is counted by
product and verdict (Admin, Fair Price Checker uses), never the price or
anything about who checked; a robot's or the browser's prefetch is not
counted, and the speculation rules never render it ahead of a tap.

**Coming back.** Every guide ends with why to check again ("Shop prices change
often") before its sources, and its price cards and the checker offer Watch
the price on every result.

**Doors in.** On phones the header has room only for its icons, so
the home page carries "New to trading cards? Read our guides." under the
search box there. llms.txt, the page AI assistants read, lists each published
guide with its one-line answer, and the checker. Under the price on every
product page, once a guide is published, "New to this? Want to learn more?
Read our guides." (`product.guides.learn`) leads to the Guides page and every
guide on it: the owner asked for it to be for anyone new, not parents only,
and to lead to all the guides as more are written. A guide's "linked from"
can still put its own link words on sold-out product pages (the scams
guide), which then show those instead, and the scams guide's title in the
High price check sheet and under the checker's verdict. One guide per place,
the first published. "Product pages with a price" is no longer a place a
guide is linked from: those pages link to the Guides page.

**Readers.** "Was this useful?" counts Yes and No by guide and day, once per
connection a day (a one-way hash of the address in the cache for 24 hours,
never stored), and files an optional note in Message us as "Guide feedback",
at most 20 an hour. No name or email is asked for. "Spotted a mistake?" links
to Message us. Views of the Guides pages are counted (kind Guides), and taps
from a price card or the checker to a product page are Compare taps
(`guide_card`, `checker`). Whether readers come back on a later day is
counted with the `rr_guide` cookie (see Insights).

**Search and sharing.** Each guide has its own title for search results, an
Article and BreadcrumbList block, a canonical address and a 1200 by 630 share
image (the site's own if none is uploaded). The Guides page, the checker and
each published guide are in the sitemap; checklists and checker results are
not (results carry noindex). Share links: WhatsApp, Copy link (with script)
and the checklist.

**Dashboard.** Once a guide is published, a Guides part shows the last 7
days' guide visits, taps to a product page, visits by earlier guide readers
and prices checked with their verdicts, Yes and No for the last 30 days, and each guide's visits, votes and
whether its review is due.

## Discord

The site's footer links to RipRaptor's Discord server
(`https://discord.gg/5YKc77s4d7`), with Discord's own logo beside
Instagram, Facebook and TikTok. `post_discord`, every ten minutes from
cron, posts news to the channels set up in admin (`catalogue/discord.py`):

- Back in stock: a UK shop has a product in stock again.
- Pre-orders open: a UK shop opens pre-orders.
- Price drop: a product's cheapest delivered price falls below yesterday's
  by at least the channel's smallest drop, and the Price check calls the
  new price Fair price or better. A drop that leaves a price over its
  RRP, the European market or its own usual is a discount on an inflated
  price, not a deal, and a drop with nothing to measure it by (no RRP, no
  Cardmarket match, and under two UK shops or 14 days of our record) is
  not posted either. The post carries the Price check box.
- Out today: a set's release day, from 8am UK time, with its cheapest
  offer.

Nothing the Price check calls High price is posted: a restock or a
pre-order more than 50% over its RRP (before delivery) or 35% over the
European market, or 15% over
its own usual price, is not shared. The owner, 24 Oct 2026: "ensure that
deals we share on Discord aren't massively overpriced, not just a
pointless discount".

Every post has RipRaptor's look: the brand orange down its side, the logo
beside what happened ("Back in stock", "Pre-orders open", "Price drop",
"Out today"), the product as the title linking to its RipRaptor page, the
price in bold with "Compare every UK shop on RipRaptor", the picture, and
the commission note under the logo. Back in stock and Pre-orders open posts
add boxes side by side, each only when we know it:

- **Price check**: the verdict and what it was measured against ("Above
  average", "Average £45.00 over 20 days", "European market £577.70" or
  "RRP £49.99"), so a dearer restock says so. When only one UK shop lists the product and there is
  no market price, it says there is nothing to compare with.
- **UK shops with it**: how many of the UK shops that list it have it in
  stock now, as "1 of 6". The honest kind of urgency: no shop we read says
  how many units it has, so a post never claims "only 10 left".
- **Out of stock for** (restocks): how long that shop had sold out. Each
  listing now keeps when it last sold out (`Listing.sold_out_at`), copied
  onto the restock (`Restock.out_since`); a shop seen only coming back has
  no box.
- **Restocks in 30 days**, when there has been more than one.
- **Last stock lasted**: how long that shop's previous stock lasted before
  it sold out, when we saw both.

The words are under Discord posts in Site wording (`discord.*`).

Each channel has its own page in admin, under Discord channels: its name
(for you), its webhook address, which of the four updates it gets, which
games (none ticked means every game), which sets (typed by name; chosen,
only their products post, whatever the games, so a "#30th-restocks"
channel follows 30th Celebration alone until you swap the set for the next
one people want; after a swap, the new set's restocks of the last hour
still in stock post too), the smallest price drop (5% to
start), how often it posts (every 10 minutes to once a day: each update at
most that often, with what happened since in one post), how many products
a post holds (1 to 10, 8 to start), and the name and picture shown (empty
uses the name given to the webhook in Discord; the RipRaptor logo is on to
start). A channel can be switched off without losing its settings. Ticking
"Send a test post" and saving posts one hello to that channel. Discord
posts, beside it, lists what has gone out.

The webhook address is typed like a password: it is checked to be a
Discord webhook, never shown again (the page shows only its last four
characters) and kept when the box is left empty. Anyone holding it can
post to the channel; it is in the database, so in its backups. To get one
in Discord: Edit Channel, Integrations, Webhooks, New Webhook, Copy Webhook
URL. Until the first channel is added in admin, a webhook address in
`.env` (`RIPRAPTOR_DISCORD_WEBHOOK`) gets every update with the defaults.

Each post names the product, the delivered price and when it was checked,
and links to RipRaptor's page for it (tagged `utm_source=discord`), never
to the shop: as with the search alert emails, people compare every shop
on the page. eBay and Amazon never count, nor a price kept out of the
comparison, nor a restock that has sold out again by the time the post
would go. Each piece of news posts once to a channel (`DiscordPost`, keyed
by channel), a product at most once a day for each update; news beyond a
post's limit waits for the next. A channel's first run for an update posts
nothing and only notes what is already there, so adding a channel never
floods it with last week. Posts forbid mentions, so a product named
"@everyone" pings nobody. Wording is in Site wording under `discord.*`.
`python manage.py post_discord --test` posts one hello to every channel.

## Refer a friend

A keyring promotion: when someone shares their link and a friend joins through it, both get a free RipRaptor
3D keyring by post. UK only, whilst stocks last, and you can stop it at any time. All its wording is in admin
under Site wording, "Refer a friend keyring offer", with its rules and data use on the Terms page.

**Why the referrer never types in a friend's email address.** Under PECR, an email we send to an address
someone else gave us is our marketing to a person who never agreed to it. So each person gives us only their
own address, and the referrer shares their link themselves: WhatsApp, a text, their own email app (the
"Send by email" button opens it with the message filled in; we send nothing), Copy link, or the phone's share
sheet. Every one works as a plain link without JavaScript, except Copy link and the share sheet, which appear
only when the browser offers them.

This lowers the PECR risk but does not remove it. The ICO treats a business that rewards people for sending
its marketing to friends as the instigator of those messages, and the WhatsApp, text and email buttons fill in
a message we wrote (`refer.share.message`). If you want the lowest risk, shorten that wording to just the link,
or keep only Copy link and the share sheet so people write their own words. That is your call; it is not done
for you.

**The flow.**

1. `/refer/`: the referrer gives their email address and ticks the terms. We email a confirm link.
2. The confirm link (`/refer/confirm/<token>/`) shows their link, `/r/<code>/`, with the share buttons, and
   emails it to them. The same link shows the page again later.
3. The friend opens `/r/<code>/`, reads one line about RipRaptor and the offer, and gives their own address.
   We email them a link to `/refer/claim/<token>/`, a page with a Claim my keyring button (a button, so a
   mail scanner opening the link cannot claim).
4. Pressing it completes the referral: two keyrings are taken from stock and you are told by push (ntfy) and
   by email to `RIPRAPTOR_CONTACT_EMAIL`. Neither names a person or an email address. Unless it is held for
   review, both people are emailed a private link to an address form (`/refer/address/<token>/`, 30 days).
5. The form takes name, address lines, town and a UK postcode, and nothing else. You see sent addresses in
   admin under **Keyrings to post** (filter "To post", which leaves out cancelled referrals); tick them and
   choose **Mark as posted**. The admin home page has a **Refer a friend** card with the number to post and
   the number held for review, each linking to its list. A row marked **Check first** is a second address at
   a postcode that has already had a keyring (a flat number is easy to add): make sure it is another
   household before posting, and cancel the referral if not.

**Your controls** (admin, **Refer a friend settings**): the on/off switch, **Keyrings left** (each completed
referral takes two, a cancelled one gives them back), an optional **Last day** and **Keyrings per person**
(default 1; the Terms wording says one, so change it too if you raise this). Off ends the offer at once:
`/refer/` and every `/r/` link say "This offer has ended.", confirm and claim links stop, and so do address
links. Out of keyrings or past the last day stops new people only; anyone already promised a keyring can
still send their address. Under **Referrals**, **Approve** sends the address emails for a referral held for
review and **Cancel** stops it (no email to anyone, keyrings back to stock, its links stop). The footer and
the watchlist page show "Refer a friend, get a free keyring" only while new people can join.

**Win a keyring (home page).** While the offer is advertised, the home page has a section under the orange Prices
dropped panel: "Win a free RipRaptor keyring today", a line naming a winner ("Matt from Portsmouth has already won
one.", at the owner's request, 30 Oct 2026; name only people who agreed, and empty the line in Site wording to hide
it), "Another 9 keyrings left to win." and how to get one, with Get my link to `/refer/`. The count is **Keyrings
left**, kept in the cached offer flag with the rest (`referrals.keyrings_left`), so it follows every keyring given
or given back and the home page gains no query. Its wording is under Home page (`home.keyring.*`). The section and
the refer a friend pages show the owner's photo of the real keyring (`web/static/img/keyring-photo.webp` and
`.jpg`, 900 by 600, re-encoded without the phone's EXIF, which held its GPS position); the small card keeps the
drawn one.

**The refer a friend card.** While the offer is advertised, a small card ("Raptors save in packs.", the keyring
picture, Get my link and No thanks) now and then invites visitors to refer a friend
(`web/static/js/refer-card.js`, `web/templates/web/includes/refer_card.html`). It shows only once the visitor
has shown interest (saved a product, asked for an alert or gone to a shop; the
browser notes the day as `ripraptor.keen`, `site.js`; a review, 1 Dec 2026), on a page after that, at most once a
day, after 8 seconds or once the visitor has scrolled halfway. It waits while the analytics or home screen card is up, and the home screen card waits for it. No
thanks hides it for good in that browser, and so does reaching the "Check your inbox" or share page; Escape
hides it for that page only. It never shows on `/refer/`, `/r/` links, the private links, product pages (on a phone it
would cover the buy box), the swipe page, the contact, list your shop and alert forms, admin or error pages (`NO_REFER_CARD` in
`web/context_processors.py`), and never without JavaScript. It reads the cached offer flag only, so no page
gains a query, and the script makes no network calls. Its browser keys are `ripraptor.refer` (done),
`ripraptor.refer.pages` and `ripraptor.refer.shown`. The keyring picture (`web/static/img/keyring.webp`, with
`keyring.png` as the fallback) is cut from the owner's render; the two heads (orange RipRaptor leading, a friend
in ink behind) are the `.mark` mask twice, sized by the `--pack-*` tokens. In the card the keyring sits on a
soft orange panel so its white base reads on the white card, and below 360px wide the card drops the picture to
stay small. The Leaving RipRaptor page (`/go/`) is on the never list too.

**The Trustpilot review card** (Admin, **Site look**, Trustpilot review card; off until ticked). The owner, 7 Dec
2026: "we only want people who have clicked through to websites and possibly used ripraptor more than once to
review. We need to avoid spam and review bombing". A small card in the refer card's shape ("Found a shop through
RipRaptor? Tell other collectors how it went with an honest review on Trustpilot.", Review us on Trustpilot and No
thanks) shows only to a visitor who went to a shop through a `/go/` link (the browser notes the day of the first one
as `ripraptor.shop`, `site.js`) and has come back on a later day, after 8 seconds or once they have scrolled halfway
(`web/static/js/review-card.js`, `web/templates/web/includes/review_card.html`). It shows once in that browser
(`ripraptor.review`): tapped, dismissed or ignored, it never comes back. It asks everyone the same neutral question
and offers nothing, as Trustpilot's rules require, and links to Trustpilot's own Write a review page,
`https://uk.trustpilot.com/evaluate/ripraptor.com` (`TRUSTPILOT_REVIEW` in `web/context_processors.py`), in a new
tab. The card is kept in an inert `<template>`, so the link is not on the page for crawlers or without
JavaScript. It never shows on the pages the refer card avoids (`NO_REFER_CARD`), waits while the analytics, home
screen or refer card is up (and they wait for it), reads the switch from the cache only (`web/look.py`), and
nothing is sent to the server. Wording: `review.card.*`. Reviews from it do not carry Trustpilot's Verified mark,
which only Trustpilot's own invitations give. Before ticking it, claim ripraptor.com on a free Trustpilot Business
account so replies to reviews come from RipRaptor.

**Rules against abuse.**

- One keyring per email address ever, and one per household (postcode with the house and flat numbers from
  both address lines; a second address at the same postcode is marked Check first rather than refused). Email
  addresses are compared as people: anything after a `+` is ignored, and for Gmail the dots too. These are
  kept as one-way fingerprints (`PromoMark`) after the addresses themselves are deleted.
- The friend must not be the referrer and must be new to the offer (not a confirmed referrer, not someone
  who has had a keyring). A friend's referral stays with the first referrer whose link they used: typing their
  address into a second link sends nothing, so nobody can take another person's credit.
- Held for review instead of sent: the friend on the same internet address as the referrer (with or
  without the same browser), another completed claim from the friend's internet address in 30 days, or three
  or more confirmed referrers on one internet address, or more than 3 referrals completed across the site in an
  hour (so a script using fresh addresses cannot empty the stock unseen). IPv6 addresses count by their /64 block. Connections
  are stored only as one-way hashes, deleted with the referral.
- No form says whether an address is known: every address gets the same "Check your inbox", and an address
  that cannot take part is simply sent nothing.
- Limits, counted in the shared cache under one-way hashes: 10 form posts an hour and 30 a day per internet
  address, 3 confirmation emails a day per person, one per 10 minutes, and 300 confirmation emails an hour
  for the whole site. When that site cap trips, real sign-ups get no email either, so you are told by push and
  email, once an hour. 20 wrong codes or tokens an hour from one internet address and the next answer is a
  429 without touching the database.
- Every form has the CSRF token and the hidden robot field. Posts to `/refer/` and `/r/` over 4 KB are
  refused before Django reads them (`web.middleware.SmallFormMiddleware`). Codes are 11 random characters
  and tokens 32 (`secrets.token_urlsafe`), looked up by unique index. Emails hold no text anyone typed.
  `/refer/` and `/r/` are noindex and in robots.txt; the private links carry no analytics, Awin or AdSense
  script, and `/r/` pages count as private too so a code is never sent to Google.

**Floods.** The checks above make a flood cheap: a robot post costs a cache count and no database write or
email. Posts are checked against the per-address limit before the database is read. Real network-level protection needs a front proxy. Stock Caddy has no rate limit directive (it needs
the caddy-ratelimit plugin), so none is added to `deploy/`. Cloudflare's free plan in front of the site
(proxied DNS, with a rate limiting rule on POSTs to `/refer/*` and `/r/*`) is the simplest step if the offer
is attacked.

**Deleting details.** `tidy_referrals` runs hourly (cron at 55 past, its own lock). It sends address emails
that failed to go, cancels a held referral not approved in 30 days, and deletes unconfirmed sign-ups after 14
days, links that brought no completed referral 90 days after confirming, unused address links 14 days after
they expire, names and addresses 60 days after posting (or 90 days after they were sent if never marked
posted), and cancelled referrals after 14 days; a cancelled referral's postal address is cleared at once.
Every keyring promised but never posted goes back to **Keyrings left** when its claim is deleted, by tidy,
by Cancel, by a person deleting their details or by deleting in admin, so the count matches the drawer. Once
a day, while any address has waited over 14 days to be posted, you are reminded by push and email. It also
restores the footer link after the cache is emptied (a deploy, or the weekly delivery check). Every email carries a "Delete my details" link to
a page with a button that deletes that person's details at once. A friend's delete is decided from the
referral as it is at that moment, so one that their own claim has just completed keeps the referrer's keyring.

## Message us

`/contact/` (footer and How it works page) takes a message, an optional
name and an optional email address. No account and no inbox: the visitor
lands on a private page at `/contact/c/<token>/` that shows the thread,
takes follow-ups and is remembered by a cookie, so the Message us page
links back to it. You read and reply in admin under Messages ->
Conversations; the admin home shows how many are new. Opening a thread
marks it read, and "Open what they see" does not tie the thread to your
browser. Type in Your reply and save: the reply shows on their page and,
if they gave an address, is emailed to them through ZeptoMail with a link
back. The email's Unsubscribe opens their page with a button that deletes
the address (a button, because mail scanners open links). Tick Closed to
stop follow-ups.

**Listing reports.** Each shop's row in a product page's price list has a
quiet Report link, and the price box has "Something wrong? Report a
problem" (`?report=page`), where the shop, or the page itself, is chosen in
the form. It opens under the list (`?report=<listing>`,
no script needed): a reason (a different product,
another language, wrong quantity or box size, wrong price, wrong stock,
not sealed or not new, wrong name, picture or details, something else) and
an optional note. No name or
email is asked for. It posts to `/products/<slug>/report/` and lands here
as a conversation named "Listing report", with the product, the shop and
its address, the price shown, and the listing's admin link
(`inbox/service.py report`). The same listing and reason twice in an hour
is kept once, the hidden field keeps robots out, and over 6 reports an
hour from one connection, or 20 in all, are refused ("try again in an
hour"), so nobody can use them all up. A report changes nothing on its own:
you decide in admin.

**Reports and corrections** (Admin, `inbox/corrections.py`,
`inbox.models.Correction`; the Geek Native brief, 21 Dec 2026) is the one
queue for those reports and for what shops send from `/for-shops/`
(`web/for_shops.py`): a wrong price or detail, a label they question, or new
information about themselves. Look, put it right where it is wrong, then
choose how it ended and write what you did: it cannot be finished without
that, cannot be deleted, and records who finished it and when. Set a
questioned label to Being checked and the shop's page says so. Admin home
and Things to check say how many wait, how old the oldest is, and how many
shops have waited longer than the page says. The page's promises are
`ANSWER_DAYS` (5 working days) and `REMOVE_DAYS` (2): change them there. A
finished one's name, email and message are blanked after a year; what was
asked, the outcome and the dates stay.

You hear about new messages, and about crawl problems (see the background
reader section), by email to `RIPRAPTOR_INBOX_NOTIFY_EMAIL`, by phone push
through ntfy (install the ntfy app, subscribe to the topic in
`RIPRAPTOR_NTFY_TOPIC`), or both. Every new message is sent; crawl
problems at most once a day each. The push says only that a message
came in, with a link to admin, because anyone who guesses an ntfy.sh topic
can read it. A failed notification never loses the message. Limits: 3,000
characters a message, six follow-ups an hour per thread, 40 new threads an
hour site-wide. Threads are deleted six months after their last message.
Thread pages are noindex and kept out of robots.txt.

## List your shop

`/list-your-shop/` (footer, How it works page and the sitemap) lets a UK
shop ask to be listed: their name, the shop's website, an email address,
an optional discount code for RipRaptor shoppers (letters, numbers, dashes
and underscores, up to 40) with what it gives (up to 120 characters), and
an optional message of up to 1,000 characters. It works without
JavaScript; a sent form redirects to `/list-your-shop/thanks/` (noindex),
so a reload sends nothing twice. The website is tidied (https assumed when
no scheme is typed, only http and https, a real domain name, no password
or odd port, lower-cased host) and stored as text.

Then it runs itself up to your approval (the owner, 14 Nov 2026: "they
need to provide the info it then goes to the shop checker function we
already have and is checked, need to make sure this a cannot be abused, I
will then approve it and then it sends this message via email"):

1. The website goes to the shop checker (the one behind Add shops,
   `catalogue/shop_adding.py`) as a held row: checked by the background
   reader within a few minutes, never while the form is sent, and never
   added on its own. One that passes waits as "Passed: waiting for your
   approval", with the name and kind of shop the check found. A shop the
   checker has looked at before keeps that look.
2. Admin, Messages, Shop enquiries shows each request with what the check
   found, whether the email address is on the shop's own domain (a warning
   when it is not: the welcome email goes to it), the discount code and a
   preview of the welcome email.
3. **Approve, list the shop and send the welcome email** adds the shop
   switched on (or finds it, if already listed), saves the discount code on
   it, keeps the address for Shop outreach, marks the request handled and
   sends the welcome email once, as plain text from the Sending shop emails
   settings (your name and address, replies to you, a copy to you; it
   counts in the day's shop emails and shows in the shop's history). The
   wording is yours, in Site wording under List your shop
   (`listshop.welcome.*`): the discount line is there only when a code was
   given. If the email cannot go (sending switched off, the day's limit, a
   refusal), the shop is still listed and the page says why, with **Send
   the welcome email** to try again. A shop marked Do not email is never
   sent it. **Check the website** looks again at a shop that did not pass.

Abuse: anyone can type any website, so a request's website is read only
on the public internet (`shop_adding.public_get`: every address the name
resolves to must be public, never this server, its network or a private
or reserved address, checked again on every redirect; standard ports
only), at most 40 new shops from the form are checked a day
(`shops.PUBLIC_CHECKS_DAY`; past that the request waits for **Check the
website**), and nothing is emailed to the address typed until you approve
the shop, then once. Each new request is still emailed to you as plain text
(to `RIPRAPTOR_CONTACT_EMAIL` when set, else
`RIPRAPTOR_INBOX_NOTIFY_EMAIL`) with the code and the email check, and the
ntfy push says only that a shop asked. The Add shops page counts the
shops waiting for approval and links to them.

Limits (`inbox/shops.py`): 5 enquiries an hour and 20 a day from one
connection (counted in the shared cache under a one-way hash, never the
address itself), 30 an hour site-wide, 8 KB a request, and a hidden
honeypot field. A shop domain (without www) with an open enquiry from the
last 30 days gets the same thanks and nothing is stored or sent, so the
page never says what it knows. `tidy_all` (hourly) deletes enquiries a
year after they are marked handled, or two years after they arrived if
they never are. The Terms page's data section says so.

**Remove my shop** (`/list-your-shop/remove/`, `web.views.remove_shop`,
`inbox/shops.py` `ask_removal` and `take_off`) sits beside List your shop:
in the footer, on the How it works page and under the List your shop form.
A shop gives its name, website, email and a message. It shares the same
limits and honeypot, the same one-request-per-open-shop rule and the same
deletion times. The request is kept as a `ShopRemoval`, matched to the shop
on RipRaptor by its website, and emailed to you. Nothing changes and nothing
is emailed to the address given until you act. In admin (Inbox, Shops
asking to be removed), check the request is the shop's own: anyone could ask
to remove a rival, and an email on the shop's own domain is the sign (the
Shop's own email column). Then choose **Take off RipRaptor**. That switches
the shop off for good (see "A shop that asks to be left out stays out"), so
its prices stop showing, it is no longer read and nothing can add it back,
and marks its outreach contact Do not email. The list says how many shops
have come off and how long it took, for when anyone asks. The page is noindex. Its wording is
`listshop.remove.*` and `site.nav.removeshop`.

## The RipRaptor badge

Listed shops can show a "Listed on RipRaptor" badge on their own sites, so
their sites link to RipRaptor: links from other sites are how search
engines judge a new site. The List your shop page has it at
`/list-your-shop/#badge`, in a light and a dark version, each with the
code to paste and a Copy code button (with JavaScript off the code sits in
a box to select). The code is one plain link to the home page around the
image, which is served at its own lasting address
(`/static/img/badge/listed-on-ripraptor.png` and `-dark.png`, not the
hashed copy), so a badge redrawn later reaches every shop that pasted it.
Taking it is up to the shop and never changes its listing: a link given in
exchange for a listing is one search engines discount, and the page and
the email both say so.

The Offer the RipRaptor badge draft in Shop outreach links to that part of
the page. It gives the number of shoppers sent in the last 3 months only
when there were some (`outreach.sent.*`), so a new shop is not told nought.
Badge visits show on the Insights page under Other sites, by the shop's
address. The wording is under List your shop (`listshop.badge.*`); the
words on the images themselves are drawn in. To redraw the images after
the logo, the font or the brand colours change, run `python scripts/make_badges.py`
(needs `pip install playwright`).

## Shop outreach

Admin -> Messages -> Shop outreach is where you write to the shops
RipRaptor lists: to ask for an affiliate link, to tell them how many
shoppers you sent them, to ask for a product feed, or to offer the
RipRaptor badge (below). With Sending set up (below), **Send now** on a
draft sends it from the app, through your own Zoho mailbox. Nothing is ever
sent unless you press it, one email at a time. Without it, each draft opens
in your own mail app (a `mailto:` link), so it goes from your Zoho address
and the replies come back there. Open in your
mail app first copies the whole message to the phone's clipboard
(`web/static/js/copy-mail.js`) and opens the app with only the address and
subject: press and hold in the empty message and choose Paste. That is
because the Zoho Mail app on Android runs a filled-in message's lines
together (the line breaks are sent the standard way, `%0D%0A`, and it drops
them); pasting keeps them. With JavaScript off, or when the browser will not
copy, the link is the full `mailto:` link, message included, as before.

**Sending shop emails from the app** (Admin, **Sending shop emails**, also on
Admin's home page; `inbox/sending.py`). The owner, 3 Nov 2026: "I want to
send emails each time from the app, I have a mailserver ... zepto for mass
mail and zoho is my normal emails". It first sent through their Zoho Mail
mailbox over SMTP, and the test timed out: the server could not reach
Zoho's mail server, as many hosts block mail ports. Then: "I want to use
zepto to send out". So **Send through** has two choices:

- **ZeptoMail, as the alert emails** (the default, and what a row saved
  before moves to). It goes the way the alert emails already leave the
  server, over the web, with the alert emails' token
  (`RIPRAPTOR_ZEPTOMAIL_TOKEN`), so it needs nothing more on the server. It
  is sent as plain text with no open or click tracking, from the **Sent
  from** address, which must be on the alert emails' domain (the domain of
  `RIPRAPTOR_MAIL_FROM`, ripraptor.com), with replies and the copy to
  **Replies go to** (or the Sent from address). ZeptoMail's terms are for
  transactional email, and Zoho can close the account for too many bounces
  or complaints, which would stop the alert emails too. The page says so.
  To keep shop emails' figures apart, add a Mail Agent in ZeptoMail just
  for them and paste its Send Mail token on the page: it is saved to a file
  only the site can read (`RIPRAPTOR_OUTREACH_TOKEN_FILE`, beside the
  database) and never shown again; Use the alert emails' token instead
  forgets it.
- **Your Zoho mailbox**, over SMTP (`smtp.zoho.com`, port 465, or 587;
  `smtp.zoho.eu` for an EU account), for a server that can reach it. Make
  an app password in Zoho (Accounts, Security, App passwords) and paste it
  with your mailbox address. It is saved to a file only the site can read
  (`RIPRAPTOR_OUTREACH_PASSWORD_FILE`, beside the database), never to the
  database and never shown again (the page keeps its last four characters),
  and your normal Zoho password is never needed. It can send as an alias
  you added to the mailbox in Zoho. A timed-out send says to choose
  ZeptoMail.

Either way, set it up once: tick Send from RipRaptor, fill in Sent from and
Replies go to, tick Send me a test email and save. The test goes to Replies
go to, marked [Test], and is never recorded against a shop.

Send now appears on every draft, on each shop's page and on Update and badge
emails, and asks first. It sends one plain text email, then records it as
Mark as sent does (Emailed, a follow-up in two weeks). It refuses, sends
nothing and records nothing, saying why, when sending is not set up, the shop
has no address or asked not to be emailed, it was sent the same email in the
last 7 days, or the day's limit is reached (30 by default, counted across
emails sent and marked as sent, set on the Sending page). A refused send by
Zoho (a wrong password, an address that is not the mailbox's or an alias,
the server out of reach) is worded plainly on the page and noted as the last
problem. Open in your mail app and Mark as sent stay for anything you would
rather write by hand.

Every shop except eBay and Amazon has a row, made when the page opens
(`inbox/outreach.py ensure_contacts`). The list puts the shops that get
the most shoppers from you first, with where things stand (Not contacted,
Emailed, Replied, Affiliate link live, Not interested, Do not email), when
to follow up and when you last wrote. The admin home says how many shops
are due a follow-up: emailed, no reply marked, and the follow-up date
reached.

Open a shop to see its figures and four drafts filled in with them:
shoppers sent in the last 30 days, the last 3 months and in all (people's
clicks only, never robots or direct hits), the products they clicked most,
and how many of the shop's products show on the site now and how many are
in stock (listings checked recently and not kept out, as the home page
count has them). Type in the shop's business address (from their website)
and save, press Open in your mail app, send it, then press Mark as sent.
That saves the page too, logs the email under Emails you sent, moves a
shop not contacted yet to Emailed (Replied and Affiliate link live stay as
they are) and sets the follow-up to two weeks on unless you set a later
one. Change the status by hand when they reply.

**Ask every shop for a link** (the first button at the top of the Shop
outreach list, `/admin/inbox/shopcontact/link-emails/`; `inbox/link_asks.py`):
one relaxed email asking each shop to link to RipRaptor from its own site
(`outreach.link.*` in Site wording; the owner, 28 Nov 2026: "a one button
send thing" with "a really chilled out message could you list us on your
site please"). The page shows how many shops it goes to (on the site, with
products listed and an address saved, not marked Do not email, never asked
before), how many fit within today's limit on the Sending page, and one of
the emails exactly as it goes. One press sends them, one shop every five
seconds in a process of its own (`manage.py send_link_asks`, which takes
`--dry-run`), each recorded as sent, as Send now records it. What does not
fit today waits for a press on another day; no shop is asked twice. A
refused address is skipped and named under Last time.

**Update and badge emails** (the button at the top of the Shop outreach
list, `/admin/inbox/shopcontact/update-emails/`) writes one email to every
shop in one place: what RipRaptor sent them, then the badge. It is the fifth
draft, "Update and offer the badge" (`outreach.update.*`). The page has a card per shop, the ones sending the most shoppers first, each
with its own address box, the email filled in with that shop's figures,
Open in your mail app and Mark as sent. Work down it: a shop marked as sent
drops off the list (Show the ones already sent too brings them back, with the
date). Shops with nothing listed now, switched off, or marked Do not email
are left out, and so are eBay and Amazon. A shop we sent no shoppers is not
told nought: its email leaves out the shoppers sentence and the line naming
the products clicked most, and a shop whose shoppers all came before the
last 30 days is given the 3 months alone. The page takes the same few
queries however many shops there are (`outreach.bulk_figures`). Nothing is
sent from the site.

**Find the missing addresses** (a button at the top of that page, or
`python manage.py find_shop_emails`) fills the address boxes for you
(`inbox/shop_emails.py`). It reads each shop's home page and, if that has no
address, the contact page it links to (or the usual `/pages/contact`,
`/contact`), four pages at most, the way a visitor would: through the same
reader as the Claude judge (`catalogue/shop_pages.py`), so the shop's
robots.txt is obeyed, only the shop's own site is followed, it asks one
request at a time at the shop's own pace, and never while the shop is being
read, paused, switched off or waiting after errors, or while Pause all is on.
It keeps only a business address on the shop's own site (info, hello,
contact, sales, support, orders and similar), with the page it was found on
shown under the box ("Found automatically on ... Check it looks right before
you send"). A Gmail or other free-mail address, one that looks like a
person's and another site's address are never kept: the card says which was
seen ("Looked 3 Nov and found none: only a free-mail address is on its
pages. Add it by hand."). It never replaces an address you typed, and an
address typed over a found one clears where it was found. A shop looked at
is left alone for 30 days whether or not an address was found (`--force`
looks again, `--dry-run` shows what would be kept and keeps nothing,
`--shop slug` does one shop). It takes a few minutes for every shop; the
page says how far it has got while it runs. A shop's address can still be
typed in or changed by hand, and Their website opens the shop's own site.

The wording is in Site wording under Shop outreach emails
(`outreach.*`). It is written the way you would write to a shop owner, in
your own voice: "Hi all at Shop", a short intro, one point, no list of
statistics and no subject line carrying a number (so a shop we sent none is
never told "0 shoppers"). Every draft that offers the badge says it is
completely up to the shop and their listing stays the same either way, so it
is never a condition. Every draft ends with the shared sign-off ("Thanks, Ben
Dimond, RipRaptor") and a plain line saying to reply to say no more ("If
you'd rather I didn't email again, just reply and say so, and I won't"), which
UK rules expect for sole traders. Wording you have edited yourself in Site
wording is never replaced when the defaults change; untick "use this wording"
on an entry to go back to the default. When a shop
asks, set it to Do not email: the page then shows no drafts and Mark as
sent records nothing. Rows cannot be deleted, so that answer is kept.
Only a business address is stored, typed by you or found on the shop's own site (Update and badge emails, below), and only to write to them.

## The site test of 15 Dec 2026: what each answer rests on now

The tester's list of wrong or unexplained answers, and where each is settled
(tests in `web/tests_money_right.py`, `web/tests_search_console.py`,
`web/tests_shopping.py`, `web/tests_askrip.py`, `catalogue/tests_amazon.py`).

- **"Checked every hour" is not claimed.** Shops are read on a timetable
  (Crawler settings), a busy one hourly and a quiet one less often, so public
  wording says "checked through the day" and every price still carries its own
  time. The About picture `web/static/about/hiw-5-checked-every-hour.svg`
  says the same (its file name is kept: it is an address).
- **A guide's price card and the product's page.** The card leaves eBay and
  Amazon out and now says so ("Cheapest delivered today at a UK shop", "In
  stock at 2 UK shops, not counting eBay or Amazon"), where the product's page
  counts them. The two figures differ on purpose.
- **Amazon by invitation** is a row in the price list in sight
  (`product_detail` `invited`), not folded under "Show N retailers without a
  current price", so "in the list below" is true.
- **Ask Rip and "the cheapest shop that is not eBay".** `askrip.facts` gives
  `cheapest_uk_shop_not_ebay` (shop, delivered total, stock, when checked)
  outright, and his instructions say to answer from it.
- **Sold out everywhere.** The time shown is the latest good read of a shop
  that lists the product (`Retailer.last_ok_at`): a listing a shop dropped
  keeps the day it went, and the page said "Last checked 23 Nov" of shops read
  that morning. A search of Amazon or eBay is a quiet button with a note that
  we do not check their prices; only an Amazon offer we hold a price for is a
  filled one.
- **A product address that no longer exists** still goes for good to the
  closest page (Search engines, below), and where that is only a kind's, a
  game's or the Games page the address ends `#moved` (`old_addresses.MOVED`).
  `base.html` holds one line, "That product's page is no longer here. This is
  the closest page we have.", shown by the address alone (`:target`): no
  script, no cookie, and a crawler never sees a fragment.
- **A search sent empty** lists every product as before and says why
  (`browse.all.nothing_typed`).
- **Remove on the Watchlist can be undone.** `list_remove` goes back to
  `/watchlist/?p=<product>&removed=1&qty=<n>&was=<price>`, which shows the
  product once more with **Put it back**: the quantity and the price it was
  saved at return with it. Nothing is stored for it.
- **Best match** (`ordering.best_match_lead`): an exact name, then in stock,
  then **a UK shop's stock before a product only marketplace sellers have**,
  then English, then **one of a product before several sold as one** ("x6", a
  case), then how well the words fit.
- **A link's heading clears whatever is stuck to the top** (`:target` scroll
  margin, with `--sticky-top` from `tokens.css`).

The smaller faults of the same test (16 Dec 2026):

- **Escape in a search box** closes the suggestions and keeps what was typed;
  pressed again it clears the box and opens nothing (`site.js`). A request for
  words since typed over is dropped (`AbortController`) and the list still
  showing is held to the words now in the box.
- **The games bar follows the list.** The search box and games (the dock) sit
  outside the part `browse.js` swaps when a filter changes, so the game marked,
  the game the box searches in and its hint are set from the fetched page
  (`dock()`): Clear filters no longer leaves a game marked beside All.
- **An empty filtered list names its filters**: "Nothing matches these
  filters: Pokémon, Elite Trainer Box, Under £10, In stock."
- **Ask Rip beside the page**: his questions are moved over the box in the
  page itself (`ask-input.js` `placeQuestions`), so Tab reaches them in the
  order they are seen; in a phone's popup they go back under it.
- **Free delivery lines.** An order of the amount itself is free
  (`Retailer.delivery_for`), so wording says "on orders of £30.00 or more". A
  price within £10 of that amount, with delivery charged, says how much more to
  spend (`Listing.free_delivery_gap`, `product.compare.free_nudge`), and Rip is
  given the gap rather than working it out. A feed's delivery charge under 50p
  is a placeholder and the shop's own rule is used (`importers.stated_delivery`).
- **Counts carry their commas** everywhere (`ripraptor.counted`, a filter and
  inside `copy_count`). **A page number past the end** is sent on to the last
  page, so the address names the page shown. **The last posting day** is
  written with ordinary spaces.
- **Fair-Price Index.** A month whose daily records began after its first day
  says at the top how many days its figures rest on (`reports.sample_days`,
  `facts["days"]`), and the cheapest-by-kind table says it is the lowest price
  of each kind, not the furthest under its RRP.
- **Drops and Coming soon.** A set with no date is "Date not announced yet"
  only while a shop takes pre-orders and none was ever seen selling it: a day's
  stock record with a shop in stock, or a restock, means it is out
  (`drops.sold_before`, `drops.undated_preorders`).
- **Weekly wrap.** A count that reached the most a wrap counts reads "over
  1,000", and a wrap not published on a Monday (the first, on a Tuesday) says
  so in the list.
- **Price history.** Links under the chart show 30 days, 90 days or everything
  on record (`?history=30`, `=all`; the server draws it, so they work without
  script). The axis has a middle date, a pointer over the chart reads the day
  and its price (`product.js`), and "Show these prices as a table" lists every
  day the price changed, for a keyboard, a screen reader and exact figures.
- **Deals.** Each list says what its saving is against. "Biggest savings by
  game" links to each game's own list, biggest saving first, where the type,
  price and order can be chosen, and to every game with the filters. Each
  saving row gives its game, type, language and when it was checked; only the
  first three have a filled Buy now. Black Friday's link is at the top only in
  its season and at the foot otherwise. A restock the shop has sold out of
  again is kept for a day (`pricing.SOLD_AGAIN_KEPT`), 15 a day at most.

Speed, from the same test (fixed 16 Dec 2026; the test: "TTFB measured 0.72 to 0.80 seconds
homepage, deals, search ... cache public pages safely, prices still fresh,
explain cache strategy"):

- **What is kept, and for how long** (`web/pagecache.py`). A page that is
  the same for every visitor is built once and the copy served to the next
  visitor:

  | Page | Kept for |
  |---|---|
  | A game's, a set's and a price list's pages, Games, Drops, the weekly pages, Black Friday, the gift lists | `RIPRAPTOR_PAGE_CACHE_SECONDS` (10 minutes) |
  | The home page and Deals, which put a price beside a Buy button | `pagecache.MONEY_SECONDS` (2 minutes) |
  | A search's page, since 21 Dec 2026 (each visitor of the copy is still counted once) | `RIPRAPTOR_PAGE_CACHE_SECONDS` |
  | A product's page, the watchlist, Rip's own lists, every form, any page that sets a cookie | never |

  The reader builds each game's page, Games and Drops ahead of a visit
  (`pagecache.site_paths`, `web.warming`), and since 19 Dec 2026 each game's
  All products page and its pages of one kind (`pagecache.type_paths`,
  Snappier browsing below); the home page and Deals were thought to build
  in a twentieth of a second from the kept lists and were not warmed until
  21 Dec 2026, when the live server showed them taking 0.4 to 1.1 seconds
  (Nobody waits for a page, above). A
  copy is thrown away when the owner changes something in Admin
  (`listcache.mark_stale(hard=True)`), and a staff preview (`?look=`,
  `?theme=`) is never kept. On the large test copy the second ask of each
  page takes 2 to 5 ms (the first: home 1.0 s cold, Deals 44 ms, Games
  259 ms, Drops 3.9 s).
- **The browser's minute.** Every page served through that cache says
  `Cache-Control: private, max-age=60` (`RIPRAPTOR_BROWSER_CACHE_SECONDS`),
  so going back to the home page or a list within a minute asks the server
  nothing. `private`: only the visitor's own browser, never a proxy between.
  Before this no public page said anything, so each was fetched again on
  every visit; only the visitor check says `no-store`, and still does. A
  page view answered by the browser is not counted in Insights.
- **Search was not shared** until 21 Dec 2026, because each search is
  counted once its page is shown (`insights.hold_search`), and a shared copy
  would lose the count; a kept search page now gives each visitor a token of
  their own (`pagecache.own_search`). Its own cost fell first: "did anything match" is asked once and kept,
  and that and the list's count are asked bare (`views.bare`), where each
  worked out every figure of every match first. A broad word ("booster",
  4,504 matches on the large test copy): 1,185 ms to 798 ms.
- **A second change of order no longer waits.** `tabs.js` fetched the other
  tabs' lists in the background after every change; a second choice queued
  behind them, so the menu said one order and the list another for seconds
  ("sort state race ... label mismatch Lowest price vs Cheapest per card").
  A new choice now stops those fetches at once (`ripraptor:loading`), and
  the label of what is chosen dims with the list until the new one lands.
- **Prices on the first laptop screen.** On a desktop list the labels of
  step two and step three sit beside their rows (`--desk-step`), a tab's
  count beside its name, and the status line at the end of the trail's
  line. The three steps stay, in their order. The first row's prices moved
  up 97px: on a 1280 by 900 screen they are in view (866px down, where they
  were at 963px). A shorter screen still has to scroll; folding the steps
  or slimming the header would fix that and is the owner's call.
- **Pictures.** Every picture already had `srcset` and `sizes`
  (`catalogue/images.py`), with the shop's CDN choosing WebP or AVIF. Two
  slots told the browser the wrong size: the product page's main picture
  said 33rem while a wide screen draws it at 37rem since the golden split
  (a 540 copy stretched to 591px, the "soft" hero), and the desktop grid
  card still said the taller well's 12rem. They now say 37rem from 80rem
  wide and 6rem. The hero is never cropped: it is fitted whole
  (`object-fit: contain`).

Security checks from the same test:

- **Links out.** `web/tests_links.py` renders the pages and fails if a
  `/go/` link lacks `rel="sponsored nofollow noopener"`, a link that opens
  a new tab lacks `noopener`, or a share link lacks `noopener noreferrer`
  (three share links gained `noreferrer`).
- **Alert limits.** Every alert is double opt-in and limited on the server.
  Stock alerts gained a limit per connection, 20 asks an hour whoever they
  name (`alerts.ASKS_PER_ADDRESS_HOUR`), beside the 10 confirmation emails
  a day and 30 alerts an address may have; search and drop alerts allow 10
  asks an hour per connection; referrals 10 an hour and 30 a day per
  network, 3 confirmation emails a day per address and 300 emails an hour
  in all.

Design, from the same test:

- **Contrast, measured.** Every colour words are written in was measured
  against every ground it sits on (`web/tests_dark_mode.py` now holds the
  light look to 4.5:1 as it held the dark). Five pairs fell short and each
  colour was darkened a shade, hue unchanged: orange words (`#c2410c`, were
  4.4:1 on the graphite panel and 4.3:1 on the soft orange), the meta grey
  (`#626a79`, 4.46:1 on the slate blue panel), Out of stock (`#676e7b`,
  3.9:1 on white) and Pre-order (`#a35600`, 4.3:1 on the panel). A price
  struck through is in the stronger grey. Prices already used tabular
  figures. White words on the main Buy button's orange (`--color-buy`,
  `#ff6c36`, the owner's colour of 9 Dec) measured 2.8:1, under the 3:1
  large words need; asked, the owner chose the other buttons' darker
  orange (`#e5470e`, 4:1) for it.
- **The picture well by night** is a shade softer (`#d6d9e0`, was
  `#e6e8ee`): the product page's well is the largest light thing on a dark
  page ("reduce white image slab glare in dark mode").
- **Guides.** The Guides page lays its tiles in as many columns as fit
  (`--guide-tile`), each with its reading time and the day it was last
  checked, where one narrow column left half a laptop empty. In a guide
  the contents take two columns from a tablet up and Ask Rip's card comes
  after the first answer, so the first answer starts on the first screen;
  from 80rem with Ask Rip's column closed the contents are a rail beside
  the guide that stays in view (`--guide-rail`).
- **The commission line beside the buttons.** Deals carries "Affiliate
  links. Prices can change before you pay." with the Terms link under its
  savings, as a product's page does under its prices; it was only in the
  footer there.
- **The shops' table beside Ask Rip.** On a 1280px laptop with Ask Rip's
  column open the price table's seven columns needed more room than the
  page had, so each row ran past the table's edge and its Buy button was
  cut off (found while checking the Buy colour, 16 Dec 2026). The columns'
  least widths are tokens now (`--offer-shop`, `--offer-figure`,
  `--offer-total`, `--offer-action`) and a test adds them up against the
  page beside Ask Rip; measured in a browser from 320px to 1920px, nothing
  passes the table's edge.
- Left as they are, each the owner's design or decision: the three steps
  on a desktop list (made more compact, above), the product page's price
  box (9 Dec), the header's two rows, the footer, the partner card, Ask
  Rip open beside the page, and one shape of card for every page.

A shop's price options (16 Dec 2026). The owner found a set page listing
"Booster Bundle (Standard price)", "30th Anniversary Elite Trainer Box
(Standard price)" and two more, each from one shop beside the same product at
16 shops: "Stop this happening". The shop's Shopify pages offer a price
option, and a variant's name is put after the product's, so no product
matched and each became a page of its own.

- **"Standard price", "Regular price", "RRP", "Non-member price"** name the
  price everyone pays: the variant is the page's own product and its label
  is never added to the name (`classify.standard_price_label`).
- **"Member price", "VIP price", "Club price", "Trade price"** are prices
  only some customers can pay: never listed, and a listing made from one
  before goes at the end of the shop's next read
  (`classify.restricted_price_label`).
- **"30th Anniversary"** reads as Pokémon's 30th Celebration when names are
  matched (`matching.ABBREVIATIONS`).
- **The pages already made** are put right by the hourly tidy: the option
  comes off the name (`matching.DEFAULT_VARIANT`), and the product the
  shop's name now matches for sure, with the set it was filed under tried in
  front, takes its listing, price history and address, listed on Things to
  check with Undo (`tidy_catalogue.meant`). One with no sure match is renamed
  and left to the duplicates list.

The live check of 16 Dec 2026 (evening). What each failed or partial item
rests on now:

- **A price far above its kind's band.** A booster box, ETB, bundle, deck,
  tin or pack priced more than six times what that kind usually costs (the
  band's 90th percentile) is several sold as one, such as a case, and is
  kept out of the comparison (`sanity.BAND_EXCLUDE_HIGH`), its row saying
  "Not counted: priced like several of these, not one." A dear collection
  box is only ever marked doubtful: there is no one usual price for those.
- **The cheapest in a category's answer** must be believable per pack as
  well (a box's delivered price over its packs, against the game's booster
  pack band) and filed under a set when one is (`hubs.believable_cheapest`).
- **Ask Rip asked to leave eBay out** cannot narrow a list by shop, so the
  list says so: it includes eBay and Amazon sellers, and each product's page
  names its cheapest UK shop that is not eBay.
- **HEAD requests.** Every public page (home, lists, products, guides,
  terms, `/.well-known/security.txt`, `robots.txt` and the rest) answers a
  HEAD as it answers a GET, and a kept page serves its copy to either
  (`@require_safe`, `web.pagecache`). Links that do something (an email's
  confirm or stop link) still take a GET only. The `no-store` a tester saw
  is the visitor check's own page, sent to a first visit from abroad.
- **Deals: Back in stock** shows its newest two days open and folds the rest
  of the week behind one button, with the week's total under the heading.
- **Black Friday out of season.** The addresses stay all year, but outside
  the season (two weeks before Black Friday to Cyber Monday) they list no
  deals, say when the next one is and lead to the Deals page. A game's
  Black Friday page then asks not to be indexed and leaves the sitemap; the
  hub stays indexed.
- **Drops: Date not announced** leaves out sports cards' sets (named by
  season, never announced with a day), a set a shop's listing has been sold
  from before (it sold out or came back), one a shop published more than a
  year ago, and one whose products' names give only past years
  (`drops.long_out`). The Coming soon rows follow the same rules.
- **A price limit Rip set** (`?max=`) stays when a switch is flicked.
- **A thin price history** (under 14 days, or a quarter of its days with
  no price) says under the chart how many days it rests on.
- **Small orange words** use the readable orange: the answer cards' type
  link was the bright brand orange at 3.1:1 on white. Every orange text on
  the home, Deals, Drops, game, product, Black Friday and Terms pages was
  measured in a browser, light and dark, at 409px and 1280px: the rest pass
  (the navy Christmas header's links are 6.1:1).
- Checked, no change: the Deals heading is hidden on purpose (the owner's
  design) and the first line clears the header at every width.

## Watchlist

The Watchlist and the shopping list are one list since 9 December 2026
(`web/shopping.py`, `/watchlist/`, `web:watchlist`; the owner: "Watchlist
and shopping list should be combined"). Every product page, card and row
has one **Save** button; the old `/shopping-list/` address sends people to
`/watchlist/` for good (301, keeping `?way=fewest`).

The list is a cookie of ours (`rr_list`: each product's address, how many
and the price it was saved at in pence, as `slug~2@4599`, HttpOnly, 90 days,
up to 40 products and about 3.8 KB, 1 to 24 of each; older cookies without
quantities or prices still read), so the page and its plan work with
JavaScript off. A second cookie, `rr_list_n`, holds only how many products,
so the header's Watchlist link can show "Watchlist (3)" from script on pages
cached for everyone.

- **Save.** Without JavaScript the Save link opens `/watchlist/?p=slug`,
  which shows that product under "Not on your watchlist yet" with a Save
  button (a form to `/watchlist/save-all/`). With JavaScript, `watch.js`
  posts to `/watchlist/save/<slug>/` or `/watchlist/unsave/<slug>/` and
  the button changes in place. The saved price is the product's cheapest
  delivered price at that moment, worked out by the server, never taken
  from the page. Save is sent from pages kept in the shared cache, which
  cannot carry a form token, so these endpoints (and Clear) instead refuse
  any request that does not come from the site itself (`Sec-Fetch-Site`,
  else `Origin`, else `Referer`).
- **The copy in the browser.** `watch.js` keeps the saved products in
  localStorage (`ripraptor.saved`) as well, so a Save button on a cached
  page shows whether it is saved, and the swipe page, Recently viewed and
  the home page's interests can read them. The server's list is the one
  that counts: the copy follows each answer and the watchlist page
  (`data-list-slugs`). A watchlist kept only in the browser before
  9 December 2026 is moved onto the cookie once, with its saved prices
  (`ripraptor.saved.moved` marks it done).
- **The page.** A shared link's products not on the list yet come first,
  with Save these. Then the cheapest way to buy everything saved, delivery
  included, against buying each product on its own at its page's cheapest
  delivered price, and the saving in green when there is one. Each row has
  its price in that plan, "Saved at £X" in green when cheaper now and red
  when dearer (against its cheapest delivered price alone), Buy, a number
  box with Update (`/shopping-list/quantity/<slug>/`) and Remove. Products
  nobody has are listed under Waiting for stock. Then a link holding the
  list (`/watchlist/?p=slug,slug`) to share it or open it on another
  device; opening it never changes the visitor's own list. Then Clear.
- The swipe page saves to the same list (`window.ripWatch` in `watch.js`),
  and Rip's list builder (Find with Rip) adds its products with their
  quantities (`/shopping-list/add-many/`).
- Each shop's delivery is charged once on the whole order under its own
  rules: free over its threshold, otherwise its standard charge
  (`Retailer.delivery_for` on the order's total). A shop with no standard
  charge but a known charge on every item is counted at the sum of those
  charges, never less than it will ask.
- eBay and Amazon offers are each their own order. Only in-stock offers
  count, or pre-orders for a product nobody has in stock; doubtful prices
  are left out.
- An offer whose delivery is unknown is used only when nothing else has the
  product; the total then says delivery at that shop is extra, and no
  saving is claimed.
- Every plan is tried for a short list (up to 6,000 combinations); a longer
  one is searched by moving products between shops until nothing is cheaper.
- Quantities: a shop's delivery is worked out on the whole order's value,
  so two of something can reach free delivery; an eBay or Amazon offer's
  delivery is counted once for each one bought, never less than it can
  ask. Bought separately is each product alone in the quantity wanted. With
  more than one of something the page says shops do not say how many they
  have.
- Fewest shops (`shopping.fewest`): next to the cheapest way, when it takes
  more than one shop, the way with the fewest shops: all from one shop when
  one has everything (the cheapest such), otherwise shops are taken most
  products first and the cheapest plan among them is found. Both show as two
  cards with their totals and how much more the fewer shops cost;
  `?way=fewest` lists that way's orders (plain links, no script). The cheapest
  way is never dearer than the fewest shops way: the search is given every
  shop that sells more than one of the products (`shared_sellers`), not only
  each product's eight cheapest, and the fewest way itself is tried as a
  starting point (the owner's test, 15 Dec 2026: "Cheapest £106.92, Fewest
  shops £101.46 ... shows £-5.46 more").
- Old product addresses resolve through `ProductAlias`, and Save and Remove
  treat a product saved by its old address as the same product.
- Buy links go through `/go/` with the button "watchlist", so the Shop
  performance report and Insights count them, and each product on the list
  is counted as a "watchlist row" page view by slug, so the stock watcher
  can put watched products first. The page is private, `no-store`,
  `noindex` and disallowed in robots.txt (as `/shopping-list/` still is).
  The same queries however long the list.

### Alert me (search alerts)

Below the list, while email is set up, the watchlist page has an Alert me
form: a game (required), and optionally a product type, a language
(English is suggested) and the most the visitor will pay delivered
(£0.50 to £5,000, "£4.50" and "4.5" both read), plus an email address. It
reads the alert back in plain English, for example "English Pokémon
booster packs up to £5.00 delivered, in stock". It posts to
`/watchlist/alert/` (`web:search_alert_ask`). Without JavaScript a good
request goes back to the watchlist page, which says
"Check your inbox" with the alert read back; a mistake shows the page
again at `/watchlist/alert/#alert` with the field marked and in view. With JavaScript (`web/static/js/search-alert.js`)
the form is sent in place and the answer replaces it. Search, game and set
pages with a game chosen link to it ("Email me when products like these
are in stock"), filled in with their game, type, language and price band
(the band's top as the price). The alert can be wider than the list (it
has no set or search words), so the link does not promise these exact
products; with no language filter it passes `lang=` so the form keeps Any
language.

It works like the drop reminders (`catalogue/search_alerts.py`, models
`SearchAlert` and `SearchAlertSent`): nothing is sent until the confirm
link (`/alerts/confirm/search/<token>/`) is pressed, every email has a
stop link ("Stop this alert", `/alerts/stop/search/<token>/`, also the
List-Unsubscribe header) that deletes that alert at once (the address goes
with it unless another alert uses it, and the emails and stop page say
so), unconfirmed alerts go after a
week and confirmed ones six months after they were confirmed. The answer
is the same "Check your inbox" whether the address is new, already has
the alert or is at its limit; an address can have 10 confirmed alerts
(checked again when a confirm link is pressed, so requests made over
several days cannot pass it) and
is sent at most 3 confirmations a day, and one connection can ask 10
times an hour, counted under one-way hashes in the cache. The honeypot
field and CSRF token are as on the other forms.

`send_search_alerts` runs from cron every 15 minutes (4 past, its own
lock). A product matches when it is active, of the alert's game, type and
language (the browse filter's language rules), and a shop on the site, not
eBay or Amazon, has it in stock now at a current, counted price (the same
listings as the site's main price, as the back-in-stock alerts count
them). With a price, the cheapest known delivered price at such a shop
must be at or under it: a shop whose delivery charge is unknown cannot
prove that. Alerts with the same game, type and language share one
query. Each alert gets one email per run with its new matches, up to six,
cheapest first, and "And N more" linking to the in-stock list on the site
cheapest first. A product is emailed again only once it stopped matching
(sold out or over the price) and came back, and not within 7 days of the
last time. Stopped matching needs a current shop listing that says so: a
product whose listings only went unchecked (a shop's reader failing) is
not sent again when they are read again. Each email is claimed before it is sent and handed back if the
send fails, so two runs at once never send it twice.

The emails never name a shop: no shop name, no shop or `/go/` link, in
the subject, preview line, text or HTML. Each product links to its page
on RipRaptor ("See prices") with its delivered price and when it was
checked. Its picture is shown only when it is stored on RipRaptor
(`Product.image`, uploaded in admin) and its file name names no shop. A
shop's picture is never used, even on a shared CDN: Shopify folders and
BigCommerce store ids belong to one shop each, so the address gives the
shop away. Feed pictures are not stored here yet, so for now emails carry
no product pictures. Search alerts are listed read only in admin with what
each was sent. On the 20 Oct 2026 snapshot (after `set_languages`, prices
moved forward to be current) English Pokémon booster packs up to £5
matched 1 product of 87 English packs in stock at a shop (87 with no
price), Magic booster boxes up to £120 matched 7 and One Piece booster
boxes up to £80 matched 4; 204 alerts in 110 groups sent 133 emails in
about a second, and a run with nothing new took 0.6s. Alerts send whatever
type a product has, so a wrong type in the catalogue (a binder page
display filed as a booster box) reaches inboxes: fix it in admin.

### Your alerts

One place to see and stop every email alert an address has, with no
account and no password (`catalogue/manage_alerts.py`). While email is set
up, the watchlist page links to it under its title ("See, change or stop
your email alerts") and has a Your alerts box above Alert me: an email
address and "Email me a link". It posts to `/watchlist/manage/`
(`web:manage_ask`); without JavaScript the visitor goes back to the
watchlist page (the saved list kept) at `#manage`, with JavaScript
(`search-alert.js`, the same script as Alert me) the answer replaces the
box. The answer is always "If that address has alerts, we have emailed a
link to manage them": an address with any alert (back in stock, Track
price, a drop reminder or a search alert, confirmed or not) is emailed the
link (`web/templates/web/email/manage_link.*`, subject "Your RipRaptor
alerts"), any other address is sent nothing, and a failed send is logged,
not shown. One connection can ask 10 times an hour ("Too many links were
asked for from here just now") and one address is sent at most 3 links a
day, counted for every address typed, under one-way hashes in the cache
like the other sign-ups. The honeypot field and CSRF token are as on the
other forms.

The link is `/alerts/manage/<token>/` (`web:alerts_manage`): a signed
token (`django.core.signing`) carrying the address, lower-cased. Nothing
new is stored, so a link cannot be cancelled; it expires. One from the box
works for an hour. Every alert email (confirmations, back in stock, under
your price, pre-orders open, drop reminders, search alert emails) carries
one more small link at its foot, "Manage all your alerts", that works for
a week. The two are signed under different salts, so an hour's link is
never read as a week's. The page lists the address's alerts in four
groups: Back in stock (the product, linked), Track price (the product,
"At or under £X" and, once confirmed, "Until <date>": the time chosen or
the six-month limit), Drop reminders (the set, its game and its date as
the drops page words it) and Search alerts (the alert read back as on the
watchlist page, linked to that list). Unconfirmed ones say "Waiting for
you to confirm". Each Track price alert has Change (a native `<details>`,
so it works without JavaScript): a new price, delivered, and how long to
keep looking (1 week, 1 month, 3 months, 6 months), from today. It is
refused, opening again with the reason, for a price the form never takes
or one at or over the cheapest in stock now (the alert would be sent at
once). A change confirms an alert still waiting, since the link was sent
to the address as the confirm link was, and its six months start again
(`manage_alerts.change`). Each row has a Stop button and the top has Stop all:
plain forms that POST to the same address with the CSRF token, delete an
alert only when its address is the link's (whatever id is sent), and
come back with "Alert stopped and deleted." or "All your alerts are
stopped and deleted." An expired or altered link shows "This link has
expired" with the box for a new one. The page is a private link like the
confirm and stop links: no analytics, Awin or AdSense script, the
referrer cut to the site's address, `noindex, nofollow` (meta tag and
`X-Robots-Tag`), `Cache-Control: no-store`, and `/alerts/` is disallowed
in robots.txt. Three queries load every alert, however many there are.

The token is signed, not encrypted: anyone holding a link can read the
address in it, as they can read the page. It travels in the email and in
the page's own address. Caddy and gunicorn as set up in `deploy/` keep no
access log; one turned on would record addresses, these included. The
alert counts (`DailyPageView`, kind "alerts") gain
`manage_asked`, `manage_sent`, `manage_stopped` and `manage_stopped_all`.
The Terms page's data section says the link exists.

## Recent searches and recently viewed

The browser remembers the last 8 searches and the last 12 product pages
it opened (`ripraptor.searches` and `ripraptor.viewed` in localStorage;
`web/static/js/history.js`). Tapping into an empty search box lists the
recent searches in a menu that sits lighter than the page in the dark
theme (`--color-raised`), so it never reads as part of what is under it.
Its top line holds "Clear searches", which forgets them in every search
box on the page, and a cross that closes the menu, as Escape and a tap
outside it do. The home page shows "Pick up where you left off" with
the searches as chips and the viewed products as a row with live prices,
fetched from `/api/recent/?p=slug,slug`, which renders the row for the
slugs it is given. The section stays hidden until there is something to
show, and "Clear history" forgets both. Nothing is sent to or stored on
the server, and nobody is sent back to where they were: the site opens
the same for everyone and the recent things are simply there.

## Picked for you

The first row under the home page's game tiles, for anyone who has viewed,
saved or searched for something. The same script sends the viewed and saved
slugs and up to three recent searches to `/api/picks/?p=slug,slug&s=a|b` as
the page loads, and shows the row it gets back; with nothing known, or with
JavaScript off, the row stays hidden. The server (`catalogue/picks.py`)
ranks up to 8 in-stock products from the same set, or the same game and
kind, never one already viewed or saved: deals first (a confirmed saving of
at least 15% on the next shop, or a verified 30-day low), then the closest match (same set, same language), then the most
widely stocked. It keeps nothing about the visitor, and the request is never
cached.

Each pick has one label saying why it is worth a look, the first of these
that is true (`picks.tag`, `web/templates/web/includes/pick_tag.html`): in
green, price evidence, **Lowest in 30 days** or **Best in 7 days** (our own
daily price record, as on product cards) or **23% under the next shop** (a
saving of 15% or more on a next shop whose price is in line with the
market); in grey, plain facts, **New release** (out in the last 30 days) or
**In stock at 6 shops**. The owner, 30 Oct 2026: "Too good to miss" on
every deal said nothing. The wording is under Home page in Site wording
(`home.picks.*`). The In stock instead rows use the same labels.

**In stock instead** (`picks.instead`). A product page nobody can sell now,
and a released set page with nothing in stock or on pre-order, show up to 4
of the closest products shops do have in stock, right under the buy box or
above the set's list: the same set and language first, then the same set,
then the same game and kind in the same language; among those, deals with
evidence first, then the newest. The same ranking as Picked for you with
closeness put first, so someone hunting a sold-out set has somewhere to go.
A tap in the row counts as `instead` among the Compare taps.

## Google Analytics

Google Analytics 4 (`RIPRAPTOR_GA_ID`) counts visits, pages, searches (the
`q` in search addresses), every press on a link to a shop (an
`affiliate_click` event with `button`, `retailer`, `product`, `game` and
`page_type`) and every press on a Compare prices link (`compare_prices`,
with `button` and `page_type`). Every link to a shop goes through our
`/go/` address, so Analytics cannot see it leave the site as an outbound
click by itself; the event says so instead. To report on its details,
register `button`, `retailer`, `product`, `game` and `page_type` as
event-scoped custom dimensions (Admin, Custom definitions). UK law needs a visitor's permission before analytics cookies are
set, so a small card asks: Allow analytics or No analytics, equally plain.
Until a visitor allows it no Google Analytics script loads and nothing is
stored but the answer, which is kept in the browser (`ripraptor.analytics`)
and asked again after six months. The swipe page fills a phone's screen,
so there the card waits for the next page. Answered as it first comes up,
the page goes back to its top (the owner, 9 Nov 2026: "After you click
accept on the cookies send the page back up to the top again"), where the
home page's hints then show. Analytics cookies at the foot
of the site's pages shows the card again, and an answer given there leaves
the page where it is. No analytics deletes Google's
cookies, and a page whose tag is already running reloads without it, as
do the visitor's other open tabs and a page kept for the Back button.
Google signals and advertising features are off.

Message threads and stock alert links (`/contact/c/`, `/alerts/confirm/`,
`/alerts/stop/`, `/alerts/manage/`, matched by address in `web/context_processors.py` and in
`analytics.js`, so a mistyped one is covered too) are private: no Google
Analytics, Awin or AdSense script loads there, and leaving one passes on
only the site's address as the referrer. Without JavaScript there is no
card and no analytics. The Terms page explains it in its data section
while it is set up.

In Google Analytics, keep data retention at 14 months or less (Admin,
Data retention): the Terms page says Google keeps the detailed records
for at most 14 months. To count clicks to shops as conversions, mark
`affiliate_click` as a key event (Admin, Events).

`python scripts/analytics_check.py` checks all of this in Chromium against
a dev server on port 8000 started with `RIPRAPTOR_GA_ID=G-TEST123` and
demo data. Google is never reached.

## Sports cards by sport

The owner, 30 Nov 2026: "Sport cards need to filter by sport", offering a card
shop's own categories, which the filter uses in its order: Football,
Basketball, Formula 1, American Football, UFC, WWE, Baseball and Other sports.
`catalogue/sports.py` reads the sport from a product's name (`sport_of`,
`SPORT_WORDS`): a name with none of the other sports' words is football, as a
line's set is. It is kept on the product (`Product.sport`, blank for every
other game) on every save, and `refresh_sports` brings every product up to
date whenever the game is looked over (`sports.attach`), so products saved
before the filter, or before a change to the words, are filed within the hour.

The Sports list shows its own filters (`views.sports_filter`,
`web/includes/sports_filter.html`; the owner, 30 Nov 2026: "We need better
filters for sport cards. Could we have icons next to the sports names and
these were easy to miss"):

- **The sports** as the games' own buttons, each with its icon from the
  feed sprite (`rr-sport-<code>`, drawn in the same line style), All sports
  first. On a phone they scroll sideways as the games do; on a desktop screen
  they wrap at their own widths under "Choose a sport".
- **Maker** and **Sold as** as chips, the way a card shop's Manufacturer and
  Product type filters are: who made it (`sports.maker_of`: the brand a name
  gives, else the brand of a line that names it alone, else `OTHER_MAKERS`)
  and what it is sold as (`sports.format_of`, `FORMATS`: Hobby box, Mega box,
  Blaster box, Tin, Starter pack and so on, in the shop's words). Each row
  offers only what the rows before it leave, a row of one is not shown, and a
  new sport leaves the maker and format behind.

All three are kept on the product (`Product.sport`, `maker`,
`sports_format`, blank for every other game) on every save and brought up to
date by `refresh_sports`. A tap narrows the list (`?sport=`, `?maker=`,
`?sold=`), a tap on the chosen one clears it, the types and switches keep
every choice, and the row of sets shows only the chosen sport's lines. One
query, only for the Sports game. The Sports game's own page shows the sports
as links to their lists. A new word goes in `SPORT_WORDS`, `OTHER_MAKERS` or
`FORMATS`.

## Android app on Google Play

The owner, 30 Nov 2026: "Produce the best app experience we can quickly so
we can get on the google play store". The app is RipRaptor itself, opened
full screen from its own icon: a Trusted Web Activity, the kind of app
Google documents for a site in the Play Store. It holds no pages of its own,
so a price is as fresh in the app as on the site and an update to the site
is an update to the app.

**What the site does for it** (`web/android_app.py`). Chrome holds such an
app to three rules and counts a break of any as the app crashing:

- The site must say the app is its own. `/.well-known/assetlinks.json` names
  the package (`RIPRAPTOR_ANDROID_PACKAGE`) with the fingerprints saved in
  **Admin, Android app** (`catalogue.AndroidApp`). Google signs the app on
  Play with its own key, so the fingerprint comes from Play Console (Test and
  release, App integrity, App signing). Paste the fingerprint, or the whole
  JSON Play offers: every fingerprint in it is kept. A fingerprint is public,
  never a secret. Save it before opening the app for the first time.
  **A pasted fingerprint is added to those saved, never put in their place**,
  and each saved one is listed with its own Remove button, the one way it
  goes (the message names it in full, so a slip is put right by adding it
  again). Each copy of the app is signed with its own key: the one from Play
  with Google's, a copy installed from a file (`RipRaptor-test.apk`) with
  the upload key's, so both need saving while both are in use. The owner, 3
  Dec 2026, after Google's was pasted over the test copy's: "the app that I
  currently have is now not full screen anymore", and "whenever I jump in
  and out of it now, it kind of like reloads itself". The site's file named
  Google's alone, so Chrome put its bar on the test copy and, counting the
  failed check as a crash, had it start afresh, launch screen and all, each
  time he came back to it. Nothing on the site reloads a page on return.
- A page must open offline. `/sw.js`, a service worker, keeps a copy of
  `/offline/` and shows it when the network fails.
- No page may answer 404 or 5xx. The service worker hands a 404's own page on
  as found, and shows the offline page for a server error.

The service worker is registered only when the site is opened as an app
(`install.js`: from its home screen icon, or by the Play app, which says so
in the referrer), so a browser tab is exactly as it was. It answers page
loads only, the network first, with navigation preload so it adds no wait,
and keeps nothing but the offline page: no price ever comes from a cache.
Pages the browser fetches ahead of a tap still carry their prefetch header
through it. `/sw.js`, `/offline/` and the asset links file are never behind
the visitor check.

**Push notifications for alerts** (`catalogue/push.py`, `web/push_views.py`;
the owner, 30 Nov 2026: "could it send push notifications for all alerts?",
choosing email and push together). Alerts are kept by email as before. A page
an alert's own emailed link opens (its confirmation, or Your alerts) offers
**Notify this device too**: the browser asks to show notifications and gives
the site a notification address for that device, kept as a
`catalogue.PushDevice` beside the email address whose alerts it hears. When
an alert's email has gone, the same subject and link go to that address's
devices, and a tap opens the page in the app. It works in the app and in any
browser with Web Push; in a browser the service worker is registered when
its owner turns notifications on.

- Only a page opened from a link emailed to an address can add a device to
  it (a signed token, good for an hour), so nobody hears a stranger's alerts.
- A device is forgotten when its owner turns notifications off, when the push
  service says the address is gone, after five sends in a row fail, and when
  its email address has no alert left (`send_stock_alerts` does that). A
  device the browser still holds is added again by itself at the next
  confirmation page, so turning them on is done once. Admin, Notification
  devices lists them.
- Each message is encrypted to the device (RFC 8291) and signed as the
  site's (VAPID, RFC 8292) with a key worked out from `SECRET_KEY`: nothing
  to set up. Changing `SECRET_KEY` means devices are turned on again.
- The server only ever calls a notification address at a push service it
  knows (`push.SERVICES`), over https, since the address comes from a
  visitor's browser.
- It needs the `cryptography` library (`requirements.txt`). Without it no
  page offers notifications and alerts go by email alone.
- The app is built with `enableNotifications` on, so notifications show as
  the app's own. The Terms page says what is kept (`terms.data.push`).

**Admin, Android app** also has the Play listing to copy: the app's name,
short and full description (Site text, Google Play listing), the icon and
the feature graphic (`android/art.py` draws them from the site's own
artwork), the addresses Play asks for, and the steps in order. The privacy
policy is the Terms page's data section (`/terms/#terms-data`), and the Data
safety form's delete data link is its last part, the steps to have data
deleted and what is kept (`/terms/#terms-delete`, `terms.data.delete`). Visits from
the app show under Insights as coming from `com.ripraptor.app`, and count as
Opened from the icon.

**Building the app** (`android/`). `twa-manifest.json` is the whole app: its
package, name, colours (the launch ground, so the icon, the launch screen
and the site's opening are one picture), icons and the four shortcuts a long
press offers (Deals, Drops, Watchlist, Swipe, the same as the site's
manifest). `build.sh` writes Bubblewrap's project for it and builds a signed
`.aab` to upload:

    export ANDROID_HOME=/path/to/android-sdk
    export RIPRAPTOR_KEYSTORE_PASSWORD=... RIPRAPTOR_KEY_PASSWORD=...
    android/build.sh /tmp/ripraptor-app /path/to/ripraptor-upload.keystore

It needs Node, a JDK and the Android SDK (`platforms;android-36`,
`build-tools;35.0.0`). The upload keystore and its password are the
owner's files and are never in the repository (alias `upload`; if they are
lost, Play Console can reset the upload key). The site's changes never need
a new build. Build again when `twa-manifest.json` changes, raising
`appVersionCode` by one each upload, or once a year when Play asks apps to
target the newest Android: raise `BUBBLEWRAP` in `build.sh`. The app asks
for no permissions and sends no notifications. It needs Android 7 or later.

## Add to home screen

`/manifest.webmanifest` is a web app manifest, built by a view so it
carries the site name and the hashed icon addresses, and every page links
it along with an Apple touch icon. A phone can then pin RipRaptor to its
home screen with its own icon and open it without browser chrome, and a
long press on the icon offers Deals, Drops, Watchlist and Swipe. There is
no push. Opened as an app, the site registers a small service worker that
keeps only the offline page (see "Android app on Google Play"); a browser
tab has none.

On a phone, once the visitor has shown interest (saved a product, added
one to the shopping list, asked for an alert or gone to a shop;
`ripraptor.keen`, noted by `site.js`), on a page after that, a small card
offers to add the site to the home screen (`web/static/js/install.js`). A
review, 1 Dec 2026, asked to "delay PWA and referral banners until after a
high-intent action", and the owner agreed. Android
Chrome supplies its install prompt; iPhone Safari has none, so there the
card explains Share, then Add to Home Screen. **Get the app** in the footer
offers the same whenever the site can be added and is not already, on any
screen: on Android and a computer it asks Chrome's install question, on an
iPhone it opens the card with the Share steps. Four events are counted with
no record of who, through `/api/note/`: shown, added, dismissed, and opened
from the icon (once per browser per day). Insights shows them under "Home
screen".

What the browser remembers (`ripraptor.install` in local storage), since
the owner found on 23 Nov 2026 that the site "didn't ask me to install the
app after I had uninstalled it":

- **installed**, once the site is opened from its icon or added. The card
  and the link stay away. On Android, Chrome offers to install only while
  the app is not on the phone, so when it offers again (the app was
  removed) "installed" is forgotten and the card can ask again.
- **not-now and the date**, after Not now or a no to Chrome's question.
  The card waits 30 days before it asks again; the footer link is still
  there.
- Anything else, including the "done" an earlier version kept for every
  answer, counts as no answer yet, so everyone gets one fresh offer.

An iPhone keeps a home screen app's storage apart from Safari's, so Safari
never knows the site was added: there the link stays in the footer and the
card asks again 30 days after Not now.

**The app's opening.** Opened from its icon, the phone first shows its own
launch screen: the raptor on `#14161c`, the site's dark page, from the
manifest's `background_color` and `theme_color` (`LAUNCH_GROUND` in
`web/views.py`, `--launch-ground` in `tokens.css`; a test holds them equal).
The icons it uses (`icon-192.png`, `icon-512.png`) are the raptor in solid
brand orange with no background, so no box shows round him; the home screen
icon itself is the maskable one, unchanged. The launch screen is dark in
either look, because the manifest cannot follow the device.

The site carries on from it with nothing to see (the owner, 23 Nov 2026,
of the first version: "a double splash with a blink and a size jump"):

1. The first page starts as that same colour, with no raptor of its own,
   so when the phone takes its launch screen away only the raptor goes.
   The browser's bar takes the colour too.
2. The page is drawn underneath until it is ready to be seen whole:
   loaded, fonts in, the pictures on screen decoded, then 350ms for the
   phone's launch screen to go (`site.js`).
3. An orange tear runs out from the middle to both edges along a row of
   teeth (340ms), a beat (140ms), then the screen splits along it: the
   top half up, the bottom half down, each carrying its orange edge
   (400ms), over the finished page. The browser's bar gets its own colour
   back as they part.

Each movement is 400ms or less and only transform and opacity change. On
the preview server the page loaded at 0.6s, the tear started at 1.0s and
the page was clear at 1.9s. If the page is not ready after 2.5 seconds it
opens anyway, and if the script never runs at all the halves part by
themselves after 3 seconds (`--launch-most`).

- It plays once a launch, only in the installed app (`display-mode`
  standalone, minimal-ui or fullscreen, or an iPhone's home screen app). A
  visitor in a browser tab never sees it: someone arriving from a search
  wants the price. Never on the swipe page, and nothing at all with reduced
  motion.
- To see it in any browser, add `?intro=1` to an address
  (`ripraptor.com/?intro=1`).
- The pieces: `includes/launch_head.html` (the small script in the head
  that marks `<html>` before the first paint; the launch is remembered for
  the session as `ripraptor.launched`), `includes/launch.html` (the two
  halves and the line, first in the page), `site.css` "The app's opening",
  and `site.js`, which starts it and takes it away after.
- A phone that already has the app picks up the new launch colour and
  icons when Chrome next updates it, which can take a day or so; removing
  the icon and adding it again is immediate.

**A bar across the top of the app** (a cross, the page's title and the
address) is Android Chrome saying the page is outside the installed app. It
is not part of the site and no page can remove it. It shows when a page is
opened from another app (a link tapped in a chat or an email opens in that
app's own browser), or from an installed app whose scope does not cover the
page. The public app covers the whole site. If it ever shows there, remove
the icon and add it again from the home page, which renews what the phone
holds about the app.

## Admin home

The admin home (`web/templates/admin/ripraptor_index.html`; the owner, 18 Nov
2026: "The admin area has grown legs and requires tidying and
categorisation") is laid out in three parts:

- **Needs you** lists only what is waiting, in bold: the background reader
  stopped, new messages, shops asking to be listed, shops to follow up,
  guides due for review, keyrings to post and referrals for review. With
  nothing waiting it says so. It always ends with All messages and Things to
  check.
- **Six groups**, a card each, every page once with a quiet line saying what
  it is for. **Numbers**: Dashboard, Shop clicks timeline, Insights, Who is
  online, Shop performance, What people ask, What Rip couldn't find, Search visibility,
  Download a report. **Catalogue**: Things to check, Catalogue quality,
  Merge two products, Products, Sets, Your data in Excel (owner only).
  **Shops**: Crawl health, Shops, Shop stock, Add shops, Shop delivery, Shops asking to
  be listed, Shop outreach, eBay health, Amazon. **Site**: Site look, Drop
  spotlight, Partners, Seasonal themes, Story deals, Site text, Refer a friend (while it
  runs). **Settings**: Claude, Email sending, Sending shop emails, Visitor
  check. **Guides**: Guides, Fair Price Checker. One column on a phone, two
  on a tablet, three on a computer.
- **Every table**: Django's own list of every table, folded away and opened
  with a tap. Django's Recent actions column is left out, so the groups have
  the page's full width.

A guide editor sees only the Guides group and the Admin app box.

**Shop clicks timeline** (`/admin/clicks/`, `web/click_timeline.py`; the
owner, 18 Nov 2026: "see the click throughs to shops in a visual that
illustrates the shop the product and the time on a timeline"). It covers
Today (from midnight UK time), 7 days or 28 days, and real people's clicks
only (`OutboundClick.objects.people()`, as the dashboard counts them). At the
top is one lane a shop, busiest first, with a dot for each click placed along
the time axis, ringed when Rip had helped that visitor. Each dot links to its
click in the list below, so a tap shows the product with no script. A shop's
name shows only its clicks (`?shop=`). Under the lanes is every click, newest
first and grouped by day: the time, the product's picture and name (linked),
the shop, the game, the page or button it came from, and "after Rip helped".
It draws the newest 5,000 clicks and lists the newest 300, from one query.
Staff only, never for guide editors, never cached or indexed.

## Admin app

The admin is a home screen app of its own, separate from the public one.
`/admin/manifest.webmanifest` (a view, `admin_manifest`) names it "RipRaptor
admin", gives it the raptor on a dark icon (`admin-icon-*.png`) and starts it
on the admin home. Its scope is the whole site, not `/admin/` alone (since 23
Nov 2026): the owner goes from Admin to public pages all day, and outside an
app's scope Android Chrome puts its own bar across the top, which he asked to
lose. An app already on a phone picks the change up by itself within a day or
so of being opened; removing the icon and adding it again from the admin home
is immediate. With both apps on one phone, Android may ask which of the two a
tapped RipRaptor link should open in. A long press on the icon offers four
shortcuts: Things
to check, Messages (unread), Crawl health and Insights. Every admin page,
the login page included, links the manifest through
`templates/admin/base_site.html` (the project templates folder, searched before
the apps so it replaces Django's own). The admin home has an Admin app box
with an Add to home screen button where Chrome offers one, and the steps for
an iPhone; it hides once the app is opened from its icon.

The sign-in renews each time the admin is used (`SESSION_SAVE_EVERY_REQUEST`)
and ends 12 hours after the last use (`SESSION_COOKIE_AGE`; the owner, 16 Dec
2026, after a test of the site asked for a shorter one). So the app asks for
the password and the code again when it has not been opened for half a day.
Public pages never start a session, so this writes nothing for visitors.

## Admin sign-in security

**Two-step login.** Admin and the dashboard take the password and a 6-digit
code from an authenticator app (Google Authenticator, Microsoft
Authenticator or any app that takes a setup key), so a stolen or guessed
password is not enough on its own (`twostep/`). The codes are the standard
kind (RFC 6238, 30 seconds each), worked out with Python's own library: no
package and no paid service.

- *Setting it up.* The first sign-in after this update goes to
  Admin, Two-step login (`/admin/two-step/`). On the phone, tap **Add to
  authenticator app**, or type the key shown into the app; then type the
  app's code. Eight backup codes are shown once: write them down. Each gets
  you in once if the phone is lost.
- *Every staff login* sets it up the same way, a Guide editors login
  included. Until it has, it gets no further than the set-up page, and on
  public pages it is a visitor.
- *Signed in before the update?* That sign-in counts once two-step is set up
  only if it gave a code, so the admin app asks you to sign in again, with
  the code. It then stays signed in while it is used, and for 12 hours after.
- *A new phone:* Two-step login, **Set up a new phone**. The old phone keeps
  working until the new one gives its first code.
- The key shown on the set-up page is kept in that sign-in's session, never on the login's row, and only that
  sign-in can confirm it (`twostep.models.PENDING_KEY`). Another sign-in with the same password gets a key of
  its own that never becomes the login's. **Make new backup codes**
  replaces the old set.
- *Lost phone and no backup codes:* on the server console,
  ```sh
  cd /srv/ripraptor && sudo -u ripraptor bash -c 'set -a; . ./.env; set +a; .venv/bin/python manage.py reset_two_step YOURNAME'
  ```
  The next sign-in takes the password alone and goes straight to setting up
  a new app. A superuser can do the same for another staff login by
  deleting its row under Admin, Two-step logins.
- Each code works once. The secret and the backup codes (kept hashed) are in
  the database, so a backup holds them; the password is still needed.
- `RIPRAPTOR_TWO_STEP=0` switches it off; it is off on a development machine
  (`DJANGO_DEBUG` on) unless set to 1.

**Wrong tries.** Ten wrong sign-ins (password or code) from one address in
15 minutes and that address is turned away for 15 minutes without its
password being checked (`twostep/lockout.py`). A right sign-in clears only the
wrong tries made with its own username, so a guide editor signing in from the same address never lowers the
count against the owner's login. A code is six plain digits 0 to 9; anything else is a wrong try like any
other. It blocks addresses, not usernames, so nobody can lock you out by
typing your name; the address is the one Caddy adds last to
`X-Forwarded-For`.

**HTTPS only.** On the server (`DJANGO_DEBUG=0`) every page tells browsers
to use https for ripraptor.com and every subdomain for a year (HSTS,
`SECURE_HSTS_SECONDS`, `SECURE_HSTS_INCLUDE_SUBDOMAINS`), so nobody between
a visitor and the site can serve a plain http copy first. The header also
says `preload`, so the site can go on the list built into browsers, which
makes even a first visit https: the owner submits ripraptor.com once at
hstspreload.org. Nothing of the site's is served over plain http, on any
subdomain, so there is nothing to lose by it.

**What a page may run.** Every response carries a Content Security Policy
(`ripraptor/csp.py`): only scripts carrying the response's nonce run (a
random token the templates put on every script tag, `csp_nonce`), and the
scripts those load in turn (Awin's tag, Google's); nothing runs from an
inline attribute, no plugins, no `<base>` tricks. Images may come from any
https address (the shops' pictures), styles may be inline, connections go
only to the site itself and, when their ids are set, to Awin and Google.
The admin's policy is the same without `strict-dynamic`, since Django's own
script tags carry no nonce. A page kept whole in the cache
(`web/pagecache.py`) is served with a fresh nonce written in, so no two
responses share one. A script added to a template needs
`nonce="{{ csp_nonce }}"` or the browser refuses it; `web/tests_csp.py`
checks every public page.

**Hacking tools' searches.** Scanners search for markup and code
(`"><svg onload=...>`, `{{7*7}}` and the like) to see whether the site
prints it back as code. It never does: every page prints a search as
plain text. These searches are still recorded but left out of the search
lists on Insights and the dashboard (`PROBE_SEARCH` in
`catalogue/insights.py`), where they pushed out the real ones.

## Feeds

`/feeds/deals.xml` is an RSS feed of restocks, pre-order openings and price drops across the
site, and `/feeds/<game>.xml` (for example `/feeds/pokemon.xml`) the same
for one game. Every page announces them in its head, and the deals page
prints the address, so a feed reader or a Discord feed bot can follow
them. Restocks come from the Restock rows with the shop and the delivered
price. Pre-order openings come from the PreorderOpen rows of the last
seven days ("Pre-orders open: <product>, £x at <shop>", GUID
`preorder-<id>`), marketplaces left out. Price drops come from the daily
lowest prices, which hold a date and no time, so a drop is dated to its
day and a product appears once.
Entries link to the product page. Feeds are built with Django's own
syndication module and cached like the home lists, so a restock recorded
by a check appears on the next request.

**The product file for ChatGPT** (`web/chatgpt_feed.py`):
`/feeds/chatgpt-products.jsonl.gz`, and the same rows at `.jsonl`,
`.csv.gz` and `.csv`. The owner, 3 Dec 2026, with the "Add products to
ChatGPT" screen of ChatGPT's merchant portal: "I need help with this".
OpenAI's own pages said that day that shopping in ChatGPT was live for US
users only and that a standard upload targets the US whatever the file says;
that a file is a seller's own offers, with the registered business named as
the seller; and nothing on whether a price comparison site may list. Told
so, he chose "Upload it now anyway". In the portal it is **Use a hosted
URL**, with the first address; the portal asks for it again at least every
14 days.

The file says only what is true of a site that compares and does not sell:

- A row is a product a UK shop has in stock, or on pre-order, at a delivered
  price that is known and that nothing doubts: the cheapest such offer, in
  stock first. Never eBay's or Amazon's prices. A product with no such
  price or no picture is left out, and a sports product whose name gives no
  maker (the format refuses a made-up brand).
- `price` is that shop's item price and `shipping_price` its UK delivery, in
  pounds ("139.00 GBP"); `seller_name` is the shop (OpenAI puts the
  registered business's name in its place on a standard upload);
  `target_countries` and `store_country` are GB; checkout in ChatGPT is
  never asked for.
- `description` says that RipRaptor is a price comparison site and does not
  sell the product, which shop the price is from, its delivery and when it
  was checked (Site wording, `feeds.chatgpt.*`).
- The fields are OpenAI's format as read on 3 Dec 2026
  (developers.openai.com/commerce/specs/file-upload/products): its eleven
  required ones, then delivery, barcode (only one with a right check digit),
  condition, category and the two eligibility switches. Its pages name no
  file extensions, which is why there are four forms of the one file.
- Built at most once an hour from two queries and kept in the cache. The
  address is public and never behind the visitor check, since OpenAI
  fetches it from abroad. To stop it, remove the feed in the portal.

## Duplicates one shop lists twice

A shop that shows two products under two names usually sells two products,
so the rules never join them. Until 24 Dec 2026 such a pair was also never
sent to Claude nor shown to the owner, and "S&V Destined Rivals Booster Box"
stood beside the main page with the cheaper price. Now, where the two names
agree and every such shop's two prices are near each other
(`checks.listed_twice`, 0.6 to 1.67 times), Claude is asked, with that shop's
title, price and stock for each. Only a sure "same" joins them. The shop's
better listing is the one kept on show (`merge_duplicates.better_of_two`),
and Undo puts both back. A shop that starts to list both while Claude is
being asked stops the join.

What Claude cannot tell is listed under **Claude could not tell** on Things
to check, and a pair it has still to look at is only counted. The page and
Crawl health's log say what was joined by the rules, by Claude and by the
owner, kept apart and left unsure, in the last hour and the last day
(`judge.duplicate_report`).

## Merge two products by their addresses

**Admin, Merge two products** (`/admin/merge/`, `web/merge_box.py`, also
linked under Possible duplicates on Things to check) is for a duplicate
the site's own rules never pair, and for an old address that shows
nothing. An audit on 17 Nov 2026 found "One Piece Heroines Edition Vol.2
Booster Box Extra Booster" beside "EB05 Heroines Edition Vol.2 Booster
Box", one titled from £204.99 and the other from £119.95 for the same
box, and an address Google had shown answering not found while the same
product was live at another; the owner: "Approve, add merge box".

Paste the page to keep and the page to fold into it (a whole link, a path
or the last part of the address). The page shows both side by side: game,
set, kind, language, how many shops list it and have a price now, and the
cheapest delivered price. Nothing changes until the button under them is
tapped.

- Both on the site: merged as Things to check merges
  (`merge_with_undo`), so the shops, prices, price history, alerts and
  clicks move, the old address redirects for good, and it is listed under
  Sorted for you with Undo ("You merged them by address").
- The second page is switched off, or its address is no product at all:
  only the address moves (an old product address to the kept page). A
  switched-off page's shops and prices are left where they are, since a
  page is often switched off because its items are not sealed products.
  Take it back by deleting it under Old product addresses.
- Never: two games, or two languages (an English box is not the Japanese
  one), or keeping a page that is switched off.
- The owner must tick "They are the same product" first when the kinds
  differ, when the site's rules would not merge them (a number, a set code,
  a Collector's Edition), when nothing in the two names points at one
  product, or when a shop lists both.

Staff only, never for editors, never indexed or cached.

## Merged products keep their addresses

`merge_duplicates` (run hourly by `tidy_all`) records every merged
product's old address, and a visit to an old address is sent to the
kept product with a permanent redirect, so links, search results and
watchlists saved in browsers keep working. Old addresses are listed in
admin under "Old product addresses". Listings, price history, restocks,
pre-order openings, clicks, shop pages, linked shop rows and stock alerts
move to the kept product. Every merge it makes is the undoable kind: the
other product is switched off rather than deleted, and each pair is listed
under Sorted for you on Things to check ("The hourly tidy merged them")
with an Undo that brings it back with its listings, history and address. A
pair whose merge anyone undid is never merged by the hourly run again, and
nor is a pair a shop shows both of (two products, to that shop), or whose
merge would take a shop's shown price off the site; those are left for
Things to check. One exception, since 17 Nov 2026 (the owner: "Merge
same-price pairs"): when the names are the same product and every shop
that lists both has them at the same price to the penny, it is one item a
shop lists on two pages, an old address and a new one, and the pair merges
("the shop that lists both has them at the same price"). The owner's
catalogue log showed 65 such pairs, most of them Magic Madhouse with the
same box under "Booster Box" and "Booster Display Box" at one price, one
listing checked days before the other. The page kept is the one holding
that shop's listing still being checked, since a merge leaves a shop's
second listing on the page switched off; when that cannot be arranged (a
group of three or more) the pair waits. A penny's difference, names only
nearly the same (Scarlet ex and Violet ex packs), or two products filed
under two different sets, still waits. No shop's listing is ever deleted.
Lorcana's set numbers: the keys leave them out, since shops add "(Set 9)"
beside a set's name or leave it off, so two names that each give a set
number and give different ones are two products ("Illumineer's Trove Set
7" and "Set 6", one shop's two pages at one price on the owner's log of
17 Nov 2026), for the hourly merge, Things to check and a shop's read. `tidy_catalogue`
merges the same undoable way when it tidies a name onto another product's
("The hourly tidy merged them: with the shop's wording taken off, the two
names are the same"), and never a pair the owner kept apart or whose merge
anyone undid: that product is renamed and left beside its twin. Before 17
Nov 2026 the tidy's merge deleted the product and could not be undone; the
owner chose that pairs the rules are sure of merge by themselves, each
with Undo. A count
with and without its noun ("Display (10 Bundles)" and "Display (10)")
counts as the same name; a name
with nothing but the kind of product left ("Scarlet & Violet Elite Trainer
Box") is never merged. A Simplified Chinese set code counts however a shop
spells it ("csv7C", "csv7 C", "CSV9.5 C", "CBB2 C"), and "Simplified" and
"Vol" never change which product it is ("Gem Pack Vol. 2" and "Gem 2"), so
one Chinese box at two shops is one page. The code itself still counts
("Storming Emergence csm1b" and "csm1c" are two boxes), and so does the
size (slim and jumbo boxes stay apart), except a Gem Pack's code, which
only says its volume again ("Gem Pack Vol. 4 CBB4 C", "Gem Series 4" and
"Gem 4" are one box).

Words shops add or drop at will count for nothing: "Booster Display" (or
"Booster Display Box") for a booster box, but not a display of tins,
bundles, decks or Elite Trainer Boxes; a plural ("Commander Decks", "House
of Horrors"); "II" and "Two" for 2; the game's name in words ("League of
Legends", "Star Wars Unlimited", "Dungeons & Dragons", "Fusion World", "CG");
and language words, since products are only ever merged within one
language. For Pokémon also "Booster Bundle" for the bundle, "High Class"
and a set's "ex" on booster products, "PC" for Pokémon Center, and the
"Mega Evolution" series. Set codes count in one spelling ("OP-09", "OP 09"
and "OP09"; "PRB-01" and "PRB01"; "ME02"; Pokémon's Japanese "M1L", "M2a",
"S6a"). A code drops out of the comparison when other words name the
product ("OP-09 Emperors in the New World" and "Emperors in the New World"),
and stays when nothing else does ("OP-09 Booster Box", "Premium Booster
PRB-01"). Magic's "M20" and "M21" stay codes.

Shop wording that once kept one product on several pages
(`matching.chosen_option`): a shop system's "(Default)" or "Default Title"
goes, and a page that sells several artworks and names the one chosen in
brackets is that one only ("30th Celebration Sylveon / Greninja Ex Tin
(Greninja)" is the Greninja tin; "Paldea Collection Sprigatito / Fuecoco /
Quaxly (Sprigatito)" the Sprigatito one). The hourly tidy applies both to
names already in the catalogue too. For Pokémon, "30th Anniversary" is the
30th Celebration set. A Pokémon name that differs from another in its set
only by "ex" ("30th Celebration Greninja Tin" and "Greninja ex Tin") is
offered as a possible duplicate (the `set_ex` key), for the owner or Claude,
never merged by the rules alone.

Shop notes never name a product (`matching.without_notes`, checked against
the live site on 24 Oct 2026): a purchase limit ("*1pp limit*", "WEBSTORE 1
PER CUSTOMER", "MAX 10 PER CUSTOMER"), a release or restock note ("(Releases
27.03.26)", "February Restock", "Final Drop", "Wave 2"), "(Normal)" beside a
damaged variant, "(1 Box)", and a booster pack's card count ("(12 Cards)";
only a plain booster pack's, so "Mega Pack (18 Cards)" stays apart from its
tin). The hourly tidy takes the notes out of names already shown too.
Lorcana's set number goes ("Fabled (Set 9)", "Fabled (Chapter 9)"), and a
set number is never read as a "box set", so "Fabled Booster Box (Set 9)" is
a booster box. For Yu-Gi-Oh!, the number after "Legendary Duelists" is the
set's code, LED<n> ("Legendary Duelists 9: Duels From the Deep" is LED9), which
Konami's own name leaves out and some shops put in, so a name with it and one
without are one product, and two with different numbers are not (not when a
pack count follows: "Legendary Duelists 3x Booster Packs"); this joined a
booster pack that sat on two pages on 3 Nov 2026. For Pokémon,
"Mega Evolution 2 Phantasmal Flames" is ME02
(not when a pack count follows: "Mega Evolution 2 Pack Blister"), a
"Checklane Blister" is a "Checklane", a "3 Pack Blister" a "Triple Blister",
a "Booster Pack Bundle" the Booster Bundle, whose six packs are what it
holds; "Full Booster Box" is the booster box, and "Centre" is "Center"
everywhere.

The hourly merge only joins names whose numbers agree. A volume or set
number is never read as a pack count ("Gem Pack Vol 4 Booster Pack" and
"Vol 6" are two products; the pack counts on product pages read the same
way since 10 Nov 2026, when "Gem Vol 7 ... Booster Pack" showed "7 packs":
a number after Vol, Volume, Series, Season, Wave, Part, Chapter, No. or #
is never a count, `contents.NAMES_RELEASE`), and two names with different numbers ("Mystery
Bundle 5 Sealed Booster Packs" and "10"), different booster kinds ("Set
Booster Box" and "Booster Box"), different set codes ("M1L" and "M1S"),
series ("Scarlet & Violet Base Set" and "Mega Evolution Base Set") or a word
the hourly tidy reads as another product on one side only ("Collector's
Edition", "Case", "Damaged") are left apart, with a "left:" line in the
command's output, and so is a pair the
owner said are not the same (Not the same on Things to check, or Not the
same as in his spreadsheet). What a box holds ("Booster Box (36 Packs)",
"Booster Box (36)", but not a half box's "(18)") and series or set codes
("SV8.5", "OP-10") do not count as numbers. Of a group, the product kept is
the one with most shops, then the one whose name says its language in words
("Gem 4 Simplified Chinese Booster Box" rather than "Gem Pack Vol. 4
Booster Box"), then one with a picture, then the shortest name.

```sh
python manage.py merge_duplicates --loose --dry-run
```

also ignores filler words ("Exclusive", "English", "TCG") and, for
Pokémon, series names, so "Pitch Black Pokémon Center Elite Trainer Box
(Exclusive)" meets "Mega Evolution Pitch Black Pokemon Center Elite Trainer
Box". For Pokémon it also pairs a Chinese box with the same box named
without its code, a box called only "Chinese" with the Simplified one, and
two boxes of one code and size whose shops translate the set name
differently ("Pursue Glory Together" and "Chasing Glory Together csv10").
Things to check shows these pairs, and more (see "Possible duplicates"),
for a yes or no. It never runs on its own: read the dry run, and run it without
`--dry-run` only when every group is right.

A merge made from the owner's spreadsheet (Same as product id, see "Your
data in Excel") is the undoable kind: the other product is switched off
rather than deleted, its address redirects the same way, and it is listed
under Sorted for you on Things to check with an Undo that brings it back.

## Visitor check (a first visit from abroad)

The crawler of 5 to 7 November 2026 rented ordinary home connections in
about fifty countries, opened one page from each address and called itself
Chrome, so a limit per address never tripped and robots.txt was ignored.
What it cannot avoid is that each new address has to show a page before it
can read one. So, the way the free tool Anubis does it (`web/botcheck.py`,
from 9 Nov 2026):

- A visitor from outside the countries in **Admin, Visitor check** (the UK
  and Ireland to start with) who has no pass for their address gets a short
  page first with one line, "Checking to make sure you are a human 😊".
  The browser works out a small sum
  (a SHA-256 hash with four leading zeros, `web/static/js/botcheck.js`) and
  sends the answer to `/check/`. A right answer, from the same address,
  within ten minutes, earns the pass and goes on to the page asked for. A
  wrong, late or altered one is sent back to be checked again.
- The pass is the `rr_ok` cookie: signed, `HttpOnly`, `SameSite=Lax`, good
  for 7 days, and bound to the address (the whole IPv4 address, or the /64
  network of an IPv6 one, which a phone keeps while the end of its address
  changes). It holds nothing about the person. A person pays about a second
  once a week; a crawler on a new address every page pays every page, and
  one that runs no scripts never gets a page.
- Never checked: visitors from the countries named, a visitor whose country
  cannot be told (no `RIPRAPTOR_GEOIP_DB`, a local address), so the check
  fails open; staff who passed two-step sign-in; anything but GET and HEAD;
  `/static/`, `/media/`, `/admin/`, `/dashboard/`, `/feeds/`,
  `/.well-known/`, `/check/`, robots.txt, the sitemaps, llms.txt, the
  favicon, the manifest and any `.txt` file at the top (the IndexNow key).
- Search engines pass when their address proves who they are: Googlebot
  and Google's other crawlers, Bingbot and Applebot by a reverse lookup
  ending in their own names (`.googlebot.com`, `.google.com`,
  `.search.msn.com`, `.applebot.apple.com`) that looks up back to the same
  address, IPv4 or IPv6. A plain Google Cloud address
  (`.googleusercontent.com`) can be rented by anyone, so it proves only
  Google's site verification and its page speed tests, never Googlebot.
  The answer is kept for a day. A lookup with no answer in 2 seconds, or
  one the name server fails, is asked again ten minutes later, so no page
  waits on DNS. A lookup that never started, waiting behind others that hang, is not held against its
  address, and an answer that comes late is still kept; at most eight lookups wait or run in each web worker
  (`botcheck.MAX_PENDING`), and past that nothing more is asked or remembered. Until then a visitor naming one of these search engines is
  neither let in nor shown the check: it is asked to come back (**503**
  with `Retry-After`, plain text, never marked noindex), which a search
  engine treats as a blip. Before 17 Nov 2026 it was shown the check page,
  which is marked noindex, and a noindex page shown to Google on a real
  address can drop that page from its index; an audit found no sign this
  had happened (2 pages excluded by noindex in Search Console) and the
  owner approved closing the gap. An address with no name at all is an
  answer, not a failure: calling itself Googlebot from a home connection
  gets the check like anyone else.
- AI assistants and their search (GPTBot, ChatGPT-User, ClaudeBot,
  PerplexityBot and others), the smaller search engines and the link
  previews chat and social apps make (Facebook, WhatsApp, Discord, Slack,
  X, LinkedIn, Telegram and others) pass by name (`NAMED_CRAWLERS`).
  Naming one gets a crawler past the check only.
- The flood's browsers ran our pages (`catalogue/automated.py`), so they
  can run the sum too, at a second of work for every page. A browser
  driven by a script says so in ways a person's never does
  (`navigator.webdriver`, HeadlessChrome in its name or brands, PhantomJS,
  Nightmare, ChromeDriver's marks): the page does not work the sum for one
  and shows "This browser cannot do the check". An answer sent from a
  browser whose User-Agent names HeadlessChrome, PhantomJS, Puppeteer,
  Playwright, Selenium or WebDriver earns no pass. A crawler that hides all
  of this still gets through, a second per page.
- The data feeds under `/api/` answer a visitor from abroad with no pass
  with 403 and `{"error": "check"}`, never the check page.
- **What a first visit from abroad does** is the owner's pick in Admin,
  Visitor check (`VisitorCheck.mode`). Within minutes of going live on 9 Nov
  2026 the flood passed the sum alone 80 times in 91: its browsers hide
  that a script drives them. So the default is **Work it out, then tap
  Continue**: the page works the sum and shows a "Continue to RipRaptor"
  button, and the answer goes only on a person's own tap or key press
  (`event.isTrusted`; a click made by a script on the page counts for
  nothing). A crawler that opens pages by itself never presses a button it
  has never seen. **Work it out only** is the sum, then straight on.
  **Turn away** shows "RipRaptor is for UK shoppers" with status 403 and no
  way on, honours no pass earned before and earns none. Search engines, AI
  assistants and link previews come in whichever is picked.
- **Who is online** says how many times the check was shown today and how
  many times it was passed (or, turned away, how many were) (kept in the cache for two days, counts only).
  A visit stopped by the check never reaches a page, so it is not in the
  list of visitors.
- **While the site is flooded, everyone** (the owner, 13 Dec 2026: a script
  calling itself Chrome read 225 product pages a minute from a UK address,
  which the check never saw). While the processors are **Check everyone
  while the processors are this busy** (85%; 0 for never) or more over 30
  seconds, and for ten minutes after (`botcheck.flooded`, `FLOOD_SECONDS`), a
  visitor from the countries never checked who has no pass does the sum too,
  then goes straight on: no tap, never turned away, a pass for a week. A
  script that does not run pages gets none, and its tiny check pages let the
  processors calm down. Search engines, AI assistants, link previews and
  staff come in as always. Only while `RIPRAPTOR_BOT_LIMIT` is on, so the
  tests and a development copy never read their own machine's load.
- The check page is `noindex`, `no-store`, carries no analytics and is not
  counted as a page view. With JavaScript off it asks for it; with cookies
  off it asks for them, rather than checking for ever.

**Admin, Visitor check** has the on switch, what a first visit from abroad
does, the countries never checked (two-letter codes, commas between) and how
busy the processors must be before everyone is checked.
All are read from the cache on every request, with no query; saving the row puts the new settings there at
once. With no row yet it is on, asks for a tap, and spares GB and IE. The wording is in Site
wording under "Visitor check" (`botcheck.*`).

## Search engines and AI crawlers

**Proving the site is ours.** Google and Bing read a meta tag
(`RIPRAPTOR_GOOGLE_VERIFICATION`, `RIPRAPTOR_BING_VERIFICATION`). Yandex
Webmaster reads a file at the top of the site,
`/yandex_1f5dec984aba9d65.html`, served word for word as Yandex gave it
(`web/site_verification.py`, the owner, 5 Dec 2026). The site has no
folder of files at its top level, as Caddy hands every address to Django,
so the file is a fixed address in `web/urls.py`. The visitor check never
stops it (`botcheck.OPEN_PATHS`), since Yandex reads it from abroad. The
code is not a secret: anyone can read it at that address.

**Product page brief** (the owner, 9 Dec 2026). Ask Rip is in one place at a
time: from 80rem, with script, `ask-input.js` moves the page's conversation
(`ask_rip.html`) into his column under the product (`data-ask-slot`), so the
questions, the one box and the conversation are together, and nothing of him
is left in the page but, while the column is closed, a compact **Ask Rip
about this product** button under the picture (**Continue Ask Rip** once a
question has been asked or words typed). Closing the column keeps the
conversation and any words not yet sent; a narrower screen puts the
conversation back under the picture (`data-ask-home`). Without script, or
in the classic look (no column, `find_link`), the page is as before. The
tabs follow the picture and the price box with no gap for the old chat, then
All prices. Each part has its own colour (`--color-panel` graphite for the
price box, the shops' table and Product details; `--color-panel-history`
slate blue for Price history; `--color-rip-warm` warm charcoal for the Ask
Rip button and his column's head; the dark page `#141519`), with pale tints
of the same hues in the light look. The price box lines up on one edge, the
price and "delivered" share a baseline, Buy now, Compare prices and Amazon are
one width with Buy now's words centred (`--buy-side`). The cheapest shop's
row is graphite with a green line down its left edge (`--offer-stripe`), and
its Buy and Buy now are the buttons' orange (`--color-buy`: the owner's `#ff6c36`
until 16 Dec 2026, when he chose the darker `#e5470e` for its contrast).
Amazon's button is a neutral outline, in place of the turning ring of
16 Nov. Price history and Product details are two panels side by side, level
at the top, 16px inside and between (`--panel-gap`).

**Set page banner, chase deck and fuller rows** (the owner, 9 Dec 2026, with
four screenshots of the desktop site). A set's page opens with a banner
(`compact/set.html`, `.cx-sethead`): the set's picture, name and figures on
a band that stays near white under the words and warms to a soft orange at
its end (`--set-banner-from`, `--set-banner-to`, `--set-banner-hold`; near
black to brown in dark mode), so the green price and grey lines keep
4.5:1. At its end is a picture chosen in Admin: **Games** and **Sets** each
have a **Banner picture** (a PNG with a see-through background suits it,
under 2 MB). A set shows its own picture, else its game's, else none
(`ProductSet.banner`); saving either shows on the pages at once. Since
9 December 2026 a game's own page opens with the same banner
(`compact/game.html`): the game's name and its counts (products, in stock).
Since 18 December 2026 it leads with the game's own picture where a set's logo
sits (`compact.game_logo`: its **Banner picture**, else its **icon**), drawn
to a logo's height, and nothing at its end. No set's logo or picture shows
there: those are for the sets' own pages (the owner, of Flowing Fists on the
Pokémon page: "on the landing pages we just have the logo"). A game with
neither picture shows its name and counts alone. The icon is a 96px square,
so a game's **Banner picture** draws sharper.
The name there is not the page's heading, which stays the one for search
engines and screen readers (the owner asked on 15 Nov for no visible waffle
at the top).
On a phone the picture is at most 3rem tall and 5rem wide, and its column
gives way first: the name is never narrower than its longest word, so the
picture can never lie over it (the owner, of a game's logo on his phone:
"Logo still in front and massive"). Its column is only as wide as the
picture shows (5rem at most on a phone, 10rem from a tablet), never the
picture's full natural width, which left a wide logo's column half empty
and broke "Yu-Gi-Oh!" into three lines ("That looks awful").

**The owner's own pictures** (`catalogue/uploads.py`; the owner, 9 Dec 2026:
"Could the game icons be replaced with the png upload, if we tick a box ...
or keep the option to upload an icon file also can we override set or
collection images with our own uploads too?"):

- A game's **Icon** (Admin, Games) takes the place of its line icon in the
  row of games and the bar at the foot of a phone. Its empty edges are
  trimmed (see-through ones, or a plain background the colour of its corner)
  and it is centred in a see-through square 96 pixels across, so every icon
  is the same size whatever was uploaded. Without one, **Use the banner
  picture as its icon** makes the banner picture into the icon the same way
  (`Game.banner_icon`, made when the banner is uploaded or the box ticked).
- A set's **Own picture** (Admin, Sets) takes the place of the shop's
  product photo that stands for the set: its tile in the game's sets, the
  row of sets on a desktop screen, the top of its page, and the game's
  banner when it is the newest set with a picture. It is made no larger
  than 640 pixels on its longest side, as WebP, when saved
  (`set_picture` tag, `includes/set_picture.html`).
- Both take a picture under 2 MB. Only use a picture you have the right to
  use. Only use a
picture you have the right to use: character art belongs to its publisher.
From a tablet up the banner also holds the set's chase cards as the small
deck from the product page, left of the picture; a phone keeps the list at
the foot of the page, which the deck links to. The deck's script is its own
file now (`js/chase.js`), loaded only on a page with a deck.

**A set's banner in its own colours** (`catalogue/set_colours.py`; the owner,
9 Dec 2026, of White Flare: "could the gradient bar take colour accents from
the design of the collection in this case black and pink"). The banner runs
from near the page's white to one or two of nine colours (red, orange, gold,
green, teal, blue, purple, pink, black) read from the picture the set's page
shows: its own picture from Admin, else its cover product's photo. The white
a shop's photo stands on and see-through edges are left out; a colour counts
when a tenth of the rest is it, black when a fifth is, and black always comes
second to a colour. The main colour sits at the end, the second before it.
Each colour is a pair of tokens (`--set-banner-<colour>` in `tokens.css`): a
pale tint on the light page and a deep shade on the dark one, each keeping
the banner's grey words at 4.5:1 or more (the tests check). A set with no
colour of its own, and every game's page, keeps the orange.
The hourly tidy (`tidy_all`, "set colours") reads a set's picture only when
it has changed since it was last read (`ProductSet.colours_from`), at most
150 a run in a minute, a shop's photo at 200 pixels wide where its host can
send one that small. A shop that does not answer is asked again the next
hour. Uploading a set's own picture reads its colours at once. In Admin,
**Banner colours** on a set overrides them: one or two colour names, the
main one first ("pink black"), or "orange" for the site's own; empty takes
them from the picture again. **Colours from its picture** shows what was
found.
Today's best deals on a desktop screen were every one of ten in as many
columns as fit, so seven across left three on a second row ("missing deals
for no reason leaving a gap"). The strip now carries up to 24 deals
(`compact.STRIP_MOST`, the rail and its spares); without script the first
ten show as before, and `feed.js` shows two full rows for the columns the
width gives (fourteen at seven across), or one full row when there are not
enough for two.

**The footer** (`web/templates/web/includes/footer.html`; the owner's
footer brief, 11 Dec 2026). In order: the commission line with its Terms
link; Follow us, each account in a circle of one size; Appearance, one
control of three parts (System, Light, Dark), each with its icon (a screen,
a sun, a moon, drawn in `site.css`) and the chosen one on the brand's orange
with dark words (`--theme-chosen-ink`, 5:1); the links in six groups under
their titles (`footer.group.*` in Site wording): About RipRaptor, Deals &
updates, Browse products (Games and the Pokémon kinds' pages,
`navigation.footer_kinds`), Tools & guides (Get the app among them where the
browser can add the site), Community (Refer a friend while the offer is
open) and For retailers, two columns on a phone, three from a tablet and
one row on a wide screen; the directories; then Terms, Privacy, Analytics
cookies and the copyright. Links are plain anchors with no line under them
until pointed at or focused. On a phone the groups pack into two even
columns (CSS columns), so a short group leaves no gap beside a long one, and
every link has the same room above and below, one that wraps too: about
30px rows, which the owner chose the same day over the brief's 44px ("looks
spaced out and not uniform"), above the 24px accessibility minimum; the line in the
commission sentence keeps its underline, as a link in a sentence should.
No sparkle print behind it at Christmas, and on a phone the footer leaves
the dock's height, the safe area and a little more clear under its last row.
The brief's three badge columns on a phone were two: at three, a badge's
words are too small to read.

**Listed on (directory badges).** Directories that list the site for free
ask for a badge or a link back. They are one list, `LISTED_ON` in
`web/listed_on.py`, drawn by one template
(`web/templates/web/includes/listed_on.html`) as a grid of its own at the
foot of every page's footer, under "Listed on" (`footer.listed_on` in
Site wording): equal white tiles of one height (`--badge-tile`, 3rem), two to a
row on a phone, three from 40rem and more on a desktop, each badge centred
in its tile at one height at most (`--badge-height`), a wide one shrunk to fit, a
badge with no corners of its own given the grid's (`framed=False`), and a
text link drawn on white as the badges are (the owner, 6 Dec 2026: "Can we
neaten this up"). To add a directory, add one line to the list: a badge gives
its picture address, words and size; a plain text link gives its words.
Each link is written as the directory gave it, with the same address and
rel (never nofollow, since some check for a followed link), and its badge
is loaded from the directory's own site, as its checker looks for that
picture. Two things are added: the picture loads only as the footer nears
the screen, and a screen reader hears that the link opens a new tab. The
visitor check shows a first visit from abroad its own page instead of the one
asked for, and a directory's checker is such a visit, so the check page
carries the same row and its robots line is `noindex` without `nofollow`. There the
check's own part fills the first screen (`--botcheck-screen`, the screen
with the browser's bars showing), so the row sits just below it: in the
page for the checkers, out of a person's way (the owner, 9 Dec 2026:
"Showing badges is not right at this page").
Twelve Tools, Startup Fame, Neeed, Aura++, builtbyindies, EasyLaunch,
DeepLaunch and Show My Sites are in (5 and 6 Dec 2026), none of them
nofollow; builtbyindies' picture is the one its own Copy
code gives, with a live upvote count. Findly.tools' embed code is shown
only to the signed-in owner, who sent it whole. The others in the owner's brief wait
in `AWAITING` until their codes come; Turbo0 and Launch Vault wait until
the site's Domain Rating reaches what their free plans need. Tests are
`web/tests_listed_on.py`.

Every page carries a canonical link, Open Graph and Twitter sharing tags,
and structured data: WebSite with site search and Organization on the
home page; on product pages Product with its offers (AggregateOffer:
lowest and highest price, number of offers, stock, and each shop's own
Offer with its delivered price, stock, condition and the shop's name as
`seller`, cheapest first), a description, a BreadcrumbList and
an ItemPage whose `mainEntity` is that Product (linked by `@id`, the
page's address plus `#product`, `#breadcrumb` and `#webpage`); on game
and set pages a BreadcrumbList and, on the canonical view only (first
page of the tab the page opens on, no filters), a CollectionPage whose
`mainEntity` is an ItemList of the products that view shows. Other tabs,
pages and filters share the canonical address, so they carry only the
breadcrumbs. Product titles lead with the lowest delivered price.
Descriptions say "cheapest today" only when that price is in stock; when
the cheapest is a pre-order they say so and name the cheapest shop with
it in stock, if any. Descriptions are cut to 160 characters at a whole
sentence or word (`web/hubs.py`).

Game and set pages are hubs. Their titles, descriptions and the line
under the heading are worked out from the catalogue on each visit
(`web/hubs.py`, three queries however big the game): how many products,
how many a UK shop has in stock now, how many shops have a current price
(a shop whose only price is stale is not counted) and the cheapest
delivered price in stock, with that product linked. Titles name the
product types in stock in the game's own words (`PLURALS` in
`catalogue/types.py`), as many as fit in about 60 characters; when even
one does not fit, a short form ("Cheapest {game} {types} in stock UK",
"{set} {types}: UK prices") is used. Nothing says "cheapest" or "in
stock" unless a shop has it in stock now: a hub with nothing in stock, a
set still to come (its release date, and pre-orders only when a shop
takes them) and a game no shop lists yet each get plainer wording. With
nothing in stock the line says how many are on pre-order and at how many
shops ("1 sealed product, on pre-order at 2 UK shops."), and for a set still
to come with no date it ends "Release date not announced yet.". All of it is in Site
wording under "Page titles and search engine descriptions" and "Search
results and browsing" (`browse.hub.*`). Set pages link back to their
game under the heading as well as in the breadcrumb.

**A page for each game and kind of product** (`web/type_pages.py`, `/games/<game>/<kind>/`, such as
`/games/digimon/booster-boxes/`). The owner's Search Console, 25 Nov 2026: of the searches Google named over a week,
89 of 147 impressions were "<game> booster boxes" or "<game> booster packs", answered by the game's own page at about
position 70, because the list of one kind (`?type=`) named the game's page as its canonical address and no page was
about the kind searched for. Each kind with products now has its own page: the game's page with the kind fixed
(`views.game_page`, in whichever look the site wears), headed in the words people search ("Pokémon booster boxes",
"Magic Commander decks"), titled "{game} {types} UK: compare delivered prices" while one is in stock (the short form
"{game} {types}: UK prices" past 60 characters; "{game} {types}: UK prices and pre-orders" with none in stock), with
the line of live figures and the cheapest in stock linked, the game's sets that hold the kind, an About paragraph,
breadcrumbs and an ItemList (wording in Site wording: `meta.type.*`, `browse.hub.about.type`). The address is the
kind's plural in the game's own words (`catalogue/types.py`; ETBs spell out as `elite-trainer-boxes`); a set with the
same slug wins, since set pages are looked up first. A kind with no products answers 404. The type tiles on a game's
page open these pages, and the game's `?type=` list still works and names the kind's page as its canonical address
(not with a set chosen). Kinds with 3 products or more (`type_pages.PAGE_LEAST`) are in the sitemap and go to
IndexNow with their game.

**The Search Console plan of 10 Dec 2026** (the owner's, from a live check: old addresses answering 404 while Google
still sent clicks to them, and the booster boxes and Elite Trainer Boxes pages never crawled). What the site does:

- **Old addresses go somewhere.** A product address with no record at all (no product, no merge, no removal: pages
  from before the records were kept, under old patterns such as `/games/<game>/booster-pack/<product>/`) goes for
  good, in one hop, to the live product its words name (the site's search, then `matching.score` and
  `contradiction`), else the one live product whose longer name holds every word of it, of the kind it names, the
  same size, language and set code (`old_addresses.twin`: the owner, 12 Dec 2026, of the Final Fantasy Play Booster
  Pack and Journey Together half box addresses landing on their kinds' pages), else the page of the kind it names in
  its game or in the one game whose products carry its words (`/products/cg-masters-sealed-display/`: Dragon Ball's
  booster boxes), else the game's page, else the Games page (`web/old_addresses.py`, kept a day). A page taken down
  (removed, or switched off with no address set to send it to) goes to its live twin the same way
  (`old_addresses.gone_twin`: delta-reign-booster-box to Mega Evolution Delta Reign Booster Box), and with none
  still answers 410 Gone; a page waiting for its first check still answers 404, and the share pictures under
  `/products/<product>/` are untouched. A test follows every product link on every kind page.
- **A set's page of one kind** (the owner, 12 Dec 2026): `/games/<game>/<set>/<kind>/`, such as
  `/games/pokemon/ascended-heroes/booster-boxes/`, for every game, set and kind where the set has a product of that
  kind (`type_pages.set_kind_url`, `set_kinds`; `views.set_kind_page` reads the address, which has a product page's
  shape, only when its second step is not a kind of the game, so a product page costs no extra query). A kind the set
  does not hold sends its address to the set's page: no empty pages. Each has its own title ("Ascended Heroes
  Booster Boxes, cheapest delivered prices in the UK" where it fits, "...: UK prices" where not, "...: UK prices and
  pre-orders" with none in stock), heading ("Ascended Heroes booster boxes"), description (`meta.setkind.*`),
  breadcrumbs and canonical address, and is in the sitemap (`sitemap-set-types.xml`, `SetKindSitemap`, dated like the
  kinds). `?type=` on a set's page and on a game's page (with or without `?set=`) answers with a 301 to the clean page,
  the other choices kept (`type_moved_to`, `game_type_moved_to`), and every type tile, the set row, the set page's row
  of types, the feed's tiles and Ask Rip's suggestions link the clean pages. robots.txt closes only addresses with a
  "?", so they are open to search engines.
- **Kind links search engines can follow.** On a game's list and its kinds' pages the type tiles link each kind's
  page (`/games/pokemon/booster-boxes/`), and All the game's list of every product, while nothing else is chosen
  (`compact.list_tiles(kind_pages=True)`); `?type=` is closed to them by robots.txt. With a filter on, a tile keeps
  it as before.
- **Every product of a game at a clean address** (the owner, 12 Dec 2026, of the All types button: "make sure that
  full list is crawlable content on a clean address and not only loaded after a click"): `/games/<game>/all-products/`
  (`type_pages.all_url`, served by `views.game_page(type_code=feed.ALL)`), with its own title, heading and
  description (`meta.all.*`), breadcrumbs, canonical address and ItemList, in `sitemap-games.xml`. Its list is one
  list in the page as served, in stock first, then pre-orders, then the rest (`views.ALL_ORDER`), with no stock
  tabs, so no product waits for a tap. Its later pages are clean addresses too, `/games/<game>/all-products/2/`
  (`views.all_products_page`), each its own canonical with a "page 2" title (`meta.all.title_page`), linked by the
  Next and Previous buttons, so search engines can follow the whole list; `?page=` on it, page 1's own number, a
  page past the last (404) and a sort or switch chosen on a later page (back to page 1 with the choice) all lead to
  one address. `?type=all` on a game's page answers with a 301 to it, and the hub's All products link, the All
  tile and the feed's All link point at it. Its views count with the set pages', under "all-products".
- **A set's page of one kind counts as its set's** in the page views (`middleware.kind_and_key`): its address has a
  product page's shape, but its views are the set's, never a product's.
- **The money kinds in every footer** (`navigation.footer_kinds`): Pokémon booster boxes, booster packs, Elite
  Trainer Boxes and card tins, from the games kept for the menu (no query).
- **lastmod on games and kinds** in the sitemap (`sitemaps.kind_changes`): the last product edit or shop change of
  price, delivery or stock of that game or kind, one query kept ten minutes for both sections.
- **Questions on each kind's page** (`hubs.type_faq`, `browse.type.faq.*`), after its About, in the game page's own
  question part (`hub-faq`), with an FAQPage block: what they cost (the cheapest in stock and the range of in-stock
  prices, each product at its cheapest shop: `hubs.price_range`), delivery, what is in stock, and how often prices
  are checked. Every figure is live; a question with no figure is left out.
- **The links checked** (`web/tests_search_console.py`): every internal link on the Pokémon hub and kinds' pages
  answers 200.

**The Search Console review of 3 Dec 2026** (the owner: "do this recommended") found the Pokémon booster boxes page
"Discovered, currently not indexed", its summary calling "CSGC Charizard Display Set Blind Box" at £20 the cheapest
booster box, and "pokemon card tin" (about 2,400 UK searches a month) finding the tins page at about 15. What changed:

- **The right products on the page.** A display named after another kind now holds that kind
  (`classify.SETTLED_KINDS`): displays of bundles or blisters are bundles, displays of tins are tins, and Chinese
  display sets, gift blind boxes, charm boxes and Build & Battle displays are collection boxes. Run over every live
  product address first: 13 bundle and blister displays, 11 display sets and gift boxes and 4 tin displays move. The
  hourly retype (`set_types`) moves the ones already on the site; a type the owner set stays.
- **Pack counts a display can trust.** A product whose name says it holds several tins, bundles, blisters or boxes
  takes no pack count from its shops, who give one unit's ("2 packs, £114.98 each"), so no price a pack shows. The
  owner, the same day, of "Mega Evolution Ascended Heroes Mini Tins Assorted Display CDU 10" at "2 packs, £139.98
  each": "hide the per-pack price on multi-tin displays unless the total pack count is verified". So a product holds
  several when its name puts a display or CDU after a tin, counts tins ("6 tins", "8 pack mini tins"), says "set of
  3" or "tin bundle", or is a display of bundles or blisters (`contents.holds_several`; 116 live products that day,
  Commander deck and ETB sets of several among them); one tin "at random" from a display is one. Its count is only
  the owner's total in Admin (`Product.packs`), and only when it is at least one pack for each unit the name counts
  (`contents.verified_packs`, behind `Product.packs_inside`), so every page, card, Rip's facts and Rip's typical price
  a pack follow it at once, before the hourly refresh clears the shops' figure.
- **Titles that lead with the search**: "Pokémon booster boxes UK: compare delivered prices" for every game and kind
  (`meta.type.title`). Pokémon's tins are "card tins" in the heading, title, description, line and About
  (`type_pages.SEARCH_WORDS`), at the same address, `/games/pokemon/tins/`.
- **The line under the heading counts the kind**: "985 Pokémon booster boxes compared across 119 UK shops, 470 in
  stock now", not "985 sealed products" (`browse.hub.type_products`).
- **Links in words that say what they are.** On a game's page each kind in "Cheapest ... prices in stock now" links
  its own page (and in the classic look each kind in the About paragraph does). A guide's "What is in the box" card
  ends "Compare prices for Pokémon booster boxes", linking that page, Pokémon's where the card names no game
  (`guides.box.compare`).

Labels for full boxes, half boxes and languages were already there: a box's name says Half, its line says "18
packs" or "36 packs", and a product in another language says which beside its shop. Not done from the review: a
filter to split mini tins, tins and tin displays (a new part, which needs the owner's say; the names already say
which), and the later items (Magic Play and Collector boxes, football cards, One Piece). Requesting indexing is the
owner's, in Search Console's URL Inspection, once the update is live.

Set codes are what searchers type ("eb05 booster box uk", "op18 booster
box uk"), so titles carry them. A set whose code has letters and digits
(OP-18, EB05, FB11, BT28, SV8.5; not FIN or PRE, which are not searched
and can be ordinary words) is named "{set} ({code})" in its page's title
and description (`meta.set.name_code`): "{set} ({code}) booster boxes UK:
cheapest prices" while something is in stock, "{set} ({code}) pre-orders
UK: release date and prices" while shops take pre-orders before the
release date, "{set} ({code}) release date" when no shop does. A title
keeps the code ahead of a longer wording or more product types. When the
code does not fit in 60 characters it stays while the title is within the
70 search engines show, and the site's name gives way instead ("One Piece
Heroines Edition Vol.2 (EB-05) booster boxes: UK prices": the audit of 17
Nov 2026 found that page's title without its code, which is what people
search for); past 70 the code goes before the set's name does, and when
even the shortest wording runs past 60 without the code, the code stays.
The line under the
heading of a set still to come gives its release date and how many shops
take pre-orders, or how many list it when none takes pre-orders yet
(`browse.hub.upcoming_listed`); "prices appear once shops list it" is
said only when no shop lists anything. Product titles and descriptions use the product's name
with its set's code put in when the name does not give it in any spelling
(`OP18`, `op 18`, `OP-18`, `EB-5` for `EB05`): after the set's name, else
before the product type, else in front. A name giving some other set's
code is left alone. A range code such as BT19-20 matches "BT19 20" and
"BT19-20". A code the name gives in another spelling is written the set's
way, so one set's code reads one way on every page's title ("EB05", "EB 05"
and "EB-05" were all live on 17 Nov 2026); a One Piece product filed under
no set has its codes written the publisher's way (OP-13, EB-05, ST-21,
PRB-01: `hubs.one_piece_codes`). An em dash in a product's name becomes a
space in titles and descriptions (`hubs.search_name`). The heading and
breadcrumbs keep the name as it is.

**The game in product titles and descriptions** (`hubs.game_word`, since 17
Nov 2026, approved by the owner with the price kept): the game's short name
goes in front of the product's name when the name does not already say the
game, in any of the words shops use for it ("Pokemon", "MTG", "Disney
Lorcana"). "EB05 Heroines Edition Vol.2 Booster Box UK from £119.95" named
no game and "Premium Booster Pack: UK prices" could have been any game's;
they now read "One Piece EB-05 Heroines Edition Vol.2 Booster Box from
£119.95" and "One Piece Premium Booster Pack: UK prices". Sports cards get
none: their product lines (Topps, Panini) are in the names. As a title runs
long its parts go in this order: "delivered", then "UK", then the site's
name. The game and the name are never dropped (nor, until 4 Dec 2026, the
price, which titles no longer carry: see the competitor comparison below),
so a long name's title runs past 70 characters and Bing may note it as
long; that is a hint, not a penalty. A page every shop has sold out of says what it last cost and
when (`meta.product.description_last_price`), as the page itself does under
its heading, so thousands of sold-out pages no longer share one sentence.
**The competitor comparison of 4 Dec 2026** (the owner, with a report on why
a rival's product pages surface for product searches and ours do not:
"ensure we are taking on all advice and 100% actioning these issues. And
measuring if this makes a difference"). Each claim was checked against the
code, the live site and Search Console before anything was changed. What was
built:

- **A paragraph and questions on every product page**
  (`web/product_words.py`). The report's biggest gap: the rival's pages
  carry two paragraphs and three questions each, ours a spec list. Under
  Product details the page now says what the product is (its game, kind,
  language and set), when it came out or is due, what that kind of product
  is (the wording of its ⓘ), what it holds, its RRP and its recorded
  lowest. Then Questions and answers, in the part a game's page uses
  (`hub-faq`): how much it is in the UK (the price, the shop and the date
  and time it was checked), when it was released, what is in it, whether it
  is under its RRP (the shop's item price, since an RRP never includes
  delivery) and which UK shops have it in stock (up to five named, cheapest
  first). The same strings are given as schema.org FAQPage. Nothing is
  written by hand: each sentence is built from the catalogue and left out
  when its fact is missing, a product with one sentence to say gets no
  paragraph, and fewer than two questions get no section. No query is
  added. Wording is `product.about.*` and `product.faq.*`.
- **The game in the heading and the Product data.** The page's heading and
  its JSON-LD `name` were the product's name alone ("Mega Evolution Delta
  Reign Booster Bundle"); both now carry the game as the title already did
  (`hubs.with_game`), unless the name says it.
- **More links between products.** Twelve products of the same set under
  the page, not six (`views.RELATED_MOST`), with See all to the set, and
  the Type in Product details links to that kind's page for the game.
- **Save links are nofollow** (`includes/save_link.html`). Every product row
  links to `/watchlist/?p=<product>`, an address for each product. Google
  does not have them (URL inspection, 4 Dec 2026: "URL is unknown to
  Google"); the report's search index listed them for the site's name.
  `/watchlist/` stays disallowed, so Google never spends a visit on one.
- **The sitemap by kind of page.** `/sitemap-index.xml` lists a part for
  each kind (`/sitemap-products.xml`, `-games`, `-sets`, `-types`, `-pages`,
  `-prices`, `-guides`, `-weekly`, `-black-friday`), leaving out a kind
  with nothing in it; robots.txt names it before `/sitemap.xml`, which
  stays whole for everything that reads it. Nothing ranks for this: it lets
  Search Console report product pages apart from the rest.

What the report got wrong, so nothing was changed: the cheapest prices are
not hidden (the fold holds shops that are out of stock, members only, invite
only or not checked for weeks, none of which can be bought from now);
pre-orders sit after in-stock prices by design; the Guides page exists at
`/guides/` with two guides and the weekly wraps at `/weekly/`; Google has
the product pages (623 shown in results in the 28 days to 1 Dec, average
position 29). Its test searches were run on another search index, not
Google.

What is not code: links from other sites, a community and shop
partnerships.

Two of the report's points were the owner's to decide, and he was asked
(4 Dec 2026):

- **Product pages moved to `/games/<game>/<kind>/<product>/`**
  (`catalogue/product_urls.py`), such as
  `/games/pokemon/booster-bundles/mega-evolution-delta-reign-booster-bundle/`.
  They were at `/products/<product>/`. The project's rule is to ask before
  changing the address structure; told it means Google learning about
  8,900 pages again, with a likely dip for some weeks and little to gain
  from words in an address, he chose "Move them". The address sits under
  pages that already exist, so each step of it is a page: the game's, and
  the kind's for that game (`web/type_pages.py`); a product filed under no
  kind has `other` there. The old address answers for good with a
  permanent redirect, what follows the "?" kept, and so does a new address
  whose game or kind is no longer the product's: a product the hourly tidy
  retypes moves, and its last address follows it. Old names of a product
  (`ProductAlias`) and pages taken down lead where they did, from either
  shape. The share pictures, the report form and Ask Rip's form stay under
  `/products/<product>/`: they are not pages. An address is built with no
  query: from the game loaded with the product, else from the games'
  slugs kept in memory for five minutes and forgotten when a game is
  saved; the sitemap names each product's game in its own query. The
  owner's own tools (the dashboard, Merge two products, the workbook)
  link the old address, which sends on. Everything that recognises a
  product page by its address knows both shapes: response times, the
  refer card, addresses pasted in Admin, where a click came from. Tests
  are `web/tests_product_address.py`.
- **No price in a product's title** (`hubs.product_title`). From 17 Nov
  the title quoted the cheapest price, which he had asked for; a search
  engine shows a title for weeks after it last read the page, so the figure
  was soon an old one. He chose "Take price out". The description gives
  the price with the day it was checked ("was £29.64 delivered at eBay on
  4 Dec 2026"), so it is true whenever it is read.

How it is measured: the baseline (28 days to 1 Dec 2026: 102 clicks, 1,916
impressions, position 34.5; product pages 32 clicks, 1,057 impressions,
position 28.7) is kept as a dated note in the search reporting tool, with
19 searches and 10 pages tracked, and compared two and four weeks on.
Google had last read the tested page on 12 Nov, so a page's numbers can
only move once Google reads it again. Tests are `web/tests_product_words.py`.

Product titles take the longest wording that fits in about 60
characters, from "{product} price UK: cheapest delivered prices compared"
through "{product} price UK: cheapest prices compared" and "{product}:
cheapest price UK" to "{product} price UK"; the name is never cut and no
title carries a price (above). They lead with the words people search for
("price UK", "cheapest": the SEO brief, 1 Dec 2026). When a pre-order on
the page is cheaper than the in-stock price the page leads with, only the
last form is used, so the title never says cheapest when it is not. They
say "pre-order" only when the price is a pre-order, no shop has
it in stock and its release date is unknown or still to come, so a shop's
stale pre-order flag on a product already out does not tell searchers it
is not out yet. A pre-order's description gives the release date while it
is still to come, and a product still to come that shops list but cannot
price (sold out, or delivery unknown) gets
`meta.product.description_dated_listed` rather than the "once shops list
it" line (`hubs.name_with_code`, `hubs.product_title`).

**Crawlers and the share pictures (5 Dec 2026).** The morning after the
product pages moved, the server emailed the owner that its processors had
been at 90% for a long time. Server health's Who asked the website showed
why: OpenAI's and Anthropic's crawlers were reading every product at its
new address (expected after a move, and it passes) and following the Story
link on each. A share picture is drawn when it is asked for, about two
seconds of a processor, so the pictures were 41% of the website's processor
time against 36% for the product pages themselves, and for about an hour
the reader was held back from reading any shop at all. The owner chose
"Block share pictures". Three things keep crawlers off them:

- `/robots.txt` asks every crawler to stay off what is under
  `/products/<product>/` and is no page (`views.NOT_PAGES`: `post`,
  `story.png`, `rip.png`, `ask/`, `report/`). The address a product had
  before it moved stays open, so a crawler can follow it to the page.
- The links to the Story picture and to Rip's share card carry
  `rel="nofollow"`.
- A crawler that asks anyway, or any other bot that names itself, is
  refused at once with a 403 before anything is looked up or drawn
  (`views.people_only`, on the post's words, the post picture, the Story
  picture and Rip's card). A browser, and a request that gives no name, are
  served as before. Link previews on WhatsApp, Facebook and the rest are
  not affected: a product page's preview picture is the product's own
  photo, not one of these.

Found on the way: the Share sheet on a product card (the classic look and
the drops page) built the post's and the picture's addresses by adding to
the page's own address, which stopped working when the pages moved. It now
asks under `/products/<product>/`, where they live. Tests are
`web/tests_share_crawlers.py` and `web/tests_product_address.py`.

`/deals/`, `/drops/` and Out now (`/drops/?show=out`) are plain server
rendered pages with their own addresses, titles and descriptions, and all
three are in the sitemap. `/robots.txt`
names the AI crawlers and allows them the same pages as everyone else,
and keeps every crawler out of game, set and product addresses with a "?"
(`Disallow: /games/*?` and `/products/*?`, `views.CRAWL_TRAPS`): the
filters, sorts and page numbers, which combine without end, and a product
page's report and alert links. Each names the address without the "?" as
its canonical, so nothing meant for search is lost; the plain pages, every
tab, the price lists (`/prices/<game>/<kind>/`, each its own canonical page)
and Out now stay open. From 22:31 on 30 Nov 2026, minutes after the sports
filters went live, the website answered about two requests a second all
day with three people on at most, a third of the server: most likely a
crawler walking the filters (Server health's Who asked the website says
which). `/llms.txt` describes the site in plain Markdown with links to the
games, the how it works page and the sitemap. Straight after saying what
the prices are it has **How to quote our prices** (the owner's wording,
4 Dec 2026; `meta.llms.quote.*` in Site wording, in the order
`views.LLMS_QUOTE_RULES`): give the time a price was checked beside it,
link to the product page, never present a price as fixed, name the shop,
and quote nothing whose check time cannot be seen. Its shop count is the home
page's (`pricing.shops_compared`: UK shops with a current price, never eBay
or Amazon), since AI answers repeat it. Search, swipe and the
click redirect stay out of the index.

## Sitemap and removed pages

**Kept ready, never turned away** (`web/sitemap_files.py`; Search Console,
14 Dec 2026: Google "could not fetch" `/sitemap.xml`). It was built afresh
for each fetch, about 11,000 addresses and nine seconds of the processors,
and that time counted against the search engines' share, so a fetch could be
asked to come back in two minutes (503, Retry-After 120). Now:

- `warm_pages` (cron, every five minutes) builds `/sitemap.xml`,
  `/sitemap-index.xml` and every `/sitemap-<kind>.xml` at most every 30
  minutes (`EVERY`), and the installer's run builds them straight after an
  update. Each kind's addresses are read once for all three.
- Each is kept gzipped in the cache folder (`sitemaps/`), replaced whole, so
  a fetch is a file read of about a millisecond: sent gzipped to anything
  that takes gzip, as Google does, and unpacked for anything else.
- The sitemaps and robots.txt are always answered, whoever asks: the bot
  limit (`web/bot_limit.py` `ALWAYS`), the visitor check and the page limit
  for one address never hold them.
- While pages are not kept (`RIPRAPTOR_PAGE_CACHE_SECONDS` 0: the tests, a
  development copy) each fetch is built from the request, as before.

The server keeps no log of each request (Caddy and the website write none),
so what Google was answered on a given day cannot be looked up afterwards;
Server health counts the bots asked to come back later.

`/sitemap.xml` (`web/sitemaps.py`) lists the product pages worth a search
engine's visit, not every product:

- on sale now: a shop has it in stock or on pre-order, checked within the
  last 72 hours and not kept out of the comparison;
- coming soon: its release date (or its set's) is still ahead;
- priced recently: a shop had it on sale in the last 30 days
  (`RECENT_DAYS`), so a page stays listed through a sell-out.

The rest, products no shop has priced for a month, stay on the site, are
linked from their set and game pages and are not `noindex`; they are only
left out of the list so Google spends its visits on pages with a price. On
the 3 October snapshot that is 2,785 of 7,626 products. Every game, set and
the fixed pages are listed too.

Each product's `lastmod` is when its page really changed: the latest of its
own edits, its set's edits and the last change of any of its shops' price,
delivery or stock.

- `Product.updated_at` moves when a field the page shows is saved,
  including by the hourly tidy (a retype, a corrected language, filing
  under a set or taking it away, a merge undone), and not when a lookup is
  recorded.
- `ProductSet.updated_at` moves when the set's name, address, code or
  release date is saved, since the product page shows them too. A release
  source repeating the date the set already has only notes where it came
  from and does not move it. Sets last edited before this field was added
  have none.
- `Listing.changed_at` moves for a shop's change. A check that finds the
  same price and stock leaves it alone, so `lastmod` does not move every
  hour; a new price, a sell-out, a restock, a shop's price back on sale
  after being out of date, a multi-buy that starts, changes or ends, a buy
  link moved to another of the shop's pages (not another variant of the
  same page), a price kept out of or let back into the comparison, a
  listing hidden or shown, a shop switched off or on in admin, or a shop
  moved onto the product does. A hidden listing (or one of a shop switched
  off) still counts, by when it was hidden, so taking a shop off a page
  moves `lastmod` forward; while hidden, its own changes are not stamped,
  as the page does not show them. Listings changed before `changed_at`
  existed fall back to their last restock, if they are shown.

A set's `lastmod` is the latest of its own edits and its products', so a
product filed under it moves it too.
`changefreq` and `priority` are not sent: Google ignores them. Each part
of the sitemap costs two queries, a count and the page, however many
products there are.

A product page `tidy_catalogue` removes (no shop lists it, no release date
and no image, or it fails the sealed-product rules) leaves its address, and
every old address that led to it, in admin under "Removed product
addresses". A visit there answers **410 Gone** with "... is no longer
listed", a line pointing to the search box, the search box and links to
its set and game when it had them (on the 3 October snapshot none of the
204 products the tidy would remove had a set); the wording is in Site
wording under Error pages and never mentions the set or game links, which
may not be there. Google drops a 410 faster than a 404. A
product created again at the same address simply shows, and an old address
of a merged product still redirects. `tidy_all` forgets these addresses
after a year, when they go back to a plain 404. Changing a product's
address in Django Admin keeps the old one as an old address, so it
redirects.

A page that is **switched off** (Show on site unticked, by the owner or by
Claude's check of a new page deciding it is not a sealed product) answers
the same 410 page, with its set and game, from its own record
(`views.switched_off`); before 17 Nov 2026 it was a bare 404, which is how
an address Google had shown went dead. Two cases stay 404: a new page
whose first check is still open (waiting for Claude, or for the owner),
which may yet go up, and a page whose game is switched off. In Django
Admin the product form has **Send its address to**: when unticking Show
on site, paste the address of the live page for the same product and the
switched-off page's address redirects there for good (an old product
address); "Its address now" on the form says what a visit gets. Ticking
Show on site again gives the page its own address back.

### Pages that were never RipRaptor's (18 Dec 2026)

Search Console listed Twitch video download pages under `/en/`, for example
`/en/how-to-download-twitch-vods/`, with impressions and a few clicks. They
were never this site's: no route, template, redirect, guide, wording or
product has ever served them (the code's whole history), Caddy only forwards
to the site, and the site answered 404. Most likely they are the domain's
earlier owner's pages still in Google's index; the Internet Archive
(`web.archive.org/web/*/ripraptor.com/en/*`) shows what was there.

- `/en` and everything under it now answers **410 Gone** (`views.gone`,
  `web/tests_gone.py`): the site's own not-found page with its search box for
  a person, `X-Robots-Tag: noindex`, and a status that tells Google to drop
  the address sooner than a 404. Never a redirect to the home page, which
  Google treats as a soft 404. Nothing on the site links there and no sitemap
  lists it.
- `deploy/integrity_check.sh` is a read-only report for the server (run as
  root, `curl -fsSL .../deploy/integrity_check.sh | bash`): the code the site
  runs, files GitHub does not have, uploads that are not pictures, anything
  that mentions Twitch, Caddy's rules, what the site answers for those
  addresses as Googlebot and Bingbot (`proof.inside`), the Admin accounts,
  who can sign in to the server, the timed jobs and what listens for
  connections. It prints no keys, and sign-in addresses show their first
  half only (`catalogue/tests_ops.py` `IntegrityCheckTests`).
- The sitemap index is `/sitemap-index.xml` (a hyphen), as robots.txt says.
  `/sitemap_index.xml` (an underscore) is not this site's and answers 404.

## Being found by search engines and AI answers

**Answers on the game and set pages, and a guide built from live prices**
(9 Nov 2026; the owner, with an AI visibility tracker's tasks: "Make the
existing Pokémon page answer price, delivery and stock comparison queries
... Every figure comes from the database at render time. Nothing
hard-coded."). In the compact layout, which is the one that is live:

- **A game's page** (`web/answers.py`, `compact/game.html`). Its heading
  says what it compares ("Pokémon sealed product prices in the UK",
  `browse.hub.answer.title`). Under it, one line of counts and then the
  cheapest product of each main kind in stock (Pokémon: booster box, Elite
  Trainer Box, booster bundle; Magic: play booster box, collector booster
  box, Commander deck, bundle; any other game its first three kinds), each
  with its delivered price, shop and the date and time it was checked. Only
  English-language products at UK shops, at a delivered price nothing
  doubts, are named, never an eBay or Amazon offer (`answers.shop_offers`).
  At the foot, five to seven questions answered with the same figures
  (`answers.game_faq`, the `browse.hub.faq.*` wording): the cheapest place
  to buy, whether prices include delivery (with a real price and its
  delivery), how stock is known, how often prices are checked, how many
  shops and products, a box against single packs by the pack (only when a
  box says how many it holds), and that RipRaptor sells nothing. The
  questions are one list of strings shown on the page and given again as
  schema.org FAQPage, so they match word for word; the products named are
  an ItemList. A game with nothing in stock gets only what is true of it.
- **One count** (`views.game_stats`, `hubs.HubStats`). The game's line, its
  search engine description, its questions and its line in `llms.txt` read
  the one kept count, so they agree: products listed, products in stock,
  the UK shops with one in stock. `llms.txt` takes the copy the game's own
  page (its address with nothing after it) was built with
  (`views.keep_counts`), so a filtered list working the figures out afresh
  no longer moves `llms.txt` while that page still shows its earlier copy. Before, the description counted every
  product in stock, the page only those filed under a set, and `llms.txt`
  every product listed, each unlabelled. "UK shops" now leaves out eBay and
  Amazon wherever it is said, as the home page does; a
  game or set only a marketplace seller has in stock says so
  (`browse.hub.intro_market`).
- **A set's page** opens with a sentence or two of live figures
  (`hubs.intro`: how many products, at how many shops, how many in stock
  and the cheapest, linked) and lists its products as an ItemList. A
  narrowed list (a type, In stock, Best for ripping) keeps the counts of
  what it shows and no ItemList.
- **How to compare sealed TCG prices in the UK**
  (`/guides/compare-sealed-tcg-prices-uk/`, `guides/compare.py`,
  `guides/compare.html`). Seven questions: delivered against list price,
  free delivery lines, in stock against pre-order against a raffle, price a
  pack, RRP and the last month, English against Japanese, and eBay and
  Amazon sellers. The advice is in Site wording (`guides.compare.*`); under
  each, what today's prices say and one real example read from the
  catalogue: a product whose lowest list price is not its cheapest
  delivered, one just under a shop's free delivery line, and so on. An
  example that cannot be made from today's prices is left out with its
  sentence. The examples are kept for an hour and built again by
  warm_pages. Article structured data gives the day it was published and
  the day its examples' prices were last checked. It is open while the
  Guides pages are, and listed on the Guides page, in the sitemap, in
  `llms.txt` and under each game's questions.
- **One h1 a page.** The home page's phone and desktop headlines are one
  heading now. A game's title always leaves room for " | RipRaptor"
  (`hubs.site_room`).
- **Proof** (`web/proof.py`, `manage.py visibility_proof`). Fetches the home
  page, the Pokémon and Magic pages, a set, the guide and the Guides page as
  Googlebot, Bingbot, GPTBot, ClaudeBot and PerplexityBot and checks the raw
  HTML: a 200, one h1, every JSON-LD block parses, the FAQ block matches the
  page word for word, the counts agree across description, page and
  `llms.txt`, and the guide is in the sitemap and `llms.txt`. Google and
  Bing are known to the site by their addresses, so a fetch from elsewhere
  that only uses their name is shown the visitor check, and the report says
  so; `--inside` asks the machine's own copy with no network, which is what
  those two are served.

  `llms.txt` is read again beside each game page, as the same crawler, and
  when the counts differ both are read once more (`proof.game_beside`): a
  count moves every few minutes as shops' stock does, and on 18 Nov 2026 an
  `llms.txt` read once at the start failed 9 checks against pages read a
  minute or two later (1,907 in stock against 1,914), each number true when
  read. Only a gap still there on the second read fails.

      python manage.py visibility_proof            # the live site, from anywhere

  On the server use the Admin page below. `--inside` does the same from the
  console and must run as the site's own user (`sudo -u ripraptor ...`): it
  builds pages and keeps them, and the command refuses to run as anyone
  else.

  **Search visibility** in Admin (`/admin/visibility/`, `web/visibility.py`,
  staff only) runs the same checks on the machine's own copy and shows them
  on one short page, a line a page with any failing check named once, and
  under them whether IndexNow is on, whether the site serves its key file
  and what the last accepted run sent (the owner, 10 Nov 2026: "On mobile I
  can't copy from console"). Opening it builds each page once more, a few
  seconds; nothing is changed or sent. The checks say what a page holds, so
  they skip the bot limit; between the two the page says what the limit is
  telling bots now and how often each crawler was asked to come back in the
  last day (see "Bots on the website").

  **A cache file the site cannot read is a miss, not an error**
  (`ripraptor/filecache.py`, the shared cache's backend). Django's file
  cache writes each entry as a file only its writer may read, and lets a
  PermissionError through when another user reads one. On 10 Nov 2026 the
  owner was told to run `visibility_proof --inside` on the console, which
  he does as root: it kept the Pokémon and Magic pages as root's files, and
  those two pages and `llms.txt` answered 500 until the next update emptied
  the cache. Now such a file is treated as not there, so the site builds
  its own copy and writes it over the other user's. Run commands that
  build pages as the site's user all the same, as the cron lines and the
  installer do.


The sitemap, Product structured data, `llms.txt` and a robots.txt that lets
the AI search crawlers in by name were already in place. Added 31 Oct 2026
(the owner: RipRaptor lists poorly in Google and ChatGPT):

- **Proof of ownership.** `RIPRAPTOR_GOOGLE_VERIFICATION` and
  `RIPRAPTOR_BING_VERIFICATION` put each engine's meta tag on every page, so
  Google Search Console and Bing Webmaster Tools can be set up with their
  "HTML tag" method. Bing can also import the site from Search Console.
- **IndexNow** (`catalogue/indexnow.py`): each hour at 25 past
  (`manage.py indexnow`, on its own lock) the product pages the sitemap lists
  whose details, set or shops' prices, delivery or stock changed since the
  last run are sent to IndexNow, which Bing, Yandex, Seznam and Naver share.
  Bing's index is one of the main sources ChatGPT's search and Copilot answer
  from. The key is a hash of the secret key, served at `/<key>.txt`; nothing
  needs setting up. A refused submission is sent again the next hour.
  `RIPRAPTOR_INDEXNOW=0` stops it; it is off on a development machine.
  Since 9 Nov 2026 the other pages go too, at most once a day
  (`indexnow.page_urls`, `PAGES_EVERY`): each game's page with a price that
  changed, each set's page that changed (the sitemap's own date), the home
  page, Deals and Drops, and the Guides pages, a guide when it is published
  or edited. `manage.py indexnow --check` says where the key file is,
  whether the site serves it and what the last accepted run sent.
- **About, on game and set pages.** At the foot of each, under "About
  Pokémon": what the hub compares ("RipRaptor compares UK prices for sealed
  Pokémon products: booster boxes, ETBs, ..."; a set page "Surging Sparks is a
  Pokémon set.") and its numbers in full, with the cheapest in stock linked
  (`hubs.about`, `browse.hub.about.*`). Search Console showed whole-game and
  whole-set searches ("cardfight vanguard booster boxes") finding the site on
  page 2. The top keeps its one short line, and a set's date stays there
  alone, said once on the page as you asked.
- **Titles within 70 characters.** Bing Webmaster Tools warned on 23 pages
  whose title ran past 70: titles are fitted to 60 characters (`hubs.TITLE_LIMIT`)
  and " | RipRaptor" went on after. The site's name now goes on only while the
  whole stays within 70 (`with_site_name`); search results show the site's
  name beside a title anyway. A product or set whose name alone is very long
  can still run over, and since 17 Nov 2026 so can a long product name with
  its game in front, which is never dropped.
- **The facts as sentences.** Product details opens with a plain summary:
  "The cheapest Surging Sparks Booster Box we found right now is £87.00
  delivered at Harbour Games. 2 UK shops have it in stock. It holds 36 packs,
  £2.42 a pack." Search engines and AI answers quote sentences like these;
  every figure is one the page already shows (`product.summary.*`).

What moves a young site most is outside the code: links from other sites (the
badge for shops, posts where collectors talk), Search Console and Bing
Webmaster Tools with the sitemap submitted, and time.

## Dashboard

`/dashboard/` is the owner's page for a phone: how the site is doing, in the
site's own look (header, cards with the soft orange border, green for good,
red for bad). The admin home and Insights link to it. It is for staff only:
anyone else is sent to the admin sign-in. Top to bottom:

**It opens at once.** Each card is built by the background reader
(`dashboard.warm`, on its turn every 30 seconds) and the page serves the copy
it holds: every minute while someone has had it open in the last half hour,
every 5 minutes otherwise, so the first open after a while, or after an update
empties the cache, finds a recent copy too. The page builds a card while you
wait only when it is missing or over 15 minutes old (the reader not running),
and `?fresh=1` builds them all. "Updated" says when the oldest was built. On a
copy of the site at live size the page took 5.5 seconds and more on every load
after a minute; it now takes about 25 ms. Most of that was the Things to check
card's count of wrong matches, which loaded every priced product with its
offers to count a handful: it now finds them from plain values in one query and
loads only those (`checks.gap_candidates`). The owner, 7 Nov 2026: "look at why
it takes so long to open the dashboard".

**The compact layout** (Admin, **Site look**, Compact layout; `web/compact.py`,
`web/templates/web/compact/`, `catalogue.SiteLook.compact`): a short list at
every step, after a simpler site the owner liked (9 Nov 2026: "the layout and
speed of the site just makes sense ... Can we retain the bottom product search
bar we have, but can we emulate their layout as much as possible please do
this a version I can turn on and off in admin"). Only the layout is borrowed:
RipRaptor's own colours, words and prices throughout. While ticked it wins over
the new home page; untick to go back. Staff see it any time with
`?look=compact` (the Site look page links it). With it on:

- The home page leads, on a phone or a tablet, with the one small line every
  compact page has under the header ("12,691 prices in stock at 143 UK shops
  · Checked 11 minutes ago", by the in-stock dot). Until 2 Dec 2026 it led
  with the numbers as a big headline beside the raptor, a line under it and
  a green Checked pill; the owner: "I think it makes it look like every
  other Claude produced comparison site", "Let's stick it somewhere that
  Google search can find it", and he chose the quiet line from three
  mock-ups. The headline and its line (`compact.home.title`,
  `compact.home.lead`, his own words in Site wording) stay in the page as
  its heading, out of sight, for search engines and screen readers. A
  desktop screen now does the same (the owner: "I think it cheapens it");
  the slogan moved under the logo. The status line's dot sits on the middle
  of the figures beside it (`--cap-middle`). The header logo grows
  with a phone's width (`--masthead-logo`, from 1.75rem at 360px to
  2.625rem from about 430px, as much as the room beside the menu holds;
  the owner: "I want the circled logo bigger"). Then Today's best deals as a strip of
  small cards (the feed's rail, from its cache), then the sets people want
  now across every game (`popularity.set_demand`, then the newest), each with
  the cheapest price a pack among its products in stock.
- A game's page: its name, how many products are in stock across how many
  sets, its deals strip, then every set it has, newest first, and All
  products. A filtered address (a type, a sort) is the usual list drawn as
  rows.
- A set's page: back to the game's sets, its picture and numbers (products,
  in stock, from a price a pack), its types as chips with All first, then
  each product as one row: picture, name without the set's own name ("Elite
  Trainer Box" under Delta Reign), the cheapest shop (or Pre-order, or Last
  seen at), then the delivered price, how many shops and the price a pack.
  In stock first, cheapest a pack first, then pre-orders, then what no shop
  has.
- Search and every other list draw their products as the same rows.
- Every page but the home page carries one small line under the header, as
  the simpler site does: "14,128 prices in stock at 95 UK shops · Checked 14
  minutes ago" (`compact.numbers`).
- Above every list (a set's products, search, All products, a game's
  filtered list) the product types sit as the feed's small tiles
  (`compact.type_tiles`, `compact_tiles.html`): All first, then each type
  pictured by a product of its kind (on a set's page, by one of the set's
  own, `feed.set_tile_rows`), the chosen one marked and leading back to All;
  the owner, 9 Nov 2026: "product types as icons above". Under them, at the
  right, an In stock switch (`compact_switch.html`, `?in_stock=on`, sent as
  it is flicked and carrying the other choices) keeps only what a shop has
  now ("I also want a in stock slider"); a game's filtered list, which has
  the stock tabs, has no In stock switch. The quick filters and the folded
  panel's own In stock toggle give way to them.
- **Great value** (`?great=on`, the form's `great` field: its own `value()`
  method reads the fields; the owner, 15 Nov 2026: "Can we have a great
  value slider on product listings along with the other two"): on, a list
  keeps only the products whose Price check says Good price or Lowest yet
  (`price_band >= fair_price.GOOD_PRICE`, stored on each product, so it is
  a filter in the query), the green chips on the cards. On a phone the
  three switches share one row in equal parts, a label taking two short
  lines where it must; wider, they sit in a row at the end. The classic
  layout's filter panel has it as a toggle beside 2+ shops.
- Beside it on every list, Best for ripping (`?rip=on`; the owner, 9 Nov
  2026: "a search filter 'best for ripping' cheapest per card ... could we
  colour code based on price rating? ... a slider in that row ... so users
  can slide it on to see if they are picking a good one"). On, the list
  keeps the products you open (their cards can be counted,
  `ordering.CARDS_KNOWN`), the cheapest a card first (on a set's page
  `compact.for_ripping`, the ones a shop has first), and each row shows its
  price a card and its Price check chip, green for a good price or the
  lowest yet and red for a high one, as on the product page. A line under
  the switches says what the list holds and what the colours mean
  (`compact.rip_note`). The folded panel carries the switch, and a game's
  page with it on is that game's list.
- The sort menu says what the switch does: with it on, the menu reads
  Cheapest per card. Turning it on leaves any earlier sort behind (each
  switch has its own form, and Best for ripping's carries the sort only
  while it is on), and a sort chosen while it is on is used: the list keeps
  only the products you open, in that order, and the line under the
  switches says so (`compact.rip_note_chosen`). The owner, 12 Nov 2026,
  with the menu saying Lowest price over a list in card order: "Filter and
  switch aren't putting best for ripping products in lowest to highest
  order".
- A row for anything that holds packs says how many and the price of each
  ("36 packs, £5.00 each", `compact.row.packs`; the owner, 9 Nov 2026: "when
  I looking up booster boxes, I would like to see the pack count").
- A product's name in its set's list drops the set's own name however it is
  punctuated ("Mega Evolution - Delta Reign" against "Mega Evolution Delta
  Reign Booster Box": `compact.short_name` matches words, not characters).
- Small headings and tight rows; the raptor marks stay on the headline, on
  Today's best deals (the hunting raptor) and on Sets people want now (the
  owner: "still have the fun ripraptor icons in some respect").
- The search box and the games stay fixed to the foot of a phone, as the
  feed's. Sets are a row each on a phone, tiles from a tablet up; product rows
  go two across on a desktop.

The numbers and the set lists are worked out once and kept (`compact.kept`),
built again by warm_pages every few minutes, so no visitor waits for them.

**On a desktop screen** (from 64rem, 1024px, wide; the owner, 9 Nov 2026:
"Redesign the desktop homepage ... leaving mobile as it is"). Phones and
tablets are exactly as above: every desktop rule sits inside one
`@media (min-width: 64rem)` query in `site.css`, and the desktop-only parts
are hidden below it.

- The page is wider there: `--page-width` is 80rem (1280px) from 64rem, so
  the header, every page and the footer use the screen.
- The header leads with a wide search box (autocomplete as before), keeps
  Find with Rip and the Watchlist beside it, and moves the places to a row
  under it: a Games menu, then Deals, Drops, Swipe and Guides (when live).
  The Games menu (`header.html`,
  `web/navigation.py`) lists every game with products and All games; it is
  a plain details element, so it opens without script, and site.js closes
  it on a click elsewhere or Escape. On a game's page it carries the game's
  name. The games come from the cache alone (`nav:games:v1`), put there by
  the compact dock and by warm_pages, so no page gains a query; with none
  kept the menu offers All games alone. The bar of game icons is hidden.
- The home page (`compact/home.html`) opens with a short intro ("Find your
  cards. Pay less.", `compact.desk.title`, and its line), the live counts of
  prices in stock and shops compared, and when prices were checked. Under it
  a slim browse bar: game, product type (the types in stock now), price
  band and In stock, sent to the search page as its usual filters
  (`compact.desk`). The phone's headline is hidden there.
- Today's best deals are a grid, three cards to a row and four from 75rem
  (1200px), two rows. Each card adds its game and set, "delivered" by the
  price, the shop with the cheapest price and how many shops have it, and
  Compare prices; the deal line is the same evidence as the phone's.
- Sets people want now are a grid of tiles with their picture in a well,
  12 of them, with a tab for each of the first five games with sets
  (`compact.sets_by_game`, kept with the home page's sets, no query per
  game). Without script each tab is a link to the game's page; with it the
  tab shows that game's sets in place. Browse all games and All {game} sets
  lead on.
- One raptor on the page, on Today's best deals.
- Wording: the `compact.desk.*` entries in Site copy.

**The new home page** (Admin, **Site look**; `web/look.py`, `web/feed.py`,
`catalogue.SiteLook`): the marketing team's redesign of 4 Nov 2026
(`site_redesign/README.md`, their brief) built in beside the usual home
page, not in its place, so it can be tried and rolled back in a tap. With
the switch on, the home page is the feed: the title (Today's best prices;
on a phone it and its line are read out but not shown, so the first screen
holds the tiles, the deals heading and a whole card above the dock),
product type tiles each pictured by a product of its kind in stock that
the most shops sell (`feed.tile_picks`, one query hourly), Today's best
deals (`feed.rails`, every game's at once, cached and warmed with the other
lists): the deals with evidence, by the rules every list uses
(`offers.Summary.is_deal`: a verified 30-day low clearly under the month's
average, or a saving of 5% or more on a next shop in line with the market),
the most popular products first (clicks through to a shop in the trending
window, `feed.click_counts`, one query at build), then the stronger
evidence, then the more shops stocking it, so with no clicks to go on the
strongest deals lead. A product the Price check calls dearer than usual is
left off however big its saving (`Product.dear`, see Price check): the owner,
6 Nov 2026, after a box on the rail opened to a High price chip, "what am I
supposed to believe?". Every card wears a green label saying why it is a
deal (`feed.card.why_*`: "£8.00 less than Northgate Cards", "Lowest in 30
days, 21% under average"). Nothing on the feed is measured
against an RRP; the owner, 5 Nov 2026: "don't show RRP rip offs". Then the
Rip's Deals rail the usual home page has (`views.featured_pick`, with its
disclosure line and the Featured deals setting, less the products on the
rail above), the next drop with its pre-order price, the partners' row,
and, fixed to the foot of a phone, the search box and a bar of the games.
The two rails carry hidden spares and `interest.js` brings the visitor's
own games forward, in the browser, as on the usual home page. On every
landing `feed.js` shows quiet hints in turn, each for a couple of seconds
while the things it points at light up one after another, ended early by
any tap or scroll: on the home page Pick by game by the bar and Pick by
type by the tiles (in the compact layout, Pick by game by the bar), then
last, for about four seconds, a small box under the header's Find with Rip
button ("Need help with your shopping, or just want to ask a question? Ask
Rip") while the button lifts (the owner, 14 Nov 2026); on a game's page Pick a set by its row of sets and Or
pick a type by the tiles; and once a set is picked, as its list comes in,
Now pick a type by the tiles. In the compact layout a game's page has its
own pair, lighter than the rest (the owner, 17 Nov 2026: "very subtle, very
light ... little highlights to say, select your product or pick all
products"): a soft orange label, Pick a set, under the sets heading for two
seconds while the sets light up one after another with a soft orange wash,
then Or see all products under the All products link for two seconds while
the link glows. A list nobody has narrowed yet (All products, or a game's:
no type, switch, search, set or sort chosen) has a pair in the same light
style (the owner, 17 Nov 2026: "highlight the different types of products
line, and then ... say use one of these switches to tailor your search"):
Pick a type under the row of types while they light up one after another,
then Use a switch to narrow the list under Best for ripping, In stock and
Great value while each takes the soft orange wash. On a wide screen Pick a
type goes beside the last type when the whole label fits there, else under
the row at the left. Opacity only; with reduced motion the labels show
without moving and nothing lights. Nothing is remembered between landings (the
owner, 9 Nov 2026: "every time I land on the homepage, I need to see them.
They can go ... I don't need to see them after that"). The wording is
`feed.hint.*` in the registry, `compact.hint.sets` and
`compact.hint.all` for the compact game page, and `compact.hint.types` and
`compact.hint.switches` for a compact list. On a first visit the cookie card covers the
foot of the screen, where the game bar is, so the hints wait for its answer
and the page's return to the top, then show; a tap elsewhere first skips
them. Each step lands with a little movement: a
set chip wears its ring the moment it is tapped, the set or type just
picked settles into place, and the list's heading rises in under the tiles
(transform and opacity only, none with reduced motion). On a phone two
small arrows sit on the dock's edge: down while a section heading is below,
which takes the page to it and names it beside the arrow ("Today's best
deals", "About Pokémon"), and up once the page has moved, which takes it to
the heading before, or the top. A product card's name is not a stop, so
the arrow goes section to section, not down a list product by product.
Partners is not a stop either (the owner, 9 Nov 2026: "Down arrow doesn't
need to go to partners section"). The
down arrow bobs until the page first moves, waits while the hints show, and
both go while the search box has the keyboard up. The owner, 6 Nov 2026:
"the little down arrow when pressed should pop the user down to the next
heading and then maybe an up one to pop them back up"; 9 Nov 2026: it
should show where a tap goes.
`feed.js` adds an arrow at the end of each row while there is more to see,
and a microphone to the search box where the browser can listen (Chrome on
a phone), which searches for what was said. The dock's search box shows
results as you type by the header's own script (`site.js`), above the box.
Its hint, "Search any product", is given the room Chrome keeps for the
invisible clear button while the box is empty, as the header's is.
**Every search box's hint runs past where it does not fit** (`site.js`,
`.hint-glide`): the owner, 23 Nov 2026, "make the message scroll so you can
read it", and 2 Dec 2026, of the header box's "Search by product, set or"
on a product page, "it's always cut off. Sort it out I've asked a million
times". Until then only the dock's moved, to its end and back, resting cut
off at its start, and the header's never did. Now, wherever the words are
wider than the box as measured on the phone itself, they run from their
start to their end and round again, the start following on after a gap,
at a reading pace (`--glide-speed`, 45 pixels a second) with a short rest
at the start (`REST`, 18% of each run), faded at the box's edges
(`--fade-x`) rather than cut through a letter, in the box's own type, on the
line a box's own hint uses (`line-height: normal`, so the two sit at the
same height to the pixel), and only by transform. Only while the box is empty and not listening or
searching; the box keeps its own hint for screen readers. Not with reduced
motion, where the hint ends in an ellipsis, as without script. This is the
one animation longer than 400ms, at the owner's request (`--motion-glide`).
Switching games is a normal page load; in Chrome the feed pages opt in to a
cross-document view transition (the dock stays, the chosen pill glides) and
fetch a game's page as the finger lands on it (speculation rules), so it
feels like one screen changing. A type tile is a link to the list of that
type (`/search/?type=` from the home page, `/games/<game>/?type=` from a
game's page); with the feed on, those pages lead with the tiles, the chosen
one marked and the row stuck to the top, and the list right under them with
the type as its heading, its count, the sort and Clear. A game's page has a
row of its sets above the type tiles (`feed_top.html`, `views.game_detail`
`set_options`, `?set=`), never the home page: the eight people want most
this week as chips, newest first among equals, each with how many of its
products (of the type chosen, if one is) are in stock, then All sets, which
opens every set with a find box on top that narrows them as you type
(`feed.js`). A chip narrows the list in place; the chosen set is a chip that
clears it, All sets beside it changes it, and the sort, the filters and the
type tiles keep it. Once a set is chosen the tiles hold only its own types,
each pictured by one of its own products (`feed.set_tile_rows`, one query).
So Pokémon, Delta Reign, ETBs is three taps (the owner, 6 Nov 2026: "a
dynamic way to filter by collection without overwhelming the page", and 9
Nov 2026: "Pokemon tap, then collections, then type"). With the row there,
the page's usual row of sets further down is left out. What every view of
a game's page shares (its sets with their stock in each type, as one table
for the game and language, `views.game_sets`, and the game's numbers) is
kept for as long as a page is (`views.shared_for_game`), filled when
warm_pages builds the game's page, so a set or a type picked costs only its
own list: on the live site each set's first tap had taken five to seven
seconds (the owner, 9 Nov 2026: "Ripraptor isn't working now"). A tapped
set, like a tapped tile, shows its ring and a sketch of its list at once,
with the old list out of sight until the new one comes. A game's row of
tiles leads with an All types tile (`feed.ALL`, `?type=all`), which opens
the game's whole list (`?set=` alone is a set's whole list, headed by its
name); a chosen type tile leads back out to all of the set. Then the languages
the list holds as chips ready to tap (`views.language_chips`, one query) and
a Filters pill that folds the price band and 2+ shops away. The feed's region is
`data-browse`, so `browse.js` loads a tile's list in place (a sketch of the
list shows while it comes), puts `?type=` in the address, and Back brings
the feed again. The search page's own heading names the type too, and its
sort and filters fold under one button. Each game's page leads with the same top for that game, its search
scoped to the game. From a tablet up the search goes back into the header
and the games are a tab row under it. Every price is a live delivered price
and a saving is only claimed where the data backs it: the product's RRP, or
the next shop's confirmed delivered price, by the rules every list uses.
The chips are the Price check's own verdicts (Lowest yet, Good price). The
icons are the team's original motifs, never a franchise's logo
(`web/templates/web/includes/feed_sprite.svg`). The switch is read from the
cache like the seasonal themes', so no page gains a query; saving it also
lets the game pages (kept whole, `web/pagecache.py`) be built again. Staff
can see either look any time with `?look=feed` or `?look=classic` on the
home page or a game's page; visitors see the one switched on. The owner, 4
Nov 2026: "can we easily roll this back if I don't like it".

**Refresh dots** (`web/refresh.py`, `includes/refresh_dots.html`): five
small dots under the logo on every page, which fill as the next stock
recheck nears and light up in the brand's orange; a tap opens a line
counting down to it, "Rechecking stock in 4 min 32 s", which closes itself
five seconds later (fading first; `site.js`), and "Rechecking stock now"
while it is due. On a product page the recheck is the next read of one of
its shops by the background reader (the soonest `next_read_at` among them,
or the end of a shop's wait after errors, with paused and never-read shops
left out), the dots filling over the hour before it. A product page shows no
dots when they would not be true: no shop of it is read within the hour (one
behind its closed sign waits a day), or the soonest read is more than 15
minutes overdue (`refresh.STALE`), which means the reader is behind and
"now" would stay up for hours. The "checked ... ago" beside each price then
says how fresh it is (a review, 1 Dec 2026: a countdown of 17 hours beside
hourly checks). On every other page
it is the next five-minute rebuild of the page lists (`warm_pages --due`,
at 1, 6, 11... minutes past the hour). No page gains a query: a product
page has its shops loaded with its listings, and the lists' tick is the
clock. The dots are a `details` element, so the tap works without script;
`site.js` counts the seconds down while the page stays open, and on a page
served from the cache. The header sits above what follows it (`z-index`):
with a view-transition name it is its own layer, as the feed's tiles row
is, and the later layer painted over the line until it was. The wording is
`site.refresh.*` in the registry. The owner, 6 Nov 2026: "5 dots to
accumulate under the RipRaptor logo to show when the prices are next
going to be refreshed, so users who are trying to get the latest deal
before it sells out know it's looking for them"; 7 Nov: "I just want it
to say rechecking stock in x seconds".

**Find with Rip** (`web/find.py`, `/find/`): the guided search, Rip's head
in the header while the new home page is on (a soft orange pill, the one
button in the menu; a phone says Find under it), one question a screen for
a visitor who does not know where to start: the game, the product type in stock for it,
the newest sets with that type in stock (or any set), and what matters
most, which is the list's sort. Every answer is a plain link carrying the
answers so far in the address (`?game=&type=&set=&want=`), so it works
without script and Back goes back a question; with all four the view sends
the visitor to the game's or set's page, filtered and sorted, which opens on
what is in stock, best first. Rip asks each question from a speech bubble,
the option cards arrive one after another, and in Chrome one question
cross-fades into the next. The wording is `find.*` in the registry.

Find opens with a choice (`find.start`, no answers in the address): **Find
something to buy** (`?go=find`, the four questions above), **Build a
shopping list with Rip**, and **Your shopping list** with its count when
there is one. The owner, 14 Nov 2026: "when you get on to find, here will
say what you're looking for, or you're looking to build a shopping list".

**Build a shopping list with Rip** (`web/rip_list.py`, `/find/list/`,
`web:find_list`): the visitor types what they want ("2 Surging Sparks ETBs
and a booster bundle", up to 300 characters, tidied like an Ask Rip
question: no email addresses, links or long numbers). Claude (the Ask Rip
model, thinking off, the answer as JSON in a fixed shape) says only what to
search for and how many of each, at most 10 things and 10 of each; it never
names a product, a price or a shop. The site's own search
(`catalogue/search.py`) finds up to three products for each, those someone
sells first, with the cheapest delivered price, the shop and when it was
checked; a search that finds nothing is tried a word shorter. The visitor
ticks one for each (or None of these), sets how many and presses Add to my
list (`/shopping-list/add-many/`); a thing nothing matched offers Search for
it. It is the Claude page's Ask Rip job: its switch, its monthly limit, its
model and its questions a day, one list counting as one question; the same
words again are answered from the cache for a day, free. Each request is a
`ClaudeAsk` (kind ask, row key `list`) with its cost. Plain forms, so it
works without script; the page is private and noindex. The wording is
`find.list.*`.

**General requests** (the owner, 14 Nov 2026: "find booster packs at a low
price" came back with nothing; "It can't handle much can it?"). Rip's reply
has a `browse` part as well as the named products (`rip_list.BROWSE`):

- What it holds: the kind of product, the game, a set by its listed name,
  the language of the cards, a sort (cheapest, cheapest per card, best
  value, biggest saving, lowest in 90 days, newest), a price band and in
  stock.
- The language (the owner, 15 Nov 2026, said "find me cheap Korean Booster
  boxes" and got every booster box: "Not good result") is one of the list
  filter's own (`catalogue.languages.FILTER`: English, Japanese, Chinese,
  Korean, Other languages) and opens the list with `lang=` set. The page
  says "Korean only." under the heading (`browse.understood.lang`) when Rip
  opened it. A language with nothing in it says "Nothing matches these
  filters", never the whole list.
- The search box reads a language the same way (`search.read_language`;
  the owner's What people ask page, 2 Dec 2026: a quarter of the questions
  were about Japanese, Korean, Chinese and Thai products, "Korean black
  bolt", "Chinese 151"). Korean or KR, Japanese, JP or JPN, Chinese, CN or
  simplified or traditional Chinese, English or ENG pick that language, and
  Thai, Indonesian and the European languages pick Other languages. The
  word is left out of the words matched, so a product whose language came
  from its set or its script, not its name, is found; before, a search
  that found nothing dropped the word and listed the English ones. The
  results say "Korean only.", a language chosen on the page wins, two
  languages named pick none, and "Japan" alone is not read (shops write it
  in names that are not about the language). Search as you type keeps to
  the language too.
- A product type the words name is the type filter too (the owner, 4 Dec
  2026, of "Delta reign booster box", which listed six products, a bundle
  built round the box first: "if it knows that it's matched Booster Box ...
  should it just filter to Booster Box there?"). The search already read the
  type for the trail above the heading (`search.understand`); the list now
  opens with that type chosen and says "Booster boxes only."
  (`browse.understood.type`). Only while a product of that type matches the
  words, so it never empties a list, and never over a choice made: a type
  chosen by hand, or All. On such a search every link that clears the type
  (the All tile, the chosen tile, the quick filter, Clear filters) says
  `?type=all` (`views.ANY_TYPE`), and the switches carry it on, so the list
  does not snap back to the type read from the words. The chosen tile is
  brought into view when it sits past the edge of a phone (feed.js). "bb" is
  not read as a type: it is said of booster boxes and of booster bundles.
  The risk taken: a product filed under the wrong type is not in the
  narrowed list, though All still shows it.
- Opening or ripping ("packs to rip", "best for opening") turns Best for
  ripping on (`rip=on`; the owner, 15 Nov 2026): only products to open,
  the cheapest a card first unless another order was asked for ("cheapest
  packs to rip" stays in price order). "Cheapest booster packs" on its own
  opens them in price order.
- A list Rip opened with no game that holds several ("Korean booster
  boxes") asks "Which game?" under the heading (`views.game_choice`,
  `browse.rip.which_game`): All games, the list in view, then each game with
  how many it holds, the most first. A tap keeps the rest of the request;
  the list below stays whole, so nobody waits on the question.
- `read_browse` keeps only what matches the site's own filters, and
  `browse_url` turns it into the site's own list: a set's page when one was
  named, else the search page, with "Rip found these for ‘…’" under the
  heading (`asked=`, `browse.rip.asked`).
- A general request alone opens that list straight away (`list_target`). A
  voice search or photo does the same (`found_target`). With named products
  as well, the choices page shows them and a link to the rest
  (`find.list.browse`).
- A request Rip finds nothing in gives the question back, as a failure
  does.

**The owner is never held to the day's questions.** While logged in to
Admin (staff), Ask Rip, the list builder, photo search and voice search are
not counted (`askrip.is_owner`), so testing never runs out. It still sits
under Ask Rip's switch and monthly limit.

Two more ways to ask (the owner, 14 Nov 2026: "add a microphone option as it
could take a while, and upload a shopping list photo"):

- **A photo of the list.** The form is multipart with a plain file field,
  so it works without script. `rip_list.photo_jpeg` refuses files over 15 MB
  (`PHOTO_MAX_BYTES`), over 60 megapixels or not JPEG, PNG, WebP or GIF. A JPEG is decoded at a half, a
  quarter or an eighth of its size by its longest side, so a long thin one shrinks as far as a square one,
  and nothing over 16 megapixels (`PHOTO_MAX_PIXELS_FULL`) is ever decoded, whatever shape the file says it is.
  It then turns the photo upright from its EXIF note and shrinks it to 1568 pixels on
  its longest side. Claude gets the picture plus any words. The photo is
  never saved, only the products read from it (the `ClaudeAsk` row's
  evidence says `"photo": true`). It counts as one question, the same photo
  again is free from the cache, and a visitor with no questions left is
  turned away before the photo is opened. The spending check allows for the
  picture's tokens (`PHOTO_CHARACTERS`). With script, `ask-input.js` makes
  the field a button, shows a small copy of the photo with Remove photo,
  and shrinks the photo in the browser before upload, so it sends in a
  moment on phone data.
- **Speak instead of typing.** A microphone button beside the list
  builder's box, and inside the right end of a product page's Ask Rip box.
  It uses the browser's own speech to text (`SpeechRecognition`). It is
  hidden until `ask-input.js` finds the browser can do it, so it never shows
  where it would not work (Firefox, for one). The words go into the box to
  check and send, and the site only ever receives the words. Wording is
  `askrip.voice.*`.

**Voice and photo search in every search box** (the owner, 14 Nov 2026:
"make sure on all search boxes we have voice or image search"). The header
search, the large search (old home page, a gone product, the page for a
missing address) and the bottom search bar each have a microphone and a
camera beside their Search button (`search_form.html` `.search__end`,
`feed_dock.html`). Their sizes and the room the box keeps for them are
tokens (`--search-tool`, `--search-header-button` and the like).

Every step of a voice search shows (the owner, 14 Nov 2026: "If nothing
visible happens, they assume it's broken and try again"). All of this is in
`ask-input.js`:

- **Tap.** The microphone turns solid orange with a ring pulsing out from
  it (`voice-pulse`) before the browser has even asked for the microphone.
  The box says "Listening. Say a product or set." The camera and the go
  arrow step aside and the words go a size smaller, so the sentence fits a
  phone's box.
- **Talking.** The words appear in the box as they are heard.
- **Stop.** Listening stops about a second after the last word
  (`QUIET_MS`, and the browser's speechend), not when the phone gives up,
  or after eight seconds of nothing at all. "I didn't catch that" or
  "allow the microphone" shows in the box itself.
- **Searching.** The box says "Searching for ‘cheap delta booster packs’"
  with a spinner in place of the search glass (`voice-spin`), and the
  microphone is locked until the next page. The back button brings the
  box back ready.
- **Reduced motion.** The ring and the spinner stay still for those who
  ask for less movement.
- Ask Rip's and the list builder's boxes get the same orange and their own
  Listening words (`askrip.voice.listening_*`).
- **The words grow the box** (the owner, 14 Nov 2026: "As the words are
  captured the text box should expand as more words fill it until the
  message exceeds an acceptable length"). A one-line search box shows the
  words heard in an orange panel over itself that grows to about four lines
  (`.voice-words`, `--voice-words-max`), the latest words in view; the
  bottom bar's grows upwards. A textarea with `data-grow` (the list
  builder's, the Ask popup's) grows itself to `--ask-box-max`, then scrolls.

**The Ask popup** (`web/templates/web/includes/ask_sheet.html`, opened by
`ask-input.js`). The owner, 14 Nov 2026: "Find button on header should be
changed to ask ... it should act as a toggle ... blurs the current page and
then presents the user with the search box", with icons for building a
shopping list and for the list itself, and the step by step helper kept as
a third icon. The same day he liked a mockup from another chat and picked
what to take from it: the sheet shape, the suggestions and send arrow, the
listening view, no dead end when misheard, the product page version, the
list count and today's top deal.

- The header's button says Ask Rip (Ask on a phone, `feed.find.*`). With
  script it opens and closes the popup over the blurred page; Close (the
  cross), a tap on the blurred page and Escape close it too. The header
  stays sharp above the blur (`html.has-ask-sheet`), so Ask can be tapped
  again. Without script it is still a link to `/find/`.
- **A phone** gets a sheet from the foot of the screen with Rip sitting on
  its top edge (`--ask-sheet-rip`, `--ask-sheet-peek`), the white of his eye
  showing. Since 15 Nov ("Ask me anything" on the left, "Rip should have a
  speech bubble ... he should move like he does on ask rip section") he is
  the Ask Rip box's own drawing (`rip_bot.html` with `rip_id="-sheet"`, so a
  product page drawing him twice keeps each clip id its own; the suffix is
  in `scripts/build_rip.py`), swaying and blinking while he waits, leaning
  in while something is typed or said and thinking while it is looked for
  (`data-mood` on the panel). His word is in a white speech bubble beside
  him (`askrip.sheet.hello`, "Hi"), which steps aside when he thinks. The
  heading reads Ask me anything, from the left. Five examples take turns
  in the empty box every 3.5 seconds, "Try: ETBs under £50"
  (`askrip.sheet.example_1` to `_5`, `askrip.sheet.try`), never over the
  microphone's words or what is typed.
- **Nothing cut off** (the owner, 15 Nov 2026, of the first bubble and an
  example that wrapped out of sight: "The speech bubble isn't good quality
  the text isn't fitting in the box"). An example shows only if it fits
  the box on one line, measured in the box's own type: with "Try:" where
  there is room, alone where there is not, passed over if still too long
  (keep them to about 24 letters; a test holds the defaults to that). The
  box has no scrollbar until its words pass its tallest (`grow`). The
  bubble sits clear of Rip's nose, level with his mouth, with a drawn
  tail so one soft shadow follows the whole shape (`--ask-bubble-*`); its
  foot is a fixed way above the sheet, so a longer word wraps and grows
  up. Rip's neck sits on the sheet's edge whatever his size
  (`--ask-sheet-peek` is 81% of `--ask-sheet-rip`). It all fits a
  phone's screen without scrolling (the owner: "no excuse for this to not
  all fit"), checked down to 360 by 640; a swipe down on its top closes it
  (only its position changes while the finger moves). **Wider screens**
  get the same panel centred under the header.
- **One box**, typed or spoken, with the microphone and the camera. The
  arrow that sends it shows once there are words; Enter sends it too
  (Shift and Enter is a new line). It goes to `/search/voice/` with
  `via=typed`, so Rip reads it as he reads a voice search, sharing the
  voice allowance (30 a day, the owner exempt). The results say "Rip found
  these for ‘...’" rather than "You said".
- **Suggestions** under the box: two searches the owner edits in Admin
  (`askrip.sheet.chip_1`, `chip_2`; empty hides one) and New releases (Out
  now on the drops page). A photo is the camera in the box. They are plain
  links to their results, read as a search box reads them, so a tap costs
  Rip nothing. Change the searches as sets come and go.
- **A tap shows at once** (the owner, 14 Nov 2026, after tapping ETBs
  under £50: "a delay happened and I felt unsure what was happening I
  needed feedback"). Anything tapped in the popup turns a spinner, the
  rest step back, and the heading says "Searching for ‘ETBs under £50’" or
  "Opening Build a shopping list" (`askrip.sheet.opening`) until the page
  comes. A screen reader hears the same.
- **The suggested searches start as the popup opens** (`data-ask-ahead`):
  Chrome renders them in the background (speculation rules, given the
  page's own nonce for the content security policy), another browser
  fetches them, and nothing happens with Save-Data on. They carry
  `from=ask`, so `views.search` never counts them as searches people
  typed, and a page fetched ahead counts as a view only once it is shown
  (`site.js`), so Insights stay true.
- **Today's top deal**: the first of the home page's Today's best deals,
  with its delivered price, shop, why it is a deal and when it was checked,
  in a short row (`ask_pick.html`: the name in two lines at most, the rest
  one line each; a long shop name is cut, the checked time never).
  `web.feed.build_rails` keeps it in a small cache entry of its own
  (`feed.TODAY_KEY`, no longer than the rails may be served), so a page
  reads one card, never the rails, and gains no query. Not "biggest price
  drop": that would show a wrong listing as a bargain.
- **Three ways in**: Build a shopping list (`/find/list/`), Your list
  (`/shopping-list/`, "Your list (2)", the header's own count from the
  `rr_list_n` cookie, filled in by `site.js`) and Shop with Rip
  (`/find/?go=find`, the guided questions).
- **Listening view.** The popup's microphone turns it into Listening, "Say
  a product or set. I stop when you do.", the words as they come in the
  box, a big stop button with a pulsing ring and "RipRaptor only gets the
  words, never the recording." Once the words are heard it says Searching
  and the stop button becomes the spinner, so nothing jumps. The
  microphone tells its box what it is doing with a `ripvoice` event.
- **On a product page**, while Rip takes questions there, it opens on that
  product: its cheapest delivered price and its five one-tap questions,
  which go to the Ask Rip box in the price box (`ask.js`) as the questions
  at the top of the page do, so the popup closes and the answer shows
  there. A typed question is put in that box and sent from it. Ask about
  something else shows the search.
- Words are `askrip.sheet.*`. It only shows where the header shows Ask (new
  home page or compact layout on).

**A search that finds nothing** is never a dead end (`browse.html`): after
speaking it asks "Did I hear that right?" and shows what the phone heard in
a box to change it, with Say it again (where the browser can listen) and
Type it; a typed search shows You searched for. Under it, Popular right
now: three products people are opening this week (the Deals page's
Trending, `views.NO_LUCK_POPULAR`) with their delivered prices and when
they were checked. Words are `browse.no_results.*`.

**Small talk** (the owner, 15 Nov 2026: "if someone asks Rip ... if he's
having a nice day or something just casual, can you allow Rip just to send a
message back? ... it still takes away their allowance"). Rip's reply has a
`chat` part: for a greeting, how are you, thanks or anything else that is
not shopping, a short reply in his own voice (one or two sentences, at most
`CHAT_MAX` characters, offering to find something), only when nothing to
buy was asked for. `read_chat` tidies it as answers are (no dashes or
exclamation marks) and drops any with a price, a link or an address.

- From the Ask popup, a search bar, the microphone or the list builder, a
  reply opens the Find page with it in Rip's bubble, what was said under
  it, and the box to ask him for something (`kept_chat`,
  `find.list.chat.you_said`).
- It opens with Rip's own "Chirp." (`askrip.chat.chirp`, as he says it in
  the marketing; the owner, 15 Nov 2026), and his speech bubble over the
  Ask popup says Chirp too (`askrip.sheet.hello`). A Chirp he writes
  himself is taken off, so it is said once. Both are edited in Admin.
- In the Ask popup, with script, the reply shows in the popup itself (the
  owner picked it on 15 Nov 2026): `ask-reply.js` sends what was typed, or
  what the microphone heard (`ripask`), to `/search/voice/` as the popup's
  own request (`X-Rip-Sheet`), which answers JSON: Rip's reply, Chirp
  first, or where to go, which opens as before. `ask-input.js` shows it
  (`ripreply`) in a quiet card over the cleared box, Rip happy and the
  microphone ready again (`ripdone`), and today's deal steps aside so the
  popup still fits a 360 by 640 phone. `ask-input.js` itself never sends
  anything; anything wrong on the way opens the page as the form would.
- It is one of the visitor's Ask Rip questions, wherever it was asked
  (`count_question` in `hear` and `make`, kept in the cookie by
  `keep_count`). The same words again are answered from the cache, free.

**eBay health** (Admin, `/admin/ebay/`, `web/ebay_health.py`; the owner,
15 Nov 2026: "an ebay health check is it updating often enough, how many
products on the site, how many ebay products are cheapest, with a link to
see those products, how many legit clicks. Maybe add a seller rating config
button"). Made plain on 24 Nov 2026 (the owner: "simplify the ebay health
menu for me and keep the log for you"). One page, linked from the Admin home:

- At the top, one verdict: Up to date, Behind (more than 5% of the eBay
  items in stock on the site's products past the hours a price counts for,
  or no check for 90 minutes, which is one hourly search missed) or Not
  updating (nothing checked inside those hours), with one line saying why.
- Three numbers: eBay prices showing, hidden until checked again, and the
  last check.
- When the verdict is not Up to date, why (the owner, 16 Nov 2026: "something
  is wrong"; `ebay_health.reasons`): the background reader stopped or never
  started, Pause all on, eBay paused, eBay waiting after failed tries until a
  time with eBay's own last error, eBay's read due over 30 minutes without
  starting, or every item checked in the last day marked out of stock. Try
  eBay again now clears eBay's wait and makes it due, as Read now does on
  Crawl health.
- Test eBay now (below), then four folded sections (`<details>`, so they open
  without JavaScript): Where eBay is the cheapest (cheaper than every UK
  shop, a tie going to the shop, or the only price, with the best shop
  price, the saving, the seller and when it was checked, 25 at first and See
  all for every one, which opens it); Clicks to eBay (people's clicks today,
  in 7 and 30 days, never a robot's or a direct hit, to an item and to
  eBay's search, beside every shop's, linked to the clicks); Seller rules;
  and Log to copy, last. With no eBay price counting, the cheapest list says
  so rather than "eBay is not the cheapest".
- `ebay.seller_rules` falls back to the defaults if the database cannot
  answer, so the rules can never be what stops eBay's searches.

- **Log to copy** (the owner, 16 Nov 2026, asked to run a command on the
  server and paste what it printed: "why aren't you producing an output log
  I could screenshot to you or a log that would show in the admin area that
  I could copy and paste to you"). The last section of the page is one box of
  plain text with a Copy the log button (`web/static/js/copy-log.js`; without
  JavaScript the box is selected by hand). It holds, from
  `ebay_health.log_text`: the verdict and reasons; the background reader's
  heartbeat, jobs and what it last planned (the jobs running, the queue, what
  eBay is due, and whether the import lock is free or refused and why); eBay's
  own row; what eBay last said was left of the day's searches; eBay's items on
  the site's products by how long ago they were checked; the last Test eBay
  now; the last 6 searches with their errors; and the reader's own log. No key or token is in it: the
  value of any setting that reads as a secret and every email address are
  taken out of each kept line and of the finished text (`worklog.scrub`).
- The reader's own log is `catalogue/worklog.py`: `run_worker` installs a
  handler that keeps every warning and error (with the end of its traceback)
  and every line about eBay, the import lock or the reader starting, in
  `reader.log` in `RIPRAPTOR_CACHE_DIR`. A file, not the cache, because the
  update command clears the cache and the lines from before an update are the
  ones wanted. It is trimmed to 600 lines when it reaches 1,200. The reader
  logs each eBay read (this hour's search and what it updated), and reads
  kept waiting over 5 minutes for the import lock,
  with why, every 10 minutes until the lock is free. What it last planned is
  a snapshot in the cache (`worklog.note_plan`), written every minute.
- A lock file that cannot be opened no longer stops every job being started:
  reads wait, checks go on, and the log says why (`ImportLock.acquire`).

**eBay searched every hour, 16 Nov 2026.** Test eBay now and the log showed
eBay answering the item lookup at its right address with "Access denied,
Insufficient permissions": the bulk lookup is a limited release this
application does not have. So a price is kept up to date only by searching
for its product again, from the same daily allowance of about 5,000. The
search is now spread over every hour, the most viewed products first, with
the last search that worked tried first, and an eBay price counts for 24
hours. Since 24 Nov 2026 the item checks between searches are not tried at
all (below).
Toys that carry a card game's name (`ebay.NOT_THE_THING`: Jazwares, Wicked
Cool Toys, Funko, Lego, figures, plush, "58 pieces") are never taken for a
card product: Jazwares' figure advent calendar was the Holiday Calendar 2024
card box at £31.90 (the owner: "These aren't the same thing"); the hourly
tidy hides such a listing already saved.

**eBay's item lookup was asked at the wrong address, 22 Oct to 16 Nov 2026.**
(History: since 24 Nov 2026 the bulk lookup described here is not used at
all.)
The owner's Log to copy showed it: "refreshing 1966 known listings", then "0
known listings still live", and two minutes later the search found 262 of 262
products live, with all 5,000 of the day's lookups unused. The bulk lookup
(`ebay.ITEMS_URL`) asked `/item/get_items`, which eBay does not have; its
address is `/item/` with the ids, URL-encoded, in `item_ids`
(`ebay.items_address`). eBay answered "not found" every time, and the code
read that as "this listing has ended". So each daily run searched for every
product again and ran the day's searches out, the checks between runs marked
live listings out of stock, and from 15 Nov every listing was on the ended
list and nothing was checked. What changed:

- The address is eBay's own.
- A "not found" is believed only from a lookup that has shown an item in this
  process and has not said `DOUBT_AFTER` (10) items in a row do not exist.
  Unbelieved, nothing is marked out of stock or put on the ended list, the
  lookups wait 30 minutes and the page shows eBay's own words
  (`ebay.LookupUnusable`). The daily refresh stops at ten the same way and
  searches instead, where it spent twenty minutes and thousands of lookups.
- The same for an item the lookup shows that cannot be read as an offer (no
  price in pounds, no UK postage, a seller below the rules): believed only
  once the lookup has given an item that did read as one. eBay's documents
  say the bulk lookup returns fewer details than the search; if those are too
  few to price an item, nothing is marked out of stock, the daily refresh
  searches instead, and the page lists what eBay sent.
- A lookup eBay will not serve (403, a 404 that names no item, 400) is never
  an ended listing either: the lookups wait an hour and eBay is not backed
  off, so its daily search is not delayed. eBay's documents call this lookup
  a limited release for chosen partners, so this can happen at the right
  address too.
- **Test eBay now** on eBay health (`ebay.self_test`) asks eBay for a token,
  the day's searches left, one search for the product of the newest eBay
  listing in stock and the one-item lookup for that listing, and shows
  eBay's answer to each, on the page and in the log to copy. It spends two
  of the day's searches and changes no listing.

**Why eBay stopped updating, 16 Nov 2026.** (History: the item checks named
here were removed on 24 Nov 2026.) Two more faults stopped eBay's item
checks with no error anywhere:

- A shop due a read is not probed, since its read sees every listing. eBay
  is due its read every hour (the daily search, handed back the rest of the
  day), and while that read could not start (another command holding the
  import lock) every eBay check waited with it. eBay's checks now go on
  while its read is waiting (`Worker.plan`); while eBay is actually being
  read they still wait, one job per shop.
- An item eBay once said had ended was never checked again, even after the
  daily search found it in stock, so its price stopped counting four hours
  after each search. Such an item is now checked like any other and leaves
  the ended list once eBay shows it (`ebay.check_listings`,
  `ebay.forget_ended`); an ended item out of stock is still left alone.
- Seller rules: the least positive feedback (50 to 100%) and number of
  ratings a seller needs, saved in `EbaySettings` and used for every offer
  (`ebay.seller_rules`, cached, cleared on save). The defaults are the old
  95% and 50. The page says how many prices showing now are below the rules;
  each is judged again when its product is next searched, within 20 hours.

**What Rip couldn't find** (Admin, `/admin/rip-wants/`, `web/rip_wants.py`;
the owner picked it on 15 Nov 2026). What people asked Rip for that the site
does not have, over the last 7, 30 or 90 days, from the requests already
recorded (`ClaudeAsk` kind ask from the list builder, photos, the microphone,
the Ask popup and the search bars); nothing new is kept:

- Products Rip named that the site's search finds nothing for now
  (`rip_list.matches`), the most asked first, with the latest words for
  each: the products and shops to add next. Closest on the site names the
  product that comes nearest (`rip_list.closest_matches`, for the first
  `NEAR_SHOWN`), which Rip now offers as a choice: when it is the one asked
  for, the product is on the site under other words (20 Dec 2026: Gem Pack
  Vol 7 was listed while on sale).
- General requests with nothing in stock now ("Elite Trainer Box, Korean"),
  each linked to its list.
- What Rip could not read as anything to buy (small talk left out), newest
  first.

At most `CHECKED` products and requests are checked against the catalogue
each time, so the page stays quick.

**Story deals** (Admin, Site, `/admin/story-deals/`, `web/story_deals.py`;
the owner, 22 Nov 2026: "I need a list of ebay products to add to my insta
stories easily ... a one tap carousel of great deals where I can customise
the advert slightly if I need to"). Products in stock whose cheapest
delivered price is an eBay seller's (or any seller's, with Every seller) and
whose Price check says Good price or Lowest yet, the lowest yet first, at
most 30. A doubtful price is never offered. Each is a card in a row that
swipes sideways, with the story picture the product page's Share to story
makes (`share.story_image`), the price, the eBay seller and their feedback,
and when it was checked.

- **Only fresh eBay prices** (the owner, 24 Nov 2026: "the products offered
  are. Sometimes really old"). An eBay price counts on the site for 24 hours,
  but an eBay item sells in hours, so a story offers one only when it was
  checked in the last 3 hours (`story_deals.FRESH`). A shop's price is not
  held to this. The page says how many eBay deals wait for a fresh check.
  The hourly eBay search keeps them fresh: the deals this page can offer
  (`ebay.deal_ids`) are searched again every 2 hours, before everything else
  and with at most a quarter of the hour's searches (`ebay.DEAL_EVERY`,
  `ebay.DEAL_SHARE`).

- **Share to story** hands the picture to the phone's share sheet, where
  Instagram offers Stories, and copies the product's link for the story's
  link sticker (`story-deals.js`; a web page cannot fill the sticker in). The
  link is tagged `utm_source=instagram_story`, `utm_campaign=story_deals`.
  Each picture is fetched as its card loads, so the sheet opens at once on a
  tap. Without script the button saves the picture and the link is there to
  copy.
- **The advert can be changed a little**: the words on the photo's badge (24
  characters at most, in place of the Price check's) and a line of the
  owner's own under the price (40, in place of what it is under the RRP).
  The picture follows as they are typed; without script Update the picture
  reloads the page. They are his words, drawn as typed; the price, the shops
  compared and the checked time stay the site's own. The product page's own
  story picture is never one with his words on it (kept apart in the cache).
- **Picture look**, a row of links over the deals: Today's (the season that
  is on, what a visitor's Share to story gives), Plain, and each season, so
  the owner can make Christmas pictures ahead or leave a season off. The
  look chosen is kept by the forms and the seller links (`?theme=`).
- Staff only, never for editors, never cached or indexed; the picture
  (`/admin/story-deals/<slug>/story.png`) too. The same queries however many
  deals.

**What people ask** (Admin, `/admin/people-ask/`, `web/people_ask.py`; the
owner, 20 Nov 2026, planning how RipRaptor becomes the UK price benchmark:
"We need to solve a problem that exists"). Everything visitors asked over the
last 30, 90 or 180 days, sorted into the problems they have: fakes, reseals
and safe sellers; delivery and the total cost; resale value and investing;
buy now or wait; RRP,
pre-orders and release dates; stock and restocks; is it a fair price; what's
inside; which to buy; languages; and looking for a product. Read from what is
already kept, nothing new: questions typed to Rip on product pages, the
one-tap questions, Rip's requests from the list builder, microphone, Ask popup
and search bars, the site's searches (scanners' probes left out) and visitors'
messages. Each goes under the first problem its words match (`THEMES`, word
rules, no Claude, so it costs nothing to open). Problems are ranked by what
people raise in their own words; the one-tap questions are ones we offer, so
they are counted but do not rank. Each problem shows up to 8 examples in
people's own words, with email addresses, links and long numbers taken out
as Rip's questions are. A Log to copy at the bottom has the whole page as
text to paste to Claude. Four queries however many questions; staff only,
never for editors, never cached or indexed.

**Ask Rip to watch a price** (the owner picked it on 15 Nov 2026). Rip's
reply has `watch` ("price" or "stock") and `watch_price`: "tell me when the
Prismatic ETB drops under £50" names that one product with `watch` "price"
and 50. From the list builder, the Ask popup, a search bar or the
microphone it opens that product's own price alert with the price filled in
(`?track=50#track`, the form the product page already has), or its back in
stock alert (`#alert`) for "tell me when it is back" (`rip_list.watch_target`).
Nothing new is kept: the alert forms are the product page's own. A product
the site's search cannot find, or several products, go to the usual list.

**Does Rip earn his keep** (the owner picked it on 15 Nov 2026). When Rip
helps someone (answers a product question, finds products or a list, or
replies to small talk), `askrip.mark_helped` notes it in the cache under the
day's one-way visitor token that a shop click carries already. A shop click
from them later that day is saved with `OutboundClick.via_rip`, and the mark
goes with the cache: nothing else is kept. The Claude page's Ask Rip part
says how many people's clicks came after Rip helped this month and today,
beside what Ask Rip cost and so about what each click cost, linked to the
clicks (Clicks to retailers, filtered by After Rip helped).

**Rip in the search bar** (the owner, 15 Nov 2026: "build the same ask rip
technology in to the search bar"). Every search bar (the header's, the home
page's, the phone's bar at the foot) sends its words to `/search/voice/`
with `via=box`, which decides in one quick query:

- Words that name products the plain search finds ("surging sparks etb",
  "cheapest delta packs") go straight to the search, instant and free
  (`views.plain_finds`, read as the search page reads them).
- Words that ask for more than a name go to Rip, as the Ask popup does:
  a language, opening or ripping, or who it is for (`rip_list.REQUEST_WORDS`,
  `reads_as_request`: "cheap Korean booster boxes", "packs to rip", "a gift
  for my son"), and anything the plain search finds nothing for. The list
  opens with "Rip found these for ‘…’".
- Rip's searches share the voice limit (`VOICE_PER_DAY` a person) and Ask
  Rip's switch and monthly limit, and show on the Claude page as their own
  row (`search`). The same words again are answered from the cache, free.
  When Rip is off, at a limit or busy, the plain search runs.
- On a submit the box shows the spinner a spoken search does, keeps the
  words, and locks until the next page (`site.js`). The script's own links
  (all results, recent searches) are plain searches (`data-plain-search`),
  so a tap on one, or a page prefetched ahead, never reaches Rip. Without
  script the form works the same, through the server.

Rip's side of a voice search:

- One product said ("cheap delta booster packs") opens its search with the
  order or limit said. Only several named products open the list builder.
- Rip can set an exact price limit (`max_price`, read by `rip_list.limit`).
- He is told to keep names such as "pikachu" in the product's search
  rather than drop them for a general list.

- The **microphone** uses the same `ask-input.js` code as Ask Rip's boxes,
  now loaded on every page (`feed.js` lost its own copy). In a search box
  (`data-voice-submit`) it acts as soon as it hears words. It sends them to
  **Rip** (`data-voice-ai`, `/search/voice/`, `web.views.voice_search`,
  `rip_list.hear`). The owner, 14 Nov 2026: "surely the ai can know the
  list of products and has intelligence built in to the model that knows
  what words sound like other words".
  - Rip reads the words as the list builder does, told they may be
    misheard and given every set we have products for (`rip_list.set_lines`,
    a line a game, newest first, kept ten minutes). So "delta rain" is
    Delta Reign even though the set is newer than his own knowledge.
  - One product opens its search, with "You said ‘…’" under the heading
    (`browse.voice.said`). Several open the list builder's choices.
  - It has its own allowance, 30 a person a day (`rip_list.VOICE_PER_DAY`,
    counted under a one-way hash of the internet address), not the five
    Ask Rip questions. It sits under Ask Rip's switch and monthly limit on
    the Claude page (row key `voice`), and the same words again come free
    from the cache.
  - Whenever Rip cannot answer (off, at a limit, busy, failed, nothing
    found) the plain search runs on the words heard, with its sound-alike
    fix, so a voice search never ends at a dead end.
  - The prompt, set list included, is marked for the API's prompt cache,
    so a request pays in full only for the few words asked. The list
    builder and Search by photo get the same set list.
- **Rip on a search that found nothing** (`web/rip_help.py`; the owner,
  2 Dec 2026: "rip should kick into any search that ends with no matches and
  try and help. Make that search good for the user"). The no results card
  shows its usual help at once. In a browser its script then asks Rip
  (`/search/help/`, `views.search_help`, with the header `X-Rip-Help: 1`):
  the raptor's line says "Let me have a look for you.", then what he thinks
  the words meant (a single card and its set, a set the site has no
  products for, something it does not compare), and up to four of the
  closest products someone sells now go under "The closest we have", in
  place of Popular right now. Rip only names searches; the site's own search
  finds the products (`rip_list.matches`), with its own prices. His line
  never carries a price, a link or an address (`rip_list.read_chat`).
  - Never for robots: only the script asks, a named crawler or anything not
    passing as a browser gets nothing (`response_times.caller_of`), and
    `/search/` is out of robots.txt.
  - It shares the voice searches' allowance (30 a person a day), never the
    visitor's Ask Rip questions, under Ask Rip's switch and monthly limit
    (row key `no_match` on the Claude page). The same words are answered
    from the cache for a day, for everyone, free.
  - Off, at a limit, busy or failed, the card simply stays as it was.
    Wording is `browse.rip_help.*`.
- The **camera** opens the phone's own choice of camera or photos at once
  (the owner, 1 Dec 2026: "make it open camera or photo gallery not take to
  another page"; `ask-input.js`, `data-photo-search`). Search boxes sit on
  cached pages that cannot carry a form token, so while the picker is open
  the script asks Search by photo for one (a GET with `X-Photo: 1`, which
  answers `{"token": ...}`, empty when Ask Rip is off or the visitor has no
  questions left). The chosen photo is shrunk and posted there with the
  token and the same header, which answers `{"go": address}` in place of a
  redirect; the box says Rip is looking, as a voice search does, and the
  page then goes to that address. No token, or any failure, opens Search by
  photo, which says why. Without script the camera is still a plain link to
  **Search by photo** (`/find/photo/`, `web.views.search_photo`), whose page
  says a photo search uses one of the visitor's Ask Rip questions. With the
  script the visitor no longer sees that line before the photo is sent.
- **A box in another language** (the owner, 25 Dec 2026, of a Chinese box a
  photo missed and a barcode scan found). Rip also reads the barcode's number
  or the set code off the photo (`code`) and what is pictured on it
  (`plain`), and `rip_list.best_words` runs the first that finds a product:
  the barcode, his name for it, the code with its kind, what is pictured, the
  code. The results say a barcode can be scanned instead. A code is found
  with or without the space shops write in it (`search.spaced_codes`).
- **Search by photo** is the list builder's photo path
  (`rip_list.make`), whose prompt now also reads photos of the products
  themselves. One product read opens the search for it, as if typed, with
  its game (`rip_list.photo_search_target`). Several open the list
  builder's choices. Nothing, or a problem, comes back to the photo page to
  say so. With script on, the photo is shrunk and sent as soon as it is
  chosen. The page is noindex and never cached. Wording is `find.photo.*`,
  `site.search.photo` and `feed.search.voice`.
- **A photo of a character** (the owner, 7 Dec 2026, of a Charmander figure
  that Rip answered with small talk: "I took a picture of a pokemon, or a
  character then look up. Products with that character or at the very least
  Pokémon the game"). The prompt now says a photo with no product and no
  list in it, but a Pokémon or another character from one of the games (a
  figure, a toy, a plush, a drawing, a single card, a picture on a screen),
  is a search for that character, and the reply says so (`"character"`:
  true, with the name alone as the one product's search and its game). The
  name is searched as any product's. When no product in that game has the
  name, the game's products open instead (`rip_list.character_target`:
  `/search/?game=pokemon&seen=Charmander`), the page saying "No product is
  named after ‘Charmander’ yet, so here is all of Pokémon"
  (`browse.rip.seen`; `seen` is shown as plain words, at most 60 characters,
  and only on a game's list with no search). The same holds when the
  character is said or typed to Rip. A character whose game the site has no
  products for is only its search.

**Share as post** (`web/share.py`, `share.js`): the Post icon in a product's
Share panel, and in the cards' Share sheet, makes an Instagram post. The
server draws a square picture (1080 by 1080, Pillow, DM Sans from
`web/static/fonts/DMSans-variable.ttf`): the product's photo in a soft
well, its name, the cheapest delivered price in the site's green, how many
shops and when it was checked, the logo, and at the foot right a QR code
(the `qrcode` package, drawn module by module) that opens the product page:
a post carries no link, and a phone's camera, or a long press on the
picture (Google Lens, Live Text), reads the code. Its address is the page on
`RIPRAPTOR_SITE_URL` tagged `utm_source=instagram.com`, so the dashboard
counts a scan as a visit from Instagram (a camera passes no Referer). It
writes a caption from the registry's `product.share.post_*` sentences: the
name, the price today and the shops compared (or pre-order, or none in
stock), the Price check's verdict when it has one, when it was checked, the
site and the code (a caption takes no link), and a few hashtags, the game's
own (`POST_TAGS`) then the general ones. The picture and the caption lead
with the cheapest shop that has the product in stock, never a cheaper
pre-order, as the stock lists do (`share.post_lead`); a pre-order leads only
when no shop has it, and the Price check's verdict is left out when it was
worked out on that other price. The caption goes on the clipboard and the picture to the phone's
share sheet, where Instagram makes a post of it; a browser without one
saves the picture instead. The picture is kept an hour for the same price.
`/products/<slug>/post/` gives the caption and the picture's address,
`/products/<slug>/post.png` the picture; both are noindex.

**Share to story** (`web/share.py` `draw_story`, `share.js`; the owner, 18
Nov 2026: a site's "insta stories share button", then the marketing team's
template with "Could it be a bit more exciting like"): the Story icon beside
Post makes an Instagram story. A web page cannot open Instagram's story
editor itself (that takes an app registered with Meta), so the server draws
a tall picture (1080 by 1920) and the phone's share sheet takes it, where
Instagram offers Stories and opens the editor with it as a draft. The
product's link, tagged `utm_source=instagram_story`, goes on the clipboard
for a link sticker, since a story takes no link from a web page.

The picture follows the template, in the site's tokens: a white card with a
soft shadow on the shelf grey, like a product card on the site. Its head row
has the game's icon and name and the logo. Below that, a big grey well holds
the shop's photo, enlarged up to twice its size, with a plain white
background cut away so the box stands on the grey (`knock_out_white`). Only
white that reaches the photo's edges goes, so white on the box stays. With
no photo, the well shows Rip's head in grey. The Price check's chip ("Lowest
yet" or "Good price") sits on the photo. Then come the name (64px, stepping
down to 48 to fit two lines), the delivered price very large in green, what
it is under the RRP (only when the delivered price is under an RRP the site
trusts, measured from that delivered price), the UK shops compared and when
the price was checked beside the site's tag and calendar icons. At the foot
is a copy of the site's search bar: "Search **OP-11** on ripraptor.com". Its
word is the set code in the name's brackets, else the set's name, else the
set's code, the first that the site's own search shows the product for on its
first page (`story_search_terms`), else the product's name. It is shrunk,
then cut, to fit. There is no QR code: someone watching a story on their
phone cannot scan that phone. The well gives up height for a long name or a
saving, so nothing is cut off, and everything sits between 250 and 1670
pixels down, clear of Instagram's name bar and reply box. Unlike the
marketing team's deal posts, a Story is a visitor's own share, so any
product can be shared, under its RRP or not.

**Amazon on a story** (the owner, 29 Nov 2026, of an M12 pack's story saying
"The one UK shop we found it at" while Amazon was cheaper on the page). The
story counts Amazon's offer among the shops when the product page shows it
(`share.with_amazon`, `views.amazon_offer`), and leads with Amazon's price
when it is the cheapest in stock. Amazon's time and disclaimer and the
Associates statement are then written small under the shops and the time
(`story_fine_print`), and the photo's well gives up room for them so the
card still ends clear of the reply box. The Price check's chip and the
Black Friday drop are about the shops' own price, so neither shows over
Amazon's. The owner chose this knowing Amazon's rules allow its prices on
our own site only, kept up to date: a story picture cannot be. The post's
square picture and caption still leave Amazon out.

The icons are the site's own sprite (`feed_sprite.svg`), drawn by Pillow in
`web/glyphs.py`, because the server has no browser and Pillow reads no SVG.
It reads the sprite's paths, circles and rectangles, draws them eight times
over size and scales them down, so an icon changed in the sprite changes in
the picture too. The Story icon is a link to `/products/<slug>/story.png`
that saves the picture, so it works without script and on a computer (where
the link is copied too). A browser that loses the tap while the picture
comes saves it instead. The picture is kept an hour for the same price,
noindex. Drawing one takes under a second.

**The story wears the season** (`share.story_theme`, `STORY_THEMES`; the
owner, 27 Nov 2026, Black Friday: "Can the share to stories be depending on
the current theme ... then xmas.... Easter..."). The card is the same all
year. The ground round it takes the season's colour, the season is named
over the card in capitals with its year in orange (Site wording, Story
picture: Black Friday and so on), and the season's art is drawn on the
ground, most of it in the strips above and below the card:

- **Black Friday**, while the site's own Black Friday banner shows: black
  and bare. Under its name it says how far the price is under the product's
  own 30-day average ("16% under its 30-day average", or "Lowest recorded
  price"), only for a product the Black Friday pages list as a genuine drop
  and only when the picture's price is that price (`share.story_drop`, one
  query). On any other product the season is dressing, never a claim.
- **Cyber Monday**, on the sale's last day: as bare as Black Friday, on a
  blue-black ground with the year in blue, and the same line under its name.
- **Christmas, Easter, Halloween, the summer holidays**, while that seasonal
  theme is on (`web/seasons.py`, with the owner's Seasonal themes switch):
  Christmas is the site's foil pack (midnight blue, gold sparkle, crimped
  ends, no red or green); the others use the colours of the site's own
  artwork for them. The art is laid out from a fixed seed, so a theme's
  picture is the same every time, and it keeps clear of the name.

The name takes its room from the photo's well, so the card still ends clear
of Instagram's reply box. Each look is kept apart in the cache. Staff can
see any look on any day by adding `?theme=christmas` (or `black_friday`,
`easter`, `halloween`, `summer`, `plain`) to a story picture's address;
anyone else's `?theme=` is ignored.

**Download a report** (`/dashboard/report.txt`, `web/report.py`; linked at
the top of the dashboard and on the admin home): the dashboard's figures,
built fresh, and the Insights page's for the last 28 days, as one plain
text file named `ripraptor-report-<date>.txt` to attach to a message
instead of screenshots (the owner, 3 Nov 2026). At a glance, by day, where
people came from (sources, sites, devices, countries, the pages visits began
on), products, searches, clicks to shops, what clicks are worth, the
catalogue (with the pages the sitemap offers Google), shop health, alerts
and messages, guides and Claude. It holds nothing personal: no email
address, visitor token or message. Google's own figures are not in it; they
live only in Search Console. Staff only, never cached or indexed.

- **On the site now:** the people whose browser opened a page in the last
  5 minutes, on a row of its own above the rest, and a card listing the
  pages they are on (products by name, linked), most people first. Built
  fresh on every load (`now_section`), never cached.
- **Today at a glance:** people today so far against the same time last
  week (or yesterday), clicks to shops from people today, rows waiting on
  Things to check, and Claude's spend this month against its limit.

**Who counts as a person.** Until 31 Oct 2026 every visitor the server saw
counted, less those over the daily page cap, and days that looked automated
were flagged as bursts; bots and scanners came every day, so most days said
"Today looks automated, so this is not all people" (the owner: "every day it
just says not accurate"). Now each page's script reports in once when the
page is shown (`site.js`, `/api/note/?what=here` with only the page's
address), which marks that day's visitor as a browser
(`DailyVisitor.browser`) and keeps the page and time for On the site now
(`last_page`, `last_seen`). Scanners and scripts that only fetch pages never
run it. From the first day with reports, people are those visitors
(`traffic.people_q`), no day is a burst, the rest are counted as automated
("So far, to 13:13. 212 automated visits left out."), and comparisons with
earlier days start then, so like is set against like; days before keep the
old count. A report never creates a visitor, and a known bot's is ignored.
Without JavaScript a visitor is not counted as a person, which leaves out
very few real people. The Terms page's data section says so.

**Scripts that ran our pages** (`catalogue/automated.py`). Headless browsers
run the page's script too: on 5 and 6 Nov 2026 about 13,000 of them in two
days, most opening one page from abroad with no link to us, and on 4 and 5
Nov thousands of clicks to shops from visitors whose browser never ran a
page. They filled the people and clicks every count reads (Today's best
deals, which products the stock checks treat as hot, the dashboard, the
report), and no day was flagged, since browsers were trusted. Now visitors
and clicks are marked automated on evidence, never on a guess about one
visitor, and left out of people (`traffic.people_q`) and clicks
(`OutboundClick.objects.people()`):

- **Direct hits:** a visitor who sent one of our shop links without coming
  from our page that day (a direct hit with reason `referer` or `page`, or
  any from before reasons were kept). A person pressing Buy on our page
  always sends our page with it. Too many clicks in an hour, or a prefetch,
  is not evidence: a busy shared connection or a browser's own guess.
- **Floods:** one-page visits with no link to us (typed, or an app that
  sends none) from a known country outside the UK and Ireland, by browsers
  new to the site, far above their usual number that day (3 times the
  median of the calm days before and 5 robust spreads above it, at least
  100; with fewer than 4 calm days to go on, at least 300 and half the
  day's people). Only the flood is left out: the day and its real people
  still count, and Insights and the report name it ("Floods of scripts, left
  out of people"). A drop brings people from the UK, on phones, from
  Discord and Facebook, opening pages of one set, so none of them is ever
  in a flood. The owner, 7 Nov 2026: "fix the bot clicks and burst
  detection, but factor it was a massive Delta Reign Pokémon drop
  yesterday". Whole days are still never left out as bursts once browsers
  report in.
- **Floods from home:** from 28 Dec 2026 scripts came from UK addresses
  (3,503 "people" on the 29th against some 45 a day). The same rule, on its
  own usual, for computers in the UK and Ireland, new, typed, with at most
  3 pages (`home_q`), and only while under 5% of them pressed Buy, so a
  crowd at a drop is not one. Phones are never in it, nor anyone who pressed
  Buy, even after being marked, or was on the site in the last 30 minutes.
- **Clicks:** a tracked click whose visitor was marked, and one from before
  clicks were checked when made (`OutboundClick.ran_page` empty) whose
  visitor's browser never ran a page that day, is `automated`: it reached
  the shop with tracking, but counts nowhere.
- **Page views:** a marked visitor who opened one page takes it off that
  day's page counts, so the products a flood opened are not the most opened,
  or hot for the stock checks.

Each visitor and click is marked once and never unmarked. The background
reader runs it on today every minute, Who is online and the dashboard's On the
site now before they count (at most every 30 seconds, `online.marked_lately`,
so a flood's newest scripts are not shown as people for minutes: the owner, 8
Nov 2026, saw 132 "people", most of them the flood's last few minutes),
`tidy_all` on the last 36 days every hour, and the installer once after an
update (`manage.py classify_visits`, also by hand with `--days`).

**Who is online** (Admin home, **Who is online**; `/admin/online/`,
`web/online.py`, `catalogue/online.py`): everyone who opened a page in the
last 5 minutes, with their internet address, country, device and browser,
the site that sent them, the page they are on (linked), how many pages they
have opened today, when they arrived and their last page, and whether they
are a person or a script (and why: fetched the page without running it, sent
a shop link without our page, or one of a flood from abroad). Above it, how
many people are on the site now, by country, and a chart of how many were
online every 5 minutes over the last 24 hours with the most at once. The
page refreshes itself every 30 seconds. Staff only, never for a Guide
editor, never cached or indexed; the dashboard's On the site now links to
it. The addresses live only in `LiveVisitor`, never in `DailyVisitor`, a
report, an export or Insights: a row is made on a visitor's first page in
one query, kept current by their next pages and their page's report, and
deleted 30 minutes after their last page (`online.forget`, by the background
reader every 5 minutes and `tidy_all` hourly). The nightly backup holds at
most the last half hour's. The counts (`OnlineCount`, people and automated
only) are taken every 5 minutes by the reader and kept for 8 days. The
country is the only place looked up. The Terms page's data section says the
address is kept while someone is here and for 30 minutes after, and names the
`rr_page` cookie. The owner, 7 Nov 2026: "so I can see the IP address and
the location and how many people are online at any given point".
- **Price check coverage** (`prices_section`): of the products with a
  price now, the share showing the Price check, the share whose check uses
  Cardmarket's price and the share using our own record, then each game,
  and a link to the Cardmarket matches waiting for you. From the bands
  stored each hour. Under it, **Claude matching Cardmarket**: of our
  products in the games Cardmarket covers, how many Claude has looked at and
  how many are left, how many it matched (or you confirmed), how many wait
  for you and how many have no Cardmarket product; this month's spend on it
  and when it last asked; how many days of Cardmarket prices we keep; and,
  in red, that matching is paused while Claude is switched off. Five
  queries.
- **What clicks earn, last 30 days** (`money_section`), the first card,
  five rates for the whole site, each with the figures behind it:
  - *Retailer click-through rate*: visits with a click to a shop, out of
    visits (counted from the first day clicks carried their visit's token,
    22 Oct 2026, so earlier days do not count as visits that never clicked).
  - *Commission per 100 clicks*: approved commission / clicks x 100.
  - *Retailer conversion rate*: sales the networks report (pending or
    approved, not declined) / clicks.
  - *Revenue per 1,000 visits*: approved commission / visits x 1,000.
  - *Affiliate coverage*: in-stock offers at shops whose links earn (an
    affiliate link format, or eBay and Amazon) / all in-stock offers.
  Then commission still pending, **What people press** (Buy now, a shop in
  the price list, a product card, Compare prices and the rest, as shares of
  every press), and the same figures **by game** (most commission first,
  naming the game that earns most per 100 clicks; the most profitable game
  need not be the biggest) and **by shop** (the twelve with most commission
  or clicks, and any shop with stock whose links earn nothing). Visits
  cannot be split by game or shop, so the click-through rate and revenue
  per visit are whole-site only. Sales and commission are read from
  Affiliate sales, filled by importing each network's report (see Clicks
  to shops); until one is imported they read nothing and the card says so.
  Seven queries, however many rows.
- **Visitors, last 7 days:** people a day as a bar chart (today marked "so
  far", burst days grey and left out of the totals), returning share, page
  views, where people came from, and the traffic explainer's top finding.
- **Clicks to shops, last 7 days:** clicks from people beside direct hits a
  day, how many direct hits pressed Continue on the Continue page, clicks
  per person, clicks by how the shop pays (eBay Partner Network,
  Amazon Associates, Awin, CJ, Rakuten, Impact, another affiliate link, or none,
  worked out from each shop's price source and affiliate link format).
- **Products people want, last 7 days** (`products_section`): the ten
  products people clicked through to a shop for most, each with its page
  views, and the ten product pages opened most, each with its clicks.
- **Searched most, last 7 days** (`searched_section`): the ten searches
  made most, what each found and how often it was made the week before, so
  a search on the rise shows.
- **Things to correct:** the count in each Things to check list, possible
  duplicate pairs by how sure the rules are, and how many rows Claude
  settled in the last day.
- **Shops health:** shops read in the last hour, up to date, paused, and
  late or failing (the first five named, each linking to its admin page),
  the background reader and the last read to finish.
- **Customers:** confirmed drop reminders, search alerts and back in stock
  alerts, alert emails sent this week, unread messages, shops asking to be
  listed, and the refer a friend offer.
- **Searches that found nothing** (`gaps_section`): this week's searches
  that found no products every time they were made, most made first, then
  those that found two products or fewer.
- **Games clicked at each shop, last 30 days** (`shop_games_section`): for
  each shop people clicked through to, most clicked first, the game they
  clicked through for most and the game for least. A game the shop has live
  listings for that nobody clicked is its least, at no clicks. The first
  twelve shops show; the rest are behind a Show more button.
- **Claude:** what it is doing, spend against the monthly limit, rows
  settled this month and its last run.
- **Arrange the dashboard:** always last. Up and Down buttons move each
  card a place, and buttons show or hide every card at once or put back
  the usual order.

**Hiding and ordering the cards.** Every card has a Hide button by its
heading (Show when hidden); a hidden card keeps only its heading. The order
and the hidden cards are kept per staff login on the server
(`DashboardLayout`, posted to `/dashboard/layout/`), so the dashboard opens
the same way on a phone and a computer. Without JavaScript each button
posts and the page comes back to the card; with it, the page changes at
once and the change is saved in the background. Tapping a figure at the
top whose card is hidden shows the card. On a wide screen two cards sit
side by side; a card left alone before a wide one (What clicks earn,
Claude) is widened too, so the grid has no gap whatever the order. A card
added in a later update goes in after the card it follows in the usual
order (`web/dashboard.py` `CARDS`).

Every figure is read from the database by the functions the admin pages
use (`catalogue/traffic.py` `explain()` for people, bursts and the same-time
comparison, `OutboundClick.objects.people()` and `.suspects()`,
`catalogue/checks.py`, `catalogue/crawl.py`, `catalogue/judge.py`), so the
dashboard and the admin pages always agree. A part with nothing recorded
says "No data yet". Each chart is inline SVG drawn on the server, with a
caption and a Show the numbers table; `web/static/js/dashboard.js` only adds
a tooltip for the day under the pointer.

Each part is kept in the shared cache for 60 seconds (`web/dashboard.py`
`SECTION_SECONDS`), so a reload costs a few cache reads; "Read them again
now" reads every part afresh. Possible duplicates read the whole catalogue
(over two seconds on a copy of the live database), so their counts are kept
whenever something counts them anyway: each opening of Things to check and
the hourly `tidy_all`. The dashboard shows the time they were counted, and
counts them itself only when no count is kept (after the cache is emptied).

The page is private like the links in alert emails: `noindex, nofollow`,
`Cache-Control: private, no-store`, `Disallow: /dashboard/` in robots.txt, no
analytics, Awin or AdSense script, and it is not counted as a page view. Its
wording is in Site wording under "Dashboard page (owner only)"; its styles
are `web/static/css/dashboard.css`, from the dashboard tokens in
`tokens.css`.

## Shop performance

Admin, **Shop performance** (`/admin/shop-report/`, `web/shop_report.py`,
staff only, never for editors): how the shops that pay a commission (an
affiliate link format, eBay and Amazon) are listed, shown, clicked and
bought from over the last 7, 30 or 90 days, with **Download spreadsheet**
(Summary, Shops, Products, Daily and Notes sheets). The owner, 11 Nov 2026:
"produce a listings and performance report to show how much our affiliate
stores products are being shown, clicked on, clicked buy ... a report to
export". For each shop:

- listed now, in stock now, and cheapest now: products whose page leads
  with it today, its Buy now (in stock first, then the cheapest delivered,
  as the product page orders them: `views.buy_order`);
- page views: people's views of product pages that list it now;
- shown first: views of a product page that led with it. Each counted
  product page view now also counts the shop it led with (DailyPageView
  kind `lead`, keyed "shop id:product slug", `insights.record_view`), from
  11 Nov 2026; a page rendered ahead of a tap counts it when shown
  (`views.lead_shop`);
- people's clicks to it, split into Buy now, price list, cards and lists,
  and the eBay and Amazon search buttons; the product page click rate
  (Buy now and price list clicks per 100 page views) and the Buy now rate
  (Buy now clicks per 100 times shown first);
- sales the networks report, not declined, with commission approved and
  pending.

Not counted, and said in the Notes sheet: how often a product card in a
list showed a shop's price, and page views are matched to today's listings.
Eight queries however many shops.

## Insights

Admin, Insights (`/admin/insights/`) shows what visitors do: page views
and clicks to shops by day, the most viewed products with their clicks,
clicks by shop, game, product type and hour, top searches, and searches
that found nothing. Views and searches are counted by day with no record
of who made them; clicks were already counted the same way. A search is
counted once its page reports that it was shown, as a visitor's browser
does (`insights.hold_search` and `note_search`): the page is handed a
one-use token for its search, kept on the server with its words and
result count, and its script sends the token back. A script that only
fetches the page, a list changed in place and a page fetched ahead are not
searches. The owner's What people ask page, 2 Dec 2026, showed 50,492
searches in 90 days with only 780 different and a few people on the site
at a time. A visitor with scripts off is not counted. Visitors are
counted once a day each through a one-way token made from their address
and browser with a secret that changes daily, so nobody can be traced
and yesterday's visitor is a stranger today. Only the visitor's country
is kept, looked up in the free DB-IP country database that `fetch_geoip`
downloads (the installer fetches it and cron refreshes it monthly). Each visitor also
records their device type and the domain of the site that sent them, so
the page shows where visitors come from (search engines, AI assistants,
Reddit, Facebook, Discord and so on) and what they browse on. With no
Referer, a site named in the link's `utm_source` counts instead (ChatGPT
tags its links `utm_source=chatgpt.com` and its app sends no Referer); a
tag that is not a site's name is ignored. Bots
are left out, including scripts that say what they are (Python, curl,
headless Chrome, Scrapy and the like). A visitor who opens more than 150
pages in a day is taken for a script dressed as a browser: their pages
past 150 are not counted, and Insights says how many such visitors there
were. Watchlist rows and home screen events are not page views. The
window is 7, 30, 90 or 365 days.

Returning visitors are counted with one cookie, `rr_back`, set the first
time a browser views a page. It holds only "1", for a year, so a visit on
a later day is marked as a return; the daily token cannot do this because
it changes every day. Nothing identifies the person, and the Terms page
says so. The page shows the returning share and a Returning column by day.

A second cookie, `rr_guide`, is set when a browser reads a guide or its
checklist (owner's yes, 27 Oct 2026). It also holds only "1", for 180 days,
and is never set for a robot or a page fetched ahead of a tap (a guide
rendered ahead is marked once it is shown, through the view note). Each
day's visitor row records whether the browser carried it
(`DailyVisitor.guide_reader`), so a visit on a later day by someone who read
a guide is counted: the dashboard's Guides part shows them as "Visits by
earlier guide readers". The Terms page names it beside `rr_back`.

The page opens with "Areas to improve": a ranked list worked out from the
figures, such as shops whose imports are failing, the share of clicks
going to shops with no affiliate link, searches that found nothing,
popular products with only one shop, products viewed but never clicked,
low search engine traffic and products with no picture. Below it are
shop health (last good read, stock, whether clicks can earn, latest
error), clicks that earn nothing, and the catalogue's comparison
coverage.

### Why traffic changed

Above everything else, "Why traffic changed" (`catalogue/traffic.py`,
`explain()`) answers what the By day table cannot. It counts people only:
visitors at the 150 page cap are scripts and are left out.

- **Like with like.** Today so far is compared with the same hours of the
  same weekday last week, then with yesterday up to the same time. Yesterday
  is compared with the average of the previous four of the same weekday, or
  the seven days before when fewer than two of those are usable. The By day
  table marks today "so far, to HH:MM".
- **Bursts apart.** A day is a burst when its pages per visitor, or visitors
  per click, are far above normal (5 robust spreads above the median over
  the last five weeks and at least 3 times the median; never under 4 pages
  or 8 visitors per click; a visitors-per-click burst must also bring 1.5
  times the usual visitors), or when 3 or fewer visitors below the cap (or
  5% of the day) open half of the pages people opened. A day's page views
  are the By day figure (page counts), because each visitor's own count
  only exists from 7 Oct 2026. Burst days are labelled in By day and left
  out of every average. A day with more clicks to shops than people is not
  a burst (its people still count) but is listed and left out of the usual
  clicks per person, since clicks are saved for any browser that follows a
  Buy now link.
- **What drove it.** The change in people is broken down by source, landing
  page type, landing page, country, device and new or returning. A driver is
  named only when it moved at least 20 people, carries a quarter of the
  change, and moved out of proportion to the rest; otherwise the page says
  the change is spread out. A source is named before a page, device or
  country, and a change shown always keeps its driver in the top five. A change within day to day noise (5 people, 15%
  or two Poisson standard deviations) is called normal and not explained.
- **Health.** Two or more hours today with no visitors when about 6 usually
  arrive (counting may be broken); three or more hours with 15+ people and
  no clicks when 5+ were expected (check the Buy now links), at the click
  rate of the comparison shown for today; clicks per person under half the
  usual and 10+ short, counting only the usual number of people (a new
  crowd from one site may click less without anything being broken); the
  background reader stopped; shops overdue a read. When today's rows have
  no arrival times, the clicks check uses the day so far as a whole, and
  the page never says a check passed that could not run.

Each finding gives its numbers and, where the data cannot decide, what to
check next, for example Google Search Console for a search drop, since the
site cannot see rankings. The site keeps no record of when it was updated,
so a change after an update is not marked. All its wording is in Site
wording under "Insights page in admin" and can be edited there.

It needs two fields on each visitor-day row, set once when the visitor's
first counted page of the day is opened: `first_seen` (when) and `landing`
(the page kind and slug, such as `product:prismatic-evolutions-etb` or
`home`; never a query string or anything about the person). Rows from
before these fields existed have neither, so they are left out of
same-time comparisons and landing page breakdowns. The day the change goes
live is only partly timed, so the first whole timed day is the next one,
and the page says that same-time comparisons with last week begin a week
after it. `explain_traffic --at` counts only visitors who had arrived by
that moment.

On SQLite, migration `catalogue/0056` rebuilds the visitor-day table
(Django copies the table to add the non-null `landing` column). A copy of
89,000 rows took about a third of a second in a test; page counts that
arrive during the copy are dropped, as at any busy database moment.

The same findings print on the server with:

```sh
python manage.py explain_traffic
python manage.py explain_traffic --at 2026-10-18T13:13   # as at a past moment, local time
```

## Tests

```sh
python manage.py test
```

Besides behaviour, the tests render every public page and fail on em dashes,
exclamation marks and stock marketing phrases.
The spreadsheet tests (`catalogue/tests_workbook.py`, `tests_owner_import.py`,
`tests_owner_apply.py` and `web/tests_data.py`) edit real workbooks the way
Excel saves typing (`catalogue.testing.excel_resave`), check the Your data
pages' wording the same way, and check in a fresh process that a web worker
never loads openpyxl.
A test run blanks `RIPRAPTOR_NTFY_TOPIC`, `RIPRAPTOR_INBOX_NOTIFY_EMAIL`
and `RIPRAPTOR_ZEPTOMAIL_TOKEN`, so running the tests from a shell that
has loaded the server's `.env` never sends a push or an email.

## What a price says of itself, and who pays (21 Dec 2026)

From the Geek Native brief. `web/tests_honest_prices.py` and `web/tests_affiliate_independence.py` hold these.

- **A shop closed behind its password page** sells nothing: `Listing.is_stale` and `is_buyable` say so, as the lists'
  `fresh()` already did. Before, it could lead a product page with Buy now for up to 72 hours.
- **An older check says so.** A price last checked over a day ago (`Listing.CHECK_IS_RECENT`) says how long ago on
  every card and row (`web/includes/price_age.html`) and that it may have changed in the price box, and is not put
  forward as a deal (`offers.Summary.is_deal`). Nothing is added to a recent one. Past 72 hours (24 on eBay) it stops
  counting, as before.
- **Not knowing is not sold out.** When a shop had the product at its last read but no price is recent enough, the page
  says "No price we can confirm right now", not "Out of stock at every retailer we check".
- **An unusual price** (`Listing.Sanity.DOUBTFUL`) says so in its row, and under the main price when it leads. One
  Claude cannot tell about waits for you on Things to check.
- **Alert emails and pushes** say when the shop was really checked, never "just now" of any price.
- **Who pays changes nothing** but Rip's Deals, which says that it favours shops that pay, and Rip's Picks, which is
  for eBay, Amazon and Zatu Games alone and says so. The test draws the product,
  game, set, home, Deals, per card, prices, search, swipe and drops pages, and works out the shopping list, weekly
  figures, index basket and alerts, with no shop paying, with each alone, and with all: each comes out the same. The
  stockist finder no longer asks paying shops first. The commission line is under Buy now as well as in the footer.
- **The public wording was read against the code.** "Every price includes delivery" and "every price says when it was
  checked" are now said only where they are true, delivery is to a mainland UK address, the older price record is UK
  shops and eBay (never Amazon), and the How it works page says how listings are matched, where AI helps, that it can be
  wrong and what to do then (`about.matching.*`, `about.faq.gather.*`, `about.faq.wrong.*`). Wording you have edited in
  Admin is yours and was not changed: compare it with the new default under Site wording.
