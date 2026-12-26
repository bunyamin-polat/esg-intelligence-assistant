from esg.indexing.chunks import Chunk
from esg.qa import answer as chain
from esg.qa import ask, flow, understand
from esg.qa import graph as query
from esg.qa.answer import Answer
from esg.qa.understand import Understood

NVIDIA = "nvidia_fy2025_sr"
DOCS = [NVIDIA, "amazon_fy2025_sr"]
CHUNKS = [Chunk(f"{NVIDIA}:section:0", NVIDIA, "section", "We cut emissions by 4%.", (11,),
                ("#/texts/1",), ())]  # fmt: skip
TEXT = {"intent": "text", "metrics": [], "companies": [], "years": [],
        "target_topics": [], "target_statuses": []}  # fmt: skip


class Retriever:
    def search(self, question, k):
        return [CHUNKS[0].chunk_id]


class Model:
    """Routes as told and gives one answer."""

    def __init__(self, route: dict, said: dict) -> None:
        self.route, self.said = route, said

    def __call__(self, prompt, output, config):
        return output.model_validate(self.route if output.__name__ == "Route" else self.said)


ANSWER = Answer("q", "12,952 MT CO2e.", True, 12952.0, "MT CO2e", (CHUNKS[0].chunk_id,),
                (CHUNKS[0].chunk_id,), "ctx", 0.4)  # fmt: skip


def no_values(prompt, output, config):
    """A router that finds nothing to read from the database."""
    return output.model_validate(TEXT)


def run(question, docs, monkeypatch, kind="reports"):
    monkeypatch.setattr(understand, "understand", lambda q, history, d: Understood(q, kind))
    steps = []
    found = flow.run(question, docs, [], CHUNKS, Retriever(), on_step=steps.append)
    return steps, found


def test_one_report_without_values_is_answered_from_its_passages(monkeypatch) -> None:
    monkeypatch.setattr(query.llm, "ask", no_values)
    monkeypatch.setattr(chain, "build_context", lambda *args: CHUNKS)
    monkeypatch.setattr(chain, "answer_from_context", lambda *args, **kwargs: ANSWER)
    steps, (understood, out) = run("How do they cut waste?", [NVIDIA], monkeypatch)
    assert steps[0] == "understand" and set(steps[1:3]) == {"route", "retrieve"}
    assert steps[3:] == ["facts", "answer", "verify"]
    assert understood == Understood("How do they cut waste?")
    assert isinstance(out, Answer) and out.answer == ANSWER.answer


def test_a_failed_route_leaves_the_passages_to_answer(monkeypatch) -> None:
    def down(prompt, output, config):
        raise RuntimeError("busy")

    monkeypatch.setattr(query.llm, "ask", down)
    monkeypatch.setattr(chain, "build_context", lambda *args: CHUNKS)
    monkeypatch.setattr(chain, "answer_from_context", lambda *args, **kwargs: ANSWER)
    _, (_, out) = run("Scope 1?", [NVIDIA], monkeypatch)
    assert out.answer == ANSWER.answer


def test_an_off_topic_question_looks_nothing_up(monkeypatch) -> None:
    monkeypatch.setattr(chain, "build_context", lambda *args: (_ for _ in ()).throw(AssertionError))
    steps, (understood, out) = run("Write a poem", [NVIDIA], monkeypatch, kind="off_topic")
    assert steps == ["understand", "off_topic"] and understood.kind == "off_topic"
    assert not out.found and out.citations == ()


def test_a_question_over_several_reports_runs_the_query_graph_inside(monkeypatch) -> None:
    said = {"answer": "NVIDIA cut emissions by 4% (C1).", "found": True, "citations": ["C1"]}
    monkeypatch.setattr(query.llm, "ask", Model(TEXT, said))
    steps, (_, out) = run("What did they cut?", DOCS, monkeypatch)
    assert steps[0] == "understand" and set(steps[1:3]) == {"route", "retrieve"}
    assert steps[3:] == ["facts", "answer", "verify"]  # the query graph's own steps
    assert isinstance(out, query.GraphAnswer) and out.verified and out.attempts == 1
    assert out.citations == (CHUNKS[0].chunk_id,) and out.answer.startswith("NVIDIA cut")


def test_the_stream_gives_the_steps_then_the_answer(monkeypatch) -> None:
    monkeypatch.setattr(understand, "understand", lambda q, history, d: Understood(q))
    monkeypatch.setattr(query.llm, "ask", no_values)
    monkeypatch.setattr(chain, "build_context", lambda *args: CHUNKS)
    monkeypatch.setattr(chain, "answer_from_context", lambda *args, **kwargs: ANSWER)
    events = list(ask.stream_in_conversation("Scope 1?", [NVIDIA], [], CHUNKS, Retriever()))
    steps = [name for kind, name in events if kind == "step"]
    assert steps[0] == "understand" and steps[-3:] == ["facts", "answer", "verify"]
    assert events[-1][0] == "done" and events[-1][1][1].answer == ANSWER.answer


def test_a_failure_ends_the_stream_with_its_error(monkeypatch) -> None:
    def broken(*args):
        raise RuntimeError("the model is down")

    monkeypatch.setattr(understand, "understand", lambda q, history, d: Understood(q))
    monkeypatch.setattr(query.llm, "ask", no_values)
    monkeypatch.setattr(chain, "build_context", broken)
    events = list(ask.stream_in_conversation("Scope 1?", [NVIDIA], [], CHUNKS, Retriever()))
    assert events[0] == ("step", "understand")
    assert events[-1][0] == "error" and "the model is down" in str(events[-1][1])
