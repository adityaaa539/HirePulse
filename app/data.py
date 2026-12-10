"""Cached access to ``db.queries`` for the Streamlit app.

* Every wrapper takes ``version`` (database URL + file mtime, or + latest run timestamp
  for non-file databases). When the daily ETL writes new data the version changes and
  the cache misses, so the UI never serves stale numbers for up to a TTL.
* Filters are passed as plain tuples (``JobFilters`` field order) so the cache key is
  trivially hashable, and rebuilt inside.
"""

from __future__ import annotations

import os
from dataclasses import astuple

import streamlit as st
from sqlalchemy import Engine, text

from db import queries as q
from db import snapshot
from db.database import get_db_url, get_engine, init_db

TTL = 3600
FilterKey = tuple


def engine() -> Engine:
    # keyed on the URL so tests/alternate DBs set via env are honoured
    return get_engine(get_db_url())


@st.cache_data(ttl=1800, show_spinner="Fetching the latest data snapshot…")
def sync_snapshot(db_url: str) -> str:
    """Download the daily snapshot from the ``data`` branch when the app has no local DB
    (e.g. on Streamlit Community Cloud), and refresh it when it gets stale. Re-checked at
    most every 30 minutes. Never overwrites a database built locally by the ETL."""
    try:
        status = snapshot.ensure_fresh()
    except Exception as exc:  # network or HTTP error: fall back to whatever is on disk
        status = f"snapshot unavailable ({type(exc).__name__})"
    init_db(engine())  # idempotent: guarantees the tables exist even if nothing was downloaded
    return status


def data_version() -> str:
    url = get_db_url()
    if url.startswith("sqlite:///"):
        try:
            return f"{url}@{os.path.getmtime(url.removeprefix('sqlite:///'))}"
        except OSError:
            return f"{url}@missing"
    with engine().connect() as conn:
        return f"{url}@{conn.execute(text('SELECT MAX(run_timestamp) FROM etl_runs')).scalar()}"


def key(f: q.JobFilters) -> FilterKey:
    return astuple(f)


def _f(fkey: FilterKey) -> q.JobFilters:
    return q.JobFilters(*fkey)


@st.cache_data(ttl=TTL, show_spinner=False)
def filter_options(version: str) -> dict:
    return q.filter_options(engine())


@st.cache_data(ttl=TTL, show_spinner=False)
def last_updated(version: str) -> dict:
    return q.last_updated(engine())


@st.cache_data(ttl=TTL, show_spinner=False)
def all_skills(version: str):
    return q.all_skills(engine())


@st.cache_data(ttl=TTL, show_spinner=False)
def kpis(fkey: FilterKey, version: str) -> dict:
    return q.kpi_summary(_f(fkey), engine())


@st.cache_data(ttl=TTL, show_spinner=False)
def velocity(fkey: FilterKey, version: str):
    return q.hiring_velocity(_f(fkey), engine())


@st.cache_data(ttl=TTL, show_spinner=False)
def top_skills(fkey: FilterKey, limit: int, version: str):
    return q.top_skills(_f(fkey), limit=limit, engine=engine())


@st.cache_data(ttl=TTL, show_spinner=False)
def cooccurrence(fkey: FilterKey, top_n: int, version: str):
    return q.skill_cooccurrence(_f(fkey), top_n=top_n, engine=engine())


@st.cache_data(ttl=TTL, show_spinner=False)
def salary_points(fkey: FilterKey, version: str):
    return q.salary_points(_f(fkey), engine())


@st.cache_data(ttl=TTL, show_spinner=False)
def salary_summary(fkey: FilterKey, by: str, version: str):
    return q.salary_summary(_f(fkey), by=by, engine=engine())


@st.cache_data(ttl=TTL, show_spinner=False)
def skill_gap(fkey: FilterKey, my_skills: tuple[str, ...], role: str, threshold: int, version: str):
    return q.skill_gap(_f(fkey), list(my_skills), target_role=role, threshold_pct=threshold,
                       roi_limit=12, match_limit=300, engine=engine())


@st.cache_data(ttl=TTL, show_spinner=False)
def learning_path(fkey: FilterKey, my_skills: tuple[str, ...], role: str, threshold: int, version: str):
    return q.learning_path(_f(fkey), list(my_skills), target_role=role, steps=5,
                           threshold_pct=threshold, engine=engine())
