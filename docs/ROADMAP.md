# Roadmap — the staged plan

The service is designed **simplest-first**. Each stage adds exactly one coherent capability and
introduces its interface *before* the implementation that hides behind it. A stage may ship a
trivial or stubbed implementation — as long as the **seam** it introduces is the real one later
stages keep.

> [!IMPORTANT]
> **The guiding rule:** *introduce the interface before the implementation it hides.*
> Stage 0 defines every major seam (`RunRequest`, `JobQueue`, `Grader`, `DeviceRunner`,
> `ArtifactStore`, `Repository`). Everything after Stage 0 is "add an implementation behind an
> existing seam," never "retrofit a seam into working code." That is what keeps the system from
> becoming brittle.

---

## Stage map at a glance

```mermaid
flowchart LR
  S0["Stage 0 (MVP)<br/>Generate + static grade<br/>+ persist + view"] --> S1["Stage 1<br/>Dataset/Suite<br/>CRUD + tags + filter UI"]
  S1 --> S2["Stage 2<br/>Device Hub<br/>+ L1 does-it-play"]
  S2 --> S3["Stage 3<br/>Build Workspace<br/>+ C/C++ on device"]
  S3 --> S4["Stage 4<br/>L2 output<br/>correctness"]
  S4 --> S5["Stage 5<br/>Tiers +<br/>skill scoping"]
  S5 --> S6["Stage 6<br/>Judge LLM<br/>(separate model)"]
  S6 --> S7["Stage 7<br/>PR trigger +<br/>CI gating"]
  S7 --> S8["Stage 8<br/>Device failover<br/>+ notify human"]
  S8 --> S9["Stage 9<br/>New-device<br/>onboarding protocol"]
```

```
Stage 0  Generate + static grade + persist + view        (MVP, no device)
   │
Stage 1  Dataset/Suite CRUD + tags + live-filter UI
   │
Stage 2  Device Hub (standalone REST) + L1 "does it play"
   │
Stage 3  Build-Workspace service + C/C++ on device
   │
Stage 4  L2 output-correctness grading
   │
Stage 5  Tiers + skill-scoping at trigger time
   │
Stage 6  Optional judge / evaluator LLM (separate model)
   │
Stage 7  PR webhook trigger + CI gating
   │
Stage 8  Device failover + human notification
   │
Stage 9  New-device onboarding protocol (low priority)
```

---

## Stage detail

Each stage lists its **goal**, what it **adds**, the **interfaces** it introduces, and what
stays **stubbed** behind a seam.

### Stage 0 / MVP — "generate, validate statically, persist, show"

- **Goal:** the smallest service that answers *"did this skill change move the needle?"* end to
  end, for one small suite, through one trigger — **without a device**.
