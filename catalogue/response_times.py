"""
How quickly the website serves its pages, for the Server health page beside the processors and the reading (the owner,
26 Nov 2026: "historical CPU usage, scraping activity and website response times").

Each website process times every page it serves, Admin, static files and pictures left out (web.middleware.
ResponseTimeMiddleware), and adds them up a minute at a time in its own memory. When a minute is over, at its next page,
it appends one line to a small file in the cache folder: the number of pages, their total time, the slowest and how
many took over a second. Appending one short line is a single write that no other process can split, and nothing waits
on the database while a visitor waits for a page.

Each page is also counted by who asked for it and what kind of page it was (caller_of, kind_of), with its time, so
the Server health page can say who the website's work went to. The owner, 2 Dec 2026, of a website answering two
requests a second all day while Who is online showed three people at most: "There's never that many people including
bots I don't think". Who is online leaves out anything calling itself a bot, so it could not say. The caller is the
name the request gives (its User-Agent): a browser's name is all a person sends, and a script can send it too.

Two finer counts sit beside those (the owner, 5 Dec 2026, of a morning the processors sat at 90%, when the log could
say OpenAI's crawler asked the most and share pictures cost the most but not that the one was fetching the other, and
"Everything else" was 113 requests a minute of nobody knew what; told the log lacked both: "Why don't you add it
then"). "by" counts each caller with each kind of page ("OpenAI|picture"). "other" says what Everything else was, by
the shape of its address (shape_of): the pattern the site's own list of addresses matched, "/products/<slug>/post/",
never the address a caller wrote, so there are only as many names as the site has kinds of address.

Once a minute the background reader collects the lines (collect) for its server sample. It reads the file it set aside
a minute before and sets the current one aside, so a line written as the file was set aside is still read, a minute
late. The time measured is the website's own work on a page, from the first of its steps to the last: the time a page
waited for a free website process is not in it.
"""

import json
import os
import re
import threading
import time
from pathlib import Path

from django.conf import settings

FILE = "response-times.log"
SLOW_MS = 1000
SKIPPED = ("/admin/", "/static/", "/media/")

# Who asked, by the name their request gives: the crawlers that name themselves, by name (the first that matches),
# then any other bot or script (catalogue.insights.BOT_MARKERS), then a browser. Names in the order checked.
CRAWLERS = [
    ("googlebot", "Google"), ("google-inspectiontool", "Google"), ("googleother", "Google"),
    ("storebot-google", "Google"), ("adsbot-google", "Google"), ("mediapartners-google", "Google"),
    ("bingbot", "Bing"), ("bingpreview", "Bing"), ("msnbot", "Bing"),
    ("gptbot", "OpenAI"), ("oai-searchbot", "OpenAI"), ("chatgpt-user", "OpenAI"),
    ("claudebot", "Anthropic"), ("claude-user", "Anthropic"), ("claude-searchbot", "Anthropic"),
    ("anthropic-ai", "Anthropic"), ("perplexity", "Perplexity"), ("amazonbot", "Amazon"),
    ("meta-externalagent", "Meta"), ("facebookexternalhit", "Meta"), ("facebot", "Meta"),
    ("bytespider", "ByteDance"), ("applebot", "Apple"), ("ccbot", "Common Crawl"), ("yandex", "Yandex"),
    ("petalbot", "Petal"), ("duckduckbot", "DuckDuckGo"), ("ahrefs", "Ahrefs"), ("semrush", "Semrush"),
    ("mj12bot", "Majestic"), ("dotbot", "Moz"), ("dataforseo", "DataForSEO"), ("barkrowler", "Babbar"),
    ("seznambot", "Seznam"), ("timpibot", "Timpi"), ("imagesift", "ImageSift"),
]
BROWSER = "Browsers (people, or scripts passing as them)"
OTHER_BOTS = "Other bots and scripts"
NO_NAME = "No name given"

# What kind of page, by its address.
KINDS = {
    "product": "Product pages",
    "product_query": "Product pages with a ?: report and alert links",
    "game": "Game, set and type pages",
    "game_query": "Game, set and type pages with filters, sorts or page numbers",
    "api": "Data for the pages' own scripts (/api/)",
    "go": "Shop links (/go/)",
    "picture": "Share pictures",
    "away": "Bots asked to come back later (server busy, or over their share)",
    "held": "Addresses over the page limit, asked to come back later",
    "other": "Everything else",
}
PICTURES = (".png", ".jpg", ".svg")
BETWEEN = "|"                         # between who and what in a "by" count's name
NO_ADDRESS = "No such address"        # what Everything else was, when the site has no address like it
SHAPE_PART = re.compile(r"<(?:\w+:)?(\w+)>")
FINER = ("by", "other")
# What the site's own checks put on a page they ask this machine's copy for (web/proof.py inside, as each crawler in
# turn): a WSGI key no request from outside can carry, as a header always arrives as HTTP_SOMETHING. Such a page is
# Admin's own work: it is not counted here as the crawler's, and the bot limit (web/bot_limit.py) lets it through.
OWN_CHECK = "ripraptor.own_check"


def own_check(request):
    return bool(request.META.get(OWN_CHECK))


def caller_of(agent):
    """Who a request says it is, from its User-Agent: a crawler's name, OTHER_BOTS, NO_NAME or BROWSER."""
    from .insights import BOT_MARKERS

    agent = (agent or "").lower()
    if not agent:
        return NO_NAME
    for marker, name in CRAWLERS:
        if marker in agent:
            return name
    if any(marker in agent for marker in BOT_MARKERS):
        return OTHER_BOTS
    return BROWSER


