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


def test_each_stage_has_its_own_calls_and_timeout(monkeypatch, tmp_path: Path) -> None:
    params = tmp_path / "params.yaml"
    monkeypatch.setattr(llm.paths, "PARAMS", params)
    monkeypatch.delenv("ESG_LLM_PARALLEL_CALLS", raising=False)
    assert llm.parallel_calls("kpi") == 1  # no params file
    params.write_text(
        "llm_calls:\n  kpi: {parallel: 4, timeout_s: 120}\n  summarize: {timeout_s: 180}\n",
        encoding="utf-8",
    )
    assert (llm.parallel_calls("kpi"), llm.parallel_calls("summarize")) == (4, 1)
    monkeypatch.setenv("ESG_LLM_PARALLEL_CALLS", "2")  # an experiment's override, any stage
    assert llm.parallel_calls("summarize") == 2
    assert llm.with_call_settings({"model": "m"}, "kpi") == {"model": "m", "timeout": 120}
    assert llm.with_call_settings({"timeout": 30}, "kpi") == {"timeout": 30}  # the role's own
    assert llm.with_call_settings({}, "entities") == {}  # no setting for the stage
