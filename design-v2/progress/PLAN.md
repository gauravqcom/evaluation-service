# PLAN.md — forward work (grounded + design-reviewed)

> **Status: DESIGN-REVIEWED AND SETTLED, 2026-11-30.** Scope/decisions were frozen, then grounded
> against the real codebase by five read-only review passes, then independently re-examined for
> simplicity/necessity (the "Design review" section). All forks resolved: **R6 = two gstreamer
> profiles, R7 = backend posts the PR comment, R4 = drop the HTML export, R5 = park prod-scale.**
> The design is final; the next step is to expand each Part A/B/C item into the ordered
> files-to-touch + acceptance-test microtasks for the subagent fan-out.

Dated 2026-11-30. End goal: a plan detailed enough that **subagents execute every phase without
the owner interfering**, where **every agent's output is verified by tests** before it's trusted.

---

## The final system, in one picture

One always-on Linux box runs **one FastAPI backend process** (SQLite + files on disk) serving a
**dependency-free single-file dashboard**. The core loop is unchanged and sound:

```
test prompt + pinned skill version
  → generate app (Claude Agent SDK)
  → static grade (extract elements, compare to golden)
  → optional device deploy/run
  → persist gates/steps/artifacts/telemetry → dashboard + PR comment
```

Everything external the system depends on — **Claude generation, git provisioning, the device
runner, and GitHub** — sits behind a small swappable seam with a **real** implementation and a
**mock** implementation, chosen by configuration. That one pattern is what makes the whole system
(including the GitHub PR flow) runnable end-to-end in seconds, deterministically, with no real
model/device/network — which is the precondition for trusting unattended agent work.

Three builder skills are evaluated (python, cpp, gstreamer), each onboarded static-grade-first with
a small clean prompt set, then comprehensive suites. GitHub PRs trigger evals; results land on the
PR and the dashboard. Reads are open to anyone; writes require GitHub sign-in. Queued runs can be
cancelled, finished runs re-run within an hour.

**Simplicity verdict:** the domain model (skill → test → golden; suite; run → case → gate/step) is
minimal and each noun has one job — keep it. The web-service shape is justified by the live-status,
history, PR, and suite-management requirements — not over-built. The design review below **removes**
one over-built requirement, **parks** one speculative one, and **generalizes** three special-cases
into their simpler general form. Net: the plan gets smaller and cleaner, not bigger.

---

## Design review — every major decision, questioned

Independent re-examination for simplicity / necessity / best design. Each row is a decision I
either keep, cut, park, or redesign, with the reason. All are now resolved (R6/R7 were the two
architecture forks the owner confirmed; R4/R5 the two recommendations accepted).

