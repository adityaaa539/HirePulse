"""HirePulse ETL orchestrator.

    python -m etl.run_pipeline                       # all enabled sources
    python -m etl.run_pipeline --sources remotive    # a subset
    python -m etl.run_pipeline --dry-run             # extract + transform, no DB writes

Each source is isolated: one failing API logs a 'failed' etl_runs row and the
others still load. Exit code is 1 only if every enabled source failed.
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime

from db.database import get_engine, init_db
from etl.adzuna import AdzunaFetcher
from etl.arbeitnow import ArbeitnowFetcher
from etl.base import BaseFetcher
from etl.cleaner import build_record, normalize_role, strip_html
from etl.himalayas import HimalayasFetcher
from etl.jobicy import JobicyFetcher
from etl.loader import Loader, LoadResult, utc_now_iso
from etl.models import JobRecord, RawJob
from etl.remoteok import RemoteOKFetcher
from etl.remotive import RemotiveFetcher
from etl.skill_extractor import SkillExtractor

log = logging.getLogger("hirepulse.etl")

#: Order matters: on cross-source duplicates the earlier source wins.
FETCHERS: dict[str, type[BaseFetcher]] = {
    "remotive": RemotiveFetcher,
    "remoteok": RemoteOKFetcher,
    "jobicy": JobicyFetcher,
    "himalayas": HimalayasFetcher,
    "arbeitnow": ArbeitnowFetcher,
    "adzuna": AdzunaFetcher,
}


def _fingerprint(rec: JobRecord) -> str:
    """Cross-source duplicate key: same company + same title text."""
    norm = lambda s: re.sub(r"[^a-z0-9]+", "", (s or "").lower())  # noqa: E731
    return f"{norm(rec.company)}|{norm(rec.raw_title)}"


def transform(raw_jobs: Sequence[RawJob], extractor: SkillExtractor) -> tuple[list[JobRecord], int]:
    """RawJob -> JobRecord with skills. Returns (records, error_count); non-tech jobs are dropped."""
    records: list[JobRecord] = []
    errors = 0
    today = datetime.now(UTC).date()
    for raw in raw_jobs:
        try:
            skills = extractor.extract(raw.title, " , ".join(raw.tags), strip_html(raw.description))
            rec = build_record(raw, skills, today)
        except Exception as exc:  # one bad record must never sink the batch
            errors += 1
            log.warning("transform failed for %s: %s", raw.job_id, exc)
            continue
        if rec is not None:
            records.append(rec)
    return records, errors


def run(sources: Sequence[str], dry_run: bool = False) -> int:
    started = utc_now_iso()
    extractor = SkillExtractor()
    loader: Loader | None = None
    if not dry_run:
        engine = init_db(get_engine())
        loader = Loader(engine)
        loader.seed_skills(extractor.catalog)

    seen_fingerprints: set[str] = set()
    attempted = failed = 0
    totals = LoadResult()

    for name in sources:
        fetcher = FETCHERS[name]()
        if not fetcher.is_enabled():
            log.info("%s: disabled (missing credentials) - skipping", name)
            continue
        attempted += 1
        t0 = time.perf_counter()
        try:
            raw_jobs, raw_count = fetcher.fetch()
            records, errors = transform(raw_jobs, extractor)

            # drop jobs an earlier source already supplied (same-source repeats are kept:
            # they have distinct job_ids and may be genuinely separate openings)
            deduped = [r for r in records if _fingerprint(r) not in seen_fingerprints]
            seen_fingerprints.update(_fingerprint(r) for r in deduped)

            roles = Counter(r.normalized_role for r in deduped)
            with_salary = sum(r.salary_median is not None for r in deduped)
            log.info(
                "%s: %d raw -> %d tech jobs (%d cross-source dupes dropped, %d with salary, "
                "%d transform errors). Roles: %s",
                name, raw_count, len(deduped), len(records) - len(deduped), with_salary, errors,
                dict(roles.most_common()),
            )

            result = LoadResult()
            if loader is not None:
                result = loader.upsert_jobs(deduped)
                loader.log_run(
                    name,
                    status="partial" if errors else "success",
                    jobs_fetched=raw_count,
                    result=result,
                    error_message=f"{errors} records failed to transform" if errors else None,
                    duration_seconds=time.perf_counter() - t0,
                    run_timestamp=started,
                )
            totals.inserted += result.inserted
            totals.updated += result.updated
        except Exception as exc:
            failed += 1
            log.error("%s: FAILED - %s", name, exc)
            if loader is not None:
                loader.log_run(
                    name,
                    status="failed",
                    error_message=str(exc),
                    duration_seconds=time.perf_counter() - t0,
                    run_timestamp=started,
                )

    log.info("Done: %d new, %d refreshed jobs; %d/%d sources failed%s",
             totals.inserted, totals.updated, failed, attempted, " (dry run)" if dry_run else "")
    return 1 if attempted and failed == attempted else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HirePulse ETL pipeline")
    parser.add_argument(
        "--sources",
        default=",".join(FETCHERS),
        help=f"comma-separated subset of: {', '.join(FETCHERS)}",
    )
    parser.add_argument("--dry-run", action="store_true", help="extract + transform only")
    parser.add_argument(
        "--reclassify",
        action="store_true",
        help="re-apply current role rules to all stored jobs (no fetching), then exit",
    )
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    if args.reclassify:
        changed, deleted = Loader(init_db(get_engine())).reclassify_roles(normalize_role)
        log.info("reclassify: %d roles changed, %d non-tech jobs removed", changed, deleted)
        return 0
    sources = [s.strip().lower() for s in args.sources.split(",") if s.strip()]
    unknown = set(sources) - FETCHERS.keys()
    if unknown:
        parser.error(f"unknown source(s): {', '.join(sorted(unknown))}")
    return run(sources, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
