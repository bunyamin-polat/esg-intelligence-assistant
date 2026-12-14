"""Grounded SQLite and passage tools shared by the enriched workflow and bounded agent (E26).

No web search (D105): every tool reads only `data/db/esg.db` (KPIs, targets, entities) or the
indexed report chunks in scope, returning `Fact` / `Chunk` objects with provenance (`doc_id`,
`pages`) so downstream answers pass through the same deterministic `verify` gate as `esg.qa.graph`.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

from esg import paths
from esg.indexing.chunks import Chunk, within_budget
from esg.qa import graph
from esg.qa.answer import build_context
from esg.storage import queries

TARGET_TOPICS = (
    "climate",
    "energy",
    "water",
    "waste",
    "circularity",
    "nature",
    "supply_chain",
    "people",
    "governance",
)
TARGET_STATUSES = ("achieved", "on_track", "in_progress", "not_met", "new", "not_stated")
ENTITY_LABELS = (
    "organization",
    "standard",
    "location",
    "product",
    "material",
    "person",
    "technology",
    "role",
)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _docs_for(doc_ids: Sequence[str], companies: Sequence[str] | None) -> list[str]:
    if not companies:
        return list(doc_ids)
    want = {c.lower() for c in companies}
    return [d for d in doc_ids if graph.company(d).lower() in want]


def query_kpis(
    doc_ids: Sequence[str],
    metrics: Sequence[str],
    companies: Sequence[str] | None = None,
    years: Sequence[int] | None = None,
    intent: str = "compare",
    db_path: Path = paths.DB,
) -> list[graph.Fact]:
    """Query structured KPI values, trends, rankings, and sums via `graph.gather_facts`."""
    if not metrics or not db_path.exists():
        return []
    route = {
        "intent": intent,
        "metrics": list(metrics),
        "companies": list(companies or []),
        "years": list(years or []),
    }
    return graph.gather_facts(route, doc_ids, db_path)


def query_targets(
    doc_ids: Sequence[str],
    companies: Sequence[str] | None = None,
    topics: Sequence[str] | None = None,
    status: str | None = None,
    keyword: str | None = None,
    db_path: Path = paths.DB,
    limit: int = 30,
) -> list[graph.Fact]:
    """Query SQLite `targets` across reports in scope, returning grounded `Fact` rows."""
    docs = _docs_for(doc_ids, companies)
    if not docs or not db_path.exists():
        return []
    marks = ",".join("?" * len(docs))
    sql = (
        "SELECT id, doc_id, topic, goal, target_value, base_year, target_year, status, pages "
        f"FROM targets WHERE doc_id IN ({marks})"
    )
    params: list[Any] = list(docs)
    if topics:
        t_marks = ",".join("?" * len(topics))
        sql += f" AND topic IN ({t_marks})"
        params.extend(t.lower() for t in topics)
    if status:
        sql += " AND status = ?"
        params.append(status.lower())
    sql += " ORDER BY doc_id, id"

    with closing(queries.connect(db_path)) as con:
        rows = [dict(r) for r in con.execute(sql, params).fetchall()]

    if keyword:
        terms = [w for w in re.findall(r"[a-z0-9%$]+", keyword.lower()) if len(w) > 1]
        if terms:
            scored = []
            for r in rows:
                blob = " ".join(
                    str(r.get(k) or "") for k in ("goal", "target_value", "target_year", "topic")
                ).lower()
                hits = sum(t in blob for t in terms)
                if hits:
                    scored.append((hits, r))
            scored.sort(key=lambda x: -x[0])
            rows = [r for _, r in scored]

    rows = rows[:limit]
    facts: list[graph.Fact] = []
    if not rows:
        scope_label = ", ".join(dict.fromkeys(graph.label(d) for d in docs))
        facts.append(
            graph.Fact(
                fact_id=f"targets:none:{status or 'any'}:{keyword or 'any'}",
                text=(
                    f"Targets lookup ({scope_label}; status={status or 'any'}, "
                    f"topic={','.join(topics or []) or 'any'}, keyword={keyword or 'any'}): "
                    "no matching targets found in the reports in scope."
                ),
                doc_id=docs[0],
            )
        )
        return facts

    for r in rows:
        pages = tuple(json.loads(r["pages"])) if r["pages"] else ()
        page_str = ", ".join(map(str, pages)) if pages else "?"
        parts = [f"Target ({graph.label(r['doc_id'])}, {r['topic']}): {r['goal']}"]
        if r["target_value"]:
            parts.append(f"value: {r['target_value']}")
        if r["base_year"]:
            parts.append(f"base: {r['base_year']}")
        if r["target_year"]:
            parts.append(f"deadline: {r['target_year']}")
        parts.append(f"status: {r['status']}")
        parts.append(f"{graph.report_name(r['doc_id'])}, p. {page_str}")
        facts.append(
            graph.Fact(
                fact_id=f"target:{r['doc_id']}:{r['id']}",
                text=" · ".join(parts),
                doc_id=r["doc_id"],
                pages=pages,
            )
        )
    return facts


def query_entities(
    doc_ids: Sequence[str],
    search_terms: Sequence[str],
    label: str | None = None,
    companies: Sequence[str] | None = None,
    db_path: Path = paths.DB,
    limit: int = 30,
) -> list[graph.Fact]:
    """Query SQLite `entities` matching any term in `search_terms` (against name or aliases),
    plus a summary fact listing which companies in scope matched and which did not."""
    docs = _docs_for(doc_ids, companies)
    if not docs or not search_terms or not db_path.exists():
        return []
    marks = ",".join("?" * len(docs))
    sql = (
        "SELECT id, doc_id, label, name, aliases, pages, context "
        f"FROM entities WHERE doc_id IN ({marks})"
    )
    params: list[Any] = list(docs)
    if label:
        sql += " AND label = ?"
        params.append(label.lower())
    sql += " ORDER BY doc_id, name COLLATE NOCASE"

    with closing(queries.connect(db_path)) as con:
        rows = [dict(r) for r in con.execute(sql, params).fetchall()]

    norm_terms = [_norm(t) for t in search_terms if _norm(t)]
    matched = []
    for r in rows:
        aliases = json.loads(r["aliases"]) if r["aliases"] else []
        candidates = [_norm(r["name"]), *(_norm(a) for a in aliases)]
        if any(
            (t == c if len(t) <= 4 else (t in c or c == t))
            for t in norm_terms
            for c in candidates
            if c
        ):
            matched.append(r | {"aliases_list": aliases})

    all_companies = list(dict.fromkeys(graph.company(d) for d in docs))
    matched_companies = list(dict.fromkeys(graph.company(r["doc_id"]) for r in matched))
    missing_companies = [c for c in all_companies if c not in matched_companies]

    found_str = ", ".join(graph.label(f"{c}_") for c in matched_companies) or "none"
    missing_str = ", ".join(graph.label(f"{c}_") for c in missing_companies) or "none"
    query_str = " / ".join(search_terms)
    facts: list[graph.Fact] = [
        graph.Fact(
            fact_id=f"entities:summary:{_norm(query_str)[:24]}",
            text=(
                f"Entity coverage for '{query_str}' across reports in scope: "
                f"found in {found_str}; not found in {missing_str}."
            ),
            doc_id=docs[0],
        )
    ]

    by_company: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in matched[:limit]:
        by_company[graph.company(r["doc_id"])].append(r)
    for r in matched[:limit]:
        pages = tuple(json.loads(r["pages"])) if r["pages"] else ()
        page_str = ", ".join(map(str, pages)) if pages else "?"
        alias_note = f" (aliases: {', '.join(r['aliases_list'])})" if r["aliases_list"] else ""
        ctx = f" — {r['context']}" if r.get("context") else ""
        facts.append(
            graph.Fact(
                fact_id=f"entity:{r['doc_id']}:{r['id']}",
                text=(
                    f"Entity ({graph.label(r['doc_id'])}, {r['label']}): {r['name']}{alias_note}"
                    f"{ctx} · {graph.report_name(r['doc_id'])}, p. {page_str}"
                ),
                doc_id=r["doc_id"],
                pages=pages,
            )
        )
    return facts


def query_passages(
    question: str,
    doc_ids: Sequence[str],
    chunks: Sequence[Chunk],
    retriever: Any,
    companies: Sequence[str] | None = None,
    budget_words: int = 900,
) -> list[Chunk]:
    """Retrieve passages from the indexed chunks, optionally narrowed to `companies`."""
    if not companies:
        return build_context(question, chunks, retriever, "retrieved", budget_words)
    want = set(_docs_for(doc_ids, companies))
    by_id = {c.chunk_id: c for c in chunks if c.doc_id in want}
    ranked = [by_id[i] for i in retriever.search(question, 50) if i in by_id]
    return within_budget(ranked, budget_words)
