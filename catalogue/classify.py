"""
Decide whether a shop product is a sealed TCG product, and if so which game
and type it is and what to call it.

Shops name things differently ("Pokemon - Surging Sparks - Booster Box (36
Packs)", "Pokémon TCG: Surging Sparks Booster Box", "Surging Sparks ETB").
This turns all of those into one clean name so prices from different shops
land on one product page.
"""

import html
import re
from decimal import Decimal
import unicodedata
from dataclasses import dataclass

from . import languages
from .matching import DAMAGED, GAME_SUFFIX, SHOP_NOTES, chosen_option, expand, mend

# slug, name, short name, words that identify the game in a title, vendor or tag
GAMES = [
    # First, because its sets are named after anime that other games' words could otherwise claim.
    ("union-arena", "Union Arena", "Union Arena", ("union arena", "union-arena")),
    ("pokemon", "Pokémon", "Pokémon", ("pokemon", "pokémon", "ptcg")),
    ("magic-the-gathering", "Magic: The Gathering", "Magic", ("magic the gathering", "magic: the gathering", "mtg", "magic:")),
    ("one-piece", "One Piece Card Game", "One Piece", ("one piece",)),
    ("lorcana", "Disney Lorcana", "Lorcana", ("lorcana",)),
    ("yu-gi-oh", "Yu-Gi-Oh!", "Yu-Gi-Oh", ("yu-gi-oh", "yugioh", "yu gi oh")),
    ("star-wars-unlimited", "Star Wars Unlimited", "Star Wars", ("star wars unlimited", "star wars: unlimited", "star wars")),
    ("flesh-and-blood", "Flesh and Blood", "Flesh and Blood", ("flesh and blood", "flesh & blood")),
    ("digimon", "Digimon Card Game", "Digimon", ("digimon",)),
    ("dragon-ball", "Dragon Ball Super Card Game", "Dragon Ball", ("dragon ball",)),
    ("riftbound", "Riftbound", "Riftbound", ("riftbound",)),
    ("cardfight-vanguard", "Cardfight!! Vanguard", "Vanguard", ("cardfight", "vanguard overdress", "vanguard: overdress")),
    ("weiss-schwarz", "Weiss Schwarz", "Weiss Schwarz", ("weiss schwarz", "weiß schwarz", "weiss-schwarz")),
    # Sports cards: football first, then American football, basketball, baseball and racing. Its address was
    # football while it held football cards only (catalogue/sports.py, which files them by product line).
    ("sports-cards", "Sports cards", "Sports", ("football", "soccer", "match attax", "adrenalyn", "premier league",
                                                 "champions league", "uefa", "fifa", "topps football", "panini football",
                                                 "world cup", "euros 20", "euro 20", "merlin heritage", "topps merlin",
                                                 "bundesliga", "la liga", "serie a", "topps now", "women's super league",
                                                 "topps tier one", "topps finest", "panini prizm", "panini select",
                                                 "panini donruss", "panini obsidian", "panini mosaic", "panini score",
                                                 "(nfl)", "(nba)", "(mlb)", "basketball", "baseball", "nascar")),
]

# Order matters: the first matching type wins.
TYPES = [
    ("collector_booster_box", ("collector booster box", "collector booster display", "collector display", "collector box")),
    ("collector_booster_pack", ("collector booster pack", "collector booster", "collector pack")),
    ("elite_trainer_box", ("elite trainer box", "etb", "trainer box")),
    ("collection_box", ("ultra premium collection", "super premium collection", "premium collection", "collection box",
                        "collector's box", "collectors box", "illumineer's trove", "illumineers trove", "trove", "box set",
                        "gift box", "collection", "figure box", "poster box", "pin box", "surprise box", "battle box", "starter kit",
                        "starter pack", "mega tin", "mega multipack", "multipack", "mega pack",
                        # Sealed boxes that are neither boosters nor decks: MTG's Scene Box and Draft Night, and the
                        # advent calendars shops call holiday calendars.
                        "scene box", "draft night", "holiday calendar", "advent calendar",
                        # Yu-Gi-Oh's tuck boxes, Pokemon Center special boxes, Lorcana's co-op Illumineer's Quest.
                        # Not One Piece's Illustration Box: its name is only its code, which names lose.
                        "tuck box", "special box", "illumineer's quest", "illumineers quest")),
    ("booster_box", ("booster box", "booster display", "display box", "display", "case of 36", "box of 36", "box of 24", "box of 30",
                     "hobby box", "retail box", "blaster box", "mega box", "jumbo box", "value box", "premium box", "fat pack box",
                     "hanger box", "full box")),
    ("bundle", ("booster bundle", "bundle", "sleeved booster 3", "blister")),
    ("deck", ("commander deck", "starter deck", "starter decks", "theme deck", "battle deck", "league battle deck", "start deck", "trial deck",
              "deck", "precon", "two player starter", "2 player starter", "2-player starter")),
    ("tin", ("tin", "super tin", "booster tin")),
    ("gift_set", ("gift set", "gift pack")),
    ("booster_pack", ("booster pack", "booster", "pack", "packet", "checklane", "sleeved")),
]

# Live rips and breaks: a seller opens packs on a stream and posts what comes out, which is not a sealed product
# ("Vivian's Collectible's YouTube Live Rips", Famous Grail, filed under Delta Reign; the owner, 9 Nov 2026: "catch the
# live rip listings automatically"). Part of NOT_SEALED, so a shop's read refuses one and the hourly tidy-ups take one
# off; ebay.junk reads it too. "Breaking News" (a Magic set) is not a break, nor "Live Grand Prix" a live rip.
LIVE_RIP_PATTERN = (
    r"\blive\s*(?:rips?|ripping|breaks?|openings?|opens?|streams?|streaming|sessions?)\b|"
    r"\b(?:box|pack|case|group|team|random|mystery|personal|hobby)\s*breaks?\b|\bbreak\s*(?:slots?|spots?)\b|"
    r"\brip(?:s|ping)?\s*(?:&|and|\+|'?n'?)\s*ships?\b|\bpack\s*openings?\b|\b(?:youtube|twitch|whatnot)\b|"
    r"\btik\s?tok\s+live\b|\b(?:on|via)\s+(?:the\s+)?(?:live\s*)?stream\b|\bopened\s+(?:live|for you|on camera)\b|"
    r"\bwe\s+(?:open|rip)\b"
)
LIVE_RIP = re.compile(LIVE_RIP_PATTERN, re.I)

# Things a shop sells beside its sealed products that are no product of ours at all. The audit of 17 Nov 2026 found
# about ninety such pages among the 6,847 the sitemap offered, and the owner chose that the ones the rules are sure
# of come down by themselves ("Approve, remove sure ones"). Part of NOT_SEALED, so a shop's read refuses one and the
# hourly tidy takes its page down (410 Gone). Each rule was run over every live product address first, and takes
# down nothing but what its comment names. A traded-in box and a mystery pack are the owner's to decide, never
# these rules' (catalogue/not_products.py).
NOT_PRODUCT_PATTERN = (
    # Another card game than the ones the site lists: "Naruto TCG Konoha Shidai Booster Box" has no game's name in
    # its title, so it took the game of the shop's own category and was Magic's cheapest play booster box at £53.50
    # (a test of the site, 15 Dec 2026). Not a Union Arena set that carries the name.
    r"^(?!.*\bunion[\s-]+arena\b).*\b(?:naruto|boruto|kayou)\b|"
    # Gundam and Buddyfight, in the same way: two Gundam sets were labelled Dragon Ball on the Deals page (24 Dec 2026).
    # Not a Union Arena or Weiss Schwarz set that carries the name.
    r"^(?!.*\b(?:union[\s-]+arena|weiss|weiß)\b).*\b(?:gundam|buddy[\s-]?fight)\b|"
    # A subscription ("Pack Club Monthly Subscription", "Anime Club Subscription Monthly Booster Packs").
    r"\bsubscriptions?\b|"
    # A multi-buy offer ("Buy 12 Booster Packs Get 5 Off", "Buy 2 ... Play Booster Boxes Save 10", "Buy Both ...
    # Scene Boxes for 45"). "Buy One Piece OP-13 Booster Box" is a shop's wording for a product (tidy_name).
    r"^\s*buy\s+(?:\d+|both|any|two|three)\b.*\b(?:get|save|for|off)\b|"
    # A place at an event ("Hertfordshire Pokemon Club December 2026 Entry (No Pack)", "Star Trek Draft Night (Per
    # Player)", "Locals August OP13 Booster Prizing Monday 3rd August", "... One Piece Store Treasure Cup December
    # 2026"). An Entry Deck or Entry Set is a product, and so are a tin's "New Entries" and a Draft Night box.
    r"\bentry\b(?!\s+(?:decks?|sets?|packs?|box|kit)\b)|\bper player\b|\blocals\b|\bprizing\b|"
    r"\bstore (?:treasure cup|championship)\b|"
    # A deposit towards a product ("... Ultra Premium Collection 20 Deposit, 600 Invoiced Before Dispatch"): its
    # price is not the product's.
    r"\bdeposit\b|"
    # Merchandise, toys and video games filed beside the cards: Star Wars action figures (The Vintage Collection,
    # The Black Series), De Agostini figurines, tin signs, caps, bags, cushions, football club calendar diaries,
    # pin badges, consoles and their games, and Squaroes deck boxes. Car air fresheners: "Newcastle United FC 3pk
    # Retro Air Freshener" (Infinity Collectables) read as a sports card pack and reached the Deals page's restocks
    # (the owner's brief, 5 Dec 2026). No card product is an air freshener.
    r"\bstar wars\b.*\b(?:vintage collection|black series)\b|\bfigurines?\b|\bstatues?\b|\bdie[- ]?cast\b|"
    r"\b(?:air|car) fresheners?\b|"
    # Sleeves and tools for Star Wars Unlimited and Armada, whose names say pack and nothing of sleeves: "Double Sleeving
    # Pack Space Blue" at £13.94 was among the Boxing Day drops (an audit of the site, 26 Dec 2026).
    r"\b(?:double )?sleeving\b|\bmovement tools?\b|\brange rulers?\b|\b(?:command )?dial packs?\b|\bupc mats?\b|"
    r"\btin signs?\b|\bbaseball caps?\b|\b(?:crossbody|carry|tote|shoulder) bags?\b|\bcushions?\b|"
    r"\bcalendar diary\b|\bpin badges?\b|\bbobble[- ]?heads?\b|\bbitty pop\b|\bamiibo\b|\bnintendo switch\b|"
    r"\bps[45]\b|\bvideo games?\b|\bgame cartridges?\b|\bsquaroes?\b|"
    # A single card a shop lists with its language, condition and finish ("... Ultimate Rare English Excellent
    # Normal", "... French Excellent 1st Edition", "... English Light Played Normal"), a Yu-Gi-Oh! card's own number
    # ("RA02-EN023", "CBLZ-EN065"), and a lot of cards ("Chinese Shiny 6 Card Lot").
    r"\b(?:english|french|german|spanish|italian|portuguese|japanese|korean|chinese)\s+(?:near mint|mint|excellent|"
    r"good|light(?:ly)? played|played|poor)\s+(?:normal|foil|holo|1st edition|first edition|unlimited)\s*$|"
    r"\b(?:ultimate|ghost|starlight|platinum|starfoil) rare\b|\b[a-z0-9]{3,4}[- ](?:en|fr|de|it|sp|pt|jp|kr)\d{3}\b|"
    # "... Elemental HERO Glow Neos LCGX EN061 As New Rare card" (the owner's catalogue log, 17 Nov 2026): the
    # card's number written with a space, and a title that calls itself a card.
    r"\b(?:common|rare) card\b|\bcard lot\b|"
    # One Piece and Digimon singles from a shop that names each card's number, rarity and art, then the set it came
    # from, which says booster or collection ("PRB02-003 LuckyRoux (Rare) (Alternative Art) (Foil) - English One
    # Piece TCG Card - PRB02 ... Premium Booster Vol 2", "EX1-066 Analog Youth (Rare) (Alternative Art) Digimon
    # Card - BT21 Booster ..."): about twenty were product pages Google showed (the owner, 28 Nov 2026, from Search
    # Console). A title that calls itself a TCG card, a rarity or an art in brackets, or a card number followed by a
    # rarity, is a single card. A card file set stays a product.
    r"\btcg\s+card\b(?!\s*(?:games?|files?)\b)|"
    r"\((?:common|uncommon|rare|super rare|secret rare|special rare|leader|promo|parallel|box topper|"
    r"alt(?:ernat(?:e|ive))? art)\)|"
    r"\b[a-z]{1,4}\d{1,2}[- ]\d{3}\b.*\b(?:common|uncommon|rare|leader|alt(?:ernat(?:e|ive))? art|foil)\b"
)

