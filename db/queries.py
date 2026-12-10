"""Analytics layer: every number on the dashboard comes from a query in this module.

Design rules
------------
* **SQL does the analytics.** Aggregations, medians, moving averages, ranks,
  period-over-period deltas and the skill-gap engine are CTE pipelines with window
  functions. Python only builds the filter clause, binds parameters and shapes results.
* **Portable SQL.** Only ANSI constructs that run on SQLite (>= 3.44) and PostgreSQL.
  Medians use ``ROW_NUMBER() / COUNT() OVER`` instead of the non-portable
  ``PERCENTILE_CONT``. The two dialect differences (date + 1 day in the recursive
  date spine, ordered string aggregation) live in ``_Dialect``.
* **Injection-safe.** User values are always bound parameters. The only string
  formatting is of fixed SQL fragments chosen by code (``{filters}``, dialect helpers).
* **Hashable inputs.** ``JobFilters`` is a frozen dataclass of tuples, so Streamlit's
  ``st.cache_data`` can key on it directly.

Salary metrics compare **USD-denominated postings only** (about 80% of salaried rows);
mixing currencies without FX conversion would make medians meaningless.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta

import pandas as pd
from sqlalchemy import Engine, bindparam, text
from sqlalchemy.engine import Connection

from db.database import get_engine

SENIORITY_ORDER: tuple[str, ...] = ("Intern", "Entry", "Mid", "Senior", "Lead/Staff")
SALARY_CURRENCY = "USD"
LIVE_WINDOW_DAYS = 3      # a listing is "live" if the pipeline saw it within N days of the latest run
MATCH_THRESHOLD_PCT = 60  # a job "matches" when you have >= 60% of the skills it asks for
MIN_SALARY_SAMPLE = 3     # salary premiums need at least this many salaried jobs on each side


# --------------------------------------------------------------------------- filters
@dataclass(frozen=True)
class JobFilters:
    """Sidebar state. Empty tuples mean "all"."""

    roles: tuple[str, ...] = ()
    seniorities: tuple[str, ...] = ()
    remote: str = "all"            # "all" | "remote" | "onsite"
    location: str | None = None    # case-insensitive substring match on location
    days: int = 30                 # size of the current window (7 / 30 / 90)
    as_of: date | None = None      # window end; defaults to today (UTC)

    def __post_init__(self) -> None:
        if self.remote not in {"all", "remote", "onsite"}:
            raise ValueError(f"remote must be all/remote/onsite, got {self.remote!r}")
        if self.days < 7:
            raise ValueError("days must be >= 7 (the 7-day trend needs a full week)")

    @property
    def end(self) -> date:
        return self.as_of or datetime.now(UTC).date()

    def windows(self) -> dict[str, str]:
        """Current window [cur_start, cur_end] and the equally long window before it."""
        end = self.end
        cur_start = end - timedelta(days=self.days - 1)
        prev_end = cur_start - timedelta(days=1)
        prev_start = prev_end - timedelta(days=self.days - 1)
        return {
            "cur_start": cur_start.isoformat(),
            "cur_end": end.isoformat(),
            "prev_start": prev_start.isoformat(),
            "prev_end": prev_end.isoformat(),
            "w7_start": (end - timedelta(days=6)).isoformat(),
            "p7_start": (end - timedelta(days=13)).isoformat(),
            "p7_end": (end - timedelta(days=7)).isoformat(),
        }


def _filter_clause(f: JobFilters, alias: str = "j") -> tuple[str, dict, list[str]]:
    """Non-date filters as an ``AND ...`` SQL fragment, its params and expanding param names."""
    parts: list[str] = []
    params: dict = {}
    expanding: list[str] = []
    if f.roles:
        parts.append(f"{alias}.normalized_role IN :f_roles")
        params["f_roles"] = list(f.roles)
        expanding.append("f_roles")
    if f.seniorities:
        parts.append(f"{alias}.seniority IN :f_seniorities")
        params["f_seniorities"] = list(f.seniorities)
        expanding.append("f_seniorities")
    if f.remote != "all":
        parts.append(f"{alias}.is_remote = :f_remote")
        params["f_remote"] = 1 if f.remote == "remote" else 0
    if f.location and f.location.strip():
        escaped = f.location.strip().lower().replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
        parts.append(f"LOWER({alias}.location) LIKE :f_location ESCAPE '\\'")
        params["f_location"] = f"%{escaped}%"
    return "".join(f"\n      AND {p}" for p in parts), params, expanding


# --------------------------------------------------------------------------- plumbing
@dataclass(frozen=True)
class _Dialect:
    name: str

    def next_day(self, col: str) -> str:
        if self.name == "postgresql":
            return f"TO_CHAR(CAST({col} AS DATE) + 1, 'YYYY-MM-DD')"
        return f"DATE({col}, '+1 day')"

    def string_agg(self, expr: str, order_by: str, sep: str = ", ") -> str:
        if self.name == "postgresql":
            return f"STRING_AGG({expr}, '{sep}' ORDER BY {order_by})"
        return f"GROUP_CONCAT({expr}, '{sep}' ORDER BY {order_by})"


def _engine(engine: Engine | None) -> Engine:
    return engine or get_engine()


def _frame(conn: Connection, sql: str, params: dict, expanding: list[str] = ()) -> pd.DataFrame:
    stmt = text(sql)
    if expanding:
        stmt = stmt.bindparams(*(bindparam(name, expanding=True) for name in expanding))
    result = conn.execute(stmt, params)
    return pd.DataFrame(result.all(), columns=list(result.keys()))


def live_cutoff(conn: Connection) -> str:
    """ISO timestamp: listings seen at/after this are considered still open.

    Anchored to the latest pipeline sighting rather than wall-clock time, so a paused
    pipeline doesn't empty the dashboard. Several sources (e.g. Himalayas) require that
    expired listings are not shown, and a listing disappears from the feeds when it closes.
    """
    latest = conn.execute(text("SELECT MAX(last_seen_at) FROM jobs")).scalar()
    if not latest:
        return ""
    cutoff = datetime.fromisoformat(latest) - timedelta(days=LIVE_WINDOW_DAYS)
    return cutoff.isoformat()


def coverage_start(conn: Connection) -> date | None:
    """First day the pipeline collected data. Windows that start earlier are incomplete:
    they only contain postings that were *still listed* when collection began, which
    understates them and inflates any growth figure computed against them."""
    first = conn.execute(
        text("SELECT MIN(run_timestamp) FROM etl_runs WHERE status IN ('success', 'partial')")
    ).scalar()
    return datetime.fromisoformat(first).date() if first else None


def _complete(window_start: str, coverage: date | None) -> bool:
    return coverage is not None and date.fromisoformat(window_start) >= coverage


def _pct_change(cur: float | None, prev: float | None) -> float | None:
    if cur is None or prev is None or pd.isna(cur) or pd.isna(prev) or prev == 0:
        return None
    return round(float(100.0 * (cur - prev) / prev), 1)


# --------------------------------------------------------------------------- metadata
def last_updated(engine: Engine | None = None) -> dict:
    """Latest pipeline run (for the sidebar 'Last Updated' stamp) + per-source status."""
    sql = """
    WITH ranked AS (
        SELECT source, run_timestamp, status, jobs_fetched, jobs_inserted, jobs_updated,
               ROW_NUMBER() OVER (PARTITION BY source ORDER BY run_timestamp DESC, run_id DESC) AS rn
        FROM etl_runs
    )
    SELECT source, run_timestamp, status, jobs_fetched, jobs_inserted, jobs_updated
    FROM ranked
    WHERE rn = 1
    ORDER BY source
    """
    with _engine(engine).connect() as conn:
        per_source = _frame(conn, sql, {})
        last_ok = conn.execute(
            text("SELECT MAX(run_timestamp) FROM etl_runs WHERE status IN ('success', 'partial')")
        ).scalar()
    return {"last_success": last_ok, "per_source": per_source}


def filter_options(engine: Engine | None = None) -> dict:
    """Values for the sidebar widgets, roles ordered by posting volume."""
    with _engine(engine).connect() as conn:
        roles = _frame(conn, """
            SELECT normalized_role AS role, COUNT(*) AS jobs
            FROM jobs GROUP BY normalized_role ORDER BY jobs DESC, role
        """, {})
        bounds = conn.execute(text("SELECT MIN(posted_date), MAX(posted_date), COUNT(*) FROM jobs")).one()
    return {
        "roles": roles["role"].tolist(),
        "seniorities": list(SENIORITY_ORDER),
        "min_date": bounds[0],
        "max_date": bounds[1],
        "total_jobs": bounds[2],
    }


def all_skills(engine: Engine | None = None) -> pd.DataFrame:
    with _engine(engine).connect() as conn:
        return _frame(conn, "SELECT skill_name, category FROM skills ORDER BY category, skill_name", {})


# --------------------------------------------------------------------------- 1. KPIs
KPI_SQL = """
WITH scoped AS (                      -- filtered jobs in the current + previous windows
    SELECT j.job_id,
           j.is_remote,
           j.last_seen_at,
           CASE WHEN j.currency = :currency THEN j.salary_median END AS usd_salary,
           CASE WHEN j.posted_date >= :cur_start THEN 'cur' ELSE 'prev' END AS period
    FROM jobs j
    WHERE j.posted_date BETWEEN :prev_start AND :cur_end{filters}
),
periods AS (                          -- guarantees both rows even when a window is empty
    SELECT 'prev' AS period, 1 AS ord UNION ALL SELECT 'cur', 2
),
volume AS (
    SELECT period,
           COUNT(*)                                                    AS jobs,
           SUM(CASE WHEN last_seen_at >= :live_cutoff THEN 1 ELSE 0 END) AS live_jobs,
           100.0 * SUM(is_remote) / COUNT(*)                           AS remote_pct,
           COUNT(usd_salary)                                           AS salaried_jobs
    FROM scoped
    GROUP BY period
),
salary_ranked AS (                    -- portable median: middle row(s) by ROW_NUMBER
    SELECT period, usd_salary,
           ROW_NUMBER() OVER (PARTITION BY period ORDER BY usd_salary) AS rn,
           COUNT(*)     OVER (PARTITION BY period)                     AS n
    FROM scoped
    WHERE usd_salary IS NOT NULL
),
salary AS (
    SELECT period, AVG(usd_salary) AS median_salary
    FROM salary_ranked
    WHERE rn IN ((n + 1) / 2, (n + 2) / 2)
    GROUP BY period
),
per_period AS (
    SELECT p.period, p.ord,
           COALESCE(v.jobs, 0)          AS jobs,
           COALESCE(v.live_jobs, 0)     AS live_jobs,
           v.remote_pct,
           COALESCE(v.salaried_jobs, 0) AS salaried_jobs,
           s.median_salary
    FROM periods p
    LEFT JOIN volume v ON v.period = p.period
    LEFT JOIN salary s ON s.period = p.period
)
SELECT period, jobs, live_jobs, remote_pct, salaried_jobs, median_salary,
       LAG(jobs)          OVER (ORDER BY ord) AS prev_jobs,
       LAG(remote_pct)    OVER (ORDER BY ord) AS prev_remote_pct,
       LAG(median_salary) OVER (ORDER BY ord) AS prev_median_salary
