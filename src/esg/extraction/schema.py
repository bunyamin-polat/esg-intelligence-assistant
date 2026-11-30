"""The KPI schema in configs/kpi_schema.yaml: the metrics to extract and their units.

`load_schema()` reads the file, expands the 15 Scope 3 categories into metrics and checks it:
every metric names a known dimension, every dimension lists its own standard unit with factor
1, and no row label belongs to two metrics, even after dropping case and punctuation (the
rule-based mapper relies on that).
`Schema.to_standard()` converts a value as reported to the metric's standard unit.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, model_validator

from esg import paths

Topic = Literal["climate", "energy", "water", "waste"]

# Subscript and superscript digits, as PDFs set them in "CO₂e" or "m³".
DIGITS = str.maketrans("₀₁₂₃₄₅₆₇₈₉⁰¹²³⁴⁵⁶⁷⁸⁹", "01234567890123456789")


def label_key(label: str) -> str:
    """A row label reduced to lowercase letters and digits, so that punctuation and spacing do
    not matter: "Category 3: Fuel-and energy-related activities" matches
    "Category 3: Fuel- and energy-related activities"."""
    return re.sub(r"[^a-z0-9]", "", label.translate(DIGITS).casefold())


def unit_key(unit: str) -> str:
    """A unit as written, without spaces and with plain digits ("mtCO 2 e" -> "mtCO2e").
    Case is kept: "MT CO2e" is metric tons, "Mt CO2e" is megatonnes."""
    return re.sub(r"\s+", "", unit.translate(DIGITS))


class Dimension(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    unit: str  # the standard unit, used for storage and comparison
    units: dict[str, float]  # unit as written -> factor to the standard unit

    def factor(self, unit: str) -> float | None:
        key = unit_key(unit)
        return next((f for u, f in self.units.items() if unit_key(u) == key), None)


class Metric(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    key: str
    name: str
    topic: Topic
    definition: str
    labels: tuple[str, ...]
    dimension: str
    gri: str | None = None
    role: Literal["kpi", "check"] = "kpi"


class Schema(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: int
    dimensions: dict[str, Dimension]
    metrics: dict[str, Metric]
    target_statuses: tuple[str, ...]
    instruments: tuple[str, ...]

    @model_validator(mode="after")
    def _consistent(self) -> Schema:
        for key, dim in self.dimensions.items():
            if dim.factor(dim.unit) != 1:
                raise ValueError(f"dimension {key}: standard unit {dim.unit!r} needs factor 1")
        owner: dict[str, str] = {}
        for metric in self.metrics.values():
            if metric.dimension not in self.dimensions:
                raise ValueError(f"{metric.key}: unknown dimension {metric.dimension!r}")
            for label in metric.labels:
                other = owner.setdefault(label_key(label), metric.key)
                if other != metric.key:
                    raise ValueError(f"label {label!r} belongs to {other} and {metric.key}")
        return self

    def label_index(self) -> dict[str, str]:
        """label_key of every row label -> metric key."""
        return {label_key(label): m.key for m in self.metrics.values() for label in m.labels}

    def to_standard(self, value: float, unit: str, metric: str) -> float | None:
        """`value` in `unit` converted to the metric's standard unit; None for an unknown unit."""
        factor = self.dimensions[self.metrics[metric].dimension].factor(unit)
        return None if factor is None else value * factor


def scope3_category(n: int, name: str) -> Metric:
    return Metric(
        key=f"scope3_cat{n}",
        name=f"Scope 3 category {n}: {name}",
        topic="climate",
        definition=f"Scope 3 emissions in GHG Protocol category {n}, {name[0].lower()}{name[1:]}.",
        labels=(f"Category {n}: {name}", name),
        dimension="emissions",
        gri="305-3",
    )


def load_schema(path: Path = paths.KPI_SCHEMA) -> Schema:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    metrics = {key: Metric(key=key, **spec) for key, spec in raw["metrics"].items()}
    for n, name in raw.get("scope3_categories", {}).items():
        metric = scope3_category(int(n), name)
        metrics[metric.key] = metric
    return Schema(
        version=raw["version"],
        dimensions=raw["dimensions"],
        metrics=metrics,
        target_statuses=raw["targets"]["statuses"],
        instruments=raw["financial_commitments"]["instruments"],
    )
