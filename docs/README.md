# QIMSDK Skill Evaluation Service — Design Docs

This folder is the **original pre-implementation design archive** for a service that evaluates the
three Qualcomm IMSDK code-generation skills. For the current implemented system, start with
[`../design-v2/DESIGN.md`](../design-v2/DESIGN.md). Keep this archive for its deeper rationale,
contracts, and illustrative mockups; it is not the current operational specification.

The design covered these skills:

- `qimsdk-gstreamer-app-builder` — generates `gst-launch` pipelines and native C sample apps
- `qimsdk-cpp-app-builder` — generates C++ apps against the `qti::` SDK API
- `qimsdk-python-app-builder` — generates Python apps against the `qimsdk` package

Each skill turns a natural-language prompt into **runnable IMSDK code** that must build and
run on real Qualcomm Linux devices. This service answers one question, repeatably and at scale:

> **When a skill changes, did the generated code get better, worse, or stay the same —
> on paper, on build, and on the device?**

> [!NOTE]
> These are **design documents written before the code**. They describe the system we intend to
> build so that implementing them would produce the service. They are deliberately written to be
> *read*, not just referenced: concrete examples first, diagrams everywhere, depth last.

---

## Read in this order

The docs use **progressive disclosure** — each one assumes you read the previous. If you only
have five minutes, read §1 and §2 of `DESIGN.md` and stop; you will have the mental model.

| # | Read | Why |
|---|------|-----|
| 1 | **[DESIGN.md](./DESIGN.md) §1 — One concrete example** | See a single test go from prompt → generated code → checks → report. Concrete before abstract. |
| 2 | **[DESIGN.md](./DESIGN.md) §2 — Two-minute mental model** | The system-context diagram and the one-sentence job of each piece. |
| 3 | **[GLOSSARY.md](./GLOSSARY.md)** | The ~15 nouns the rest of the docs lean on (run, case, suite, tier, lease, gate…). |
| 4 | **[ROADMAP.md](./ROADMAP.md)** | What is designed to exist *now* (Stage 0) vs. what is deferred and stubbed. Tells you what's real. |
| 5 | **[CONTRACTS.md](./CONTRACTS.md)** | The `RunRequest` keystone and the core data shapes. The stable boundaries. |
| 6 | **[DESIGN.md](./DESIGN.md) §3+** | The deeper walkthroughs, one component at a time. |
| 7 | **[DECISIONS.md](./DECISIONS.md)** | *Why* it is shaped this way — alternatives weighed, choices made. |

As components become real, each gets its own file under `components/`, and shared diagrams
live under `diagrams/`. Those folders are introduced as the design grows — see `ROADMAP.md`.

---

## See it, don't just read it

Three self-contained HTML mockups make the system concrete. Open them in any browser (no server
needed):

| Open | What it is |
|------|------------|
| **[`../mockups/walkthrough.html`](../mockups/walkthrough.html)** | An **animated architecture walkthrough**. Hit *Submit dummy run* and watch one `RunRequest` flow through every component step by step, with narration and playback controls. **Click any box to zoom into its internals** (inputs, outputs, and the seam behind it). Start here — it teaches the whole system in ~2 minutes. |
| **[`../mockups/architecture.html`](../mockups/architecture.html)** | A **structural architecture map** — the *modules* as blocks, the *interface/contract* on each edge, colour-coded by what's live vs. stubbed in Stage 0. **Click any module to zoom inside it** and see its internal parts wired together, with a side panel giving its responsibility, public interface, dependencies, and status. This is the system's shape, not its flow. |
| **[`../mockups/dashboard.html`](../mockups/dashboard.html)** | A **dummy dashboard** in the GitHub-Actions/Jenkins style: runs list, run detail with per-case gate circles, a case drill-down showing the full raw telemetry, a New Run form, the prompt pool with tag filtering + expandable previews, suites, the device hub, and the L2 review queue. This is how the service will *look*. |

> The mockups are illustrative — static dummy data, no backend. They exist to make the design
> tangible and to agree on look-and-feel before any code is written.

---

## How these docs are built (and why they look the way they do)

Four conventions, chosen deliberately:

1. **Example-first.** Every major section opens with a concrete case before any abstraction.
2. **Diagram-heavy, with fallbacks.** Every important flow is a [Mermaid](https://mermaid.js.org/)
   diagram **and** a plain-text ASCII fallback immediately below it, because not every viewer
   renders Mermaid.
3. **Staged, simplest-first.** The design starts from the smallest service that delivers
   end-to-end value (Stage 0) and grows one capability at a time. `ROADMAP.md` is the spine.
4. **Honest status.** Where a capability is designed but not yet detailed, it says so. A stub is
   called a stub. "No evidence" is never dressed up as "pass."

---

## Current status

> **Iteration 1 — scaffolding + Stage 0 (the simplest service).**
> This pass establishes the skeleton and designs the smallest end-to-end service in detail.
> Later iterations expand the device hub, build workspace, correctness grading, dataset/suite
> management, tiers, the judge model, and CI triggering — each as its own focused pass.

See **[ROADMAP.md](./ROADMAP.md)** for the full staged plan and what each stage adds.

---

## Relationship to prior art

- An earlier single-machine evaluation harness exists internally. It proved the **domain**
  (how to drive `claude -p`, how to score statically, how to deploy and run on-device, the KPIs).
  This service is a **clean-room redesign** — we learn from that harness but inherit none of its
  structure. See [DECISIONS.md](./DECISIONS.md) for what we keep (domain knowledge) and drop
  (coupling, filesystem-only state, single-device assumptions, terminal-blocking review).
- NVIDIA's `SkillEvaluator` was studied as a reference for *shape and discipline* (tiered
  evaluation, agent-vs-judge separation, "no trustworthy evidence ≠ pass"). We borrow principles,
  not code. The analysis lives at `../../research/skillevaluator/DESIGN.md`.