FROM per_period
ORDER BY ord
"""

TREND7_SQL = """
WITH last14 AS (
    SELECT CASE WHEN j.posted_date >= :w7_start THEN 'last7' ELSE 'prior7' END AS bucket
    FROM jobs j
    WHERE j.posted_date BETWEEN :p7_start AND :cur_end{filters}
)
SELECT SUM(CASE WHEN bucket = 'last7'  THEN 1 ELSE 0 END) AS last7,
       SUM(CASE WHEN bucket = 'prior7' THEN 1 ELSE 0 END) AS prior7
FROM last14
"""


def kpi_summary(f: JobFilters, engine: Engine | None = None) -> dict:
    """The four headline cards, each with a period-over-period delta.

    * ``jobs`` – postings in the window (delta vs the previous equal-length window)
    * ``live_jobs`` – of those, listings still open (seen in the latest runs)
    * ``median_salary`` – median USD salary midpoint
    * ``remote_pct`` – share of remote postings (delta in percentage points)
    * ``trend_7d`` – postings in the last 7 days vs the 7 days before
    """
    filters, fparams, expanding = _filter_clause(f)
    win = f.windows()
    with _engine(engine).connect() as conn:
        params = {**win, **fparams, "currency": SALARY_CURRENCY, "live_cutoff": live_cutoff(conn)}
        rows = _frame(conn, KPI_SQL.format(filters=filters), params, expanding)
        trend = _frame(conn, TREND7_SQL.format(filters=filters), params, expanding).iloc[0]
        coverage = coverage_start(conn)
    period_ok = _complete(win["prev_start"], coverage)
    trend_ok = _complete(win["p7_start"], coverage)

    cur = rows.set_index("period").loc["cur"]
    last7, prior7 = int(trend["last7"] or 0), int(trend["prior7"] or 0)

    def num(v):
        return None if v is None or pd.isna(v) else float(v)

    remote, prev_remote = num(cur["remote_pct"]), num(cur["prev_remote_pct"])
    remote_delta = None if remote is None or prev_remote is None else round(remote - prev_remote, 1)
    return {
        "window": win,
        "coverage_start": coverage.isoformat() if coverage else None,
        "period_comparable": period_ok,   # deltas are None until the previous window is fully covered
        "jobs": int(cur["jobs"]),
        "prev_jobs": int(cur["prev_jobs"]),
        "jobs_delta_pct": _pct_change(cur["jobs"], cur["prev_jobs"]) if period_ok else None,
        "live_jobs": int(cur["live_jobs"]),
        "median_salary": num(cur["median_salary"]),
        "prev_median_salary": num(cur["prev_median_salary"]),
        "median_salary_delta_pct": (
            _pct_change(num(cur["median_salary"]), num(cur["prev_median_salary"])) if period_ok else None
        ),
        "salaried_jobs": int(cur["salaried_jobs"]),
        "remote_pct": None if remote is None else round(remote, 1),
        "remote_pct_delta_pts": remote_delta if period_ok else None,
        "trend_7d": {
            "last7": last7,
            "prior7": prior7,
            "comparable": trend_ok,
            "delta_pct": _pct_change(last7, prior7) if trend_ok else None,
        },
    }


# --------------------------------------------------------------------------- 2. velocity
VELOCITY_SQL = """
WITH RECURSIVE spine(day) AS (        -- one row per calendar day, incl. 6 warm-up days
    SELECT CAST(:spine_start AS TEXT)
    UNION ALL
    SELECT {next_day} FROM spine WHERE day < :cur_end
),
daily AS (
    SELECT j.posted_date AS day, COUNT(*) AS jobs
    FROM jobs j
    WHERE j.posted_date BETWEEN :spine_start AND :cur_end{filters}
    GROUP BY j.posted_date
),
series AS (
    SELECT s.day,
           COALESCE(d.jobs, 0) AS jobs,
           AVG(1.0 * COALESCE(d.jobs, 0)) OVER (
               ORDER BY s.day ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
           ) AS ma7
    FROM spine s
    LEFT JOIN daily d ON d.day = s.day
)
SELECT day, jobs, ma7,
       SUM(jobs) OVER (ORDER BY day ROWS UNBOUNDED PRECEDING) AS cumulative_jobs
