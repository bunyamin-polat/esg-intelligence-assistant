"""Every number of an answer against the text its model read (T184)."""

from esg.qa import verify


def test_numbers_are_checked_against_the_sources_and_the_question() -> None:
    source = "[F1] 12,952 MT CO2e · change +8.9% · p. 29"
    assert verify.unsupported("It was 12,952 MT, up 8.9%, on p. 29.", source, "In FY25?") == []
    assert verify.unsupported("Up 8.90% in 2025.", source, "What changed in 2025?") == []
    assert verify.unsupported("Up 9% to 13,000 MT.", source, "?") == ["9", "13000"]


def test_a_number_not_found_is_named_once() -> None:
    assert verify.unsupported("13,000 MT, then 13,000 MT again.", "12,952", "?") == ["13000"]


def test_names_with_digits_are_not_values_and_fiscal_years_are_years() -> None:
    source = "GHG Emissions (MT) › Scope 1: FY2025 12,952 · [C1] (p. 29)"
    assert verify.unsupported("Scope 1 was 12,952 MT CO2e in FY25 [C1].", source, "?") == []
    assert verify.unsupported("CH4 and PM2.5 were not reported.", "nothing", "?") == []
    assert verify.unsupported("Scope 1 was 12,952 in FY24.", source, "?") == ["2024"]


def test_a_page_number_or_a_periods_day_is_no_source_for_a_value() -> None:
    source = (
        "NVIDIA (nvidia): FY25 Report, FY2025, 2024-01-29 to 2025-01-26\n"
        "[C1] (p. 81) Scope 1: FY25 12,952\n[C2] (pp. 11, 30) We cut waste."
    )
    assert verify.unsupported("Scope 1 fell by 81%.", source, "?") == ["81"]
    assert verify.unsupported("It has 29 sites, 26 suppliers and 30 goals.", source, "?") == [
        "29", "26", "30",
    ]  # fmt: skip


def test_an_answer_may_name_the_pages_and_the_period_it_was_given() -> None:
    source = "FY2025, 2024-01-29 to 2025-01-26\n[C1] (pp. 11, 30) Scope 1: 12,952"
    said = "12,952 MT (pp. 11 and 30), from January 29, 2024 to 26 January 2025 (2024-01-29)."
    assert verify.unsupported(said, source, "?") == []
    assert verify.unsupported("See page 12, from 28 January 2024.", source, "?") == ["28", "12"]


def test_a_value_after_a_page_is_still_a_value() -> None:
    source = "Scope 1, NVIDIA 2025 · Report, p. 29, 12,952 MT CO2e"
    assert verify.unsupported("12,952 MT CO2e", source, "?") == []


def test_a_calendar_year_label_is_its_year() -> None:
    source = "Target, Micron: net-zero Scope 1 and 2 · by CY50"
    assert verify.unsupported("Micron aims for net zero by 2050.", source, "?") == []
    assert verify.unsupported("By CY2050, not CY40.", source, "?") == ["2040"]
