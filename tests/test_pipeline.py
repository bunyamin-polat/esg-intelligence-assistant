import importlib.util
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from esg import pipeline


def test_every_configured_stage_is_an_importable_module() -> None:
    stages = pipeline.load_stages()
    assert [s.name for s in stages][:3] == ["download", "register", "validate"]
    assert len({s.name for s in stages}) == len(stages)
    for stage in stages:
        assert importlib.util.find_spec(stage.module) is not None, stage.module


def test_main_runs_stages_in_order_and_stops_at_a_failure(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "pipeline.yaml"
    config.write_text(
        "stages:\n"
        "  - {name: a, module: m.a}\n"
        "  - {name: b, module: m.b}\n"
        "  - {name: c, module: m.c}\n",
        encoding="utf-8",
    )
    calls = []

    def fake_run(cmd, cwd):
        calls.append(cmd[-1])
        return subprocess.CompletedProcess(cmd, returncode=1 if cmd[-1] == "m.b" else 0)

    monkeypatch.setattr(pipeline.subprocess, "run", fake_run)
    assert pipeline.main(config) == 1
    assert calls == ["m.a", "m.b"]


def fake_stages(tmp_path: Path, monkeypatch, failing: str = "") -> tuple[Path, list]:
    config = tmp_path / "pipeline.yaml"
    config.write_text(
        "stages:\n"
        + "".join(f"  - {{name: {n}, module: m.{n}}}\n" for n in
                  ("download", "register", "validate", "parse", "kpi", "build_db"))
        ,
        encoding="utf-8",
    )  # fmt: skip
    calls: list = []

    def module(name: str):
        def main(*args):
            calls.append((name, *args))
            return 1 if name == f"m.{failing}" else 0

        return SimpleNamespace(main=main)

    monkeypatch.setattr(pipeline.importlib, "import_module", module)
    return config, calls


def test_runs_one_report_through_its_stages_in_process(tmp_path: Path, monkeypatch) -> None:
    config, calls = fake_stages(tmp_path, monkeypatch)
    heard = []
    pipeline.run_document("acme_fy2024_upload", lambda n, s: heard.append((n, s)), config)
    assert calls == [
        ("m.parse", ["--docs", "acme_fy2024_upload"]),
        ("m.kpi", ["--docs", "acme_fy2024_upload"]),
        ("m.build_db",),
    ]
    assert heard[:2] == [("parse", "running"), ("parse", "done")]
    assert [s.name for s in pipeline.document_stages(config)] == ["parse", "kpi", "build_db"]


def test_stops_at_the_stage_that_fails(tmp_path: Path, monkeypatch) -> None:
    config, calls = fake_stages(tmp_path, monkeypatch, failing="kpi")
    heard = []
    with pytest.raises(RuntimeError, match="stage kpi failed"):
        pipeline.run_document("x_fy2024_upload", lambda n, s: heard.append((n, s)), config)
    assert heard[-1] == ("kpi", "failed")
    assert [c[0] for c in calls] == ["m.parse", "m.kpi"]
