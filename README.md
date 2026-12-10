# HirePulse: Live Tech Job Market & Skill-Gap Intelligence

An automated, zero-cost data pipeline and dashboard. Every day it pulls live tech job listings from five free, no-key public APIs (Remotive, Remote OK, Jobicy, Himalayas, Arbeitnow), normalizes them into a relational SQL database, and serves an interactive Streamlit + Plotly dashboard with hiring trends, salary distributions and a **Skill-Gap ROI Analyzer**.

> 🚧 Work in progress: Phases 1–4 (schema, taxonomy, ETL pipeline, SQL analytics layer, Streamlit dashboard) are complete. The full README with the architecture diagram arrives in Phase 5.

## Repository layout

```
etl/        API fetchers, cleaner, skill extractor, loader, run_pipeline.py
db/         schema.sql, database.py (engine + init), queries.py (analytics)
app/        Streamlit UI (main.py, components/, charts.py)
data/       skillpulse.db, skills_taxonomy.json
tests/      unit tests
scripts/    verify_queries.py (independent pandas cross-check of every metric)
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

## Analytics layer (`db/queries.py`)

Every dashboard number comes from a parameterized SQL query built from CTEs and window functions. Python only builds the filter clause and binds values. The SQL is ANSI and runs unchanged on SQLite and PostgreSQL: the verification suite passes on both.

| Function | SQL technique | Output |
|---|---|---|
| `kpi_summary` | Period-tagged CTE, `ROW_NUMBER`/`COUNT OVER` median, `LAG` for period-over-period deltas | Jobs, live jobs, median USD salary, remote %, 7-day trend, each with a delta |
| `hiring_velocity` | `WITH RECURSIVE` date spine (zero-fills empty days), `AVG(...) OVER (ROWS 6 PRECEDING)` with 6 warm-up days | Daily postings, 7-day moving average, running total |
| `top_skills` | `RANK() OVER` overall and `PARTITION BY category` | Skill % of filtered jobs, share change vs previous window |
| `skill_cooccurrence` | `job_skills` self-join (`a.skill_id < b.skill_id`) | Pair counts, Jaccard, P(B\|A), lift (+ `cooccurrence_matrix` for heatmaps) |
| `salary_summary` / `salary_points` | Nearest-rank quartiles via window functions | P25 / median / P75 by role or seniority |
| `skill_gap` | Fit CTE chain: `req → mine → job_fit → status → unlock → salary_split → RANK()` | Match %, ROI-ranked missing skills, live matching jobs with their missing skills |
| `learning_path` | Re-runs `skill_gap` greedily | "Learn these N skills in this order", with match % after each |

**Skill-Gap ROI definitions**
- A job *matches* when you have at least 60% of the skills it asks for. The check uses integer arithmetic, so the 60% boundary is exact.
- *Jobs unlocked*: unmatched jobs that one extra skill would push over the bar.
- *Salary premium*: the median USD salary of the role's postings that ask for the skill, minus the median of those that don't. It is shown only when each side has at least 3 salaried postings.

**Honest metrics**
- Salary metrics use USD-denominated postings only, because there is no FX conversion.
- Deltas are `None` until the comparison window is fully covered by collected data. Older windows contain only listings still open when collection began, so growth figures against them would be inflated.
- The jobs table shows only listings seen within 3 days of the latest run. Closed postings still count toward the trend charts.

```bash
python -m scripts.verify_queries --report   # recompute every metric in pandas and compare (exits 1 on mismatch)
```

## Dashboard

```bash
streamlit run app/main.py
```

| Tab | What it shows |
|---|---|
| 📈 Market Pulse | KPI cards (active jobs, median USD salary, remote share, 7-day trend), daily hiring velocity with a 7-day moving average, most-requested skills by category |
| 💰 Salaries & Skill Combos | Salary box plots by role or seniority (with sample sizes), a skill co-occurrence heatmap (count, Jaccard or lift), a skill-partner explorer |
| 🧭 Skill-Gap Analyzer | Pick a target role and your skills: current match %, the highest-ROI missing skills, a greedy learning path, and a searchable table of open matching jobs with Apply links |

**Sidebar filters:** role, seniority, work mode, location, and a 7/30/90-day window. The sidebar also shows a Last Updated stamp from `etl_runs`, with each source's status.

**Caching:** query results are cached with `st.cache_data`. The cache key includes the database file's modification time, so a fresh ETL run shows up immediately.

**Design:**
- Chart code (`app/charts.py`) is pure Plotly, so it can be tested without a browser.
- The dark palette is checked for colorblind separation and contrast against the page background.
- `HIREPULSE_AS_OF=YYYY-MM-DD` freezes the date window, for demos of a database snapshot.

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
