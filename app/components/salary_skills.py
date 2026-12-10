"""Tab 2: salary distributions and skill co-occurrence."""

from __future__ import annotations

import streamlit as st

from app import charts, data
from app.components.common import plot
from db import queries as q

METRICS = {
    "Postings together": "together",
    "Overlap (Jaccard)": "jaccard",
    "Lift vs chance": "lift",
}


def render(f: q.JobFilters, version: str) -> None:
    _salaries(f, version)
    st.divider()
    _cooccurrence(f, version)


def _salaries(f: q.JobFilters, version: str) -> None:
    by_label = st.segmented_control("Compare salaries by", ["Role", "Seniority"], default="Role",
                                    required=True, key="sal_by") or "Role"
    by = "role" if by_label == "Role" else "seniority"
    points = data.salary_points(data.key(f), version)
    plot(charts.salary_box_chart(points, by=by))

    summary = data.salary_summary(data.key(f), "normalized_role" if by == "role" else "seniority", version)
    if not summary.empty:
        with st.expander("Salary table (P25 / median / P75)"):
            money = st.column_config.NumberColumn(format="dollar")
            st.dataframe(
                summary, hide_index=True,
                column_config={"jobs": st.column_config.NumberColumn("Salaried postings"),
                               "p25": money, "median": money, "p75": money,
                               "min_salary": money, "max_salary": money},
            )
    st.caption(
        f"Based on {len(points):,} postings that publish a salary in USD. Postings in other currencies "
        "are excluded rather than converted, and many listings publish no salary at all."
    )


def _cooccurrence(f: q.JobFilters, version: str) -> None:
    c1, c2 = st.columns([2, 1], vertical_alignment="bottom")
    with c1:
        metric_label = st.segmented_control("Cell value", list(METRICS), default="Postings together",
                                            required=True, key="co_metric") or "Postings together"
    with c2:
        top_n = st.slider("Skills in matrix", 6, 20, 12, key="co_top_n")

    pairs = data.cooccurrence(data.key(f), top_n, version)
    matrix = q.cooccurrence_matrix(pairs, METRICS[metric_label])
    plot(charts.cooccurrence_heatmap(matrix, metric_label))
    st.caption("Lift > 1 means two skills appear together more often than their individual popularity "
               "would predict.")

    if not pairs.empty:
        skills = list(matrix.index)
        skill = st.selectbox("Explore one skill's partners", skills, key="co_skill")
        plot(charts.partner_chart(pairs, skill))
