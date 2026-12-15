"""
The addresses a laptop helper talks to (catalogue/helper.py), under /api/helper/. Every request carries the helper's
key ("Authorization: Bearer <key>", made in Admin under Laptop helpers and shown once); without a known key the answer
is 401 and nothing is done. Only POST, never cached, and never a page: no visitor check, no bot limit and no CSRF
token (web/botcheck.py, web/bot_limit.py), since the key is what proves who is asking.

- claim/: {"want": n} gives up to n due shops to read, with how fast and what to read first.
- <read>/plan/: the shop's first pages, gzip of JSON lines; gives the listings and single products to read next.
- <read>/pages/?last=1&seconds=N: the rest, in parts of at most helper.PART_BYTES; the last part says so.
- <read>/hand-back/: {"note": "..."} gives a read back unfinished, for the server to do.
"""

import json
import logging

from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from catalogue import helper, importers
from catalogue.models import HelperRead

logger = logging.getLogger(__name__)

SMALL_BYTES = 16 * 1024


def body_of(request, most):
    """The request's body, or None when it is longer than ``most`` bytes or does not say how long it is. Read straight
    from the request, so Django's own limit on a form's size does not apply to a part of pages."""
    try:
        length = int(request.META.get("CONTENT_LENGTH") or "")
    except ValueError:
        return None
    if not 0 <= length <= most or request.META.get("HTTP_TRANSFER_ENCODING"):
        return None
    return request.read(length)


def answer(data, status=200):
    response = JsonResponse(data, status=status)
    response["X-Robots-Tag"] = "noindex"
    return response


def keyed(view):
    """Only for a known helper's key; the helper is passed to the view."""
    @csrf_exempt
    @never_cache
    @require_POST
    def wrapped(request, *args, **kwargs):
        found = helper.helper_for(request.headers.get("Authorization"))
        if found is None:
            return answer({"error": "This key is not known. Make one in Admin under Laptop helpers."}, 401)
        return view(request, found, *args, **kwargs)

    wrapped.__name__ = view.__name__
    wrapped.__doc__ = view.__doc__
    return wrapped


def small_json(request):
    raw = body_of(request, SMALL_BYTES)
    if raw is None:
        return None
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def read_of(found, read_id):
    return HelperRead.objects.select_related("retailer").filter(pk=read_id, helper=found).first()


@keyed
def claim(request, found):
    """Up to ``want`` shops to read now."""
    data = small_json(request)
    if data is None:
        return answer({"error": "Send {\"want\": n} as JSON."}, 400)
    if data.get("protocol") != helper.PROTOCOL:
        return answer({"error": "This helper is out of date. Download it again from Admin under Laptop helpers."}, 409)
    want = data.get("want")
    want = want if isinstance(want, int) and not isinstance(want, bool) else 0
    reads = helper.claim(found, want, version=str(data.get("version") or ""))
    found.refresh_from_db()
    now = timezone.now()
    resting = found.resting(now)
    wait = helper.WAIT_BUSY if reads else helper.WAIT_IDLE
    message = ""
    if not found.is_active or (resting and not reads):
        message = helper.idle_words(found, now)
    elif not reads and want > 0 and not HelperRead.objects.filter(
            helper=found, status=HelperRead.Status.READING).exists():
        # It asked for shops, holds none and was given none: say why, so its window is never silent.
        message = helper.idle_words(found, now)
    if resting and found.is_active:
        # A shop told it 429 (helper.throttled): no shop until then, and one page a second for a while after.
        wait = max(wait, min(int((resting - now).total_seconds()) + 1, 60))
    return answer({
        "jobs": [helper.job(read) for read in reads],
        "wait": wait,
        "shops": found.max_shops,
        "rate": found.rate_now(now),
        "agent": importers.USER_AGENT,
        "part_bytes": helper.PART_BYTES,
        "page_bytes": helper.PAGE_BYTES,
        "message": message,
    })


@keyed
def plan(request, found, read_id):
    """The shop's first pages in; what to read next out."""
    read = read_of(found, read_id)
    if read is None:
        return answer({"error": "No such read for this helper."}, 404)
    raw = body_of(request, helper.PART_BYTES)
    if raw is None:
        return answer({"error": "Too big, or no length given."}, 413)
    try:
        steps = helper.plan(read, raw)
    except helper.BadUpload as exc:
        helper.hand_back(read, f"What the helper sent could not be used: {exc}")
        return answer({"error": str(exc)}, 400)
    return answer(steps)


@keyed
def pages(request, found, read_id):
    """One part of the pages read; with ?last=1, the read is complete."""
    read = read_of(found, read_id)
    if read is None:
        return answer({"error": "No such read for this helper."}, 404)
    raw = body_of(request, helper.PART_BYTES)
    if raw is None:
        return answer({"error": "Too big, or no length given."}, 413)
    try:
        seconds = float(request.GET.get("seconds", ""))
    except ValueError:
        seconds = None
    try:
        count = helper.receive(read, raw, last=request.GET.get("last") == "1", seconds=seconds)
    except helper.BadUpload as exc:
        helper.hand_back(read, f"What the helper sent could not be used: {exc}")
        return answer({"error": str(exc)}, 400)
    return answer({"ok": True, "pages": count})


@keyed
def hand_back(request, found, read_id):
    """A read given back unfinished."""
    read = read_of(found, read_id)
    if read is None:
        return answer({"error": "No such read for this helper."}, 404)
    data = small_json(request) or {}
    helper.hand_back(read, f"Handed back by the helper: {str(data.get('note') or 'no reason given')[:200]}")
    return answer({"ok": True})
