# Simplification pass — full report

Scope: "Do a full review of the design and codebase and simplify as much as you can... ensure
very simple and clean design." Goal was to remove duplication and stale representations,
centralize shared vocabulary/configuration, and make backend/UI/docs match the actual
implementation — without changing the product's actual behavior or resetting the live
evaluation database (`data/eval.db`).

Status at time of writing: changes are complete and verified in the working tree, not yet
committed (see `git status` / `git diff` for the live diff). Files touched are listed in
[`CHANGELOG.md`](CHANGELOG.md)'s "Uncommitted" section.

---

## 1. Removed: evaluator-owned coupling to a skill's own verify script

**Before:** the executor ran a `Verify artifact` step that invoked
`skill_dir/references/<profile.verify_script>` — a bash script owned by the skill itself —
between generation and static grading. `SkillProfile.verify_script` named which script to run.

**Decision:** the user explicitly called this out — "this doesn't scale" / "get rid of that
whole step altogether in my opinion." A skill's internal linting conventions are the skill's own
business, not the evaluator's. Trusting a skill's self-report of its own correctness is the exact
kind of unverifiable claim an independent evaluator exists to avoid. One such script had already
caused a false failure in this project that required editing the skill's own internals to fix.

**Changes:**
- `backend/app/skills.py`: removed `SkillProfile.verify_script` field entirely.
- `backend/app/executor.py`: removed the `verify()` function and the `Verify artifact` step from
  `_run_case()`. The gate that previously depended on `vstatus == "ok"` now depends only on
  `sstatus == "pass"` (static grade).
- `backend/app/seed.py`: removed the seeded `Verify artifact` step from demo data.
- `ui/index.html`: removed `Verify artifact` from the hardcoded stage list (stage list is now
  server-provided — see §3).
- `design-v2/DESIGN.md`: documents the pipeline as
  `Provision → Generate → Static grade → Device` with no verify stage, and states explicitly that
  the evaluator does not invoke a skill-provided verification script.

**What the evaluator trusts instead, unchanged:** its own static element-comparison grading, and
(when a device run is requested) real device evidence — `runs` (did it reach PLAYING) and
`output` (is the produced file valid). Frame grading remains unconfigured and always reports
`skip`.

---

## 2. Centralized configuration and `.env` parsing

**Before:** `backend/app/config.py` had a private `_load_env_file()`; `backend/app/executor.py`
independently re-implemented the same KEY=VALUE parsing loop in `_device_env()` for
`DEPLOY_CWD/configs/.env`. `backend/app/db.py` and `backend/app/repository.py` and
`backend/app/main.py` each independently recomputed the repo root via
`Path(__file__).resolve().parents[N]`.

**Changes:**
- `backend/app/config.py` now exports a reusable `read_env_file(path) -> dict[str, str]`:
  ```python
  def read_env_file(path: Path) -> dict[str, str]:
      """Read the small KEY=VALUE files used for service and device configuration."""
      if not path.is_file():
          return {}
      return {
          key.strip(): value.strip()
          for raw_line in path.read_text().splitlines()
          if (line := raw_line.strip()) and not line.startswith("#") and "=" in line
          for key, value in [line.split("=", 1)]
      }
  ```
  `backend/.env` parsing and `executor._device_env()` (for `DEPLOY_CWD/configs/.env`) both call
  this now, instead of each having their own copy.

  Note on a syntax pitfall hit while writing this: the first attempt tried
  `for line in ... if (line := line.strip())`, which Python rejects —
  *"assignment expression cannot rebind comprehension iteration variable"*. Fixed by iterating as
  `raw_line` and binding `line` via the walrus separately.

- `backend/app/db.py`, `backend/app/repository.py`, `backend/app/main.py` all now derive the repo
  root from `config.REPO` instead of each recomputing `Path(__file__).resolve().parents[N]`
  independently (fragile — wrong if a file ever moves a directory level).

