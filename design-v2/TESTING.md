# TESTING.md — running and extending the harness

## 1. Run it

```bash
cd backend
python -m pytest tests/ -q
```

Test-only deps (`pytest>=8.0`, `httpx>=0.27`) are in `backend/requirements.txt` under the
`# test-only` comment, installed by the same `pip install -r requirements.txt` as everything
else. `backend/tests/test_github_flow.py::test_workflow_yaml_valid` additionally
`pytest.importorskip("yaml", ...)` — `pyyaml` is not a requirement, so that one check skips
(not fails) if it isn't installed.

Current suite (`backend/tests/`): `test_api_smoke.py`, `test_concurrent_writes.py`,
`test_db_isolation.py`, `test_extractors.py`, `test_github_flow.py`, `test_health.py`,
`test_mock_pipeline.py`, `test_onboard.py`.

## 2. Why `conftest.py` looks the way it does

`backend/tests/conftest.py` sets environment *before importing anything under `app.*`*:

```python
_TMP = Path(tempfile.mkdtemp(prefix="eval-tests-"))
os.environ["DATABASE_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"
os.environ["EVAL_MOCK"] = "1"          # mock-by-default (M3)

from app import executor, seed   # noqa: E402  (import after env is set)
from app.main import app         # noqa: E402
```

This order is load-bearing, not style. `backend/app/db.py` reads `DATABASE_URL` (via
`config.get("DATABASE_URL")`) at **module import time** to build the SQLAlchemy engine; by the
time a test function runs, it's too late — the engine already points wherever it pointed at
import. Importing `app.db` (transitively, via `app.main`) before the env var is set would wire
the test run to the real `data/eval.db`. Same reasoning for `EVAL_MOCK` via `app.config` — it's
read once (`config._FILE`/env lookups happen at call time through `config.get()`, but the point
still stands that any code that caches a config value at import time needs the env set first).

After import, `conftest.py` also redirects the executor's on-disk artifact trees so tests never
touch the repo's real `runs/`, `cache/skills/`, or `uploads/`:

```python
executor.RUNS = _TMP / "runs"
executor.CACHE = _TMP / "cache" / "skills"
executor.UPLOADS = _TMP / "uploads"
```

## 3. The two fixtures

- **`client`** — a `fastapi.testclient.TestClient` wrapping the real `app`, with the throwaway DB
  seeded (`seed.seed_if_empty()`, non-destructive). Use this for HTTP-boundary tests: route
  validation, status codes, request/response shapes — anything that exercises `main.py`'s
  endpoint logic itself (e.g. `test_api_smoke.py`'s suite CRUD, `test_onboard.py`'s
  `POST /api/tests`, `test_health.py`'s 503 refusal).
- **`run_mock`** — a `function(outcome, device_required=True) -> run_id`
  (`conftest.py:46-70`). Creates a `Run`+`Case` row directly against the seeded `py-01` test with
  `mock=outcome` set, then drives the executor to completion **synchronously**, via
  `asyncio.run(executor.run_executor(run_id))` — no HTTP call, no fire-and-forget background
  task. Use this to test the pipeline's own behavior (grading, gates, verdicts, retries) without
  the HTTP layer in the way — it returns only once the run has actually finished, so assertions
  right after the call see final state (e.g. `test_mock_pipeline.py`'s outcome-to-verdict checks).

Rule of thumb: testing what the API does with a request → `client`. Testing what the executor
does with a run → `run_mock`.

## 4. The rule: every new task ships tests, mock-by-default, green before "done"

Per `design-v2/progress/PLAN.md`'s M2/M3 meta-requirements: a task isn't done until its tests
exist and pass under `EVAL_MOCK=1` (which is the suite's default — see §2). Real-resource paths
(live Claude generation, real device SSH, real `gh` PR posting) are exercised through the mock
seam's realism contract (see `MOCK_MODE.md` §4), not by hitting the real resource in CI. If a
change touches `executor.py`, `seams.py`, or `mocks.py`, there should be a `run_mock`-driven test
for the new behavior; if it touches an API route, there should be a `client`-driven test for it.

## 5. What's already covered, so you don't duplicate it

- `test_mock_pipeline.py` — every `seams.OUTCOMES` value reaches its expected gate/verdict
  combination, plus the `device_required=False` skip path.
- `test_health.py` — the pre-run device-health 503 gate, healthy/unhealthy/not-required.
- `test_extractors.py` — each `skills.py` per-profile extractor's real failure modes (gst-launch's
  first-element/line-continuation/caps-filter edge cases in particular).
- `test_onboard.py` — `onboard.onboard_test()` idempotency, golden harvesting, and
  `POST /api/tests`.
- `test_github_flow.py` — PR-origin run reporting under mock, comment rendering, rollup counts.
- `test_concurrent_writes.py` / `test_db_isolation.py` — the `_write`/`_DB_WRITE_LOCK`
  serialization and per-test DB isolation itself.
