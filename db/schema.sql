-- =====================================================================
-- HirePulse schema (SQLite; written to stay portable to PostgreSQL)
--
-- Portability notes:
--   * Only TEXT / INTEGER / REAL types. Dates are ISO-8601 TEXT:
--       posted_date  -> 'YYYY-MM-DD'
--       *_at / run_timestamp -> UTC 'YYYY-MM-DDTHH:MM:SS+00:00'
--   * Booleans are INTEGER 0/1 with CHECK constraints.
--   * `INTEGER PRIMARY KEY` is SQLite's rowid alias. For PostgreSQL use
--     `INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY`.
--   * Upserts use `INSERT ... ON CONFLICT (...) DO UPDATE`, which is valid
--     in both SQLite (>= 3.24) and PostgreSQL.
--   * Every statement is idempotent (IF NOT EXISTS), so this file can be
--     re-applied on every pipeline run.
--   * Foreign-key enforcement is enabled per-connection in db/database.py
--     (PRAGMA foreign_keys = ON), not here.
-- =====================================================================

-- ---------------------------------------------------------------------
-- jobs: one row per unique posting.
-- job_id is deterministic: '<source>:<source_native_id>' (e.g. 'remotive:1923847')
-- so re-running the pipeline updates rows instead of duplicating them.
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS jobs (
    job_id          TEXT    PRIMARY KEY,
    source          TEXT    NOT NULL,
    raw_title       TEXT    NOT NULL,
    normalized_role TEXT    NOT NULL DEFAULT 'Other Tech',
    seniority       TEXT    NOT NULL DEFAULT 'Mid'
                    CHECK (seniority IN ('Intern', 'Entry', 'Mid', 'Senior', 'Lead/Staff')),
    company         TEXT,
    location        TEXT,
    is_remote       INTEGER NOT NULL DEFAULT 1 CHECK (is_remote IN (0, 1)),
    salary_min      REAL    CHECK (salary_min IS NULL OR salary_min >= 0),
    salary_max      REAL    CHECK (salary_max IS NULL OR salary_max >= 0),
    salary_median   REAL    CHECK (salary_median IS NULL OR salary_median >= 0),
    currency        TEXT,
    posted_date     TEXT    NOT NULL,   -- YYYY-MM-DD
    ingested_at     TEXT    NOT NULL,   -- first time any run saw this job (UTC)
    last_seen_at    TEXT    NOT NULL,   -- latest run that still saw this job (UTC)
    apply_url       TEXT,
    CHECK (salary_min IS NULL OR salary_max IS NULL OR salary_min <= salary_max)
);

-- ---------------------------------------------------------------------
-- skills: dimension table, seeded from data/skills_taxonomy.json
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS skills (
    skill_id   INTEGER PRIMARY KEY,
    skill_name TEXT    NOT NULL UNIQUE,
    category   TEXT    NOT NULL
               CHECK (category IN ('Languages', 'Frameworks', 'Cloud/DevOps', 'Data/AI', 'Databases'))
);

-- ---------------------------------------------------------------------
-- job_skills: many-to-many bridge
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS job_skills (
    job_id   TEXT    NOT NULL REFERENCES jobs (job_id)     ON DELETE CASCADE,
    skill_id INTEGER NOT NULL REFERENCES skills (skill_id) ON DELETE CASCADE,
    PRIMARY KEY (job_id, skill_id)
);

-- ---------------------------------------------------------------------
-- etl_runs: one row per source per pipeline execution (audit / freshness)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS etl_runs (
    run_id           INTEGER PRIMARY KEY,
    run_timestamp    TEXT    NOT NULL,
    source           TEXT    NOT NULL,
    jobs_fetched     INTEGER NOT NULL DEFAULT 0,
    jobs_inserted    INTEGER NOT NULL DEFAULT 0,
    jobs_updated     INTEGER NOT NULL DEFAULT 0,
    status           TEXT    NOT NULL CHECK (status IN ('success', 'partial', 'failed')),
    error_message    TEXT,
    duration_seconds REAL
);

-- ---------------------------------------------------------------------
-- Indexes (chosen for the analytics query patterns)
-- ---------------------------------------------------------------------
-- Date-range filters, daily velocity, period-over-period KPIs
CREATE INDEX IF NOT EXISTS idx_jobs_posted_date    ON jobs (posted_date);
-- Sidebar filters: role + seniority (composite, role is the leading filter)
CREATE INDEX IF NOT EXISTS idx_jobs_role_seniority ON jobs (normalized_role, seniority);
-- Per-source stats / ETL reconciliation
CREATE INDEX IF NOT EXISTS idx_jobs_source         ON jobs (source);
-- "Active jobs" = seen recently
CREATE INDEX IF NOT EXISTS idx_jobs_last_seen      ON jobs (last_seen_at);
-- Reverse lookup skill -> jobs (top skills, co-occurrence, skill-gap ROI);
-- the PK already covers job -> skills.
CREATE INDEX IF NOT EXISTS idx_job_skills_skill    ON job_skills (skill_id, job_id);
-- "Last updated" lookups
CREATE INDEX IF NOT EXISTS idx_etl_runs_ts         ON etl_runs (run_timestamp);
