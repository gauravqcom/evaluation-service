# DEVELOPING.md — developer map

## 1. The executor pipeline, function-by-function

Everything below is `backend/app/executor.py` unless noted. The orchestration entry point is
`run_executor(run_id)` (line 524): load the `Run`, fan out `_run_case()` over all its cases with
`asyncio.gather`, sum per-case telemetry onto the `Run` row, then call `seams.report(run)` for the
trigger notification (swallowing any exception — "reporting must never fail a completed run").

`_run_case(case_id, run)` (line 420) is the real pipeline, one case at a time, gated by the
module-level `SEM = asyncio.Semaphore(config.MAX_CONCURRENCY)` (line 31, acquired at line 421) so
at most `MAX_CONCURRENCY` cases generate/grade concurrently:

1. **`seams.provision(run, profile, run.source_kind, run.resolved_sha)`** (line 438, in a thread
   via `asyncio.to_thread` — it shells out to git) → real `provision()` (line 138) dispatches to
   `_provision_upload()` (line 150, for content-hash uploads) or `_provision_git()` (line 158,
   `git archive` into `cache/skills/<sha8>/<folder>/`, see `ENVIRONMENT.md` §1).
2. **`seams.generate(...)`** (line 447, awaited directly — it's already async) → real
   `generate()` (line 205): opens a `claude_agent_sdk.query()` session with an explicit
   `ClaudeAgentOptions` (model/effort/cwd/tools/env — reproducible, no ambient settings), streams
   assistant/tool-use messages into both the live `Step` (via `_append_step`) and a
   `trajectory.ndjson` file, and raises if the SDK's `ResultMessage.is_error`. One retry on a
   transient failure (`for attempt in (1, 2)`, lines 445-456).
3. A safety net relocates the entry file if the agent wrote it into a subfolder (lines 458-465),
   then `gen_ok` is checked by file existence (line 466) — no entry file is a hard failure.
4. **`static_grade(workdir, golden_elems, profile)`** (line 275, called directly — pure/fast, no
   thread needed) → calls `extract_elements()` (line 267), which runs `profile.extractor(src)`
   (the per-skill regex-or-function from `skills.py`, see §3) and splits results into
   `imsdk`/`opensource` by `profile.imsdk_prefixes`. Missing-vs-extra is a set diff against the
   golden, excluding the module-level `PLUMBING = {"queue", "capsfilter", "identity", "tee"}`
   (line 33) — plumbing elements never count as "missing core".
5. **`seams.device_stage(...)`** (line 481, in a thread — it SSHes/subprocesses) → real
   `device_stage()` (line 341) dispatches by `profile.deploy_mode` through the
   `DEVICE_RUNNERS` dict (line 318, only `"P"` registered, line 416). A mode with no runner
   returns `("skip", "skip")`, not a failure — "we genuinely have no evidence, not evidence of
   failure" (line 345's comment). The device stage itself is serialized per physical device via
   `_device_lock(config.DEVICE_LABEL)` (line 477, an `asyncio.Lock` from the `_DEVICE_LOCKS` dict,
   line 39) — generation and grading stay fully parallel; only the device touch is exclusive.
6. Gate roll-up (lines 490-496): `static` must be `"pass"`, and `runs`/`output` must each be
   `"pass"` or `"skip"`, for the case to verdict `"pass"`.
7. Any exception anywhere in the above is caught (line 497): steps still `"running"` are marked
   `"fail"` with the error appended to their log; if no step was even running yet (e.g. an
   unregistered skill profile), a synthetic `"Error"` step is added instead of a mysteriously
   blank failure.

`device_health()` (line 321) is a separate pre-run check, not part of `_run_case` — it's called
from `main.py`'s `start_run()` before any `Run`/`Case` row exists, to refuse `POST /api/runs` with
a 503 rather than let every case fail slowly against a dead device.

## 2. The DB-write helpers, and why serialized

`_write(fn)` (line 56) runs a `(session) -> result` callback inside one short transaction, holding
a module-level `threading.Lock` (`_DB_WRITE_LOCK`, line 53) for the duration. This bounds the
executor to one open session at a time and — critically — makes the read-modify-write in
`_append_step` (read `log_json`, append, reassign) race-free under concurrent cases, since
SQLAlchemy sessions aren't safe to share or interleave.

Thin wrappers over `_write`, all in `executor.py`:

- `_set_case(case_id, **kw)` (line 75) — `setattr` arbitrary `Case` columns.
- `_add_step(case_id, name, ordn, status, lines, dur_ms=None)` (line 83) — insert a finished Step.
- `_start_step(case_id, name, ordn) -> int` (line 89) — insert a `"running"` Step, return its id
  for later appends.
- `_append_step(step_id, newlines)` (line 97) — the live-log read-modify-write.
- `_finish_step(step_id, status)` (line 106) — flip a running Step to its final status.
- `_add_gate(case_id, gate, status, evidence)` (line 112) — insert a `GateResult`.

**Gotcha:** `_awrite(fn)` (line 70) — an `asyncio.to_thread`-offloading async variant of `_write`
— is defined but has **zero call sites** anywhere in the codebase (confirmed by grep). The
per-case writer calls above (`_set_case`, `_add_step`, `_add_gate`, `_finish_step`) all run
synchronously, directly on the event-loop thread. Only the genuinely slow I/O —
`seams.provision`/`seams.device_stage` — is wrapped in `asyncio.to_thread` at its call site in
`_run_case` (lines 438, 481), not the DB writes themselves. `design-v2/progress/STATUS.md` flags
this as a known, untested potential event-loop stall under load; if you're adding a new writer
in a hot path, prefer following the existing synchronous pattern unless you've measured a
problem — don't assume `_awrite` is the sanctioned async path, since nothing currently uses it.

## 3. How to add a skill

Skills are driven entirely by `backend/app/skills.py` — "nothing in the executor, grader, or API
should ever hardcode a skill's folder name, entry filename, or deploy mode" (module docstring).

1. Add a `SkillProfile` entry to `skills.PROFILES`:
   ```python
   SkillProfile(
       skill_id="...",                      # short id used in the API/DB (Run.skill_id, etc.)
       folder="...",                        # folder under imsdk-skills/skills/prod/
       entry_files=("main.py", "README.md"), # [0] is primary_entry; generation must write all of these
       deploy_mode="P",                     # qimsdk-deploy mode letter: A/P/C/D
       extractor=my_extractor,              # callable(src: str) -> list[str]
       imsdk_prefixes=("qti", "v4l2"),      # optional, defaults shown
   )
   ```
2. Write the `extractor`. If the element syntax is a single regex capture, use the
   `_by_regex(pattern)` helper (`skills.py:26-28`, see `extract_python`/`extract_cpp`/
   `extract_gst_c` for examples). If it isn't — `extract_gst_launch` (`skills.py:42-73`) is the
   worked example: gst-launch pipelines need line-continuation joining, first-element handling
   (no leading `!`), and filtering out caps strings like `video/x-raw` that look like element
   names but aren't. Write a plain function when a regex can't express the rule.
3. If `deploy_mode` has no entry in `executor.DEVICE_RUNNERS` yet (today only `"P"` is
   registered, line 416), the device stage will honestly report `("skip", "skip")` rather than
   fail — fine for static-grade-only onboarding, but add a runner
   (`_device_stage_mode_p()`, line 354, is the template) once device execution for that mode
   matters. The deploy-mode scripts for A/C/D already exist under
   `imsdk-skills/skills/prod/qimsdk-deploy/references/` (see `ENVIRONMENT.md` §1) — wiring a
   runner means calling the right `deploy_mode_*.py`, not writing new deploy logic.
4. Add a test case for the new skill (see §4) so there's something to run it against.

## 4. How to add a test + golden

Two ways today, both idempotent by `(skill_id, slug)` via `backend/app/onboard.py`:

- **`POST /api/tests`** (`main.py:72-89`) — body: `skill_id`, `slug`, `title`, `prompt`, `meta`
  (dict, e.g. `{"output_files": [...]}`), optional `golden_elements`
  (`{"imsdk": [...], "opensource": [...]}`). Delegates straight to `onboard.onboard_test()`.
- **`onboard.onboard_test(skill_id, slug, title, prompt_text, meta, golden_elements=None,
  cache_artifact_path=None)`** (`onboard.py:79`) directly, e.g. from a script.

This writes the on-disk layout seed.py's `py-01` originally established —
`test-cases/<skill-folder>/<NN-slug>/prompt.md` + `meta.json` — then inserts/updates a `Test` row
(id `f"{skill_id}-{NN:02d}"`) and a `Golden` row. Golden precedence (`onboard.py:90-91`): an
explicit `golden_elements` wins; else `cache_artifact_path` is harvested via
`onboard.harvest_golden()` (`onboard.py:70-76`, which runs the skill's own `profile.extractor`
over the reference file — the exact function `static_grade` uses, so a harvested golden is
consistent with how the app will later be graded); else the test is created anyway with an empty
golden and `needs_golden: true` in the response, so onboarding is never blocked on having a golden
in hand yet.

Re-calling with the same `(skill_id, slug)` updates the existing dir/rows in place
(`created: false` in the response) rather than creating a duplicate — see
`backend/tests/test_onboard.py::test_onboard_is_idempotent`.

`seed.py`'s `_populate()` remains the original hardcoded demo path (`py-01`,
`seed.seed()`/`seed_if_empty()`) — still how the one demo test gets its data today, but no longer
the only way to add a test.

