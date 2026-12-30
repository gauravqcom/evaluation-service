"""A2 — backend-owned PR reporting (R7), fully testable under mock (no real runner/PR/GitHub).
A PR-origin run that finishes gets its comment rendered + 'posted' (captured by the mock
reporter). The shared renderer produces the documented format. Workflow YAML is valid."""
import uuid
from pathlib import Path

import pytest

from app import executor, mocks, models, reports, seed
from app.db import SessionLocal

REPO = Path(__file__).resolve().parents[2]


def _pr_run(outcome="pass"):
    seed.seed_if_empty()
    run_id = f"run-pr-{uuid.uuid4().hex[:6]}"
    s = SessionLocal()
    s.add(models.Run(id=run_id, skill_id="py", source_kind="git", version="HEAD",
                     resolved_sha="abc1234567", model="claude-sonnet-5", effort="low",
                     device_required=False, mock=outcome, suite_label="Default", status="running",
                     origin="pr", pr_repo="acme/imsdk-skills", pr_number=42))
    s.add(models.Case(id=f"case-{run_id}-0", run_id=run_id, test_id="py-01", status="pending"))
    s.commit(); s.close()
    return run_id


def test_pr_run_posts_comment_under_mock():
    mocks.POSTED_REPORTS.clear()
    import asyncio
    rid = _pr_run("pass")
    asyncio.run(executor.run_executor(rid))
    posted = [r for r in mocks.POSTED_REPORTS if r["run_id"] == rid]
    assert posted, "backend should have reported the finished PR run"
    assert posted[0]["origin"] == "pr"


def test_render_comment_format():
    seed.seed_if_empty()
    s = SessionLocal()
    try:
        run = s.get(models.Run, "run-py-1")       # the seeded passing run
        md = reports.render_comment(run)
    finally:
        s.close()
    assert "QIM SDK Skill Evaluator" in md
    assert "| Case | Result |" in md              # the table header
    assert "qimsdk-python-app-builder" in md      # the real skill name, not the internal id "py"
    assert "Commit:" in md and "Skill:" in md     # labeled, not a bare backticked hash/id
    assert "run-py-1" in md                       # the run is still identifiable (via the dashboard link)


def test_rollup_counts():
    seed.seed_if_empty()
    s = SessionLocal()
    try:
        run = s.get(models.Run, "run-py-1")
        r = reports.run_rollup(run)
    finally:
        s.close()
    assert r["total"] == 1 and r["passed"] == 1 and r["overall"] == "pass"


def test_workflow_yaml_valid():
    pytest.importorskip("yaml", reason="pyyaml not installed; skip YAML structural check")
    import yaml
    for name in ("eval-pr.yml", "eval-release.yml", "agents-check.yml"):
        doc = yaml.safe_load((REPO / ".github" / "workflows" / name).read_text(encoding="utf-8"))
        assert "jobs" in doc and len(doc["jobs"]) >= 1
        # `on:` parses to the boolean True key in YAML 1.1 — accept either form
        assert ("on" in doc) or (True in doc)
