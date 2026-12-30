#!/usr/bin/env python3
"""Run by agents-check.yml on a GitHub-hosted ubuntu-latest runner (deliberately not the
self-hosted qim-device runner -- see .github/AGENTS.md for why). Structural/governance
checks on a PR's diff under skills/prod/** -- is a skill's own shape being kept sane,
not whether its generated code works (that's the separate, self-hosted eval-pr.yml).

Three deterministic "bot" checks are final and blocking: file placement, no stray
top-level folders (same mechanism), no test-ish filenames inside a skill, and no .pyc
files or __pycache__ directories added.  Three more generate CANDIDATES only --
cross-skill references, self-referential "previous iteration" language, and personal
device paths -- because a bare substring/phrase hit is too blunt to trust on its own;
one Claude Agent SDK call confirms or dismisses each candidate and reports its own
verdict as advisory (not blocking), matching .github/AGENTS.md §design.

NOTE: skills.json consistency and pipeline-index integrity checks are intentionally NOT
present here. See .github/AGENTS.md for the rationale (short version: skills.json only
lists 3 of the 8 skills/prod/ folders by design; pipeline-index is an imsdk-skills-only
concern). If those checks are needed here in future, re-read AGENTS.md first.

Every real GitHub/Claude call lives behind small, swappable fetch functions so pytest
can drive the pure check logic against canned input (AGENTS_CHECK_MOCK=pass|violations
|api-error) without spending a token or touching the network.

Env vars (set by the workflow step): REPO, PR, SHA, GH_TOKEN, CHECK_RUN_ID,
ANTHROPIC_BASE_URL, ANTHROPIC_AUTH_TOKEN. AGENTS_CHECK_MOCK is test-only.

Results are posted as a GitHub Check Run (not a PR comment). The YAML workflow creates
the Check Run (status=in_progress) before this script runs and passes its ID via
CHECK_RUN_ID. _complete_check_run() sets it to completed with conclusion + inline file
annotations. A separate if:always() YAML step handles cancellation/crash cleanup so
the check run never gets stuck as in_progress.
"""
from __future__ import annotations

import base64
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

REPO = os.environ.get("REPO", "")
PR = os.environ.get("PR", "")
SHA = os.environ.get("SHA", "")
TOKEN = os.environ.get("GH_TOKEN", "")
# Check run ID is created by the YAML workflow step (not Python) so it exists
# even if Python is killed before _complete_check_run runs.
CHECK_RUN_ID = os.environ.get("CHECK_RUN_ID", "")

AI_MAX_TURNS = 3
AI_MAX_BUDGET_USD = 0.25

# Per-skill allow-list of top-level entries. DEFAULT_ALLOWED applies to every skill unless
# the skill has an entry in ALLOWED_OVERRIDES. ALLOWED_OVERRIDES REPLACES DEFAULT_ALLOWED
# entirely for that skill -- it does not augment it. If the skill also uses "references/"
# (the default), include "references" explicitly in the override set (see qimsdk-model-onboarding
# below as the canonical example). Two real, pre-existing exceptions as of this writing --
# see .github/AGENTS.md for how to add a third.
DEFAULT_ALLOWED = {"references"}
ALLOWED_OVERRIDES = {
    "qimsdk-model-onboarding": {"references", "scripts"},  # keeps "references" AND adds "scripts"
    "qimsdk-plugin-builder": {"reference"},                # replaces "references" with singular "reference"
}

# Extend this list in .github/AGENTS.md's own copy of this comment when you add a phrase.
BANNED_PHRASES = [
    # Skill-history phrases: describe the skill's own prior state
    "previous iteration", "previous version", "in the last version", "legacy version",
    "old version", "previously implemented", "earlier implementation",
    "in earlier testing", "in previous testing", "in earlier versions",
    "earlier testing showed", "earlier tests showed",
    # Provenance markers: describe when/how guidance was validated
    "device-verified",   # catches both "device-verified YYYY-MM-DD" and "device-verified on both runtimes"
    "device_verified",   # underscore form is equally invalid provenance language
    "device-confirmed",
    "verified on target",
]

