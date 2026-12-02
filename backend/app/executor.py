"""Phase-3 executor: provision → generate → static grade → device → roll up.

Reuses the proven units (python-app-builder skill, deploy_mode_p.py). Deliberately does not
re-invoke a skill's own verify script — that's the skill's internal business, and our own
static grade + real device run are a more direct, more trustworthy signal of correctness than
a skill-provided structural lint script (one of which had already caused false failures this
project had to go fix by editing the skill's own internals — see git history).
Writes step/gate/case/run rows live so the UI reflects progress. One isolated workdir per case.
"""
from __future__ import annotations

import asyncio
import json
import re
import shlex
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from .db import SessionLocal
from . import config, models, seams, skills

REPO = config.REPO
SKILLS_REPO = config.SKILLS_REPO
CACHE = REPO / "cache" / "skills"
UPLOADS = REPO / "uploads"                                   # uploaded skill folders, keyed by content hash
RUNS = REPO / "runs"
DEPLOY_REF = SKILLS_REPO / "skills" / "prod" / "qimsdk-deploy" / "references"
DEPLOY_CWD = config.DEPLOY_CWD                               # holds configs/.env (device creds)
SEM = asyncio.Semaphore(config.MAX_CONCURRENCY)              # caps concurrent cases (generation/grading)

PLUMBING = {"queue", "capsfilter", "identity", "tee"}
STAGES = skills.STAGES

# One lock per physical device, keyed by device label. Generation and static grading stay
# fully parallel (SEM above) — only the device stage itself is serialized, and only against
# other cases targeting the SAME device. A second device later is a second dict key, not a rewrite.
_DEVICE_LOCKS: dict[str, asyncio.Lock] = {}


def _device_lock(label: str) -> asyncio.Lock:
    return _DEVICE_LOCKS.setdefault(label, asyncio.Lock())


# Run ids the user has asked to cancel. A case checks this before it starts real work (while still
# queued behind the concurrency gate) and bails as 'cancelled' rather than generating. We cancel
# only not-yet-started cases — a case already generating/on-device finishes on its own (simple +
# sufficient: the ask was "cancel the ones in the queue").
_CANCELLED: set[str] = set()


def request_cancel(run_id: str) -> None:
    _CANCELLED.add(run_id)


# ---------- small DB helpers (short transactions) ----------
# Each writer is a self-contained sync function run through one serialized executor so a burst
# of fast cases can't open many sessions at once or interleave a read-modify-write (_append_step).
# `_write()` runs them synchronously (safe to call from a worker thread, e.g. a device runner);
# `_awrite()` offloads to a thread so the async orchestration path never blocks the event loop.
import threading as _threading

_DB_WRITE_LOCK = _threading.Lock()


def _write(fn):
    """Run a `(session) -> result` writer in one short, serialized transaction. Returns the
    writer's return value. Serialization keeps concurrent cases from racing on the JSON
    read-modify-write in _append_step and bounds open sessions to one at a time."""
    with _DB_WRITE_LOCK:
        s = SessionLocal()
        try:
            r = fn(s)
            s.commit()
            return r
        finally:
            s.close()


async def _awrite(fn):
    """Async-path wrapper: offload a writer to a thread so the event loop isn't blocked."""
    return await asyncio.to_thread(_write, fn)


def _set_case(case_id, **kw):
    def w(s):
        c = s.get(models.Case, case_id)
        for k, v in kw.items():
            setattr(c, k, v)
    _write(w)


def _add_step(case_id, name, ordn, status, lines, dur_ms=None):
    _write(lambda s: s.add(models.Step(case_id=case_id, name=name, ord=ordn, status=status,
                                       duration_ms=dur_ms, log_json=lines)))


# --- live-streaming step helpers: create a 'running' step, append lines as they arrive ---
def _start_step(case_id, name, ordn) -> int:
    def w(s):
        st = models.Step(case_id=case_id, name=name, ord=ordn, status="running", log_json=[])
        s.add(st); s.flush()
        return st.id
    return _write(w)


def _append_step_in(s, step_id, newlines) -> None:
    """The append body, operating on an already-open session (so _write/_awrite own the session)."""
    if not newlines:
        return
    st = s.get(models.Step, step_id)
    st.log_json = list(st.log_json) + newlines   # reassign so SQLAlchemy sees the change


