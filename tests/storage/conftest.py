"""Stage outputs shared by the database and query tests."""

import json
from pathlib import Path

import pytest

SUMMARY = {
    "doc_id": "nvidia_fy2025_sr",
    "method": "map_reduce",
    "topics": [
        {
            "topic": "climate",
            "title": "Climate and emissions",
            "state": [{"text": "Scope 1 was 12,952 MT CO2e.", "pages": [29], "unverified": []}],
            "targets": [{"text": "Halve scope 1 and 2 by FY30.", "pages": [12], "unverified": []}],
        }
    ],
    "targets": [
        {
            "topic": "climate",
            "goal": "Reduce absolute scope 1 and 2 emissions 50%",
            "target_value": "50%",
            "base_year": "FY23",
            "target_year": "FY30",
            "status": "new",
            "progress": "",
            "pages": [12],
            "unverified": [],
        }
    ],
}


@pytest.fixture
def summaries_dir(tmp_path: Path) -> Path:
    """The summaries stage's output for the pilot: one topic, two bullets, one target."""
    summaries_dir = tmp_path / "summaries"
    summaries_dir.mkdir()
    (summaries_dir / "nvidia_fy2025_sr.json").write_text(json.dumps(SUMMARY))
    meta = {"method": "map_reduce", "model": "openrouter:qwen/qwen3.8-27b"}
    (summaries_dir / "nvidia_fy2025_sr.meta.json").write_text(json.dumps(meta))
    return summaries_dir
