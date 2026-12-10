"""Text cleaning, role/seniority normalisation, salary and date parsing.

All functions here are pure and deterministic (no I/O), so they can be tested in isolation.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime

from etl.models import JobRecord, RawJob

# --------------------------------------------------------------------------- text


_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_TAG_RE = re.compile(r"</?(?:p|div|br|li|ul|ol|h\d|tr|td|section)\b[^>]*>", re.I)
_WS_RE = re.compile(r"\s+")


def strip_html(text: str | None) -> str:
    """HTML -> plain text. Block tags become spaces so words never get glued together."""
    if not text:
        return ""
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", text, flags=re.I | re.S)
    text = _BLOCK_TAG_RE.sub(" ", text)
    text = _TAG_RE.sub(" ", text)
    text = html.unescape(text).replace("\xa0", " ")
    return _WS_RE.sub(" ", text).strip()


_MOJIBAKE_RE = re.compile("[ÂÃâ][\u0080-¿]")


def fix_mojibake(value: str) -> str:
    """Repair UTF-8 text that was decoded as Latin-1/CP1252 upstream ("â\x80\x93" -> "–")."""
    if not _MOJIBAKE_RE.search(value):
        return value
    for enc in ("cp1252", "latin-1"):
        try:
            return value.encode(enc).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return value


#: "(m/w/d)", "(f/m/x)", "(all genders)", "m/f/d" - common on European boards
_GENDER_TAG_RE = re.compile(
    r"\s*[(\[]?\b(?:[mwfdx]|div)(?:\s*/\s*(?:[mwfdx]|div)){2,}\b[)\]]?|\s*\((?:all genders?|gn)\)",
    re.I,
)


def clean_title(value: str | None) -> str:
    title = clean_text(value, 200) or ""
    return _WS_RE.sub(" ", _GENDER_TAG_RE.sub("", title)).strip(" -|,") or title


def clean_text(value: str | None, max_len: int = 200) -> str | None:
    if value is None:
        return None
    value = fix_mojibake(html.unescape(str(value)))
    value = _WS_RE.sub(" ", value).strip()
    return value[:max_len] or None


# --------------------------------------------------------------------- role buckets

#: Words that make a title an individual-contributor technical role.
_IC_NOUN = r"(?:engineers?|developers?|scientists?|researchers?|architects?|programmers?)"

#: Titles that are tech-adjacent but not builder roles -> "Other Tech" (checked first,
#: so "AI Product Manager" or "Solutions Engineer" never land in an engineering bucket).
_OTHER_TECH_FIRST_RE = re.compile(
    r"\b(?:product manager|product owner|technical program manager"
    r"|developer relations|devrel|developer advocate|solutions? (?:engineer|architect|consultant)"
    r"|sales engineer|pre-?sales|implementation engineer"
    r"|integration engineer|support engineer|technical support|service desk|help ?desk"
    r"|technical writer|scrum master)\b",
    re.I,
)

#: Ordered (first match wins). Specific buckets come before generic ones,
#: e.g. "Full Stack" before "Frontend"/"Backend", "ML Engineer" before "Data Engineer".
ROLE_RULES: list[tuple[str, re.Pattern[str]]] = [
    (role, re.compile(pattern, re.I))
    for role, pattern in [
        # AI/ML terms only count when they qualify the job noun ("AI Engineer",
        # "ML Platform Engineer"), not "Security Engineer, AI and Cloud".
        ("ML/AI Engineer",
         r"\b(?:machine[- ]learning|ml|ai|mlops|llm|deep[- ]learning|computer vision|nlp|genai"
         r"|generative ai|ai/ml|ml/ai)[\s/,-]+(?:[\w.+]+[\s/-]+){0,2}?" + _IC_NOUN + r"\b"
         r"|\b(?:applied|research|ai|ml) scientists?\b|\bmlops\b|\bprompt engineer\b"
         r"|\b(?:ai|ml|machine learning|genai) engineering\b"),
        ("Data Scientist", r"\bdata scien(?:ce|tist)s?\b|\bdecision scientist\b|\bquantitative analyst\b"),
        ("Data Engineer",
         r"\b(?:data|analytics|etl|big data|data platform|data warehouse|bi) engineer(?:ing)?\b"
         r"|\bdata architect\b|\bdata ops\b|\bdataops\b"),
        ("Data Analyst",
         r"\b(?:data|business intelligence|bi|business|product|marketing|reporting) analyst\b"
         r"|\banalytics (?:specialist|manager|lead)\b|\btableau developer\b|\bpower bi developer\b"),
        ("Full-Stack Engineer", r"\bfull[- ]?stack\b"),
        ("Security Engineer",
         r"\b(?:security|appsec|application security|cyber ?security|infosec|penetration|pentest"
         r"|soc analyst)\b"),
        ("DevOps/Cloud",
         r"\b(?:devops|devsecops|sre|site reliability|platform engineer|cloud|infrastructure"
         r"|kubernetes|systems? administrator|sysadmin|systems? engineer|release engineer"
         r"|build engineer|network engineer)\b"),
        ("Mobile Engineer", r"\b(?:ios|android|mobile|react native|flutter|swift|kotlin)\b"),
        ("QA/Test Engineer",
         r"\b(?:qa|quality assurance|quality engineer(?:ing)?|test(?:ing)?|sdet|automation tester)\b"),
        ("Frontend Engineer",
         r"\b(?:front[- ]?end|ui engineer|ui developer|web developer|web engineer|javascript|react|angular|vue"
         r"|next\.?js|svelte|wordpress)\b"),
        ("Backend Engineer",
         r"\b(?:back[- ]?end|server[- ]side|api|golang|go|java|python|ruby|rails|php|laravel"
         r"|node(?:\.?js)?|django|\.net|c#|scala|rust|elixir|kotlin)\b(?=.*\b(?:engineer|developer"
         r"|programmer|dev)\b)|\bback[- ]?end\b"),
        ("Software Engineer",
         r"\b(?:software|application|product|founding|blockchain|smart contract|web3|game|embedded"
         r"|firmware|mainframe|systems) (?:engineer|developer|architect|programmer)\b|\bswe\b"
         r"|\bprogrammer\b|\bdeveloper\b|\bsoftware engineering\b|entwickler(?:in)?\b"
         r"|\bsoftware dev(?:elopment)? engineer\b|\bsde\b"
         # bare level + "Engineer" titles: "Staff Engineer", "Senior/Staff Engineer - X"
         r"|^\W*(?:(?:senior|sr\.?|staff|principal|lead|founding)[\s/,&-]*)+engineer\b"),
    ]
]

ROLE_BUCKETS = [role for role, _ in ROLE_RULES] + ["Other Tech"]

#: Titles not caught by a bucket but still tech -> "Other Tech". Everything else is dropped.
_OTHER_TECH_RE = re.compile(
    r"\b(?:engineer(?:ing)?|developer|architect|cto|technical|technology|tech lead|it"
    r"|database|dba|data|analytics|ai|machine learning|salesforce|sap|erp|crm)\b",
    re.I,
)
#: Source categories (lower-cased) that vouch for an otherwise ambiguous title.
_TECH_CATEGORIES = {
    "software development", "software-dev", "information technology", "artificial intelligence",
    "data and analytics", "data", "devops", "devops / sysadmin", "quality assurance", "qa",
    "engineering", "it-jobs", "it jobs",
}
#: Dropped even when the title says "engineer"/"data": non-software engineering
#: disciplines, AI-training gig work and clerical data roles.
_HARD_NON_TECH_RE = re.compile(
    r"\b(?:mechanical|civil|chemical|structural|electrical|hvac|construction|manufacturing|process"
    r"|field service|maintenance) engineer"
    r"|\b(?:ai trainers?|data raters?|annotat\w*|ai tutors?|transcri\w*|data (?:entry|input))\b",
    re.I,
)
_NON_TECH_TITLE_RE = re.compile(
    r"\b(?:sales(?!force)|account (?:executive|manager|director)|recruit(?:er|ing)|talent"
    r"|marketing|copywriter|customer (?:support|success|service|experience)|support specialist"
    r"|accountant|bookkeeper|nurse|teacher|tutor|virtual assistant|social media|seo"
    r"|content (?:writer|reviewer|operations|manager|creator|strategist|marketing)"
    r"|paralegal|legal|counsel|attorney|hr|human resources"
    r"|graphic designer|video editor|translator|business development)\b",
    re.I,
)
_GENERIC_PM_RE = re.compile(r"\b(?:program|project|delivery) manager\b", re.I)
_STRONG_TECH_RE = re.compile(
    r"\b(?:engineer|developer|programmer|architect|scientist|data analyst)\b", re.I
)


def normalize_role(title: str, category: str | None = None) -> str | None:
    """Map a messy job title to a role bucket, or None if the job is not a tech role."""
    title = title or ""
    if _HARD_NON_TECH_RE.search(title):
        return None
    if _NON_TECH_TITLE_RE.search(title) and not _STRONG_TECH_RE.search(title):
        return None
    if _OTHER_TECH_FIRST_RE.search(title):
        return "Other Tech"
    if _GENERIC_PM_RE.search(title):  # program/project managers only count with a tech signal
        is_tech = _OTHER_TECH_RE.search(title) or _is_tech_category(category)
        return "Other Tech" if is_tech else None
    for role, pattern in ROLE_RULES:
        if pattern.search(title):
            return role
    if _OTHER_TECH_RE.search(title):
        return "Other Tech"
    if _is_tech_category(category):
        return "Other Tech"
    return None


def _is_tech_category(category: str | None) -> bool:
    return bool(category) and category.strip().lower() in _TECH_CATEGORIES


# ------------------------------------------------------------------------ seniority

SENIORITY_LEVELS = ("Intern", "Entry", "Mid", "Senior", "Lead/Staff")

#: Ordered (first match wins). Explicit leadership words beat "Senior" ("Senior Staff"),
#: but "Senior" beats generic "Architect"/"Manager" ("Senior Product Manager" -> Senior).
_SENIORITY_TITLE_RULES = [
    ("Intern", re.compile(
        r"\b(?:intern(?:ship)?|trainee|apprentice|co-?op|working student|werkstudent(?:in)?"
        r"|praktikant(?:in)?|praktikum)\b", re.I)),
    ("Lead/Staff", re.compile(
        r"\b(?:lead|staff|principal|head of|director|vp|vice president|chief|cto|cio"
        r"|distinguished|fellow)\b"
        r"|\b(?:engineering|development|software|data|it|technical|devops) manager\b", re.I)),
    ("Senior", re.compile(r"\b(?:senior|sr\.?|snr)\b|(?<!tier )\b(?:iii|iv)\b|\s(?:3|4)\s*$", re.I)),
    ("Entry", re.compile(
        r"\b(?:junior|jr\.?|entry[- ]level|graduate|new grad|associate|early career)\b"
        r"|\s(?:I|1)\s*$", re.I)),
    ("Mid", re.compile(r"\b(?:mid[- ]?level|intermediate)\b|(?<!tier )\bii\b|\s2\s*$", re.I)),
    ("Lead/Staff", re.compile(r"\barchitect\b", re.I)),
]
_YEARS_RE = re.compile(
    r"(\d{1,2})\s*(?:\+|plus)?\s*(?:-|–|to)?\s*(?:\d{1,2})?\s*\+?\s*years?(?:'|’)?\s*(?:of\s+)?"
    r"(?:\w+\s+){0,4}?experience",
    re.I,
)


#: Source-provided level strings -> our levels. Ordered: first match wins.
_HINT_RULES = [
    ("Intern", re.compile(r"intern|praktik|werkstudent|working student|student", re.I)),
    ("Entry", re.compile(r"entry|junior|graduate|berufseinstieg", re.I)),
    ("Senior", re.compile(r"mid-senior", re.I)),
    ("Lead/Staff", re.compile(r"director|executive|manager|lead|principal|staff", re.I)),
    ("Senior", re.compile(r"senior", re.I)),
    ("Mid", re.compile(r"mid|intermediate|experienced|berufserfahren", re.I)),
]


def map_seniority_hint(hint: str | None) -> str | None:
    """Map a source's own level label ('Entry-Level, Junior', 'Mid-level', ...) to our levels."""
    if not hint:
        return None
    for level, pattern in _HINT_RULES:
        if pattern.search(hint):
            return level
    return None  # e.g. "Any"


