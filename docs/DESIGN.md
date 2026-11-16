# Design — QIMSDK Skill Evaluation Service

> **Read me after [README.md](./README.md).** This document is written to be *read top to
> bottom*. It starts with one concrete example, builds a mental model, then goes deeper one piece
> at a time. Where a flow matters, you'll find a Mermaid diagram **and** a plain-text version of
> the same thing right below it.

> [!NOTE]
> **Scope of this iteration.** This document currently details **Stage 0 — the simplest service
> that delivers end-to-end value** (see [ROADMAP.md](./ROADMAP.md)). Later capabilities (device
> execution, build workspace, correctness grading, dataset UI, tiers, judge, CI triggering) are
> designed as **seams** here and detailed in their own iterations. Where that's the case, you'll
> see a *"Designed, not yet detailed"* marker.

---

## Table of contents

1. [One concrete example](#1-one-concrete-example) — a single test, start to finish
2. [The two-minute mental model](#2-the-two-minute-mental-model) — system context + each piece's job
3. [The nouns, related](#3-the-nouns-related) — how the glossary terms connect
4. [What happens when you start a run](#4-what-happens-when-you-start-a-run) — the end-to-end flow
5. [Stage 0 in detail](#5-stage-0-in-detail) — the simplest service, component by component
6. [The seams](#6-the-seams-why-this-wont-become-brittle) — why this won't become brittle
7. [What's deliberately deferred](#7-whats-deliberately-deferred) — and how each is already seamed
8. [Reading on](#8-reading-on)

---

## 1. One concrete example

Forget the architecture for a moment. Here is one test going through the simplest version of the
service.

**The test** (one of ~600 in the pool) is a plain-Markdown prompt:

```markdown
Create a QIM SDK `gst-launch-1.0` command for single-stream object detection
from an MP4 file, encoding the result to a file.

## Pipeline Behavior
- Decode an MP4 file using Qualcomm hardware decoder
- Run YOLOX object detection on full frames using NPU
- Overlay bounding boxes and class labels on each frame
- Encode the overlaid video and save to an output MP4 file

## Configuration
- Input:  $HOME/.../Draw_1080p.mp4
- Model:  $HOME/.../yolox_w8a8.tflite
- Backend: TFLite external delegate, HTP/NPU
- Output: encode to file at $HOME/.../obj_detect_out.mp4
```

**You start a run** — from the dashboard's **New Run** form (which simply `POST`s a
[`RunRequest`](./CONTRACTS.md#runrequest--the-trigger-agnostic-keystone) to the API). A pull
request raised against the skills repo produces the *exact same* request shape automatically; the
dashboard form and the PR webhook are just two front doors to one contract:

```jsonc
// POST /runs  — what the New Run form sends
{
  "skills":     { "commit": "8912549", "select": ["qimsdk-gstreamer-app-builder"] },
  "scope":      { "suite_id": "smoke" },
  "generation": { "model": "claude-sonnet-5", "effort": "low", "max_concurrency": 10 }
}
```

**What the service does, in order:**

1. **Pins the skill.** It clones `imsdk-skills` at commit `8912549` into a per-commit cache and
   exposes the `qimsdk-gstreamer-app-builder` folder — *including* its `references/*.sh` scripts
   and example corpus — as a read-only skill set. This exact version is what the agent will see.
2. **Spawns one isolated agent session** for this test (at most **10** sessions run at once — see
   §5.4). A headless Claude Agent SDK session, with that pinned skill loaded, is given the prompt
   and a clean working directory `runs/<run>/cases/<case>/`. It reads the skill's rules, picks a
   matching example, and writes:

   ```
   runs/<run>/cases/<case>/artifacts/
   ├── pipeline.sh      # the generated gst-launch command
   └── README.md        # pipeline-flow summary + steps to run
   ```

   The **entire trajectory** (every tool call and model turn) plus **every statistic the session
   emits** — wall-clock duration, API duration, token counts (input/output/cache), per-model
   usage, cost, turn count, session id, stop reason — are saved raw (see §5.4).
3. **Grades statically** — no device needed:
   - *Structure:* are the required files present and shaped right? (`pipeline.sh`, `README.md`,
     a Pipeline-Flow section.)
   - *Hallucination:* does the pipeline reference only real IMSDK plugins/elements from the
     skill's catalog — nothing invented?
   - *(optional) Semantic fidelity:* if a golden reference exists for this test, a judge model
     scores how close the generated pipeline is to it (0–3).
4. **Persists everything** — the result row, the artifact bundle, the trajectory, the full
   session telemetry — and links them.
5. **Shows it** on the dashboard: the run appears with one case, a green/red **static** circle,
   the duration and cost, and links to open the generated `pipeline.sh` and the full trajectory.

**What it does _not_ do yet (Stage 0):** it does not run the pipeline on a device. The device
gates (L1 "does it play", L2 "is the output correct") show as **`skip`** — explicitly *not*
`pass`. That capability arrives in Stage 2, behind an interface that already exists today (see
[§6](#6-the-seams-why-this-wont-become-brittle)).

That's the whole loop: **pin → generate → grade → persist → show.** Everything else in this
document is either a deeper look at one of those five steps, or a later capability that slots into
the same loop.

---

## 2. The two-minute mental model

At the highest level, the service is a **deterministic control plane** that turns a
*trigger-agnostic request* into *evidence about generated code*. Agents do the creative work
(generation, and later judging); scripts do everything else.

```mermaid
flowchart LR
  subgraph Triggers["Triggers — all produce the same RunRequest"]
    PR["PR webhook"]
    Portal["Dashboard<br/>submission portal"]
  end

  RR(["RunRequest"])
  PR --> RR
  Portal --> RR

  RR --> ORCH["Run Orchestrator<br/>(deterministic)"]

  ORCH --> PROV["Skill-Version<br/>Provisioner<br/>(pin commit)"]
  ORCH --> GEN["Generation Workers<br/>(headless agents, max 10)"]
  ORCH --> GRADE["Grading gates<br/>static → L1 → L2 → judge"]
  ORCH --> REP["Results and<br/>Reporting"]

  GEN --> ART["Artifact Store"]
  GRADE -. "device gates" .-> HUB["Device Hub<br/>(REST, standalone)"]
  REP --> DASH["Dashboard + API<br/>(live status)"]

  HUB -. "SSH internal only" .-> DEV["Physical devices"]

  classDef stub stroke-dasharray: 5 5;
  class HUB,DEV stub;
```

```
   PR webhook ┐   dashboard portal ┐
              ▼                     ▼
            ┌──────────  RunRequest  ──────────┐   (one shape, all triggers)
            └────────────────┬──────────────────┘
                             ▼
                   ┌───────────────────┐
                   │  Run Orchestrator │  deterministic — no LLM here
                   └──┬─────┬─────┬─────┬──┘
         ┌────────────┘     │     │     └─────────────┐
         ▼                  ▼     ▼                   ▼
  Skill-Version      Generation  Grading gates     Results &
  Provisioner        Workers     static→L1→L2→judge Reporting
  (pin commit)       (≤10 agents)    │                 │
         │               │           │ device gates    ▼
         │               ▼           ▼ (dashed=Stage2+) Dashboard + API
         │           Artifact    Device Hub (REST, standalone)   (live status)
         │           Store            │
         │                            ▼  SSH internal only
         └───────────────────────► Physical devices
```

**The one-sentence job of each piece:**

| Piece | Its one job |
|-------|-------------|
| **Trigger adapters** | Turn any external event (a PR, a dashboard submission) into the same `RunRequest`. |
| **Run Orchestrator** | Drive a `RunRequest` through the whole pipeline, deterministically. It orchestrates — it never itself calls a model, SSHes, or builds. |
| **Skill-Version Provisioner** | Produce an immutable, pinned-by-commit skill set for the run. |
| **Generation Workers** | Run one isolated headless agent per case (**≤10 at once**); emit artifacts + trajectory + full telemetry. |
| **Grading gates** | Produce a layered, honest verdict (static now; device + judge later). |
| **Artifact Store** | Hold the immutable evidence (files, trajectories, logs, outputs). |
| **Device Hub** | *(Stage 2+)* Own devices behind a REST API — lease, run, collect, fail over. |
| **Results & Reporting** | Roll per-case results into a per-run report with links. |
| **Dashboard + API** | Submit runs and show it all live, GitHub-Actions/Jenkins style. |

Two ideas carry the whole design:

- **The trigger is decoupled from the run.** A PR and a dashboard submission both build the
  identical `RunRequest`, and the orchestrator never knows which. *This is why we can add any new
  front door later — another portal, a schedule, a webhook — without touching the core.*
- **No trustworthy evidence ≠ pass.** Every grading gate can say `skip` or `incomplete`. A
  missing device or an unconfigured judge produces those — never a silent green.

---

## 3. The nouns, related

The [glossary](./GLOSSARY.md) defines the terms; this shows how they connect. Read it as
"a *run* fans out into *cases*, each case produces *evidence*, evidence becomes a *result*,
results roll up into a *report*."

```mermaid
flowchart TD
  RR([RunRequest]) --> RUN[Run]
  SV["Skill version<br/>(pinned commit)"] --> RUN
  SUITE["Test suite<br/>(frozen @ version)"] --> RUN
  POOL[(Common pool<br/>of tests)] -->|curated into| SUITE

  RUN -->|fans out into| CASE["Case<br/>(test × skill-version)"]
  CASE --> GS["Generation session<br/>(headless agent)"]
  GS --> AB["Artifact bundle<br/>(+ trajectory + cost)"]

  AB --> GATES{Grading gates}
  DRUN["Device run<br/>(via hub)"] -. "Stage 2+" .-> GATES
  AB -. "needs build" .-> DRUN
  GATES --> RESULT[Result]
  RESULT --> REPORT[Run report]

  classDef later stroke-dasharray: 5 5;
  class DRUN later;
```

```
            RunRequest
                │
   skill version│   test suite ◄── curated from ── Common pool of tests
   (pinned)     │   (frozen @ version)
                ▼
               Run ──fans out into──► Case  (one per test × skill-version)
                                        │
                                        ▼
                             Generation session (headless agent)
                                        │
                                        ▼
                             Artifact bundle (+ trajectory + cost)
                                        │
                   ┌────────────────────┤
                   │ (Stage 2+, if needed)
                   ▼                    ▼
             Device run ─────────► Grading gates ──► Result ──► Run report
             (via hub)             static→L1→L2→judge
```

**What this tells you:** the **case** is the center of gravity. Everything upstream (request,
skill version, suite) exists to define cases; everything downstream (artifacts, device runs,
gates, results, report) is evidence *about* cases. A case always produces a result, even if that
result is "generation failed" or "device evidence incomplete."

---

## 4. What happens when you start a run

Here is the full Stage 0 flow — the detailed version of the example in §1. Device and build steps
are drawn dashed because they are seamed-but-stubbed in Stage 0.

```mermaid
flowchart TD
  START([RunRequest arrives]) --> RESOLVE["Resolve: tier/suite → frozen test list<br/>+ which skills"]
  RESOLVE --> PIN["Provision skill set<br/>(clone @ pinned commit, verify, cache)"]
  PIN --> CREATE["Create Run + Case rows<br/>(snapshot config)"]
  CREATE --> BUILDQ{"Any case<br/>needs a build?<br/>(C/C++)"}
  BUILDQ -. "Stage 3+" .-> PROVWS["Provision build workspace ONCE<br/>(pull + install SDK/toolchain)"]
  BUILDQ -->|"Stage 0: no"| ENQ
  PROVWS -.-> ENQ["Enqueue a generation job per case<br/>(≤10 run concurrently)"]

  ENQ --> GEN["Generation worker<br/>(headless agent, isolated workdir)"]
  GEN --> SAVE["Save artifact bundle<br/>+ trajectory + full telemetry"]
  SAVE --> STATIC["Static gate:<br/>structure + hallucination<br/>(+ semantic fidelity if golden exists)"]

  STATIC --> PASSQ{"Static<br/>passed?"}
  PASSQ -->|no| SHORT["Downstream gates → skip"]
  PASSQ -->|yes| NEEDBUILD{"This case<br/>needs a build?"}

  NEEDBUILD -. "Stage 3+ (C/C++)" .-> BUILD["Build in the run's workspace<br/>(compile artifact → aarch64 binary)"]
  NEEDBUILD -->|"gst-launch / python:<br/>no build"| DEVQ
  BUILD -. "build ok" .-> DEVQ{"Device<br/>required?"}
  BUILD -. "build fails" .-> SHORT

  DEVQ -. "Stage 2+" .-> DRUN["Device run via Hub<br/>(deploy binary/script → run)<br/>→ L1 plays → L2 correct"]
  DEVQ -->|"Stage 0: null runner"| SKIP["L1/L2 → skip (not pass)"]

  DRUN -.-> JUDGEQ
  SKIP --> JUDGEQ{"Judge<br/>enabled?"}
  SHORT --> JUDGEQ
  JUDGEQ -. "Stage 6+" .-> JUDGE["Judge gate<br/>(separate model)"]
  JUDGEQ -->|"Stage 0: no"| RESULT
  JUDGE -.-> RESULT["Write Result"]

  RESULT --> REPORT["Roll up into Run report"]
  REPORT --> DONE([Dashboard shows live status + exit code])

  classDef later stroke-dasharray: 5 5;
  class PROVWS,BUILD,DRUN,JUDGE later;
```

```
RunRequest arrives
  │
  ├─ Resolve tier/suite → frozen test list, and which skills
  ├─ Provision skill set: clone @ pinned commit, verify, cache
  ├─ Create Run + Case rows; snapshot the full resolved config
  │
  ├─ Any case needs a build (C/C++)?                        [Stage 3+]
  │     └─ yes → provision build workspace ONCE (pull + install SDK/toolchain)
  │
  ├─ For each case → enqueue a generation job (≤10 concurrent):
  │     ├─ headless agent session in an isolated workdir, pinned skill loaded
  │     ├─ save artifact bundle + full trajectory + full session telemetry
  │     ├─ STATIC gate: structure + hallucination (+ semantic fidelity if golden exists)
  │     │     └─ static failed → downstream gates = skip
  │     ├─ static passed → does THIS case need a build?
  │     │     ├─ gst-launch / python → no build, go straight to device
  │     │     └─ C / C++  [Stage 3+] → BUILD in the run's workspace → aarch64 binary
  │     │           ├─ build fails → downstream gates = skip
  │     │           └─ build ok  → continue to device
  │     └─ device required?
  │           ├─ [Stage 0] null device runner → L1/L2 = skip (NOT pass)
  │           └─ [Stage 2+] device run via Hub: deploy (binary or script) → run
  │                 → L1 plays → L2 correct
  │                 └─ [Stage 6+] judge enabled? → judge gate (separate model)
  │
  ├─ Write Result per case
  ├─ Roll up into a Run report (pass rates, cost, by-skill, by-tag, evidence links)
  └─ Dashboard shows live status; run returns an exit code
```

**What this means:** the flow is a straight line with honest branch points. In Stage 0 the dashed
boxes are skipped and their gates report `skip`. When Stage 2/3/6 land, the *same* flow lights up
those boxes — no restructuring, because the decision points (`needs build?`, `device required?`,
`judge enabled?`) and the seams behind them already exist.

**On the two build-related steps** (they are easy to conflate):

- **Provision workspace** happens **once per run**, up front — pull and install the SDK/toolchain
  so a compiler is ready. It does *not* compile anything.
- **Build in the workspace** happens **per C/C++ case**, after that case's code is generated —
  compile *this case's* generated source into an aarch64 binary, then hand the binary to the
  device run.

So the full per-case path for a C/C++ case is **generate → static-grade → build → deploy+run**,
and the expensive SDK setup is paid once and reused by every build in the run. (`gst-launch` and
Python cases skip the build step entirely and deploy their script directly.)

---

## 5. Stage 0 in detail

The smallest service, component by component. Each is a single responsibility behind an
interface.

### 5.1 Trigger adapters → RunRequest

One real entry point in Stage 0: the dashboard's **New Run** form, which `POST`s to the
**`/runs`** endpoint. The adapter does one tiny job — validate inputs and build a
[`RunRequest`](./CONTRACTS.md#runrequest--the-trigger-agnostic-keystone), with **no business
logic** beyond mapping and auth. The PR-webhook adapter (Stage 7) is the second front door and
reuses the exact same contract, which is what lets it be added later with zero changes to anything
downstream. (There is deliberately **no CLI** — a PR and the dashboard portal cover every way we
want to start a run.)

### 5.2 Run Orchestrator

The deterministic heart. Given a `RunRequest` it: resolves the suite to a frozen test list,
calls the provisioner, creates the `Run` and `Case` rows with a config snapshot, enqueues one
generation job per case, drives each case's artifacts through the grading gates, and triggers the
report. It **orchestrates only** — it never calls a model, never SSHes, never builds. Everything
expensive or external is delegated through a seam, which is what makes the orchestrator small,
testable, and resumable.

### 5.3 Skill-Version Provisioner

Given `{repo, commit, select[]}`, it produces an immutable local skill set: clone/fetch at the
pinned commit, verify the commit, and expose the selected skill folders **with their
`references/*.sh` scripts and example corpus intact** (the agents need those). Results are cached
by commit so repeated runs on the same version are fast. This replaces any notion of "use the
latest skills" — immutability is what makes two runs comparable.

### 5.4 Generation Workers (+ JobQueue)

One **headless Claude Agent SDK session per case**, each in its own clean workdir
`runs/<run>/cases/<case>/`, with the pinned skill set available. Model and effort come from the
request.

**Fan-out is hard-capped at 10 concurrent sessions.** The Claude API will throttle beyond that,
so running more agents at once buys nothing but rate-limit errors and noisy retries. The
`JobQueue` seam enforces the cap: a run with 200 cases still only ever has 10 sessions in flight,
the rest queued. (`max_concurrency` in the request may lower this but not raise it above the
ceiling — see [D7](./DECISIONS.md#d7--concurrency-capped-fan-out-behind-a-jobqueue-seam).)

**Capture everything, strip later.** Each session's full evidence is persisted raw — we would
rather store a field we never use than discover after a 200-case run that we didn't record it.
That means:

- the **complete trajectory** (every tool call / model turn as streamed JSON), stored verbatim;
- **wall-clock duration** measured by us around the session, *and* the SDK's own `duration_ms`
  and `duration_api_ms` (so we can separate thinking/tool time from API time);
- the **full `usage` block** — `input_tokens`, `output_tokens`, `cache_creation_input_tokens`,
  `cache_read_input_tokens`, and the per-model `modelUsage` breakdown;
- **`total_cost_usd`**, **`num_turns`**, **`session_id`**, **`service_tier`**, **`stop_reason`**,
  and any **`permission_denials`**;
- a derived **`skill_files_read`** list (which reference files the agent actually opened — a
  coverage/cost signal);
- plus **whatever other fields the SDK result event carries**, kept in a raw `sdk_result` blob so
  nothing is lost even if we haven't named it yet.

See the [generation telemetry contract](./CONTRACTS.md#generation-job--result) for the stored
shape. Concurrency lives behind the `JobQueue` seam (in-process pool now; a broker later if ever
needed — but note a single device, not generation, is the likely bottleneck). Isolation is
internal to the worker — local subprocess now, Docker later
([D12](./DECISIONS.md#d12--generation-isolation-local-subprocess-now-docker-later-behind-the-worker-seam)).

### 5.5 Grading — static gate only (behind the gate seam)

Stage 0 ships the first gate of the pipeline. It is a **pure function of the artifact bundle** —
no device:

- **Structure** — required files present and correctly shaped (entry point, README with a
  Pipeline-Flow section, etc.).
- **Hallucination** — every plugin/element/module referenced exists in the pinned skill's
  catalog; nothing invented.
- **Semantic fidelity** *(optional, config-gated)* — if a golden reference exists for the test, a
  model scores closeness (0–3). This is the one place Stage 0 may call an LLM for grading; it is
  off unless configured.

All three return the uniform
[gate result](./CONTRACTS.md#grading-result-uniform-across-gates) (`pass`/`fail`/`skip`/
`incomplete`). The later gates (L1, L2, judge) are **registered but backed by stubs** that return
`skip` — so the pipeline shape is final from day one.

### 5.6 Persistence + Artifact Store

Metadata (tests, suites, runs, cases, results, artifact pointers) lives in **SQLite via
SQLAlchemy**, behind a `Repository` seam that makes Postgres a later swap. Heavy immutable
bytes — artifact files, trajectories, logs, and later device outputs/videos — live in a
**content-addressed Artifact Store** (local filesystem now), referenced by pointer. The database
stays small; evidence stays linkable.

### 5.7 Dataset bootstrap

A one-time import brings the ~600 Markdown prompts into the common pool, deriving tags from their
path (`skill:*`, `category:ai|multimedia`, `artifact:gst-launch|c-app|cpp|python`, I/O hints). A
single built-in **"smoke"** suite and read-only pool browsing are enough for Stage 0; full
CRUD/tags/filter UI is Stage 1.

### 5.8 Minimal dashboard + API

A runs list; a run detail view with one row per case showing the **static** gate as a
green/red/grey circle (grey = `skip`/`incomplete`), the cost, and links to open the generated
files and the full trajectory. Live-ish status via polling in Stage 0, upgraded to SSE/WebSocket
as the device stages make runs long-lived.

---

## 6. The seams — why this won't become brittle

The user's explicit worry: *"don't design it to be brittle… by having clean good interfaces we
will be able to support such requests."* Stage 0 pays that cost up front by defining every major
seam now, even where the implementation behind it is trivial or a stub.

| Seam | Stage 0 implementation | What it absorbs later — with no core change |
|------|------------------------|---------------------------------------------|
| `TriggerAdapter → RunRequest` | dashboard `POST /runs` | PR webhook, scheduled runs, other portals (Stage 7) |
| `SkillVersionProvisioner` | git clone + cache by commit | shallow/partial clones, mirrors, other artifact repos |
| `JobQueue` | in-process pool, **cap 10** | arq/Redis or another broker if ever needed (D7) |
| `GenerationWorker` | local subprocess | Docker-per-case isolation (D12) |
| `ArtifactStore` | local filesystem | blob/object storage |
| `Grader` (gate) | static gate + stub gates | L1, L2, judge gates (Stages 2/4/6) |
| `BuildWorkspaceProvider` | *(not in Stage 0)* | provision-once / build-per-case for C/C++ (Stage 3) |
| `DeviceRunner` | `NullDeviceRunner` (→ skip) | `HubDeviceRunner` calling the REST hub (Stage 2) |
| `Repository` | SQLite | Postgres |

The rule — **introduce the interface before the implementation it hides** — means every later
stage is "add an implementation behind an existing seam," never "retrofit a seam into code that's
already load-bearing." That is the concrete meaning of "not brittle" here.

> [!NOTE]
> **On revisiting decisions.** The seams also make it cheap to *change our minds*. Several
> decisions in [DECISIONS.md](./DECISIONS.md) are marked `provisional` precisely because a later
> stage (or a shift in requirements) is expected to force the question — storage engine,
> concurrency broker, build host, even the UI stack. When that happens we swap the implementation
> behind the seam and log a new dated decision, rather than reworking the system.

---

## 7. What's deliberately deferred

Everything below is **designed as a seam in Stage 0** and **detailed in its own later iteration**
(see [ROADMAP.md](./ROADMAP.md)). None of it requires reshaping the Stage 0 core.

- **Device Hub + L1 "does it play"** *(Stage 2 — Designed, not yet detailed.)* A standalone REST
  service owning the device registry, health, leasing, run, collect, and (later) failover. The
  eval side already calls it through the `DeviceRunner` seam; Stage 0 just wires the null
  implementation.
- **Build Workspace + C/C++ on device** *(Stage 3.)* Provision an SDK/toolchain **once per run**,
  then **build each C/C++ case's generated code** into an aarch64 binary out-of-tree, and deploy
  the binary via the hub. The orchestrator already has both decision points — "does any case need
  a build?" (provision) and "does this case need a build?" (compile) — Stage 0 just always answers
  "no."
- **L2 output correctness** *(Stage 4.)* Deterministic checks where possible plus a dashboard
  review queue for visual correctness — never a terminal-blocking prompt.
- **Dataset/Suite CRUD + tags + live filter UI** *(Stage 1.)*
- **Tiers + skill scoping at trigger** *(Stage 5.)*
- **Judge / evaluator LLM** *(Stage 6.)* A separate, possibly stronger model behind a judge gate.
- **PR trigger + CI gating** *(Stage 7.)* A new adapter + a status reporter; the proof that the
  trigger decoupling works.
- **Device failover + human notify, and new-device onboarding** *(Stages 8–9.)*

---

## 8. Reading on

- The exact data shapes: **[CONTRACTS.md](./CONTRACTS.md)**
- The staged plan and what each stage adds: **[ROADMAP.md](./ROADMAP.md)**
- Why it's shaped this way, and the open questions: **[DECISIONS.md](./DECISIONS.md)**
- As each component is detailed, it will get its own file under `components/`, and shared diagrams
  will move to `diagrams/` (single source per diagram, Mermaid + ASCII). Those folders appear as
  the design grows — this iteration keeps everything in these top-level files for easy reading.
