"""The KPI schema in configs/kpi_schema.yaml: the metrics to extract and their units.

`load_schema()` reads the file and checks it:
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


# Where case changes a unit, it is spelt out before case is dropped: "Mt" and "Gt" are mega-
# and gigatonnes (while "MT" and "mt" are metric tons), "mL" is a millilitre ("ML" a megalitre).
CASED = [
    (re.compile(r"(?<![A-Za-z])Mt(?![a-z])"), "megatonne "),
    (re.compile(r"(?<![A-Za-z])Gt(?![a-z])"), "gigatonne "),
    (re.compile(r"(?<![A-Za-z])mL(?![a-z])"), "millilitre "),
]
CO2E = re.compile(r"CO2\s*-?\s*e(?:q(?:uivalent)?)?(?![a-z])", re.IGNORECASE)  # CO2-e, CO2 eq
PLURAL = re.compile(r"\b(ton|tonne|meter|metre|liter|litre|gallon)s\b")
SCALES = {"thousand": 1e3, "million": 1e6, "billion": 1e9}  # a word before a known unit
# "billions of gallons", "millions of" -> "billion gallons": the scale, said another way
SCALE_OF = re.compile(r"\b(thousand|million|billion)s?(?:\s+of)?\b", re.IGNORECASE)


def unit_form(unit: str) -> str:
    """A unit without what does not change it: spacing, case, a plural, the way "CO2e" is
    written ("MTCO2-e" = "mt CO2e", "Metric ton" = "metric tons", "tCO₂-eq" = "tCO2e"), the
    way a scale is said ("billions of gallons" = "billion gallons")."""
    text = SCALE_OF.sub(r"\1", CO2E.sub("CO2e", unit.translate(DIGITS)))
    for pattern, word in CASED:
        text = pattern.sub(word, text)
    return re.sub(r"\s+", "", PLURAL.sub(r"\1", text.casefold()))


class Dimension(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    unit: str  # the standard unit, used for storage and comparison
    units: dict[str, float]  # unit as written -> factor to the standard unit

    def forms(self) -> dict[str, float]:
        """`unit_form` of every unit the dimension lists -> its factor."""
        return {unit_form(u): f for u, f in self.units.items()}

    def factor(self, unit: str) -> float | None:
        """The factor from `unit` to the standard unit, or None for a unit the dimension does
        not know: the listed units in any spelling `unit_form` allows, each also after a scale
        word ("Thousand m 3" = 1,000 m3). Nothing is guessed beyond that."""
        form, known = unit_form(unit), self.forms()
        if form in known:
            return known[form]
        for word, scale in SCALES.items():
            rest = form.removeprefix(word)
            if rest != form and rest in known:
                return scale * known[rest]
        return None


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
            seen: dict[str, tuple[str, float]] = {}
            for unit, factor in dim.units.items():  # two spellings that read alike must agree
                other, other_factor = seen.setdefault(unit_form(unit), (unit, factor))
                if other_factor != factor:
                    raise ValueError(f"dimension {key}: {other!r} and {unit!r} read alike")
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


def load_schema(path: Path = paths.KPI_SCHEMA) -> Schema:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    metrics = {key: Metric(key=key, **spec) for key, spec in raw["metrics"].items()}
    return Schema(
        version=raw["version"],
        dimensions=raw["dimensions"],
        metrics=metrics,
        target_statuses=raw["targets"]["statuses"],
        instruments=raw["financial_commitments"]["instruments"],
    )
