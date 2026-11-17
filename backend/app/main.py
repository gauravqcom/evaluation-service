"""FastAPI app: read API over the DB (DESIGN.md §6) + serves the UI and stored artifacts.

Run from backend/:  uvicorn app.main:app --reload
UI:   http://127.0.0.1:8000/
API:  http://127.0.0.1:8000/api/...
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import subprocess
import uuid
import zipfile
from datetime import datetime
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select

from . import executor, models
from .db import SessionLocal, init_db
from .repository import Repository

REPO_ROOT = Path(__file__).resolve().parents[2]   # evaluation-service/
UI_DIR = REPO_ROOT / "ui"

app = FastAPI(title="QIM SDK Skill Evaluator")


@app.on_event("startup")
def _startup() -> None:
    init_db()
    n = executor.reconcile_interrupted()   # fail any runs orphaned by a prior restart/crash
    if n:
        print(f"[startup] reconciled {n} interrupted run(s) -> failed")


@app.on_event("shutdown")
def _shutdown() -> None:
    executor.reconcile_interrupted()       # best-effort on graceful stop (startup is the backstop)


def get_repo():
    """FastAPI dependency: one session per request, always closed after the response is
    built — the un-closed `SessionLocal()` per call this replaced leaked a connection on
    every GET, which under sustained polling (e.g. a CI job) exhausts the pool (5+10) and
    then blocks *every* request, including the executor's own background writes."""
    s = SessionLocal()
    try:
        yield Repository(s)
    finally:
        s.close()


# ---- API (read-only in phase 1/2) ----
@app.get("/api/skills")
def skills(repo: Repository = Depends(get_repo)):
    return repo.skills()


@app.get("/api/tests")
def tests(skill: str, repo: Repository = Depends(get_repo)):
    return repo.tests(skill)


@app.get("/api/suites")
def suites(skill: str, repo: Repository = Depends(get_repo)):
    return repo.suites(skill)


@app.post("/api/suites")
def create_suite(req: dict):
    skill_id = req.get("skill_id")
    name = (req.get("name") or "").strip()
    test_ids = req.get("test_ids") or []
    if not name or name.lower() == "default":
        raise HTTPException(400, "name is required and must not be 'default'")
    if not test_ids:
        raise HTTPException(400, "a suite needs at least one test")
    s = SessionLocal()
    tests = s.scalars(select(models.Test).where(models.Test.id.in_(test_ids))).all()
    if len(tests) != len(set(test_ids)):
        s.close()
        raise HTTPException(400, "one or more test_ids are unknown")
    suite_id = f"suite-{uuid.uuid4().hex[:8]}"
    s.add(models.Suite(id=suite_id, skill_id=skill_id, name=name, tests=tests))
    s.commit(); s.close()
    return {"suite_id": suite_id}


@app.delete("/api/suites/{suite_id}")
def delete_suite(suite_id: str):
    if suite_id == "default":
        raise HTTPException(400, "the default suite isn't a stored row — nothing to delete")
    s = SessionLocal()
    suite = s.get(models.Suite, suite_id)
    if not suite:
        s.close()
        raise HTTPException(404, "suite not found")
    s.delete(suite)
    s.commit(); s.close()
    return {"ok": True}


@app.get("/api/suites/{suite_id}")
def suite_detail(suite_id: str, skill: str, repo: Repository = Depends(get_repo)):
    d = repo.suite_detail(skill, suite_id)
    if not d:
        raise HTTPException(404, "suite not found")
    return d


@app.get("/api/tests/{test_id}")
def test_detail(test_id: str, repo: Repository = Depends(get_repo)):
    d = repo.test_detail(test_id)
    if not d:
        raise HTTPException(404, "test not found")
    return d


@app.get("/api/runs")
def runs(skill: str, repo: Repository = Depends(get_repo)):
    return repo.runs(skill)


@app.get("/api/runs/{run_id}")
def run(run_id: str, repo: Repository = Depends(get_repo)):
    r = repo.run(run_id)
    if not r:
        raise HTTPException(404, "run not found")
    return r


