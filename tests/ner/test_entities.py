"""Stage `entities`: grouping mentions into entities, and one report end to end with a stubbed
extractor and definer."""

import json

from esg.ner import entities as stage
from esg.ner.definitions import Definition
from esg.ner.extractors import Mention, Result

TEXT = "We joined the Responsible Business Alliance (RBA) in 2007. The RBA audits suppliers."
ELEMENTS = [
    {"element_id": "#/texts/1", "page": 3, "type": "text", "text": TEXT},
    {"element_id": "#/texts/2", "page": 5, "type": "list_item", "text": "- RBA and GRI."},
    {"element_id": "#/tables/0", "page": 5, "type": "table", "text": "| RBA |"},
]
MENTIONS = [
    Mention("#/texts/1", 14, 43, "Responsible Business Alliance", "initiative"),
    Mention("#/texts/1", 45, 48, "RBA", "initiative"),
    Mention("#/texts/1", 63, 66, "RBA", "initiative"),
    Mention("#/texts/2", 2, 5, "RBA", "initiative"),
    Mention("#/texts/2", 10, 13, "GRI", "standard"),
]


def test_an_abbreviation_in_brackets_joins_its_full_name() -> None:
    found = stage.group("nvidia_fy2025_sr", MENTIONS, ELEMENTS)
    assert [(e.label, e.name, e.aliases, e.pages) for e in found] == [
        ("initiative", "Responsible Business Alliance", ["RBA"], [3, 5]),
        ("standard", "GRI", [], [5]),
    ]
    assert len(found[0].mentions) == 4 and found[0].mentions[3]["page"] == 5


def test_tables_are_not_read() -> None:
    assert [e["element_id"] for e in stage.in_scope(ELEMENTS)] == ["#/texts/1", "#/texts/2"]


class FakeExtractor:
    run_config = {"model": "m"}
    prompt_file = "ner_llm_v2.md"
    unit = "page"

    def __init__(self) -> None:
        self.read: list = []

    def extract(self, doc_id, elements):
        self.read += [e["element_id"] for e in elements]
        return Result(mentions=list(MENTIONS))


class FakeDefiner:
    def __init__(self) -> None:
        self.asked: list = []

    def define(self, entities, cache):
        self.asked += entities
        return [
            Definition(e.label, e.name, f"{e.name} is ...", "wikipedia", "u", "", None, "d")
            for e in entities
        ]


def test_a_report_gives_entities_with_their_definitions(tmp_path) -> None:
    clean = tmp_path / "clean"
    clean.mkdir()
    lines = "".join(json.dumps(e) + "\n" for e in ELEMENTS)
    (clean / "nvidia_fy2025_sr.jsonl").write_text(lines, encoding="utf-8")
    extractor, definer = FakeExtractor(), FakeDefiner()
    found, meta = stage.extract_report("nvidia_fy2025_sr", {}, clean, extractor, definer)
    assert extractor.read == ["#/texts/1", "#/texts/2"]
    rba = definer.asked[0]
    assert rba.aliases == ("RBA",) and [p for p, _ in rba.passages] == [3, 5]
    assert found[0].description == "Responsible Business Alliance is ..."
    assert meta["n_entities"] == 2 and meta["sources"] == {"wikipedia": 2, "report": 0, "none": 0}
    out = tmp_path / "entities"
    stage.write_outputs("nvidia_fy2025_sr", found, meta, out)
    assert stage.read_entities("nvidia_fy2025_sr", out)[1]["name"] == "GRI"
    assert stage.is_up_to_date("nvidia_fy2025_sr", out, clean)
    (clean / "nvidia_fy2025_sr.jsonl").write_text(lines + "\n", encoding="utf-8")
    assert not stage.is_up_to_date("nvidia_fy2025_sr", out, clean)
