# MICROPLAN — executable task breakdown

> **EXECUTED on branch `build/evaluator-full` (2026-11-30).** Batches 0–3 complete and committed;
> Batch 4 (C2) verified ready under mock + live HTTP. **CORRECTION (2026-12-02): the B2 task below
> describes the harvesting approach actually used — it is now known-wrong (see `PLAN.md` Part B
> and `STATUS.md`). The 15 tests it produced are provisional placeholders, not real goldens. Do
> NOT reuse B2's harvesting approach for the redo — follow `PLAN.md`'s B1-corrected process
> (generate → real device run → human-verify → freeze) instead.** Remaining real work: redo B2
> onboarding correctly, then Batch 5 (C3 deploy) — see [`../DEPLOY.md`](../DEPLOY.md).

The ordered, file-level task list the autonomous fan-out runs from. Every task names the exact
files to touch, the concrete steps, and the acceptance test that proves it. Grounded in the real
codebase (line references are from `master` at plan time; re-confirm before editing).

Read [`PLAN.md`](PLAN.md) first for the design and the "why". This file is the "how/what-exactly".

**Task format:** each task has **Files** (what it edits/creates), **Do** (the steps), **Test** (the
acceptance check — mock-based per M3 unless marked REAL). A task is done only when its Test is green.

**Conventions for every task (M1/M2/M4):**
- Tests live in `backend/tests/`, run under mock by default, must pass before the task is "done".
- No new runtime/framework/dependency beyond what's already in `requirements.txt` + `pytest`.
- If a task needs context a future agent would lack, add it to the relevant doc in the same task.

---

# Batch 0 — Foundation (gates everything; must be green before any fan-out)

## A0.1 — Extract the four external seams
**Files:** new `backend/app/seams.py`; edit `backend/app/executor.py`, `backend/app/main.py`.
**Do:**
- Create `seams.py` defining four small callables/classes with the exact signatures used today:
  - `Generator.generate(prompt_text, skill_dir, workdir, model, effort, step_id) -> (lines, tele)` — wraps the current body of `executor.generate()` (executor.py:180).
  - `Provisioner.provision(profile, source_kind, source_ref) -> (log_lines, skill_dir)` — wraps `executor.provision()` (executor.py:113) **and** the `git rev-parse` ref-resolution currently inline in `main.start_run` (main.py:215).
  - `DeviceRunner` — wraps `device_stage()` dispatch (executor.py:294); real impl keeps `DEVICE_RUNNERS`.
  - `GitHubReporter.report(run_id) -> None` — new; real impl is a no-op stub for now (filled in A2).
- Add `seams.get_generator()`, `get_provisioner()`, `get_device_runner()`, `get_github_reporter()`
  resolver functions that return the real impls. (Mock wiring comes in A0.2.)
- Replace the direct calls in `executor._run_case` / `run_executor` and `main.start_run` with calls
  through the resolvers. No behavior change yet — pure extraction.
**Test:** `tests/test_seams.py` — resolvers return the real impls by default; an existing end-to-end
path (a run created via `TestClient`) still produces the same steps/gates as before the refactor
(assert against a recorded shape). Backend compiles; `python -m compileall backend/app` clean.

## A0.2 — Mock implementations with selectable outcomes
**Files:** `backend/app/seams.py`; new `backend/app/mocks.py`.
**Do:**
- Add a config read `MOCK = config.get("EVAL_MOCK")` truthy-check (config.py precedence already
  handles `.env`→env→default; add nothing new to config beyond reading the key).
- `mocks.MockGenerator`: writes a real `profile.primary_entry` file into `workdir` whose contents
  contain exactly the golden element names for the case's chosen outcome, so the **real**
  `static_grade` runs on it. Returns believable `tele` (cost/turns/tokens). Honors an **outcome
  selector** (below): `pass` → all golden elements present; `fail-missing` → omit one required
  element; `gen-error` → raise (exercises the retry-then-fail path).
- `mocks.MockProvisioner`: returns a fixture skill dir under `backend/tests/fixtures/` containing a
  `SKILL.md` + minimal `references/`; no git.
- `mocks.MockDeviceRunner`: returns `(runs, output)` per outcome (`device-pass`/`device-fail`), and
  drops a canned `device-io/result.json` with the **real keys** `playing_reached`,
  `output_file_size`, `failure_reason` so downstream grading/UI are real.
