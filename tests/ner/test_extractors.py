"""The extractors' parsing and grounding, and the E7 scoring; no model runs."""

import pytest

from esg.eval.ner import LABELS, NERGold, gold_spans, match_mentions, summary
from esg.ner import extractors as ex


def element(text: str, n: int = 1) -> dict:
    return {"element_id": f"#/texts/{n}", "page": 1, "type": "text", "text": text}


TEXT = "We're full members of the Responsible Business Alliance (RBA) and certified to ISO 14001."


def test_the_config_and_the_gold_sets_share_their_labels() -> None:
    assert tuple(ex.config()["labels"]) == LABELS


def test_the_dictionary_finds_known_names_and_iso_standards() -> None:
    result = ex.DictionaryExtractor().extract("nvidia_fy2025_sr", [element(TEXT)])
    assert {(m.text, m.label) for m in result.mentions} == {
        ("Responsible Business Alliance", "organization"),
        ("RBA", "organization"),
        ("ISO 14001", "standard"),
    }


def test_the_llm_extractor_keeps_only_names_the_text_has(monkeypatch) -> None:
    model = ex.llm_output_model()
    reply = model(
        entities=[
            {"text": "the Responsible Business Alliance", "label": "organization"},
            {"text": "RBA", "label": "organization"},
            {"text": "RE100", "label": "organization"},  # not in the text
        ]
    )
    monkeypatch.setattr("esg.extraction.llm.ask", lambda prompt, output, config: reply)
    extractor = ex.LLMExtractor(unit="element", context=False)
    assert "NVIDIA" in extractor.build_prompt("nvidia_fy2025_sr", "text")
    assert "Google" in extractor.build_prompt("alphabet_fy2025_er", "text")
    result = extractor.extract("nvidia_fy2025_sr", [element(TEXT)])
    assert [m.text for m in result.mentions] == ["Responsible Business Alliance", "RBA"]
    assert result.stats["ungrounded"] == 1
    raw = ex.LLMExtractor(unit="element", normalize=False, context=False).extract(
        "x_fy1_y", [element(TEXT)]
    )
    assert raw.mentions[0].text == "the Responsible Business Alliance"
    with pytest.raises(ValueError):
        model(entities=[{"text": "x", "label": "brand"}])


def test_a_page_is_read_at_once_and_its_names_found_in_each_element(monkeypatch) -> None:
    reply = ex.llm_output_model()(entities=[{"text": "RBA", "label": "organization"}])
    prompts = []
    monkeypatch.setattr(
        "esg.extraction.llm.ask", lambda prompt, output, config: prompts.append(prompt) or reply
    )
    elements = [element("We joined the RBA.", 1), element("The RBA audits suppliers.", 2)]
    elements.append(element("RBA again, on page 2.", 3) | {"page": 2})
    result = ex.LLMExtractor(unit="page", context=False).extract("nvidia_fy2025_sr", elements)
    assert len(prompts) == 2 and "We joined the RBA.\n\nThe RBA audits" in prompts[0]
    assert [m.element_id for m in result.mentions] == ["#/texts/1", "#/texts/2", "#/texts/3"]
    with pytest.raises(ValueError):
        ex.LLMExtractor(unit="section")


def test_a_failed_llm_answer_is_counted(monkeypatch) -> None:
    monkeypatch.setattr("esg.extraction.llm.ask", lambda prompt, output, config: None)
    result = ex.LLMExtractor(context=False).extract("nvidia_fy2025_sr", [element(TEXT)])
    assert result.mentions == [] and result.stats["invalid_output"] == 1


def test_mentions_score_exact_and_overlap_matches() -> None:
    g = NERGold.model_validate(
        {
            "doc_id": "r",
            "status": "draft",
            "pages": [1],
            "entities": {
                "#/texts/1": [
                    ["Responsible Business Alliance", "organization"],
                    ["RBA", "organization"],
                ]
            },
        }
    )
    spans = gold_spans(g, [element(TEXT)])
    whole = ex.Mention("#/texts/1", 26, 61, "Responsible Business Alliance (RBA)", "organization")
    exact = ex.Mention("#/texts/1", 57, 60, "RBA", "organization")
    counts = match_mentions([whole, exact], spans)["organization"]
    assert (counts["pred"], counts["gold"], counts["exact"], counts["overlap"]) == (2, 2, 1, 2)
    s = summary(match_mentions([whole, exact], spans))
    assert s["exact_f1"] == 0.5 and s["overlap_f1"] == 1.0


def test_an_unknown_extractor_is_an_error() -> None:
    with pytest.raises(ValueError):
        ex.make_extractor("spacy")


def test_a_second_call_describes_the_entities_the_first_found(monkeypatch) -> None:
    calls = []

    def ask(prompt, output, config):
        calls.append(output.__name__)
        if output.__name__ == "Extraction":
            return output(entities=[{"text": "RBA", "label": "organization"},
                                    {"text": "ISO 14001", "label": "standard"}])  # fmt: skip
        assert "- RBA (organization)" in prompt and "- ISO 14001 (standard)" in prompt
        with pytest.raises(ValueError):  # only listed names may be described
            output(entities=[{"text": "RE100", "context": "x"}])
        described = {"text": "RBA", "context": "industry coalition NVIDIA is a member of"}
        return output(entities=[described, {"text": "ISO 14001", "context": ""}])

    monkeypatch.setattr("esg.extraction.llm.ask", ask)
    result = ex.LLMExtractor(unit="page", context=True).extract("nvidia_fy2025_sr", [element(TEXT)])
    assert calls == ["Extraction", "Contexts"]
    assert result.contexts == {("organization", "RBA"): "industry coalition NVIDIA is a member of"}


def test_no_context_call_without_the_option(monkeypatch) -> None:
    calls = []
    reply = ex.llm_output_model()(entities=[{"text": "RBA", "label": "organization"}])
    monkeypatch.setattr(
        "esg.extraction.llm.ask", lambda p, output, c: calls.append(output.__name__) or reply
    )
    ex.LLMExtractor(unit="page", context=False).extract("nvidia_fy2025_sr", [element(TEXT)])
    assert calls == ["Extraction"]


def test_pages_read_in_parallel_give_the_same_entities_in_reading_order(monkeypatch) -> None:
    pages = [
        element(TEXT, 1) | {"page": 1},
        element("We report to CDP and RE100.", 2) | {"page": 2},
    ]

    def ask(prompt, output, config):
        if output.__name__ == "Extraction":
            names = (
                [("Responsible Business Alliance", "organization")]
                if "We report to CDP" not in prompt
                else [("CDP", "organization"), ("RE100", "organization")]
            )
            return output(entities=[{"text": n, "label": label} for n, label in names])
        listed = [line[2:].rsplit(" (", 1)[0] for line in prompt.splitlines()
                  if line.startswith("- ") and line.endswith(")")]  # fmt: skip
        return output(entities=[{"text": n, "context": f"named on its page: {n}"} for n in listed])

    monkeypatch.setattr("esg.extraction.llm.ask", ask)

    def run(workers: str) -> tuple:
        monkeypatch.setenv("ESG_LLM_PARALLEL_CALLS", workers)
        result = ex.LLMExtractor(unit="page", context=True).extract("nvidia_fy2025_sr", pages)
        return [(m.text, m.label) for m in result.mentions], result.contexts

    assert run("1") == run("2")
    assert [name for name, _ in run("2")[0]] == ["Responsible Business Alliance", "CDP", "RE100"]
