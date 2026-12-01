# Changelog

One entry per commit, oldest first. Each entry states what shipped and why, pulled from the
commit message and diff — not a changed-files dump.

---

## `6ffda5e` — Add original design docs and UI mockups

The pre-implementation design archive: `docs/{README,DESIGN,ROADMAP,CONTRACTS,GLOSSARY,DECISIONS}.md`
and three static HTML mockups (`mockups/architecture.html`, `dashboard.html`, `walkthrough.html`).
Written before any backend code existed. Superseded operationally by `design-v2/DESIGN.md`, but
kept as historical/deeper-reading material — see `docs/README.md`'s pointer back to `design-v2`.

## `b4bb827` — Add consolidated design doc (design-v2)

First version of `design-v2/DESIGN.md`: one shorter operational design doc instead of the five-file
`docs/` archive, written to track the system that would actually be built.

## `404228e` — Add backend data model, config, and repository seam

First backend code: `app/models.py` (skill, test, golden, run, case, gate_result, step),
`app/config.py` (`.env` → process env → default precedence), `app/db.py` (SQLite engine/session,
additive `create_all`), `app/repository.py` (DB reads shaped as plain dicts for the API), and
`app/seed.py` (destructive demo-data reset). `backend/.env.example` documents the expected keys.

## `eb820d7` — Add SkillProfile abstraction and the run executor pipeline

`app/skills.py`: `SkillProfile` — the evaluator-owned contract for an onboarded skill's folder,
entry files, deploy mode, and element-extraction regex. Onboarding a new skill means adding one
entry here; nothing else should hardcode a skill's shape.

`app/executor.py`: the pipeline itself — provision (git archive or upload extraction), generate
(Claude Agent SDK session against the pinned `SKILL.md`), verify (the skill's own verify script —
later removed, see Simplification pass), static grade (regex element extraction vs. golden),
device stage (deploy-mode dispatch, Mode P for Python), and roll-up (writing steps/gates/case
status). Originally the full phase-3 pipeline this project was built around.

## `3a6086a` — Add FastAPI app: runs/cases API, skill upload, rendered artifact views

`app/main.py`: the read API (`/api/skills`, `/api/tests`, `/api/runs`, `/api/runs/{id}`,
`/api/cases/{id}`), `POST /api/runs` (create cases from a RunRequest and launch the executor),
`POST /api/skills/upload` (content-addressed zip upload, zip-slip guarded), `/artifacts/{path}`
(raw file serving), and `/view/{path}` (markdown-rendered / syntax-highlighted artifact preview,
with vendored-offline Mermaid rendering for fenced ` ```mermaid ` blocks).

## `36febe7` — Add dashboard UI (hash-routed SPA)

`ui/index.html`: the single-page hash-routed dashboard — Runs list, New Run form, Run detail,
Case detail (prompt, config, generated files, device output, live step logs), and a Help page
documenting every gate/status value. `ui/vendor/mermaid.min.js` vendored so `/view` renders
diagrams offline.

## `f241ae4` — Add first onboarded test case: python object detection + golden reference

The first real test case under `test-cases/`: `01-single-stream-object-detection/` for the Python
skill — `prompt.md`, `meta.json`, and a hand-verified `golden/` (expected `main.py`,
`device-io/{input.mp4,output.mp4,device.log,result.json}`, and a `README.md` explaining the
golden). This is the case the live example on the Help page and early manual testing used.

## `e16b72f` — Add test-suite management and a navigation audit pass

Named test suites: `Suite` + `suite_test` tables, `Run.suite_id`/`suite_label` columns (added via
an additive `PRAGMA table_info` + `ALTER TABLE` check in `db.py`, not a destructive migration —
the real `data/eval.db` already had live runs). API: `GET/POST/DELETE /api/suites`,
`GET /api/suites/{id}`. UI: a Suites tab, suite/test detail pages, and a suite picker on New Run.
The `default` suite is virtual — computed as "every test for the skill," never a stored row — so
it can't go stale as tests are onboarded.

Also fixed in the same commit, found while testing the GitHub Actions integration live:
- Suites page hanging on a 404 instead of showing an error.
- The skill dropdown always jumping to the Runs tab regardless of which tab was active.
- No Home link on the standalone markdown/code viewer pages.
- Every read handler's never-closed `SessionLocal()` replaced with a FastAPI dependency
  (`get_repo`) that always closes the session — the leak was exhausting the connection pool under
  sustained polling (a CI job polling run status) and then stalling the entire backend.

## `48be173` — Fix two provisioning bugs found via live GitHub Actions PR testing

Both found running a real PR through the self-hosted runner:

1. `provision()` ran a blocking `git archive` subprocess call directly on the executor's async
   path. `verify()`/`device_stage()` already used `asyncio.to_thread` for the same class of call;
   `provision()` had been missed, so it blocked the whole event loop — including unrelated API
   requests — for the duration of the archive extraction.
2. The auto-fetch-and-retry (when a requested sha isn't yet locally reachable) only ran
   `git fetch origin`. A PR built from a fork remote has its head commit reachable only through
   that fork's remote, not `origin` — so those runs could never resolve. Changed to `git fetch --all`.

---

## Uncommitted: simplification pass

A full design + codebase simplification pass is complete in the working tree but not yet
committed. See [`SIMPLIFICATION.md`](SIMPLIFICATION.md) for the complete list of changes,
rationale, and verification performed. Summary: removed the evaluator's dependency on a skill's
own verify script, centralized repeated configuration/vocabulary, hardened the Agent SDK session
for reproducibility and real error detection, fixed a dashboard regression, and rewrote
`design-v2/DESIGN.md` to describe the system that actually exists today.
