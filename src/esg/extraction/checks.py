"""Plausibility checks on the KPIs extracted from one report (Phase 3, step 7).

A check adds a flag that the app shows next to the value, so a person can look at the source
cell. It drops one kind of value only: a share metric's value read with no unit and outside
0-100 is not a share but an amount from a row beside the share's (`not_a_share`; T187:
Alphabet's renewable electricity in MWh, read as its share in some runs). Flags:

- unit_unknown: no unit of the metric's dimension was found, so the value cannot be compared
- out_of_range: a share outside 0-100 %
- total_mismatch: Scope 1 + Scope 2 (market-based) differs from the reported total by more
  than 1 % (also catches a footprint row read as that total)
- large_change: more than 3 times, or less than a third of, the value one year earlier
- conflicting_values: two tables of the report give different values for the same fact
- method_not_stated: a Scope 2 value whose row, group rows and table title name no method
  (market- or location-based); set while the table is read (`method_not_stated`), as only
  then are the group rows known. Read as the method the model chose, usually market-based,
  which is what most reports give when they give one Scope 2 figure (Amazon)
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import replace

from esg.extraction.records import Observation
from esg.extraction.schema import Schema

TOLERANCE = 0.01
CHANGE = 3.0
RANGES = {"percent": (0.0, 100.0)}

Fact = tuple[str, int, str]  # metric, fiscal year, boundary
# The word a table must write for a metric that one of two methods defines (GHG Protocol Scope 2
# Guidance: market- and location-based).
METHOD_WORD = {
    "scope2_market": "market",
    "scope2_location": "location",
    "scope1_2_market": "market",
}


def method_not_stated(metric: str, texts: Iterable[str]) -> bool:
    """Whether `metric` depends on a method that none of `texts` (the row label, its group rows,
    the table title) names."""
    word = METHOD_WORD.get(metric)
    return word is not None and not any(word in text.casefold() for text in texts)


def differ(a: float, b: float, tolerance: float = TOLERANCE) -> bool:
    return abs(a - b) > tolerance * max(abs(a), abs(b), 1e-9)


def not_a_share(obs: Observation, schema: Schema) -> bool:
    """A share metric's value with no unit read and outside 0-100: an amount, not a share. A
    value with a percent unit outside the range stays, flagged `out_of_range`."""
    low, high = RANGES.get(schema.metrics[obs.metric].dimension, (None, None))
    return low is not None and obs.value_std is None and not low <= obs.value <= high


def check(observations: list[Observation], schema: Schema) -> list[Observation]:
    """The observations of one report, each with the flags that apply to it, besides those it
    got while its table was read; a share that is not a share is left out."""
    observations = [obs for obs in observations if not not_a_share(obs, schema)]
    flags: dict[int, set[str]] = defaultdict(set)
    facts: dict[Fact, list[int]] = defaultdict(list)
    for i, obs in enumerate(observations):
        flags[i].update(obs.flags)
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

    for (metric, year, boundary), current in value.items():
        previous = value.get((metric, year - 1, boundary))
        if previous and current and not 1 / CHANGE <= current / previous <= CHANGE:
            flag([(metric, year, boundary)], "large_change")

    return [replace(obs, flags=tuple(sorted(flags[i]))) for i, obs in enumerate(observations)]
