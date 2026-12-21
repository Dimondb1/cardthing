"""
Create the UK shops RipRaptor reads prices from, with their delivery rules.
Run check_delivery --apply afterwards to refresh the delivery figures.

Safe to run again: existing shops keep any changes made in admin, and a shop
deleted in admin is not added back (Admin > Removed shops). Delivery
figures come from each shop's own delivery page and the date they were read
is in the note, so they can be checked.
"""

from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand

from catalogue import opt_out, pricing
from catalogue.models import Game, RemovedShop, Retailer

S = Retailer.Source
SHOPS = [
    # slug, name, website, source type, delivery (None when not known), free over, note
    ("total-cards", "Total Cards", "https://totalcards.net/", S.SHOPIFY, "2.95", "20",
     "Standard £2.95 (basket check), free over £20 on selected orders (delivery page), read 30 Sep 2026"),
    ("gathering-games", "Gathering Games", "https://gatheringgames.co.uk/", S.SHOPIFY, "3.99", "100",
     "Standard £3.99 (basket check), free over £100 (delivery page), read 30 Sep 2026"),
    ("magic-madhouse", "Magic Madhouse", "https://magicmadhouse.co.uk/", S.WEBSITE, None, "40",
     "Free over £40 (delivery page); standard charge not published as text, read 30 Sep 2026"),
    ("the-card-vault", "The Card Vault", "https://thecardvault.co.uk/", S.SHOPIFY, "3.95", "50",
     "Standard £3.95 (basket check), free over £50 (delivery page, confirmed by basket), read 30 Sep 2026"),
    ("lvl-up-gaming", "Lvl Up Gaming", "https://lvlupgaming.co.uk/", S.SHOPIFY, "3.00", None,
     "Standard £3.00 (basket check), read 30 Sep 2026"),
    ("zatu-games", "Zatu Games", "https://zatu.com/", S.SHOPIFY, "2.49", None,
     "Standard £2.49 (basket check), read 30 Sep 2026"),
    ("goblin-gaming", "Goblin Gaming", "https://www.goblingaming.co.uk/", S.SHOPIFY, "3.99", "75",
     "Standard £3.99 (basket check), free over £75 (delivery page, confirmed by basket), read 30 Sep 2026"),
    ("travelling-man", "Travelling Man", "https://travellingman.com/", S.SHOPIFY, "2.99", "40",
     "Standard £2.99 (basket check), free over £40 (delivery page), read 30 Sep 2026"),
    ("jet-cards", "JET Cards", "https://jetcards.uk/", S.SHOPIFY, "3.95", None,
     "Standard £3.95 (basket check), read 30 Sep 2026"),
    ("titan-cards", "Titan Cards", "https://titancards.co.uk/", S.SHOPIFY, None, "30",
     "Free over £30 (delivery page); standard charge not yet confirmed, read 30 Sep 2026"),
    ("buy-any-cards", "Buy Any Cards", "https://buyanycards.co.uk/", S.SHOPIFY, "2.95", None,
     "Standard £2.95 (basket check), read 30 Sep 2026"),
    ("the-tcg-shop", "The TCG Shop", "https://www.thetcgshop.co.uk/", S.SHOPIFY, None, None,
     "Delivery charge not yet confirmed"),
    ("double-sleeved", "Double Sleeved", "https://www.doublesleeved.co.uk/", S.SHOPIFY, "3.99", None,
     "Standard £3.99 (basket check), read 30 Sep 2026"),
    ("the-gamers-lodge", "The Gamers Lodge", "https://thegamerslodge.com/", S.SHOPIFY, "4.49", "150",
     "Standard £4.49 (basket check), free over £150 (delivery page), read 30 Sep 2026"),
    ("kongs-cards", "Kongs Cards", "https://kongscards.co.uk/", S.SHOPIFY, None, "20",
     "Free UK delivery over £20 (basket check); charge under £20 not published, read 30 Sep 2026"),
    ("maxon-cards", "MaxOnCards", "https://maxoncards.co.uk/", S.WEBSITE, "3.99", "100",
     "Standard £3.99, free over £100 (delivery page), read 30 Sep 2026"),
    ("japan2uk", "Japan2UK", "https://www.japan2uk.com/", S.SHOPIFY, "2.99", "200",
     "Royal Mail Tracked 48 £2.99 (basket check), free over £200 (delivery page), read 30 Sep 2026"),
    ("iconic-trading-cards", "Iconic Trading Cards", "https://iconic-tcg.com/", S.SHOPIFY, "3.95", "90",
     "Sealed items £3.95, free over £90 (shop's FAQ; the basket check only sees the singles rate), read 30 Sep 2026"),
    ("card-empire", "Card Empire", "https://www.cardempire.co.uk/", S.SHOPIFY, "1.95", None,
     "£1.95 for orders under £20 (basket check); larger orders cost more, not published, read 30 Sep 2026"),
    ("griffins-gaming", "Griffins Gaming", "https://www.griffinsgaming.com/", S.WEBSITE, "4.00", "150",
     "Standard £4, free over £150 (delivery page), read 30 Sep 2026"),
    ("tayler-tcg", "Tayler TCG", "https://taylertcg.com/", S.SHOPIFY, "3.99", "50",
     "Royal Mail Tracked 48 £3.99, free over £50 (delivery page, confirmed by basket), read 30 Sep 2026"),
    ("shiny-vault", "Shiny Vault", "https://shinyvault.co.uk/", S.WEBSITE, None, "75",
     "Free over £75 (delivery page); standard charge not published, read 30 Sep 2026"),
    ("monarch-cards", "Monarch Cards", "https://www.monarchcards.co.uk/", S.WEBSITE, None, "150",
     "Free over £150 (delivery page); standard charge not published, read 30 Sep 2026"),
    ("castle-comics", "Castle Comics", "https://castlecomicsuk.co.uk/", S.SHOPIFY, "3.99", "150",
     "Standard £3.99, free over £150 (delivery page), read 30 Sep 2026"),
    ("120hp", "120HP", "https://www.120hp.co.uk/", S.SHOPIFY, None, None,
     "Delivery charge not yet confirmed"),
    ("ancient-warrior", "Ancient Warrior", "https://www.ancientwarrior.co.uk/", S.SHOPIFY, None, "200",
     "Free over £200 (delivery page); standard charge not published, read 1 Oct 2026"),
    ("unicorn-cards", "Unicorn Cards", "https://unicorncards.co.uk/", S.WEBSITE, None, None,
     "Delivery charge not yet confirmed"),
    ("sports-cards-direct", "Sports Cards Direct", "https://www.sportscardsdirect.co.uk/", S.SHOPIFY, "5.49", "200",
     "DPD 1 to 2 day £5.49, free over £200 (shipping policy page), read 2 Oct 2026"),
    # Found through Poké Tracker's 30th Celebration retailer list and checked as Shopify shops in pounds
    # that list 30th Celebration products. Delivery read from each shop's basket or delivery page.
    ("collectors-edge", "Collectors Edge", "https://collectorsedge.co.uk/", S.SHOPIFY, "3.75", '100',
     "Standard £3.75 (basket check), free over £100 (delivery page, confirmed by basket), read 7 Oct 2026"),
    ("obsidia-tcg", "Obsidia TCG", "https://obsidia-tcg.store/", S.SHOPIFY, "2.99", None,
     "Standard £2.99 (basket check), read 7 Oct 2026"),
    ("leodis-games", "Leodis Games", "https://leodisgames.com/", S.SHOPIFY, "4.99", '50',
     "Standard £4.99 (basket check), free over £50 (delivery page), read 7 Oct 2026"),
    ("eterna-cards", "Eterna Cards", "https://eternacards.co.uk/", S.SHOPIFY, "3.99", None,
     "Standard £3.99 (basket check), read 7 Oct 2026"),
    ("best-booster-boxes", "Best Booster Boxes", "https://bestboosterboxes.co.uk/", S.SHOPIFY, "3.95", None,
     "Standard £3.95 (basket check), read 7 Oct 2026"),
    ("marbell-tcg", "Marbell TCG", "https://marbelltcg.com/", S.SHOPIFY, "3.99", None,
     "Standard £3.99 (basket check), read 7 Oct 2026"),
    ("kirton-games", "Kirton Games", "https://kirtongames.co.uk/", S.SHOPIFY, "3.99", '75',
     "Standard £3.99, free over £75 (delivery page), read 7 Oct 2026"),
    ("the-poke-store", "The Poké Store", "https://thepokestore.co.uk/", S.SHOPIFY, "3.50", None,
     "Standard £3.50 (basket check), read 7 Oct 2026"),
    ("dan-solo-tcg", "Dan Solo TCG", "https://dansolotcg.co.uk/", S.SHOPIFY, "0.00", None,
     "Free standard delivery (basket check), read 7 Oct 2026"),
    ("cosmic-collectables", "Cosmic Collectables", "https://cosmiccollectables.co.uk/", S.SHOPIFY, "3.99", None,
     "Standard £3.99 (delivery page), read 7 Oct 2026"),
    ("stellar-cards", "Stellar Cards", "https://stellarcards.co.uk/", S.SHOPIFY, "0.00", None,
     "Free standard delivery (basket check), read 7 Oct 2026"),
    ("overlord-games", "Overlord Games", "https://overlordgames.co.uk/", S.SHOPIFY, "4.00", '75',
     "Standard £4.00 (basket check), free over £75 (delivery page, confirmed by basket), read 7 Oct 2026"),
    ("bremner-tcg", "Bremner TCG", "https://bremnertcg.co.uk/", S.SHOPIFY, "4.50", None,
     "Standard £4.50 (basket check; delivery page says £3.50), read 7 Oct 2026"),
    ("bad-wolf-gaming", "Bad Wolf Gaming", "https://badwolfgaming.co.uk/", S.SHOPIFY, "6.99", None,
     "Standard £6.99 (basket check), read 7 Oct 2026"),
    ("the-board-game-hut", "The Board Game Hut", "https://theboardgamehut.co.uk/", S.SHOPIFY, "2.99", None,
     "Standard £2.99 (basket check), read 7 Oct 2026"),
    ("the-meeple-rooms", "The Meeple Rooms", "https://themeeplerooms.co.uk/", S.SHOPIFY, "3.95", None,
     "Standard £3.95 (basket check), read 7 Oct 2026"),
    ("hoc-tcg", "HOC TCG", "https://hoctcg.com/", S.SHOPIFY, "3.99", '100',
     "Standard £3.99 (basket check), free over £100 (delivery page, confirmed by basket), read 7 Oct 2026"),
    ("wolves-pokemart", "Wolves Pokemart", "https://wolvespokemart.co.uk/", S.SHOPIFY, "0.00", None,
     "Free standard delivery (basket check), read 7 Oct 2026"),
    ("solent-cards", "Solent Cards", "https://solentcards.co.uk/", S.SHOPIFY, "3.65", "50",
     "Standard £3.65 (basket check), free over £50 (the shop's email, 15 Oct 2026; baskets of £54 and £55 "
     "checked free), read 15 Oct 2026"),
    ("gecko-cards", "Gecko Cards", "https://geckocards.co.uk/", S.SHOPIFY, "1.50", '25',
     "Standard £1.50, free over £25 (delivery page), read 7 Oct 2026"),
    # Added at the owner's request: a Shopify shop selling Simplified Chinese Pokémon. Its policy prices by
    # weight; £3.95 is the rate for the booster and gift boxes it sells, and the basket check refines it.
    ("tcg-box", "TCG Box", "https://tcgbox.co.uk/", S.SHOPIFY, "3.95", None,
     "Royal Mail Tracked 48: £2.95 for packs, £3.95 for 1 to 2 booster boxes, £5.49 for 3 to 6 (shipping "
     "policy page; the shop's banner says £2.99), no free threshold, read 13 Oct 2026"),
    # Added at the owner's request for Union Arena: English boxes and decks (Collectors Kingdom, Transcendent
    # Cards) and Japanese boxes (Attic Cards). All three also sell other games, which come in as usual.
    ("collectors-kingdom", "Collectors Kingdom", "https://collectorskingdom.co.uk/", S.SHOPIFY, "4.49", "100",
     "Standard £4.49, free (express) over £100 (shipping policy page; the basket check was refused), "
     "read 13 Oct 2026"),
    ("transcendent-cards", "Transcendent Cards", "https://transcendentcards.co.uk/", S.SHOPIFY, "4.50", None,
     "Standard £4.50 (basket check); orders over £100 get reduced, not free, shipping (shipping policy "
     "page), read 13 Oct 2026"),
    ("attic-cards", "Attic Cards", "https://atticcards.co.uk/", S.SHOPIFY, "3.99", None,
     "Standard £3.99 (basket check), no free threshold published, read 13 Oct 2026"),
    # Added at the owner's request: about 10,000 products, mostly graded and single cards, so only its
    # sealed collections are read (COLLECTIONS), with its newest products for releases filed elsewhere.
    ("impact-league-tcg", "Impact League TCG", "https://impactleaguetcg.co.uk/", S.SHOPIFY, "5.99", None,
     "Standard £5.99 (basket check), no free threshold published, read 15 Oct 2026"),
    # Added at the owner's request after the shop asked to be listed: a WooCommerce shop, read from its sitemap.
    ("poke-stadium-cards", "Poke Stadium Cards", "https://pokestadiumcards.co.uk/", S.WEBSITE, None, None,
     "Delivery charge not yet confirmed"),
    # Added at the owner's request on 24 Oct 2026, after a Reddit reader named them as cheaper shops.
    ("hammerhead-tcg", "Hammerhead TCG", "https://www.hammerheadtcg.co.uk/", S.SHOPIFY, "3.75", None,
     "Standard £3.75 for a booster box (basket check; a single pack goes for £2.00), no free threshold "
     "published, read 24 Oct 2026"),
    # A Wix shop, read from its sitemap's product pages. Its charge under the free threshold is worked out at
    # checkout, which no read can see, so it stays unknown there.
    ("apla-cards", "Apla Cards", "https://www.aplacards.co.uk/", S.WEBSITE, None, "49",
     "Free over £49 by Royal Mail 48 (FAQ page); the charge under it is worked out at checkout, read 24 Oct 2026"),
    # Found by searching for UK shops at the owner's request on 25 Oct 2026, and checked: UK based, priced in
    # pounds, sealed stock online, readable with no bot challenge.
    ("parabox-games", "Parabox Games", "https://parabox.co.uk/", S.SHOPIFY, "4.99", "100",
     "Standard £4.99 (basket check), free over £100 (delivery page, confirmed by basket), read 25 Oct 2026"),
    ("mega-cards", "Mega Cards", "https://megacards.co.uk/", S.SHOPIFY, "3.49", "30",
     "Standard £3.49 (basket check), free over £30 (delivery page, confirmed by basket), read 25 Oct 2026"),
    ("pixel-hub", "Pixel-Hub", "https://pixel-hub.co.uk/", S.SHOPIFY, "4.99", None,
     "Standard £4.99 (basket check), no free threshold published, read 25 Oct 2026"),
    ("hokey-poke-games", "Hokey Poke Games", "https://hokeypokegames.co.uk/", S.SHOPIFY, "2.99", None,
     "Standard £2.99 (basket check), no free threshold published, read 25 Oct 2026"),
    ("rare-tcg", "RareTCG", "https://raretcg.co.uk/", S.SHOPIFY, "2.99", "60",
     "Standard £2.99 (basket check), free over £60 (delivery page, confirmed by basket), read 25 Oct 2026"),
    ("tcg-paradise", "TCG Paradise", "https://tcgparadise.co.uk/", S.SHOPIFY, "4.99", None,
     "Standard £4.99 (basket check), no free threshold published, read 25 Oct 2026"),
    ("my-tcg", "MY TCG", "https://mytcg.co.uk/", S.SHOPIFY, "2.85", None,
     "Standard £2.85 (basket check), no free threshold published, read 25 Oct 2026"),
    # About 10,000 products, mostly single cards, so only its sealed collections are read (COLLECTIONS).
    ("elemental-cards", "Elemental Cards", "https://elemental.cards/", S.SHOPIFY, "3.95", None,
     "Standard £3.95 (basket check), no free threshold published, read 25 Oct 2026"),
    # Website shops, read from their sitemaps' product pages: a Korean and Japanese specialist (about 3,000
    # dated pages, so later reads fetch only the changed ones), a Wix shop, a WooCommerce shop and a Leicester
    # games shop.
    ("moore-collectables", "Moore Collectables", "https://moorecollectables.co.uk/", S.WEBSITE, "3.99", "35",
     "Standard £3.99, free over £35 (delivery page), read 25 Oct 2026"),
    ("catching-collectibles", "Catching Collectibles", "https://www.catchingcollectibles.co.uk/", S.WEBSITE, None, None,
     "Delivery charge not yet confirmed"),
    ("display-box", "Display Box", "https://displaybox.co.uk/", S.WEBSITE, None, None,
     "Delivery charge not yet confirmed"),
    ("gifts-for-geeks", "Gifts for Geeks", "https://www.giftsforgeeks.org.uk/", S.WEBSITE, None, "60",
     "Free over £60 (delivery page); the charge under it is not published, read 25 Oct 2026"),
    # Found on 25 Oct 2026 among the shops a UK stock tracker follows, and checked as above. The last eight sell
    # much else besides cards (toys, models, wargames, board games, single cards); the classifier keeps their
    # sealed card products only, and the last two, mostly single cards, are read by their sealed collections.
    ("evo-cards", "Evo Cards", "https://evocards.co.uk/", S.SHOPIFY, None, None, "Delivery charge not yet confirmed"),
    ("pixel-and-block", "Pixel and Block", "https://pixelandblock.co.uk/", S.SHOPIFY, None, "200",
     "Free over £200 (delivery page); its basket answered £0.00 under that, not believed, read 25 Oct 2026"),
    ("ember-vault", "Ember Vault", "https://embervault.co.uk/", S.SHOPIFY, "3.75", None,
     "Standard £3.75 (basket check), no free threshold published, read 25 Oct 2026"),
    ("moon-whale", "Moon Whale", "https://moon-whale.com/", S.SHOPIFY, None, "55",
     "Free over £55 (delivery page); the charge under it was not found, read 25 Oct 2026"),
    ("mintside-cards", "Mintside Cards", "https://mintsidecards.com/", S.SHOPIFY, "5.52", None,
     "Standard £5.52 (basket check), no free threshold published, read 25 Oct 2026"),
    ("eclipse-cards", "Eclipse Cards", "https://eclipsecards.com/", S.SHOPIFY, "2.99", "75",
     "Standard £2.99 (basket check), free over £75 (delivery page, confirmed by basket), read 25 Oct 2026"),
    ("the-collectors-emporium", "The Collectors Emporium", "https://thecollectorsemporium.com/", S.SHOPIFY,
     "3.99", "20",
     "Standard £3.99 (basket check), free over £20 (delivery page, confirmed by basket), read 25 Oct 2026"),
    ("fabled-cards", "Fabled Cards", "https://fabledcards.co.uk/", S.SHOPIFY, "2.99", None,
     "Standard £2.99 (basket check), no free threshold published, read 25 Oct 2026"),
    ("crack-the-pack", "Crack The Pack", "https://crackthepack.co.uk/", S.SHOPIFY, "6.50", "50",
     "Standard £6.50 (basket check), free over £50 (delivery page, confirmed by basket), read 25 Oct 2026"),
    ("romulus-games", "Romulus Games", "https://romulusgames.co.uk/", S.SHOPIFY, None, "70",
     "Free over £70 (delivery page); the charge under it was not found, read 25 Oct 2026"),
    ("kuma-cards", "Kuma Cards", "https://kumacards.co.uk/", S.SHOPIFY, None, None,
     "Delivery charge not yet confirmed"),
    ("jumping-jack-cards", "Jumping Jack Cards", "https://jumpingjackcards.com/", S.SHOPIFY, "2.95", "125",
     "Standard £2.95 (basket check), free over £125 (shop page), read 25 Oct 2026"),
    ("deckhead-uk", "DeckHead UK", "https://deckheaduk.com/", S.SHOPIFY, "3.25", "150",
     "Standard £3.25 (basket check), free over £150 (shop banner), read 25 Oct 2026"),
    ("playtcg", "PlayTCG", "https://playtcg.uk/", S.SHOPIFY, "3.99", "50",
     "Standard £3.99 (basket check), free over £50 (delivery page), read 25 Oct 2026"),
    ("dice-and-dumplings", "Dice and Dumplings", "https://diceanddumplings.co.uk/", S.SHOPIFY, "5.00", None,
     "Standard £5.00 (basket check), no free threshold published, read 25 Oct 2026"),
    ("winstons-emporium", "Winston's Emporium", "https://winstonsemporium.co.uk/", S.SHOPIFY, "5.70", None,
     "Standard £5.70 (basket check of a box; a cheaper item goes for £3.65), read 25 Oct 2026"),
    ("binderly", "Binderly", "https://binderly.co.uk/", S.SHOPIFY, None, "150",
     "Free over £150 (delivery page); the charge under it was not found, read 25 Oct 2026"),
    ("shop4ducks", "Shop4Ducks", "https://shop4ducks.co.uk/", S.SHOPIFY, "2.99", "30",
     "Standard £2.99 (basket check), free over £30 (delivery page), read 25 Oct 2026"),
    ("be-more-geek", "Be More Geek", "https://bemoregeek.co.uk/", S.SHOPIFY, "4.99", "50",
     "Standard £4.99 (basket check), free over £50 (delivery page), read 25 Oct 2026"),
    ("dice-cup-cafe", "Dice Cup Cafe", "https://dicecupcafe.co.uk/", S.SHOPIFY, "3.59", None,
     "Standard £3.59 (basket check of a booster box), no free threshold published, read 25 Oct 2026"),
    ("aj-toys", "AJ Toys", "https://ajtoys.co.uk/", S.SHOPIFY, None, None, "Delivery charge not yet confirmed"),
    ("hype-locker-uk", "Hype Locker UK", "https://hypelockeruk.co.uk/", S.SHOPIFY, None, None,
     "Delivery charge not yet confirmed"),
    ("jk-games", "JK Games", "https://jkgames.co.uk/", S.SHOPIFY, None, None, "Delivery charge not yet confirmed"),
    ("toy-barnhaus", "Toy Barnhaus", "https://toybarnhaus.co.uk/", S.SHOPIFY, "3.99", "30",
     "Standard £3.99 (basket check), free over £30 (delivery page), read 25 Oct 2026"),
    ("phillips-hobbies", "Phillips Hobbies", "https://phillipshobbies.co.uk/", S.SHOPIFY, "3.99", "95",
     "Standard £3.99 (basket check), free over £95 (delivery page, confirmed by basket), read 25 Oct 2026"),
    ("northumbrian-tin-soldier", "Northumbrian Tin Soldier", "https://northumbriantinsoldier.com/", S.SHOPIFY,
     "3.95", None,
     "Standard £3.95 (basket check), no free threshold published, read 25 Oct 2026"),
    ("tier-zero-games", "Tier Zero Games", "https://tierzerogames.com/", S.SHOPIFY, None, None,
     "Delivery charge not yet confirmed"),
    # Added at the owner's request on 27 Oct 2026: a UK Pokémon shop on Shopify, mostly single and graded cards,
    # so only its sealed collections are read (COLLECTIONS). Its sealed names leave the game out (ONE_GAME).
    ("clifford-tcg", "Clifford TCG", "https://cliffordtcg.co.uk/", S.SHOPIFY, "3.50", None,
     "Standard £3.50 (basket check), no free threshold published, read 27 Oct 2026"),
    # Found by searching the web for UK shops at the owner's request on 8 Nov 2026 ("you get the list of shops by
    # scouring the web for me and add them for me"), and checked: priced in pounds, sealed trading card products
    # listed, robots.txt lets our reader in, no bot challenge. Shops that turned the check away (Chaos Cards,
    # Wayland Games, We Love Collectibles, Firestorm Games, Chief Cards, Big Orbit Cards) are left out. Delivery
    # from each shop's delivery page or a test basket (check_delivery), which also fills in the rest daily.
    ("thirsty-meeples", "Thirsty Meeples", "https://thirstymeeples.co.uk/", S.SHOPIFY, "4.50", "65",
     "Standard £4.50 (basket check), free over £65 (delivery page), read 8 Nov 2026"),
    ("infinity-collectables", "Infinity Collectables", "https://infinitycollectables.com/", S.SHOPIFY, None, "25",
     "Free over £25 (delivery page); standard charge not yet confirmed, read 8 Nov 2026"),
    ("dugz-cards", "Dugz Cards", "https://dugzcards.co.uk/", S.SHOPIFY, "2.99", None,
     "Standard £2.99 (basket check), read 8 Nov 2026"),
    ("incom-gaming", "Incom Gaming", "https://www.incomgaming.co.uk/", S.SHOPIFY, None, "100",
     "Free over £100 (delivery page); standard charge not yet confirmed, read 8 Nov 2026"),
    ("west-end-games", "West End Games", "https://www.westendgames.co.uk/", S.SHOPIFY, "3.99", None,
     "Standard £3.99 (basket check), read 8 Nov 2026"),
    ("ultimate-tcg", "Ultimate TCG", "https://www.ultimatetcg.co.uk/", S.SHOPIFY, "1.25", "50",
     "Standard £1.25 (basket check), free over £50 (delivery page), read 8 Nov 2026"),
    ("lockett-labs", "Lockett Labs", "https://lockett-labs.com/", S.SHOPIFY, "4.00", "60",
     "Standard £4.00 (basket check), free over £60 (delivery page), read 8 Nov 2026"),
    ("meeples-corner", "Meeples Corner", "https://meeplescorner.co.uk/", S.SHOPIFY, "2.99", "100",
     "Standard £2.99 (basket check), free over £100 (delivery page), read 8 Nov 2026"),
    ("mox-in-the-hole", "Mox in the Hole", "https://moxinthehole.co.uk/", S.SHOPIFY, None, "100",
     "Free over £100 (delivery page); standard charge not yet confirmed, read 8 Nov 2026"),
    ("tcg-dragon", "TCG Dragon", "https://tcgdragon.co.uk/", S.SHOPIFY, "2.95", None,
     "Standard £2.95 (basket check), read 8 Nov 2026"),
    ("galleon-games", "Galleon Games", "https://galleongames.co.uk/", S.SHOPIFY, "5.95", None,
     "Standard £5.95 (basket check), read 8 Nov 2026"),
    ("toys-n-geek", "Toys 'N' Geek", "https://www.toysngeek.co.uk/", S.SHOPIFY, "2.99", "30",
     "Standard £2.99 (basket check), free over £30 (delivery page, confirmed by basket), read 8 Nov 2026"),
    ("endo-collects", "Endo Collects", "https://endocollects.co.uk/", S.SHOPIFY, None, None,
     "Delivery charge not yet confirmed"),
    ("tnocards", "TNOcards", "https://www.tnocards.co.uk/", S.SHOPIFY, "1.25", "100",
     "Standard £1.25 (delivery page), free over £100 (delivery page), read 8 Nov 2026"),
    ("toys4you", "Toys4you", "https://www.toys4you.co.uk/", S.SHOPIFY, None, "30",
     "Free over £30 (home page banner); standard charge not yet confirmed, read 8 Nov 2026"),
    ("rules-of-play", "Rules of Play", "https://rulesofplay.co.uk/", S.SHOPIFY, None, "30",
     "Free over £30 (delivery page); standard charge not yet confirmed, read 8 Nov 2026"),
    ("the-cards-hub", "The Cards Hub", "https://thecardshub.co.uk/", S.SHOPIFY, "3.50", "75",
     "Standard £3.50 (basket check), free over £75 (delivery page, confirmed by basket), read 8 Nov 2026"),
    ("pokepals", "PokePals", "https://pokepals.co.uk/", S.SHOPIFY, "2.95", None,
     "Standard £2.95 (basket check), read 8 Nov 2026"),
    ("card-galaxy", "Card Galaxy", "https://cardgalaxy.co.uk/", S.SHOPIFY, "4.99", None,
     "Standard £4.99 (basket check), read 8 Nov 2026"),
    ("the-dice-dungeon", "The Dice Dungeon", "https://thedicedungeon.co.uk/", S.SHOPIFY, "3.55", "35",
     "Standard £3.55 (basket check), free over £35 (delivery page, confirmed by basket), read 8 Nov 2026"),
    ("thistle-tavern", "Thistle Tavern", "https://thistletavern.com/", S.SHOPIFY, None, None,
     "Delivery charge not yet confirmed"),
    ("jarvvos", "Jarvvos", "https://www.jarvvos.co.uk/", S.SHOPIFY, None, "50",
     "Free over £50 (delivery page); standard charge not yet confirmed, read 8 Nov 2026"),
    ("battle-city-games", "Battle City Games", "https://battlecitygames.co.uk/", S.SHOPIFY, None, None,
     "Delivery charge not yet confirmed"),
    ("bristol-independent-gaming", "Bristol Independent Gaming", "https://www.bristolindependentgaming.co.uk/", S.SHOPIFY, None, "75",
     "Free over £75 (delivery page); standard charge not yet confirmed, read 8 Nov 2026"),
    ("wright-cards", "Wright Cards", "https://wrightcards.com/", S.SHOPIFY, "3.00", None,
     "Standard £3.00 (basket check), read 8 Nov 2026"),
    ("card-goblin", "Card Goblin", "https://www.cardgoblin.shop/", S.SHOPIFY, "3.20", "150",
     "Standard £3.20 (basket check), free over £150 (delivery page), read 8 Nov 2026"),
    ("dice-and-destiny", "Dice & Destiny", "https://www.diceanddestiny.co.uk/", S.SHOPIFY, "3.50", None,
     "Standard £3.50 (basket check), read 8 Nov 2026"),
    ("the-game-collection", "The Game Collection", "https://collect.thegamecollection.net/", S.SHOPIFY, "3.95", "30",
     "Standard £3.95 (basket check), free over £30 (delivery page), read 8 Nov 2026"),
    ("side-kicks", "Side Kicks", "https://sidekicks.co.uk/", S.SHOPIFY, None, None,
     "Delivery charge not yet confirmed"),
    ("famous-grail", "Famous Grail", "https://famousgrail.com/", S.SHOPIFY, "3.99", None,
     "Standard £3.99 (basket check), read 8 Nov 2026"),
    ("the-games-den", "The Games Den", "https://thegamesden.co.uk/", S.WEBSITE, None, None,
     "Delivery charge not yet confirmed"),
    ("pulse-collective", "Pulse Collective", "https://www.pulsecollective.co.uk/", S.WEBSITE, None, None,
     "Delivery charge not yet confirmed"),
    ("tcg-shop-uk", "TCG Shop UK", "https://tcgshopuk.co.uk/", S.WEBSITE, None, None,
     "Delivery charge not yet confirmed"),
    ("the-toy-planet", "The Toy Planet", "https://thetoyplanet.co.uk/", S.WEBSITE, None, "50",
     "Free over £50 (home page banner); standard charge not yet confirmed, read 8 Nov 2026"),
    ("langden-games", "Langden Games", "https://langdengames.co.uk/", S.WEBSITE, None, None,
     "Delivery charge not yet confirmed"),
    ("tcg-group", "TCG Group", "https://tcggroup.co.uk/", S.SHOPIFY, "2.00", "50",
     "Standard £2.00 (basket check), free over £50 (delivery page), read 8 Nov 2026"),
    ("happy-piranha", "Happy Piranha", "https://happypiranha.com/", S.SHOPIFY, "3.60", None,
     "Standard £3.60 (basket check), read 8 Nov 2026"),
    ("kershkicks", "KershKicks", "https://www.kershkicks.co.uk/", S.SHOPIFY, None, None,
     "Delivery charge not yet confirmed"),
    ("loaded-dice", "Loaded Dice", "https://www.loadeddice.uk/", S.SHOPIFY, None, "65",
     "Free over £65 (delivery page); standard charge not yet confirmed, read 8 Nov 2026"),
    ("lorecards", "Lorecards", "https://lorecards.com/", S.SHOPIFY, "3.99", "50",
     "Standard £3.99 (basket check), free over £50 (delivery page, confirmed by basket), read 8 Nov 2026"),
    ("knightly-gaming", "Knightly Gaming", "https://www.knightlygaming.co.uk/", S.SHOPIFY, None, None,
     "Delivery charge not yet confirmed"),
    ("lennies-toys", "Lennies Toys", "https://lennies.com/", S.SHOPIFY, None, "50",
     "Free over £50 (delivery page); standard charge not yet confirmed, read 8 Nov 2026"),
    # Asked to be listed through List your shop, 11 Nov 2026. A Squarespace shop: its sitemap's product pages carry
    # the price and stock (the Website source), as the Add shops check found.
    ("topaz-cards", "Topaz Cards", "https://topaz-cards.co.uk/", S.WEBSITE, "3.99", None,
     "Royal Mail Tracked 48 £3.99, one fixed fee per order whatever its size (delivery page), read 11 Nov 2026"),
]

