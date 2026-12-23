import importlib.util
import sys
import threading
from pathlib import Path

import pytest

from esg import pipeline

GATES = ("download", "register", "validate")


def test_every_configured_stage_is_an_importable_module() -> None:
    stages = pipeline.load_stages()
    assert [s.name for s in stages][:3] == list(GATES)
    assert len({s.name for s in stages}) == len(stages)
    for stage in stages:
        assert importlib.util.find_spec(stage.module) is not None, stage.module


def test_the_stages_that_read_only_the_clean_report_run_at_once() -> None:
    groups = [[s.name for s in wave] for wave in pipeline.waves(pipeline.load_stages())]
    assert groups == [
        ["download"],
        ["register"],
        ["validate"],
        ["parse"],
        ["clean"],
        ["kpi", "index", "entities", "summarize"],
        ["build_db"],
    ]


def test_a_stage_needs_the_one_before_it_unless_it_names_its_needs(tmp_path: Path) -> None:
    config = tmp_path / "pipeline.yaml"
    config.write_text(
        "stages:\n  - {name: a, module: m.a}\n  - {name: b, module: m.b}\n"
        "  - {name: c, module: m.c, needs: [a]}\n",
        encoding="utf-8",
    )
    assert [s.needs for s in pipeline.load_stages(config)] == [(), ("a",), ("a",)]
    config.write_text(
        "stages:\n  - {name: a, module: m.a, needs: [b]}\n  - {name: b, module: m.b}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="not listed before it"):
        pipeline.load_stages(config)


def write_config(tmp_path: Path) -> Path:
    """Three gates, then parse; kpi and index both need parse; the database needs both."""
    config = tmp_path / "pipeline.yaml"
    config.write_text(
        "stages:\n"
        + "".join(f"  - {{name: {n}, module: m.{n}, gate: true}}\n" for n in GATES)
        + "  - {name: parse, module: m.parse}\n"
        "  - {name: kpi, module: m.kpi, needs: [parse]}\n"
        "  - {name: index, module: m.index, needs: [parse]}\n"
        "  - {name: build_db, module: m.build_db, needs: [kpi, index]}\n",
        encoding="utf-8",
    )
    return config


def fake_processes(monkeypatch, failing: str = "", together: tuple[str, ...] = ()) -> list:
    """Stands in for the stage processes: records each command, fails `failing`'s. The stages in
    `together` wait for each other, so they pass only if they run at the same time."""
    calls: list = []
    barrier = threading.Barrier(len(together), timeout=5) if together else None

    def run_process(cmd, prefix=None):
        module = cmd[cmd.index("-m") + 1]
        calls.append(tuple(cmd[cmd.index("-m") + 1 :]))
        if barrier and module.removeprefix("m.") in together:
            barrier.wait()  # raises if the other stage does not run beside this one
        return 1 if module == f"m.{failing}" else 0

    monkeypatch.setattr(pipeline, "run_process", run_process)
    return calls


def test_a_failing_gate_stops_the_run(tmp_path: Path, monkeypatch) -> None:
    calls = fake_processes(monkeypatch, failing="validate")
    assert pipeline.main(write_config(tmp_path)) == 1
    assert calls == [("m.download",), ("m.register",), ("m.validate",)]


def test_a_stage_with_failed_reports_lets_the_others_build(tmp_path: Path, monkeypatch) -> None:
    calls = fake_processes(monkeypatch, failing="kpi", together=("kpi", "index"))
    assert pipeline.main(write_config(tmp_path)) == 1  # the run says that reports failed ...
    assert calls[-1] == ("m.build_db",)  # ... and builds the database from the rest
    assert {c[0] for c in calls[-3:-1]} == {"m.kpi", "m.index"}


def test_runs_one_report_through_its_stages_at_once_where_it_can(
    tmp_path: Path, monkeypatch
) -> None:
    calls = fake_processes(monkeypatch, together=("kpi", "index"))
    heard: list = []
    pipeline.run_document(
        "acme_fy2024_upload", lambda n, s: heard.append((n, s)), write_config(tmp_path)
    )
    doc = ("--docs", "acme_fy2024_upload")
    assert calls[0] == ("m.parse", *doc)
    assert sorted(calls[1:3]) == [("m.index", *doc), ("m.kpi", *doc)]
    assert calls[3] == ("m.build_db",)  # always from every report
    assert heard[:2] == [("parse", "running"), ("parse", "done")]
    assert set(heard[2:4]) == {("kpi", "running"), ("index", "running")}
    assert set(heard[4:6]) == {("kpi", "done"), ("index", "done")}
    assert [s.name for s in pipeline.document_stages(write_config(tmp_path))] == [
        "parse", "kpi", "index", "build_db",
    ]  # fmt: skip


def test_stops_after_the_stages_beside_a_failing_one_end(tmp_path: Path, monkeypatch) -> None:
    calls = fake_processes(monkeypatch, failing="kpi", together=("kpi", "index"))
    heard: list = []
    with pytest.raises(RuntimeError, match=r"stage kpi failed \(exit 1\)"):
        pipeline.run_document(
            "x_fy2024_upload", lambda n, s: heard.append((n, s)), write_config(tmp_path)
        )
    assert ("kpi", "failed") in heard and ("index", "done") in heard
    assert "m.build_db" not in [c[0] for c in calls]


def test_a_stage_whose_process_does_not_start_fails(tmp_path: Path, monkeypatch) -> None:
    def broken(cmd, prefix=None):
        raise OSError("no such interpreter")

    monkeypatch.setattr(pipeline, "run_process", broken)
    heard: list = []
    with pytest.raises(RuntimeError, match="stage parse failed"):
        pipeline.run_document(
            "x_fy2024_upload", lambda n, s: heard.append((n, s)), write_config(tmp_path)
        )
    assert heard == [("parse", "running"), ("parse", "failed")]


def test_stages_running_at_once_print_with_their_name(capsys) -> None:
    code = pipeline.run_process([sys.executable, "-c", "print('one'); print('two')"], "[kpi] ")
    assert code == 0
    assert capsys.readouterr().out == "[kpi] one\n[kpi] two\n"
    assert pipeline.run_process([sys.executable, "-c", "raise SystemExit(3)"], "[kpi] ") == 3


def test_the_catalogue_checks_are_the_gates() -> None:
    assert [s.name for s in pipeline.load_stages() if s.gate] == list(GATES)


def test_a_catalogue_report_runs_the_gates_for_itself(tmp_path: Path, monkeypatch) -> None:
    config = write_config(tmp_path)
    calls = fake_processes(monkeypatch, together=("kpi", "index"))
    pipeline.run_document("x_fy2024_sr", path=config, gates=True)
    doc = ("--docs", "x_fy2024_sr")
    assert calls[:4] == [("m.download", *doc), ("m.register", *doc), ("m.validate", *doc),
                         ("m.parse", *doc)]  # fmt: skip
    assert calls[-1] == ("m.build_db",)
    assert pipeline.stage_names(gates=True, path=config)[:3] == list(GATES)
    assert pipeline.stage_names(path=config)[0] == "parse"

    calls = fake_processes(monkeypatch, failing="download")
    with pytest.raises(RuntimeError, match="stage download failed"):
        pipeline.run_document("x_fy2024_sr", path=config, gates=True)
    assert calls == [("m.download", *doc)]
