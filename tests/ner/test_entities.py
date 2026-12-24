"""Stage `entities`: grouping mentions into entities, and one report end to end with a stubbed
extractor."""

import json

from esg.ner import entities as stage
from esg.ner import spans
from esg.ner.extractors import Mention, Result

TEXT = "We joined the Responsible Business Alliance (RBA) in 2007. The RBA audits suppliers."
ELEMENTS = [
    {"element_id": "#/texts/1", "page": 3, "type": "text", "text": TEXT},
    {"element_id": "#/texts/2", "page": 5, "type": "list_item", "text": "- RBA and GRI."},
    {"element_id": "#/tables/0", "page": 5, "type": "table", "text": "| RBA |"},
]
MENTIONS = [
    Mention("#/texts/1", 14, 43, "Responsible Business Alliance", "organization"),
    Mention("#/texts/1", 45, 48, "RBA", "organization"),
    Mention("#/texts/1", 63, 66, "RBA", "organization"),
    Mention("#/texts/2", 2, 5, "RBA", "organization"),
    Mention("#/texts/2", 10, 13, "GRI", "standard"),
]


def test_an_abbreviation_in_brackets_joins_its_full_name() -> None:
    found = stage.group("nvidia_fy2025_sr", MENTIONS, ELEMENTS)
    assert [(e.label, e.name, e.aliases, e.pages) for e in found] == [
        ("organization", "Responsible Business Alliance", ["RBA"], [3, 5]),
        ("standard", "GRI", [], [5]),
    ]
    assert len(found[0].mentions) == 4 and found[0].mentions[3]["page"] == 5


def test_tables_are_not_read() -> None:
    assert [e["element_id"] for e in stage.in_scope(ELEMENTS)] == ["#/texts/1", "#/texts/2"]


def test_the_code_fingerprint_covers_how_names_are_found() -> None:
    assert spans in stage.CODE


class FakeExtractor:
    run_config = {"model": "m"}
    prompt_file = "ner_llm_v3.md"
    unit = "page"

    def __init__(self) -> None:
        self.read: list = []

    def extract(self, doc_id, elements):
        self.read += [e["element_id"] for e in elements]
        return Result(mentions=list(MENTIONS))


def test_a_report_gives_its_entities(tmp_path) -> None:
    clean = tmp_path / "clean"
    clean.mkdir()
    lines = "".join(json.dumps(e) + "\n" for e in ELEMENTS)
    (clean / "nvidia_fy2025_sr.jsonl").write_text(lines, encoding="utf-8")
    extractor = FakeExtractor()
    found, meta = stage.extract_report("nvidia_fy2025_sr", clean, extractor)
    assert extractor.read == ["#/texts/1", "#/texts/2"]
    assert (found[0].aliases, found[0].pages) == (["RBA"], [3, 5])
    assert meta["n_entities"] == 2 and meta["n_mentions"] == 5
    assert isinstance(meta["usage"], dict)  # the calls' tokens, cost, seconds and retries
    out = tmp_path / "entities"
    stage.write_outputs("nvidia_fy2025_sr", found, meta, out)
    written = (out / "nvidia_fy2025_sr.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(written[1])["name"] == "GRI"
    assert stage.is_up_to_date("nvidia_fy2025_sr", out, clean)
    (clean / "nvidia_fy2025_sr.jsonl").write_text(lines + "\n", encoding="utf-8")
    assert not stage.is_up_to_date("nvidia_fy2025_sr", out, clean)


def test_an_entity_takes_the_context_of_its_name_or_an_alias() -> None:
    contexts = {("organization", "RBA"): "industry coalition NVIDIA is a member of"}
    found = stage.group("nvidia_fy2025_sr", MENTIONS, ELEMENTS, contexts)
    rba, gri = found
    assert (
        rba.name == "Responsible Business Alliance"
        and rba.context == contexts[("organization", "RBA")]
    )
    assert gri.context == ""
