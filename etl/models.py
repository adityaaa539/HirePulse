"""Data contracts passed between ETL stages.

Fetchers emit ``RawJob`` (source-shaped, minimally touched); the cleaner turns
each into a ``JobRecord`` (schema-shaped, ready for the loader).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass(slots=True)
class RawJob:
    source: str
    source_id: str
    title: str
    company: str | None = None
    location: str | None = None
    description: str = ""               # may contain HTML
    tags: list[str] = field(default_factory=list)
    category: str | None = None         # source-provided category, used as a tech hint
    salary_text: str | None = None      # free-text salary, e.g. "$120k - $150k"
    salary_min: float | None = None     # numeric salary if the source provides it
    salary_max: float | None = None
    salary_period: str | None = "annual"  # annual | monthly | weekly | daily | hourly
    currency: str | None = None
    seniority_hint: str | None = None   # source-provided level, e.g. "Senior", "Entry-Level"
    posted_at: str | int | float | None = None  # ISO string or epoch seconds
    apply_url: str | None = None
    is_remote: bool = True

    @property
    def job_id(self) -> str:
        return f"{self.source}:{self.source_id}"


@dataclass(slots=True)
class JobRecord:
    job_id: str
    source: str
    raw_title: str
    normalized_role: str
    seniority: str
    company: str | None
    location: str | None
    is_remote: bool
    salary_min: float | None
    salary_max: float | None
    salary_median: float | None
    currency: str | None
    posted_date: date
    apply_url: str | None
    skills: set[str] = field(default_factory=set)
