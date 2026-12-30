# Changelog

One entry per commit, oldest first. Each entry states what shipped and why, pulled from the
commit message and diff — not a changed-files dump.

---

## `6ffda5e` — Add original design docs and UI mockups

The pre-implementation design archive: `docs/{README,DESIGN,ROADMAP,CONTRACTS,GLOSSARY,DECISIONS}.md`
and three static HTML mockups (`mockups/architecture.html`, `dashboard.html`, `walkthrough.html`).
Written before any backend code existed. Superseded operationally by `design-v2/DESIGN.md`, but
kept as historical/deeper-reading material — see `docs/README.md`'s pointer back to `design-v2`.

## `b4bb827` — Add consolidated design doc (design-v2)

First version of `design-v2/DESIGN.md`: one shorter operational design doc instead of the five-file
`docs/` archive, written to track the system that would actually be built.

## `404228e` — Add backend data model, config, and repository seam

First backend code: `app/models.py` (skill, test, golden, run, case, gate_result, step),
`app/config.py` (`.env` → process env → default precedence), `app/db.py` (SQLite engine/session,
additive `create_all`), `app/repository.py` (DB reads shaped as plain dicts for the API), and
`app/seed.py` (destructive demo-data reset). `backend/.env.example` documents the expected keys.

## `eb820d7` — Add SkillProfile abstraction and the run executor pipeline

`app/skills.py`: `SkillProfile` — the evaluator-owned contract for an onboarded skill's folder,
entry files, deploy mode, and element-extraction regex. Onboarding a new skill means adding one
entry here; nothing else should hardcode a skill's shape.

`app/executor.py`: the pipeline itself — provision (git archive or upload extraction), generate
(Claude Agent SDK session against the pinned `SKILL.md`), verify (the skill's own verify script —
later removed, see Simplification pass), static grade (regex element extraction vs. golden),
device stage (deploy-mode dispatch, Mode P for Python), and roll-up (writing steps/gates/case
status). Originally the full phase-3 pipeline this project was built around.

## `3a6086a` — Add FastAPI app: runs/cases API, skill upload, rendered artifact views

