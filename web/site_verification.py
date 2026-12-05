"""
Files a search engine asks the site to serve at its top level to prove the site is ours.

Yandex Webmaster (the owner, 5 Dec 2026): "Create a file named yandex_1f5dec984aba9d65.html in the root folder of the
site, copy the code from the field below into it, and save." The site has no folder of files at its top level (Caddy
hands every address to Django), so the file is served from here, word for word as Yandex gave it. The code is not a
secret: Yandex reads it from the public address, and anyone can.

Google and Bing are verified by a meta tag instead (settings RIPRAPTOR_GOOGLE_VERIFICATION and _BING_VERIFICATION).
"""

from django.http import HttpResponse
from django.views.decorators.http import require_safe

YANDEX_CODE = "1f5dec984aba9d65"
YANDEX_FILE = f"yandex_{YANDEX_CODE}.html"
YANDEX_PATH = f"/{YANDEX_FILE}"
# Exactly as Yandex Webmaster gave it.
YANDEX_HTML = f"""<html>
    <head>
        <meta http-equiv="Content-Type" content="text/html; charset=UTF-8">
    </head>
    <body>Verification: {YANDEX_CODE}</body>
</html>
"""


@require_safe
def yandex(request):
    response = HttpResponse(YANDEX_HTML, content_type="text/html; charset=UTF-8")
    response["X-Robots-Tag"] = "noindex"
    return response