def _append_step(step_id, newlines) -> None:
    if not newlines:
        return
    _write(lambda s: _append_step_in(s, step_id, newlines))


def _finish_step(step_id, status) -> None:
    def w(s):
        s.get(models.Step, step_id).status = status
    _write(w)


def _add_gate(case_id, gate, status, evidence):
    _write(lambda s: s.add(models.GateResult(case_id=case_id, gate=gate, status=status,
                                             evidence_json=evidence)))


def reconcile_interrupted() -> int:
    """Any run/case/step left 'running' or 'pending' is orphaned — the executor's asyncio tasks
    do not survive a process restart. Mark them failed so the UI stops polling ghosts. Called at
    startup (catches hard kills) and shutdown (graceful stops). Returns # of runs reconciled."""
    s = SessionLocal()
    for st in s.query(models.Step).filter(models.Step.status == "running").all():
        st.status = "fail"
        st.log_json = list(st.log_json) + [["r", "interrupted — server restarted"]]
    for c in s.query(models.Case).filter(models.Case.status.in_(["pending", "running"])).all():
        c.status = "fail"
        c.verdict = "fail"
    runs = s.query(models.Run).filter(models.Run.status == "running").all()
    for r in runs:
        r.status = "done"
        r.finished_at = r.finished_at or datetime.utcnow()
    n = len(runs)
    s.commit(); s.close()
    return n


# ---------- stages ----------
def provision(profile: skills.SkillProfile, source_kind: str, source_ref: str) -> tuple[list[list[str]], Path]:
    """Resolve this case's skill source to an immutable skill_dir. Two kinds today, same
    contract either way (log lines + an absolute path containing SKILL.md + references/):
      - "git":    source_ref is a resolved commit sha — extract from the pinned skills repo.
      - "upload": source_ref is a content-hash upload_id — already extracted at upload time.
    Nothing downstream (generate/static_grade) knows or cares which kind it got.
    """
    if source_kind == "upload":
        return _provision_upload(source_ref)
    return _provision_git(profile, source_ref)


def _provision_upload(upload_id: str) -> tuple[list[list[str]], Path]:
    skill_dir = UPLOADS / upload_id
    if not (skill_dir / "SKILL.md").is_file():
        raise RuntimeError(f"uploaded skill not found or missing SKILL.md: {upload_id}")
    return [["m", f"using uploaded skill @ {upload_id}"],
            ["g", "ready (uploaded, references intact)"]], skill_dir


def _provision_git(profile: skills.SkillProfile, sha: str) -> tuple[list[list[str]], Path]:
    """Extract the pinned skill into a short per-commit cache; return (log, skill_dir).

    Short path (sha[:8], no skills/prod/ nesting) keeps the long pipeline-cache filenames
    under Windows' 260-char limit. The agent reads the skill from this shared cache by
    absolute path — no deep per-case copy. Everything the run needs (SKILL.md, references/)
    comes from this pinned extraction, never the live working tree — so two runs at
    different commits see genuinely different skill behavior.
    """
    folder = profile.folder
    dest = CACHE / sha[:8]
    skill_dir = dest / folder
    log = [["m", f"pinning imsdk-skills @ {sha[:10]}"]]
    if not skill_dir.is_dir():
        import io
        import tarfile

        def archive():
            return subprocess.run(["git", "-C", str(SKILLS_REPO), "archive", sha, "--", f"skills/prod/{folder}"],
                                  capture_output=True)
        p = archive()
        if p.returncode != 0:
            # sha not reachable locally yet — e.g. a PR branch pushed after our last fetch
            # (the local clone is a cache, not re-cloned per run). Fetch once and retry before failing.
            # --all, not just origin: a run can be triggered against a commit that only exists
            # on a fork remote (e.g. a PR-triggered run against a contributor's fork).
            log.append(["m", "sha not found locally — fetching from all configured remotes"])
            f = subprocess.run(["git", "-C", str(SKILLS_REPO), "fetch", "--all"], capture_output=True)
            if f.returncode != 0:
                raise RuntimeError(f"provision failed: fetch error: {f.stderr.decode(errors='replace').strip()}")
            p = archive()
        if p.returncode != 0:
            raise RuntimeError(f"provision failed: {p.stderr.decode(errors='replace').strip()}")
        prefix = f"skills/prod/"
        dest.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(p.stdout)) as tf:
            for m in tf.getmembers():
                if m.name.startswith(prefix):
                    m.name = m.name[len(prefix):]      # drop skills/prod/ → shorter path
                    tf.extract(m, dest)
        log.append(["", f"extracted {folder} into cache/skills/{sha[:8]}"])
    else:
        log.append(["", "cache hit"])
    log.append(["g", f"{folder} ready (references intact)"])
    return log, skill_dir


