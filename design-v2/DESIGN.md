# QIM SDK Skill Evaluator — Design

> **How to read this doc:** top to bottom, once. Each section only uses words/diagrams
> introduced earlier — if a term appears before its own definition, that's a bug in this doc,
> not something you're supposed to already know. If you open this through the running backend
> (`http://<host>:8000/view/design-v2/DESIGN.md`) every ```mermaid block renders as a real
> diagram in the browser; most code hosts (GitHub, etc.) also render Mermaid natively.
>
> Every diagram here is deliberately **one abstraction level only** — "what calls what" and
> "what machine runs what" are never mixed in the same picture. When you need both, you'll
> find them as two separate diagrams (§1 vs §13).

---

## 0. What this is, and why it exists (zero jargon)

**QIM SDK** is Qualcomm's SDK for building media-pipeline apps on Snapdragon devices — decode a
video, run an AI model on it, encode or display the result. Qualcomm ships several
**Claude Code skills** that teach Claude how to write QIM SDK apps for different languages —
`qimsdk-python-app-builder`, `qimsdk-cpp-app-builder`, `qimsdk-gstreamer-app-builder`. A skill
is just a folder of instructions (a `SKILL.md` file plus reference docs) that Claude reads
before generating code — nothing more exotic than a very detailed, structured prompt that lives
in its own git repo.

**The problem:** these skill instructions change over time — someone fixes a bug in the
guidance, adds a new pipeline pattern, tightens a rule. Every change is a bet that Claude will
*still* generate correct, working code after reading the new instructions. Before this tool,
the only way to check that bet was to manually ask Claude to build something and eyeball the
result — not repeatable, not automatic, and nobody did it consistently.

**What this tool does:** turns that manual eyeball-check into something automatic and
repeatable. Pick a test prompt ("build an object-detection app from this video") and a skill
**pinned to one exact git commit** (so "the skill" means a specific, unchanging version of the
instructions, not whatever the latest commit happens to be at the moment you ask). The evaluator
asks Claude to generate the app exactly as a real developer would — reading only that skill's
instructions — then independently checks the result: does the generated code contain the
structural elements it should (**static grade**), and, optionally, does it actually run
correctly on a real Snapdragon device (**device run**)? The verdict is stored and shown on a
dashboard, and posted automatically as a comment on the GitHub pull request that proposed the
skill change.

**Who uses it:**
- A developer changes a skill, opens a PR → the evaluator runs automatically → a pass/fail
  comment shows up on the PR before anyone has to review it by hand.
- Anyone can also open the dashboard (also called "the portal" in this doc and in the data
  model — same thing) and manually start a run against any skill, any pinned commit, any subset
  of tests.

**The one non-negotiable design rule:** some skills ship their own internal "did I build this
right" checker script. The evaluator **never runs or trusts that script.** It always re-derives
its own evidence completely independently — its own scan of the generated code for required
elements, its own real run on hardware — rather than asking the skill to grade its own homework.
Why this is a hard line, not just caution: a skill's internal checker script is part of the very
thing being changed, so a bug introduced alongside a bad skill change can just as easily break
(or silently please) the skill's own checker too. This project hit exactly that failure mode
once in practice — a skill's self-check script falsely passed broken output — which is why this
rule is now treated as non-negotiable (full story in `progress/HISTORY.md` Phase 5).

---

## 1. The big picture — one logical diagram

Before the diagram, in one sentence each: a human on a **dashboard**, or a **GitHub PR**, both
ask the same **backend** to do the same thing; the backend asks **Claude** to write the code,
checks it, optionally hands it to a **real device** to actually run, and **saves everything**
so it can show it later or post it back to the PR. That's the whole system. The diagram below
just makes those six nouns and their connections precise — it answers one question only:
**what talks to what**. It says nothing about which physical machine anything runs on — that's
§13, a deliberately separate diagram.

```mermaid
flowchart LR
  DASH["Dashboard\n(human, browser)"] -->|POST /api/runs| API
  PR["GitHub PR\n(self-hosted runner)"] -->|POST /api/runs| API
  API["FastAPI backend"] --> EXEC["Executor\n(in-process, async)"]
  EXEC --> SKILLREPO[("Pinned skill repo\n@ exact commit")]
  EXEC --> CLAUDE["Claude\n(Agent SDK —\nmore in §5)"]
  EXEC --> DEVICE[("Real device\nover SSH")]
  EXEC --> STORE[("SQLite + files\non disk")]
  STORE --> API
  EXEC -->|when finished| GHCOMMENT["Post PR comment"]
