from __future__ import annotations

import pytest

from etl.skill_extractor import SkillExtractor


@pytest.fixture(scope="module")
def extractor():
    return SkillExtractor()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("We use Python, R, SQL and C/C++ with Go microservices on AWS.",
         {"Python", "R", "SQL", "C", "C++", "Go", "Microservices", "AWS"}),
        ("Node.js / Express backend, React and Next.js frontend, PostgreSQL, CI/CD, .NET Core, C#",
         {"Node.js", "Express", "React", "Next.js", "PostgreSQL", "CI/CD", ".NET", "C#"}),
        ("Experience with LLMs, RAG pipelines, dbt, Airflow, A/B testing and Spring Boot. Helm charts.",
         {"LLM", "RAG", "dbt", "Airflow", "A/B Testing", "Spring", "Helm"}),
        ("Proficient in JavaScript and Java; Ruby on Rails a plus. Microsoft Excel.",
         {"JavaScript", "Java", "Ruby", "Ruby on Rails", "Excel"}),
        ("k8s, golang, sklearn, postgres, pyspark, GCP",
         {"Kubernetes", "Go", "scikit-learn", "PostgreSQL", "Spark", "GCP"}),
    ],
)
def test_extracts_expected_skills(extractor, text, expected):
    assert extractor.extract(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "We raised a Series C, ready to go ahead.",
        "You excel at communication and our R&D team will react quickly.",
        "Take the helm of a fast-growing startup.",
        "Go-getters who want to go further: apply by Friday.",
        "Handover Build-to-Run (Go/No-Go MEP). Go from reaction to anticipation.",
    ],
)
def test_no_false_positives_on_plain_english(extractor, text):
    assert extractor.extract(text) == set()


def test_java_does_not_match_inside_javascript(extractor):
    assert extractor.extract("Strong JavaScript skills") == {"JavaScript"}


def test_multiple_texts_and_empty_input(extractor):
    assert extractor.extract(None, "", "Docker") == {"Docker"}
    assert extractor.extract() == set()


def test_catalog_covers_all_categories(extractor):
    cats = {c for _, c in extractor.catalog}
    assert cats == {"Languages", "Frameworks", "Cloud/DevOps", "Data/AI", "Databases"}
    assert len(extractor.catalog) == len({n for n, _ in extractor.catalog})
