"""Database infrastructure: engine creation and schema initialisation.

Every module (ETL loader, analytics queries, Streamlit app) gets its connection
from here, so swapping SQLite for PostgreSQL means changing only the URL
(set ``HIREPULSE_DB_URL``) and porting ``schema.sql``.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import Engine, create_engine, event, text

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = REPO_ROOT / "db" / "schema.sql"
DEFAULT_DB_PATH = REPO_ROOT / "data" / "skillpulse.db"

load_dotenv(REPO_ROOT / ".env")


def get_db_path() -> Path:
    """Resolve the SQLite file path from ``HIREPULSE_DB_PATH`` (relative paths are repo-relative)."""
    raw = os.getenv("HIREPULSE_DB_PATH")
    if not raw:
        return DEFAULT_DB_PATH
    path = Path(raw)
    return path if path.is_absolute() else REPO_ROOT / path


def get_db_url() -> str:
    """Full SQLAlchemy URL. ``HIREPULSE_DB_URL`` (e.g. a Postgres URL) wins over the SQLite path."""
    return os.getenv("HIREPULSE_DB_URL") or f"sqlite:///{get_db_path()}"


def _enable_sqlite_pragmas(dbapi_conn, _record) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA foreign_keys = ON")
    cur.close()


def make_engine(url: str) -> Engine:
    """Create an engine; for SQLite, enforce foreign keys on every new connection."""
    if url.startswith("sqlite:///"):
        Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(url, future=True)
    if engine.dialect.name == "sqlite":
        event.listen(engine, "connect", _enable_sqlite_pragmas)
    return engine


@lru_cache(maxsize=4)
def get_engine(url: str | None = None) -> Engine:
    """Process-wide cached engine for the configured database."""
    return make_engine(url or get_db_url())


def _split_sql(script: str) -> list[str]:
    """Split a schema file into statements (comments stripped; no ';' inside literals assumed)."""
    lines = [ln.split("--", 1)[0] for ln in script.splitlines()]
    return [stmt.strip() for stmt in "\n".join(lines).split(";") if stmt.strip()]


def init_db(engine: Engine | None = None) -> Engine:
    """Apply ``schema.sql``. Idempotent: safe to call on every pipeline run."""
    engine = engine or get_engine()
    script = SCHEMA_PATH.read_text(encoding="utf-8")
    with engine.begin() as conn:
        for stmt in _split_sql(script):
            conn.execute(text(stmt))
    return engine


if __name__ == "__main__":
    from sqlalchemy import inspect

    eng = init_db()
    print(f"Initialised {eng.url} -> tables: {', '.join(sorted(inspect(eng).get_table_names()))}")