FROM series
WHERE day >= :cur_start
ORDER BY day
"""


def hiring_velocity(f: JobFilters, engine: Engine | None = None) -> pd.DataFrame:
    """Daily new postings with a trailing 7-day moving average.

    A recursive date spine fills days with zero postings (otherwise the moving average
    would silently skip them), and it starts 6 days early so the first visible day's
    average already covers a full week.
    """
    filters, fparams, expanding = _filter_clause(f)
    win = f.windows()
    spine_start = (date.fromisoformat(win["cur_start"]) - timedelta(days=6)).isoformat()
    eng = _engine(engine)
    sql = VELOCITY_SQL.format(filters=filters, next_day=_Dialect(eng.dialect.name).next_day("day"))
    with eng.connect() as conn:
        df = _frame(conn, sql, {**win, **fparams, "spine_start": spine_start}, expanding)
    df["day"] = pd.to_datetime(df["day"])
    df["ma7"] = df["ma7"].astype(float).round(2)
    df["cumulative_jobs"] = df["cumulative_jobs"].astype(int)
    return df


# --------------------------------------------------------------------------- 3. top skills
TOP_SKILLS_SQL = """
WITH scoped AS (
    SELECT j.job_id,
           CASE WHEN j.posted_date >= :cur_start THEN 1 ELSE 0 END AS is_cur
    FROM jobs j
    WHERE j.posted_date BETWEEN :prev_start AND :cur_end{filters}
),
totals AS (
    SELECT SUM(is_cur) AS cur_total, SUM(1 - is_cur) AS prev_total FROM scoped
),
skill_counts AS (
    SELECT js.skill_id,
           SUM(s.is_cur)     AS jobs,
           SUM(1 - s.is_cur) AS prev_jobs
    FROM scoped s
    JOIN job_skills js ON js.job_id = s.job_id
    GROUP BY js.skill_id
),
ranked AS (
    SELECT sk.skill_name, sk.category, c.jobs, c.prev_jobs,
           100.0 * c.jobs      / NULLIF(t.cur_total, 0)  AS pct_of_jobs,
           100.0 * c.prev_jobs / NULLIF(t.prev_total, 0) AS prev_pct_of_jobs,
           RANK() OVER (ORDER BY c.jobs DESC)                          AS overall_rank,
           RANK() OVER (PARTITION BY sk.category ORDER BY c.jobs DESC) AS category_rank
    FROM skill_counts c
    JOIN skills sk ON sk.skill_id = c.skill_id
    CROSS JOIN totals t
    WHERE c.jobs > 0
)
SELECT skill_name, category, jobs, pct_of_jobs,
       CASE WHEN :prev_ok = 1 THEN prev_pct_of_jobs END                    AS prev_pct_of_jobs,
       CASE WHEN :prev_ok = 1 THEN pct_of_jobs - prev_pct_of_jobs END      AS share_change_pts,
       overall_rank, category_rank
