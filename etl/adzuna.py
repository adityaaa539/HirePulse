"""Optional Adzuna adapter (https://developer.adzuna.com/), enabled only when
``ADZUNA_APP_ID`` and ``ADZUNA_APP_KEY`` are set. Without them it is skipped,
so the free no-key pipeline keeps working.

Search shape: {"results": [{id, title, description, created, redirect_url,
company: {display_name}, location: {display_name}, salary_min, salary_max,
salary_is_predicted}]}
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from typing import Any

from etl.base import BaseFetcher
from etl.models import RawJob

API_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
COUNTRY_CURRENCY = {"us": "USD", "gb": "GBP", "ca": "CAD", "au": "AUD", "in": "INR", "de": "EUR"}


class AdzunaFetcher(BaseFetcher):
    source = "adzuna"
    pages = 4
    per_page = 50

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.app_id = os.getenv("ADZUNA_APP_ID", "").strip()
        self.app_key = os.getenv("ADZUNA_APP_KEY", "").strip()
        self.country = os.getenv("ADZUNA_COUNTRY", "us").strip().lower() or "us"

    def is_enabled(self) -> bool:
        return bool(self.app_id and self.app_key)

    def fetch_raw(self) -> Iterable[dict[str, Any]]:
        for page in range(1, self.pages + 1):
            payload = self.get_json(
                API_URL.format(country=self.country, page=page),
                params={
                    "app_id": self.app_id,
                    "app_key": self.app_key,
                    "category": "it-jobs",
                    "results_per_page": self.per_page,
                    "max_days_old": 7,
                    "content-type": "application/json",
                },
            )
            results = payload.get("results") or []
            yield from results
            if len(results) < self.per_page:
                break

    def parse(self, item: dict[str, Any]) -> RawJob | None:
        if not item.get("id") or not item.get("title"):
            return None
        title = str(item["title"]).strip()
        description = item.get("description") or ""
        predicted = str(item.get("salary_is_predicted", "0")) == "1"
        smin = None if predicted else item.get("salary_min")
        smax = None if predicted else item.get("salary_max")
        return RawJob(
            source=self.source,
            source_id=str(item["id"]),
            title=title,
            company=(item.get("company") or {}).get("display_name"),
            location=(item.get("location") or {}).get("display_name"),
            description=description,
            category=(item.get("category") or {}).get("label"),
            salary_min=smin,
            salary_max=smax,
            currency=COUNTRY_CURRENCY.get(self.country) if (smin or smax) else None,
            posted_at=item.get("created"),
            apply_url=item.get("redirect_url"),
            is_remote="remote" in f"{title} {description}".lower(),
        )
