"""Publish/consume the database snapshot that lives on the ``data`` branch.

The daily GitHub Actions run force-pushes a single orphan commit containing the latest
``skillpulse.db`` to the ``data`` branch, so the repository history never grows with
binary database versions. Deployed dashboards download that file:

    python -m db.snapshot pull          # fetch the latest snapshot into data/skillpulse.db

Auto-refresh rule (used by the app): a local database is only replaced if it is missing
or was itself downloaded from the snapshot (marker file) and is older than the refresh
age. A database you built locally with the ETL is never overwritten.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

import requests

from db.database import get_db_path

DEFAULT_SNAPSHOT_URL = "https://raw.githubusercontent.com/adityaaa539/HirePulse/data/skillpulse.db"
REFRESH_SECONDS = 6 * 3600
SQLITE_MAGIC = b"SQLite format 3\x00"

log = logging.getLogger(__name__)


def snapshot_url() -> str:
    return os.getenv("HIREPULSE_SNAPSHOT_URL", DEFAULT_SNAPSHOT_URL)


def _marker(db_path: Path) -> Path:
    return db_path.with_name(db_path.name + ".snapshot")


def pull(db_path: Path | None = None, url: str | None = None, timeout: int = 60) -> Path:
    """Download the snapshot atomically (temp file + rename), validating it is SQLite."""
    db_path = db_path or get_db_path()
    url = url or snapshot_url()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    resp = requests.get(url, timeout=timeout)
    resp.raise_for_status()
    if not resp.content.startswith(SQLITE_MAGIC):
        raise ValueError(f"{url} did not return a SQLite database")
    with tempfile.NamedTemporaryFile(dir=db_path.parent, delete=False, suffix=".tmp") as tmp:
        tmp.write(resp.content)
    os.replace(tmp.name, db_path)
    _marker(db_path).write_text(url, encoding="utf-8")
    log.info("downloaded snapshot %s -> %s (%.1f MB)", url, db_path, len(resp.content) / 1e6)
    return db_path


def ensure_fresh(db_path: Path | None = None, max_age: int = REFRESH_SECONDS) -> str:
    """Pull when the DB is missing, or is a stale downloaded snapshot. Returns what happened."""
    db_path = db_path or get_db_path()
    if os.getenv("HIREPULSE_DB_URL"):
        return "external database configured"
    if not db_path.exists():
        pull(db_path)
        return "downloaded"
    if _marker(db_path).exists() and time.time() - db_path.stat().st_mtime > max_age:
        pull(db_path)
        return "refreshed"
    return "local"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Database snapshot helper")
    ap.add_argument("command", choices=["pull"])
    ap.add_argument("--url", default=None, help=f"snapshot URL (default {DEFAULT_SNAPSHOT_URL})")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    path = pull(url=args.url)
    print(f"Snapshot saved to {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
