"""Test harness (A0.4). Every test runs mock-by-default against a throwaway DB and temp
artifact dirs, so the suite is fast, free, and can never touch the live data/eval.db or the
repo's runs/ tree.

Isolation is set up BEFORE any `app.*` import, because app.db reads DATABASE_URL at import
time and app.config snapshots the environment at import time.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

# --- isolation env, set before importing the app ---
_TMP = Path(tempfile.mkdtemp(prefix="eval-tests-"))
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["EVAL_MOCK"] = "1"          # mock-by-default (M3)

from app import executor, seed  # noqa: E402  (import after env is set)
from app.main import app        # noqa: E402

# redirect the executor's on-disk artifact trees into the temp dir
executor.RUNS = _TMP / "runs"
executor.CACHE = _TMP / "cache" / "skills"
executor.UPLOADS = _TMP / "uploads"
for _d in (executor.RUNS, executor.CACHE, executor.UPLOADS):
    _d.mkdir(parents=True, exist_ok=True)


@pytest.fixture
def client():
    """A TestClient whose startup creates+seeds the throwaway DB (non-destructive)."""
    from fastapi.testclient import TestClient
    seed.seed_if_empty()
    with TestClient(app) as c:
        yield c


@pytest.fixture
def tmp_root():
    return _TMP


@pytest.fixture
def run_mock():
    """Create a run (directly, with a chosen mock outcome) over the seeded py-01 test and drive
    the executor to completion deterministically — no HTTP fire-and-forget, no real resources.
    Returns a function(outcome, device_required=True) -> run_id."""
    import asyncio
    import uuid
    from app import models
    from app.db import SessionLocal

    def _go(outcome, device_required=True):
        seed.seed_if_empty()
        run_id = f"run-test-{uuid.uuid4().hex[:6]}"
        s = SessionLocal()
        test = s.query(models.Test).filter_by(id="py-01").one()
        s.add(models.Run(id=run_id, skill_id=test.skill_id, source_kind="git",
                         version="HEAD", resolved_sha="deadbeef", model="claude-sonnet-5",
                         effort="low", device_required=device_required, mock=outcome,
                         suite_label="Default", status="running"))
        s.add(models.Case(id=f"case-{run_id}-0", run_id=run_id, test_id="py-01", status="pending"))
        s.commit(); s.close()
        asyncio.run(executor.run_executor(run_id))
        return run_id

    return _go


@pytest.fixture
def run_mock_test():
    """Like `run_mock`, generalized to any onboarded test_id (run_mock is hardcoded to py-01).
    Returns a function(test_id, outcome, device_required=False) -> run_id."""
    import asyncio
    import uuid
    from app import models
    from app.db import SessionLocal

    def _go(test_id, outcome, device_required=False):
        seed.seed_if_empty()
        run_id = f"run-test-{uuid.uuid4().hex[:6]}"
        s = SessionLocal()
        test = s.query(models.Test).filter_by(id=test_id).one()
        s.add(models.Run(id=run_id, skill_id=test.skill_id, source_kind="git",
                         version="HEAD", resolved_sha="deadbeef", model="claude-sonnet-5",
                         effort="low", device_required=device_required, mock=outcome,
                         suite_label="Default", status="running"))
        s.add(models.Case(id=f"case-{run_id}-0", run_id=run_id, test_id=test_id, status="pending"))
        s.commit(); s.close()
        asyncio.run(executor.run_executor(run_id))
        return run_id

    return _go
