"""The entry point sends one report to the chain and several to the query graph."""

from esg.qa import ask


def test_one_report_goes_to_the_chain_and_several_to_the_graph(monkeypatch) -> None:
    from esg.qa import answer, graph

    calls = []
    monkeypatch.setattr(answer, "answer_question", lambda q, d, c, r: calls.append(("chain", d)))
    monkeypatch.setattr(graph, "answer_question", lambda q, d, c, r: calls.append(("graph", d)))
    ask.answer("?", ["nvidia_fy2025_sr"], chunks=[], retriever=object())
    ask.answer("?", ["nvidia_fy2025_sr", "amazon_fy2025_sr"], chunks=[], retriever=object())
    assert calls == [("chain", "nvidia_fy2025_sr"),
                     ("graph", ["nvidia_fy2025_sr", "amazon_fy2025_sr"])]  # fmt: skip


def test_the_graph_can_take_every_question() -> None:
    assert not ask.uses_graph(["a"], {"use_for": "several_reports"})
    assert ask.uses_graph(["a"], {"use_for": "every_question"})
    assert ask.uses_graph(["a", "b"], {"use_for": "several_reports"})
