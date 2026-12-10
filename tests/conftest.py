from __future__ import annotations

import pytest

from db.database import init_db, make_engine


@pytest.fixture()
def engine(tmp_path):
    """Fresh, schema-initialised SQLite database per test."""
    eng = make_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(eng)
    yield eng
    eng.dispose()