def extract_seniority(title: str, description: str = "", hint: str | None = None) -> str:
    """Infer seniority: explicit title words > source-provided level > years of experience > Mid."""
    for level, pattern in _SENIORITY_TITLE_RULES:
        if pattern.search(title or ""):
            return level
    if mapped := map_seniority_hint(hint):
        return mapped
    years = [int(m.group(1)) for m in _YEARS_RE.finditer(description or "")]
    years = [y for y in years if 0 < y <= 20]
    if years:
        y = min(years)  # the stated minimum requirement
        if y <= 1:
            return "Entry"
        if y <= 4:
            return "Mid"
        return "Senior"
    return "Mid"


# --------------------------------------------------------------------------- salary


@dataclass(frozen=True, slots=True)
class Salary:
    min: float | None = None
    max: float | None = None
    median: float | None = None
    currency: str | None = None

    @property
    def is_empty(self) -> bool:
        return self.median is None


EMPTY_SALARY = Salary()

#: Plausible *annual* bounds. Anything outside is treated as unparseable noise.
ANNUAL_MIN, ANNUAL_MAX = 10_000, 1_000_000

_CURRENCY_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("CAD", re.compile(r"\bCAD\b|C\$|CA\$", re.I)),
    ("AUD", re.compile(r"\bAUD\b|A\$|AU\$", re.I)),
    ("NZD", re.compile(r"\bNZD\b|NZ\$", re.I)),
    ("SGD", re.compile(r"\bSGD\b|S\$", re.I)),
    ("EUR", re.compile(r"€|\bEUR\b|\beuros?\b", re.I)),
    ("GBP", re.compile(r"£|\bGBP\b", re.I)),
    ("INR", re.compile(r"₹|\bINR\b|\blakhs?\b|\bLPA\b", re.I)),
    ("CHF", re.compile(r"\bCHF\b", re.I)),
    ("BRL", re.compile(r"R\$|\bBRL\b", re.I)),
    ("PLN", re.compile(r"\bPLN\b|\bzł", re.I)),
    ("USD", re.compile(r"\$|\bUSD\b|\bUS dollars?\b", re.I)),
]
_PERIOD_PATTERNS: list[tuple[int, re.Pattern[str]]] = [
    (2080, re.compile(r"/\s*h(?:ou)?r\b|/\s*h\b|\bper hour\b|\bhourly\b|\ban hour\b", re.I)),
    (260, re.compile(r"/\s*day\b|\bper day\b|\bdaily\b|\ba day\b", re.I)),
    (52, re.compile(r"/\s*w(?:ee)?k\b|\bper week\b|\bweekly\b", re.I)),
    (12, re.compile(r"/\s*mo(?:nth)?\b|\bper month\b|\bmonthly\b|\ba month\b|\bpm\b", re.I)),
]
# 120,000 | 120.000 | 120 000 | 120000 | 1.5 | 120   (+ optional k / m suffix)
# Indian lakh grouping (15,00,000) is tried before western grouping.
_GROUPED = r"\d{1,2}(?:,\d{2})+,\d{3}|\d{1,3}(?:[,.\s]\d{3})+"
_DECIMAL_COMMA = r"\d+,\d{1,2}"  # European decimal comma, only before k: "35,3k"
_NUMBER_RE = re.compile(
    rf"({_DECIMAL_COMMA}(?=\s*[kK])|{_GROUPED}|\d+(?:\.\d+)?)\s*([kKmM](?![a-zA-Z]))?"
)
_UP_TO_RE = re.compile(r"\b(?:up to|upto|max(?:imum)?|until)\b", re.I)
_FROM_RE = re.compile(r"\b(?:from|starting at|min(?:imum)?|at least)\b|\d\s*[kK]?\s*\+", re.I)
_LAKH_RE = re.compile(r"\blakhs?\b|\bLPA\b", re.I)


