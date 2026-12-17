"""Read a number from a table cell as reports write it.

A cell holds one value, optionally with a qualifier ("<1%"), a percent sign and a footnote
marker set after a space: a number, a letter or a small Roman numeral ("12,952 1", "Beef B",
"-167,000 11", NVIDIA's "142,909 a", AMD's "9,475,854 lxviii"). Anything else, such as two
values merged into one cell by the parser ("409,814 141,772"), a year or plain text, is not a
value: the caller gets None and can flag the cell instead of guessing. Neither is a number of up
to three digits followed by three more ("33 061"): that is how thousands are set off by a space,
so reading it as 33 with note 061 would be a silent error; a longer number keeps a three-digit
note ("2025 216", Alphabet's notes run past 200).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

VALUE = re.compile(
    r"""^
    (?P<qualifier>[<>~≈≤≥])?\s*
    (?P<sign>[-−–])?\s*
    \$?
    (?P<number>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)
    \s*(?P<percent>%)?
    (?:\s+(?P<footnote>\d{1,3}|[A-Za-z]|[ivxlc]{2,7}|[*†‡§¶]+))?
    $""",
    re.VERBOSE,
)


@dataclass(frozen=True)
class CellValue:
    value: float
    percent: bool = False
    footnote: str | None = None  # the marker as written, e.g. "1" or "B"
    qualifier: str | None = None  # "<", ">", "~" ...


def space_grouped(match: re.Match[str]) -> bool:
    """A cell such as "33 061": a short number and three digits, which is a thousands group."""
    note, number = match["footnote"] or "", match["number"]
    return len(note) == 3 and note.isdigit() and number.isdigit() and len(number) <= 3


def parse_value(text: str) -> CellValue | None:
    """The value in a cell, or None when the cell does not hold exactly one number."""
    match = VALUE.match(text.strip())
    if not match or space_grouped(match):
        return None
    number = float(match["number"].replace(",", ""))
    return CellValue(
        value=-number if match["sign"] else number,
        percent=match["percent"] is not None,
        footnote=match["footnote"],
        qualifier=match["qualifier"],
    )
