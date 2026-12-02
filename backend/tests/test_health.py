"""A1 — the pre-run device health gate. A device-required run is refused up front if the device
is unhealthy; a healthy device (or device-not-required) lets the run start. Mock-aware."""


def _body(mock, device_required=True):
    return {"skill": {"name": "qimsdk-python-app-builder", "source": {"kind": "git", "ref": "HEAD"}},
            "generation": {"model": "claude-sonnet-5", "effort": "low", "mock": mock},
            "device": {"required": device_required}}


def test_healthy_device_starts_run(client):
    r = client.post("/api/runs", json=_body("pass", device_required=True))
    assert r.status_code == 200, r.text
    assert r.json()["run_id"]


def test_unhealthy_device_refused(client):
    r = client.post("/api/runs", json=_body("device-unhealthy", device_required=True))
    assert r.status_code == 503
    assert "device not ready" in r.json()["detail"]


def test_unhealthy_device_ok_when_device_not_required(client):
    # if the run doesn't need the device, health is irrelevant and the run starts
    r = client.post("/api/runs", json=_body("device-unhealthy", device_required=False))
    assert r.status_code == 200, r.text
