"""B2/B3 -- the 15 real cpp / gst-launch / gst-c tests onboarded from the real imsdk-skills
sample prompts + pipeline-cache reference artifacts (app/onboard_b2_skills.py), and their 3
comprehensive suites.

Mock-by-default (conftest.py sets EVAL_MOCK=1 and a throwaway DB before any app import). These
tests drive the REAL static grader against the REAL harvested goldens through the mock
pipeline -- no device, no Claude -- so:
  - a 'pass' run proves the static-only gate shape for each onboarded test is IDENTICAL to
    py-01's own static-only shape (test_mock_pipeline.py::test_device_not_required_skips).
  - a 'fail-missing' run proves every harvested golden is non-empty and load-bearing: there is
    a real, non-plumbing element for the grader to notice missing.

onboard_test writes into the REAL test-cases/ tree and these 15 tests are the actual B2/B3
deliverable (not throwaway fixtures), so -- unlike test_onboard.py's smoke tests -- nothing
here cleans up the onboarded dirs/rows. The mock Run/Case/Gate rows created along the way are
exactly as throwaway as every other test in test_mock_pipeline.py and are left alone the same
way (they live only in this session's temp sqlite db / temp runs dir).
"""
from __future__ import annotations

import pytest

from app import models, onboard_b2_skills, seed
from app.db import SessionLocal


@pytest.fixture(scope="module")
def onboarded():
    """Onboard (idempotently) the 15 real B2 tests + their 3 comprehensive suites into this
    session's DB, and return onboard_all()'s result rows. seed_if_empty() first guarantees the
    skill rows (py/cpp/gst-launch/gst-c) exist regardless of fixture/test collection order."""
    seed.seed_if_empty()
    results = onboard_b2_skills.onboard_all(verbose=False)
    onboard_b2_skills.build_suites(results, verbose=False)
    return results


def _by_skill(onboarded):
    out: dict[str, list[str]] = {}
    for r in onboarded:
        out.setdefault(r["skill_id"], []).append(r["test_id"])
    return out


def _case(run_id):
    s = SessionLocal()
    try:
        c = s.query(models.Case).filter_by(run_id=run_id).one()
        gates = {g.gate: g.status for g in c.gates}
        return c.status, c.verdict, gates
    finally:
        s.close()


# ---------------------------------------------------------------------------
# B2 -- onboarding itself
# ---------------------------------------------------------------------------

def test_fifteen_tests_onboarded_five_per_skill(onboarded):
    by_skill = _by_skill(onboarded)
    assert len(onboarded) == 15
    assert len(by_skill["cpp"]) == 5
    assert len(by_skill["gst-launch"]) == 5
    assert len(by_skill["gst-c"]) == 5


def test_every_onboarded_golden_is_non_empty_and_complete(onboarded):
    empty = [r["test_id"] for r in onboarded if r["element_count"] == 0]
    assert empty == [], f"these onboarded tests harvested an EMPTY golden: {empty}"
    for r in onboarded:
        assert r["needs_golden"] is False, r["test_id"]


@pytest.mark.parametrize("idx", range(15))
def test_mock_pass_matches_py01_static_only_gate_shape(onboarded, run_mock_test, idx):
    test_id = onboarded[idx]["test_id"]
    rid = run_mock_test(test_id, "pass", device_required=False)
    status, verdict, gates = _case(rid)
    assert status == "ok" and verdict == "pass"
    assert gates["static"] == "pass"
    assert gates["runs"] == "skip" and gates["output"] == "skip"
    assert gates["frame"] == "skip"


@pytest.mark.parametrize("idx", range(15))
def test_mock_fail_missing_is_caught_by_the_harvested_golden(onboarded, run_mock_test, idx):
    test_id = onboarded[idx]["test_id"]
    rid = run_mock_test(test_id, "fail-missing", device_required=False)
    status, verdict, gates = _case(rid)
    assert gates["static"] == "fail"
    assert status == "fail" and verdict == "fail"


# ---------------------------------------------------------------------------
# B3 -- comprehensive suites + the py-01 demo suite
# ---------------------------------------------------------------------------

def test_comprehensive_suites_contain_exactly_the_onboarded_tests(onboarded):
    by_skill = _by_skill(onboarded)
    s = SessionLocal()
    try:
        for skill_id, test_ids in by_skill.items():
            suite = s.get(models.Suite, f"suite-b2-{skill_id}")
            assert suite is not None, f"no comprehensive suite for {skill_id}"
            assert suite.skill_id == skill_id
            assert suite.name == "Comprehensive"
            assert {t.id for t in suite.tests} == set(test_ids)
            assert len(suite.tests) == len(test_ids)      # no accidental duplicate membership
    finally:
        s.close()


def test_py01_is_the_demo_suite_untouched_and_not_recreated(client, onboarded):
    """'The demo 1-test suite' is just the existing py-01 -- confirmed, not recreated. Suite's
    own docstring (models.py) says the implicit 'default' suite (every test for a skill) is
    computed, never stored; py still has exactly one test, so its computed default IS the
    1-test demo, with no suite-b2-py row created here alongside it."""
    s = SessionLocal()
    try:
        t = s.get(models.Test, "py-01")
        assert t is not None and t.skill_id == "py" and t.slug == "01-single-stream-object-detection"
        g = s.get(models.Golden, "g-py-01")
        assert g is not None
        assert g.elements_json.get("imsdk") or g.elements_json.get("opensource")

        py_tests = s.query(models.Test).filter_by(skill_id="py").all()
        assert [x.id for x in py_tests] == ["py-01"]        # py's implicit default == {py-01}
        assert s.get(models.Suite, "suite-b2-py") is None   # no comprehensive suite for py
    finally:
        s.close()
