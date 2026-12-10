"""Markdown summary of the latest pipeline run (GitHub step summary + data-branch README).

    python -m scripts.run_summary >> "$GITHUB_STEP_SUMMARY"
"""

from __future__ import annotations

import sys

from sqlalchemy import text

from db import queries as q
from db.database import get_engine


def render() -> str:
    engine = get_engine()
    info = q.last_updated(engine)
    with engine.connect() as conn:
        jobs, salaried, live_from = conn.execute(text(
            "SELECT COUNT(*), COUNT(salary_median), MIN(posted_date) FROM jobs")).one()
        skills = conn.execute(text("SELECT COUNT(*) FROM job_skills")).scalar_one()
    lines = [
        "## HirePulse data snapshot",
        "",
        f"- **Last successful run:** {info['last_success'] or 'n/a'}",
        f"- **Jobs:** {jobs:,} ({salaried:,} with salary), posted since {live_from or 'n/a'}",
        f"- **Skill links:** {skills:,}",
        "",
        "| Source | Status | Fetched | New | Refreshed | Run at (UTC) |",
        "|---|---|---:|---:|---:|---|",
    ]
    for r in info["per_source"].itertuples():
        lines.append(f"| {r.source} | {r.status} | {r.jobs_fetched} | {r.jobs_inserted} | "
                     f"{r.jobs_updated} | {r.run_timestamp} |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.stdout.write(render())