- `mocks.MockGitHubReporter`: records the rendered comment in-memory for assertion; posts nothing.
- **Outcome selector:** the per-run outcome is read from the persisted mock field (A0.3). Default
  `pass`. Resolvers return mock impls when `MOCK` or the run's mock field is set.
**Test:** `tests/test_mock_pipeline.py` — a full run through `TestClient` with `EVAL_MOCK=1`
completes in <2s and, per selected outcome, yields: `pass`→case ok + static pass; `fail-missing`→
case fail + static fail naming the missing element; `gen-error`→case fail after one retry;
`device-fail`→runs/output fail. No network, no Claude, no device touched.

## A0.3 — Persisted per-run mock field + DB-path config + non-destructive seed
**Files:** `backend/app/models.py`, `backend/app/db.py`, `backend/app/main.py`, `backend/app/seed.py`.
**Do:**
- `models.Run`: add `mock: Optional[str]` (null = use global default; else the outcome selector
  string). Register it in `db._add_missing_columns("run", {...})` (db.py:28) — the existing additive
  pattern, no migration tool.
- `main.start_run`: read an optional `req["generation"]["mock"]` (or `req["mock"]`) and store it on
  the `Run`. (This is why it must be persisted — `run_executor` reloads the Run from the DB and never
  sees the request dict.) Thread `run.mock` into the resolvers.
- `db.py`: make the engine path come from `config.get("DATABASE_URL")` with today's
  `REPO/data/eval.db` as the default (db.py:14). No import-time hard-wire to a fixed path.
- `seed.py`: guard the destructive `drop_all` (seed.py:51) behind an explicit `reset=True` arg;
  add a non-destructive `seed_if_empty()` the test harness can call against a throwaway DB.
**Test:** `tests/test_db_isolation.py` — pointing `DATABASE_URL` at a tmp file creates/seeds a fresh
DB without touching `data/eval.db` (assert the real DB's mtime is unchanged); a run with
`mock="fail-missing"` persists and the executor observes it after reload.

## A0.4 — pytest harness
**Files:** new `backend/tests/conftest.py`, `backend/requirements.txt`, `backend/tests/README` section in `TESTING.md`.
**Do:**
- Add `pytest` to `requirements.txt`.
- `conftest.py`: fixtures for a temp `DATABASE_URL` + temp data dir, `EVAL_MOCK=1` by default, a
  `TestClient(app)` fixture, and a `seed_if_empty` call. Teardown drops the temp DB.
- Fold in the ad-hoc smoke checks that were described in SIMPLIFICATION.md but never committed, as
  real tests (API read, suite CRUD, start-run selection).
**Test:** `pytest backend/tests` runs green, mock-by-default, in seconds, touching no real resources.

## A0.5 — Consolidate executor DB writes onto one async-safe path (R8)
**Files:** `backend/app/executor.py`.
**Do:**
- The per-case write helpers (`_set_case`, `_add_step`, `_start_step`, `_append_step`,
  `_finish_step`, `_add_gate`) open/commit/close a synchronous `SessionLocal()` on the async path.
  Route them through one helper that runs the write via `asyncio.to_thread` (or a single dedicated
  writer), so many fast mock cases don't stall the event loop. No behavior change to what's written.
**Test:** `tests/test_concurrent_writes.py` — launch N mock cases concurrently; all steps/gates land
correctly (no lost `_append_step` updates) and the event loop isn't blocked (total wall-clock stays
near the slowest single case, not the sum).

## A0.6 — Baseline agent-readiness docs (C-C)
**Files:** new `design-v2/ENVIRONMENT.md`, `MOCK_MODE.md`, `TESTING.md`, `DEVELOPING.md`; edit `design-v2/AGENTS.md`.
**Do:**
- `ENVIRONMENT.md`: that `imsdk-skills/` is a separate gitignored clone (provision source + deploy
  scripts) and `../modelonboarding-demo/` is an external sibling (device creds + deploy outputs);
  where each comes from, expected layout, the `.env` keys that point at them.
- `MOCK_MODE.md`: the four seams, the `EVAL_MOCK` + per-run `mock` field, the realism contract
  (exact `result.json` keys; element-match requirement), the outcome selectors.
- `TESTING.md`: how to run the harness, the isolated-DB fixture, mock-by-default.
- `DEVELOPING.md`: the executor pipeline function-by-function; how to add a skill; how to add a
  test+golden; where each seam lives.