```

Both entry points — a human on the dashboard, a GitHub Actions job triggered by a PR — call the
exact same `POST /api/runs` endpoint with the same shape of request (the real request bodies,
side by side, are in §6). The `Executor` box is the orchestrator in the middle: it never needs
to know which entry point started it; that fact is just stored as `run.origin`
(`"portal"` or `"pr"`), a label read only when it's time to report back (§6b), never a branch in
the pipeline logic itself.

---

## 2. Vocabulary (read once, refer back as needed)

Everything below gets stored somewhere — the full picture of *where* is §8's data model; for now
just read these as plain English definitions.

| Term | Meaning |
|---|---|
| **Skill** | One of the onboarded skill packages (`qimsdk-python-app-builder`, etc.) at some pinned git commit. |
| **Golden** | The frozen, human-verified "correct" answer for one test: the set of code elements a correct app must contain. How one gets created and verified is §4. |
| **Test** | One fixed prompt ("build X from this exact file") plus its **golden** (above). |
| **Suite** | A named subset of a skill's tests. `default` is virtual — "every test for this skill" — computed on the fly, never saved as its own row, so it can never go stale as tests are added. |
| **Artifact** | The actual generated code file(s) Claude writes for one test — e.g. one `main.py`. This is the thing every gate below inspects. |
| **Run** | One request: this skill, at this commit, this suite, this **model** (which Claude model generates the code) and **effort** (how much reasoning budget it gets) — fans out into one **case** per test in the suite. |
| **Case** | One test actually evaluated inside a run: generate → grade → (optionally) run on device → verdict. |
| **Gate** | One independent piece of pass/fail/skip evidence for a case: `static` (does the artifact contain the right code elements), `runs` (did the artifact actually run to completion on the real device — see §9 for exactly what that means), `output` (is the file it produced valid), `frame` (visual correctness — not built yet, always `skip`). Note: this is an unrelated use of the word "gate" from the "concurrency slot" idea in §7 — same English word, two different things in this system. |
| **Verdict** | A case's final pass/fail, derived from its gates (§9). |
| **Mode** (`P`/`A`/`C`/`D`) | Which device-deploy mechanics a skill's artifact needs — see §10. |
| **Origin** (`portal`/`pr`) | Who started a run — only matters for where the result gets reported. |
| **Mock outcome** | A per-run override that fakes every slow/external step with a realistic canned result, for free, instant testing — see §3. |

---

## 3. The one real design idea: every slow step has a real and a mock twin

Several things in this pipeline are slow, expensive, or external: asking Claude to generate
code, checking whether the real device is reachable, actually running on that device, and
posting a GitHub comment. Each of these has **two implementations behind one dispatch point**
(this project calls that dispatch point a **seam**) — a real one and a mock one that produces a
realistic, structurally identical fake result instantly and for free. Which one runs is chosen
**per run**, not hardcoded, so the exact same orchestration code can be tested end-to-end
without touching Claude, the device, or GitHub, and then run for real when it matters.

```mermaid
flowchart TD
  START{"mock_outcome(run)"} -->|run.mock is set| MOCKVAL["use that outcome"]
  START -->|run.mock is empty| ENVCHK{"global EVAL_MOCK\nenv var truthy?"}
  ENVCHK -->|yes| MOCKPASS["outcome = 'pass'\n(mock)"]
  ENVCHK -->|no| REAL["real implementation\n(Claude / SSH / gh CLI)"]
```

That's the literal logic, verbatim, of the function every seam calls first
(`backend/app/seams.py`):

```python
def mock_outcome(run) -> str | None:
    per_run = getattr(run, "mock", None)
    if per_run:
        return per_run                 # this run asked for a specific mock outcome
    g = (config.get("EVAL_MOCK") or "").strip().lower()
    return "pass" if g and g not in ("0", "false", "no", "off") else None
    # None here means "run the real thing" — every seam checks for None vs. a string
```

There are **five** seam functions sharing this dispatch, not four — one is slightly different
and worth calling out on its own: `provision`, `generate`, `device_stage`, and `report` all take
the `run` row above and branch exactly as drawn; `device_health` is called *before* a run even
exists yet (it's the pre-flight check in §6a/§6b deciding whether to accept the request at all),
so it takes a raw mock-selector string instead of a `run` object — same real/mock idea, just
wired in slightly earlier in the sequence. "Healthy" for the real device check means nothing
more than: the backend can open an SSH connection to it and run one trivial command — it is not
checking GPU load, temperature, or anything about the pipeline itself.

When `run.mock` is explicitly set (rather than falling through to the global default), it's one
of four outcome selectors, each simulating a specific place the pipeline can fail:

| Outcome | Simulates |
|---|---|
| `pass` | Everything succeeds — the default mock outcome. |
| `fail-missing` | Generation "forgets" a required code element, so the `static` gate fails. |
| `gen-error` | The Claude generation step itself errors out. |
| `device-fail` | Generation succeeds, but the device run fails. |

`backend/app/mocks.py` holds the realistic fake implementations behind all five seams. They are
deliberately realistic, not stubs: the *real* static grader, gate roll-up, report renderer, and
dashboard all run completely unmodified against mock output — this system tests its own
pipeline logic every time, it never swaps in a pretend pipeline.

> **Current live setting:** on the deployed box (`hu-gaurmeht-lv` — the Linux host described in
> full in §13), the global `EVAL_MOCK` is currently **0** (real) — see §14 for exactly what that
> means in practice right now.

---

## 4. How a test's "correct answer" is established (golden authoring)

A golden can't be guessed or copied from a similar-looking file — it has to be proven correct
for *that exact prompt*. The diagram below shows both the process actually trusted today (solid
arrows) and a shortcut that was tried and explicitly rejected (dashed arrows) — they share the
same starting point, so you can see exactly which steps the shortcut skipped:

```mermaid
flowchart LR
  A["Write the exact\ntest prompt\n(file-source → file-sink,\nno display-only output)"] --> B["Generate real code\nfor that exact prompt"]
  B --> C["Run it on the\nreal device"]
  C --> D{"Human verifies\nthe output is\nactually correct"}
  D -->|yes| E["Freeze extracted\nelements as the golden"]
  D -->|no| B
  A -.->|"REJECTED shortcut"| F["Find a same-topic\nreference file\n(never confirmed to\nmatch this exact prompt)"]
  F -.-> G["Extract ITS elements\nas the golden"]
  G -.->|"skips device run + human verify"| E
