"""Questions across reports: the set loads, and answers are scored on key facts, changes in %
and amounts; no model runs."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from esg.eval.corpus import CorpusQuestion, checks, load_corpus, score
from esg.indexing.chunks import Chunk

PLACES = [["nvidia_fy2025_sr 29 #/tables/11"], ["amazon_fy2025_sr 46 #/tables/11"]]
COMPARE = CorpusQuestion(id="c1", type="compare", question="Who emits more?", answer="Amazon",
                         key_facts=["Amazon", "15.37", "12,952"], changes=[18.7],
                         evidence=PLACES)  # fmt: skip
TOTAL = CorpusQuestion(id="c2", type="total", question="Sum?", answer="15,382,952",
                       amounts=[[15382952, 15.38]], evidence=PLACES)  # fmt: skip
CHUNKS = {
    "n": Chunk("n", "nvidia_fy2025_sr", "section", "Scope 1: FY25 12,952", (29,), ("#/tables/11",),
               (), 3),
    "a": Chunk("a", "amazon_fy2025_sr", "section", "Scope 1: 15.37", (46,), ("#/tables/11",), ()),
    "x": Chunk("x", "amazon_fy2025_sr", "section", "Other", (5,), ("#/texts/1",), ()),
}  # fmt: skip


def answer(text: str, found: bool = True, citations=("n", "a"), context=("n", "a", "x")):
    context_text = "Scope 1: FY25 12,952 · Scope 1: 15.37"
    return SimpleNamespace(answer=text, found=found, citations=citations, context=context,
                           context_text=context_text, seconds=1.0, valid=True)  # fmt: skip


def test_the_fy2025_set_loads_with_its_three_reports() -> None:
    gold = load_corpus("fy2025")
    assert gold.scope == ("nvidia_fy2025_sr", "alphabet_fy2025_upload", "amazon_fy2025_sr")
    assert {q.type for q in gold.questions} == {"compare", "trend", "total", "unanswerable"}


def test_an_answer_is_checked_for_facts_changes_and_amounts() -> None:
    text = "Amazon (15.37 MMT) emits far more than NVIDIA (12,952 MT), up 18.5%."
    assert checks(COMPARE, text) == [True, True, True, True]
    assert checks(COMPARE, "NVIDIA 12,952 MT, up 20%.") == [False, False, True, False]
    assert checks(TOTAL, "About 15.38 million metric tons.") == [True]
    assert checks(TOTAL, "In all, 15,382,000 tCO2e.") == [True]  # within 0.5 %
    assert checks(TOTAL, "About 16 million metric tons.") == [False]


def test_a_comparison_that_ranks_another_company_first_is_wrong() -> None:
    q = CorpusQuestion(id="c", type="compare", question="Who withdrew the most water?",
                       answer="Micron", key_facts=("Micron",), amounts=((409814.0,), (62033.0,)),
                       evidence=[["nvidia_fy2025_sr 31"], ["micron_fy2025_sr 94"]])  # fmt: skip
    assert checks(q, "Micron, with 62,033 thousand m³; NVIDIA 409,814 m³.") == [True] * 3
    assert checks(q, "NVIDIA, with 409,814 m³; Micron 62,033 thousand m³.") == [False] * 3
    assert checks(q, "The most was 409,814 m³.") == [False, True, False]


def test_an_answer_is_scored_against_evidence_in_each_report() -> None:
    row = score(COMPARE, answer("Amazon 15.37 vs 12,952, +18.7%."), CHUNKS)
    assert row["correctness"] == 1.0 and row["context_recall"] == 1.0
    assert row["citation_recall"] == 1.0 and row["false_abstention"] == 0.0
    half = score(COMPARE, answer("Amazon 15.37.", citations=("a",), context=("a", "x")), CHUNKS)
    assert half["context_recall"] == 0.5 and half["citation_recall"] == 0.5
    assert half["correctness"] == 0.5
    abstained = score(COMPARE, answer("The reports do not say.", found=False), CHUNKS)
    assert abstained["correctness"] == 0.0 and abstained["false_abstention"] == 1.0


def test_an_unanswerable_question_is_right_only_when_the_answer_abstains() -> None:
    none = CorpusQuestion(id="c3", type="unanswerable", question="2018?", answer=None, evidence=[])
    assert score(none, answer("No.", found=False), CHUNKS)["correctness"] == 1.0
    assert score(none, answer("It was 5.", found=True), CHUNKS)["correctness"] == 0.0


@pytest.mark.parametrize(
    "fields",
    [
        {"type": "compare", "answer": "a", "evidence": PLACES},  # nothing to check
        {"type": "compare", "answer": "a", "key_facts": ["x"], "evidence": [["29 #/tables/11"]]},
        {"type": "unanswerable", "answer": None, "key_facts": ["x"], "evidence": []},
    ],
)
def test_inconsistent_questions_are_rejected(fields: dict) -> None:
    with pytest.raises(ValidationError):
        CorpusQuestion(id="c9", question="?", **fields)


def test_a_target_question_stands_on_pages_and_takes_a_fact_in_any_wording() -> None:
    q = CorpusQuestion(id="m1", type="target", question="?", answer="2050", key_facts=["Micron"],
                       any_of_facts=[["CY50", "2050"]],
                       evidence=[["amazon_fy2025_sr 46"]])  # fmt: skip
    assert q.evidence[0][0].element_id == ""
    assert checks(q, "Micron: net zero by 2050") == [True, True]
    assert checks(q, "Micron: net zero by 2040") == [True, False]


def test_the_target_set_loads() -> None:
    gold = load_corpus("targets5")
    assert len(gold.questions) == 13 and {q.type for q in gold.questions} == {
        "target", "unanswerable",
    }  # fmt: skip
