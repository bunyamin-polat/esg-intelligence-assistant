import json
import sqlite3
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from esg.extraction.checks import check
from esg.extraction.records import Observation
from esg.extraction.schema import load_schema
from esg.storage import queries
from esg.storage.build_db import build
from esg.storage.queries import (
    FLAG_TEXT,
    connect,
    observations,
)


def observation(year: int, value: float, row: int) -> Observation:
    return Observation(
        doc_id="nvidia_fy2025_sr",
        metric="scope1",
        fiscal_year=year,
        value=value,
        unit="MT CO2e",
        value_std=value,
        page=29,
        element_id="#/tables/3",
        row=row,
        col=2025 - year + 1,
        bbox=(300.0, 120.0, 340.0, 130.0),
        cell_text=f"{value:,.0f}",
        label="Scope 1",
        method="llm_mapper",
    )


def test_reads_a_reports_observations(tmp_path: Path) -> None:
    kpi_dir = tmp_path / "kpi"
    kpi_dir.mkdir()
    found = check([observation(2025, 40000, 3), observation(2024, 11896, 3)], load_schema())
    lines = "".join(json.dumps(asdict(o)) + "\n" for o in found)
    (kpi_dir / "nvidia_fy2025_sr.jsonl").write_text(lines, encoding="utf-8")
    db = tmp_path / "esg.db"
    build(db, kpi_dir)

    rows = observations(db, "nvidia_fy2025_sr")
    assert [(r["fiscal_year"], r["value"]) for r in rows] == [(2025, 40000), (2024, 11896)]
    assert rows[0]["bbox"] == [300.0, 120.0, 340.0, 130.0]
    assert rows[0]["flags"] == ["large_change"] and rows[1]["flags"] == []
    assert rows[0]["warnings"] == ["More than a threefold change from the year before"]
    assert rows[1]["warnings"] == []
    assert observations(db, "apple_fy2025_epr") == []


def test_what_the_mapper_says_a_value_is_combined_with_is_no_warning(tmp_path: Path) -> None:
    """No rule of the prompt says when to fill it: for Micron's share of women the model listed
    every other metric, and the page said the share was reported together with Scope 1."""
    (tmp_path / "kpi").mkdir()
    found = replace(observation(2025, 12952, 3), combined_with=("scope2_market", "scope3"))
    line = json.dumps(asdict(found)) + "\n"
    (tmp_path / "kpi" / "nvidia_fy2025_sr.jsonl").write_text(line, encoding="utf-8")
    build(tmp_path / "esg.db", tmp_path / "kpi")
    assert observations(tmp_path / "esg.db", "nvidia_fy2025_sr")[0]["warnings"] == []


def test_every_check_flag_has_a_text_for_people() -> None:
    import esg.extraction.checks as checks

    flags = {
        line.split(":")[0].strip("- ")
        for line in checks.__doc__.splitlines()
        if line.startswith("- ")
    }
    assert flags == set(FLAG_TEXT)


def test_every_read_closes_its_connection(tmp_path: Path, monkeypatch) -> None:
    db = tmp_path / "esg.db"
    build(db, tmp_path)  # no KPI files: an empty database is enough
    opened: list[sqlite3.Connection] = []

    def tracked(db_path: Path) -> sqlite3.Connection:
        opened.append(connect(db_path))
        return opened[-1]

    monkeypatch.setattr(queries, "connect", tracked)
    queries.report_counts(db)
    queries.observations(db, "nvidia_fy2025_sr")
    assert len(opened) == 2
    for con in opened:
        with pytest.raises(sqlite3.ProgrammingError):  # "Cannot operate on a closed database"
            con.execute("SELECT 1")


def test_a_summary_comes_back_by_topic_with_its_targets(tmp_path: Path, summaries_dir) -> None:
    db = tmp_path / "esg.db"
    build(db, tmp_path / "kpi", tmp_path / "entities", summaries_dir)
    found = queries.summary(db, "nvidia_fy2025_sr")
    assert found["method"] == "map_reduce"
    (climate,) = found["topics"]
    assert climate["title"] == "Climate and emissions"
    assert climate["state"][0]["pages"] == [29] and climate["targets"][0]["pages"] == [12]
    assert found["targets"][0]["target_year"] == "FY30"
    assert queries.summary(db, "apple_fy2025_epr") is None


def test_a_company_series_takes_each_year_from_its_newest_report(tmp_path: Path) -> None:
    def obs(doc_id: str, year: int, value: float) -> Observation:
        return Observation(doc_id=doc_id, metric="scope1", fiscal_year=year, value=value,
                           unit="MT CO2e", value_std=value, page=29, element_id="#/tables/3",
                           row=3, col=1, bbox=None, cell_text=f"{value:,.0f}", label="Scope 1",
                           method="llm_mapper")  # fmt: skip

    old, new = "nvidia_fy2024_sr", "nvidia_fy2025_sr"
    records = [obs(old, 2023, 12346), obs(old, 2024, 14390), obs(new, 2024, 11896),
               obs(new, 2025, 12952)]  # fmt: skip
    kpi_dir = tmp_path / "kpi"
    kpi_dir.mkdir()
    for doc in ("nvidia_fy2024_sr", "nvidia_fy2025_sr"):
        lines = "".join(json.dumps(asdict(r)) + "\n" for r in records if r.doc_id == doc)
        (kpi_dir / f"{doc}.jsonl").write_text(lines)
    db = tmp_path / "esg.db"
    build(db, kpi_dir, tmp_path / "entities", tmp_path / "summaries")
    series = queries.company_series(db, ["nvidia_fy2024_sr", "nvidia_fy2025_sr"], "scope1")
    nvidia = series["nvidia"]
    assert {y: (r["value_std"], r["doc_id"]) for y, r in nvidia.items()} == {
        2023: (12346, "nvidia_fy2024_sr"),  # only the older report gives 2023
        2024: (11896, "nvidia_fy2025_sr"),  # the newer report's restated value
        2025: (12952, "nvidia_fy2025_sr"),
    }
    assert nvidia[2024]["restated"] == [
        {"doc_id": "nvidia_fy2024_sr", "value_std": 14390, "written": "14,390", "page": 29}
    ]
    assert nvidia[2023]["restated"] == [] and nvidia[2025]["restated"] == []


def test_a_share_a_report_states_wins_over_a_newer_computed_one(tmp_path: Path) -> None:
    def share(doc_id: str, year: int, value: float, cell: str, flags: tuple = ()) -> Observation:
        return replace(observation(year, value, 3), doc_id=doc_id, unit="%", cell_text=cell,
                       metric="women_workforce_share", label="Female", flags=flags)  # fmt: skip

    computed = ("computed_share",)
    found = [
        share("amd_fy2021_crr", 2021, 24, "24%"),
        share("amd_fy2023_crr", 2021, 24.3, "3,769", computed),
        share("amd_fy2023_crr", 2023, 23.5, "6,064", computed),
    ]
    for o in found:
        with (tmp_path / f"{o.doc_id}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(asdict(o)) + "\n")
    db = tmp_path / "esg.db"
    build(db, tmp_path, tmp_path / "entities", tmp_path / "summaries")
    docs = ["amd_fy2021_crr", "amd_fy2023_crr"]
    amd = queries.company_series(db, docs, "women_workforce_share")["amd"]
    assert (queries.written(amd[2021]), amd[2021]["restated"]) == ("24%", [])
    assert queries.written(amd[2023]) == "23.5%"  # not the number of women its cell holds
    assert amd[2023]["warnings"] == [FLAG_TEXT["computed_share"]]