def _to_number(digits: str, suffix: str | None) -> float:
    if re.fullmatch(_DECIMAL_COMMA, digits):
        value = float(digits.replace(",", "."))
    elif re.fullmatch(_GROUPED, digits):
        value = float(re.sub(r"[,.\s]", "", digits))
    else:
        value = float(digits)
    if suffix and suffix.lower() == "k":
        value *= 1_000
    elif suffix and suffix.lower() == "m":
        value *= 1_000_000
    return value


def detect_currency(text: str) -> str | None:
    for code, pattern in _CURRENCY_PATTERNS:
        if pattern.search(text):
            return code
    return None


def _annualise(values: list[float], text: str) -> list[float]:
    for multiplier, pattern in _PERIOD_PATTERNS:
        if pattern.search(text):
            return [v * multiplier for v in values]
    return values


#: Currencies whose unit is worth far less than USD get scaled bounds.
_BOUND_SCALE = {
    "INR": 100, "JPY": 150, "HUF": 350, "PHP": 55, "MXN": 18, "ZAR": 18, "CZK": 23,
    "SEK": 10, "NOK": 10, "DKK": 7, "BRL": 5, "PLN": 4, "TRY": 35, "ARS": 1000,
}


def _plausible(value: float | None, currency: str | None) -> float | None:
    scale = _BOUND_SCALE.get(currency or "", 1)
    if value is None or not (ANNUAL_MIN * scale <= value <= ANNUAL_MAX * scale):
        return None
    return value


