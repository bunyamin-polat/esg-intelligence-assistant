import csv
from dataclasses import replace
from datetime import UTC, date
from pathlib import Path

import pytest
import yaml

from esg.ingestion.manifest import COLUMNS, load_manifest, load_reports, parse_report
from esg.ingestion.register import add_to_registry, read_registry, register_pdf
from esg.ingestion.upload import (
    MIN_ENGLISH,
    Details,
    add,
    drop_stale,
    english_share,
    incoming_file,
    inspect,
    receive,
    year_in,
)

COMPANIES = {
    "nvidia": {
        "name": "NVIDIA",
        "aliases": ["nvda"],
        "report": "Sustainability Report (E, S and G)",
    },
    "alphabet": {
        "name": "Alphabet (Google)",
        "aliases": ["google"],
        "report": "(environment only)",
    },
}
NVIDIA_FY2025 = parse_report({
    "doc_id": "nvidia_fy2025_sr", "company": "nvidia", "report_title": "FY25 Sustainability Report",
    "report_type": "sustainability", "coverage_fiscal_year": "2025", "period_start": "2024-01-29",
    "period_end": "2025-01-26", "publication_year": "2025", "source": "official",
    "source_url": "https://example.com", "notes": "",
})  # fmt: skip
ACME = Details(
    company_name="Acme AG",
    fiscal_year=2024,
    period_start=date(2024, 1, 1),
    period_end=date(2024, 12, 31),
    report_title="Acme Sustainability Report 2024",
    coverage=("E", "S"),
)


def test_guesses_a_known_company_and_its_period(make_pdf, tmp_path: Path) -> None:
    pdf = make_pdf("in.pdf", ["NVIDIA Sustainability Report Fiscal Year 2024", "Scope 1"])
    seen = inspect(pdf, tmp_path / "registry.csv", [NVIDIA_FY2025], COMPANIES)
    assert seen.duplicate is None
    assert seen.pages == 2
    assert seen.company == "nvidia"
    assert seen.guess.company_name == "NVIDIA"
    assert seen.guess.fiscal_year == 2024
    assert (seen.guess.period_start, seen.guess.period_end) == (
        date(2023, 1, 29),
        date(2024, 1, 26),
    )
    assert seen.guess.coverage == ("E", "S", "G")


def test_guesses_an_unknown_company_as_a_calendar_year(make_pdf, tmp_path: Path) -> None:
    pdf = make_pdf("in.pdf", ["Acme AG Environmental Report 2024 and our goals for 2030"])
    seen = inspect(pdf, tmp_path / "registry.csv", [NVIDIA_FY2025], COMPANIES)
    assert seen.company is None
    assert seen.guess.company_name == ""
    assert seen.guess.fiscal_year == 2024  # 2030, a goal year, has not ended yet
    assert seen.guess.period_start == date(2024, 1, 1)
    assert seen.guess.report_title == "Acme AG Environmental Report 2024 and our goals"
    assert seen.guess.report_type == "environmental"


@pytest.mark.parametrize(
    ("text", "year"), [("FY25 report", 2025), ("FY 2023", 2023), ("none", None)]
)
def test_year_in(text: str, year: int | None) -> None:
    assert year_in(text) == year


def test_recognises_a_report_already_in_the_library(make_pdf, tmp_path: Path) -> None:
    registry = tmp_path / "registry.csv"
    pages = ["NVIDIA Sustainability Report", "Scope 1"]
    add_to_registry(register_pdf(make_pdf("nvidia_fy2025_sr.pdf", pages), "official"), registry)
    same_text = make_pdf("other.pdf", pages, title="re-exported")
    assert inspect(same_text, registry, [], COMPANIES).duplicate == "nvidia_fy2025_sr"
    kept_for_tests = replace(NVIDIA_FY2025, use="test")  # not in the library: it can be added
    assert inspect(same_text, registry, [kept_for_tests], COMPANIES).duplicate is None


def test_adds_a_new_company_and_its_report(make_pdf, tmp_path: Path) -> None:
    files = {
        "raw_root": tmp_path / "raw",
        "manifest": tmp_path / "uploads" / "manifest.csv",
        "company_file": tmp_path / "uploads" / "companies.yaml",
        "registry": tmp_path / "registry.csv",
    }
    pdf = make_pdf("incoming/abc.pdf", ["Acme report"])
    report = add(pdf, ACME, reports=[NVIDIA_FY2025], **files)
    assert report.doc_id == "acme_fy2024_upload"
    assert not pdf.exists()
    assert (tmp_path / "raw" / "upload" / "acme_fy2024_upload.pdf").is_file()
    assert load_reports(uploads=files["manifest"])[-1].doc_id == "acme_fy2024_upload"
    with files["manifest"].open() as f:
        row = next(csv.DictReader(f))
    assert (row["source"], row["publication_year"], row["period_end"]) == (
        "upload",
        "2025",
        "2024-12-31",
    )
    company = yaml.safe_load(files["company_file"].read_text())["companies"]["acme"]
    assert company["name"] == "Acme AG"
    assert company["fiscal_year_end"] == "December 31"
    assert company["coverage"] == ["E", "S"]
    assert [r["doc_id"] for r in read_registry(files["registry"])] == ["acme_fy2024_upload"]

    again = add(make_pdf("incoming/def.pdf", ["Acme other"]), ACME, reports=[report], **files)
    assert again.doc_id == "acme_fy2024_upload2"


