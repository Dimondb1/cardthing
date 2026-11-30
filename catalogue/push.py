"""
Push notifications for alerts: the same news an alert's email brings, on a phone or computer whose owner turned them
on. The owner, 30 Nov 2026, trying the Android app: "could it send push notifications for all alerts?", and of the
two ways offered he chose email and push together.

Alerts are kept by email address as before (catalogue/alerts.py, drop_alerts.py, search_alerts.py): nothing about
them changes, and an alert still needs its confirmation link. A page such a link opens, and the Your alerts page,
offer "Notify this device too". The browser then gives the site a notification address for that device (a push
subscription: an address at the browser maker's push service and two keys), kept here as a PushDevice beside the
email address whose alerts it hears. Only a page opened from a link emailed to that address can add one: the page
carries a signed, short-lived token naming it (link_token), so nobody hears a stranger's alerts.

When an alert's email has gone, alert() sends the same subject and link to that address's devices. A device is
forgotten when its owner turns notifications off, when the push service says the address no longer works, after
FAILURES sends in a row have failed, and when its email address has no alert left (forget_idle, run with the alert
emails). A device the browser still holds is added again by itself the next time a confirmation page is opened, so
turning them on is done once.

How it is sent (Web Push, RFC 8030): the message is encrypted to the device's keys so only that browser can read it
(RFC 8291, "aes128gcm"), and signed as RipRaptor's with the site's own key (VAPID, RFC 8292). That key is worked out
from Django's SECRET_KEY (vapid_key), so nothing is set up or stored for it; the browser is given its public half
when it subscribes. Changing SECRET_KEY changes the key, and devices then need turning on again.

The address to send to comes from a visitor's browser, so it is only ever one at a push service the site knows
(SERVICES), over https: the server never calls an address a stranger chose.
"""

import base64
import json
import logging
import os
import struct
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from django.conf import settings
from django.core import signing
from django.utils import timezone

logger = logging.getLogger(__name__)

# The push services of the browsers that have Web Push: Chrome and the Android app (Google), Firefox (Mozilla), Edge
# (Microsoft) and Safari (Apple). A notification address anywhere else is refused.
SERVICES = ("fcm.googleapis.com", ".push.services.mozilla.com", ".notify.windows.com", ".push.apple.com")
LINK_SALT = "ripraptor.push.link"
LINK_SECONDS = 60 * 60          # a page's token to add a device: an hour from when the page was made
DEVICES_PER_EMAIL = 5           # devices one email address's alerts reach; the oldest gives way to a sixth
FAILURES = 5                    # sends in a row that may fail before a device is forgotten
TTL = 24 * 60 * 60              # the push service keeps a message this long for a phone that is off
TIMEOUT = 8
MOST_BYTES = 3000               # a message's JSON; the services take about 4,000 once encrypted
VAPID_HOURS = 12
ENDPOINT_MOST = 600


class Refused(Exception):
    """A device that cannot be added: what it sent is not a notification address the site sends to."""


def ready():
    """Whether this server can send a push: the encryption library (cryptography, in requirements.txt) is installed.
    Where it is not, no page offers notifications and alerts go by email alone."""
    from importlib.util import find_spec

    return find_spec("cryptography") is not None


# Keys and tokens ---------------------------------------------------------------------------------------------------

def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text):
    text = (text or "").strip()
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def vapid_key():
    """The site's own key for signing its pushes (P-256), worked out from SECRET_KEY: the same every time, with
    nothing stored and nothing for the owner to set up."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    seed = HKDF(algorithm=hashes.SHA256(), length=40, salt=b"ripraptor.push.vapid", info=b"v1").derive(
        settings.SECRET_KEY.encode())
    order = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551   # of the curve P-256
    return ec.derive_private_key(int.from_bytes(seed, "big") % (order - 1) + 1, ec.SECP256R1())


def point(public_key):
    """A public key as browsers write one: the 65 bytes of its uncompressed point."""
    from cryptography.hazmat.primitives import serialization

    return public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def public_key():
    """The public half of the site's key, as the browser's subscribe() takes it (applicationServerKey)."""
    return b64(point(vapid_key().public_key()))


def link_token(email):
    """A token for a page opened from a link emailed to ``email``: with it the page may add its device to that
    address's alerts for LINK_SECONDS."""
    return signing.dumps(email.strip().lower(), salt=LINK_SALT)


def link_email(token):
    try:
        return signing.loads(token or "", salt=LINK_SALT, max_age=LINK_SECONDS)
    except signing.BadSignature:
        return None


# Devices -----------------------------------------------------------------------------------------------------------

def service_of(endpoint):
    """The push service's host for a notification address the site may send to, or "" for any other address."""
    try:
        parts = urlsplit(endpoint or "")
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return ""
    if parts.scheme != "https" or port not in (None, 443) or parts.username or len(endpoint) > ENDPOINT_MOST:
        return ""
    known = any(host == service or (service.startswith(".") and host.endswith(service)) for service in SERVICES)
    return host if known else ""


def add(email, endpoint, p256dh, auth):
    """Keep a device for ``email``'s alerts, or move one already kept to this address. Raises Refused for anything
    that is not a notification address at a push service the site knows, with keys of the right size."""
    from .models import PushDevice

    email = (email or "").strip().lower()
    if not email or not service_of(endpoint):
        raise Refused("not a notification address the site sends to")
    try:
        key, secret = unb64(p256dh), unb64(auth)
    except (ValueError, TypeError) as exc:
        raise Refused("keys that do not read") from exc
    if len(key) != 65 or key[:1] != b"\x04" or len(secret) != 16:
        raise Refused("keys of the wrong size")
    device, _ = PushDevice.objects.update_or_create(
        endpoint=endpoint, defaults={"email": email, "p256dh": b64(key), "auth": b64(secret), "failures": 0})
    extra = list(PushDevice.objects.filter(email=email).order_by("-created_at", "-pk")
                 .values_list("pk", flat=True)[DEVICES_PER_EMAIL:])
    if extra:
        PushDevice.objects.filter(pk__in=extra).delete()
    return device


