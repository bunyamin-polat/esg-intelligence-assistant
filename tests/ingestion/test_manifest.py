import csv
from pathlib import Path

import pytest

from esg.ingestion.manifest import (
    COLUMNS,
    load_companies,
    load_manifest,
    load_reports,
    parse_report,
    read_rows,
)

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


def test_a_report_is_of_the_library_unless_marked_for_the_tests() -> None:
    assert parse_report(VALID).use == "library"  # the column is optional
    assert parse_report(VALID | {"use": "test"}).use == "test"
    with pytest.raises(ValueError, match="use 'demo' not in"):
        parse_report(VALID | {"use": "demo"})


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
    core = reports
    five = ("nvidia", "amd", "micron", "equinix", "amazon")
    assert {r.company for r in core} == set(five)
    assert {(r.company, r.coverage_fiscal_year) for r in core} == {
        (c, y) for c in five for y in range(2021, 2026)
    }
    assert {r.company for r in reports if r.use == "library"} == {"nvidia", "amd", "micron"}
    assert {r.company for r in reports if r.use == "test"} == {"equinix", "amazon"}
    assert {*COLUMNS, "use"} == set(read_rows()[0])


def write_manifest(path: Path, rows: list[dict[str, str]]) -> Path:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_reports_are_the_catalogue_then_the_uploads(tmp_path: Path) -> None:
    catalogue = write_manifest(tmp_path / "manifest.csv", [VALID])
    upload = VALID | {
        "doc_id": "acme_fy2024_upload", "company": "acme", "coverage_fiscal_year": "2024",
        "period_start": "2024-01-01", "period_end": "2024-12-31", "source": "upload",
        "source_url": "",
    }  # fmt: skip
    assert [r.doc_id for r in load_reports(catalogue, tmp_path / "none.csv")] == [
        "nvidia_fy2025_sr"
    ]
    uploads = write_manifest(tmp_path / "uploads.csv", [upload])
    reports = load_reports(catalogue, uploads)
    assert [r.doc_id for r in reports] == ["nvidia_fy2025_sr", "acme_fy2024_upload"]
    assert reports[1].pdf_path(Path("/raw")) == Path("/raw/upload/acme_fy2024_upload.pdf")


def test_uploaded_companies_never_replace_the_configured_ones(tmp_path: Path) -> None:
    config = tmp_path / "companies.yaml"
    config.write_text("companies:\n  nvidia:\n    name: NVIDIA\n", encoding="utf-8")
    uploads = tmp_path / "uploads.yaml"
    uploads.write_text(
        "companies:\n  nvidia:\n    name: Nvidia Corp\n  acme:\n    name: Acme AG\n",
        encoding="utf-8",
    )
    assert load_companies(config, tmp_path / "none.yaml") == {"nvidia": {"name": "NVIDIA"}}
    assert load_companies(config, uploads) == {
        "nvidia": {"name": "NVIDIA"},
        "acme": {"name": "Acme AG"},
    }


def test_a_company_is_named_by_the_catalogue_or_by_its_key() -> None:
    from esg.ingestion.manifest import display_name

    assert display_name("nvidia") == "NVIDIA"
    assert display_name("alphabet") == "Alphabet"  # "Alphabet (Google)": the alias is dropped
    assert display_name("acme") == "Acme"  # a company no catalogue or upload names
