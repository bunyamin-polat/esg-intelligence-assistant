"""Unit tests for the E19 semantic QA quality jury evaluator (no network calls)."""

from __future__ import annotations

import pytest

from esg.eval import qa_quality as qaq


def _judgment(
    claims: list[tuple[str, str]],
    faithfulness: str = "supported",
    relevancy: str = "relevant",
    problem: str = "",
) -> qaq.QAJudgment:
    return qaq.QAJudgment(
        claims=[qaq.ClaimVerdict(claim=c, verdict=v) for c, v in claims],
        faithfulness=faithfulness,  # type: ignore[arg-type]
        relevancy=relevancy,  # type: ignore[arg-type]
        problem=problem,
    )


def test_model_settings_strips_qwen_routing_for_other_models() -> None:
    base = {
        "model": "openrouter:qwen/qwen3.8-27b",
        "quantizations": ["fp8"],
        "providers": ["deepinfra/fp8"],
        "reasoning_effort": "none",
        "temperature": 0,
    }
    same = qaq.model_settings(base, None)
    assert same["quantizations"] == ["fp8"]
    assert same["providers"] == ["deepinfra/fp8"]

    other = qaq.model_settings(base, "openrouter:openai/gpt-6.2-sol")
    assert other["model"] == "openrouter:openai/gpt-6.2-sol"
    assert "quantizations" not in other
    assert "providers" not in other
    assert other["reasoning_effort"] == "low"


def test_summarize_verdicts_uses_majority_median_and_leave_self_out() -> None:
    verdicts = {
        "gpt-6.2-sol": _judgment(
            [("c1", "supported"), ("c2", "supported")], "supported", "relevant"
        ).model_dump(),
        "gemini-4-hydrogen": _judgment(
            [("c1", "supported"), ("c2", "not_supported")], "partly", "partial"
        ).model_dump(),
        "claude-sonnet-5.5": _judgment(
            [("c1", "supported"), ("c2", "not_supported")], "partly", "partial"
        ).model_dump(),
    }
    full = qaq.summarize_verdicts(verdicts)
    assert full["faithfulness_verdict"] == "partly"
    assert full["answer_faithful"] == 0.0
    assert full["at_least_partly"] == 1.0
    assert full["claim_faithfulness"] == pytest.approx(0.5)
    assert full["relevancy_verdict"] == "partial"
    assert full["answer_relevancy"] == pytest.approx(0.5)
    assert full["unanimous_faith"] == 0.0

    # Excluding gpt-6.2-sol leaves two unanimous jurors (both partly / partial / 0.5)
    no_self = qaq.summarize_verdicts(verdicts, exclude="gpt-6.2-sol")
    assert no_self["faithfulness_verdict"] == "partly"
    assert no_self["relevancy_verdict"] == "partial"
    assert no_self["claim_faithfulness"] == pytest.approx(0.5)
    assert no_self["unanimous_faith"] == 1.0


def test_judge_items_collects_verdicts_across_jurors_without_network() -> None:
    jurors = ("openrouter:openai/j1", "openrouter:google/j2", "openrouter:anthropic/j3")
    items = [
        {
            "id": "q01",
            "question": "What was Scope 1 in FY25?",
            "answer": "Scope 1 was 12,952 MT CO2e.",
            "found": True,
            "context_text": "[C1] Scope 1: 12,952 MT CO2e in FY25.",
        }
    ]
    replies = {
        "openrouter:openai/j1": _judgment([("Scope 1 was 12,952 MT CO2e", "supported")]),
        "openrouter:google/j2": _judgment([("Scope 1 was 12,952 MT CO2e", "supported")]),
        "openrouter:anthropic/j3": _judgment(
            [("Scope 1 was 12,952 MT CO2e", "supported"), ("Extra claim", "not_supported")],
            "partly",
            "relevant",
        ),
    }

    def fake_ask(prompt: str, schema: type, cfg: dict) -> qaq.QAJudgment:
        assert "12,952 MT CO2e" in prompt
        return replies[cfg["model"]]

    out = qaq.judge_items(items, jury=jurors, ask=fake_ask, workers=1)
    assert set(out["q01"]) == {"j1", "j2", "j3"}
    agg = qaq.summarize_verdicts(out["q01"])
    assert agg["faithfulness_verdict"] == "supported"
    assert agg["claim_faithfulness"] == pytest.approx(1.0)
    assert agg["relevancy_verdict"] == "relevant"


def test_aggregate_quality_computes_means_and_leave_self_out() -> None:
    rows = [
        {
            "correctness": 1.0,
            "claim_faithfulness": 1.0,
            "answer_faithful": 1.0,
            "answer_relevancy": 1.0,
            "no_self": {"claim_faithfulness": 0.9, "answer_faithful": 1.0, "answer_relevancy": 1.0},
        },
        {
            "correctness": 0.5,
            "claim_faithfulness": 0.5,
            "answer_faithful": 0.0,
            "answer_relevancy": 0.5,
            "no_self": {"claim_faithfulness": 0.5, "answer_faithful": 0.0, "answer_relevancy": 0.5},
        },
    ]
    means = qaq.aggregate_quality(rows, self_juror="gpt-6.2-sol")
    assert means["correctness"] == pytest.approx(0.75)
    assert means["claim_faithfulness"] == pytest.approx(0.75)
    assert means["claim_faithfulness_no_self"] == pytest.approx(0.7)
    assert means["answer_faithful_no_self"] == pytest.approx(0.5)


def test_judge_context_includes_report_periods_seen_by_answerer() -> None:
    single = qaq.judge_context(["nvidia_fy2025_sr"], "chain", "[C1] (p. 29) Scope 1: 12,952")
    assert "### Reports in scope" in single
    assert "FY2025" in single
    assert "[C1] (p. 29) Scope 1: 12,952" in single

    multi = qaq.judge_context(["amd_fy2025_crr", "nvidia_fy2025_sr"], "graph", "facts")
    assert "### Reports in scope" in multi
    assert "AMD" in multi and "NVIDIA" in multi
