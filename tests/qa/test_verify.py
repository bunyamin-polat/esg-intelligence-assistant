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
