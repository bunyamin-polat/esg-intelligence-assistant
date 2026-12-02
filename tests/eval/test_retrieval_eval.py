"""Retrieval metrics on hand-made rankings, and an end-to-end run with the keyword retriever."""

import math

import pytest

from esg.eval.qa import QAGold, Question
from esg.eval.retrieval import aggregate, question_scores, run
from esg.indexing.chunks import Chunk


def chunk(n: int, *element_ids: str, text: str = "") -> Chunk:
    return Chunk(f"r:element:{n}", "r", "element", text or f"chunk {n}", (1,), element_ids, ())


def question(*groups: list[str], kind: str = "narrative") -> Question:
    return Question(id="q", type=kind, question="?", answer="a", evidence=list(groups))


CHUNKS = [
    chunk(0, "#/texts/1"),
    chunk(1, "#/texts/2"),
    chunk(2, "#/tables/3"),
    chunk(3, "#/texts/4"),
]


def test_a_hit_at_rank_two() -> None:
    q = question(["1 #/tables/3"])
    s = question_scores([CHUNKS[1], CHUNKS[2], CHUNKS[0]], q, CHUNKS)
    assert (s["recall_at_1"], s["recall_at_3"], s["mrr_at_10"]) == (0.0, 1.0, 0.5)
    assert s["ndcg_at_10"] == pytest.approx(1 / math.log2(3))


def test_multi_hop_recall_counts_the_groups_found() -> None:
    q = question(["1 #/texts/1"], ["1 #/texts/4"], kind="multi_hop")
    s = question_scores([CHUNKS[0], CHUNKS[1]], q, CHUNKS)
    assert s["recall_at_5"] == 0.5  # one of two groups
    assert s["mrr_at_10"] == 1.0


def test_any_location_of_a_group_is_enough() -> None:
    q = question(["1 #/texts/2", "1 #/texts/4"])  # the same fact stated twice
    assert question_scores([CHUNKS[3]], q, CHUNKS)["recall_at_1"] == 1.0


def test_a_miss_scores_zero() -> None:
    s = question_scores([CHUNKS[0]], question(["1 #/tables/3"]), CHUNKS)
    assert s["recall_at_10"] == s["mrr_at_10"] == s["ndcg_at_10"] == 0.0


def test_aggregate_averages_and_breaks_down_by_type() -> None:
    rows = [
        {"type": "narrative", "recall_at_5": 1.0, "mrr_at_10": 1.0},
        {"type": "multi_hop", "recall_at_5": 0.5, "mrr_at_10": 0.0},
    ]
    means = aggregate(rows)
    assert means["recall_at_5"] == 0.75 and means["recall_at_5_multi_hop"] == 0.5


def test_run_scores_every_answerable_question() -> None:
    chunks = [
        chunk(0, "#/texts/1", text="Water withdrawal was 409,814 cubic meters"),
        chunk(1, "#/texts/2", text="Scope 1 emissions were 12,952 MT CO2e"),
    ]
    gold = QAGold(
        doc_id="r",
        status="draft",
        questions=[
            Question(id="q1", type="narrative", question="Scope 1 emissions?", answer="12,952",
                     evidence=[["1 #/texts/2"]]),
            Question(id="q2", type="unanswerable", question="Offsets?", answer=None, evidence=[]),
        ],
    )  # fmt: skip
    rows = run(gold, chunks, "keyword")
    assert [r["id"] for r in rows] == ["q1"]
    assert rows[0]["recall_at_1"] == 1.0 and rows[0]["ranking"][0] == "r:element:1"


def test_recall_at_budget_counts_only_the_chunks_that_fit_the_word_budget() -> None:
    long = [chunk(i, f"#/texts/{i}", text=" ".join(["w"] * 600)) for i in range(4)]
    q = question(["1 #/texts/2"])
    s = question_scores(long, q, long, budget=1500)
    assert s["recall_at_budget"] == 0.0  # 600 + 600 fit, the third chunk would pass 1,500 words
    assert question_scores(long, q, long, budget=1800)["recall_at_budget"] == 1.0


def test_run_can_ask_the_paraphrase_instead_of_the_question() -> None:
    chunks = [
        chunk(0, "#/texts/1", text="Scope 1 emissions were 12,952 MT CO2e"),
        chunk(1, "#/texts/2", text="Direct greenhouse gas from our own operations"),
    ]
    q = Question(id="q1", type="narrative", question="Scope 1 emissions?", answer="12,952",
                 paraphrase="direct greenhouse gas?", evidence=[["1 #/texts/1"]])  # fmt: skip
    gold = QAGold(doc_id="r", status="draft", questions=[q])
    assert run(gold, chunks, "keyword")[0]["ranking"][0] == "r:element:0"
    assert run(gold, chunks, "keyword", wording="paraphrase")[0]["ranking"][0] == "r:element:1"


def test_context_precision_rewards_relevant_chunks_ranked_high() -> None:
    q = question(["1 #/texts/1", "1 #/texts/4"])  # chunks 0 and 3 are relevant
    first = question_scores([CHUNKS[0], CHUNKS[3], CHUNKS[1]], q, CHUNKS)
    last = question_scores([CHUNKS[1], CHUNKS[2], CHUNKS[0], CHUNKS[3]], q, CHUNKS)
    assert first["context_precision_at_5"] == 1.0  # (1/1 + 2/2) / 2
    assert last["context_precision_at_5"] == pytest.approx((1 / 3 + 2 / 4) / 2)


def test_context_recall_is_the_share_of_key_facts_in_the_context() -> None:
    chunks = [
        chunk(0, "#/texts/1", text="reduce scope 1 and 2 emissions 50% by FY30"),
        chunk(1, "#/texts/2", text="from a FY23 base year"),
    ]
    facts = ["50%", "FY30", "FY23", "PFLOP"]
    q = Question(id="q", type="narrative", question="?", answer="a",
                 key_facts=facts, evidence=[["1 #/texts/1"]])  # fmt: skip
    s = question_scores(chunks, q, chunks)
    assert s["context_recall_at_1"] == 0.5 and s["context_recall_at_5"] == 0.75


def test_a_row_chunk_counts_only_when_it_holds_a_key_fact() -> None:
    right = Chunk(
        "r:section:0", "r", "section", "Scope 1: FY25 12,952", (29,), ("#/tables/11",), (), 3
    )
    wrong = Chunk(
        "r:section:1", "r", "section", "Scope 3: FY25 6,912,577", (29,), ("#/tables/11",), (), 7
    )
    q = Question(id="q", type="numeric_table", question="?", answer="12,952", value=12952,
                 key_facts=["12,952"], evidence=[["29 #/tables/11"]])  # fmt: skip
    assert question_scores([wrong, right], q, [wrong, right])["mrr_at_10"] == 0.5