---

## 3. Centralized pipeline-stage vocabulary

**Before:** the executor wrote stage name strings ("Provision skill", "Generate app", etc.)
directly as literals at each `_add_step`/`_start_step` call. `ui/index.html` kept its own
hardcoded parallel list (`STAGES=["Provision skill","Generate app","Verify artifact","Static
grade","Device (deploy & run)"]`) purely to compute "what's the next stage" for the in-progress
placeholder row. The two lists could silently drift (and had already drifted — the UI's list
still had `Verify artifact` after the stage was removed from the executor).

**Changes:**
- `backend/app/skills.py` now defines the one canonical list:
  ```python
  STAGES = ("Provision skill", "Generate app", "Static grade", "Device (deploy & run)")
  ```
- `backend/app/executor.py` imports `STAGES = skills.STAGES` and indexes into it
  (`STAGES[0]`..`STAGES[3]`) instead of repeating literals.
- `backend/app/repository.py`'s `case()` now includes `"stages": skills.STAGES` in the API
  response for a case.
- `ui/index.html`'s case view reads `c.stages` from the API instead of hardcoding its own copy:
  ```javascript
  const nextStage=(c.stages||[]).find(n=>!done.includes(n));
  ```

This is the fix that also resolves the stale "Verify artifact" entry that had been left behind in
the UI's own list after the stage was removed server-side.

---

## 4. Suite resolution: one implementation instead of three

**Before:** `Repository` had three overlapping methods: `suites()` (list, with its own inline
"default = every test" logic), `suite_test_ids()` (resolve a suite selection to IDs, with the
*same* "default" logic duplicated), and `suite_name()` (look up a display name, again duplicating
the "no suite_id → Default" branch). `main.py`'s `start_run()` then called `suite_test_ids()` to
get IDs and separately re-queried `Test` rows by those IDs — fetching tests twice.

**Changes:** collapsed to one primitive, `Repository.resolve_suite()`:
```python
def resolve_suite(self, skill_id: str, suite_id: Optional[str]) -> tuple[str, list[models.Test]]:
    """Return a suite's display name and tests. ``None`` is the virtual Default suite."""
    if not suite_id:
        return "Default", self.s.scalars(
            select(models.Test).where(models.Test.skill_id == skill_id)
        ).all()
    suite = self.s.get(models.Suite, suite_id)
    if not suite or suite.skill_id != skill_id:
        raise ValueError(f"unknown suite: {suite_id}")
    return suite.name, list(suite.tests)
```
`suites()` and `suite_detail()` now both call `resolve_suite()` instead of re-deriving the
"default" branch themselves. `main.py`'s `start_run()` calls `resolve_suite()` once and gets back
both the label and the actual `Test` rows — no second query. A small `_test_summary()` static
helper removes the last bit of duplicated dict-shaping between `suites()` and `suite_detail()`.

---

## 5. Static-grade set logic simplified

**Before** (`executor.static_grade`):
```python
core = (set(golden_elems.get("imsdk", [])) | set(golden_elems.get("opensource", []))) - PLUMBING
missing = sorted(core - gset)
extra = sorted(gset - (set(golden_elems.get("imsdk", [])) | set(golden_elems.get("opensource", []))) - PLUMBING)
```
The golden element union was computed twice, and the `PLUMBING` subtraction was applied
inconsistently (once before the missing-diff, once inline in the extra-diff).

**After:**
```python
golden = set(golden_elems.get("imsdk", [])) | set(golden_elems.get("opensource", []))
missing = sorted((golden - PLUMBING) - gset)
extra = sorted(gset - golden - PLUMBING)
```
Same result, computed once, same `PLUMBING` treatment applied consistently in both directions.

---

## 6. Device cleanup: one SSH round trip instead of N