## 5. Where each seam lives

See `MOCK_MODE.md` for the full seam/outcome/realism-contract writeup. Quick map:

| Seam | Switch | Real | Mock |
|---|---|---|---|
| Generator | `seams.generate()` (`seams.py:45`) | `executor.generate()` (line 205) | `mocks.generate()` |
| Provisioner | `seams.provision()` (`seams.py:35`) | `executor.provision()` (line 138) | `mocks.provision()` |
| DeviceRunner | `seams.device_stage()` (`seams.py:59`) | `executor.device_stage()` (line 341) | `mocks.device_stage()` |
| GitHubReporter | `seams.report()` (`seams.py:69`) | `executor.report()` (line 517) → `github.post_run_comment()` | `mocks.report()` |

## 6. Gotchas

- **`datetime.utcnow()` deprecation warnings are pre-existing**, throughout `executor.py` (e.g.
  lines 422, 496, 513, 532) and `models.py` (line 83, the `Run.started_at` default). Python
  3.12+ warns on this; it's a known, not-yet-addressed cleanup, not a new bug if you see the
  warning in test output.
- **`Run.mock` must be a persisted column, not an in-memory flag** (`models.py:78`). The executor
  reloads `Run` fresh from the DB at every stage (`run_executor`, `_run_case` each call
  `SessionLocal(); s.get(models.Run, ...)`); it never holds onto the original request dict. If the
  mock selector weren't a column, mock intent would be lost the moment the HTTP request handler
  returned.
- **`seams.py` lazily imports `executor`/`mocks` inside each function body**, not at module top
  (`seams.py:13-14`). `executor.py` imports `seams` at its own module load (line 22); a top-level
  `import executor` in `seams.py` would cycle. Follow the same lazy-import pattern if you add a
  fifth seam.
- **`Step.log_ref` (`models.py:127`) is defined but unused.** All step logs currently go through
  the inline `log_json` column; `log_ref` was reserved for an eventual streamed-log-file
  reference that hasn't been built.
- **`Run.origin`/`pr_repo`/`pr_number`** (`models.py:79-81`) exist alongside `mock` but are a
  separate concern (PR-trigger coordinates for `github.post_run_comment()`, see
  `ENVIRONMENT.md` §3's `GITHUB_TOKEN` row) — don't conflate them with the mock outcome selector
  when reading `Run` rows.
