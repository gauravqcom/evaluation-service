"""B1 — test-onboarding tooling: on-disk dir + meta.json, deterministic golden harvest,
idempotency, and the POST /api/tests route.

onboard.onboard_test writes into the REAL test-cases/ tree (that's the point — it's the
same committed-content layout seed.py's py-01 established, not an ephemeral artifact), so
every test here cleans up the dir + rows it created.
"""
from __future__ import annotations

import json
import shutil

import pytest

from app import config, models, onboard
from app.db import SessionLocal

PY_FOLDER = "qimsdk-python-app-builder"
TEST_CASES = config.REPO / "test-cases"


def _cleanup(skill_id: str, slug: str) -> None:
    """Remove the onboarded dir (any NN prefix) + its Test/Golden rows. Best-effort."""
    folder = PY_FOLDER if skill_id == "py" else skill_id
    skill_dir = TEST_CASES / folder
    if skill_dir.is_dir():
        for p in list(skill_dir.iterdir()):
            if p.is_dir() and p.name.endswith(f"-{slug}"):
                shutil.rmtree(p, ignore_errors=True)
    s = SessionLocal()
    try:
        matches = s.query(models.Test).filter(
            models.Test.skill_id == skill_id, models.Test.slug.like(f"%-{slug}")
        ).all()
        for t in matches:
            g = s.get(models.Golden, f"g-{t.id}")
            if g:
                s.delete(g)
            s.delete(t)
        s.commit()
    finally:
        s.close()


@pytest.fixture
def cleanup_onboarded():
    """Tests register (skill_id, slug) pairs they create; torn down unconditionally."""
    created = []
    yield created
    for skill_id, slug in created:
        _cleanup(skill_id, slug)


def test_onboard_new_test_creates_dir_and_rows_without_touching_py01(client, cleanup_onboarded):
    slug = "onboard-test-smoke"
    cleanup_onboarded.append(("py", slug))

    info = onboard.onboard_test(
        "py", slug, "smoke test", "do the thing\n",
        {"output_files": ["/tmp/out.mp4"]},
        golden_elements={"imsdk": ["qtimltflite"], "opensource": ["filesrc"]},
    )
    test_id = info["test_id"]
    assert info["created"] is True
    assert info["needs_golden"] is False

    case_dir = next(p for p in (TEST_CASES / PY_FOLDER).iterdir()
                     if p.is_dir() and p.name.endswith(f"-{slug}"))
    assert (case_dir / "prompt.md").read_text(encoding="utf-8") == "do the thing\n"
    meta = json.loads((case_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["output_files"] == ["/tmp/out.mp4"]

    s = SessionLocal()
    try:
        t = s.get(models.Test, test_id)
        assert t is not None and t.title == "smoke test" and t.skill_id == "py"
        g = s.get(models.Golden, f"g-{test_id}")
        assert g is not None
        assert g.elements_json == {"imsdk": ["qtimltflite"], "opensource": ["filesrc"]}

        # seeded py-01 is untouched by onboarding a second test
        py01 = s.get(models.Test, "py-01")
        assert py01 is not None and py01.slug == "01-single-stream-object-detection"
        g01 = s.get(models.Golden, "g-py-01")
        assert g01 is not None and "qtimltflite" in g01.elements_json["imsdk"]
    finally:
        s.close()


def test_onboard_without_golden_input_is_flagged_needs_golden(client, cleanup_onboarded):
    slug = "onboard-test-needs-golden"
    cleanup_onboarded.append(("py", slug))

    info = onboard.onboard_test("py", slug, "no golden yet", "prompt body\n", {})
    assert info["needs_golden"] is True

    s = SessionLocal()
    try:
        g = s.get(models.Golden, f"g-{info['test_id']}")
        assert g.elements_json == {"imsdk": [], "opensource": []}
    finally:
        s.close()


def test_bad_cache_path_raises_not_silent_empty_golden(client, cleanup_onboarded):
    """Review fix #6: a missing/unreadable cache_artifact_path must raise, never silently produce
    an empty (always-passing) golden flagged as complete."""
    import pytest
    slug = "onboard-bad-ref"
    cleanup_onboarded.append(("py", slug))
    with pytest.raises(FileNotFoundError):
        onboard.onboard_test("py", slug, "bad ref", "prompt\n", {},
                             cache_artifact_path="Z:/does-not-exist.py")


def test_empty_harvest_is_flagged_needs_golden(client, cleanup_onboarded, tmp_path):
    """Review fix #6: even a readable reference that yields zero elements must set needs_golden
    (an empty golden passes vacuously for any code)."""
    empty = tmp_path / "empty_ref.py"
    empty.write_text("# no Element() calls here\nx = 1\n", encoding="utf-8")
    slug = "onboard-empty-harvest"
    cleanup_onboarded.append(("py", slug))
    info = onboard.onboard_test("py", slug, "empty harvest", "prompt\n", {},
                                cache_artifact_path=str(empty))
    assert info["needs_golden"] is True


def test_golden_harvest_from_reference_source(tmp_path):
    """Deterministic harvest: extract_elements (the same function static_grade uses) run over
    a small reference source file containing python Element(...) calls."""
    src = tmp_path / "reference_object_detection.py"
    src.write_text(
        'from imsdk import Element\n'
        'a = Element("filesrc", "source")\n'
        'b = Element("qtimltflite", "inferencing")\n'
        'c = Element("qtimlpostprocess", "postprocessing")\n'
        'd = Element("v4l2h264enc", "encoder")\n',
        encoding="utf-8",
    )
    elements = onboard.harvest_golden(str(src), "py")
    assert elements == {
        "imsdk": ["qtimlpostprocess", "qtimltflite", "v4l2h264enc"],
        "opensource": ["filesrc"],
    }


def test_onboard_is_idempotent(client, cleanup_onboarded):
    slug = "onboard-test-idempotent"
    cleanup_onboarded.append(("py", slug))
    args = ("py", slug, "idempotent test", "prompt text\n", {"output_files": []})

    info1 = onboard.onboard_test(*args)
    info2 = onboard.onboard_test(*args)
    assert info1["test_id"] == info2["test_id"]
    assert info1["created"] is True
    assert info2["created"] is False   # second call updated in place, not a duplicate insert

    s = SessionLocal()
    try:
        test_rows = s.query(models.Test).filter(models.Test.id == info1["test_id"]).all()
        assert len(test_rows) == 1
        golden_rows = s.query(models.Golden).filter(models.Golden.id == f"g-{info1['test_id']}").all()
        assert len(golden_rows) == 1
    finally:
        s.close()

    matching_dirs = [p for p in (TEST_CASES / PY_FOLDER).iterdir()
                      if p.is_dir() and p.name.endswith(f"-{slug}")]
    assert len(matching_dirs) == 1


def test_post_api_tests_then_visible_in_get(client, cleanup_onboarded):
    slug = "onboard-test-api"
    cleanup_onboarded.append(("py", slug))

    r = client.post("/api/tests", json={
        "skill_id": "py", "slug": slug, "title": "api-created test",
        "prompt": "a prompt body\n", "meta": {"output_files": ["/tmp/x.mp4"]},
    })
    assert r.status_code == 200, r.text
    test_id = r.json()["test_id"]

    listing = client.get("/api/tests?skill=py").json()
    assert any(t["id"] == test_id for t in listing)


def test_post_api_tests_rejects_unknown_skill(client):
    r = client.post("/api/tests", json={
        "skill_id": "nope", "slug": "x", "title": "x", "prompt": "x",
    })
    assert r.status_code == 400
