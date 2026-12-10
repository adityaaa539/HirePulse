from __future__ import annotations

from datetime import date

import pytest

from etl.cleaner import (
    ROLE_BUCKETS,
    build_record,
    extract_seniority,
    normalize_location,
    normalize_role,
    parse_posted_date,
    strip_html,
)
from etl.models import RawJob


@pytest.mark.parametrize(
    ("title", "role"),
    [
        ("Senior Data Scientist", "Data Scientist"),
        ("Data Science Lead (NLP)", "Data Scientist"),
        ("Sr. Data Engineer - Snowflake/dbt", "Data Engineer"),
        ("Analytics Engineer", "Data Engineer"),
        ("Machine Learning Engineer", "ML/AI Engineer"),
        ("ML Engineer, Recommendations", "ML/AI Engineer"),
        ("AI Engineer (LLM / RAG)", "ML/AI Engineer"),
        ("MLOps Engineer", "ML/AI Engineer"),
        ("Senior Backend Engineer (Go)", "Backend Engineer"),
        ("Python Developer", "Backend Engineer"),
        ("Back-End Developer", "Backend Engineer"),
        ("Frontend Engineer - React", "Frontend Engineer"),
        ("Front End Developer", "Frontend Engineer"),
        ("Full Stack Engineer (React/Node)", "Full-Stack Engineer"),
        ("Fullstack Developer", "Full-Stack Engineer"),
        ("Senior DevOps Engineer", "DevOps/Cloud"),
        ("Site Reliability Engineer", "DevOps/Cloud"),
        ("Platform Engineer, Kubernetes", "DevOps/Cloud"),
        ("Cloud Engineer (AWS)", "DevOps/Cloud"),
        ("iOS Engineer", "Mobile Engineer"),
        ("React Native Developer", "Mobile Engineer"),
        ("QA Automation Engineer", "QA/Test Engineer"),
        ("Application Security Engineer", "Security Engineer"),
        ("Data Analyst", "Data Analyst"),
        ("Marketing Data Analyst", "Data Analyst"),
        ("Software Engineer", "Software Engineer"),
        ("Senior Software Engineer, Backend", "Backend Engineer"),
        ("Engineering Manager", "Other Tech"),
        ("Solutions Architect", "Other Tech"),
        # regressions found in live RemoteOK/Remotive data
        ("Senior AI/ML Engineer", "ML/AI Engineer"),
        ("ML Platform Engineer", "ML/AI Engineer"),
        ("Senior Security Engineer AI and Cloud", "Security Engineer"),
        ("QA Lead, AI Quality Engineering", "QA/Test Engineer"),
        ("Sr. Product Manager - AI Builder", "Other Tech"),
        ("Senior Program Manager, Enterprise Technology & AI", "Other Tech"),
        ("Senior Staff Technical Program Manager, Observability", "Other Tech"),
        ("Strategic Solutions Engineer, East", "Other Tech"),
        ("Developer Relations", "Other Tech"),
        ("Tier III Service Desk Engineer", "Other Tech"),
        ("Mainframe Systems Programmer - IMS Physical", "Software Engineer"),
        ("Engineering Manager – Backend", "Backend Engineer"),
        ("Staff Engineer", "Software Engineer"),
        ("Principal Engineer, Enterprise Scalability", "Software Engineer"),
        ("Senior/Staff Engineer - Agent Shield", "Software Engineer"),
        ("Senior Engineer I", "Software Engineer"),
        ("Software Development Engineer III, MuleSoft", "Software Engineer"),
        ("Director, Software Dev Engineer", "Software Engineer"),
        ("Senior Web Engineer", "Frontend Engineer"),
        ("AI Engineering, Growth", "ML/AI Engineer"),
        ("AI Engineering Team Lead", "ML/AI Engineer"),
        ("Data & AI Engineer", "ML/AI Engineer"),
        ("Developer Relations Engineer", "Other Tech"),
        ("Technical Writer", "Other Tech"),
    ],
)
def test_normalize_role(title, role):
    assert normalize_role(title) == role
    assert role in ROLE_BUCKETS


@pytest.mark.parametrize(
    "title",
    ["Customer Support Specialist", "Account Executive", "Content Writer", "Technical Recruiter",
     "Marketing Manager", "Virtual Assistant", "SEO Specialist", "Senior Sales Analyst",
     "Customer Success Manager", "Associate Attorney", "Telugu Localization Translator",
     "Project Manager, Curriculum Adoption", "GTM Program Manager, Pricing & Product Changes",
     "Implementation Specialist", "Mechanical Engineer", "AI Trainers Network - Polish",
     "Entry-Level AI Data Rater - Swedish (Poland)", "Data Input & Records Specialist",
     "Freelance Content Manager Webseiten - B2B-IT & SaaS"],
)
def test_non_tech_titles_are_dropped(title):
    assert normalize_role(title) is None


def test_tech_category_rescues_ambiguous_title():
    assert normalize_role("Wizard of Pipelines") is None
    assert normalize_role("Wizard of Pipelines", category="Software Development") == "Other Tech"