def kind_of(request_path, query=""):
    """What kind of page an address is (a KINDS key)."""
    if request_path.startswith("/api/"):
        return "api"
    if request_path.startswith("/go/"):
        return "go"
    if request_path.endswith(PICTURES):
        return "picture"
    # A product's page: /games/<game>/<kind>/<product>/, or the address it had before 4 Dec 2026, which sends on.
    if (request_path.startswith("/games/") and request_path.count("/") == 5) or (
            request_path.startswith("/products/") and request_path.count("/") == 3):
        return "product_query" if query else "product"
    if request_path.startswith("/games/") and request_path != "/games/":
        return "game_query" if query else "game"
    return "other"


def shape_of(request_path, match=None):
    """The shape of an address, as the site's own list of addresses has it ("/products/<slug>/post/", "/search/"), or
    NO_ADDRESS when the site has none like it. ``match`` is what Django matched it to (request.resolver_match); a
    request answered before the site looked its address up (the visitor check, a redirect) carries none, so it is
    looked up here. Never the address itself: a caller can write anything in one."""
    from django.urls import resolve

    if match is None:
        try:
            match = resolve(request_path)
        except Exception:  # noqa: BLE001 - no such address, or one that cannot be read: counted, never raised
            return NO_ADDRESS
    return "/" + SHAPE_PART.sub(r"<\1>", match.route)


def path():
    return Path(settings.RIPRAPTOR_CACHE_DIR) / FILE


class Minute:
    """This process's pages in the current minute."""

    def __init__(self):
        self.lock = threading.Lock()
        self.minute = None
        self.pages = self.total = self.slowest = self.slow = 0
        self.who, self.what, self.by, self.other = {}, {}, {}, {}

    def add(self, ms, now=None, caller="", kind="", shape=""):
        """Count a page that took ``ms``, asked for by ``caller`` (caller_of) and of ``kind`` (kind_of), with the
        ``shape`` of its address when it is one of Everything else (shape_of); when a new minute has begun, write the
        last one's line first."""
        minute = int((now if now is not None else time.time()) // 60)
        line = None
        with self.lock:
            if self.minute != minute:
                if self.pages:
                    line = {"minute": self.minute, "pages": self.pages, "ms": self.total, "slowest": self.slowest,
                            "slow": self.slow}
                    if self.who:
                        line.update(who=self.who, what=self.what, by=self.by, other=self.other)
                self.minute, self.pages, self.total, self.slowest, self.slow = minute, 0, 0, 0, 0
                self.who, self.what, self.by, self.other = {}, {}, {}, {}
            self.pages += 1
            self.total += ms
            self.slowest = max(self.slowest, ms)
            self.slow += ms >= SLOW_MS
            for counts, key in ((self.who, caller), (self.what, kind),
                                (self.by, f"{caller}{BETWEEN}{kind}" if caller and kind else ""), (self.other, shape)):
                if key:
                    found = counts.setdefault(key, [0, 0])
                    found[0] += 1
                    found[1] += ms
        if line is not None:
            write(line)


def write(line):
    """Append one minute's line. A cache folder that cannot be written loses the minute, never the page."""
    try:
        os.makedirs(path().parent, exist_ok=True)
        with open(path(), "a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, separators=(",", ":")) + "\n")
    except OSError:
        pass


CURRENT = Minute()


def counted(request_path):
    return not request_path.startswith(SKIPPED)


def record(request_path, ms, now=None, agent=None, query="", match=None, kind=None):
    """Count a page. ``agent``, the request's User-Agent, says who asked (caller_of); None counts no caller or kind,
    as for a call that has no request. ``match`` is what Django matched the address to, for shape_of. ``kind`` names
    the kind when the address does not say it: "away" for a bot asked to come back later, "held" for an address over
    the pages it may open in a minute (web/bot_limit.py)."""
    if counted(request_path):
        if agent is None:
            CURRENT.add(int(ms), now)
        else:
            kind = kind or kind_of(request_path, query)
            CURRENT.add(int(ms), now, caller=caller_of(agent), kind=kind,
                        shape=shape_of(request_path, match) if kind == "other" else "")


def add_counts(into, counts):
    """Add one line's {name: [requests, ms]} into ``into``. Anything else is left out, never the line's pages."""
    if not isinstance(counts, dict):
        return
    for name, value in counts.items():
        try:
            requests, ms = int(value[0]), int(value[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        found = into.setdefault(str(name)[:80], [0, 0])
        found[0] += requests
        found[1] += ms


def collect():
    """{"pages", "average", "slowest", "slow", "who", "what", "by", "other"} from the lines set aside a minute ago,
    then sets the current file aside for the next collection. Pages 0 and the times None when there were none. The
    last four are {name: [requests, ms]}: who asked (caller_of), what kind of page (a KINDS key), each caller with
    each kind ("OpenAI|picture") and what Everything else was, by the shape of its address (shape_of)."""
    current, aside = path(), path().with_suffix(".collecting")
    pages = total = slowest = slow = 0
    who, what, by, other = {}, {}, {}, {}
    try:
        with open(aside, encoding="utf-8") as handle:
            for raw in handle:
                try:
                    line = json.loads(raw)
                    pages += int(line["pages"])
                    total += int(line["ms"])
                    slowest = max(slowest, int(line["slowest"]))
                    slow += int(line["slow"])
                    for into, part in ((who, "who"), (what, "what"), (by, "by"), (other, "other")):
                        add_counts(into, line.get(part))
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
        os.unlink(aside)
    except OSError:
        pass
    try:
        os.replace(current, aside)
    except OSError:
        pass
    if not pages:
        return {"pages": 0, "average": None, "slowest": None, "slow": 0, "who": {}, "what": {}, "by": {}, "other": {}}
    return {"pages": pages, "average": round(total / pages), "slowest": slowest, "slow": slow, "who": who,
            "what": what, "by": by, "other": other}