# Personal device path detection is handled entirely by the AI step (Pass 2 of
# pr-governance-review). No bot-level regex is used because regex cannot reliably
# distinguish human names from technical directory names across all languages, naming
# conventions, and path styles. The AI reads the full added content and judges whether
# a path component looks like a person's name in context.

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_NO_TEST_TOKENS = frozenset({"test", "tests", "unittest", "spec"})


def _tokens(name: str) -> set[str]:
    return set(_TOKEN_RE.findall(name.lower()))


# ---------- data shapes ----------
@dataclass
class ChangedFile:
    path: str          # repo-relative, e.g. "skills/prod/qimsdk-cpp-app-builder/references/x.md"
    status: str        # added | modified | removed | renamed
    text: str | None = None   # None if not fetched / not text
    patch: str | None = None  # unified diff patch from GitHub files API — only lines added in this PR


def _added_lines(patch: str) -> str:
    """Return only the lines added in this PR from a unified diff patch string."""
    return "\n".join(
        line[1:] for line in patch.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    )


def _line_for_snippet(patch: str | None, snippet: str) -> int:
    """Walk unified diff hunk headers; return 1-based new-file line where snippet appears.
    Returns 1 (file-level annotation) if not found."""
    if not patch or not snippet:
        return 1
    target = snippet.strip()[:80]
    cur = 0
    for raw in patch.splitlines():
        if raw.startswith("@@"):
            m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", raw)
            if m:
                cur = int(m.group(1)) - 1
        elif raw.startswith("+") and not raw.startswith("+++"):
            cur += 1
            if target in raw[1:]:
                return cur
        elif not raw.startswith("-"):
            cur += 1
    return 1


@dataclass
class Finding:
    check_id: str
    file: str
    message: str
    blocking: bool
    line: int | None = None   # 1-based line in the new file; None = file-level annotation


@dataclass
class Candidate:
    check_id: str
    file: str
    snippet: str


@dataclass
class CheckRunResult:
    blocking: list[Finding] = field(default_factory=list)
    advisory: list[Finding] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)   # (check_id, who)
    errors: list[str] = field(default_factory=list)


