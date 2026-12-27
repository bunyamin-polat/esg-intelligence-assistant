"""What code checks in an answer: the numbers its sources do not write (T184), and values it ranks
that are written in different units.

Code checks every answer, over one report (the chain) or several (the query graph), against the
text the model was given: the reports' header, the facts and passages, and the question. A
number that none of them writes is not found; the answer is kept and marked with it, so the app
says which numbers it could not find rather than showing every answer as checked.

The text also numbers its passages' pages and dates the reports' periods. Those are no values: an
invented "81 %" must not pass because its passage stands on page 81. They only support an answer
that names the same page or the same day.

Companies write one quantity in units far apart ("62,033 thousand m³", "409,814 m³", "266 million
liters"), and a model that ranks them by their numbers names the wrong one. For the KPIs the
database puts them in one unit; for values of the text `in_one_unit` does (E36).
"""

from __future__ import annotations

import re

from esg.extraction.schema import load_schema
from esg.numbers import grouped
from esg.summarization.check import years

# a number not glued to the letters before it: the digits of "CO2e", "PM2.5" or "[C1]" are part
# of a name, not a value (nor is the rest of such a name read as a number of its own)
NUMBER = re.compile(r"(?<![A-Za-z\d.,])\d[\d,]*(?:\.\d+)?")

CALENDAR_YEAR = re.compile(r"\bCY\s?(\d{4}|\d{2})\b", re.IGNORECASE)

# a page number: never the start of a value ("p. 29, 12,952" names page 29 alone)
PAGE = r"\d{1,3}(?![\d%]|[.,]\d)"
# a reference to pages: "p. 29", "pp. 11, 30", "page 29"
PAGES = re.compile(rf"\b(?:pp?\.|pages?)\s*({PAGE}(?:\s*(?:,|–|-|and|&)\s*{PAGE})*)", re.IGNORECASE)
ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTH = rf"({'|'.join(MONTHS)})[a-z]*\.?"
DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
DAY_OF_MONTH = re.compile(rf"\b(?:{MONTH}\s+{DAY}|{DAY}\s+{MONTH})\b(?![.,]\d)", re.IGNORECASE)


def pages_named(text: str) -> list[str]:
    return [n for found in PAGES.findall(text) for n in re.findall(r"\d+", found)]


def without_dates(text: str, days: set[tuple[int, int]]) -> str:
    """The text with each ISO date, and each day of a month among `days`, left as its year or
    month alone."""

    def month(m: re.Match[str]) -> str:
        name, day = (m[1], m[2]) if m[1] else (m[4], m[3])
        return name if (MONTHS.index(name[:3].lower()) + 1, int(day)) in days else m[0]

    def iso(m: re.Match[str]) -> str:
        return m[1] if (int(m[2]), int(m[3])) in days else m[0]

    return DAY_OF_MONTH.sub(month, ISO_DATE.sub(iso, text))


def plain_numbers(text: str) -> list[str]:
    """The numbers `text` writes, without thousands separators, a year's label as its year ("FY25"
    is 2025, as the summaries' check reads it, E31; "CY50" is 2050)."""
    text = CALENDAR_YEAR.sub(lambda m: m[1] if len(m[1]) == 4 else f"20{m[1]}", years(text))
    return [n.rstrip(",").replace(",", "") for n in NUMBER.findall(text)]


def unsupported(answer: str, source: str, question: str) -> list[str]:
    """The numbers of the answer that neither the source text nor the question write, then the
    pages it names that the source does not."""
    days = {(int(m[2]), int(m[3])) for m in ISO_DATE.finditer(source)}
    given = without_dates(PAGES.sub(" ", source), days)
    known = set(plain_numbers(given)) | set(plain_numbers(question)) | set(grouped(given))
    known |= {n.rstrip("0").rstrip(".") for n in known if "." in n}
    out = []
    for n in plain_numbers(without_dates(PAGES.sub(" ", answer), days)):
        bare = n.rstrip("0").rstrip(".") if "." in n else n
        if n not in known and bare not in known:
            out.append(n)
    pages = set(pages_named(source)) | set(pages_named(question))
    out += [n for n in pages_named(answer) if n not in pages]
    return list(dict.fromkeys(out))


# words of a comparison: "the highest", "more than", "exceeds"
RANKS = re.compile(
    r"\b(?:(?:high|low|larg|small|great|bigg|few)(?:er|est)|most|least|more|less|exceed\w*)\b",
    re.IGNORECASE,
)
UNIT_WORDS = 4  # the longest unit written: "thousand metric tons CO2e"


def in_one_unit(answer: str) -> list[str]:
    """For an answer that ranks quantities written in different units: each quantity with its value
    in the standard unit of its dimension ("62,033 thousand m³ = 62,033,000 m3"); else nothing."""
    if not RANKS.search(answer):
        return []
    out: dict[str, None] = {}
    for dimension in load_schema().dimensions.values():
        factors: dict[str, float] = {}
        for found in NUMBER.finditer(answer):
            words = re.split(r"\s*[,;()]|\.(?:\s|$)", answer[found.end() :], maxsplit=1)[0].split()
            for n in range(min(UNIT_WORDS, len(words)), 0, -1):
                unit = " ".join(words[:n])
                if (factor := dimension.factor(unit)) is not None:
                    value = float(found[0].replace(",", "")) * factor
                    factors[f"{found[0]} {unit} = {value:,.10g} {dimension.unit}"] = factor
                    break
        if len(set(factors.values())) > 1:
            out |= dict.fromkeys(factors)
    return list(out)
