"""Find entity names in text as character spans; shared by the gold sets and the extractors."""

from __future__ import annotations

import re
from collections.abc import Iterable


def occurrences(text: str, name: str) -> list[int]:
    """Start offsets of `name` in `text` as a whole word (no letter or digit on either side)."""
    if not name:
        return []
    pattern = re.compile(rf"(?<![\w]){re.escape(name)}(?![\w])")
    return [m.start() for m in pattern.finditer(text)]


def outermost(spans: Iterable[tuple[int, int, str, str]]) -> list[tuple[int, int, str, str]]:
    """(start, end, text, label) spans without those inside a longer one, in text order."""
    found = sorted(set(spans))
    return [
        (start, end, name, label)
        for start, end, name, label in found
        if not any(s <= start and end <= e and (e - s) > (end - start) for s, e, *_ in found)
    ]


def locate(
    text: str, names: Iterable[tuple[str, str]]
) -> tuple[list[tuple[int, int, str, str]], int]:
    """Spans of every whole-word occurrence of each (name, label) in `text`, outermost only, and
    how many names were not found at all."""
    found, missing = [], 0
    for name, label in names:
        name = name.strip().strip(".,;:")
        starts = occurrences(text, name)
        missing += not starts
        found += [(s, s + len(name), name, label) for s in starts]
    return outermost(found), missing
