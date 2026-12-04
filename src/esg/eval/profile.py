"""Experiment E9: the ESG profile (fixed questions over retrieved passages) against reading every
page (E8), scored on entities: `python -m esg.eval.profile`.

The NER gold sets (eval/ner) list every entity on some pages of each report. Both approaches are
scored on the same unique entities, a label and a name with case ignored:
- recall: the share of the gold entities an approach finds, anywhere in the report;
- precision: of the entities an approach finds on the gold pages, the share in the gold set.
  The profile reads the whole report, so only what it finds on the gold pages can be checked.

Both run in the same session, so their times compare. The profile runs on whole reports; E8
reads only the gold pages, and its time for a whole report is estimated from its seconds per
element. Rule, fixed before the run: the profile replaces reading every page when its F1 on the
key labels (standard, certification, initiative, organization) is at most 0.05 below E8's and
it is at least 5 times faster per report.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from typing import Any

from esg.eval.ner import GOLD_DIR, gold_spans, in_scope, load_gold, log_to_mlflow

KEY_LABELS = ("standard", "certification", "initiative", "organization")
MAX_F1_LOSS = 0.05
MIN_SPEEDUP = 5.0


def entities(mentions: Iterable[Any]) -> set[tuple[str, str]]:
    return {(m.label, m.text.casefold()) for m in mentions}


def report_scores(per_doc: list[dict]) -> dict[str, float]:
    """Micro scores over the reports' entities, for all labels and for the key labels, and the
    mean seconds per report."""

    def triples(key: str, labels: tuple[str, ...] | None) -> set[tuple[str, str, str]]:
        return {
            (d["doc_id"], label, name)
            for d in per_doc
            for label, name in d[key]
            if labels is None or label in labels
        }

    out: dict[str, float] = {}
    for prefix, labels in (("", None), ("key_", KEY_LABELS)):
        found, checked, gold = (
            triples(k, labels) for k in ("found", "found_on_gold_pages", "gold")
        )
        p = len(checked & gold) / len(checked) if checked else 0.0
        r = len(found & gold) / len(gold) if gold else 0.0
        f = 2 * p * r / (p + r) if p + r else 0.0
        out |= {
            f"{prefix}entity_precision": p,
            f"{prefix}entity_recall": r,
            f"{prefix}entity_f1": f,
        }
    out["seconds_per_report"] = sum(d["seconds"] for d in per_doc) / len(per_doc)
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    from esg import viewer
    from esg.extraction.llm import pdf_of
    from esg.indexing import retrieval
    from esg.indexing.chunks import chunk_elements
    from esg.ner.extractors import SCOPE, LLMExtractor
    from esg.ner.profile import ProfileExtractor

    parser = argparse.ArgumentParser(description="E9: the ESG profile against E8.")
    parser.add_argument("--docs", nargs="+", metavar="DOC_ID", help="default: every NER gold file")
    parser.add_argument("--no-mlflow", action="store_true", help="print only, log no runs")
    args = parser.parse_args(argv)
    docs = args.docs or sorted(p.stem for p in GOLD_DIR.glob("*.yaml"))
    settings = retrieval.SETTINGS
    profiler, reader = ProfileExtractor(), LLMExtractor()
    runs: dict[str, list[dict]] = {"profile": [], "e8": []}
    rows: dict[str, list[dict]] = {"profile": [], "e8": []}
    for doc_id in docs:
        gold = load_gold(doc_id)
        elements = viewer.read_clean(doc_id)[0]
        scoped = in_scope(gold, elements)
        on_gold_pages = {e["element_id"] for e in scoped}
        gold_set = entities(gold_spans(gold, scoped))
        n_report = sum(e["type"] in SCOPE and bool(e["text"].strip()) for e in elements)

        chunks = chunk_elements(elements, settings["chunking"], tables=settings["tables"],
                                pdf_path=pdf_of(doc_id))  # fmt: skip
        retriever = retrieval.make_retriever("hybrid", chunks, model=settings["embedding_model"])
        start = time.perf_counter()
        found = profiler.extract(doc_id, chunks, retriever, elements)
        seconds = time.perf_counter() - start
        runs["profile"].append({
            "doc_id": doc_id, "seconds": seconds, "gold": gold_set,
            "found": entities(found.mentions),
            "found_on_gold_pages": entities(m for m in found.mentions
                                            if m.element_id in on_gold_pages),
        })  # fmt: skip
        rows["profile"] += [
            {"doc_id": doc_id, "label": label, "name": name, "questions": sorted(qs)}
            for (label, name), qs in found.found_by.items()
        ]

        start = time.perf_counter()
        read = reader.extract(doc_id, scoped)
        seconds = time.perf_counter() - start
        runs["e8"].append({
            "doc_id": doc_id, "seconds": seconds / len(scoped) * n_report, "gold": gold_set,
            "found": entities(read.mentions), "found_on_gold_pages": entities(read.mentions),
        })  # fmt: skip
        rows["e8"] += [{"doc_id": doc_id, "label": m.label, "name": m.text} for m in read.mentions]
        print(
            f"{doc_id}: profile {runs['profile'][-1]['seconds']:.0f} s for the report;"
            f" E8 {seconds:.0f} s for {len(scoped)} elements, about"
            f" {runs['e8'][-1]['seconds']:.0f} s for the report's {n_report}",
            flush=True,
        )

    metrics = {name: report_scores(per_doc) for name, per_doc in runs.items()}
    for name, m in metrics.items():
        print(
            f"{name:8} entities P {m['entity_precision']:.3f} R {m['entity_recall']:.3f}"
            f" F1 {m['entity_f1']:.3f} · key labels P {m['key_entity_precision']:.3f}"
            f" R {m['key_entity_recall']:.3f} F1 {m['key_entity_f1']:.3f}"
            f" · {m['seconds_per_report'] / 60:.1f} min per report"
        )
    speedup = metrics["e8"]["seconds_per_report"] / metrics["profile"]["seconds_per_report"]
    loss = metrics["e8"]["key_entity_f1"] - metrics["profile"]["key_entity_f1"]
    chosen = loss <= MAX_F1_LOSS and speedup >= MIN_SPEEDUP
    print(
        f"profile: {speedup:.1f} times faster, key-label F1 {loss:+.3f} below E8 ->"
        f" {'profile' if chosen else 'E8'} (rule: <= {MAX_F1_LOSS} below, >= {MIN_SPEEDUP}x)"
    )
    if not args.no_mlflow:
        for name, m in metrics.items():
            params = {"extractor": f"E9 {name}", "docs": ",".join(docs)}
            if name == "profile":
                params |= {"prompt": profiler.prompt_file, "budget_words": profiler.budget}
            else:
                params |= {"prompt": reader.prompt_file, "unit": reader.unit}
            log_to_mlflow(params, m | {"speedup": speedup}, rows[name])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
