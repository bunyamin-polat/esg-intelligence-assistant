"""The LLM method of experiment E1: maps the rows of a report's KPI tables to metrics.

`llm_mapper` (hybrid): the model reads, code checks. The model names the metric each table row
reports and quotes what says so: the row's label, its unit, and whether it covers the whole company,
wherever the table or the text around it writes them. Code checks that the label is in that row and
the unit is written there, and copies the values from the year columns. Numbers never come from the
model. (E1-E4 also measured a writer, where the model wrote the values itself; it lost, and it is
in the `v0.10.0` tag.)

It sees the tables whose header names years (`tables.layout`). The prompt is a file in prompts/,
the model is in configs/models.yaml (temperature 0, output constrained to a JSON schema); the call
itself is `esg.llm.ask`.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from esg import llm
from esg.extraction import charts, counts, pdf_tables
from esg.extraction.checks import method_not_stated, neighbour, other_method, part_of_company
from esg.extraction.pdf_tables import carry_headers, readable
from esg.extraction.records import Observation
from esg.extraction.rules import match_metric
from esg.extraction.schema import Schema
from esg.extraction.tables import (
    Grid,
    Layout,
    group_rows_above,
    groups_of,
    header_of,
    label_col,
    row_unit,
    sections,
    unit_text,
)
from esg.extraction.values import parse_value

MAPPER = "llm_mapper"
Boundary = Literal["ghg_protocol", "company_specific"]
Covers = Literal["company", "country_or_region", "site_or_part"]


@cache
def output_model(metric_keys: tuple[str, ...]) -> type[BaseModel]:
    """The Pydantic model of the mapper's answer; `metric` may only be one of the schema's keys."""
    Metric = Literal[metric_keys]  # type: ignore[valid-type]

    class RowMapping(BaseModel):
        row: int
        label: str
        metric: Metric
        unit: str
        boundary: Boundary
        covers: Covers = "company"
        combined_with: list[Metric] = []

    class TableRows(BaseModel):
        rows: list[RowMapping]

    return TableRows


def metric_lines(schema: Schema) -> str:
    return "\n".join(
        f"- {m.key}: {m.name}. {m.definition} Typical labels: {'; '.join(m.labels)}."
        for m in schema.metrics.values()
    )


def table_text(grid: Grid) -> str:
    """Rows as "row N: cK: text | ...", a spanning cell once, empty cells left out."""
    lines = []
    for row in grid.rows:
        seen, parts = set(), []
        for col in range(grid.n_cols):
            cell = grid.cell(row, col)
            if cell is None or id(cell) in seen or not cell["text"].strip():
                continue
            seen.add(id(cell))
            parts.append(f"c{col}: {cell['text'].strip()}")
        if parts:
            lines.append(f"row {row}: " + " | ".join(parts))
    return "\n".join(lines)


def pdf_of(doc_id: str) -> Path | None:
    """The report's PDF from the manifest; None for a report the catalogue does not hold. A
    catalogued report whose PDF is not on disk fails here: without it, a garbled table is not
    rebuilt from the PDF's words (E4) and its values are lost without a word (T172)."""
    from esg.ingestion.manifest import load_reports

    report = next((r for r in load_reports() if r.doc_id == doc_id), None)
    if report is None:
        return None
    if not report.pdf_path().exists():
        raise FileNotFoundError(f"{doc_id}: its PDF is not on disk ({report.pdf_path()})")
    return report.pdf_path()


def prompt_file(method: str, config: dict[str, Any], prompt: str | None = None) -> str:
    """The prompt file for `method`: `prompt` if given, else the one configs/models.yaml names."""
    return prompt or config["prompts"][method]


def around(table: dict[str, Any]) -> list[str]:
    """The text above a table, and under a chart its notes."""
    return [*table.get("above", ()), *table.get("notes", ())]


