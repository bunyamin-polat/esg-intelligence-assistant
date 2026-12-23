"""The number check of a summary: every number of a bullet or target must appear on a page it
cites, and those that do not are listed in its `unverified`.

The check is code, so it lives apart from the summarize stage's other code with a fingerprint
of its own: when only the check changes, the stage runs it again on the stored summaries
(`recheck`) instead of asking the model to write them again.
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from typing import Any

from esg import numbers as numbers_module
from esg.numbers import grouped
from esg.stages import code_fingerprint

NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
THOUSANDS = re.compile(r",(?=\d{3}\b)")
# A fiscal-year label is a year: "FY25", "FY 25" and "FY2025" are 2025, so "FY25" in a summary is
# found on a page that writes "fiscal year 2025", and the other way round (E31).
FISCAL_YEAR = re.compile(r"\bFY\s?(\d{4}|\d{2})\b", re.IGNORECASE)
TARGET_TEXT = ("goal", "target_value", "base_year", "target_year", "progress")


def years(text: str) -> str:
    """The text with each fiscal-year label written as its year: "FY25" -> "2025"."""
    return FISCAL_YEAR.sub(lambda m: m[1] if len(m[1]) == 4 else f"20{m[1]}", text)


def numbers(text: str) -> list[str]:
    """The numbers a text writes, without thousands separators and with fiscal-year labels as
    years: "36,000 (FY25)" -> 36000, 2025."""
    return [THOUSANDS.sub("", n) for n in NUMBER.findall(years(text))]


def unverified(text: str, source: str) -> list[str]:
    """The numbers of `text` that `source` does not write, each once, in order. The source
    also writes the numbers it groups with spaces ("76 824 313" is 76,824,313)."""
    found = set(numbers(source)) | set(grouped(source))
    return list(dict.fromkeys(n for n in numbers(text) if n not in found))


def fingerprint() -> str:
    """The check's code: this module and the number reading it uses."""
    return code_fingerprint(sys.modules[__name__], numbers_module)


def target_text(target: dict[str, Any]) -> str:
    return " ".join(str(target[k]) for k in TARGET_TEXT)


def recheck(summary: dict[str, Any], pages: dict[int, str]) -> tuple[dict[str, Any], Counter]:
    """The summary with each bullet's and target's `unverified` found again on the pages it
    cites, and the counts of numbers and unverified numbers."""
    stats: Counter = Counter()

    def check(text: str, cited: list[int], what: str) -> list[str]:
        missing = unverified(text, "\n".join(pages.get(p, "") for p in cited))
        stats[f"{what}_numbers"] += len(numbers(text))
        stats[f"{what}_numbers_unverified"] += len(missing)
        return missing

    topics = [
        topic
        | {
            part: [b | {"unverified": check(b["text"], b["pages"], "bullet")} for b in topic[part]]
            for part in ("state", "targets")
        }
        for topic in summary["topics"]
    ]
    targets = [
        t | {"unverified": check(target_text(t), t["pages"], "target")} for t in summary["targets"]
    ]
    return summary | {"topics": topics, "targets": targets}, stats
