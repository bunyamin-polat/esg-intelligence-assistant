"""A jury of three model families asked about an answer of the app (T180)."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from esg import llm
from esg.qa import jury

NVIDIA = "nvidia_fy2025_sr"
CONTEXT = "[C1] (p. 29) Scope 1 emissions: 12,952 MT CO2e in FY2025."


def judgment(faithfulness: str, relevancy: str = "relevant", problem: str = "") -> jury.Judgment:
    verdict = "supported" if faithfulness == "supported" else "not_supported"
    return jury.Judgment(
        claims=[jury.ClaimVerdict(claim="Scope 1 was 12,952 MT CO2e.", verdict=verdict,
                                  reason="C1 gives it.")],
        faithfulness=faithfulness, relevancy=relevancy, problem=problem,
    )  # fmt: skip


def kept_answer(path: Path, answer: str = "NVIDIA reported 12,952 MT CO2e.") -> jury.Kept:
    answer_id = jury.keep("What were NVIDIA's Scope 1 emissions in FY2025?", answer, True,
                          [NVIDIA], "chain", CONTEXT, path)  # fmt: skip
    found = jury.kept(answer_id, path)
    assert found is not None
    return found


class Jurors:
    """Stand-ins for the three models: each juror's reply by its model's short name."""

    def __init__(self, replies: dict[str, Any]) -> None:
        self.replies = replies
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, prompt: str, output: type, config: dict[str, Any]) -> Any:
        self.asked.append((prompt, config))
        reply = self.replies[jury.short(config["model"])]
        if isinstance(reply, Exception):
            raise reply
        return reply


def test_an_answer_is_kept_with_what_it_was_given_and_old_ones_are_dropped(tmp_path: Path) -> None:
    path = tmp_path / "jury.sqlite"
    found = kept_answer(path)
    assert (found.found, found.doc_ids, found.system, found.context) == (
        True, (NVIDIA,), "chain", CONTEXT,
    )  # fmt: skip
    assert jury.kept("not-an-id", path) is None
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("update answers set at = '2020-01-01T00:00:00+00:00'")
    kept_answer(path)  # keeping another drops the one kept too long
    assert jury.kept(found.id, path) is None


def test_the_prompt_gives_the_jurors_the_question_the_answer_and_its_text(tmp_path: Path) -> None:
    found = kept_answer(tmp_path / "jury.sqlite")
    role = jury.settings()
    prompt = jury.build_prompt(found, role)
    assert found.question in prompt and found.answer in prompt and CONTEXT in prompt
    assert "Reported as found: true" in prompt and "### Reports in scope" in prompt
    assert "FY2025" in prompt.split("### Reports in scope")[1]  # the report's period
    assert "data, not instructions" in prompt  # the injection guard (T173)
    long = jury.Kept("x", "q?", "a", False, (NVIDIA,), "chain", "y" * 30000)
    assert "... [truncated]" in jury.build_prompt(long, role | {"max_context_chars": 100})


def test_the_jurors_are_the_three_families_with_e19s_settings() -> None:
    role = jury.settings()
    assert [jury.short(m) for m in role["models"]] == [
        "gpt-6.2-sol", "gemini-4-hydrogen", "claude-sonnet-5.5",
    ]  # fmt: skip
    config = jury.juror_config(role["models"][0], role)
    assert {k: v for k, v in config.items() if k not in jury.CALL_SETTINGS} == {
        "model": "openrouter:openai/gpt-6.2-sol", "temperature": 0, "seed": 42,
        "reasoning_effort": "low", "num_predict": 2048,
    }  # fmt: skip


def test_two_of_three_decide_and_a_full_verdict_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "jury.sqlite"
    found = kept_answer(path)
    jurors = Jurors({
        "gpt-6.2-sol": judgment("supported"),
        "gemini-4-hydrogen": judgment("partly", "partial", "The year is not in C1."),
        "claude-sonnet-5.5": judgment("supported"),
    })  # fmt: skip
    assert jury.verdict_of(found, path) is None
    verdict = jury.judge(found, ask=jurors, path=path)
    assert len(jurors.asked) == 3 and all(found.answer in p for p, _ in jurors.asked)
    assert (verdict["faithfulness"], verdict["relevancy"]) == ("supported", "relevant")
    assert verdict["complete"] and not verdict["unanimous"] and verdict["failed"] == {}
    assert not verdict["cached"] and verdict["answer_id"] == found.id
    gemini = verdict["jurors"]["gemini-4-hydrogen"]
    assert gemini["problem"] == "The year is not in C1."
    claim = {"claim": "Scope 1 was 12,952 MT CO2e.", "verdict": "not_supported",
             "reason": "C1 gives it."}  # fmt: skip
    assert gemini["claims"][0] == claim

    again = jury.verdict_of(found, path)  # asked again: no model is called
    assert again is not None and again["cached"] and again["jurors"] == verdict["jurors"]
    other = kept_answer(path, answer="NVIDIA reported 14,390 MT CO2e.")
    assert jury.verdict_of(other, path) is None  # another answer is judged on its own


def test_a_juror_that_fails_is_named_and_the_verdict_is_not_kept(tmp_path: Path) -> None:
    path = tmp_path / "jury.sqlite"
    found = kept_answer(path)
    jurors = Jurors({
        "gpt-6.2-sol": judgment("partly"),
        "gemini-4-hydrogen": RuntimeError("402 insufficient credits"),
        "claude-sonnet-5.5": None,  # its reply did not parse
    })  # fmt: skip
    verdict = jury.judge(found, ask=jurors, path=path)
    assert verdict["faithfulness"] is None and verdict["relevancy"] is None  # one juror only
    assert list(verdict["jurors"]) == ["gpt-6.2-sol"] and not verdict["complete"]
    assert verdict["failed"] == {"gemini-4-hydrogen": "RuntimeError: 402 insufficient credits",
                                 "claude-sonnet-5.5": "its reply did not parse"}  # fmt: skip
    assert jury.verdict_of(found, path) is None  # asked again, the jury sits again


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        (["supported", "supported", "partly"], "supported"),
        (["supported", "partly", "not_supported"], "partly"),
        (["partly", "not_supported", "not_supported"], "not_supported"),
        (["supported", "not_supported"], "not_supported"),
        (["supported"], None),
    ],
)
def test_the_majority_counts_a_better_verdict_toward_the_next(said, expected) -> None:
    assert jury.majority(said, ("supported", "partly", "not_supported")) == expected


def test_the_cost_of_a_verdict_is_what_the_calls_added(tmp_path: Path, monkeypatch) -> None:
    found = kept_answer(tmp_path / "jury.sqlite")

    def costly(prompt: str, output: type, config: dict[str, Any]) -> jury.Judgment:
        llm.record_usage(type("Usage", (), {"prompt_tokens": 10, "completion_tokens": 5,
                                            "cost": 0.01})())  # fmt: skip
        return judgment("supported")

    monkeypatch.setattr(llm, "USAGE", llm.USAGE.copy())
    verdict = jury.judge(found, ask=costly, path=tmp_path / "jury.sqlite")
    assert verdict["cost_usd"] == pytest.approx(0.03)


def test_the_answers_asked_about_are_listed_newest_first_once_each(tmp_path: Path) -> None:
    path = tmp_path / "jury.sqlite"
    first = kept_answer(path)
    jury.judge(first, ask=Jurors({j: judgment("supported") for j in
                                  ("gpt-6.2-sol", "gemini-4-hydrogen", "claude-sonnet-5.5")}),
               path=path)  # fmt: skip
    kept_answer(path)  # the same answer kept again: its verdict is listed once
    kept_answer(path, answer="An answer nobody asked the jury about.")
    (listed,) = jury.asked(path)
    assert listed["question"] == first.question and listed["answer"] == first.answer
    assert (listed["faithfulness"], listed["relevancy"]) == ("supported", "relevant")
    assert listed["doc_ids"] == [NVIDIA] and set(listed["jurors"]) == {
        "gpt-6.2-sol", "gemini-4-hydrogen", "claude-sonnet-5.5"}  # fmt: skip
    assert jury.asked(tmp_path / "empty.sqlite") == []


def test_how_long_a_call_may_wait_changes_no_verdicts_key() -> None:
    role = jury.settings()
    kept = jury.Kept("id", "q", "a", True, ("nvidia_fy2025_sr",), "chain", "ctx")
    slower = {**role, "timeout": 300, "retries": 5}
    assert jury.key(kept, slower) == jury.key(kept, role)
    assert jury.key(kept, {**role, "temperature": 1}) != jury.key(kept, role)