**Before** (`executor.device_clean`):
```python
for p in output_files:
    _, out, _ = c.exec_command(f"rm -f '{p}'")
    out.channel.recv_exit_status()
```
One SSH `exec_command` round trip per output file. Also built the shell command with an f-string
and single-quotes, which is fragile if a filename ever contained a quote.

**After:**
```python
_, out, _ = c.exec_command("rm -f " + " ".join(shlex.quote(p) for p in output_files))
out.channel.recv_exit_status()   # one SSH command, regardless of output-file count
```
One command regardless of file count, and `shlex.quote()` makes the quoting correct instead of
hand-rolled.

---

## 7. `main.py`: removed `shell=True`, moved blocking work off the event loop, trimmed duplicate session handling

**Git ref resolution before:**
```python
rp = subprocess.run(f'git -C "{executor.SKILLS_REPO}" rev-parse {version_label}',
                    shell=True, capture_output=True, text=True)
```
Ran synchronously (blocking the event loop during every run-start) and used `shell=True` with
string interpolation — unnecessary shell-injection surface for a value (`version_label`) that
ultimately comes from a RunRequest body.

**After:**
```python
rp = await asyncio.to_thread(
    subprocess.run, ["git", "-C", str(executor.SKILLS_REPO), "rev-parse", version_label],
    capture_output=True, text=True,
)
```
Argument list (no shell parsing), and run on a worker thread via `asyncio.to_thread` so it doesn't
block other requests while git resolves the ref.