async def generate(prompt_text: str, skill_dir: Path, workdir: Path, model: str, effort: str,
                    profile: skills.SkillProfile, step_id=None):
    """Headless Agent SDK session, cwd=workdir, pinned skill read from the shared cache by
    absolute path. Returns (lines, telemetry)."""
    from claude_agent_sdk import query, ClaudeAgentOptions
    skill_md = (skill_dir / "SKILL.md").as_posix()
    wd = workdir.as_posix()
    entry_list = "\n".join(f"  {wd}/{f}" for f in profile.entry_files)
    full = (f"A QIM SDK app-builder skill is provided at:\n  {skill_md}\n"
            f"Read that SKILL.md and follow its pipeline/API guidance and references/ to generate the "
            f"app described in the PROMPT below.\n\n"
            f"Write EXACTLY these files, at these absolute paths — do NOT create any subfolder, "
            f"and do NOT write anywhere else:\n{entry_list}\n"
            f"Do not modify the skill folder.\n\n--- PROMPT ---\n{prompt_text}")
    tools = ["Read", "Write", "Edit", "Bash", "Glob", "Grep"]
    opts = ClaudeAgentOptions(model=model, effort=effort, cwd=str(workdir), tools=tools,
                              strict_mcp_config=True, permission_mode="bypassPermissions",
                              setting_sources=[], include_partial_messages=False,
                              max_turns=config.GEN_MAX_TURNS, max_budget_usd=config.GEN_MAX_BUDGET_USD,
                              env=config.model_env())   # explicit qgenie auth; no ambient settings
    lines, tele = [], {}
    async def emit(line):     # append to the live step as the agent works (off the event loop)
        lines.append(line)
        if step_id is not None:
            await _awrite(lambda s: _append_step_in(s, step_id, [line]))
    with (workdir / "trajectory.ndjson").open("w", encoding="utf-8") as traj:
        async for m in query(prompt=full, options=opts):
            t = type(m).__name__
            if t == "AssistantMessage":
                for b in m.content:
                    if hasattr(b, "text") and b.text.strip():
                        await emit(["", b.text.strip()[:160]])
                        traj.write(json.dumps({"type": "assistant", "text": b.text}, default=str) + "\n")
                    elif type(b).__name__ == "ToolUseBlock":
                        await emit(["m", f"· {b.name} {json.dumps(b.input)[:80]}"])
                        traj.write(json.dumps({"type": "tool_use", "name": b.name, "input": b.input}, default=str) + "\n")
            elif t == "UserMessage":
                traj.write(json.dumps({"type": "tool_result", "content": str(getattr(m, "content", ""))[:4000]}, default=str) + "\n")
            elif t == "ResultMessage":
                # model_usage is the accurate accounting (covers cache + subagents); sum across models.
                mu = getattr(m, "model_usage", None) or {}
                cost = tin = tout = cache = 0
                for u in mu.values():
                    cost += u.get("costUSD") or 0
                    tin += u.get("inputTokens") or 0
                    tout += u.get("outputTokens") or 0
                    cache += (u.get("cacheCreationInputTokens") or 0) + (u.get("cacheReadInputTokens") or 0)
                if not mu:  # fallback
                    cost = getattr(m, "total_cost_usd", 0) or 0
                failed = bool(getattr(m, "is_error", False))
                stop = getattr(m, "subtype", None)
                tele = {"cost": cost, "turns": getattr(m, "num_turns", None),
                        "session": getattr(m, "session_id", None), "stop": stop,
                        "tin": tin, "tout": tout, "cache": cache, "failed": failed}
                state = "failed" if failed else "done"
                await emit(["r" if failed else "g", f"{state}: {tele['turns']} turns, ${cost:.3f} "
                                                     f"({tin + cache} in / {tout} out tokens; {stop})"])
                if failed:
                    raise RuntimeError(f"Agent SDK ended with {stop}: {getattr(m, 'errors', None) or 'no detail'}")
    return lines, tele


