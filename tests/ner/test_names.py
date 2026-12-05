"""Cleaning extracted names to the guidelines' boundaries (E8)."""

import pytest

from esg.ner.names import clean


@pytest.mark.parametrize(
    ("text", "label", "names"),
    [
        ("the Centre for Child Rights and Business", "organization",
         ["Centre for Child Rights and Business"]),
        ("Corporate Eco Forum (CEF)", "organization", ["Corporate Eco Forum", "CEF"]),
        ("Life and Building Safety (LABS) initiative", "organization",
         ["Life and Building Safety", "LABS"]),
        ("Global Reporting Initiative (GRI) Standards", "standard",
         ["Global Reporting Initiative", "GRI"]),
        ("Science Based Targets initiative (SBTi)", "organization",
         ["Science Based Targets initiative", "SBTi"]),
        ("Wellness4All program", "organization", ["Wellness4All"]),
        ("Santa Clara campus", "location", ["Santa Clara"]),
        ("Asia-Pacific region", "location", ["Asia-Pacific"]),
        ("Supplier Clean Energy Program", "organization", ["Supplier Clean Energy Program"]),
        ("Santa Clara (California)", "location", ["Santa Clara (California)"]),
        ("Founder and CEO", "role", ["Founder and CEO"]),
        ("iPhone", "product", ["iPhone"]),
        ("smartEn", "organization", ["smartEn"]),
        ("GRI.", "standard", ["GRI"]),
    ],
)  # fmt: skip
def test_names_are_cut_to_the_shortest_complete_name(text: str, label: str, names: list) -> None:
    assert clean(text, label) == names


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Industry coalition dedicated to responsible business conduct in global supply chains",
         "organization"),
        ("conservation organization", "organization"),
        ("A government-led initiative to strengthen corporate demand for carbon credits",
         "organization"),
    ],
)  # fmt: skip
def test_descriptions_are_not_names(text: str, label: str) -> None:
    assert clean(text, label) == []


def test_materials_and_technologies_may_be_lowercase() -> None:
    assert clean("recycled aluminum", "material") == ["recycled aluminum"]
    assert clean("closed-loop liquid cooling", "technology") == ["closed-loop liquid cooling"]
