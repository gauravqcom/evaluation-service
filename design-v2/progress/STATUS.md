# Status snapshot — 2026-11-30

What exists, what runs, what's still pending. For the "why" behind any design decision, see
[`../DESIGN.md`](../DESIGN.md); for how we got here, see [`CHANGELOG.md`](CHANGELOG.md) and
[`SIMPLIFICATION.md`](SIMPLIFICATION.md).

## Autonomous build pass (branch `build/evaluator-full`) — everything except deploy

The full `PLAN.md`/`MICROPLAN.md` was executed on this machine, tested at every step, up to (not
including) the deploy to `ay-300d-linux2-ai`. **81 tests pass, mock-by-default.** Committed in
batches:
- **Batch 0** — four-seam real/mock architecture (`seams.py`/`mocks.py`), `pytest` harness
  (isolated throwaway DB, `EVAL_MOCK`), per-run `mock` column, DATABASE_URL config, async-safe DB
  writes, readiness docs.
- **Batch 1** — A1 device health gate; A2 backend-owned PR reporting (`reports.py`/`github.py` +
  `.github/workflows/eval-pr.yml`/`eval-release.yml`); B1 non-destructive test-onboarding tool +
  `POST /api/tests`.
- **Batch 2** — A3 cancel(queued)/retry(1h window); A4 GitHub-OAuth auth (reads open, writes gated,
  loopback/service-token exemption); A5 shared run-report renderer + `/api/runs/{id}/report`; the
  dashboard UI for all of A3/A4/A5 (cancel/retry/summary/auth-bar/animated states); B2 extractor
  functions + cpp/gst-launch/gst-c profiles (this part is solid and unaffected below). B2/B3 also
  onboarded 15 cpp/gst-launch/gst-c tests by harvesting goldens from same-topic reference
  artifacts — **this data is now known-provisional, see the correction below.**
- **Batch 3** — C1 device runners for all four modes (P/A/C/D), shared `_grade_result`, build-phase
  + `build_passed` gate for C/D, `python`→`python3`.
- **Batch 4 (C2)** — verified *ready*: real-mode seam wiring confirmed, Claude SDK importable, live
  uvicorn server drives a full mock run + report end-to-end over HTTP. Real Claude/device runs
  themselves happen on the box (no device attached here).

## Correction (2026-12-02): the 15 onboarded test goldens are provisional, not real

Owner review found the B1 harvesting approach (match a prompt to a same-topic reference file,
extract its elements as the golden) was never actually verifying the reference file implements
that exact prompt — and separately, several onboarded prompts render to a display (no file
output), so there's nothing repeatable to grade. **The 15 cpp/gst-launch/gst-c tests are a
placeholder data set only** — enough for the pipeline wiring to execute against, not a trustworthy
evaluation. `py-01` remains the one real, human-verified golden (generated → run on device →
verified → frozen — the correct process). Full corrected process is in
[`PLAN.md` Part B](PLAN.md). **Redoing these 15 is the next real work item, not yet started.**

**Remaining: redo B2 onboarding properly, then C3 deploy** (the hard-gated last task, runbook in
[`../DEPLOY.md`](../DEPLOY.md)).

Known caveats carried forward: stale `gst` skill row in the dev `data/eval.db` (fresh-seed on
deploy); `gst-c-07` golden is noisier than the rest; `datetime.utcnow()` deprecation warnings
(pre-existing, harmless).

## Shipped and working

- **Pipeline**: provision pinned skill → generate app (Claude Agent SDK) → static grade →
  optional device deploy/run → persisted steps/gates/case/run. Verified live, including through a
  real GitHub Actions PR (commits `e16b72f`, `48be173`).
- **Skill sourcing**: pinned git commit (`cache/skills/<sha8>/...`) or content-hashed zip upload
  (`uploads/<upload_id>/`). Both resolve to one absolute dir containing `SKILL.md` before the
  executor ever runs.
- **Onboarded skill**: `qimsdk-python-app-builder` (deploy Mode P). One test case onboarded:
  `test-cases/.../01-single-stream-object-detection/` with a hand-verified golden.
  `qimsdk-gstreamer-app-builder` and the C/C++ builder are scaffolded in comments in
  `app/skills.py` but not onboarded (no device runner yet for gst-launch Mode A; C/C++ additionally
  needs a build-workspace stage that doesn't exist yet).
- **Test suites**: named subsets (`Suite`/`suite_test` tables) plus a virtual `Default` suite
  (every test for the skill, computed on the fly — never a stored row, so it can't go stale).
  Full CRUD via API + dashboard Suites tab.
- **Dashboard**: hash-routed SPA — Runs, New Run, Run detail, Case detail (prompt, config, files,
  device output, live step logs), Suites, Help. Polls run/case endpoints roughly every 2.5s while
  active.
- **GitHub integration**: a self-hosted Actions runner, colocated with the device, calls the same
  `POST /api/runs` the dashboard uses, polls for completion, and comments/sets status on the PR.
  Verified against a real PR.
- **Simplification pass**: complete in the working tree, not yet committed. Full detail in
  [`SIMPLIFICATION.md`](SIMPLIFICATION.md).

## Explicitly not done yet

Tracked in `design-v2/DESIGN.md` §10 "Next work":

1. Frame grading (visual correctness) — the `frame` gate always reports `skip` today; no
   perceptual-compare or reviewer flow exists.
2. A golden-authoring flow — today a golden is hand-assembled by a person (see the first onboarded
   test case for what that looks like); there's no tool that generates one.
3. Device setup/onboarding and health checks beyond what's needed for the one Mode-P runner.
4. More onboarded skills and deploy-mode runners (gst-launch Mode A is the natural next one — no
   build step, same shape as Mode P).
5. Test-onboarding automation for prompts and goldens (today: manual, one at a time).
6. Authentication/roles — there is currently no auth layer; the runner-to-backend call relies on
   loopback-only trust. Fine for one trusted host, not fine beyond that.
7. Production-scale storage/queue choices (Postgres, a real job queue) — intentionally deferred
   until the in-process SQLite + `asyncio.create_task` model actually stops fitting; no evidence
   yet that it needs to change.

## Designed but not built

- **`PR_AUTOMATION.md`**: release vs. PR test suites (per skill, with specific prompt selections
  already enumerated against real files in `imsdk-skills/sample-prompts/`), the two-workflow
  trigger pattern (`eval-pr.yml` on every non-draft push, `eval-release.yml` on manual dispatch),
  and an `agents-check.yml` design (deterministic bot checks for metadata/skills.json/SPDX
  headers/secrets/BM25-retrievability, plus one genuinely AI-judgment check against `AGENTS.md`'s
  structural rules). None of the three workflow files exist in this repo yet — this is a reviewed
  design, not yet implemented.

## Known limitations, stated plainly (not papered over)

- No authentication between the self-hosted runner and the local FastAPI backend — loopback trust
  only.
- `Step.log_ref` (a column for a streamed-log-file reference) is defined but unused; all current
  logs go through the inline `log_json` field instead.
- Executor DB-write helper functions open/commit/close a session synchronously per call and can be
  invoked from async code — a potential event-loop stall under heavy concurrent live-logging that
  hasn't been load-tested.
- `Repository._run_number()` computes a run's display index by loading every sibling run for the
  skill — fine at current volumes, would need a count/sequence approach at scale.
- No browser-driven end-to-end test of the dashboard has been performed; verification to date is
  API-level plus embedded-script syntax checks.