@pytest.mark.parametrize(
    ("title", "description", "level"),
    [
        ("Software Engineering Intern", "", "Intern"),
        ("Summer Internship - Data", "", "Intern"),
        ("Junior Frontend Developer", "", "Entry"),
        ("Software Engineer I", "", "Entry"),
        ("Software Engineer II", "", "Mid"),
        ("Senior Data Engineer", "", "Senior"),
        ("Sr. Backend Engineer", "", "Senior"),
        ("Software Engineer III", "", "Senior"),
        ("Staff Engineer", "", "Lead/Staff"),
        ("Principal ML Engineer", "", "Lead/Staff"),
        ("Tech Lead, Payments", "", "Lead/Staff"),
        ("Head of Data", "", "Lead/Staff"),
        ("Internal Tools Engineer", "", "Mid"),  # 'internal' is not 'intern'
        ("Senior Product Manager", "", "Senior"),
        ("Engineering Manager - Backend", "", "Lead/Staff"),
        ("Senior Engineering Manager", "", "Lead/Staff"),
        ("Solutions Architect", "", "Lead/Staff"),
        ("Tier III Service Desk Engineer", "", "Mid"),
        ("Technical Support Expert 2", "", "Mid"),
        ("Backend Engineer", "You have 6+ years of professional experience", "Senior"),
        ("Backend Engineer", "Requires 3-5 years of experience with Go", "Mid"),
        ("Backend Engineer", "1+ year experience in Python", "Entry"),
        ("Backend Engineer", "No mention of tenure", "Mid"),
    ],
)
def test_extract_seniority(title, description, level):
    assert extract_seniority(title, description) == level


def test_fix_mojibake():
    from etl.cleaner import clean_text

    assert clean_text("Engineering Manager \u00e2\u0080\u0093 Backend") == "Engineering Manager \u2013 Backend"
    assert clean_text("Caf\u00e9 \u2014 fine") == "Caf\u00e9 \u2014 fine"  # already-correct text untouched


def test_strip_html_keeps_word_boundaries():
    html = "<p>Python</p><ul><li>SQL&nbsp;&amp;&nbsp;dbt</li><li>AWS</li></ul><script>x()</script>"
    assert strip_html(html) == "Python SQL & dbt AWS"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, "Worldwide"), ("", "Worldwide"), ("Anywhere", "Worldwide"),
     ("Remote - USA", "USA"), ("Europe", "Europe"), ("  USA Only ", "USA Only")],
)
def test_normalize_location(raw, expected):
    assert normalize_location(raw) == expected


def test_parse_posted_date_variants():
    today = date(2026, 12, 10)
    assert parse_posted_date("2026-12-01T10:23:26", today) == date(2026, 12, 1)
    assert parse_posted_date("2026-12-01T23:30:00-05:00", today) == date(2026, 12, 2)  # -> UTC
    assert parse_posted_date(1764547200, today) == date(2025, 12, 1)
    assert parse_posted_date("garbage", today) == today
    assert parse_posted_date("2099-01-01", today) == today


def test_build_record_end_to_end():
    raw = RawJob(
        source="remotive", source_id="42", title="Senior Data Engineer",
        company="Acme", location="Remote - USA", description="<p>Spark &amp; Airflow</p>",
        salary_text="$140k - $170k", posted_at="2026-12-01T00:00:00",
        apply_url="https://example.com/42",
    )
    rec = build_record(raw, {"Spark", "Airflow"}, today=date(2026, 12, 10))
    assert rec is not None
    assert (rec.job_id, rec.normalized_role, rec.seniority) == ("remotive:42", "Data Engineer", "Senior")
    assert (rec.salary_min, rec.salary_max, rec.salary_median) == (140_000, 170_000, 155_000)
    assert rec.location == "USA" and rec.posted_date == date(2026, 12, 1)


def test_build_record_drops_non_tech():
    raw = RawJob(source="remotive", source_id="1", title="Account Executive")
    assert build_record(raw, set()) is None


@pytest.mark.parametrize(
    ("raw", "clean"),
    [("Senior Java Fullstack Developer (m/w/d)", "Senior Java Fullstack Developer"),
     ("Data Engineer (all genders)", "Data Engineer"),
     ("Backend Engineer m/f/d", "Backend Engineer"),
     ("Kubernetes Administrator/Private Cloud Engineer (m/w/d)",
      "Kubernetes Administrator/Private Cloud Engineer")],
)
def test_clean_title_strips_gender_tags(raw, clean):
    from etl.cleaner import clean_title

    assert clean_title(raw) == clean


@pytest.mark.parametrize(
    ("hint", "level"),
    [("Entry-Level, Junior", "Entry"), ("Mid-level", "Mid"), ("Senior", "Senior"),
     ("mid-senior", "Senior"), ("Director", "Lead/Staff"), ("Working student (werkstudent)", "Intern"),
     ("experienced", "Mid"), ("Any", None), (None, None)],
)
def test_map_seniority_hint(hint, level):
    from etl.cleaner import map_seniority_hint

    assert map_seniority_hint(hint) == level


def test_title_beats_hint_and_hint_beats_years():
    assert extract_seniority("Senior Data Engineer", "", hint="Entry-Level") == "Senior"
    assert extract_seniority("Data Engineer", "8+ years of experience", hint="Entry-Level") == "Entry"


def test_german_titles():
    assert normalize_role("Softwareentwickler") == "Software Engineer"
    assert extract_seniority("Werkstudent Data Engineering") == "Intern"
