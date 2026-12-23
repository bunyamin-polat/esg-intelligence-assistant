"""Data checks for the catalogue and the downloaded PDFs (`make validate-data`).

Cross-checks the manifest (human-curated facts), the registry (computed facts), the PDFs on
disk and the configs. Errors fail the pipeline; warnings are listed for a human to review.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import yaml

from esg import paths
from esg.ingestion.manifest import Report, parse_report, read_rows

MIN_PAGES = 30
FISCAL_YEAR_DAYS = range(350, 376)  # 52- and 53-week fiscal years included


@dataclass(frozen=True)
class Issue:
    level: str  # "error" | "warning"
    doc_id: str
    message: str


def validate(
    rows: list[dict[str, str]],
    registry: list[dict[str, str]],
    companies: set[str],
    active_docs: list[str],
    raw_root: Path,
    docs: set[str] | None = None,
) -> list[Issue]:
    """Every issue of the catalogue; with `docs`, of those reports alone (one report added from
    the app, while others are not downloaded yet), without the `active_docs` check."""
    issues: list[Issue] = []
    if docs is not None:
        listed = {row.get("doc_id", "").strip() for row in rows}
        issues += [Issue("error", d, "not in the manifest") for d in sorted(docs - listed)]
        rows = [row for row in rows if row.get("doc_id", "").strip() in docs]
        registry = [row for row in registry if row["doc_id"] in docs]
        active_docs = []
    reports = _check_rows(rows, companies, issues)
    known = {r.doc_id for r in reports}
    _check_files(reports, registry, raw_root, issues)
    _check_duplicates([r for r in registry if r["doc_id"] in known], issues)
    for row in registry:
        if row["doc_id"] not in known:
            issues.append(Issue("warning", row["doc_id"], "PDF on disk but not in the manifest"))
    for doc_id in active_docs:
        if doc_id not in known:
            issues.append(Issue("error", doc_id, "params.yaml active_docs: unknown doc_id"))
    return issues


def _check_rows(
    rows: list[dict[str, str]], companies: set[str], issues: list[Issue]
) -> list[Report]:
    reports: list[Report] = []
    seen: set[str] = set()
    for row in rows:
        doc_id = row.get("doc_id", "?")
        try:
            report = parse_report(row)
        except ValueError as e:
            issues.append(Issue("error", doc_id, str(e)))
            continue
        if report.doc_id in seen:
            issues.append(Issue("error", doc_id, "duplicate doc_id"))
            continue
        seen.add(report.doc_id)
        if report.company not in companies:
            issues.append(
                Issue("error", doc_id, f"company {report.company!r} not in companies.yaml")
            )
        lag = report.publication_year - report.coverage_fiscal_year
        if lag not in (0, 1):
            issues.append(
                Issue(
                    "error",
                    doc_id,
                    f"publication_year {report.publication_year} should be coverage_fiscal_year "
                    f"{report.coverage_fiscal_year} or the year after",
                )
            )
        days = (report.period_end - report.period_start).days + 1
        if days not in FISCAL_YEAR_DAYS:
            issues.append(Issue("warning", doc_id, f"period spans {days} days"))
        reports.append(report)
    return reports


def _check_files(
    reports: list[Report], registry: list[dict[str, str]], raw_root: Path, issues: list[Issue]
) -> None:
    by_id = {row["doc_id"]: row for row in registry}
    for report in reports:
        if not report.pdf_path(raw_root).is_file():
            issues.append(
                Issue("error", report.doc_id, f"PDF missing: {report.pdf_path(raw_root)}")
            )
            continue
        row = by_id.get(report.doc_id)
        if row is None:
            issues.append(
                Issue("error", report.doc_id, "not in the registry (run `make pipeline`)")
            )
            continue
        if int(row["n_pages"]) < MIN_PAGES:
            issues.append(Issue("warning", report.doc_id, f"only {row['n_pages']} pages"))
        created = row["pdf_created"][:4]
        if created and int(created) != report.publication_year:
            issues.append(
                Issue(
                    "warning",
                    report.doc_id,
                    f"PDF created in {created}, publication_year is {report.publication_year}",
                )
            )


def _check_duplicates(registry: list[dict[str, str]], issues: list[Issue]) -> None:
    for key, level in (("sha256", "error"), ("text_fingerprint", "warning")):
        groups: dict[str, list[str]] = defaultdict(list)
        for row in registry:
            if row[key]:
                groups[row[key]].append(row["doc_id"])
        for doc_ids in groups.values():
            if len(doc_ids) > 1:
                issues.append(Issue(level, ", ".join(sorted(doc_ids)), f"identical {key}"))


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Cross-check the manifest, PDFs and registry.")
    parser.add_argument("--docs", nargs="+", help="check these reports only")
    args = parser.parse_args(argv)
    rows = read_rows(paths.MANIFEST)
    registry = read_csv(paths.REGISTRY) if paths.REGISTRY.is_file() else []
    companies = set(yaml.safe_load(paths.COMPANIES.read_text())["companies"])
    active_docs = yaml.safe_load(paths.PARAMS.read_text()).get("active_docs", [])

    docs = set(args.docs) if args.docs else None
    issues = validate(rows, registry, companies, active_docs, paths.RAW, docs)
    for issue in sorted(issues, key=lambda i: (i.level != "error", i.doc_id)):
        print(f"{issue.level.upper():8s} {issue.doc_id}: {issue.message}")
    errors = sum(issue.level == "error" for issue in issues)
    checked = len(docs) if docs else len(rows)
    reports = f"{checked} report{'s' * (checked != 1)}"
    print(f"validated {reports}: {errors} errors, {len(issues) - errors} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
