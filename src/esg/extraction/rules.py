"""Baseline KPI mapper with plain rules (experiment E1).

A table row whose label equals one of the schema's labels (compared by `label_key`, with and
without the parenthesized parts) maps to that metric, and each year column gives one value.
There is deliberately nothing more: no context from group rows for the label, no fuzzy
matching. What this misses is what an LLM mapper has to earn its place with.
"""

from __future__ import annotations

from typing import Any

from esg.extraction.records import Observation
from esg.extraction.schema import Schema, label_key
from esg.extraction.tables import PARENS, Grid, find_unit, group_rows_above, layout
from esg.extraction.values import parse_value

METHOD = "rules"


def match_metric(label: str, index: dict[str, str]) -> str | None:
    return index.get(label_key(label)) or index.get(label_key(PARENS.sub(" ", label)))


def extract_table(
    doc_id: str, table: dict[str, Any], schema: Schema, index: dict[str, str]
) -> list[Observation]:
    grid = Grid.from_table(table)
    lay = layout(grid)
    if lay is None:
        return []
    out = []
    for row in grid.rows:
        label = grid.text(row, 0)
        metric = match_metric(label, index) if row > lay.header_row else None
        if metric is None:
            continue
        dimension = schema.dimensions[schema.metrics[metric].dimension]
        unit_cell = grid.text(row, lay.unit_col) if lay.unit_col is not None else ""
        groups = group_rows_above(grid, lay, row)
        for col, year in lay.years.items():
            cell = grid.cell(row, col)
            parsed = parse_value(cell["text"]) if cell else None
            if cell is None or parsed is None:
                continue
            if parsed.percent and dimension.factor("%") is not None:
                unit = "%"
            else:
                unit = find_unit(dimension, unit_cell, label, groups)
            out.append(
                Observation(
                    doc_id=doc_id,
                    metric=metric,
                    fiscal_year=year,
                    value=parsed.value,
                    unit=unit,
                    value_std=None
                    if unit is None
                    else schema.to_standard(parsed.value, unit, metric),
                    page=table["page"],
                    element_id=table["element_id"],
                    row=row,
                    col=col,
                    bbox=tuple(cell["bbox"]) if cell.get("bbox") else None,
                    cell_text=cell["text"],
                    label=label,
                    method=METHOD,
                    footnote=parsed.footnote,
                    qualifier=parsed.qualifier,
                )
            )
    return out


def extract(doc_id: str, elements: list[dict[str, Any]], schema: Schema) -> list[Observation]:
    """Observations from every table of a clean report."""
    index = schema.label_index()
    tables = (e for e in elements if e["type"] == "table")
    return [obs for table in tables for obs in extract_table(doc_id, table, schema, index)]