FROM ranked
WHERE overall_rank <= :limit
ORDER BY overall_rank, skill_name
"""


def top_skills(f: JobFilters, limit: int = 15, engine: Engine | None = None) -> pd.DataFrame:
    """Most requested skills as a % of *all* filtered postings in the window, with the
    share change (percentage points) vs the previous window and per-category ranks.
    Ties at the cut-off are all kept (RANK semantics). The share change is NULL until the
    previous window is fully covered by collected data (see ``coverage_start``)."""
    filters, fparams, expanding = _filter_clause(f)
    win = f.windows()
    with _engine(engine).connect() as conn:
        prev_ok = int(_complete(win["prev_start"], coverage_start(conn)))
        df = _frame(conn, TOP_SKILLS_SQL.format(filters=filters),
                    {**win, **fparams, "limit": limit, "prev_ok": prev_ok}, expanding)
    for col in ("pct_of_jobs", "prev_pct_of_jobs", "share_change_pts"):
        df[col] = df[col].astype(float).round(1)
    return df


# --------------------------------------------------------------------------- 4. co-occurrence
COOCCURRENCE_SQL = """
WITH scoped AS (
    SELECT j.job_id
    FROM jobs j
    WHERE j.posted_date BETWEEN :cur_start AND :cur_end{filters}
),
scoped_skills AS (
    SELECT js.job_id, js.skill_id
    FROM job_skills js
    JOIN scoped s ON s.job_id = js.job_id
),
skill_freq AS (
    SELECT skill_id, COUNT(*) AS n,
           ROW_NUMBER() OVER (ORDER BY COUNT(*) DESC, skill_id) AS rk
    FROM scoped_skills
    GROUP BY skill_id
),
top_set AS (
    SELECT skill_id, n FROM skill_freq WHERE rk <= :top_n
),
pairs AS (                            -- self-join: each unordered pair once per job
    SELECT a.skill_id AS a_id, b.skill_id AS b_id, COUNT(*) AS together
    FROM scoped_skills a
    JOIN scoped_skills b ON b.job_id = a.job_id AND a.skill_id < b.skill_id
    JOIN top_set ta ON ta.skill_id = a.skill_id
    JOIN top_set tb ON tb.skill_id = b.skill_id
    GROUP BY a.skill_id, b.skill_id
),
total AS (SELECT COUNT(*) AS n_jobs FROM scoped)
SELECT sa.skill_name AS skill_a,
       sb.skill_name AS skill_b,
       p.together,
       ta.n AS a_jobs,
       tb.n AS b_jobs,
       1.0 * p.together / (ta.n + tb.n - p.together)    AS jaccard,
       1.0 * p.together / ta.n                          AS pct_of_a_with_b,
       1.0 * p.together / tb.n                          AS pct_of_b_with_a,
       1.0 * p.together * t.n_jobs / (1.0 * ta.n * tb.n) AS lift
