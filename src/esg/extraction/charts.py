"""Bar charts that print their values, read as tables.

Some values stand only in a chart: Micron's injury rate, with the years it restated. The PDF still
holds the words a chart draws, but not which bar a number belongs to, and their order misleads:
Micron's FY2025 chart gives "0.14 0.13 0.13" for a year, of which the first is the contractors'.

So the chart is read as a person reads it, by code: the years stand on an axis, a number belongs
to the year it stands at, and the colour of its bar says which series of the legend it is. The
result is a table like any other, one row per series and one column per year, `source: chart`,
each cell with the box of its number. The mapper then names the rows, as for tables, and the
search index holds the rows in place of the loose words (`in_place`).

A chart is left out unless it is sure (`read`): every number has the colour of one series, no
series has two numbers in a year, and at least two years have numbers. A chart without a legend is
read when each year has one number: its title names the only series. Of a stacked bar the numbers
on its parts are read, not the total printed beyond its end. Charts whose values are only drawn to
scale give nothing.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from esg import viewer
from esg.extraction.pdf_tables import Word, text_above, words_in
from esg.extraction.tables import year_of
from esg.extraction.values import parse_value

SOURCE = "chart"
DRAWN = ("figure_text", "picture_text")
TITLES = (*DRAWN, "section_header", "caption")
NOTES = ("text", "footnote", "caption")
SCALE = 2.0  # pixels per PDF point: a legend's mark is a few points wide
SAME = 36  # two colours are one when their channels differ by less in sum
Colour = tuple[int, int, int]


def apart(a: Colour, b: Colour) -> int:
    return sum(abs(x - y) for x, y in zip(a, b, strict=True))


def middle(w: Word) -> float:
    return (w.top + w.bottom) / 2


@dataclass(frozen=True)
class Axis:
    """Year labels in a line: beside each other under upright bars, or above each other beside
    lying ones."""

    years: tuple[tuple[Word, int], ...]
    lying: bool

    def place(self, w: Word) -> float:
        return middle(w) if self.lying else w.center

    def year_at(self, w: Word) -> int | None:
        """The year a number stands at: the nearest label's, up to half way to the next one (at
        the ends as far out as the other way), on the bars' side of the labels."""
        at = [(self.place(label), label, year) for label, year in self.years]
        here = self.place(w)
        n = min(range(len(at)), key=lambda k: abs(at[k][0] - here))
        place, label, year = at[n]
        towards = n + 1 if here > place else n - 1
        other = towards if 0 <= towards < len(at) else 2 * n - towards
        near = abs(place - here) <= abs(at[other][0] - place) / 2
        side = w.left > label.right if self.lying else w.bottom < label.top
        return year if near and side else None


def axes(words: Sequence[Word]) -> list[Axis]:
    """The lines of year labels, longest first, each label in one of them. Charts beside or under
    each other share a line: it is cut where a year comes again or the order turns."""
    years = [(w, y) for w in words if (y := year_of(w.text)) is not None]
    found = []
    for lying in (True, False):
        for first, _ in years:
            line = [
                (w, y) for w, y in years
                if abs(w.left - first.left if lying else middle(w) - middle(first)) < first.size / 2
            ]  # fmt: skip
            line.sort(key=lambda p: middle(p[0]) if lying else p[0].center)
            found += [Axis(tuple(run), lying) for run in runs(line)]
    out: list[Axis] = []
    used: set[int] = set()
    for axis in sorted(found, key=lambda a: -len(a.years)):
        ids = {id(w) for w, _ in axis.years}
        if not ids & used:
            used |= ids
            out.append(axis)
    return out


def runs(line: Sequence[tuple[Word, int]]) -> list[list[tuple[Word, int]]]:
    """The parts of a line whose years rise or fall throughout, of two or more."""
    out: list[list[tuple[Word, int]]] = []
    run: list[tuple[Word, int]] = []
    for w, year in line:
        order = [y for _, y in run] + [year]
        if len(set(order)) < len(order) or order not in (sorted(order), sorted(order)[::-1]):
            out.append(run)
            run = []
        run.append((w, year))
    return [r for r in [*out, run] if len(r) >= 2]