# Discount codes shops gave for RipRaptor shoppers (Retailer.discount_code): (code, what it gives). Set on a shop with
# no code, terms or last day; a code changed in admin, or ended there with a last day, stays as it is.
DISCOUNTS = {
    "topaz-cards": ("RIPRAPTOR5", "5% off your first order"),   # the shop's own offer, 11 Nov 2026
}

# Added only once the Amazon API keys are set. Delivery figures are Amazon's
# published standard rates for items it dispatches; sellers' own charges vary.
AMAZON = ("amazon", "Amazon", "https://www.amazon.co.uk/", S.AMAZON, "4.99", "35",
          "Standard £4.99, free over £35 for items dispatched by Amazon (Amazon delivery rates page), read 1 Oct 2026")

# Added only once the eBay keys are set. Delivery comes with each listing.
EBAY = ("ebay", "eBay", "https://www.ebay.co.uk/", S.EBAY, None, None,
        "Delivery is read from each listing, to a London postcode")

# Shops that show each visitor their own currency: the address that switches to pounds.
SESSIONS = {
    "unicorn-cards": "https://unicorncards.co.uk/changecurrency/3?returnUrl=%2F",
}

# Affiliate link formats for shops whose programme the owner has joined: {url} is the product link, encoded
# for you, its query string and all. Set only on a shop with none, so one changed in admin is kept. Zatu's is
# Impact's tracked deep link: Zatu moved its programme from Rakuten Advertising to Impact, live there from 2 Dec 2026,
# and Rakuten's links recorded nothing since (the owner, 6 Dec 2026). The three numbers are fixed (RipRaptor's media
# partner, the text link ad and Zatu's campaign); only u, the product, changes.
AFFILIATE = {
    "zatu-games": "https://zatugamesltd.onepath.io/c/7918262/4136553/59855?u={url}",
}
# Formats a shop's programme has left behind: one still set exactly so is replaced by AFFILIATE's, and any other the
# owner set in admin is kept. Zatu's Rakuten deep link, as Rakuten's dashboard made it on 13 Oct 2026.
AFFILIATE_LEFT = {
    "zatu-games": ("https://click.linksynergy.com/deeplink?id=G4v6uhKa*n0&mid=53403&murl={url}",),
}