FROM pairs p
JOIN top_set ta ON ta.skill_id = p.a_id
JOIN top_set tb ON tb.skill_id = p.b_id
JOIN skills sa ON sa.skill_id = p.a_id
JOIN skills sb ON sb.skill_id = p.b_id
CROSS JOIN total t
ORDER BY p.together DESC, skill_a, skill_b
"""


def skill_cooccurrence(f: JobFilters, top_n: int = 15, engine: Engine | None = None) -> pd.DataFrame:
    """Pairs among the window's ``top_n`` skills: how often they appear in the same posting.

    * ``jaccard`` – overlap / union (symmetric, 0..1)
    * ``pct_of_a_with_b`` – P(B | A)
    * ``lift`` – > 1 means the pair co-occurs more than chance would predict
    """
    filters, fparams, expanding = _filter_clause(f)
    with _engine(engine).connect() as conn:
        df = _frame(conn, COOCCURRENCE_SQL.format(filters=filters),
                    {**f.windows(), **fparams, "top_n": top_n}, expanding)
    for col in ("jaccard", "pct_of_a_with_b", "pct_of_b_with_a", "lift"):
        df[col] = df[col].astype(float).round(3)
    return df


def cooccurrence_matrix(pairs: pd.DataFrame, value: str = "together") -> pd.DataFrame:
    """Square, symmetric skill x skill matrix (for a heatmap) from ``skill_cooccurrence``."""
    if pairs.empty:
        return pd.DataFrame()
    mirrored = pairs.rename(columns={"skill_a": "skill_b", "skill_b": "skill_a"})
    both = pd.concat([pairs, mirrored], ignore_index=True)
    order = (
        pd.concat([pairs[["skill_a", "a_jobs"]].set_axis(["skill", "n"], axis=1),
                   pairs[["skill_b", "b_jobs"]].set_axis(["skill", "n"], axis=1)])
        .drop_duplicates("skill").sort_values(["n", "skill"], ascending=[False, True])["skill"]
    )
    return both.pivot_table(index="skill_a", columns="skill_b", values=value, aggfunc="first").reindex(
        index=order, columns=order
    )


# --------------------------------------------------------------------------- salaries
SALARY_POINTS_SQL = """
SELECT j.normalized_role AS role, j.seniority, j.salary_median AS salary,
       j.raw_title, j.company, j.source
