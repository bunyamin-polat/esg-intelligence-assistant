import json
from pathlib import Path

import pytest

from esg.extraction import kpi, mapper, rules
from esg.extraction.records import Observation

DOC = "nvidia_fy2025_sr"


def found(*args, **kwargs) -> list[Observation]:
    common = dict(doc_id=DOC, page=29, element_id="#/tables/3", row=3, col=1, method="llm_mapper")
    return [
        Observation(metric="scope1", fiscal_year=2025, value=12952, unit="MT CO2e",
                    value_std=12952, bbox=(1.0, 2.0, 3.0, 4.0), cell_text="12,952 1",
                    label="Scope 1", footnote="1", **common),
        Observation(metric="scope1", fiscal_year=2024, value=11896, unit=None, value_std=None,
                    bbox=None, cell_text="11,896", label="Scope 1", **common),
    ]  # fmt: skip


@pytest.fixture
def dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    clean, out = tmp_path / "clean", tmp_path / "kpi"
    clean.mkdir()
    (clean / f"{DOC}.jsonl").write_text(json.dumps({"type": "text"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(mapper, "extract", found)
    monkeypatch.setattr(kpi, "ollama_running", lambda: True)
    return clean, out


def test_writes_checked_observations_and_skips_an_unchanged_report(dirs, capsys) -> None:
    clean, out = dirs
    assert kpi.main(["--docs", DOC], out_dir=out, clean_dir=clean) == 0
    records = [json.loads(line) for line in (out / f"{DOC}.jsonl").read_text().splitlines()]
    assert [(r["fiscal_year"], r["value_std"], r["flags"]) for r in records] == [
        (2025, 12952, []),
        (2024, None, ["unit_unknown"]),
    ]
    assert records[0]["bbox"] == [1.0, 2.0, 3.0, 4.0] and records[0]["footnote"] == "1"
    meta = json.loads((out / f"{DOC}.meta.json").read_text())
    assert meta["n_observations"] == 2 and meta["flags"] == {"unit_unknown": 1}
    assert set(meta["inputs"]) == {"clean", "schema", "prompt", "settings", "code"}
    assert isinstance(meta["usage"], dict)  # the calls' tokens, cost, seconds and retries

    kpi.main(["--docs", DOC], out_dir=out, clean_dir=clean)
    assert "up to date, skipped" in capsys.readouterr().out
    (clean / f"{DOC}.jsonl").write_text(json.dumps({"type": "table"}) + "\n", encoding="utf-8")
    assert not kpi.is_up_to_date(DOC, out, clean)  # the clean output changed


def test_the_code_fingerprint_covers_the_label_rules() -> None:
    assert rules in kpi.CODE  # the mapper matches labels with them


def test_stops_with_a_message_when_ollama_is_not_running(dirs, monkeypatch, capsys) -> None:
    clean, out = dirs
    monkeypatch.setattr(kpi.llm, "is_local", lambda model: True)  # a local mapper needs Ollama
    monkeypatch.setattr(kpi, "ollama_running", lambda: False)
    assert kpi.main(["--docs", DOC], out_dir=out, clean_dir=clean) == 1
    assert "Ollama is not running" in capsys.readouterr().err
    assert not (out / f"{DOC}.jsonl").exists()


def test_a_report_that_fails_does_not_stop_the_others(dirs, monkeypatch, capsys) -> None:
    clean, out = dirs
    other = "amd_fy2025_crr"
    (clean / f"{other}.jsonl").write_text(json.dumps({"type": "text"}) + "\n", encoding="utf-8")

    def extract(method, doc_id, *args, **kwargs):
        if doc_id == other:
            raise RuntimeError("the model gave no answer")
        return found()

    monkeypatch.setattr(mapper, "extract", extract)
    assert kpi.main(["--docs", other, DOC], out_dir=out, clean_dir=clean) == 1
    assert (out / f"{DOC}.jsonl").exists() and not (out / f"{other}.jsonl").exists()
    assert f"{other}: failed, RuntimeError: the model gave no answer" in capsys.readouterr().err


def test_a_report_with_decimal_commas_gets_no_values_and_a_note(dirs, monkeypatch, capsys) -> None:
    clean, out = dirs
    cells = [{"text": t} for t in ("Scope 1", "1.234,5", "0,8", "45,2 %", "12.952")]
    table = {"type": "table", "cells": cells}
    (clean / f"{DOC}.jsonl").write_text(json.dumps(table) + "\n", encoding="utf-8")
    monkeypatch.setattr(mapper, "extract", lambda *a, **k: pytest.fail("no model call"))
    assert kpi.main(["--docs", DOC], out_dir=out, clean_dir=clean) == 0
    assert (out / f"{DOC}.jsonl").read_text() == ""
    meta = json.loads((out / f"{DOC}.meta.json").read_text())
    assert meta["n_observations"] == 0
    assert meta["number_format"] == {"comma_grouped": 0, "decimal_comma": 3, "readable": False}
    assert meta["note"].startswith("No KPIs read: 3 table cells write decimals with a comma")
    assert '("1.234,5", "0,8", "45,2 %")' in meta["note"]
    assert meta["note"] in capsys.readouterr().out


def test_a_report_in_us_format_has_no_note(dirs) -> None:
    clean, out = dirs
    kpi.main(["--docs", DOC], out_dir=out, clean_dir=clean)
    meta = json.loads((out / f"{DOC}.meta.json").read_text())
    assert meta["number_format"]["readable"] and "note" not in meta