class Page:
    """A page's picture, asked for the colours beside a word."""

    def __init__(self, image: Image.Image) -> None:
        self.image = image.convert("RGB")

    def at(self, x: float, y: float) -> Colour:
        width, height = self.image.size
        px = min(max(int(x * SCALE), 0), width - 1), min(max(int(y * SCALE), 0), height - 1)
        return self.image.getpixel(px)  # type: ignore[return-value]

    def ground(self, w: Word) -> Colour:
        """The colour a word is printed on: what most of the points around its box show."""
        points = [(w.left - 1, w.top - 1), (w.right + 1, w.top - 1), (w.left - 1, w.bottom + 1),
                  (w.right + 1, w.bottom + 1), (w.center, w.top - 1)]  # fmt: skip
        seen = [self.at(x, y) for x, y in points]
        return max(seen, key=lambda c: sum(apart(c, o) < SAME for o in seen))

    def on_bar(self, w: Word, paper: Colour) -> bool:
        """Whether a number is printed on its bar, not beyond its end."""
        return apart(self.ground(w), paper) >= SAME

    def beside(self, w: Word, lying: bool, paper: Colour) -> Colour | None:
        """The colour of the bar a number stands at: the one it is printed on, else the first
        one towards the bar's foot (left of a lying bar's number, under an upright one's)."""
        if self.on_bar(w, paper):
            return self.ground(w)
        size = w.bottom - w.top

        def towards_foot(far: float) -> Colour:
            if lying:
                return self.at(w.left - far, middle(w))
            return self.at(w.center, w.bottom + far)

        for step in range(1, 9):
            if apart(towards_foot(step * size / 8), paper) >= SAME:
                return towards_foot((step + 1) * size / 8)  # further in: a bar's edge is a blend
        return None

    def stacked(self, w: Word, axis: Axis, paper: Colour) -> bool:
        """Whether the bar a number stands beyond has parts of several colours down to its foot:
        then the number is their total, of no single series."""
        label = min((y for y, _ in axis.years), key=lambda y: abs(axis.place(y) - axis.place(w)))
        start, end = (w.left, label.right) if axis.lying else (w.bottom, label.top)
        steps = [start + (end - start) * k / 60 for k in range(1, 60)]
        seen = [self.at(s, middle(w)) if axis.lying else self.at(w.center, s) for s in steps]
        parts: list[Colour] = []
        for a, b in zip(seen, seen[1:], strict=False):  # two points alike: a part, not an edge
            if (
                apart(a, b) < 12
                and apart(a, paper) >= SAME
                and all(apart(a, p) >= SAME for p in parts)
            ):
                parts.append(a)
        return len(parts) > 1

    def square(self, w: Word) -> bool:
        """Whether a filled mark stands left of a word: a stretch of one colour, which the thin
        strokes of the word before it do not make."""
        size, paper = w.bottom - w.top, self.ground(w)
        seen = [self.at(w.left - k * size / 10, middle(w)) for k in range(1, 18)]
        return any(
            apart(a, b) < 12 and apart(b, c) < 12 and apart(b, paper) >= SAME
            for a, b, c in zip(seen, seen[1:], seen[2:], strict=False)
        )

    def mark(self, w: Word) -> Colour | None:
        """The colour of the legend's mark left of a word, if there is one."""
        size, paper = w.bottom - w.top, self.ground(w)
        seen = [self.at(w.left - k * size / 10, middle(w)) for k in range(1, 18)]
        marks = [c for c in seen if apart(c, paper) >= SAME]
        return max(marks, key=lambda c: apart(c, paper)) if marks else None


def drawn_words(page: Sequence[dict[str, Any]], pdf: Path) -> list[tuple[Word, dict[str, Any]]]:
    """The words of a page's charts and pictures, each with the element it belongs to. They are
    read whole from the page: an element's box can cut a word ("6.7" to ".7")."""
    drawn = [e for e in page if e["type"] in DRAWN and e.get("bbox")]
    out = []
    for w in words_in(pdf, page[0]["page"], [0, 0, float("inf"), float("inf")]):
        for e in drawn:
            left, top, right, bottom = e["bbox"]
            if left <= w.center <= right and top <= middle(w) <= bottom:
                out.append((w, e))
                break
    return out


def title_of(page: Sequence[dict[str, Any]], box: list[float], legend: Sequence[str]) -> str:
    """The nearest text above a chart, over its width: its title."""
    left, top, right, _ = box
    above = [
        e for e in page
        if e["type"] in TITLES and e.get("bbox") and e["bbox"][3] <= top + 2
        and e["bbox"][0] < right and e["bbox"][2] > left
        and sum(c.isalpha() for c in e["text"]) >= 4 and e["text"] not in legend
    ]  # fmt: skip
    best = max(above, key=lambda e: e["bbox"][3], default=None)
    return best["text"].lstrip("# ").strip() if best else ""


