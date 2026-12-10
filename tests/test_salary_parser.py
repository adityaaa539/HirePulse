from __future__ import annotations

import pytest

from etl.cleaner import EMPTY_SALARY, detect_currency, parse_salary, salary_from_numbers


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # (min, max, median, currency)
        ("$120k - $150k", (120_000, 150_000, 135_000, "USD")),
        ("$120K–$150K", (120_000, 150_000, 135_000, "USD")),
        ("$120,000 - $150,000", (120_000, 150_000, 135_000, "USD")),
        ("$120,000.00 - $150,000.00 per year", (120_000, 150_000, 135_000, "USD")),
        ("100,000 USD", (100_000, 100_000, 100_000, "USD")),
        ("100,000USD", (100_000, 100_000, 100_000, "USD")),
        ("USD 90k-110k", (90_000, 110_000, 100_000, "USD")),
        ("80-100k", (80_000, 100_000, 90_000, "USD")),
        ("€60k–€80k", (60_000, 80_000, 70_000, "EUR")),
        ("60.000 - 80.000 €", (60_000, 80_000, 70_000, "EUR")),
        ("£40,000 - £50,000 per annum", (40_000, 50_000, 45_000, "GBP")),
        ("CAD 95,000 - 115,000", (95_000, 115_000, 105_000, "CAD")),
        ("$50/hr", (104_000, 104_000, 104_000, "USD")),
        ("$50 - $70 per hour", (104_000, 145_600, 124_800, "USD")),
        ("$8,000/month", (96_000, 96_000, 96_000, "USD")),
        ("Up to $150k", (None, 150_000, 150_000, "USD")),
        ("$100k+", (100_000, None, 100_000, "USD")),
        ("$140k - $180k + equity 0.5% + 401(k)", (140_000, 180_000, 160_000, "USD")),
        ("$180k - $120k", (120_000, 180_000, 150_000, "USD")),  # reversed range
        ("$35,3k- $52k", (35_300, 52_000, 43_650, "USD")),
        ("$3.5k\u2013$5k/month", (42_000, 60_000, 51_000, "USD")),
        ("12-18 LPA", (1_200_000, 1_800_000, 1_500_000, "INR")),
        ("₹12 - 18 lakhs", (1_200_000, 1_800_000, 1_500_000, "INR")),
        ("₹15,00,000 per annum", (1_500_000, 1_500_000, 1_500_000, "INR")),
    ],
)
def test_parse_salary(text, expected):
    s = parse_salary(text)
    assert (s.min, s.max, s.median, s.currency) == expected


@pytest.mark.parametrize(
    "text",
    [None, "", "   ", "Competitive", "DOE", "Negotiable", "$5", "$5,000,000", "Series B, 2026"],
)
def test_unparseable_or_implausible_salary_is_empty(text):
    assert parse_salary(text) == EMPTY_SALARY
    assert parse_salary(text).is_empty


def test_salary_from_numbers_treats_zero_as_missing():
    assert salary_from_numbers(0, 0) == EMPTY_SALARY
    s = salary_from_numbers(90_000, 0)
    assert (s.min, s.max, s.median) == (90_000, None, 90_000)
    assert salary_from_numbers(9_600, 14_400) == EMPTY_SALARY  # one implausible end -> reject
    s = salary_from_numbers(90_000, 130_000)
    assert (s.min, s.max, s.median, s.currency) == (90_000, 130_000, 110_000, "USD")


@pytest.mark.parametrize(
    ("text", "code"),
    [("$100k", "USD"), ("C$100k", "CAD"), ("A$100k", "AUD"), ("€90k", "EUR"), ("£70k", "GBP"),
     ("100k CHF", "CHF"), ("100k", None)],
)
def test_detect_currency(text, code):
    assert detect_currency(text) == code


@pytest.mark.parametrize(
    ("args", "expected"),
    [((77, 88, "USD", "hourly"), (160_160, 183_040, "USD")),
     ((5000, 7000, "EUR", "monthly"), (60_000, 84_000, "EUR")),
     ((120_000, 160_000, "HUF", "daily"), (31_200_000, 41_600_000, "HUF")),  # scaled bounds
     (("None", "None", "None", "annual"), (None, None, None)),
     ((100_000, 120_000, None, "annual"), (100_000, 120_000, "USD")),
     ((100_000, 120_000, "USD", "fortnightly"), (None, None, None))],  # unknown period: no guess
)
def test_salary_from_numbers_periods(args, expected):
    s = salary_from_numbers(*args)
    assert (s.min, s.max, s.currency) == expected
