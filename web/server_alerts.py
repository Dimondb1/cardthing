"""
Admin, Server alerts (catalogue/server_alerts.py): every alert about the server, the website and the shop reading on
one page, each with what the last check found, its threshold, how long it waits and an Email me switch, all saved at
once. Check now looks again without emailing; Send a test email shows where the alerts go. The owner, 7 Dec 2026: "I
want all stuff about the functionality and the online ... statuses of the server in one manageable area".
"""

from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from catalogue import mail, server_alerts
from guides.access import not_for_editors

PERCENT_MOST = 100


def save(post):
    """Save the page's settings. Returns the problems, each a line to show."""
    problems = []
    rows = server_alerts.rows()
    for alert in server_alerts.ALERTS:
        row = rows[alert.key]
        row.email = f"{alert.key}-email" in post
        for field, label in (("threshold", alert.unit), ("minutes", "minutes")):
            if field == "minutes" and alert.minutes is None:
                continue
            typed = (post.get(f"{alert.key}-{field}") or "").strip()
            try:
                value = int(typed)
            except ValueError:
                problems.append(f"{alert.name}: type a whole number of {label}.")
                continue
            if value < 1 or (field == "threshold" and alert.unit == "%" and value > PERCENT_MOST):
                problems.append(f"{alert.name}: {value} is not a usable number of {label}.")
                continue
            setattr(row, field, value)
        row.save(update_fields=["email", "threshold", "minutes"])
    return problems


@staff_member_required
@not_for_editors
@require_http_methods(["GET", "POST"])
def alerts_page(request):
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "check":
            server_alerts.run(tell=False)
            messages.success(request, "Checked just now. Nothing was emailed: the five-minute check does that.")
        elif action == "test":
            if server_alerts.test_email():
                messages.success(request, "A test email has gone. If it is not there in a few minutes, look in spam.")
            else:
                messages.error(request, "The test email could not be sent. The address or the email service is "
                                        "not set up on the server.")
        else:
            problems = save(request.POST)
            for problem in problems:
                messages.error(request, problem)
            messages.success(request, "Saved. The next check, within five minutes, uses them.")
        return redirect(reverse("server_alerts"))
    rows = server_alerts.rows()
    sections = []
    for key, title in server_alerts.SECTIONS:
        items = [{"alert": alert, "row": rows[alert.key], "what": server_alerts.described(alert, rows[alert.key])}
                 for alert in server_alerts.ALERTS if alert.section == key]
        sections.append({"title": title, "items": items})
    checked = max((row.checked_at for row in rows.values() if row.checked_at), default=None)
    wrong = [item for section in sections for item in section["items"]
             if item["row"].state == server_alerts.PROBLEM]
    response = render(request, "admin/server_alerts.html", {
        **admin.site.each_context(request),
        "title": "Server alerts",
        "sections": sections,
        "wrong": wrong,
        "checked": checked,
        "address": settings.RIPRAPTOR_INBOX_NOTIFY_EMAIL,
        "can_email": bool(settings.RIPRAPTOR_INBOX_NOTIFY_EMAIL) and mail.enabled(),
        "switched_off": not settings.RIPRAPTOR_CRAWL_PUSHES,
        "push": bool(settings.RIPRAPTOR_NTFY_TOPIC),
    })
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
