"""The register of experiments (T178)."""

import re
import sqlite3
from pathlib import Path

from esg.eval import registry


def test_every_experiment_section_of_the_evaluation_is_registered_and_found() -> None:
    listed = registry.load()
    headings = registry.sections()
    numbered = [h for h in headings if re.search(r"\(E\d+\)$", h)]
    named = {e["section"] for e in listed}
    assert set(numbered) <= named, set(numbered) - named
    assert named <= set(headings), named - set(headings)
    ids = [e["id"] for e in listed]
    assert len(ids) == len(set(ids)) and "E32" in ids


def store(path: Path) -> Path:
    with sqlite3.connect(path) as con:
        con.execute("create table experiments (experiment_id integer, name text)")
        con.execute("create table runs (run_uuid text, experiment_id integer, start_time integer)")
        con.executemany(
            "insert into experiments values (?, ?)", [(1, "search"), (2, "old"), (3, "Default")]
        )
        con.executemany("insert into runs values (?, ?, ?)", [
            ("a", 1, 1766016000000), ("b", 1, 1766448000000), ("c", 2, 1766016000000),
        ])  # fmt: skip
    return path


def test_the_register_counts_each_experiments_runs_and_names_the_others(tmp_path: Path) -> None:
    experiment = {"id": "E28", "area": "Reranking", "question": "Q", "chosen": "rerank-3"}
    experiment |= {"decisions": ["D117"], "mlflow": ["search"]}
    experiments = [experiment | {"section": "Reranking the search (E28)"}]
    text = registry.render(experiments, registry.mlflow_runs(store(tmp_path / "mlflow.db")))
    assert "[E28](evaluation.md#reranking-the-search-e28)" in text
    assert "`search` 2 (2025-12-18 – 2025-12-23)" in text
    assert "MLflow experiments no experiment above names: `old` (1 runs)." in text
    assert registry.mlflow_runs(tmp_path / "none.db") is None
    assert "no MLflow store" in registry.render(experiments, None)
