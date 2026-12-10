"""Tab 1: KPI cards, hiring velocity and top skills."""

from __future__ import annotations

from datetime import date, timedelta

import streamlit as st

from app import charts, data
from app.components.common import plot
from db import queries as q

CATEGORIES = ["All", "Languages", "Frameworks", "Cloud/DevOps", "Data/AI", "Databases"]


def _available_from(coverage: str | None, span_days: int) -> str:
    """The first date a comparison window of ``span_days`` is fully covered by collected data."""
    if not coverage:
        return "after the first pipeline run"
    return (date.fromisoformat(coverage) + timedelta(days=span_days - 1)).strftime("%b %d")


def render_kpis(f: q.JobFilters, version: str) -> dict:
    k = data.kpis(data.key(f), version)
    cov = k["coverage_start"]
    pending_period = f"Comparison available from {_available_from(cov, 2 * f.days)}"
    pending_7d = f"Comparison available from {_available_from(cov, 14)}"

    def delta(value, fmt):
        return None if value is None else fmt.format(value)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric(
        "Active jobs", f"{k['live_jobs']:,}",
        delta(k["jobs_delta_pct"], "{:+.1f}% postings vs prev. " + f"{f.days}d"),
        help=(f"Postings from the last {f.days} days that were still listed in the latest pipeline runs "
              f"({k['jobs']:,} posted in total). " + ("" if k["period_comparable"] else pending_period)),
        border=True,
    )
    c2.metric(
        "Median salary (USD)", charts.usd(k["median_salary"]),
        delta(k["median_salary_delta_pct"], "{:+.1f}%"),
        help=(f"Median midpoint of {k['salaried_jobs']:,} postings that publish a USD salary. "
              + ("" if k["period_comparable"] else pending_period)),
        border=True,
    )
    c3.metric(
        "Remote share", "—" if k["remote_pct"] is None else f"{k['remote_pct']:.0f}%",
        delta(k["remote_pct_delta_pts"], "{:+.1f} pts"), delta_color="off",
        help="Share of postings open to remote work. " + ("" if k["period_comparable"] else pending_period),
        border=True,
    )
    t = k["trend_7d"]
    c4.metric(
        "7-day trend", f"{t['last7']:,} new",
        delta(t["delta_pct"], "{:+.1f}% vs prior 7d"),
        help=(f"Postings in the last 7 days vs the 7 days before ({t['prior7']:,}). "
              + ("" if t["comparable"] else pending_7d)),
        border=True,
    )
    if not k["period_comparable"] or not t["comparable"]:
        st.caption(
            f"ℹ️ Data collection started on {cov or 'n/a'}. Period-over-period changes appear once a full "
            "comparison window has been collected; until then they would compare against an incomplete "
            "history and overstate growth."
        )
    return k


def render(f: q.JobFilters, version: str) -> None:
    k = render_kpis(f, version)
    if k["jobs"] == 0:
        st.info("No postings match these filters. Try widening the date range or clearing a filter.")
        return

    vel = data.velocity(data.key(f), version)
    plot(charts.velocity_chart(vel, k["coverage_start"]))

    left, right = st.columns([3, 1], vertical_alignment="bottom")
    with right:
        n = st.slider("Skills shown", 5, 25, 15, key="mp_top_n")
    with left:
        cat = st.pills("Category", CATEGORIES, default="All", required=True, key="mp_category") or "All"
    skills = data.top_skills(data.key(f), 200 if cat != "All" else n, version)
    if cat != "All":
        skills = skills[skills["category"] == cat].head(n)
    plot(charts.top_skills_chart(skills))
