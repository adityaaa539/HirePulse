"""Database housekeeping run after each daily ETL.

    python -m db.maintenance --prune-days 400 --vacuum

* Prunes postings not seen by the pipeline for ``--prune-days`` (cascades to
  ``job_skills``). The dashboard's longest window is 90 days, so 400 days keeps a year of
  history for trend analysis while bounding file size.
* ``VACUUM`` rewrites the SQLite file without free pages, keeping the snapshot small.
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, text

from db.database import get_engine, init_db


def prune(engine: Engine, days: int, now: datetime | None = None) -> int:
    cutoff = ((now or datetime.now(UTC)) - timedelta(days=days)).replace(microsecond=0).isoformat()
    with engine.begin() as conn:
        return conn.execute(text("DELETE FROM jobs WHERE last_seen_at < :cutoff"), {"cutoff": cutoff}).rowcount


def vacuum(engine: Engine) -> None:
    if engine.dialect.name == "sqlite":
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.execute(text("VACUUM"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="HirePulse database housekeeping")
    ap.add_argument("--prune-days", type=int, default=None, help="delete jobs unseen for N days")
    ap.add_argument("--vacuum", action="store_true", help="compact the SQLite file")
    args = ap.parse_args(argv)

    engine = init_db(get_engine())
    if args.prune_days:
        print(f"Pruned {prune(engine, args.prune_days)} jobs unseen for {args.prune_days}+ days")
    if args.vacuum:
        vacuum(engine)
        print("VACUUM complete")
    with engine.connect() as conn:
        jobs = conn.execute(text("SELECT COUNT(*) FROM jobs")).scalar_one()
        links = conn.execute(text("SELECT COUNT(*) FROM job_skills")).scalar_one()
    print(f"Database now holds {jobs:,} jobs and {links:,} skill links")
    return 0


if __name__ == "__main__":
    sys.exit(main())
