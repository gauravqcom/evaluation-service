# Backend

Thin service over SQLite that backs the dashboard. See `../design-v2/DESIGN.md`.

## Run

```bash
cd backend
pip install -r requirements.txt
python -m app.seed                 # creates data/eval.db, seeds the real run
uvicorn app.main:app --reload      # http://127.0.0.1:8000
```

- UI:  http://127.0.0.1:8000/
- API: http://127.0.0.1:8000/api/{skills,tests,runs,runs/{id},cases/{id}}
- Artifacts (code, video, logs): http://127.0.0.1:8000/artifacts/<repo-relative-path>

## Status

Phase 1–2 complete: DB models + `Repository` seam, seed, read API, UI wired to it.
`POST /api/runs` accepts a RunRequest but returns 501 — the executor (generate → grade → device)
is phase 3.

## Layout

```
app/
  db.py          engine/session (SQLite; Repository seam → Postgres later)
  models.py      skill, test, golden, run, case, gate_result, step
  repository.py  all DB access; returns API-shaped dicts
  seed.py        inserts the real run
  main.py        FastAPI: read API + serves UI + artifacts
```
Data: `../data/eval.db`. Heavy bytes stay on disk under `test-cases/.../golden/` and `runs/`.
