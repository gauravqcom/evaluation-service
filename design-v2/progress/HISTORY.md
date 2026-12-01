# History — how this system got to its current shape

A chronological narrative of the whole project, start to now: what was originally planned, what
got built instead and why, each real commit in order, and the decisions made along the way. This
file is the connective tissue — for exhaustive detail on any one phase, it points to the file
that has it (`CHANGELOG.md` for commit-by-commit detail, `SIMPLIFICATION.md` for the latest
cleanup pass, `CONSTRAINTS.md` for the constraints/assumptions this history produced).

If you read one file to get oriented on this project, read this one.

---

## Phase 0 — The original design (pre-implementation), 2026-10-07

Before any code existed, a full staged design was written in `../../docs/` (`DESIGN.md`,
`ROADMAP.md`, `CONTRACTS.md`, `GLOSSARY.md`, `DECISIONS.md`) plus three static HTML mockups in
`../../mockups/`. This was a **much larger system** than what exists today. The plan was nine
stages (`docs/ROADMAP.md`):

```
Stage 0  Generate + static grade + persist + view        (MVP, no device)
Stage 1  Dataset/Suite CRUD + tags + live-filter UI
Stage 2  Device Hub (standalone REST service) + L1 "does it play"
Stage 3  Build-Workspace service + C/C++ on device
Stage 4  L2 output-correctness grading (+ human review queue)
Stage 5  Tiers + skill-scoping at trigger time
Stage 6  Optional judge LLM (separate model from the generator)
Stage 7  PR webhook trigger + CI gating
Stage 8  Device failover + human notification
Stage 9  New-device onboarding protocol
```

Key architectural commitments from that phase (`docs/DECISIONS.md`, all dated 2026-10-07):

- **D1**: a deterministic backend orchestrates the pipeline; LLM agents only generate code, never
  orchestrate.
- **D2**: every trigger (PR webhook, dashboard) produces an identical `RunRequest` — the
  orchestrator never knows its source. *(This survived — see §4 below.)*
- **D4**: devices are reached through a **standalone REST service** ("Device Hub") that owns
  locking/leasing/failover; SSH lives only inside that hub.
- **D7**: generation fan-out capped at 10 concurrent sessions, enforced by a `JobQueue` seam —
  in-process to start, a real broker (arq/Redis) later if throughput demanded it.
- **D11**: SQLite behind a `Repository` seam, swappable to Postgres later; big blobs in a
  content-addressed Artifact Store.
- **D14**: Python/FastAPI backend + **React/Vite dashboard** + SSE/WebSocket for live status.
- Also planned: named test tiers resolving to suites, a separate judge-LLM grading gate, a
  dashboard human-review queue for visual correctness, and a device-failover/notification
  protocol.

This was a genuinely large, production-shaped design — closer to NVIDIA's `SkillEvaluator`
(studied explicitly as a reference, `docs/README.md` §"Relationship to prior art") than to a
single-developer tool.

## Phase 1 — The pivot: one consolidated MVP design instead (commit `b4bb827`)

`design-v2/DESIGN.md` was written as a **single, shorter operational design** — not an
incremental edit of `docs/DESIGN.md`, a replacement scoped down to what Stage 0 alone needed.

**What got dropped or deferred, and why, even though `docs/` had already designed it:**

| Phase-0 plan | What was actually built | Why |
|---|---|---|
| Device Hub as a standalone REST service (D4) | SSH called directly from the executor, serialized by an in-process `asyncio.Lock` keyed by device label | There is **one physical device**. A standalone service with a registry, leasing, and failover exists to coordinate *multiple* devices/callers; with one device and one backend process, a lock achieves the same safety with far less to build and operate. |
| `JobQueue` broker seam, cap enforced by a queue abstraction (D7) | `asyncio.Semaphore(MAX_CONCURRENCY)` directly in the executor | The cap (10, tied to Claude API throttling) is the only requirement that materialized. D7 itself said "revisit the broker only when the real throughput target is known" and flagged that the device, not generation, is the likely bottleneck — that revisit never had a reason to happen. |
| React/Vite dashboard + SSE/WebSocket (D14) | A single `ui/index.html`, hash-routed, polling every ~2.5s | No live-collaboration or push-update requirement ever materialized that polling couldn't satisfy; a build toolchain and a second language runtime add real cost for a dashboard with a handful of views. |
| Postgres-ready storage via a `Repository` seam (D11) | Kept — SQLite via SQLAlchemy behind `Repository`, exactly as designed | This one *did* carry forward unchanged; the seam was cheap to build Stage-0-first and is still the right shape if scale ever demands Postgres. |
| Tiers, judge LLM, build-workspace service, device failover/notify, new-device onboarding (Stages 3, 5, 6, 8, 9) | Not built | None of these had a concrete forcing requirement yet: one skill is onboarded (Python, no build step needed), one device exists (no failover to design for), and no judge-model requirement has come up. They remain legitimate future work, not abandoned ideas — see `STATUS.md`. |
| L2 human-review queue for visual correctness (Stage 4) | Not built; the `frame` gate always reports `skip` | Same reason — no visual-grading requirement has been implemented yet. |

