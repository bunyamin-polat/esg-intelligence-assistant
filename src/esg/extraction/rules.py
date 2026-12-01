"""Baseline KPI mapper with plain rules (experiment E1).

A table row whose label equals one of the schema's labels (compared by `label_key`, with and
without the parenthesized parts) maps to that metric, and each year column gives one value.
There is deliberately nothing more: no context from group rows for the label, no fuzzy
matching. What this misses is what an LLM mapper has to earn its place with.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from typing import Any

from esg.extraction.records import Observation
from esg.extraction.schema import Schema, label_key
from esg.extraction.tables import PARENS, Grid, group_rows_above, layout, row_unit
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
            if parsed is None:
                continue
            out.append(
                Observation.at_cell(
                    schema,
                    table,
                    cell,
                    row=row,
                    col=col,
                    doc_id=doc_id,
                    metric=metric,
                    fiscal_year=year,
                    value=parsed.value,
                    unit=row_unit(dimension, parsed.percent, unit_cell, label, groups),
                    label=label,
                    method=METHOD,
                    footnote=parsed.footnote,
                    qualifier=parsed.qualifier,
                )
            )
    return out


def extract(
    doc_id: str,
    elements: list[dict[str, Any]],
    schema: Schema,
    stats: Counter[str] | None = None,
    pages: Collection[int] | None = None,
) -> list[Observation]:
    """Observations from every table of a clean report (only on `pages`, if given)."""
    index = schema.label_index()
    tables = [e for e in elements if e["type"] == "table" and (pages is None or e["page"] in pages)]
    return [obs for table in tables for obs in extract_table(doc_id, table, schema, index)]
