"""Unit tests for E27 NER repeat stability and three-model jury silver-set builder (offline)."""

from __future__ import annotations

import pytest

from esg.eval import ner_jury as nj
from esg.ner.extractors import LLMExtractor, Mention


def _m(el: str, start: int, end: int, text: str, label: str = "organization") -> Mention:
    return Mention(element_id=el, start=start, end=end, text=text, label=label)


def test_jaccard_and_all_runs_stability_scores() -> None:
    a = {("e1", 0, 4, "organization"), ("e1", 10, 15, "standard")}
    b = {("e1", 0, 4, "organization"), ("e1", 10, 15, "standard")}
    c = {("e1", 0, 4, "organization"), ("e2", 0, 5, "location")}
    assert nj.pairwise_jaccard([a, b]) == pytest.approx(1.0)
    assert nj.pairwise_jaccard([a, b, c]) == pytest.approx((1.0 + 1 / 3 + 1 / 3) / 3)
    assert nj.all_runs_stability([a, b, c]) == pytest.approx(1 / 3)


def test_agree_mentions_keeps_two_of_three_and_counts_votes() -> None:
    shared = _m("#/t/1", 0, 4, "SBTi", "organization")
    two = _m("#/t/1", 10, 19, "ISO 14001", "standard")
    one = _m("#/t/1", 25, 30, "Other", "organization")
    kept, hist = nj.agree_mentions(
        {"j1": [shared, two, one], "j2": [shared, two], "j3": [shared]},
        votes=2,
    )
    assert [(s.text, s.label) for s in kept] == [
        ("SBTi", "organization"),
        ("ISO 14001", "standard"),
    ]
    assert hist[3] == 1 and hist[2] == 1 and hist[1] == 1


def test_llm_extractor_strips_qwen_routing_for_other_models() -> None:
    qwen = LLMExtractor(context=False, providers=["deepinfra/fp8"], reasoning_effort="none")
    assert qwen.run_config["providers"] == ["deepinfra/fp8"]
    assert qwen.run_config["reasoning_effort"] == "none"
    assert qwen.run_config["quantizations"] == ["fp8"]

    gpt = LLMExtractor(context=False, model="openrouter:openai/gpt-6.2-sol")
    assert gpt.run_config["model"] == "openrouter:openai/gpt-6.2-sol"
    assert "quantizations" not in gpt.run_config
    assert "providers" not in gpt.run_config
