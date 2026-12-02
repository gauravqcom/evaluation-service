"""SQLAlchemy models — the structured, queryable state (DESIGN.md §5).

Heavy bytes (code, output.mp4, logs, trajectory) stay on disk; only their refs live here.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey, JSON, String, Table
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class Skill(Base):
    __tablename__ = "skill"
    id: Mapped[str] = mapped_column(String, primary_key=True)          # "py" | "gst" | "cpp"
    name: Mapped[str] = mapped_column(String)                           # qimsdk-...-app-builder
    tests: Mapped[list["Test"]] = relationship(back_populates="skill")
    runs: Mapped[list["Run"]] = relationship(back_populates="skill")
    suites: Mapped[list["Suite"]] = relationship(back_populates="skill")


class Test(Base):
    __tablename__ = "test"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    skill_id: Mapped[str] = mapped_column(ForeignKey("skill.id"))
    slug: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    prompt_path: Mapped[str] = mapped_column(String)                    # file ref
    skill: Mapped[Skill] = relationship(back_populates="tests")
    golden: Mapped[Optional["Golden"]] = relationship(back_populates="test", uselist=False)


suite_test = Table(
    "suite_test", Base.metadata,
    Column("suite_id", ForeignKey("suite.id"), primary_key=True),
    Column("test_id", ForeignKey("test.id"), primary_key=True),
)


class Suite(Base):
    """A named, explicit subset of a skill's tests. The implicit "default" suite (= every
    test for the skill) is never stored here — it's computed, so it can't go stale as tests
    are onboarded. Only real, user-created subsets are rows."""
    __tablename__ = "suite"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    skill_id: Mapped[str] = mapped_column(ForeignKey("skill.id"))
    name: Mapped[str] = mapped_column(String)
    skill: Mapped[Skill] = relationship(back_populates="suites")
    tests: Mapped[list["Test"]] = relationship(secondary=suite_test)


class Golden(Base):
    __tablename__ = "golden"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    test_id: Mapped[str] = mapped_column(ForeignKey("test.id"))
    elements_json: Mapped[dict] = mapped_column(JSON, default=dict)      # {imsdk:[], opensource:[]}
    properties_json: Mapped[dict] = mapped_column(JSON, default=dict)
    output_ref: Mapped[Optional[str]] = mapped_column(String, nullable=True)   # captured output file
    frame_ref: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    test: Mapped[Test] = relationship(back_populates="golden")


class Run(Base):
    __tablename__ = "run"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    skill_id: Mapped[str] = mapped_column(ForeignKey("skill.id"))
    source_kind: Mapped[str] = mapped_column(String, default="git")     # git | upload
    version: Mapped[str] = mapped_column(String)                        # requested ref, or upload filename
    resolved_sha: Mapped[str] = mapped_column(String)                   # pinned commit, or upload_id
    suite_id: Mapped[Optional[str]] = mapped_column(ForeignKey("suite.id"), nullable=True)   # None = default (all tests)
    suite_label: Mapped[str] = mapped_column(String, default="Default")  # denormalized: survives a rename/delete
    model: Mapped[str] = mapped_column(String)
    effort: Mapped[str] = mapped_column(String)
    device_required: Mapped[bool] = mapped_column(default=True)
    mock: Mapped[Optional[str]] = mapped_column(String, nullable=True)   # None=real; else a seams.OUTCOMES selector
    origin: Mapped[str] = mapped_column(String, default="portal")        # portal | pr (trigger origin)
    pr_repo: Mapped[Optional[str]] = mapped_column(String, nullable=True)   # "owner/repo" for a PR-triggered run
    pr_number: Mapped[Optional[int]] = mapped_column(nullable=True)          # PR number to comment on
    status: Mapped[str] = mapped_column(String, default="running")      # running|done|error
    started_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)
    cost_usd: Mapped[Optional[float]] = mapped_column(nullable=True)
    tokens_in: Mapped[Optional[int]] = mapped_column(nullable=True)
    tokens_out: Mapped[Optional[int]] = mapped_column(nullable=True)
    tokens_cache: Mapped[Optional[int]] = mapped_column(nullable=True)
    device: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    skill: Mapped[Skill] = relationship(back_populates="runs")
    cases: Mapped[list["Case"]] = relationship(back_populates="run", order_by="Case.id")


class Case(Base):
    __tablename__ = "case"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("run.id"))
    test_id: Mapped[str] = mapped_column(ForeignKey("test.id"))
    status: Mapped[str] = mapped_column(String, default="pending")      # pending|ok|fail
    verdict: Mapped[str] = mapped_column(String, default="incomplete")
    artifact_dir: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    duration_ms: Mapped[Optional[int]] = mapped_column(nullable=True)
    run: Mapped[Run] = relationship(back_populates="cases")
    test: Mapped[Test] = relationship()
    gates: Mapped[list["GateResult"]] = relationship(back_populates="case", order_by="GateResult.id")
    steps: Mapped[list["Step"]] = relationship(back_populates="case", order_by="Step.ord")


class GateResult(Base):
    __tablename__ = "gate_result"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("case.id"))
    gate: Mapped[str] = mapped_column(String)                           # static|runs|output|frame
    status: Mapped[str] = mapped_column(String)                         # pass|fail|skip|incomplete
    evidence_json: Mapped[dict] = mapped_column(JSON, default=dict)
    case: Mapped[Case] = relationship(back_populates="gates")


class Step(Base):
    __tablename__ = "step"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("case.id"))
    name: Mapped[str] = mapped_column(String)
    ord: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String, default="ok")
    duration_ms: Mapped[Optional[int]] = mapped_column(nullable=True)
    log_ref: Mapped[Optional[str]] = mapped_column(String, nullable=True)   # streamed log file
    log_json: Mapped[list] = mapped_column(JSON, default=list)              # inline lines for now
    case: Mapped[Case] = relationship(back_populates="steps")
