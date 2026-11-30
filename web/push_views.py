"""
Turning push notifications for alerts on and off (catalogue/push.py). The owner, 30 Nov 2026: "could it send push
notifications for all alerts?".

A page opened from a link emailed to an address (an alert's confirmation, or Your alerts) shows "Notify this device
too" (web/includes/push_on.html). Pressing it has the browser ask to show notifications and give a notification
address, which push.js posts here with the page's token: push_on keeps the device for that email address's alerts.
Turn off notifications posts the address to push_off, which forgets it. Both are the site's own forms (CSRF checked)
and answer with no content; neither says anything about any address.
"""

from django.http import HttpResponse
from django.views.decorators.http import require_POST

from catalogue import insights, push
from catalogue.drop_alerts import counted

ASKS_PER_ADDRESS_HOUR = 30   # devices one connection may turn on or off in an hour


def box(email):
    """What the Notify this device too box needs for ``email`` (push_on.html), or None when push is not set up on
    this server: the public key the browser subscribes with and the token that lets this page add its device."""
    if not email or not push.ready():
        return None
    return {"key": push.public_key(), "token": push.link_token(email)}


def allowed(request):
    return counted("push", insights.client_ip(request), 3600) <= ASKS_PER_ADDRESS_HOUR


@require_POST
def push_on(request):
    """Keep this device for the alerts of the address the page's token names. 204 when kept; 400 for a token that is
    no longer good or a notification address the site does not send to; 429 for too many from one connection."""
    if not allowed(request):
        return HttpResponse(status=429)
    email = push.link_email(request.POST.get("token", ""))
    if email is None or not push.ready():
        return HttpResponse(status=400)
    try:
        push.add(email, request.POST.get("endpoint", ""), request.POST.get("p256dh", ""), request.POST.get("auth", ""))
    except push.Refused:
        return HttpResponse(status=400)
    response = HttpResponse(status=204)
    response["Cache-Control"] = "no-store"
    return response


@require_POST
def push_off(request):
    """Forget this device. Always 204, whether or not it was kept: its address is all the proof there is."""
    if not allowed(request):
        return HttpResponse(status=429)
    push.remove(request.POST.get("endpoint", ""))
    response = HttpResponse(status=204)
    response["Cache-Control"] = "no-store"
    return response
