"""
Admin, Release schedule: the owner's calendar of drops (catalogue/schedule.py), with whether the shop is ready for
each. Staff only, never for editors.

The owner, 16 Dec 2026: "add these drops to our calendar so we ensure the shop is ready to sync and display them. It
needs to be able to do this dynamically as we add to the schedule". So the page takes the schedule as a file, as often
as it grows, shows every line by its day with what the site has for it, and lets a line be kept off the site, let on
again, or taken off. Each line goes on the site by itself VISIBLE_DAYS before its day, with its products (the owner,
17 Dec 2026). The calendar downloads as the same kind of file, to add to and upload again.
"""

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from catalogue import schedule
from catalogue.models import ScheduledRelease
from catalogue.schedule import today_of
from guides.access import not_for_editors

SOON_DAYS = 14


def counted(counts):
    """An upload's counts as a sentence: "3 added, 2 changed, 31 the same"."""
    parts = [f"{counts[word]} {word}" for word in ("added", "changed", "the same", "left out") if counts.get(word)]
    return ", ".join(parts) or "nothing to change"


def radar_words(counts):
    """What an upload put on the site, by the release radar and by the lines whose window is open (schedule.bring_on),
    in plain words, or ""."""
    said = []
    for keys, words in ((("radar: sets linked", "on the site: sets added"), "set{s} added to the site"),
                        (("radar: dates written", "on the site: sets dated"), "release day{s} written"),
                        (("on the site: products added",), "product{s} added"),
                        (("radar: products filed", "on the site: products filed", "on the site: products moved to their set"),
                         "product{s} filed under their set"),
                        (("radar: dates to confirm",), "day{s} that differ from the site's, under Things to check")):
        number = sum(counts.get(key, 0) for key in keys)
        if number:
            said.append(f"{number} " + words.format(s="" if number == 1 else "s"))
    return ", ".join(said)


@staff_member_required
@not_for_editors
@require_http_methods(["GET", "POST"])
def schedule_page(request):
    if request.method == "GET" and request.GET.get("download") == "1":
        response = HttpResponse(schedule.export(), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="ripraptor-release-schedule.csv"'
        response["Cache-Control"] = "private, no-store"
        return response
    if request.method == "POST":
        action = request.POST.get("action", "")
        if action == "upload":
            upload(request)
        elif action in ("hide", "show", "remove"):
            row = ScheduledRelease.objects.filter(pk=request.POST.get("pk") or 0).select_related("game").first()
            if row is None:
                messages.warning(request, "That line is no longer on the schedule.")
            elif action == "remove":
                name = row.name
                schedule.remove(row)
                messages.success(request, f"{name} was taken off the schedule. A set already on the site stays.")
            elif action == "hide":
                schedule.set_visibility(row, ScheduledRelease.Visibility.HIDDEN)
                messages.success(request, f"{row.name} is kept off the site. What is on the site already stays until "
                                          "you change the set.")
            else:
                schedule.set_visibility(row, ScheduledRelease.Visibility.ADMIN)
                opens = schedule.on_site_from(row)
                messages.success(request, f"{row.name} goes on the site by itself on {opens:%-d %b %Y}."
                                 if opens and opens > today_of() else f"{row.name} is on the site.")
        return redirect("release_schedule")
    today = schedule.today_of()
    rows = schedule.describe(list(ScheduledRelease.objects.select_related("game")), today)
    dated = sorted((row for row in rows if schedule.first_day(row)), key=lambda row: (schedule.first_day(row), row.name))
    groups = [
        ("Next two weeks", [row for row in dated if 0 <= row.days_to_go <= SOON_DAYS]),
        ("Later", [row for row in dated if row.days_to_go > SOON_DAYS]),
        ("No day yet", sorted((row for row in rows if not schedule.first_day(row)), key=lambda row: (row.game.name, row.name))),
        ("Out already", [row for row in reversed(dated) if row.days_to_go < 0]),
    ]
    response = render(request, "admin/release_schedule.html", {
        **admin.site.each_context(request), "title": "Release schedule",
        "groups": [(title, found) for title, found in groups if found], "total": len(rows),
        "ready": sum(1 for row in rows if row.ready == "ready"),
        "public": sum(1 for row in rows if row.visibility == ScheduledRelease.Visibility.PUBLIC),
        "hidden": sum(1 for row in rows if row.visibility == ScheduledRelease.Visibility.HIDDEN),
        "visible_days": schedule.VISIBLE_DAYS,
        "columns": ", ".join(schedule.COLUMNS), "before": schedule.heat.DROP_BEFORE, "after": schedule.heat.DROP_AFTER,
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def upload(request):
    sent = request.FILES.get("file")
    if sent is None:
        messages.error(request, "Choose the schedule file first, then press Upload.")
        return
    if sent.size > schedule.MAX_BYTES:
        messages.error(request, "That file is too big to be a schedule (over half a megabyte). Nothing was changed.")
        return
    try:
        text = sent.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        messages.error(request, "That file is not text. Save the sheet as CSV (UTF-8) and upload that. Nothing was changed.")
        return
    try:
        counts, problems = schedule.load_text(text)
    except schedule.NotASchedule as error:
        messages.error(request, f"{error} Nothing was changed.")
        return
    messages.success(request, f"Schedule read: {counted(counts)}.")
    did = radar_words(counts)
    if did:
        messages.info(request, f"On the site: {did}.")
    for problem in problems[:20]:
        messages.warning(request, problem)
    if len(problems) > 20:
        messages.warning(request, f"And {len(problems) - 20} more lines with something to fix.")