```

**Why file-source → file-sink matters (box A):** a test that renders to a display or camera has
no artifact to repeatedly check — it's not evaluable without a human watching a screen every
time. Every onboarded test writes its output to a file so grading is mechanical and repeatable.

**Why the dashed path (F → G) was rejected:** it produces a golden that *looks* plausible — real
code elements, from a real file — but that file was never actually proven to implement the
specific prompt being tested. It skips both the device run (C) and the human verification (D)
that the solid path requires. **The 15 cpp/gstreamer tests onboarded via this rejected shortcut
are explicitly flagged provisional, not real golden data** (see §14) — only `py-01` has been
through the solid, trusted path above.

---

## 5. One case's life, stage by stage

```mermaid
flowchart TD
  P["① Provision\nextract pinned skill\nto an absolute SKILL.md path"] --> G["② Generate\nheadless Claude session\nwrites only the declared files"]
  G --> S["③ Static grade\nextract code elements,\ncompare to the golden"]
  S --> Q{"device required?"}
  Q -->|no| R["⑤ Store verdict"]
  Q -->|yes| D["④ Device stage\ndeploy + run on real hardware"]
  D --> R
```

| Stage | What actually happens | Code |
|---|---|---|
| ① Provision | `git archive` the pinned commit's skill folder into `cache/skills/<sha8>/` (`sha8` = the first 8 characters of the commit hash — just enough to be a short, collision-safe folder name), or read an already-extracted copy from `uploads/<id>/` if this run is testing a skill uploaded as a zip rather than pulled from git (useful for trying out a skill edit before it's even pushed). Either way: the result is one absolute directory containing `SKILL.md`. | `executor.provision` / `_provision_git` / `_provision_upload` |
| ② Generate | A headless Claude **Agent SDK** session (`claude_agent_sdk.query` — the same underlying SDK that powers Claude Code, just driven programmatically with no human at the keyboard) given the **absolute path** to the exact pinned `SKILL.md` — not a name Claude has to discover — and told exactly which files to write, where. Capped at `GEN_MAX_TURNS` turns / `$GEN_MAX_BUDGET_USD` (both defined in §12). | `executor.generate` |
| ③ Static grade | Extract named code elements from the **primary entry file** (the one file a test's metadata declares as this app's main/entry-point file — e.g. `main.py`) using the skill's own extractor function — see the real one for Python below — and compare against the golden's element set. Missing *required* elements fail the case; extra elements are a warning only. | `executor.static_grade`, `executor.extract_elements`, `skills.py` extractors |
| ④ Device stage | (only if `device_required`) deploy the generated artifact and actually run it on the real device over SSH, per the skill's deploy **mode** (§10). | `executor.device_stage`, `_make_device_runner` |
| ⑤ Store verdict | A case passes only if `static` passed **and** `runs`/`output` each passed or were legitimately skipped. Source-code *equality* is never the bar — a correct app can look different in more than one valid way. | `_run_case` |

Concretely, for the Python skill, "static grade" is as literal as this one line
(`backend/app/skills.py`):

```python
extract_python = lambda src: re.findall(r'Element\("([^"]+)"', src)
# the golden for a test is just the set of factory names a correct main.py must contain,
# e.g. {"qtivdec", "qtimltflite", "qtimlvoverlay", "qtivenc"}
```

`MAX_CONCURRENCY` (default 10, §12) caps how many cases run generation/grading at once. Only the
device stage itself is serialized — one lock per physical **device label** (`DEVICE_LABEL`,
§12) — so many cases can generate and grade in parallel while taking turns on the one piece of
real hardware.

---

## 6. How a run actually gets started, over time

Two different sequence diagrams on purpose — they have genuinely different actors and
timelines, and the detail worth being precise about (who holds which credential, when) differs
between them. Here are the two real request bodies these diagrams produce, side by side, so
"same shape of request" from §1 isn't just an assertion:

```json
// from the dashboard (ui/index.html)
{"source": {"kind": "portal"},
 "skill": {"name": "qimsdk-python-app-builder", "source": {"kind": "git", "ref": "HEAD"}},
 "suite": {"id": "default"},
 "generation": {"model": "claude-sonnet-5", "effort": "low"},
 "device": {"required": true}}

// from a GitHub PR (.github/workflows/eval-pr.yml) — source.kind flips, PR coordinates added
{"source": {"kind": "pr", "pr_repo": "gauravqcom/imsdk-skills", "pr_number": 42},
 "skill": {"name": "qimsdk-python-app-builder", "source": {"kind": "git", "ref": "<PR head sha>"}},
 "suite": {"id": "default"}, "generation": {"model": "claude-sonnet-5", "effort": "low"},
 "device": {"required": true}}
```

### 6a. From the dashboard

```mermaid
sequenceDiagram
  actor Human
  participant UI as Dashboard (browser)
  participant API as FastAPI /api/runs
  participant EX as Executor (asyncio task)

  Human->>UI: fill New Run form, submit
  UI->>API: POST /api/runs
  API->>API: resolve suite into test list, check device health if required
  API->>EX: asyncio.create_task(run_executor)
  API-->>UI: {run_id}
  UI->>Human: navigate to run detail
  loop every ~2.5s while active
    UI->>API: GET /api/runs/{run_id}
  end
