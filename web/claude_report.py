"""
The Claude report (/admin/claude/report/): everything about Claude's background work as text to copy, for whoever
reads it to find out why rows wait on Things to check.

The owner, 29 Nov 2026, of 223 doubtful prices and 85 possible duplicate pairs still waiting after Claude settled
305 rows in a day: "Produce a Claude report that I can copy and paste that gives you all the info you need."

It holds how Claude is set, what the last runs did, what it asked and settled in the last day and week, and, for
every row waiting on Things to check, why it is still there: not asked yet, in a batch, asked as often as it may be,
changed since its answer, or answered and left (for the owner, or for Claude's next look) with the rule's own
words. A few rows of each are written out as examples. The lists Claude has no part in (shops with unknown delivery
charges, release sources not answering) close it. Nothing personal: product and shop names, shop titles, prices
and Claude's reasons only. Staff only, never cached or indexed. It never writes and never asks Claude anything.
"""

from collections import Counter, defaultdict
from datetime import datetime, timedelta

from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.db.models import Count, Q
from django.shortcuts import render
from django.utils import timezone

from guides.access import not_for_editors
from web.report import Text, claude_jobs

EXAMPLES = 3          # rows written out for each reason a row waits
TITLE_CHARS = 90      # a name or title is cut to this in an example


def short(value, limit=TITLE_CHARS):
    value = " ".join(str(value or "").split())
    return value if len(value) <= limit else value[:limit - 1] + "…"


def when(value):
    """A run's time as the report writes it: 29 Nov 16:57."""
    try:
        return f"{timezone.localtime(datetime.fromisoformat(value)):%d %b %H:%M}"
    except (TypeError, ValueError):
        return short(value, 16)


def section_of(row):
    """Which Things to check list a judge row belongs to, as the dashboard names it."""
    if row.kind == "offer":
        return "Wrong matches" if row.partner else "Doubtful prices"
    if row.kind == "pair":
        return "Possible duplicate pairs"
    if row.kind == "found":
        return "Found at another shop"
    return "Announced sets"


def describe(row):
    """One row, in a line: what it is about, as the owner would recognise it."""
    if row.kind == "offer" and row.listing is not None:
        listing = row.listing
        product = getattr(listing, "product", None)
        price = f"£{listing.delivered_price}" if listing.delivery_known else f"£{listing.price} + delivery"
        why = f" | flagged: {short(listing.sanity_reason, 60)}" if listing.sanity_reason else ""
        return (f"{short(product.name if product else '')} | {listing.retailer.name}: \"{short(listing.title)}\""
                f" {price}{why}")
    if row.kind == "pair" and row.product is not None and row.other is not None:
        return f"{short(row.product.name)} <> {short(row.other.name)} | {row.certainty or 'no certainty'}"
    if row.kind == "found" and row.shop_product is not None:
        page = row.shop_product
        product = getattr(page, "suggested", None)
        return f"\"{short(page.title)}\" -> {short(product.name if product else '')}"
    if row.release is not None:
        return short(getattr(row.release, "name", row.release))
    return row.key


def said(ask):
    """What Claude answered, in a few words."""
    if ask is None:
        return ""
    differences = ", ".join(ask.differences or [])
    words = f"{ask.verdict or ask.get_outcome_display()}" + (f" ({ask.confidence})" if ask.confidence else "")
    if differences:
        words += f", differs on {differences}"
    if ask.reason:
        words += f": {short(ask.reason, 160)}"
    return words


def why_waiting(row, ctx):
    """(reason, the ask it rests on) for one open row: why it is still on Things to check."""
    from catalogue import judge

    n, seen = ctx["before"].get(row.key, (0, set()))
    if not judge.job_on(row.kind, ctx["jobs"]):
        return "its job is switched off on the Claude page", None
    if (row.key, row.fingerprint) in ctx["owner_said"]:
        return "you answered Claude's question about it as it is now; the row stays with you", None
    if row.key in ctx["in_batch"]:
        return "asked in a batch at Anthropic; acted on when the batch comes back", None
    if n == 0:
        return "not asked yet", None
    if n >= judge.ASK_LIMIT:
        last = ctx["last_any"].get(row.key)
        answer = ctx["last_answer"].get(row.key)
        if answer is None or not judge.own_answer(answer):
            return f"asked {judge.ASK_LIMIT} times with no answer to go on; needs you", last
        partner = judge.as_answer(ctx["last_answer"].get(row.partner))
        action, why = judge.ruling(row, {**judge.as_answer(answer), "careful": True},
                                   {**partner, "careful": True} if partner else None)
        action = {"merge": "held", "link": "refuse"}.get(action, action)
        if action is None:
            return f"asked {judge.ASK_LIMIT} times; needs you: {why}", answer
        if not ctx["may_act"]:
            return f"asked {judge.ASK_LIMIT} times; takes the safe choice ({action}) once Let Claude act is on", answer
        return f"asked {judge.ASK_LIMIT} times; takes the safe choice ({action}) at Claude's next run", answer
    if row.fingerprint not in seen:
        return "changed since Claude last looked; asked again at its next run", ctx["last_any"].get(row.key)
    ask = ctx["latest"].get(row.key)
    if ask is None:
        last = ctx["last_any"].get(row.key)
        ended = last.get_outcome_display().lower() if last is not None else "without an answer"
        return f"Claude's last ask ended {ended}; not asked again until the row changes", last
    if not ctx["may_act"]:
        return "answered; a suggestion only, as Let Claude act is off", ask
    why, yours = judge.left_reason(row, ask, ctx["latest"].get(row.partner), row.key in ctx["answered"])
    return (f"needs you: {why}" if yours else f"waits for Claude: {why}"), ask


