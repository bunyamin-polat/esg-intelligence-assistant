"""The extractors' parsing and grounding, and the E7 scoring; no model runs."""

import pytest

from esg.eval.ner import NERGold, gold_spans, match_mentions, match_relations, summary
from esg.ner import extractors as ex


def element(text: str, n: int = 1) -> dict:
    return {"element_id": f"#/texts/{n}", "page": 1, "type": "text", "text": text}


TEXT = "We're full members of the Responsible Business Alliance (RBA) and certified to ISO 14001."


def test_the_dictionary_finds_known_names_and_tells_held_iso_from_followed() -> None:
    result = ex.DictionaryExtractor().extract("nvidia_fy2025_sr", [element(TEXT)])
    assert {(m.text, m.label) for m in result.mentions} == {
        ("Responsible Business Alliance", "initiative"),
        ("RBA", "initiative"),
        ("ISO 14001", "certification"),
    }


def test_company_words_become_company() -> None:
    assert ex.head_name("We're") == "company" and ex.head_name("NVIDIA") == "company"
    assert ex.head_name("Jensen Huang") == "Jensen Huang"


def test_generative_names_are_kept_only_where_the_text_has_them(monkeypatch) -> None:
    answer = {
        "initiative": ["Responsible Business Alliance", "RE100"],
        "certification": ["ISO 14001"],
        "relations": [
            {"head": "We", "relation": "member_of", "tail": "Responsible Business Alliance"},
            {"head": "We", "relation": "member_of", "tail": "RE100"},
        ],
    }
    extractor = ex.NuExtractExtractor.__new__(ex.NuExtractExtractor)
    monkeypatch.setattr(extractor, "ask", lambda text: answer, raising=False)
    result = extractor.extract("nvidia_fy2025_sr", [element(TEXT)])
    assert {m.text for m in result.mentions} == {"Responsible Business Alliance", "ISO 14001"}
    assert result.relations == [
        ex.Relation("#/texts/1", "company", "member_of", "Responsible Business Alliance")
    ]
    assert (result.stats["ungrounded"], result.stats["ungrounded_relations"]) == (1, 1)


def test_the_llm_extractor_reads_its_schema(monkeypatch) -> None:
    model = ex.llm_output_model()
    reply = model(
        entities=[{"text": "RBA", "label": "initiative"}],
        relations=[{"head": "company", "relation": "member_of", "tail": "RBA"}],
    )
    monkeypatch.setattr("esg.extraction.llm.ask", lambda prompt, output, config: reply)
    extractor = ex.LLMExtractor()
    assert "NVIDIA" in extractor.build_prompt("nvidia_fy2025_sr", "text")
    assert "Google" in extractor.build_prompt("alphabet_fy2025_er", "text")
    result = extractor.extract("nvidia_fy2025_sr", [element(TEXT)])
    assert [m.text for m in result.mentions] == ["RBA"]
    assert result.relations[0].head == "company"
    with pytest.raises(ValueError):
        model(entities=[{"text": "x", "label": "brand"}], relations=[])


def gold(entities: dict, relations: list) -> NERGold:
    return NERGold.model_validate(
        {
            "doc_id": "r",
            "status": "draft",
            "pages": [1],
            "entities": entities,
            "relations": relations,
        }
    )


def test_mentions_score_exact_and_overlap_matches() -> None:
    g = gold(
        {"#/texts/1": [["Responsible Business Alliance", "initiative"], ["RBA", "initiative"]]}, []
    )
    spans = gold_spans(g, [element(TEXT)])
    whole = ex.Mention("#/texts/1", 26, 61, "Responsible Business Alliance (RBA)", "initiative")
    exact = ex.Mention("#/texts/1", 57, 60, "RBA", "initiative")
    counts = match_mentions([whole, exact], spans)["initiative"]
    assert (counts["pred"], counts["gold"], counts["exact"], counts["overlap"]) == (2, 2, 1, 2)
    s = summary(match_mentions([whole, exact], spans), match_relations([], []))
    assert s["exact_f1"] == 0.5 and s["overlap_f1"] == 1.0


def test_relations_match_by_accepted_names_and_company() -> None:
    g = gold(
        {"#/texts/1": [["RBA", "initiative"]]},
        [["#/texts/1", "company", "member_of", ["Responsible Business Alliance", "RBA"]]],
    )
    pred = [
        ex.Relation("#/texts/1", "company", "member_of", "the Responsible Business Alliance (RBA)")
    ]
    counts = match_relations(pred, g.relations)
    assert (counts["exact"], counts["overlap"]) == (0, 1)
    exact = [ex.Relation("#/texts/1", "company", "member_of", "RBA")]
    assert match_relations(exact, g.relations)["exact"] == 1


def test_an_unknown_extractor_is_an_error() -> None:
    with pytest.raises(ValueError):
        ex.make_extractor("spacy")
