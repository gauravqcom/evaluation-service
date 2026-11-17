# QIM SDK Skill Evaluator — Design

Turns a prompt + a pinned skill version into runnable code, judges it, and records the verdict —
repeatably, so a skill change can be measured.

A **case** = one `(prompt × pinned skill version)`. A **run** = all cases for one skill at one
commit. Cases produce evidence; runs compare versions. A case always produces a result — "generation
failed" and "no device" are results, not gaps.

---

## 1. System

```mermaid
flowchart LR
  portal["Dashboard"] --> RR(["RunRequest"])
  pr["PR webhook (later)"] --> RR
  RR --> ORCH["Orchestrator<br/>(deterministic)"]
  ORCH --> PROV["Provision<br/>pinned skill"]
  ORCH --> GEN["Generate<br/>(headless agent)"]
  ORCH --> GRADE["Grade<br/>(scripts)"]
  ORCH --> DB[("SQLite<br/>+ artifact files")]
  GRADE -. "if device needed" .-> HUB["Device<br/>(deploy script)"]
  DB --> UI["Dashboard + API"]
```

Every trigger builds the **same `RunRequest`**; the orchestrator consumes only that and never knows
the source — so a PR trigger is a later adapter, not a rewrite. The orchestrator is plain
deterministic code (clone, fan out, grade, roll up) and delegates everything expensive, which is
what keeps a 600-case run reproducible and debuggable. The **only** model call in the backbone is
generation; grading uses the model solely to *read* code and *look* at a frame. The device is a
capability reached through a narrow "run this, give me log + output" interface, not a subsystem this
design owns.

---

## 2. The run pipeline (per case, ≤10 concurrent)

```mermaid
flowchart TD
  P["Provision skill<br/>git @ pinned sha, or upload @ content hash"] --> G["Generate<br/>headless Agent SDK session"]
  G --> V["Verify<br/>structure check"]
  V --> S["Static grade<br/>extract facts → compare"]
  S --> Dq{device<br/>required?}
  Dq -- no --> R["Roll up"]
  Dq -- yes --> DL["acquire device lock<br/>(one device, one case at a time)"]
  DL --> D["Deploy & run<br/>(deploy script)"]
  D --> O["Output check<br/>valid MP4"]
  O --> F["Frame grade<br/>SSIM → model fallback"]
  F --> R
  R --> DB[("store: case, gates, telemetry")]
```

Each stage shells out to a unit we already proved by hand (the builder skill's own verify script,
the matching deploy mode) and writes a step row + a streamed log — new code is only orchestration,
grading, storage, and the API. The cap of 10 concurrent sessions exists because the API throttles
past that; more sessions buy retries, not throughput. Generation and static grading run fully in
parallel up to that cap — neither touches the device. **Only the device stage is serialized**, via a
lock per physical device: two cases can generate and grade at the same time, but only one at a time
is ever mid-deploy on a given device, so concurrent cases can never race on the same hardware. A
second device later is one more lock key, not a redesign.

Generation is the one creative step; the agent loads *exactly* the pinned skill because provisioning
resolves the skill's **source** first — either extracting a commit into a per-sha cache (git) or
reading an already-extracted upload by its content hash — and points the agent at that one path
either way, so two runs are genuinely comparable regardless of where the skill came from. If no
device is required (or none is available) the device stages report `skip` — never a silent pass.

**Per-skill, not Python-only.** Entry filenames, the verify script, and the element-extraction
pattern are not hardcoded — they come from a **`SkillProfile`** (`app/skills.py`) keyed by skill id.
This is independent of the skill's *source*: a `SkillProfile` says how to grade
`qimsdk-python-app-builder`, whether this run's copy of it came from a pinned commit or an upload.
The verify script is read from the resolved skill folder either way, so it reflects exactly what's
under test. The device stage is a **registry** (deploy-mode → runner); a skill whose mode has no
runner yet reports the device gates `skip`, never a false pass. Today only the Python builder
(Mode P) has a profile and a runner; onboarding gst-launch (Mode A) or C/C++ (Mode C/D) means adding
one profile entry each — no change to the pipeline above.

---

## 3. Grading

```mermaid
flowchart TD
  ART["generated artifact"] --> EX["LLM extracts facts<br/>element set, structure"]
  GOLD["golden = data + captured output<br/>(not source)"] --> CMP
  EX --> CMP["scripts decide"]
  CMP --> g1["static: hallucination (vs real catalog)<br/>element match (vs golden)<br/>properties"]
  DEV["device run"] --> g2["runs: reached PLAYING<br/>output: valid finalized MP4"]
  OUTF["sampled frame"] --> g3["frame: SSIM vs golden<br/>→ model look if borderline / display"]
  g1 --> VER["verdict: pass / fail / skip / incomplete"]
  g2 --> VER
  g3 --> VER
```