def extract_elements(entry_file: Path, profile: skills.SkillProfile) -> dict:
    src = entry_file.read_text(encoding="utf-8", errors="replace") if entry_file.is_file() else ""
    facts = sorted(set(profile.extractor(src)))
    imsdk = [e for e in facts if e.startswith(profile.imsdk_prefixes)]
    opensrc = [e for e in facts if e not in imsdk]
    return {"imsdk": imsdk, "opensource": opensrc}


def static_grade(workdir: Path, golden_elems: dict, profile: skills.SkillProfile) -> tuple[str, dict, list[list[str]]]:
    got = extract_elements(workdir / profile.primary_entry, profile)
    gset = set(got["imsdk"]) | set(got["opensource"])
    golden = set(golden_elems.get("imsdk", [])) | set(golden_elems.get("opensource", []))
    missing = sorted((golden - PLUMBING) - gset)
    extra = sorted(gset - golden - PLUMBING)
    status = "fail" if missing else "pass"
    lines = [["g" if not missing else "r", f"elements: {len(gset)} found"]]
    if missing:
        lines.append(["r", f"missing core: {', '.join(missing)}"])
    if extra:
        lines.append(["y", f"extra (warn): {', '.join(extra)}"])
    return status, {"extracted": got, "missing": missing, "extra": extra}, lines


def _device_env() -> dict[str, str]:
    return config.read_env_file(DEPLOY_CWD / "configs" / ".env")


def device_clean(output_files: list[str]) -> None:
    """rm -f each declared output path on the device (idempotent). Prevents stale files
    from a prior run being pulled and mistaken for this run's output."""
    if not output_files:
        return
    import paramiko
    e = _device_env()
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(e["DEVICE_IP"], username=e["DEVICE_USER"], password=e["DEVICE_PASSWORD"], timeout=15)
    try:
        _, out, _ = c.exec_command("rm -f " + " ".join(shlex.quote(p) for p in output_files))
        out.channel.recv_exit_status()   # one SSH command, regardless of output-file count
    finally:
        c.close()


DEVICE_TIMEOUT_S = config.DEVICE_TIMEOUT_S   # hard cap so a hung deploy fails loudly

# deploy-mode -> runner. Mode A (gst-launch, no build) is the natural next addition — same
# shape as Mode P, swap deploy_mode_p.py for deploy_mode_a.py. Modes C/D (C/C++) additionally
# need the build-workspace stage wired in before a runner here makes sense (deploy_mode_{a,c,d}.py
# and workspace_setup_{c,d}.py already exist under the qimsdk-deploy skill's references/; see the
# C1 phase in design-v2/progress/PLAN.md and the deferred items in design-v2/progress/STATUS.md).
DEVICE_RUNNERS: dict[str, "callable"] = {}


def device_health() -> tuple[bool, str]:
    """Is the target device reachable and ready? One quick SSH probe (`true`). Returns
    (healthy, detail). Used to refuse a device-required run before it starts, rather than
    letting every case fail slowly against a dead device."""
    try:
        import paramiko
        e = _device_env()
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        c.connect(e["DEVICE_IP"], username=e["DEVICE_USER"], password=e["DEVICE_PASSWORD"], timeout=10)
        try:
            _, out, _ = c.exec_command("true")
            ok = out.channel.recv_exit_status() == 0
        finally:
            c.close()
        return (ok, f"device {e.get('DEVICE_IP')} reachable" if ok else "device probe returned non-zero")
    except Exception as ex:
        return False, f"device unreachable: {type(ex).__name__}: {str(ex)[:120]}"


def device_stage(profile: skills.SkillProfile, case_id: str, workdir: Path,
                  output_files: list[str], step_id) -> tuple[str, str]:
    """Dispatch to the runner for this skill's deploy mode. Returns (runs_status, output_status).
    A mode with no registered runner yet (e.g. Mode A/C/D) is an honest 'skip', not a fail —
    we genuinely have no evidence, not evidence of failure. Onboarding a mode = add it here."""
    runner = DEVICE_RUNNERS.get(profile.deploy_mode)
    if runner is None:
        _append_step(step_id, [["y", f"deploy mode '{profile.deploy_mode}' has no device runner "
                                      f"yet (see app/skills.py) — skipping device gates"]])
        return "skip", "skip"
    return runner(case_id, workdir, output_files, step_id)


