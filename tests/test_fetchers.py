"""Adapter parsing tests. Payloads mirror the documented API shapes; no network is used."""

from __future__ import annotations

import pytest

from etl.adzuna import AdzunaFetcher
from etl.base import FetchError
from etl.remoteok import RemoteOKFetcher
from etl.remotive import RemotiveFetcher

REMOTIVE_PAYLOAD = {
    "job-count": 2,
    "jobs": [
        {
            "id": 1923847,
            "url": "https://remotive.com/remote-jobs/software-dev/senior-data-engineer-1923847",
            "title": "Senior Data Engineer",
            "company_name": "Acme",
            "category": "Data",
            "tags": ["python", "spark", "aws"],
            "job_type": "full_time",
            "publication_date": "2026-12-08T10:23:26",
            "candidate_required_location": "USA",
            "salary": "$140k - $170k",
            "description": "<p>Build pipelines with <b>Spark</b> and Airflow.</p>",
        },
        {"id": None, "title": "broken"},
    ],
}

REMOTEOK_PAYLOAD = [
    {"last_updated": 1765300000, "legal": "API Terms of Service ..."},
    {
        "slug": "remote-backend-engineer-globex-1100001",
        "id": "1100001",
        "epoch": 1765200000,
        "date": "2025-12-08T13:20:00+00:00",
        "company": "Globex",
        "position": "Backend Engineer",
        "tags": ["golang", "postgres"],
        "description": "We use Go and PostgreSQL.",
        "location": "Worldwide",
        "salary_min": 120000,
        "salary_max": 0,
        "apply_url": "https://remoteok.com/remote-jobs/1100001",
        "url": "https://remoteok.com/remote-jobs/1100001",
    },
]


class FakeResponse:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"{self.status_code}")

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, payload, status=200):
        self.payload, self.status = payload, status
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        return FakeResponse(self.payload, self.status)


def test_remotive_fetch_and_parse():
    jobs, raw_count = RemotiveFetcher(session=FakeSession(REMOTIVE_PAYLOAD)).fetch()
    assert raw_count == 2 and len(jobs) == 1  # invalid item skipped
    job = jobs[0]
    assert job.job_id == "remotive:1923847"
    assert job.salary_text == "$140k - $170k"
    assert job.tags == ["python", "spark", "aws"]
    assert job.category == "Data"
    assert job.apply_url.startswith("https://remotive.com/")


def test_remoteok_skips_legal_row_and_handles_zero_salary():
    jobs, raw_count = RemoteOKFetcher(session=FakeSession(REMOTEOK_PAYLOAD)).fetch()
    assert raw_count == 2 and len(jobs) == 1
    job = jobs[0]
    assert job.job_id == "remoteok:1100001"
    assert (job.salary_min, job.salary_max, job.currency) == (120000.0, None, "USD")
    assert job.posted_at == "2025-12-08T13:20:00+00:00"


@pytest.mark.parametrize(
    ("fetcher_cls", "bad_payload"),
    [(RemotiveFetcher, ["not", "a", "dict"]), (RemoteOKFetcher, {"not": "a list"})],
)
def test_unexpected_payload_shape_raises(fetcher_cls, bad_payload):
    with pytest.raises(FetchError):
        fetcher_cls(session=FakeSession(bad_payload)).fetch()


def test_http_error_raises_fetch_error():
    with pytest.raises(FetchError):
        RemotiveFetcher(session=FakeSession({}, status=503)).fetch()


def test_adzuna_disabled_without_credentials(monkeypatch):
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY", raising=False)
    assert AdzunaFetcher(session=FakeSession({})).is_enabled() is False


def test_adzuna_parse_ignores_predicted_salary(monkeypatch):
    monkeypatch.setenv("ADZUNA_APP_ID", "x")
    monkeypatch.setenv("ADZUNA_APP_KEY", "y")
    f = AdzunaFetcher(session=FakeSession({}))
    assert f.is_enabled()
    job = f.parse({
        "id": 7, "title": "Data Engineer (Remote)", "description": "Python",
        "company": {"display_name": "Initech"}, "location": {"display_name": "Austin, TX"},
        "salary_min": 100000, "salary_max": 120000, "salary_is_predicted": "1",
        "created": "2026-12-01T00:00:00Z", "redirect_url": "https://adzuna.com/x",
    })
    assert job.job_id == "adzuna:7" and job.salary_min is None and job.is_remote
