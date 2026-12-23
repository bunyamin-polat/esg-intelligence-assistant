"""NER gold sets (eval/ner/<doc_id>.yaml): the entities a person found on some pages of a
report, by the rules in eval/ner/GUIDELINES.md.

A gold file names each entity by its text within an element; `gold_spans()` turns that into
character spans against the clean output. Every whole-word occurrence of the text in the element
is a mention, except one inside a longer annotated name, so the file stays short and readable.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict

from esg import paths
from esg.ner.extractors import SCOPE
from esg.ner.spans import locate, occurrences

GOLD_DIR = paths.EVAL / "ner"

Label = Literal[
    "person",
    "role",
    "organization",
    "location",
    "standard",
    "product",
    "material",
    "technology",
]
LABELS: tuple[str, ...] = Label.__args__  # type: ignore[attr-defined]


class NERGold(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    doc_id: str
    status: Literal["draft", "verified"]
    verified_by: str | None = None
    pages: tuple[int, ...]
    entities: dict[str, tuple[tuple[str, Label], ...]] = {}


@dataclass(frozen=True)
class Span:
    element_id: str
    page: int
    start: int
    end: int
    text: str
    label: str


def load_gold(doc_id: str, gold_dir: Path = GOLD_DIR) -> NERGold:
    raw = yaml.safe_load((gold_dir / f"{doc_id}.yaml").read_text(encoding="utf-8"))
    return NERGold.model_validate(raw)


def gold_spans(gold: NERGold, elements: Sequence[dict]) -> list[Span]:
    """The gold mentions as character spans in the clean elements, in reading order."""
    by_id = {e["element_id"]: e for e in elements}
    spans: list[Span] = []
    for element_id, names in gold.entities.items():
        element = by_id.get(element_id)
        if element is None:
            raise ValueError(f"{gold.doc_id}: no element {element_id}")
        for name, _ in names:
            if not occurrences(element["text"], name):
                raise ValueError(f"{gold.doc_id} {element_id}: {name!r} is not in the text")
        found, _ = locate(element["text"], names)
        spans += [Span(element_id, element["page"], s, e, n, lab) for s, e, n, lab in found]
    order = {e["element_id"]: i for i, e in enumerate(elements)}
    return sorted(set(spans), key=lambda s: (order[s.element_id], s.start))


# --- scoring (experiment E7) -----------------------------------------------------------------
EXPERIMENT = "ner"
MIN_SUPPORT = 10  # labels with fewer gold mentions are too few to score on their own


def in_scope(gold: NERGold, elements: Sequence[dict]) -> list[dict]:
    """The elements a gold file covers: its pages' headings, paragraphs, lists and captions."""
    return [
        e for e in elements if e["page"] in gold.pages and e["type"] in SCOPE and e["text"].strip()
    ]


def prf(tp: float, n_pred: int, n_gold: int) -> tuple[float, float, float]:
    p = tp / n_pred if n_pred else 0.0
    r = tp / n_gold if n_gold else 0.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def match_mentions(pred: Sequence[Any], gold: Sequence[Span]) -> dict[str, Counter]:
    """Per label: predicted, gold, exact matches (same span and label) and overlap matches (same
    label, overlapping text; each gold mention matched once)."""
    counts: dict[str, Counter] = defaultdict(Counter)
    exact = {(g.element_id, g.start, g.end, g.label) for g in gold}
    free = list(gold)
    for g in gold:
        counts[g.label]["gold"] += 1
    for m in pred:
        counts[m.label]["pred"] += 1
        counts[m.label]["exact"] += (m.element_id, m.start, m.end, m.label) in exact
        hit = next(
            (
                g
                for g in free
                if g.element_id == m.element_id
                and g.label == m.label
                and m.start < g.end
                and g.start < m.end
            ),
            None,
        )
        if hit is not None:
            free.remove(hit)
            counts[m.label]["overlap"] += 1
    return counts


def summary(mentions: dict[str, Counter]) -> dict[str, float]:
    total = Counter()
    for c in mentions.values():
        total.update(c)
    out = {}
    for mode in ("exact", "overlap"):
        p, r, f = prf(total[mode], total["pred"], total["gold"])
        out |= {f"{mode}_precision": p, f"{mode}_recall": r, f"{mode}_f1": f}
    for label, c in mentions.items():
        if c["gold"] >= MIN_SUPPORT:
            out[f"overlap_f1_{label}"] = prf(c["overlap"], c["pred"], c["gold"])[2]
    out |= {"n_pred": float(total["pred"]), "n_gold": float(total["gold"])}
    return out


def log_to_mlflow(
    params: dict[str, Any],
    metrics: dict[str, float],
    rows: list[dict],
    experiment: str = EXPERIMENT,
) -> str:
    import os
    from importlib.metadata import version

    import mlflow  # slow to import; only needed when a run is logged

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=params["extractor"]) as run:
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)
        mlflow.log_dict({"predictions": rows}, "predictions.json")
        return run.info.run_id


