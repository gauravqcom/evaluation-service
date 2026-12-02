"""A0.2 — the mock pipeline runs the REAL grader/gate/verdict logic on realistic mock output,
in seconds, with no Claude/device/git. Every selectable outcome reaches its expected verdict."""
from app import models
from app.db import SessionLocal


def _case(run_id):
    s = SessionLocal()
    try:
        c = s.query(models.Case).filter_by(run_id=run_id).one()
        gates = {g.gate: g.status for g in c.gates}
        steps = [(st.name, st.status) for st in c.steps]
        return c.status, c.verdict, gates, steps
    finally:
        s.close()


def test_pass_outcome(run_mock):
    rid = run_mock("pass")
    status, verdict, gates, steps = _case(rid)
    assert status == "ok" and verdict == "pass"
    assert gates["static"] == "pass"
    assert gates["runs"] == "pass" and gates["output"] == "pass"
    assert gates["frame"] == "skip"


def test_fail_missing_element(run_mock):
    rid = run_mock("fail-missing")
    status, verdict, gates, steps = _case(rid)
    assert status == "fail" and verdict == "fail"
    assert gates["static"] == "fail"          # the real static grader caught the dropped element
    # a Static grade step exists and recorded the failure
    assert any(name == "Static grade" and st == "fail" for name, st in steps)


def test_gen_error_fails_after_retry(run_mock):
    rid = run_mock("gen-error")
    status, verdict, gates, steps = _case(rid)
    assert status == "fail" and verdict == "fail"
    # generation never produced an entry file, so no static gate was ever recorded
    assert "static" not in gates


def test_device_fail(run_mock):
    rid = run_mock("device-fail")
    status, verdict, gates, steps = _case(rid)
    assert gates["static"] == "pass"          # generation was fine
    assert gates["runs"] == "fail"            # device did not reach PLAYING
    assert status == "fail" and verdict == "fail"


def test_device_not_required_skips(run_mock):
    rid = run_mock("pass", device_required=False)
    status, verdict, gates, _ = _case(rid)
    assert gates["runs"] == "skip" and gates["output"] == "skip"
    assert status == "ok"                     # static pass + legit skips = pass
