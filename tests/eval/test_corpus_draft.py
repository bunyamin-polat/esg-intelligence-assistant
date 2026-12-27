"""Questions across reports drafted from the KPI store: the ranking, the values as written and the
wording; no database or network."""

from esg.eval import corpus_draft as draft
from esg.extraction.schema import load_schema

SCHEMA = load_schema()


def value(company: str, std: float, written: str, unit: str, year: int = 2025) -> dict:
    return {"doc_id": f"{company}_fy{year}_sr", "page": 1, "element_id": "#/tables/1",
            "cell_text": written, "footnote": None, "value": std, "value_std": std, "unit": unit,
            "year": year, "flags": [], "boundary": "ghg_protocol"}  # fmt: skip


def test_the_highest_value_ranks_first_whatever_the_metric() -> None:
    shares = {"amd": value("amd", 58, "58%", "%"), "nvidia": value("nvidia", 100, "100%", "%")}
    q = draft.compare_question(1, "renewable_electricity_share", shares, SCHEMA)
    assert q["key_facts"] == ["NVIDIA"]
    assert "highest renewable electricity share" in q["question"]
    assert "AMD: 58% (2025)" in q["answer"]  # the unit is not written twice


def test_kpi_names_read_inside_a_sentence() -> None:
    assert draft.kpi("energy_consumption", SCHEMA) == "energy consumption"
    assert draft.kpi("women_workforce_share", SCHEMA) == "share of women in the workforce"
    assert draft.kpi("renewable_electricity_share", SCHEMA) == "renewable electricity share"
    assert draft.kpi("scope2_market", SCHEMA) == "Scope 2 emissions (market-based)"


def test_a_zero_is_a_value_and_a_footnote_mark_is_not() -> None:
    zero = value("nvidia", 0.0, "0", "MT CO2e")
    assert draft.clean(zero)
    marked = value("nvidia", 12952, "12,952 1", "MT CO2e") | {"footnote": "1"}
    assert draft.written(marked) == "12,952 MT CO2e (2025)"
    assert not draft.clean(marked | {"flags": ["method_not_stated"]})
