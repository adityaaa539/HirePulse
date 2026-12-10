"""Idempotent loader: upserts jobs, refreshes job_skills, records etl_runs.

Idempotency contract:
* ``jobs`` is keyed by the deterministic ``job_id``; re-ingesting a job updates
  mutable fields and ``last_seen_at`` but keeps the original ``ingested_at``.
* A job's ``job_skills`` rows are replaced, not appended, so they always reflect
  the latest extraction.
* Everything for one source runs in a single transaction.

SQL is ANSI + ``ON CONFLICT`` (SQLite >= 3.24 and PostgreSQL), so no ORM-specific
dialect code is needed.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import Connection, Engine, bindparam, text

from etl.models import JobRecord

log = logging.getLogger(__name__)

_CHUNK = 500

UPSERT_SKILL = text(
    """
    INSERT INTO skills (skill_name, category) VALUES (:skill_name, :category)
    ON CONFLICT (skill_name) DO UPDATE SET category = excluded.category
    """
)

UPSERT_JOB = text(
    """
    INSERT INTO jobs (
        job_id, source, raw_title, normalized_role, seniority, company, location,
        is_remote, salary_min, salary_max, salary_median, currency, posted_date,
        ingested_at, last_seen_at, apply_url
    ) VALUES (
        :job_id, :source, :raw_title, :normalized_role, :seniority, :company, :location,
        :is_remote, :salary_min, :salary_max, :salary_median, :currency, :posted_date,
        :now, :now, :apply_url
    )
    ON CONFLICT (job_id) DO UPDATE SET
        raw_title       = excluded.raw_title,
        normalized_role = excluded.normalized_role,
        seniority       = excluded.seniority,
        company         = excluded.company,
        location        = excluded.location,
        is_remote       = excluded.is_remote,
        salary_min      = excluded.salary_min,
        salary_max      = excluded.salary_max,
        salary_median   = excluded.salary_median,
        currency        = excluded.currency,
        apply_url       = excluded.apply_url,
        last_seen_at    = excluded.last_seen_at
    """
)
# posted_date is intentionally NOT updated: the first-seen posting date is the
# stable anchor for hiring-velocity charts (some boards "bump" old posts).

EXISTING_IDS = text("SELECT job_id FROM jobs WHERE job_id IN :ids").bindparams(
    bindparam("ids", expanding=True)
)
DELETE_JOB_SKILLS = text("DELETE FROM job_skills WHERE job_id IN :ids").bindparams(
    bindparam("ids", expanding=True)
)
INSERT_JOB_SKILL = text(
    """
    INSERT INTO job_skills (job_id, skill_id)
    VALUES (:job_id, :skill_id)
    ON CONFLICT (job_id, skill_id) DO NOTHING
    """
)
INSERT_RUN = text(
    """
    INSERT INTO etl_runs (run_timestamp, source, jobs_fetched, jobs_inserted, jobs_updated,
                          status, error_message, duration_seconds)
    VALUES (:run_timestamp, :source, :jobs_fetched, :jobs_inserted, :jobs_updated,
            :status, :error_message, :duration_seconds)
    """
)


@dataclass(slots=True)
class LoadResult:
    inserted: int = 0
    updated: int = 0


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def _chunks(seq: Sequence, size: int = _CHUNK) -> Iterable[Sequence]:
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


class Loader:
    def __init__(self, engine: Engine):
        self.engine = engine

    # -------------------------------------------------------------- dimension
    def seed_skills(self, catalog: Iterable[tuple[str, str]]) -> dict[str, int]:
        """Upsert the taxonomy into ``skills``; returns {skill_name: skill_id}."""
        rows = [{"skill_name": n, "category": c} for n, c in catalog]
        with self.engine.begin() as conn:
            if rows:
                conn.execute(UPSERT_SKILL, rows)
            return self.skill_ids(conn)

    @staticmethod
    def skill_ids(conn: Connection) -> dict[str, int]:
        return dict(conn.execute(text("SELECT skill_name, skill_id FROM skills")).all())

    # ------------------------------------------------------------------- facts
    def upsert_jobs(self, records: Sequence[JobRecord], now: str | None = None) -> LoadResult:
        """Upsert jobs + replace their skills in one transaction."""
        # de-duplicate within the batch (last one wins)
        unique = list({r.job_id: r for r in records}.values())
        if not unique:
            return LoadResult()
        now = now or utc_now_iso()
        ids = [r.job_id for r in unique]

        with self.engine.begin() as conn:
            existing: set[str] = set()
            for chunk in _chunks(ids):
                existing.update(conn.execute(EXISTING_IDS, {"ids": list(chunk)}).scalars())

            conn.execute(UPSERT_JOB, [self._job_params(r, now) for r in unique])

            skill_ids = self.skill_ids(conn)
            for chunk in _chunks(ids):
                conn.execute(DELETE_JOB_SKILLS, {"ids": list(chunk)})
            links = [
                {"job_id": r.job_id, "skill_id": skill_ids[s]}
                for r in unique
                for s in sorted(r.skills)
                if s in skill_ids
            ]
            unknown = {s for r in unique for s in r.skills} - skill_ids.keys()
            if unknown:
                log.warning("skills not in taxonomy table (skipped): %s", sorted(unknown))
            if links:
                conn.execute(INSERT_JOB_SKILL, links)

        result = LoadResult(inserted=len(ids) - len(existing), updated=len(existing))
        log.info("upserted %d jobs (%d new, %d refreshed), %d skill links",
                 len(ids), result.inserted, result.updated, len(links))
        return result

    @staticmethod
    def _job_params(r: JobRecord, now: str) -> dict:
        return {
            "job_id": r.job_id,
            "source": r.source,
            "raw_title": r.raw_title,
            "normalized_role": r.normalized_role,
            "seniority": r.seniority,
            "company": r.company,
            "location": r.location,
            "is_remote": int(bool(r.is_remote)),
            "salary_min": r.salary_min,
            "salary_max": r.salary_max,
            "salary_median": r.salary_median,
            "currency": r.currency,
            "posted_date": r.posted_date.isoformat(),
            "now": now,
            "apply_url": r.apply_url,
        }

    # ------------------------------------------------------------- maintenance
    def reclassify_roles(self, classify: Callable[[str], str | None]) -> tuple[int, int]:
        """Re-apply the current role rules to every stored title (rules evolve; history must
        stay consistent). Jobs that no longer classify as tech are deleted (cascades to
        job_skills). Returns (rows_changed, rows_deleted)."""
        with self.engine.begin() as conn:
            rows = conn.execute(text("SELECT job_id, raw_title, normalized_role FROM jobs")).all()
            updates, deletes = [], []
            for job_id, title, role in rows:
                new_role = classify(title)
                if new_role is None:
                    deletes.append(job_id)
                elif new_role != role:
                    updates.append({"job_id": job_id, "role": new_role})
            if updates:
                conn.execute(
                    text("UPDATE jobs SET normalized_role = :role WHERE job_id = :job_id"), updates
                )
            for chunk in _chunks(deletes):
                conn.execute(
                    text("DELETE FROM jobs WHERE job_id IN :ids").bindparams(
                        bindparam("ids", expanding=True)
                    ),
                    {"ids": list(chunk)},
                )
        log.info("reclassified %d jobs, deleted %d no-longer-tech jobs", len(updates), len(deletes))
        return len(updates), len(deletes)

    # -------------------------------------------------------------------- audit
    def log_run(
        self,
        source: str,
        status: str,
        jobs_fetched: int = 0,
        result: LoadResult | None = None,
        error_message: str | None = None,
        duration_seconds: float | None = None,
        run_timestamp: str | None = None,
    ) -> None:
        result = result or LoadResult()
        with self.engine.begin() as conn:
            conn.execute(
                INSERT_RUN,
                {
                    "run_timestamp": run_timestamp or utc_now_iso(),
                    "source": source,
                    "jobs_fetched": jobs_fetched,
                    "jobs_inserted": result.inserted,
                    "jobs_updated": result.updated,
                    "status": status,
                    "error_message": (error_message or None) and error_message[:1000],
                    "duration_seconds": round(duration_seconds, 3) if duration_seconds else None,
                },
            )
