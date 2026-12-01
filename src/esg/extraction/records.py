"""One extracted KPI value with its provenance. Every extraction method returns these records,
so the evaluation compares methods on equal terms and the app can highlight the source cell."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Observation:
    doc_id: str
    metric: str
    fiscal_year: int
    value: float  # as reported
    unit: str | None  # as written; None when no unit of the metric's dimension was found
    value_std: float | None  # in the metric's standard unit; None when the unit is unknown
    page: int
    element_id: str  # the table
    row: int
    col: int
    bbox: tuple[float, float, float, float] | None  # the cell, PDF points, top-left origin
    cell_text: str
    label: str  # the row label as written
    method: str
    footnote: str | None = None  # the marker in the cell, e.g. "1"
    qualifier: str | None = None  # "<", "~" ...