`app/main.py`: the read API (`/api/skills`, `/api/tests`, `/api/runs`, `/api/runs/{id}`,
`/api/cases/{id}`), `POST /api/runs` (create cases from a RunRequest and launch the executor),
`POST /api/skills/upload` (content-addressed zip upload, zip-slip guarded), `/artifacts/{path}`
(raw file serving), and `/view/{path}` (markdown-rendered / syntax-highlighted artifact preview,
with vendored-offline Mermaid rendering for fenced ` ```mermaid ` blocks).

## `36febe7` — Add dashboard UI (hash-routed SPA)

`ui/index.html`: the single-page hash-routed dashboard — Runs list, New Run form, Run detail,
Case detail (prompt, config, generated files, device output, live step logs), and a Help page
documenting every gate/status value. `ui/vendor/mermaid.min.js` vendored so `/view` renders
diagrams offline.

## `f241ae4` — Add first onboarded test case: python object detection + golden reference

The first real test case under `test-cases/`: `01-single-stream-object-detection/` for the Python
skill — `prompt.md`, `meta.json`, and a hand-verified `golden/` (expected `main.py`,
`device-io/{input.mp4,output.mp4,device.log,result.json}`, and a `README.md` explaining the
golden). This is the case the live example on the Help page and early manual testing used.

## `e16b72f` — Add test-suite management and a navigation audit pass

Named test suites: `Suite` + `suite_test` tables, `Run.suite_id`/`suite_label` columns (added via
an additive `PRAGMA table_info` + `ALTER TABLE` check in `db.py`, not a destructive migration —
the real `data/eval.db` already had live runs). API: `GET/POST/DELETE /api/suites`,
`GET /api/suites/{id}`. UI: a Suites tab, suite/test detail pages, and a suite picker on New Run.
The `default` suite is virtual — computed as "every test for the skill," never a stored row — so
it can't go stale as tests are onboarded.

Also fixed in the same commit, found while testing the GitHub Actions integration live:
- Suites page hanging on a 404 instead of showing an error.
- The skill dropdown always jumping to the Runs tab regardless of which tab was active.
- No Home link on the standalone markdown/code viewer pages.
- Every read handler's never-closed `SessionLocal()` replaced with a FastAPI dependency
  (`get_repo`) that always closes the session — the leak was exhausting the connection pool under
  sustained polling (a CI job polling run status) and then stalling the entire backend.

## `48be173` — Fix two provisioning bugs found via live GitHub Actions PR testing

Both found running a real PR through the self-hosted runner:

1. `provision()` ran a blocking `git archive` subprocess call directly on the executor's async
   path. `verify()`/`device_stage()` already used `asyncio.to_thread` for the same class of call;
   `provision()` had been missed, so it blocked the whole event loop — including unrelated API
   requests — for the duration of the archive extraction.
2. The auto-fetch-and-retry (when a requested sha isn't yet locally reachable) only ran
   `git fetch origin`. A PR built from a fork remote has its head commit reachable only through
   that fork's remote, not `origin` — so those runs could never resolve. Changed to `git fetch --all`.

---

## `8e79cd9` — Checkpoint: design + plan + microplan before autonomous build

`PLAN.md`/`MICROPLAN.md` committed as the frozen task breakdown for the full autonomous build
pass that follows: four-seam mock architecture, cancel/retry, auth, reports, device runners,
test onboarding.

## `b2daf47` — Batch 0 (A0.1–A0.5): four-seam mock architecture + pytest harness

`app/seams.py` (`mock_outcome(run)` dispatch) + `app/mocks.py` (realistic fakes for
provision/generate/device_stage/report/device_health) — every slow/external step gets a real
and a mock twin, chosen per run. Isolated throwaway-DB pytest harness, `Run.mock` column,
`DATABASE_URL` config, async-safe DB writes.

## `1c8da77` — Batch 1: A1 device health gate, A2 backend-owned PR reporting, B1 onboarding

Pre-run SSH health probe refuses a device-required run against unreachable hardware.
`app/reports.py`/`app/github.py` + the first `eval-pr.yml`/`eval-release.yml` — the backend
renders and posts PR comments itself, never the runner. `app/onboard.py` + `POST /api/tests` for
non-destructive test onboarding.

## `f390296` — Batch 2 B2 core: SkillProfile extractor functions (R3) + cpp/gst profiles

Replaced the single `element_pattern` regex string with a per-profile
`extractor(src) -> list[str]` callable — `extract_python`/`extract_cpp`/`extract_gst_c`/
`extract_gst_launch` (the last needed real normalization logic, not one regex). Added the
`cpp`/`gst-launch`/`gst-c` `SkillProfile` entries.

## `4f896c8` — Batch 2 A3 backend + A0.6 docs: cancel/retry run control

`POST /api/runs/{id}/cancel` (queued cases only — a case already running finishes naturally) and
`POST /api/runs/{id}/retry` (clones the resolved request into a new run, ~1h window, re-checks
device health).

## `f470987` — Batch 2 A4 auth + A5 report endpoint (backend)

`app/auth.py` — reads open, writes gated by a signed session cookie / loopback / service token;
`check_config()` startup guard refuses to boot with auth enabled and the default signing secret.
`GET /api/runs/{id}/report` exposes the same renderer the PR comment uses.

## `abe58cf` — Batch 2 complete: A3/A4/A5 dashboard UI + B2/B3 onboarding (cpp/gst, 15 tests)

Dashboard UI for cancel/retry/summary/auth-bar. Onboarded 15 cpp/gst-launch/gst-c tests — **this
golden-authoring approach was later found flawed; see the `58a6d7e` correction below.**

## `4a89292` — Batch 3 C1: device runners for all four deploy modes (P/A/C/D)

`_make_device_runner(mode, script, needs_build)` factory; shared `_grade_result`; build phase +
`build_passed` gate for C/D.

## `e8b2073` — Docs: DEPLOY.md runbook + STATUS/MICROPLAN/AGENTS updates

`design-v2/DEPLOY.md` — the `ay-300d-linux2-ai` deploy runbook. Still not executed as of this
writing, blocked on IT account provisioning.

## `50a200b` — Review fix: don't bake 'testclient' loopback exemption into prod auth

Starlette's TestClient reports host `"testclient"`, which had been hardcoded into the production
loopback allow-list — anything claiming that host string in production would have bypassed auth.
Gated behind `AUTH_TEST_LOOPBACK`, test-only.

## `5dd76d9` — Review fixes: all-cancelled rollup bug + _CANCELLED cleanup

An all-cancelled run was reporting `overall="pass"` — fixed to mirror the dashboard's status
logic. `_CANCELLED` now discarded at the end of `run_executor` so the set can't grow forever.

## `4727cfd` — Review fixes from adversarial API/UI review

A batch of smaller correctness fixes found in an adversarial review pass of the API and UI
surfaces added in Batch 2.

## `ae94a37` — Review fixes from adversarial seams/executor review (2 HIGH + hardening)

Two HIGH-severity fixes: the device runner was ignoring a non-zero deploy exit code even when
`result.json` claimed success; `retry_run` was skipping the device-health gate `start_run`
enforces. Plus hardening: `gh pr comment` given an explicit timeout and run off the event loop.

## `58a6d7e` — Docs: correct B2 onboarding process, mark 15 tests as provisional

**The golden-authoring correction.** The approach used for the 15 cpp/gst-launch/gst-c tests
(match a prompt to a same-topic reference file, harvest its elements as the golden) never
verified that reference file actually implements the exact prompt being tested. Only `py-01`
(generated → run on the real device → human-verified → frozen) is a real, trustworthy golden;
the other 15 are explicitly flagged provisional placeholders — good enough to exercise the
pipeline, not a trustworthy evaluation. Redoing them properly via the corrected process is
tracked in `DESIGN.md` §15.1, not started as of this writing.

## `80f35cb` — Fix PR comment clarity: name the skill, label the commit, link the run

`render_comment()` now uses the real skill display name (not the internal id "py"), explicit
"Skill:"/"Commit:"/"Suite:" labels, and a `[full run detail]` link via `DASHBOARD_URL` — found by
inspecting a real, live-posted PR comment that didn't say which skill it was testing.

---

## Uncommitted: GitHub Actions workflows + skills for imsdk-skills

New CI/CD layer targeting the `gauravqcom/imsdk-skills` repo. All files are staged in the
evaluation-service working tree; not yet raised as a PR to imsdk-skills.

- **`agents_check.py` — 3 new bot checks**: `skills-json-consistency` (every `skills/` folder
  must have a matching `skills.json` entry and vice versa), `no-pyc` (no `.pyc` /
  `__pycache__` committed), `pipeline-index-integrity` (`pipeline-index.json` references only
  skills present in `skills.json`). Existing AI governance checks now also flag personal-device-
  paths (hardcoded `/home/username/` or `C:\Users\` patterns).
- **New skill `pr-governance-review`** (`SKILL.md`): AI governance pass — file placement, naming,
  no cross-skill refs, no self-referential version language, no stray/test files, personal-device-
  path detection. Advisory, not blocking on its own (maintainer-label exception applies).
- **New skill `pr-content-review`** (`SKILL.md`): catalog consistency (`skills.json` matches
  folder), verifier/contract review, routing weight coherence, PR description completeness,
  checklist sign-off.
- **New skill `skills-release`** (`SKILL.md`): semver bump, `skills.json` version field update,
  release-notes/changelog entry.
- **5 new workflows**:
  - `agents-check.yml` — bot + AI governance on every skill PR (GitHub-hosted runner, decoupled
    from device infra).
  - `skill-pr-review.yml` — triggers `pr-governance-review` and `pr-content-review` on PRs.
  - `upstream-sync.yml` — nightly scheduled pull of upstream SDK changes into a sync branch.
  - `skills-release.yml` — manual dispatch: runs `skills-release` skill, commits bump, opens PR.
  - `doc-sync.yml` — syncs `eval-platform-overview.html` into imsdk-skills `docs/`.
- **`eval-platform-overview.html`**: self-contained single-page reference doc (eval platform
  architecture, CI/CD workflow topology, skill onboarding steps) for sharing with imsdk-skills
  maintainers.

---

## Uncommitted: interim team-testing deployment + live-testing fixes

Everything below happened against the already-committed `80f35cb` and is sitting in the working
tree, not yet committed:

- **Deployed to `hu-gaurmeht-lv`** (interim host, `ay-300d-linux2-ai` still blocked on IT) under
  `/local/mnt/workspace/gaurmeht/eval-platform/` — `eval-backend.service` +
  `eval-runner.service`, both `systemd --user`, `loginctl enable-linger`'d for persistence.
  Registered a self-hosted GitHub Actions runner (`hu-gaurmeht-lv-qim-device`, labels
  `self-hosted`+`qim-device`) against `gauravqcom/imsdk-skills`.
- **Verified all 15 onboarded prompts' device paths against the real device's actual file
  listing**; fixed one real mismatch (`gst-c-08`'s `$HOME/media/...` → the real
  `$HOME/Downloads/qimsdk_samples/media/...`, same for `models/`/`labels/`).
- **Flipped the deployed backend to real mode** (`EVAL_MOCK=0`) so `eval-pr.yml` actually
  exercises real generation + real device runs, not a mock.
- **Fixed a real run-rollup inconsistency bug**: `reports.run_rollup` and the dashboard's
  `repository._run_status` could disagree on a mixed case set (some passed, some cancelled, none
  failed) — one said `pass`, the other said `fail`. `repository._run_status` now delegates to
  `reports.run_rollup` instead of keeping a second, independently-drifting implementation; the
  roll-up logic itself gained an `incomplete` outcome for exactly this case. Regression test:
  `test_rollup_partial_cancel_with_pass_is_incomplete_not_pass`.
- **Fixed `eval-pr.yml` always evaluating the python skill** regardless of which skill a PR
  touched, even though its path filter covers all four. New `.github/scripts/eval_pr_trigger.py`
  derives the actually-touched skill(s) from the PR's real changed-file list.
- **Rewrote `DESIGN.md`** as a single, cohesive, onion-peeled document (plain-language opening →
  progressively deeper sections → glossary/file map), reviewed by three independent agents
  (progressive-disclosure read, diagram-type/connective-prose audit, code fact-check), with
  several real findings fixed: a `\n`-in-unquoted-context Mermaid rendering risk, an ER-diagram
  cardinality bug, a wrong test count, and the `case.status`/`case.verdict` terminology mismatch
  clarified rather than papered over. Added §15 "Open items," grouped by category.
- **Added the governance-check workflow** (`agents-check.yml` + `.github/scripts/agents_check.py`
  + `test_agents_check.py`): structural checks on skill PRs (file placement, no cross-skill
  references, no self-referential version language, no stray/test files) — bot checks blocking,
  AI-confirmed checks advisory, a maintainer-label exception mechanism. Runs on a GitHub-hosted
  runner, deliberately decoupled from the self-hosted/device infra. See `.github/AGENTS.md`.
- **Added root `CLAUDE.md`** (thin pointer to `design-v2/AGENTS.md` + `.github/AGENTS.md`) and
  the standing "keep `STATUS.md`/`CHANGELOG.md` current" rule in `design-v2/AGENTS.md`'s
  Conventions section.
