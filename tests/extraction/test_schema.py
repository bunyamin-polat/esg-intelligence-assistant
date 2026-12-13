from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from esg import paths
from esg.extraction.schema import load_schema


def test_loads_the_project_schema_with_its_ten_core_metrics() -> None:
    schema = load_schema()
    kpis = [k for k, m in schema.metrics.items() if m.role == "kpi"]
    assert kpis == [
        "scope1", "scope2_market", "scope2_location", "scope3", "energy_consumption",
        "renewable_electricity_share", "water_withdrawal", "water_consumption",
        "waste_generated", "waste_diversion_rate",
    ]  # fmt: skip  # D102
    assert schema.metrics["scope1_2_market"].role == "check"
    assert (schema.metrics["scope3"].dimension, schema.metrics["scope3"].gri) == (
        "emissions",
        "305-3",
    )
    assert "on_track" in schema.target_statuses and "green_bond" in schema.instruments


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