def _build(lo: float | None, hi: float | None, currency: str | None) -> Salary:
    currency = currency or "USD"
    vals = [v for v in (lo, hi) if v is not None]
    # one implausible end (e.g. "9,600 - 14,400": monthly or mislabelled) poisons the range
    if not vals or any(_plausible(v, currency) is None for v in vals):
        return EMPTY_SALARY
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
    median = (lo + hi) / 2 if lo is not None and hi is not None else vals[0]
    return Salary(lo, hi, round(median, 2), currency)


def parse_salary(text: str | None, default_currency: str = "USD") -> Salary:
    """Parse free-text salary into annual min/max/median + ISO currency.

    Handles "$120k - $150k", "100,000 USD", "€60.000–80.000", "80-100k", "$50/hr",
    "$8,000/month", "Up to $150k", "$100k+", "12-18 LPA". Returns EMPTY_SALARY
    for non-numeric ("Competitive", "DOE") or implausible values.
    Currency defaults to USD when no symbol/code is present (both sources are
    US-centric remote boards); this assumption is documented in the README.
    """
    if not text or not text.strip():
        return EMPTY_SALARY
    text = text.strip()
    # drop cents and year-like tokens ("2026", "FY2025") that would pollute number extraction
    scrubbed = re.sub(r"\b401\s*\(?k\)?", " ", text, flags=re.I)  # retirement plan, not pay
    scrubbed = re.sub(r"\d+(?:\.\d+)?\s*%", " ", scrubbed)          # equity / bonus percentages
    scrubbed = re.sub(r"(?<=\d)\.\d{2}\b(?!\d)", "", scrubbed)      # cents
    scrubbed = re.sub(                                                # bare years ("2026 range")
        r"(?<![$€£\d,.\-–])\b(?:19|20)\d{2}\b(?!\s*[kK,.\-–]|\s*(?:to|/)\s*\d)", " ", scrubbed
    )

    matches = [(m.group(1), m.group(2)) for m in _NUMBER_RE.finditer(scrubbed)]
    if not matches:
        return EMPTY_SALARY

    # In "80-100k" the trailing suffix applies to both ends.
    suffixes = [s for _, s in matches[:2] if s]
    if len(matches) >= 2 and len(suffixes) == 1:
        matches = [(d, s or suffixes[0]) for d, s in matches[:2]]
    values = [_to_number(d, s) for d, s in matches[:2]]

    currency = detect_currency(text) or default_currency
    if currency == "INR" and _LAKH_RE.search(text):
        values = [v * 100_000 if v < 1_000 else v for v in values]
    values = _annualise(values, text)

    if len(values) == 1:
        (v,) = values
        if _UP_TO_RE.search(text):
            return _build(None, v, currency)
        if _FROM_RE.search(text):
            return _build(v, None, currency)
        return _build(v, v, currency)
    return _build(values[0], values[1], currency)


