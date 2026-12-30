"""One renderer for a run's result, used by both the GitHub PR comment (A2) and the dashboard
summary (A5) so they never drift (M4). Pure functions over a loaded Run — no I/O, no secrets.

Kept deliberately small: a run rolls up to pass/fail/running with a per-case line. The dashboard
already shows full detail; this is the shareable summary, not a third data model.
"""
from __future__ import annotations

from . import config, models


def run_rollup(run: models.Run) -> dict:
    """Aggregate a run's cases into counts + an overall verdict. Pure; no DB access beyond the
    already-loaded relationships."""
    cases = list(run.cases)
    total = len(cases)
    passed = sum(1 for c in cases if c.status == "ok")
    failed = sum(1 for c in cases if c.status == "fail")
    cancelled = sum(1 for c in cases if c.status == "cancelled")
    pending = sum(1 for c in cases if c.status in ("pending", "running"))
    # The single source of truth for "did this run succeed" — repository._run_status (the
    # dashboard's status label) calls this same function rather than keeping its own copy, so
    # the dashboard and PR comment structurally cannot disagree (they did until this fix: a run
    # with some passes, some cancels, and zero fails rolled up to "fail" on the dashboard's old
    # separate logic but "pass" here).
    #   running    - any case still pending/running
    #   incomplete - no cases at all, OR some cases were cancelled (but not all) and none
    #                failed — a partially-cancelled run was never fully evaluated, so it can't
    #                honestly be reported as a full pass
    #   fail       - any case failed
    #   cancelled  - every case was cancelled (nothing was evaluated at all)
    #   pass       - every case that ran passed; nothing cancelled, nothing failed
    if pending:
        overall = "running"
    elif total == 0:
        overall = "incomplete"
    elif failed:
        overall = "fail"
    elif cancelled == total:
        overall = "cancelled"
    elif cancelled:
        overall = "incomplete"
    else:
        overall = "pass"
    return {"total": total, "passed": passed, "failed": failed, "cancelled": cancelled,
            "pending": pending, "overall": overall}


_EMOJI = {"pass": "✅", "fail": "❌", "running": "⏳", "incomplete": "⚪",
          "cancelled": "🚫", "ok": "✅", "skip": "⚪"}


def render_comment(run: models.Run) -> str:
    """Markdown PR comment for a finished run. Named plainly (skill display name, labeled commit)
    so it's self-explanatory to someone with no context on this tool — not internal ids."""
    r = run_rollup(run)
    skill_name = run.skill.name if run.skill else run.skill_id   # e.g. "qimsdk-python-app-builder"
    commit = (run.resolved_sha or "")[:10]
    head = f"{_EMOJI.get(r['overall'], '')} **QIM SDK Skill Evaluator — {r['overall'].upper()}**"
    meta = f"Skill: **{skill_name}** · Commit: `{commit}` · Suite: {run.suite_label}"
    summary = f"{r['passed']}/{r['total']} cases passed"
    if r["failed"]:
        summary += f", {r['failed']} failed"
    lines = [head, "", meta, summary, "", "| Case | Result |", "|---|---|"]
    for c in run.cases:
        label = c.test.title if c.test else c.id
        lines.append(f"| {label} | {_EMOJI.get(c.status, '')} {c.status} |")
    model = f"{run.model} (effort={run.effort})"
    lines += ["", f"<sub>model: {model} · [full run detail]({_dashboard_link(run)})</sub>"]
    return "\n".join(lines)


def _dashboard_link(run: models.Run) -> str:
    base = config.get("DASHBOARD_URL") or "http://127.0.0.1:8000"
    return f"{base.rstrip('/')}/#run/{run.id}"


def render_summary(run: models.Run) -> dict:
    """Structured summary for the dashboard (A5 renders this to HTML/UI). Same source of truth
    as the PR comment."""
    r = run_rollup(run)
    return {
        "run_id": run.id, "skill": run.skill.name if run.skill else run.skill_id,
        "commit": (run.resolved_sha or "")[:10],
        "suite": run.suite_label, "model": run.model, "effort": run.effort,
        "overall": r["overall"], "passed": r["passed"], "failed": r["failed"], "total": r["total"],
        "cases": [{"test": (c.test.title if c.test else c.id), "status": c.status,
                   "verdict": c.verdict} for c in run.cases],
    }
