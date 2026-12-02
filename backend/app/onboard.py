"""B1 — non-destructive test-onboarding tooling (PLAN.md Part B / MICROPLAN B1).

Today the only code that creates Test/Golden rows is seed.py's `_populate()` (seed-only, not
callable at runtime for a new test — see seed.py's TC/ELEMENTS/PROPS). This module is the
runtime equivalent: given a prompt + target skill, it writes the on-disk
`test-cases/<skill-folder>/<NN-slug>/` layout (`prompt.md` + `meta.json`) that seed.py's
`py-01` already established, then inserts a matching `Test` row and `Golden` row.

Golden harvesting is deterministic and offline: no device, no Claude. Given a reference
source file (e.g. a `references/pipeline-cache/` artifact), it runs the target skill
profile's own extractor (`executor.extract_elements`) over it — the exact same function
`executor.static_grade` uses to grade a generated app — so a harvested golden is provably
consistent with how that app will later be graded. If no golden input is given at all, the
test is still created (so onboarding is never blocked), but flagged `needs_golden` so it's
visibly incomplete rather than silently wrong.

Idempotent by (skill_id, slug): re-onboarding the same slug updates the existing dir + rows in
place rather than creating a second test_id. Never drops or deletes unrelated data.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from . import config, executor, models, skills
from .db import SessionLocal

TEST_CASES = config.REPO / "test-cases"

_NUM_PREFIX = re.compile(r"^(\d+)-(.+)$")


def _skill_folder(skill_id: str) -> str:
    """The on-disk folder name for a skill: its SkillProfile folder if one is registered,
    else the skill_id itself — so onboarding a test for a skill that hasn't got its profile
    wired in yet (e.g. mid-B2) still has somewhere honest to write."""
    try:
        return skills.get(skill_id).folder
    except ValueError:
        return skill_id


def _bare_slug(dirname: str) -> str:
    m = _NUM_PREFIX.match(dirname)
    return m.group(2) if m else dirname


def _find_existing(skill_dir: Path, slug: str) -> Optional[Path]:
    """An already-onboarded `NN-slug` dir for this bare slug, if any — the idempotency key."""
    if not skill_dir.is_dir():
        return None
    for p in sorted(skill_dir.iterdir()):
        if p.is_dir() and _bare_slug(p.name) == slug:
            return p
    return None


def _next_num(skill_dir: Path) -> int:
    best = 0
    if skill_dir.is_dir():
        for p in skill_dir.iterdir():
            m = _NUM_PREFIX.match(p.name)
            if m:
                best = max(best, int(m.group(1)))
    return best + 1


def harvest_golden(cache_artifact_path: str, skill_id: str) -> dict:
    """Deterministically derive {"imsdk": [...], "opensource": [...]} by running the target
    skill profile's own extractor — the same one `static_grade` uses — over a reference
    source file. No device, no Claude: pure static analysis, identical to grading a
    generated app, so the harvested golden is consistent with the grader by construction."""
    profile = skills.get(skill_id)
    return executor.extract_elements(Path(cache_artifact_path), profile)


def onboard_test(skill_id: str, slug: str, title: str, prompt_text: str, meta: dict,
                  golden_elements: Optional[dict] = None,
                  cache_artifact_path: Optional[str] = None) -> dict:
    """Add one test + its golden, non-destructively.

    Returns {"test_id": str, "created": bool, "needs_golden": bool}. `created` is False when
    this call updated an already-onboarded (skill_id, slug) in place instead of inserting a
    new row — the idempotency signal. `needs_golden` is True only when neither
    `golden_elements` nor `cache_artifact_path` was given, so the test exists but its golden
    is an empty placeholder that still needs a human (or a later harvest call) to fill in.

    Golden precedence: an explicit `golden_elements` (already-known/human-confirmed) wins;
    else `cache_artifact_path` is harvested via `harvest_golden`; else the golden is empty.

    Test-id scheme: f"{skill_id}-{NN:02d}", matching seed.py's "py-01" — NN is the same
    two-digit prefix used in the on-disk dirname (`test-cases/<folder>/<NN-slug>/`), chosen
    as the next free number for that skill, or reused if `slug` was already onboarded.
    """
    folder = _skill_folder(skill_id)
    skill_dir = TEST_CASES / folder

    existing_dir = _find_existing(skill_dir, slug)
    if existing_dir is not None:
        num = int(_NUM_PREFIX.match(existing_dir.name).group(1))
        case_dir = existing_dir
    else:
        num = _next_num(skill_dir)
        case_dir = skill_dir / f"{num:02d}-{slug}"
    test_id = f"{skill_id}-{num:02d}"

    case_dir.mkdir(parents=True, exist_ok=True)
    (case_dir / "prompt.md").write_text(prompt_text, encoding="utf-8")
    meta_out = dict(meta or {})
    meta_out.setdefault("output_files", [])
    (case_dir / "meta.json").write_text(json.dumps(meta_out, indent=2) + "\n", encoding="utf-8")

    prompt_path = f"test-cases/{folder}/{case_dir.name}/prompt.md"

    if golden_elements is not None:
        elements = golden_elements
    elif cache_artifact_path:
        if not Path(cache_artifact_path).is_file():
            # a wrong/missing reference path must NOT silently yield an empty (always-passing)
            # golden — fail loudly so a bad onboarding can't masquerade as complete
            raise FileNotFoundError(f"cache_artifact_path not found: {cache_artifact_path}")
        elements = harvest_golden(cache_artifact_path, skill_id)
    else:
        elements = {"imsdk": [], "opensource": []}
    # an empty element set (from any source) is an incomplete golden: a test with no required
    # elements passes vacuously for any generated code. Flag it rather than ship a false pass.
    needs_golden = not (elements.get("imsdk") or elements.get("opensource"))

    s = SessionLocal()
    try:
        created = False
        t = s.get(models.Test, test_id)
        if t is None:
            t = models.Test(id=test_id, skill_id=skill_id, slug=case_dir.name, title=title,
                            prompt_path=prompt_path)
            s.add(t)
            created = True
        else:
            t.slug = case_dir.name
            t.title = title
            t.prompt_path = prompt_path

        golden_id = f"g-{test_id}"
        g = s.get(models.Golden, golden_id)
        if g is None:
            s.add(models.Golden(id=golden_id, test_id=test_id, elements_json=elements,
                                properties_json={}, output_ref=None, frame_ref=None))
        else:
            g.elements_json = elements

        s.commit()
    finally:
        s.close()

    return {"test_id": test_id, "created": created, "needs_golden": needs_golden}
