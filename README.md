# HirePulse: Live Tech Job Market & Skill-Gap Intelligence

An automated, zero-cost data pipeline and dashboard. Every day it pulls live tech job listings from five free, no-key public APIs (Remotive, Remote OK, Jobicy, Himalayas, Arbeitnow), normalizes them into a relational SQL database, and serves an interactive Streamlit + Plotly dashboard with hiring trends, salary distributions and a **Skill-Gap ROI Analyzer**.

> 🚧 Work in progress: Phases 1–2 (schema, taxonomy, ETL pipeline) are complete. The full README with the architecture diagram arrives in Phase 5.

## Repository layout

```
etl/        API fetchers, cleaner, skill extractor, loader, run_pipeline.py
db/         schema.sql, database.py (engine + init), queries.py (analytics)
app/        Streamlit UI (main.py, components/, charts.py)
data/       skillpulse.db, skills_taxonomy.json
tests/      unit tests
.github/    daily ETL workflow
```

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m db.database      # creates data/skillpulse.db from db/schema.sql
pytest -q
```

## Running the ETL

```bash
python -m etl.run_pipeline                    # all enabled sources -> data/skillpulse.db
python -m etl.run_pipeline --sources remoteok # a subset
python -m etl.run_pipeline --dry-run          # extract + transform only, no DB writes
python -m etl.run_pipeline --reclassify       # re-apply current role rules to all stored jobs
```

The pipeline is **idempotent**: every job has a deterministic id (`<source>:<native id>`),
so re-runs update existing rows (`last_seen_at`, salary, skills) instead of duplicating them.
Each source is isolated, and a failing API logs a `failed` row in `etl_runs` without blocking the others.

| Stage | Module | What it does |
|---|---|---|
| Extract | `etl/remotive.py`, `etl/remoteok.py`, `etl/jobicy.py`, `etl/himalayas.py`, `etl/arbeitnow.py`, `etl/adzuna.py` | Source adapters on a shared `BaseFetcher` (retries, backoff, polite paging delays). Adzuna activates only when `ADZUNA_APP_ID`/`ADZUNA_APP_KEY` are set. |
| Transform | `etl/cleaner.py` | HTML stripping, mojibake repair, gender-tag removal ("(m/w/d)"), title → role bucket, seniority (title > source level > years of experience), salary parsing (ranges, k-suffixes, hourly/monthly → annual, multi-currency, lakhs), non-tech filtering |
| Transform | `etl/skill_extractor.py` | Regex/dictionary matching against `data/skills_taxonomy.json` (130 skills) |
| Load | `etl/loader.py` | `ON CONFLICT` upserts, skill-link refresh, `etl_runs` audit rows |

**Data notes**
- Salaries with no currency symbol are assumed USD (both boards are US-centric). Ranges with an implausible end are discarded rather than guessed.
- Job descriptions are used for extraction but not stored, which keeps the committed DB small.

## Data sources & attribution

| Source | Coverage | Salaries | Terms the project follows |
|---|---|---|---|
| [Remotive](https://remotive.com) | Remote, global (free feed is a small sample) | Free text | Credit + link back; ≤ 4 calls/day (1 per run) |
| [Remote OK](https://remoteok.com) | Remote, global | Annual USD | Credit + link back |
| [Jobicy](https://jobicy.com) | Remote, last 7 days, tech industries | Structured | Credit + keep listing URL for Apply |
| [Himalayas](https://himalayas.app) | Remote, global (tech keyword searches) | Structured | Credit, unchanged `applicationLink`, hide expired jobs |
| [Arbeitnow](https://www.arbeitnow.com) | Europe, incl. on-site | None | Non-commercial use, link back |

Every job in the dashboard links to its original posting and names its source. The jobs table only shows
recently-seen listings, so expired postings drop out; historical rows feed aggregate trends only.
