"""Database engine + session. SQLite now; the Repository seam keeps Postgres a later swap."""
from __future__ import annotations

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from . import config

# DB location is config-driven so a test harness can point at a throwaway DB without touching
# the live data/eval.db. DATABASE_URL wins; else the repo-root default evaluation-service/data/eval.db.
_DB_URL = config.get("DATABASE_URL")
if not _DB_URL:
    DATA_DIR = config.REPO / "data"
    DATA_DIR.mkdir(exist_ok=True)
    _DB_URL = f"sqlite:///{DATA_DIR / 'eval.db'}"

engine = create_engine(_DB_URL, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


class Base(DeclarativeBase):
    pass


def init_db() -> None:
    from . import models  # noqa: F401 — register mappers before create_all
    Base.metadata.create_all(engine)   # adds new tables (e.g. suite, suite_test) — never touches existing ones
    _add_missing_columns("run", {"suite_id": "VARCHAR", "suite_label": "VARCHAR DEFAULT 'Default'",
                                 "mock": "VARCHAR", "origin": "VARCHAR DEFAULT 'portal'",
                                 "pr_repo": "VARCHAR", "pr_number": "INTEGER"})


def _add_missing_columns(table: str, columns: dict[str, str]) -> None:
    """No Alembic yet — create_all won't add columns to a table that already exists, so patch
    them in by hand. Additive only; safe to run on every startup against the live eval.db."""
    with engine.begin() as conn:
        existing = {row[1] for row in conn.exec_driver_sql(f"PRAGMA table_info({table})")}
        for name, ddl_type in columns.items():
            if name not in existing:
                conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl_type}")
