import csv
from pathlib import Path

import pytest

from esg.ingestion.register import (
    FIELDS,
    main,
    normalize_text,
    pdf_date,
    register_pdf,
    text_fingerprint,
    write_registry,
)

PAGES = ["NVIDIA Sustainability Report Fiscal Year 2025", "Scope 1 emissions", "Water"]


def test_registers_basic_facts(make_pdf) -> None:
    path = make_pdf("nvidia_fy2025_sr.pdf", PAGES)
    row = register_pdf(path, source="official")
    assert row["doc_id"] == "nvidia_fy2025_sr"
    assert row["n_pages"] == 3
    assert row["size_bytes"] == path.stat().st_size
    assert len(str(row["sha256"])) == 64
    assert str(row["cover_text"]).startswith("NVIDIA Sustainability Report")


def test_fingerprint_matches_same_text_with_different_bytes(make_pdf) -> None:
    a = register_pdf(make_pdf("a.pdf", PAGES, title="original"), source="official")
    b = register_pdf(make_pdf("b.pdf", PAGES, title="re-exported"), source="upload")
    assert a["sha256"] != b["sha256"]
    assert a["text_fingerprint"] == b["text_fingerprint"] != ""


def test_fingerprint_differs_for_different_reports(make_pdf) -> None:
    a = register_pdf(make_pdf("a.pdf", PAGES), source="official")
    b = register_pdf(make_pdf("b.pdf", ["Apple Environmental Progress Report"]), source="official")
    assert a["text_fingerprint"] != b["text_fingerprint"]


def test_fingerprint_is_empty_without_text() -> None:
    assert text_fingerprint(["", "  "]) == ""


def test_normalize_text() -> None:
    assert normalize_text("Scope 1 & Scope-2\nEMISSIONS!") == "scope 1 scope 2 emissions"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("D:20250611093000+02'00'", "2025-06-11"), ("D:2025", ""), (None, ""), ("", "")],
)
def test_pdf_date(raw: object, expected: str) -> None:
    assert pdf_date(raw) == expected


def test_main_writes_a_sorted_registry(make_pdf, tmp_path: Path) -> None:
    make_pdf("raw/official/b_fy2025_x.pdf", ["B report"])
    make_pdf("raw/official/a_fy2025_x.pdf", ["A report"])
    out = tmp_path / "interim" / "registry.csv"
    assert main(raw_dir=tmp_path / "raw" / "official", out=out) == 0
    with out.open() as f:
        rows = list(csv.DictReader(f))
    assert tuple(rows[0]) == FIELDS
    assert [r["doc_id"] for r in rows] == ["a_fy2025_x", "b_fy2025_x"]
    assert [p.name for p in out.parent.iterdir()] == ["registry.csv"]  # no .part left behind


def test_failed_write_keeps_the_previous_registry(tmp_path: Path, monkeypatch) -> None:
    out = tmp_path / "registry.csv"
    out.write_text("previous registry\n", encoding="utf-8")

    def fail(self, rows) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(csv.DictWriter, "writerows", fail)
    with pytest.raises(OSError):
        write_registry([{"doc_id": "a_fy2025_x"}], out)
    assert out.read_text(encoding="utf-8") == "previous registry\n"
    assert [p.name for p in tmp_path.iterdir()] == ["registry.csv"]
