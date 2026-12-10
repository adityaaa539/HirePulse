"""Dashboard tests: chart builders (pure) and a headless run of the Streamlit app."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from app import charts
from db import queries as q
from tests.test_queries import AS_OF, F7, _seed

APP = str(Path(__file__).resolve().parent.parent / "app" / "main.py")


# --------------------------------------------------------------------------- charts
@pytest.fixture()
def db(engine):
    return _seed(engine)


def test_velocity_chart_traces_and_coverage_marker(db):
    fig = charts.velocity_chart(q.hiring_velocity(F7, db), coverage_start="2026-12-08")
    assert [t.type for t in fig.data] == ["bar", "scatter"]
    assert [t.name for t in fig.data] == ["Daily postings", "7-day average"]
    assert any("collection starts" in a.text for a in fig.layout.annotations)


def test_velocity_chart_skips_marker_outside_window(db):
    fig = charts.velocity_chart(q.hiring_velocity(F7, db), coverage_start="2026-01-01")
    assert not fig.layout.annotations


def test_top_skills_chart_sorted_with_largest_on_top(db):
    fig = charts.top_skills_chart(q.top_skills(F7, 10, db))
    xs = list(fig.data[0].x)
    assert xs == sorted(xs) and fig.data[0].y[-1] == "Python"


def test_salary_box_one_box_per_group(db):
    fig = charts.salary_box_chart(q.salary_points(F7, db), by="role")
    assert {t.name.split("  ")[0] for t in fig.data} == {"Data Engineer", "Backend Engineer"}


def test_heatmap_and_partner_chart(db):
    pairs = q.skill_cooccurrence(F7, 10, db)
    fig = charts.cooccurrence_heatmap(q.cooccurrence_matrix(pairs))
    assert fig.data[0].type == "heatmap"
    partner = charts.partner_chart(pairs, "Python")
    assert "Spark" in partner.data[0].y


def test_roi_chart_shows_only_unlocking_skills(db):
    res = q.skill_gap(F7, ["Python", "SQL"], "Data Engineer", engine=db)
    fig = charts.roi_chart(res.roi)
    assert list(fig.data[0].y) == ["Airflow"]


def test_roi_chart_falls_back_to_demand():
    roi = pd.DataFrame({"skill_name": ["A", "B"], "jobs_unlocked": [0, 0], "demand_pct": [40.0, 20.0],
                        "match_pct_after": [0.0, 0.0], "salary_premium": [None, 1000.0],
                        "roi_rank": [1, 2]})
    fig = charts.roi_chart(roi)
    assert list(fig.data[0].x) == [20.0, 40.0]


@pytest.mark.parametrize("builder", [
    lambda: charts.velocity_chart(pd.DataFrame({"day": [], "jobs": [], "ma7": []})),
    lambda: charts.top_skills_chart(pd.DataFrame()),
    lambda: charts.salary_box_chart(pd.DataFrame()),
    lambda: charts.cooccurrence_heatmap(pd.DataFrame()),
    lambda: charts.roi_chart(pd.DataFrame()),
    lambda: charts.learning_path_chart(pd.DataFrame(), None),
])
def test_empty_inputs_render_a_message(builder):
    fig = builder()
    assert not fig.data and fig.layout.annotations


def test_usd_format():
    assert charts.usd(174_973.5) == "$175k" and charts.usd(None) == "—"


# --------------------------------------------------------------------------- app
@pytest.fixture()
def app(db, monkeypatch):
    monkeypatch.setenv("HIREPULSE_DB_URL", str(db.url))
    monkeypatch.setenv("HIREPULSE_AS_OF", AS_OF.isoformat())
    return AppTest.from_file(APP, default_timeout=60)


def test_app_renders_all_tabs(app):
    at = app.run()
    assert not at.exception
    assert [t.label for t in at.tabs] == ["📈 Market Pulse", "💰 Salaries & Skill Combos",
                                          "🧭 Skill-Gap Analyzer"]
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Median salary (USD)"] == "$120k"     # 30-day window: median of 80k,100k,120k,150k,200k


def test_app_filters_and_skill_gap(app):
    at = app.run()
    at.segmented_control(key="f_days").set_value("7 days").run()
    at.selectbox(key="gap_role").set_value("Data Engineer").run()
    at.multiselect(key="gap_skills").set_value(["Python", "SQL"]).run()
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Active jobs"] == "4"                 # 5 posted, d4 closed
    assert metrics["Current match"] == "50.0%"
    assert metrics["Matching postings"] == "2 / 4"
    assert metrics["Open matching listings"] == "1"


def test_app_empty_filter_state(app):
    at = app.run()
    at.text_input(key="f_location").set_value("atlantis").run()
    assert not at.exception
    assert any("No postings match" in i.value for i in at.info)


def test_app_empty_database(engine, monkeypatch):
    monkeypatch.setenv("HIREPULSE_DB_URL", str(engine.url))
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert any("database is empty" in w.value for w in at.warning)
