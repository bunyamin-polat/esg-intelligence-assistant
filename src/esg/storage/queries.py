"""Read the SQLite database that `build_db` writes. The app takes its numbers from here."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

from esg import paths
from esg.extraction.checks import COMPUTED
from esg.extraction.schema import load_schema

# What each check flag (esg.extraction.checks) means, for people.
FLAG_TEXT = {
    "unit_unknown": "No known unit, so the value cannot be compared",
    "out_of_range": "Outside the possible range",
    "total_mismatch": "Scope 1 + Scope 2 does not match the reported total",
    "large_change": "More than a threefold change from the year before",
    "conflicting_values": "Another table of the report gives a different value",
    "method_not_stated": "The table does not say whether this is market- or location-based",
    "part_of_company": "Covers a part of the company only, such as one country",
    "computed_share": "Computed by the app from the numbers of women and men in the table",
}


def connect(db_path: Path = paths.DB) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)  # the app only reads
    con.row_factory = sqlite3.Row
    return con


def observations(db_path: Path, doc_id: str) -> list[dict[str, Any]]:
    """A report's KPIs in table order (page, row, column), JSON fields decoded, each with its
    `warnings` for people: the check flags, and a value reported together with other metrics."""
    with closing(connect(db_path)) as con:
        rows = con.execute(
            "SELECT * FROM metric_observations WHERE doc_id = ? ORDER BY page, row, col",
            (doc_id,),
        ).fetchall()
    names = {key: metric.name for key, metric in load_schema().metrics.items()}
    out = []
    for row in rows:
        record = dict(row)
        for name in ("bbox", "flags", "combined_with"):
            record[name] = json.loads(record[name]) if record[name] else None
        record["warnings"] = warnings(record["flags"] or [], record["combined_with"] or [], names)
        out.append(record)
    return out


def warnings(flags: list[str], combined_with: list[str], names: dict[str, str]) -> list[str]:
    texts = [FLAG_TEXT.get(flag, flag) for flag in flags]
    if combined_with:
        others = ", ".join(names.get(m, m) for m in combined_with)
        texts.append(f"Reported together with {others}, as one value")
    return texts


def entities(db_path: Path, doc_id: str) -> list[dict[str, Any]]:
    """A report's entities by label and name, JSON fields decoded, each with its `mentions`
    (page, element, character span) in reading order."""
    with closing(connect(db_path)) as con:
        rows = con.execute(
            "SELECT * FROM entities WHERE doc_id = ? ORDER BY label, name COLLATE NOCASE",
            (doc_id,),
        ).fetchall()
        mentions = con.execute(
            """SELECT m.* FROM entity_mentions m JOIN entities e ON e.id = m.entity_id
            WHERE e.doc_id = ? ORDER BY m.page, m.element_id, m.start""",
            (doc_id,),
        ).fetchall()
    by_entity: dict[int, list[dict]] = defaultdict(list)
    for m in mentions:
        by_entity[m["entity_id"]].append(dict(m))
    out = []
    for row in rows:
        record = dict(row)
        record["aliases"] = json.loads(record["aliases"])
        record["pages"] = json.loads(record["pages"])
        record["mentions"] = by_entity[record["id"]]
        out.append(record)
    return out


def summary(db_path: Path, doc_id: str) -> dict[str, Any] | None:
    """A report's summary: its method and model, its topics in template order, each with its
    `state` and `targets` bullets, and its `targets` table; None when it has none."""
    with closing(connect(db_path)) as con:
        head = con.execute("SELECT * FROM summaries WHERE doc_id = ?", (doc_id,)).fetchone()
        if head is None:
            return None
        bullets = con.execute(
            "SELECT * FROM summary_bullets WHERE doc_id = ? ORDER BY id", (doc_id,)
        ).fetchall()
        targets = con.execute(
            "SELECT * FROM targets WHERE doc_id = ? ORDER BY id", (doc_id,)
        ).fetchall()
    topics: dict[str, dict[str, Any]] = {}
    for b in bullets:
        topic = topics.setdefault(
            b["topic"], {"topic": b["topic"], "title": b["topic_title"], "state": [], "targets": []}
        )
        kind = "state" if b["kind"] == "state" else "targets"
        topic[kind].append(
            {
                "text": b["text"],
                "pages": json.loads(b["pages"]),
                "unverified": json.loads(b["unverified"]),
            }  # fmt: skip
        )
    return dict(head) | {
        "topics": list(topics.values()),
        "targets": [
            dict(t) | {"pages": json.loads(t["pages"]), "unverified": json.loads(t["unverified"])}
            for t in targets
        ],
    }


def metric_series(db_path: Path, doc_id: str, metric: str) -> dict[int, dict[str, Any]]:
    """A metric's value per fiscal year in one report, JSON fields decoded, with its `warnings`
    for people, so wherever the value is shown its check flags are too. Where a report gives
    a year twice, the value on the GHG Protocol boundary without check flags wins, then the
    earlier page: a flagged repeat ("conflicting_values") is a parse slip more often than not."""
    with closing(connect(db_path)) as con:
        rows = con.execute(
            "SELECT * FROM metric_observations WHERE doc_id = ? AND metric = ?",
            (doc_id, metric),
        ).fetchall()
    best: dict[int, dict[str, Any]] = {}
    for row in rows:
        record = dict(row)
        for name in ("bbox", "flags", "combined_with"):
            record[name] = json.loads(record[name]) if record[name] else []
        record["warnings"] = [FLAG_TEXT.get(flag, flag) for flag in record["flags"]]
        rank = (record["boundary"] != "ghg_protocol", bool(record["flags"]), record["page"])
        year = record["fiscal_year"]
        if year not in best or rank < best[year]["_rank"]:
            best[year] = record | {"_rank": rank}
    return {y: {k: v for k, v in r.items() if k != "_rank"} for y, r in sorted(best.items())}


def company_targets(
    db_path: Path, doc_ids: Sequence[str]
) -> dict[str, tuple[str, list[dict[str, Any]]]]:
    """Each company's newest report among `doc_ids` that has a summary, and the targets it lists,
    in the order of their pages: company -> (doc_id, targets), companies as in `doc_ids`."""
    marks = ",".join("?" * len(doc_ids))
    with closing(connect(db_path)) as con:
        reports = con.execute(
            "SELECT d.doc_id, d.company FROM documents d JOIN summaries s ON s.doc_id = d.doc_id"
            f" WHERE d.doc_id IN ({marks}) ORDER BY d.coverage_fiscal_year, d.doc_id",
            list(doc_ids),
        ).fetchall()
        newest = {company: doc_id for doc_id, company in reports}  # the last one is the newest
        out = {}
        for company in dict.fromkeys(d.split("_")[0] for d in doc_ids):
            if company not in newest:
                continue
            rows = con.execute(
                "SELECT * FROM targets WHERE doc_id = ? ORDER BY id", (newest[company],)
            ).fetchall()
            decoded = [
                dict(r) | {k: json.loads(r[k]) for k in ("pages", "unverified")} for r in rows
            ]
            out[company] = (newest[company], decoded)
    return out


RESTATED = 0.005  # two values of a year more than 0.5 % apart: a report restated the other


def company_series(
    db_path: Path, doc_ids: Sequence[str], metric: str
) -> dict[str, dict[int, dict[str, Any]]]:
    """One series per company of `doc_ids` (D95), in their order: each year's value from the
    newest report that gives it with a unit, its company's latest statement of that year; a share
    code computed only where no report states it. Older reports that gave another value are
    listed under `restated`, each with its report, value and page, so an answer can say "as
    restated in ..."."""
    with closing(connect(db_path)) as con:
        marks = ",".join("?" * len(doc_ids))
        rows = con.execute(
            "SELECT doc_id, company, coverage_fiscal_year FROM documents"
            f" WHERE doc_id IN ({marks})",
            list(doc_ids),
        ).fetchall()
    known = {r["doc_id"]: (r["company"], r["coverage_fiscal_year"]) for r in rows}
    by_company: dict[str, list[str]] = {}
    for doc_id in doc_ids:
        if doc_id in known:
            by_company.setdefault(known[doc_id][0], []).append(doc_id)
    out: dict[str, dict[int, dict[str, Any]]] = {}
    for company, docs in by_company.items():
        newest_first = sorted(docs, key=lambda d: (known[d][1], d), reverse=True)
        per_doc = {d: metric_series(db_path, d, metric) for d in newest_first}
        merged: dict[int, dict[str, Any]] = {}
        for year in sorted({y for series in per_doc.values() for y in series}):
            given = [per_doc[d][year] for d in newest_first if year in per_doc[d]]
            stated = [r for r in given if COMPUTED not in r["flags"]]
            given = stated or given
            chosen = next((r for r in given if r["value_std"] is not None), given[0])
            merged[year] = chosen | {"restated": [
                {"doc_id": r["doc_id"], "value_std": r["value_std"], "written": written(r),
                 "page": r["page"]}
                for r in given
                if r is not chosen and differ(r["value_std"], chosen["value_std"])
            ]}  # fmt: skip
        out[company] = merged
    return out