# ---------- GitHub I/O (real) ----------
def _gh_get(path: str):
    req = urllib.request.Request(
        f"https://api.github.com/{path}",
        headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def _fetch_text(path: str) -> str | None:
    """Content API, base64-decoded. None for binary/undecodable content."""
    try:
        data = _gh_get(f"repos/{REPO}/contents/{urllib.parse.quote(path)}?ref={SHA}")
        raw = base64.b64decode(data["content"])
        return raw.decode("utf-8")
    except (UnicodeDecodeError, KeyError, urllib.error.HTTPError):
        return None


def _real_changed_files() -> list[ChangedFile]:
    out, page = [], 1
    while True:
        batch = _gh_get(f"repos/{REPO}/pulls/{PR}/files?per_page=100&page={page}")
        if not batch:
            break
        for f in batch:
            out.append(ChangedFile(path=f["filename"], status=f["status"],
                                   patch=f.get("patch")))
        page += 1
    return out


def _real_sibling_skills() -> tuple[list[str], str | None]:
    """Return (skill_dirs, error_message). error_message is None on success."""
    try:
        entries = _gh_get(f"repos/{REPO}/contents/skills/prod?ref={SHA}")
    except urllib.error.HTTPError as exc:
        return [], f"skills/prod listing unavailable (HTTP {exc.code}): cross-skill check skipped"
    except Exception as exc:  # noqa: BLE001
        return [], f"skills/prod listing unavailable ({type(exc).__name__}): cross-skill check skipped"
    return [e["name"] for e in entries if e.get("type") == "dir"], None


def _real_pr_labels() -> list[str]:
    """Fetched at run time, not from the cached webhook payload."""
    pr = _gh_get(f"repos/{REPO}/pulls/{PR}")
    return [l["name"] for l in pr.get("labels", [])]


def _real_label_actor(label: str) -> str:
    """The PR's labels array has no 'added by' field -- that requires the timeline API.
    Paginates until the event is found or all pages are exhausted."""
    page = 1
    while True:
        events = _gh_get(f"repos/{REPO}/issues/{PR}/timeline?per_page=100&page={page}")
        if not events:
            break
        for e in reversed(events):
            if e.get("event") == "labeled" and e.get("label", {}).get("name") == label:
                return e.get("actor", {}).get("login", "unknown")
        page += 1
    return "unknown"


def _real_agents_md() -> str:
    text = _fetch_text(".github/AGENTS.md") or _fetch_text("AGENTS.md")
    return text or ""


# ---------- GitHub Check Runs (replaces PR comment) ----------

def _iso_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _findings_to_annotations(findings: list[Finding]) -> list[dict]:
    """Convert Finding list to GitHub Check Run annotation dicts.
    Directory-level findings (ending with /) are skipped — GitHub needs a file path."""
    out = []
    for f in findings:
        path = f.file.lstrip("/")
        if path.endswith("/"):
            continue
        line = f.line or 1
        out.append({
            "path": path,
            "start_line": line,
            "end_line": line,
            "annotation_level": "failure" if f.blocking else "warning",
            "message": f.message,
            "title": f.check_id,
        })
    return out


def _complete_check_run(
    check_run_id: str,
    result: CheckRunResult,
    summary: str,
    skipped_content_files: list[str],
) -> None:
    """PATCH the Check Run (created by the YAML step) to completed.
    Falls back to POST create+complete if check_run_id is empty."""
    if result.blocking:
        conclusion = "failure"
        n = len(result.blocking)
        title = f"{n} blocking violation{'s' if n != 1 else ''} found"
    elif result.advisory or result.errors or skipped_content_files:
        conclusion = "neutral"
        n = len(result.advisory)
        title = (f"No blocking violations — {n} advisory finding{'s' if n != 1 else ''}"
                 if n else "No blocking violations — review check output")
    else:
        conclusion = "success"
        title = "All clear — no structural issues found"

    annotations = _findings_to_annotations(result.blocking + result.advisory)[:50]
    output = {"title": title, "summary": summary, "annotations": annotations}

    if check_run_id:
        payload = json.dumps({
            "status": "completed", "conclusion": conclusion,
            "completed_at": _iso_now(), "output": output,
        }).encode()
        url = f"https://api.github.com/repos/{REPO}/check-runs/{check_run_id}"
        method = "PATCH"
    else:
        payload = json.dumps({
            "name": "Skill structure checks", "head_sha": SHA,
            "status": "completed", "conclusion": conclusion,
            "completed_at": _iso_now(), "output": output,
        }).encode()
        url = f"https://api.github.com/repos/{REPO}/check-runs"
        method = "POST"

    req = urllib.request.Request(
        url, data=payload,
        headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json",
                 "Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read())
            print(f"[agents_check] check run completed: {data.get('html_url', '')}", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"[agents_check] check run complete failed: {e}", file=sys.stderr)


# ---------- GitHub I/O (mock) ----------
def _mock_changed_files() -> list[ChangedFile]:
    return [
        ChangedFile(path="skills/prod/qimsdk-cpp-app-builder/SKILL.md", status="modified",
                    text="This app does object detection. Unlike qimsdk-python-app-builder, "
                         "it is compiled. In the previous iteration this used a different API. "
                         "model=/etc/developer-name/yolov8_det.tflite",
                    patch=(
                        "--- a/skills/prod/qimsdk-cpp-app-builder/SKILL.md\n"
                        "+++ b/skills/prod/qimsdk-cpp-app-builder/SKILL.md\n"
                        "@@ -1,1 +1,4 @@\n"
                        " This app does object detection.\n"
                        "+Unlike qimsdk-python-app-builder, it is compiled.\n"
                        "+In the previous iteration this used a different API.\n"
                        "+model=/etc/developer-name/yolov8_det.tflite\n"
                    )),
        ChangedFile(path="skills/prod/qimsdk-cpp-app-builder/references/notes.txt",
                    status="added", text="normal reference content, nothing unusual here."),
        ChangedFile(path="skills/prod/qimsdk-cpp-app-builder/stray_file.py", status="added",
                    text="print('not supposed to be here')"),
        ChangedFile(path="skills/prod/qimsdk-cpp-app-builder/test_something.py", status="added",
                    text="assert True"),
        ChangedFile(path="skills/prod/qimsdk-cpp-app-builder/references/old.md",
                    status="removed", text=None),
        ChangedFile(path="skills/prod/qimsdk-cpp-app-builder/__pycache__/foo.cpython-312.pyc",
                    status="added", text=None),
    ]


def _mock_sibling_skills() -> tuple[list[str], str | None]:
    return ["qimsdk-cpp-app-builder", "qimsdk-python-app-builder", "qimsdk-gstreamer-app-builder"], None


def mock_outcome() -> str | None:
    v = (os.environ.get("AGENTS_CHECK_MOCK") or "").strip().lower()
    return v or None


# ---------- fetch dispatch (the one seam) ----------
def fetch_changed_files() -> list[ChangedFile]:
    return _mock_changed_files() if mock_outcome() else _real_changed_files()


def fetch_sibling_skills() -> tuple[list[str], str | None]:
    """Return (skill_dirs, error_message_or_None)."""
    return _mock_sibling_skills() if mock_outcome() else _real_sibling_skills()


def fetch_content(files: list[ChangedFile]) -> list[str]:
    """Fills in .text for files that don't have it yet. Returns list of paths whose
    content was unavailable (large files, binary, etc.) so callers can surface the gap."""
    if mock_outcome():
        return []
    skipped = []
    for f in files:
        if f.status != "removed" and f.text is None:
            f.text = _fetch_text(f.path)
            if f.text is None:
                skipped.append(f.path)
    return skipped


# ---------- bot checks: file placement + hygiene (blocking) ----------
def check_file_placement(files: list[ChangedFile]) -> list[Finding]:
    findings = []
    for f in files:
        if f.status == "removed" or not f.path.startswith("skills/prod/"):
            continue
        rest = f.path[len("skills/prod/"):]
        parts = rest.split("/", 1)
        skill = parts[0]
        if len(parts) == 1:
            continue
        inner = parts[1]
        if inner == "SKILL.md":
            continue
        allowed = ALLOWED_OVERRIDES.get(skill, DEFAULT_ALLOWED)
        top = inner.split("/", 1)[0]
        if top in allowed:
            continue
        findings.append(Finding(
            check_id="file-placement", file=f.path, blocking=True,
            message=(f"'{inner}' is outside {skill}'s allowed layout "
                     f"(SKILL.md or {sorted(allowed)}) -- move it under references/, or if this "
                     f"is a real, review-approved new location, add it to ALLOWED_OVERRIDES. "
                     f"One-time override: ask a maintainer to add label "
                     f"`exception:file-placement` to this PR.")))
    return findings


def check_no_test_files(files: list[ChangedFile]) -> list[Finding]:
    findings = []
    for f in files:
        if f.status == "removed" or not f.path.startswith("skills/prod/"):
            continue
        name = f.path.rsplit("/", 1)[-1]
        if _tokens(name) & _NO_TEST_TOKENS:
            findings.append(Finding(
                check_id="no-test-files", file=f.path, blocking=True,
                message=("looks like a test file inside a skill folder -- test material belongs "
                         "under evals/ or test-cases/, not skills/prod/. "
                         "If this filename is legitimate (e.g. reference video containing 'test'), "
                         "ask a maintainer to add label `exception:no-test-files` to this PR.")))
    return findings


def check_no_pyc(files: list[ChangedFile]) -> list[Finding]:
    """PR must not add any .pyc files or __pycache__/ directories."""
    findings = []
    for f in files:
        if f.status == "removed":
            continue
        path = f.path
        if path.endswith(".pyc") or ("/__pycache__/" in path) or path.endswith("/__pycache__"):
            findings.append(Finding(
                check_id="no-pyc", file=path, blocking=True,
                message=("compiled Python bytecode (.pyc) or __pycache__/ must not be committed "
                         "-- add *.pyc and __pycache__/ to .gitignore and remove from the PR.")))
    return findings


# ---------- bot checks that only generate candidates ----------

def _scan_text(f: ChangedFile) -> str:
    """Return added lines only when patch available; full text otherwise."""
    if f.status in ("added", "renamed") or not f.patch:
        return f.text or ""
    return _added_lines(f.patch)


def check_cross_skill_candidates(files: list[ChangedFile], siblings: list[str]) -> list[Candidate]:
    out = []
    for f in files:
        if f.status == "removed" or f.text is None or not f.path.startswith("skills/prod/"):
            continue
        own_skill = f.path[len("skills/prod/"):].split("/", 1)[0]
        scan = _scan_text(f)
        for other in siblings:
            if other == own_skill:
                continue
            idx = scan.find(other)
            if idx != -1:
                snippet = scan[max(0, idx - 40):idx + len(other) + 40]
                out.append(Candidate(check_id="cross-skill-reference", file=f.path, snippet=snippet))
    return out


def check_previous_iteration_candidates(files: list[ChangedFile]) -> list[Candidate]:
    out = []
    for f in files:
        if f.status == "removed" or f.text is None or not f.path.startswith("skills/prod/"):
            continue
        scan = _scan_text(f)
        lower = scan.lower()
        for phrase in BANNED_PHRASES:
            idx = lower.find(phrase)
            if idx != -1:
                snippet = scan[max(0, idx - 40):idx + len(phrase) + 40]
                out.append(Candidate(check_id="previous-iteration-language", file=f.path, snippet=snippet))
    return out


def check_personal_device_path_candidates(files: list[ChangedFile]) -> list[Candidate]:
    """Personal device path detection is fully AI-driven (Pass 2 of pr-governance-review).
    Returns an empty list — the bot does not pre-screen."""
    return []


# ---------- the AI-judgment step (advisory only) ----------
def _mock_ai_result(candidates: list[Candidate]) -> dict:
    outcome = mock_outcome()
    if outcome == "api-error":
        raise RuntimeError("simulated AI step failure (AGENTS_CHECK_MOCK=api-error)")
    if outcome == "violations":
        return {"violations": [
            {"check_id": c.check_id, "file": c.file, "snippet": c.snippet,
             "note": f"mock confirmed: {c.snippet}"} for c in candidates
        ] + [{"check_id": "agents-md-structural",
              "file": "skills/prod/qimsdk-cpp-app-builder/SKILL.md",
              "snippet": "SKILL.md",
              "note": "mock AGENTS.md-structural-rule violation"}]}
    return {"violations": []}


def _needs_ai_pass2(files: list[ChangedFile]) -> bool:
    """Return True when Pass 2 (structural scan) must run independent of bot candidates.
    Runs for any new non-pipeline-cache file added under skills/prod/."""
    for f in files:
        if f.status == "removed" or not f.path.startswith("skills/prod/"):
            continue
        if "/pipeline-cache/" in f.path:
            continue
        if f.status == "added":
            return True
        if f.status == "modified" and f.text:
            scan = _scan_text(f)
            if re.search(r'[/\\][\w.-]{2,30}[/\\]', scan):
                return True
    return False

# Keep the old name as an alias so existing tests that call _has_new_source_files still work
_has_new_source_files = _needs_ai_pass2


def run_ai_judgment(files: list[ChangedFile], candidates: list[Candidate],
                    agents_md: str) -> tuple[list[Finding], list[str]]:
    """Returns (advisory findings, errors). Never raises."""
    need_pass1 = bool(candidates)
    need_pass2 = _needs_ai_pass2(files)

    if not need_pass1 and not need_pass2 and mock_outcome() != "violations":
        return [], []
    try:
        if mock_outcome():
            result = _mock_ai_result(candidates)
        else:
            result = _call_claude(files, candidates, agents_md)
    except Exception as e:  # noqa: BLE001
        print(f"[agents_check] AI step error ({type(e).__name__}): {e}", file=sys.stderr)
        return [], ["AI review step failed — advisory checks could not run. "
                    "See job log for details."]
    file_map = {f.path: f for f in files}
    findings = []
    for v in result.get("violations", []):
        finding = Finding(check_id=v["check_id"], file=v["file"], blocking=False,
                          message=v.get("note") or v.get("snippet", ""))
        cf = file_map.get(v["file"])
        if cf and cf.patch:
            finding.line = _line_for_snippet(cf.patch, v.get("snippet", ""))
        findings.append(finding)
    return findings, []


def _call_claude(files: list[ChangedFile], candidates: list[Candidate], agents_md: str) -> dict:
    """Invoke the pr-governance-review skill via the Claude Agent SDK."""
    import asyncio
    from claude_agent_sdk import ClaudeAgentOptions, query

    files_text = "\n\n".join(
        f"=== FILE: {f.path} (status: {f.status}) ===\n"
        + (_added_lines(f.patch) if f.patch and f.status != "added" else (f.text or ""))
        for f in files
        if f.text and f.status != "removed"
    )
    cand_text = "\n".join(
        f"[{c.check_id}] {c.file}: {c.snippet.replace(chr(10), ' ').replace(chr(13), '')}"
        for c in candidates
    ) or "(none)"

    # Read skill from local checkout first (sparse-checkout includes it); fall back to API
    skill_path = ".github/skills/pr-governance-review/SKILL.md"
    skill_content = None
    try:
        with open(skill_path) as fh:
            skill_content = fh.read()
        print(f"[agents_check] loaded AI governance rules from {skill_path} (local checkout)",
              file=sys.stderr)
    except OSError:
        skill_content = _fetch_text(skill_path)
        if skill_content:
            print(f"[agents_check] loaded AI governance rules from {skill_path} (API fetch)",
                  file=sys.stderr)
    if not skill_content:
        print(f"[agents_check] WARNING: {skill_path} unavailable — using minimal fallback prompt. "
              "AI governance may miss violations. Ensure the skill file is committed.", file=sys.stderr)
        skill_content = (
            "Confirm or dismiss bot-flagged governance candidates and check .github/AGENTS.md "
            "structural compliance. Output only: {\"violations\": [{\"check_id\": ..., \"file\": ..., "
            "\"snippet\": ..., \"note\": ...}]}")

    prompt = (
        f"{skill_content}\n\n"
        f"<agents_md>\n{agents_md}\n</agents_md>\n\n"
        f"<changed_files>\n{files_text}\n</changed_files>\n\n"
        f"<candidates>\n{cand_text}\n</candidates>"
    )

    env = {}
    if os.environ.get("ANTHROPIC_BASE_URL"):
        env["ANTHROPIC_BASE_URL"] = os.environ["ANTHROPIC_BASE_URL"]
    if os.environ.get("ANTHROPIC_AUTH_TOKEN"):
        env["ANTHROPIC_AUTH_TOKEN"] = os.environ["ANTHROPIC_AUTH_TOKEN"]

    opts = ClaudeAgentOptions(model="anthropic::claude-5-sonnet", tools=[], strict_mcp_config=True,
                              permission_mode="bypassPermissions", setting_sources=[],
                              include_partial_messages=False, max_turns=AI_MAX_TURNS,
                              max_budget_usd=AI_MAX_BUDGET_USD, env=env)

    async def _run() -> tuple:
        text = ""
        stats = {}
        async for m in query(prompt=prompt, options=opts):
            t = type(m).__name__
            if t == "AssistantMessage":
                for b in m.content:
                    if hasattr(b, "text"):
                        text += b.text
            elif t == "ResultMessage":
                usage = getattr(m, "usage", {}) or {}
                stats = {"duration_ms": getattr(m, "duration_ms", None),
                         "total_cost_usd": getattr(m, "total_cost_usd", None),
                         "input_tokens": usage.get("input_tokens"),
                         "output_tokens": usage.get("output_tokens")}
                print(f"[agents_check] AI step: duration={stats['duration_ms']}ms  "
                      f"in={stats['input_tokens']} out={stats['output_tokens']}  "
                      f"cost={stats['total_cost_usd']}", file=sys.stderr)
        return text, stats

    try:
        raw, _ai_stats = asyncio.run(asyncio.wait_for(_run(), timeout=90))
    except asyncio.TimeoutError:
        raise RuntimeError("AI step timed out after 90s — qgenie connection may be hung")
    brace = raw.find("{")
    if brace == -1:
        raise ValueError("AI step did not return JSON")
    try:
        result, _ = json.JSONDecoder().raw_decode(raw, brace)
    except json.JSONDecodeError:
        print(f"[agents_check] non-JSON AI response (first 200 chars): {raw[:200]!r}",
              file=sys.stderr)
        raise ValueError("AI step did not return JSON")
    return result


# ---------- exceptions ----------
def apply_exceptions(blocking: list[Finding], fetch_labels, fetch_actor) -> tuple[list[Finding], list[tuple[str, str]]]:
    labels = set(fetch_labels())
    still_blocking, skipped = [], []
    for f in blocking:
        label = f"exception:{f.check_id}"
        if label in labels:
            skipped.append((f.check_id, fetch_actor(label)))
        else:
            still_blocking.append(f)
    return still_blocking, skipped


# ---------- rendering ----------

_BOT_CHECK_IDS: list[tuple[str, str]] = [
    ("file-placement", "File placement"),
    ("no-test-files",  "No test files"),
    ("no-pyc",         "No .pyc files"),
]
_AI_CHECK_IDS = frozenset({
    "cross-skill-reference", "previous-iteration-language",
    "personal-device-path",  "agents-md-structural",
})

_CHECK_DISPLAY = {
    "file-placement":              "File placement",
    "no-test-files":               "No test files",
    "no-pyc":                      "No .pyc files",
    "cross-skill-reference":       "Cross-skill coupling",
    "previous-iteration-language": "History / provenance language",
    "personal-device-path":        "Personal device path",
    "agents-md-structural":        "Structural compliance",
}


def _display(check_id: str) -> str:
    return _CHECK_DISPLAY.get(check_id, check_id)


def _check_cell(check_id: str, result: CheckRunResult) -> str:
    blocked  = [f for f in result.blocking if f.check_id == check_id]
    advisory = [f for f in result.advisory if f.check_id == check_id]
    skipped  = [w for c, w in result.skipped if c == check_id]
    if skipped:
        return f"🚫 exception by @{skipped[0]}"
    if blocked:
        n = len(blocked)
        return f"❌ {n} violation{'s' if n != 1 else ''}"
    if advisory:
        n = len(advisory)
        return f"⚠️ {n} advisory"
    return "✅ pass"


def _ai_cell(result: CheckRunResult) -> str:
    ai_errors   = [e for e in result.errors if "AI" in e or "review" in e.lower()]
    ai_advisory = [f for f in result.advisory if f.check_id in _AI_CHECK_IDS]
    if ai_errors:
        return "⚠️ step failed — see errors below"
    if ai_advisory:
        n = len(ai_advisory)
        return f"⚠️ {n} advisory finding{'s' if n != 1 else ''} (not blocking)"
    return "✅ pass"


def render_check_comment(result: CheckRunResult, skipped_content_files: list[str] | None = None) -> str:
    """Generate the check run summary with a per-check status table."""
    lines = ["## Skill structure checks\n"]

    lines.append("| Check | Status |")
    lines.append("|---|---|")
    for check_id, label in _BOT_CHECK_IDS:
        lines.append(f"| `{check_id}` | {_check_cell(check_id, result)} |")
    lines.append(f"| AI review | {_ai_cell(result)} |")
    if skipped_content_files:
        n = len(skipped_content_files)
        lines.append(f"| Content coverage | ⚠️ {n} file{'s' if n != 1 else ''} not content-checked |")
    lines.append("")

    if (not result.blocking and not result.advisory and not result.skipped
            and not result.errors and not skipped_content_files):
        lines.append("All clear -- no structural issues found.")
        return "\n".join(lines)

    if result.blocking:
        lines.append("### Blocking — merge is blocked until resolved\n")
        for f in result.blocking:
            lines.append(f"- ❌ **{_display(f.check_id)}** `{f.file}`")
            lines.append(f"  {f.message}")
        lines.append("")

    if result.skipped:
        lines.append("### Exceptions applied\n")
        for check_id, who in result.skipped:
            lines.append(f"- \U0001f6ab➡✅ **{_display(check_id)}** -- exception applied by @{who}")
        lines.append("")

    if result.advisory:
        lines.append("### Advisory — AI-confirmed, not blocking\n")
        for f in result.advisory:
            lines.append(f"- ⚠️ **{_display(f.check_id)}** `{f.file}` -- {f.message}")
        lines.append("")

    if result.errors:
        lines.append("### Errors\n")
        for e in result.errors:
            lines.append(f"- {e}")
        lines.append("")

    if skipped_content_files:
        lines.append("### Content unavailable (not checked)\n")
        lines.append("The following files were inaccessible — content-based checks did not run:")
        for path in sorted(skipped_content_files):
            lines.append(f"- `{path}`")
        lines.append("")

    return "\n".join(lines)


# ---------- orchestration ----------
def run_all_checks() -> tuple[CheckRunResult, list[str]]:
    """Return (CheckRunResult, skipped_content_files)."""
    files = fetch_changed_files()
    siblings, sibling_error = fetch_sibling_skills()
    sibling_error_findings: list[str] = []
    if sibling_error:
        sibling_error_findings = [f"sibling skills list unavailable, cross-skill check skipped: {sibling_error}"]

    skipped_content_files = fetch_content(files)

    blocking = (
        check_file_placement(files)
        + check_no_test_files(files)
        + check_no_pyc(files)
    )

    candidates = (
        check_cross_skill_candidates(files, siblings)
        + check_previous_iteration_candidates(files)
        + check_personal_device_path_candidates(files)
    )
    agents_md = "" if mock_outcome() else _real_agents_md()
    advisory_ai, ai_errors = run_ai_judgment(files, candidates, agents_md)

    still_blocking, skipped = apply_exceptions(
        blocking,
        fetch_labels=_mock_pr_labels if mock_outcome() else _real_pr_labels,
        fetch_actor=(lambda _l: "mock-user") if mock_outcome() else _real_label_actor)

    result = CheckRunResult(
        blocking=still_blocking,
        advisory=advisory_ai,
        skipped=skipped,
        errors=ai_errors + sibling_error_findings)
    return result, skipped_content_files


def _mock_pr_labels() -> list[str]:
    v = os.environ.get("AGENTS_CHECK_MOCK_LABELS", "")
    return [l for l in v.split(",") if l]


def main() -> None:
    check_run_id = CHECK_RUN_ID
    if check_run_id:
        print(f"[agents_check] check_run_id={check_run_id} pr={PR} sha={SHA[:12]}", file=sys.stderr)
    else:
        print(f"[agents_check] no CHECK_RUN_ID — YAML create step likely failed; "
              f"_complete_check_run will POST create+complete in one shot. pr={PR} sha={SHA[:12]}",
              file=sys.stderr)
    result, skipped_content_files = run_all_checks()
    summary = render_check_comment(result, skipped_content_files)
    print(summary)
    if not mock_outcome():
        _complete_check_run(check_run_id, result, summary, skipped_content_files)
    if result.blocking:
        sys.exit(1)


if __name__ == "__main__":
    main()