def backlog(now):
    """{section: Counter(reason)}, {(section, reason): [example lines]}, and what Claude cannot see: the open rows
    as the judge sees them, each with why it waits."""
    from catalogue import judge
    from catalogue.models import ClaudeAsk

    rows = judge.open_rows(now)
    keys = {row.key for row in rows}
    last_any = {}
    for ask in ClaudeAsk.objects.filter(row_key__in=list(keys)).exclude(outcome=ClaudeAsk.Outcome.ERROR).order_by("pk"):
        last_any[ask.row_key] = ask
    state = judge.ClaudeJudge.current()
    ctx = {
        "before": judge.asked_before(),
        # Claude's answer about each row exactly as it is now, and its latest whatever the row was then.
        "latest": judge.answers_for(rows),
        "last_answer": judge.latest_answers(keys | {row.partner for row in rows if row.partner}),
        "last_any": last_any,
        "jobs": judge.job_settings(),
        "owner_said": judge.owner_saw(),
        "in_batch": set(ClaudeAsk.objects.filter(row_key__in=list(keys), outcome=ClaudeAsk.Outcome.SENT)
                        .exclude(batch_id="").values_list("row_key", flat=True)),
        "may_act": state.may_act,
        "answered": judge.answered_before(rows) if state.may_act else set(),
    }
    counts, examples, certainty = defaultdict(Counter), defaultdict(list), defaultdict(Counter)
    for row in rows:
        section = section_of(row)
        reason, ask = why_waiting(row, ctx)
        counts[section][reason] += 1
        if row.kind == "pair":
            certainty[row.certainty or "none"][reason] += 1
        if len(examples[(section, reason)]) < EXAMPLES:
            line = describe(row)
            if ask is not None:
                line += f"\n    Claude: {said(ask)}"
            examples[(section, reason)].append(line)
    return counts, examples, certainty, len(rows)


def unseen_doubtful(now):
    """Doubtful prices on the dashboard that Claude is never given (judge.open_rows leaves them out), by why."""
    from catalogue import autopilot, checks, judge

    answered = autopilot.answered_listings()
    why = Counter()
    for listing in checks.doubtful_prices(now, limit=judge.OPEN_ROWS):
        if not listing.title:
            why["no shop title"] += 1
        elif listing.pk in answered:
            why["answered before (you or Claude, an undone answer included)"] += 1
        elif listing.trusted_price is not None:
            why["a price you counted"] += 1
    return why


