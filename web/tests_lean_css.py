"""The stylesheets as the browser gets them: collected without their comments (ripraptor/staticstorage.py). The owner's
PageSpeed brief, 21 Dec 2026: site.css reached a browser as 84 KB gzipped before any page could be drawn, most of it
the notes that explain it. The files in web/static keep every note."""

import gzip
import re
import shutil
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.test import SimpleTestCase, override_settings

from ripraptor.staticstorage import lean_css

CSS = Path(__file__).resolve().parent / "static" / "css"
LEAN = "ripraptor.staticstorage.LeanStaticFilesStorage"


def without_comments(text):
    """The comments taken out by walking the text a character at a time: a second way of reading it, to check the
    storage's by."""
    out, i, quote = [], 0, None
    while i < len(text):
        c = text[i]
        if quote:
            out.append(c)
            if c == "\\":
                out.append(text[i + 1:i + 2])
                i += 1
            elif c == quote:
                quote = None
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end < 0 else end + 1
        else:
            out.append(c)
            if c in "\"'":
                quote = c
        i += 1
    return "".join(out)


def bare(text):
    return re.sub(r"\s+", "", text)


class LeanCssTests(SimpleTestCase):
    def test_comments_go_and_everything_else_stays(self):
        self.assertEqual(lean_css("/* a note */\n.a {\n  color: red;   /* why */\n}\n"), ".a{color: red;}\n")
        self.assertEqual(lean_css(".a/**/.b { x: 1 }"), ".a.b{x: 1}\n")            # as the browser reads it
        self.assertEqual(lean_css("a/* c */b"), "a b\n")                            # two names stay two
        self.assertEqual(lean_css('p { content: "/* kept */  two  spaces"; }'), 'p{content: "/* kept */  two  spaces";}\n')
        self.assertEqual(lean_css("/* the owner's note */ q { quotes: '\\'' '\"'; }"), "q{quotes: '\\'' '\"';}\n")
        self.assertEqual(lean_css('.x { background: url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\'/%3E"); }'),
                         '.x{background: url("data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\'/%3E");}\n')
        self.assertEqual(lean_css(".y  >  .z { margin: 0  auto; }"), ".y > .z{margin: 0 auto;}\n")
        self.assertEqual(lean_css("@media (min-width: 40rem) {\n  .a { b: c; }\n}"), "@media (min-width: 40rem){.a{b: c;}}\n")

    def test_the_sites_own_stylesheets_lose_only_comments_and_spaces(self):
        for path in sorted(CSS.glob("*.css")):
            with self.subTest(sheet=path.name):
                text = path.read_text(encoding="utf-8")
                lean = lean_css(text)
                self.assertEqual(bare(lean), bare(without_comments(text)))
                self.assertNotIn("/*", re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', "", lean))
                self.assertEqual(lean_css(lean), lean)                              # the same again
        site = (CSS / "site.css").read_text(encoding="utf-8")
        self.assertLess(len(gzip.compress(lean_css(site).encode(), 9)), 0.6 * len(gzip.compress(site.encode(), 9)))


class CollectTests(SimpleTestCase):
    def test_the_site_collects_its_stylesheets_lean(self):
        # The live site's storage (settings.py; tests run with the development settings, where Django serves them).
        self.assertIn(f'STORAGES["staticfiles"] = {{"BACKEND": "{LEAN}"}}', (Path(settings.BASE_DIR) / "ripraptor" / "settings.py").read_text())
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        storages = {"default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                    "staticfiles": {"BACKEND": LEAN}}
        with override_settings(STATIC_ROOT=root, STORAGES=storages):
            call_command("collectstatic", interactive=False, verbosity=0)
            first = sorted(path.name for path in (root / "css").glob("site.*.css"))
            call_command("collectstatic", interactive=False, verbosity=0)
            again = sorted(path.name for path in (root / "css").glob("site.*.css"))
        self.assertEqual(first, again)                                              # the same hash each time
        hashed = next(root.glob("css/site.????????????.css"))
        served = hashed.read_text(encoding="utf-8")
        self.assertNotIn("/* ", served)
        self.assertNotIn("/* ", (root / "css" / "site.css").read_text(encoding="utf-8"))   # the plain name too
        self.assertRegex(served, r'url\("\.\./img/raptor-lg\.[0-9a-f]{12}\.webp"\)')   # pictures still hashed
        self.assertTrue(Path(f"{hashed}.gz").exists())
        self.assertLess(Path(f"{hashed}.gz").stat().st_size, 60_000)
        # Only the site's own: the admin's stylesheets are collected as they come.
        admin = next(root.glob("admin/css/base.????????????.css")).read_text(encoding="utf-8")
        self.assertIn("/*", admin)

    def test_a_linked_copy_never_writes_through_to_the_source(self):
        """collectstatic --link leaves links to the files in web/static: the lean copy replaces the link, and the
        file it pointed at keeps its comments. A folder made for the test stands in for web/static."""
        from django.core.files.storage import FileSystemStorage

        from ripraptor.staticstorage import LeanStaticFilesStorage

        source, root = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, source, True)
        self.addCleanup(shutil.rmtree, root, True)
        (source / "css").mkdir()
        (root / "css").mkdir()
        (source / "css" / "x.css").write_text("/* a note */\n.a { color: red; }\n", encoding="utf-8")
        (root / "css" / "x.css").symlink_to(source / "css" / "x.css")
        storage = LeanStaticFilesStorage(location=root, base_url="/static/")
        list(storage.post_process({"css/x.css": (FileSystemStorage(location=source), "css/x.css")}, dry_run=False))
        self.assertEqual((source / "css" / "x.css").read_text(encoding="utf-8"), "/* a note */\n.a { color: red; }\n")
        self.assertFalse((root / "css" / "x.css").is_symlink())
        self.assertEqual((root / "css" / "x.css").read_text(encoding="utf-8"), ".a{color: red;}\n")
