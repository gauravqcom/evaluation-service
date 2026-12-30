# AGENTS.md — design-v2/

Start here. This file is the complete map of this folder — read it, then follow the reading
order below — and you should be able to understand this whole project (what it is, how it got
this way, what it assumes, and what's still open) without having to reconstruct any of it from
commit messages or code alone.

## Reading order (do this in order, the first time)

1. **[`progress/HISTORY.md`](progress/HISTORY.md)** — the whole project, chronologically: the
   original much-larger design, the pivot to what was actually built and why, every commit in
   order, and why the evaluator stopped trusting a skill's own verify script. Read this first —
   everything else assumes you know this story.
2. **[`DESIGN.md`](DESIGN.md)** — the complete, self-contained, start-to-finish design doc:
   plain-language motivation, system diagram, core concepts, the mock/real seam pattern, golden
   authoring, pipeline, run/case state machine, data model, grading, device deploy modes, auth,
   configuration, deployment topology, current live status, glossary, and a file map. Written to
   be read top-to-bottom on its own — if you only read one file in this folder, read this one.
   Describes the system **as it exists today**, not a future or aspirational state.
3. **[`progress/CONSTRAINTS.md`](progress/CONSTRAINTS.md)** — every constraint and assumption the
   system currently operates under (one device, one host, SQLite not Postgres, no auth beyond
   loopback trust, regex-based grading, etc.), each with *why* it exists, *where* it's enforced in
   code, and *what breaks* if the assumption stops holding. Read this before changing anything
   load-bearing.
4. **[`progress/STATUS.md`](progress/STATUS.md)** — point-in-time snapshot: what's shipped and
   verified, what's explicitly deferred, what's designed but not built, known limitations.
5. **[`progress/PLAN.md`](progress/PLAN.md)** — the forward-work plan: the design, the simplicity
   guardrails, the resolved decisions/forks, and the phased order. Read this for the *why* and the
   shape of what's being built next.
6. **[`progress/MICROPLAN.md`](progress/MICROPLAN.md)** — the executable task breakdown derived from
   PLAN.md: every task with its exact files, steps, and acceptance test, in fan-out batch order.
   Read this when you're about to *execute* a piece of the plan.
7. **[`blocks.html`](blocks.html)** → **[`architecture-overview.html`](architecture-overview.html)**
   → **[`github-auth.html`](github-auth.html)** — mechanics, in that order, if you need to go
   deeper than `DESIGN.md`'s summary of the Agent SDK or the GitHub integration.
8. **[`progress/CHANGELOG.md`](progress/CHANGELOG.md)** — commit-by-commit detail, if you need it.
9. **[`progress/SIMPLIFICATION.md`](progress/SIMPLIFICATION.md)** — full before/after detail of
   the most recent cleanup pass, if you're continuing or reviewing that work specifically.
10. **[`PR_AUTOMATION.md`](PR_AUTOMATION.md)** — only if you're working on CI/PR automation next;
   a reviewed design, superseded in specifics by PLAN.md/MICROPLAN.md where they overlap.
11. **[`../.github/AGENTS.md`](../.github/AGENTS.md)** — the CI governance checks (structural
   rules on skill PRs, separate from the functional eval above): what each check does, bot vs.
   AI, blocking vs. advisory, and how to add a new one.

## Files

| File | What it is | Read it when |
|---|---|---|
| [`DESIGN.md`](DESIGN.md) | The current operational design — what exists today. | You need to understand how the evaluator works, or are about to change it and need to know what's load-bearing. |
| [`PR_AUTOMATION.md`](PR_AUTOMATION.md) | Reviewed design: per-skill release/PR test suite selections (real prompts, not invented) and the original research behind the bot-vs-AI check split. `eval-pr.yml`/`eval-release.yml` are built and live; the governance-check half of this design (`agents-check.yml`) is built too — see `../.github/AGENTS.md` for what actually shipped vs. what's still a follow-up. | You need to decide what belongs in a bot check vs. a checklist vs. an AI pass, or want the original research behind an existing check. |
| [`../.github/AGENTS.md`](../.github/AGENTS.md) | The CI governance checks on skill PRs (file placement, no cross-skill references, no self-referential version language, no stray/test files) — bot vs. AI, blocking vs. advisory, exception mechanism, and the recipe for adding a new check. | You're adding a new governance check, or need to know why one fired / how to request an exception. |
| [`blocks.html`](blocks.html) | Teaching page: Claude Agent SDK basics as independent evolving tabs — each tab shows the whole system at that stage, not a diff from the last. | You need to understand the Agent SDK mechanics this evaluator is built on, from zero. |
| [`architecture-overview.html`](architecture-overview.html) | Teaching page: one logical system-flow diagram, kept at one abstraction level on purpose. | You need the 30-second mental model of how a case moves through the system. |
| [`github-auth.html`](github-auth.html) | Teaching page: the GitHub self-hosted-runner auth and job-dispatch flow, named concretely (human PAT vs. short-lived runner registration token vs. the runner's persistent local identity vs. the workflow-scoped `GITHUB_TOKEN`). | You need to know exactly which credential does what in the GitHub integration, not just "a token." |
| [`progress/HISTORY.md`](progress/HISTORY.md) | **Start here.** The whole project's chronological narrative — original plan, the pivot, every phase, every commit, every major decision, in order with the *why*. | You're new to this project, or need to understand how a current design choice came to be. |
| [`progress/CONSTRAINTS.md`](progress/CONSTRAINTS.md) | Every constraint and assumption the system runs under — topology, concurrency/scale, skills/grading, generation, data model — each with why/where/what-breaks-if-violated. | You're about to change something and need to know what you'd be breaking. |
| [`progress/PLAN.md`](progress/PLAN.md) | The forward-work plan — the design, simplicity guardrails, resolved decisions/forks, phased order, and fan-out batch structure. The *why* and shape. | You need to understand what's being built next and why it's shaped that way. |
| [`progress/MICROPLAN.md`](progress/MICROPLAN.md) | The executable task breakdown from PLAN.md — every task with exact files, steps, and acceptance test, in batch order. Batches 0–3 built + tested; C2 verified; C3 deploy remains. | You're about to execute a piece of the plan. |
| [`DEPLOY.md`](DEPLOY.md) | The runbook for the one remaining task: deploying to `ay-300d-linux2-ai` (backend + runner + device + build host). Followable step-by-step. | You're ready to take the tested system live on the box. |
| [`progress/CHANGELOG.md`](progress/CHANGELOG.md) | One entry per commit, oldest first, what shipped and why. | You need commit-level history. |
| [`progress/SIMPLIFICATION.md`](progress/SIMPLIFICATION.md) | Full report of the latest simplification pass: every change, before/after code, reasoning, verification performed. | You need to know exactly what changed in the simplification pass, or are reviewing/continuing it. |
| [`progress/STATUS.md`](progress/STATUS.md) | Current snapshot: shipped vs. deferred vs. designed-but-not-built vs. known limitations. | You need "where do things actually stand" in one page. |

## Conventions this folder follows

- **`DESIGN.md` describes what exists, not what's planned.** Forward-looking work goes in its own
  doc (`PR_AUTOMATION.md`) or in `DESIGN.md §15 Open items`, not blended into current-state
  sections.
- **Keep the project log current — after you change it, not just when asked.** After any
  substantive change (feature, fix, deploy, workflow change), update `progress/STATUS.md` (so
  "current state" stays true) and append one entry to `progress/CHANGELOG.md`, before ending your
  turn. This is how another session — or another agent entirely — picks up from exactly where
  you left off without reconstructing it from commit messages or chat history.
- **Teaching pages are independent evolving tabs, not a diff-per-page.** Each tab is a complete
  picture at that stage, and the page states in bold what's new since the last tab.
- **Progress docs don't get silently overwritten.** `CHANGELOG.md` is append-only (one entry per
  commit). A `SIMPLIFICATION.md`-style report is one file per substantial review pass — if another
  one happens later, it gets its own file, and `STATUS.md`/`HISTORY.md` get updated to reflect
  current reality rather than rewriting the old report in place.
- **The `default` test suite is virtual — computed on every read, never a stored row.** This
  pattern (avoid storing something that would need re-syncing as the underlying data grows) recurs
  deliberately; see `CONSTRAINTS.md`.
- **The evaluator never trusts a skill's own self-report of correctness** (no verify-script
  execution). See `HISTORY.md` Phase 5 for why this is a hard line, not a style preference.
- **Historical pre-implementation material lives in `../docs/` and `../mockups/`, not here.**
  `../docs/README.md` points back to this folder's `DESIGN.md` as current truth. That archive
  designed a much larger system (standalone Device Hub, job-queue broker, React dashboard, tiers,
  judge LLM) — `HISTORY.md` Phase 1 explains what was deliberately cut down for the MVP and why,
  so it's worth reading `docs/` if any of that larger scope becomes a real requirement later.
