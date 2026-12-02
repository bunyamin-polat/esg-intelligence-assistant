"""Every QA gold file in eval/qa/ is well formed, and the loader rejects inconsistent questions."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from esg import paths
from esg.eval.qa import Location, Question, load_gold

GOLD_FILES = sorted((paths.EVAL / "qa").glob("*.yaml"))


def test_there_is_a_qa_gold_file_for_the_pilot() -> None:
    assert paths.EVAL / "qa" / "nvidia_fy2025_sr.yaml" in GOLD_FILES


@pytest.mark.parametrize("path", GOLD_FILES, ids=lambda p: p.stem)
def test_gold_file_loads(path: Path) -> None:
    gold = load_gold(path.stem)
    assert gold.doc_id == path.stem
    assert len({q.id for q in gold.questions}) == len(gold.questions)


def test_evidence_is_read_as_page_and_element() -> None:
    q = Question(
        id="q1",
        type="multi_hop",
        question="?",
        answer="a",
        evidence=[["29 #/tables/11"], ["12 #/texts/328", "12 #/texts/327"]],
    )
    assert q.evidence[0] == (Location(page=29, element_id="#/tables/11"),)
    assert len(q.evidence[1]) == 2


@pytest.mark.parametrize(
    "fields",
    [
        {"type": "unanswerable", "answer": "a", "evidence": []},  # abstain means no answer
        {"type": "unanswerable", "answer": None, "evidence": [["1 #/texts/1"]]},
        {"type": "narrative", "answer": None, "evidence": [["1 #/texts/1"]]},
        {"type": "narrative", "answer": "a", "evidence": []},  # an answer needs a place
        {"type": "numeric_table", "answer": "a", "evidence": [["1 #/tables/1"]]},  # no value
        {"type": "narrative", "answer": "a", "evidence": [["page 1"]]},  # not "page element"
    ],
)
def test_inconsistent_questions_are_rejected(fields: dict) -> None:
    with pytest.raises(ValidationError):
        Question(id="q1", question="?", **fields)


def test_every_answerable_pilot_question_has_a_paraphrase() -> None:
    gold = load_gold("nvidia_fy2025_sr")
    answerable = [q for q in gold.questions if q.type != "unanswerable"]
    assert all(q.paraphrase and q.paraphrase != q.question for q in answerable)
