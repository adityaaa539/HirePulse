"""Tab 3: Skill-Gap Analyzer: match %, ROI-ranked missing skills, live matching jobs."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from app import charts, data
from app.components.common import plot
from db import queries as q


def _salary_text(row) -> str:
    lo, hi, cur = row.salary_min, row.salary_max, row.currency
    if pd.isna(lo) and pd.isna(hi):
        return ""
    sym = "$" if cur == "USD" else f"{cur} "
    lo, hi = (lo if not pd.isna(lo) else hi), (hi if not pd.isna(hi) else lo)
    if lo == hi:
        return f"{sym}{lo / 1000:,.0f}k"
    return f"{sym}{lo / 1000:,.0f}k–{hi / 1000:,.0f}k"


def render(f: q.JobFilters, version: str) -> None:
    opts = data.filter_options(version)
    roles = opts["roles"]
    default_role = f.roles[0] if f.roles else next((r for r in roles if r != "Other Tech"), roles[0])
    skills_df = data.all_skills(version)

    c1, c2 = st.columns([1, 2])
    with c1:
        role = st.selectbox("Target role", roles, index=roles.index(default_role), key="gap_role")
        threshold = st.slider("Match threshold", 40, 90, q.MATCH_THRESHOLD_PCT, step=5, format="%d%%",
                              key="gap_threshold",
                              help="A posting counts as a match when you have at least this share of "
                                   "the skills it asks for.")
    with c2:
        mine = st.multiselect(
            "Your skills", skills_df["skill_name"].tolist(), key="gap_skills",
            placeholder="Type to search 130 skills, e.g. Python, SQL, AWS",
        )
        st.caption("Uses the sidebar's seniority, work-mode, location and date filters; the role comes from "
                   "the selector here.")

    fkey = data.key(f)
    res = data.skill_gap(fkey, tuple(sorted(mine)), role, threshold, version)
    s = res.summary
    if s["jobs_with_skills"] == 0:
        st.info(f"No {role} postings with detected skills match the current filters. "
                "Widen the date range or clear a sidebar filter.")
        return

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Current match", f"{s['match_pct']:.1f}%", border=True,
              help=f"Share of {role} postings where you have ≥ {threshold}% of the required skills.")
    m2.metric("Matching postings", f"{s['matched_jobs']:,} / {s['jobs_with_skills']:,}", border=True)
    m3.metric("Average skill fit", f"{s['avg_fit_pct']:.0f}%", border=True,
              help="Average share of each posting's required skills that you already have.")
    m4.metric("Open matching listings", f"{len(res.matches):,}", border=True,
              help="Matching postings still listed in the latest pipeline runs.")
    excluded = s["role_jobs"] - s["jobs_with_skills"]
    if excluded:
        st.caption(f"{excluded:,} {role} postings had no recognisable skills in their description and are "
                   "not scored.")

    if not mine:
        st.info("Add your skills above to see your match and the skills that would raise it most.")

    left, right = st.columns([3, 2])
    with left:
        plot(charts.roi_chart(res.roi), key="roi_chart")
    with right:
        path = data.learning_path(fkey, tuple(sorted(mine)), role, threshold, version)
        plot(charts.learning_path_chart(path, s["match_pct"]), key="path_chart")

    if not res.roi.empty:
        with st.expander("ROI details"):
            st.dataframe(
                res.roi[["roi_rank", "skill_name", "category", "jobs_unlocked", "match_pct_after",
                         "jobs_requiring", "demand_pct", "salary_premium", "salaried_with",
                         "salaried_without"]],
                hide_index=True,
                column_config={
                    "roi_rank": st.column_config.NumberColumn("Rank"),
                    "skill_name": "Skill",
                    "category": "Category",
                    "jobs_unlocked": st.column_config.NumberColumn("Postings unlocked"),
                    "match_pct_after": st.column_config.NumberColumn("Match after", format="%.1f%%"),
                    "jobs_requiring": st.column_config.NumberColumn("Postings asking"),
                    "demand_pct": st.column_config.NumberColumn("Demand", format="%.0f%%"),
                    "salary_premium": st.column_config.NumberColumn(
                        "Salary premium", format="dollar",
                        help="Median USD salary of postings asking for the skill minus those that don't. "
                             f"Blank when either side has fewer than {q.MIN_SALARY_SAMPLE} salaried "
                             "postings."),
                    "salaried_with": st.column_config.NumberColumn("Salaried (with)"),
                    "salaried_without": st.column_config.NumberColumn("Salaried (without)"),
                },
            )

    _matches(res.matches, role)


def _matches(matches: pd.DataFrame, role: str) -> None:
    st.subheader("Live matching jobs")
    if matches.empty:
        st.caption(f"No open {role} listings match yet. Follow the learning path above to unlock some.")
        return
    query = st.text_input("Search title, company, location or missing skill", key="gap_search",
                          placeholder="e.g. Databricks, Berlin, fintech")
    table = matches.assign(
        salary=matches.apply(_salary_text, axis=1),
        work_mode=matches["is_remote"].map({True: "Remote", False: "On-site / hybrid"}),
        missing_skills=matches["missing_skills"].fillna(""),
    )
    if query.strip():
        needle = query.strip().lower()
        haystack = table[["title", "company", "location", "missing_skills"]].fillna("").agg(" ".join, axis=1)
        table = table[haystack.str.lower().str.contains(needle, regex=False)]
    st.dataframe(
        table[["title", "company", "match_pct", "missing_skills", "apply_url", "salary", "location",
               "work_mode", "seniority", "posted_date"]],
        hide_index=True,
        column_config={
            "title": st.column_config.TextColumn("Title", width="medium"),
            "company": "Company",
            "location": "Location",
            "work_mode": "Work mode",
            "seniority": "Level",
            "posted_date": "Posted",
            "salary": "Salary",
            "match_pct": st.column_config.ProgressColumn("Match", format="%.0f%%", min_value=0, max_value=100),
            "missing_skills": "You're missing",
            "apply_url": st.column_config.LinkColumn("Apply", display_text="Apply ↗"),
        },
    )
    st.caption(f"{len(table):,} listing(s). Apply links go to the original posting on the source site.")