The generator writes different source every run, so comparing source is the wrong move — one
correct answer has many forms, and a diff rewards look-alike-wrong code while failing
correct-but-different code. What is stable is the **set of building blocks** and the **output when
run**, so grading targets those. The LLM does only the open-ended part — *reading* messy code into a
clean element list — and a **script** makes every pass/fail, so verdicts are reproducible and show a
diff, not an opinion. Element match is on unique element *types*: a missing golden-core element
fails; an extra is a warning (plumbing like `queue` ignored); hallucination is checked against the
real plugin catalog, not the golden, so a valid artifact may legitimately use a real element the
golden didn't. Output is compared by tolerance and perceptual similarity, never byte-for-byte —
NPU float ordering and the hardware encoder are not bit-reproducible. The golden is stored as
**facts + a captured output frame**, authored once from a human-verified run; element match proves
"right ingredients," the device run proves "wired correctly," so both exist.

---

## 4. RunRequest (the contract)

```jsonc
{
  "source":     { "kind": "portal | pr", "ref": "..." },   // provenance only; ignored for control
  "skill":      { "name": "qimsdk-python-app-builder",     // which SkillProfile — unchanged by source
                  "source": { "kind": "git", "ref": "<sha | branch | tag>" }
                  //    or: { "kind": "upload", "upload_id": "<content-hash>", "filename": "..." }
                },
  "suite":      { "id": "default | suite-<id>" },           // which tests — "default" = every onboarded test
  "prompts":    ["test_id", "..."],                         // the cases to run
  "generation": { "model": "claude-sonnet-5", "effort": "low" },
  "device":     { "required": true }                        // false → runtime gates skip, not fail
}
```

The skills repo is service config, not a request field — the request names a *version*, not a place;
a git ref is pinned to a concrete sha at run time so a casual "main" stays reproducible. **An
uploaded skill is pinned the same way, just by content hash instead of a commit** — same
immutability property, different source. Either way `skill.name` is unchanged: it selects the
`SkillProfile` (grading rules, entry files, deploy mode), which never depends on where the skill's
bytes came from — only *provisioning* branches on source kind, nothing downstream does. Model and
effort default to sonnet-5 / low and are the axis you vary to compare generations. `suite.id`
selects which tests fan out into cases; `"default"` is **virtual** — "every test for this skill" —
never a stored row, so it can't go stale as tests are onboarded. Named suites are explicit, stored
subsets, for when you want a smoke run instead of the full set.

---

## 5. Data model

Structured, queryable state in **SQLite** (SQLAlchemy, behind a `Repository` seam → Postgres later);
heavy immutable bytes on disk, referenced by path.

```mermaid
erDiagram
  skill ||--o{ test : has
  test  ||--o| golden : "reference"
  skill ||--o{ run : "evaluated by"
  skill ||--o{ suite : "groups tests for"
  suite }o--o{ test : "names a subset of"
  run   ||--o{ case : "fans out into"
  test  ||--o{ case : "instance of"
  case  ||--o{ gate_result : "graded by"
  case  ||--o{ step : "pipeline stages"
```

| Table | Key columns |
|---|---|
| `skill` | id, name |
| `test` | id, skill_id, slug, prompt_path |
| `golden` | id, test_id, elements_json, properties_json, output_ref, frame_ref |
| `suite` | id, skill_id, name — a named, explicit subset; the "default" suite (all tests) is **not** a row here, it's computed |
| `suite_test` | suite_id, test_id — membership (many-to-many: a test can sit in several suites) |
| `run` | id, skill_id, source_kind (git\|upload), version, resolved_sha, suite_id (null = default), suite_label, model, effort, device_required, status, started_at, finished_at, cost_usd, tokens_in, tokens_out |
| `case` | id, run_id, test_id, status, verdict, artifact_dir, duration_ms |
| `gate_result` | id, case_id, gate, status, evidence_json |
| `step` | id, case_id, name, ord, status, duration_ms, log_ref |

Rule: anything you filter, sort, or aggregate on is a column; anything you only open is a file ref.
Artifacts live at `runs/<run_id>/cases/<case_id>/`: the skill's own entry files (`SkillProfile.entry_files`
— `main.py` + `README.md` for the Python builder today), `trajectory.ndjson`, and under `device-io/`:
`output.mp4`, `device.log`, `result.json`. Uploaded skills live separately, at `uploads/<upload_id>/`
(content-addressed, immutable), independent of any case's `artifact_dir`.

