"""Loader idempotency + offline end-to-end pipeline test."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest
from sqlalchemy import text

from etl import run_pipeline
from etl.loader import Loader
from etl.models import JobRecord
from etl.skill_extractor import SkillExtractor
from tests.test_fetchers import REMOTEOK_PAYLOAD, REMOTIVE_PAYLOAD, FakeSession


def _record(job_id="remotive:1", skills=frozenset({"Python", "SQL"}), **kw) -> JobRecord:
    base = dict(
        job_id=job_id, source=job_id.split(":")[0], raw_title="Data Engineer",
        normalized_role="Data Engineer", seniority="Mid", company="Acme", location="USA",
        is_remote=True, salary_min=100_000.0, salary_max=140_000.0, salary_median=120_000.0,
        currency="USD", posted_date=date(2026, 12, 1), apply_url="https://x", skills=set(skills),
    )
    base.update(kw)
    return JobRecord(**base)


@pytest.fixture()
def loader(engine):
    ldr = Loader(engine)
    ldr.seed_skills(SkillExtractor().catalog)
    return ldr


def _scalar(engine, sql):
    with engine.connect() as c:
        return c.execute(text(sql)).scalar_one()


def test_seed_skills_is_idempotent(loader, engine):
    n = _scalar(engine, "SELECT COUNT(*) FROM skills")
    loader.seed_skills(SkillExtractor().catalog)
    assert _scalar(engine, "SELECT COUNT(*) FROM skills") == n == len(SkillExtractor().catalog)


def test_rerun_never_duplicates(loader, engine):
    recs = [_record("remotive:1"), _record("remotive:2")]
    first = loader.upsert_jobs(recs, now="2026-12-01T00:00:00+00:00")
    second = loader.upsert_jobs(recs, now="2026-12-02T00:00:00+00:00")
    assert (first.inserted, first.updated) == (2, 0)
    assert (second.inserted, second.updated) == (0, 2)
    assert _scalar(engine, "SELECT COUNT(*) FROM jobs") == 2
    assert _scalar(engine, "SELECT COUNT(*) FROM job_skills") == 4
    assert _scalar(engine, "SELECT MIN(ingested_at) FROM jobs").startswith("2026-12-01")
    assert _scalar(engine, "SELECT MIN(last_seen_at) FROM jobs").startswith("2026-12-02")


def test_skills_are_replaced_not_appended(loader, engine):
    loader.upsert_jobs([_record(skills={"Python", "SQL"})])
    loader.upsert_jobs([_record(skills={"Rust"})])
    with engine.connect() as c:
        names = c.execute(text(
            "SELECT s.skill_name FROM job_skills js JOIN skills s USING (skill_id)"
        )).scalars().all()
    assert names == ["Rust"]


def test_posted_date_is_stable_but_salary_refreshes(loader, engine):
    loader.upsert_jobs([_record()])
    loader.upsert_jobs([replace(_record(), posted_date=date(2026, 12, 9), salary_median=130_000.0,
                                salary_min=120_000.0, salary_max=140_000.0)])
    assert _scalar(engine, "SELECT posted_date FROM jobs") == "2026-12-01"
    assert _scalar(engine, "SELECT salary_median FROM jobs") == 130_000.0


def test_in_batch_duplicates_collapse(loader, engine):
    result = loader.upsert_jobs([_record(), _record()])
    assert result.inserted == 1
    assert _scalar(engine, "SELECT COUNT(*) FROM jobs") == 1


def test_log_run(loader, engine):
    loader.log_run("remotive", status="failed", error_message="boom")
    assert _scalar(engine, "SELECT status || ':' || error_message FROM etl_runs") == "failed:boom"


def test_reclassify_roles_updates_and_prunes(loader, engine):
    from etl.cleaner import normalize_role

    loader.upsert_jobs([
        _record("x:1", raw_title="Staff Engineer", normalized_role="Other Tech"),   # rule improved
        _record("x:2", raw_title="AI Trainers Network - Polish", normalized_role="Other Tech"),
        _record("x:3", raw_title="Senior Data Engineer", normalized_role="Data Engineer"),
    ])
    assert loader.reclassify_roles(normalize_role) == (1, 1)
    with engine.connect() as c:
        rows = dict(c.execute(text("SELECT job_id, normalized_role FROM jobs")).all())
        orphans = c.execute(text(
            "SELECT COUNT(*) FROM job_skills WHERE job_id NOT IN (SELECT job_id FROM jobs)"
        )).scalar_one()
    assert rows == {"x:1": "Software Engineer", "x:3": "Data Engineer"}
    assert orphans == 0


# ---------------------------------------------------------------- end-to-end


@pytest.fixture()
def offline_pipeline(engine, monkeypatch):
    """Run the real orchestrator against a temp DB with stubbed HTTP sessions."""
    payloads = {"remotive": REMOTIVE_PAYLOAD, "remoteok": REMOTEOK_PAYLOAD}
    monkeypatch.setattr(run_pipeline, "get_engine", lambda: engine)
    original_init = run_pipeline.BaseFetcher.__init__

    def init(self, session=None, timeout=30):
        original_init(self, session=FakeSession(payloads.get(self.source, {})), timeout=timeout)

    monkeypatch.setattr(run_pipeline.BaseFetcher, "__init__", init)
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    return engine


def test_pipeline_end_to_end_is_idempotent(offline_pipeline):
    engine = offline_pipeline
    assert run_pipeline.main(["--sources", "remotive,remoteok"]) == 0
    assert run_pipeline.main(["--sources", "remotive,remoteok"]) == 0

    with engine.connect() as c:
        jobs = c.execute(text(
            "SELECT job_id, normalized_role, seniority, salary_median FROM jobs ORDER BY job_id"
        )).all()
        skills = c.execute(text(
            "SELECT j.job_id, s.skill_name FROM job_skills j JOIN skills s USING (skill_id) "
            "ORDER BY 1, 2"
        )).all()
        runs = c.execute(text(
            "SELECT source, status, jobs_fetched, jobs_inserted, jobs_updated FROM etl_runs "
            "ORDER BY run_id"
        )).all()

    assert jobs == [
        ("remoteok:1100001", "Backend Engineer", "Mid", 120_000.0),
        ("remotive:1923847", "Data Engineer", "Senior", 155_000.0),
    ]
    assert ("remoteok:1100001", "Go") in skills and ("remoteok:1100001", "PostgreSQL") in skills
    assert {s for j, s in skills if j == "remotive:1923847"} >= {"Python", "Spark", "Airflow", "AWS"}
    assert runs == [
        ("remotive", "success", 2, 1, 0),
        ("remoteok", "success", 2, 1, 0),
        ("remotive", "success", 2, 0, 1),
        ("remoteok", "success", 2, 0, 1),
    ]


def test_pipeline_isolates_failing_source(offline_pipeline, monkeypatch):
    engine = offline_pipeline

    from etl.base import FetchError

    def boom(self):
        raise FetchError("remotive: simulated outage")

    monkeypatch.setattr(run_pipeline.RemotiveFetcher, "fetch_raw", boom)
    assert run_pipeline.main(["--sources", "remotive,remoteok"]) == 0  # one source still OK
    assert run_pipeline.main(["--sources", "remotive"]) == 1           # all sources failed
    with engine.connect() as c:
        statuses = c.execute(text("SELECT source, status FROM etl_runs ORDER BY run_id")).all()
    assert statuses == [("remotive", "failed"), ("remoteok", "success"), ("remotive", "failed")]
