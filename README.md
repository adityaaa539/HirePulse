# HirePulse: Live Tech Job Market & Skill-Gap Intelligence

An automated, zero-cost data pipeline and dashboard. Every day it pulls live tech job listings from free public APIs (Remotive, RemoteOK), normalizes them into a relational SQL database, and serves an interactive Streamlit + Plotly dashboard with hiring trends, salary distributions and a **Skill-Gap ROI Analyzer**.

> 🚧 Work in progress: Phase 1 (project setup, skills taxonomy, schema) is complete. The full README with the architecture diagram arrives in Phase 5.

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