# Markers worth surfacing in the live log, across modes (P/A share most; C/D add build lines).
_DEVICE_MARKERS = ("PLAYING", "[run]", "[pull]", "[ssh]", "[P2]", "result:", "moov",
                   "Error", "FAIL", "Done", "[build]", "[cross-compile]", "[sdk]", "build_passed")
# first cross-compile (SDK download + qimsdk clone + build) far exceeds a plain deploy, so C/D get
# a longer wall-clock budget than the P/A deploy watchdog.
_BUILD_TIMEOUT_S = max(DEVICE_TIMEOUT_S, 1800)


def _grade_result(result: dict, needs_build: bool) -> tuple[str, str]:
    """Shared (runs_status, output_status) grading from a deploy result.json. One function so the
    runner and its tests agree. C/D additionally require a successful build (P/A report 'N/A')."""
    if needs_build and result.get("build_passed") not in (True, "N/A", None):
        return "fail", "skip"
    if not bool(result.get("playing_reached")):
        return "fail", "skip"
    if result.get("output_file_size") and result.get("failure_reason") is None:
        return "pass", "pass"
    return "pass", "fail"


def _make_device_runner(mode: str, script: str, needs_build: bool):
    """Build a DEVICE_RUNNERS entry. P/A deploy-and-run (no build); C/D run the build phase first
    (`--phase build` then `--phase run`) and additionally gate on build_passed. All modes share the
    preflight → stream-with-watchdog → read result.json shape and the same result.json schema
    (see qimsdk-deploy references/result-format.md)."""

    def runner(case_id: str, workdir: Path, output_files: list[str], step_id) -> tuple[str, str]:
        import threading

        def log(cls, line):
            _append_step(step_id, [[cls, line]])

        try:
            device_clean(output_files)
            log("m", f"cleaned {len(output_files)} output path(s) on device")
        except Exception as ex:
            log("y", f"cleanup warning: {str(ex)[:80]}")

        pf = subprocess.run(["python3", str(DEPLOY_REF / "preflight_check.py"), "--mode", mode,
                             "--artifact-path", str(workdir)], cwd=str(DEPLOY_CWD),
                            capture_output=True, text=True)
        if pf.returncode != 0:
            for l in (pf.stdout + pf.stderr).strip().splitlines()[-3:]:
                log("r", l.strip()[:120])
            log("r", "preflight failed")
            return "fail", "skip"
        log("g", "preflight passed")

        # phases: C/D build then run; P/A just run. Each phase streams with a watchdog.
        phases = [("build", _BUILD_TIMEOUT_S), ("run", DEVICE_TIMEOUT_S)] if needs_build \
            else [(None, DEVICE_TIMEOUT_S)]
        for phase, budget in phases:
            cmd = ["python3", str(DEPLOY_REF / script), "--artifact-path", str(workdir)]
            if phase:
                cmd += ["--phase", phase]
                log("m", f"[{phase}] starting")
            proc = subprocess.Popen(cmd, cwd=str(DEPLOY_CWD), stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, bufsize=1)
            killed = {"v": False}
            timer = threading.Timer(budget, lambda: (killed.__setitem__("v", True), proc.kill()))
            timer.start()
            try:
                for l in proc.stdout:
                    l = l.rstrip()
                    if any(k in l for k in _DEVICE_MARKERS):
                        good = any(k in l for k in ("PLAYING", "Done", "pull", "build_passed"))
                        log("g" if good else "", l.strip()[:120])
            finally:
                rc = proc.wait()
                timer.cancel()
            if killed["v"]:
                log("r", f"device stage timed out after {budget}s — killed")
                return "fail", "skip"
            if rc != 0 and phase == "build":
                log("r", "build phase failed")
                return "fail", "skip"
            run_rc = rc   # remember the run/deploy phase's exit code for the grading cross-check

        res_dir = DEPLOY_CWD / "outputs" / "deploy" / workdir.name
        rj = res_dir / "result.json"
        if not rj.is_file():
            # no result to grade — a non-zero run exit with no result.json is an outright failure
            log("r", f"no result.json (deploy exit {run_rc})")
            return "fail", "skip"
        r = json.loads(rj.read_text())
        # a non-zero deploy/run exit contradicts a 'playing' result — trust the exit and fail,
        # so a script that writes a favorable result.json and then crashes can't grade as pass.
        if run_rc != 0 and r.get("playing_reached"):
            log("r", f"deploy exited {run_rc} despite playing_reached — treating as failure")
            return "fail", "skip"
        runs_status, out_status = _grade_result(r, needs_build)
        if needs_build and r.get("build_passed") not in (True, "N/A", None):
            log("r", "build_passed is false")
        dio = workdir / "device-io"; dio.mkdir(exist_ok=True)
        for name in ("output.mp4", "device.log", "result.json"):
            src = res_dir / name
            if src.is_file():
                shutil.copy(src, dio / name)
        return runs_status, out_status

    return runner


