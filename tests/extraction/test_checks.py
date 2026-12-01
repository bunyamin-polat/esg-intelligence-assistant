from esg.extraction.checks import check
from esg.extraction.records import Observation
from esg.extraction.schema import load_schema

SCHEMA = load_schema()


def obs(metric: str, year: int, value: float | None, boundary: str = "ghg_protocol", page=29):
    return Observation(
        doc_id="r",
        metric=metric,
        fiscal_year=year,
        value=value or 0,
        unit=None if value is None else "x",
        value_std=value,
        page=page,
        element_id="#/tables/1",
        row=1,
        col=1,
        bbox=None,
        cell_text="",
        label=metric,
        method="test",
        boundary=boundary,
    )


def flags_of(observations: list[Observation]) -> dict[tuple[str, int], tuple[str, ...]]:
    return {(o.metric, o.fiscal_year): o.flags for o in check(observations, SCHEMA)}


def test_a_consistent_report_gets_no_flags() -> None:
    found = [
        obs("scope1", 2025, 12952),
        obs("scope2_market", 2025, 0),
        obs("scope1_2_market", 2025, 12952),
        obs("scope3", 2025, 100),
        obs("scope3_cat1", 2025, 60),
        obs("scope3_cat2", 2025, 40),
        obs("renewable_electricity_share", 2025, 100),
        obs("pue", 2025, 1.09),
        obs("scope1", 2024, 11896),
    ]
    assert all(flags == () for flags in flags_of(found).values())


def test_flags_never_drop_a_value() -> None:
    found = [obs("scope1", 2025, None), obs("renewable_electricity_share", 2025, 779316)]
    checked = check(found, SCHEMA)
    assert len(checked) == 2 and checked[1].value_std == 779316
    assert [o.flags for o in checked] == [("unit_unknown",), ("out_of_range",)]


def test_a_footprint_row_read_as_scope_1_and_2_breaks_the_total() -> None:
    found = [  # Amazon p. 46: the Scope 1 + 2 + 3 footprint mapped to "Scope 1 and 2"
        obs("scope1", 2025, 15.37e6),
        obs("scope2_market", 2025, 3.74e6),
        obs("scope1_2_market", 2025, 80.85e6),
    ]
    assert set(flags_of(found).values()) == {("total_mismatch",)}


def test_categories_above_scope_3_are_flagged() -> None:
    found = [obs("scope3", 2025, 100), obs("scope3_cat1", 2025, 90), obs("scope3_cat2", 2025, 30)]
    assert set(flags_of(found).values()) == {("categories_exceed_total",)}
    other_boundary = [obs("scope3", 2025, 100), obs("scope3_cat1", 2025, 90, "company_specific")]
    assert set(flags_of(other_boundary).values()) == {()}


def test_a_large_change_from_the_previous_year_is_flagged() -> None:
    found = [obs("scope3_cat6", 2020, 180000), obs("scope3_cat6", 2021, 37000)]
    assert flags_of(found)[("scope3_cat6", 2021)] == ("large_change",)
    assert flags_of(found)[("scope3_cat6", 2020)] == ()
    dropped_to_zero = [obs("scope2_market", 2024, 40555), obs("scope2_market", 2025, 0)]
    assert set(flags_of(dropped_to_zero).values()) == {()}  # 100 % renewable is plausible


def test_two_tables_disagreeing_on_a_fact_are_flagged() -> None:
    found = [obs("scope1", 2025, 12952, page=29), obs("scope1", 2025, 12950, page=8)]
    assert [o.flags for o in check(found, SCHEMA)] == [("conflicting_values",)] * 2
