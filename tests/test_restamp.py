import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from esg.restamp import restamp, stage_module

DOC = "nvidia_fy2025_sr"


def stage_with(current: dict) -> SimpleNamespace:
    return SimpleNamespace(inputs=lambda doc_id, clean_dir: dict(current))


def stored(out: Path, inputs: dict) -> Path:
    out.mkdir(exist_ok=True)
    path = out / f"{DOC}.meta.json"
    path.write_text(json.dumps({"doc_id": DOC, "inputs": inputs}))
    return path


def test_only_a_code_change_is_restamped(tmp_path: Path) -> None:
    out = tmp_path / "out"
    old = {"clean": "c1", "settings": "s1", "code": "old"}
    path = stored(out, old)
    assert restamp(stage_with(old | {"code": "new"}), DOC, out, tmp_path) == "restamped"
    meta = json.loads(path.read_text())
    assert meta["inputs"]["code"] == "new" and meta["restamped"][0]["code"] == "old"
    assert restamp(stage_with(old | {"code": "new"}), DOC, out, tmp_path) == "up to date"


def test_a_report_with_other_changed_inputs_is_built_again(tmp_path: Path) -> None:
    out = tmp_path / "out"
    old = {"clean": "c1", "settings": "s1", "code": "old"}
    path = stored(out, old)
    done = restamp(stage_with(old | {"clean": "c2", "code": "new"}), DOC, out, tmp_path)
    assert done.startswith("not restamped: clean changed")
    assert json.loads(path.read_text())["inputs"] == old
    assert restamp(stage_with(old), "other_doc", out, tmp_path).startswith("no output")


def test_only_stages_that_keep_fingerprints_can_be_restamped() -> None:
    assert stage_module("entities").__name__ == "esg.ner.entities"
    with pytest.raises(SystemExit, match="keeps no fingerprints"):
        stage_module("download")
    with pytest.raises(SystemExit, match="unknown stage"):
        stage_module("nothing")
