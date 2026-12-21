"""
The directories that list RipRaptor, with the badge or link back each one asks for: one list, drawn by one template
(web/templates/web/includes/listed_on.html) in the footer of every page and on the visitor check page. The owner,
5 Dec 2026, with a brief for sixteen directories whose free listing depends on a link back: "Build it as one
component, not a snippet per directory, so a redesign carries it over in one place", and "Every badge and link must
stay live, because listings are checked and can be pulled if a badge goes down".

Each link is written as the directory gave it: the same address, the same rel (never nofollow, as a directory that
wants a followed link checks for one), its badge picture loaded from its own site (its checker looks for that
picture, so it is never copied here) with the words and size it gave. Two things are added that change nothing a
checker reads: the picture loads only as the footer nears the screen, and a screen reader is told the link opens a
new tab.

The visitor check shows a first visit from abroad its own page in place of the one asked for, and a directory's
checker is such a visit, so the check page carries the same list; without it no checker abroad would find a badge.

To add a directory: one line in LISTED_ON, in the order they show. A badge gives ``image``, ``alt`` and the size the
directory gave; a plain text link gives ``text``. AWAITING keeps the directories whose code has not come yet, with
what each asked for, so none is forgotten.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Listing:
    name: str                 # the directory, for this file and the tests: never shown
    href: str                 # where the link goes, exactly as the directory gave it
    image: str = ""           # its badge picture, on its own site; "" for a text link
    alt: str = ""             # the badge's words, as given
    # The size given, else the picture's own (read from it): both sides, so the page keeps the badge's place before it
    # loads (the owner's PageSpeed brief, 21 Dec 2026: three badges had a side missing, and the footer moved as they came).
    width: int | None = None
    height: int | None = None
    title: str = ""           # the link's title, as given
    text: str = ""            # a text link's words
    rel: str = "noopener"     # as given
    framed: bool = True       # the picture has its own rounded frame; one without is given the grid's corners


LISTED_ON = (
    # The owner, 6 Dec 2026: Twelve Tools registered RipRaptor and removes a submission whose badge or link to
    # twelve.tools is not on the home page or footer within 24 hours. Its white badge, of the three it offers,
    # matches the others here.
    Listing("Twelve Tools", "https://twelve.tools",
            image="https://twelve.tools/badge0-white.svg", alt="Featured on Twelve Tools", width=200, height=54),
    Listing("Startup Fame", "https://startupfa.me/s/ripraptor?utm_source=ripraptor.com",
            image="https://startupfa.me/badges/featured-badge-small.webp", alt="RipRaptor - Featured on Startup Fame",
            width=224, height=36),
    # Its link to RipRaptor turns followed once it has seen this badge.
    Listing("Neeed", "https://neeed.directory/products/ripraptor?utm_source=ripraptor",
            image="https://neeed.directory/badges/neeed-badge-light.svg", alt="Featured on neeed.directory",
            width=139, height=44),
    # Its launch is not scheduled until it has seen this link; its page for RipRaptor is not found until then.
    Listing("Aura++", "https://auraplusplus.com/projects/ripraptor",
            image="https://auraplusplus.com/images/badges/featured-on-light.svg", alt="Featured on Aura++",
            width=150, height=44, title="View this project on Aura++"),
    # The owner, 5 Dec 2026, from its "Launch for free with a dofollow link" page: its launch, the week of 25 Jan
    # 2027, waited for it to see a link back, and did (verified 6 Dec 2026). Its Copy code gives this link and its
    # badge, the picture being /badge/<RipRaptor's id there>.svg with a live upvote count (the owner, 6 Dec 2026:
    # "you find it"; the snippet as its own page's script writes it).
    Listing("builtbyindies",
            "https://builtbyindies.com/products/ripraptor?utm_source=badge&utm_medium=embed&utm_campaign=live",
            image="https://builtbyindies.com/badge/31792eea-5a16-428b-9817-ade295cdbe97.svg", alt="BuiltByIndies",
            width=250, height=60),
    # The owner, 6 Dec 2026: its free launch books for Tue 22 Dec 2026 once its dashboard has seen this badge; its
    # page for RipRaptor is not found until then.
    Listing("EasyLaunch", "https://easylaunch.dev/e-commerce/ripraptor",
            image="https://easylaunch.dev/badge/easylaunch-badge-light.svg", alt="Featured on EasyLaunch",
            width=188, height=56),
    # The owner, 6 Dec 2026: its listing is published once its dashboard verifies the badge. Its embed code is shown
    # only to the signed-in owner, who sent it whole on 6 Dec 2026.
    Listing("Findly.tools", "https://findly.tools/ripraptor?utm_source=ripraptor",
            image="https://findly.tools/badges/findly-tools-badge-light.svg", alt="Featured on Findly.tools",
            width=175, height=55, rel="noopener noreferrer"),
    # The owner, 6 Dec 2026. A followed link in the footer, as it asks: no nofollow here or on the page. It checks
    # again now and then, and its link to RipRaptor drops to nofollow if the badge has gone. Its light badge, as the
    # owner's brief gives it, at the picture's own size (no size was given).
    Listing("DeepLaunch", "https://deeplaunch.io",
            image="https://deeplaunch.io/badge/badge_light.svg", alt="Featured on DeepLaunch.io", width=153, height=44),
    # The owner, 6 Dec 2026: it checks the home page for this link and gives a followed link back once it finds it.
    Listing("Show My Sites", "https://www.showmysites.com",
            image="https://www.showmysites.com/static/backlink/name_logo.webp", alt="ShowMySites Badge",
            width=200, height=40, framed=False),
)

# Directories in the brief whose badge or link has not come yet, with anything it said each one asks for.
AWAITING = (
    # Not yet (the owner, 6 Dec 2026): its free plan lists a site only with an Ahrefs Domain Rating over 10, so a
    # badge now would give it a link for nothing. Its code comes if the rating climbs.
    ("Turbo0", "a Domain Rating over 10 first"),
    ("AI Toolz Dir", "a plain text link"),
    ("DailyPings", ""),
    # Not yet (the owner, 6 Dec 2026), as Turbo0: its free route needs a Domain Rating of 10 or more.
    ("Launch Vault", "a Domain Rating of 10 or more first"),
    ("SaaSGrow", ""),
    ("DodoDirectory", ""),
    ("EasyDoFollow", ""),
    ("Startup Benchmarks", ""),
)
