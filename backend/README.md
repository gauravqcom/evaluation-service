# Backend

Thin service over SQLite that backs the dashboard. See `../design-v2/DESIGN.md`.

## Run

```bash
cd backend
pip install -r requirements.txt
python -m app.seed                 # creates data/eval.db, seeds the real run
uvicorn app.main:app --reload      # http://127.0.0.1:8000
```

Generation also requires the **Claude Code CLI** on the backend host. The installed
`claude-agent-sdk` launches that CLI for each headless generation session.

- UI:  http://127.0.0.1:8000/
- API: http://127.0.0.1:8000/api/{skills,tests,runs,runs/{id},cases/{id}}
- Artifacts (code, video, logs): http://127.0.0.1:8000/artifacts/<repo-relative-path>

## Current behavior

`POST /api/runs` creates cases and starts the in-process executor:

```text
provision pinned skill → generate app → static grade → optional device run
```

The dashboard polls run and case endpoints for live status and logs. Do not run `python -m app.seed`
on an existing environment unless resetting the evaluation database is intentional.

## Layout

```
app/
  config.py      environment and path configuration
  db.py          SQLite engine/session and additive schema setup
  models.py      skill, test, suite, golden, run, case, gate_result, step
  repository.py  DB reads shaped for the API/UI
  executor.py    provision, generate, grade, device stage, roll-up
  main.py        FastAPI API, upload, artifacts, and UI serving
  seed.py        destructive demo-data reset only
```

Data is in `../data/eval.db`. Immutable artifact files are under `test-cases/.../golden/`, `runs/`,
`cache/skills/`, and `uploads/`.

## Historical design material

`../docs/` and `../mockups/` are the original pre-implementation design archive. The current
operational design is [`../design-v2/DESIGN.md`](../design-v2/DESIGN.md).