# A title with any of these is not a sealed product we list. A card number leads a single's title ("OP01-001",
# "BT22-045", "LOB-001"); "Set 01", "OP 18" and "SV 151" lead a set's name, and a title that goes on to name a
# box, pack or deck is the sealed product.
# A card from a set's gallery, numbered within it: Radiant Collection "RC29/RC32", Trainer Gallery "TG05/TG30",
# Galarian Gallery "GG44/GG70", Shiny Vault "SV49/SV94". The plain "29/32" rule misses it, the letters being part of
# the number. The same letters both sides and a gallery of 20 cards or more, so two starter decks ("ST12/ST13") or two
# sets ("SV9/SV10") sold together are no card.
GALLERY_NUMBER = r"\b(?P<gallery>rc|tg|gg|sv)\d{1,3}\s*/\s*(?P=gallery)(?:[2-9]\d|\d{3})\b"

NOT_SEALED = re.compile(
    r"(?<!\bwith )\bdon!* card\b|\bcards only\b|\bno box\b|^\s*(?:[A-Z]{1,4}\d{1,2}[- ]\d{3}|[A-Z]{2,4}-\d{3})\b(?!.*\b(?:booster|box|pack|deck|bundle|display|tin|collection)\b)|\b(?:super|ultra|secret|hyper|special|alternate|alt) ?(?:art )?rare\b|\brare foil\b|"
    r"\b(?:common|uncommon|rare)\s*:|\bpromo\s*:|\bfoil\s*:|"
    r"\b\d{1,3}\s*/\s*\d{1,3}\b|\bsingle\b(?!\s+(?:booster\s+)?pack\s+blister)|holofoil|holo rare|reverse holo|\bfoil\b(?!.*booster)|"
    # Pokemon promo card numbers ("Iron Bundle SVP 066 - Holo"): set codes have one or two digits, promos three.
    r"\b(?:svp|swshp?|smp?|xyp?|bwp?)[ -]?\d{3}\b|\bholo\b(?!\s*(?:collection|box|tin|booster|pack))|\bplaymat\b|\bsleeves?\b|\bbinders?\b|"
    # A folio is a portfolio: "Tournament Folios 3 Pack" (three binders) was a booster pack on the English Pokémon
    # booster packs page (a test of the site, 15 Dec 2026).
    # A clear case or guard for a box: "Booster Box Acrylic Display" led a search for booster boxes, out of stock (a
    # test of the site, 15 Dec 2026). A collection's acrylic standee is part of a sealed product.
    r"\bacrylic\b(?!\s+standees?\b)|\bprotectors?\b|\bmagnetic\b|"
    r"\bdeck box\b|\bportfolios?\b|\bfolios?\b|\btop[- ]?loader|\bevent\b|\bpre[\s-]?release event\b|\bticket\b|\bcase\b(?! of)|\bcarton\b|"
    # A plush packed in a tin with booster packs is the tin ("Electric Plush Blind Box Tin", Solent Cards), also
    # in an address that glues the tin to the next word ("...-blind-box-tinsimplified-chinese"). Not "tiny".
    # A box sold as dented, B grade or with a ripped wrap is not the sealed product at its price: "(Slightly Dented Box )"
    # was a page of its own (the owner, 26 Dec 2026), since only "damaged" was read.
    + DAMAGED + r"|"
    r"\bopened\b|\bripped seals?\b|\bcut seals?\b|\bbroken seals?\b|\bseals? (?:ripped|cut|broken)\b|\bempty\b|\bdice\b|\b(?:life|damage|spin ?down|loyalty|token)[ -]?counters?\b|\bstorage\b|\bfigure\b(?! (?:box|collection)\b)|\bplush\b(?!.*\btins?(?![a-rt-z]))|\bkeyring\b|\bposter\b(?! (?:box|collection)\b)|"
    # Toys and building sets that carry a card game's name, not cards. FANDROP is Moose Toys' blind box figures: a
    # shop's "FANDROP Star Wars ... Display" read as a Star Wars Unlimited booster box and led Booster boxes at £13.98
    # when the owner asked Rip for cheap Korean booster boxes on 15 Nov 2026 ("Not good result").
    r"\bnanoblock\b|\bmega construx\b|\bmega bloks\b|\blego\b|\bfunko\b|\bfandrop\b|\bbuilding (?:block|set)s?\b|"
    # Anime figures, by their makers and their lines, whose titles never say figure. The owner, 8 Dec 2026, of
    # "Jewelry Bonney (Most Free Future Ver.) Battle Record Collection Banpresto" at £22.99 on the site and on his
    # Christmas post as a One Piece collection box: "Shouldn't have made it on". The shop filed it under One Piece and
    # "Collection" made it a collection box. No card product is made by a figure maker or named after a figure line.
    # Mighty Jaxx makes blind box figures: one led One Piece's premium collections (24 Dec 2026).
    r"\bmighty\s?jaxx\b|\bbanpresto\b|\bbandai spirits\b|\bgood smile\b|\bkotobukiya\b|\bmega ?house\b|\bmax factory\b|"
    r"\btamashii nations\b|\bfuryu\b|\bsega prize\b|\btaito prize\b|\bnendoroids?\b|\bfigma\b|\bpop up parade\b|"
    r"\bbattle record collection\b|\bgrandista\b|\bdxf\b|\bking of artist\b|\bglitter (?:&|and) glamours\b|"
    r"\bichibansho\b|\b(?:s\.?\s?h\.?\s?)?figuarts\b|\bsofvips\b|\bq ?posket\b|\bvibration stars\b|\bmasterlise\b|"
    r"\bportrait of pirates\b|\bworld collectable figure\b|\bwcf\b|\bvariable action heroes\b|\bartfx\b|"
    # Star Wars miniatures and board games, which wargaming shops sell by the hundred: "Star Wars" alone would
    # make each a Star Wars Unlimited booster pack ("Star Wars: Shatterpoint ... Mission Pack", 365 Games).
    r"\bshatterpoint\b|\bstar wars\W+(?:x-?\s?wing|armada|legion|imperial assault|destiny|outer rim|villainous|"
    r"rebellion|rivals)\b|"
    r"\bcode card\b|\bgraded\b|\bpsa\b|\bcgc\b|\bproxy\b|\bbulk\b|\blot of\b|\bjapanese single|\bpromo card\b|"
    # One card from a set whose own name has a word for a sealed product: the Chinese Gem Pack sets put three cards
    # on the site as booster packs (the owner, 30 Nov 2026: "please correct these cards that have made it on the
    # site. Please prevent this"), and Magic's Mystery Booster a fourth. What only a card's title says: a grade
    # ("Gem Mint 10", the graders PSA and CGC leave off), a card number of four digits or after a hash
    # ("#0813/14", "1701/04", "#0705"; never a season, "2025/26"), a choice of card, a rarity or a card's condition
    # in brackets ("(Mythic)", "(English / Excellent / Normal)").
    r"\bbgs\b|\bbeckett\b|\bsgc\b|\bgem[\s-]*(?:mint|mt)\b|\bmint\s+(?:9|10)\b|\bace\s+grad(?:ing|ed)\b|\bslab(?:bed|s)?\b|"
    # Not the "&#039;" a shop's page writes an apostrophe as ("Ursula&#039;s Return Booster Box").
    r"(?<!&)#\s?\d{3,4}\b|(?<!&)#\s?\d{1,4}\s*/\s*\d{1,4}\b|\b(?!(?:19|20)\d\d\s*/)\d{4}\s*/\s*\d{2,4}\b|"
    r"\b(?:choose|pick|select)\s+(?:your|a|any)\s+(?:own\s+)?(?:cards?|singles?)\b|\(mythic(?: rare)?\)|"
    r"\(\s*[a-z]+\s*/\s*(?:mint|near mint|excellent|good|light(?:ly)? played|played|poor)\s*/\s*[a-z -]+\)|"
    # Football club merchandise a shop files beside its cards, which its Football category made sports cards: "Arsenal
    # FC Fan Bundle", "Arsenal FC Signature Gift Set" (a ball, a bottle and a pump), "Celtic FC Fan Bundle" and
    # SoccerStarz figures (the owner, 30 Nov 2026: "gift sets are making it on"). A club named with something to buy
    # and no card maker, line or the word card is the club's shop, not cards: "Topps Arsenal FC Team Set" stays.
    r"\bsoccerstarz\b|\bfan bundles?\b|\bsignature gift sets?\b|"
    r"^(?!.*\b(?:panini|topps|futera|leaf|upper deck|bowman|match attax|adrenalyn|merlin|donruss|prizm|cards?|tcg)\b)"
    r".*\b(?:a\.?f\.?c|f\.?c)\b(?=.*\b(?:gift|bundle|team packs?|kit|sets?)\b)|"
    # A Gem Pack card with none of those ("Glaceon V Gem Pack 2"): the set's name with a card's suffix and no word for
    # anything sealed. The set's own packs and boxes say booster, box or display, or name no card.
    r"^(?=.*\bgem pack\b)(?!.*\b(?:booster|box|display|bundle|case)\b).*\b(?:vmax|vstar|v-union|gx|ex|v)\b|"
    # A card from a set whose name has "collection" in it, which made each one a collection box (the owner, 3 Dec
    # 2026, of "Pikachu RC29/RC32 Generations Radiant Collection Pokémon TCG English" at £92.90: "Cards are getting
    # through again"). Ten were pages that day. A gallery's card number (GALLERY_NUMBER); a gallery named with no word
    # for anything sealed ("Generations Radiant Collection RC22 Diancie"), since no sealed product is named after
    # one (not Shiny Vault, which is also a shop's name); and "ungraded", said only of a single card ("Bulbasaur 2026
    # Pokemon Mega Evolution First Partners Collection Promo 37 Ungraded One Size", eight of them).
    + GALLERY_NUMBER + "|"
    r"^(?!.*\b(?:booster|box(?:es)?|tins?|packs?|bundles?|displays?|decks?|blisters?|elite trainer|etb)\b)"
    r".*\b(?:radiant collection|trainer gallery|galarian gallery)\b|\bungraded\b|"
    r"\(near mint\)|\bnear mint\b|\blightly played\b|\bmoderately played\b|\(nm\)|\bpromo pack\b|\bpromotion pack\b|\bpower pack\b|"
    r"\bborderless\b|\bextended art\b|\(showcase\)|\bfoil etched\b|\bart card\b(?!.*tin)|"
    r"\b(?:x|×)\s?\d+\b|\b\d+\s?(?:x|×)\b|\bpack of \d+\b|\bbundle of \d+\b|"
    r"\bmystery booster(?: \d)?\s*$|\bmystery (?:box(?:es)?|bundles?|bags?|packs?)\b|\bdeck protectors?\b|\bprotectors?\b|\bholder\b|\bplay ?mat\b|\bgamegenic\b|\bultra[- ]pro\b|\bdragon shield\b|\bultimate guard\b|\bbastion\b|\bsidekick\b|\bsquire\b|\bwatchtower\b|\bsatin tower\b|\bzip-?up\b|\bart sleeves\b|\bcard holder\b|\bdeck holder\b|\bmatte sleeves\b|\bboxgods?\b|\bonline (?:deck )?code\b|\bprize pack\b|\bleague promo\b|\bnon-?holo\b|"
    r"\(planeswalker deck card\)|\bdeck card\b|\(borderless art\)|\bfull art\b(?!.*(?:box|tin|bundle|collection box))|"
    r"\btokens?\b|\bemblem\b|\bcode sheet\b|\bonline code\b|\bcard dividers?\b|\bdeck pods?\b|\(display commander\)|"
    # Second-hand stock ("Mega Charizard ex Tin (TRADE IN)"): the site lists new products. A bracketed
    # "(TRADE)" or "(TRADE/IMPORT)" tag is not explained by the shop, so it is treated the same.
    r"\btrade[- ]?ins?\b|\(trade\b[^)]*\)|\bpre[- ]?owned\b|\bsecond[- ]?hand\b|"
    r"\btheme booster card\b|\bbooster card\b|\bstickers?\b|\bmini album\b|\bcrates?\b|\bdeck box(?:es)?\b|\bcard case\b|"
    r"\bposters?\b(?! (?:box|collection)\b)|\bbeanie\b|\bscarf\b|\bfigures\b|\binch\b|\bmug\b|\bkeychain\b|\bwallet\b|\bhoodie\b|\bt-shirt\b|\bsocks\b|\bpuzzle\b|\bsofbits\b|\bshokugan\b|"
    # Card games the site does not cover, which TCG shops file under a game it does: Kayou's My Little Pony packs sat
    # under Pokémon (the owner, 5 Nov 2026: "my little pony isn't pokemon").
    r"\bmy little pony\b|\bmlp\b|"
    # Football boots and trainers, which a sports shop that sells cards too names "... World Cup Pack ... UK 10": 330
    # pages on 9 Nov 2026, one for each shoe size, read as booster packs. A card product never leads with a
    # sportswear maker or gives a shoe size.
    r"^\s*(?:\d{4}\s+)?(?:adidas|nike|new balance|puma|a bathing ape|bape|reebok|asics|mizuno|under armour|skechers|"
    r"converse)\b(?!.*\b(?:booster|box|tins?|decks?|collection|display|bundle)\b)|\blaceless\b|\bfootball boots?\b|"
    r"\b(?:kids\s+)?uk\s*\d{1,2}(?:\.5)?k?\s*(?:[-/|]\s*)?(?:us\s*\d{1,2}(?:\.5)?\s*(?:[-/|]\s*)?)?eu\s*\d{2}\b|"
    + LIVE_RIP_PATTERN + "|" + NOT_PRODUCT_PATTERN + "|" +
    # A frame to show a card in ("Center Japan Pikachu Face Card Display Frame", Japan2UK) is an accessory, which
    # the owner saw on a Booster boxes tile on 4 Nov 2026. A sealed box that comes with one ("Umbreon Display Frame
    # Collection Box", "Display Frame Gift Box") says box, set or collection after the frame, so it stays.
    r"\bdisplay frames?\s*(?:\([^)]*\))?\s*$|"
    # A clear plastic case to stand a box in ("Acrylic Booster Box Display Japanese Pokémon Booster Box", Card Galaxy,
    # £19.98 at the top of Booster boxes on 9 Nov 2026): a display for a box, not one. A sealed product sold with one
    # says so after a plus or "with" ("Elite Trainer Box + Acrylic Case Bundle"), and "case" already marks that.
    r"(?<!\+ )(?<!with )\bacrylic\s+(?:(?:booster\s+box|booster\s+pack|etb|elite\s+trainer\s+box|card|pack|box)\s+)?"
    r"(?:display|case|protector|stand|holder|frame|box)s?\b|"
    # Stationery and homeware from the Pokémon Center and the like, which a shop files beside its cards: "Center Japan
    # Pikachu Desktop File" came in as a booster box on 10 Nov 2026, with notebooks and a plate collection. A card file
    # set ("Pokémon GO Card File Set") is a sealed product and stays.
    r"\b(?:desktop|clear|a4|a5)\s+files?\b|\bnotebooks?\b|\bplate\s+collection\b|\bmelamine\b|"
    # Model kits and their stands ("Grand Ship Collection Going Merry ... Display Stand").
    r"\bdisplay\s+stands?\b|\bgrand\s+ship\s+collection\b|\bmodel\s+kits?\b|\bplastic\s+models?\b",
    re.I,
)
# A shop category of things that are not cards, however it goes on: "Storage File Display" (Japan2UK) put a desktop file
# among the booster boxes. NOT_SEALED_TYPES matches a whole category; this matches a word in one.
NOT_SEALED_CATEGORY = re.compile(r"\b(?:storage|stationery|accessor(?:y|ies)|merch(?:andise)?|homeware|apparel|"
                                 r"clothing)\b", re.I)