@app.get("/api/cases/{case_id}")
def case(case_id: str, repo: Repository = Depends(get_repo)):
    c = repo.case(case_id)
    if not c:
        raise HTTPException(404, "case not found")
    return c


# ---- upload a skill: a one-off alternative source for a run, alongside the pinned git repo.
# Content-addressed (sha256 of the zip bytes) so an identical re-upload reuses storage and the
# id is itself proof of what's inside — same immutability property a git sha gives the pinned path.
# Validated just enough to fail fast (valid zip, SKILL.md present); whether the skill is actually
# good is left to the pipeline's existing verify/grade gates, not a second judgment call here.
@app.post("/api/skills/upload")
async def upload_skill(file: UploadFile = File(...)):
    data = await file.read()
    upload_id = hashlib.sha256(data).hexdigest()[:12]
    dest = executor.UPLOADS / upload_id
    if not (dest / "SKILL.md").is_file():
        try:
            zf = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            raise HTTPException(400, "not a valid zip file")
        names = [n for n in zf.namelist() if not n.startswith("__MACOSX") and not n.endswith("/")]
        # if everything sits under one wrapping folder (zipping a folder does this), strip it,
        # so SKILL.md always ends up at the root regardless of how the user zipped it
        tops = {n.split("/", 1)[0] for n in names}
        strip = ""
        if len(tops) == 1:
            only = next(iter(tops))
            if all(n == only or n.startswith(only + "/") for n in names):
                strip = only + "/"
        rels = [n[len(strip):] if strip and n.startswith(strip) else n for n in names]
        if "SKILL.md" not in rels:
            raise HTTPException(400, "zip must contain SKILL.md (optionally inside one wrapping folder)")
        dest.mkdir(parents=True, exist_ok=True)
        for n, rel in zip(names, rels):
            if not rel:
                continue
            out = (dest / rel).resolve()
            if not str(out).startswith(str(dest.resolve())):   # zip-slip guard
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(zf.read(n))
    return {"upload_id": upload_id, "filename": file.filename}


# ---- start a run: create run + cases from the RunRequest, launch the executor ----
@app.post("/api/runs")
async def start_run(req: dict):
    skill_name = (req.get("skill") or {}).get("name")
    source = (req.get("skill") or {}).get("source") or {}
    kind = source.get("kind", "git")
    gen = req.get("generation") or {}
    device_required = bool((req.get("device") or {}).get("required", True))
    suite_id = (req.get("suite") or {}).get("id") or "default"
    suite_id = None if suite_id == "default" else suite_id

    s = SessionLocal()
    skill = s.scalars(select(models.Skill).where(models.Skill.name == skill_name)).first()
    if not skill:
        s.close()
        raise HTTPException(400, f"unknown skill: {skill_name}")
    repository = Repository(s)
    try:
        test_ids = repository.suite_test_ids(skill.id, suite_id)
    except ValueError as e:
        s.close()
        raise HTTPException(400, str(e))
    tests = s.scalars(select(models.Test).where(models.Test.id.in_(test_ids))).all() if test_ids else []
    if not tests:
        s.close()
        raise HTTPException(400, f"no tests to run for {skill_name} (suite is empty)")
    suite_label = repository.suite_name(suite_id)

    if kind == "upload":
        upload_id = source.get("upload_id")
        if not upload_id or not (executor.UPLOADS / upload_id / "SKILL.md").is_file():
            s.close()
            raise HTTPException(400, f"unknown or invalid upload: {upload_id}")
        version_label = source.get("filename") or upload_id
        resolved = upload_id
    else:
        version_label = source.get("ref") or (req.get("skill") or {}).get("version") or "HEAD"
        rp = subprocess.run(f'git -C "{executor.SKILLS_REPO}" rev-parse {version_label}',
                            shell=True, capture_output=True, text=True)
        resolved = rp.stdout.strip() if rp.returncode == 0 else version_label

    run_id = f"run-{skill.id}-{uuid.uuid4().hex[:6]}"
    run = models.Run(id=run_id, skill_id=skill.id, source_kind=kind, version=version_label,
                     resolved_sha=resolved, model=gen.get("model", "claude-sonnet-5"),
                     effort=gen.get("effort", "low"), device_required=device_required,
                     suite_id=suite_id, suite_label=suite_label,
                     status="running", started_at=datetime.utcnow(), device=executor.config.DEVICE_LABEL)
    s.add(run)
    for i, t in enumerate(tests):
        s.add(models.Case(id=f"case-{run_id}-{i}", run_id=run_id, test_id=t.id, status="pending"))
    s.commit(); s.close()

    asyncio.create_task(executor.run_executor(run_id))
    return {"run_id": run_id}


