"""A4 — auth gating. Reads are always open. Writes are open when AUTH_ENABLED is off (dev/test
default); when on, a write needs a valid session cookie, a loopback request, or the service token.
The signing/verify logic is unit-tested directly (deterministic, no HTTP)."""
from app import auth


def test_reads_always_open(client):
    assert client.get("/api/skills").status_code == 200
    assert client.get("/api/runs?skill=py").status_code == 200


def test_writes_open_when_auth_disabled(client):
    # conftest does not set AUTH_ENABLED, so it's off → writes pass with no credential
    assert not auth.auth_enabled()
    r = client.post("/api/suites", json={"skill_id": "py", "name": "noauth", "test_ids": ["py-01"]})
    assert r.status_code == 200
    client.delete(f"/api/suites/{r.json()['suite_id']}")


def test_check_config_rejects_default_secret_when_enabled(monkeypatch):
    """Review fix (HIGH): auth on + default signing secret = forgeable cookies. Startup must refuse."""
    import pytest
    monkeypatch.setenv("AUTH_ENABLED", "1")
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        auth.check_config()
    # with a real secret it's fine
    monkeypatch.setenv("SESSION_SECRET", "a-strong-secret")
    auth.check_config()   # no raise
    # and when auth is disabled, the default secret is tolerated
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    monkeypatch.delenv("AUTH_ENABLED", raising=False)
    auth.check_config()   # no raise


def test_cookie_sign_verify_roundtrip():
    c = auth.sign("alice")
    assert auth.verify(c) == "alice"
    assert auth.verify("alice.badsig") is None
    assert auth.verify(None) is None
    assert auth.verify("garbage") is None


def test_require_user_enforced_when_enabled(monkeypatch):
    # turn auth on and build a fake request with no credentials → 401
    from fastapi import HTTPException
    monkeypatch.setenv("AUTH_ENABLED", "1")
    # config.get reads the .env snapshot first, then os.environ; AUTH_ENABLED isn't in .env so env wins
    assert auth.auth_enabled()

    class FakeReq:
        cookies = {}
        headers = {}
        client = type("C", (), {"host": "8.8.8.8"})()   # not loopback

    try:
        auth.require_user(FakeReq())
        assert False, "expected 401"
    except HTTPException as e:
        assert e.status_code == 401

    # a valid signed cookie is accepted
    class GoodReq(FakeReq):
        cookies = {auth.COOKIE: auth.sign("bob")}
    assert auth.require_user(GoodReq()) == "bob"

    # a loopback request is accepted (the runner's unauthenticated trigger)
    class LoopReq(FakeReq):
        client = type("C", (), {"host": "127.0.0.1"})()
    assert auth.require_user(LoopReq()) == "loopback"


def test_testclient_host_not_loopback_in_prod(monkeypatch):
    """Starlette's TestClient reports host 'testclient'. That must NOT count as loopback unless the
    test harness explicitly opts in (AUTH_TEST_LOOPBACK) — otherwise a prod client literally named
    'testclient' could bypass auth."""
    from fastapi import HTTPException
    monkeypatch.setenv("AUTH_ENABLED", "1")
    monkeypatch.delenv("AUTH_TEST_LOOPBACK", raising=False)

    class TCReq:
        cookies = {}
        headers = {}
        client = type("C", (), {"host": "testclient"})()

    try:
        auth.require_user(TCReq())
        assert False, "testclient host must be rejected when AUTH_TEST_LOOPBACK is unset"
    except HTTPException as e:
        assert e.status_code == 401

    # with the explicit test opt-in, it is treated as loopback
    monkeypatch.setenv("AUTH_TEST_LOOPBACK", "1")
    assert auth.require_user(TCReq()) == "loopback"
