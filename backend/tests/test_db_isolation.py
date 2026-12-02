"""A0.3 — the test DB is a throwaway pointed at by DATABASE_URL; the live data/eval.db is never
touched. The per-run mock field persists and is observed by the executor after a DB reload."""
import os
from pathlib import Path

from app import config, models
from app.db import SessionLocal, engine


def test_using_throwaway_db_not_live():
    # the engine URL must be the temp DB the conftest set, not the repo's data/eval.db
    url = str(engine.url)
    assert "eval-tests-" in url or os.environ["DATABASE_URL"] in url
    live = config.REPO / "data" / "eval.db"
    # if a live DB exists, our engine must not be pointing at it
    if live.is_file():
        assert live.as_posix() not in url


def test_live_db_untouched(run_mock):
    live = config.REPO / "data" / "eval.db"
    before = live.stat().st_mtime if live.is_file() else None
    run_mock("pass")                      # a full mock run writes many rows
    after = live.stat().st_mtime if live.is_file() else None
    assert before == after                # live DB mtime unchanged (or still absent)


def test_mock_field_persists_and_is_observed(run_mock):
    rid = run_mock("fail-missing")
    s = SessionLocal()
    try:
        run = s.get(models.Run, rid)
        assert run.mock == "fail-missing"  # persisted on the Run row (executor reloads from DB)
    finally:
        s.close()