`version`/`resolved_sha` are reused rather than duplicated per source kind: for `git` they hold the
requested ref and the resolved commit; for `upload` they hold the uploaded filename and the
content-hash `upload_id` — same two slots, same meaning ("what was asked for" / "what was actually
pinned"), just a different kind of pin.

---

## 6. API

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/skills/upload` | Store an uploaded skill `.zip`, content-addressed → `{upload_id, filename}`. |
| GET | `/api/suites?skill=` | List suites for a skill — `default` (virtual, all tests) first, then named subsets. |
| POST | `/api/suites` | Create a named suite `{skill_id, name, test_ids}` → `{suite_id}`. |
| DELETE | `/api/suites/{id}` | Delete a named suite (the virtual `default` id 400s — there's no row to delete). |
| POST | `/api/runs` | Accept a `RunRequest`, create run + cases for the resolved suite, start the executor → `{run_id}`. |
| GET | `/api/runs?skill=` | Runs list (newest first). |
| GET | `/api/runs/{id}` | Run detail + its cases. |
| GET | `/api/cases/{id}` | Gates, config, steps (with live log lines), artifact + trajectory refs. |
| GET | `/api/skills`, `/api/tests?skill=` | Populate the New-run form. |
| GET | `/view/{path}` | Rendered view — markdown preview for `.md`, syntax-highlighted code/logs. |
| GET | `/artifacts/{path}` | Serve a stored file raw (e.g. `output.mp4` for the `<video>`). |

FastAPI (Python matches the scripts and the Agent SDK). The executor is in-process asyncio with a
semaphore (`MAX_CONCURRENCY`, default 10) behind a `JobQueue` seam. **Live status is by polling:**
the long stages (generate, device) append log lines to their `step` row as output arrives, and the
UI re-fetches `/api/runs/{id}` and `/api/cases/{id}` every ~2.5s while a run is `running`. (SSE push
is a later upgrade behind the same endpoints.)

---

## 7. The UI — what it exposes

A single-page dashboard over the API. It is **hash-routed**, so every view has a shareable URL and
back/forward work. There are three levels — **Runs → Run → Case** — plus a **Suites** tab for
managing test suites and a **Help** tab that annotates one example. What each view shows, and the
API calls behind it:

| URL | View | Shows | API calls |
|---|---|---|---|
| `#runs` | Runs list | one row per run: `Run #n`, commit + suite, started (UTC), tests pass-rate, status | `GET /api/skills`, `GET /api/runs?skill=` |
| `#suites` | Suites | `Default` (all tests, greyed if none onboarded) + named suites with test counts; create/delete | `GET /api/suites?skill=`, `GET /api/tests?skill=`, `POST`/`DELETE /api/suites` |
| `#new` | New-run form | the `RunRequest` inputs: skill, **test suite**, a **source toggle** (pinned commit/ref vs upload a `.zip`), model, effort, device-required | `GET /api/suites?skill=`, `POST /api/skills/upload` (only if uploading), then `POST /api/runs` |
| `#run/{id}` | Run detail | status badge, started (UTC) on the right, a **Details** dropdown (skill, suite, commit *or* uploaded filename, model, effort, device, cost, tokens, duration), and the per-test grid | `GET /api/runs/{id}` — re-polled every ~2.5s while running |
| `#case/{id}` | Case detail | Prompt; Details (Input, Model, Labels, Output); Generated files (`main.py`, `README.md`); Output artifacts (video + `device.log`, `result.json`); the **Steps** console (live); an **agent trajectory** link | `GET /api/cases/{id}` (polled), then `GET /view/…` or `GET /artifacts/…mp4` on demand |
| `#help` | Help | an annotated example — what each gate and field means | `GET /api/runs`, `/api/runs/{id}`, `/api/cases/{id}` |

The run lifecycle, end to end — what actually happens when someone uses the site:

```mermaid
sequenceDiagram
  actor User
  participant UI as Dashboard (SPA)
  participant API as FastAPI
  participant EX as Executor
  participant DEV as Device

  User->>UI: open site
  UI->>API: GET /api/skills
  UI->>API: GET /api/runs?skill=py
  API-->>UI: runs list

  User->>UI: New run (model, effort, source, device)
  opt uploading a skill instead of a pinned commit
    UI->>API: POST /api/skills/upload (.zip)
    API-->>UI: { upload_id }
  end
  UI->>API: POST /api/runs {skill:{name, source:{git ref | upload_id}}, generation:{model,effort}, device:{required}}
  API->>EX: start run (background)
  API-->>UI: { run_id }

  loop every ~2.5s while running
    UI->>API: GET /api/runs/{run_id}
    UI->>API: GET /api/cases/{case_id}
    API-->>UI: status, gates, steps + live log lines
  end

  Note over EX,DEV: provision → generate → verify → static grade → device
  EX->>DEV: deploy & run (Mode P)
  EX-->>API: append step logs / write gates + result (live)

  User->>UI: open an artifact
  UI->>API: GET /view/…/main.py   (rendered / highlighted)
  UI->>API: GET /artifacts/…/output.mp4   (raw video)
```

The sequence intentionally omits internal helper calls — it's the flow a user can map directly to
what they see on screen.

---

## 8. Generation driver

Python **Claude Agent SDK** (`pip install claude-agent-sdk`), headless — its `ResultMessage` returns
the telemetry we store directly instead of scraping a CLI.

```python
options = ClaudeAgentOptions(
    model=run.model, effort=run.effort,         # effort: low|medium|high|xhigh|max
    cwd=case_workdir,                            # agent writes main.py/README.md here (isolated)
    allowed_tools=["Read","Write","Edit","Bash","Glob","Grep"],
    permission_mode="bypassPermissions",         # headless: no human approval prompts
    max_turns=GEN_MAX_TURNS, max_budget_usd=GEN_MAX_BUDGET_USD,   # from config
    env=model_env(),                              # explicit qgenie auth — see §9
)
# the pinned skill is read by ABSOLUTE path: the prompt points the agent at
# <cache>/<skill>/SKILL.md (extracted from the pinned commit). Explicit absolute output
# paths + a short cache path avoid Windows MAX_PATH and the agent writing to the wrong dir.
async for msg in query(prompt=prompt_with_skill_path, options=options): ...
```

Store from `ResultMessage`: `num_turns`, `session_id`, `stop_reason`, and — for accurate cost/token
accounting including cache tokens — **`model_usage`** (per-model `costUSD`, `inputTokens`,
`outputTokens`, `cacheCreationInputTokens`, `cacheReadInputTokens`), summed across models. Auth goes
through the qgenie proxy, passed explicitly via `env` (§9). The full streamed trajectory is written
to `trajectory.ndjson` (surfaced as the "agent trajectory" link in the UI). Generation retries once
on a transient process crash.

---

## 9. Configuration

All deployment-specific values live in **`backend/.env`** (gitignored), loaded by `app/config.py`.
Nothing is hardcoded in the executor and nothing relies on ambient-env inheritance. Precedence:
`.env` file → process environment → built-in default; an empty value falls through (so a blank
token line defers to an exported one).

| Key | Purpose |
|---|---|
| `ANTHROPIC_BASE_URL` | qgenie proxy base URL for all model calls |
| `ANTHROPIC_AUTH_TOKEN` | qgenie token — **secret**, kept out of git; may be left blank to use the exported env var |
| `SKILLS_REPO` | path to the skills repo (pinned per run) |
| `DEPLOY_CWD` | folder holding `configs/.env` (device SSH creds) + the deploy scripts' working dir |
| `DEVICE_LABEL` | display label for the target device |
| `MAX_CONCURRENCY` | concurrent-case cap (the `JobQueue`/semaphore) |
| `DEVICE_TIMEOUT_S` | watchdog: kill a hung device stage after this many seconds |
| `GEN_MAX_TURNS`, `GEN_MAX_BUDGET_USD` | per-generation ceilings handed to the Agent SDK |

The qgenie credentials are passed to the Agent SDK **explicitly** via its `env=` option
(`config.model_env()`), so auth is declared, not inherited — if the token is missing the run fails
with a clear auth error rather than silently using whatever was in the shell. Device SSH
credentials stay in `DEPLOY_CWD/configs/.env` (consumed by the deploy scripts), kept separate from
the eval backend's own config.

---

## 10. Build order

1. DB + models + `Repository` seam + artifact-store layout. ✅
2. API over the DB, UI reading real data. ✅
3. Executor: provision → generate → verify → static grade → roll up. ✅
4. Device path (deploy script → runs/output gates, pull + store output) + live logs (polling). ✅
5. Frame grade (SSIM / visual) + golden-authoring flow.

Each later item fills one gate behind seams that already exist — never a reshaping of the core.

---

## 11. Pending

The core loop (generate → grade → persist → show) works for the Python skill end to end. Named next
pieces, each an addition behind an existing seam:

- **RBAC** — auth + roles (who may trigger runs, view results, manage tests/devices). None today —
  single trusted user.
- **Device setup / onboarding** — register a device, stage its models/labels/media, run a
  capability + health check, mark it ready. Today one device, hand-configured via
  `DEPLOY_CWD/configs/.env`.
- **Test onboarding** — a **test-onboarding skill** that produces a test's `prompt.md` + `meta.json`
  + golden reference, so adding a test doesn't require hand-authoring those files. (Suite
  management itself — named, filterable subsets of tests, selectable on New Run — is built: §5–§7.)
- **GitHub integration** — PR webhook → `RunRequest` (pinned to the PR head) + a status check posted
  back to the PR. This is the payoff of trigger-decoupling. Today portal-only.

Smaller, behind the same seams: a **build/smoke gate** (construct the pipeline before device to
catch code errors cheaply), the **frame gate** (SSIM / visual review), the **C/C++ build workspace**
(Mode C/D), a stronger **judge model**, and **Postgres** behind the `Repository` seam.