# P (python) and A (gst-launch) deploy-and-run, no build. C (native gst C) and D (C++) build first.
DEVICE_RUNNERS["P"] = _make_device_runner("P", "deploy_mode_p.py", needs_build=False)
DEVICE_RUNNERS["A"] = _make_device_runner("A", "deploy_mode_a.py", needs_build=False)
DEVICE_RUNNERS["C"] = _make_device_runner("C", "deploy_mode_c.py", needs_build=True)
DEVICE_RUNNERS["D"] = _make_device_runner("D", "deploy_mode_d.py", needs_build=True)


# ---------- orchestration ----------
async def _run_case(case_id: str, run):
    async with SEM:
        # cancelled while queued behind the gate → don't start; mark cancelled and bail
        if run.id in _CANCELLED:
            _set_case(case_id, status="cancelled", verdict="cancelled")
            _add_step(case_id, "Cancelled", 0, "cancelled", [["m", "run cancelled before this case started"]])
            return {}
        t0 = datetime.utcnow()
        workdir = RUNS / run.id / "cases" / case_id
        workdir.mkdir(parents=True, exist_ok=True)
        s = SessionLocal(); case = s.get(models.Case, case_id)
        test = case.test; golden = test.golden
        prompt_text = (REPO / test.prompt_path).read_text(encoding="utf-8")
        golden_elems = golden.elements_json if golden else {}
        meta_path = (REPO / test.prompt_path).parent / "meta.json"
        meta = json.loads(meta_path.read_text()) if meta_path.is_file() else {}
        output_files = meta.get("output_files", [])
        s.close()
        _set_case(case_id, status="running", artifact_dir=f"runs/{run.id}/cases/{case_id}")
        tele = {}
        try:
            profile = skills.get(run.skill_id)   # unregistered skill -> clean per-case fail, not a crash
            o = 0
            plog, skill_dir = await asyncio.to_thread(seams.provision, run, profile,
                                                      run.source_kind, run.resolved_sha)
            _add_step(case_id, STAGES[0], o, "ok", plog); o += 1

            gstep = _start_step(case_id, STAGES[1], o); o += 1
            # generation goes through a remote model process; retry once on a transient crash
            glines, tele = [], {}
            for attempt in (1, 2):
                try:
                    glines, tele = await seams.generate(run, prompt_text=prompt_text, skill_dir=skill_dir,
                                                        workdir=workdir, model=run.model, effort=run.effort,
                                                        profile=profile, golden_elems=golden_elems,
                                                        step_id=gstep)
                    break
                except Exception as ge:
                    if attempt == 2:
                        raise
                    _append_step(gstep, [["y", f"generation attempt {attempt} failed "
                                               f"({type(ge).__name__}: {str(ge)[:80]}) — retrying"]])
            # safety net: if the agent wrote the entry file into a subfolder, relocate it (+ siblings)
            primary = profile.primary_entry
            if not (workdir / primary).is_file():
                found = next((p for p in workdir.rglob(primary)), None)
                if found:
                    for p in found.parent.iterdir():
                        if p.is_file():
                            shutil.copy(p, workdir / p.name)
                    _append_step(gstep, [["y", f"relocated artifact from {found.parent.name}/ to workdir root"]])
            gen_ok = (workdir / primary).is_file()
            _finish_step(gstep, "ok" if gen_ok else "fail")
            if not gen_ok:
                raise RuntimeError(f"generation produced no {primary} in the workdir")

            sstatus, sev, slines = static_grade(workdir, golden_elems, profile)
            _add_step(case_id, STAGES[2], o, sstatus, slines); o += 1
            _add_gate(case_id, "static", "pass" if sstatus == "pass" else "fail", sev)

            if run.device_required:
                dstep = _start_step(case_id, STAGES[3], o); o += 1
                lock = _device_lock(config.DEVICE_LABEL)
                if lock.locked():
                    _append_step(dstep, [["m", "waiting for the device — another case is using it"]])
                async with lock:
                    rstatus, ostatus = await asyncio.to_thread(seams.device_stage, run, profile, case_id,
                                                                workdir, output_files, dstep)
                _finish_step(dstep, {"pass": "ok", "skip": "skip"}.get(rstatus, "fail"))
                _add_gate(case_id, "runs", rstatus, {})
                _add_gate(case_id, "output", ostatus, {})
            else:
                _add_gate(case_id, "runs", "skip", {}); _add_gate(case_id, "output", "skip", {})
            _add_gate(case_id, "frame", "skip", {"reason": "visual grading not configured"})

            # verdict from gates
            ss = SessionLocal(); c = ss.get(models.Case, case_id)
            gstat = {g.gate: g.status for g in c.gates}; ss.close()
            hard = [gstat.get("static"), gstat.get("runs"), gstat.get("output")]
            ok = all(x in ("pass", "skip") for x in hard) and gstat.get("static") == "pass"
            _set_case(case_id, status="ok" if ok else "fail", verdict="pass" if ok else "fail",
                      duration_ms=int((datetime.utcnow() - t0).total_seconds() * 1000))
        except Exception as e:
            # mark any step still 'running' as failed, and record the error; if the error hit
            # before any step started (e.g. an unregistered skill), add a visible Error step
            # instead of a case that fails with no explanation anywhere in the UI.
            msg = f"{type(e).__name__}: {str(e)[:160]}"
            fs = SessionLocal()
            running_steps = fs.query(models.Step).filter(models.Step.case_id == case_id,
                                                          models.Step.status == "running").all()
            for st in running_steps:
                st.status = "fail"
                st.log_json = list(st.log_json) + [["r", msg]]
            if not running_steps:
                fs.add(models.Step(case_id=case_id, name="Error", ord=999, status="fail",
                                   log_json=[["r", msg]]))
            fs.commit(); fs.close()
            _set_case(case_id, status="fail", verdict="fail",
                      duration_ms=int((datetime.utcnow() - t0).total_seconds() * 1000))
        return tele


