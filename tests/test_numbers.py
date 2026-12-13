import pytest

from esg.numbers import grouped


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("Energy consumption 76 824 313 GJ", ["76824313"]),  # Nestlé groups with spaces
        ("1'564'810 tonnes", ["1564810"]),  # Swiss style
        ("5 000.5 m3", ["5000.5"]),  # a narrow no-break space
        ("2021 2022 2023", []),  # years side by side are no number
        ("12,952 1", []),  # a value and its footnote mark
        ("FY25 4,5", []),
    ],
)
def test_numbers_grouped_by_spaces_are_read_whole(text: str, found: list[str]) -> None:
    assert grouped(text) == found
