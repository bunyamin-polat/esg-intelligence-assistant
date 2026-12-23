"""How long building a report takes and what it costs, measured on the reports built (T177).

Each built report's stage metas record seconds and, for the model calls, their cost. A build
takes parsing plus the slowest of the stages that run at once (KPI, index, entities, summary),
plus about 20 s to start the stages' processes; it costs what its stages' calls cost. Divided by
the report's pages, the 10th and 90th percentiles over the reports built give the range the app
shows before a report is added, and the median page count stands in for a report whose PDF is
not on disk yet. With fewer than MIN_REPORTS built, there is nothing to measure and the app keeps
its own figures (web/src/lib/format.ts).
"""

from __future__ import annotations

import json
import statistics
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from esg import paths

STARTS = 20.0  # seconds: the stages' processes starting (T165)
AT_ONCE = ("kpi", "chunks", "entities", "summaries")  # stage folders that run side by side
MIN_REPORTS = 5


@dataclass(frozen=True)
class Estimates:
    reports: int  # reports measured
    seconds_per_page: tuple[float, float]  # 10th and 90th percentile
    usd_per_page: tuple[float, float]
    typical_pages: int  # median

    def json(self) -> dict[str, Any]:
        return asdict(self)


def meta(folder: Path, doc_id: str) -> dict[str, Any]:
    path = folder / f"{doc_id}.meta.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * (len(ordered) - 1) + 0.5))]


def measure(processed: Path = paths.PROCESSED) -> Estimates | None:
    """The ranges over every report whose stages all recorded their seconds; None for too few."""
    pages, seconds, costs = [], [], []
    for parsed in sorted((processed / "docling").glob("*.meta.json")):
        doc_id = parsed.name.removesuffix(".meta.json")
        parse = meta(processed / "docling", doc_id)
        stages = [meta(processed / folder, doc_id) for folder in AT_ONCE]
        n = parse.get("n_pages")
        if not n or parse.get("seconds") is None or any(s.get("seconds") is None for s in stages):
            continue
        cost = sum((s.get("usage") or {}).get("usage_cost_usd", 0.0) for s in stages)
        pages.append(n)
        seconds.append((parse["seconds"] + max(s["seconds"] for s in stages) + STARTS) / n)
        costs.append(cost / n)
    if len(pages) < MIN_REPORTS:
        return None
    return Estimates(
        reports=len(pages),
        seconds_per_page=(round(percentile(seconds, 0.1), 1), round(percentile(seconds, 0.9), 1)),
        usd_per_page=(round(percentile(costs, 0.1), 4), round(percentile(costs, 0.9), 4)),
        typical_pages=round(statistics.median(pages)),
    )