FROM jobs j
WHERE j.posted_date BETWEEN :cur_start AND :cur_end
  AND j.currency = :currency
  AND j.salary_median IS NOT NULL{filters}
"""

SALARY_SUMMARY_SQL = """
WITH salaried AS (
    SELECT j.{group_col} AS grp, j.salary_median AS salary
    FROM jobs j
    WHERE j.posted_date BETWEEN :cur_start AND :cur_end
      AND j.currency = :currency
      AND j.salary_median IS NOT NULL{filters}
),
ranked AS (
    SELECT grp, salary,
           ROW_NUMBER() OVER (PARTITION BY grp ORDER BY salary) AS rn,
           COUNT(*)     OVER (PARTITION BY grp)                 AS n
    FROM salaried
)
SELECT grp,
       MAX(n) AS jobs,
       MAX(CASE WHEN rn = (n + 3) / 4     THEN salary END) AS p25,      -- nearest-rank quartiles
       AVG(CASE WHEN rn IN ((n + 1) / 2, (n + 2) / 2) THEN salary END) AS median,
       MAX(CASE WHEN rn = (3 * n + 3) / 4 THEN salary END) AS p75,
       MIN(salary) AS min_salary,
       MAX(salary) AS max_salary
FROM ranked
GROUP BY grp
HAVING MAX(n) >= :min_n
ORDER BY median DESC
"""


def salary_points(f: JobFilters, engine: Engine | None = None) -> pd.DataFrame:
    """One row per salaried USD posting (Plotly box plots compute their own quartiles)."""
    filters, fparams, expanding = _filter_clause(f)
    with _engine(engine).connect() as conn:
        return _frame(conn, SALARY_POINTS_SQL.format(filters=filters),
                      {**f.windows(), **fparams, "currency": SALARY_CURRENCY}, expanding)


def salary_summary(f: JobFilters, by: str = "normalized_role", min_n: int = MIN_SALARY_SAMPLE,
                   engine: Engine | None = None) -> pd.DataFrame:
    """P25 / median / P75 USD salary per role or seniority (groups with < ``min_n`` dropped)."""
    if by not in {"normalized_role", "seniority"}:
        raise ValueError("by must be 'normalized_role' or 'seniority'")
    filters, fparams, expanding = _filter_clause(f)
    with _engine(engine).connect() as conn:
        df = _frame(conn, SALARY_SUMMARY_SQL.format(filters=filters, group_col=by),
                    {**f.windows(), **fparams, "currency": SALARY_CURRENCY, "min_n": min_n}, expanding)
    return df.rename(columns={"grp": "role" if by == "normalized_role" else "seniority"})


# --------------------------------------------------------------------------- 5. skill-gap ROI
# Shared CTE chain: the target role's postings, their required skills, and how many of
# those the user already has. Each job's "fit" is n_have / n_req.
_GAP_BASE = """
WITH role_jobs AS (
    SELECT j.job_id,
           CASE WHEN j.currency = :currency THEN j.salary_median END AS usd_salary
    FROM jobs j
    WHERE j.posted_date BETWEEN :cur_start AND :cur_end{filters}
),
req AS (                              -- required skills per job (jobs with none drop out here)
    SELECT js.job_id, js.skill_id
    FROM job_skills js
    JOIN role_jobs r ON r.job_id = js.job_id
),
mine AS (
    {mine_sql}
),
job_fit AS (
    SELECT r.job_id,
           COUNT(*) AS n_req,
           SUM(CASE WHEN m.skill_id IS NOT NULL THEN 1 ELSE 0 END) AS n_have
    FROM req r
    LEFT JOIN mine m ON m.skill_id = r.skill_id
    GROUP BY r.job_id
),
status AS (                           -- integer maths: no float rounding at the threshold
    SELECT job_id, n_req, n_have,
           CASE WHEN 100 * n_have >= :threshold * n_req THEN 1 ELSE 0 END AS matched
    FROM job_fit
)
"""

GAP_SUMMARY_SQL = _GAP_BASE + """
SELECT (SELECT COUNT(*) FROM role_jobs)                 AS role_jobs,
       COUNT(*)                                         AS jobs_with_skills,
       COALESCE(SUM(matched), 0)                        AS matched_jobs,
       100.0 * SUM(matched) / NULLIF(COUNT(*), 0)       AS match_pct,
       AVG(100.0 * n_have / n_req)                      AS avg_fit_pct
