"""Jobicy adapter (https://jobicy.com/api/jobs, no key required; docs: https://jobi.cy/apidocs).

Returns remote listings from the last 7 days, up to 100 per page with cursor
pagination. Terms: credit Jobicy and keep the listing URL for Apply buttons.
Rate limit is generous (30 req/s); one pass per day is well within fair use.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from etl.base import BaseFetcher, FetchError
from etl.models import RawJob

API_URL = "https://jobicy.com/api/jobs"
#: Software Engineering, Data Science & Analytics, DevOps & Infrastructure ("admin"),
#: Cybersecurity, QA & Testing. Slugs from https://jobicy.com/api/jobs?get=industries
TECH_INDUSTRIES = "engineering,data-science,admin,cybersecurity,qa-testing"


class JobicyFetcher(BaseFetcher):
    source = "jobicy"
    request_delay = 1.0
    max_pages = 10
    page_size = 100

    def fetch_raw(self) -> Iterator[dict[str, Any]]:
        params: dict[str, Any] = {"count": self.page_size, "industry": TECH_INDUSTRIES}
        for page in range(self.max_pages):
            if page:
                self.pause()
            payload = self.get_json(API_URL, params=params)
            if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                raise FetchError("jobicy: unexpected payload shape (missing 'jobs' list)")
            yield from payload["jobs"]
            cursor = payload.get("nextCursor")
            if not payload.get("hasMore") or not cursor:
                break
            params = {**params, "cursor": cursor}

    def parse(self, item: dict[str, Any]) -> RawJob | None:
        if not item.get("id") or not item.get("jobTitle"):
            return None
        industries = item.get("jobIndustry") or []
        return RawJob(
            source=self.source,
            source_id=str(item["id"]),
            title=str(item["jobTitle"]).strip(),
            company=(item.get("companyName") or "").strip() or None,
            location=(item.get("jobGeo") or "").strip() or None,
            description=item.get("jobDescription") or item.get("jobExcerpt") or "",
            category=industries[0] if industries else None,
            salary_min=item.get("salaryMin"),
            salary_max=item.get("salaryMax"),
            salary_period=item.get("salaryPeriod") or "annual",
            currency=item.get("salaryCurrency"),
            seniority_hint=item.get("jobLevel"),
            posted_at=item.get("pubDate"),
            apply_url=item.get("url"),
            is_remote=True,
        )
