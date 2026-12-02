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
    assert "Skill eval" in body["comment_md"]


def test_report_404_for_unknown_run(client):
    assert client.get("/api/runs/does-not-exist/report").status_code == 404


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
