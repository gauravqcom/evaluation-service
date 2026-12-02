"""A0.4 — the committed versions of the ad-hoc smoke checks that were described in
SIMPLIFICATION.md but never saved: API reads, suite CRUD, and start-run suite selection."""


def test_api_reads(client):
    assert client.get("/api/skills").status_code == 200
    skills = client.get("/api/skills").json()
    assert any(s["id"] == "py" for s in skills)
    assert client.get("/api/suites?skill=py").status_code == 200
    assert client.get("/api/runs?skill=py").status_code == 200
    assert client.get("/api/tests?skill=py").status_code == 200


def test_suite_crud(client):
    # create
    r = client.post("/api/suites", json={"skill_id": "py", "name": "smoke", "test_ids": ["py-01"]})
    assert r.status_code == 200, r.text
    sid = r.json()["suite_id"]
    # read
    d = client.get(f"/api/suites/{sid}?skill=py")
    assert d.status_code == 200 and d.json()["name"] == "smoke"
    # delete
    assert client.delete(f"/api/suites/{sid}").status_code == 200
    assert client.get(f"/api/suites/{sid}?skill=py").status_code == 404


def test_start_run_selects_suite_only(client):
    # a one-test suite → the created run has exactly that one case
    r = client.post("/api/suites", json={"skill_id": "py", "name": "one", "test_ids": ["py-01"]})
    sid = r.json()["suite_id"]
    body = {"skill": {"name": "qimsdk-python-app-builder", "source": {"kind": "git", "ref": "HEAD"}},
            "suite": {"id": sid}, "generation": {"model": "claude-sonnet-5", "effort": "low",
                                                  "mock": "pass"},
            "device": {"required": False}}
    rr = client.post("/api/runs", json=body)
    assert rr.status_code == 200, rr.text
    run_id = rr.json()["run_id"]
    detail = client.get(f"/api/runs/{run_id}").json()
    assert len(detail["cases"]) == 1
    client.delete(f"/api/suites/{sid}")


def test_start_run_rejects_bad_mock(client):
    body = {"skill": {"name": "qimsdk-python-app-builder", "source": {"kind": "git", "ref": "HEAD"}},
            "generation": {"model": "claude-sonnet-5", "effort": "low", "mock": "bogus"},
            "device": {"required": False}}
    assert client.post("/api/runs", json=body).status_code == 400