def build(now):
    from catalogue import autopilot, checks, judge
    from catalogue.models import ClaudeAsk

    out = Text()
    local = timezone.localtime(now)
    out.say(f"RipRaptor Claude report, {local:%d %b %Y %H:%M}")

    state = judge.ClaudeJudge.current()
    out.heading("Settings")
    out.fact("Claude", "on" if state.enabled else "off")
    out.fact("Let Claude act", f"on since {timezone.localtime(state.acting_since):%d %b %H:%M}"
             if state.may_act and state.acting_since else "on" if state.may_act else "off (suggests only)")
    out.fact("Sort everything", "on" if state.sort_all else "off")
    out.fact("Model, effort", f"{state.model}, {state.effort}")
    out.fact("Spent this month", f"{judge.dollars(judge.spent_this_month(now))} of "
             f"{judge.dollars(judge.monthly_limit_micros(state))}")
    out.fact("Free autopilot", "on" if autopilot.enabled() else "off")
    out.fact("Key", "saved" if judge.key() else "none")
    if state.problem:
        out.fact("Problem", f"{state.problem} at {timezone.localtime(state.problem_at):%d %b %H:%M}"
                 if state.problem_at else state.problem)
    if state.running_since:
        out.fact("Running since", f"{timezone.localtime(state.running_since):%d %b %H:%M}")
    out.fact("Last run", f"{timezone.localtime(state.last_run_at):%d %b %H:%M} {state.last_run_note}".strip()
             if state.last_run_at else "never")
    out.fact("Can a run start now", judge.due(state, now) or "yes")
    out.fact("Batches waiting at Anthropic", len(judge.pending_batch_ids()))
    out.fact("Limits", f"{judge.ROWS_PER_RUN} rows a run one by one, {judge.BATCH_ROWS} in a batch, "
             f"${judge.RUN_BUDGET_USD} a run, {judge.HIDES_PER_RUN} prices hidden a run, asked at most "
             f"{judge.ASK_LIMIT} times a row, a run every {int(judge.RUN_EVERY.total_seconds() // 60)} minutes")

    out.sub("Jobs this month")
    out.table([("Job", "title", "<"), ("On", "on", "<"), ("Asked", "asked", ">"), ("Spent", "spent", ">"),
               ("Own limit", "cap", ">")], claude_jobs(now))

    out.heading("Last runs")
    out.table([("At", "at", "<"), ("Asked", "asked", ">"), ("Sorted", "sorted", ">"), ("Suggested", "suggested", ">"),
               ("Left", "left", ">"), ("Spent", "spent", ">"), ("Note", "note", "<")],
              [{**run, "at": when(run.get("at")), "spent": judge.dollars(run.get("spent") or 0)}
               for run in (state.runs or [])], empty="No runs recorded.")

    out.heading("Asked and settled")
    for label, since in (("Last 24 hours", now - timedelta(days=1)), ("Last 7 days", now - timedelta(days=7))):
        asks = (ClaudeAsk.objects.filter(asked_at__gte=since).exclude(kind=ClaudeAsk.Kind.ASK).order_by()
                .values("kind", "outcome", "action").annotate(n=Count("pk")))
        out.sub(f"{label}: questions, by what came of them")
        out.table([("Kind", "kind", "<"), ("Outcome", "outcome", "<"), ("Then", "action", "<"), ("Count", "n", ">")],
                  sorted(asks, key=lambda row: (row["kind"], -row["n"])), empty="No questions.")
        acts = (judge.claudes_acts().filter(created_at__gte=since).order_by().values("kind")
                .annotate(n=Count("pk"), undone=Count("pk", filter=Q(undone_at__isnull=False))).order_by("-n"))
        out.sub(f"{label}: rows Claude settled itself")
        out.table([("What it did", "kind", "<"), ("Count", "n", ">"), ("Undone since", "undone", ">")], list(acts),
                  empty="None.")

    counts, examples, certainty, total = backlog(now)
    waiting = checks.waiting_counts(now)
    duplicates = checks.duplicate_counts(now)
    out.heading("Why rows wait")
    out.prose(f"Rows Claude can be asked about now: {total}. On the dashboard: doubtful prices {waiting['doubtful']}, "
              f"wrong matches {waiting['wrong']}, possible duplicate pairs {duplicates['pairs']}, found at another "
              f"shop {waiting['found']}, announced sets {waiting['releases']}.")
    unseen = unseen_doubtful(now)
    if unseen:
        out.say("Doubtful prices Claude is never given: "
                + ", ".join(f"{reason} {n}" for reason, n in unseen.most_common()))
    for section in ("Doubtful prices", "Wrong matches", "Possible duplicate pairs", "Found at another shop",
                    "Announced sets"):
        reasons = counts.get(section)
        if not reasons:
            continue
        out.sub(f"{section}: {sum(reasons.values())}")
        for reason, n in reasons.most_common():
            out.say(f"{n:>5}  {reason}")
        if section == "Possible duplicate pairs":
            out.say("By certainty:")
            for level, by_reason in sorted(certainty.items()):
                out.say(f"  {level}: " + "; ".join(f"{reason} {n}" for reason, n in by_reason.most_common()))
        out.say("Examples:")
        for reason, _n in reasons.most_common():
            for line in examples[(section, reason)]:
                out.say(f"- [{short(reason, 50)}] {line}")

    out.heading("Lists Claude has no part in")
    shops = checks.unknown_delivery_shops()
    out.sub(f"Shops with unknown delivery charges: {len(shops)}")
    out.table([("Shop", "name", "<"), ("Prices without delivery", "unknown", ">")],
              [{"name": shop.name, "unknown": shop.unknown} for shop in shops], empty="None.")
    sources = checks.stale_release_sources(now)
    out.sub(f"Release sources not answering: {len(sources)}")
    out.table([("Source", "name", "<"), ("Last good read", "ok", "<"), ("Last error", "error", "<")],
              [{"name": row["state"].name,
                "ok": f"{timezone.localtime(row['state'].last_ok_at):%d %b %Y}" if row["state"].last_ok_at else "never",
                "error": short(row["state"].last_error, 70)} for row in sources], empty="None.")
    return str(out)


@staff_member_required
@not_for_editors
def claude_report_page(request):
    """The Claude report in a box to copy (copy-log.js), staff only, never cached or indexed."""
    response = render(request, "admin/claude_report.html", {
        **admin.site.each_context(request), "title": "Claude report", "report": build(timezone.now()),
    })
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response
