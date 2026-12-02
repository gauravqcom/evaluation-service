# MOCK_MODE.md — the four seams, the mock toggle, the realism contract

## 1. The four seams

`backend/app/seams.py` is the single switch point between real and mock execution. The executor's
orchestration (`executor._run_case`) never calls a real or mock implementation directly — it calls
through one of these four functions, and each one decides:

| Seam | `seams.py` function | Real impl | Mock impl |
|---|---|---|---|
| Generator | `generate()` (line 45, async) | `executor.generate()` — live Agent SDK session | `mocks.generate()` — writes an entry file directly |
| Provisioner | `provision()` (line 35) | `executor.provision()` — git archive / upload copy | `mocks.provision()` — returns a fixture dir |
| DeviceRunner | `device_stage()` (line 59) | `executor.device_stage()` — SSH deploy/run/pull | `mocks.device_stage()` — writes `result.json` directly |
| GitHubReporter | `report()` (line 69) | `executor.report()` → `github.post_run_comment()` — posts a PR comment via `gh` | `mocks.report()` — appends to `mocks.POSTED_REPORTS` |

Each `seams.py` function lazily imports `executor` or `mocks` *inside the function body*
(`seams.py:13-14` explains why: `executor` imports `seams` at module load, so `seams` importing
`executor` back at module load would cycle).

There's a fifth, related function that isn't one of the four "core" seams: `device_health(mock)`
(`seams.py:80`) — a pre-run-only health check (see §5). It follows the identical real/mock pattern
but gates whether a run is allowed to start at all, rather than driving an outcome inside a run.

Note: the docstring on `seams.report()` (`seams.py:71`) still says "the real reporter is a no-op
stub until A2 wires GitHub" — that comment is stale. `executor.report()` (`executor.py:517`) now
delegates to `github.post_run_comment(run.id)`, which posts a real PR comment via the `gh` CLI when
the run's `origin == "pr"` and a `GITHUB_TOKEN`/`GH_TOKEN` is configured. Trust the code in this
doc, not that comment.

## 2. The mock toggle: global default + per-run override

`seams.mock_outcome(run)` (`seams.py:25`) decides, for a given `Run` row, whether to mock and with
which outcome:

```python
def mock_outcome(run) -> str | None:
    per_run = getattr(run, "mock", None)
    if per_run:
        return per_run
    g = (config.get("EVAL_MOCK") or "").strip().lower()
    return "pass" if g and g not in ("0", "false", "no", "off") else None
```

- **Per-run wins.** `run.mock` is a column on `models.Run` (`models.py:78`), set at run-creation
  time from the request body (`main.py:238`: `gen.get("mock") or req.get("mock")`).
- **Global fallback.** If `run.mock` is unset, the `EVAL_MOCK` env var (via `backend/.env` or
  process env) decides; any truthy value other than `0/false/no/off` mocks with outcome `"pass"`.
- **Why persisted, not passed around.** The executor never holds the original request dict past
  run creation — `executor.run_executor()` reloads the `Run` fresh from the DB by id
  (`executor.py` `_run_case`/`run_executor`). If the mock selector weren't a real column, a mocked
  run would silently become real the moment the request object went out of scope. Persisting it on
  `Run.mock` is what makes `mock_outcome()` able to decide correctly from the DB alone.

## 3. The outcome selectors (`seams.OUTCOMES`)

```python
OUTCOMES = ("pass", "fail-missing", "gen-error", "device-fail")
```

| Outcome | What `mocks.generate()` does | What `mocks.device_stage()` does | Resulting pipeline behavior |
|---|---|---|---|
| `pass` | Writes every golden element into the entry file | `playing_reached=true` | Static grade passes, device/output gates pass, verdict pass |
| `fail-missing` | Drops one non-`PLUMBING` golden element (`mocks.py:44-48`) | `playing_reached=true` | Static grade fails (missing core element) — exercises the "missing" gate path |
| `gen-error` | Raises `RuntimeError("[mock] simulated generation failure")` | n/a — never reached | Exercises the generation-failure/retry path |
| `device-fail` | Writes all golden elements (generation succeeds) | `playing_reached=false`, `failure_reason` set | Static grade passes but the device/output gates fail — exercises a post-generation device failure |

A fifth string, `"device-unhealthy"`, is accepted only by the pre-run health gate (§5) — it is not
in `seams.OUTCOMES` and is not a run outcome; `main.py:239` allows it through validation as a
special case specifically so the health-gate-refusal path is testable under mock.

## 4. The realism contract (D-3)

Mocks are not stubs — they produce artifacts the *real* downstream logic (grader, gates, verdict,
UI) consumes unmodified, so the pipeline is tested, not the plumbing:

- **Mock generation writes a real entry file.** `mocks.generate()` (`mocks.py:37`) writes
  `workdir / profile.primary_entry` with source text containing the actual golden element names
  (`mocks._render_entry()`, `mocks.py:70-91`, keyed off the entry's file extension — `.py`, `.sh`,
  `.c/.cc/.cpp`). `executor.extract_elements()` (the same regex extractor used to grade *real*
  generated code) recovers these names back out, so static grading runs genuinely, not by
  assertion.
- **Mock device writes a real `device-io/result.json`.** `mocks.device_stage()` (`mocks.py:94`)
  writes the same keys the real `deploy_mode_p.py` writes per
  `imsdk-skills/skills/prod/qimsdk-deploy/references/result-format.md`: `playing_reached`,
  `output_file_size`, `failure_reason`, `build_passed`. The real gate roll-up and verdict logic in
  `executor._run_case` reads this file exactly as it would a real device result.
- Net effect: everything downstream of generation/device (static grader, `_add_gate`, verdict
  roll-up, `reports.run_rollup`, the dashboard UI) is exercised for real on mock input.

## 5. The device health gate (A1)

Separate from the four outcome selectors: before a device-required run is allowed to start,
`main.py:244-247` calls `seams.device_health(mock)`. If it reports unhealthy, `POST /api/runs`
returns `503 device not ready: <detail>` and no `Run`/`Case` rows are created at all.

- Real: `executor.device_health()` (`executor.py:321`) opens an SSH connection to the device and
  runs `exec_command("true")`.
- Mock: `mocks.device_health(selector)` (`mocks.py:124`) returns `(False, "[mock] device
  unreachable")` only when the selector is exactly `"device-unhealthy"`; any other selector (or
  the global `EVAL_MOCK` default) reports healthy.

## 6. How to trigger a mock run

Two ways, same `mock_outcome()` resolution:

1. **Per-run**, via the run-creation request:
   ```json
   POST /api/runs
   {"skill": {...}, "generation": {"model": "...", "effort": "low", "mock": "fail-missing"}, ...}
   ```
   (`mock` may also be a top-level `req["mock"]` key — `main.py:238` checks both.)
2. **Globally**, by setting `EVAL_MOCK=1` (or `true`/anything not in `0/false/no/off`) in
   `backend/.env` or the process environment — every run then defaults to outcome `"pass"` unless
   a per-run `mock` overrides it. This is how `backend/tests/conftest.py` makes the whole test
   suite hermetic.
