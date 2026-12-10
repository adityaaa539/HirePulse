"""Cross-check every analytics query against an independent pandas re-implementation.

Loads the raw tables once, recomputes each metric in plain Python/pandas (no SQL
analytics), and compares to ``db.queries`` for several filter combinations.

    python -m scripts.verify_queries            # live DB
    python -m scripts.verify_queries --report   # also print a sample of each result

Exits non-zero on any mismatch.
"""

from __future__ import annotations

import argparse
import math
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import text

from db import queries as q
from db.database import get_engine

pd.set_option("display.width", 160)
pd.set_option("display.max_columns", 12)


@dataclass
class Raw:
    jobs: pd.DataFrame
    links: pd.DataFrame   # job_id, skill_name
    coverage: date | None
    live_cutoff: str


def load(engine) -> Raw:
    with engine.connect() as conn:
        jobs = pd.read_sql(text("SELECT * FROM jobs"), conn)
        links = pd.read_sql(text(
            "SELECT js.job_id, s.skill_name FROM job_skills js JOIN skills s USING (skill_id)"), conn)
        first = conn.execute(text(
            "SELECT MIN(run_timestamp) FROM etl_runs WHERE status IN ('success','partial')")).scalar()
    latest = jobs["last_seen_at"].max()
    cutoff = ("" if pd.isna(latest) else
              (datetime.fromisoformat(latest) - timedelta(days=q.LIVE_WINDOW_DAYS)).isoformat())
    return Raw(jobs, links, datetime.fromisoformat(first).date() if first else None, cutoff)


def scope(raw: Raw, f: q.JobFilters, start: str, end: str) -> pd.DataFrame:
    j = raw.jobs
    m = (j.posted_date >= start) & (j.posted_date <= end)
    if f.roles:
        m &= j.normalized_role.isin(f.roles)
    if f.seniorities:
        m &= j.seniority.isin(f.seniorities)
    if f.remote != "all":
        m &= j.is_remote == (1 if f.remote == "remote" else 0)
    if f.location:
        m &= j.location.fillna("").str.lower().str.contains(f.location.strip().lower(), regex=False)
    return j[m]


def usd_median(df: pd.DataFrame) -> float | None:
    s = df.loc[df.currency == q.SALARY_CURRENCY, "salary_median"].dropna()
    return None if s.empty else float(s.median())


# --------------------------------------------------------------------------- checks
class Checker:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.passed = 0

    def eq(self, label: str, got, want, tol: float = 0.051) -> None:
        def same(a, b):
            if a is None or b is None or (isinstance(a, float) and math.isnan(a)):
                return (a is None or (isinstance(a, float) and math.isnan(a))) and \
                       (b is None or (isinstance(b, float) and math.isnan(b)))
            if isinstance(a, int | float) and isinstance(b, int | float):
                return abs(a - b) <= tol
            return a == b
        if same(got, want):
            self.passed += 1
        else:
            self.failures.append(f"{label}: sql={got!r} pandas={want!r}")


def check_kpis(c: Checker, raw: Raw, f: q.JobFilters, tag: str) -> None:
    w = f.windows()
    k = q.kpi_summary(f)
    cur, prev = scope(raw, f, w["cur_start"], w["cur_end"]), scope(raw, f, w["prev_start"], w["prev_end"])
    c.eq(f"{tag} jobs", k["jobs"], len(cur))
    c.eq(f"{tag} prev_jobs", k["prev_jobs"], len(prev))
    c.eq(f"{tag} live_jobs", k["live_jobs"], int((cur.last_seen_at >= raw.live_cutoff).sum()))
    c.eq(f"{tag} median_salary", k["median_salary"], usd_median(cur))
    c.eq(f"{tag} remote_pct", k["remote_pct"], None if cur.empty else round(100 * cur.is_remote.mean(), 1))
    c.eq(f"{tag} salaried", k["salaried_jobs"],
         int(((cur.currency == q.SALARY_CURRENCY) & cur.salary_median.notna()).sum()))
    last7 = scope(raw, f, w["w7_start"], w["cur_end"])
    prior7 = scope(raw, f, w["p7_start"], w["p7_end"])
    c.eq(f"{tag} trend last7", k["trend_7d"]["last7"], len(last7))
    c.eq(f"{tag} trend prior7", k["trend_7d"]["prior7"], len(prior7))
    comparable = raw.coverage is not None and date.fromisoformat(w["prev_start"]) >= raw.coverage
    c.eq(f"{tag} comparable flag", k["period_comparable"], comparable)


