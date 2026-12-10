"""Remotive adapter (https://remotive.com/api/remote-jobs, no key required).

Remotive asks API consumers to call at most a few times per day and to link back
to the original posting; one unfiltered call per daily run respects both.
Response shape: {"job-count": N, "jobs": [{id, url, title, company_name, category,
tags, job_type, publication_date, candidate_required_location, salary, description}]}
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from etl.base import BaseFetcher, FetchError
from etl.models import RawJob

API_URL = "https://remotive.com/api/remote-jobs"


class RemotiveFetcher(BaseFetcher):
    source = "remotive"

    def fetch_raw(self) -> Iterable[dict[str, Any]]:
        payload = self.get_json(API_URL)
        if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
            raise FetchError("remotive: unexpected payload shape (missing 'jobs' list)")
        return payload["jobs"]

    def parse(self, item: dict[str, Any]) -> RawJob | None:
        if not item.get("id") or not item.get("title"):
            return None
        return RawJob(
            source=self.source,
            source_id=str(item["id"]),
            title=str(item["title"]).strip(),
            company=(item.get("company_name") or "").strip() or None,
            location=(item.get("candidate_required_location") or "").strip() or None,
            description=item.get("description") or "",
            tags=[str(t) for t in item.get("tags") or []],
            category=item.get("category"),
            salary_text=(item.get("salary") or "").strip() or None,
            posted_at=item.get("publication_date"),
            apply_url=item.get("url"),
            is_remote=True,
        )