- `AGENTS.md`: link the four new docs + `backend/README.md` in the reading order.
**Test:** all five docs render (markdown check); a doc-link checker finds no dead relative links.

**BATCH 0 GATE:** `pytest backend/tests` fully green before any Batch 1 work starts.

---

# Batch 1 — Disjoint parallel (A1, A2, B1 — different files, safe to run together)

## A1 — Device health-check
**Files:** `backend/app/executor.py` (or a small `health.py`), `backend/app/main.py`.
**Do:** add a health check (device reachable + ready) exposed through the `DeviceRunner` seam, so
the real impl pings the device and the mock impl returns a canned health. `main.start_run` calls it
when `device.required` and refuses the run with a clear error if unhealthy. Real device bring-up is
C-phase; this is only the gating logic.
**Test:** `tests/test_health.py` — mock healthy → run starts; mock unhealthy → `start_run` returns a
clear 4xx and creates no run.

## A2 — GitHub PR automation (backend-owned reporting, R7)
**Files:** `backend/app/seams.py` + new `backend/app/github.py` (real `GitHubReporter`);
`backend/app/reports.py` (shared renderer — the A5 stub, built here so A2 isn't blocked);
new `.github/workflows/eval-pr.yml`, `eval-release.yml`; `models.Run` (trigger-origin field).
**Do:**
- Add a persisted `Run.origin` (`portal`/`pr`) field (additive migration) so reports/comments know
  the trigger — the top-level `source.kind` is a phantom field today (not read).
- `reports.render_comment(run)` / `render_summary(run)` — one renderer used by both the PR comment
  and the dashboard (M4 consistency). Build the stub signature here; A5 finalizes content/naming.
- Real `GitHubReporter.report(run_id)`: when a PR-origin run finishes, render + post the comment/
  status via `gh`/API using a stored token (new config key, documented in ENVIRONMENT.md). Backend
  owns this — the runner no longer polls.
- `eval-pr.yml`: `on: pull_request` (`ready_for_review`, `synchronize`), job `if: draft == false`;
  calls `POST /api/runs` with PR head sha + `origin=pr`; debounce so rapid pushes don't each fire
  (re-run on draft→ready + an explicit manual re-run comment/button). `eval-release.yml`:
  `workflow_dispatch`, comprehensive suite.
**Test:** `tests/test_github_flow.py` — simulate a PR-origin run end-to-end under mock: run finishes
→ `MockGitHubReporter` captured a correctly-rendered comment for the right PR; no real GitHub.
Workflow YAML is lint-valid (`actionlint` or a YAML parse + required-keys assert).

## B1 — Test-onboarding tooling
**Files:** new `backend/app/onboard.py`; new route in `main.py` (`POST /api/tests`); `backend/tests/`.
**Do:**
- A non-destructive "add one test + golden" path (today only Suites can be created via API;
  tests/goldens are seed-only). Input: a sample prompt file + target skill-profile. Output: the
  `test-cases/<skill>/<NN-slug>/` dir (`prompt.md` + `meta.json` with at least `output_files`
  parsed from the prompt) + a `Test` row + a `Golden` row.
- Golden `elements_json` is **harvested deterministically**: run the target profile's extractor
  (A-side; for now python's) over the matching `references/pipeline-cache/` reference artifact — no
  device, no Claude — then mark it for human confirmation. `properties_json` optional;
  `output_ref`/`frame_ref` null (static-only needs only `elements_json`).
**Test:** `tests/test_onboard.py` — onboarding the existing `py-01` prompt reproduces the known
`elements_json` (the seeded golden) from the pipeline-cache artifact; creates the dir + rows; does
not drop/alter existing data.

---

# Batch 2 — Two tracks (A-track serial on shared files; B-track parallel)

## A-track (serial — all three edit `main.py` + `ui/index.html`; order A3→A4→A5)

### A3 — Dashboard & run control
**Files:** `backend/app/main.py`, `backend/app/executor.py`, `backend/app/models.py`,
`backend/app/repository.py`, `ui/index.html`.
**Do:**
- **Cancel queued cases only (R1):** add a `cancelled` status (new value across `models.Case`,
  `repository._run_status` at repository.py:22, and the UI closed-set helpers at index.html:158-160
  + `GATE_REF`/`STATUS_REF` at 163-196). `POST /api/runs/{id}/cancel` marks not-yet-started cases
  `cancelled` before the concurrency gate admits them; in-flight cases finish. No live-subprocess
  kill.
- **Retry:** `POST /api/runs/{id}/retry` creates a **new run** from the same stored request;
  available only within ~1hr of `finished_at` (finished_at exists, models.py:80), else 409. Persist
  enough of the original request to rebuild it (new field or reuse resolved fields).
- UI: cancel button on running runs, retry button that greys out after the window; wire into
  `_runs()` (237), `_run()` (318). Add clear **animated state-transition** icons for
  pending→running→done/fail/cancelled.
- Suite/test management UX polish (create/manage tests+suites) to best-practice CI-dashboard feel.
- Fold housekeeping `Step.log_ref` removal here (models.py:123) — it's the file-owning task.
**Test:** `tests/test_run_control.py` — cancel marks only queued cases `cancelled`, running ones
complete; retry within window creates a new run with identical request, retry after window → 409.
UI: extend the embedded-JS smoke test for the new status + grey-out logic.

### A4 — Auth (GitHub OAuth; reads open, writes gated)
**Files:** `backend/app/main.py`, `backend/app/config.py`, `ui/index.html`, `models.py` (session if needed).
**Do:**
- A `require_user` FastAPI dependency (mirrors `get_repo`, main.py:46) attached to exactly the write
  routes: `POST /api/runs`, `POST /api/suites`, `DELETE /api/suites/{id}`, `POST /api/skills/upload`,
  and A3's cancel/retry/`POST /api/tests`. All GETs stay open.
- GitHub OAuth login + session cookie; sign-in control in the UI header (index.html:130). Hide
  write controls when signed out.
- **Loopback/service-token exemption** so the self-hosted runner's unauthenticated `POST /api/runs`
  still works (documented in ENVIRONMENT.md).
**Test:** `tests/test_auth.py` — unauthenticated GETs 200; unauthenticated writes 401; authenticated
(mock session) writes 200; loopback/service-token exemption lets the runner's POST through.

### A5 — Reports & naming (finalize)
**Files:** `backend/app/reports.py`, `backend/app/main.py`, `backend/app/repository.py`, `ui/index.html`.
**Do:**
- Finalize `reports.render_comment` / the dashboard run-summary content (consistent, clear — M4).
  No standalone HTML export (R4).
- Document + enforce one naming scheme across run/case/suite/artifact ids (main.py:86,221,227).
- Fold housekeeping `_run_number` (repository.py:142) into a count query here — it's the file owner.
**Test:** `tests/test_reports.py` — the comment renderer produces the documented format for pass/
fail/mixed runs; `_run_number` returns the same values via the count query as the old list approach;
naming scheme asserted on freshly created run/case/suite ids.

## B-track (parallel — disjoint files: `skills.py`, `seed.py`, `onboard.py`, data dirs)

### B2 — Onboard cpp + gstreamer (static-only, R3 extractors, R6 two gst profiles)
**Files:** `backend/app/skills.py`, `backend/app/executor.py` (extractor seam), `test-cases/`, `seed.py`.
**Do:**
- Change `SkillProfile` from an `element_pattern` string to an **extractor function** per profile
  (R3): `extract(src) -> list[str]`. python/cpp/gst-native-c are one-liners; gst-launch is a small
  normalize-then-match function (strip `\`-newline continuations, drop `video/x-raw`/`text/x-raw`
  caps, match factories). Update `executor.extract_elements` (executor.py:208) to call the profile's
  extractor instead of `re.findall(pattern, src)`.
- Add profiles: `cpp` (Mode D, `main.cc`/`CMakeLists.txt`), `gst-launch` (Mode A, `pipeline.sh`),
  `gst-native-c` (Mode C, `main.c`/`CMakeLists.txt`) — **two gstreamer profiles** (R6), grouped
  under the gstreamer skill name in the UI.
- Onboard **5 clean prompts each** via B1 tooling (exclude camera/RTSP/YAML/placeholder). Device
  gates `skip`; static result/report shape identical to device-backed (D-13).
**Test:** `tests/test_extractors.py` — each extractor returns the exact expected element set on real
sample files (python `Element("...")`, cpp `Element var("...")`, gst-native-c
`gst_element_factory_make("...")`, gst-launch the normalize cases incl. first-element and
line-continuation). `tests/test_onboard_skills.py` — the 5+5 prompts onboard and static-grade under
mock with the identical shape to `py-01`.

### B3 — Comprehensive suites + demo suite
**Files:** `seed.py`/onboarding data, `test-cases/`.
**Do:** onboard all clean prompts per skill (python 13, cpp 12, gstreamer 16 across the two
profiles) as a comprehensive suite each; define a **1-test demo suite** = `py-01` (only case with a
hand-verified golden + a working Mode-P runner) for the first real run.
**Test:** `tests/test_suites.py` — comprehensive suites contain exactly the clean prompts (camera/
RTSP/YAML/placeholder excluded); the demo suite is exactly `py-01`; all run green under mock.

---

# Batch 3 — Device runners (C1)

## C1a — Mode A (gst-launch) runner
**Files:** `backend/app/executor.py`.
**Do:** refactor `_device_stage_mode_p` (executor.py:307) into a parametrized helper (mode letter +
script name + stdout marker set); register `DEVICE_RUNNERS["A"]`. Mode A's CLI == Mode P minus
`--phase`; `result.json` schema identical, so grading is unchanged. Generalize the stdout marker
filter per mode.
**Test:** `tests/test_mode_a.py` — a `gst-launch` case under the mock device runner produces the
same gate shape as Mode P; the real-runner dispatch selects Mode A for the gst-launch profile.

## C1b — Mode C/D (native build) runner + build-workspace wiring
**Files:** `backend/app/executor.py`, `backend/app/skills.py`, `design-v2/ENVIRONMENT.md`.
**Do:** register `DEVICE_RUNNERS["C"]`/`["D"]`, wiring the existing `deploy_mode_c/d.py` +
`workspace_setup_c/d.py` (they already exist under qimsdk-deploy references/). Add build grading
(`build_passed`, surface `build_log_path`), a phase-aware timeout (first cross-compile far exceeds
the 240s Mode-P watchdog), and a build sub-step in the UI stages. **Build host = the deploy box**
(`LINUX_WORKSTATION_*` → WSL in dev, `localhost` on the AI box later) — document in ENVIRONMENT.md.
**Test:** `tests/test_mode_cd.py` — under the mock device runner, a cpp (D) and a gst-native-c (C)
case produce correct gates including a failed-build→fail path; build sub-step appears in the run.

---

# Batch 4 — First real runs (C2, NOT mock)

## C2 — Real demo then full suite
**Files:** none (config flip + observation); `design-v2/progress/STATUS.md` update.
**Do (REAL):** with mock off, run the **demo 1-test** (`py-01`, existing Mode-P runner) first;
confirm real Claude generation + real device execution + real GitHub round-trip match what the mocks
predicted. Then a full suite.
**Test (REAL):** the demo run passes end-to-end on real infrastructure; a short checklist in STATUS.md
records the demo + full-suite results. This is the sanctioned M3 real exception.

---

# Batch 5 — Deploy (C3, HARD GATE, last)

## C3 — Deploy to `ay-300d-linux2-ai`
**Entry condition:** every task in Batches 0–4 complete, tested green, and clean. Deployment does
not begin otherwise.
**Files:** `backend/app/executor.py` (`"python"`→`python3` at the two deploy call sites,
executor.py:320,330), `backend/.env` / config for Linux paths, new `design-v2/DEPLOY.md` runbook.
**Do (REAL):**
- Fix `"python"`→`python3`; set `DEPLOY_CWD`/`SKILLS_REPO`/`DATABASE_URL` to Linux paths via config
  (no Windows-sibling defaults).
- Re-provision the self-hosted runner on the box (Linux binary, fresh registration token, systemd
  service — the current runner is Windows-ARM64, not portable).
- Install the Claude Code CLI on the host (Agent SDK launches it per generation).
- Backend + runner + device link + C/C++ build (localhost) all on the one box; persistent volumes
  for `data/eval.db`, `runs/`, `cache/skills/`, `uploads/`, deploy outputs.
- Write `DEPLOY.md`: a clean, followable runbook.
**Test (REAL):** a subagent SSHes in, follows `DEPLOY.md`, and verifies: backend up, dashboard
reachable, a mock run green on the box, then the demo real run green on the box.

---

## Housekeeping (folded in, not loose — so they don't merge-conflict)
- Async DB-write consolidation → **A0.5**.
- `_run_number` count query → **A5**.
- `Step.log_ref` removal → **A3**.
- Browser e2e → the UI smoke tests in A3/A5 (no separate loose task).
