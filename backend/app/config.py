"""Central configuration. Values come from backend/.env if present, else the process
environment, else a sensible default. Secrets (the qgenie token) are never hardcoded —
put them in backend/.env (gitignored) for deployment, or export them for dev.

Relative paths in .env are resolved against the repo root (evaluation-service/).
"""
from __future__ import annotations

import os
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]      # backend/
REPO = BACKEND.parent                              # evaluation-service/


def read_env_file(path: Path) -> dict[str, str]:
    """Read the small KEY=VALUE files used for service and device configuration."""
    if not path.is_file():
        return {}
    return {
        key.strip(): value.strip()
        for raw_line in path.read_text().splitlines()
        if (line := raw_line.strip()) and not line.startswith("#") and "=" in line
        for key, value in [line.split("=", 1)]
    }


_FILE = read_env_file(BACKEND / ".env")


def get(key: str, default: str | None = None) -> str | None:
    # .env file wins, then real environment, then default.
    # empty values are treated as unset (so a blank token line falls back to ambient env).
    v = _FILE.get(key) or os.environ.get(key)
    return v if v else default


def _path(key: str, default: Path) -> Path:
    v = get(key)
    if not v:
        return default
    p = Path(v)
    return p if p.is_absolute() else (REPO / p).resolve()


# --- model API / qgenie proxy (token falls back to ambient env for dev) ---
ANTHROPIC_BASE_URL = get("ANTHROPIC_BASE_URL")
ANTHROPIC_AUTH_TOKEN = get("ANTHROPIC_AUTH_TOKEN")

# --- paths ---
SKILLS_REPO = _path("SKILLS_REPO", REPO / "imsdk-skills")
DEPLOY_CWD = _path("DEPLOY_CWD", REPO.parent / "modelonboarding-demo")   # holds configs/.env + deploy scripts

# --- device / display ---
DEVICE_LABEL = get("DEVICE_LABEL", "iq-9075-evk")

# --- executor tunables ---
MAX_CONCURRENCY = int(get("MAX_CONCURRENCY", "10"))
DEVICE_TIMEOUT_S = int(get("DEVICE_TIMEOUT_S", "240"))
GEN_MAX_TURNS = int(get("GEN_MAX_TURNS", "40"))
GEN_MAX_BUDGET_USD = float(get("GEN_MAX_BUDGET_USD", "2.0"))


def model_env() -> dict:
    """Env dict handed to the Agent SDK so generation auths explicitly (not by inheritance)."""
    e = {}
    if ANTHROPIC_BASE_URL:
        e["ANTHROPIC_BASE_URL"] = ANTHROPIC_BASE_URL
    if ANTHROPIC_AUTH_TOKEN:
        e["ANTHROPIC_AUTH_TOKEN"] = ANTHROPIC_AUTH_TOKEN
    return e
