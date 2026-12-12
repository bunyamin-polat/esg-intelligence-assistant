"""Model calls run in parallel: the order of the results, and how many run at once."""

import threading
from pathlib import Path

import pytest

from esg.extraction import llm


def test_results_keep_the_items_order_while_the_calls_run_at_once() -> None:
    together = threading.Barrier(3, timeout=5)  # breaks unless three calls wait at once

    def call(x: int) -> int:
        together.wait()
        return x * 2

    assert llm.in_parallel(call, [1, 2, 3], workers=3) == [2, 4, 6]


def test_the_first_error_is_raised() -> None:
    def call(x: int) -> int:
        if x == 2:
            raise ValueError("no answer")
        return x

    with pytest.raises(ValueError, match="no answer"):
        llm.in_parallel(call, [1, 2, 3], workers=2)


def test_the_number_comes_from_the_environment_then_params(monkeypatch, tmp_path: Path) -> None:
    params = tmp_path / "params.yaml"
    monkeypatch.setattr(llm.paths, "PARAMS", params)
    monkeypatch.delenv("ESG_LLM_PARALLEL_CALLS", raising=False)
    assert llm.parallel_calls() == 1  # no params file
    params.write_text("active_docs: []\nllm_parallel_calls: 4\n", encoding="utf-8")
    assert llm.parallel_calls() == 4
    monkeypatch.setenv("ESG_LLM_PARALLEL_CALLS", "2")
    assert llm.parallel_calls() == 2
