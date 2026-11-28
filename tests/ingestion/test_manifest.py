from pathlib import Path

import pytest

from esg.ingestion.manifest import COLUMNS, load_manifest, parse_report, read_rows

VALID = {
    "doc_id": "nvidia_fy2025_sr",
    "company": "nvidia",
    "report_title": "FY25 Sustainability Report",
    "report_type": "sustainability",
    "coverage_fiscal_year": "2025",
    "period_start": "2024-01-29",
    "period_end": "2025-01-26",
    "publication_year": "2025",
    "source": "official",
    "source_url": "https://example.com/report.pdf",
    "notes": "",
}


def test_parses_a_valid_row() -> None:
    report = parse_report(VALID)
    assert report.coverage_fiscal_year == 2025
    assert report.period_end.isoformat() == "2025-01-26"
    assert report.pdf_path(Path("/raw")) == Path("/raw/official/nvidia_fy2025_sr.pdf")


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("doc_id", "NVIDIA-2025", "does not match"),
        ("company", "apple", "!= company"),
        ("coverage_fiscal_year", "2024", "!= coverage_fiscal_year"),
        ("report_type", "annual", "report_type"),
        ("source", "email", "source"),
        ("period_start", "2025-02-01", "is not before"),
        ("period_end", "26.01.2025", "ISO date"),
        ("publication_year", "FY25", "is not a year"),
    ],
)
def test_rejects_invalid_fields(field: str, value: str, error: str) -> None:
    with pytest.raises(ValueError, match=error):
        parse_report({**VALID, field: value})


def test_read_rows_requires_every_column(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.csv"
    manifest.write_text("doc_id,company\nx,y\n")
    with pytest.raises(ValueError, match="missing columns"):
        read_rows(manifest)


def test_project_manifest_is_valid() -> None:
    reports = load_manifest()
    assert len({r.doc_id for r in reports}) == len(reports) == 25
    assert set(COLUMNS) == set(read_rows()[0])
