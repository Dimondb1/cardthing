"""
The Android app on Google Play: RipRaptor itself, opened full screen from its own icon (a Trusted Web Activity, built
from android/twa-manifest.json). The owner, 30 Nov 2026: "Produce the best app experience we can quickly so we can
get on the google play store".

The app holds no pages of its own: it shows the site in Chrome with no address bar, so a price is as fresh there as
here and an update to the site is an update to the app. Chrome holds such an app to three rules, and counts a break
of any as the app crashing (Play's vitals record it):

1. The site must say the app is its own: /.well-known/assetlinks.json names the app's package
   (RIPRAPTOR_ANDROID_PACKAGE) and the fingerprints of the keys it is signed with. Google signs the app on Play with
   a key of its own, so the owner pastes the fingerprint Play Console shows into Admin, Android app (AndroidApp).
2. A page must open offline: /sw.js, a service worker, keeps a copy of the offline page (/offline/) and shows it
   when the network fails.
3. No page may answer 404 or 5xx: the service worker hands a 404's own page to Chrome as found, and shows the
   offline page for a server error, which says to try again.

The service worker is registered only when the site is opened as an app (install.js: from its home screen icon or
the Play app), so a browser tab is exactly as it was. It answers page loads only, always from the network first,
and keeps nothing but the offline page, so no price is ever a stale one from a cache.
"""

import re

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.cache import cache
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.http import require_GET

from content import service as copy
from guides.access import not_for_editors

# A SHA-256 certificate fingerprint as Play Console and keytool write it: 32 pairs of hex digits with colons.
FINGERPRINT = re.compile(r"\b(?:[0-9A-Fa-f]{2}:){31}[0-9A-Fa-f]{2}\b")
LINKS_KEY = "web:assetlinks:v1"
LINKS_SECONDS = 300
# The Play listing's own limits, shown beside the words to copy.
NAME_MOST, SHORT_MOST, FULL_MOST = 30, 80, 4000


def found_fingerprints(text):
    """Every fingerprint in ``text`` (one pasted alone, a list, or Play Console's whole JSON), in capitals, each
    once, in the order given."""
    return list(dict.fromkeys(match.upper() for match in FINGERPRINT.findall(text or "")))


def saved_fingerprints():
    """The fingerprints the owner saved, kept LINKS_SECONDS in the cache: Android asks for the file at every
    install and now and then after. One query when the cache is cold."""
    found = cache.get(LINKS_KEY)
    if found is None:
        from catalogue.models import AndroidApp

        row = AndroidApp.objects.filter(pk=1).first()
        found = found_fingerprints(row.fingerprints) if row is not None else []
        cache.set(LINKS_KEY, found, LINKS_SECONDS)
    return found


def statements(fingerprints):
    """The Digital Asset Links statements: the app may open the site's addresses as its own. None without a
    fingerprint: naming the package alone would prove nothing."""
    if not fingerprints:
        return []
    return [{
        "relation": ["delegate_permission/common.handle_all_urls"],
        "target": {"namespace": "android_app", "package_name": settings.RIPRAPTOR_ANDROID_PACKAGE,
                   "sha256_cert_fingerprints": fingerprints},
    }]


@require_GET
def assetlinks(request):
    """/.well-known/assetlinks.json: public, never behind the visitor check (botcheck.OPEN_PREFIXES), always 200
    with JSON, as Google's checker asks."""
    response = JsonResponse(statements(saved_fingerprints()), safe=False)
    response["Cache-Control"] = "public, max-age=300"
    response["X-Robots-Tag"] = "noindex"
    return response


@require_GET
def service_worker(request):
    """/sw.js, at the top of the site so every page is in its scope. Never kept by the browser's cache, so a change
    here reaches the app at its next page; the stylesheet's address is in it, so a new look refreshes the kept
    offline page too."""
    response = render(request, "web/sw.js", {
        "offline_url": reverse("web:offline"), "build": static("css/site.css"),
        # A push's picture (catalogue/push.py): the app's own icon.
        "icon": static("img/app-icon-512.png"), "site_name": settings.RIPRAPTOR_SITE_NAME,
    }, content_type="text/javascript; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    response["X-Robots-Tag"] = "noindex"
    return response


@require_GET
def offline(request):
    """The page the service worker keeps and shows when the network fails or the server answers with an error. It
    is the same for everyone, so it is safe to keep."""
    response = render(request, "web/offline.html", {
        "meta_title": copy.get("errors.offline.title", store=copy.for_request(request)), "noindex": True,
    })
    response["X-Robots-Tag"] = "noindex"
    response["Cache-Control"] = "no-cache"
    return response


# The owner's page ----------------------------------------------------------------------------------------------------

def listing(store):
    """The Play listing's words to copy, each with its limit and whether it fits."""
    rows = [("App name", "play.listing.name", NAME_MOST), ("Short description", "play.listing.short", SHORT_MOST),
            ("Full description", "play.listing.full", FULL_MOST)]
    out = []
    for label, key, most in rows:
        words = copy.get(key, store=store)
        out.append({"label": label, "key": key.replace(".", "-"), "words": words, "most": most, "length": len(words),
                    "fits": len(words) <= most})
    return out


@staff_member_required
@not_for_editors
def android_app_page(request):
    """Admin, Android app: where the owner pastes the fingerprint Play Console shows, with what the site then tells
    Android, the Play listing's words to copy, its pictures, and the steps in order."""
    from catalogue.models import AndroidApp

    row = AndroidApp.load()
    if request.method == "POST":
        found = found_fingerprints(request.POST.get("fingerprints", ""))
        if found or not request.POST.get("fingerprints", "").strip():
            row.fingerprints = "\n".join(found)
            row.save(update_fields=["fingerprints", "updated_at"])
            cache.delete(LINKS_KEY)
            messages.success(request, f"Saved {len(found)} fingerprint{'' if len(found) == 1 else 's'}. The site tells "
                             "Android now." if found else "Cleared. The site names no app now.")
        else:
            messages.error(request, "No fingerprint found in that. It is 32 pairs of letters and digits with colons "
                           "between them, beside SHA-256 in Play Console. Nothing was changed.")
        return redirect("android_app")
    saved = found_fingerprints(row.fingerprints)
    site = settings.RIPRAPTOR_SITE_URL.rstrip("/")
    response = render(request, "admin/android_app.html", {
        **admin.site.each_context(request), "title": "Android app",
        "package": settings.RIPRAPTOR_ANDROID_PACKAGE, "fingerprints": saved, "row": row,
        "links_url": site + reverse("assetlinks"), "privacy_url": site + reverse("web:terms") + "#terms-data",
        "delete_url": site + reverse("web:terms") + "#terms-delete",
        "site_url": site + "/", "listing": listing(copy.for_request(request)),
        "icon_url": static("img/app-icon-512.png"), "feature_url": static("img/play-feature.png"),
    })
    response["Cache-Control"] = "private, no-store"
    return response
