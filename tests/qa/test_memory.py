import dataclasses

import pytest

from esg.indexing.chunks import Chunk
from esg.qa import answer as chain
from esg.qa import flow, memory, understand
from esg.qa import graph as query
from esg.qa.answer import Answer, AnswerOutput
from esg.qa.understand import Turn, Understood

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
    def __call__(self, prompt, output, config):
        if output.__name__ == "Route":
            return output.model_validate(TEXT)
        return output.model_validate({"answer": "NVIDIA cut 4% (C1).", "found": True,
                                      "citations": ["C1"]})  # fmt: skip


@pytest.fixture
def kept(tmp_path, monkeypatch):
    """Conversations in a file of the test's own; questions understood as asked, recording the
    turns each was understood with; one report answered from fixed passages."""
    monkeypatch.setattr(memory, "PATH", tmp_path / "conversations.sqlite")
    heard = []

    def read(question, history, doc_ids):
        heard.append(list(history))
        return Understood(question)

    monkeypatch.setattr(understand, "understand", read)
    monkeypatch.setattr(query.llm, "ask", Model())
    monkeypatch.setattr(chain, "build_context", lambda *args: CHUNKS)
    monkeypatch.setattr(chain, "answer_from_context", lambda question, *args, **kwargs: Answer(
        question, f"answer to {question}", True, None, None, (), (), "", 0.1))  # fmt: skip
    return heard


def ask(question, docs=(NVIDIA,), history=(), conversation="conv-0001"):
    return flow.run(question, list(docs), list(history), CHUNKS, Retriever(),
                    conversation_id=conversation)  # fmt: skip


def test_a_follow_up_is_understood_from_the_turns_the_server_keeps(kept) -> None:
    ask("Scope 1?")
    ask("And in 2024?")  # the browser sends no turns
    assert kept[1] == [Turn("Scope 1?", "answer to Scope 1?")]
    assert memory.turns("conv-0001") == [
        Turn("Scope 1?", "answer to Scope 1?"), Turn("And in 2024?", "answer to And in 2024?"),
    ]  # fmt: skip
    assert memory.turns("another-conversation") == []


def test_a_follow_up_is_remembered_as_the_question_it_stands_for(kept, monkeypatch) -> None:
    written = {"and the year before?": "What were NVIDIA's Scope 1 emissions in 2024?"}

    def read(question, history, doc_ids):
        kept.append(list(history))
        return Understood(written.get(question, question))

    monkeypatch.setattr(understand, "understand", read)
    for question in ("NVIDIA's Scope 1 in 2025?", "and the year before?", "and before that?"):
        ask(question)
    asked = [t.question for t in kept[2]]
    assert asked == ["NVIDIA's Scope 1 in 2025?", "What were NVIDIA's Scope 1 emissions in 2024?"]


def test_the_browsers_turns_stand_in_when_the_server_has_none(kept) -> None:
    earlier = [Turn("Scope 1?", "12,952 MT CO2e.")]  # kept before a restart
    ask("And in 2024?", history=earlier)
    assert kept[0] == earlier
    assert memory.turns("conv-0001") == [*earlier, Turn("And in 2024?", "answer to And in 2024?")]


def test_a_conversation_without_an_id_is_not_kept(kept) -> None:
    flow.run("Scope 1?", [NVIDIA], [], CHUNKS, Retriever())
    assert not memory.PATH.exists()


def state(conversation="conv-0001"):
    return memory.saver().get_tuple(memory.config(conversation)).checkpoint["channel_values"]


def test_an_answer_over_several_reports_is_read_back_as_it_was_kept(kept, monkeypatch) -> None:
    monkeypatch.setattr(query.llm, "ask", Model())
    ask("What did they cut?", docs=DOCS)
    kept_state = state()  # a type the checkpointer may not read would come back as something else
    assert isinstance(kept_state["result"], query.GraphAnswer)
    assert isinstance(kept_state["draft"], AnswerOutput)
    assert isinstance(kept_state["context"][0], Chunk) and isinstance(kept_state["turns"][0], Turn)
    assert plain(kept_state["result"].sources[CHUNKS[0].chunk_id]) == plain(CHUNKS[0])


def test_every_type_named_goes_through_the_checkpointer(tmp_path) -> None:
    serde = memory.saver(tmp_path / "c.sqlite").serde
    fact = query.Fact("fact:x", "[F1] Scope 1: 12,952", NVIDIA, ("#/tables/3",), (29,), 3)
    for value in [CHUNKS[0], fact, Turn("q", "a"), AnswerOutput(answer="a", found=True),
                  Answer("q", "a", True, None, None, (), (), "", 0.1),
                  query.GraphAnswer("q", "a", True, None, None, (), (), "", 0.1,
                                    sources={"fact:x": fact})]:  # fmt: skip
        back = serde.loads_typed(serde.dumps_typed(value))
        # the same type and values; msgpack gives a tuple back as a list
        assert type(back) is type(value) and plain(back) == plain(value)


def plain(value):
    """A value with its tuples as lists, for comparing what the checkpointer gives back."""
    if dataclasses.is_dataclass(value):
        return {f.name: plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if hasattr(value, "model_dump"):
        return plain(value.model_dump())
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    return value


def test_nothing_of_one_question_stays_for_the_next(kept, monkeypatch) -> None:
    monkeypatch.setattr(query.llm, "ask", Model())
    ask("What did they cut?", docs=DOCS)
    ask("Scope 1?")
    kept_state = state()
    assert isinstance(kept_state["result"], Answer) and kept_state["draft"] is None
    assert kept_state["facts"] == [] and kept_state["problems"] == []
    assert kept_state["route"]["intent"] == "text"  # this question's own
    assert [t.question for t in kept_state["turns"]] == ["What did they cut?", "Scope 1?"]
