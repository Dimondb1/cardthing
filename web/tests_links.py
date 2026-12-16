"""Links that leave the site carry the right rel, checked across every public template, so one added later cannot
miss it. The fix list, 15 Dec 2026: "Verify affiliate links rel sponsored nofollow noopener, share links noopener
noreferrer"."""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

TEMPLATES = Path(settings.BASE_DIR) / "web" / "templates" / "web"
GUIDES = Path(settings.BASE_DIR) / "guides" / "templates" / "guides"
ANCHOR = re.compile(r"<a\b[^>]*>", re.S)
REL = re.compile(r'\brel="([^"]*)"')
# Where a shared page is sent: someone else's site, which needs neither the opener nor where the visitor came from.
SHARE_HOSTS = ("wa.me", "api.whatsapp.com", "reddit.com/submit", "twitter.com/intent", "x.com/intent",
               "facebook.com/sharer", "t.me/share")


def anchors():
    # The site's own pages and the guides' (guides/templates), whose share links were missed the first time.
    for root in (TEMPLATES, GUIDES):
        for path in sorted(root.rglob("*.html")):
            if "email" in path.parts:
                continue   # an email has no opener to guard and no page to rank
            text = path.read_text()
            for match in ANCHOR.finditer(text):
                yield path.relative_to(root), match.group(0)


def rel_of(tag):
    found = REL.search(tag)
    return set(found.group(1).split()) if found else set()


class OutboundLinkTests(SimpleTestCase):
    def test_every_link_to_a_shop_is_marked_sponsored_nofollow_and_noopener(self):
        seen = 0
        for path, tag in anchors():
            if "{% go_link " in tag or 'href="/go/' in tag:
                seen += 1
                self.assertTrue({"sponsored", "nofollow", "noopener"} <= rel_of(tag), f"{path}: {tag[:160]}")
        self.assertGreater(seen, 10)   # the price rows, the buy box, the cards, the deals

    def test_every_link_that_opens_a_new_tab_has_noopener(self):
        seen = 0
        for path, tag in anchors():
            if 'target="_blank"' in tag:
                seen += 1
                rel = rel_of(tag)
                # A directory's badge carries the rel the directory gave, from the data (web/listed_on.py): noopener
                # at the least there too.
                if 'rel="{{' in tag:
                    continue
                self.assertIn("noopener", rel, f"{path}: {tag[:160]}")
        self.assertGreater(seen, 20)

    def test_a_directory_badge_always_has_noopener(self):
        from web import listed_on

        self.assertTrue(listed_on.LISTED_ON)
        for site in listed_on.LISTED_ON:
            self.assertIn("noopener", site.rel.split(), site)

    def test_every_share_link_has_noopener_and_noreferrer(self):
        seen = 0
        for path, tag in anchors():
            shares = any(host in tag for host in SHARE_HOSTS) or "data-share-whatsapp" in tag or "data-share-reddit" in tag \
                or 'href="{{ whatsapp_url }}"' in tag
            if shares and 'target="_blank"' in tag:
                seen += 1
                self.assertTrue({"noopener", "noreferrer"} <= rel_of(tag), f"{path}: {tag[:160]}")
        self.assertGreaterEqual(seen, 5)
