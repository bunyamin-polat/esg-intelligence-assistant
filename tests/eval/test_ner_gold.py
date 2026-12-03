"""NER gold files: their structure, and their mentions found in clean elements."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from esg import paths
from esg.eval.ner import NERGold, gold_spans, load_gold

GOLD_FILES = sorted((paths.EVAL / "ner").glob("*.yaml"))


@pytest.mark.parametrize("path", GOLD_FILES, ids=lambda p: p.stem)
def test_gold_file_loads(path: Path) -> None:
    gold = load_gold(path.stem)
    assert gold.doc_id == path.stem and gold.pages
    elements = set(gold.entities)
    assert all(r.element_id in elements for r in gold.relations), "a relation needs entities"


def element(n: int, text: str) -> dict:
    return {"element_id": f"#/texts/{n}", "page": 1, "type": "text", "text": text}


def gold(entities: dict, relations: list | None = None) -> NERGold:
    return NERGold.model_validate(
        {
            "doc_id": "r",
            "status": "draft",
            "pages": [1],
            "entities": entities,
            "relations": relations or [],
        }  # fmt: skip
    )


def test_every_whole_word_occurrence_is_a_mention_unless_inside_a_longer_name() -> None:
    g = gold(
        {
            "#/texts/1": [
                ["NVIDIA Earth-2", "product"],
                ["Earth-2", "product"],
                ["CI", "organization"],
            ]
        }
    )
    text = "NVIDIA Earth-2 powers Earth-2 forecasts. Conservation International (CI) in the CIty."
    spans = gold_spans(g, [element(1, text)])
    assert [(s.text, s.start) for s in spans] == [
        ("NVIDIA Earth-2", 0),
        ("Earth-2", 22),
        ("CI", 69),  # not the "CI" of "CIty"
    ]


def test_an_annotated_text_missing_from_its_element_is_an_error() -> None:
    g = gold({"#/texts/1": [["TSMC", "organization"]]})
    with pytest.raises(ValueError, match="TSMC"):
        gold_spans(g, [element(1, "Samsung makes wafers.")])


@pytest.mark.parametrize(
    "fields",
    [
        {"entities": {"#/texts/1": [["X", "brand"]]}},  # not a label
        {
            "entities": {"#/texts/1": [["X", "person"]]},
            "relations": [["#/texts/1", "X", "likes", "Y"]],
        },  # not a relation  # fmt: skip
    ],
)
def test_unknown_labels_and_relations_are_rejected(fields: dict) -> None:
    with pytest.raises(ValidationError):
        NERGold.model_validate({"doc_id": "r", "status": "draft", "pages": [1]} | fields)


@pytest.mark.skipif(not (paths.PROCESSED / "clean").exists(), reason="needs the clean output")
@pytest.mark.parametrize("path", GOLD_FILES, ids=lambda p: p.stem)
def test_every_gold_mention_is_in_the_clean_output(path: Path) -> None:
    from esg import viewer

    g = load_gold(path.stem)
    elements, _ = viewer.read_clean(g.doc_id)
    if not elements:
        pytest.skip(f"no clean output for {g.doc_id}")
    spans = gold_spans(g, elements)
    assert len(spans) >= sum(len(v) for v in g.entities.values())
