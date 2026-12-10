"""Adapter parsing tests. Payloads mirror the documented API shapes; no network is used."""

from __future__ import annotations

import pytest

from etl.adzuna import AdzunaFetcher
from etl.arbeitnow import ArbeitnowFetcher
from etl.base import FetchError
from etl.himalayas import HimalayasFetcher
from etl.jobicy import JobicyFetcher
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
    """Returns ``payload`` for every call, or successive items of ``pages`` (last one repeats)."""

    def __init__(self, payload=None, status=200, pages=None):
        self.pages = list(pages) if pages is not None else [payload]
        self.status = status
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        payload = self.pages[min(len(self.calls) - 1, len(self.pages) - 1)]
        return FakeResponse(payload, self.status)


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


# ------------------------------------------------------------------ jobicy


def _jobicy_job(i, **kw):
    job = {
        "id": i, "url": f"https://jobicy.com/jobs/{i}-x", "jobTitle": "Senior Backend Engineer",
        "companyName": "Initech", "jobIndustry": ["Software Engineering"], "jobGeo": "USA",
        "jobLevel": "Senior", "jobDescription": "<p>Go and Kafka</p>", "pubDate": "2026-12-09T12:51:40+00:00",
        "salaryMin": 120000, "salaryMax": 140000, "salaryCurrency": "USD", "salaryPeriod": "yearly",
    }
    job.update(kw)
    return job


def test_jobicy_follows_cursor_until_has_more_false():
    pages = [
        {"jobs": [_jobicy_job(1), _jobicy_job(2)], "hasMore": True, "nextCursor": "abc"},
        {"jobs": [_jobicy_job(3)], "hasMore": False, "nextCursor": None},
    ]
    fetcher = JobicyFetcher(session=FakeSession(pages=pages))
    fetcher.request_delay = 0
    jobs, raw_count = fetcher.fetch()
    assert raw_count == 3 and [j.job_id for j in jobs] == ["jobicy:1", "jobicy:2", "jobicy:3"]
    calls = fetcher.session.calls
    assert "cursor" not in calls[0][1] and calls[1][1]["cursor"] == "abc"
    assert "engineering" in calls[0][1]["industry"]


def test_jobicy_parse_salary_period_and_level():
    job = JobicyFetcher(session=FakeSession({})).parse(
        _jobicy_job(9, salaryMin=50, salaryMax=60, salaryPeriod="hourly", jobLevel="Entry-Level, Junior")
    )
    assert (job.salary_min, job.salary_period, job.seniority_hint) == (50, "hourly", "Entry-Level, Junior")
    assert job.category == "Software Engineering"


# --------------------------------------------------------------- himalayas


def _him_job(slug, **kw):
    job = {
        "title": "Senior Back-end Developer", "companyName": "lemon.io",
        "guid": f"https://himalayas.app/companies/lemon-io/jobs/{slug}",
        "applicationLink": f"https://himalayas.app/companies/lemon-io/jobs/{slug}",
        "minSalary": None, "maxSalary": None, "salaryPeriod": "annual", "currency": "USD",
        "seniority": ["Senior"], "locationRestrictions": ["Spain", "Portugal", "Italy", "France"],
        "categories": ["Backend-Engineering"], "parentCategories": ["Developer"],
        "description": "<p>Python, Django</p>", "pubDate": 1795719509,
    }
    job.update(kw)
    return job


def test_himalayas_dedupes_on_guid_and_stops_on_empty_page():
    page = {"jobs": [_him_job("a"), _him_job("b")]}
    fetcher = HimalayasFetcher(session=FakeSession(pages=[page, {"jobs": []}]))
    fetcher.request_delay = 0
    jobs, raw_count = fetcher.fetch()
    # every query sees the same two guids; only the first occurrences are kept
    assert raw_count == 2 and {j.job_id for j in jobs} == {"himalayas:lemon-io/a", "himalayas:lemon-io/b"}
    first_call = fetcher.session.calls[0][1]
    assert first_call["sort"] == "recent" and first_call["ai_training"] == "hide"


def test_himalayas_parse_fields():
    job = HimalayasFetcher(session=FakeSession({})).parse(
        _him_job("x", minSalary=83200, maxSalary=124000, currency="CAD")
    )
    assert job.location == "Spain, Portugal, Italy +1"
    assert (job.salary_min, job.currency, job.seniority_hint) == (83200, "CAD", "Senior")
    assert job.tags == ["Backend Engineering"]


# --------------------------------------------------------------- arbeitnow


def _arbeit_job(slug, **kw):
    job = {
        "slug": slug, "company_name": "virtual7 GmbH", "title": "Senior DevSecOps Engineer (m/w/d)",
        "description": "<p>Kubernetes, Terraform</p>", "remote": False,
        "url": f"https://www.arbeitnow.com/jobs/{slug}", "tags": ["IT"],
        "job_types": ["Full Time", "Experienced"], "location": "Karlsruhe", "created_at": 1796853095,
    }
    job.update(kw)
    return job


def test_arbeitnow_paginates_until_no_next_link():
    pages = [
        {"data": [_arbeit_job("a")], "links": {"next": "https://...?page=2"}},
        {"data": [_arbeit_job("b")], "links": {"next": None}},
    ]
    fetcher = ArbeitnowFetcher(session=FakeSession(pages=pages))
    fetcher.request_delay = 0
    jobs, raw_count = fetcher.fetch()
    assert raw_count == 2 and len(fetcher.session.calls) == 2
    assert jobs[0].is_remote is False and jobs[0].seniority_hint == "experienced"


def test_arbeitnow_level_hint_priority():
    job = ArbeitnowFetcher(session=FakeSession({})).parse(
        _arbeit_job("c", job_types=["Working student (werkstudent)", "Full time"], remote=True)
    )
    assert job.seniority_hint == "werkstudent" and job.is_remote is True
