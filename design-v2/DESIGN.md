# QIM SDK Skill Evaluator — Design

The evaluator turns a test prompt plus one pinned skill version into generated code, independent
grading evidence, and a stored result.

- A **case** is one test prompt evaluated against one pinned skill version.
- A **run** is the set of cases selected for one skill and one suite.
- A case always finishes with visible evidence: success, failure, or an honest `skip`.

---

## 1. System

```mermaid
flowchart LR
  INPUT["Dashboard or GitHub PR"] --> API["FastAPI /api/runs"]
  API --> EXEC["In-process executor"]
  EXEC --> SKILL["Pinned skill"]
  EXEC --> DEVICE["Device deploy script"]
  EXEC --> STORE[("SQLite + artifact files")]
  STORE --> UI["Dashboard / API"]
```

Both entry points call the same `POST /api/runs` endpoint. The dashboard calls it directly; the
self-hosted GitHub Actions runner calls it for a PR commit. The executor receives a stored run and
does not need to know who started it.

---

## 2. Pipeline

```mermaid
flowchart TD
  P["Provision pinned skill"] --> G["Generate app"]
  G --> S["Static grade"]
  S --> Q{"Device required?"}
  Q -- no --> R["Store verdict"]
  Q -- yes --> D["Deploy and run on device"]
  D --> R
```

For each case, the executor:

1. **Provisions the skill.** A git source is extracted from its resolved commit into
   `cache/skills/<sha8>/<skill-folder>/`; an uploaded source is read from
   `uploads/<content-hash>/`. Both produce one absolute directory containing `SKILL.md`.
2. **Generates the app.** A headless Claude Agent SDK session receives the absolute `SKILL.md` path
   and writes only the profile's declared output files to the case work directory.
3. **Static-grades the app.** The evaluator extracts element names with the profile's regex and
   compares them with the golden element set. Missing required elements fail; extra non-plumbing
   elements are warnings.
4. **Optionally runs the device stage.** The matching deploy-mode runner deploys the artifact and
   records `runs` and `output` gates. If the run does not require a device, or the profile has no
   runner, these gates are `skip`.
5. **Stores the result.** Steps, gates, generated files, device files, trajectory, duration, and
   generation telemetry remain available through the API.

The evaluator deliberately does **not** invoke a skill-provided verification script. A skill's
internal checks and filenames remain its own concern. The evaluator owns only its independent
evidence: static grading and, when requested, a device run.

`MAX_CONCURRENCY` limits concurrent cases (default 10). Generation and static grading can run in
parallel. A lock keyed by device label serializes only the device stage, preventing concurrent
deploys to the same hardware.

`SkillProfile` in `backend/app/skills.py` is the evaluator-owned contract for an onboarded skill:
folder, expected output files, deploy mode, and element-extraction regex. Today the Python builder
(Mode P) is onboarded. A profile without a registered device runner can still static-grade but
reports device gates as `skip`.

---

## 3. Grading

| Gate | Current evidence | Result |
|---|---|---|
| `static` | Regex-extracted element names compared with a test golden | `pass` or `fail` |
| `runs` | Device result: did the app reach PLAYING? | `pass`, `fail`, or `skip` |
| `output` | Device result: is the declared output valid and finalized? | `pass`, `fail`, or `skip` |
| `frame` | Visual grading is not configured yet | always `skip` today |

A case passes only when `static` passes and the `runs` and `output` gates pass or are legitimately
skipped. Source-code equality is not a grade: the generated artifact can be correct in more than
one form.

---

## 4. RunRequest

```jsonc
{
  "source": { "kind": "portal | pr" },   // informational only — not consumed today (see note)
  "skill": {
    "name": "qimsdk-python-app-builder",
    "source": { "kind": "git", "ref": "<sha | branch | tag>" }
    // or: { "kind": "upload", "upload_id": "<content-hash>", "filename": "..." }
  },
  "suite": { "id": "default | suite-<id>" },
  "generation": { "model": "claude-sonnet-5", "effort": "low" },
  "device": { "required": true }
}
```

The skills repository is service configuration, not a request field. A git ref is resolved to a
commit before the run starts; an upload is pinned by its content hash. `skill.name` selects the
`SkillProfile`, independent of source. `default` is virtual and means every onboarded test for that
skill; named suites are stored subsets.

The top-level `source.kind` (portal vs. PR trigger origin) is **not read or persisted today** —
`start_run()` ignores it, and `run.source_kind` instead records the *skill* source (`git`/`upload`).
It is kept here as the deliberate trigger-decoupling contract (the executor never needs to know who
started a run), and because the planned PR-comment/report-by-origin work (see
[`progress/PLAN.md`](progress/PLAN.md) A2/A5) will need a persisted trigger origin added first.

---

## 5. Stored data and artifacts

SQLite holds queryable run state. Files stay on disk.

```mermaid
erDiagram
  skill ||--o{ test : has
  skill ||--o{ suite : has
  suite }o--o{ test : selects
  skill ||--o{ run : evaluates
  run ||--o{ case : contains
  test ||--o{ case : defines
  case ||--o{ gate_result : has
  case ||--o{ step : records
```

