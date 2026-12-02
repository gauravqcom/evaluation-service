"""Mock implementations of the four seams (see seams.py). Realistic, not stubs: each produces
output the *real* downstream logic then runs on — mock generation writes an entry file whose
extracted elements match the golden, mock device writes a result.json with the real keys. So
the real static grader, gate roll-up, reports, and UI state machine are all exercised under mock.

Outcome selectors (seams.OUTCOMES):
  pass          generation emits all golden elements; device passes
  fail-missing  generation omits one required golden element (static grade fails)
  gen-error     generation raises (exercises the retry-then-fail path)
  device-fail   generation passes; device stage reports a failed run
"""
from __future__ import annotations

import json
from pathlib import Path

# A fixture skill dir (contains a SKILL.md) stands in for a provisioned skill — no git.
_FIXTURE_SKILL = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "mock-skill"

# Captured reports, for assertions in tests (MockGitHubReporter writes here).
POSTED_REPORTS: list[dict] = []


def _golden_names(golden_elems: dict) -> list[str]:
    return list(golden_elems.get("imsdk", [])) + list(golden_elems.get("opensource", []))


def provision(profile, source_kind, source_ref):
    _FIXTURE_SKILL.mkdir(parents=True, exist_ok=True)
    skill_md = _FIXTURE_SKILL / "SKILL.md"
    if not skill_md.is_file():
        skill_md.write_text("# Mock skill\n\nFixture skill for mock runs.\n", encoding="utf-8")
    return [["m", f"[mock] provisioned {profile.folder} ({source_kind})"],
            ["g", "ready (mock, no git)"]], _FIXTURE_SKILL


def generate(outcome, prompt_text, skill_dir, workdir, model, effort, profile, golden_elems, step_id):
    """Write a realistic entry file whose elements the real extractor will recover as the golden
    set (minus one required element for 'fail-missing'). Returns (lines, telemetry)."""
    if outcome == "gen-error":
        raise RuntimeError("[mock] simulated generation failure")

    names = _golden_names(golden_elems)
    if outcome == "fail-missing":
        # must omit a REQUIRED (non-plumbing) element so static_grade reports a real 'missing core'.
        # If the golden has no non-plumbing element to drop (degenerate/empty golden), the omission
        # wouldn't fail grading — so render an empty entry, guaranteeing every required element is
        # missing. Never silently become a false pass.
        from .executor import PLUMBING
        required = [n for n in names if n not in PLUMBING]
        names = [n for n in names if n != required[0]] if required else []

    workdir.mkdir(parents=True, exist_ok=True)
    entry = workdir / profile.primary_entry
    entry.write_text(_render_entry(profile, names), encoding="utf-8")
    # also drop any other declared entry files (e.g. README.md) so the artifact looks complete
    for extra in profile.entry_files[1:]:
        p = workdir / extra
        if not p.is_file():
            p.write_text(f"# {extra}\n\n[mock] generated for {profile.folder}.\n", encoding="utf-8")

    (workdir / "trajectory.ndjson").write_text(
        json.dumps({"type": "assistant", "text": f"[mock] wrote {profile.primary_entry}"}) + "\n",
        encoding="utf-8")

    lines = [["m", f"[mock] generating with {model} (effort={effort})"],
             ["g", f"[mock] wrote {', '.join(profile.entry_files)}"]]
    # stream the lines into the live Generate step, like the real generator's emit() does, so a
    # mock run's step log isn't blank in the UI.
    if step_id is not None:
        from .executor import _append_step
        _append_step(step_id, lines)
    tele = {"cost": 0.0, "turns": 1, "session": "mock", "stop": "end_turn",
            "tin": 0, "tout": 0, "cache": 0, "failed": False}
    return lines, tele


def _render_entry(profile, names: list[str]) -> str:
    """Produce source the profile's real extractor will parse the element names back out of.
    Keyed off the profile's primary entry filename so each skill's extractor matches."""
    entry = profile.primary_entry
    if entry.endswith(".py"):
        body = "\n".join(f'    p.add(Element("{n}", "{n}_0"))' for n in names)
        return ("# [mock] generated app\n"
                "def build(p):\n" + (body or "    pass") + "\n")
    if entry.endswith(".sh"):
        # gst-launch pipeline.sh — space + '!' separated, first element has no leading '!'
        pipe = " ! ".join(names) if names else "fakesink"
        return "#!/bin/sh\n# [mock] generated pipeline\ngst-launch-1.0 " + pipe + "\n"
    if entry.endswith((".c", ".cc", ".cpp")):
        # native: mimic both the gst factory-make form and the qti Element form; the real
        # extractor for the specific profile will pick out whichever it looks for.
        lines = []
        for n in names:
            lines.append(f'  gst_element_factory_make ("{n}", "{n}_0");')
            lines.append(f'  Element {n}_e("{n}", "{n}_0");')
        return ("// [mock] generated app\nint main() {\n" + "\n".join(lines) + "\n  return 0;\n}\n")
    # fallback: one token per line
    return "\n".join(names) + "\n"


def device_stage(outcome, profile, case_id, workdir, output_files, step_id):
    """Write a realistic device-io/result.json with the real keys the real grader reads, and
    return (runs_status, output_status). 'device-fail' → a non-playing result."""
    from .executor import _append_step
    playing = outcome != "device-fail"
    result = {
        "playing_reached": playing,
        "output_file_size": 7_340_032 if playing else 0,
        "failure_reason": None if playing else "[mock] pipeline did not reach PLAYING",
        "build_passed": "N/A",
    }
    dio = workdir / "device-io"
    dio.mkdir(parents=True, exist_ok=True)
    (dio / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (dio / "device.log").write_text(
        f"[mock] device run for {case_id}\nplaying_reached={playing}\n", encoding="utf-8")
    if _append_step and step_id is not None:
        _append_step(step_id, [["g" if playing else "r",
                                f"[mock] device run: {'PLAYING' if playing else 'did not play'}"]])
    runs_status = "pass" if playing else "fail"
    output_status = "pass" if playing else "skip"
    return runs_status, output_status


def report(run) -> None:
    """Record what comment would be posted, so A2's GitHub flow is assertable under mock."""
    POSTED_REPORTS.append({"run_id": run.id, "status": getattr(run, "status", None),
                           "origin": getattr(run, "origin", None)})


def device_health(selector: str) -> tuple[bool, str]:
    """Canned device health. The special selector 'device-unhealthy' reports unreachable so the
    pre-run health gate is testable; any other selector reports healthy."""
    if selector == "device-unhealthy":
        return False, "[mock] device unreachable"
    return True, "[mock] device healthy"