def notes_of(page: Sequence[dict[str, Any]], box: list[float]) -> list[str]:
    """What is written under a chart, over its width: its notes, such as the basis of a rate."""
    left, _, right, bottom = box
    return [
        e["text"] for e in page
        if e["type"] in NOTES and e.get("bbox") and e["bbox"][1] >= bottom - 2
        and e["bbox"][1] <= bottom + (bottom - box[1])
        and e["bbox"][0] < right and e["bbox"][2] > left
    ]  # fmt: skip


def read(
    axis: Axis, words: Sequence[tuple[Word, dict[str, Any]]], page: Page, others: Sequence[Axis]
) -> tuple[dict[str, dict[int, Word]], list[float], list[str]] | None:
    """(series -> year -> its number, the chart's box, the legend) of the chart on an axis, or
    None when a number's series is not sure."""
    labels = {id(w) for a in [axis, *others] for w, _ in a.years}
    numbers, loose = [], []
    for w, _ in words:
        if id(w) in labels or parse_value(w.text) is None:
            continue
        year = axis.year_at(w)
        if year is None:
            loose.append(w)
        elif not any(between(axis, other, w) for other in others):  # else at another chart's axis
            numbers.append((w, year))
    if len({year for _, year in numbers}) < 2 or all(page.square(w) for w, _ in axis.years):
        return None  # years with marks are a legend: the bars stand for something else
    bounds = box_of([w for w, _ in numbers] + [w for w, _ in axis.years])
    legend: dict[str, Colour] = {}
    paper = page.ground(axis.years[0][0])
    seen: set[int] = set()
    for w, e in words:
        if id(e) in seen or parse_value(w.text) or year_of(w.text):
            continue
        seen.add(id(e))  # an element's first word: the legend's mark stands before it
        named = sum(c.isalpha() for c in e["text"]) >= 3 and near(w, bounds)
        colour = page.mark(w) if named else None
        if colour is not None:
            legend[e["text"]] = colour
            paper = page.ground(w)
    if not legend and any(inside(w, bounds) for w in loose):
        return None  # a number among them whose year is not known
    series = by_colour(numbers, legend, axis, page, paper) if legend else {"": alone(numbers)}
    if not series or not all(series.values()):
        return None
    used = [w for row in series.values() for w in row.values()] + [w for w, _ in axis.years]
    return series, box_of(used), list(legend)


def box_of(words: Sequence[Word]) -> list[float]:
    return [min(w.left for w in words), min(w.top for w in words),
            max(w.right for w in words), max(w.bottom for w in words)]  # fmt: skip


def inside(w: Word, box: list[float]) -> bool:
    return box[0] <= w.center <= box[2] and box[1] <= middle(w) <= box[3]


def near(w: Word, box: list[float]) -> bool:
    """Whether a word stands at a chart: in its box, or beside it by up to half its width, or above
    or under it by up to three quarters of its height."""
    left, top, right, bottom = box
    dx, dy = (right - left) / 2, 0.75 * (bottom - top)
    return left - dx <= w.left <= right + dx and top - dy <= middle(w) <= bottom + dy


def alone(numbers: Sequence[tuple[Word, int]]) -> dict[int, Word]:
    """The numbers of a chart with one series, or nothing when a year has two."""
    row = {year: w for w, year in numbers}
    return row if len(row) == len(numbers) else {}


def by_colour(
    numbers: Sequence[tuple[Word, int]],
    legend: dict[str, Colour],
    axis: Axis,
    page: Page,
    paper: Colour,
) -> dict[str, dict[int, Word]]:
    """The numbers by series, told by the colour of their bars; nothing when one is not sure."""
    series: dict[str, dict[int, Word]] = {}
    totals: set[int] = set()  # years with a number beyond a bar of several parts
    for w, year in numbers:
        colour = page.beside(w, axis.lying, paper)
        if colour is None:
            continue  # a number of the scale: it has no bar
        if not page.on_bar(w, paper) and page.stacked(w, axis, paper):
            totals.add(year)
            continue
        close = sorted((apart(colour, c), name) for name, c in legend.items())
        if close[0][0] >= SAME or (len(close) > 1 and close[1][0] < SAME):
            return {}  # of no series, or of two of one colour
        row = series.setdefault(close[0][1], {})
        if year not in row:
            row[year] = w
        else:
            return {}  # two numbers of one series in a year
    if any(name not in series for name in legend):
        return {}  # a series without a number: another's may be a total with it
    if any(year not in series[name] for year in totals for name in legend):
        return {}  # a total, or a line's number at a bar: only beside every part's it is told
    return {name: row for name, row in series.items() if len(row) >= 2}