def build_prompt(prompt: str, schema: Schema, doc_id: str, table: dict, grid: Grid) -> str:
    return llm.fill(
        prompt,
        metrics=metric_lines(schema),
        report=doc_id,
        page=table["page"],
        section=" › ".join(table.get("section_path") or []) or "-",
        around="\n".join(f"> {text}" for text in around(table)) or "-",
        table=table_text(grid),
    )


def boundary_of(mapping: Any, schema: Schema) -> str:
    """The boundary the model read, for emissions alone: the GHG Protocol draws none for energy or
    people, and the model called NVIDIA's U.S. injury rate company-specific."""
    emissions = schema.metrics[mapping.metric].dimension == "emissions"
    return mapping.boundary if emissions else "ghg_protocol"


@dataclass(frozen=True)
class Row:
    """A row the model mapped, with what the table says about it."""

    mapping: Any
    lay: Layout  # the header of the row's section
    col: int  # the column of its label
    label: str
    groups: list[str]  # what it belongs to, nearest first


def unit_of(
    grid: Grid, row: Row, percent: bool, schema: Schema, outside: Sequence[str] = ()
) -> str | None:
    """The unit of a value in the mapped row, if it is one of the metric's dimension: as the cell,
    the Unit column, the label, a group row or the text `outside` the table writes it, else as the
    row or that text say it in words ("based on 200,000 hours worked", "cases per 100 employees")
    or name the standard that sets it ("TRIR")."""
    dimension = schema.dimensions[schema.metrics[row.mapping.metric].dimension]
    unit_cell = unit_text(grid, row.lay, row.mapping.row)
    unit = row_unit(dimension, percent, unit_cell, row.label, row.groups, row.mapping.unit, outside)
    said = " ".join([unit_cell, row.label, *row.groups[:1], *outside])
    return dimension.implied_unit(said) if unit is None else unit


TOTAL = re.compile(r"\btotal\b", re.IGNORECASE)
PARTS = 3  # rows of one metric in a table: two may be a value and its restatement


def named(texts: Sequence[str], metric: str, schema: Schema) -> bool:
    """Whether one of `texts` is a schema label of the metric."""
    index = schema.label_index()
    return any(match_metric(text, index) == metric for text in texts)


def without_parts(rows: list[Row], schema: Schema, stats: Counter) -> list[Row]:
    """The rows without those of a breakdown that has no total: many rows of one group mapped to
    one metric, none of which is named as the metric or a total, are its parts (the Scope 3
    categories one by one, Broadcom), and any of them would pass for the whole."""
    groups: dict[tuple, list[Row]] = {}
    for row in rows:
        groups.setdefault((row.mapping.metric, *row.groups[:1]), []).append(row)
    out = []
    for (metric, *_), same in groups.items():
        whole = any(named([r.label], metric, schema) or TOTAL.search(r.label) for r in same)
        if len(same) >= PARTS and not whole:
            stats["rejected_parts"] += len(same)
        else:
            out += same
    return out


