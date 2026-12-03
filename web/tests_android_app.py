"""The Android app on Google Play (web/android_app.py, android/): the site says the app is its own, opens offline and
never shows the app an error page, since Chrome counts each of those as the app crashing. The owner, 30 Nov 2026:
"Produce the best app experience we can quickly so we can get on the google play store"."""

import json
import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from catalogue.models import AndroidApp
from content.registry import REGISTRY
from ripraptor import csp
from web import botcheck
from web.views import APP_SHORTCUTS, LAUNCH_GROUND

ANDROID = Path(settings.BASE_DIR) / "android"
PRINT = "3A:6C:85:DC:45:F6:96:B7:A6:52:E4:39:13:F9:29:C7:E6:69:83:0A:4D:B6:E9:B4:E1:E5:01:28:B2:51:7A:DC"
OTHER = "AA:" * 31 + "0F"
LINKS = "/.well-known/assetlinks.json"


class AssetLinksTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def owner(self):
        self.client.force_login(get_user_model().objects.create_superuser("ben", "ben@example.com", "pw"))

    def test_with_no_fingerprint_the_site_names_no_app(self):
        response = self.client.get(LINKS)
        self.assertEqual((response.status_code, response["Content-Type"]), (200, "application/json"))
        self.assertEqual(response.json(), [])

    def test_the_owner_pastes_what_play_console_shows_and_the_site_tells_android(self):
        self.owner()
        # The whole Digital Asset Links JSON, as Play Console offers it, in small letters: only the fingerprint is kept.
        pasted = json.dumps([{"relation": ["delegate_permission/common.handle_all_urls"], "target": {
            "namespace": "android_app", "package_name": "com.ripraptor.app",
            "sha256_cert_fingerprints": [PRINT.lower()]}}])
        response = self.client.post(reverse("android_app"), {"fingerprints": pasted}, follow=True)
        self.assertContains(response, "Added 1 fingerprint. 1 fingerprint saved in all, and the site tells Android now.")
        self.assertContains(response, "The site tells Android this app is its own.")
        self.assertEqual(AndroidApp.objects.get().fingerprints, PRINT)
        self.client.logout()
        self.assertEqual(self.client.get(LINKS).json(), [{
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {"namespace": "android_app", "package_name": "com.ripraptor.app",
                       "sha256_cert_fingerprints": [PRINT]},
        }])

    def test_two_fingerprints_are_both_named_and_a_paste_without_one_changes_nothing(self):
        self.owner()
        self.client.post(reverse("android_app"), {"fingerprints": f"SHA-256: {PRINT}\n{OTHER}\n{PRINT}"})
        self.assertEqual(AndroidApp.objects.get().fingerprints, f"{PRINT}\n{OTHER}")
        response = self.client.post(reverse("android_app"), {"fingerprints": "the SHA-1 one by mistake 3A:6C:85"}, follow=True)
        self.assertContains(response, "No fingerprint found in that.")
        self.assertEqual(AndroidApp.objects.get().fingerprints, f"{PRINT}\n{OTHER}")
        # An empty box changes nothing either: it is not a way to clear them.
        response = self.client.post(reverse("android_app"), {"fingerprints": " "}, follow=True)
        self.assertContains(response, "Nothing was pasted. Nothing was changed.")
        self.assertEqual(AndroidApp.objects.get().fingerprints, f"{PRINT}\n{OTHER}")

    def test_a_pasted_fingerprint_is_added_to_those_saved_never_put_in_their_place(self):
        """The owner, 3 Dec 2026: Google's fingerprint pasted over the test copy's took the test copy's away, and
        the app on his phone "is now not full screen anymore" and "kind of like reloads itself" on every return."""
        self.owner()
        self.client.post(reverse("android_app"), {"fingerprints": PRINT})       # the copy installed from a file
        response = self.client.post(reverse("android_app"), {"fingerprints": OTHER}, follow=True)   # then Google's
        self.assertContains(response, "Added 1 fingerprint. 2 fingerprints saved in all, and the site tells Android now.")
        self.assertEqual(AndroidApp.objects.get().fingerprints, f"{PRINT}\n{OTHER}")
        self.assertEqual(self.client.get(LINKS).json()[0]["target"]["sha256_cert_fingerprints"], [PRINT, OTHER])
        # The box starts empty, so there is nothing in it to paste over, and each saved one is listed with its button.
        page = response.content.decode()
        self.assertIn('aria-label="A fingerprint to add"></textarea>', page)
        self.assertEqual(page.count('<input type="submit" value="Remove"'), 2)
        self.assertIn(f"<code>{PRINT}</code>", page)
        self.assertIn(f'<input type="hidden" name="remove" value="{OTHER}">', page)
        # One already saved, pasted again, in small letters.
        response = self.client.post(reverse("android_app"), {"fingerprints": OTHER.lower()}, follow=True)
        self.assertContains(response, "That fingerprint is already saved. Nothing was changed.")
        self.assertEqual(AndroidApp.objects.get().fingerprints, f"{PRINT}\n{OTHER}")

    def test_a_fingerprint_goes_only_by_its_own_remove_button(self):
        self.owner()
        self.client.post(reverse("android_app"), {"fingerprints": f"{PRINT}\n{OTHER}"})
        self.client.get(LINKS)   # the file is kept a few minutes: a removal must not wait for that
        response = self.client.post(reverse("android_app"), {"remove": PRINT}, follow=True)
        # Said in full, so a slip is put right by adding it again.
        self.assertContains(response, f"Removed {PRINT}. 1 fingerprint still saved. Add it again to put it back.")
        self.assertEqual(AndroidApp.objects.get().fingerprints, OTHER)
        self.assertEqual(self.client.get(LINKS).json()[0]["target"]["sha256_cert_fingerprints"], [OTHER])
        # One that is not saved removes nothing; the last one leaves the site naming no app.
        self.client.post(reverse("android_app"), {"remove": PRINT})
        self.assertEqual(AndroidApp.objects.get().fingerprints, OTHER)
        response = self.client.post(reverse("android_app"), {"remove": OTHER}, follow=True)
        self.assertContains(response, "The site names no app now.")
        self.assertContains(response, "No fingerprint saved yet.")
        self.assertEqual(self.client.get(LINKS).json(), [])

    def test_the_terms_say_how_to_have_data_deleted_where_play_links(self):
        """Google Play's Data safety form asks for a link that shows the steps to have data deleted and says what
        is deleted and what is kept (the owner, 1 Dec 2026, filling it in)."""
        html = self.client.get(reverse("web:terms")).content.decode()
        part = html[html.index('id="terms-delete"'):]
        part = part[:part.index("</div>")]
        for words in ("you need no account or password", "use the link in any email we send you",
                      "Your alerts on the watchlist page", "notifications off", "Contact us",
                      "We delete it within a month", "cannot be traced to you"):
            self.assertIn(words, part)
        self.assertLess(html.index('id="terms-data"'), html.index('id="terms-delete"'))

    def test_the_page_is_the_owners_and_holds_the_listing_within_plays_limits(self):
        self.assertEqual(self.client.get(reverse("android_app")).status_code, 302)
        self.owner()
        response = self.client.get(reverse("android_app"))
        self.assertContains(response, "No fingerprint saved yet.")
        self.assertContains(response, "<code>com.ripraptor.app</code>")
        self.assertContains(response, "/terms/#terms-data")
        self.assertContains(response, "/terms/#terms-delete")
        for key, most in (("play.listing.name", 30), ("play.listing.short", 80), ("play.listing.full", 4000)):
            self.assertLessEqual(len(REGISTRY[key].default), most, key)
        self.assertTrue(all(item["fits"] for item in response.context["listing"]))
        self.assertContains(response, 'data-copy-from="play-play-listing-full"')
        # Reached from the admin's home.
        self.assertContains(self.client.get(reverse("admin:index")), f'href="{reverse("android_app")}"')

    def test_android_reaches_the_file_and_the_apps_own_files_past_the_visitor_check(self):
        self.assertTrue(LINKS.startswith(botcheck.OPEN_PREFIXES))
        self.assertIn("/sw.js", botcheck.OPEN_PATHS)
        self.assertIn("/offline/", botcheck.OPEN_PATHS)


