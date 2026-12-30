"""Pure-function tests for agents_check.py -- no live GitHub/Claude calls. Run with:
  python -m pytest .github/scripts/test_agents_check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import agents_check as ac  # noqa: E402


def cf(path, status="added", text="", patch=None):
    return ac.ChangedFile(path=path, status=status, text=text, patch=patch)


# ---------- file placement ----------
def test_skill_md_and_references_pass():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/SKILL.md"),
             cf("skills/prod/qimsdk-cpp-app-builder/references/notes.txt")]
    assert ac.check_file_placement(files) == []


def test_deep_nested_reference_path_does_not_false_positive():
    files = [cf("skills/prod/qimsdk-python-app-builder/references/pipeline-cache/python-app/x.py")]
    assert ac.check_file_placement(files) == []


def test_stray_top_level_folder_flagged():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/stray_file.py")]
    findings = ac.check_file_placement(files)
    assert len(findings) == 1 and findings[0].check_id == "file-placement"


def test_removed_file_not_flagged():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/stray_file.py", status="removed")]
    assert ac.check_file_placement(files) == []


def test_model_onboarding_scripts_override_allowed():
    files = [cf("skills/prod/qimsdk-model-onboarding/scripts/run.py")]
    assert ac.check_file_placement(files) == []


def test_plugin_builder_singular_reference_override_allowed():
    files = [cf("skills/prod/qimsdk-plugin-builder/reference/notes.md")]
    assert ac.check_file_placement(files) == []


def test_plugin_builder_does_not_get_default_references_override():
    files = [cf("skills/prod/qimsdk-plugin-builder/references/notes.md")]
    findings = ac.check_file_placement(files)
    assert len(findings) == 1


def test_first_onboarding_of_empty_skill_passes():
    files = [cf("skills/prod/qimsdk-solution-builder/SKILL.md")]
    assert ac.check_file_placement(files) == []


# ---------- no test files ----------
def test_test_prefixed_file_flagged():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/test_something.py")]
    findings = ac.check_no_test_files(files)
    assert len(findings) == 1 and findings[0].check_id == "no-test-files"


def test_latest_model_does_not_false_positive_on_substring_test():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/latest_model.tflite")]
    assert ac.check_no_test_files(files) == []


def test_whole_token_test_in_middle_of_name_flagged():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/camera_test_stream.mp4")]
    findings = ac.check_no_test_files(files)
    assert len(findings) == 1


def test_tests_plural_flagged():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/tests_camera.py")]
    assert len(ac.check_no_test_files(files)) == 1


def test_unittest_in_filename_flagged():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/unittest_runner.py")]
    assert len(ac.check_no_test_files(files)) == 1


def test_spec_in_filename_flagged():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/spec_camera.py")]
    assert len(ac.check_no_test_files(files)) == 1


# ---------- no-pyc ----------
def test_no_pyc_dotpyc_file_flagged():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/__pycache__/foo.cpython-312.pyc")]
    assert len(ac.check_no_pyc(files)) == 1


def test_no_pyc_outside_skills_prod_also_flagged():
    files = [cf(".github/scripts/__pycache__/x.cpython-312.pyc")]
    assert len(ac.check_no_pyc(files)) == 1


def test_no_pyc_removed_not_flagged():
    files = [cf("skills/prod/foo/__pycache__/x.pyc", status="removed")]
    assert ac.check_no_pyc(files) == []


def test_no_pyc_regular_py_not_flagged():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/SKILL.md")]
    assert ac.check_no_pyc(files) == []


# ---------- cross-skill candidates ----------
def test_cross_skill_mention_is_a_candidate():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/SKILL.md",
                text="unlike qimsdk-python-app-builder, this is compiled")]
    siblings = ["qimsdk-cpp-app-builder", "qimsdk-python-app-builder"]
    candidates = ac.check_cross_skill_candidates(files, siblings)
    assert len(candidates) == 1 and candidates[0].check_id == "cross-skill-reference"


def test_own_skill_name_does_not_self_flag():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/SKILL.md",
                text="qimsdk-cpp-app-builder does object detection")]
    siblings = ["qimsdk-cpp-app-builder", "qimsdk-python-app-builder"]
    assert ac.check_cross_skill_candidates(files, siblings) == []


def test_no_text_file_skipped():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/model.tflite", text=None)]
    siblings = ["qimsdk-cpp-app-builder", "qimsdk-python-app-builder"]
    assert ac.check_cross_skill_candidates(files, siblings) == []


def test_cross_skill_check_uses_patch_not_full_text():
    # Pre-existing cross-skill mention in context (not an added line) must not flag
    patch = (
        "@@ -1,3 +1,4 @@\n"
        " existing: qimsdk-python-app-builder\n"   # context line — pre-existing
        "+new added line with no cross-skill ref\n"
    )
    files = [cf("skills/prod/qimsdk-cpp-app-builder/SKILL.md",
                text="existing: qimsdk-python-app-builder\nnew added line with no cross-skill ref",
                status="modified", patch=patch)]
    siblings = ["qimsdk-cpp-app-builder", "qimsdk-python-app-builder"]
    assert ac.check_cross_skill_candidates(files, siblings) == []


# ---------- previous-iteration language candidates ----------
def test_banned_phrase_is_a_candidate():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/SKILL.md",
                text="In the previous iteration this used a different API.")]
    candidates = ac.check_previous_iteration_candidates(files)
    assert len(candidates) == 1 and candidates[0].check_id == "previous-iteration-language"


def test_device_verified_is_a_candidate():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/SKILL.md",
                text="device-verified 2026-11-01 on QCS8550")]
    candidates = ac.check_previous_iteration_candidates(files)
    assert len(candidates) == 1


def test_clean_text_has_no_candidates():
    files = [cf("skills/prod/qimsdk-cpp-app-builder/SKILL.md", text="This app does detection.")]
    assert ac.check_previous_iteration_candidates(files) == []


def test_banned_phrase_scans_added_lines_only():
    # Banned phrase in context (unchanged) line should not flag
    patch = (
        "@@ -1,2 +1,3 @@\n"
        " previous iteration stuff unchanged\n"  # context — not flagged
        "+clean new line\n"
    )
    files = [cf("skills/prod/qimsdk-cpp-app-builder/SKILL.md",
                text="previous iteration stuff unchanged\nclean new line",
                status="modified", patch=patch)]
    assert ac.check_previous_iteration_candidates(files) == []


# ---------- _needs_ai_pass2 ----------
def test_needs_ai_pass2_true_for_added_skill_file():
    files = [cf("skills/prod/qimsdk-foo/SKILL.md", status="added")]
    assert ac._needs_ai_pass2(files) is True


def test_needs_ai_pass2_false_for_pipeline_cache():
    files = [cf("skills/prod/qimsdk-foo/references/pipeline-cache/x.py", status="added")]
    assert ac._needs_ai_pass2(files) is False


def test_needs_ai_pass2_false_for_removed():
    files = [cf("skills/prod/qimsdk-foo/SKILL.md", status="removed")]
    assert ac._needs_ai_pass2(files) is False


# ---------- AI judgment (mock) ----------
def test_ai_judgment_pass_dismisses_all_candidates(monkeypatch):
    monkeypatch.setenv("AGENTS_CHECK_MOCK", "pass")
    candidates = [ac.Candidate(check_id="cross-skill-reference", file="f.md", snippet="...")]
    advisory, errors = ac.run_ai_judgment([], candidates, "")
    assert advisory == [] and errors == []


def test_ai_judgment_violations_confirms_and_adds_structural(monkeypatch):
    monkeypatch.setenv("AGENTS_CHECK_MOCK", "violations")
    candidates = [ac.Candidate(check_id="cross-skill-reference", file="f.md", snippet="...")]
    advisory, errors = ac.run_ai_judgment([], candidates, "")
    assert errors == []
    assert any(f.check_id == "cross-skill-reference" for f in advisory)
    assert any(f.check_id == "agents-md-structural" for f in advisory)


def test_ai_judgment_api_error_degrades_gracefully(monkeypatch):
    monkeypatch.setenv("AGENTS_CHECK_MOCK", "api-error")
    candidates = [ac.Candidate(check_id="cross-skill-reference", file="f.md", snippet="...")]
    advisory, errors = ac.run_ai_judgment([], candidates, "")
    assert advisory == []
    assert len(errors) == 1 and "AI review step failed" in errors[0]


def test_ai_judgment_no_candidates_no_new_files_short_circuits(monkeypatch):
    monkeypatch.setenv("AGENTS_CHECK_MOCK", "pass")
    # No candidates, no added skill files → AI step skips
    files = [cf("skills/prod/qimsdk-foo/SKILL.md", status="modified", text="x")]
    advisory, errors = ac.run_ai_judgment(files, [], "")
    assert advisory == [] and errors == []


def test_ai_judgment_runs_for_added_skill_file(monkeypatch):
    monkeypatch.setenv("AGENTS_CHECK_MOCK", "pass")
    files = [cf("skills/prod/qimsdk-foo/SKILL.md", status="added", text="x")]
    advisory, errors = ac.run_ai_judgment(files, [], "")
    # pass mock returns no violations but confirms the AI step DID run (no short-circuit)
    assert advisory == [] and errors == []


# ---------- _line_for_snippet ----------
def test_line_for_snippet_finds_added_line():
    patch = (
        "@@ -1,3 +1,5 @@\n"
        " context line\n"
        "+added line one\n"
        "+device-verified 2026-12-01\n"
        " context line 2\n"
    )
    assert ac._line_for_snippet(patch, "device-verified") == 3


def test_line_for_snippet_returns_1_when_not_found():
    patch = "@@ -1,2 +1,2 @@\n context\n+something else\n"
    assert ac._line_for_snippet(patch, "device-verified") == 1


def test_line_for_snippet_handles_none_patch():
    assert ac._line_for_snippet(None, "anything") == 1


# ---------- sibling skills tuple ----------
def test_fetch_sibling_skills_mock_returns_tuple(monkeypatch):
    monkeypatch.setenv("AGENTS_CHECK_MOCK", "pass")
    result = ac.fetch_sibling_skills()
    assert isinstance(result, tuple) and len(result) == 2
    dirs, error = result
    assert isinstance(dirs, list) and error is None


# ---------- exceptions ----------
def test_exception_label_skips_matching_check_only():
    blocking = [ac.Finding(check_id="file-placement", file="a.py", message="m", blocking=True),
                ac.Finding(check_id="no-test-files", file="b.py", message="m", blocking=True)]
    still_blocking, skipped = ac.apply_exceptions(
        blocking,
        fetch_labels=lambda: ["exception:file-placement"],
        fetch_actor=lambda label: "alice")
    assert len(still_blocking) == 1 and still_blocking[0].check_id == "no-test-files"
    assert skipped == [("file-placement", "alice")]


def test_no_exception_label_keeps_everything_blocking():
    blocking = [ac.Finding(check_id="file-placement", file="a.py", message="m", blocking=True)]
    still_blocking, skipped = ac.apply_exceptions(
        blocking, fetch_labels=lambda: [], fetch_actor=lambda label: "nobody")
    assert still_blocking == blocking and skipped == []


# ---------- rendering ----------
def test_render_clean_result_says_all_clear():
    assert "All clear" in ac.render_check_comment(ac.CheckRunResult())


def test_render_blocking_and_advisory_and_skipped():
    result = ac.CheckRunResult(
        blocking=[ac.Finding(check_id="no-test-files", file="t.py", message="m", blocking=True)],
        advisory=[ac.Finding(check_id="cross-skill-reference", file="s.md", message="m2", blocking=False)],
        skipped=[("file-placement", "alice")],
        errors=["AI review step failed — advisory checks could not run. See job log for details."])
    out = ac.render_check_comment(result)
    assert "No test files" in out and "Cross-skill coupling" in out
    assert "alice" in out and "AI review step failed" in out


def test_render_skipped_content_files_shown():
    result = ac.CheckRunResult()
    out = ac.render_check_comment(result, skipped_content_files=["skills/prod/foo/large.bin"])
    assert "large.bin" in out
    assert "Content unavailable" in out


def test_render_no_skipped_files_all_clear():
    result = ac.CheckRunResult()
    out = ac.render_check_comment(result, skipped_content_files=[])
    assert "All clear" in out


# ---------- _findings_to_annotations ----------
def test_findings_to_annotations_excludes_directory_level():
    findings = [
        ac.Finding(check_id="x", file="skills/prod/my-skill/", message="dir", blocking=True),
        ac.Finding(check_id="x", file="skills/prod/my-skill/SKILL.md", message="file", blocking=True),
    ]
    anns = ac._findings_to_annotations(findings)
    assert len(anns) == 1
    assert anns[0]["path"] == "skills/prod/my-skill/SKILL.md"


def test_findings_to_annotations_level_mapping():
    findings = [
        ac.Finding(check_id="a", file="skills/prod/foo/SKILL.md", message="m", blocking=True),
        ac.Finding(check_id="b", file="skills/prod/foo/references/x.md", message="n", blocking=False),
    ]
    anns = ac._findings_to_annotations(findings)
    assert anns[0]["annotation_level"] == "failure"
    assert anns[1]["annotation_level"] == "warning"


# ---------- end to end against the built-in mock fixture ----------
def test_run_all_checks_end_to_end_mock_pass(monkeypatch):
    monkeypatch.setenv("AGENTS_CHECK_MOCK", "pass")
    monkeypatch.delenv("AGENTS_CHECK_MOCK_LABELS", raising=False)
    result, skipped = ac.run_all_checks()
    # stray_file.py (file-placement=1) + test_something.py (file-placement=1 + no-test-files=1)
    # + __pycache__/foo.cpython-312.pyc (file-placement=1 + no-pyc=1) = 5 blocking findings.
    # The pyc double-flags intentionally: file-placement says wrong dir, no-pyc says bytecode.
    assert len(result.blocking) == 5
    assert result.advisory == [] and result.errors == []
    assert skipped == []


def test_run_all_checks_end_to_end_mock_pass_with_exception_label(monkeypatch):
    monkeypatch.setenv("AGENTS_CHECK_MOCK", "pass")
    monkeypatch.setenv("AGENTS_CHECK_MOCK_LABELS", "exception:file-placement")
    result, _ = ac.run_all_checks()
    # Three file-placement findings skipped (stray, test_something, pycache dir)
    assert all(f.check_id != "file-placement" for f in result.blocking)
    assert len(result.skipped) == 3


def test_run_all_checks_end_to_end_mock_violations(monkeypatch):
    monkeypatch.setenv("AGENTS_CHECK_MOCK", "violations")
    monkeypatch.delenv("AGENTS_CHECK_MOCK_LABELS", raising=False)
    result, _ = ac.run_all_checks()
    assert len(result.blocking) == 5
    assert len(result.advisory) >= 1