# ---- serve stored artifacts (code, video, logs) by repo-relative path ----
@app.get("/artifacts/{path:path}")
def artifact(path: str):
    f = (REPO_ROOT / path).resolve()
    if not str(f).startswith(str(REPO_ROOT)) or not f.is_file():
        raise HTTPException(404, "artifact not found")
    return FileResponse(f)


# ---- rendered view: markdown preview for .md, syntax-highlighted code for the rest ----
_VIEW_CSS = """
  body{margin:0;font:14px/1.6 -apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#1f2328;background:#fff}
  .backbar{max-width:860px;margin:0 auto;padding:16px 28px 0;display:flex;gap:14px}
  .backbar a{color:#0969da;text-decoration:none;font-size:13px;cursor:pointer}
  .backbar a:hover{text-decoration:underline}
  .doc{max-width:860px;margin:0 auto;padding:16px 28px 40px}
  .doc h1,.doc h2,.doc h3{line-height:1.25} .doc h1{font-size:24px} .doc h2{font-size:19px;border-bottom:1px solid #eaecef;padding-bottom:6px}
  .doc code{background:#f6f8fa;padding:2px 5px;border-radius:5px;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12.5px}
  .doc pre{background:#f6f8fa;padding:14px 16px;border-radius:8px;overflow:auto} .doc pre code{background:none;padding:0}
  .doc table{border-collapse:collapse} .doc th,.doc td{border:1px solid #d0d7de;padding:6px 12px}
  .highlight{background:#f6f8fa;border-radius:8px;overflow:auto;font-size:12.5px}
  .highlight pre{margin:0;padding:14px 16px} .highlighttable td{padding:0;border:none}
  .linenos{color:#afb8c1;user-select:none}
"""


@app.get("/view/{path:path}")
def view(path: str):
    f = (REPO_ROOT / path).resolve()
    if not str(f).startswith(str(REPO_ROOT)) or not f.is_file():
        raise HTTPException(404, "file not found")
    text = f.read_text(encoding="utf-8", errors="replace")
    scripts = ""
    if f.suffix.lower() == ".md":
        import markdown
        body = markdown.markdown(text, extensions=["fenced_code", "tables", "sane_lists"])
        css = ""
        # render ```mermaid fenced blocks as real diagrams (mermaid vendored locally → works offline)
        scripts = (
            "<script src='/vendor/mermaid.min.js'></script>"
            "<script>document.querySelectorAll('code.language-mermaid').forEach(c=>{"
            "const d=document.createElement('pre');d.className='mermaid';d.textContent=c.textContent;"
            "c.closest('pre').replaceWith(d);});"
            "if(window.mermaid){mermaid.initialize({startOnLoad:false,theme:'default'});mermaid.run();}</script>"
        )
    else:
        from pygments import highlight
        from pygments.formatters import HtmlFormatter
        from pygments.lexers import TextLexer, get_lexer_for_filename
        try:
            lexer = get_lexer_for_filename(f.name)
        except Exception:
            lexer = TextLexer()
        fmt = HtmlFormatter(linenos="table")
        body = highlight(text, lexer, fmt)
        css = fmt.get_style_defs(".highlight")
    html = (f"<!doctype html><html><head><meta charset='utf-8'><title>{f.name}</title>"
            f"<style>{_VIEW_CSS}{css}</style></head><body>"
            f"<div class='backbar'><a href='/'>⌂ Home</a><a onclick='history.back()'>← Back</a></div>"
            f"<div class='doc'>{body}</div>{scripts}</body></html>")
    from fastapi.responses import HTMLResponse
    return HTMLResponse(html)


# ---- UI (mounted last so /api and /artifacts win) ----
if UI_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(UI_DIR), html=True), name="ui")
