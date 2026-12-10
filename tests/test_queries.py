"""Analytics queries against a tiny hand-built dataset with hand-computed answers.

Window used throughout: as_of = 2026-12-10, days = 7
  current  = 2026-12-04 .. 2026-12-10
  previous = 2026-11-27 .. 2026-12-03
"""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from db import queries as q
from etl.loader import Loader
from etl.models import JobRecord
from etl.skill_extractor import SkillExtractor

AS_OF = date(2026, 12, 10)
F7 = q.JobFilters(days=7, as_of=AS_OF)
FRESH = "2026-12-10T06:00:00+00:00"
STALE = "2026-11-25T06:00:00+00:00"   # > LIVE_WINDOW_DAYS before the latest sighting


def _job(job_id, role, posted, skills, salary=None, currency="USD", remote=True,
         seniority="Mid", location="USA") -> JobRecord:
    return JobRecord(
        job_id=f"test:{job_id}", source="test", raw_title=f"{role} {job_id}", normalized_role=role,
        seniority=seniority, company=f"Co {job_id}", location=location, is_remote=remote,
        salary_min=salary, salary_max=salary, salary_median=salary,
        currency=currency if salary else None, posted_date=date.fromisoformat(posted),
        apply_url=f"https://example.com/{job_id}", skills=set(skills),
    )


JOBS = [
    # current window
    _job("d1", "Data Engineer", "2026-12-10", {"Python", "SQL", "Spark"}, 100_000, seniority="Senior"),
    _job("d2", "Data Engineer", "2026-12-09", {"Python", "Airflow"}, 200_000, remote=False,
         location="Berlin, Germany"),
    _job("d3", "Data Engineer", "2026-12-08", {"Spark", "Kafka", "Scala", "AWS", "dbt"}, 150_000),
    _job("d4", "Data Engineer", "2026-12-04", {"SQL"}, 90_000, currency="EUR"),
    _job("b1", "Backend Engineer", "2026-12-10", {"Python", "Go"}, 120_000, remote=False,
         location="London"),
    # previous window
    _job("p1", "Data Engineer", "2026-12-01", {"Python"}, 80_000),
    _job("p2", "Backend Engineer", "2026-11-28", {"Go"}),
    # outside both windows
    _job("old", "Data Engineer", "2026-11-01", {"Python"}, 999_000),
]


def _seed(engine, coverage="2026-11-01T00:00:00+00:00"):
    ldr = Loader(engine)
    ldr.seed_skills(SkillExtractor().catalog)
    ldr.upsert_jobs([j for j in JOBS if j.job_id != "test:d4"], now=FRESH)
    ldr.upsert_jobs([j for j in JOBS if j.job_id == "test:d4"], now=STALE)  # listing since closed
    ldr.log_run("test", "success", jobs_fetched=len(JOBS), run_timestamp=coverage)
    return engine


@pytest.fixture()
def db(engine):
    return _seed(engine)


# --------------------------------------------------------------------------- filters
def test_filters_validate_and_are_hashable():
    hash(q.JobFilters(roles=("Data Engineer",), seniorities=("Mid",)))
    with pytest.raises(ValueError):
        q.JobFilters(remote="maybe")
    with pytest.raises(ValueError):
        q.JobFilters(days=3)


def test_windows_are_adjacent_and_equal_length():
    w = q.JobFilters(days=30, as_of=AS_OF).windows()
    assert (w["cur_start"], w["cur_end"]) == ("2026-11-11", "2026-12-10")
    assert (w["prev_start"], w["prev_end"]) == ("2026-10-12", "2026-11-10")


# --------------------------------------------------------------------------- KPIs
def test_kpi_summary(db):
    k = q.kpi_summary(F7, db)
    assert (k["jobs"], k["prev_jobs"], k["jobs_delta_pct"]) == (5, 2, 150.0)
    assert k["median_salary"] == 135_000            # USD only: 100k,120k,150k,200k (EUR excluded)
    assert k["prev_median_salary"] == 80_000
    assert k["median_salary_delta_pct"] == 68.8
    assert k["remote_pct"] == 60.0 and k["remote_pct_delta_pts"] == -40.0
    assert k["live_jobs"] == 4                     # d4 is stale
    assert k["trend_7d"] == {"last7": 5, "prior7": 2, "comparable": True, "delta_pct": 150.0}