The throughline: **Phase 0 designed for a scale and topology (multiple devices, multiple
simultaneous callers, a judge model, tiered suites, native builds) that this project doesn't
have yet.** Phase 1 kept the one seam proven immediately useful (`Repository`) and the one
load-bearing promise (`RunRequest` trigger-decoupling, D2) and built the smallest version of
everything else first. `docs/` was kept, not deleted, specifically so that if the system does
grow into needing a Device Hub, a judge model, or tiers, the earlier design work isn't lost — see
`docs/README.md`'s pointer back to this folder as current truth.

## Phase 2 — Building the MVP (commits `404228e` → `f241ae4`, 2026-11-16)

In order, each one layer of the pipeline:

1. `404228e` — data model (`skill`, `test`, `golden`, `run`, `case`, `gate_result`, `step`),
   `config.py` (`.env` → process env → default precedence), `db.py`, `repository.py`, `seed.py`.
2. `eb820d7` — `SkillProfile` (the evaluator-owned per-skill contract) and the executor pipeline:
   provision → generate → **verify** (the skill's own verify script — see Phase 5, this was later
   removed) → static grade → device stage → roll-up.
3. `3a6086a` — FastAPI: the read API, `POST /api/runs`, skill upload, artifact/view serving.
4. `36febe7` — the dashboard SPA.
5. `f241ae4` — the first real onboarded test case (Python, single-stream object detection) with a
   hand-verified golden — the proof the whole pipeline produced a real answer, not just plumbing.

Full per-commit detail: [`CHANGELOG.md`](CHANGELOG.md).

## Phase 3 — Hardening under live use (commits `e16b72f`, `48be173`, 2026-11-17)

Both triggered by actually running the system against real traffic, not by review:

- `e16b72f` added named test suites (with a **virtual** `default` suite — computed as "every test
  for the skill," never a stored row, specifically so it can't go stale as tests are onboarded —
  this pattern recurs later as a deliberate project convention). In the same pass, testing the
  GitHub Actions integration live surfaced and fixed a connection-pool leak: every read handler
  opened a `SessionLocal()` and never closed it, which under sustained CI polling exhausted the
  pool and stalled the entire backend.
- `48be173` fixed two bugs found running a **real PR** through the self-hosted runner: a blocking
  `git archive` call on the async path (stalling unrelated requests during provisioning), and a
  fetch-from-`origin`-only retry that could never resolve a commit that only existed on a PR's
  fork remote.

Both of these are the pattern that recurs throughout this project: **design review surfaces some
bugs, but running the real thing against real GitHub/device traffic surfaces different ones** —
neither replaces the other.

## Phase 4 — Learning and documenting the mechanics (uncommitted teaching artifacts)

Alongside the commits above, a series of conceptual questions from the project owner drove three
teaching documents that remain in `design-v2/` today, not folded into `DESIGN.md` because they
serve a different purpose (teaching the mechanics, not specifying the system):

- **How does the Agent SDK actually get pointed at one pinned skill version, concretely — not via
  the SDK's native "skills" discovery (which would risk picking up something from a global skill
  directory), but via an absolute path to one exact `SKILL.md` named in the prompt.** This became
  [`blocks.html`](../blocks.html), built specifically as **independent evolving tabs** (explicit
  preference: each tab is a complete picture at that stage, not a diff from the last) rather than
  one long page.
