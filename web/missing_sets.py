"""
Admin, Missing sets: the sets the site lacks for its Japanese, Chinese, Korean and other Asian products, each with a
set name offered from the names shops use and how many products it would file, to check, change and add
(catalogue/missing_sets.py). Staff only, never for editors.

The owner, 14 Dec 2026, of a Catalogue quality log with about 780 such products under no set: "why dont we get this
number down?", then chose to add the missing sets from the codes and names shops use, seeing the list first.
"""

from django.contrib import admin, messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from catalogue import missing_sets
from guides.access import not_for_editors


@staff_member_required
@not_for_editors
@require_http_methods(["GET", "POST"])
def missing_sets_page(request):
    found = missing_sets.missing()
    if request.method == "POST":
        by_key = {group.key: group for group in found if group.can_add}
        added = filed = 0
        for key in request.POST.getlist("add"):
            group = by_key.get(key)
            if group is None:
                continue   # filed meanwhile, or no longer missing
            try:
                made, count = missing_sets.add(group, request.POST.get(f"name-{key}", group.name))
            except ValueError as exc:
                messages.error(request, f"{group.shown_code}: {exc}")
                continue
            added += 1
            filed += count
            messages.success(request, f"{made.name} ({made.code}): {count} product{'' if count == 1 else 's'} filed.")
        if added:
            messages.info(request, f"Added {added} set{'' if added == 1 else 's'}, {filed} products filed under them.")
        return redirect("missing_sets")
    response = render(request, "admin/missing_sets.html", {
        **admin.site.each_context(request), "title": "Missing sets", "found": found,
        "addable": sum(1 for group in found if group.can_add),
        "products": sum(len(group.products) for group in found if group.can_add),
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
