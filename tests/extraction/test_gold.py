"""Every gold KPI file in eval/kpi/ is consistent with the KPI schema."""

from collections import Counter
from pathlib import Path

import pytest
import yaml

from esg import paths
from esg.eval.kpi import is_former_metric
from esg.extraction.schema import load_schema

GOLD_FILES = sorted((paths.EVAL / "kpi").glob("*.yaml"))


def test_there_is_a_gold_file_for_the_pilot() -> None:
    assert paths.EVAL / "kpi" / "nvidia_fy2025_sr.yaml" in GOLD_FILES


@pytest.mark.parametrize("path", GOLD_FILES, ids=lambda p: p.stem)
def test_gold_file_matches_the_schema(path: Path) -> None:
    schema = load_schema()
    gold = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert gold["doc_id"] == path.stem
    assert gold["status"] in ("draft", "verified")
    observations = gold["observations"]
    for obs in observations:
        if is_former_metric(obs["metric"]):  # kept as checked, not scored (D102)
            continue
        assert obs["metric"] in schema.metrics, obs
        value = schema.to_standard(obs["value"], obs["unit"], obs["metric"])
        assert value is not None, f"unit {obs['unit']!r} does not fit {obs['metric']}"
        assert obs.get("footnote") is None or obs["footnote"] in gold["footnotes"], obs
    keys = Counter((obs["metric"], obs["fiscal_year"]) for obs in observations)
    assert [key for key, n in keys.items() if n > 1] == []