# What only a single card's title says: a card number ("Eevee 133/165", not a date), a Pokémon promo number
# ("SVP 066"), a rarity, a grade or a card's condition. A marketplace title that says one sells cards from a
# product, not the product: "*SEALED* Pokémon TCG 2025 Holiday Calendar Eevee 133/165 Pikachu 025/165" on eBay
# was the Holiday Calendar's cheapest price on 24 Oct 2026. Narrower than NOT_SEALED, whose "1x" and "single"
# sellers also write of a sealed box or pack.
SINGLE_CARD = re.compile(
    r"(?<![/\d])\b\d{1,3}\s*/\s*\d{1,3}\b(?!\s*/\s*\d)|\b(?:svp|swshp?|smp?|xyp?|bwp?)[ -]?\d{3}\b|"
    r"\b(?:super|ultra|secret|hyper|special|illustration|alternate|alt) ?(?:art )?rare\b|\brare foil\b|holofoil|"
    r"\bholo rare\b|\breverse holo\b|\bgraded\b|\bpsa\b|\bcgc\b|\bbgs\b|\bpromo cards?\b|\bnear mint\b|\(nm\)|"
    r"\blightly played\b|\bgem[\s-]*(?:mint|mt)\b|(?<!&)#\s?\d{1,4}\s*/\s*\d{1,4}\b|"
    r"\b(?!(?:19|20)\d\d\s*/)\d{4}\s*/\s*\d{2,4}\b|\b(?:choose|pick|select)\s+(?:your|a|any)\s+(?:own\s+)?cards?\b|"
    + GALLERY_NUMBER + r"|\bungraded\b",
    re.I,
)
# "Booster Box (36x Packs)" says what is inside the box, not that it is a multi-buy, but NOT_SEALED's
# "36x" rule would refuse it. Only a count of 6 to 36 packs in brackets straight after the box itself
# ("Booster Box (36x Packs)", "Display [24x Packs]") is rewritten, and only once. Any other count stays
# and is refused: "Booster Box (36x Packs) + 6x Booster Packs", "2 Booster Boxes (36x Packs)",
# "10x Booster Packs (Display Box)", "Mystery Box (10x Booster Packs)", and an unbracketed
# "Booster Box - 10x Booster Packs", which could as well be a box with packs added.
BOX_CONTENTS = re.compile(
    r"\b((?:booster\s+)?display(?:\s+box)?|booster\s+box|elite\s+trainer\s+box|etb)\b\s*[-–:]?\s*"
    r"([(\[]?)\s*(\d{1,2})\s?[x×]\s*((?:sealed\s+)?(?:booster\s*)?packs?)\b\s*([)\]]?)",
    re.I,
)