def checked_rows(
    answer: Any,
    grid: Grid,
    lay: Layout,
    schema: Schema,
    stats: Counter,
    one_row: bool,
    section: Sequence[str] = (),
    outside: Sequence[str] = (),
) -> list[Row]:
    """The mappings that pass the checks: the row exists below the header and is no header
    itself, a header above it says which year each column holds (`tables.sections`), a cell before
    its values says the label the model quotes, its values are not those of one site, and neither
    the row nor its table's `section` says it is a neighbour of the metric (women among managers, an
    illness rate) or goes by the other Scope 2 method. With `one_row`, a table reports each metric
    once per boundary: of several rows with values mapped to it, one in a unit of the metric wins
    over one that is not (Equinix's "% Renewable Energy" over its "Renewable Energy" in GWh), then
    one whose label or group row is a schema label of the metric, then a total, then the first; a
    breakdown without a total gives none (`without_parts`)."""
    found = sections(grid, lay)
    headers = {header for header, _ in found}
    passed: list[Row] = []
    for mapping in answer.rows:
        if mapping.row not in grid.rows or mapping.row <= lay.header_row:
            stats["rejected_no_row"] += 1
            continue
        row_lay = header_of(found, mapping.row)
        if mapping.row in headers or row_lay is None:
            stats["rejected_unread_section"] += 1
            continue
        col = label_col(grid, row_lay, mapping.row, mapping.label)
        if col is None:
            stats["rejected_label"] += 1
            continue
        label = grid.text(mapping.row, col)
        row = Row(mapping, row_lay, col, label, groups_of(grid, row_lay, mapping.row, col))
        near = [label, *row.groups[:1]]
        if mapping.covers == "site_or_part":
            stats["rejected_part_of_company"] += 1
        elif mapping.metric in OF_ELECTRICITY and share_of_all_energy(grid, row):
            stats["rejected_share_of_all_energy"] += 1
        elif mapping.metric in OF_ALL_ENERGY and part_of_energy(label):
            stats["rejected_part_of_energy"] += 1
        elif other_method(mapping.metric, [*near, *section]):
            stats["rejected_other_method"] += 1
        elif neighbour(mapping.metric, [*near, *section]):
            stats["rejected_neighbour"] += 1
        else:
            passed.append(row)
    if not one_row:
        return passed
    passed = without_parts(passed, schema, stats)
    # A group row ("Category 1: ...") holds no values; it must not win over the row below it.
    passed = [
        r for r in passed if any(parse_value(grid.text(r.mapping.row, c)) for c in r.lay.years)
    ]

    def rank(row: Row) -> tuple[bool, bool, bool]:
        values = [parse_value(grid.text(row.mapping.row, c)) for c in row.lay.years]
        units = [unit_of(grid, row, v.percent, schema, outside) for v in values if v]
        # its label or the group row it sits under: the "GHGP-aligned" row under "Total scope 3",
        # not the one under "Category 1" (E21)
        by_name = named([row.label, *row.groups[:1]], row.mapping.metric, schema)
        return any(u is not None for u in units), by_name, bool(TOTAL.search(row.label))

    best: dict[tuple[str, str], Row] = {}
    for row in sorted(passed, key=lambda r: r.mapping.row):
        key = (row.mapping.metric, boundary_of(row.mapping, schema))
        if key not in best or rank(row) > rank(best[key]):
            best[key] = row
    stats["rejected_duplicate"] += len(passed) - len(best)
    return sorted(best.values(), key=lambda r: r.mapping.row)


def as_set(
    cell: dict[str, Any] | None, table: dict[str, Any], pdf_path: Path | None, stats: Counter
) -> dict[str, Any] | None:
    """The cell with its text as the PDF sets it, where that splits its characters otherwise: a
    parser can glue a footnote mark drawn smaller and raised to its number ("3.31¹" read as
    "3.311"); the PDF keeps it apart ("3.31 1"). Only the splitting may change, never a
    character, so a box that also catches a neighbour's text changes nothing."""
    if cell is None or pdf_path is None or not cell.get("bbox") or table.get("source"):
        return cell  # a table rebuilt from the PDF's words already reads them so
    written = pdf_tables.cell_text(pdf_path, table["page"], cell["bbox"])
    if written == cell["text"] or written.replace(" ", "") != cell["text"].replace(" ", ""):
        return cell
    stats["cells_read_from_pdf"] += 1
    return cell | {"text": written}


