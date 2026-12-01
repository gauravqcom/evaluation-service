# PR Automation — Release/PR Test Suites + AGENTS.md Gate

Design for review. Nothing below is executed yet. All prompt selections below are **real,
already-committed files** in `imsdk-skills/sample-prompts/` — nothing invented.

---

## 1. Test suites

Suites already scope by `skill_id` in the data model (`design-v2/DESIGN.md` §5) — three skills
each getting a "Release Test Suite" and a "PR Test Suite" is **not a naming collision**: the
Suites page is always filtered to one skill via the top skill selector, so `qimsdk-python-app-builder
→ Release Test Suite` and `qimsdk-gstreamer-app-builder → Release Test Suite` are never shown
side by side. No code change needed — just data.

**Exclusion rule applied below:** any sample prompt whose input is a live camera/mic
(`camera=0`, "ISP camera", RTSP) is excluded from both suites. Device-in-the-loop CI needs a
repeatable input; a live camera feed isn't one, and has no stable output to grade against.

### qimsdk-python-app-builder

15 sample prompts exist; 2 are camera-based (`AI_01`, `AI_12`) → excluded.
**`py-01` (our existing hand-verified golden) is the same use case as `AI_10` — reuse it, don't
duplicate it.**

| Suite | Tests |
|---|---|
| **Release (10)** | `py-01` (existing, = `AI_10`), `AI_02` ppe daisy-chain, `AI_03` custom-postprocess placeholder (detection), `AI_04` custom-postprocess placeholder (pose), `AI_06` YAML config (generated), `AI_07` custom-preprocess placeholder, `AI_11` AI wall (4-stream), `AI_13` audio classification, `AI_14` ONNX validation wall, `MM_01` AppSrc/AppSink bridge |
| **PR (5)** | `py-01` (`AI_10` baseline), `AI_02` (multi-stage), `AI_06` (config-driven), `AI_04` (custom-callback), `AI_13` (non-video modality) |

### qimsdk-cpp-app-builder

14 sample prompts exist; 2 are camera-based (`AI_01`, `AI_12`, parallel to python's — confirmed
`AI_01` is `camera=0`; `AI_12` confirmed ISP camera) → excluded. No `AI_14` equivalent exists here.

| Suite | Tests |
|---|---|
| **Release (10)** | `AI_02`, `AI_03`, `AI_04`, `AI_06`, `AI_07`, `AI_08`, `AI_10` (single-stream baseline — no golden yet, unlike python's), `AI_11`, `AI_13`, `MM_01` |
| **PR (5)** | `AI_10` (baseline), `AI_02`, `AI_06`, `AI_04`, `AI_13` — same selection logic as python, kept parallel per `AGENTS.md`'s own cross-builder alignment rule |

### qimsdk-gstreamer-app-builder

This skill produces **two different artifact types** from one skill: `gst-launch-1.0` commands
(`sample-prompts/.../gst-launch/`) and native C apps (`.../c-app/`). Camera/RTSP exclusions leave
only **7** clean file-based `gst-launch` prompts — short of 10, so the remaining 3 are drawn from
`c-app/` (distinct concepts, not duplicates of the gst-launch picks).

| Suite | Tests |
|---|---|
| **Release (10)** | gst-launch: `AI_01` baseline, `AI_02` AI wall, `AI_03` daisy-chain, `AI_05` audio, `AI_06` SNPE DSP, `AI_08` multistream face, `MM_02` AV playback — c-app: `AI_04` event-triggered recording, `AI_07` smartcodec detection, `AI_08` event-encoder conditional recording |
| **PR (5)** | gst-launch: `AI_01` (baseline), `AI_03` (daisy-chain), `AI_06` (alt backend) — c-app: `AI_04`, `AI_07` |

**Caveat that matters for this skill specifically:** per `design-v2/DESIGN.md` §2, `DEVICE_RUNNERS`
only has a Mode P (Python) runner today. Every case onboarded above will run generate→static-grade
normally, but its `runs`/`output` device gates will legitimately report `skip` until Mode A
(gst-launch) / Mode C (native C) runners are added — **expected, not a bug**, same as `cpp` today.
Worth onboarding anyway: static grading alone still catches real element-level regressions.

---

## 2. Workflow triggers

Two separate workflow files, not one conditional file — this is the pattern PyTorch's own
`trunk.yml` actually uses (cheap-by-default event, expensive-by-explicit-dispatch), rather than
branching a single workflow on the PR's `draft` field (real, GitHub-supported, but not what large
real projects lean on — AI review bots like CodeRabbit/PR-Agent also just trigger on every
push/open and rely on comments, not draft-gating, to stay cheap).