FROM status
"""

GAP_ROI_SQL = _GAP_BASE + """,
candidates AS (                       -- skills the role asks for that the user lacks
    SELECT DISTINCT r.skill_id
    FROM req r
    WHERE NOT EXISTS (SELECT 1 FROM mine m WHERE m.skill_id = r.skill_id)
),
demand AS (
    SELECT skill_id, COUNT(*) AS jobs_requiring FROM req GROUP BY skill_id
),
unlock AS (                           -- unmatched jobs that this one extra skill pushes over the bar
    SELECT r.skill_id, COUNT(*) AS jobs_unlocked
    FROM req r
    JOIN status st ON st.job_id = r.job_id
    JOIN candidates c ON c.skill_id = r.skill_id
    WHERE st.matched = 0
      AND 100 * (st.n_have + 1) >= :threshold * st.n_req
    GROUP BY r.skill_id
),
salary_split AS (                     -- every salaried role job, tagged with/without the skill
    SELECT c.skill_id, rj.usd_salary,
           CASE WHEN r.job_id IS NULL THEN 0 ELSE 1 END AS has_skill
    FROM candidates c
    CROSS JOIN role_jobs rj
    LEFT JOIN req r ON r.job_id = rj.job_id AND r.skill_id = c.skill_id
    WHERE rj.usd_salary IS NOT NULL
),
salary_ranked AS (
    SELECT skill_id, has_skill, usd_salary,
           ROW_NUMBER() OVER (PARTITION BY skill_id, has_skill ORDER BY usd_salary) AS rn,
           COUNT(*)     OVER (PARTITION BY skill_id, has_skill)                     AS n
    FROM salary_split
),
salary_median AS (
    SELECT skill_id, has_skill, AVG(usd_salary) AS median_salary, MAX(n) AS n
    FROM salary_ranked
    WHERE rn IN ((n + 1) / 2, (n + 2) / 2)
    GROUP BY skill_id, has_skill
),
totals AS (
    SELECT COUNT(*) AS jobs_with_skills, COALESCE(SUM(matched), 0) AS matched_jobs FROM status
),
scored AS (
    SELECT sk.skill_name, sk.category,
           COALESCE(u.jobs_unlocked, 0)                                     AS jobs_unlocked,
           d.jobs_requiring,
           100.0 * d.jobs_requiring / t.jobs_with_skills                    AS demand_pct,
           100.0 * (t.matched_jobs + COALESCE(u.jobs_unlocked, 0)) / t.jobs_with_skills
                                                                            AS match_pct_after,
           w.median_salary  AS median_salary_with,
           wo.median_salary AS median_salary_without,
           COALESCE(w.n, 0)  AS salaried_with,
           COALESCE(wo.n, 0) AS salaried_without,
           CASE WHEN w.n >= :min_n AND wo.n >= :min_n
                THEN w.median_salary - wo.median_salary END                 AS salary_premium
    FROM candidates c
    JOIN skills sk ON sk.skill_id = c.skill_id
    JOIN demand d ON d.skill_id = c.skill_id
    CROSS JOIN totals t
    LEFT JOIN unlock u ON u.skill_id = c.skill_id
    LEFT JOIN salary_median w  ON w.skill_id  = c.skill_id AND w.has_skill  = 1
    LEFT JOIN salary_median wo ON wo.skill_id = c.skill_id AND wo.has_skill = 0
)
SELECT *,
       RANK() OVER (
           ORDER BY jobs_unlocked DESC, jobs_requiring DESC, COALESCE(salary_premium, 0) DESC
       ) AS roi_rank
FROM scored
ORDER BY roi_rank, skill_name
LIMIT :limit
"""

GAP_MATCHES_SQL = _GAP_BASE + """
SELECT j.job_id, j.raw_title AS title, j.company, j.location, j.is_remote, j.seniority,
       j.posted_date, j.salary_min, j.salary_max, j.currency, j.apply_url, j.source,
       st.n_have, st.n_req,
       100.0 * st.n_have / st.n_req AS match_pct,
       (SELECT {missing_agg}
          FROM req r
          JOIN skills sk ON sk.skill_id = r.skill_id
         WHERE r.job_id = st.job_id
           AND NOT EXISTS (SELECT 1 FROM mine m WHERE m.skill_id = r.skill_id)) AS missing_skills
FROM status st
JOIN jobs j ON j.job_id = st.job_id
WHERE st.matched = 1
  AND j.last_seen_at >= :live_cutoff
