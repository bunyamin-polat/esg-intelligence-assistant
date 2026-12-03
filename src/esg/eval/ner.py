"""NER gold sets (eval/ner/<doc_id>.yaml): the entities and relations a person found on some
pages of a report, by the rules in eval/ner/GUIDELINES.md.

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
from pydantic import BaseModel, ConfigDict, field_validator

from esg import paths
from esg.ner.spans import locate, occurrences

GOLD_DIR = paths.EVAL / "ner"

Label = Literal[
    "person",
    "role",
    "organization",
    "location",
    "standard",
    "certification",
    "initiative",
    "product",
    "material",
    "technology",
]
RelationType = Literal[
    "has_role", "member_of", "certified_as", "reports_under", "assured_by", "partners_with"
]
LABELS: tuple[str, ...] = Label.__args__  # type: ignore[attr-defined]
RELATIONS: tuple[str, ...] = RelationType.__args__  # type: ignore[attr-defined]


class Relation(BaseModel):
    model_config = ConfigDict(frozen=True)

    element_id: str
    head: tuple[str, ...]  # accepted names; "company" is the reporting company
    relation: RelationType
    tail: tuple[str, ...]


class NERGold(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    doc_id: str
    status: Literal["draft", "verified"]
    verified_by: str | None = None
    pages: tuple[int, ...]
    entities: dict[str, tuple[tuple[str, Label], ...]] = {}
    relations: tuple[Relation, ...] = ()

    @field_validator("relations", mode="before")
    @classmethod
    def read_relations(cls, rows: list) -> list[dict]:
        def names(x: str | list[str]) -> tuple[str, ...]:
            return tuple(x) if isinstance(x, list) else (x,)

        return [
            {"element_id": e, "head": names(h), "relation": r, "tail": names(t)}
            for e, h, r, t in rows
        ]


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
SCOPE = ("text", "list_item", "caption", "footnote", "section_header")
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


def norm(name: str) -> str:
    name = name.casefold().strip().strip(".,;:")
    return name[4:] if name.startswith("the ") else name


def same(predicted: str, accepted: Sequence[str], partial: bool) -> bool:
    p = norm(predicted)
    return any(p == a or (partial and p and a and (p in a or a in p)) for a in map(norm, accepted))


def match_relations(pred: Sequence[Any], gold: Sequence[Relation]) -> Counter:
    counts: Counter = Counter(pred=len(pred), gold=len(gold))
    for mode in ("exact", "overlap"):
        free = list(gold)
        for r in pred:
            hit = next(
                (
                    g
                    for g in free
                    if g.element_id == r.element_id
                    and g.relation == r.relation
                    and same(r.head, g.head, mode == "overlap")
                    and same(r.tail, g.tail, mode == "overlap")
                ),
                None,
            )
            if hit is not None:
                free.remove(hit)
                counts[mode] += 1
    return counts


def summary(mentions: dict[str, Counter], relations: Counter) -> dict[str, float]:
    total = Counter()
    for c in mentions.values():
        total.update(c)
    out = {}
    for mode in ("exact", "overlap"):
        p, r, f = prf(total[mode], total["pred"], total["gold"])
        out |= {f"{mode}_precision": p, f"{mode}_recall": r, f"{mode}_f1": f}
        out[f"relation_{mode}_f1"] = prf(relations[mode], relations["pred"], relations["gold"])[2]
    for label, c in mentions.items():
        if c["gold"] >= MIN_SUPPORT:
            out[f"overlap_f1_{label}"] = prf(c["overlap"], c["pred"], c["gold"])[2]
    out |= {"n_pred": float(total["pred"]), "n_gold": float(total["gold"])}
    return out


def log_to_mlflow(params: dict[str, Any], metrics: dict[str, float], rows: list[dict]) -> str:
    import os
    from importlib.metadata import version

    import mlflow  # slow to import; only needed when a run is logged

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=params["extractor"]) as run:
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)
        mlflow.log_dict({"predictions": rows}, "predictions.json")
        return run.info.run_id


def main(argv: list[str] | None = None) -> int:
    """Score extractors on every NER gold file (experiment E7): `python -m esg.eval.ner`."""
    import argparse
    import sys
    import time
    from dataclasses import asdict

    from esg import viewer
    from esg.ner.extractors import EXTRACTORS, make_extractor

    parser = argparse.ArgumentParser(description="Score entity and relation extractors (E7).")
    parser.add_argument("--extractor", nargs="+", choices=EXTRACTORS, default=list(EXTRACTORS))
    parser.add_argument("--docs", nargs="+", metavar="DOC_ID", help="default: every NER gold file")
    parser.add_argument("--no-mlflow", action="store_true", help="print only, log no run")
    args = parser.parse_args(argv)
    docs = args.docs or sorted(p.stem for p in GOLD_DIR.glob("*.yaml"))
    golds = {d: load_gold(d) for d in docs}
    scoped = {d: in_scope(g, viewer.read_clean(d)[0]) for d, g in golds.items()}
    if not all(scoped.values()):
        print("no clean output for some gold files; run the pipeline first", file=sys.stderr)
        return 1
    for name in args.extractor:
        start = time.perf_counter()
        extractor = make_extractor(name)
        load_seconds = time.perf_counter() - start
        mentions: dict[str, Counter] = defaultdict(Counter)
        relations: Counter = Counter()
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
            relations.update(match_relations(result.relations, gold.relations))
            stats.update(result.stats)
            rows += [{"doc_id": doc_id} | asdict(m) for m in result.mentions]
            rows += [{"doc_id": doc_id, "relation": asdict(r)} for r in result.relations]
        metrics = (
            summary(mentions, relations)
            | {
                "seconds_per_element": seconds / n_elements,
                "load_seconds": load_seconds,
            }
            | {k: float(v) for k, v in stats.items()}
        )
        print(
            f"{name:10} exact P {metrics['exact_precision']:.3f} R {metrics['exact_recall']:.3f}"
            f" F1 {metrics['exact_f1']:.3f} · overlap P {metrics['overlap_precision']:.3f}"
            f" R {metrics['overlap_recall']:.3f} F1 {metrics['overlap_f1']:.3f}"
            f" · relations F1 {metrics['relation_exact_f1']:.3f}"
            f" / {metrics['relation_overlap_f1']:.3f}"
            f" · {metrics['seconds_per_element']:.2f} s/element · {dict(stats) or ''}",
            flush=True,
        )
        per_label = {
            k[len("overlap_f1_") :]: v for k, v in metrics.items() if k.startswith("overlap_f1_")
        }
        print(
            "           per label (overlap F1): "
            + ", ".join(f"{k} {v:.2f}" for k, v in per_label.items())
        )
        if not args.no_mlflow:
            params = {"extractor": name, "docs": ",".join(docs), "n_elements": n_elements}
            log_to_mlflow(params, metrics, rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