def box_contents(title, bracketed=True):
    """The title with a box's own pack count written as a count, not a multi-buy.

    ``bracketed=False`` is for shop addresses, which never keep brackets ("...-booster-box-36x-packs").
    """
    def rewrite(m):
        if not 6 <= int(m.group(3)) <= 36 or (bracketed and not (m.group(2) and m.group(5))):
            return m.group(0)
        return f"{m.group(1)} {m.group(2)}{m.group(3)} {m.group(4)}{m.group(5)}"
    return BOX_CONTENTS.sub(rewrite, title or "", count=1)


# Pack counts in a title or a variant label: "(36 Packs)", "36x Booster Packs", "18 Packs".
PACK_COUNT = re.compile(r"\b(\d{1,3})\s?[x×]?\s*(?:sealed\s+)?(?:booster\s*)?(?:packs?|boosters?)\b", re.I)
# Variant labels that are another amount of the same thing, never the product itself.
OTHER_AMOUNT = re.compile(r"\b(?:case|cases|half|quarter|carton|bundle of|set of|lot of)\b|\bx\s?\d|\d\s?x\b", re.I)


# A variant that is a price for buying several: "Buy 3+", "3+", "6+ boxes", "Buy 2", "2 or more". Each costs that only
# when that many are bought, so it never prices one (the owner's test, 15 Dec 2026: "Buy 3+/6+ variants" among the
# elite trainer boxes under £50, and "never rank multi-buy as single"). "Buy 1" and "1+" are the price of one.
MULTI_BUY = re.compile(r"(?:\bbuy\s+)?(\d{1,2})\s*\+(?=\s*(?:$|[)\],/]|units?\b|items?\b|boxes\b|box\b|packs?\b|or\s+more\b))"
                       r"|\bbuy\s+(\d{1,2})\b|\b(\d{1,2})\s+or\s+more\b", re.I)
MULTI_BUY_VARIANT = "a multi-buy price, not the price of one"


# The variant beside them that is the price of one: "Buy 1", "1", "1+", "Single". It is the page's own product, so its
# label is not part of the product's name (one_label): left on, "... Elite Trainer Box (Buy 1)" made a page of its own.
ONE_OF = re.compile(r"(?:buy\s+)?(?:1|one)\s*\+?(?:\s*(?:unit|item|only))?|single(?:\s+(?:unit|item))?", re.I)


def one_label(label):
    """Whether a variant label only says "one of it" (ONE_OF)."""
    return bool(ONE_OF.fullmatch((label or "").strip()))


# A variant that names the price everyone pays: "Standard price", "Regular price", "RRP", "Non-member price". It is
# the page's own product, so its label is no part of the product's name. Left on, a shop's "30th Celebration Booster
# Bundle (Standard price)" was a product of its own, one shop beside the same bundle at 16, and so were the shop's
# Elite Trainer Box, Knock Out Collection and Eevee blister (the owner, 16 Dec 2026: "Stop this happening").
STANDARD_PRICE = re.compile(
    r"(?:(?:standard|regular|normal|full|retail|public|usual|everyday|non[\s-]?members?)\s+(?:price|rrp)|r\.?r\.?p\.?)",
    re.I)
# A variant that is a price only some customers can pay: members, a club, loyalty, VIP, subscribers or the trade. It
# is never the price of the product to a shopper, so it prices nothing: "Member price" beside "Standard price".
RESTRICTED_PRICE = re.compile(
    r"(?<!non-)(?<!non )(?<!non)\b(?:members?|membership|club|loyalty|vip|subscribers?|subscription|patreon|trade|"
    r"wholesale|staff)\b(?:['’]s?)?\s*(?:only\s+)?(?:price|pricing|rate|discount|deal)\b"
    r"|\b(?:price|discount)\s+(?:for\s+)?(?:members?|vip|subscribers?)\b",
    re.I)
RESTRICTED_PRICE_VARIANT = "a price only some customers can pay"


def standard_price_label(label):
    """Whether a variant label only names the price everyone pays (STANDARD_PRICE)."""
    return bool(STANDARD_PRICE.fullmatch((label or "").strip()))


def restricted_price_label(label):
    """Whether a variant label names a price only some customers can pay (RESTRICTED_PRICE)."""
    return not standard_price_label(label) and bool(RESTRICTED_PRICE.search(label or ""))


def multi_buy_label(label):
    """Whether a variant label names a price for buying two or more (MULTI_BUY)."""
    return any(int(next(n for n in found if n)) > 1 for found in MULTI_BUY.findall(label or ""))


def variant_differs(page_title, label, shop_type=""):
    """Why a variant on a product page is not the page's product ("" when it is).

    A shop's page for a booster box may offer "1 Pack", "18 Packs", "Half Box" or "Case (6 Boxes)" as
    variants. Each is a different product at a different price, so none may price the box. A variant
    that names another kind, another amount or a pack count the page's own title does not state is
    left out; "English", "Japanese" or the page's own count ("36 Packs" on "...(36x Packs)") are not.
    """
    if not label or standard_price_label(label):
        return ""
    if restricted_price_label(label):
        return RESTRICTED_PRICE_VARIANT
    if multi_buy_label(label):
        return MULTI_BUY_VARIANT
    if OTHER_AMOUNT.search(label):
        return "a variant of another amount"
    kind, page_kind = label_kind(label), find_type(page_title, shop_type)
    if kind is not None and page_kind is not None and kind != page_kind:
        return "a variant of another kind"
    counts = {int(n) for n in PACK_COUNT.findall(label)}
    if counts and not counts <= {int(n) for n in PACK_COUNT.findall(page_title)}:
        return "a variant of another amount"
    return ""


def label_kind(label):
    """The kind of product a variant label names ("1 Pack" is a booster pack), or None. A number of
    packs above one names no kind: it is a count, not a pack."""
    folded = unicodedata.normalize("NFKD", label or "").encode("ascii", "ignore").decode().lower()
    words = [word[:-1] if len(word) > 3 and word.endswith("s") else word for word in re.findall(r"[a-z0-9']+", folded)]
    text = f" {' '.join(words)} "
    counts = [int(word) for word in words if word.isdigit()]
    for kind, phrases in TYPES:
        if any(f" {phrase} " in text for phrase in phrases):
            if kind == "booster_pack" and any(n > 1 for n in counts):
                return None
            return kind
    return None


# A name for either of two products ("30th Mew or Mewtwo Figure box"): its price is neither's to compare, so no page is
# made for it (the owner, 26 Dec 2026). A shop that sends one at random sells the product other shops list, and Trick or
# Trade is a set. Only of a page's own name: a shop's title on a page the site has already keeps its price there.
EITHER = re.compile(r"^(?!.*\b(?:random|assorted|trick or \w+)\b).*\w\s+or\s+\w", re.I)

# Makers of merchandise and accessories, not cards. Nothing from them is a sealed TCG product.
NOT_SEALED_VENDORS = {"gb posters", "gb eye", "difuzed", "funko", "loungefly", "paladone", "ultra pro", "ultra-pro", "gamegenic",
                      "dragon shield", "ultimate guard", "bandai spirits", "jazwares", "mattel", "hasbro", "lego",
                      "wizkids", "games workshop", "vallejo", "the noble collection", "pyramid international", "cinereplicas",
                      # Anime figure makers (the owner, 8 Dec 2026, of a Banpresto figure: "Shouldn't have made it on").
                      "banpresto", "good smile company", "good smile", "kotobukiya", "megahouse", "max factory",
                      "tamashii nations", "furyu", "mighty jaxx",
                      # Sportswear (football boots named "... World Cup Pack", 9 Nov 2026).
                      "adidas", "nike", "new balance", "puma", "a bathing ape", "bape", "reebok", "asics", "mizuno"}
# One shop listing that covers several kinds at once ("Booster Pack / Booster
# Box", "Pack Box Case") carries only the cheapest kind's price, so it cannot
# be priced as any one product.
VARIANT_MENU = re.compile(
    r"(?<![\d(])(?<!\d-)\bpacks?\b\s*(?:[/&,+-]|or|and)?\s*(?:booster\s*)?\b(?:box|boxes|case)\b(?! of)|"
    r"\b(?:box|boxes)\b\s*(?:[/&,+-]|or|and)?\s*(?:booster\s*)?(?<![\d(])(?<!\d-)\bpacks?\b(?!\))",
    re.I,
)
NOT_SEALED_TYPES = {"single", "single card", "singles", "pokemon single", "playmat", "deck box", "card sleeves", "sleeves", "binder",
                    "event", "events", "life counter", "zip binder", "oversized card", "accessory", "accessories", "dice",
                    "board games", "board game", "miniatures", "rpg", "books", "toys", "plush", "apparel", "supplies", "storage",
                    "footwear", "shoes", "trainers", "boots", "football boots", "sneakers"}

