# HirePulse: Live Tech Job Market & Skill-Gap Intelligence

[![Open the live dashboard](https://static.streamlit.io/badges/streamlit_badge_black_white.svg)](https://hirepulse-2pgwwzkavo24w5oxeh2zdn.streamlit.app/)
[![Daily ETL](https://github.com/adityaaa539/HirePulse/actions/workflows/daily_etl.yml/badge.svg)](https://github.com/adityaaa539/HirePulse/actions/workflows/daily_etl.yml)
[![CI](https://github.com/adityaaa539/HirePulse/actions/workflows/ci.yml/badge.svg)](https://github.com/adityaaa539/HirePulse/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-3776AB)
![SQL](https://img.shields.io/badge/SQL-SQLite%20%7C%20PostgreSQL-336791)
![Cost](https://img.shields.io/badge/running%20cost-%240-success)

HirePulse is an end-to-end data product that answers a job seeker's real questions:
- *What is the tech market hiring for right now?*
- *What do those roles pay?*
- *Which skill should I learn next to qualify for the most jobs?*

Every day, a GitHub Actions pipeline pulls live postings from five free public job APIs. It normalizes titles, seniority, salaries and 130 skills into a relational SQL model. It validates the analytics, then publishes a fresh database snapshot. A Streamlit + Plotly dashboard turns that into market KPIs, salary distributions and a **Skill-Gap ROI engine**.

No paid APIs, no manual CSVs and no hard-coded numbers: every chart is a SQL query over data ingested that morning.

### 🔗 Live dashboard: **[hirepulse-2pgwwzkavo24w5oxeh2zdn.streamlit.app](https://hirepulse-2pgwwzkavo24w5oxeh2zdn.streamlit.app/)**

![Market Pulse](docs/images/market_pulse.png)

## Highlights

- **Live, automated ELT.** Five source adapters sit behind one interface. A daily scheduled run is idempotent (upserts on a deterministic key), and each source is isolated so one failure can't block the others. Every run is audit-logged in `etl_runs`.
- **Analytics written in SQL.** The analytics are CTE pipelines with window functions: `LAG` deltas, `ROW_NUMBER` medians, a `WITH RECURSIVE` date spine, 7-day moving averages, `RANK` partitions and self-join co-occurrence with lift. The same SQL runs on **SQLite and PostgreSQL** and has been verified on both.
- **Skill-Gap ROI engine.** It scores every posting against your skills. It finds the single skills that unlock the most extra jobs, estimates each skill's salary premium, and plans a greedy learning path.
- **Trustworthy numbers.**
  - Every metric is cross-checked against an independent pandas re-implementation (831 checks), and the daily run fails if they disagree.
  - Change figures stay hidden until enough history exists to make them fair.
  - Salary comparisons use a single currency.
- **Real-world data cleaning.**
  - Salaries arrive as free text (`$120k – $150k`, `100,000 USD`, `₹15,00,000`, `€35,3k`, hourly and monthly rates).
  - Titles come in many languages, with gender tags and mojibake to strip.
  - Seniority hints differ by source, and non-tech roles need filtering out.
- **Tests and CI.** 265 offline tests cover parsing rules, every query (with hand-computed answers), the chart builders and the app itself (via Streamlit's AppTest). Lint and tests run on every push.

## Architecture

```mermaid
flowchart LR
    subgraph Sources["Free public job APIs"]
        R[Remotive]
        RO[Remote OK]
        J[Jobicy]
        H[Himalayas]
        A[Arbeitnow]
        AZ["Adzuna (optional, key)"]
    end

    subgraph GHA["GitHub Actions · daily 06:17 UTC"]
        direction TB
        RESTORE[Restore DB from data branch] --> EXTRACT
        EXTRACT["Extract<br/>BaseFetcher adapters<br/>retries · backoff · paging"] --> TRANSFORM
        TRANSFORM["Transform<br/>clean titles → 13 role buckets<br/>seniority · salary parser<br/>130-skill regex taxonomy<br/>cross-source dedupe"] --> LOAD
        LOAD["Load<br/>idempotent upserts<br/>etl_runs audit log"] --> MAINT
        MAINT["Prune + VACUUM"] --> VERIFY
        VERIFY["Validate<br/>SQL vs pandas<br/>(fails the run on mismatch)"] --> PUBLISH
        PUBLISH["Publish snapshot<br/>orphan commit, force-push"]
    end

    Sources --> EXTRACT
    PUBLISH --> DATA[("data branch<br/>skillpulse.db")]
    DATA -->|"raw download,<br/>refreshed every 6 h"| APP

    subgraph APP["Streamlit dashboard"]
        direction TB
        Q["db/queries.py<br/>CTEs + window functions"] --> C["st.cache_data<br/>keyed on DB version"] --> UI["Plotly charts<br/>3 tabs + filters"]
    end
```

**Why a separate `data` branch?** Committing a binary database every day would bloat the git history by megabytes a week. The workflow instead force-pushes one orphan commit containing only `skillpulse.db` to `data`. The code branch stays small, and the dashboard always downloads the latest file.

## The dashboard

| 📈 Market Pulse | 💰 Salaries & Skill Combos | 🧭 Skill-Gap Analyzer |
|---|---|---|
| KPI cards: active jobs, median USD salary, remote share, 7-day trend, each with a period-over-period change | Salary box plots by role or seniority, labelled with sample sizes | Pick a target role and your skills: current match %, matching postings, average skill fit |
| Daily hiring velocity with a 7-day moving average | Skill co-occurrence heatmap (count, Jaccard or lift) | Highest-ROI missing skills, ranked by jobs unlocked |
| Most requested skills, filterable by category | "Skills most often paired with X" explorer | Greedy learning path, plus a searchable table of open matching jobs with Apply links |

The sidebar filters by role, seniority, work mode, location and a 7/30/90-day window. It also shows a **Last Updated** stamp and each source's pipeline status from `etl_runs`.

<table>
  <tr>
    <td><img src="docs/images/salaries_skills.png" alt="Salaries and skill co-occurrence"></td>
    <td><img src="docs/images/skill_gap.png" alt="Skill-Gap Analyzer"></td>
  </tr>
</table>

## Data model

```mermaid
erDiagram
    jobs ||--o{ job_skills : requires
    skills ||--o{ job_skills : "appears in"
    jobs {
        TEXT job_id PK "source:native_id (deterministic)"
        TEXT source
        TEXT raw_title
        TEXT normalized_role "13 buckets"
        TEXT seniority "Intern…Lead/Staff (CHECK)"
        TEXT company
        TEXT location
        INTEGER is_remote "0/1 (CHECK)"
        REAL salary_min
        REAL salary_max
        REAL salary_median
        TEXT currency
        TEXT posted_date "YYYY-MM-DD"
        TEXT ingested_at "first seen"
        TEXT last_seen_at "latest run that saw it"
        TEXT apply_url
    }
    skills {
        INTEGER skill_id PK
        TEXT skill_name UK
        TEXT category "5 categories (CHECK)"
    }
    job_skills {
        TEXT job_id PK,FK
        INTEGER skill_id PK,FK
    }
    etl_runs {
        INTEGER run_id PK
        TEXT run_timestamp
        TEXT source
        INTEGER jobs_fetched
        INTEGER jobs_inserted
        INTEGER jobs_updated
        TEXT status "success/partial/failed"
        TEXT error_message
        REAL duration_seconds
    }
```

Foreign keys cascade on delete, and CHECK constraints guard enumerations and salary ordering. Indexes match the query patterns, e.g. `job_skills(skill_id, job_id)` serves the skill → jobs lookups. Job descriptions are used for extraction but not stored, which keeps the snapshot around 1.5 MB.

## SQL analytics (`db/queries.py`)

| Function | Technique | Output |
|---|---|---|
| `kpi_summary` | Period-tagged CTE, `ROW_NUMBER`/`COUNT OVER` median, `LAG` deltas | KPI cards with period-over-period change |
| `hiring_velocity` | `WITH RECURSIVE` date spine (zero-fills empty days), `AVG() OVER (ROWS 6 PRECEDING)` with warm-up days | Daily postings, 7-day moving average, running total |
| `top_skills` | `RANK() OVER` overall and `PARTITION BY category` | Skill share of postings, change vs previous window |
| `skill_cooccurrence` | `job_skills` self-join on `a.skill_id < b.skill_id` | Pair counts, Jaccard, P(B\|A), lift |
| `salary_summary` | Nearest-rank quartiles with window functions | P25 / median / P75 by role or seniority |
| `skill_gap` | CTE chain `role_jobs → req → mine → job_fit → status → unlock → salary_split → RANK()` | Match %, ROI-ranked missing skills, live matches |
| `learning_path` | Repeated `skill_gap` re-scoring | Ordered skills with cumulative match % |

<details>
<summary>Excerpt: the hiring-velocity query</summary>

```sql
WITH RECURSIVE spine(day) AS (        -- one row per calendar day, incl. 6 warm-up days
    SELECT CAST(:spine_start AS TEXT)
    UNION ALL
    SELECT DATE(day, '+1 day') FROM spine WHERE day < :cur_end
),
daily AS (
    SELECT j.posted_date AS day, COUNT(*) AS jobs
    FROM jobs j
    WHERE j.posted_date BETWEEN :spine_start AND :cur_end   -- + bound filter clauses
    GROUP BY j.posted_date
),
series AS (
    SELECT s.day,
           COALESCE(d.jobs, 0) AS jobs,
           AVG(1.0 * COALESCE(d.jobs, 0)) OVER (
               ORDER BY s.day ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
           ) AS ma7
    FROM spine s LEFT JOIN daily d ON d.day = s.day
)
SELECT day, jobs, ma7,
       SUM(jobs) OVER (ORDER BY day ROWS UNBOUNDED PRECEDING) AS cumulative_jobs
FROM series
WHERE day >= :cur_start
ORDER BY day;
```
</details>

**Skill-Gap ROI definitions**
- A posting **matches** when you have at least 60% of the skills it asks for. The threshold is adjustable, and the check uses integer arithmetic so the boundary is exact.
- **Jobs unlocked** counts unmatched postings that this one extra skill would push over the threshold.
- **Salary premium** is the median USD salary of the role's postings that ask for the skill, minus those that don't. It is shown only when each side has at least 3 salaried postings.

**Honest-metrics rules**
- Salaries are compared in USD only; other currencies are not converted.
- Period-over-period changes stay hidden until the comparison window is fully covered by collected data. Older windows only hold listings that were still open when collection began, which would inflate growth.
- The jobs table shows only listings the pipeline has seen in the last 3 days. Closed postings still count in the trends.

## Quick start

```bash
git clone https://github.com/adityaaa539/HirePulse.git && cd HirePulse
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

**Option A: use the daily snapshot (fastest).** The app also downloads it automatically on first launch.

```bash
python -m db.snapshot pull
streamlit run app/main.py
```

**Option B: build the database yourself from the live APIs** (about 70 seconds).

```bash
python -m etl.run_pipeline
streamlit run app/main.py
```

Other commands:

```bash
python -m etl.run_pipeline --sources remoteok,jobicy   # a subset of sources
python -m etl.run_pipeline --dry-run                   # extract + transform only
python -m etl.run_pipeline --reclassify                # re-apply the current role rules to stored jobs
python -m scripts.verify_queries --report              # SQL vs pandas cross-check, with sample output
python -m db.maintenance --prune-days 400 --vacuum     # housekeeping
pytest -q                                              # 265 offline tests
```

Configuration (`.env.example`):
- `HIREPULSE_DB_PATH`: SQLite file location.
- `HIREPULSE_DB_URL`: any SQLAlchemy URL, e.g. PostgreSQL.
- `HIREPULSE_SNAPSHOT_URL`: snapshot source, for forks.
- `HIREPULSE_AS_OF`: freezes the date window.
- `ADZUNA_APP_ID` / `ADZUNA_APP_KEY`: turn on the optional Adzuna adapter.

## Automation

| Workflow | Trigger | What it does |
|---|---|---|
| `daily_etl.yml` | Daily at 06:17 UTC, plus manual runs (with an optional source subset) | Restores the DB from `data`, runs the pipeline, prunes jobs unseen for 400 days and runs VACUUM, validates the analytics, publishes the snapshot and writes a run summary |
| `ci.yml` | Every push and pull request | Ruff lint + full test suite (offline; no API calls) |

Notes on the workflows:
- **Failure handling.** If every source fails, or validation fails, the job fails and the previous snapshot stays in place.
- **Schedule.** Scheduled runs come from the repository's default branch.
- **Adzuna.** To enable it, add `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` as repository secrets.

## Deploy the dashboard (free)

The live instance runs on Streamlit Community Cloud: **[https://hirepulse-2pgwwzkavo24w5oxeh2zdn.streamlit.app/](https://hirepulse-2pgwwzkavo24w5oxeh2zdn.streamlit.app/)**

To deploy your own copy:

1. On [Streamlit Community Cloud](https://streamlit.io/cloud), create an app from this repository with the main file `app/main.py`.
2. That's it. With no local database, the app downloads the latest snapshot from the `data` branch and re-checks it every 30 minutes, replacing any snapshot older than 6 hours. A fork sets `HIREPULSE_SNAPSHOT_URL` as a secret.

## Repository layout

```
etl/          source adapters (BaseFetcher), cleaner, skill extractor, loader, run_pipeline.py
db/           schema.sql, database.py (engine + init), queries.py (analytics),
              snapshot.py (data-branch download), maintenance.py (prune + vacuum)
app/          main.py, charts.py (pure Plotly builders), data.py (cache layer), components/ (sidebar + tabs)
data/         skills_taxonomy.json (130 skills, 5 categories); the database itself lives on the `data` branch
scripts/      verify_queries.py (independent pandas cross-check), run_summary.py
tests/        265 offline tests
.github/      daily_etl.yml, ci.yml
```

## Engineering decisions

| Decision | Why |
|---|---|
| Deterministic `job_id = source:native_id` + `INSERT … ON CONFLICT DO UPDATE` | Re-runs never duplicate data. The same upsert syntax works in SQLite and Postgres. |
| `ingested_at` and `posted_date` frozen on update; `last_seen_at` refreshed | Keeps history stable while still telling the app which listings are still open |
| Cross-source dedupe on a company + title fingerprint | The same job posted on two boards counts once (the source with higher priority wins) |
| Regex taxonomy with per-skill patterns | Handles `C++`, `C#`, `.NET`, `Node.js` and `CI/CD`. Avoids false positives such as "Go/No-Go" being read as the Go language, or the letter R as the R language. |
| A salary range is dropped entirely if either end looks implausible | Better to drop a figure than chart a wrong one. The plausibility bounds scale per currency. |
| Medians via `ROW_NUMBER` instead of `PERCENTILE_CONT` | Portable: SQLite has no percentile functions |
| Chart builders separate from Streamlit | Unit-testable; the palette is checked for colorblind separation and contrast on the dark surface |

## Data sources & attribution

| Source | Coverage | Salaries | Terms the project follows |
|---|---|---|---|
| [Remotive](https://remotive.com) | Remote, global (the free feed is a small sample) | Free text | Credit + link back; at most 4 calls/day (1 per run) |
| [Remote OK](https://remoteok.com) | Remote, global | Annual USD | Credit + link back |
| [Jobicy](https://jobicy.com) | Remote, last 7 days, tech industries | Structured | Credit + keep the listing URL for Apply |
| [Himalayas](https://himalayas.app) | Remote, global (tech keyword searches) | Structured | Credit, unchanged `applicationLink`, hide expired jobs |
| [Arbeitnow](https://www.arbeitnow.com) | Europe, including on-site | None | Non-commercial use, link back |

Every job in the dashboard names its source and links to the original posting.

## Limitations & roadmap

- **History is young.** Collection started in December 2026. Period-over-period changes fill in automatically as daily runs build up history.
- **Salary coverage.** About 30% of postings publish a salary, and comparisons use only those in USD. An FX-rate source would let EUR and GBP salaries count too.
- **Skill detection is lexical.** It is dictionary + regex based. An embedding model could catch paraphrases ("built streaming pipelines" → Kafka/Flink).
- **Roadmap:**
  - A Postgres deployment profile.
  - Per-skill trend lines once 90 days of history exist.
  - Résumé upload to pre-fill your skills.