**Suite/session handling:** `create_suite()` and `delete_suite()` previously opened their own
`SessionLocal()` and manually closed it on every exit path (including early-return error paths,
which were easy to miss — and had been missed, since the error paths didn't close the session).
Both now take the existing request-scoped `Repository = Depends(get_repo)` dependency, which
closes its session once per request unconditionally, including on exceptions.

**Case creation:** replaced a `for` loop of individual `s.add(...)` calls with one
`repo.s.add_all(models.Case(...) for i, t in enumerate(tests))`.

**Validation added:** `start_run()` previously defaulted `effort` to `"low"` and passed whatever
`model` string arrived straight through with no validation. Now:
```python
model = gen.get("model", "claude-sonnet-5")
effort = gen.get("effort", "low")
if not model:
    raise HTTPException(400, "generation model is required")
if effort not in {"low", "medium", "high", "xhigh", "max"}:
    raise HTTPException(400, f"unsupported effort: {effort}")
```

---

## 8. `repository.py`: N+1 read reduction

**Before:** `runs()` loaded each `Run` row, and the API response iterated `r.cases` per run —
triggering a lazy-load query per run. `run()` (single-run detail) similarly lazy-loaded
`r.cases` and then `c.test.title` per case — one query per case, per run-detail request, every
~2.5s poll while a run is active.

**After:** both queries eager-load the relationships they're about to read:
```python
# runs()
select(models.Run)
    .where(models.Run.skill_id == skill_id)
    .order_by(models.Run.started_at.desc())
    .options(selectinload(models.Run.cases))

# run()
select(models.Run)
    .where(models.Run.id == run_id)
    .options(selectinload(models.Run.cases).selectinload(models.Case.test))
```
`selectinload` issues one extra query per relationship level (not one per row), so this turns
O(n) queries into O(1) regardless of case/run count.

**Left as-is, documented, not fixed in this pass:** `_run_number()` still loads every sibling run
for a skill to compute a run's display index (`siblings.index(r) + 1`), including from case-detail
polling. Not changed because replacing it with a count/sequence query is a real (if small) design
decision, not an opportunistic cleanup, and there's no performance evidence yet that it matters at
current run volumes.

---

## 9. Agent SDK generation session hardened for reproducibility and real error detection

A dedicated SDK-verification pass (see §10) found the generation session was not as isolated or
as honest about failure as the pinned-skill-evaluation goal requires. Four fixes:

**a. Explicit tool allowlist, correct field name.**
Before: `allowed_tools=["Read", "Write", "Edit", "Bash", "Glob", "Grep"]`. In the installed
`claude-agent-sdk`, `allowed_tools` is a *runtime permission* list (which already-available tools
don't need a permission prompt), not the field that controls which built-in tools are even loaded.
The field that actually restricts the built-in tool surface is `tools`. Fixed:
```python
tools = ["Read", "Write", "Edit", "Bash", "Glob", "Grep"]
opts = ClaudeAgentOptions(..., tools=tools, ...)
```

**b. Ambient settings and MCP config disabled.**
Added `setting_sources=[]` (don't load user/project/local Claude settings — a stray
`~/.claude/settings.json` on the backend host should never change what a pinned-skill generation
session can do) and `strict_mcp_config=True` (don't load ambient MCP server configuration). Both
matter specifically because this is a *reproducibility* tool: two runs of the same pinned skill
version should behave identically regardless of what's configured on the host machine running the
backend.

**c. `ResultMessage.is_error` now treated as a real failure.**
Before, the result-message handler only logged a "done" line with turn count and cost — it never
checked `is_error`. A session that hit `max_turns`, `max_budget_usd`, or any other SDK-terminal
error still logged green "done" and the pipeline proceeded to static-grade whatever partial files
happened to exist, potentially reporting a pass on an incomplete generation. Fixed:
```python
failed = bool(getattr(m, "is_error", False))
stop = getattr(m, "subtype", None)
...
state = "failed" if failed else "done"
emit(["r" if failed else "g", f"{state}: {tele['turns']} turns, ${cost:.3f} "
                               f"({tin + cache} in / {tout} out tokens; {stop})"])
if failed:
    raise RuntimeError(f"Agent SDK ended with {stop}: {getattr(m, 'errors', None) or 'no detail'}")
```
This now raises, which the existing per-case retry-once-then-fail logic in `_run_case()` already
handles correctly — it was just never being triggered by this condition before.

**d. Trajectory file closed deterministically.**
Before: `traj = path.open(...)` / `traj.close()` at the end of the function body — if `query()`
raised (including the new error case above), the file handle leaked. Fixed by wrapping the whole
streaming loop in a `with (...).open(...) as traj:` block, so the file closes on every exit path.

---

## 10. Declared runtime dependencies that were implicitly relied on

**Before**, `backend/requirements.txt` listed only:
```
fastapi>=0.110
uvicorn[standard]>=0.29
sqlalchemy>=2.0
```
But the actual running code imports and depends on more than that: `UploadFile` needs
`python-multipart`; `/view/{path}` for `.md` files imports `markdown`; `/view/{path}` for non-`.md`
files imports `pygments`; every real generation imports `claude_agent_sdk`; device cleanup imports
`paramiko`. None of these were declared, so a fresh `pip install -r requirements.txt` on a new
host would fail at first real use of any of those code paths, not at install time.

**After:**
```
fastapi>=0.110
uvicorn[standard]>=0.29
sqlalchemy>=2.0
python-multipart>=0.0.9
markdown>=3.6
pygments>=2.17
claude-agent-sdk==0.2.180
paramiko==5.0.0
```
`claude-agent-sdk` and `paramiko` are pinned exactly (`==`), matching the locally verified
installed versions, since generation/device behavior is sensitive to the SDK version; the others
use a `>=` floor since they're lower-stakes utility libraries.

`backend/README.md` also now documents a host prerequisite that was previously undocumented: the
**Claude Code CLI** must be installed on the backend host, because the installed
`claude-agent-sdk` launches that CLI as a subprocess for every headless generation session — `pip
install` alone is not sufficient to make generation work on a fresh machine.

---

## 11. Dashboard (`ui/index.html`) fixes and simplifications

**a. Regression fix — stale function reference.** A prior edit removed the `runWord(...)` helper
in favor of centralized status helpers, but `_runs()` still called `runWord(r.status)` — a latent
`ReferenceError` that would have thrown the first time the Runs screen rendered. Found and fixed
during this pass, before it shipped.

**b. Status formatting centralized.** Three separate inline conditionals for "is this
running/pending, and if not what word do I show" (one each in `_runs()`, `_run()`, `_case()`) were
replaced with three small shared helpers:
```javascript
const isActive=s=>s==='running'||s==='pending';
const statusText=s=>isActive(s)?'running':s==='ok'?'pass':s==='incomplete'?'incomplete':'fail';
const statusLabel=(s,dark=false)=>
  isActive(s)
    ? `<span class="spin${dark?' d':''}"></span> running`
    : statusText(s);
```
All three call sites now call `statusLabel(...)` (with `dark` controlling the spinner color
variant used in list rows vs. the page-level badge).

**c. Prompt text cached instead of re-fetched every poll.** The case page fetches its test's
prompt file (`c.prompt_ref`) for display, and the whole case view re-renders on every ~2.5s poll
while the case is active — which was re-issuing an identical `fetch()` for the same immutable
prompt file every single poll. Added a tiny cache:
```javascript
const promptCache=new Map();
const promptText=ref=>{
  if(!promptCache.has(ref)) {
    promptCache.set(ref, fetch(ref).then(r=>r.text()).catch(()=>"(prompt unavailable)"));
  }
  return promptCache.get(ref);
};
```
`_case()` now calls `await promptText(c.prompt_ref)` instead of fetching directly.

**d. Stage list now server-provided**, see §3 above.

**e. Dead code removed:** an unused `dot(...)` SVG-dot helper (superseded by `sico(...)`), and an
unused `el` loop variable left behind in the case view.

**f. Stale help text corrected.** `GATE_REF.static`'s help copy still said "Verification
passed"/"Verification failed" after the separate verify stage had been removed from the pipeline —
a documentation-only inconsistency (the gate itself was already computed correctly from static
grading alone), fixed to say "Static grade passed"/"Static grade failed". The `Test (case) status`
help row's "generation/verification itself failed" was similarly updated to "generation itself
failed".

**Presentation note, not a code issue:** `ui/index.html` was originally saved with CRLF line
endings. Editing tools and `git diff --check` normalization produced a large raw line-count diff
purely from line-ending noise; `git diff --ignore-space-at-eol --stat` confirms the actual
substantive change is small, and `git diff --check` passes clean after normalizing to LF.

---

## 12. Documentation rewritten to match the implementation

**`design-v2/DESIGN.md`** was fully rewritten (not incrementally patched) from a longer, partly
speculative document into a shorter one that describes only what exists:
- No verify stage (§1 above).
- Static grading documented accurately as regex-based extraction + set comparison against a
  golden, not as an LLM-based fact-extraction step (an earlier doc draft had implied the latter).
- No invented `JobQueue` abstraction — concurrency is documented as what it actually is:
  `asyncio.create_task` per run, an `asyncio.Semaphore` capping concurrent cases, and a per-device
  `asyncio.Lock` serializing only the device stage.
- Frame grading documented as always `skip` today (not yet configured), not as partially working.
- The GitHub Actions/self-hosted-runner flow is documented as architecture that exists and runs
  today (verified live against a real PR — see `48be173`/`e16b72f`), while explicitly stating that
  the actual `.github/workflows/*.yml` files are not yet in this repository — the design for those
  lives separately in `PR_AUTOMATION.md`.
- States plainly, rather than omitting, that the runner-to-backend call currently has no
  authentication beyond loopback trust — an honest limitation, not a gap to paper over.

**`docs/README.md`** (the original pre-implementation archive) was not deleted — it's still useful
background — but now opens with an explicit pointer so a reader doesn't mistake it for current
truth:
> This folder is the **original pre-implementation design archive**... For the current
> implemented system, start with [`../design-v2/DESIGN.md`](../design-v2/DESIGN.md).

**`backend/README.md`** previously described `POST /api/runs` as returning `501` ("phase 1–2",
not yet implemented) — stale from before the executor existed. Now documents the real behavior
(`provision → generate → static grade → optional device run`), documents the Claude Code CLI host
prerequisite (§10), and adds an explicit warning:
> Do not run `python -m app.seed` on an existing environment unless resetting the evaluation
> database is intentional.

---

## 13. Duplicate teaching-page cleanup

Three untracked standalone Agent SDK teaching pages (`design-v2/block-01-basic-session.html`,
`block-02-files-and-tools.html`, `block-03-pointing-at-skill.html`) duplicated content already
present, more completely, in the canonical tabbed page `design-v2/blocks.html` (built per the
user's explicit "evolving tabs" preference — one page, independent tabs, each showing the whole
system at that stage rather than a diff). The three standalone pages' only inbound/outbound links
were to each other and to `architecture-overview.html`; nothing else in the repo referenced them.
Deleted as pure duplication. Cross-links were added between the three canonical teaching artifacts
(`blocks.html`, `architecture-overview.html`, `github-auth.html`) so each links to the other two.

---

## Verification performed

No real model generation and no real device execution were run during verification, by design —
the point was to confirm plumbing without spending model budget or touching real device state or
the live `data/eval.db` artifacts.

| Check | Result |
|---|---|
| `python -m compileall -q backend/app` | passed |
| Dashboard's embedded `<script>` extracted and run through `node --check -` | passed |
| `git diff --check` (no trailing-whitespace/line-ending errors) | passed |
| `GET /api/skills`, `/api/suites?skill=py`, `/api/runs?skill=py` against the live backend | 200, correct shape |
| Suite CRUD: create a temp suite → read it → delete it → confirm 404 after | passed |
| Start-run suite selection: patched `executor.run_executor` with a no-op, created a one-test suite, submitted `POST /api/runs`, confirmed the run's only case was that suite's one test, cleaned up the temp suite/run rows | passed (no model/device call made) |
| Repository eager-loading smoke test (run/case relationship reads) | passed |
| UI helper smoke test (`ok→pass`, `incomplete` stays `incomplete`, dark spinner variant, prompt-cache dedup) under Node with a stubbed `window` | passed |
| Agent SDK option construction smoke test (explicit `tools`, `setting_sources==[]`, `strict_mcp_config` set) | passed |
| Agent SDK error-result smoke test (mocked `ResultMessage(subtype='error_max_budget_usd', is_error=True)` → `generate()` raises) | passed |
| Run input validation smoke test (invalid `effort` value → `400`) | passed |
| `design-v2/blocks.html` / `github-auth.html` inline script syntax via `node --check` | passed |
| Live dashboard response (`GET /`) contains expected page title | passed |

## Explicitly deferred (not required for this pass, not forgotten)

1. `models.Step.log_ref` is unused (all current logs go through `log_json`); removing it needs a
   deliberate schema step since `db.py`'s startup schema setup is additive-only, not migration-aware.
2. Executor DB-write helpers (`_set_case`, `_add_step`, `_start_step`, `_append_step`,
   `_finish_step`, `_add_gate`) open/commit/close a session synchronously and can be called from
   async code — a potential event-loop stall under heavy concurrent live-logging. Needs a focused
   design, not an opportunistic patch.
3. `Repository._run_number()` still loads every sibling run to compute a display index; a
   count/sequence-based approach would be better at scale but there's no evidence yet that current
   run volumes need it.
4. Real GitHub Actions workflow files (`eval-pr.yml`, `eval-release.yml`, `agents-check.yml`) are
   designed in `PR_AUTOMATION.md` but not yet written — intentionally out of scope for a
   simplification pass.
5. No browser-driven end-to-end click-through of the dashboard was performed in this pass (API
   and embedded-script correctness were verified instead, to avoid speculative UI findings without
   a visual pass). Recommended as the next verification step if visual regressions are a concern.