_PERIOD_MULTIPLIER = {
    "annual": 1, "annually": 1, "yearly": 1, "year": 1, "monthly": 12, "month": 12,
    "weekly": 52, "week": 52, "daily": 260, "day": 260, "hourly": 2080, "hour": 2080,
}


def _num(value) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def salary_from_numbers(
    smin, smax, currency: str | None = "USD", period: str | None = "annual"
) -> Salary:
    """Normalise a numeric range from an API: 0/None/'None' = missing, annualised by period."""
    mult = _PERIOD_MULTIPLIER.get((period or "annual").strip().lower())
    if mult is None:
        return EMPTY_SALARY  # unknown period: don't guess
    lo, hi = _num(smin), _num(smax)
    lo, hi = (lo * mult if lo else None), (hi * mult if hi else None)
    code = (currency or "USD").strip().upper()
    return _build(lo, hi, code if re.fullmatch(r"[A-Z]{3}", code) else "USD")


# ---------------------------------------------------------------------------- dates


def parse_posted_date(value: str | int | float | None, fallback: date | None = None) -> date:
    """ISO-8601 string or epoch seconds -> date (UTC). Falls back to today's UTC date."""
    fallback = fallback or datetime.now(UTC).date()
    if value is None or value == "":
        return fallback
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            return datetime.fromtimestamp(float(value), tz=UTC).date()
        dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(UTC)
        parsed = dt.date()
    except (ValueError, OverflowError, OSError):
        return fallback
    # guard against garbage (far future / ancient)
    return parsed if date(2000, 1, 1) <= parsed <= fallback else fallback