class ServiceWorkerTests(TestCase):
    def test_the_worker_is_the_sites_own_script_at_the_top_never_kept_by_the_browser(self):
        response = self.client.get("/sw.js")
        self.assertEqual((response.status_code, response["Content-Type"]), (200, "text/javascript; charset=utf-8"))
        self.assertEqual(response["Cache-Control"], "no-cache")
        script = response.content.decode()
        self.assertIn('const OFFLINE = "/offline/";', script)
        # Page loads only, the network first; a 404 is handed on as found, a server error or no network is the
        # offline page. Nothing else is ever kept, so no price comes from a cache.
        self.assertIn('if (event.request.mode !== "navigate") return;', script)
        self.assertIn("(await event.preloadResponse) || (await fetch(event.request))", script)
        self.assertIn("if (response.status === 404) {", script)
        self.assertIn("if (response.status >= 500) return offlinePage();", script)
        self.assertEqual(script.count("cache.add("), 1)
        self.assertNotIn("cache.put(", script)
        self.assertIn("worker-src 'self'", csp.policy("n"))

    def test_only_the_site_opened_as_an_app_registers_it(self):
        script = Path(finders.find("js/install.js")).read_text()
        self.assertIn('if ((standalone || fromPlayApp) && "serviceWorker" in navigator && card.dataset.worker) {', script)
        self.assertIn("const fromPlayApp = !!card.dataset.app && document.referrer.startsWith(card.dataset.app);", script)
        self.assertEqual(script.count("serviceWorker.register("), 1)
        page = self.client.get("/offline/").content.decode()
        self.assertIn('data-worker="/sw.js" data-app="android-app://com.ripraptor.app"', page)

    def test_the_offline_page_says_to_try_again_and_is_never_indexed(self):
        response = self.client.get("/offline/")
        self.assertEqual((response.status_code, response["X-Robots-Tag"]), (200, "noindex"))
        self.assertContains(response, '<h1 class="page-title">RipRaptor could not be reached</h1>', html=True)
        self.assertContains(response, '<a class="button" href="">Try again</a>', html=True)
        self.assertContains(response, '<meta name="robots" content="noindex, follow">')


