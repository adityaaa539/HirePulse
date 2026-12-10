"""Dictionary/regex skill extraction driven by data/skills_taxonomy.json.

Matching rules (mirrors ``_matching_rules`` in the taxonomy file):
* If a skill defines ``pattern`` it is used instead of name/aliases.
* Otherwise name + aliases are regex-escaped and matched case-insensitively with
  non-word-character boundaries, so "C#" / "Node.js" / "CI/CD" work and
  "Java" never matches inside "JavaScript".
* ``case_sensitive: true`` compiles the pattern without IGNORECASE (used for
  ambiguous tokens like "Go", "R", "C", "Excel").
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from db.database import REPO_ROOT

TAXONOMY_PATH = REPO_ROOT / "data" / "skills_taxonomy.json"


@dataclass(frozen=True, slots=True)
class Skill:
    name: str
    category: str
    regex: re.Pattern[str]


def _compile(entry: dict) -> re.Pattern[str]:
    if entry.get("pattern"):
        flags = 0 if entry.get("case_sensitive") else re.IGNORECASE
        return re.compile(entry["pattern"], flags)
    terms = sorted({entry["name"], *entry.get("aliases", [])}, key=len, reverse=True)
    body = "|".join(re.escape(t) for t in terms)
    return re.compile(rf"(?<![\w])(?:{body})(?![\w])", re.IGNORECASE)


def load_taxonomy(path: Path = TAXONOMY_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


class SkillExtractor:
    def __init__(self, taxonomy: dict | None = None):
        taxonomy = taxonomy or load_taxonomy()
        self.skills: list[Skill] = [
            Skill(entry["name"], category, _compile(entry))
            for category, entries in taxonomy["categories"].items()
            for entry in entries
        ]

    @property
    def catalog(self) -> list[tuple[str, str]]:
        """(skill_name, category) pairs, for seeding the ``skills`` table."""
        return [(s.name, s.category) for s in self.skills]

    def extract(self, *texts: str | None) -> set[str]:
        """Return the set of canonical skill names found in any of the given texts.

        Pass plain text (HTML already stripped). Original casing is preserved so
        case-sensitive patterns work.
        """
        blob = "\n".join(t for t in texts if t)
        if not blob:
            return set()
        return {s.name for s in self.skills if s.regex.search(blob)}


@lru_cache(maxsize=1)
def default_extractor() -> SkillExtractor:
    return SkillExtractor()