```mermaid
flowchart LR
  PR["PR pushed"] -->|draft| SKIP["no run"]
  PR -->|ready for review, every push| PRSUITE["eval-pr.yml\nPR Test Suite (5 cases)"]
  REL["workflow_dispatch\n(main/master only)"] --> RELSUITE["eval-release.yml\nRelease Test Suite (10 cases)"]
```

- **`eval-pr.yml`** — `on: pull_request` (`opened`, `synchronize`, `ready_for_review`), with
  `if: github.event.pull_request.draft == false` on the job. Runs the **PR Test Suite** for
  whichever skill(s) the diff touches (path filter, same as the existing `eval.yml`). Posts the
  PR comment, same mechanics already built and tested.
- **`eval-release.yml`** — `on: workflow_dispatch`, with `if: github.ref == 'refs/heads/main'`
  (or `master`, whichever this repo uses — confirm). Runs the **Release Test Suite** for all 3
  skills. Manually triggered when cutting a release, never on a routine push — this is the actual
  token-saving lever, since 30 cases is 6x the 5-case PR suite.

---

## 3. The third check: AGENTS.md / metadata / doc-sync

Researched against 10+ real tools/projects before deciding (CodeRabbit, PR-Agent, Greptile,
Korbit, Graphite Diamond, AGENTS.md's own spec, PyTorch's `trunk.yml`, Kubernetes' PR template,
Danger.js, Hugging Face model cards, VS Code's `vsce`, the DCO App, `semantic-pull-requests`).
One finding changes the framing: **no CI tool anywhere validates a diff against an AGENTS.md-style
file** — AGENTS.md is a convention agents read at *task time*, not something any deterministic
tool checks a PR *against*. So "does this diff follow AGENTS.md" is unavoidably an AI-judgment
task if you want it checked at all — there's no shortcut.

Decision framework used below: **automate the eval (never trust self-report) → done. For
everything else, use the cheapest mechanism that's actually trustworthy for that specific
claim** — a deterministic script if one exists (near-free, so no reason to trust a human
instead), an AI pass only for genuine judgment calls, a checklist only where even bots don't
reliably solve it in practice and the downside of a false claim is low/self-correcting.

| Check | Mechanism | Why |
|---|---|---|
| **Does the generated app actually work** | Automated (existing eval pipeline) | Already decided — never trust self-report on functional correctness. |
| **`skills-metadata/<skill>.md` updated when `skills/prod/<skill>/` changes** | **Bot** — deterministic script: if the diff touches `skills/prod/<skill>/**`, require the diff to also touch `skills-metadata/<skill>.md` (and ideally its `version:` frontmatter field) | This is a plain git-diff presence check, same pattern Hugging Face and `vsce` use for metadata — practically free, so self-report would be a strictly worse choice. |
| **`skills.json` updated when skills are added/changed substantially** | **Bot** — same presence-check pattern, path-filtered on `skills/prod/**` vs `skills.json` | Same reasoning as above. |
| **SPDX/Qualcomm copyright headers present** (`AGENTS.md` rule) | **Bot** — grep-based header check over changed files under `skills/prod/`, `skills/internal/`, `.claude/skills/` | Deterministic, zero judgment needed. |
| **No secrets committed** (`AGENTS.md` rule) | **Bot** — gitleaks or truffleHog over the diff | Industry-standard; every real example researched has this as a baseline, deterministic bot check, never a checklist. |
| **BM25 retrieval actually returns the new example** (`AGENTS.md`'s "Manifest Rules" step 6) | **Bot**, not a checklist — run `rank_examples.py --query "<derived from the new prompt/title>" --top-k 10` and assert the new entry appears | This is currently a *manual* instruction in `AGENTS.md` ("confirm representative queries return the new example") — trivially automatable since the ranker is deterministic BM25, no LLM involved. Converts a self-report into a real check for ~free. |
| **Diff follows `AGENTS.md`'s structural/content rules** (shipping boundaries, "don't invent APIs," example alignment across builders, etc.) | **AI agent** — Claude Code headless on the self-hosted runner, given the diff + `AGENTS.md` verbatim, asked to flag concrete violations only | No deterministic tool exists for this anywhere researched — this is the one gate that genuinely needs judgment. Keep it cheap: diff-only context (not full repo), low effort, comment-only (like every real AI PR bot researched — CodeRabbit/PR-Agent/Greptile are explicitly advisory, not mergegates, by design). |
| **`doc-sync` was run before marking ready for review** | **Checklist** (PR template item) | The research finding that matters here: *nobody* solves true doc-staleness detection deterministically — Kubernetes' own PR template doesn't even have this item; Danger.js's closest pattern is a weak "some doc file changed" presence heuristic, not real staleness judgment. Re-running `doc-sync` itself in CI to "verify" would burn the exact tokens this whole effort is trying to save, to check a low-stakes, self-correcting claim (stale docs get caught on the next PR to that area). Checklist is the right tool here, not a weaker version of the real thing. |

**Trigger for the AI-agent AGENTS.md check**: same as `eval-pr.yml` — runs on every push to a
non-draft PR, since it's diff-scoped and cheap (small context, low effort tier), not full-repo.
If it turns out to add meaningful cost in practice, the fallback is restricting it to the
`ready_for_review` transition only plus a `/check-agents` comment command to re-run on demand —
exactly the manual-trigger pattern CodeRabbit/PR-Agent both support.

---

## 4. Everything bundled into one `pr-checks.yml` (or kept separate — your call)

Proposed layout:

```
.github/workflows/
  eval-pr.yml        # PR Test Suite, draft-excluded, path-filtered per skill
  eval-release.yml   # Release Test Suite, workflow_dispatch, main/master only
  agents-check.yml   # bot checks (metadata/skills.json/SPDX/secrets/BM25) + the AI AGENTS.md pass
```

Three files, not one — so a failure in `agents-check.yml` doesn't block/couple with the (slower,
real-device) eval suites, and `eval-release.yml` stays genuinely separate/manual as intended.

---

## 5. Other checks worth having in a skills-storing repo (not yet decided, flagging for your input)

Grounded in the same research pass, beyond what was explicitly asked:

- **CODEOWNERS** on `skills/prod/`, `skills-metadata/`, `.claude-plugin/` — require a specific
  reviewer for exactly the paths that matter most, standard on every real repo researched.
- **Conventional-commit / PR-title lint** (`semantic-pull-requests`-style) — cheap, non-blocking
  by default, catches malformed PR titles before they land in a changelog.
- **JSON/JSONL schema validation** for `skills.json` and every `pipeline-index.*.jsonl` — these
  are hand-edited structured files per `AGENTS.md`; a malformed entry currently fails silently at
  retrieval time. Cheap deterministic bot check, same bucket as the metadata-presence check above.
- **DCO / sign-off bot** — only relevant if this repo accepts external contributions needing
  legal attribution; skip if it's all internal.

---

## 6. Assumptions made that are easy to flip on review

1. PR suite = a **subset** of the Release suite's prompts (not 5 separate new ones) — keeps one
   prompt library instead of two to maintain, and keeps the fast suite representative of the full
   one.
2. `cpp`'s `AI_01`/`AI_12` are camera-based — inferred from python's identical filenames/titles
   and `AGENTS.md`'s cross-builder-alignment rule, not independently re-verified byte-for-byte.
3. gst's 3 "topped-up" slots come from `c-app/`, not from including the camera/RTSP prompts
   anyway with a caveat — open to the alternative if you'd rather have 7 gst-launch-only cases.
4. Main branch name — assumed `main`; confirm it's not `master` for `eval-release.yml`'s ref guard.
5. AGENTS.md-compliance check posts PR comments only (no hard merge block) — matches every real
   AI-PR-bot researched; flip to a required status check later if it proves reliable enough to trust.
