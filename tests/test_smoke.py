import importlib

import pytest

SUBPACKAGES = [
    "ingestion",
    "parsing",
    "extraction",
    "indexing",
    "storage",
    "agent",
    "charts",
    "eval",
]


@pytest.mark.parametrize("name", SUBPACKAGES)
def test_subpackage_imports(name: str) -> None:
    assert importlib.import_module(f"esg.{name}")