# Words removed from the start or end of a title when building the clean name.
# The game in front of a name goes, since the page says the game. Not "Pokémon" in front of "Center": a Pokémon
# Center edition is its own product, and its name read "Center Chaos Rising Elite Trainer Box" (the audit of 17 Nov
# 2026).
PREFIXES = re.compile(
    r"^(?:pok[eé]mon(?!\s+cent(?:er|re)\b)(?: tcg| trading card game| card game)?|magic(?: the gathering|: the gathering)?|mtg|one piece(?: card game| tcg)?|"
    r"disney lorcana(?: tcg)?|lorcana(?: tcg)?|yu-gi-oh!?|yugioh|star wars(?::)? unlimited|flesh (?:and|&) blood(?: tcg)?|"
    r"digimon(?: card game| tcg)?|dragon ball super(?: card game| tcg)?|riftbound(?::)?(?: league of legends tcg)?|"
    r"cardfight!*(?: vanguard)?(?: overdress)?|weiss schwarz|weiß schwarz|union[- ]arena(?: tcg| card game)?)\s*[:\-–|]*\s*",
    re.I,
)
KIND_FIRST = re.compile(r"^(Booster Box|Booster Pack|Trial Deck\+?|Start Deck|Starter Deck|Extra Booster(?: Box| Pack)?)\s*[:\-–]\s*(.+)$", re.I)
# A bracketed code goes ("(OP-09)"), but not a Simplified Chinese one: "Chasing Glory Together Slim Booster Box
# (csv10)" is the box other shops call "Pursue Glory Together csv10 C", and only the code says so.
NOISE = re.compile(
    r"\s*\((?:en|eng|english|uk|new|sealed|in stock|pre[\s-]?orders?|\d+ (?:sealed )?(?:booster )?packs?|\d+ boosters?|\d+ ct|(?!c(?:sv|sm|bb))[a-z]{2,3}-?\d{2,3}[a-z]?)\)"
    r"|\s*\[[^\]]*\]|\s*[-–:|]\s*(?:english|en|sealed|new|pre[\s-]?orders?|in stock)\s*$|\s*[-–]\s*$|^\s*[-–:]\s*",
    re.I,
)


@dataclass(frozen=True)
class Sealed:
    game: str        # game slug
    product_type: str
    name: str


def find_game(*texts):
    blob = " ".join(t for t in texts if t).lower()
    for slug, _name, _short, words in GAMES:
        if any(w in blob for w in words):
            return slug
    return None


def filing_words(slug):
    """Every word find_game files the game ``slug``'s products by, or () for a game it does not know."""
    for game, _name, _short, words in GAMES:
        if game == slug:
            return words
    return ()


def game_word(slug):
    """A word find_game reads as the game ``slug``, or "" for one it does not know."""
    for game, _name, _short, words in GAMES:
        if game == slug:
            return words[0]
    return ""


# A set's number is not a "box set": "Fabled Booster Box (Set 9)" is a booster box. Read on expand()ed text.
SET_NUMBER = re.compile(r"\b(?:set|chapter) \d{1,2}\b")


# A shop category that is one of these and nothing more names booster boxes; "display" inside a longer category does
# not ("Storage File Display", "Card Display Frames"), though "Booster Display" and "Display Box" still do.
DISPLAY_CATEGORIES = {"display", "displays", "booster display", "booster displays"}

# Names that settle their own kind, whatever other kind word they carry or the shop files them under. A mini tin from
# a shop's display of them is a tin, not the display: "Mini Tins Assorted Display 30th Celebration 1 At Random" was a
# Booster box on the Pokémon page. A single pack blister is one pack and a promo, not a bundle of packs: "Pitch Black
# Single Pack Blister (Slowpoke)" was a Booster bundle. The owner, 11 Nov 2026, asked for both to be fixed.
#
# A display named after another kind holds that kind, not booster packs: "Black Bolt Booster Bundle Display (10
# Bundles)", "Paradox Rift SV4 Checklane Blister Display 12 Blisters", "Prismatic Evolutions 8 Tin Mini Display" and
# "Delta Reign Build & Battle Display" were booster boxes on 3 Dec 2026. So were a Chinese display set, a figure on a
# stand sold as a gift ("CSGC Charizard Display Set Blind Box" at £20, which the booster boxes page then called the
# cheapest booster box in stock; "Chinese: Original Partner Display Set Charmander, Bulbasaur and Squirtle") and a
# charm box: a Search Console review that day found the page unindexed and its summary naming the blind box. A
# booster display numbered as a set ("A Lawless Time Booster Display Set 7") is still a booster box.
#
# A Double Pack Set (One Piece, Dragon Ball, Digimon: two packs and a promo) is a bundle, the kind One Piece's own
# list names "Double pack set" (catalogue/types.py). Left to the shop's category it sat among the booster boxes: the
# app's testers, 10 Dec 2026, asked Rip for the cheapest One Piece booster box and were shown "a Double Pack Set (DP),
# which is not a booster box".
#
# A display of decks holds decks: "Fabled Starter Deck Display" at £18.50 was the cheapest Lorcana booster box, and a
# sports card maker's box of another game's cards is none of that game's kinds: "Panini One Piece ... Mega Box" at
# £25.98 was the cheapest One Piece booster box (a test of the site, 15 Dec 2026: "Cheapest lists misclassified").
SETTLED_KINDS = (
    (re.compile(r"\bmini[\s-]*tins?\b|\btins?[\s-]+mini\b|\btins?\s+(?:sealed\s+)?display\b", re.I), "tin"),
    (re.compile(r"\b(?:starter|structure|theme|battle|commander|start|trial|precon(?:structed)?)\s+decks?\s+"
                r"(?:sealed\s+)?display\b", re.I), "deck"),
    (re.compile(r"\b(?:single|one|1)[\s-]*(?:booster[\s-]*)?pack[\s-]*blisters?\b", re.I), "booster_pack"),
    (re.compile(r"\b(?:bundles?|blisters?)\s+(?:sealed\s+)?display\b", re.I), "bundle"),
    (re.compile(r"\bdouble[\s-]+packs?\s+sets?\b", re.I), "bundle"),
    # A Build & Battle box or stadium is a prerelease kit, whatever the shop files it under: "Obsidian Flames English
    # Build & Battle Box", in a shop's Booster Boxes category, was named the cheapest Pokémon booster box (29 Dec 2026).
    (re.compile(r"\bbuild\s*(?:&|and|\+)\s*battle\b|(?<!booster )\bdisplay\s+set\b|"
                r"\bgift\s+blind\s+box(?:es)?\b|\bcharm\s+box(?:es)?\b", re.I), "collection_box"),
    # Found leading the booster boxes, or priced among them, by the 50 browser tests of 23 Dec 2026: a Chinese card
    # frame set, a display of checklane packs and a display of Riftbound champion decks. A "Blind Box Tin" is a tin,
    # and a gem pack's "Blind Box Booster Box" is a booster box.
    (re.compile(r"\bdisplay\s+frame\s+set\b|^(?!.*\b(?:booster|tins?)\b).*\bblind\s+box(?:es)?\b", re.I), "collection_box"),
    (re.compile(r"\bchecklanes?\s+(?:blisters?\s+)?display\b", re.I), "bundle"),
    (re.compile(r"\bchampion\s+decks?\b.*\bdisplay\b", re.I), "deck"),
    # Lorcana's Gateway starter game is two decks and a board, not an Illumineer's Trove: it led the Troves at £23.44.
    (re.compile(r"\bgateway\b(?!.*\b(?:booster|packs?|trove)\b)", re.I), "deck"),
    # Riftbound's £28 starter box: its own kind there (types.py calls a Riftbound collection box "Proving grounds"), and
    # it stood among the £148 booster boxes (24 Dec 2026).
    (re.compile(r"\bproving\s+grounds\b(?!.*\bbooster\b)", re.I), "collection_box"),
)


# The makers of sports and entertainment trading cards. A box of theirs that carries a card game's name ("Panini One
# Piece ... Mega Box", "Topps Chrome Star Wars Hobby Box") is their own line of cards, not that game's booster box,
# deck or tin: under a card game it is filed as Other, so it never leads that game's booster boxes. Under Sports cards
# their boxes are the booster boxes. Not "Leaf": Pokémon's Leaf Charge deck is a deck.
CARD_MAKERS = re.compile(r"\b(?:panini|topps|upper deck|bowman|donruss|kayou|fleer|futera)\b", re.I)
SPORTS = "sports-cards"


def makers_line(name, game):
    """Whether ``name`` is a sports card maker's own line filed under a card game (CARD_MAKERS): its kind is Other."""
    return game != SPORTS and bool(CARD_MAKERS.search(name or ""))


def settled_kind(title):
    """The kind a name settles by itself (SETTLED_KINDS), or None."""
    for pattern, kind in SETTLED_KINDS:
        if pattern.search(title or ""):
            return kind
    return None


# A set named a collection, sold as a box or a pack of boosters: "25th Anniversary Rarity Collection II Booster Box"
# is a booster box and "Rarity Collection 2 Booster Pack" a pack, where the word "collection" alone had made both
# collection boxes (a test of the site, 15 Dec 2026). Only where the name says the booster kind itself, one of it and
# not as what a box holds ("Pikachu Collection with 4 Booster Packs" is still a collection).
BOOSTER_NAMED = re.compile(r"(?<!with )(?<!and )(?<!plus )(?<!includes )(?<!contains )(?<!containing )"
                           r"\bbooster (?:box|display|pack)\b(?!s)")


