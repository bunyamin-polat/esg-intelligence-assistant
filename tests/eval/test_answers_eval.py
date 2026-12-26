"""Answer metrics on hand-made answers; no model runs."""

import pytest

from esg.eval.answers import numbers_in, score
from esg.eval.qa import Question
from esg.indexing.chunks import Chunk
from esg.qa.answer import Answer

CHUNKS = {
    "c0": Chunk("c0", "r", "section", "GHG › Scope 1: FY25 12,952", (29,), ("#/tables/11",), (), 3),
    "c1": Chunk("c1", "r", "section", "Water\nWe reuse water.", (13,), ("#/texts/40",), ()),
}
CONTEXT = "[C1] (p. 29) GHG › Scope 1: FY25 12,952\n\n[C2] (p. 13) Water\nWe reuse water."


def answer(text: str, found: bool = True, value=None, citations=("c0",)) -> Answer:
    return Answer("?", text, found, value, None, tuple(citations), ("c0", "c1"), CONTEXT, 1.0)


NUMERIC = Question(id="q1", type="numeric_metric", question="Scope 1?", answer="12,952",
                   value=12952, key_facts=["12,952"], evidence=[["29 #/tables/11"]])  # fmt: skip
NARRATIVE = Question(id="q2", type="narrative", question="Targets?", answer="a",
                     key_facts=["50%", "FY30"], evidence=[["13 #/texts/40"]])  # fmt: skip
NONE = Question(id="q3", type="unanswerable", question="Offsets?", answer=None, evidence=[])


def test_a_number_is_correct_by_value_or_as_written_in_the_answer() -> None:
    assert score(NUMERIC, answer("It was 12,952 MT CO2e."), CHUNKS)["correctness"] == 1.0
    assert score(NUMERIC, answer("About 13k.", value=12960), CHUNKS)["correctness"] == 1.0  # ±0.5 %
    assert score(NUMERIC, answer("It was 11,896.", value=11896), CHUNKS)["correctness"] == 0.0
    missed = score(NUMERIC, answer("The report does not say.", found=False), CHUNKS)
    assert missed["correctness"] == 0.0 and missed["false_abstention"] == 1.0


def test_running_text_scores_the_share_of_key_facts() -> None:
    s = score(NARRATIVE, answer("A 50% cut, by 2030.", citations=("c1",)), CHUNKS)
    assert s["correctness"] == 0.5


def test_an_unanswerable_question_is_right_only_when_the_answer_abstains() -> None:
    assert (
        score(NONE, answer("The report does not say.", found=False), CHUNKS)["correctness"] == 1.0
    )
    wrong = score(NONE, answer("NVIDIA spent $5M.", found=True), CHUNKS)
    assert wrong["correctness"] == 0.0 and "citation_precision" not in wrong


def test_citations_are_scored_against_the_evidence() -> None:
    s = score(NUMERIC, answer("12,952", citations=("c0", "c1")), CHUNKS)
    assert (s["citation_precision"], s["citation_recall"], s["citation_page"]) == (0.5, 1.0, 1.0)
    s = score(NUMERIC, answer("12,952", citations=("c1",)), CHUNKS)
    assert (s["citation_precision"], s["citation_recall"], s["citation_page"]) == (0.0, 0.0, 0.0)
    assert s["context_recall"] == 1.0  # the evidence was in the context: a generation error


def test_numeric_faithfulness_is_the_share_of_answer_numbers_found_in_the_context() -> None:
    assert numbers_in("12,952 MT in FY25, down 82% (0.1)") == ["12,952", "25", "82", "0.1"]
    s = score(NUMERIC, answer("12,952 MT in FY25, down 82%."), CHUNKS)
    assert s["numeric_faithfulness"] == pytest.approx(2 / 3)  # 12,952 and 25 are there, 82 is not
    assert "numeric_faithfulness" not in score(NARRATIVE, answer("No numbers here."), CHUNKS)


def test_run_asks_the_paraphrase_and_keeps_unanswerable_questions_as_written() -> None:
    from esg.eval.answers import run
    from esg.eval.qa import QAGold

    paraphrased = NUMERIC.model_copy(update={"paraphrase": "Direct emissions?"})
    gold = QAGold(doc_id="r", status="draft", questions=[paraphrased, NONE])
    asked = []

    def fake_ask(text, doc_id, chunks, retriever, mode):
        asked.append(text)
        return answer("12,952", found=text != "Offsets?")

    rows = run(gold, list(CHUNKS.values()), None, "retrieved", "paraphrase", ask=fake_ask)
    assert asked == ["Direct emissions?", "Offsets?"]
    assert [r["correctness"] for r in rows] == [1.0, 1.0]


def test_a_reported_value_is_kept_as_text_and_not_averaged() -> None:
    from esg.eval.answers import run
    from esg.eval.qa import QAGold
    from esg.eval.retrieval import aggregate

    gold = QAGold(doc_id="r", status="draft", questions=[NUMERIC])
    rows = run(gold, list(CHUNKS.values()), None, "retrieved", "question",
               ask=lambda *args, **kwargs: answer("12,952 MT CO2e", value=12952.0))  # fmt: skip
    assert rows[0]["value"] == "12952.0" and rows[0]["value_filled"] == 1.0
    means = aggregate(rows)
    assert "value" not in means and means["value_filled"] == 1.0


TREND = Question(id="q4", type="trend", question="Change in Scope 1, FY23 to FY25?",
                 answer="It rose from 9,672 to 12,952, +33.9%.", value=33.9, unit="%",
                 key_facts=["9,672", "12,952"], evidence=[["29 #/tables/11"]])  # fmt: skip


def test_a_trend_needs_both_values_and_the_change_within_half_a_point() -> None:
    assert score(TREND, answer("From 9,672 to 12,952 MT, up 34%."), CHUNKS)["correctness"] == 1.0
    assert score(TREND, answer("From 9,672 to 12,952 MT, up 30%."), CHUNKS)["correctness"] == 0.0
    assert score(TREND, answer("Up 33.9%, to 12,952 MT."), CHUNKS)["correctness"] == 0.0
    filled = answer("From 9,672 to 12,952 MT, a large rise.", value=33.9)
    assert score(TREND, filled, CHUNKS)["correctness"] == 1.0


def test_a_target_counts_on_its_page_and_a_computed_fact_on_none() -> None:
    from types import SimpleNamespace

    from esg.qa.graph import Fact

    sources = {"t": Fact("t", "Target, NVIDIA: halve Scope 1", "r", (), (29,)),
               "u": Fact("u", "Target, NVIDIA: reuse water", "r", (), (13,)),
               "c": Fact("c", "Change in Scope 1: +8.9%")}  # fmt: skip
    base = {**vars(answer("12,952", citations=("t", "c"))), "sources": sources}
    assert score(NUMERIC, SimpleNamespace(**base), CHUNKS)["citation_precision"] == 1.0
    base["citations"] = ("t", "u")
    assert score(NUMERIC, SimpleNamespace(**base), CHUNKS)["citation_precision"] == 0.5