class AppTests(TestCase):
    """android/twa-manifest.json is the app; it must agree with the site it opens."""

    def setUp(self):
        self.app = json.loads((ANDROID / "twa-manifest.json").read_text())

    def test_the_app_is_this_site_on_the_launch_ground(self):
        self.assertEqual(self.app["packageId"], settings.RIPRAPTOR_ANDROID_PACKAGE)
        self.assertEqual((self.app["host"], self.app["startUrl"], self.app["fullScopeUrl"]),
                         ("ripraptor.com", "/", "https://ripraptor.com/"))
        # Google's own library for such an app asks for Android 7 or later.
        self.assertEqual(self.app["minSdkVersion"], 24)
        self.assertEqual({self.app[key] for key in ("backgroundColor", "themeColor", "themeColorDark",
                                                    "navigationColorDark")}, {LAUNCH_GROUND})
        self.assertTrue(self.app["enableNotifications"])    # alerts come as notifications too (catalogue/push.py)
        self.assertEqual(self.app["webManifestUrl"], "https://ripraptor.com/manifest.webmanifest")

    def test_its_shortcuts_are_the_sites_own(self):
        manifest = self.client.get("/manifest.webmanifest").json()
        self.assertEqual((manifest["lang"], manifest["categories"]), ("en-GB", ["shopping"]))
        site = [(row["name"], row["url"], row["icons"][0]["src"]) for row in manifest["shortcuts"]]
        self.assertEqual(site, [(REGISTRY[key].default, reverse(f"web:{name}"), f"/static/img/app-shortcut-{icon}.png")
                                for key, name, icon in APP_SHORTCUTS])
        app = [(row["name"], row["url"].removeprefix("https://ripraptor.com"),
                row["chosenIconUrl"].removeprefix("https://ripraptor.com")) for row in self.app["shortcuts"]]
        self.assertEqual(app, site)

    def test_its_pictures_are_in_the_sites_files_at_the_sizes_android_and_play_ask(self):
        named = [self.app["iconUrl"], self.app["maskableIconUrl"], *(row["chosenIconUrl"] for row in self.app["shortcuts"])]
        for url in named:
            path = finders.find(url.removeprefix("https://ripraptor.com/static/"))
            self.assertTrue(path, url)
        sizes = {"img/app-icon-512.png": (512, 512), "img/app-icon-maskable-512.png": (512, 512),
                 "img/play-feature.png": (1024, 500)}
        for name, size in sizes.items():
            with Image.open(finders.find(name)) as picture:
                self.assertEqual(picture.size, size, name)
        # The launcher's picture is the launch ground edge to edge, so no box shows behind the raptor.
        with Image.open(finders.find("img/app-icon-maskable-512.png")) as picture:
            ground = tuple(int(LAUNCH_GROUND[i:i + 2], 16) for i in (1, 3, 5))
            self.assertEqual({picture.convert("RGB").getpixel(at) for at in ((0, 0), (511, 0), (0, 511), (511, 511))},
                             {ground})

    def test_no_key_or_password_is_kept_with_it(self):
        kept = sorted(path.name for path in ANDROID.iterdir() if path.is_file())
        self.assertEqual(kept, [".gitignore", "art.py", "build.sh", "generate.js", "twa-manifest.json"])
        ignore = (ANDROID / ".gitignore").read_text()
        for pattern in ("*.keystore", "*.jks", "*.aab", "*.apk"):
            self.assertIn(pattern, ignore)
        text = "".join((ANDROID / name).read_text() for name in ("build.sh", "generate.js", "twa-manifest.json"))
        self.assertIsNone(re.search(r"(?i)password\s*[=:]\s*[\"']?[A-Za-z0-9]{6,}", text))
        self.assertNotIn(str(settings.BASE_DIR), self.app["signingKey"]["path"])