def test_kpi_deltas_suppressed_while_history_incomplete(engine):
    _seed(engine, coverage="2026-12-08T00:00:00+00:00")
    k = q.kpi_summary(F7, engine)
    assert k["period_comparable"] is False
    assert k["jobs_delta_pct"] is None and k["median_salary_delta_pct"] is None
    assert k["trend_7d"]["delta_pct"] is None
    assert k["jobs"] == 5                          # raw values still reported


def test_kpi_on_empty_database(engine):
    k = q.kpi_summary(F7, engine)
    assert k["jobs"] == 0 and k["median_salary"] is None and k["remote_pct"] is None


@pytest.mark.parametrize("filters, expected", [
    (q.JobFilters(days=7, as_of=AS_OF, remote="onsite"), 2),
    (q.JobFilters(days=7, as_of=AS_OF, remote="remote"), 3),
    (q.JobFilters(days=7, as_of=AS_OF, location="berl"), 1),
    (q.JobFilters(days=7, as_of=AS_OF, location="%"), 0),      # LIKE wildcards are escaped
    (q.JobFilters(days=7, as_of=AS_OF, roles=("Data Engineer",)), 4),
    (q.JobFilters(days=7, as_of=AS_OF, roles=("Data Engineer",), seniorities=("Senior",)), 1),
    (q.JobFilters(days=7, as_of=AS_OF, roles=("Nope",)), 0),
])
def test_filters_applied(db, filters, expected):
    assert q.kpi_summary(filters, db)["jobs"] == expected


# --------------------------------------------------------------------------- velocity
def test_velocity_fills_gaps_and_warms_up_moving_average(db):
    v = q.hiring_velocity(F7, db)
    assert len(v) == 7 and v["day"].iloc[0] == pd.Timestamp("2026-12-04")
    assert v["jobs"].tolist() == [1, 0, 0, 0, 1, 1, 2]
    # 12-04's 7-day window reaches back to 11-28 (p2) and 12-01 (p1) -> 3 / 7
    assert v["ma7"].iloc[0] == round(3 / 7, 2)
    assert v["ma7"].iloc[-1] == round(5 / 7, 2)
    assert v["cumulative_jobs"].iloc[-1] == 5


# --------------------------------------------------------------------------- top skills
def test_top_skills(db):
    t = q.top_skills(F7, limit=3, engine=db).set_index("skill_name")
    assert t.loc["Python", "jobs"] == 3 and t.loc["Python", "pct_of_jobs"] == 60.0
    assert t.loc["Python", "prev_pct_of_jobs"] == 50.0 and t.loc["Python", "share_change_pts"] == 10.0
    assert t.loc["Python", "overall_rank"] == 1
    # Spark and SQL tie at 2 jobs (40%); RANK keeps both
    assert set(t.index) == {"Python", "Spark", "SQL"}
    assert t.loc["SQL", "overall_rank"] == t.loc["Spark", "overall_rank"] == 2


# --------------------------------------------------------------------------- co-occurrence
def test_cooccurrence(db):
    pairs = q.skill_cooccurrence(F7, top_n=20, engine=db)
    ps = pairs.set_index(["skill_a", "skill_b"])
    row = ps.loc[("Python", "Spark")] if ("Python", "Spark") in ps.index else ps.loc[("Spark", "Python")]
    assert row["together"] == 1
    assert row["jaccard"] == round(1 / (3 + 2 - 1), 3)
    assert row["lift"] == round(1 * 5 / (3 * 2), 3)
    # every pair counted once (unordered)
    ordered = set(zip(pairs.skill_a, pairs.skill_b, strict=True))
    assert not ordered & {(b, a) for a, b in ordered}

    m = q.cooccurrence_matrix(pairs)
    assert m.loc["Python", "Spark"] == m.loc["Spark", "Python"] == 1
    assert list(m.index) == list(m.columns)


