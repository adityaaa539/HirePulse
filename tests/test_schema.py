"""Phase 1 smoke tests: schema integrity and taxonomy validity."""

from __future__ import annotations

import json
import re

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from db.database import REPO_ROOT, init_db, make_engine

TAXONOMY_PATH = REPO_ROOT / "data" / "skills_taxonomy.json"
EXPECTED_CATEGORIES = {"Languages", "Frameworks", "Cloud/DevOps", "Data/AI", "Databases"}

UPSERT_JOB = text(
    """
    INSERT INTO jobs (job_id, source, raw_title, posted_date, ingested_at, last_seen_at,
                      seniority, salary_min, salary_max)
    VALUES (:job_id, 'remotive', :title, '2026-12-01', :ts, :ts, :seniority, :smin, :smax)
    ON CONFLICT (job_id) DO UPDATE SET
        raw_title    = excluded.raw_title,
        last_seen_at = excluded.last_seen_at
    """
)


def _job(**overrides):
    params = {
        "job_id": "remotive:1",
        "title": "Senior Data Engineer",
        "ts": "2026-12-01T00:00:00+00:00",
        "seniority": "Senior",
        "smin": 100000,
        "smax": 150000,
    }
    params.update(overrides)
    return params


@pytest.fixture()
def engine(tmp_path):
    eng = make_engine(f"sqlite:///{tmp_path / 'test.db'}")
    init_db(eng)
    yield eng
    eng.dispose()


# --------------------------------------------------------------------- schema


def test_schema_creates_all_tables_and_indexes(engine):
    insp = inspect(engine)
    assert {"jobs", "skills", "job_skills", "etl_runs"} <= set(insp.get_table_names())
    job_indexes = {ix["name"] for ix in insp.get_indexes("jobs")}
    assert {"idx_jobs_posted_date", "idx_jobs_role_seniority"} <= job_indexes


def test_schema_is_idempotent(engine):
    init_db(engine)  # second application must not raise
    init_db(engine)


def test_upsert_does_not_duplicate(engine):
    with engine.begin() as c:
        c.execute(UPSERT_JOB, _job())
        c.execute(UPSERT_JOB, _job(title="Sr. Data Engineer", ts="2026-12-02T00:00:00+00:00"))
        rows = c.execute(text("SELECT raw_title, ingested_at, last_seen_at FROM jobs")).all()
    assert len(rows) == 1
    title, ingested, last_seen = rows[0]
    assert title == "Sr. Data Engineer"
    assert ingested.startswith("2026-12-01")  # first-seen timestamp preserved
    assert last_seen.startswith("2026-12-02")


def test_invalid_seniority_rejected(engine):
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(UPSERT_JOB, _job(seniority="Wizard"))


def test_inverted_salary_range_rejected(engine):
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(UPSERT_JOB, _job(smin=200000, smax=100000))


def test_null_salary_allowed(engine):
    with engine.begin() as c:
        c.execute(UPSERT_JOB, _job(smin=None, smax=None))


def test_foreign_keys_enforced_and_cascade(engine):
    with engine.begin() as c:
        c.execute(UPSERT_JOB, _job())
        c.execute(text("INSERT INTO skills (skill_name, category) VALUES ('Python', 'Languages')"))
        c.execute(text("INSERT INTO job_skills VALUES ('remotive:1', 1)"))

    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(text("INSERT INTO job_skills VALUES ('remotive:does-not-exist', 1)"))

    with engine.begin() as c:
        c.execute(text("DELETE FROM jobs WHERE job_id = 'remotive:1'"))
        assert c.execute(text("SELECT COUNT(*) FROM job_skills")).scalar_one() == 0


def test_etl_run_status_constraint(engine):
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(
            text(
                "INSERT INTO etl_runs (run_timestamp, source, status) "
                "VALUES ('2026-12-01T00:00:00+00:00', 'remotive', 'kinda-ok')"
            )
        )


# ------------------------------------------------------------------- taxonomy


@pytest.fixture(scope="module")
def taxonomy():
    return json.loads(TAXONOMY_PATH.read_text(encoding="utf-8"))


def _all_skills(taxonomy):
    return [s for skills in taxonomy["categories"].values() for s in skills]


def test_taxonomy_has_exactly_required_categories(taxonomy):
    assert set(taxonomy["categories"]) == EXPECTED_CATEGORIES
    assert all(len(skills) >= 15 for skills in taxonomy["categories"].values())


def test_taxonomy_names_and_aliases_unique(taxonomy):
    seen: dict[str, str] = {}
    for skill in _all_skills(taxonomy):
        for term in [skill["name"], *skill.get("aliases", [])]:
            key = term.lower()
            assert key not in seen or seen[key] == skill["name"], (
                f"'{term}' used by both {seen.get(key)} and {skill['name']}"
            )
            seen[key] = skill["name"]


def test_taxonomy_patterns_compile(taxonomy):
    for skill in _all_skills(taxonomy):
        if "pattern" in skill:
            flags = 0 if skill.get("case_sensitive") else re.IGNORECASE
            re.compile(skill["pattern"], flags)


def test_taxonomy_categories_match_schema_check(taxonomy, engine):
    """Every taxonomy category must satisfy the skills.category CHECK constraint."""
    with engine.begin() as c:
        for category, skills in taxonomy["categories"].items():
            for s in skills:
                c.execute(
                    text("INSERT INTO skills (skill_name, category) VALUES (:n, :c)"),
                    {"n": s["name"], "c": category},
                )
        assert c.execute(text("SELECT COUNT(*) FROM skills")).scalar_one() == len(
            _all_skills(taxonomy)
        )
