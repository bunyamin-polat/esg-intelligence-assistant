"""Define the NER gold sets' entities and report where the definitions come from:
`python -m esg.eval.definitions`.

No person checks the definitions, so there is no correctness score. The run measures what can
be measured without one: how many entities get a Wikipedia sentence, a sentence from the report
or none, how many Wikipedia articles the model picked that the name check then refused, and the
time per entity. Every definition is logged to MLflow (experiment `definitions`) with its source,
so each can be traced to its article or page.
"""

from __future__ import annotations

import time
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any

from esg.eval.ner import GOLD_DIR, gold_spans, in_scope, load_gold, log_to_mlflow

EXPERIMENT = "definitions"


def gold_entities() -> list[Any]:
    """The gold sets' entities, grouped as the `entities` stage groups extracted ones (an
    abbreviation in brackets joins its full name), with the passages that mention them."""
    from esg import viewer
    from esg.ner import entities as stage
    from esg.ner.definitions import Entity
    from esg.ner.extractors import Mention

    out = []
    for path in sorted(GOLD_DIR.glob("*.yaml")):
        gold = load_gold(path.stem)
        elements = in_scope(gold, viewer.read_clean(gold.doc_id)[0])
        mentions = [
            Mention(s.element_id, s.start, s.end, s.text, s.label)
            for s in gold_spans(gold, elements)
        ]
        text_of = {e["element_id"]: e["text"] for e in elements}
        for e in stage.group(gold.doc_id, mentions, elements):
            passages = stage.passages(e, text_of)
            out.append(Entity(gold.doc_id, e.label, e.name, passages, tuple(e.aliases)))
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse

    from esg.ner.definitions import Definer, read_cache, write_cache

    parser = argparse.ArgumentParser(description="Define the NER gold entities.")
    parser.add_argument("--no-mlflow", action="store_true", help="print only, log no run")
    parser.add_argument(
        "--cache", type=Path, help="a definitions cache to resume from and save to (default: none)"
    )
    args = parser.parse_args(argv)
    entities = gold_entities()
    cache = read_cache(args.cache) if args.cache else {}
    start = time.perf_counter()
    definer = Definer()
    try:
        found = definer.define(entities, cache)
    finally:
        if args.cache:
            write_cache(args.cache, cache)
    seconds = time.perf_counter() - start
    sources = Counter(d.source for d in found)
    by_label: dict[str, Counter] = {}
    for d in found:
        by_label.setdefault(d.label, Counter())[d.source] += 1
    metrics = {f"share_{s}": sources[s] / len(found) for s in ("wikipedia", "report", "none")}
    metrics |= {"n_entities": float(len(found)), "seconds_per_entity": seconds / len(found)}
    metrics |= {k: float(v) for k, v in definer.stats.items()}
    print(
        f"{len(found)} entities · wikipedia {sources['wikipedia']} · report {sources['report']}"
        f" · none {sources['none']} · {metrics['seconds_per_entity']:.1f} s/entity"
        f" · {dict(definer.stats)}"
    )
    for label, c in sorted(by_label.items()):
        print(f"  {label:14} " + ", ".join(f"{s} {n}" for s, n in c.most_common()))
    if not args.no_mlflow:
        from esg.ner.extractors import config

        settings = config()["definitions"]
        params = {"extractor": "definitions", "model": settings["model"]}
        params |= {k: settings[k] for k in ("choose_prompt", "report_prompt", "search_results")}
        rows = [
            asdict(d) | {"report": e.doc_id, "aliases": e.aliases}
            for d, e in zip(found, entities, strict=True)
        ]
        log_to_mlflow(params, metrics, rows, experiment=EXPERIMENT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