def differ(a: float | None, b: float | None) -> bool:
    """Two values of one fact that are not the same number (both with a unit)."""
    if a is None or b is None:
        return False
    return abs(a - b) > RESTATED * max(abs(a), abs(b))


def report_counts(db_path: Path) -> dict[str, dict[str, int]]:
    """Per report: its KPIs (role kpi), entities and whether it has a summary."""
    out: dict[str, dict[str, int]] = defaultdict(dict)
    with closing(connect(db_path)) as con:
        for doc_id, n in con.execute(
            "SELECT doc_id, COUNT(*) FROM metric_observations WHERE role = 'kpi' GROUP BY doc_id"
        ):
            out[doc_id]["kpis"] = n
        for doc_id, n in con.execute("SELECT doc_id, COUNT(*) FROM entities GROUP BY doc_id"):
            out[doc_id]["entities"] = n
        for (doc_id,) in con.execute("SELECT doc_id FROM summaries"):
            out[doc_id]["summary"] = 1
    return dict(out)


def kpi_notes(db_path: Path) -> dict[str, str]:
    """Per report without KPIs for a reason the kpi stage states: that reason."""
    with closing(connect(db_path)) as con:
        return dict(con.execute("SELECT doc_id, kpi_note FROM documents WHERE kpi_note NOT NULL"))


def written(row: dict[str, Any]) -> str:
    """A value as its cell writes it, without a footnote marker: "12,952 1" -> "12,952". A share
    code computed is no cell's text: its cell holds the number of women."""
    if COMPUTED in (row.get("flags") or []):
        return f"{row['value']:g}%"
    text = " ".join(row["cell_text"].split())
    marker = row.get("footnote")
    if marker and text.endswith(" " + marker):
        text = text[: -len(marker) - 1]
    return text


def metric_coverage(db_path: Path, doc_ids: list[str]) -> dict[str, list[str]]:
    """For each metric, the reports among `doc_ids` that give a value for it."""
    marks = ",".join("?" * len(doc_ids))
    with closing(connect(db_path)) as con:
        rows = con.execute(
            f"SELECT DISTINCT metric, doc_id FROM metric_observations WHERE doc_id IN ({marks})",
            doc_ids,
        ).fetchall()
    out: dict[str, list[str]] = defaultdict(list)
    for metric, doc_id in rows:
        out[metric].append(doc_id)
    return {m: sorted(d) for m, d in out.items()}
