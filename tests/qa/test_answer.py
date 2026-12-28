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


def test_passages_from_several_reports_name_their_report() -> None:
    from esg.qa.answer import build_prompt, passages

    two = [
        Chunk("nvidia_fy2025_sr:section:0", "nvidia_fy2025_sr", "section", "Scope 1: 12,952",
              (29,), ("#/tables/11",), ()),
        Chunk("amazon_fy2025_sr:section:0", "amazon_fy2025_sr", "section", "Scope 1: 15.37",
              (46,), ("#/tables/11",), ()),
    ]  # fmt: skip
    names = {"nvidia_fy2025_sr": "NVIDIA, FY25 Sustainability Report"}
    text, labels = passages(two, names)
    assert text.startswith("[C1] (NVIDIA, FY25 Sustainability Report, p. 29) Scope 1: 12,952")
    assert "[C2] (amazon_fy2025_sr, p. 46)" in text and labels["C2"] == two[1].chunk_id
    assert passages(two)[0].startswith("[C1] (p. 29)")  # one report: as before
    prompt = build_prompt("qa_answer_corpus_v2.md", ["nvidia_fy2025_sr", "amazon_fy2025_sr"],
                          text, "Who emits more?")  # fmt: skip
    assert "- NVIDIA, FY25 Sustainability Report: FY2025, 2024-01-29 to 2025-01-26" in prompt
    assert "- Amazon, 2025 Sustainability Report: FY2025, 2025-01-01 to 2025-12-31" in prompt


def test_a_question_over_several_reports_uses_the_corpus_prompt(monkeypatch) -> None:
    from esg.qa import answer as qa

    prompts = []

    def ask(prompt, output, config):
        prompts.append(prompt)
        return output(answer="An answer.", found=True, citations=["C1"])

    monkeypatch.setattr(qa.llm, "ask", ask)
    chunks = [Chunk("amazon_fy2025_sr:s:0", "amazon_fy2025_sr", "section", "x", (46,), ("e",), ())]
    retriever = type("R", (), {"search": lambda self, q, k: [chunks[0].chunk_id]})()
    config = qa.llm.model_config("qa_answer")
    qa.answer_question("q", ["nvidia_fy2025_sr", "amazon_fy2025_sr"], chunks, retriever,
                       config=config)  # fmt: skip
    qa.answer_question("q", "amazon_fy2025_sr", chunks, retriever, config=config)
    assert "several corporate sustainability reports" in prompts[0]
    assert "(Amazon, 2025 Sustainability Report, p. 46)" in prompts[0]
    assert "one corporate sustainability report" in prompts[1] and "[C1] (p. 46)" in prompts[1]


@pytest.mark.parametrize(
    ("text", "cut"),
    [
        ("Scope 1 was 12,952 MT CO2e in FY25.", False),
        ('It says "we will maintain 100% renewable electricity."', False),
        ("Yes. NVIDIA states in its FY25 Sustainability Report that it", True),  # q39
        ("", False),
    ],
)
def test_an_answer_that_stops_mid_sentence_is_cut_off(text: str, cut: bool) -> None:
    assert qa.cut_off(text) is cut


def test_a_cut_off_answer_is_asked_once_more(monkeypatch) -> None:
    replies = [
        {"answer": "Yes. NVIDIA states that it", "found": True, "citations": ["C1"]},
        {"answer": "Yes. NVIDIA will keep matching 100%.", "found": True, "citations": ["C1"]},
    ]
    monkeypatch.setattr(qa.llm, "ask", lambda prompt, output, config: output(**replies.pop(0)))
    a = qa.answer_question("q", "r", CHUNKS, FakeRetriever(["r:section:0"]), mode="retrieved")
    assert a.answer == "Yes. NVIDIA will keep matching 100%." and replies == []


def test_every_number_of_an_answer_is_checked_against_what_the_model_read(monkeypatch) -> None:
    """T184: the passages, the report's header (its fiscal year and period) and the question."""
    retriever = FakeRetriever(["r:section:0"])
    found = {"found": True, "citations": ["C1"]}
    said = {
        "Scope 1 was 12,952 MT CO2e in FY25.": (True, ()),
        "In fiscal year 2025, which ended on 2025-01-26, Scope 1 was 12,952.": (True, ()),
        "Scope 1 was 12,952, up 8.9% on 11,896.": (False, ("8.9", "11896")),
    }
    for text, (verified, missing) in said.items():
        monkeypatch.setattr(qa.llm, "ask", fake_ask({}, found | {"answer": text}))
        a = qa.answer_question("Scope 1 in FY25?", "nvidia_fy2025_sr", CHUNKS, retriever,
                               mode="retrieved")  # fmt: skip
        assert (a.verified, a.unverified) == (verified, missing), text
    asked = {"answer": "Scope 1 was 12,952 in the 12 months.", "found": True}
    monkeypatch.setattr(qa.llm, "ask", fake_ask({}, asked))
    a = qa.answer_question("Scope 1 over 12 months?", "r", CHUNKS, retriever, mode="retrieved")
    assert a.verified  # a number the question gives


def test_an_answer_with_no_claim_or_no_check_is_not_shown_as_checked(monkeypatch) -> None:
    nothing = {"answer": "Not in its 2,024 pages.", "found": False}
    monkeypatch.setattr(qa.llm, "ask", fake_ask({}, nothing))
    a = qa.answer_question("Offsets?", "r", CHUNKS, FakeRetriever([]), mode="retrieved")
    assert a.unverified == ()  # nothing claimed: its numbers are not checked
    monkeypatch.setattr(qa.llm, "ask", fake_ask({}, None))
    a = qa.answer_question("q", "r", CHUNKS, FakeRetriever(["r:section:2"]), mode="retrieved")
    assert not a.verified  # the output did not parse
    assert not qa.Answer("q", "a", True, None, None, (), (), "", 0.0).verified  # built elsewhere


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("Micron audits its suppliers (C2).", "Micron audits its suppliers."),
        ("AMD does too [C1, F2]. NVIDIA (F1) as well.", "AMD does too. NVIDIA as well."),
        ("AMD reports on it (FY2025, C1).", "AMD reports on it (FY2025)."),
        ("It covers all sites (C1 and C2; F1).", "It covers all sites."),
        ("Emissions fell (Scope 1, 2 and 3).", "Emissions fell (Scope 1, 2 and 3)."),
        ("Its C9 class (C9) is new.", "Its C9 class (C9) is new."),  # no passage of this answer
    ],
)
def test_the_labels_of_passages_and_facts_are_not_shown(written: str, shown: str) -> None:
    assert qa.without_labels(written, {"C1", "C2", "F1", "F2"}) == shown


def test_an_answer_from_passages_shows_no_label_and_keeps_its_citation(monkeypatch) -> None:
    said = {"answer": "It audits them (C1).", "found": True, "citations": ["C1"]}
    monkeypatch.setattr(qa.llm, "ask", fake_ask({}, said))
    out = qa.answer_from_context("How?", ["d"], [chunk(1, "audits", "#/texts/1")])
    assert out.answer == "It audits them." and len(out.citations) == 1
