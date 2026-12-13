from pathlib import Path

import pytest

from esg.stages import StageBusy, each_document, only_run


def test_a_failing_report_is_skipped_and_the_others_go_on(capsys) -> None:
    done = []

    def work(doc_id: str) -> None:
        if doc_id == "b":
            raise ValueError("no text layer")
        done.append(doc_id)

    assert each_document(["a", "b", "c"], work) == 1
    assert done == ["a", "c"]
    err = capsys.readouterr().err
    assert "b: failed, ValueError: no text layer" in err and "1 of 3 reports failed: b" in err
    assert each_document(["a", "c"], work) == 0


def test_a_single_report_raises_its_own_error() -> None:
    def work(doc_id: str) -> None:
        raise ValueError("no text layer")

    with pytest.raises(ValueError, match="no text layer"):  # an upload's screen shows it
        each_document(["upload"], work)


def test_a_second_run_of_a_stage_stops_while_the_first_writes(tmp_path: Path) -> None:
    with only_run("kpi", tmp_path):
        busy = pytest.raises(StageBusy, match="another run of the kpi stage")
        with busy, only_run("kpi", tmp_path):
            pass
        with only_run("entities", tmp_path):  # another stage is free to run
            pass
    with only_run("kpi", tmp_path):  # released when the first run ended
        pass
