from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from esg import paths
from esg.extraction.schema import load_schema


def test_loads_the_project_schema_with_every_scope3_category() -> None:
    schema = load_schema()
    assert {"scope1", "scope2_market", "scope2_location", "scope3", "pue"} <= set(schema.metrics)
    categories = [k for k in schema.metrics if k.startswith("scope3_cat")]
    assert len(categories) == 15
    cat3 = schema.metrics["scope3_cat3"]
    name = "Fuel- and energy-related activities"
    assert cat3.labels == (f"Category 3: {name}", name)
    assert (cat3.dimension, cat3.gri, cat3.topic) == ("emissions", "305-3", "climate")
    assert schema.metrics["scope1_2_market"].role == "check"
    assert schema.metrics["scope1"].role == "kpi"
    assert "on_track" in schema.target_statuses and "green_bond" in schema.instruments


@pytest.mark.parametrize(
    ("value", "unit", "metric", "expected"),
    [
        (12952, "MT CO2e", "scope1", 12952),
        (0.1, "mtCO 2 e", "scope1", 0.1),  # spaces left by a PDF subscript
        (16.1, "MMT CO2e", "scope3", 16_100_000),
        (16.1, "Mt CO₂e", "scope3", 16_100_000),  # megatonnes, not metric tons
        (821_200, "MWh", "energy_consumption", 821_200),
        (2.5, "GWh", "energy_consumption", 2_500),
        (409_814, "m³", "water_withdrawal", 409_814),
        (1, "million gallons", "water_withdrawal", 3785.411784),
        (84, "%", "waste_diversion_rate", 84),
        (1.09, "", "pue", 1.09),
        (0.1, "mtCO 2 e/$M revenue", "ghg_intensity_revenue", 0.1),
        (93.0, "gCO2e/$", "ghg_intensity_revenue", 93.0),  # grams per $ = tons per $M
        (112.8, "grams of CO2e per $ of revenue", "ghg_intensity_revenue", 112.8),
        (6.3, "MWh/$M revenue", "energy_intensity_revenue", 6.3),
    ],
)
def test_converts_to_the_standard_unit(value, unit, metric, expected) -> None:
    assert load_schema().to_standard(value, unit, metric) == pytest.approx(expected)


def test_unknown_unit_converts_to_none() -> None:
    assert load_schema().to_standard(5, "furlongs", "water_withdrawal") is None
    # per dollar of gross merchandise sales, not revenue: not comparable, so not converted
    assert load_schema().to_standard(93, "gCO2e/$GMS", "ghg_intensity_revenue") is None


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
        raw["metrics"]["pue"]["dimension"] = "efficiency"

    with pytest.raises(ValidationError, match="pue: unknown dimension"):
        load_schema(broken_copy(tmp_path, unknown))
