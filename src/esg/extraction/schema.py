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

Topic = Literal["climate", "energy", "social"]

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
CO2E = re.compile(r"CO\s*2\s*-?\s*e(?:q(?:uivalent)?)?(?![a-z])", re.IGNORECASE)  # CO2-e, CO 2 eq
PLURAL = re.compile(r"\b(ton|tonne|meter|metre|liter|litre|gallon)s\b")
# "per 200,000 work hours", "based on 200,000 hours worked" -> the hours alone
PER_HOURS = re.compile(
    r"\b(?:per|based on)\s+(200,?000|1,?000,?000|(?:(?:1|one)\s+)?million)\b"
    r"[^()]*?\bhours?\b(?:\s+worked)?",
    re.IGNORECASE,
)
# "cases per 100 employees": OSHA's 200,000 hours are what 100 people work in a year
PER_PEOPLE = re.compile(
    r"\bper\s+100\s+(?:full[- ]time\s+)?(?:equivalent\s+)?"
    r"(?:employees|workers|team members|FTEs?)\b",
    re.IGNORECASE,
)
CO2E_FIRST = re.compile(
    r"^\s*CO2e\b[\s,(]*([A-Za-z][^()]*?)\)?\s*$", re.IGNORECASE
)  # "CO2e metric tons"
SCALES = {"thousand": 1e3, "million": 1e6, "billion": 1e9}  # a word before a known unit
# "billions of gallons", "millions of" -> "billion gallons": the scale, said another way
SCALE_OF = re.compile(r"\b(thousand|million|billion)s?(?:\s+of)?\b", re.IGNORECASE)


def hours(match: re.Match[str]) -> str:
    return "per 200000 hours" if match[1].startswith("200") else "per million hours"


def unit_form(unit: str) -> str:
    """A unit without what does not change it: spacing, case, a plural, the way "CO2e" is
    written ("MTCO2-e" = "mt CO2e", "CO2e metric tons" = "metric tons CO2e", "tCO₂-eq" = "tCO2e"),
    the
    way a scale is said ("billions of gallons" = "billion gallons"), the way hours worked are
    ("per 200,000 work hours" = "per 200,000 hours" = "per 100 employees")."""
    text = PER_HOURS.sub(hours, unit.translate(DIGITS))
    text = PER_PEOPLE.sub("per 200000 hours", text)
    text = CO2E_FIRST.sub(r"\1 CO2e", CO2E.sub("CO2e", text))
    text = SCALE_OF.sub(r"\1", text)
    for pattern, word in CASED:
        text = pattern.sub(word, text)
    return re.sub(r"\s+", "", PLURAL.sub(r"\1", text.casefold()))


class Dimension(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    unit: str  # the standard unit, used for storage and comparison
    units: dict[str, float]  # unit as written -> factor to the standard unit
    implied: dict[str, str] = {}  # a standard a row may name -> the unit it sets

    def implied_unit(self, text: str) -> str | None:
        """The unit of a row that writes it in words outside parentheses ("Injury rate per million
        hours worked", "cases per 100 employees") or names the standard that sets it ("TRIR")."""
        written = PER_HOURS.search(text) or PER_PEOPLE.search(text)
        if written and (factor := self.factor(written[0])) is not None:
            named = written[0][:3].casefold() == "per"  # else "based on 200,000 hours worked"
            return written[0] if named else next(u for u, f in self.units.items() if f == factor)
        for name, unit in self.implied.items():
            if re.search(rf"\b{re.escape(name)}\b", text, re.IGNORECASE):
                return unit
        return None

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

    @model_validator(mode="after")
    def _consistent(self) -> Schema:
        for key, dim in self.dimensions.items():
            if dim.factor(dim.unit) != 1:
                raise ValueError(f"dimension {key}: standard unit {dim.unit!r} needs factor 1")
            if unknown := [u for u in dim.implied.values() if dim.factor(u) is None]:
                raise ValueError(f"dimension {key}: implied unit not listed: {unknown}")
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

    def label_words(self) -> list[str]:
        """Every row label of every metric."""
        return [label for m in self.metrics.values() for label in m.labels]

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
    )
