"""The LLM method of experiment E1: maps the rows of a report's KPI tables to metrics.

`llm_mapper` (hybrid): the model names the metric each table row reports. Code reads the values
from the year columns, finds the unit and checks each mapping: the row exists and the label the
model quotes is that row's label. Numbers never come from the model. (E1-E4 also measured a
writer, where the model wrote the values itself; it lost, and it is in the `v0.10.0` tag.)

It sees the same tables as the rules: those whose header names years (`tables.layout`). The prompt
is a file in prompts/, the model is in configs/models.yaml (temperature 0, output constrained to a
JSON schema); the call itself is `esg.llm.ask`.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Collection, Sequence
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
    header_of,
    labels_agree,
    row_unit,
    sections,
    unit_text,
)
from esg.extraction.values import parse_value

MAPPER = "llm_mapper"
Boundary = Literal["ghg_protocol", "company_specific"]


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


def build_prompt(prompt: str, schema: Schema, doc_id: str, table: dict, grid: Grid) -> str:
    return llm.fill(
        prompt,
        metrics=metric_lines(schema),
        report=doc_id,
        page=table["page"],
        section=" › ".join(table.get("section_path") or []) or "-",
        table=table_text(grid),
    )


def boundary_of(mapping: Any, schema: Schema) -> str:
    """The boundary the model read, for emissions alone: the GHG Protocol draws none for energy or
    people, and the model called NVIDIA's U.S. injury rate company-specific."""
    emissions = schema.metrics[mapping.metric].dimension == "emissions"
    return mapping.boundary if emissions else "ghg_protocol"


def unit_of(
    grid: Grid,
    lay: Layout,
    mapping: Any,
    percent: bool,
    schema: Schema,
    notes: Sequence[str] = (),
) -> str | None:
    """The unit of a value in the mapped row, if it is one of the metric's dimension: as the cell,
    the Unit column, the label or a group row writes it, else as the row or a chart's `notes` say
    it in words ("based on 200,000 hours worked") or name the standard that sets it ("TRIR")."""
    dimension = schema.dimensions[schema.metrics[mapping.metric].dimension]
    label, groups = grid.text(mapping.row, 0), group_rows_above(grid, lay, mapping.row)
    unit_cell = unit_text(grid, lay, mapping.row)
    unit = row_unit(dimension, percent, unit_cell, label, groups, mapping.unit)
    return dimension.implied_unit(" ".join([label, *groups[:1], *notes])) if unit is None else unit


