# DEPLOY.md — runbook for `ay-300d-linux2-ai` (C3, the last task)

> This is the **only** remaining phase. Everything else (Parts A, B, C1, C2-under-mock) is built,
> tested, and committed on branch `build/evaluator-full`. Deployment was deliberately gated to last
> and is written as a followable runbook; a subagent can SSH in and execute it (D-12). Do not start
> until you intend to go live on the box.

## What runs on the box

One always-on Linux host runs three things, all co-located (loopback trust between them):
1. the **FastAPI backend** (this repo's `backend/`),
2. the **self-hosted GitHub Actions runner** (triggers evals on PRs),
3. the **device connection** + the **C/C++ cross-compile build** (the box is itself the build host —
   `LINUX_WORKSTATION_*` points at `localhost`).

The target QIM device is separate, reached over SSH from the box.

## Prerequisites on the box

- Python 3.12+ and `pip`.
- **Claude Code CLI** installed and on `PATH` (the Agent SDK launches it per generation — `pip`
  alone is not enough).
- `git`, and the **`gh` CLI** (backend posts PR comments via `gh`).
- Network reachability + SSH creds to the QIM device; for C/C++, the cross-compile toolchain setup
  that `workspace_setup_c/d.py` expects (SDK, qimsdk clone — it self-provisions on first build).

## Steps

1. **Clone the two external deps** (see `ENVIRONMENT.md` — they are NOT in this repo):
   - `imsdk-skills/` next to the repo (or point `SKILLS_REPO` at it): the skill folders + the
     `qimsdk-deploy/references/` deploy scripts.
   - `modelonboarding-demo/` (or point `DEPLOY_CWD` at it): holds `configs/.env` (device +
     `LINUX_WORKSTATION_*` creds) and receives `outputs/`.
2. **Clone this repo** and `cd backend && pip install -r requirements.txt`.
3. **Write `backend/.env`** (gitignored) with:
   - `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN` (qgenie model endpoint)
   - `SKILLS_REPO`, `DEPLOY_CWD` as **absolute Linux paths** (the Windows-sibling defaults won't apply)
   - `DATABASE_URL` if you want the DB somewhere other than `data/eval.db`
   - `AUTH_ENABLED=1`, `SESSION_SECRET=<random>`, `GITHUB_OAUTH_CLIENT_ID/SECRET` (turn auth on in prod)
   - `GITHUB_TOKEN` (PR-write, for the backend reporter), `SERVICE_TOKEN=<random>` (optional)
   - leave `EVAL_MOCK` **unset** for real runs
4. **Seed a fresh DB on the box** (do NOT copy the dev `data/eval.db` — it predates the
   gst-launch/gst-c profile split and carries a stale `gst` skill row): `python -m app.seed` once,
   then re-onboard the skills/tests via `python -m app.onboard_b2_skills` (idempotent).
5. **Install the backend as a service** (systemd unit running
   `uvicorn app.main:app --host 127.0.0.1 --port 8000`, restart=always, working dir `backend/`,
   `EnvironmentFile=backend/.env`). Persistent volumes/paths for `data/eval.db`, `runs/`,
   `cache/skills/`, `uploads/`, and `DEPLOY_CWD/outputs/`.
6. **Re-provision the GitHub runner on the box** — it is NOT a file copy from the current
   Windows-ARM64 runner. Download the Linux runner, register with a fresh token (new `.credentials`),
   install via `svc.sh` as a systemd service, labels `self-hosted,qim-device`.
7. **Verify** (the subagent does this):
   - `curl http://127.0.0.1:8000/api/skills` returns the 4 profiles.
   - a mock run (`EVAL_MOCK=1` one-off, or a per-run `mock:"pass"`) goes green on the box.
   - then the **demo 1-test real run** (`py-01`, device required) — real Claude + real device —
     reaches `ok`, confirming the box matches what the mocks predicted.
   - open a test PR → the runner triggers `eval-pr.yml` → the backend comments on the PR.

## Known caveats to carry in

- Live dev `data/eval.db` has a stale `gst` skill row (no profile) — fresh-seed on the box, per step 4.
- `gst-c-07`'s harvested golden is noisier than the others (mixed camera/RTSP skeleton elements from
  its reference file) and may false-fail a minimal generated app on "extra" elements — tighten its
  golden if that shows up.
- `datetime.utcnow()` deprecation warnings are pre-existing and harmless (housekeeping).
