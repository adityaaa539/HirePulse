"""Sidebar: global filters, data freshness and source attribution."""

from __future__ import annotations

import os
from datetime import UTC, date, datetime

import streamlit as st

from app import data
from db import queries as q

DATE_RANGES = {"7 days": 7, "30 days": 30, "90 days": 90}
WORK_MODES = {"All": "all", "Remote": "remote", "On-site": "onsite"}
SOURCES = [
    ("Remotive", "https://remotive.com"),
    ("Remote OK", "https://remoteok.com"),
    ("Jobicy", "https://jobicy.com"),
    ("Himalayas", "https://himalayas.app"),
    ("Arbeitnow", "https://www.arbeitnow.com"),
]


def _ago(ts: str | None) -> str:
    if not ts:
        return "never"
    delta = datetime.now(UTC) - datetime.fromisoformat(ts)
    hours = delta.total_seconds() / 3600
    if hours < 1:
        return f"{max(1, int(delta.total_seconds() // 60))} min ago"
    if hours < 48:
        return f"{hours:.0f} h ago"
    return f"{hours / 24:.0f} days ago"


def render(version: str) -> q.JobFilters:
    opts = data.filter_options(version)
    st.sidebar.markdown("### 🎯 HirePulse")
    st.sidebar.caption("Live tech job market & skill-gap intelligence")

    with st.sidebar:
        roles = st.multiselect("Role", opts["roles"], placeholder="All roles", key="f_roles")
        seniorities = st.multiselect("Seniority", opts["seniorities"], placeholder="All levels",
                                     key="f_seniority")
        mode = st.radio("Work mode", list(WORK_MODES), horizontal=True, key="f_mode")
        location = st.text_input("Location contains", placeholder="e.g. United States, Berlin",
                                 key="f_location")
        span = st.segmented_control("Date range", list(DATE_RANGES), default="30 days", required=True,
                                    key="f_days") or "30 days"

        st.divider()
        _freshness(version)
        st.divider()
        st.caption(
            "Data: " + " · ".join(f"[{name}]({url})" for name, url in SOURCES)
            + ". Listings link back to the original posting."
        )

    return q.JobFilters(
        roles=tuple(roles),
        seniorities=tuple(s for s in q.SENIORITY_ORDER if s in seniorities),
        remote=WORK_MODES[mode],
        location=location.strip() or None,
        days=DATE_RANGES[span],
        as_of=_as_of(),
    )


def _as_of() -> date | None:
    """Window end. ``HIREPULSE_AS_OF=YYYY-MM-DD`` freezes it (demos of a snapshot, tests)."""
    raw = os.getenv("HIREPULSE_AS_OF")
    return date.fromisoformat(raw) if raw else None


def _freshness(version: str) -> None:
    info = data.last_updated(version)
    ts = info["last_success"]
    if ts:
        stamp = datetime.fromisoformat(ts).strftime("%b %d, %Y %H:%M UTC")
        st.markdown(f"**Last updated**  \n{stamp}  \n<small>{_ago(ts)}</small>", unsafe_allow_html=True)
    else:
        st.markdown("**Last updated**  \nno successful pipeline run yet")
    runs = info["per_source"]
    if not runs.empty:
        with st.expander("Pipeline status by source"):
            icons = {"success": "✅", "partial": "⚠️", "failed": "❌"}
            for r in runs.itertuples():
                st.markdown(
                    f"{icons.get(r.status, '•')} **{r.source}**: {r.status}, "
                    f"{r.jobs_fetched} fetched, {r.jobs_inserted} new  \n"
                    f"<small>{_ago(r.run_timestamp)}</small>",
                    unsafe_allow_html=True,
                )
