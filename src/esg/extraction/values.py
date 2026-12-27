"""Read a number from a table cell as reports write it.

A cell holds one value, optionally with a qualifier ("<1%"), a percent sign and a footnote
marker set after a space: a number, a letter or several, or a small Roman numeral ("12,952 1",
"Beef B", "-167,000 11", NVIDIA's "142,909 a" and "12,346 a, b", AMD's "9,475,854 lxviii").
Anything else, such as two
values merged into one cell by the parser ("409,814 141,772"), a year or plain text, is not a
value: the caller gets None and can flag the cell instead of guessing. Neither is a number of up
to three digits followed by three more ("33 061"): that is how thousands are set off by a space,
so reading it as 33 with note 061 would be a silent error; a longer number keeps a three-digit
note ("2025 216", Alphabet's notes run past 200).

The cells are read as US reports write numbers: a comma sets off thousands, a point starts the
decimals. `number_format()` looks at a whole report's table cells for the other way round
("1.234,5", "0,8", "45,2 %"). In such a report "12.952" means 12952 but reads as 12.952, so a
report where these cells are not rare is not read at all: no value beats a value off by 1000.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

VALUE = re.compile(
    r"""^
    (?P<qualifier>[<>~≈≤≥])?\s*
    (?P<sign>[-−–])?\s*
    \$?
    (?P<number>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)
    \s*(?P<percent>%)?
    (?:\s+(?P<footnote>\d{1,3}|[A-Za-z](?:\s*,\s*[A-Za-z])*|[ivxlc]{2,7}|[*†‡§¶]+))?
    $""",
    re.VERBOSE,
)


MARKS = r"^[<>~≈≤≥]?\s*[-−–]?\s*\$?"
COMMA_GROUPED = re.compile(MARKS + r"\d{1,3}(?:,\d{3})+(?:\.\d+)?\s*%?$")  # 12,952 or 1,234.5
DECIMAL_COMMA = re.compile(
    MARKS
    + r"""(?:\d{1,3}(?:\.\d{3})+,\d+  # 1.234,5
    |\d{1,3}(?:\.\d{3}){2,}  # 82.779.476
    |0,\d+  # 0,8
    |\d+,\d{1,2}\s*%  # 45,2 %; a bare "4,5" may list notes, so it is not counted
    )\s*%?$""",
    re.VERBOSE,
)
MIN_DECIMAL_COMMA = 3  # cells with a decimal comma before a report counts as written that way
DECIMAL_COMMA_SHARE = 0.1  # ... and at least this share of the cells grouped by commas


@dataclass(frozen=True)
class NumberFormat:
    comma_grouped: int  # cells such as "12,952": thousands set off by a comma
    decimal_comma: tuple[str, ...]  # cells such as "1.234,5" or "0,8", as written

    @property
    def readable(self) -> bool:
        """Whether the report writes numbers the way `parse_value` reads them."""
        n = len(self.decimal_comma)
        return n < MIN_DECIMAL_COMMA or n < DECIMAL_COMMA_SHARE * self.comma_grouped


def number_format(cells: Iterable[str]) -> NumberFormat:
    """How a report's table cells write their numbers."""
    grouped, comma = 0, []
    for text in cells:
        text = text.strip()
        if COMMA_GROUPED.match(text):
            grouped += 1
        elif DECIMAL_COMMA.match(text):
            comma.append(text)
    return NumberFormat(grouped, tuple(comma))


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
