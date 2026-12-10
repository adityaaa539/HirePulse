"""Himalayas adapter (https://himalayas.app/api, no key required).

Uses the search endpoint (20 results/page, ``page`` param) with a few tech
queries sorted by recency, de-duplicated on ``guid``. AI-training gig listings are
excluded. Terms: use ``applicationLink`` unchanged for Apply buttons, credit
Himalayas, show jobs only in apps you operate, and drop expired jobs (the
dashboard only lists recently-seen jobs). Keyless requests have lower rate limits,
hence a 1s delay between pages.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from etl.base import BaseFetcher, FetchError
from etl.models import RawJob

SEARCH_URL = "https://himalayas.app/jobs/api/search"
QUERIES = ("software engineer", "developer", "data", "machine learning", "devops")


class HimalayasFetcher(BaseFetcher):
    source = "himalayas"
    request_delay = 1.0
    pages_per_query = 5

    def fetch_raw(self) -> Iterator[dict[str, Any]]:
        seen: set[str] = set()
        first = True
        for query in QUERIES:
            for page in range(1, self.pages_per_query + 1):
                if not first:
                    self.pause()
                first = False
                payload = self.get_json(
                    SEARCH_URL,
                    params={"q": query, "sort": "recent", "page": page, "ai_training": "hide"},
                )
                if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                    raise FetchError("himalayas: unexpected payload shape (missing 'jobs' list)")
                jobs = payload["jobs"]
                if not jobs:
                    break
                for job in jobs:
                    guid = job.get("guid")
                    if guid and guid not in seen:
                        seen.add(guid)
                        yield job

    def parse(self, item: dict[str, Any]) -> RawJob | None:
        guid, title = item.get("guid"), item.get("title")
        if not guid or not title:
            return None
        # guid is the job URL: .../companies/<company>/jobs/<slug> -> "<company>/<slug>"
        source_id = guid.rstrip("/").split("/companies/")[-1].replace("/jobs/", "/")
        locations = item.get("locationRestrictions") or []
        location = ", ".join(locations[:3]) + (f" +{len(locations) - 3}" if len(locations) > 3 else "")
        seniority = item.get("seniority") or []
        return RawJob(
            source=self.source,
            source_id=source_id,
            title=str(title).strip(),
            company=(item.get("companyName") or "").strip() or None,
            location=location or None,
            description=item.get("description") or item.get("excerpt") or "",
            tags=[str(c).replace("-", " ") for c in item.get("categories") or []],
            category=", ".join(item.get("parentCategories") or []) or None,
            salary_min=item.get("minSalary"),
            salary_max=item.get("maxSalary"),
            salary_period=item.get("salaryPeriod") or "annual",
            currency=item.get("currency"),
            seniority_hint=seniority[0] if seniority else None,
            posted_at=item.get("pubDate"),
            apply_url=item.get("applicationLink") or guid,
            is_remote=True,
        )
