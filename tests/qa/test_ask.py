"""The entry point sends one report to the chain and several to the query graph."""

from esg.qa import ask


def test_the_graph_can_take_every_question() -> None:
    assert not ask.uses_graph(["a"], {"use_for": "several_reports"})
    assert ask.uses_graph(["a"], {"use_for": "every_question"})
    assert ask.uses_graph(["a", "b"], {"use_for": "several_reports"})