# --------------------------------------------------------------------------- salaries
def test_salary_summary_quartiles(db):
    s = q.salary_summary(F7, min_n=1, engine=db).set_index("role")
    de = s.loc["Data Engineer"]
    assert (de["jobs"], de["p25"], de["median"], de["p75"]) == (3, 100_000, 150_000, 200_000)
    assert "Backend Engineer" in s.index
    assert "Backend Engineer" not in q.salary_summary(F7, min_n=2, engine=db)["role"].tolist()


def test_salary_points_usd_only(db):
    pts = q.salary_points(F7, db)
    assert sorted(pts["salary"]) == [100_000, 120_000, 150_000, 200_000]


# --------------------------------------------------------------------------- skill gap
def test_skill_gap_match_and_roi(db, monkeypatch):
    monkeypatch.setattr(q, "MIN_SALARY_SAMPLE", 1)
    r = q.skill_gap(F7, ["Python", "SQL", "NotASkill"], target_role="Data Engineer", engine=db)
    # d1: 2/3 >= 60% match; d4: 1/1 match; d2: 1/2 no; d3: 0/5 no
    assert r.summary["jobs_with_skills"] == 4
    assert r.summary["matched_jobs"] == 2 and r.summary["match_pct"] == 50.0
    assert r.unknown_skills == ["NotASkill"]

    roi = r.roi.set_index("skill_name")
    assert roi.index[0] == "Airflow"                         # the only skill that unlocks a job (d2)
    assert roi.loc["Airflow", "jobs_unlocked"] == 1
    assert roi.loc["Airflow", "match_pct_after"] == 75.0
    assert roi.loc["Airflow", "salary_premium"] == 200_000 - 125_000   # with: d2; without: d1, d3
    assert roi.loc["Spark", "salary_premium"] == 125_000 - 200_000
    assert roi.loc["Spark", "jobs_unlocked"] == 0
    assert "Python" not in roi.index and "SQL" not in roi.index


def test_skill_gap_matches_only_live_listings(db):
    r = q.skill_gap(F7, ["Python", "SQL"], target_role="Data Engineer", engine=db)
    assert r.matches["job_id"].tolist() == ["test:d1"]       # d4 matches but its listing is stale
    assert r.matches.iloc[0]["missing_skills"] == "Spark"
    assert r.matches.iloc[0]["match_pct"] == 66.7


def test_skill_gap_premium_needs_minimum_sample(db):
    r = q.skill_gap(F7, ["Python", "SQL"], target_role="Data Engineer", engine=db)
    assert r.roi["salary_premium"].isna().all()               # every side has < 3 salaried jobs


def test_skill_gap_with_no_skills(db):
    r = q.skill_gap(F7, [], target_role="Data Engineer", engine=db)
    assert r.summary["matched_jobs"] == 0 and r.summary["match_pct"] == 0.0
    assert r.roi.iloc[0]["skill_name"] == "SQL"              # d4 needs only SQL -> 1 job unlocked
    assert r.roi.iloc[0]["jobs_unlocked"] == 1


def test_skill_gap_threshold_boundary_is_exact(db):
    # d1 needs 3 skills; having 2 is 66.7%. At a 67% bar it no longer matches.
    assert q.skill_gap(F7, ["Python", "SQL"], "Data Engineer", threshold_pct=66, engine=db).summary[
        "matched_jobs"] == 2
    assert q.skill_gap(F7, ["Python", "SQL"], "Data Engineer", threshold_pct=67, engine=db).summary[
        "matched_jobs"] == 1


def test_learning_path(db):
    path = q.learning_path(F7, ["Python", "SQL"], "Data Engineer", steps=2, engine=db)
    assert path.iloc[0]["skill_name"] == "Airflow"
    assert path.iloc[0]["match_pct_after"] == 75.0
    assert path["match_pct_after"].is_monotonic_increasing


# --------------------------------------------------------------------------- metadata
def test_metadata(db):
    lu = q.last_updated(db)
    assert lu["last_success"] == "2026-11-01T00:00:00+00:00"
    assert lu["per_source"]["source"].tolist() == ["test"]
    opts = q.filter_options(db)
    assert opts["roles"][0] == "Data Engineer" and opts["total_jobs"] == len(JOBS)
    assert opts["seniorities"] == list(q.SENIORITY_ORDER)