```

The one thing worth noticing here, since it's the opposite of §6b below: the dashboard is
**pulling** for updates (that `loop`, polling every ~2.5 seconds) rather than being pushed to.
There's no WebSocket or server push anywhere in this system — a run page just asks "are you done
yet?" on a timer, and the backend has no idea or opinion about how many browser tabs are doing
that at once.

### 6b. From a GitHub PR

```mermaid
sequenceDiagram
  actor Dev
  participant GH as GitHub (private fork, see §13)
  participant RUNNER as Self-hosted runner (qim-device)
  participant API as FastAPI /api/runs
  participant EX as Executor
  participant GHAPI as GitHub (gh CLI)

  Dev->>GH: push / mark ready-for-review (paths: skills/prod/**)
  GH->>RUNNER: dispatch eval-pr.yml job
  RUNNER->>API: GET (debounce check)
  RUNNER->>API: POST /api/runs (source.kind=pr, pr_repo, pr_number)
  API-->>RUNNER: {run_id}
  Note over RUNNER: job step exits here — it does NOT poll. The run executes inside the backend process, not inside the Actions job.
  EX->>EX: run to completion (minutes)
  EX->>GHAPI: gh pr comment (via backend's own GITHUB_TOKEN)
```

**The debounce check** (that first `GET`): before launching a new run, the job asks the backend
"is there already a run for this exact commit?" and skips launching a duplicate if so — this
exists because the trigger fires on every push *and* on marking a PR ready, so a developer
pushing several small fixup commits in a row shouldn't queue a pile of redundant runs for
commits nobody's looking at anymore.

**The detail worth being precise about:** the GitHub Actions *job* does exactly one thing — the
debounce check, then one `curl POST /api/runs` — and then its step finishes. It never polls for
completion. The actual run happens inside the **already-running backend process**, which is a
long-lived systemd service, not a job step — so when the run finishes minutes later, nothing in
the Actions job is still around to post the comment. That's why **the backend posts the PR
comment itself** (`github.post_run_comment`, called from `run_executor` when the run ends),
using its *own* standing `GITHUB_TOKEN`/`GH_TOKEN` config value — not the ephemeral,
job-scoped `GITHUB_TOKEN` Actions normally hands a workflow step. Today that standing token is
the `gauravqcom` personal access token configured in `backend/.env` on the deployed box (the
live value isn't something this doc can show you, only the mechanism that reads it).

`eval-pr.yml`'s path filter triggers on changes under `skills/prod/**` — i.e. *any* of the four
skills. The job's own logic (`.github/scripts/eval_pr_trigger.py`) figures out which skill(s)
were actually touched from the PR's changed-file list and triggers only those — a PR editing
only the cpp skill evaluates cpp, not python. (This used to hard-code python regardless of what
changed; fixed, but not yet proven against a real PR — see §15.2.)

---

## 7. Run & case state machine

Two different fields track a case's progress, and they use two overlapping-but-different sets of
words — worth being explicit about before the diagram, because it's a real, easy-to-trip-over
detail of the schema, not a typo in this doc:

- **`case.status`** — the field this diagram shows — moves through `pending` → `running` →
  `ok` / `fail` / `cancelled`.
- **`case.verdict`** — a second field, set at the same moments — uses `incomplete` → `pass` /
  `fail` / `cancelled` instead. A successful case gets `status="ok"` *and* `verdict="pass"`
  simultaneously; they're set together but spelled differently, because `status` is the
  pipeline's own bookkeeping word and `verdict` is the externally-reported grading word (the one
  §2's Vocabulary and §9's gate table both use).

Cancel and retry have specific, narrow semantics worth seeing as a `case.status` state diagram
rather than prose:

```mermaid
stateDiagram-v2
  [*] --> pending
  pending --> running: concurrency slot freed
  pending --> cancelled: cancel requested (still queued)
  running --> ok: all gates pass/skip
  running --> fail: a gate failed, or an unhandled error
  running --> running: cancel requested but already started (finishes naturally, not interrupted)
  ok --> [*]
  fail --> [*]
  cancelled --> [*]
```

- **Cancel only ever stops *queued* cases.** A case already generating or already on the device
  finishes on its own — the ask was "stop the ones still in the queue," not "kill in-flight
  work." (`executor.cancel_run`, `_CANCELLED` set checked right after the concurrency-slot check
  — the "concurrency gate" in the code, an unrelated use of the word "gate" from §2's grading
  Gate.)
- **Retry creates a brand-new run**, cloning the old run's resolved fields (same commit, same
  suite, same model/mock) — it never resurrects the old run's rows. Available for ~1 hour after
  the old run finished (`RETRY_WINDOW_S`, §12), then the API returns 409 and the dashboard greys
  the button out. A retry re-checks device health, exactly like a fresh run — otherwise every
  retried case would fail slowly against hardware that's since gone down.
- **Run-level status is a roll-up of its cases**, computed fresh every read, never stored
  separately, in exactly one place (`reports.run_rollup`): any case still pending/running →
  `running`; else if any case failed → `fail`; else if *every* case was cancelled → `cancelled`;
  else if *some* (but not all) were cancelled and nothing failed → `incomplete` (it was never
  fully evaluated, so it can't honestly be called a full pass); else → `pass`. An all-cancelled
  run is explicitly never reported as a pass, and neither is a partially-cancelled one.
  `repository._run_status` (the dashboard's status label) delegates to this same function rather
  than keeping its own copy, so the dashboard and the PR comment structurally cannot disagree —
  this used to be two separately-maintained implementations that *could* disagree on a mixed
  case set; now there's one.

---

## 8. Data model

Reading the diagram below: every box is a database table; an arrow like `run ||--o{ case` reads
as "one run has zero-or-more cases, and every case belongs to exactly one run." The two
many-to-many-ish spots are worth a second look — `suite }o--o{ test` (a test can sit in several
suites, and a suite holds several tests) and `test ||--o| golden` (a golden belongs to exactly
one test, but a test might not have a golden yet — see §4/§14 on the provisional ones):

```mermaid
erDiagram
  skill ||--o{ test : has
  skill ||--o{ suite : has
  suite }o--o{ test : selects
  skill ||--o{ run : evaluates
  run ||--o{ case : contains
  test ||--o{ case : defines
  test ||--o| golden : "has (optional)"
  case ||--o{ gate_result : has
  case ||--o{ step : records
```

| Record | Holds | Notable fields |
|---|---|---|
| `skill` | One onboarded skill profile's id/display name. | — |
| `test`, `golden` | A prompt + its frozen golden element set. | `test.prompt_path` is a file ref, never a copy of the prompt text — editing the prompt file is instantly live. |
| `suite`, `suite_test` | Named test subsets. `default` is virtual, never a row (§2). | — |
| `run` | The resolved request: skill/commit, suite, model/effort, device requirement, **mock override**, **trigger origin + PR coordinates**, aggregate cost/token telemetry. | `mock`, `origin`, `pr_repo`, `pr_number` — the fields that make §3 and §6b possible. |
| `case` | One test's result inside a run: `status`, `verdict` (§7's two parallel fields), work directory, duration. | — |
| `gate_result` | One gate's pass/fail/skip + evidence, per case. | `gate` ∈ `static/runs/output/frame`. |
| `step` | The same pipeline **stages** named in §5 (Provision/Generate/Static grade/Device), stored as one row each, with their streamed log lines attached. | `log_json` holds inline streamed UI-progress lines — separate from `device.log`, a real log file copied back from the device in §10, which is not in this table at all. |

Heavy bytes never go in SQLite: generated code, device output video, trajectories, and logs
live on disk at `runs/<run_id>/cases/<case_id>/` (plus `device-io/` when the device actually
ran); uploaded skills live at `uploads/<upload_id>/`. The DB only ever holds refs to these paths.

---

## 9. Grading contract

| Gate | Evidence today | Possible results |
|---|---|---|
| `static` | Extracted code-element names vs. the test's golden set. | `pass` / `fail` |
| `runs` | Did the deployed app actually reach the **PLAYING** state on the real device — the GStreamer term for "the pipeline is actively running, not just started up or still buffering"? | `pass` / `fail` / `skip` |
| `output` | Is the declared output file present, non-empty, and **finalized** (fully written and closed out — not a file still being written to when the check ran)? | `pass` / `fail` / `skip` |
| `frame` | Visual/perceptual correctness. | always `skip` — not built yet |

This is grounded in one real artifact: every device run writes a `result.json` the grader reads
directly, shaped like this —

```json
{"playing_reached": true, "output_file_size": 7340032,
 "failure_reason": null, "build_passed": "N/A"}
```

`playing_reached` feeds the `runs` gate; `output_file_size` + `failure_reason` feed the `output`
gate; `build_passed` only matters for modes that build first (§10) — `"N/A"` for the modes that
don't.

A case's verdict is `pass` only if `static` passed **and** `runs`/`output` each passed or were
legitimately skipped (i.e., device wasn't requested, or the skill's mode has no runner).

---

## 10. The four device deploy modes

A skill's artifact isn't deployed and run the same way for every language. `SkillProfile`
(`backend/app/skills.py`) pins each onboarded skill to exactly one mode; all four are live today:

| Mode | Skill(s) | Build step? | Deploy script | Notes |
|---|---|---|---|---|
| **P** | `qimsdk-python-app-builder` | no | `deploy_mode_p.py` | scp the `.py` file, run it directly |
| **A** | `qimsdk-gstreamer-app-builder` (gst-launch artifact) | no | `deploy_mode_a.py` | a shell pipeline script, no compilation |
| **C** | `qimsdk-gstreamer-app-builder` (native-C artifact) | yes | `deploy_mode_c.py` | compiled **in-tree** — built as part of the existing QIM SDK source tree already on the device |
| **D** | `qimsdk-cpp-app-builder` | yes | `deploy_mode_d.py` | compiled **out-of-tree** — its own standalone CMake project, built independently of the QIM SDK tree |

One gstreamer skill genuinely produces two different artifact *types* (a shell pipeline vs. a
native C program) — rather than branch on artifact type inside one profile, it's modeled as two
separate `SkillProfile`s (`gst-launch` / `gst-c`) sharing one display name, grouped together in
the UI.

All four modes share one runner shape (`_make_device_runner`):

```mermaid
flowchart TD
  CLEAN["Clean stale output\nfiles on the device"] --> PRE["Preflight check"]
  PRE --> MODE{"mode needs\na build?\n(C or D)"}
  MODE -->|yes| BUILD["Build phase\n(extended timeout)"] --> RUN
  MODE -->|no| RUN["Run phase\n(watchdog timeout)"]
  RUN --> RESULT["Read back\nresult.json"]
  RESULT --> GRADE["_grade_result\n(§9)"]
  GRADE --> OVERRIDE{"process exited\nnon-zero?"}
  OVERRIDE -->|yes| FORCEFAIL["force fail,\nregardless of result.json"]
  OVERRIDE -->|no| GRADE
```

The one rule worth remembering from that last diamond: a non-zero process exit always overrides
a favorable-looking `result.json` — a script that crashes right after writing a falsely happy
result can't grade as a pass.

---

## 11. Auth model

Reads are always open; only writes (`POST`/`DELETE` routes — starting a run, cancelling,
retrying, creating a suite/test, uploading a skill) require a recognized identity:

```mermaid
flowchart TD
  REQ["write request arrives"] --> ON{"AUTH_ENABLED?"}
  ON -->|no| ALLOW["allowed\n(dev/test default)"]
  ON -->|yes| C1{"valid signed\nsession cookie?"}
  C1 -->|yes| ALLOW
  C1 -->|no| C2{"request from\nloopback host?"}
  C2 -->|yes| ALLOW
  C2 -->|no| C3{"X-Service-Token\nmatches SERVICE_TOKEN?"}
  C3 -->|yes| ALLOW
  C3 -->|no| DENY["401"]
```

The session cookie is set by a GitHub OAuth login (`/auth/login` → `/auth/callback`), signed
with stdlib `hmac` — no session-store dependency. Loopback exemption exists specifically so the
co-located self-hosted runner's `POST /api/runs` keeps working without its own login flow. The
third branch, `X-Service-Token`, exists for a caller that's neither a signed-in human nor
running on the same box as the backend — e.g. a future CI system calling in from somewhere else
entirely — by presenting a pre-shared header value instead; nothing in this deployment uses it
today, but the route exists so adding such a caller later doesn't require touching auth logic.
The backend refuses to even start if `AUTH_ENABLED=1` is set while `SESSION_SECRET` is still the
public default — that combination would let anyone forge a session cookie for any username.

**Today, `AUTH_ENABLED=0`** on the deployed box — every write is allowed, by design, for the
current internal team-testing phase.

---

## 12. Configuration

`backend/.env` (gitignored) wins over the process environment, which wins over a built-in
default.

| Key | Purpose |
|---|---|
| `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN` | **qgenie** (Qualcomm's internal gateway for model access) endpoint — passed explicitly to the Agent SDK, never inherited ambiently. |
| `SKILLS_REPO` | Local clone of the skills repo the evaluator pins commits from. |
| `DEPLOY_CWD` | Deploy scripts + their own `configs/.env` (device SSH creds) — kept separate from evaluator config. |
| `DEVICE_LABEL` | Display label and device-lock key. |
| `MAX_CONCURRENCY`, `DEVICE_TIMEOUT_S` | Concurrency cap, device-run watchdog. |
| `GEN_MAX_TURNS`, `GEN_MAX_BUDGET_USD` | Per-case Agent SDK hard limits ($2 / 40 turns by default) — real mode is capped, not unbounded. |
| `EVAL_MOCK` | Global mock-vs-real default when a run doesn't set its own `mock` (§3). |
| `DATABASE_URL`, `DASHBOARD_URL` | SQLite path; base URL used to build the "full run detail" link in PR comments. |
| `AUTH_ENABLED`, `SESSION_SECRET`, `SERVICE_TOKEN`, `GITHUB_OAUTH_CLIENT_ID/SECRET` | Auth (§11). |
| `GITHUB_TOKEN` / `GH_TOKEN` | Credential the backend itself uses to post PR comments (§6b) — distinct from anything Actions provides to a job. |
| `RETRY_WINDOW_S` (code constant, not a `.env` key) | ~1 hour (3600s) — how long a finished run stays retryable (§7). Called out here for completeness even though it isn't environment-configurable today. |

---

## 13. Deployment topology — today

A deliberately separate diagram from §1: this one is "what machine runs what process," not
"what calls what."

```mermaid
flowchart TB
  subgraph WIN["Windows dev machine (gaurmeht's laptop)"]
    DEVCODE["local clones,\nconfig authoring,\nSSH / gh CLI access"]
  end

  subgraph LV["hu-gaurmeht-lv (Linux, interim team-testing host)"]
    BACKEND["eval-backend.service\n(systemd --user)\nuvicorn, port 8000, 0.0.0.0\nAUTH_ENABLED=0, EVAL_MOCK=0"]
    RUNNERSVC["eval-runner.service\n(systemd --user)\nGH Actions runner\nlabels: self-hosted, qim-device"]
    BACKEND -.loopback.-> RUNNERSVC
  end

  subgraph GH["GitHub.com"]
    FORK[("gauravqcom/imsdk-skills\n(private fork — current test ground)")]
    UPSTREAM[("qualcomm/imsdk-skills\n(upstream — not yet touched)")]
  end

  subgraph DEV["Real device"]
    IQ[("iq-9075-evk\nreached over SSH,\nruns nothing of ours\npersistently")]
  end

  subgraph FUTURE["Not yet live"]
    AY[("ay-300d-linux2-ai\nblocked on IT account\nprovisioning — LAST task")]
  end

  RUNNERSVC -->|dispatched by| FORK
  BACKEND -->|SSH deploy + run| IQ
  BACKEND -->|gh pr comment| FORK
  DEVCODE -.->|git push, ssh, gh api| LV
  DEVCODE -.->|git push, ssh, gh api| GH
```

- **`hu-gaurmeht-lv`** is the one machine actually running the evaluator right now: both
  services are `systemd --user` units, enabled with `loginctl enable-linger` so they survive
  logout/reboot.
- **The fork is the current test ground, on purpose** — the plan is to prove the workflow out
  here for a few days with the team before raising a PR with these workflow files against the
  real `qualcomm/imsdk-skills`.
- **The device runs nothing of this system persistently** — it's purely an SSH target the
  backend deploys to and runs against, on demand, per case.
- **`ay-300d-linux2-ai`** is explicitly the last task in the overall plan, intentionally
  deferred until everything else is clean and validated elsewhere; currently blocked on an IT
  ticket to provision the account.

---

## 14. Current live status (point in time)

- **Real mode is on**, globally, on `hu-gaurmeht-lv` (`EVAL_MOCK=0`). This was a deliberate
  choice to let the new `eval-pr.yml`/`eval-release.yml` workflows exercise real generation +
  real device runs. **Caveat worth remembering:** the dashboard's New Run form never sends a
  `mock` field either, so it inherits this same global default — a teammate starting a run from
  the portal right now also gets real Claude spend + real device time (capped per-case by
  `GEN_MAX_BUDGET_USD`/`GEN_MAX_TURNS`/`DEVICE_TIMEOUT_S`, not unbounded). There is currently no
  code path to make PR-triggered runs real while keeping portal runs mock — that would need a
  small UI/API addition if it's ever wanted.
- **The self-hosted runner is registered and online**: `hu-gaurmeht-lv-qim-device`, labels
  `self-hosted` + `qim-device`, against `gauravqcom/imsdk-skills`.
- **4 skill profiles onboarded** (`py`, `cpp`, `gst-launch`, `gst-c`), **16 tests total**: one
  real test (`py-01`) plus 15 provisional ones (5 each for cpp/gst-launch/gst-c).
  **Only `py-01`'s golden has been through the correct generate→device→verify→freeze process
  (§4).** The other 15 are explicitly provisional placeholders — enough to exercise the pipeline
  wiring, not a trustworthy evaluation yet. Redoing them properly is tracked in §15.1, not
  started. (For scale: `imsdk-skills/sample-prompts/` already has 16/15/10/10 real candidate
  prompts for python/cpp/gst-launch/gst-c respectively — the 16 onboarded today are a small
  slice of what eventually could be onboarded, not the full catalog.)
- All 15 provisional prompts' referenced file paths were just cross-checked against what
  actually exists on the real device; one (`gst-c-08`, event-triggered-recording) had a wrong
  path and was fixed (`$HOME/media/...` → `$HOME/Downloads/qimsdk_samples/media/...`, same for
  `models/`/`labels/`). All others matched real device paths exactly, including
  `/etc/mahendra/...` for the two multistream-face tests, which looked suspicious but is a real
  path on this device.

---

## 15. Open items

Everything below is a real, currently-true gap — grouped by what kind of work closes it, roughly
ordered by how soon each one matters. This section gets updated as items close, not left to rot.

### 15.1 Test coverage & correctness — the most load-bearing gap

1. **Redo the 15 provisional cpp/gstreamer goldens** via the correct generate→device→verify→
   freeze process (§4) — not started. Until this happens, a cpp/gstreamer PR's pass/fail comment
   is exercising the pipeline, not giving a trustworthy answer about the actual code change.
2. **The onboarded set is a thin slice of the available real prompts.** `py`/`cpp`/`gst-launch`/
   `gst-c` have 1/5/5/5 tests onboarded against a real candidate catalog already sitting in
   `imsdk-skills/sample-prompts/` of 16/15/10/10 prompts respectively — most of a skill's actual
   behavior space currently has zero coverage. Onboarding more of these is separate, larger work
   from fixing the existing 15's goldens, and should happen after (not instead of) #1, using the
   same corrected process so new provisional data doesn't get added on top of old provisional data.
3. **No visual/frame grading** — the `frame` gate always reports `skip`. A generated app that
   runs to completion but produces a visually wrong result (wrong bounding boxes, wrong overlay
   position) currently grades the same as a correct one.
4. **No golden-authoring tool** — §4's process is correct but entirely manual: a script
   (`onboard.py`) plus a human watching one device run and eyeballing it. This doesn't scale to
   onboarding the dozens of candidate prompts in #2.

### 15.2 Rollout to the real repo — not yet proven end-to-end

5. **Only tested against the private `gauravqcom` fork**, deliberately, as the planned "prove it
   out for a few days" stage — no PR has been raised yet against the real `qualcomm/imsdk-skills`,
   and no self-hosted runner is registered there either. Both are the actual "go live" step.
6. **The one PR used to sanity-check triggering (fork PR #7) is now closed.** There is currently
   no open PR anywhere that exercises the just-fixed skill-aware `eval_pr_trigger.py` for real —
   it's been validated by YAML/syntax checks and unit tests, not by an actual PR firing it. Worth
   opening a fresh test PR (touching a non-python skill, to prove the fix) before trusting it live.
7. **PR comments are posted using `gauravqcom`'s personal access token** (broad scopes — repo
   admin, org admin, delete_repo — far beyond "comment on a PR"), configured as `GITHUB_TOKEN` in
   `backend/.env`. Fine for a personal fork; before this goes anywhere near the real org repo,
   this should become a narrowly-scoped bot/service-account token instead.
8. **The `ay-300d-linux2-ai` deploy** — explicitly the last task in the overall plan, blocked on
   an IT ticket to provision the account there.

### 15.3 Security & access control — accepted tradeoffs for *this* phase, not forever

9. **`AUTH_ENABLED=0`, backend bound to `0.0.0.0`** — fine for an internal, trusted-network,
   team-testing phase; needs revisiting before this is reachable by anyone outside that.
10. **`EVAL_MOCK` is one global switch** — there's no way to keep portal (dashboard) runs mock
    while PR runs are real, or vice versa. Right now that means every manual dashboard run also
    spends real Claude $ and real device time, with nothing in the UI warning the person clicking
    "start run" that this is the case.
11. **`X-Service-Token` auth is wired in code but has no real caller yet** (§11) — unverified
    end-to-end; exists for a future caller that doesn't exist today.

### 15.4 Operational — would matter more at larger scale or longer uptime

12. **No monitoring or alerting.** `systemd` auto-restarts a crashed `eval-backend`/`eval-runner`
    process, but nobody is notified either way — a backend crash, the runner going offline, or
    the device becoming unreachable for an extended stretch would currently only be noticed by
    someone checking manually.
13. **No browser-driven end-to-end test of the dashboard UI.** All verification to date is
    API-level plus static embedded-script checks — the actual UI has never been exercised by a
    real browser automation pass.

### 15.5 Deferred by design — not bugs, not urgent

14. **Production-scale storage/queue** (Postgres, a real job queue) — deliberately deferred until
    the in-process SQLite + `asyncio.create_task` model shows real evidence of not fitting.
15. **The larger `agents-check.yml` design** in `PR_AUTOMATION.md` (deterministic bot checks for
    metadata/`skills.json`/SPDX headers/secrets, plus an AI-judgment pass against `AGENTS.md`'s
    structural rules) — reviewed, not built.

---

## 16. Glossary (quick lookup)

| Term | One-line definition |
|---|---|
| QIM SDK | Qualcomm's SDK for building media-pipeline apps on Snapdragon devices. |
| Skill | An onboarded Claude Code skill package, pinned to a git commit. |
| Agent SDK | The programmatic version of the Claude Code harness, used here with no human at the keyboard (§5). |
| Artifact | The actual generated code file(s) Claude writes for one test. |
| Test | One fixed prompt + its golden. |
| Suite | A named subset of a skill's tests; `default` = all, virtual. |
| Golden | The frozen, human-verified correct-answer element set for one test. |
| Run | One request → fans out into cases. Started from the dashboard ("portal") or a GitHub PR. |
| Case | One test's actual evaluation inside a run. Tracks two parallel fields, `status` (pending/running/ok/fail/cancelled) and `verdict` (incomplete/pass/fail/cancelled) — see §7. |
| Gate | One independent piece of pass/fail/skip evidence (`static`/`runs`/`output`/`frame`). |
| PLAYING | The GStreamer pipeline state meaning "actively running," not just started — what the `runs` gate checks for. |
| Verdict | A case's final pass/fail. |
| Mode P/A/C/D | Which device-deploy mechanics a skill artifact needs (§10). |
| Origin | `portal` or `pr` — who started a run. |
| Mock outcome | A per-run fake-but-realistic override for every slow/external step (§3). |
| Seam | The real/mock dispatch point for one slow/external capability (`seams.py`). |
| Debounce (check) | Skipping a duplicate PR-triggered run when one already exists for the same commit (§6b). |
| SPA / dashboard / portal | All the same thing: the browser-based UI, a single-page app that never does a full page reload. |

---

## 17. Where things actually live

| Concern | File(s) |
|---|---|
| Mock/real dispatch | `backend/app/seams.py`, `backend/app/mocks.py` |
| Orchestration (provision/generate/grade/device/store) | `backend/app/executor.py` |
| Per-skill contract (folder, files, mode, extractor) | `backend/app/skills.py` |
| DB schema | `backend/app/models.py` |
| Read API shaping | `backend/app/repository.py` |
| Routes | `backend/app/main.py` |
| Auth | `backend/app/auth.py` |
| Shared report renderer (PR comment + dashboard) | `backend/app/reports.py` |
| GitHub posting | `backend/app/github.py` |
| Test/golden onboarding | `backend/app/onboard.py` |
| Dashboard SPA | `ui/index.html` |
| GitHub workflow files | `.github/workflows/eval-pr.yml`, `eval-release.yml` |
| PR-triggered skill detection (§6b) | `.github/scripts/eval_pr_trigger.py` |
| Deploy runbook for the last remaining host | `design-v2/DEPLOY.md` |
| Full chronological history / why decisions were made | `design-v2/progress/HISTORY.md` |
| Every constraint + why + what breaks if violated | `design-v2/progress/CONSTRAINTS.md` |
| Forward plan / task breakdown | `design-v2/progress/PLAN.md`, `progress/MICROPLAN.md` |
| Real candidate prompts not yet onboarded (§15.1) | `imsdk-skills/sample-prompts/` |
