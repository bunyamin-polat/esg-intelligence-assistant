"""Plausibility checks on the KPIs extracted from one report (Phase 3, step 7).

A check never drops a value: it adds a flag that the app shows next to the value, so a person
can look at the source cell. Flags:

- unit_unknown: no unit of the metric's dimension was found, so the value cannot be compared
- out_of_range: a share outside 0-100 %, a PUE outside 1-3
- total_mismatch: Scope 1 + Scope 2 (market-based) differs from the reported total by more
  than 1 % (also catches a footprint row read as that total)
- categories_exceed_total: the Scope 3 categories add up to more than Scope 3 by more than 1 %
- large_change: more than 3 times, or less than a third of, the value one year earlier
- conflicting_values: two tables of the report give different values for the same fact
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

from esg.extraction.records import Observation
from esg.extraction.schema import Schema

TOLERANCE = 0.01
CHANGE = 3.0
RANGES = {"percent": (0.0, 100.0), "ratio": (1.0, 3.0)}

Fact = tuple[str, int, str]  # metric, fiscal year, boundary


def differ(a: float, b: float, tolerance: float = TOLERANCE) -> bool:
    return abs(a - b) > tolerance * max(abs(a), abs(b), 1e-9)


def check(observations: list[Observation], schema: Schema) -> list[Observation]:
    """The observations of one report, each with the flags that apply to it."""
    flags: dict[int, set[str]] = defaultdict(set)
    facts: dict[Fact, list[int]] = defaultdict(list)
    for i, obs in enumerate(observations):
        if obs.value_std is None:
            flags[i].add("unit_unknown")
            continue
        low, high = RANGES.get(schema.metrics[obs.metric].dimension, (None, None))
        if low is not None and not low <= obs.value_std <= high:
            flags[i].add("out_of_range")
        facts[(obs.metric, obs.fiscal_year, obs.boundary)].append(i)

    value: dict[Fact, float] = {}
    for fact, indices in facts.items():
        values = [observations[i].value_std for i in indices]
        value[fact] = values[0]
        if any(differ(v, values[0], 1e-6) for v in values[1:]):
            for i in indices:
                flags[i].add("conflicting_values")

    def flag(names: list[Fact], name: str) -> None:
        for fact in names:
            for i in facts.get(fact, []):
                flags[i].add(name)

    periods = {(year, boundary) for _, year, boundary in facts}
    for year, boundary in periods:
        s1, s2, total = (
            (m, year, boundary) for m in ("scope1", "scope2_market", "scope1_2_market")
        )
        reported = s1 in value and s2 in value and total in value
        if reported and differ(value[s1] + value[s2], value[total]):
            flag([s1, s2, total], "total_mismatch")
        scope3 = ("scope3", year, boundary)
        categories = [f for f in value if f[0].startswith("scope3_cat") and f[1:] == scope3[1:]]
        added = sum(value[f] for f in categories)
        if scope3 in value and categories and added > value[scope3] * (1 + TOLERANCE):
            flag([scope3, *categories], "categories_exceed_total")

    for (metric, year, boundary), current in value.items():
        previous = value.get((metric, year - 1, boundary))
        if previous and current and not 1 / CHANGE <= current / previous <= CHANGE:
            flag([(metric, year, boundary)], "large_change")

    return [replace(obs, flags=tuple(sorted(flags[i]))) for i, obs in enumerate(observations)]
