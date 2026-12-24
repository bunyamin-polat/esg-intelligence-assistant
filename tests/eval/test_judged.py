"""The jury's recorded judgements, exported from the MLflow store to eval/judged/ (T180)."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import yaml

from esg.eval import judged

JURY = ("gpt-6.2-sol", "gemini-4-hydrogen", "claude-sonnet-5.5")


def claim(verdict: str) -> dict[str, str]:
    return {"claim": "Scope 1 was 12,952 t.", "verdict": verdict, "reason": "Table on page 29."}


def store(tmp: Path) -> Path:
    """An MLflow store with an answer run, a deleted one, one whose artifact is gone and two
    summary runs, one of them not judged."""
    db = tmp / "mlflow.db"
    art = tmp / "artifacts"
    good, summ, plain = art / "good", art / "summ", art / "plain"
    for d in (good, summ, plain):
        d.mkdir(parents=True)
    verdicts = {
        "gpt-6.2-sol": {"claims": [claim("supported")], "faithfulness": "supported",
                        "relevancy": "relevant", "problem": ""},
        "gemini-4-hydrogen": {"claims": [claim("not_supported")], "faithfulness": "partly",
                              "relevancy": "relevant", "problem": "The year is not given."},
        "claude-sonnet-5.5": None,  # the juror's call failed
    }  # fmt: skip
    (good / "quality.json").write_text(json.dumps({"questions": [
        {"id": "q01", "type": "numeric_metric", "question": "What  were\nScope 1 emissions?",
         "answer": "12,952 t.", "found": True, "correctness": 1.0,
         "faithfulness_verdict": "supported", "relevancy_verdict": "relevant",
         "verdicts": verdicts},
        {"id": "q02", "type": "narrative", "question": "A question asked before the set changed",
         "answer": "No.", "found": False, "verdicts": {}},
    ]}))  # fmt: skip
    (summ / "verdicts.json").write_text(json.dumps({"bullets": [
        {"text": "Scope 1 fell.", "pages": [29], "topic": "climate", "kind": "state",
         "verdicts": {"gpt-6.2-sol": {"verdict": "supported", "problem": ""},
                      "gemini-4-hydrogen": {"verdict": "partly", "problem": "No base year."},
                      "claude-sonnet-5.5": {"verdict": "supported", "problem": ""}}},
        {"text": "Water use rose.", "pages": [31], "topic": "water", "kind": "state",
         "verdicts": {"gpt-6.2-sol": {"verdict": "partly", "problem": "Rounded."},
                      "gemini-4-hydrogen": None,
                      "claude-sonnet-5.5": {"verdict": "partly", "problem": ""}}},
    ]}))  # fmt: skip
    with closing(sqlite3.connect(db)) as con:
        con.executescript(
            "create table experiments (experiment_id integer, name text);"
            "create table runs (run_uuid text, name text, experiment_id integer,"
            " start_time integer, artifact_uri text, lifecycle_stage text);"
            "create table params (key text, value text, run_uuid text);"
            "create table latest_metrics (key text, value real, run_uuid text);"
        )
        experiments = [(1, "qa_quality"), (2, "summary")]
        con.executemany("insert into experiments values (?, ?)", experiments)
        con.executemany("insert into runs values (?, ?, ?, ?, ?, ?)", [
            ("aaaaaaaa1", "pilot · chain · qwen", 1, 1765700000000, f"file://{good}", "active"),
            ("bbbbbbbb2", "deleted run", 1, 1765700100000, f"file://{good}", "deleted"),
            ("cccccccc3", "moved run", 1, 1765700200000, f"file://{art / 'gone'}", "active"),
            ("dddddddd4", "map_reduce · qwen", 2, 1765100000000, f"file://{summ}", "active"),
            ("eeeeeeee5", "map_reduce · qwen", 2, 1765100100000, f"file://{plain}", "active"),
        ])  # fmt: skip
        con.executemany("insert into params values (?, ?, ?)", [
            ("dataset", "pilot", "aaaaaaaa1"), ("system", "chain", "aaaaaaaa1"),
            ("model", "openrouter:qwen/qwen3.8-27b", "aaaaaaaa1"),
            ("prompt", "qa_answer_v1.md", "aaaaaaaa1"), ("self_juror", "none", "aaaaaaaa1"),
            ("doc_id", "nvidia_fy2025_sr", "dddddddd4"), ("method", "map_reduce", "dddddddd4"),
            ("prompts", "summary_map_v1.md,summary_reduce_v1.md", "dddddddd4"),
        ])  # fmt: skip
        con.executemany("insert into latest_metrics values (?, ?, ?)", [
            ("correctness", 1.0, "aaaaaaaa1"), ("seconds", 1.3, "aaaaaaaa1"),
            ("support", 0.5, "dddddddd4"),
        ])  # fmt: skip
        con.commit()
    return db


def reference_set(tmp: Path) -> dict[str, Path]:
    path = tmp / "pilot.yaml"
    path.write_text(yaml.safe_dump({"questions": [
        {"id": "q01", "question": "What were Scope 1 emissions?", "answer": "12,952 MT CO2e"},
        {"id": "q02", "question": "The question as the set words it now", "answer": "Yes."},
    ]}))  # fmt: skip
    return {"pilot": path, "esg5": tmp / "missing.yaml"}


def test_each_answer_carries_its_reference_and_every_jurors_claims(tmp_path: Path) -> None:
    with closing(sqlite3.connect(store(tmp_path))) as con:
        found = judged.answer_runs(con, reference_set(tmp_path))
    assert found["skipped"] == ["moved run"]  # the deleted run is not read at all
    assert found["unmatched"] == 1
    (run,) = found["runs"]
    assert run == {
        "id": "aaaaaaaa", "name": "pilot · chain · qwen", "day": "2025-12-14", "set": "pilot",
        "system": "chain", "model": "openrouter:qwen/qwen3.8-27b",
        "prompts": ["qa_answer_v1.md"], "self_juror": None, "metrics": {"correctness": 1.0},
    }  # fmt: skip
    first, second = found["answers"]
    assert first["run"] == "aaaaaaaa" and first["reference"] == "12,952 MT CO2e"
    assert (first["faithfulness"], first["relevancy"]) == ("supported", "relevant")
    assert list(first["jurors"]) == ["gpt-6.2-sol", "gemini-4-hydrogen"]
    assert first["jurors"]["gemini-4-hydrogen"]["claims"] == [claim("not_supported")]
    assert first["jurors"]["gemini-4-hydrogen"]["problem"] == "The year is not given."
    assert second["reference"] is None  # asked in words the set no longer has
    assert second["jurors"] == {} and second["faithfulness"] is None


def test_each_summary_bullet_takes_the_majority_of_the_jurors_who_answered(tmp_path: Path) -> None:
    with closing(sqlite3.connect(store(tmp_path))) as con:
        found = judged.summary_runs(con)
    (run,) = found["runs"]  # the run whose bullets were not judged is left out
    assert run["id"] == "dddddddd" and run["method"] == "map_reduce"
    assert run["prompts"] == ["summary_map_v1.md", "summary_reduce_v1.md"]
    assert run["metrics"] == {"support": 0.5}
    first, second = found["bullets"]
    assert first["verdict"] == "supported" and first["pages"] == [29]
    assert first["jurors"]["gemini-4-hydrogen"] == {"verdict": "partly", "problem": "No base year."}
    assert second["verdict"] == "partly" and list(second["jurors"]) == [JURY[0], JURY[2]]


def test_load_reads_what_the_export_wrote_and_is_empty_without_it(tmp_path: Path) -> None:
    out = tmp_path / "judged"
    empty = {"answers": {"runs": [], "answers": []}, "summary": {"runs": [], "bullets": []}}
    assert judged.load(out) == empty
    with closing(sqlite3.connect(store(tmp_path))) as con:
        judged.write(judged.answer_runs(con, reference_set(tmp_path)), out / "answers.json")
    (out / "summary.json").write_text("{not json")
    loaded = judged.load(out)
    assert len(loaded["answers"]["answers"]) == 2 and loaded["summary"] == empty["summary"]
    assert "skipped" not in json.loads((out / "answers.json").read_text())


def test_without_the_mlflow_store_the_files_are_left_as_they_are(tmp_path: Path) -> None:
    out = tmp_path / "judged"
    assert judged.main(["--store", str(tmp_path / "none.db"), "--out", str(out)]) == 0
    assert not out.exists()


def test_main_writes_both_files_from_the_store(tmp_path: Path) -> None:
    out = tmp_path / "judged"
    assert judged.main(["--store", str(store(tmp_path)), "--out", str(out)]) == 0
    loaded = judged.load(out)
    assert len(loaded["answers"]["runs"]) == 1 and len(loaded["summary"]["bullets"]) == 2


def test_the_committed_record_is_whole() -> None:
    """eval/judged/ as committed: every answer and bullet belongs to a listed run, and every
    answer was judged by the three jurors."""
    loaded = judged.load()
    answers, summary = loaded["answers"], loaded["summary"]
    assert answers["answers"] and summary["bullets"]
    runs = {r["id"] for r in answers["runs"]}
    assert all(a["run"] in runs and set(a["jurors"]) == set(JURY) for a in answers["answers"])
    assert all(a["reference"] for a in answers["answers"])
    assert {b["run"] for b in summary["bullets"]} == {r["id"] for r in summary["runs"]}