def apply_rows(
    doc_id: str,
    table: dict,
    grid: Grid,
    lay: Layout,
    answer: Any,
    schema: Schema,
    stats: Counter,
    one_row: bool = True,
    pdf_path: Path | None = None,
) -> list[Observation]:
    """Observations from the rows the model mapped, values read from the year columns. With the
    PDF, a value cell is read from its characters (`as_set`). A total row left unmapped that adds
    up the table's Scope 1 and Scope 2 is read too (`scope_total`), and a share of women that the
    table gives as numbers of employees (`counts.shares`)."""
    out = []
    found = sections(grid, lay)
    mapped = set()
    section = (table.get("section_path") or [])[-1:]
    rows = checked_rows(answer, grid, lay, schema, stats, one_row, section, around(table))
    given = {row.mapping.metric for row in rows}
    for row in rows:
        mapping, label, groups = row.mapping, row.label, row.groups
        mapped.add(mapping.row)
        metric, flags = mapping.metric, ()
        if method_not_stated(metric, [label, *groups, *section]):
            flags = ("method_not_stated",)
            if metric == "scope2_location" and "scope2_market" not in given:
                metric = "scope2_market"  # one Scope 2 figure, see checks.method_not_stated
        topic = schema.metrics[metric].topic
        if mapping.covers != "company" or part_of_company(topic, [label, *groups[:1], *section]):
            flags += ("part_of_company",)
        for col, year in row.lay.years.items():
            cell = as_set(grid.cell(mapping.row, col), table, pdf_path, stats)
            parsed = parse_value(cell["text"]) if cell else None
            if parsed is None:
                # digits but no single value (merged cells, "1.4M"): counted, so it is not silent
                if cell and any(ch.isdigit() for ch in cell["text"]):
                    stats["cells_not_read"] += 1
                continue
            unit = unit_of(grid, row, parsed.percent, schema, around(table))
            out.append(
                Observation.at_cell(
                    schema,
                    table,
                    cell,
                    row=mapping.row,
                    col=col,
                    doc_id=doc_id,
                    metric=metric,
                    fiscal_year=year,
                    value=parsed.value,
                    unit=unit,
                    label=label,
                    method=charts.SOURCE if table.get("source") == charts.SOURCE else MAPPER,
                    footnote=parsed.footnote,
                    qualifier=parsed.qualifier,
                    boundary=boundary_of(mapping, schema),
                    combined_with=tuple(mapping.combined_with),
                    flags=flags,
                )
            )
    out += scope_total(doc_id, table, grid, found, out, mapped, schema, stats, pdf_path)
    computed = counts.shares(doc_id, table, grid, found, schema, section)
    stats["share_of_counts"] += len(computed)
    return out + computed


OF_ELECTRICITY = ("renewable_electricity_share",)  # its definition: electricity, not all energy
OF_ALL_ENERGY = ("energy_consumption",)  # its definition: fuels, electricity and heat
ELECTRIC = re.compile(r"electric", re.IGNORECASE)
ENERGY_USED = re.compile(  # "Energy consumption", "Total energy used", "Consumed energy"
    r"\benergy\b.*\b(consum|use)|\b(consum|use)\w*\b.*\benergy\b", re.IGNORECASE
)


def share_of_all_energy(grid: Grid, row: Row) -> bool:
    """Whether a share whose row and group rows do not say electricity sits in a table that
    reports all the energy used (a row of energy consumed, not electricity): then it is the
    renewable share of all energy, fuels and heat included, which the electricity metric is not
    (Nestle's "Energy consumed that is renewable energy (%)" beside "Energy consumption
    (gigajoules)"). A table whose consumption is electricity passes (Equinix's "% Renewable
    Energy" beside "Electricity Consumption")."""
    if any(ELECTRIC.search(t) for t in (row.label, *row.groups)):
        return False
    others = [grid.text(r, row.col) for r in grid.rows if r != row.mapping.row]
    return any(ENERGY_USED.search(t) and not ELECTRIC.search(t) for t in others)


ENERGY = re.compile(r"\benergy\b", re.IGNORECASE)
ASIDE = re.compile(r"\([^()]*\)")
DIRECT = re.compile(r"\b(direct|indirect)\b", re.IGNORECASE)


FUEL = re.compile(
    r"\b(natural gas|gas|gasoline|petrol|diesel|fuels?|fuel oil|propane|lpg|kerosene|coal|biogas|"
    r"steam|heating|cooling|solar|wind)\b",
    re.IGNORECASE,
)


