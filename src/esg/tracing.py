"""Traces of question answering in MLflow: each question's steps with their inputs, outputs,
seconds and tokens, in the experiment `qa_traces` (`make mlflow`, tab Traces).

Tracing is off unless `ESG_TRACING=1` is set for the app, an evaluation or a script, so tests
and ordinary runs leave no traces. The first span turns it on: MLflow's LangChain autolog then
traces every model call and the query graph's nodes, and the steps that are plain code (the
question as a whole, the search, the reranker) get a span of their own from `span()`, which does
nothing while tracing is off.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from esg import paths

EXPERIMENT = "qa_traces"
TEXT_CHARS = 300  # of a chunk's text in a trace

_on = False
_lock = threading.Lock()


def wanted() -> bool:
    return os.environ.get("ESG_TRACING", "").lower() not in ("", "0", "false", "no")


def store(experiment: str) -> Any:
    """The `mlflow` module set to `experiment` in the project's store (or MLFLOW_TRACKING_URI)."""
    import mlflow  # slow to import; only when something is traced or logged

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(experiment)
    return mlflow


def enable(experiment: str = EXPERIMENT) -> None:
    """Send traces to the project's MLflow store (or MLFLOW_TRACKING_URI), once per process."""
    global _on
    with _lock:
        if _on:
            return
        store(experiment).langchain.autolog()  # model calls, chains and the LangGraph nodes
        _on = True


def disable() -> None:
    global _on
    with _lock:
        if not _on:
            return
        import mlflow

        mlflow.langchain.autolog(disable=True)
        _on = False


@contextmanager
def span(name: str, kind: str = "CHAIN", **inputs: Any) -> Iterator[Any]:
    """A span around plain code, with its inputs; yields None while tracing is off."""
    if not _on and wanted():
        enable()
    if not _on:
        yield None
        return
    import mlflow

    with mlflow.start_span(name=name, span_type=kind) as current:
        current.set_inputs(inputs)
        yield current


def session(conversation_id: str | None) -> None:
    """Group the current trace with the other questions of its conversation."""
    if _on and conversation_id:
        import mlflow

        mlflow.update_current_trace(session_id=conversation_id)


def outputs(current: Any, value: Any) -> None:
    if current is not None:
        current.set_outputs(value)


def documents(chunks: Sequence[Any]) -> list[dict[str, Any]]:
    """Chunks as MLflow shows retrieved documents."""
    return [
        {
            "id": c.chunk_id,
            "page_content": c.text[:TEXT_CHARS],
            "metadata": {"doc_id": c.doc_id, "pages": list(c.pages)},
        }
        for c in chunks
    ]
