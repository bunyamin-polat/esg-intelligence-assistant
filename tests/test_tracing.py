import pytest

from esg import tracing
from esg.indexing.chunks import Chunk
from esg.qa import answer

CHUNKS = [
    Chunk("d:section:0", "d", "section", "Scope 1: FY25 12,952", (29,), ("#/tables/3",), ()),
    Chunk("d:section:1", "d", "section", "Water withdrawal", (31,), ("#/texts/9",), ()),
]


class Search:
    def search(self, question: str, k: int) -> list[str]:
        return ["d:section:0", "d:section:1"][:k]


def test_tracing_is_off_unless_asked(monkeypatch) -> None:
    monkeypatch.delenv("ESG_TRACING", raising=False)
    with tracing.span("ask", question="q") as current:
        assert current is None
    assert answer.build_context("q", CHUNKS, Search(), "retrieved", 1500) == CHUNKS


@pytest.fixture
def traced(tmp_path, monkeypatch):
    monkeypatch.setenv("ESG_TRACING", "1")
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{tmp_path / 'mlflow.db'}")
    yield
    tracing.disable()


def test_a_search_leaves_its_question_and_passages_in_a_trace(traced) -> None:
    import mlflow

    with tracing.span("ask", question="What was Scope 1?") as root:
        found = answer.build_context("What was Scope 1?", CHUNKS, Search(), "retrieved", 1500)
        tracing.outputs(root, {"answer": "12,952"})
    mlflow.flush_trace_async_logging()
    trace = mlflow.get_trace(mlflow.get_last_active_trace_id())
    spans = {s.name: s for s in trace.data.spans}
    assert set(spans) == {"ask", "retrieve"} and found == CHUNKS
    assert spans["retrieve"].span_type == "RETRIEVER"
    assert spans["retrieve"].inputs == {"question": "What was Scope 1?", "mode": "retrieved"}
    assert [d["id"] for d in spans["retrieve"].outputs] == ["d:section:0", "d:section:1"]
    assert spans["retrieve"].outputs[0]["metadata"] == {"doc_id": "d", "pages": [29]}
    assert spans["ask"].outputs == {"answer": "12,952"}
