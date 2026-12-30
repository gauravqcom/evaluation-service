"""A5 — the run report endpoint exposes the shared renderer (same source of truth as the PR
comment), and run/case/suite naming is consistent."""
import uuid


def test_report_endpoint_shape(client):
    r = client.get("/api/runs/run-py-1/report")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "summary" in body and "comment_md" in body
    s = body["summary"]
    assert s["run_id"] == "run-py-1" and s["overall"] == "pass"
    assert s["total"] == 1 and s["passed"] == 1
    assert s["skill"] == "qimsdk-python-app-builder"   # the real skill name, not the internal id "py"
    assert "QIM SDK Skill Evaluator" in body["comment_md"]
    assert "qimsdk-python-app-builder" in body["comment_md"]


def test_report_404_for_unknown_run(client):
    assert client.get("/api/runs/does-not-exist/report").status_code == 404


def test_rollup_all_cancelled_is_not_pass(client):
    """An all-cancelled run must NOT roll up to 'pass' (it's 0/N passed) — it reports 'cancelled',
    matching repository._run_status so the dashboard and PR comment agree."""
    from app import models, reports
    from app.db import SessionLocal
    s = SessionLocal()
    rid = "run-allcxl-test"
    s.add(models.Run(id=rid, skill_id="py", source_kind="git", version="H", resolved_sha="abc",
                     model="m", effort="low", device_required=False, suite_label="Default", status="done"))
    for i in range(2):
        s.add(models.Case(id=f"c-{rid}-{i}", run_id=rid, test_id="py-01",
                          status="cancelled", verdict="cancelled"))
    s.commit()
    r = s.get(models.Run, rid)
    roll = reports.run_rollup(r)
    s.close()
    assert roll["overall"] == "cancelled"
    assert roll["passed"] == 0


def test_rollup_mixed_with_fail_is_fail(client):
    from app import models, reports
    from app.db import SessionLocal
    s = SessionLocal()
    rid = "run-mixed-test"
    s.add(models.Run(id=rid, skill_id="py", source_kind="git", version="H", resolved_sha="abc",
                     model="m", effort="low", device_required=False, suite_label="Default", status="done"))
    for i, st in enumerate(["ok", "cancelled", "fail"]):
        s.add(models.Case(id=f"c-{rid}-{i}", run_id=rid, test_id="py-01", status=st, verdict=st))
    s.commit()
    r = s.get(models.Run, rid)
    roll = reports.run_rollup(r)
    s.close()
    assert roll["overall"] == "fail"


def test_rollup_partial_cancel_with_pass_is_incomplete_not_pass(client):
    """The bug this guards against: 1 pass + 2 cancelled + 0 fail used to roll up to 'pass' in
    reports.run_rollup but 'fail' in the dashboard's old, separate repository._run_status — a
    run that was only partially evaluated must not be reported as a full pass on either
    surface, and the two must agree (repository._run_status now delegates to
    reports.run_rollup — see repository.py)."""
    from app import models, reports, repository
    from app.db import SessionLocal
    s = SessionLocal()
    rid = "run-partialcxl-test"
    s.add(models.Run(id=rid, skill_id="py", source_kind="git", version="H", resolved_sha="abc",
                     model="m", effort="low", device_required=False, suite_label="Default", status="done"))
    for i, st in enumerate(["ok", "cancelled", "cancelled"]):
        s.add(models.Case(id=f"c-{rid}-{i}", run_id=rid, test_id="py-01", status=st, verdict=st))
    s.commit()
    r = s.get(models.Run, rid)
    roll = reports.run_rollup(r)
    dashboard_status = repository._run_status(r)
    s.close()
    assert roll["overall"] == "incomplete"
    assert roll["passed"] == 1
    assert dashboard_status == "incomplete"   # agrees with the PR-comment rollup above


def test_naming_scheme(client):
    # run ids are run-<skill>-<hex>; case ids are case-<run_id>-<n>; suite ids suite-<hex>
    rr = client.post("/api/runs", json={
        "skill": {"name": "qimsdk-python-app-builder", "source": {"kind": "git", "ref": "HEAD"}},
        "generation": {"model": "claude-sonnet-5", "effort": "low", "mock": "pass"},
        "device": {"required": False}})
    run_id = rr.json()["run_id"]
    assert run_id.startswith("run-py-")
    detail = client.get(f"/api/runs/{run_id}").json()
    assert detail["cases"][0]["id"].startswith(f"case-{run_id}-")