def report(run) -> None:
    """Real GitHubReporter seam: post the finished run to its PR. A portal run has nothing to
    report. Delegates to github.post_run_comment; the caller already swallows exceptions."""
    from . import github
    github.post_run_comment(run.id)


def cancel_run(run_id: str) -> int:
    """Cancel a run: flag it so queued cases bail, and immediately mark any still-pending case
    'cancelled'. Cases already running finish on their own. Returns # of cases cancelled now."""
    request_cancel(run_id)
    def w(s):
        n = 0
        for c in s.query(models.Case).filter(models.Case.run_id == run_id,
                                              models.Case.status == "pending").all():
            c.status = "cancelled"; c.verdict = "cancelled"; n += 1
        s.flush()   # make the status changes visible to the leftover-check query below
        run = s.get(models.Run, run_id)
        if run and run.status == "running" and not s.query(models.Case).filter(
                models.Case.run_id == run_id, models.Case.status.in_(["pending", "running"])).first():
            run.status = "done"; run.finished_at = run.finished_at or datetime.utcnow()
        return n
    return _write(w)


async def run_executor(run_id: str):
    s = SessionLocal(); run = s.get(models.Run, run_id); cases = list(run.cases); s.close()
    teles = await asyncio.gather(*[_run_case(c.id, run) for c in cases])
    cost = sum(t.get("cost") or 0 for t in teles) or None
    tin = sum(t.get("tin") or 0 for t in teles) or None
    tout = sum(t.get("tout") or 0 for t in teles) or None
    cache = sum(t.get("cache") or 0 for t in teles) or None
    s = SessionLocal(); run = s.get(models.Run, run_id)
    run.status = "done"; run.finished_at = datetime.utcnow()
    run.cost_usd = cost; run.tokens_in = tin; run.tokens_out = tout; run.tokens_cache = cache
    s.commit(); s.close()
    # notify the run's trigger (PR comment) if applicable — reloaded fresh for the reporter.
    # Run off the event loop (it shells out to `gh`); a timeout/failure there must never hang or
    # fail a completed run.
    s = SessionLocal(); run = s.get(models.Run, run_id); s.close()
    try:
        await asyncio.to_thread(seams.report, run)
    except Exception:
        pass
    _CANCELLED.discard(run_id)   # run is over; drop its cancel flag so the set can't grow forever
