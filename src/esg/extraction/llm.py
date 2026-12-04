"""LLM methods of experiment E1. Prompts are files in prompts/, the model is in
configs/models.yaml (Ollama, temperature 0, output constrained to a JSON schema).

- `llm_mapper` (hybrid): the model names the metric each table row reports. Code reads the
  values from the year columns, finds the unit and checks each mapping: the row exists and the
  label the model quotes is that row's label. Numbers never come from the model.
- `llm_writer`: the model writes metric, year and value itself. Code converts the unit and looks
  for the number in the table to cite its cell; a number the table does not hold is ungrounded.

Both see the same tables as the rules: those whose header names years (`tables.layout`). The
model call is the one function `ask`, so tests replace it and run without Ollama.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Collection
from functools import cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from esg import paths
from esg.extraction.pdf_tables import readable
from esg.extraction.records import Observation
from esg.extraction.rules import match_metric
from esg.extraction.schema import Schema
from esg.extraction.tables import (
    Grid,
    Layout,
    group_rows_above,
    labels_agree,
    row_unit,
)
from esg.extraction.values import parse_value

MAPPER, WRITER = "llm_mapper", "llm_writer"
MODELS = paths.ROOT / "configs" / "models.yaml"
PROMPTS = paths.ROOT / "prompts"
Boundary = Literal["ghg_protocol", "company_specific"]


def model_config(role: str = "kpi_mapper") -> dict[str, Any]:
    return yaml.safe_load(MODELS.read_text(encoding="utf-8"))[role]


@cache
def output_models(metric_keys: tuple[str, ...]) -> tuple[type[BaseModel], type[BaseModel]]:
    """Pydantic models of the two answers; `metric` may only be one of the schema's keys."""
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

    class WrittenValue(BaseModel):
        label: str
        metric: Metric
        fiscal_year: int
        value: float
        unit: str
        boundary: Boundary

    class TableValues(BaseModel):
        values: list[WrittenValue]

    return TableRows, TableValues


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
    """The report's PDF from the manifest, if it is on disk."""
    from esg.ingestion.manifest import load_manifest

    report = next((r for r in load_manifest() if r.doc_id == doc_id), None)
    return report.pdf_path() if report and report.pdf_path().exists() else None


def prompt_file(method: str, config: dict[str, Any], prompt: str | None = None) -> str:
    """The prompt file for `method`: `prompt` if given, else the one configs/models.yaml names."""
    return prompt or config["prompts"][method]


def build_prompt(prompt: str, schema: Schema, doc_id: str, table: dict, grid: Grid) -> str:
    text = (PROMPTS / prompt).read_text(encoding="utf-8")
    fills = {
        "metrics": metric_lines(schema),
        "report": doc_id,
        "page": str(table["page"]),
        "section": " › ".join(table.get("section_path") or []) or "-",
        "table": table_text(grid),
    }
    for key, value in fills.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def ask(prompt: str, output: type[BaseModel], config: dict[str, Any]) -> BaseModel | None:
    """The model's answer parsed into `output`, or None when it does not parse."""
    from langchain_ollama import ChatOllama  # imported here: only the LLM runs need it

    llm = ChatOllama(
        model=config["model"],
        temperature=config["temperature"],
        num_ctx=config["num_ctx"],
        reasoning=config.get("reasoning"),
        seed=config.get("seed"),
        # an upper bound on the answer's tokens: a model caught repeating itself inside a JSON
        # string stops there, and the cut answer fails to parse instead of running for ever
        num_predict=config.get("num_predict"),
    )
    chain = llm.with_structured_output(output, method="json_schema", include_raw=True)
    return chain.invoke(prompt)["parsed"]


def checked_rows(
    answer: Any, grid: Grid, lay: Layout, schema: Schema, stats: Counter, one_row: bool
) -> list[Any]:
    """The mappings that pass the checks: the row exists below the header, and the model quotes
    its label. With `one_row`, a table reports each metric once per boundary: of several rows
    with values mapped to it, the one whose label is a schema label wins, else the first row."""
    passed = []
    for mapping in answer.rows:
        if mapping.row not in grid.rows or mapping.row <= lay.header_row:
            stats["rejected_no_row"] += 1
        elif not labels_agree(mapping.label, grid.text(mapping.row, 0)):
            stats["rejected_label"] += 1
        else:
            passed.append(mapping)
    if not one_row:
        return passed
    # A group row ("Category 1: ...") holds no values; it must not win over the row below it.
    passed = [m for m in passed if any(parse_value(grid.text(m.row, c)) for c in lay.years)]
    index = schema.label_index()
    best: dict[tuple[str, str], Any] = {}
    for mapping in sorted(passed, key=lambda m: m.row):
        key = (mapping.metric, mapping.boundary)
        named = match_metric(grid.text(mapping.row, 0), index) == mapping.metric
        kept_named = key in best and match_metric(grid.text(best[key].row, 0), index) == key[0]
        if key not in best or (named and not kept_named):  # first row, or a schema label wins
            best[key] = mapping
    stats["rejected_duplicate"] += len(passed) - len(best)
    return sorted(best.values(), key=lambda m: m.row)


