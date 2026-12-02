# ENVIRONMENT.md — external dependencies invisible from a fresh clone

Two directories outside this repo's own tree are load-bearing for *real* execution. Neither is
needed for mock runs (§4) — that asymmetry is the whole point of the seam design (`MOCK_MODE.md`).

## 1. `imsdk-skills/` — a separate, gitignored git clone

Lives at `evaluation-service/imsdk-skills/` on disk but is **not** part of this repo's history —
`.gitignore` excludes it explicitly (`imsdk-skills/`, commented "nested git repo — imsdk-skills
manages its own history/remote separately"). It's a clone the owner manages independently; nothing
here creates or updates it.

`config.SKILLS_REPO` points at it: default `REPO / "imsdk-skills"` (`backend/app/config.py:51`),
overridable via `SKILLS_REPO=` in `backend/.env` (relative paths resolve against the repo root).

It provides two things the executor needs:

1. **Skill folders** under `skills/prod/<skill-folder>/` — e.g. `skills/prod/qimsdk-python-app-builder/`,
   matching `SkillProfile.folder` in `backend/app/skills.py`. `executor._provision_git()`
   (`executor.py:158`) runs `git archive <sha> -- skills/prod/<folder>` against this clone and
   extracts the result into `cache/skills/<sha8>/<folder>/`.
2. **Deploy scripts** under `skills/prod/qimsdk-deploy/references/` — `deploy_mode_p.py`,
   `preflight_check.py`, `workspace_setup_*.py`, `result-format.md` (the authoritative
   `result.json` schema), and the not-yet-wired `deploy_mode_{a,c,d}.py`. `executor.DEPLOY_REF`
   (`executor.py:29`) points here; `_device_stage_mode_p()` (`executor.py:354`) shells out to
   `preflight_check.py` and `deploy_mode_p.py` from this folder.

Required for: real provisioning (any non-mock run) and any real device run. **Not** required for
mock runs.

## 2. `../modelonboarding-demo/` — an external sibling directory

A true sibling of `evaluation-service/` (one level *up*, not nested inside the repo) — unlike
`imsdk-skills/`, it isn't even inside this repo's directory tree.

`config.DEPLOY_CWD` points at it: default `REPO.parent / "modelonboarding-demo"`
(`backend/app/config.py:52`), overridable via `DEPLOY_CWD=` in `backend/.env`.

It holds:

- **`configs/.env`** — device credentials, read by `executor._device_env()` (`executor.py:290`) via
  `config.read_env_file(DEPLOY_CWD / "configs" / ".env")`. Confirmed keys in that file:
  `DEVICE_IP`, `DEVICE_USER`, `DEVICE_PASSWORD` (used directly for the SSH connection in
  `device_clean()` and `device_health()`, `executor.py:294,321`), plus `HOST_KEY`,
  `DEPLOY_OUTPUT_DIR`, and the C/C++ cross-compile keys `LINUX_WORKSTATION_HOST`,
  `LINUX_WORKSTATION_USER`, `LINUX_WORKSTATION_PORT`, `LINUX_WORKSTATION_KEY`,
  `LINUX_WORKSTATION_BUILD_DIR` (not consumed by any registered runner yet — only Mode P exists
  today; these are for the future Mode C/D build host, see `PLAN.md` C1).
- **`outputs/deploy/<case-dir-name>/result.json`** (+ `device.log`, pulled output file) — where
  the real `deploy_mode_p.py` (run with `cwd=DEPLOY_CWD`) writes its result.
  `_device_stage_mode_p()` (`executor.py:354`) reads
  `DEPLOY_CWD / "outputs" / "deploy" / workdir.name / result.json` and copies the files into the
  case's own `device-io/` directory.

Required for: real device runs (Mode P) only. **Not** required for mock runs.

## 3. `backend/.env` — gitignored, this service's own config

Read by `backend/app/config.py`; precedence is `.env` file → process environment → built-in
default (`config.get()`, `config.py:31`). Relative paths resolve against the repo root. Template:
`backend/.env.example`.

| Key | Points at | Default |
|---|---|---|
| `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN` | qgenie model endpoint/token for real generation — passed explicitly via `config.model_env()` into `ClaudeAgentOptions(env=...)` (`executor.py:224`), never inherited ambiently | unset (falls back to ambient process env) |
| `SKILLS_REPO` | the `imsdk-skills/` clone (§1) | `REPO/imsdk-skills` |
| `DEPLOY_CWD` | the `modelonboarding-demo/` sibling (§2) | `REPO.parent/modelonboarding-demo` |
| `DEVICE_LABEL` | display name + the device-lock key in `executor._DEVICE_LOCKS` | `iq-9075-evk` |
| `MAX_CONCURRENCY` | concurrent-case cap (`executor.SEM`) | `10` |
| `DEVICE_TIMEOUT_S` | device-run watchdog (seconds) | `240` |
| `GEN_MAX_TURNS`, `GEN_MAX_BUDGET_USD` | per-generation Agent SDK hard caps | `40`, `2.0` |
| `DATABASE_URL` | overrides the SQLite engine path in `backend/app/db.py` (`db.py:11`) | `sqlite:///<REPO>/data/eval.db` |
| `EVAL_MOCK` | global mock default read by `seams.mock_outcome()` / `seams.device_health()` (`seams.py:25,80`) — any truthy value other than `0/false/no/off` makes every run default to mock outcome `"pass"` unless a per-run override wins (see `MOCK_MODE.md`) | unset (real) |
| `GITHUB_TOKEN` or `GH_TOKEN` | read ad hoc by `backend/app/github.py`'s `post_run_comment()` to authenticate the `gh` CLI when posting a PR comment for a finished PR-origin run | unset (comment post is skipped, not an error) |

Not all of these are in `backend/.env.example` yet (`DATABASE_URL`, `EVAL_MOCK`, `GITHUB_TOKEN` are
read via `config.get()` with no module-level default declared, so they work without being listed —
just not discoverable from the template alone).

## 4. Mock mode needs none of the above

That's the point of the four-seam design (see `MOCK_MODE.md`). With `EVAL_MOCK=1` (or a per-run
`mock` override), the executor never touches `imsdk-skills/`, `modelonboarding-demo/`, git, SSH, or
the real Claude API:

- `mocks.provision()` returns `backend/tests/fixtures/mock-skill/` — checked into this repo (not
  gitignored) — instead of resolving `SKILLS_REPO`.
- `mocks.generate()` writes the entry file directly instead of calling the Agent SDK — no
  `ANTHROPIC_*` needed.
- `mocks.device_stage()` / `mocks.device_health()` write `device-io/result.json` directly instead
  of shelling out to `DEPLOY_CWD`'s scripts or SSHing to the device.
- `backend/tests/conftest.py` sets `EVAL_MOCK=1` and a temp `DATABASE_URL` before anything imports
  `app.*`, so the entire test suite runs with zero external dependencies.