- **Adds:**
  - The `RunRequest` contract and the dashboard **`POST /runs`** trigger adapter wired to it.
    (The PR-webhook adapter is Stage 7; both build the identical request. No CLI — see
    [D7a](./DECISIONS.md#d7a--no-cli-trigger-pr-webhook--dashboard-portal-are-the-only-front-doors).)
  - **Skill-Version Provisioner** — clone the skills repo at a **pinned commit**, verify it,
    expose the skill folders (with `references/*.sh`) as a read-only skill set.
  - **Generation Workers** — one headless Claude Agent SDK session per case; configurable model
    and effort; **fan-out hard-capped at 10** (API throttling); **capture all session telemetry
    raw** — full trajectory, wall-clock + SDK timing, complete usage, cost, session metadata, and
    a raw `sdk_result` blob (see [D7b](./DECISIONS.md#d7b--capture-all-session-telemetry-raw-strip-at-read-time)).
  - **Static grading only** — file-presence/structure checks, hallucinated-plugin check, and an
    optional (config-gated) LLM semantic-fidelity check against a golden reference.
  - **Persistence** (SQLite via SQLAlchemy) and an **Artifact Store** (local filesystem).
  - **Dataset bootstrap** — import the ~600 Markdown prompts into the pool with path-derived
    tags; a single built-in "smoke" suite; read-only pool browse.
  - **Minimal dashboard** — a New Run form, runs list, run detail with per-case rows, links to
    artifacts and trajectory, static grade, duration/cost/token totals.
- **Interfaces introduced:** `TriggerAdapter → RunRequest`, `SkillVersionProvisioner`,
  `JobQueue` (cap 10), `GenerationWorker`, `ArtifactStore`, `Grader` (ordered gates),
  `DeviceRunner`, `Repository`, `ResultsReporter`.
- **Stubbed behind seams:** `DeviceRunner` = `NullDeviceRunner` (marks L1/L2 `skip`, never
  `pass`); build workspace, suite CRUD UI, tags filter UI, tiers, PR trigger, judge-as-default,
  failover/notify, onboarding.

> Stage 0 is the subject of the detailed design in [DESIGN.md](./DESIGN.md). Everything below is
> summarized here and detailed in its own iteration.

### Stage 1 — Dataset/Suite service: CRUD, tags, live-filter UI
- **Goal:** make the common pool and suites first-class and user-managed.
- **Adds:** full CRUD on tests and suites (API + UI); many-to-many tags; live filter by
  tag/category with select-all / select-individually; prompt preview on add and in suite view
  (expandable, lazy-loaded so a 200-prompt suite doesn't blow up the screen); onboarding via API
  and manual UI with a validated Markdown + front-matter format; suite versioning.
- **Interfaces:** `DatasetService`, `SuiteService`. The orchestrator consumes a **frozen** suite
  snapshot, never the live pool.

### Stage 2 — Device Hub (standalone) + L1 "does it play"
- **Goal:** first real on-device signal — the highest-value capability after generation.
- **Adds:** the Device Hub as its own REST service (registry, health, lease/renew/release,
  deploy, run, read-state, collect-logs, pull-files; SSH/paramiko entirely internal). The eval
  side gets a `HubDeviceRunner`. Grading gains **L1 (plays)**. Only the no-build artifact types
  (gst-launch, Python) run here.
- **Interfaces:** Device Hub REST contract; `DeviceRunner.run() → DeviceRunResult`; lease
  lifecycle.

### Stage 3 — Build-Workspace service + C/C++ on device
- **Goal:** bring the two native builders to full L1 by compiling once per run and reusing.
- **Adds:** a Build-Workspace service that provisions a toolchain/SDK **once per run** (startup
  step, only if C/C++ cases are present) and builds artifacts into binaries out-of-tree. Clean
  three-way split: `provision(once) / build(per-case) / deploy(via Hub)` — explicitly **not** the
  old monolithic per-artifact SSH deploy scripts.
- **Interfaces:** `BuildWorkspaceProvider` (provision/build/teardown), `BuiltBinary`,
  Hub `deploy_binary`.

### Stage 4 — L2 output correctness grading
- **Goal:** move from "it plays" to "the output is right."
- **Adds:** L2 graders consuming pulled device outputs — deterministic/domain checks where
  possible (valid finalized MP4, expected overlay metadata, frame counts, detection sanity) and
  a **dashboard review queue** for inherently visual correctness (replacing any terminal-blocking
  prompt), with pre-populated hints.
- **Interfaces:** `Grader` L2 gate; `ReviewQueue` + `ReviewVerdict`; task-type-keyed correctness
  check plugins.

### Stage 5 — Tiers + skill-scoping at trigger
- **Goal:** let the trigger pick depth and breadth.
- **Adds:** named tier definitions resolving to suites; run scoping to one skill or a group.
  Mostly `RunRequest` fields + resolution logic + UI controls.
- **Interfaces:** `TierResolver`.

### Stage 6 — Optional judge / evaluator LLM
- **Goal:** add a (possibly stronger) model to assess results, separate from the generator.
- **Adds:** a `JudgeGrader` gate with its own model config; advisory or gating via config.
- **Interfaces:** `JudgeProvider`; judge result schema. Agent-model and judge-model remain two
  independent config blocks.

### Stage 7 — PR trigger + CI gating
- **Goal:** automatic evaluation on skill-repo changes, as a merge signal.
- **Adds:** a GitHub PR webhook adapter mapping a PR event → `RunRequest` (pinned to PR head
  commit; tier by change size/labels); a `StatusReporter` posting a check back to the PR.
  **Validates the decoupling claim** — a whole new trigger with zero orchestrator edits.
  A self-hosted runner / network path to the Hub is required (a GitHub-hosted runner cannot reach
  an internal device).
- **Interfaces:** `TriggerAdapter` (PR); `StatusReporter`.

### Stage 8 — Device failover + human notify
- **Goal:** survive a bad/unreachable device without a human babysitting the run.
- **Adds:** health-driven device selection; on failure → mark `unhealthy`, **notify a human**
  (Teams webhook + email to `gaurmeht@qti.qualcomm.com`), lease another device if available,
  requeue affected device-runs. Recovery is manual (physical restart) → Hub re-admits after a
  passing health check.
- **Interfaces:** `DeviceSelector` + `FailoverPolicy` (internal to Hub); `Notifier`.

### Stage 9 — New-device onboarding protocol (low priority)
- **Goal:** a repeatable, documented path to admit a new device type (IQ8075-EVK, Ubuntu builds,
  future boards).
- **Adds:** a standard onboarding protocol — copy models/labels/media, run capability + health
  check, register a `DeviceDescriptor`, mark ready. Idempotent, scriptable, driven by a
  per-device-type profile.
- **Interfaces:** `OnboardingProtocol`, `DeviceProfile`.

---

## How this file is used

- Treat the stage order as **value × dependency**, not a rigid contract. If a requirement shifts,
  a stage can be re-scoped or re-ordered — the seams are what protect us when that happens.
- Each stage, when designed in detail, gets a `components/*.md` file and a dated entry in
  [DECISIONS.md](./DECISIONS.md).
