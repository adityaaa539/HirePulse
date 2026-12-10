"""HirePulse dashboard entry point.

    streamlit run app/main.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # `streamlit run` puts app/ on the path, not the repo root
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from app import data  # noqa: E402
from app.components import market_pulse, salary_skills, sidebar, skill_gap  # noqa: E402
from db.database import get_db_url  # noqa: E402

st.set_page_config(page_title="HirePulse: Tech Job Market Intelligence", page_icon="🎯", layout="wide",
                   initial_sidebar_state="expanded")

st.markdown(
    """
    <style>
      .block-container {padding-top: 2rem; padding-bottom: 3rem; max-width: 1400px;}
      [data-testid="stMetric"] {background: #161B26;}
      [data-testid="stMetricValue"] {font-size: 1.9rem;}
      h1 {font-weight: 700; letter-spacing: -0.02em;}
    </style>
    """,
    unsafe_allow_html=True,
)


def main() -> None:
    sync_status = data.sync_snapshot(get_db_url())
    version = data.data_version()
    if data.filter_options(version)["total_jobs"] == 0:
        st.title("HirePulse")
        st.warning(
            "The database is empty. Run `python -m etl.run_pipeline` to ingest live postings, or "
            f"`python -m db.snapshot pull` to download the daily snapshot. (Snapshot: {sync_status})"
        )
        return

    filters = sidebar.render(version)

    st.title("HirePulse")
    st.caption("Live tech job market & skill-gap intelligence, refreshed daily from five public job boards.")

    pulse, salaries, gap = st.tabs(["📈 Market Pulse", "💰 Salaries & Skill Combos", "🧭 Skill-Gap Analyzer"])
    with pulse:
        market_pulse.render(filters, version)
    with salaries:
        salary_skills.render(filters, version)
    with gap:
        skill_gap.render(filters, version)


main()
