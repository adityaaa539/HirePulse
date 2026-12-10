"""Arbeitnow adapter (https://www.arbeitnow.com/api/job-board-api, no key required).

Europe-focused (mostly Germany) and, unlike the other sources, includes on-site
jobs, which makes the dashboard's Remote/Location filter and Remote % KPI meaningful.
300 jobs/page; no salary data. Terms: free for non-commercial use ("please do
not abuse"), link back to the listing.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from etl.base import BaseFetcher, FetchError
from etl.models import RawJob

API_URL = "https://www.arbeitnow.com/api/job-board-api"

#: job_types values that carry a seniority signal (first match wins in the cleaner)
_LEVEL_HINTS = (
    "intern", "praktikum", "werkstudent", "working student", "entry", "berufseinstieg",
    "senior executive", "senior manager", "executive", "manager", "mid-senior", "senior",
    "experienced", "berufserfahren", "mid",
)


class ArbeitnowFetcher(BaseFetcher):
    source = "arbeitnow"
    request_delay = 1.0
    max_pages = 3

    def fetch_raw(self) -> Iterator[dict[str, Any]]:
        for page in range(1, self.max_pages + 1):
            if page > 1:
                self.pause()
            payload = self.get_json(API_URL, params={"page": page})
            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                raise FetchError("arbeitnow: unexpected payload shape (missing 'data' list)")
            yield from payload["data"]
            if not (payload.get("links") or {}).get("next"):
                break

    def parse(self, item: dict[str, Any]) -> RawJob | None:
        if not item.get("slug") or not item.get("title"):
            return None
        job_types = [str(t).lower() for t in item.get("job_types") or []]
        hint = next((h for h in _LEVEL_HINTS for t in job_types if h in t), None)
        return RawJob(
            source=self.source,
            source_id=str(item["slug"]),
            title=str(item["title"]).strip(),
            company=(item.get("company_name") or "").strip() or None,
            location=(item.get("location") or "").strip() or None,
            description=item.get("description") or "",
            tags=[str(t) for t in item.get("tags") or []],
            seniority_hint=hint,
            posted_at=item.get("created_at"),
            apply_url=item.get("url"),
            is_remote=bool(item.get("remote")),
        )