def check_velocity(c: Checker, raw: Raw, f: q.JobFilters, tag: str) -> None:
    w = f.windows()
    v = q.hiring_velocity(f)
    start = date.fromisoformat(w["cur_start"]) - timedelta(days=6)
    days = pd.date_range(start, w["cur_end"], freq="D")
    counts = scope(raw, f, start.isoformat(), w["cur_end"]).groupby("posted_date").size()
    counts.index = pd.to_datetime(counts.index)
    series = counts.reindex(days, fill_value=0)
    ma = series.rolling(7, min_periods=1).mean().round(2)
    visible = series.index >= pd.Timestamp(w["cur_start"])
    c.eq(f"{tag} velocity length", len(v), int(visible.sum()))
    c.eq(f"{tag} velocity counts", v["jobs"].tolist(), series[visible].tolist())
    c.eq(f"{tag} velocity ma7", [round(x, 2) for x in v["ma7"]], ma[visible].tolist())


def check_top_skills(c: Checker, raw: Raw, f: q.JobFilters, tag: str) -> None:
    w = f.windows()
    t = q.top_skills(f, limit=10)
    cur = scope(raw, f, w["cur_start"], w["cur_end"])
    counts = raw.links[raw.links.job_id.isin(cur.job_id)].skill_name.value_counts()
    for _, row in t.iterrows():
        c.eq(f"{tag} skill {row.skill_name} jobs", int(row.jobs), int(counts.get(row.skill_name, 0)))
        c.eq(f"{tag} skill {row.skill_name} pct", row.pct_of_jobs,
             round(100 * counts[row.skill_name] / len(cur), 1))
    if not counts.empty:
        tenth = counts.iloc[min(9, len(counts) - 1)]
        c.eq(f"{tag} top-skill set", set(t.skill_name), set(counts[counts >= tenth].index))


def check_cooccurrence(c: Checker, raw: Raw, f: q.JobFilters, tag: str) -> None:
    w = f.windows()
    pairs = q.skill_cooccurrence(f, top_n=10)
    cur = scope(raw, f, w["cur_start"], w["cur_end"])
    by_job = raw.links[raw.links.job_id.isin(cur.job_id)].groupby("job_id").skill_name.apply(set)
    for _, p in pairs.head(15).iterrows():
        together = sum(1 for s in by_job if p.skill_a in s and p.skill_b in s)
        na = sum(1 for s in by_job if p.skill_a in s)
        nb = sum(1 for s in by_job if p.skill_b in s)
        c.eq(f"{tag} pair {p.skill_a}+{p.skill_b}", int(p.together), together)
        c.eq(f"{tag} jaccard {p.skill_a}+{p.skill_b}", p.jaccard,
             round(together / (na + nb - together), 3), 0.0011)
        c.eq(f"{tag} lift {p.skill_a}+{p.skill_b}", p.lift, round(together * len(cur) / (na * nb), 3), 0.0011)


def check_salary_summary(c: Checker, raw: Raw, f: q.JobFilters, tag: str) -> None:
    w = f.windows()
    s = q.salary_summary(f)
    cur = scope(raw, f, w["cur_start"], w["cur_end"])
    usd = cur[(cur.currency == q.SALARY_CURRENCY) & cur.salary_median.notna()]
    for _, row in s.iterrows():
        vals = usd[usd.normalized_role == row.role].salary_median
        c.eq(f"{tag} salary {row.role} n", int(row.jobs), len(vals))
        c.eq(f"{tag} salary {row.role} median", row["median"], float(vals.median()))


