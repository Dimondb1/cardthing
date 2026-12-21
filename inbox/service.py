"""
Message us: visitors write, the owner reads and replies in Django Admin.

New messages reach the owner through catalogue/notify.py: an email to their
own address through ZeptoMail (RIPRAPTOR_INBOX_NOTIFY_EMAIL) and, if set, a
phone push through ntfy (RIPRAPTOR_NTFY_TOPIC). The push carries no name and
no message text, only a link to admin, because ntfy.sh topics are public to
anyone who guesses the name. Either can be left blank.
"""

from datetime import timedelta

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from catalogue import mail, notify

from .models import Conversation, Correction, Message

KEEP_DAYS = 183
MAX_LENGTH = 3000
PER_THREAD_PER_HOUR = 6
NEW_THREADS_PER_HOUR = 40


class Refused(Exception):
    """Too many messages for now."""


def purge(now=None):
    now = now or timezone.now()
    Conversation.objects.filter(last_message_at__lt=now - timedelta(days=KEEP_DAYS)).delete()


def start(body, name="", email="", now=None):
    now = now or timezone.now()
    purge(now)
    if Conversation.objects.filter(created_at__gte=now - timedelta(hours=1)).count() >= NEW_THREADS_PER_HOUR:
        raise Refused
    conversation = Conversation.objects.create(name=name.strip()[:80], email=email.strip().lower(), created_at=now, last_message_at=now)
    message = Message.objects.create(conversation=conversation, body=body.strip()[:MAX_LENGTH], created_at=now)
    tell_owner(conversation, message)
    return conversation


def add(conversation, body, now=None):
    now = now or timezone.now()
    recent = conversation.messages.filter(from_visitor=True, created_at__gte=now - timedelta(hours=1)).count()
    if conversation.closed or recent >= PER_THREAD_PER_HOUR:
        raise Refused
    message = Message.objects.create(conversation=conversation, body=body.strip()[:MAX_LENGTH], created_at=now)
    Conversation.objects.filter(pk=conversation.pk).update(last_message_at=now, unread=True)
    tell_owner(conversation, message)
    return message


def reply(conversation, body, now=None):
    """Store the owner's reply and email the visitor if they left an address. Returns True when emailed."""
    now = now or timezone.now()
    Message.objects.create(conversation=conversation, from_visitor=False, body=body.strip()[:MAX_LENGTH], created_at=now)
    Conversation.objects.filter(pk=conversation.pk).update(last_message_at=now, unread=False)
    if not (conversation.email and mail.enabled()):
        return False
    from catalogue.alerts import render_mail

    thread_url = settings.RIPRAPTOR_SITE_URL + conversation.get_absolute_url()
    subject = f"{settings.RIPRAPTOR_SITE_NAME} replied to your message"
    text, html = render_mail("contact_reply", {
        "subject": subject, "preheader": body.strip()[:90], "reply": body.strip(),
        "thread_url": thread_url, "stop_url": thread_url + "?forget=1",
    })
    mail.send(conversation.email, subject, text, html, unsubscribe=thread_url + "?forget=1")
    return True


def tell_owner(conversation, message, opener=None):
    """Best effort: a failed notification never loses the message, which is already saved.

    Every message is sent, not once a day: the push names no one and carries no words (catalogue/notify.py).
    """
    who = conversation.name or "A visitor"
    notify.owner(
        f"New message from {who}", f"New {settings.RIPRAPTOR_SITE_NAME} message",
        reverse("admin:inbox_conversation_change", args=[conversation.pk]),
        detail=f"{who} wrote:\n\n{message.body}", once_a_day=False, link_label="Read and reply",
        tags="speech_balloon", opener=opener,
    )


# Listing reports: the Report link beside each shop's offer on a product page (web/views.py report_listing). Each
# is a message in this inbox, named REPORT_NAME, with no name or email asked for. Its reasons in the owner's words;
# the visitor reads them from the registry (product.report.reason.*).
REPORT_NAME = "Listing report"
REPORT_REASONS = {
    "product": "A different product",
    "language": "Another language",
    "quantity": "Wrong quantity or box size",
    "price": "Wrong price",
    "stock": "Wrong stock status",
    "condition": "Not sealed or not new",
    "details": "Wrong name, picture or details",
    "other": "Something else",
}
REPORT_NOTE_LENGTH = 500
REPORTS_PER_HOUR = 20   # under NEW_THREADS_PER_HOUR, so a flood of reports never fills Message us for the hour
REPORTS_PER_ADDRESS = 6   # and what one internet address may send in an hour, so no one person can use them all