def find_type(title, shop_type=""):
    settled = settled_kind(title)
    if settled:
        return settled
    text = " " + SET_NUMBER.sub(" ", expand(title)) + " "
    shop_type = (shop_type or "").lower()
    for kind, words in TYPES:
        named = [w for w in words if len(w) > 3 and (w != "display" or shop_type.strip() in DISPLAY_CATEGORIES)]
        if any(w.lower() in shop_type for w in named) and kind != "booster_pack":
            return kind
    for kind, words in TYPES:
        found = [w for w in words if f" {w} " in text or text.strip().endswith(" " + w)]
        if found == ["collection"] and BOOSTER_NAMED.search(text):
            continue
        if found:
            return kind
    if "booster pack" in shop_type or shop_type == "pack":
        return "booster_pack"
    return None


# What says a title is of a kind. A bare "booster" says nothing: nearly every title carries it.
KIND_PHRASES = {kind: tuple(p for p in phrases if p != "booster") for kind, phrases in TYPES}
# A title read as a pack must say pack, and one pack: "Blazing Dominion Booster" is as often the box,
# and "3-Pack", "3 x Booster Packs" or "Booster Pack x 3" is a bundle.
PACK_WORDS = re.compile(r"\bpacks?\b|\bpacket\b|\bchecklane\b|\bsleeved\b", re.I)
MULTI_PACK = re.compile(r"\d+\s*[-x×]?\s*(?:booster\s*)?packs?\b|\bpacks?\s+of\s+\d|\bpacks?\s*[x×]\s*\d", re.I)
# Kinds a name states so plainly that it outranks the shop's category. Collection boxes, gift sets and
# decks are left out: shops call one product a "Box Set", a "Gift Set" or a "Display".
PLAIN_KINDS = ("booster_box", "booster_pack", "elite_trainer_box", "bundle", "tin")
# Names no rule reads safely: a checklane blister or a double pack set is a few packs and a promo, a
# starter pack is a binder and cards, "Battle Decks ... Bundle" is two decks, a mystery box is anything.
UNSURE_KIND = re.compile(r"\bcheck\s?lane\b|\bdouble\s+pack\b|\bdisplay\s+set\b|\bstarter\b|\bdecks\b|\bmystery\b",
                         re.I)


def says_kind(title, kind):
    text = " " + SET_NUMBER.sub(" ", expand(box_contents(title))) + " "
    return any(f" {phrase} " in text for phrase in KIND_PHRASES.get(kind, ()))


def set_named_collection(name):
    """Whether "collection" is only in a name as part of its set's, beside the booster kind it is ("Rarity Collection 5
    Booster Box", BOOSTER_NAMED): no premium collection, collection box or other phrase of that kind."""
    text = " " + SET_NUMBER.sub(" ", expand(name)) + " "
    said = [phrase for phrase in KIND_PHRASES["collection_box"] if f" {phrase} " in text]
    return said == ["collection"] and bool(BOOSTER_NAMED.search(text))


def plain_type(name, current):
    """The type a product's name plainly states when it is not ``current``, or None.

    A shop files a pack under "Booster Boxes" and the product is made a booster box. The type filter
    then shows a pack among the boxes. A name that says one kind plainly, and not ``current``, wins, and a name
    that settles its own kind (settled_kind) wins over every other kind word in it.
    """
    settled = settled_kind(name)
    if settled:
        return None if settled == current else settled
    kind = find_type(box_contents(name))
    # Yu-Gi-Oh's Rarity Collection boxes and packs made before find_type knew this stayed Collector's sets, a box
    # reading "5 packs, £21.62 each" (a test of the site, 24 Dec 2026).
    said = says_kind(name, current) and not (current == "collection_box" and set_named_collection(name))
    if kind not in PLAIN_KINDS or kind == current or said or UNSURE_KIND.search(name):
        return None
    if kind == "booster_pack" and (not PACK_WORDS.search(name) or MULTI_PACK.search(name)):
        return None
    # A name naming two kinds ("Bundle: 2 Booster Boxes") is not plain. A box may list its packs.
    if any(says_kind(name, other) for other in PLAIN_KINDS if other not in (kind, "booster_pack")):
        return None
    return kind


# Nothing sealed sells for less than this. Cheaper things are single cards,
# tokens, code sheets and other loose parts.
MIN_PRICE = 2
# Japanese and Korean booster packs sell for under £2 (Japan2UK: 59p to £1.99). A title that plainly says
# booster pack, and nothing that marks a single card, is a pack at any price from this.
MIN_PACK_PRICE = Decimal("0.50")
# A price of nothing but nines (£999, £999.99, £9,999) is a shop's way of saying not for sale
# (Impact League TCG's in-stock "Paldea Evolved Booster Box" at £999): such an offer is left out.
PLACEHOLDER_PRICE = re.compile(r"^9{3,}(?:\.(?:00|99))?$")
PLAIN_PACK = re.compile(r"\bbooster pack\b", re.I)

# A name made only of these words says what kind of thing it is, not which.
GENERIC_WORDS = {"booster", "boosters", "pack", "packs", "box", "boxes", "deck", "decks", "starter", "bundle", "tin",
                 "tins", "collection", "elite", "trainer", "display", "gift", "set", "the", "edition", "of", "and", "&",
                 "card", "cards", "game", "tcg", "sealed", "new", "a", "an"}


def is_generic(name):
    return not {w for w in re.findall(r"[a-z0-9&']+", name.lower())} - GENERIC_WORDS


def drop_repeated_set(title):
    """'Innistrad Booster Box | Innistrad' -> 'Innistrad Booster Box'.

    Some shops append the set name after a bar. When every word of it is
    already in the product name it adds nothing.
    """
    parts = [p.strip() for p in title.split("|")]
    if len(parts) == 2 and parts[0] and parts[1]:
        left, right = (set(re.findall(r"[a-z0-9']+", p.lower())) for p in parts)
        if right and right <= left:
            return parts[0]
    return title


