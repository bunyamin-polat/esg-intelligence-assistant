"""One extracted KPI value with its provenance. Every extraction method returns these records,
so the evaluation compares methods on equal terms and the app can highlight the source cell."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from esg.extraction.schema import Schema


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
    row: int  # -1 when no cell holds the value (an LLM wrote a number the table lacks)
    col: int
    bbox: tuple[float, float, float, float] | None  # the cell, PDF points, top-left origin
    cell_text: str
    label: str  # the row label as written
    method: str
    footnote: str | None = None  # the marker in the cell, e.g. "1"
    qualifier: str | None = None  # "<", "~" ...
    # "ghg_protocol", or "company_specific" for a company's own boundary such as Alphabet's
    # "Ambition-based" Scope 3; only the first is compared across companies (D49)
    boundary: str = "ghg_protocol"
    combined_with: tuple[str, ...] = ()  # other metrics reported in the same value (D49)
    flags: tuple[str, ...] = ()  # warnings from esg.extraction.checks; a value is never dropped

    @classmethod
    def at_cell(
        cls,
        schema: Schema,
        table: dict[str, Any],
        cell: dict[str, Any] | None,
        *,
        row: int,
        col: int,
        **fields: Any,
    ) -> Observation:
        """An observation cited at a table cell; the standard value is computed from the unit."""
        unit = fields.get("unit")
        value_std = None
        if unit is not None:
            value_std = schema.to_standard(fields["value"], unit, fields["metric"])
        return cls(
            value_std=value_std,
            page=table["page"],
            element_id=table["element_id"],
            row=row if cell else -1,
            col=col if cell else -1,
            bbox=tuple(cell["bbox"]) if cell and cell.get("bbox") else None,
            cell_text=cell["text"] if cell else "",
            **fields,
        )