ORDER BY match_pct DESC, j.posted_date DESC, j.job_id
LIMIT :limit
"""


@dataclass
class SkillGapResult:
    summary: dict
    roi: pd.DataFrame
    matches: pd.DataFrame
    unknown_skills: list[str] = field(default_factory=list)


def skill_gap(
    f: JobFilters,
    my_skills: list[str] | tuple[str, ...],
    target_role: str | None = None,
    threshold_pct: int = MATCH_THRESHOLD_PCT,
    roi_limit: int = 15,
    match_limit: int = 200,
    engine: Engine | None = None,
) -> SkillGapResult:
    """Skill-Gap ROI engine.

    For the target role's postings in the window (jobs with no detected skills are
    excluded; they can't be scored):

    * **match %** – share of postings where the user has >= ``threshold_pct`` of the skills
    * **ROI per missing skill** – ``jobs_unlocked``: postings that skill alone would push
      over the threshold; ``match_pct_after``; demand; and ``salary_premium``: median USD
      salary of the role's postings that ask for the skill minus those that don't (only
      when both sides have >= ``MIN_SALARY_SAMPLE`` salaried postings)
    * **matches** – still-open matching postings with the skills the user is missing
    """
    if not 1 <= threshold_pct <= 100:
        raise ValueError("threshold_pct must be within 1..100")
    if target_role:
        f = replace(f, roles=(target_role,))
    filters, fparams, expanding = _filter_clause(f)
    eng = _engine(engine)
    dialect = _Dialect(eng.dialect.name)

    wanted = sorted({s.strip() for s in my_skills if s and s.strip()})
    if wanted:
        mine_sql = "SELECT skill_id FROM skills WHERE skill_name IN :my_skills"
        fparams = {**fparams, "my_skills": wanted}
        expanding = [*expanding, "my_skills"]
    else:
        mine_sql = "SELECT skill_id FROM skills WHERE 1 = 0"

    fmt = {"filters": filters, "mine_sql": mine_sql,
           "missing_agg": dialect.string_agg("sk.skill_name", "sk.skill_name")}

    with eng.connect() as conn:
        known = set(conn.execute(
            text("SELECT skill_name FROM skills WHERE skill_name IN :n").bindparams(
                bindparam("n", expanding=True)), {"n": wanted or [""]}
        ).scalars())
        params = {**f.windows(), **fparams, "currency": SALARY_CURRENCY, "threshold": threshold_pct,
                  "min_n": MIN_SALARY_SAMPLE, "live_cutoff": live_cutoff(conn)}
        summary = _frame(conn, GAP_SUMMARY_SQL.format(**fmt), params, expanding).iloc[0].to_dict()
        roi = _frame(conn, GAP_ROI_SQL.format(**fmt), {**params, "limit": roi_limit}, expanding)
        matches = _frame(conn, GAP_MATCHES_SQL.format(**fmt), {**params, "limit": match_limit}, expanding)

    summary = {
        "role_jobs": int(summary["role_jobs"] or 0),
        "jobs_with_skills": int(summary["jobs_with_skills"] or 0),
        "matched_jobs": int(summary["matched_jobs"] or 0),
        "match_pct": None if pd.isna(summary["match_pct"]) else round(float(summary["match_pct"]), 1),
        "avg_fit_pct": None if pd.isna(summary["avg_fit_pct"]) else round(float(summary["avg_fit_pct"]), 1),
        "threshold_pct": threshold_pct,
        "target_role": target_role,
    }
    for col in ("demand_pct", "match_pct_after"):
        roi[col] = roi[col].astype(float).round(1)
    matches["match_pct"] = matches["match_pct"].astype(float).round(1)
    matches["is_remote"] = matches["is_remote"].astype(bool)
    return SkillGapResult(summary=summary, roi=roi, matches=matches,
                          unknown_skills=sorted(set(wanted) - known))


def learning_path(
    f: JobFilters,
    my_skills: list[str] | tuple[str, ...],
    target_role: str | None = None,
    steps: int = 5,
    threshold_pct: int = MATCH_THRESHOLD_PCT,
    engine: Engine | None = None,
) -> pd.DataFrame:
    """Greedy learning plan: repeatedly add the top-ROI missing skill and re-score.

    A single skill rarely clears the threshold for jobs that ask for many skills, so
    one-step "jobs unlocked" undersells broad skills. Re-running the ROI engine after
    each pick shows the cumulative effect (match % after 1, 2, 3 ... skills).
    """
    have = list(dict.fromkeys(s for s in my_skills if s))
    rows = []
    for step in range(1, steps + 1):
        res = skill_gap(f, have, target_role, threshold_pct, roi_limit=1, match_limit=1, engine=engine)
        if res.roi.empty:
            break
        pick = res.roi.iloc[0]
        have.append(pick["skill_name"])
        after = skill_gap(f, have, target_role, threshold_pct, roi_limit=1, match_limit=1, engine=engine)
        rows.append({
            "step": step,
            "skill_name": pick["skill_name"],
            "category": pick["category"],
            "match_pct_before": res.summary["match_pct"],
            "match_pct_after": after.summary["match_pct"],
            "matched_jobs_after": after.summary["matched_jobs"],
        })
    return pd.DataFrame(rows, columns=["step", "skill_name", "category", "match_pct_before",
                                       "match_pct_after", "matched_jobs_after"])