def report(listing, reason, note="", now=None, product=None, ip=""):
    """File a visitor's report of a wrong listing, or with no listing of ``product``'s page itself, for the owner to
    check: a message in Admin, and a row on Reports and corrections, where what was done about it is written down
    (inbox.models.Correction). The same report again within the hour adds nothing. Raises Refused past
    REPORTS_PER_HOUR for the site or REPORTS_PER_ADDRESS for the sender (``ip``, counted under a one-way hash). Nothing
    on the site changes: one unchecked report never hides a shop's price."""
    from catalogue.drop_alerts import counted

    now = now or timezone.now()
    product = listing.product if listing is not None else product
    about = f"listing {listing.pk}" if listing is not None else f"page {product.pk}"
    first_line = f"{REPORT_NAME}: {REPORT_REASONS[reason]} ({about})"
    hour = now - timedelta(hours=1)
    if Message.objects.filter(created_at__gte=hour, body__startswith=first_line + "\n").exists():
        return None
    if ip and counted("report", ip, 3600) > REPORTS_PER_ADDRESS:
        raise Refused
    if Conversation.objects.filter(name=REPORT_NAME, created_at__gte=hour).count() >= REPORTS_PER_HOUR:
        raise Refused
    site, note, shown = settings.RIPRAPTOR_SITE_URL, note.strip()[:REPORT_NOTE_LENGTH], ""
    lines = [first_line, f"Product: {product.name} {site}{product.get_absolute_url()}"]
    if listing is not None:
        price = (f"£{listing.delivered_price:.2f} delivered" if listing.delivery_known
                 else f"£{listing.price:.2f} plus delivery")
        shown = f"{price}, {listing.get_availability_display().lower()}, checked {listing.last_checked:%d %b %H:%M}"
        lines += [f"Shop: {listing.retailer.name} {listing.url}", f"Shown: {shown}",
                  f"Admin: {site}{reverse('admin:catalogue_listing_change', args=[listing.pk])}"]
    else:
        lines += ["About the page itself, not one shop",
                  f"Admin: {site}{reverse('admin:catalogue_product_change', args=[product.pk])}"]
    row = Correction.objects.create(
        kind=Correction.Kind.LISTING if listing is not None else Correction.Kind.PAGE, reason=reason, product=product,
        listing=listing, retailer=listing.retailer if listing is not None else None, shown=shown[:300], message=note,
        created_at=now)
    lines += [f"Write down what you did: {site}{reverse('admin:inbox_correction_change', args=[row.pk])}",
              f"Note: {note or 'none'}"]
    return start("\n".join(lines), name=REPORT_NAME, now=now)


GUIDE_NAME = "Guide feedback"
GUIDE_NOTES_PER_HOUR = 20
GUIDE_NOTE_LENGTH = 600


def guide_note(guide, useful, note, now=None):
    """File what a reader wrote under a guide's "Was this useful?" as a message, for the owner and marketing to
    read in Admin. The same words for the same guide within the hour add nothing. Raises Refused past
    GUIDE_NOTES_PER_HOUR. No name or email is asked for."""
    now = now or timezone.now()
    note = " ".join(note.split())[:GUIDE_NOTE_LENGTH]
    first_line = f"{GUIDE_NAME}: {guide.title} ({'useful' if useful else 'not useful'})"
    hour = now - timedelta(hours=1)
    body = "\n".join([first_line, f"Guide: {settings.RIPRAPTOR_SITE_URL}{guide.get_absolute_url()}", f"Note: {note}"])
    if Message.objects.filter(created_at__gte=hour, body=body).exists():
        return None
    if Conversation.objects.filter(name=GUIDE_NAME, created_at__gte=hour).count() >= GUIDE_NOTES_PER_HOUR:
        raise Refused
    return start(body, name=GUIDE_NAME, now=now)


def forget_email(conversation):
    Conversation.objects.filter(pk=conversation.pk).update(email="")


def unread_count():
    return Conversation.objects.filter(unread=True).count()