def test_an_upload_joins_a_manifest_that_marks_reports_for_the_tests(make_pdf, tmp_path) -> None:
    manifest = tmp_path / "manifest.csv"
    columns = [*COLUMNS[:-1], "use", COLUMNS[-1]]
    old = "nestle_fy2023_upload,nestle,Report,sustainability,2023,2023-01-01,2023-12-31,2024,upload"
    manifest.write_text(f"{','.join(columns)}\n{old},,test,tried\n")
    add(make_pdf("incoming/abc.pdf", ["Acme report"]), ACME, tmp_path / "raw", manifest,
        tmp_path / "companies.yaml", tmp_path / "registry.csv", [NVIDIA_FY2025])  # fmt: skip
    nestle, acme = load_manifest(manifest)
    assert (nestle.use, nestle.notes) == ("test", "tried")
    assert (acme.use, acme.notes) == ("library", "uploaded through the app")


def test_a_known_company_keeps_its_key(make_pdf, tmp_path: Path) -> None:
    details = Details(
        company_name="NVIDIA", fiscal_year=2024, period_start=date(2023, 1, 30),
        period_end=date(2024, 1, 28), report_title="FY24 Sustainability Report",
    )  # fmt: skip
    company_file = tmp_path / "companies.yaml"
    report = add(
        make_pdf("in.pdf", ["NVIDIA FY24"]), details, tmp_path / "raw", tmp_path / "m.csv",
        company_file, tmp_path / "registry.csv", reports=[NVIDIA_FY2025],
    )  # fmt: skip
    assert report.doc_id == "nvidia_fy2024_upload"
    assert not company_file.exists()


def test_rejects_details_that_make_no_valid_row(make_pdf, tmp_path: Path) -> None:
    pdf = make_pdf("in.pdf", ["Acme report"])
    backwards = Details(**{**ACME.__dict__, "period_start": date(2025, 1, 1)})
    with pytest.raises(ValueError, match="is not before"):
        add(pdf, backwards, tmp_path / "raw", tmp_path / "m.csv", tmp_path / "c.yaml",
            tmp_path / "r.csv", reports=[])  # fmt: skip
    with pytest.raises(ValueError, match="no letters"):
        add(pdf, Details(**{**ACME.__dict__, "company_name": "3 4"}), tmp_path / "raw",
            tmp_path / "m.csv", tmp_path / "c.yaml", tmp_path / "r.csv", reports=[])  # fmt: skip
    assert pdf.exists()  # nothing was filed


def test_keeps_an_incoming_file_under_its_hash(tmp_path: Path) -> None:
    path = receive(b"%PDF-1.4 test", tmp_path)
    assert path.parent == tmp_path and len(path.stem) == 64
    assert incoming_file(path.stem, tmp_path) == path
    for bad in ("../../etc/passwd", "a" * 64):
        with pytest.raises(ValueError):
            incoming_file(bad, tmp_path)


def test_uploads_nobody_confirmed_for_a_day_are_dropped(tmp_path: Path) -> None:
    import os
    import time

    old, fresh = tmp_path / ("a" * 64 + ".pdf"), tmp_path / ("b" * 64 + ".pdf")
    for path in (old, fresh):
        path.write_bytes(b"%PDF-1.4")
    day_ago = time.time() - 25 * 3600
    os.utime(old, (day_ago, day_ago))
    drop_stale(tmp_path)
    assert not old.exists() and fresh.exists()


def test_a_title_year_that_is_the_publication_year_is_the_year_after_the_one_covered(
    tmp_path: Path,
) -> None:
    from datetime import datetime

    from fpdf import FPDF

    pdf = FPDF()
    pdf.set_creation_date(datetime(2026, 6, 24, tzinfo=UTC))  # out in June 2026
    pdf.add_page()
    pdf.set_font("helvetica", size=12)
    pdf.text(20, 20, "Acme 2026 Environmental Report")
    path = tmp_path / "in.pdf"
    pdf.output(str(path))
    seen = inspect(path, tmp_path / "registry.csv", [NVIDIA_FY2025], COMPANIES)
    assert seen.guess.fiscal_year == 2025  # 2026 was still running when it came out
    assert (seen.guess.period_start, seen.guess.period_end) == (
        date(2025, 1, 1),
        date(2025, 12, 31),
    )


ENGLISH = (
    "Our greenhouse gas emissions fell by twelve percent in the year. We reached the targets that "
    "we set for renewable energy, and the water we draw from rivers is lower at each of our sites. "
)
GERMAN = (
    "Die Treibhausgasemissionen des Konzerns sind im Berichtsjahr um zwölf Prozent gesunken. Wir "
    "haben unsere Ziele für erneuerbare Energien erreicht und die Wasserentnahme reduziert. "
)


def test_the_share_of_common_english_words() -> None:
    assert english_share(ENGLISH * 8) > MIN_ENGLISH
    assert english_share(GERMAN * 12) == 0.0
    assert english_share("Scope 1 " * 50) is None  # too few words to tell


def test_a_report_not_in_english_gets_a_note(make_pdf, tmp_path: Path) -> None:
    german = make_pdf("de.pdf", ["Nachhaltigkeitsbericht 2024", GERMAN * 6, GERMAN * 6])
    seen = inspect(german, tmp_path / "registry.csv", [NVIDIA_FY2025], COMPANIES)
    assert any("not read as English" in note for note in seen.notes)
    english = make_pdf("en.pdf", ["Sustainability Report 2024", ENGLISH * 6, ENGLISH * 6])
    assert inspect(english, tmp_path / "registry.csv", [NVIDIA_FY2025], COMPANIES).notes == []
