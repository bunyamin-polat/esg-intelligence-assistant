"""One evaluation run logged to a store of its own."""

import json
from pathlib import Path

from esg.eval import runs


def test_a_run_keeps_its_parameters_metrics_and_files(tmp_path, monkeypatch) -> None:
    import mlflow

    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{tmp_path / 'mlflow.db'}")
    monkeypatch.chdir(tmp_path)  # the artifacts go beside the store
    run_id = runs.log("e", "a run", {"system": "graph"}, {"f1": 0.9}, {"rows.json": {"rows": [1]}})
    run = mlflow.get_run(run_id)
    assert run.info.run_name == "a run" and run.data.metrics == {"f1": 0.9}
    assert run.data.params["system"] == "graph" and run.data.params["package_version"]
    kept = mlflow.artifacts.download_artifacts(run_id=run_id, artifact_path="rows.json")
    assert json.loads(Path(kept).read_text(encoding="utf-8")) == {"rows": [1]}
