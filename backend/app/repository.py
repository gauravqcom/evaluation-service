"""Repository seam — all DB access goes through here, so storage can change without callers.

Returns plain dicts shaped for the API/UI, so routes stay thin and the ORM never leaks out.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from . import config, models, reports, skills

REPO = config.REPO


def _rate(case_list: list[models.Case]) -> str:
    ok = sum(1 for c in case_list if c.status == "ok")
    return f"{ok}/{len(case_list)}"


def _run_status(run: models.Run) -> str:
    """The dashboard's status label for a run. Delegates to reports.run_rollup — the one place
    that decides whether a run counts as a success — so the dashboard and the PR comment
    structurally cannot disagree. Only the success word differs ('ok' here, to match the
    existing dashboard vocabulary in ui/index.html; 'pass' there, for the PR comment)."""
    overall = reports.run_rollup(run)["overall"]
    return "ok" if overall == "pass" else overall


def _ref_label(r: models.Run) -> str:
    """Display-ready source label: a short sha for a pinned commit, or the uploaded
    filename for an upload — callers never need to branch on source_kind themselves."""
    sha = (r.resolved_sha or "")
    if r.source_kind == "upload":
        return r.version or (f"upload:{sha[:8]}" if sha else "upload")
    return sha[:12] or "(pending)"


class Repository:
    def __init__(self, session: Session):
        self.s = session

    # --- form population ---
    def skills(self) -> list[dict]:
        rows = self.s.scalars(select(models.Skill)).all()
        return [{"id": r.id, "name": r.name} for r in rows]

    def tests(self, skill_id: str) -> list[dict]:
        rows = self.s.scalars(select(models.Test).where(models.Test.skill_id == skill_id)).all()
        return [{"id": r.id, "slug": r.slug, "title": r.title} for r in rows]

    # --- suites ---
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

    @staticmethod
    def _test_summary(tests: list[models.Test]) -> list[dict]:
        return [{"id": t.id, "slug": t.slug, "title": t.title} for t in tests]

    def suites(self, skill_id: str) -> list[dict]:
        """The virtual Default suite always comes first; named subsets follow."""
        _, all_tests = self.resolve_suite(skill_id, None)
        out = [{"id": "default", "name": "Default", "is_default": True,
                "count": len(all_tests), "test_ids": [t.id for t in all_tests]}]
        rows = self.s.scalars(select(models.Suite).where(models.Suite.skill_id == skill_id)).all()
        out.extend({"id": r.id, "name": r.name, "is_default": False,
                    "count": len(r.tests), "test_ids": [t.id for t in r.tests]} for r in rows)
        return out

    def suite_detail(self, skill_id: str, suite_id: str) -> Optional[dict]:
        skill = self.s.get(models.Skill, skill_id)
        if not skill:
            return None
        try:
            name, tests = self.resolve_suite(skill_id, None if suite_id == "default" else suite_id)
        except ValueError:
            return None
        return {"id": suite_id or "default", "name": name, "is_default": suite_id == "default",
                "skill_id": skill_id, "skill_name": skill.name, "tests": self._test_summary(tests)}

    def test_detail(self, test_id: str) -> Optional[dict]:
        """A test's own authored definition — prompt + golden properties — independent of any
        run. Deliberately omits elements_json (not shown anywhere outside a case, per design)."""
        t = self.s.get(models.Test, test_id)
        if not t:
            return None
        g = t.golden
        props = dict((g.properties_json if g else {}) or {})
        return {"id": t.id, "title": t.title, "skill_id": t.skill_id, "skill_name": t.skill.name,
                "prompt_ref": f"/artifacts/{t.prompt_path}", "config": props}

    # --- runs ---
    def runs(self, skill_id: str) -> list[dict]:
        rows = self.s.scalars(
            select(models.Run)
            .where(models.Run.skill_id == skill_id)
            .order_by(models.Run.started_at.desc())
            .options(selectinload(models.Run.cases))
        ).all()
        return [{
            "id": r.id, "n": i_n, "commit": _ref_label(r), "source_kind": r.source_kind,
            "suite": r.suite_label,
            "started": r.started_at.strftime("%b %d, %Y %H:%M UTC"),
            "status": _run_status(r), "rate": _rate(r.cases),
        } for i_n, r in self._numbered(rows)]

    @staticmethod
    def _numbered(rows: list[models.Run]):
        # newest first already; number so #1 is the oldest
        total = len(rows)
        return [(total - idx, r) for idx, r in enumerate(rows)]

    def run(self, run_id: str) -> Optional[dict]:
        r = self.s.scalar(
            select(models.Run)
            .where(models.Run.id == run_id)
            .options(selectinload(models.Run.cases).selectinload(models.Case.test))
        )
        if not r:
            return None
        n = self._run_number(r)
        return {
            "id": r.id, "n": n, "skill": r.skill.name, "skill_id": r.skill_id,
            "commit": _ref_label(r), "source_kind": r.source_kind, "suite": r.suite_label,
            "model": r.model, "effort": r.effort, "device": r.device,
            "cost": f"${r.cost_usd:.2f}" if r.cost_usd is not None else "—",
            "tokens": (f"{(r.tokens_in or 0)/1000:.1f}k in · {(r.tokens_out or 0)/1000:.1f}k out · "
                       f"{(r.tokens_cache or 0)/1000:.1f}k cache"
                       if r.tokens_in is not None else "—"),
            "started": r.started_at.strftime("%b %d, %Y %H:%M UTC"),
            "dur": self._dur(r), "status": _run_status(r), "rate": _rate(r.cases),
            "cases": [{"id": c.id, "test": c.test.title, "status": c.status} for c in r.cases],
        }

    def _run_number(self, r: models.Run) -> int:
        # COUNT runs with started_at <= this run's started_at — O(log N) with an index,
        # vs the previous O(N) full-table scan + list.index().
        return self.s.scalar(
            select(func.count()).select_from(models.Run).where(
                models.Run.skill_id == r.skill_id,
                models.Run.started_at <= r.started_at,
            )
        )

    @staticmethod
    def _dur(r: models.Run) -> str:
        if r.finished_at and r.started_at:
            return f"{int((r.finished_at - r.started_at).total_seconds())}s"
        return "—"

    # --- case detail ---
    def case(self, case_id: str) -> Optional[dict]:
        c = self.s.get(models.Case, case_id)
        if not c:
            return None
        g = c.test.golden
        return {
            "id": c.id, "test": c.test.title, "status": c.status, "verdict": c.verdict,
            "run_id": c.run_id, "run_n": self._run_number(c.run), "skill_id": c.test.skill_id,
            "stages": skills.STAGES,
            "gates": {gr.gate: gr.status for gr in c.gates},
            "config": self._config(c),
            "elements": (g.elements_json if g else {}),
            "prompt_ref": f"/artifacts/{c.test.prompt_path}",
            "files": self._files(c),
            "output": self._output(c),
            "trajectory": (f"/view/{c.artifact_dir}/trajectory.ndjson"
                           if c.artifact_dir and self._exists(f"{c.artifact_dir}/trajectory.ndjson") else None),
            "steps": [{"name": s.name, "status": s.status,
                       "dur": f"{s.duration_ms/1000:.1f}s" if s.duration_ms else "",
                       "lines": s.log_json} for s in c.steps],
        }

    @staticmethod
    def _config(c: models.Case) -> dict:
        g = c.test.golden
        props = (g.properties_json if g else {}) or {}
        cfg = {k: v for k, v in props.items()}
        if c.duration_ms:
            cfg["Duration"] = f"{c.duration_ms/1000:.1f}s"
        return cfg

    @staticmethod
    def _exists(rel: str) -> bool:
        return (REPO / rel).is_file()

    @classmethod
    def _files(cls, c: models.Case) -> dict:
        """Generated code files — only those that exist on disk. Filenames come from the
        skill's profile, not a hardcoded list, so this works for any onboarded skill."""
        if not c.artifact_dir:
            return {}
        try:
            entry_files = skills.get(c.test.skill_id).entry_files
        except ValueError:
            entry_files = ()
        out = {}
        for name in entry_files:
            if cls._exists(f"{c.artifact_dir}/{name}"):
                out[name] = f"/view/{c.artifact_dir}/{name}"      # rendered (md preview / highlighted)
        return out

    @classmethod
    def _output(cls, c: models.Case) -> dict:
        """Device output (video + logs) — only present once the device stage ran."""
        if not c.artifact_dir:
            return {}
        out = {}
        for name in ("output.mp4", "device.log", "result.json"):
            if cls._exists(f"{c.artifact_dir}/device-io/{name}"):
                # video must stay raw for the <video> element; text files get the rendered view
                base = "/artifacts" if name.endswith(".mp4") else "/view"
                out[name] = f"{base}/{c.artifact_dir}/device-io/{name}"
        return out
