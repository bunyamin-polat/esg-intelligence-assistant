"""The answering chain with a fake retriever and a fake model."""

import pytest

from esg.indexing.chunks import Chunk
from esg.qa import answer as qa


def chunk(n: int, text: str, element: str, row: int | None = None, page: int = 29) -> Chunk:
    return Chunk(f"r:section:{n}", "r", "section", text, (page,), (element,), (), row)


CHUNKS = [
    chunk(0, "Climate\nGHG › Scope 1: FY25 12,952", "#/tables/11", row=3),
    chunk(1, "Climate\nGHG › Scope 2: FY25 0", "#/tables/11", row=4),
    chunk(2, "Water\nWe use reclaimed water.", "#/texts/40", page=13),
    chunk(3, "Climate\nGHG › Scope 3: FY25 6,912,577", "#/tables/11", row=5),
]


class FakeRetriever:
    def __init__(self, ids: list[str]) -> None:
        self.ids = ids

    def search(self, question: str, k: int) -> list[str]:
        return self.ids[:k]


def test_retrieved_context_follows_the_ranking_within_the_budget() -> None:
    retriever = FakeRetriever(["r:section:2", "r:section:0", "r:section:3"])
    context = qa.build_context("q", CHUNKS, retriever, "retrieved", budget=12)
    assert [c.chunk_id for c in context] == ["r:section:2", "r:section:0"]  # 5 + 7 words, then full


def test_expand_tables_brings_the_whole_table_of_a_retrieved_row() -> None:
    retriever = FakeRetriever(["r:section:3", "r:section:2"])
    context = qa.build_context("q", CHUNKS, retriever, "expand_tables", budget=100)
    assert [c.chunk_id for c in context] == [
        "r:section:0",  # the table's rows in table order ...
        "r:section:1",
        "r:section:3",
        "r:section:2",  # ... then the next retrieved chunk
    ]


def test_full_context_is_the_whole_report() -> None:
    context = qa.build_context("q", CHUNKS, FakeRetriever([]), "full", budget=1)
    assert context == CHUNKS


def test_passages_are_labelled_with_their_pages() -> None:
    text, labels = qa.passages([CHUNKS[2], CHUNKS[0]])
    assert text.startswith("[C1] (p. 13) Water\nWe use reclaimed water.\n\n[C2] (p. 29) Climate")
    assert labels == {"C1": "r:section:2", "C2": "r:section:0"}


def fake_ask(captured: dict, output: dict | None):
    def ask(prompt, model, config):
        captured.update(prompt=prompt, config=config)
        return None if output is None else model(**output)

    return ask


def test_an_answer_cites_chunks_and_keeps_its_value(monkeypatch) -> None:
    captured: dict = {}
    out = {"answer": "12,952 MT CO2e in FY25.", "found": True, "value": 12952, "unit": "MT CO2e",
           "citations": ["C1", "[C2]", "C9"]}  # fmt: skip
    monkeypatch.setattr(qa.llm, "ask", fake_ask(captured, out))
    retriever = FakeRetriever(["r:section:0", "r:section:1"])
    a = qa.answer_question("Scope 1 in FY25?", "r", CHUNKS, retriever, mode="retrieved")
    assert a.citations == ("r:section:0", "r:section:1")  # "C9" was never given: dropped
    assert (a.found, a.value, a.unit, a.valid) == (True, 12952, "MT CO2e", True)
    assert "Scope 1 in FY25?" in captured["prompt"] and "[C2] (p. 29)" in captured["prompt"]
    assert captured["config"]["num_ctx"] == 8192


def test_the_full_report_gets_the_long_context_window(monkeypatch) -> None:
    captured: dict = {}
    out = {"answer": "The report does not say.", "found": False}
    monkeypatch.setattr(qa.llm, "ask", fake_ask(captured, out))
    a = qa.answer_question("Offsets?", "r", CHUNKS, FakeRetriever([]), mode="full")
    assert a.found is False and a.context == tuple(c.chunk_id for c in CHUNKS)
    assert captured["config"]["num_ctx"] == 32768


def test_an_answer_that_does_not_parse_is_marked_invalid(monkeypatch) -> None:
    monkeypatch.setattr(qa.llm, "ask", fake_ask({}, None))
    a = qa.answer_question("q", "r", CHUNKS, FakeRetriever(["r:section:2"]), mode="retrieved")
    assert a.valid is False and a.found is False and a.citations == ()


def test_an_unknown_context_mode_is_an_error() -> None:
    with pytest.raises(ValueError):
        qa.build_context("q", CHUNKS, FakeRetriever([]), "everything", budget=10)
