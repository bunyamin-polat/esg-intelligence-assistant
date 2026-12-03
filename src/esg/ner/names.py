"""Clean an extractor's entity names to the boundaries of eval/ner/GUIDELINES.md (experiment E8).

A model often returns more than the name: "the Responsible Business Alliance (RBA)",
"Wellness4All program", "Santa Clara campus". The guidelines annotate the shortest complete name
and a name and its abbreviation as two mentions, so these are cut here, by code, rather than
left to the prompt. A "name" that is mostly lowercase words is a description, not a name, and is
dropped for the labels that name things.
"""

from __future__ import annotations

import re

# Labels whose entities are proper names; materials and technologies are written in lowercase.
NAMED = ("person", "role", "organization", "location", "standard", "certification", "initiative",
         "product")  # fmt: skip
FUNCTION_WORDS = {"a", "an", "and", "at", "by", "for", "in", "of", "on", "or", "the", "to", "with",
                  "&"}  # fmt: skip
GENERIC_TAIL = ("program", "programme", "region", "campus", "standards")
ABBREVIATED = re.compile(r"^(?P<name>.+?)\s+\((?P<abbr>[^\s()]+)\)(?:\s.*)?$")


def is_abbreviation(text: str) -> bool:
    """RBA, TCFD, SBTi, C2ES: one short word with at least two capitals."""
    return len(text) <= 10 and sum(c.isupper() for c in text) >= 2


def is_description(text: str) -> bool:
    """More lowercase words than capitalized ones, not counting "of", "the" and the like.
    A word with any capital or digit counts as capitalized ("iPhone", "smartEn", "2025")."""
    words = [w for w in text.split() if w.casefold() not in FUNCTION_WORDS]
    capitalized = sum(any(c.isupper() or c.isdigit() for c in w) for w in words)
    return len(words) - capitalized > capitalized


def trim(text: str) -> str:
    text = text.strip().strip(".,;:")
    if text[:4].casefold() == "the " and len(text) > 4:
        text = text[4:]
    head, _, last = text.rpartition(" ")
    if head and last in GENERIC_TAIL:  # lowercase only: "Supplier Clean Energy Program" stays
        text = head
    return text.strip()


def clean(text: str, label: str) -> list[str]:
    """The names in one extracted entity text: none, one, or a name and its abbreviation."""
    text = trim(text)
    found = ABBREVIATED.match(text)
    if found and is_abbreviation(found["abbr"]):
        names = [trim(found["name"]), found["abbr"]]
    else:
        names = [text]
    return [n for n in names if n and not (label in NAMED and is_description(n))]