def between(axis: Axis, other: Axis, w: Word) -> bool:
    """Whether another axis of the same direction stands between a number and its axis."""
    if axis.lying != other.lying or other.year_at(w) is None:
        return False
    if axis.lying:
        return other.years[0][0].left > axis.years[0][0].left
    return middle(other.years[0][0]) < middle(axis.years[0][0])


def as_table(
    n: int,
    page: Sequence[dict[str, Any]],
    axis: Axis,
    found: tuple[dict, list[float], list[str]],
    words: Sequence[tuple[Word, dict[str, Any]]],
) -> dict[str, Any]:
    """The chart as a table record: its title and years above, a row per series; `covers` lists
    the elements its words came from."""
    series, box, legend = found
    first = page[0]
    title = title_of(page, box, legend)
    used = {id(w) for row in series.values() for w in row.values()} | {id(w) for w, _ in axis.years}
    covers = [e for w, e in words if id(w) in used or e["text"] in series]
    path = [p for p in covers[0].get("section_path") or [] if p != title]
    years = sorted(axis.years, key=lambda y: y[1])
    cells: list[dict[str, Any]] = [{"row": 0, "col": 0, "text": title}]
    cells += [
        {"row": 0, "col": c, "text": w.text, "bbox": [w.left, w.top, w.right, w.bottom]}
        for c, (w, _) in enumerate(years, start=1)
    ]
    for r, (name, row) in enumerate(series.items(), start=1):
        cells.append({"row": r, "col": 0, "text": name or title})
        for c, (_, year) in enumerate(years, start=1):
            if year in row:
                w = row[year]
                bbox = [round(v, 1) for v in (w.left, w.top, w.right, w.bottom)]
                cells.append({"row": r, "col": c, "text": w.text, "bbox": bbox})
    return {
        "doc_id": first["doc_id"], "type": "table", "page": first["page"], "source": SOURCE,
        "element_id": f"#/charts/{first['page']}-{n}", "bbox": [round(v, 1) for v in box],
        "section_path": [*path, title] if title else path, "cells": cells,
        "above": text_above(page, box), "notes": notes_of(page, box), "text": title or "Chart",
        "covers": list(dict.fromkeys(e["element_id"] for e in covers)),
    }  # fmt: skip


GENERIC = {"total", "and", "the", "per", "in", "of", "our", "percentage", "percent", "rate", "use",
           "used", "global"}  # fmt: skip


def terms(texts: Sequence[str]) -> set[str]:
    return {w for t in texts for w in re.findall(r"[a-z]+", t.casefold())} - GENERIC


def about(chart: dict[str, Any], labels: Sequence[str]) -> bool:
    """Whether a chart's title or series share a word with one of the metrics' row labels: the
    model is not asked about a chart of revenue or training hours."""
    named = [c["text"] for c in chart["cells"] if c["col"] == 0]
    return bool(terms(named) & terms(labels))


def charts(elements: Sequence[dict[str, Any]], pdf: Path | None) -> list[dict[str, Any]]:
    """Every chart of a report that can be read for sure, as a table."""
    if pdf is None:
        return []
    pages: dict[int, list[dict[str, Any]]] = {}
    for e in elements:
        pages.setdefault(e["page"], []).append(e)
    out = []
    for number, page in sorted(pages.items()):
        if (
            len(
                {year_of(w) for e in page if e["type"] in DRAWN for w in e["text"].split()} - {None}
            )
            < 2
        ):
            continue
        words = drawn_words(page, pdf)
        lines = axes([w for w, _ in words])
        if not lines:
            continue
        picture = Page(viewer.render_page(pdf, number, SCALE))
        for n, axis in enumerate(lines, start=1):
            found = read(axis, words, picture, [a for a in lines if a is not axis])
            if found is not None:
                out.append(as_table(n, page, axis, found, words))
    return out


def in_place(elements: Sequence[dict[str, Any]], pdf: Path | None) -> list[dict[str, Any]]:
    """The elements with each chart that can be read as a table where its first word stood,
    instead of its words: out of place they put a number beside the wrong series."""
    found = charts(elements, pdf)
    covered = {i for chart in found for i in chart["covers"]}
    out: list[dict[str, Any]] = []
    for e in elements:
        out += [chart for chart in found if chart["covers"][0] == e["element_id"]]
        if e["element_id"] not in covered:
            out.append(e)
    return out
