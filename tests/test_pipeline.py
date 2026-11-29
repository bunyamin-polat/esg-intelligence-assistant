import importlib.util
import subprocess
from pathlib import Path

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
