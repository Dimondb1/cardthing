"""The page drawn once. The owner's PageSpeed brief, 21 Dec 2026 (desktop): real visitors' layout shift was 0.13. What a
script used to show after the first paint (the microphones, the barcode buttons, Grid or List) is drawn from the first
paint where it will work, and the web font's stand-in is drawn to its size, so nothing moves as the page settles."""

import re
from pathlib import Path

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

WEB = Path(__file__).resolve().parent
STATIC = WEB / "static"


class FirstPaintTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_the_head_says_which_buttons_will_work_before_the_body_is_drawn(self):
        html = self.client.get(reverse("web:about")).content.decode()
        head = html[:html.index("</head>")]
        script = re.search(r"<script nonce=\"[^\"]*\">\(function \(\) \{ var d = document\.documentElement;.*?</script>",
                           head).group(0)
        self.assertIn('if (window.SpeechRecognition || window.webkitSpeechRecognition) d.classList.add("can-listen");',
                      script)
        self.assertIn('if ("BarcodeDetector" in window && navigator.mediaDevices && navigator.mediaDevices.getUserMedia) '
                      'd.classList.add("can-scan");', script)

    def test_no_microphone_or_barcode_button_waits_hidden_for_its_script(self):
        css = (STATIC / "css" / "site.css").read_text()
        self.assertIn("html:not(.can-listen) [data-voice], html:not(.can-scan) [data-scan] { display: none !important; }",
                      css)
        self.assertIn("html.can-scan .search:has(.search__end > [data-scan]) { --search-tools: var(--search-tools-scan); }",
                      css)
        buttons = 0
        for template in (WEB / "templates").rglob("*.html"):
            for button in re.findall(r"<button\b[^>]*>", template.read_text()):
                if re.search(r"\sdata-(voice|scan)(=|\s|>)", button):
                    buttons += 1
                    with self.subTest(template=template.name, button=button[:80]):
                        self.assertNotRegex(button, r"\shidden(\s|>)")
        self.assertGreaterEqual(buttons, 8)   # the search boxes', the dock's, Ask Rip's and the no-results card's
        # Where the reader turns out to know no shop barcode, the buttons go again.
        scan = (STATIC / "js" / "scan.js").read_text()
        self.assertIn('const none = () => document.documentElement.classList.remove("can-scan");', scan)
        self.assertIn("if (!can.length) { none(); return; }", scan)
        self.assertIn("}).catch(none);", scan)

    def test_the_fonts_stand_in_is_drawn_to_its_size(self):
        tokens = (STATIC / "css" / "tokens.css").read_text()
        face = tokens[tokens.index('font-family: "DM Sans Fallback";'):]
        face = face[:face.index("}")]
        self.assertIn('src: local("Arial"), local("ArialMT"), local("Liberation Sans");', face)
        for line in ("size-adjust: 106.97%;", "ascent-override: 92.74%;", "descent-override: 28.98%;",
                     "line-gap-override: 0%;"):
            self.assertIn(line, face)
        self.assertIn('--font-sans: "DM Sans", "DM Sans Fallback", ui-sans-serif,', tokens)