# Shopify shops read from some collections instead of the whole store: Zatu sells hundreds of thousands
# of products, and its card products sit in a few collections. A check of all of Zatu on 13 Oct 2026
# found 49 buyable card products outside trading-card-games: 46 in its broader "All Trading Card Games"
# collection and the football cards in "Football". New products filed anywhere else are caught by the
# read of the shop's newest products (importers.shopify_offers).
# Shops whose reading is paused for the owner, once: kept in the shop's "why reading is paused", so a shop the owner
# unpauses in Admin is never paused again by a later update. The owner, 23 Nov 2026, of Goblin Gaming's site showing
# Cloudflare's "Just a moment" check instead of its products now and then: "Pause Goblin Gaming". Its check is never
# worked round; Admin, Shops, untick Reading paused to try it again.
PAUSE = {
    "goblin-gaming": "Paused on 23 Nov 2026 at the owner's request: the shop's Cloudflare check sometimes blocks "
                     "RipRaptor's reads. Untick Reading paused to try again.",
}

COLLECTIONS = {
    "zatu-games": "trading-card-games top-5000-trading-card-games football",
    # Its sealed products by game; the singles sit in collections of their own. These held 401 of the
    # 458 sealed products found on 15 Oct 2026, and the newest-products read takes most of the rest.
    "impact-league-tcg": "pokemon-booster-boxes pokemon-booster-packs english-etb-ex-boxes-and-other-sealed-products "
                         "magic-the-gathering lorcana one-piece riftbound yu-gi-oh dragon-ball star-wars-unlimited "
                         "topps-products yu-gi-oh-dragonball-and-other-products",
    # Its sealed collections on 25 Oct 2026; singles, slabs and merchandise sit in collections of their own.
    "elemental-cards": "sealed-pokemon pokemon-booster-box pokemon-booster-pack elite-trainer-box-etb "
                       "collections-tins-decks japanese-and-korean-products magic-sealed lorcana-booster-box "
                       "lorcana-booster-pack one-piece-booster-box riftbound-league-of-legends troves",
    "tier-zero-games": "digimon-tcg-booster-boxes digimon-tcg-starter-decks magic-booster "
                       "magic-the-gathering-booster-boxes magic-the-gathering-booster-packs "
                       "magic-the-gathering-bundles magic-the-gathering-collector-booster-boxes "
                       "magic-the-gathering-collector-booster-packs magic-the-gathering-commander-decks "
                       "magic-the-gathering-set-boosters mtg-sealed pokemon-booster-boxes pokemon-booster-packs "
                       "pokemon-collection-boxes pokemon-elite-trainer-boxes pokemon-sealed-products "
                       "pokemon-theme-decks riftbound-boosters-booster-boxes riftbound-sealed "
                       "riftbound-sealed-product riftbound-starter-sets-champion-decks",
    "northumbrian-tin-soldier": "disney-lorcana-booster-boxes disney-lorcana-booster-packs "
                                "magic-the-gathering-booster-packs magic-the-gathering-collector-boosters "
                                "magic-the-gathering-commander-decks magic-the-gathering-pre-order-1 "
                                "pokemon-battle-decks pokemon-booster-boxes pokemon-booster-packs "
                                "pokemon-collection-boxes pokemon-elite-trainer-boxes pokemon-gift-tins "
                                "pokemon-pre-order",
    # Its four sealed collections held every sealed product on 27 Oct 2026; 2,700 single and graded cards sit
    # in collections of their own.
    "clifford-tcg": "booster-boxes booster-blister-packs etbs special-collection-boxes",
}