| # | Decision examined | Verdict |
|---|---|---|
| **R1** | Cancel a *running* case (kill the live device subprocess mid-run) | **CUT — big simplification.** Your actual words were "cancel the ones **in the queue** if I accidentally triggered." That's queued-cancel only: mark not-yet-started cases cancelled before the concurrency gate admits them. The genuinely hard part the grounding flagged — interrupting a blocking SSH/subprocess inside a worker thread — **isn't required at all.** An in-flight case just finishes (or we abandon its result). This removes the single hardest piece of the run-control work. |
| **R2** | Mock mode as a global `if MOCK:` flag threaded through the code | **REDESIGN to a seam/factory.** The four external deps become tiny interfaces resolved to real-or-mock in one place by config — not conditionals scattered across `executor.py`. This is both the clean design and the only sane way to make the device run and the whole GitHub round-trip mockable. |
| **R3** | `SkillProfile.element_pattern` as a single regex string | **GENERALIZE to an extractor function.** Proven on real files: gst-launch **cannot** be one regex (misses the first element, misses elements after `\`-newline continuations, captures `video`/`text` caps as fake elements). python/cpp/gst-native-c are one-line functions; gst-launch is a small normalize-then-match function. A per-profile `extract(src)->list[str]` generalizes cleanly; the regex string was a special case that doesn't. |
| **R4** | A standalone exportable HTML run report (this was *my* add in the old D-10) | **RESOLVED → CUT.** The dashboard run page already shows everything and is shareable by URL; the PR comment is the CI surface. A separate export artifact has no clear consumer. "Very clear reports" means making the dashboard + PR comment clear and consistently named — not a third artifact. |
| **R5** | Production-scale storage/queue (Postgres / broker) as a planned phase | **RESOLVED → PARK.** No forcing requirement exists: one box, one device, in-process `asyncio` + SQLite is exactly right for this. The real multi-process blocker is the process-local locks, not SQLite — and nothing needs multi-process yet. Revisit only when it hurts, same shelf as frame grading. |
| **R6** | gstreamer modeled as one skill (it emits **two** artifact types: gst-launch `pipeline.sh` and native-C `main.c`, graded differently, deployed differently — Mode A vs Mode C) | **RESOLVED → SPLIT into two profiles.** The evaluator's natural unit is "one entry file, one extractor, one deploy mode" = one `SkillProfile`. Two profiles (`gst-launch`, `gst-native-c`) keep `SkillProfile` dead-simple with zero `if artifact_type` branching anywhere; the dashboard groups them under the one gstreamer skill name. |
| **R7** | GitHub reporting: the self-hosted runner polls run status and posts the PR comment (current live design) | **RESOLVED → BACKEND owns reporting.** The backend knows when a run finishes and holds all the data; it renders the comment (same renderer the dashboard uses) and posts it via a `GitHubReporter` seam. The runner's only job becomes "on PR ready → `POST /api/runs`." Deletes the runner's polling loop; makes the entire PR flow mock-testable in-process. Cost accepted: backend stores a GitHub token with PR-write. |
| **R8** | Executor's DB writes via scattered synchronous `SessionLocal()` helpers on the async path | **FOLD a fix into A0.** Already a known event-loop-stall risk; under mock, many fast cases will actually trigger it. Consolidate into one async-safe write path while we're building the foundation — not as a loose housekeeping task that would merge-conflict with live work. |

**Decided as best-practice (you delegated these; stated so they're on record):**
- **Mock outcomes are selectable** — pass / fail-missing-element / device-fail / cancelled — so every
  gate status, verdict, and *animated state transition* in the UI is testable under mock without
  real runs. (A mock run that always passes can't test the fail/incomplete UI.)
- **First clean prompt sets exclude the awkward prompts** — camera/RTSP (no repeatable input),
  YAML-config prompts (elements live in a `.yaml`, not the entry file → static extraction sees
  zero → false fail), and `*_placeholder` prompts (custom pre/postprocess, no clean golden source).
  These get handled later, not in the initial 5-per-skill onboarding.
- **DB path becomes config** (`DATABASE_URL`-style key; today the engine is built at import against a
  fixed path) and **seed becomes non-destructive for a throwaway DB**, so the test harness can't
  clobber the live `data/eval.db`.
- **External deps get documented** (new `ENVIRONMENT.md`): `imsdk-skills/` is a *separate gitignored
  clone* (the provision source + the deploy scripts), and `../modelonboarding-demo/` is an external
  sibling holding device creds + deploy outputs. Both are load-bearing and invisible from a fresh
  clone — every phase trips on this until it's written down.

---

## Meta-requirements (apply to every phase)

- **M1 — Subagent-executable.** Repo holds enough written context to execute a phase from the plan +
  repo alone. Missing context ⇒ documenting it is a microtask.
- **M2 — Everything is tested.** Every microtask ships tests that prove it; not "done" until green.
- **M3 — Mock-first.** No test requires real Claude, a real device, or the real GitHub round-trip.
  Real execution happens only at the very end, and even then a **demo variant runs one test** first.
- **M4 — Clarity.** Reports, naming (runs/cases/suites/artifacts), and state transitions are
  unambiguous and consistent.
- **M5 — Best practices** fill any detail the owner didn't specify.

---

## Architecture: the swappable-seam pattern (R2) — the backbone of the whole plan

Four external dependencies, each a tiny interface with a real + mock implementation, resolved once
by config. This is the structural change everything else leans on.

| Seam | Real impl (today, in code) | Mock impl (new) |
|---|---|---|
| `Generator` | `executor.generate()` → `claude_agent_sdk.query(...)` | writes a realistic entry file whose elements match the chosen outcome's golden; returns believable cost/turn telemetry |
| `Provisioner` | `executor.provision()` → `git archive`/`fetch` | returns a fixture skill dir containing `SKILL.md`; no git |
| `DeviceRunner` | `executor.DEVICE_RUNNERS[mode]` → SSH/subprocess to deploy scripts | returns `(runs, output)` statuses + drops a canned `device-io/result.json` with the real keys (`playing_reached`, `output_file_size`, `failure_reason`) |
| `GitHubReporter` | (doesn't exist yet) posts PR comment/status | records "what comment would be posted" for assertion |

The mock vs real choice is a config default (`EVAL_MOCK`) plus a **persisted per-run override** —
persisted because the executor reloads the `Run` from the DB and never sees the request dict
(grounding finding), so the flag must live on the `Run` row (added via the existing additive-migration
helper), not just in config. Mocks are **realistic** (D-3): the *real* static grader, gate roll-up,
reports, and UI state machine all run on mock output — we test the pipeline, not the plumbing.

---

## Part A — Wiring (build + prove all machinery under mock)

- **A0 — Foundations.** (a) The four-seam refactor + mock implementations with selectable outcomes;
  (b) `pytest` harness in `backend/tests/`, mock-by-default, with an isolated throwaway DB (DB-path
  config + non-destructive seed); (c) baseline agent-readiness docs (`ENVIRONMENT.md`,
  `MOCK_MODE.md`, `TESTING.md`, `DEVELOPING.md`); (d) consolidate the executor's DB writes into one
  async-safe path (R8). **Gate: the mock pytest suite is green before anything fans out.**
- **A1 — Device health-check** logic that blocks a run from starting against a bad/unreachable device
  (hooks `start_run`; mock-testable). The *real* device bring-up runbook is Part C.
- **A2 — GitHub PR automation.** The `GitHubReporter` seam + backend-rendered PR comment (R7)
  + the trigger workflow(s): Type 1 per-PR eval on **ready-for-review**, re-runnable on the
  draft→ready transition and via an explicit manual re-run, debounced so rapid pushes don't each fire;
  Type 2 manual (`workflow_dispatch`) comprehensive/release suite. **Fully tested under the mocked
  GitHub flow** — no real runner or PR.
- **A3 — Dashboard & run control.** Trigger; **cancel queued cases** (R1 — the easy, sufficient form);
  **retry** (new run, same request, ~1hr-after-completion window then the control greys out);
  best-practice suite/test management UX; clear **animated state-transition** icons. Dependency-free
  single-file UI stays (R-keep).
- **A4 — Auth.** GitHub OAuth; reads fully open, writes/deletes/triggers gated — with an explicit
  loopback/service-token exemption so the runner's unauthenticated trigger call still works.
- **A5 — Reports & naming.** The shared comment/summary renderer (consumed by A2 and the dashboard —
  built early so A2 isn't blocked), plus a documented, consistent naming scheme across
  runs/cases/suites/artifacts. (No standalone HTML export — R4.)

## Part B — Onboarding (real content, static-grade-only, still mock-tested)

- **B1 — Test-onboarding tooling.** A non-destructive "add one test + golden" path (today only
  Suites can be created via API; tests/goldens are seed-only). Goldens are **harvested
  deterministically** from each skill's `references/pipeline-cache/` reference artifacts using that
  profile's extractor — no device, no Claude — then human-confirmed. Built before B2 so B2 uses it.
- **B2 — Onboard cpp + gstreamer (static-only).** New `SkillProfile`s with **extractor functions**
  (R3): cpp (Mode D), plus gst-launch (Mode A) and gst-native-c (Mode C) as two profiles (R6).
  **5 clean prompts each** (excluding camera/RTSP/YAML/placeholder). Device gates `skip`;
  the static result/report shape is **identical** to a device-backed run (D-13) so nothing
  downstream can tell them apart.
- **B3 — Comprehensive suites + demo suite.** All clean prompts per skill as a comprehensive suite;
  a **1-test demo suite** (`py-01`, the only case with a hand-verified golden and a working runner)
  for the first real run in Part C.

## Part C — Real execution + device runners + deployment

- **C1 — Device runners.** Mode A first (a near-drop-in mirror of the existing Mode P runner — same
  CLI minus `--phase`, same `result.json` schema). Then Mode C/D (native build) — a bigger
  integration that needs the build-workspace scripts wired in. **The C/C++ cross-compile build host
  is the same always-on box we deploy to (`ay-300d-linux2-ai`), not a separate third machine** — so
  `LINUX_WORKSTATION_*` points at WSL during dev now, and at that box (effectively `localhost` from
  the co-located backend) later. This keeps the topology to two machines (backend+build host, and
  the device), matching the existing CONSTRAINTS model. Split A from C/D — very different effort.
  Writable/provable under mock before real hardware.
- **C2 — First real runs.** Flip mock off: demo 1-test first, then a full suite — confirming real
  generation, device execution, and the GitHub round-trip behave as the mocks predicted. (The demo
  uses the existing Mode-P python case, so C2 does **not** wait on C1.)
- **C3 — Deploy to `ay-300d-linux2-ai` (the genuine last task — HARD GATE).** This runs **only after
  everything else — all of Part A, all of Part B, C1, and C2 — is built, tested green, and clean.**
  Nothing about deployment starts while anything upstream is unfinished or failing. Move backend +
  runner + device link to the always-on box. Real fixes needed: `"python"`→`python3` in the two
  deploy call sites; `DEPLOY_CWD`/`SKILLS_REPO` paths from Windows-sibling defaults to configured
  Linux paths; the runner is Windows-ARM64 today so it's a **re-provision** (Linux binary, fresh
  registration token, systemd not `run.cmd`), not a copy; Claude Code CLI installed on the host.
  Clean documented runbook; a subagent SSHes in to perform + verify.

## Parked (no forcing requirement — revisit only when real)
- **Production-scale storage/queue** (R5): Postgres / broker. In-process SQLite + asyncio fits today.
- **Frame grading**: visual-correctness. Always `skip` today.
- **YAML-config & placeholder prompts**, **camera/RTSP prompts**: onboard once the clean sets work.

---

## Fan-out batch structure

The hard serialization floor is **A3→A4→A5** (all edit `main.py` + `ui/index.html`). The biggest
schedule win is running the **entire B content track in parallel with it** (B only depends on A0).

- **Batch 0 — Foundation (gate the rest).** A0: seams+mocks+harness+DB-path+write-consolidation, and
  baseline docs. Nothing fans out until the mock pytest suite is green.
- **Batch 1 — Disjoint parallel.** A1 (health), A2 (GitHub seam + workflows — disjoint `.github/` +
  the shared renderer stub from A5), B1 (onboarding tooling).
- **Batch 2 — Two tracks.** A-track *serial* on the shared UI/api files: A3 → A4 → A5. B-track
  *parallel*: B2 → B3.
- **Batch 3 — Device.** C1 (Mode A, then Mode C/D).
- **Batch 4 — Real runs, NOT mock.** C2 (real runs: demo 1-test, then a full suite).
- **Batch 5 — Deploy (HARD GATE, last).** C3 to `ay-300d-linux2-ai`. **Entry condition: every item
  in Batches 0–4 is complete, tested green, and clean.** Deployment never begins while anything
  upstream is unfinished or failing — it is strictly the final act.

Housekeeping is folded into whichever item owns the file (DB-write fix → A0; `_run_number` → A5;
`Step.log_ref` drop → A3) so loose tasks don't merge-conflict with live Part-A work.

---

## Simplicity guardrails (the governing principle: nothing to learn, nothing unnecessary)

The owner's standing rule: the design must be simple and clean enough that working on it requires
learning nothing new — no new framework, no new concept, no cleverness. Every microtask is checked
against these before it's written:

- **One pattern, used everywhere.** The four-seam real/mock swap (R2) is the *only* new structural
  idea in the whole plan. Everything else reuses what's already here: a `SkillProfile` entry, a
  FastAPI route, a `Repository` read method, a function in `executor.py`, a view in the one-file UI.
  If a task wants to introduce a second new concept, that's a signal to simplify instead.
- **No new runtime, language, or heavy dependency.** UI stays one dependency-free HTML file. Backend
  stays FastAPI + SQLAlchemy + SQLite. No React, no broker, no ORM migration tool, no new service.
- **Config over cleverness.** Where something must vary (mock vs real, DB path, Linux paths), it's a
  plain config value with an obvious name — not a plugin system or abstraction layer.
- **Delete before adding.** R1 (no live-cancel), R4 (no export artifact), R5 (no Postgres) were all
  removals. A phase that's getting complicated should first be checked for a requirement to drop.
- **Each noun keeps one job.** skill / test / golden / suite / run / case / gate / step already each
  do exactly one thing. No new nouns unless a requirement truly has no home.

If any microtask can't be expressed within these guardrails, that's a design smell to resolve by
simplifying the requirement — not by adding machinery.

> Pointer, not a question: if a second device, judge model, or tiers ever become real, the larger
> original design in `../../docs/` already worked these out (see `HISTORY.md` Phase 1).
