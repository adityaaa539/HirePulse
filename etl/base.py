"""Source adapter contract + shared HTTP session.

Adding a new job board = subclass ``BaseFetcher``, implement ``fetch_raw`` (HTTP)
and ``parse`` (one payload item -> ``RawJob``), and register it in
``etl/run_pipeline.py``. ``parse`` is pure, so it is unit-tested without network.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Iterable
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from etl.models import RawJob

log = logging.getLogger(__name__)

USER_AGENT = "HirePulse-ETL/0.2 (open-source job-market research)"
DEFAULT_TIMEOUT = 30  # seconds


def build_session() -> requests.Session:
    """Session with polite retries (429/5xx, exponential backoff) and a stable User-Agent."""
    retry = Retry(
        total=3,
        backoff_factor=2,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
        respect_retry_after_header=True,
    )
    session = requests.Session()
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return session


class FetchError(RuntimeError):
    """Raised when a source cannot be fetched or returns an unusable payload."""


class BaseFetcher(ABC):
    #: short, stable identifier; becomes the prefix of job_id and etl_runs.source
    source: str = ""
    #: seconds to wait between paginated requests (politeness for multi-page sources)
    request_delay: float = 0.0

    def __init__(self, session: requests.Session | None = None, timeout: int = DEFAULT_TIMEOUT):
        self.session = session or build_session()
        self.timeout = timeout

    # -- to implement -----------------------------------------------------------
    @abstractmethod
    def fetch_raw(self) -> Iterable[dict[str, Any]]:
        """Call the API and yield raw job dicts."""

    @abstractmethod
    def parse(self, item: dict[str, Any]) -> RawJob | None:
        """Map one raw item to a RawJob; return None to skip non-job/invalid items."""

    # -- shared -----------------------------------------------------------------
    def is_enabled(self) -> bool:
        """Adapters needing credentials override this to opt out gracefully."""
        return True

    def pause(self) -> None:
        if self.request_delay > 0:
            time.sleep(self.request_delay)

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise FetchError(f"{self.source}: request to {url} failed: {exc}") from exc

    def fetch(self) -> tuple[list[RawJob], int]:
        """Fetch and parse. Returns (jobs, raw_item_count). Bad items are skipped, not fatal."""
        jobs: list[RawJob] = []
        raw_count = 0
        for item in self.fetch_raw():
            raw_count += 1
            try:
                job = self.parse(item)
            except (KeyError, TypeError, ValueError) as exc:
                log.warning("%s: skipping unparseable item: %s", self.source, exc)
                continue
            if job is not None:
                jobs.append(job)
        log.info("%s: fetched %d raw items -> %d jobs", self.source, raw_count, len(jobs))
        return jobs, raw_count