def main(argv: list[str] | None = None) -> int:
    """Score extractors on every NER gold file (experiments E7, E8): `python -m esg.eval.ner`."""
    import argparse
    import sys
    import time
    from dataclasses import asdict

    from esg import viewer
    from esg.eval import gate
    from esg.extraction import llm
    from esg.ner.extractors import EXTRACTORS, UNITS, make_extractor

    parser = argparse.ArgumentParser(description="Score entity extractors (E7, E8).")
    parser.add_argument("--extractor", nargs="+", choices=EXTRACTORS, default=list(EXTRACTORS))
    parser.add_argument("--docs", nargs="+", metavar="DOC_ID", help="default: every NER gold file")
    parser.add_argument("--prompt", help="LLM prompt file in prompts/ (default: configs/ner.yaml)")
    parser.add_argument(
        "--unit", choices=UNITS, help="what the LLM reads at once (default: config)"
    )
    parser.add_argument("--raw", action="store_true", help="keep the LLM's names uncleaned")
    parser.add_argument(
        "--model", help="LLM: an Ollama model, or openrouter:<id> for an API model (E12)"
    )
    parser.add_argument(
        "--context", action="store_true", help="LLM: also ask each entity's context (E15)"
    )
    parser.add_argument("--no-mlflow", action="store_true", help="print only, log no run")
    parser.add_argument(
        "--check", action="store_true", help="fail below configs/eval_thresholds.yaml (ner)"
    )
    args = parser.parse_args(argv)
    code = 0
    llm_options = {
        "prompt": args.prompt,
        "unit": args.unit,
        "normalize": not args.raw,
        "model": args.model,
        "context": args.context,  # off unless asked: scoring entities needs no context
    }
    docs = args.docs or sorted(p.stem for p in GOLD_DIR.glob("*.yaml"))
    golds = {d: load_gold(d) for d in docs}
    scoped = {d: in_scope(g, viewer.read_clean(d)[0]) for d, g in golds.items()}
    if not all(scoped.values()):
        print("no clean output for some gold files; run the pipeline first", file=sys.stderr)
        return 1
    for name in args.extractor:
        start = time.perf_counter()
        extractor = make_extractor(name, **(llm_options if name == "llm" else {}))
        if name == "llm":
            name = f"llm {extractor.prompt_file.removesuffix('.md')} {extractor.unit}"
            name += " raw" if args.raw else ""
            name += f" {args.model}" if args.model else ""
            name += " context" if args.context else ""
        llm.USAGE.clear()
        load_seconds = time.perf_counter() - start
        mentions: dict[str, Counter] = defaultdict(Counter)
        stats: Counter = Counter()
        rows, seconds, n_elements = [], 0.0, 0
        for doc_id, gold in golds.items():
            elements = scoped[doc_id]
            start = time.perf_counter()
            result = extractor.extract(doc_id, elements)
            seconds += time.perf_counter() - start
            n_elements += len(elements)
            for label, c in match_mentions(result.mentions, gold_spans(gold, elements)).items():
                mentions[label].update(c)
            stats.update(result.stats)
            named = {(m.label, m.text) for m in result.mentions}
            stats["entities"] += len(named)
            stats["entities_with_context"] += len(named & set(result.contexts))
            rows += [
                {"doc_id": doc_id, "context": result.contexts.get((m.label, m.text), "")}
                | asdict(m)
                for m in result.mentions
            ]
        metrics = (
            summary(mentions)
            | {
                "seconds_per_element": seconds / n_elements,
                "load_seconds": load_seconds,
            }
            | {k: float(v) for k, v in stats.items()}
            | llm.usage_metrics()
        )
        print(
            f"{name:28} exact P {metrics['exact_precision']:.3f} R {metrics['exact_recall']:.3f}"
            f" F1 {metrics['exact_f1']:.3f} · overlap P {metrics['overlap_precision']:.3f}"
            f" R {metrics['overlap_recall']:.3f} F1 {metrics['overlap_f1']:.3f}"
            f" · {metrics['seconds_per_element']:.2f} s/element · {dict(stats) or ''}",
            flush=True,
        )
        per_label = {
            k[len("overlap_f1_") :]: v for k, v in metrics.items() if k.startswith("overlap_f1_")
        }
        print(
            f"{'':28} per label (overlap F1): "
            + ", ".join(f"{k} {v:.2f}" for k, v in per_label.items())
        )
        if not args.no_mlflow:
            params = {"extractor": name, "docs": ",".join(docs), "n_elements": n_elements}
            if name.startswith("llm"):
                params |= {
                    "model": extractor.run_config["model"],
                    "prompt": extractor.prompt_file,
                    "unit": extractor.unit,
                    "normalize": extractor.normalize,
                }
            log_to_mlflow(params, metrics, rows)
        if args.check:
            code |= gate.verdict("ner", name.split()[0], metrics)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