def part_of_energy(label: str) -> bool:
    """Whether a row names a part of the energy used, not the total of fuels, electricity and heat:
    electricity or a fuel and not energy (Equinix's "Electricity Consumption", T124; Qualcomm's
    "Natural gas (Facilities)"; what stands in parentheses does not count, as in AMD's "Electricity
    (Indirect Energy, GWh)"), or direct or indirect energy alone (AMD's "Energy Use (Direct)")."""
    said = ASIDE.sub(" ", label)
    part = bool(ELECTRIC.search(label) or FUEL.search(said))
    if part and not ENERGY.search(said) and not (FUEL.search(said) and ELECTRIC.search(said)):
        return True
    return len({m.casefold() for m in DIRECT.findall(label)}) == 1


SUM_TOLERANCE = 0.005  # a reported total may round each part


def scope_total(
    doc_id: str,
    table: dict,
    grid: Grid,
    found: list,
    read: list[Observation],
    mapped: set[int],
    schema: Schema,
    stats: Counter,
    pdf_path: Path | None = None,
) -> list[Observation]:
    """The table's Scope 1 + 2 (market-based) total, from a row the model left unmapped whose
    label says total and whose values are, year by year, the sum of the Scope 1 and Scope 2
    market-based values read from the same table: Micron's "Total GHG". The sum proves what the
    label does not say. Every year with all three values must add up, and at least two must."""
    parts: dict[str, dict[int, float]] = {"scope1": {}, "scope2_market": {}}
    for o in read:
        if o.metric == "scope1_2_market" and o.boundary == "ghg_protocol":
            return []  # the model mapped the total itself
        if o.metric in parts and o.boundary == "ghg_protocol" and o.value_std is not None:
            parts[o.metric].setdefault(o.fiscal_year, o.value_std)
    years = set(parts["scope1"]) & set(parts["scope2_market"])
    if len(years) < 2:
        return []
    dimension = schema.dimensions[schema.metrics["scope1_2_market"].dimension]
    for row in grid.rows:
        label = grid.text(row, 0)
        row_lay = header_of(found, row)
        if row in mapped or row_lay is None or row <= row_lay.header_row or not TOTAL.search(label):
            continue
        unit_cell = unit_text(grid, row_lay, row)
        groups = group_rows_above(grid, row_lay, row)
        found_here, agree = [], 0
        for col, year in row_lay.years.items():
            cell = as_set(grid.cell(row, col), table, pdf_path, stats)
            parsed = parse_value(cell["text"]) if cell else None
            if parsed is None or year not in years:
                continue
            unit = row_unit(
                dimension, parsed.percent, unit_cell, label, groups, around=around(table)
            )
            value_std = schema.to_standard(parsed.value, unit, "scope1_2_market") if unit else None
            expected = parts["scope1"][year] + parts["scope2_market"][year]
            if value_std is None or abs(value_std - expected) > SUM_TOLERANCE * max(expected, 1):
                break  # one year that does not add up: not their total
            agree += 1
            found_here.append(
                Observation.at_cell(
                    schema,
                    table,
                    cell,
                    row=row,
                    col=col,
                    doc_id=doc_id,
                    metric="scope1_2_market",
                    fiscal_year=year,
                    value=parsed.value,
                    unit=unit,
                    label=label,
                    method=MAPPER,
                    footnote=parsed.footnote,
                    qualifier=parsed.qualifier,
                )  # fmt: skip
            )
        else:
            if agree >= 2:
                stats["total_by_sum"] += agree
                return found_here
    return []