def apply_rows(
    doc_id: str,
    table: dict,
    grid: Grid,
    lay: Layout,
    answer: Any,
    schema: Schema,
    stats: Counter,
    one_row: bool = True,
) -> list[Observation]:
    """Observations from the rows the model mapped, values read from the year columns."""
    out = []
    for mapping in checked_rows(answer, grid, lay, schema, stats, one_row):
        label = grid.text(mapping.row, 0)
        dimension = schema.dimensions[schema.metrics[mapping.metric].dimension]
        unit_cell = grid.text(mapping.row, lay.unit_col) if lay.unit_col is not None else ""
        groups = group_rows_above(grid, lay, mapping.row)
        for col, year in lay.years.items():
            cell = grid.cell(mapping.row, col)
            parsed = parse_value(cell["text"]) if cell else None
            if parsed is None:
                # digits but no single value (merged cells, "1.4M"): counted, so it is not silent
                if cell and any(ch.isdigit() for ch in cell["text"]):
                    stats["cells_not_read"] += 1
                continue
            unit = row_unit(dimension, parsed.percent, unit_cell, label, groups, mapping.unit)
            out.append(
                Observation.at_cell(
                    schema,
                    table,
                    cell,
                    row=mapping.row,
                    col=col,
                    doc_id=doc_id,
                    metric=mapping.metric,
                    fiscal_year=year,
                    value=parsed.value,
                    unit=unit,
                    label=label,
                    method=MAPPER,
                    footnote=parsed.footnote,
                    qualifier=parsed.qualifier,
                    boundary=mapping.boundary,
                    combined_with=tuple(mapping.combined_with),
                )
            )
    return out


def locate(grid: Grid, lay: Layout, label: str, year: int, value: float) -> tuple[int, int] | None:
    """The cell holding `value`: in the year's column of a row with that label, else anywhere."""
    year_cols = [col for col, y in lay.years.items() if y == year]
    rows = [r for r in grid.rows if labels_agree(label, grid.text(r, 0))]
    candidates = [(r, c) for r in rows for c in year_cols]
    candidates += [(r, c) for r in grid.rows for c in range(grid.n_cols)]
    for row, col in candidates:
        parsed = parse_value(grid.text(row, col))
        if parsed is not None and parsed.value == value:
            return row, col
    return None


def apply_values(
    doc_id: str,
    table: dict,
    grid: Grid,
    lay: Layout,
    answer: Any,
    schema: Schema,
    stats: Counter,
    one_row: bool = True,  # the mapper's rule; a writer's values are not rows
) -> list[Observation]:
    """Observations from the values the model wrote; each cited at the cell that holds it."""
    out = []
    for written in answer.values:
        dimension = schema.dimensions[schema.metrics[written.metric].dimension]
        unit = written.unit if dimension.factor(written.unit) is not None else None
        where = locate(grid, lay, written.label, written.fiscal_year, written.value)
        if where is None:
            stats["value_not_in_table"] += 1
        row, col = where or (-1, -1)
        out.append(
            Observation.at_cell(
                schema,
                table,
                grid.cell(row, col) if where else None,
                row=row,
                col=col,
                doc_id=doc_id,
                metric=written.metric,
                fiscal_year=written.fiscal_year,
                value=written.value,
                unit=unit,
                label=written.label,
                method=WRITER,
                boundary=written.boundary,
            )
        )
    return out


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
) -> list[Observation]:
    """Ask the model about every table with a year header (only on `pages`, if given). With
    `pdf_fallback`, a table that names no years is first rebuilt from the PDF's words (E4).
    `prompt`, `one_row`, `pdf_fallback` and `model` override configs/models.yaml, for
    experiments (E2-E4)."""
    stats = Counter() if stats is None else stats
    config = model_config()
    if model is not None:
        config["model"] = model
    prompt = prompt_file(method, config, prompt)
    one_row = config.get("one_row_per_metric", True) if one_row is None else one_row
    if pdf_fallback is None:
        pdf_fallback = config.get("pdf_fallback", False)
    pdf_path = pdf_of(doc_id) if pdf_fallback else None
    rows_model, values_model = output_models(tuple(schema.metrics))
    output, apply = (rows_model, apply_rows) if method == MAPPER else (values_model, apply_values)
    out = []
    for table in elements:
        if table["type"] != "table" or (pages is not None and table["page"] not in pages):
            continue
        found = readable(table, pdf_path)
        if found is None:
            stats["tables_without_years"] += 1
            continue
        table, grid, lay = found
        if table.get("source") == "pdf_words":
            stats["tables_rebuilt_from_pdf"] += 1
        start = time.perf_counter()
        answer = ask(build_prompt(prompt, schema, doc_id, table, grid), output, config)
        stats["llm_calls"] += 1
        stats["llm_seconds"] += round(time.perf_counter() - start, 1)
        if answer is None:
            stats["invalid_output"] += 1
            continue
        out.extend(apply(doc_id, table, grid, lay, answer, schema, stats, one_row))
    return out