def checked_rows(
    answer: Any,
    grid: Grid,
    lay: Layout,
    schema: Schema,
    stats: Counter,
    one_row: bool,
    section: Sequence[str] = (),
) -> list[Any]:
    """The mappings that pass the checks: the row exists below the header and is no header
    itself, a header above it says which year each column holds (`tables.sections`), the model
    quotes its label, and neither the row nor its table's `section` says it is a neighbour of the
    metric (women among managers, an illness rate). With `one_row`, a table reports each metric
    once per boundary: of several rows with values mapped to it, one in a unit of the metric wins
    over one that is not (Equinix's "% Renewable Energy" over its "Renewable Energy" in GWh), then
    one whose label or group row is a schema label of the metric, then the first."""
    found = sections(grid, lay)
    headers = {header for header, _ in found}
    passed = []
    for mapping in answer.rows:
        if mapping.row not in grid.rows or mapping.row <= lay.header_row:
            stats["rejected_no_row"] += 1
        elif mapping.row in headers or header_of(found, mapping.row) is None:
            stats["rejected_unread_section"] += 1
        elif not labels_agree(mapping.label, grid.text(mapping.row, 0)):
            stats["rejected_label"] += 1
        elif mapping.metric in OF_ELECTRICITY and share_of_all_energy(
            grid, header_of(found, mapping.row), mapping.row
        ):
            stats["rejected_share_of_all_energy"] += 1
        elif mapping.metric in OF_ALL_ENERGY and part_of_energy(grid.text(mapping.row, 0)):
            stats["rejected_part_of_energy"] += 1
        elif other_method(
            mapping.metric,
            [grid.text(mapping.row, 0), *group_rows_above(grid, lay, mapping.row)[:1]],
        ):
            stats["rejected_other_method"] += 1
        elif neighbour(
            mapping.metric,
            [grid.text(mapping.row, 0), *group_rows_above(grid, lay, mapping.row)[:1], *section],
        ):
            stats["rejected_neighbour"] += 1
        else:
            passed.append(mapping)
    if not one_row:
        return passed
    # A group row ("Category 1: ...") holds no values; it must not win over the row below it.
    passed = [
        m for m in passed
        if any(parse_value(grid.text(m.row, c)) for c in header_of(found, m.row).years)
    ]  # fmt: skip
    index = schema.label_index()

    def named(mapping: Any) -> bool:
        """Its label, or the group row it sits under, is a schema label of its metric: the
        "GHGP-aligned" row under "Total scope 3", not the one under "Category 1" (E21)."""
        labels = [grid.text(mapping.row, 0), *group_rows_above(grid, lay, mapping.row)[:1]]
        return any(match_metric(label, index) == mapping.metric for label in labels)

    def rank(mapping: Any) -> tuple[bool, bool]:
        row_lay = header_of(found, mapping.row)
        values = [parse_value(grid.text(mapping.row, c)) for c in row_lay.years]
        units = [unit_of(grid, row_lay, mapping, v.percent, schema) for v in values if v]
        return any(u is not None for u in units), named(mapping)

    best: dict[tuple[str, str], Any] = {}
    for mapping in sorted(passed, key=lambda m: m.row):
        key = (mapping.metric, boundary_of(mapping, schema))
        if key not in best or rank(mapping) > rank(best[key]):
            best[key] = mapping
    stats["rejected_duplicate"] += len(passed) - len(best)
    return sorted(best.values(), key=lambda m: m.row)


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
    rows = checked_rows(answer, grid, lay, schema, stats, one_row, section)
    given = {mapping.metric for mapping in rows}
    for mapping in rows:
        mapped.add(mapping.row)
        row_lay = header_of(found, mapping.row)  # the header of the row's section
        label = grid.text(mapping.row, 0)
        groups = group_rows_above(grid, row_lay, mapping.row)
        metric, flags = mapping.metric, ()
        if method_not_stated(metric, [label, *groups]):
            flags = ("method_not_stated",)
            if metric == "scope2_location" and "scope2_market" not in given:
                metric = "scope2_market"  # one Scope 2 figure, see checks.method_not_stated
        topic = schema.metrics[metric].topic
        if part_of_company(topic, [label, *groups[:1], *section]):
            flags += ("part_of_company",)
        for col, year in row_lay.years.items():
            cell = as_set(grid.cell(mapping.row, col), table, pdf_path, stats)
            parsed = parse_value(cell["text"]) if cell else None
            if parsed is None:
                # digits but no single value (merged cells, "1.4M"): counted, so it is not silent
                if cell and any(ch.isdigit() for ch in cell["text"]):
                    stats["cells_not_read"] += 1
                continue
            unit = unit_of(grid, row_lay, mapping, parsed.percent, schema, table.get("notes", ()))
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


def share_of_all_energy(grid: Grid, lay: Layout, row: int) -> bool:
    """Whether a share whose row and group rows do not say electricity sits in a table that
    reports all the energy used (a row of energy consumed, not electricity): then it is the
    renewable share of all energy, fuels and heat included, which the electricity metric is not
    (Nestle's "Energy consumed that is renewable energy (%)" beside "Energy consumption
    (gigajoules)"). A table whose consumption is electricity passes (Equinix's "% Renewable
    Energy" beside "Electricity Consumption")."""
    if any(ELECTRIC.search(t) for t in (grid.text(row, 0), *group_rows_above(grid, lay, row))):
        return False
    return any(
        r != row and ENERGY_USED.search(grid.text(r, 0)) and not ELECTRIC.search(grid.text(r, 0))
        for r in grid.rows
    )


ENERGY = re.compile(r"\benergy\b", re.IGNORECASE)
ASIDE = re.compile(r"\([^()]*\)")
DIRECT = re.compile(r"\b(direct|indirect)\b", re.IGNORECASE)


def part_of_energy(label: str) -> bool:
    """Whether a row names a part of the energy used, not the total of fuels, electricity and heat:
    electricity and not energy (Equinix's "Electricity Consumption", T124; what stands in
    parentheses does not count, as in AMD's "Electricity (Indirect Energy, GWh)"), or direct or
    indirect energy alone (AMD's "Energy Use (Direct)")."""
    electricity = bool(ELECTRIC.search(label)) and not ENERGY.search(ASIDE.sub(" ", label))
    return electricity or len({m.casefold() for m in DIRECT.findall(label)}) == 1


TOTAL = re.compile(r"\btotal\b", re.IGNORECASE)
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
            unit = row_unit(dimension, parsed.percent, unit_cell, label, groups)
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
