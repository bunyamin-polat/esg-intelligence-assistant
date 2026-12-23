"""Build time and cost, measured on the reports built (T177)."""

import json
from pathlib import Path

from esg import estimates

FOLDERS = ("docling", "kpi", "chunks", "entities", "summaries")


def built(
    processed: Path, doc_id: str, pages: int, parse: float, slowest: float, cost: float
) -> None:
    for folder in FOLDERS:
        (processed / folder).mkdir(parents=True, exist_ok=True)
        meta: dict = {"seconds": parse if folder == "docling" else slowest / 2}
        if folder == "docling":
            meta["n_pages"] = pages
        if folder == "summaries":
            meta |= {"seconds": slowest, "usage": {"usage_cost_usd": cost}}
        (processed / folder / f"{doc_id}.meta.json").write_text(json.dumps(meta))


def test_the_ranges_come_from_the_reports_built(tmp_path: Path) -> None:
    for n in range(10):  # 100 pages each: (20 + 60 + 20 s) / 100 = 1.0 s ... 1.9 s a page
        built(tmp_path, f"r{n}", 100, 20.0, 60.0 + 10 * n, 0.1 + 0.01 * n)
    found = estimates.measure(tmp_path)
    assert found is not None and found.reports == 10 and found.typical_pages == 100
    assert found.seconds_per_page == (1.1, 1.8)
    assert found.usd_per_page == (0.0011, 0.0018)


def test_too_few_reports_or_a_stage_without_seconds_measure_nothing(tmp_path: Path) -> None:
    for n in range(4):
        built(tmp_path, f"r{n}", 40, 30.0, 90.0, 0.1)
    assert estimates.measure(tmp_path) is None
    built(tmp_path, "r4", 40, 30.0, 90.0, 0.1)
    (tmp_path / "kpi" / "r4.meta.json").write_text("{}")  # a stage that recorded no seconds
    assert estimates.measure(tmp_path) is None
    built(tmp_path, "r5", 40, 30.0, 90.0, 0.1)
    assert estimates.measure(tmp_path).reports == 5


def test_the_api_gives_the_measured_rates_or_null(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from esg.api import app as api

    client = TestClient(api.create_app(api.Settings(tmp_path / "esg.db", processed=tmp_path)))
    assert client.get("/api/estimates").json() is None
    for n in range(5):
        built(tmp_path, f"r{n}", 50, 10.0, 40.0, 0.1)
    assert client.get("/api/estimates").json() == {
        "reports": 5, "seconds_per_page": [1.4, 1.4], "usd_per_page": [0.002, 0.002],
        "typical_pages": 50,
    }  # fmt: skip