def remove(endpoint):
    """Forget a device, when its owner turns notifications off. Knowing its address is the proof it is theirs."""
    from .models import PushDevice

    return PushDevice.objects.filter(endpoint=endpoint or "").delete()[0]


def forget_idle():
    """Forget every device whose email address has no alert left of any kind: it is kept for alerts and nothing
    else. Three queries. Returns how many went."""
    from .models import DropAlert, PushDevice, SearchAlert, StockAlert

    waiting = set()
    for model in (StockAlert, DropAlert, SearchAlert):
        waiting.update(model.objects.order_by().values_list("email", flat=True).distinct())
    idle = [pk for pk, email in PushDevice.objects.values_list("pk", "email") if email not in waiting]
    return PushDevice.objects.filter(pk__in=idle).delete()[0] if idle else 0


# Sending -----------------------------------------------------------------------------------------------------------

def encrypt(message, p256dh, auth, salt=None, sender=None):
    """``message`` (bytes) encrypted for a device's keys as RFC 8291 lays down ("aes128gcm"), ready to POST. ``salt``
    and ``sender`` are a fresh salt and key each time; the tests give the ones from the RFC's own example."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    def derive(secret, salt, info, length):
        return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)

    salt = salt or os.urandom(16)
    sender = sender or ec.generate_private_key(ec.SECP256R1())
    ours = point(sender.public_key())
    shared = sender.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), p256dh))
    keying = derive(shared, auth, b"WebPush: info\x00" + p256dh + ours, 32)
    key = derive(keying, salt, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = derive(keying, salt, b"Content-Encoding: nonce\x00", 12)
    # One record, the last: its end is marked with a 2, and nothing pads it.
    sealed = AESGCM(key).encrypt(nonce, message + b"\x02", None)
    return salt + struct.pack(">I", 4096) + bytes([len(ours)]) + ours + sealed


def signed_as_ours(endpoint, now=None):
    """The Authorization header that says a push is RipRaptor's (VAPID, RFC 8292): a short token naming the push
    service, signed with the site's key."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    parts = urlsplit(endpoint)
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(now or time.time()) + VAPID_HOURS * 3600,
              "sub": settings.RIPRAPTOR_SITE_URL}
    unsigned = (b64(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode()) + "."
                + b64(json.dumps(claims, separators=(",", ":")).encode()))
    key = vapid_key()
    r, s = decode_dss_signature(key.sign(unsigned.encode(), ec.ECDSA(hashes.SHA256())))
    token = unsigned + "." + b64(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={token}, k={b64(point(key.public_key()))}"


def post(endpoint, body, opener=None):
    """POST one encrypted push to its service. Returns the HTTP status (0 when the service could not be reached)."""
    request = urllib.request.Request(endpoint, data=body, method="POST", headers={
        "Authorization": signed_as_ours(endpoint), "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream", "TTL": str(TTL), "Urgency": "normal",
    })
    try:
        with (opener or urllib.request.urlopen)(request, timeout=TIMEOUT) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (urllib.error.URLError, OSError, ValueError):
        return 0


def message(title, url, body=""):
    """What the device is sent, as the service worker reads it (web/sw.js): JSON, cut to fit a push."""
    made = {"title": title[:120], "body": body[:240], "url": url}
    raw = json.dumps(made, ensure_ascii=False, separators=(",", ":")).encode()
    if len(raw) > MOST_BYTES:
        made["body"] = ""
        raw = json.dumps(made, ensure_ascii=False, separators=(",", ":")).encode()
    return raw


def tagged(url):
    """``url`` marked as opened from a notification, so the visits they bring can be counted."""
    if "utm_source=" in url:
        return url
    head, hash_mark, fragment = url.partition("#")
    joiner = "&" if "?" in head else "?"
    return f"{head}{joiner}utm_source=push&utm_medium=notification&utm_campaign=alert{hash_mark}{fragment}"


def alert(email, title, url, body="", opener=None):
    """Send an alert's news to every device kept for ``email``. Called once its email has gone, so an alert is never
    pushed that was not emailed. Never raises: a push that fails must not stop the alerts. Returns how many went."""
    from .models import PushDevice

    try:
        devices = list(PushDevice.objects.filter(email=(email or "").strip().lower()))
        if not devices:
            return 0
        raw = message(title, tagged(url), body)
        sent, now = 0, timezone.now()
        for device in devices:
            if not service_of(device.endpoint):
                device.delete()
                continue
            status = post(device.endpoint, encrypt(raw, unb64(device.p256dh), unb64(device.auth)), opener)
            if 200 <= status < 300:
                sent += 1
                PushDevice.objects.filter(pk=device.pk).update(last_sent_at=now, failures=0)
            elif status in (404, 410) or device.failures + 1 >= FAILURES:
                # The service says the address is gone, or it has failed too often: forgotten.
                device.delete()
            else:
                PushDevice.objects.filter(pk=device.pk).update(failures=device.failures + 1)
        return sent
    except Exception:   # noqa: BLE001: an alert's email has gone; nothing here may undo that
        logger.exception("Push for an alert failed")
        return 0
