"""A3 — run control. Cancel marks queued cases 'cancelled' (running ones finish); retry creates a
new run from the same request within the ~1h window, and 409s outside it."""
import uuid
from datetime import datetime, timedelta

from app import executor, models, seed
from app.db import SessionLocal


def _make_queued_run(n=3):
    seed.seed_if_empty()
    rid = f"run-cancel-{uuid.uuid4().hex[:6]}"
    s = SessionLocal()
    s.add(models.Run(id=rid, skill_id="py", source_kind="git", version="HEAD",
                     resolved_sha="deadbeef", model="claude-sonnet-5", effort="low",
                     device_required=False, mock="pass", suite_label="Default", status="running"))
    for i in range(n):
        s.add(models.Case(id=f"case-{rid}-{i}", run_id=rid, test_id="py-01", status="pending"))
    s.commit(); s.close()
    return rid


def test_cancel_marks_queued_cases(client):
    rid = _make_queued_run(3)
    r = client.post(f"/api/runs/{rid}/cancel")
    assert r.status_code == 200 and r.json()["cancelled_cases"] == 3
    s = SessionLocal()
    try:
        cases = s.query(models.Case).filter_by(run_id=rid).all()
        assert all(c.status == "cancelled" for c in cases)
        assert s.get(models.Run, rid).status == "done"   # nothing left running → run closed
    finally:
        s.close()


def test_retry_within_window_creates_new_run(client):
    # a finished run, completed just now
    rid = f"run-ok-{uuid.uuid4().hex[:6]}"
    s = SessionLocal()
    s.add(models.Run(id=rid, skill_id="py", source_kind="git", version="HEAD",
                     resolved_sha="deadbeef", model="claude-sonnet-5", effort="low",
                     device_required=False, mock="pass", suite_label="Default", status="done",
                     finished_at=datetime.utcnow()))
    s.add(models.Case(id=f"case-{rid}-0", run_id=rid, test_id="py-01", status="ok", verdict="pass"))
    s.commit(); s.close()

    r = client.post(f"/api/runs/{rid}/retry")
    assert r.status_code == 200, r.text
    new_id = r.json()["run_id"]
    assert new_id != rid
    # new run has the same single case (same test) and the same mock/model
    detail = client.get(f"/api/runs/{new_id}").json()
    assert len(detail["cases"]) == 1


def test_retry_device_required_refused_when_unhealthy(client):
    """Review fix #3: retry runs the same pre-run device-health gate as start_run — a
    device-required run whose device is now unhealthy is refused with 503, not blindly relaunched."""
    rid = f"run-dev-{uuid.uuid4().hex[:6]}"
    s = SessionLocal()
    s.add(models.Run(id=rid, skill_id="py", source_kind="git", version="HEAD",
                     resolved_sha="deadbeef", model="claude-sonnet-5", effort="low",
                     device_required=True, mock="device-unhealthy", suite_label="Default",
                     status="done", finished_at=datetime.utcnow()))
    s.add(models.Case(id=f"case-{rid}-0", run_id=rid, test_id="py-01", status="fail", verdict="fail"))
    s.commit(); s.close()
    assert client.post(f"/api/runs/{rid}/retry").status_code == 503


def test_cancel_non_running_rejected(client):
    """Review fix #4: cancelling a finished run is a clear 409, not a silent ok/0."""
    rid = f"run-fin-{uuid.uuid4().hex[:6]}"
    s = SessionLocal()
    s.add(models.Run(id=rid, skill_id="py", source_kind="git", version="HEAD",
                     resolved_sha="deadbeef", model="claude-sonnet-5", effort="low",
                     device_required=False, suite_label="Default", status="done",
                     finished_at=datetime.utcnow()))
    s.commit(); s.close()
    assert client.post(f"/api/runs/{rid}/cancel").status_code == 409


def test_retry_after_window_rejected(client):
    rid = f"run-stale-{uuid.uuid4().hex[:6]}"
    s = SessionLocal()
    s.add(models.Run(id=rid, skill_id="py", source_kind="git", version="HEAD",
                     resolved_sha="deadbeef", model="claude-sonnet-5", effort="low",
                     device_required=False, mock="pass", suite_label="Default", status="done",
                     finished_at=datetime.utcnow() - timedelta(hours=2)))
    s.add(models.Case(id=f"case-{rid}-0", run_id=rid, test_id="py-01", status="ok", verdict="pass"))
    s.commit(); s.close()
    r = client.post(f"/api/runs/{rid}/retry")
    assert r.status_code == 409