- **How does the GitHub self-hosted-runner authentication actually work, concretely** — which
  credential is a human login, which is a short-lived single-use token, which is the runner's own
  persistent identity, and which is scoped to one workflow run. Named explicitly (not "a request
  token") in [`github-auth.html`](../github-auth.html): human PAT, the runner's short-lived
  single-use *registration* token, the runner's own persistent local identity
  (`.credentials`/`.credentials_rsaparams`/`.runner`), and the workflow-scoped `GITHUB_TOKEN`. Also
  covers how GitHub queues a matching job and how a self-hosted runner claims it, since that
  mechanism was a specific point of confusion.
- **One system-flow diagram, kept at one abstraction level** (not mixed with deployment topology
  or a code-file map, which an earlier diagram attempt had conflated) — now
  [`architecture-overview.html`](../architecture-overview.html).

These three pages cross-link each other and are the recommended path for understanding *how* the
Agent SDK and GitHub integration work mechanically, as opposed to `DESIGN.md`, which states *what*
the system does without re-deriving the mechanics each time.

## Phase 5 — Removing the evaluator's dependency on a skill's own verify script

Built in Phase 2 (`eb820d7`) and present through Phase 3, the executor originally ran a
`Verify artifact` step: after generation, it invoked `skill_dir/references/<verify_script>` — a
bash script owned by the skill itself, named via `SkillProfile.verify_script`.

This was deliberately removed. The call made explicitly: **"this doesn't scale"** / **"get rid of
that whole step altogether."** The reasoning that made this the right call, not just a
preference: an evaluator whose job is to independently judge a skill's output cannot trust that
same skill's *self-report* of its own correctness — that's the exact class of unverifiable claim
an independent evaluator exists to catch. (One such verify script had already caused a false
failure in this project that required editing the skill's own internals to fix — direct evidence
the self-report channel wasn't trustworthy.)

After removal, the evaluator's only trusted evidence is its own: regex-based static element
comparison against a golden, and — when a device run is requested — real device evidence
(`runs`: did it reach PLAYING; `output`: is the produced file valid). This is covered in full
code/before-after detail in `SIMPLIFICATION.md` §1, since the removal was folded into the later
simplification pass's commit-ready diff.

## Phase 6 — Full simplification pass (current working tree, not yet committed)

Prompted by an explicit request to review the whole design and codebase and simplify aggressively
while preserving actual behavior. Complete detail — every change, before/after code, and the
verification performed — is in [`SIMPLIFICATION.md`](SIMPLIFICATION.md). In narrative order:

1. Reviewed the design docs and the full backend/UI for duplication and staleness.
2. Removed the verify-script coupling (Phase 5, folded in here as the actual diff).
3. Centralized configuration (`.env` parsing, repo-root resolution) and pipeline-stage vocabulary
   that had drifted into two independently-maintained copies (executor literals vs. a UI-side
   hardcoded list — the UI's copy had already drifted, still listing the removed verify stage).
4. Collapsed three overlapping suite-resolution methods in `Repository` into one.
5. Hardened the Agent SDK generation session for the specific property this tool depends on —
   **reproducibility**: a pinned skill version should behave identically regardless of what's
   configured on the host machine running the backend. Fixed `allowed_tools` (a permission list,
   not a tool restriction) → `tools` (the actual restriction field), disabled ambient Claude
   settings and MCP config, and made an Agent SDK terminal error (hit max turns/budget, or any
   other SDK error) actually fail the case instead of silently logging "done."
6. Declared real runtime dependencies (`python-multipart`, `markdown`, `pygments`,
   `claude-agent-sdk`, `paramiko`) that the code already required but `requirements.txt` never
   listed — meaning a fresh install would only fail at first real use, not at install time.
7. Fixed a live dashboard regression (a stale reference to a removed helper function that would
   have thrown on the Runs screen) and centralized status-label logic that had been duplicated
   three times.
8. Rewrote `design-v2/DESIGN.md` end to end to describe only what exists today — removing
   descriptions that had drifted from the implementation (e.g., describing static grading as
   LLM-based when it is regex-based) and an invented `JobQueue` abstraction that was never built
   (see Phase 1's actual pivot away from that seam).
9. Verified everything *without* spending model budget or touching the real device or the live
   `data/eval.db`: Python syntax, the dashboard's embedded JS syntax, `git diff --check`, live API
   smoke tests, suite CRUD smoke tests, a no-op start-run test, and dedicated Agent SDK
   configuration/error-handling smoke tests.

## Phase 7 — Writing down the progress and history (this work)

The `design-v2/progress/` folder and `design-v2/AGENTS.md` index were added so a new agent or
person arriving at this repo doesn't have to reconstruct any of the above from commit messages
and code alone:

- `CHANGELOG.md` — one entry per commit, oldest first.
- `SIMPLIFICATION.md` — the full detail of Phase 6.
- `STATUS.md` — a point-in-time snapshot: what's shipped, what's deferred, what's designed but
  not built, known limitations.
- `HISTORY.md` (this file) — the narrative connecting all of the above, in order, with the *why*
  behind each pivot.
- `CONSTRAINTS.md` — every constraint and assumption the system currently operates under, pulled
  into one place instead of left scattered across config defaults, code comments, and design docs.
- `../AGENTS.md` — the index tying all of this together, with a recommended reading order.

---

## Where this leaves things

Everything that currently exists is described, as current truth, in `../DESIGN.md`. Everything
that was planned in Phase 0 but not built is not dead — it's deferred, explicitly, in
`STATUS.md`'s "Explicitly not done yet" / "Designed but not built" sections — to be picked back up
if and when the actual requirement that would justify it (a second device, a judge-model need, a
native-build skill) materializes. That is the same discipline Phase 0 itself set out
(`docs/ROADMAP.md`: *"introduce the interface before the implementation it hides"*) — the
difference is that this project has consistently chosen **not to introduce the interface until a
real requirement forces it**, rather than building every seam up front. Both are legitimate
engineering philosophies; this project ended up practicing the second one, deliberately, after
starting by writing the first one down.