def drop_repeated_tail(name):
    """'Innistrad Booster Box Innistrad' -> 'Innistrad Booster Box'.

    The same set name repeated at the end, once the bar between them has gone.
    """
    words = name.split()
    for k in range(len(words) // 2, 0, -1):
        tail = words[-k:]
        meaningful = {w.lower().strip(":,") for w in tail} - GENERIC_WORDS
        # One short repeated word ("V Heroes Tin Umbreon V") is not a set name.
        if tail == words[:k] and meaningful and (k > 1 or len(tail[0]) >= 4):
            return " ".join(words[:-k])
    return name


# The game as a shop words it in the middle or at the end of a name.
GAME_WORDING = (r"(?:(?:pok[eé]mon|one piece|disney lorcana|lorcana|digimon|dragon ball super|yu-gi-oh!?|"
                r"magic the gathering) )?(?:tcg|trading card game)")
# The kind of product written twice, with or without the game between ("Final Fantasy Play Booster Box Booster Box",
# "Prismatic Evolutions Elite Trainer Box Pokémon TCG Elite Trainer Box"): 114 live addresses repeated a phrase on
# 17 Nov 2026. Two to four words, so one repeated word stays tidy_name's own rule.
# A shop's "UK" after the repeat goes with it ("... Elite Trainer Box Elite Trainer Box UK").
REPEATED_KIND = re.compile(rf"^(.*?\b(\w+(?: \w+){{1,3}}))(?: {GAME_WORDING})? \2(?: uk)?$", re.I)
# The game after the product ("Destined Rivals Booster Box Pokémon TCG").
TRAILING_GAME = re.compile(rf"(?<=\w) {GAME_WORDING}$", re.I)


def drop_repeated_kind(name):
    """'Final Fantasy Play Booster Box Booster Box' -> 'Final Fantasy Play Booster Box', and the game a shop put
    after the product goes when at least two words are left."""
    repeated = REPEATED_KIND.match(name)
    if repeated:
        name = repeated.group(1)
    bare = TRAILING_GAME.sub("", name)
    return bare if len(bare.split()) >= 2 else name


SHOP_TAILS = re.compile(
    r"(?<=\S)\s*:?\s*[:\-–]?\s*(?:brand new(?: and| &)? sealed(?: box| inc .*)?|new (?:and|&) sealed(?: box)?|(?<![\[(])pre[- ]?order\b.*|"
    # "Official Factory Sealed", "Factory Sealed Box", "100% Factory Sealed": every sealed product is.
    r"(?:100% )?(?:official(?:ly)? )?factory(?:[- ]sealed)?(?: box)?|"
    r"in stock(?: now)?|sealed|\(margin\))\s*!*\s*$",
    re.I,
)
SHOP_HEADS = re.compile(
    r"^\s*[\[(]?\s*(?:pre[- ]?orders?\b(?:.*?delivery time)?|new shop stock\b)\s*[\])]?\s*[:\-–]?\s*", re.I
)


# A shop's note of what a pack or box holds, in the title or after a bar ("| 5 Cards Per Pack", "(5 Cards)",
# "Booster Box | 30 Packs"): the product is the same without it, and other shops leave it out, so with it
# the shop's pack or box became a second product of its own (Titan Cards, Oct 2026).
# A shop's word that the design is its choice ("Mini Tin (Random)", "(One at Random)", "(Assorted Designs)") and
# its "English" after a comma or in brackets, English being every name's default: the product is the one
# other shops name without them. "Ascended Heroes Mini Tin (Random), English" was a second page beside
# "Ascended Heroes Mini Tin" (the owner, 28 Oct 2026). A named design ("Mini Tin (Pikachu)") stays.
CHOICE_NOTES = re.compile(
    r"\s*[(\[]\s*(?:(?:one\s+(?:at\s+)?)?random|assorted|styles?\s+vary|designs?\s+vary)"
    r"(?:\s+(?:design|art|artwork|choice|selection|style|colou?r)s?)?\s*[)\]]"
    r"|\s*[(\[]\s*(?:en|eng|english)(?:\s+version)?\s*[)\]]"
    r"|\s*[,\-–]\s*(?:english|eng)(?:\s+version)?\s*$",
    re.I,
)
PACK_NOTES = re.compile(
    r"\s*\(\s*\d{1,3}\s*cards?\s*\)"
    r"|\s*[|,]?\s*\b\d{1,3}\s*cards?\s+(?:per|in\s+(?:each|a|every))\s+(?:booster\s+)?pack\b"
    r"|\s*\|\s*\d{1,3}\s*(?:x\s*)?(?:sealed\s+)?(?:booster\s+)?packs?\b(?=\s*(?:\||$))",
    re.I,
)


# "TCG" in brackets, or alone in front, says only that it is a card game, and "TGC" is shops' slip for it:
# Pixel-Hub's "Pokémon (TGC): Mega Evolution Delta Reign Elite Trainer Box" became a page called "(TGC): Mega
# Evolution Delta Reign Elite Trainer Box" (the owner, 1 Nov 2026).
TGC = re.compile(r"\btgc\b", re.I)
TCG_NOTE = re.compile(r"\s*[(\[]\s*tcg\s*[)\]]|^\s*tcg\s*[:\-–|]\s*", re.I)


# A shop's sales wording, which other shops' names for the product never carry, so with it the product got a page
# of its own (the audit of 17 Nov 2026: "Buy Lorcana Reign of Jafar Booster Box 2026" beside "Reign of Jafar Booster
# Box", "Card Game SV Destined Rivals Booster Box Official Factory" beside the Destined Rivals box).
# "Buy" in front, and the year a shop that writes "Buy" ends its titles with. Never an offer ("Buy 2 ... Save 10",
# "Buy Both", "Buy One Get One"), which is no product, nor a year without "Buy": "Holiday Calendar 2025" is not
# 2024's. "Buy One Piece OP-13 Booster Box ... 2026" names the game, not a count.
BUY_HEAD = re.compile(r"^buy\s+(?!(?:both|one(?!\s+piece\b)|two|three|any|all|more|now)\b)(?=[a-z])", re.I)
BUY_YEAR = re.compile(r"\s+20\d\d$")
# "Card Game" left in front once the game's own name has gone ("Pokemon Card Game SV Destined Rivals").
CARD_GAME_HEAD = re.compile(r"^(?:trading )?card game\b\s*[:\-–|]*\s*(?=\S)", re.I)
# A shop's advert round the name of a box, a bundle or an Elite Trainer Box: "Shop" or "Available" in front, and after
# the product "UK", "Best Choice", "For Sale", "New" or the year it was listed in. "Shop One Piece OP 16 Booster Box UK
# Best Choice 2026" and "Destined Rivals Booster Box 2026" had pages beside the set's own box (a brief the owner sent,
# 22 Dec 2026). Only straight after the kind of product and its language: "Trick or Trade Booster Pack 2025", "Festival
# Booster 2025" and "Holiday Calendar 2025" are each year's own product, and "Core Set 2020 Booster Box" a set's name.
ADVERT_KIND = r"booster box|booster display|booster bundle|elite trainer box|etb"
ADVERT_HEAD = re.compile(rf"^(?:shop|available)\s+(?=(?!now\b).*\b(?:{ADVERT_KIND})\b)", re.I)
ADVERT_TAIL = re.compile(
    rf"\b(?P<kind>{ADVERT_KIND})(?P<language>(?:\s+(?:japanese|korean|(?:(?:simplified|traditional)\s+)?chinese))?)"
    r"(?:\s+(?:uk|best\s+choice|for\s+sale|new|english|20\d\d|(?<=uk )(?:24|30|36)\s+packs))+$", re.I)
# A shop's note of how many each may buy, of the day it came out, of the box it is in again, or its own code after the
# name (Collectorscardhouse's "G20"): each had a page beside the set's box in the tester's list of 23 Dec 2026.
ADVERT_NOTES = re.compile(
    r"\s*[(\[]?\s*\blimited\s+to\s+(?:one|two|three|\d{1,2})\s+per\s+(?:person|customer|household|order)\b\s*[)\]]?"
    r"|\s*[(\[*]*\s*\blimited\s+stock\b\s*[)\]*:\-–]*"
    r"|\s*\(\s*released?\s+on\s+[^()]*\)"
    r"|(?<=booster box)\s+sealed\s+box\s+(?:24|30|36)\s+packs$"
    r"|(?<=booster box)(?:\s+riftbound:\s+league\s+of\s+legends\s+tcg)?\s+g20$", re.I)
# "Booster Pack Display (24)", "(24pcs @ £4.99 each)": a full box by its count.
PACK_DISPLAY = re.compile(r"\bbooster\s+pack\s+display\s*\(\s*(?:24|30|36)\s*(?:(?:pcs|packs|x)\b[^()]*)?\)", re.I)
# "(Exclusive)" after a Pokémon Center edition says it again.
CENTER_EXCLUSIVE = re.compile(r"(\bcent(?:er|re)\b.*?)\s*\(\s*exclusive\s*\)", re.I)
# The year and the maker in front ("2026 Bandai One Piece The Time Of Battle Booster Box"). Never an event's product,
# which the year names.
MAKER_HEAD = re.compile(r"^20\d\d\s+bandai\s+(?!.*\b(?:fest|championships?|tournament|event|anniversary|promo)\b)(?=\S)", re.I)


def advert_off(name):
    """``name`` without a shop's advert round it (ADVERT_HEAD, ADVERT_TAIL, MAKER_HEAD above)."""
    name = MAKER_HEAD.sub("", ADVERT_HEAD.sub("", name))
    name = PACK_DISPLAY.sub("Booster Box", CENTER_EXCLUSIVE.sub(r"\1", ADVERT_NOTES.sub("", name)))
    return ADVERT_TAIL.sub(lambda m: m["kind"] + m["language"], name)


# A language as a shop's heading in front of a name that says it again: "Japanese TCG: Super Electric Breaker SV8
# Japanese Booster Box", "Korean TCG 151 Korean Booster Pack". Said once, it is the name's only word for it and stays.
LANGUAGE_HEAD = re.compile(
    r"^(?P<language>japanese|korean|chinese|simplified chinese|traditional chinese|thai|indonesian)\s+"
    r"(?:(?:pok[eé]mon\s+)?tcg|pok[eé]mon)\s*[:\-–|]*\s+(?=.*\b(?P=language)\b)", re.I)
# Words a name written all in small letters keeps small, and those written in capitals.
SMALL_WORDS = {"a", "an", "and", "at", "for", "from", "in", "of", "on", "or", "the", "to", "vs", "with", "ex", "x"}
CAPITAL_WORDS = {"tcg", "ccg", "etb", "upc", "gx", "vmax", "vstar", "uk", "nfl", "nba", "mlb", "uefa", "fifa", "mtg"}


def proper_case(name):
    """Capitals for a name a shop wrote all in small letters ("one piece card game extra booster box eb 05" was a
    page's heading, the audit of 17 Nov 2026). A name with any capital in it is the shop's own and left alone.
    Set codes go in capitals ("eb 05" is "EB 05", "op09" is "OP09"), Pokémon's "ex" stays small."""
    if not name or name != name.lower() or not re.search(r"[a-z]{2}", name):
        return name
    words = name.split()
    cased = []
    for i, word in enumerate(words):
        bare = word.strip("()[]:,.")
        following = words[i + 1].strip("()[]:,.") if i + 1 < len(words) else ""
        if bare in CAPITAL_WORDS or (re.search(r"\d", bare) and len(bare) <= 6 and re.search(r"[a-z]", bare)) \
                or (bare.isalpha() and len(bare) <= 3 and following.isdigit() and bare not in SMALL_WORDS):
            cased.append(word.upper())
        elif i and bare in SMALL_WORDS:
            cased.append(word)
        else:
            cased.append(re.sub(r"[a-z]", lambda m: m.group(0).upper(), word, count=1))
    return " ".join(cased)


# A shop's words for a booster box that say nothing of which box it is: the counter display unit it is ("Booster
# Display CDU"), that it is factory sealed, anywhere in the name ("Booster Display (36 Packs Factory Sealed Box)"), and
# how many packs a full box holds ("36 Count Booster Box"; a half box's "18 Count" when it says Half). The owner,
# 10 Dec 2026, of four such pages beside Delta Reign's Booster Box: "Stop making new pages for products that have a
# stupid name". Only in a box's name: a "Sleeved Booster CDU" is a display of sleeved packs, and "CDU" is all that
# says so. The hourly tidy renames a page already made (tidy_catalogue), and merges it when that is a page's name.
BOX_NAMED = re.compile(r"\bbooster\s+box\b|\bdisplay\b|\bbox\b", re.I)
CDU = re.compile(r"\s*[(\[]?\s*\b(?:cdu|counter\s+display(?:\s+unit)?)\b\s*[)\]]?", re.I)
FACTORY_SEALED = re.compile(r"\s*\b(?:100%\s+)?(?:official(?:ly)?\s+)?factory[\s-]+sealed\b", re.I)
FULL_BOX_COUNT = re.compile(r"\s*[(\[]?\s*\b(?:24|30|36)[\s-]*(?:count|ct)\b\s*[)\]]?", re.I)
HALF_BOX_COUNT = re.compile(r"\s*[(\[]?\s*\b(?:12|18)[\s-]*(?:count|ct)\b\s*[)\]]?", re.I)
# What is left of "(36 Packs Factory Sealed Box)": a plain "(36 Packs)" stays, as a name the owner gives may say it.
FULL_BOX_PACKS = re.compile(r"\s*\(\s*(?:24|30|36)\s*[x×]?\s*(?:sealed\s+)?(?:booster\s+)?packs?"
                            r"\s+(?:per\s+)?(?:box|display)\s*\)", re.I)


def box_words_off(name):
    """``name`` without a shop's words for a booster box that say nothing of which box it is (BOX_NAMED above)."""
    if not BOX_NAMED.search(name or ""):
        return name
    if not re.search(r"\bcases?\b", name, re.I):   # a factory sealed case is not one a shop made up
        name = FACTORY_SEALED.sub(" ", name)
    name = CDU.sub(" ", name) if re.search(r"\bdisplay\b|\bbooster\s+box\b", name, re.I) else name
    name = FULL_BOX_COUNT.sub(" ", name)
    if re.search(r"\bhalf\b", name, re.I):
        name = HALF_BOX_COUNT.sub(" ", name)
    name = FULL_BOX_PACKS.sub(" ", name)
    return re.sub(r"\s+", " ", re.sub(r"\(\s*\)|\[\s*\]", " ", name)).strip(" :,-")


def tidy_name(title):
    """The light fixes safe to apply to a name that is already in the catalogue."""
    name = re.sub(r"\s+", " ", mend(html.unescape(title))).strip()
    name = TCG_NOTE.sub("", TGC.sub("TCG", name)).strip()
    # A long dash between words is a shop's separator ("Booster Box — Simplified Chinese"), and the site
    # never shows one: it becomes the plain " - " every other rule here already treats as a separator.
    name = re.sub(r"\s*[‒—―]\s*", " - ", name)
    name = name.lstrip("!¡*#~ ").replace("!", "")          # "! Duelist Nexus", "Sealed Box!"
    name = re.sub(r"\s*:\s*:\s*", ": ", name)               # "Tin: : Brand New" from an empty shop field
    for _ in range(2):
        name = SHOP_TAILS.sub("", SHOP_HEADS.sub("", name)).strip(" :,-")
    # A shop's note on how many each customer may buy or when it comes out ("*1pp limit*", "(Releases
    # 27.03.26)", "February Restock"), and the brackets or stars it leaves empty.
    name = re.sub(r"\(\s*\)|\[\s*\]|\*\s*\*", " ", PACK_NOTES.sub(" ", SHOP_NOTES.sub(" ", CHOICE_NOTES.sub("", name))))
    name = re.sub(r"\s*[(\[]\s*$", "", re.sub(r"\s+", " ", name)).strip(" :,-")
    name = box_words_off(name)
    name = re.sub(r"\b(\w+)( \1\b)+", r"\1", name, flags=re.I)  # "Booster Booster Pack"
    # "(Default)" from a shop's system, and of "Sylveon / Greninja Ex Tin (Greninja)" only the one chosen.
    name = chosen_option(name)
    name = drop_repeated_kind(drop_repeated_tail(drop_repeated_set(name).replace(" | ", " ")))
    bought = BUY_HEAD.sub("", name)
    if bought != name:
        name = BUY_YEAR.sub("", bought)
    name = LANGUAGE_HEAD.sub("", CARD_GAME_HEAD.sub("", advert_off(name)))
    return proper_case(name)


def language_of(title, game="", loose=False):
    """The language a title is in ("Japanese", "Simplified Chinese"), or "" for English: in words, a
    seller's code, a script, or a set code only another language has (catalogue/languages.py)."""
    code = languages.language_of(title or "", game, loose=loose)
    return languages.name(code) if code else ""


RIFTBOUND_SET = re.compile(
    r"^set\s+(?:\d{1,2}|one|two|three|four|five|six)\b\s*[:\-–]?\s*(?=\S)"
    r"|\s*\(\s*set\s+(?:\d{1,2}|one|two|three|four|five|six)\s*\)"
    # Its set code with the set's number: "Origins OGN 01 Chinese Slim Booster Box" is Origins' Chinese slim box.
    r"|\s*\b(?:OGN|SFD|UNL)[\s-]?0\d\b", re.I)


# Riftbound's Vault, as shops name it: "Vault", "Vault Box", "Booster Vault", "Vault Bundle Box". Never a display or a
# case of them, which are several.
VAULT = re.compile(r"(?:\b(?:booster\s+)?(?:box|bundle)\s+|\bbooster\s+)?\bvault\b(?:\s+(?:booster|bundle|box|block|pack)\b)*", re.I)
SEVERAL_VAULTS = re.compile(r"\bvault\b.*\b(?:displays?|cases?)\b", re.I)


def one_vault(name):
    """A Riftbound title with the Vault named one way, "Vault Bundle": as shops write it, a "Booster Vault" was filed as
    a booster pack and a "Vault Box" as nothing (28 Dec 2026)."""
    if SEVERAL_VAULTS.search(name or ""):
        return name
    return VAULT.sub("Vault Bundle", name or "", count=1)


def riftbound_name(name):
    """A Riftbound name without its set's number, which some shops give and some do not: "Set 2 Spiritforged Booster
    Display" (19 shops) stood beside "Spiritforged Booster Box" (15). As it was when no set's name is left. Its Vault is
    named one way (one_vault)."""
    name = one_vault(name)
    left = RIFTBOUND_SET.sub("", name).strip(" :,-")
    return name if not left or is_generic(left) else left


# Union Arena titles carry the game's name, "English Version" and the set code anywhere in them
# ("Jujutsu Kaisen Union Arena English Version Booster Box", "UE03BT Jujutsu Kaisen Booster Box"). English is
# the default and the language is read from the title before this, so none of it belongs in the name.
# "Vol 1" goes too: the first volume of a set is its plain name ("Hunter x Hunter" and "Hunter x Hunter Vol 1").
UNION_ARENA_NOISE = re.compile(
    r"\bunion[\s-]*arena\b(?:\s+(?:tcg|trading card game|card game))?|\benglish\s+ver(?:sion|\.)?(?!\w)"
    r"|\bvol(?:ume)?\.?\s*1(?!\d)\b", re.I)
# UE02BT, UA53BT, UE24ST, and an EX set's UEX01BT (a shop's slip "UEX05T" too). An EX code goes only when the
# name says its volume, since the code is otherwise all that tells it from the first set.
UNION_ARENA_CODE = re.compile(r"\bu(?:a|e|ex)\d{1,2}\s?(st|b?t)\b\s*:?", re.I)
KIND_WORD = re.compile(r"\b(?:booster|deck|pack|box|bundle|display|case)\b", re.I)


def union_arena_name(name):
    """A Union Arena name without the game's name, "English Version" or its set code. A title that is only a
    code and a set ("UE04BT CODE GEASS: Lelouch of the Rebellion") gets its kind from the code."""
    codes = [m.group(1).lower() for m in UNION_ARENA_CODE.finditer(name)]
    name = UNION_ARENA_NOISE.sub(" ", name)
    has_volume = re.search(r"\bvol", name, re.I)
    name = UNION_ARENA_CODE.sub(lambda m: m.group(0) if m.group(0).lower().startswith("uex") and not has_volume else " ",
                                name)
    name = re.sub(r"\s+", " ", name).strip(" :,-")
    if codes and not KIND_WORD.search(name):
        name = f"{name} {'Starter Deck' if codes[0] == 'st' else 'Booster Box'}"
    return name


def clean_name(title, game=""):
    code = languages.language_of(title or "", game)
    # The game a shop names after the product ("The Hobbit™ Play Booster | Magic: The Gathering") and the marks it
    # copies from the maker's own listing are no part of our name: the product's game is its own field.
    title = GAME_SUFFIX.sub("", html.unescape(title or "").replace("™", "").replace("®", ""))
    name = tidy_name(title)
    name = re.sub(r"(?<=[a-z])\((?=[a-z])", " (", name, flags=re.I)   # "Blind Box Tin(Simplified Chinese)"
    name = re.sub(r"\s+", " ", name).strip()
    name = drop_repeated_tail(PREFIXES.sub("", name))
    # Some shops write the kind first: "Booster Box - Kaguya-sama" becomes "Kaguya-sama Booster Box".
    name = KIND_FIRST.sub(lambda m: f"{m.group(2).strip()} {m.group(1)}", name)
    for _ in range(3):
        name = NOISE.sub("", name).strip()
    name = re.sub(r"\s*[-–|]\s*", " ", name)  # shop-style " - " separators become spaces
    name = re.sub(r"\s*:\s*", ": ", name)
    name = re.sub(r"\s+", " ", name).strip(" :,-")
    if game == "union-arena":
        name = union_arena_name(name)
    elif game == "riftbound":
        name = riftbound_name(name)
    name = name.replace("Elite Trainer Box", "Elite Trainer Box").replace(" Etb", " ETB").replace(" ETB", " Elite Trainer Box")
    # A language edition is a different product; keep it in the name in words even when the shop wrote
    # it in brackets, which are otherwise noise, or gave only a set code ("151 (sv2a)" is Japanese).
    if code and not languages.stated(name, game):
        name = f"{name} ({languages.name(code)})"
    return name[:200]


def classify(title, shop_type="", vendor="", tags=(), price=None):
    """Return a Sealed description, or None if this is not a sealed product we list."""
    if price is not None and (price <= 0 or PLACEHOLDER_PRICE.match(str(price))):
        return None
    if (shop_type or "").lower() in NOT_SEALED_TYPES or NOT_SEALED_CATEGORY.search(shop_type or ""):
        return None
    if (vendor or "").lower().strip() in NOT_SEALED_VENDORS:
        return None
    title = box_contents(title)
    if NOT_SEALED.search(title):
        return None
    if VARIANT_MENU.search(title):
        return None
    # The title first: shops mis-tag (Card Empire files Magic boxes under "Pokemon cards").
    game = find_game(title) or find_game(vendor, " ".join(tags), shop_type)
    if game is None:
        return None
    if game == "riftbound":
        title = one_vault(title)
    kind = find_type(title, shop_type)
    if kind is None:
        return None
    # The shop's category goes first, but a title that plainly says another type is right.
    kind = plain_type(title, kind) or kind
    if makers_line(title, game):
        kind = "other"
    floor = MIN_PACK_PRICE if kind == "booster_pack" and PLAIN_PACK.search(title) else MIN_PRICE
    if price is not None and price < floor:
        return None
    name = clean_name(title, game)
    if len(name) < 6 or is_generic(name):
        return None
    return Sealed(game=game, product_type=kind, name=name)
