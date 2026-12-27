from dataclasses import replace

from esg.extraction.checks import check, not_a_share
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
        obs("renewable_electricity_share", 2025, 100),
        obs("scope1", 2024, 11896),
    ]
    assert all(flags == () for flags in flags_of(found).values())


def test_a_doubtful_value_is_kept_with_its_flag() -> None:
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


def test_a_large_change_from_the_previous_year_is_flagged() -> None:
    found = [obs("scope3", 2020, 180000), obs("scope3", 2021, 37000)]
    assert flags_of(found)[("scope3", 2021)] == ("large_change",)
    assert flags_of(found)[("scope3", 2020)] == ()
    dropped_to_zero = [obs("scope2_market", 2024, 40555), obs("scope2_market", 2025, 0)]
    assert set(flags_of(dropped_to_zero).values()) == {()}  # 100 % renewable is plausible


def test_two_tables_disagreeing_on_a_fact_are_flagged() -> None:
    found = [obs("scope1", 2025, 12952, page=29), obs("scope1", 2025, 12950, page=8)]
    assert [o.flags for o in check(found, SCHEMA)] == [("conflicting_values",)] * 2


def test_flags_given_while_the_table_was_read_are_kept() -> None:
    from dataclasses import replace

    read = replace(obs("scope2_market", 2025, 3.74), flags=("method_not_stated",))
    assert check([read], SCHEMA)[0].flags == ("method_not_stated",)


def test_a_scope_2_method_is_stated_by_the_row_or_a_group_above_it() -> None:
    from esg.extraction.checks import method_not_stated

    assert method_not_stated("scope2_market", ["Emissions from Purchased Electricity (Scope 2)"])
    assert not method_not_stated("scope2_market", ["Total", "Scope 2 (market-based)"])
    assert not method_not_stated("scope2_location", ["GHG Emissions: Scope 2 (location-based)"])
    assert not method_not_stated("scope1", ["Scope 1"])  # one method only


def test_a_share_read_with_no_unit_and_outside_0_to_100_is_dropped() -> None:
    """T187: Alphabet's renewable electricity in MWh, read as the renewable share."""
    amount = replace(obs("renewable_electricity_share", 2025, None), value=43586600.0)
    unitless_share = replace(obs("renewable_electricity_share", 2024, None), value=76.0)
    percent_out_of_range = obs("renewable_electricity_share", 2023, 120)
    amount_not_a_share = replace(obs("scope1", 2025, None), value=43586600.0)
    found = [amount, unitless_share, percent_out_of_range, amount_not_a_share]
    assert [not_a_share(o, SCHEMA) for o in found] == [True, False, False, False]
    assert flags_of(found) == {
        ("renewable_electricity_share", 2024): ("unit_unknown",),
        ("renewable_electricity_share", 2023): ("out_of_range",),
        ("scope1", 2025): ("unit_unknown",),
    }


def test_a_better_value_of_the_same_year_takes_the_place_of_a_weaker_one() -> None:
    """A chart's gives way to a table's, a computed one to a stated one, a country's to the
    whole company's; a year with the weaker value alone keeps it."""
    weak = {
        "chart": replace(obs("injury_rate", 2024, 0.2), method="chart"),
        "computed": replace(obs("injury_rate", 2024, 0.2), flags=("computed_share",)),
        "country": replace(obs("injury_rate", 2024, 0.2), flags=("part_of_company",)),
    }
    better = obs("injury_rate", 2024, 0.1)
    for weaker in weak.values():
        assert [o.value for o in check([weaker, better], SCHEMA)] == [0.1]
        assert [o.value for o in check([weaker], SCHEMA)] == [0.2]


def test_a_value_with_no_unit_takes_the_place_of_none_that_has_one() -> None:
    chart = replace(obs("injury_rate", 2024, 0.2), method="chart")
    no_unit = replace(obs("injury_rate", 2024, None), value=7.0)
    assert {o.value for o in check([chart, no_unit], SCHEMA)} == {0.2, 7.0}
    no_unit_either = replace(chart, value_std=None)
    assert [o.value for o in check([no_unit_either, no_unit], SCHEMA)] == [7.0]
