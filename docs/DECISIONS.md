# Decisions — the log of choices and why

This is the **thinking** behind the design: the criteria, the alternatives weighed, and the
choice made. The [DESIGN.md](./DESIGN.md) says *what* the system is; this says *why* it is that
way. Entries are dated and carry a status so this stays a living log.

> [!NOTE]
> Format per entry: **Decision** · **Alternatives considered** · **Rationale** · **Status**.
> A decision marked `firm` is a load-bearing commitment we'd only revisit on new information;
> `provisional` means it's the current best call but expected to be revisited as a later stage
> forces the question.

---

## D1 — Scripts-first control plane; agents only where they earn it
*2026-10-07 · firm*

- **Decision:** a deterministic backend orchestrates the whole run (clone, enqueue, grade,
  device-run, report). LLM agents are used **only** for code generation now (and optionally
  judging/triage later), never as the top-level orchestrator.
- **Alternatives considered:** (a) an LLM-driven top-level orchestrator that plans the pipeline
  via tools/skills; (b) a hybrid where an agent handles messy recovery/triage.
- **Rationale:** orchestration here is a known DAG. An LLM in that seat adds nondeterminism,
  cost, and debugging pain for no gain, and makes 600-case runs hard to reproduce. Determinism,
  resumability, and cost control win. (A scoped agent for *triage* remains possible later behind
  a seam, without moving the backbone.)

## D2 — Trigger decoupled from run via a single `RunRequest`
*2026-10-07 · firm*

- **Decision:** every trigger (today: a PR webhook and the dashboard submission portal) produces
  the identical `RunRequest`; the orchestrator consumes only that shape and never knows the
  source.
- **Alternatives considered:** a PR-webhook-centric core with other triggers bolted on.
- **Rationale:** this is the one genuinely hard-to-reverse choice, and the user called it out
  explicitly ("we should also be able to build versions… a submission portal where I can manually
  submit evals"). Decoupling is cheap to build now and expensive to retrofit. Stage 7 adds PR
  triggering with **zero** orchestrator edits — that's the proof the seam works. This is the
  primary anti-brittleness commitment.

## D3 — Clean-room redesign; learn from prior art, inherit none of it
*2026-10-07 · firm*

- **Decision:** build fresh. Read the existing internal harness and the deploy skill **only** to
  understand the domain; carry forward domain knowledge (how to drive `claude -p`, static-check
  logic, device run rules, KPIs, golden refs, the prompt corpus) but **not** their structure.
- **Alternatives considered:** (a) extend the existing `qca/eval` harness in place; (b) a clean
  rewrite that ignores prior assets entirely.
- **Rationale:** the user was explicit — the prior work "may be following bad design principles…
  we want a brand new clean system." But its *domain knowledge* is hard-won and real (SIGINT
  timeouts, Wayland env, benign-error filters, moov-atom checks). We keep the knowledge, drop the
  coupling, filesystem-only state, single-device assumption, and terminal-blocking review.

## D4 — Device Hub is a standalone REST service; SSH is internal; MCP is a later facade
*2026-10-07 · firm*

- **Decision:** devices are reached through a standalone REST service that owns the registry,
  health, leasing, run, collect, selection, and failover. SSH/paramiko lives **inside** the hub
  only. An MCP facade may wrap the REST API later, not now.