def majority(answers: Sequence[Any], output: type[BaseModel]) -> Any:
    """One answer from several to the same table: the row mappings (row, metric, boundary) that
    more than half of them give, each as the first answer gave it. With one answer, that answer;
    None when no answer parsed."""
    if len(answers) == 1:
        return answers[0]
    parsed = [a for a in answers if a is not None]
    if not parsed:
        return None

    def key(m: Any) -> tuple:
        return (m.row, m.metric, m.boundary)

    counts = Counter(key(m) for a in parsed for m in {key(m): m for m in a.rows}.values())
    kept: dict[tuple, Any] = {}
    for a in parsed:
        for m in a.rows:
            if counts[key(m)] * 2 > len(answers) and key(m) not in kept:
                kept[key(m)] = m
    return output(rows=list(kept.values()))


def once(found: list[Observation]) -> list[Observation]:
    """Each cell's value once: two pieces of a table under one header both read the rows between
    the header and the lower piece. Of two readings of a cell the one with a unit counts: the
    share computed from a number of women, not the number the model took for a share."""
    out: dict[tuple, Observation] = {}
    for n, o in enumerate(found):
        key = (o.metric, o.fiscal_year, o.page, o.bbox or n)
        if key not in out or (out[key].value_std is None and o.value_std is not None):
            out[key] = o
    return list(out.values())


def extract(
    method: str,
    doc_id: str,
    elements: list[dict[str, Any]],
    schema: Schema,
    stats: Counter[str] | None = None,
    pages: Collection[int] | None = None,
    *,
    prompt: str | None = None,
    one_row: bool | None = None,
    pdf_fallback: bool | None = None,
    model: str | None = None,
    overrides: dict[str, Any] | None = None,
) -> list[Observation]:
    """Ask the model about every table with a year header (only on `pages`, if given). With
    `pdf_fallback`, a table that names no years is first rebuilt from the PDF's words (E4).
    `prompt`, `one_row`, `pdf_fallback`, `model` and the role settings in `overrides` (such as
    `providers`, `reasoning_effort`, `votes`) override configs/models.yaml, for experiments
    (E2-E4, E21)."""
    stats = Counter() if stats is None else stats
    config = llm.with_call_settings(llm.model_config(), "kpi") | (overrides or {})
    if model is not None:
        config["model"] = model
    prompt = prompt_file(method, config, prompt)
    one_row = config.get("one_row_per_metric", True) if one_row is None else one_row
    if pdf_fallback is None:
        pdf_fallback = config.get("pdf_fallback", False)
    pdf_path = pdf_of(doc_id) if pdf_fallback else None
    output, apply = output_model(tuple(schema.metrics)), apply_rows
    jobs = []
    drawn = [c for c in charts.charts(elements, pdf_path) if charts.about(c, schema.label_words())]
    stats["charts"] += len(drawn)
    for table in [*carry_headers(elements, pdf_path), *drawn]:
        if table["type"] != "table" or (pages is not None and table["page"] not in pages):
            continue
        found = readable(table, pdf_path)
        if found is None:
            stats["tables_without_years"] += 1
            continue
        table, grid, lay = found
        if table.get("source") == "pdf_words":
            stats["tables_rebuilt_from_pdf"] += 1
        jobs.append((table, grid, lay, build_prompt(prompt, schema, doc_id, table, grid)))
    votes = int(config.get("votes", 1)) if method == MAPPER else 1
    start = time.perf_counter()
    asked = [job for job in jobs for _ in range(votes)]
    replies = llm.in_parallel(
        lambda job: llm.ask(job[3], output, config), asked, llm.parallel_calls("kpi")
    )
    answers = [majority(replies[i : i + votes], output) for i in range(0, len(replies), votes)]
    stats["llm_calls"] += len(asked)
    stats["llm_seconds"] += round(time.perf_counter() - start, 1)  # the calls' wall time
    out = []
    for (table, grid, lay, _), answer in zip(jobs, answers, strict=True):
        if answer is None:
            stats["invalid_output"] += 1
            continue
        out.extend(apply(doc_id, table, grid, lay, answer, schema, stats, one_row, pdf_path))
    return once(out)
