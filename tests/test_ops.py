"""Snapshot download/refresh rules and database maintenance."""

from __future__ import annotations

import os
import time
from datetime import UTC, datetime

import pytest
from sqlalchemy import text

from db import maintenance, snapshot
from tests.test_queries import _seed

FAKE_DB = snapshot.SQLITE_MAGIC + b"\x00" * 100


class _Resp:
    def __init__(self, content=FAKE_DB, status=200):
        self.content, self.status_code = content, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


@pytest.fixture()
def calls(monkeypatch):
    seen = []
    monkeypatch.delenv("HIREPULSE_DB_URL", raising=False)
    monkeypatch.setattr(snapshot.requests, "get", lambda url, timeout: seen.append(url) or _Resp())
    return seen


def test_pull_writes_atomically_with_marker(tmp_path, calls):
    db = tmp_path / "d" / "x.db"
    snapshot.pull(db, url="https://example.com/x.db")
    assert db.read_bytes() == FAKE_DB
    assert (tmp_path / "d" / "x.db.snapshot").exists()
    assert not list(db.parent.glob("*.tmp"))


def test_pull_rejects_non_sqlite(tmp_path, monkeypatch):
    monkeypatch.setattr(snapshot.requests, "get", lambda url, timeout: _Resp(b"<html>404</html>"))
    with pytest.raises(ValueError):
        snapshot.pull(tmp_path / "x.db", url="https://example.com/x.db")
    assert not (tmp_path / "x.db").exists()


def test_ensure_fresh_downloads_when_missing(tmp_path, calls):
    assert snapshot.ensure_fresh(tmp_path / "x.db") == "downloaded"
    assert len(calls) == 1


def test_ensure_fresh_never_overwrites_locally_built_db(tmp_path, calls):
    db = tmp_path / "x.db"
    db.write_bytes(b"local")
    old = time.time() - 10 * snapshot.REFRESH_SECONDS
    os.utime(db, (old, old))
    assert snapshot.ensure_fresh(db) == "local"
    assert db.read_bytes() == b"local" and not calls


def test_ensure_fresh_refreshes_stale_snapshot_only(tmp_path, calls):
    db = tmp_path / "x.db"
    snapshot.pull(db)
    assert snapshot.ensure_fresh(db) == "local"           # fresh download: no refetch
    old = time.time() - snapshot.REFRESH_SECONDS - 60
    os.utime(db, (old, old))
    assert snapshot.ensure_fresh(db) == "refreshed"
    assert len(calls) == 2


def test_ensure_fresh_skips_external_database(tmp_path, calls, monkeypatch):
    monkeypatch.setenv("HIREPULSE_DB_URL", "postgresql://x")
    assert snapshot.ensure_fresh(tmp_path / "x.db") == "external database configured" and not calls


def test_prune_and_vacuum(engine):
    _seed(engine)    # jobs seen at 2026-12-10 (fresh) and 2026-11-25 (d4)
    removed = maintenance.prune(engine, days=10, now=datetime(2026, 12, 12, tzinfo=UTC))
    assert removed == 1
    with engine.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM jobs WHERE job_id = 'test:d4'")).scalar() == 0
        assert c.execute(text("SELECT COUNT(*) FROM job_skills WHERE job_id = 'test:d4'")).scalar() == 0
    maintenance.vacuum(engine)
