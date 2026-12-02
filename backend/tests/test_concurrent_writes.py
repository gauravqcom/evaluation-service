"""A0.5 — many fast mock cases run concurrently through the real orchestration path; every
step/gate lands correctly (no lost _append_step updates) and the serialized writer doesn't
deadlock. Exercises the consolidated async-safe DB-write path."""
import asyncio
import uuid

from app import executor, models, seed
from app.db import SessionLocal


def _make_run(n_cases, outcome="pass"):
    seed.seed_if_empty()
    run_id = f"run-conc-{uuid.uuid4().hex[:6]}"
    s = SessionLocal()
    s.add(models.Run(id=run_id, skill_id="py", source_kind="git", version="HEAD",
                     resolved_sha="deadbeef", model="claude-sonnet-5", effort="low",
                     device_required=False, mock=outcome, suite_label="Default", status="running"))
    for i in range(n_cases):
        s.add(models.Case(id=f"case-{run_id}-{i}", run_id=run_id, test_id="py-01", status="pending"))
    s.commit(); s.close()
    return run_id


def test_many_concurrent_cases_all_complete():
    run_id = _make_run(12, "pass")
    asyncio.run(executor.run_executor(run_id))
    s = SessionLocal()
    try:
        cases = s.query(models.Case).filter_by(run_id=run_id).all()
        assert len(cases) == 12
        assert all(c.status == "ok" for c in cases)
        # every case has its full set of steps + gates (nothing lost under concurrency)
        for c in cases:
            assert {g.gate for g in c.gates} >= {"static", "runs", "output", "frame"}
            assert any(st.name == "Generate app" for st in c.steps)
            # no step left dangling in 'running'
            assert all(st.status != "running" for st in c.steps)
    finally:
        s.close()