| Record | Purpose |
|---|---|
| `skill`, `test`, `golden` | The evaluator's onboarded test definitions and golden facts. |
| `suite`, `suite_test` | Named test subsets. The default suite is computed, never stored. |
| `run` | Requested and resolved source, suite label, generation settings, aggregate telemetry. |
| `case` | One test's result, work directory, verdict, and duration. |
| `gate_result`, `step` | Grading gates plus displayed pipeline logs. |

Case artifacts live at `runs/<run_id>/cases/<case_id>/`: generated entry files and
`trajectory.ndjson`, plus `device-io/` files when the device runs. Uploaded skills live separately
at `uploads/<upload_id>/`.

---

## 6. API and UI

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/skills`, `/api/tests?skill=` | Populate dashboard forms. |
| `GET`, `POST`, `DELETE` | `/api/suites…` | List, create, and delete named suites. |
| `POST` | `/api/skills/upload` | Store a zip by content hash. |
| `POST` | `/api/runs` | Resolve a suite, create cases, and start the executor. |
| `GET` | `/api/runs?skill=`, `/api/runs/{id}`, `/api/cases/{id}` | Read live run and case state. |
| `GET` | `/view/{path}`, `/artifacts/{path}` | Render text or serve a raw artifact. |

The dashboard is a hash-routed SPA:

| URL | View |
|---|---|
| `#runs` | Runs for the selected skill. |
| `#new` | Start a run with source, suite, model, effort, and device choice. |
| `#run/{id}` | One run and its cases. |
| `#case/{id}` | Prompt, files, artifacts, steps, and live logs. |
| `#suites` | Default suite plus named subsets. |
| `#help` | Status and gate definitions. |

While a run is active, the dashboard polls the relevant run or case endpoint about every 2.5 seconds.
The executor appends log lines to the step rows as work progresses. There is no separate job queue:
FastAPI creates an `asyncio` task for the run; the executor's semaphore and device lock provide the
current concurrency control.

---

## 7. GitHub PR trigger

A self-hosted GitHub Actions runner, connected to the device host, calls the same API as the
dashboard:

```mermaid
sequenceDiagram
  actor Dev
  participant GH as GitHub Actions
  participant RUN as Self-hosted runner
  participant API as FastAPI
  participant EX as Executor

  Dev->>GH: push non-draft PR
  GH->>RUN: matching job (runs-on: qim-device)
  RUN->>API: POST /api/runs (PR head sha)
  API->>EX: create asyncio run task
  API-->>RUN: run_id
  loop until complete
    RUN->>API: GET /api/runs/{run_id}
  end
  RUN->>GH: PR comment and status check
```

The runner registration token is short-lived and used once. The installed runner retains its own
identity in `.credentials`, `.credentials_rsaparams`, and `.runner`. A workflow-scoped
`GITHUB_TOKEN` lets the workflow comment on the PR. The current runner-to-backend request relies on
loopback-only trust and has no additional API authentication; this is suitable only for the current
single-host setup.

The proposed cheap PR suite, expensive release suite, and additional PR checks remain design work in
[`PR_AUTOMATION.md`](PR_AUTOMATION.md); workflow files are not in this repository yet.

---

## 8. Agent SDK generation

The executor uses Python's `claude_agent_sdk`:

```python
async for message in query(prompt=prompt, options=ClaudeAgentOptions(...)):
    ...
```

The options set the requested model and effort, isolated case working directory, built-in file and
shell tools, `bypassPermissions` for headless execution, and turn/budget limits. The model receives
an absolute path to the exact pinned `SKILL.md`; it is not asked to discover a global skill. The
executor stores trajectory events and Agent SDK token/cost telemetry from the result message.

---

## 9. Configuration

`backend/.env` is gitignored. It provides service configuration with precedence:
`.env` file → process environment → built-in default.

| Key | Purpose |
|---|---|
| `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN` | qgenie model endpoint and secret. The executor passes them explicitly to the Agent SDK. |
| `SKILLS_REPO` | Local skills repository. |
| `DEPLOY_CWD` | Deploy scripts and their separate `configs/.env`. |
| `DEVICE_LABEL` | Display and lock key for the target device. |
| `MAX_CONCURRENCY` | Concurrent-case limit. |
| `DEVICE_TIMEOUT_S` | Device-run timeout. |
| `GEN_MAX_TURNS`, `GEN_MAX_BUDGET_USD` | Per-generation Agent SDK limits. |

Device SSH credentials remain in `DEPLOY_CWD/configs/.env`, separate from evaluator configuration.

---

## 10. Next work

1. Frame grading and a golden-authoring flow.
2. Device setup/onboarding and health checks.
3. More onboarded skills and deploy-mode runners.
4. Test-onboarding automation for prompts and goldens.
5. Authentication/roles before exposing the service beyond one trusted user.
6. Production-scale storage/queue choices only when the in-process SQLite model stops fitting.
