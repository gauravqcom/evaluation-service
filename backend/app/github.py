"""Backend-owned GitHub PR reporting (A2 / R7). When a PR-triggered run finishes, the backend
renders the comment (via reports.render_comment) and posts it to the PR itself — the self-hosted
runner no longer polls or posts. This makes the whole PR flow mock-testable in-process.

Posting uses the `gh` CLI with an explicit token (config GITHUB_TOKEN / GH_TOKEN), so no ambient
auth is relied on. Any failure here is swallowed by the caller — reporting never fails a run.
"""
from __future__ import annotations

import subprocess

from . import config, models, reports
from .db import SessionLocal


def post_run_comment(run_id: str) -> bool:
    """Render and post the PR comment for a finished PR-origin run. Returns True if posted,
    False if skipped (not a PR run / missing PR coords / no token). Raises only on a real
    gh failure, which the caller catches."""
    s = SessionLocal()
    try:
        run = s.get(models.Run, run_id)
        if not run or run.origin != "pr" or not run.pr_repo or not run.pr_number:
            return False
        body = reports.render_comment(run)
    finally:
        s.close()

    token = config.get("GITHUB_TOKEN") or config.get("GH_TOKEN")
    if not token:
        return False
    env = {"GH_TOKEN": token}
    # hard timeout: a hung `gh` (GitHub stall, rate-limit, or an interactive auth prompt) must not
    # hang the caller. The caller runs this off the event loop (asyncio.to_thread) and swallows
    # errors, so a timeout here fails the comment, never the run or the backend.
    subprocess.run(
        ["gh", "pr", "comment", str(run.pr_number), "--repo", run.pr_repo, "--body", body],
        check=True, capture_output=True, text=True, env={**_base_env(), **env},
        timeout=30,
    )
    return True


def _base_env() -> dict:
    import os
    return dict(os.environ)
