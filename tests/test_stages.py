from pathlib import Path
from types import ModuleType

import pytest

from esg.stages import StageBusy, code_fingerprint, each_document, only_run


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


STAGE = '''"""A stage."""
import sys

LIMIT = 3


def work(x):
    """Doubles x."""
    return x * LIMIT


def main():
    print(work(2))


if __name__ == "__main__":
    sys.exit(main())
'''


def fingerprint_of(tmp_path: Path, source: str) -> str:
    path = tmp_path / "stage.py"
    path.write_text(source)
    module = ModuleType("stage")
    module.__file__ = str(path)
    return code_fingerprint(module)


def test_a_change_in_how_a_stage_runs_keeps_its_fingerprint(tmp_path: Path) -> None:
    before = fingerprint_of(tmp_path, STAGE)
    same = [
        STAGE.replace('"""Doubles x."""', '"""Multiplies x by the limit."""'),  # docstring
        STAGE.replace("LIMIT = 3", "LIMIT = 3  # the cap"),  # comment
        STAGE.replace("return x * LIMIT", "return (x\n            * LIMIT)"),  # layout
        STAGE.replace("print(work(2))", "for x in (1, 2):\n        print(work(x))"),  # main
        STAGE.replace("sys.exit(main())", "main()"),  # the entry point
    ]
    for source in same:
        assert fingerprint_of(tmp_path, source) == before
    changed = [
        STAGE.replace("LIMIT = 3", "LIMIT = 4"),
        STAGE.replace("return x * LIMIT", "return x + LIMIT"),
    ]
    for source in changed:
        assert fingerprint_of(tmp_path, source) != before