# ------------------------------------------------------------------------- location

_WORLDWIDE_RE = re.compile(r"^(?:worldwide|anywhere|global|remote|earth|any|everywhere)?$", re.I)


def normalize_location(location: str | None) -> str:
    loc = clean_text(location, 120) or ""
    loc = re.sub(r"^\s*remote\s*[-–:,(/]\s*", "", loc, flags=re.I).strip(" )")
    if _WORLDWIDE_RE.match(loc):
        return "Worldwide"
    return loc


# ------------------------------------------------------------------------ assembler


def build_record(raw: RawJob, skills: set[str], today: date | None = None) -> JobRecord | None:
    """RawJob -> JobRecord, or None if the posting is not a tech role."""
    title = clean_title(raw.title)
    role = normalize_role(title, raw.category)
    if role is None:
        return None

    if _num(raw.salary_min) or _num(raw.salary_max):
        salary = salary_from_numbers(raw.salary_min, raw.salary_max, raw.currency, raw.salary_period)
    else:
        salary = parse_salary(raw.salary_text)

    description = strip_html(raw.description)
    return JobRecord(
        job_id=raw.job_id,
        source=raw.source,
        raw_title=title,
        normalized_role=role,
        seniority=extract_seniority(title, description, raw.seniority_hint),
        company=clean_text(raw.company, 120),
        location=normalize_location(raw.location),
        is_remote=raw.is_remote,
        salary_min=salary.min,
        salary_max=salary.max,
        salary_median=salary.median,
        currency=salary.currency,
        posted_date=parse_posted_date(raw.posted_at, today),
        apply_url=clean_text(raw.apply_url, 500),
        skills=skills,
    )
