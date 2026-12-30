#!/usr/bin/env python3
"""Run by eval-pr.yml on the self-hosted runner. Figures out which onboarded skill(s) a PR
actually touched (not just "always evaluate python") and triggers one /api/runs POST per
skill, debounced per commit. Stdlib only — the runner has no project venv activated here.

Env vars (set by the workflow step): BACKEND, REPO, PR, SHA, GH_TOKEN.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BACKEND = os.environ["BACKEND"]
REPO = os.environ["REPO"]
PR = os.environ["PR"]
SHA = os.environ["SHA"]
TOKEN = os.environ["GH_TOKEN"]


def gh_get(path: str):
    req = urllib.request.Request(
        f"https://api.github.com/{path}",
        headers={"Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def backend_get(path: str, retries: int = 3):
    """GET from the local backend with retry + exponential backoff."""
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(f"{BACKEND}{path}", timeout=15) as r:
                return json.loads(r.read())
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(2 ** attempt)   # 1s, 2s before 2nd and 3rd attempt
    raise RuntimeError(f"backend unavailable after {retries} attempts: {last_exc}") from last_exc


def backend_post(path: str, body: dict, retries: int = 3):
    """POST to the local backend with retry + exponential backoff."""
    data = json.dumps(body).encode()
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(f"{BACKEND}{path}", data=data, method="POST",
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read())
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(2 ** attempt)
    raise RuntimeError(f"backend unavailable after {retries} attempts: {last_exc}") from last_exc


def post_failure_comment(message: str) -> None:
    """Post a PR comment explaining why the eval trigger failed."""
    try:
        payload = json.dumps({"body": message}).encode()
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/issues/{PR}/comments",
            data=payload,
            headers={"Authorization": f"Bearer {TOKEN}",
                     "Accept": "application/vnd.github+json",
                     "Content-Type": "application/json"},
            method="POST")
        urllib.request.urlopen(req, timeout=15)
    except Exception as e:  # noqa: BLE001
        print(f"[eval_pr_trigger] failed to post failure comment: {e}", file=sys.stderr)


def changed_skill_folders() -> list[str]:
    """Every top-level skills/prod/<folder> name touched anywhere in this PR's diff."""
    files, page = [], 1
    while True:
        batch = gh_get(f"repos/{REPO}/pulls/{PR}/files?per_page=100&page={page}")
        if not batch:
            break
        files.extend(f["filename"] for f in batch)
        page += 1
    folders = set()
    for f in files:
        parts = f.split("/")
        if parts[:2] == ["skills", "prod"] and len(parts) > 2:
            folders.add(parts[2])
    return sorted(folders)


def get_folder_skills() -> dict[str, list[tuple[str, str]]]:
    """Build folder → [(skill_id, skill_name)] dynamically from the backend's /api/skills.

    The convention: skill name 'qimsdk-foo-bar (variant)' lives in folder 'qimsdk-foo-bar'.
    Multi-profile skills (like gstreamer) have several names sharing one folder prefix — all
    are discovered automatically and evaluated when that folder changes.

    Falls back to a hardcoded dict if the backend is unreachable during the initial map build
    (the full eval trigger will then also fail with the same unreachability and report it).
    """
    # Hardcoded fallback — only used if the backend is down during the mapping call.
    # Keep this in sync with the backend's onboarded skills as a belt-and-suspenders safety net,
    # but do NOT rely on it for new skills: they are automatically discovered from /api/skills.
    _FALLBACK: dict[str, list[tuple[str, str]]] = {
        "qimsdk-python-app-builder": [("py", "qimsdk-python-app-builder")],
        "qimsdk-cpp-app-builder": [("cpp", "qimsdk-cpp-app-builder")],
        "qimsdk-gstreamer-app-builder": [
            ("gst-launch", "qimsdk-gstreamer-app-builder (gst-launch)"),
            ("gst-c", "qimsdk-gstreamer-app-builder (native C)"),
        ],
    }
    try:
        skills = backend_get("/api/skills")
    except RuntimeError:
        print("[eval_pr_trigger] WARNING: could not reach backend for skill list; "
              "using hardcoded fallback. New skills will not be evaluated.", file=sys.stderr)
        return _FALLBACK

    result: dict[str, list[tuple[str, str]]] = {}
    for s in skills:
        # 'qimsdk-foo-bar (variant)' → folder 'qimsdk-foo-bar'
        folder = s["name"].split(" (")[0]
        result.setdefault(folder, []).append((s["id"], s["name"]))
    return result


def post_warning_comment(message: str) -> None:
    """Post a visible PR comment for advisory warnings (not fatal failures)."""
    try:
        payload = json.dumps({"body": message}).encode()
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/issues/{PR}/comments",
            data=payload,
            headers={"Authorization": f"Bearer {TOKEN}",
                     "Accept": "application/vnd.github+json",
                     "Content-Type": "application/json"},
            method="POST")
        urllib.request.urlopen(req, timeout=15)
    except Exception as e:  # noqa: BLE001
        print(f"[eval_pr_trigger] failed to post warning comment: {e}", file=sys.stderr)


def _main() -> None:
    folders = changed_skill_folders()
    if not folders:
        print("[eval_pr_trigger] no skills/prod/<folder> changes found on this PR -- nothing to evaluate.")
        return

    print(f"[eval_pr_trigger] PR #{PR} @ {SHA[:12]} — skill folders changed: {folders}")
    folder_skills = get_folder_skills()
    triggered = 0
    for folder in folders:
        pairs = folder_skills.get(folder)
        if not pairs:
            # Developer-visible warning: they'd otherwise have no idea why eval didn't run
            msg = (
                f"⚠️ **Eval skipped for `skills/prod/{folder}/`** — this folder has no "
                f"registered skill in the evaluation backend. If this is a new skill, "
                f"onboard it in the backend before expecting eval to run."
            )
            print(f"[eval_pr_trigger] WARNING: {folder!r} has no registered skill — posting PR warning")
            post_warning_comment(msg)
            continue
        for skill_id, skill_name in pairs:
            existing = backend_get(f"/api/runs?skill={urllib.parse.quote(skill_id)}")
            if any(r.get("commit") == SHA[:12] for r in existing):
                print(f"[eval_pr_trigger] debounced: {skill_name} @ {SHA[:12]} already has a run")
                continue
            body = {
                "source": {"kind": "pr", "pr_repo": REPO, "pr_number": int(PR)},
                "skill": {"name": skill_name, "source": {"kind": "git", "ref": SHA}},
                "suite": {"id": "default"},
                "generation": {"model": "anthropic::claude-5-sonnet", "effort": "low"},
                "device": {"required": True},
            }
            run_id = backend_post("/api/runs", body)["run_id"]
            print(f"[eval_pr_trigger] triggered run_id={run_id} skill={skill_name!r} sha={SHA[:12]}")
            triggered += 1

    if triggered:
        print(f"[eval_pr_trigger] {triggered} eval(s) triggered. Backend will comment on PR #{PR} when each finishes.")
    else:
        print(f"[eval_pr_trigger] no new evals triggered (all debounced or no registered skills).")


def main() -> None:
    try:
        _main()
    except Exception as e:  # noqa: BLE001
        msg = (
            f"⚠️ **Eval trigger failed** — the evaluation backend may be down.\n\n"
            f"`{type(e).__name__}: {e}`\n\n"
            f"Ask a repo maintainer to restart the backend and re-run this workflow."
        )
        print(f"[eval_pr_trigger] fatal error: {e}", file=sys.stderr)
        post_failure_comment(msg)
        sys.exit(1)


if __name__ == "__main__":
    main()
