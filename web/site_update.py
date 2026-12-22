"""
Admin, Update the site: start an update or a restart from a phone, watch how far it has got and download its log. The
owner, 22 Dec 2026, of the server's console: "the console is such a faff", and of this page: "it must also show me the
progress and it should have a restart button there too as well as a log to download".

The site runs as an account that can change nothing root runs, and that stays so. A button makes an empty file in
ASKED; systemd sees it and runs root's own script (deploy/control.sh), which reads nothing the site wrote. The page
reads that script's log: install.sh prints "== Step 4 of 10: Updating the database" as it goes, and the script adds how
it ended. Only the owner (a superuser) sees the page or can press anything.
"""

import re
from datetime import datetime, timedelta
from pathlib import Path

from django.contrib import admin, messages
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from .views import owner_only

ASKED = Path("/run/ripraptor-control")
LOGS = Path("/var/log/ripraptor-update")
LOG_NAMES = ("update", "update-before", "restart")
# A log with no end after this long is a run that died with the server (deploy/ripraptor-control@.service gives up at 90).
GIVE_UP = timedelta(minutes=95)
TAIL = 40                       # lines of the log shown on the page
READ_MOST = 512 * 1024          # bytes read of a log, from its end
LINE = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) (.*)$")
STEP = re.compile(r"^== Step (\d+) of (\d+): (.+)$")
ENDS = {"Finished": "done", "Failed": "failed", "Stopped": "failed"}


def is_set_up():
    """Whether this server has the watchers: an update from the console puts them there."""
    return ASKED.is_dir() and LOGS.is_dir()


def text_of(name):
    try:
        with (LOGS / name).open("rb") as file:
            size = file.seek(0, 2)
            file.seek(max(0, size - READ_MOST))
            return file.read().decode("utf-8", "replace")
    except OSError:
        return ""


def run_of(name, now=None):
    """What a log says of its run: {"state": none, asked, running, done or failed, "step", "steps", "words", "percent",
    "started", "ended", "lines"}."""
    now = now or timezone.now()
    run = {"state": "none", "step": 0, "steps": 0, "words": "", "percent": 0, "started": None, "ended": None, "lines": []}
    for raw in text_of(f"{name}.log").splitlines():
        found = LINE.match(raw)
        if not found:
            continue
        at = datetime.fromisoformat(found[1].replace("Z", "+00:00"))
        said = found[2]
        run["lines"].append(f"{timezone.localtime(at):%H:%M:%S}  {said}")
        if run["started"] is None:
            run.update(started=at, state="running", words="Starting")
        step = STEP.match(said)
        if step:
            run.update(step=int(step[1]), steps=int(step[2]), words=step[3])
        elif said.startswith("== ") and said[3:].split(" ")[0] in ENDS:
            run.update(state=ENDS[said[3:].split(" ")[0]], ended=at)
    if run["state"] == "running" and now - run["started"] > GIVE_UP:
        run["state"] = "failed"
    if run["state"] == "done":
        run["percent"] = 100
    elif run["steps"]:
        run["percent"] = round(100 * (run["step"] - 1) / run["steps"])
    if run["state"] != "running" and (ASKED / name).exists():
        run.update(state="asked", percent=0, words="Waiting for the server to start it", lines=[], started=None, ended=None)
    run["lines"] = run["lines"][-TAIL:]
    return run


def minutes(start, end):
    seconds = max(0, int((end - start).total_seconds()))
    return f"{seconds // 60} min {seconds % 60:02d} s" if seconds >= 60 else f"{seconds} s"


def described(name, now=None):
    """run_of in the words the page shows, as the page and its script both read it."""
    now = now or timezone.now()
    run = run_of(name, now)
    thing = "update" if name == "update" else "restart"
    going = run["state"] in ("asked", "running")
    title = {"none": f"No {thing} from here yet", "asked": f"The {thing} is about to start",
             "running": f"The {thing} is running", "done": f"The last {thing} worked",
             "failed": f"The last {thing} did not finish"}[run["state"]]
    detail = ""
    if run["state"] == "running":
        where = f"Step {run['step']} of {run['steps']}: {run['words']}. " if run["steps"] else "Starting. "
        detail = f"{where}Running for {minutes(run['started'], now)}."
    elif run["state"] == "asked":
        detail = f"{run['words']}."
    elif run["ended"]:
        ended = f"{timezone.localtime(run['ended']):%H:%M on %-d %b %Y}"
        detail = f"{'Finished' if run['state'] == 'done' else 'Stopped'} at {ended}, after {minutes(run['started'], run['ended'])}."
        if run["state"] == "failed" and run["steps"]:
            detail += f" It had reached step {run['step']} of {run['steps']}: {run['words']}."
    elif run["state"] == "failed":
        detail = "It stopped without saying why. The server may have restarted."
    return {"state": run["state"], "going": going, "title": title, "detail": detail, "percent": run["percent"],
            "log": "\n".join(run["lines"])}


def version():
    """{"code", "when", "what"} of the version on the site, as install.sh wrote it, or None."""
    code, _, rest = text_of("version").strip().partition("|")
    when, _, what = rest.partition("|")
    try:
        return {"code": code, "when": datetime.fromisoformat(when), "what": what}
    except ValueError:
        return None


def ask(name):
    """Ask root's script for ``name``. Returns whether it could be asked."""
    try:
        (ASKED / name).touch()
    except OSError:
        return False
    return True


@owner_only
@require_http_methods(["GET", "POST"])
def update_page(request):
    if request.method == "POST":
        name = request.POST.get("action")
        if name not in ("update", "restart"):
            messages.error(request, "Nothing was chosen, so nothing was started.")
        elif any(run_of(each)["state"] in ("asked", "running") for each in ("update", "restart")):
            messages.warning(request, "One is already running, so nothing new was started.")
        elif not is_set_up() or not ask(name):
            messages.error(request, "The server could not be asked. Run the update once from the console.")
        return redirect("site_update")
    runs = {name: described(name) for name in ("update", "restart")}
    response = render(request, "admin/site_update.html", {
        **admin.site.each_context(request),
        "title": "Update the site", "ready": is_set_up(), "version": version(), "runs": runs,
        "going": any(run["going"] for run in runs.values()),
        "logs": [name for name in LOG_NAMES if (LOGS / f"{name}.log").is_file()],
    })
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@owner_only
@require_GET
def update_state(request):
    return JsonResponse({name: described(name) for name in ("update", "restart")})


@owner_only
@require_GET
def update_log(request, name):
    if name not in LOG_NAMES:
        raise Http404
    try:
        file = (LOGS / f"{name}.log").open("rb")
    except OSError:
        raise Http404 from None
    return FileResponse(file, as_attachment=True, filename=f"ripraptor-{name}.txt", content_type="text/plain; charset=utf-8")