- **Alternatives considered:** (a) direct SSH from each worker/grader (today's approach);
  (b) an MCP server first, called as agent tools.
- **Rationale:** with one shared device and 600 runs, central **locking/leasing/failover** is
  essential, and unrestricted SSH from an agent container is a reliability and security liability
  (the reference design flags exactly this). REST is the simplest, universally callable boundary;
  MCP is an optional veneer once an agent actually needs direct device tools.

## D5 — Dataset = relational common pool + curated, versioned suites + tiers
*2026-10-07 · firm*

- **Decision:** model tests as a relational common pool with many-to-many tags; suites are
  curated, versioned selections; tiers resolve to suites.
- **Alternatives considered:** suites as folders of prompt files (today's layout).
- **Rationale:** ~600 prompts with CRUD, tag filtering, reuse across suites, and previews need a
  real pool with tags and membership — folders can't express tag filters or reuse. Versioning
  suites lets a run record exactly what it tested even after the suite is later edited.

## D6 — Pin skill version by git commit; cache by commit; load folders incl. `references/*.sh`
*2026-10-07 · firm*

- **Decision:** a run pins an exact commit of the skills repo; the provisioner clones/caches by
  commit and exposes the skill folders with their reference scripts intact.
- **Alternatives considered:** sync "latest" skills (today's `sync_skills.py`).
- **Rationale:** reproducible, comparable runs require immutability — "latest" makes two runs
  incomparable. A commit is the natural immutable key and maps directly to a PR head for CI
  (Stage 7).

## D7 — Concurrency: capped fan-out behind a `JobQueue` seam
*2026-10-07 · firm (cap) / provisional (broker)*

- **Decision:** generation fan-out is **hard-capped at 10 concurrent sessions**, enforced by a
  `JobQueue` seam. Stage 0 implements the queue as an in-process async/thread pool; a real broker
  (e.g. arq on Redis) can replace it later without changing callers. A request's
  `max_concurrency` may lower the cap but never raise it above 10.
- **Alternatives considered:** (a) unbounded/high fan-out; (b) commit to Celery/arq+Redis on day
  one; (c) threads forever with no seam.
- **Rationale:** the Claude API throttles aggressively past ~10 parallel sessions — more agents
  buys rate-limit errors and retry noise, not throughput. The cap is a firm product constraint;
  the *mechanism* behind the queue stays swappable. *Revisit the broker* only when the real
  throughput target is known (OQ4) — and note that with one device, the **device**, not
  generation, is the likely wall-clock bottleneck, so a broker may never be needed.

## D7a — No CLI trigger; PR webhook + dashboard portal are the only front doors
*2026-10-07 · firm*

- **Decision:** the service is triggered **only** by a GitHub PR webhook (Stage 7) and the
  dashboard's submission portal (which `POST`s to `/runs`). There is no first-class CLI.
- **Alternatives considered:** also ship a CLI adapter (the earlier Stage 0 plan).
- **Rationale:** the user reviewed the design and judged a CLI unnecessary — "we don't need cli
  interface… PR and the dashboard should be good." Dropping it removes a surface to maintain
  without losing any capability, since both remaining front doors build the identical
  `RunRequest`. The decoupling seam ([D2](#d2--trigger-decoupled-from-run-via-a-single-runrequest))
  means a CLI (or any other trigger) can still be added later as a pure adapter if that changes.

## D7b — Capture all session telemetry raw; strip at read time
*2026-10-07 · firm*

- **Decision:** persist **everything** a generation session exposes — the full trajectory, our
  wall-clock timing *and* the SDK's `duration_ms`/`duration_api_ms`, the complete `usage` block
  (incl. per-model `modelUsage`), `total_cost_usd`, `num_turns`, `session_id`, `service_tier`,
  `stop_reason`, `permission_denials`, derived `skill_files_read`, and a raw `sdk_result` blob for
  any field we haven't named. Reports strip down to what they need at read time.
- **Alternatives considered:** store only the subset the current reports use (what the prior eval
  harness did — a handful of token fields + duration + cost).
- **Rationale:** the user was explicit — "I prefer to have all data and strip out later if it's
  given to me, just store it." Storage is cheap; a 200-case re-run to recover an un-recorded
  field is not. The raw `sdk_result` blob future-proofs against SDK additions without a schema
  change. This directly reuses the field knowledge from the prior harness's stream parser but
  widens it from "subset" to "everything."

## D8 — Grading as ordered, uniform gates with honest statuses
*2026-10-07 · firm*

- **Decision:** grading is a pipeline of gates (`static → l1 → l2 → judge`), each with the same
  contract and the same four statuses (`pass`/`fail`/`skip`/`incomplete`). A failed gate
  short-circuits downstream gates to `skip`.
- **Alternatives considered:** (a) one opaque composite score; (b) a fixed 5-stage pipeline
  (today).
- **Rationale:** different evidence types (static vs plays vs correct vs judgment) must stay
  separable, and **"no trustworthy evidence ≠ pass"** must be structurally enforced — `skip` and
  `incomplete` can never masquerade as `pass`. A uniform gate contract makes dimensions
  pluggable and reorderable.

## D9 — Generator model and judge model are separate config blocks
*2026-10-07 · firm*

- **Decision:** `generation.model` and `grading.judge.model` are independent; the judge can be a
  stronger/different model with its own cost accounting.
- **Alternatives considered:** one model for both.
- **Rationale:** required by the brief ("can I configure a better model for the judge"). Keeping
  them separate preserves that freedom and keeps generation vs judging cost legible.

## D10 — Build/deploy split: provision-once / build-per-case / deploy — not the old `deploy_mode_*`
*2026-10-07 · provisional*

- **Decision:** separate build-workspace **provisioning** (once per run) from per-artifact
  **build** (fast, out-of-tree) from **deploy** (via the hub). Preserve the domain knowledge in
  the old mode scripts; discard their per-artifact monolithic structure.
- **Alternatives considered:** reuse the existing SSH-per-artifact `deploy_mode_{a,b,c,d,p}`
  scripts.
- **Rationale:** the user flagged the old deploy as "not very optimized." Provisioning the SDK
  once and building out-of-tree removes repeated setup, isolates failures, and makes the build
  host a provider choice (Docker / WSL / remote Linux). *Revisit* once the build-host question
  (OQ2) is answered — it determines the first provider implementation.

## D11 — Storage: SQLite → Postgres behind a repository seam; bytes in an Artifact Store
*2026-10-07 · provisional*

- **Decision:** metadata in SQLite via SQLAlchemy (portable to Postgres) behind a `Repository`
  seam; large immutable blobs (artifacts, trajectories, videos) in a content-addressed Artifact
  Store, referenced by pointer.
- **Alternatives considered:** (a) Postgres from day one; (b) everything on the filesystem
  (today).
- **Rationale:** SQLite is zero-ops for Stage 0 and the seam makes Postgres a later swap; big
  blobs don't belong in SQL. *Revisit* when concurrency/scale (OQ4) demands Postgres.

## D12 — Generation isolation: local subprocess now, Docker later, behind the worker seam
*2026-10-07 · provisional*

- **Decision:** run each generation session as an isolated local subprocess now; move to
  Docker-per-case later if isolation needs demand it. Isolation strategy is internal to the
  `GenerationWorker` seam.
- **Alternatives considered:** Docker-per-case on day one.
- **Rationale:** the prior harness already runs isolated `claude -p` subprocesses successfully;
  Docker adds real isolation but also setup cost. Keeping it worker-internal lets it harden
  without touching the orchestrator.

## D13 — Human-in-the-loop L2 is a dashboard review queue, not a terminal prompt
*2026-10-07 · firm*

- **Decision:** inherently visual correctness checks (display/RTSP output) are batched into a
  dashboard **review queue** with pre-populated hints, not a blocking terminal `input()`.
- **Alternatives considered:** the current mid-run `input()` pauses.
- **Rationale:** a service with concurrent runs cannot block on a terminal. A queue matches the
  service model and the existing batch-review intent.

## D14 — Stack: Python/FastAPI + React/Vite + SSE/WebSocket
*2026-10-07 · provisional*

- **Decision:** Python/FastAPI backend (matches the Agent SDK and device scripts), React/Vite
  dashboard, SSE/WebSocket for live GitHub-Actions/Jenkins-style status.
- **Alternatives considered:** server-rendered pages + HTMX; other backends.
- **Rationale:** FastAPI aligns with the Python agent/device ecosystem; React gives the richest
  live-status UI the brief asks for. *Revisit* only if the live-UI requirements turn out simpler
  than expected (HTMX would then reduce moving parts).

---

## Open questions (tracked; each materially changes the design)

| # | Question | Why it matters |
|---|----------|----------------|
| **OQ1** | For **L2 correctness**, will the pool carry per-test golden references/rubrics, or is L2 mostly judge + human review? | Shifts the grading center of gravity between deterministic checks and judge/human review, and sets the dataset-authoring workload. |
| **OQ2** | Where does the **C/C++ build** happen — local Docker on the service host, a WSL/Linux box, or a remote Linux workstation? | Determines the first `BuildWorkspaceProvider` implementation and the network topology to the hub. |
| **OQ3** | **Device Hub placement & auth** — same host as the eval service or a separate box on the device network? Who may call it? | Drives REST auth, the self-hosted-runner path for PR-triggered runs, and failover topology. |
| **OQ4** | **Concurrency/throughput target** — is "~200" mostly serial on one device, or 200 parallel generations with device-runs trickling through one device? | Decides when `JobQueue` must move to a broker (D7) and whether the single device is the real bottleneck. |
| **OQ5** | **Prompt format & tag taxonomy** for onboarding — the authoritative front-matter schema and tag vocabulary. | Fixes the `Test` schema, the import mapping, and the live-filter facets (Stage 1). |
| **OQ6** | **Run comparison semantics** — is the headline output "A vs B on the same suite+commit" (lift-style) or absolute pass-rate per run? | Shapes Results/Reporting and the dashboard's primary view (diff vs snapshot). |
| **OQ7** | **Judge authority** — advisory only, or can it flip a verdict / gate a PR? | Decides whether `JudgeGrader` is a reporting add-on or a true gate (Stage 6). |

These are not blocking for Stage 0. They are the questions the later stages will force, captured
now so we revisit them deliberately rather than by accident.