def check_skill_gap(c: Checker, raw: Raw, f: q.JobFilters, role: str, mine: list[str], tag: str) -> None:
    w = f.windows()
    res = q.skill_gap(f, mine, target_role=role)
    rf = q.JobFilters(**{**f.__dict__, "roles": (role,)})
    cur = scope(raw, rf, w["cur_start"], w["cur_end"])
    req = raw.links[raw.links.job_id.isin(cur.job_id)].groupby("job_id").skill_name.apply(set)
    have = set(mine)
    th = q.MATCH_THRESHOLD_PCT

    def fit(skills, extra=frozenset()):
        return 100 * len(skills & (have | extra)) >= th * len(skills)

    matched = {jid for jid, s in req.items() if fit(s)}
    c.eq(f"{tag} gap jobs_with_skills", res.summary["jobs_with_skills"], len(req))
    c.eq(f"{tag} gap matched", res.summary["matched_jobs"], len(matched))
    for _, row in res.roi.iterrows():
        unlocked = sum(1 for jid, s in req.items()
                       if jid not in matched and row.skill_name in s and fit(s, {row.skill_name}))
        c.eq(f"{tag} gap unlock {row.skill_name}", int(row.jobs_unlocked), unlocked)
        c.eq(f"{tag} gap demand {row.skill_name}", int(row.jobs_requiring),
             sum(1 for s in req if row.skill_name in s))
        if not pd.isna(row.salary_premium):
            sal = cur.set_index("job_id")
            sal = sal[(sal.currency == q.SALARY_CURRENCY) & sal.salary_median.notna()].salary_median
            has = sal[[jid in req.index and row.skill_name in req[jid] for jid in sal.index]]
            hasnt = sal[[not (jid in req.index and row.skill_name in req[jid]) for jid in sal.index]]
            c.eq(f"{tag} gap premium {row.skill_name}", row.salary_premium,
                 float(has.median() - hasnt.median()))
    live = {jid for jid in matched
            if cur.set_index("job_id").loc[jid, "last_seen_at"] >= raw.live_cutoff}
    c.eq(f"{tag} gap live matches", set(res.matches.job_id), live)


SCENARIOS = [
    ("all/30d", q.JobFilters(days=30)),
    ("all/7d", q.JobFilters(days=7)),
    ("all/90d", q.JobFilters(days=90)),
    ("remote-only/30d", q.JobFilters(days=30, remote="remote")),
    ("onsite/30d", q.JobFilters(days=30, remote="onsite")),
    ("ML+DS senior/30d", q.JobFilters(days=30, roles=("ML/AI Engineer", "Data Scientist"),
                                       seniorities=("Senior", "Lead/Staff"))),
    ("location=united states/30d", q.JobFilters(days=30, location="united states")),
]

GAP_SCENARIOS = [
    ("Data Engineer", ["Python", "SQL", "AWS", "Spark", "Airflow", "ETL"]),
    ("ML/AI Engineer", ["Python", "PyTorch", "Machine Learning", "LLM"]),
    ("Backend Engineer", ["Go", "PostgreSQL", "Docker", "Kubernetes"]),
    ("Frontend Engineer", []),
]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report", action="store_true", help="print sample outputs")
    args = ap.parse_args(argv)

    raw = load(get_engine())
    print(f"Loaded {len(raw.jobs):,} jobs, {len(raw.links):,} skill links; "
          f"coverage since {raw.coverage}; live cutoff {raw.live_cutoff}")
    c = Checker()
    for tag, f in SCENARIOS:
        check_kpis(c, raw, f, tag)
        check_velocity(c, raw, f, tag)
        check_top_skills(c, raw, f, tag)
        check_cooccurrence(c, raw, f, tag)
        check_salary_summary(c, raw, f, tag)
    for role, mine in GAP_SCENARIOS:
        check_skill_gap(c, raw, q.JobFilters(days=30), role, mine, f"gap[{role}]")

    if args.report:
        f = q.JobFilters(days=30)
        print("\n== KPI (30d) ==")
        for key, val in q.kpi_summary(f).items():
            print(f"  {key}: {val}")
        print("\n== Velocity (last 10 days) ==\n", q.hiring_velocity(f).tail(10).to_string(index=False))
        print("\n== Top skills ==\n", q.top_skills(f, 10).to_string(index=False))
        pairs = q.skill_cooccurrence(f, 10).head(10)
        print("\n== Co-occurrence (top pairs) ==\n", pairs.to_string(index=False))
        print("\n== Salary by role (USD) ==\n", q.salary_summary(f).to_string(index=False))
        role, mine = GAP_SCENARIOS[0]
        res = q.skill_gap(f, mine, target_role=role)
        print(f"\n== Skill gap: {role} with {mine} ==\n  {res.summary}")
        print(res.roi.head(8)[["skill_name", "jobs_unlocked", "jobs_requiring", "demand_pct",
                               "match_pct_after", "salary_premium", "roi_rank"]].to_string(index=False))
        print("\n== Learning path ==\n", q.learning_path(f, mine, role).to_string(index=False))

    print(f"\n{c.passed} checks passed, {len(c.failures)} failed")
    for msg in c.failures:
        print("  FAIL", msg)
    return 1 if c.failures else 0


if __name__ == "__main__":
    sys.exit(main())
