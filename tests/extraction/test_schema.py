from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from esg import paths
from esg.extraction.schema import load_schema


def test_loads_the_project_schema_with_its_thirteen_core_metrics() -> None:
    schema = load_schema()
    kpis = [k for k, m in schema.metrics.items() if m.role == "kpi"]
    assert kpis == [
        "scope1", "scope2_market", "scope2_location", "scope3", "energy_consumption",
        "renewable_electricity_share", "water_withdrawal", "water_consumption",
        "waste_generated", "waste_diversion_rate",
        "injury_rate", "women_workforce_share", "women_board_share",
    ]  # fmt: skip  # D102, D148
    assert {m.topic for m in schema.metrics.values()} >= {"climate", "social", "governance"}
    assert schema.metrics["scope1_2_market"].role == "check"
    assert (schema.metrics["scope3"].dimension, schema.metrics["scope3"].gri) == (
        "emissions",
        "305-3",
    )


@pytest.mark.parametrize(
    ("value", "unit", "metric", "expected"),
    [
        (12952, "MT CO2e", "scope1", 12952),
        (0.1, "mtCO 2 e", "scope1", 0.1),  # spaces left by a PDF subscript
        (16.1, "MMT CO2e", "scope3", 16_100_000),
        (16.1, "Mt CO₂e", "scope3", 16_100_000),  # megatonnes, not metric tons
        (12.11, "mmt CO₂e", "scope1", 12_110_000),  # Amazon FY21: million metric tons
        (1_791_764, "MTCO2-e", "scope1", 1_791_764),  # Micron
        (821_200, "MWh", "energy_consumption", 821_200),
        (2.5, "GWh", "energy_consumption", 2_500),
        (409_814, "m³", "water_withdrawal", 409_814),
        (1, "million gallons", "water_withdrawal", 3785.411784),
        (84, "%", "waste_diversion_rate", 84),
    ],
)
def test_converts_to_the_standard_unit(value, unit, metric, expected) -> None:
    assert load_schema().to_standard(value, unit, metric) == pytest.approx(expected)


def test_unknown_unit_converts_to_none() -> None:
    assert load_schema().to_standard(5, "furlongs", "water_withdrawal") is None


def broken_copy(tmp_path: Path, change) -> Path:
    raw = yaml.safe_load(paths.KPI_SCHEMA.read_text(encoding="utf-8"))
    change(raw)
    path = tmp_path / "kpi_schema.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


def test_rejects_a_label_shared_by_two_metrics(tmp_path: Path) -> None:
    def share(raw: dict) -> None:
        raw["metrics"]["scope3"]["labels"].append("scope 1")  # case does not matter

    with pytest.raises(ValidationError, match="belongs to scope1 and scope3"):
        load_schema(broken_copy(tmp_path, share))


def test_rejects_an_unknown_dimension(tmp_path: Path) -> None:
    def unknown(raw: dict) -> None:
        raw["metrics"]["energy_consumption"]["dimension"] = "efficiency"

    with pytest.raises(ValidationError, match="energy_consumption: unknown dimension"):
        load_schema(broken_copy(tmp_path, unknown))


@pytest.mark.parametrize(
    ("unit", "dimension", "expected"),
    [  # spellings no corpus report uses, read by the grammar, not by a list entry
        ("tCO2-eq", "emissions", 1),
        ("Metric Tons CO2e", "emissions", 1),
        ("thousand metric tons CO2e", "emissions", 1_000),
        ("Million Gallons", "water", 3785.411784),
        ("Thousand m 3", "water", 1_000),
        ("Percent", "percent", 1),
        ("Mt CO2e", "emissions", 1_000_000),  # megatonnes: case kept where it changes the unit
        ("MT CO2e", "emissions", 1),
        ("mt CO2e", "emissions", 1),
        ("mL", "water", None),  # a millilitre is no megalitre
        ("Mtons", "emissions", None),  # unclear: no unit rather than a guess
        ("Million tonnes", "emissions", 1_000_000),  # a mass alone: emissions are CO2e
        ("t", "emissions", 1),
        ("billions of gallons", "water", 3_785_411.784),  # Intel: the scale said in words
        ("per 200,000 work hours", "rate", 1),  # AMD: OSHA's basis, 100 people for a year
        ("per 200,000 hours worked", "rate", 1),
        ("per million hours worked", "rate", 0.2),  # Nestlé: the ILO's basis
        ("per 1,000,000 hours", "rate", 0.2),
        ("per 1,000 employees", "rate", None),
    ],
)
def test_units_are_read_in_any_spelling_that_means_the_same(unit, dimension, expected) -> None:
    factor = load_schema().dimensions[dimension].factor(unit)
    assert factor == (pytest.approx(expected) if expected is not None else None)


def test_a_rate_named_by_its_standard_has_that_standards_basis() -> None:
    rate = load_schema().dimensions["rate"]
    assert rate.implied_unit("OSHA recordable incident rate (U.S.) 3") == "per 200,000 hours"
    assert rate.implied_unit("TRIR") == "per 200,000 hours"
    assert rate.implied_unit("Injury rate") is None  # on which hours is not said
    assert load_schema().dimensions["water"].implied_unit("TRIR") is None


def test_rejects_an_implied_unit_the_dimension_does_not_know(tmp_path: Path) -> None:
    def unknown(raw: dict) -> None:
        raw["dimensions"]["rate"]["implied"]["LTIFR"] = "per 5 hours"

    with pytest.raises(ValidationError, match="per 5 hours"):
        load_schema(broken_copy(tmp_path, unknown))


def test_rejects_two_spellings_that_read_alike_with_other_factors(tmp_path: Path) -> None:
    def clash(raw: dict) -> None:
        raw["dimensions"]["water"]["units"]["M3"] = 1000  # reads like "m3", factor 1

    with pytest.raises(ValidationError, match="read alike"):
        load_schema(broken_copy(tmp_path, clash))
