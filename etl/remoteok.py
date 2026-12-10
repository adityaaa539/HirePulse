"""RemoteOK adapter (https://remoteok.com/api, no key required).

The first array element is a legal/metadata notice, not a job. RemoteOK's terms
require attribution and a link back to the posting (shown in the dashboard).
Job shape: {id, slug, epoch, date, company, position, tags, description,
location, salary_min, salary_max, apply_url, url}. Salaries are annual USD; 0 = unknown.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from etl.base import BaseFetcher, FetchError
from etl.models import RawJob

API_URL = "https://remoteok.com/api"


def _positive(value: Any) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


class RemoteOKFetcher(BaseFetcher):
    source = "remoteok"

    def fetch_raw(self) -> Iterable[dict[str, Any]]:
        payload = self.get_json(API_URL)
        if not isinstance(payload, list):
            raise FetchError("remoteok: unexpected payload shape (expected a list)")
        return [item for item in payload if isinstance(item, dict)]

    def parse(self, item: dict[str, Any]) -> RawJob | None:
        if "legal" in item or not item.get("id") or not item.get("position"):
            return None  # metadata row / incomplete item
        smin, smax = _positive(item.get("salary_min")), _positive(item.get("salary_max"))
        return RawJob(
            source=self.source,
            source_id=str(item["id"]),
            title=str(item["position"]).strip(),
            company=(item.get("company") or "").strip() or None,
            location=(item.get("location") or "").strip() or None,
            description=item.get("description") or "",
            tags=[str(t) for t in item.get("tags") or []],
            salary_min=smin,
            salary_max=smax,
            currency="USD" if (smin or smax) else None,
            posted_at=item.get("date") or item.get("epoch"),
            apply_url=item.get("apply_url") or item.get("url"),
            is_remote=True,
        )
