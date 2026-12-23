from pathlib import Path

import pytest

from esg.ingestion.validate import Issue, validate

COMPANIES = {"nvidia", "apple"}


def manifest_row(**overrides: str) -> dict[str, str]:
    row = {
        "doc_id": "nvidia_fy2025_sr",
        "company": "nvidia",
        "report_title": "FY25 Sustainability Report",
        "report_type": "sustainability",
        "coverage_fiscal_year": "2025",
        "period_start": "2024-01-29",
        "period_end": "2025-01-26",
        "publication_year": "2025",
        "source": "official",
        "source_url": "https://example.com/r.pdf",
        "notes": "",
    }
    return {**row, **overrides}


def registry_row(doc_id: str = "nvidia_fy2025_sr", **overrides: str) -> dict[str, str]:
    row = {
        "doc_id": doc_id,
        "source": "official",
        "sha256": f"sha-{doc_id}",
        "size_bytes": "1000",
        "n_pages": "40",
        "pdf_created": "2025-06-11",
        "pdf_modified": "2025-06-11",
        "cover_text": "cover",
        "text_fingerprint": f"fp-{doc_id}",
    }
    return {**row, **overrides}


@pytest.fixture
def raw_root(tmp_path: Path) -> Path:
    official = tmp_path / "official"
    official.mkdir()
    for doc_id in ("nvidia_fy2025_sr", "apple_fy2025_epr"):
        (official / f"{doc_id}.pdf").write_bytes(b"%PDF-")
    return tmp_path


def run(raw_root: Path, rows=None, registry=None, active=("nvidia_fy2025_sr",)) -> list[Issue]:
    rows = rows if rows is not None else [manifest_row()]
    registry = registry if registry is not None else [registry_row()]
    return validate(rows, registry, COMPANIES, list(active), raw_root)


def messages(issues: list[Issue], level: str) -> list[str]:
    return [i.message for i in issues if i.level == level]


def test_clean_data_has_no_issues(raw_root: Path) -> None:
    assert run(raw_root) == []


def test_publication_year_must_be_fy_or_next_year(raw_root: Path) -> None:
    issues = run(raw_root, rows=[manifest_row(publication_year="2027")])
    assert any("publication_year 2027" in m for m in messages(issues, "error"))


def test_unknown_company_is_an_error(raw_root: Path) -> None:
    row = manifest_row(doc_id="tesla_fy2025_sr", company="tesla")
    issues = run(raw_root, rows=[row], registry=[], active=())
    assert any("not in companies.yaml" in m for m in messages(issues, "error"))


def test_duplicate_doc_id_is_an_error(raw_root: Path) -> None:
    issues = run(raw_root, rows=[manifest_row(), manifest_row()])
    assert "duplicate doc_id" in messages(issues, "error")


def test_missing_pdf_is_an_error(raw_root: Path) -> None:
    (raw_root / "official" / "nvidia_fy2025_sr.pdf").unlink()
    issues = run(raw_root)
    assert any(m.startswith("PDF missing") for m in messages(issues, "error"))


def test_pdf_without_registry_row_is_an_error(raw_root: Path) -> None:
    issues = run(raw_root, registry=[])
    assert any("not in the registry" in m for m in messages(issues, "error"))


def test_identical_sha256_is_an_error(raw_root: Path) -> None:
    rows = [manifest_row(), manifest_row(doc_id="apple_fy2025_epr", company="apple")]
    registry = [registry_row(sha256="same"), registry_row("apple_fy2025_epr", sha256="same")]
    issues = run(raw_root, rows=rows, registry=registry)
    assert "identical sha256" in messages(issues, "error")


def test_identical_fingerprint_is_a_warning_but_empty_ones_are_ignored(raw_root: Path) -> None:
    rows = [manifest_row(), manifest_row(doc_id="apple_fy2025_epr", company="apple")]
    same = [
        registry_row(text_fingerprint="fp"),
        registry_row("apple_fy2025_epr", text_fingerprint="fp"),
    ]
    empty = [
        registry_row(text_fingerprint=""),
        registry_row("apple_fy2025_epr", text_fingerprint=""),
    ]
    assert "identical text_fingerprint" in messages(
        run(raw_root, rows=rows, registry=same), "warning"
    )
    assert run(raw_root, rows=rows, registry=empty) == []


def test_few_pages_and_creation_year_mismatch_are_warnings(raw_root: Path) -> None:
    issues = run(raw_root, registry=[registry_row(n_pages="17", pdf_created="2023-01-01")])
    warnings = messages(issues, "warning")
    assert "only 17 pages" in warnings
    assert any("PDF created in 2023" in m for m in warnings)
    assert messages(issues, "error") == []


def test_unusual_period_length_is_a_warning(raw_root: Path) -> None:
    issues = run(raw_root, rows=[manifest_row(period_start="2024-07-01")])
    assert any("period spans" in m for m in messages(issues, "warning"))


def test_unknown_active_doc_is_an_error(raw_root: Path) -> None:
    issues = run(raw_root, active=("nvidia_fy2099_sr",))
    assert any("active_docs" in m for m in messages(issues, "error"))


def test_validating_named_reports_ignores_the_others(raw_root: Path) -> None:
    other = manifest_row(doc_id="nvidia_fy2024_sr", coverage_fiscal_year="2024",
                         publication_year="2024", period_start="2023-01-30",
                         period_end="2024-01-28")  # fmt: skip
    rows, registry = [manifest_row(), other], [registry_row()]
    assert messages(validate(rows, registry, COMPANIES, [], raw_root), "error") == [
        f"PDF missing: {raw_root / 'official' / 'nvidia_fy2024_sr.pdf'}"
    ]  # the whole catalogue: a report not downloaded yet is an error ...
    named = validate(rows, registry, COMPANIES, ["unknown_fy2020_x"], raw_root,
                     docs={"nvidia_fy2025_sr"})  # fmt: skip
    assert messages(named, "error") == []  # ... one report: only its own rows count


def test_a_named_report_must_be_in_the_manifest(raw_root: Path) -> None:
    issues = validate([manifest_row()], [registry_row()], COMPANIES, [], raw_root,
                      docs={"nvidia_fy2099_sr"})  # fmt: skip
    assert messages(issues, "error") == ["not in the manifest"]
