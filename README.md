# HirePulse: Live Tech Job Market & Skill-Gap Intelligence

An automated, zero-cost data pipeline and dashboard. Every day it pulls live tech job listings from free public APIs (Remotive, RemoteOK), normalizes them into a relational SQL database, and serves an interactive Streamlit + Plotly dashboard with hiring trends, salary distributions and a **Skill-Gap ROI Analyzer**.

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
```

The pipeline is **idempotent**: every job has a deterministic id (`<source>:<native id>`),
so re-runs update existing rows (`last_seen_at`, salary, skills) instead of duplicating them.
Each source is isolated, and a failing API logs a `failed` row in `etl_runs` without blocking the others.

| Stage | Module | What it does |
|---|---|---|
| Extract | `etl/remotive.py`, `etl/remoteok.py`, `etl/adzuna.py` | Source adapters on a shared `BaseFetcher` (retries, backoff, UA). Adzuna activates only when `ADZUNA_APP_ID`/`ADZUNA_APP_KEY` are set. |
| Transform | `etl/cleaner.py` | HTML stripping, mojibake repair, title → role bucket, seniority inference, salary parsing (ranges, k-suffixes, hourly/monthly → annual, multi-currency, lakhs), non-tech filtering |
| Transform | `etl/skill_extractor.py` | Regex/dictionary matching against `data/skills_taxonomy.json` (130 skills) |
| Load | `etl/loader.py` | `ON CONFLICT` upserts, skill-link refresh, `etl_runs` audit rows |

**Data notes**
- Salaries with no currency symbol are assumed USD (both boards are US-centric). Ranges with an implausible end are discarded rather than guessed.
- Job descriptions are used for extraction but not stored, which keeps the committed DB small.

## Data sources & attribution

Job data comes from the public APIs of [Remotive](https://remotive.com) and [Remote OK](https://remoteok.com).
Both require attribution and a link back to the original posting, which the dashboard provides on every job.
Remotive asks clients to call at most 4 times per day; the pipeline makes one call per run.