# Shops that sell one game and leave it out of their product names ("Surging Sparks Booster Box"): their
# products that name no game are read as this game's (Retailer.default_game). Set only on a shop with none.
ONE_GAME = {"clifford-tcg": "pokemon"}

# Shops whose standard charge is only known up to an order value; above it the charge is not published.
DELIVERY_UP_TO = {"card-empire": "20"}

# How often each kind of shop is read, in minutes. A Shopify shop is one quick request per 250 products;
# a website is read a page at a time, and the marketplaces keep their own once-a-day limit inside the
# import, so their hourly turn only retries a read that failed.
CADENCE = {S.SHOPIFY: 45, S.FEED: 60, S.WEBSITE: 60, S.EBAY: 60, S.AMAZON: 60}

# Shops that were set up before and must not be shown: prices in another currency,
# or not a stockist the owner wants compared (Asmodee UK is the distributor's own store).
HIDDEN = ["poke-collect", "asmodee-uk"]

# Shops the owner removed before deleting a shop was remembered (RemovedShop): an earlier update put them
# back, so this deletes them, with their prices and reading, and remembers them. Packrat, 21 Oct 2026.
REMOVED = ["packrat"]


class Command(BaseCommand):
    help = "Add the shops RipRaptor reads prices from. Run import_prices afterwards."

    def handle(self, *args, **options):
        shops = list(SHOPS)
        from catalogue import amazon

        if amazon.configured():
            shops.append(AMAZON)
        elif amazon.partner_tag():
            # The tag alone: Amazon switched off, never read, so a click on an Amazon button has a shop to be
            # counted against (the owner, 13 Nov 2026: "do we record how many amazon button clicks we make").
            amazon.ensure_shop(active=False)
        if settings.RIPRAPTOR_EBAY_APP_ID and settings.RIPRAPTOR_EBAY_CAMPAIGN_ID:
            shops.append(EBAY)
        by_host = {}
        for shop in Retailer.objects.only("pk", "website", "source_url"):
            for address in (shop.website, shop.source_url):
                if RemovedShop.host_of(address):
                    by_host.setdefault(RemovedShop.host_of(address), shop.pk)
        for slug, name, website, source, cost, free, note in shops:
            # The same shop added in Admin under another form of its address (www., http) or with this name.
            existing = (Retailer.objects.filter(website=website).first() or Retailer.objects.filter(slug=slug).first()
                        or Retailer.objects.filter(pk=by_host.get(RemovedShop.host_of(website), 0)).first()
                        or Retailer.objects.filter(name=name).first())
            session_url = SESSIONS.get(slug, "")
            collection = COLLECTIONS.get(slug, "")
            if existing:
                changed = []
                if existing.name != name or existing.slug != slug:
                    existing.name, existing.slug = name, slug
                    changed += ["name", "slug"]
                if session_url and existing.session_url != session_url:
                    existing.session_url = session_url
                    changed.append("session_url")
                # Collections added here reach a shop that still reads the earlier list; a list changed in
                # admin to something else is kept.
                if collection and existing.collection != collection and (
                    set(existing.collection.split()) <= set(collection.split())
                ):
                    existing.collection = collection
                    changed.append("collection")
                if ONE_GAME.get(slug) and existing.default_game_id is None:
                    existing.default_game = Game.objects.filter(slug=ONE_GAME[slug]).first()
                    if existing.default_game is not None:
                        changed.append("default_game")
                if AFFILIATE.get(slug) and (not existing.affiliate_url_template
                                            or existing.affiliate_url_template in AFFILIATE_LEFT.get(slug, ())):
                    existing.affiliate_url_template = AFFILIATE[slug]
                    changed.append("affiliate_url_template")
                # A charge stored as £0 that was never known: it is unknown, not free. A charge set in admin stays.
                if cost is None and existing.delivery_cost == 0:
                    existing.delivery_cost = None
                    changed.append("delivery_cost")
                if slug in DISCOUNTS and not (existing.discount_code or existing.discount_terms or existing.discount_ends):
                    existing.discount_code, existing.discount_terms = DISCOUNTS[slug]
                    changed += ["discount_code", "discount_terms"]
                up_to = DELIVERY_UP_TO.get(slug)
                if up_to and existing.delivery_cost_up_to is None:
                    existing.delivery_cost_up_to = Decimal(up_to)
                    changed.append("delivery_cost_up_to")
                if PAUSE.get(slug) and not existing.paused_note:
                    existing.reading_paused, existing.paused_note = True, PAUSE[slug]
                    changed += ["reading_paused", "paused_note"]
                if changed:
                    existing.save(update_fields=changed)
                if {"delivery_cost", "delivery_cost_up_to"} & set(changed):
                    self.stdout.write(f"{name}: {pricing.apply_delivery_rules(existing)} prices now show the delivery as unknown")
                self.stdout.write(f"{name}: already set up")
                continue
            if opt_out.covers(website):
                self.stdout.write(f"{name}: asked not to be on RipRaptor, not added")
                continue
            if RemovedShop.covers(slug, website):
                self.stdout.write(f"{name}: removed by the owner, not added")
                continue
            Retailer.objects.create(
                slug=slug, name=name, website=website, source_type=source, source_url=website, session_url=session_url,
                collection=collection, affiliate_url_template=AFFILIATE.get(slug, ""),
                default_game=Game.objects.filter(slug=ONE_GAME[slug]).first() if slug in ONE_GAME else None,
                delivery_cost=Decimal(cost) if cost is not None else None,
                delivery_cost_up_to=Decimal(DELIVERY_UP_TO[slug]) if slug in DELIVERY_UP_TO else None,
                free_delivery_over=Decimal(free) if free else None, delivery_note=note,
                discount_code=DISCOUNTS.get(slug, ("", ""))[0], discount_terms=DISCOUNTS.get(slug, ("", ""))[1],
            )
            self.stdout.write(f"{name}: added")
        self.set_cadence()
        for name in opt_out.adopt():
            self.stdout.write(f"{name}: was taken off at its own request, and is now kept off for good")
        for slug in HIDDEN:
            hidden = Retailer.objects.filter(slug=slug, is_active=True).first()
            if hidden:
                hidden.listings.all().delete()
                hidden.is_active = False
                hidden.save(update_fields=["is_active"])
                self.stdout.write(f"{hidden.name}: hidden")
        for slug in REMOVED:
            removed = Retailer.objects.filter(slug=slug).first()
            if removed:
                RemovedShop.record(removed)
                removed.delete()
                self.stdout.write(f"{removed.name}: removed")

    def set_cadence(self):
        """Give each kind of shop its reading interval, once.

        Only a shop still on the default that has never been read on a schedule is changed, so an
        interval the owner sets in admin is kept from then on.
        """
        default = Retailer._meta.get_field("read_every_minutes").default
        for source, minutes in CADENCE.items():
            if minutes == default:
                continue
            changed = Retailer.objects.filter(
                source_type=source, read_every_minutes=default, next_read_at__isnull=True
            ).update(read_every_minutes=minutes)
            if changed:
                self.stdout.write(f"{S(source).label}: {plural(changed, 'shop')} now read every {minutes} minutes")


def plural(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"
