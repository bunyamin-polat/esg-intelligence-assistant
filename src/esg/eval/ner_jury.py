"""E27: NER repeat stability and independent three-model jury silver set
(`python -m esg.eval.ner_jury stability|silver|compare`).

Part A (`stability`): measures repeat-to-repeat Jaccard stability and F1 on `nvidia_fy2025_sr`
(8 hand-verified gold pages) across three `Qwen3.8 27B` routing settings:
  1. `unpinned_low`  - any fp8 provider, reasoning_effort=low (baseline from T108)
  2. `deepinfra_low` - pinned [deepinfra/fp8, wafer/fp8], reasoning_effort=low
  3. `deepinfra_none`- pinned [deepinfra/fp8, wafer/fp8], reasoning_effort=none (E21 / D106)

Part B (`silver` + `compare`): builds an independent 3-model jury NER silver set across three new
corpus reports (`amd_fy2025_crr`, `micron_fy2025_sr`, `equinix_fy2025_sr`, 3 diverse pages each =
9 pages) using `GPT-6.2 Sol`, `Gemini 4 Hydrogen`, and `Claude Sonnet 5.5` (2-of-3 exact grounded
span agreement), then compares `dictionary`, `Qwen3.8 27B`, `GPT-6.2 Sol`, and `Gemini 4 Hydrogen`
with transparent leave-self-out 2-of-2 F1 and extrapolated cost per 60-page report (E12 rule:
adopt stronger model only if >= +0.03 F1 and <= $0.50/report).
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from datetime import date
from importlib.metadata import version
from pathlib import Path
from typing import Any

import yaml

from esg import paths, viewer
from esg.eval import ner as ner_eval
from esg.eval.summary import JURY, jury_config, short
from esg.extraction import llm
from esg.ner.extractors import (
    SCOPE,
    LLMExtractor,
    Mention,
    company_name,
    grounded,
    llm_output_model,
    make_extractor,
)
from esg.ner.extractors import (
    config as ner_config,
)
from esg.ner.names import clean

SILVER_DIR = paths.EVAL / "ner_silver"
JURY_PROMPT = "ner_jury_v1.md"
ESTIMATED_REPORT_PAGES = 60

DEFAULT_SILVER_PAGES: dict[str, tuple[int, ...]] = {
    "amd_fy2025_crr": (31, 73, 79),
    "micron_fy2025_sr": (9, 50, 56),
    "equinix_fy2025_sr": (4, 17, 28),
}

STABILITY_SETTINGS: dict[str, dict[str, Any]] = {
    "unpinned_low": {"providers": [], "reasoning_effort": "low"},
    "deepinfra_low": {"providers": ["deepinfra/fp8", "wafer/fp8"], "reasoning_effort": "low"},
    "deepinfra_none": {"providers": ["deepinfra/fp8", "wafer/fp8"], "reasoning_effort": "none"},
}

SpanKey = tuple[str, int, int, str]  # (element_id, start, end, label)


def mention_keys(mentions: Sequence[Mention | ner_eval.Span]) -> set[SpanKey]:
    return {(m.element_id, m.start, m.end, m.label) for m in mentions}


def pairwise_jaccard(runs: Sequence[set[SpanKey]]) -> float:
    """Mean pairwise Jaccard similarity across `runs` (1.0 = identical across every repeat)."""
    if len(runs) < 2:
        return 1.0
    scores = []
    for a, b in itertools.combinations(runs, 2):
        union = a | b
        scores.append(len(a & b) / len(union) if union else 1.0)
    return sum(scores) / len(scores)


def all_runs_stability(runs: Sequence[set[SpanKey]]) -> float:
    """Share of unique mentions present in every repeat (`|intersection| / |union|`)."""
    if not runs:
        return 1.0
    union = set().union(*runs)
    if not union:
        return 1.0
    inter = set(runs[0]).intersection(*runs[1:])
    return len(inter) / len(union)


def agree_mentions(
    by_juror: dict[str, list[Mention]], votes: int = 2
) -> tuple[list[ner_eval.Span], Counter]:
    """Return spans agreed on `(element_id, start, end, label)` by at least `votes` jurors."""
    counts: Counter[SpanKey] = Counter()
    exemplar: dict[SpanKey, Mention] = {}
    for mentions in by_juror.values():
        for m in mentions:
            key = (m.element_id, m.start, m.end, m.label)
            if key not in exemplar:
                exemplar[key] = m
        for key in mention_keys(mentions):
            counts[key] += 1

    kept: list[ner_eval.Span] = []
    vote_hist: Counter = Counter()
    for key, n in counts.items():
        vote_hist[n] += 1
        if n >= votes:
            m = exemplar[key]
            kept.append(
                ner_eval.Span(
                    element_id=m.element_id,
                    page=0,
                    start=m.start,
                    end=m.end,
                    text=m.text,
                    label=m.label,
                )
            )
    kept.sort(key=lambda s: (s.element_id, s.start, s.label))
    return kept, vote_hist


def _log_mlflow(
    experiment: str, run_name: str, params: dict[str, Any], metrics: dict[str, float]
) -> str:
    import mlflow

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(experiment)
    with mlflow.start_run(run_name=run_name) as run:
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)
        return run.info.run_id


# --- Part A: Repeat stability -----------------------------------------------------------------


def run_stability(
    doc_id: str = "nvidia_fy2025_sr",
    settings_names: Sequence[str] = tuple(STABILITY_SETTINGS),
    repeats: int = 3,
    no_mlflow: bool = False,
) -> dict[str, dict[str, float]]:
    gold = ner_eval.load_gold(doc_id)
    elements = ner_eval.in_scope(gold, viewer.read_clean(doc_id)[0])
    g_spans = ner_eval.gold_spans(gold, elements)
    out: dict[str, dict[str, float]] = {}

    for name in settings_names:
        opts = STABILITY_SETTINGS[name]
        extractor = LLMExtractor(
            context=False,
            providers=opts["providers"],
            reasoning_effort=opts["reasoning_effort"],
        )
        run_sets: list[set[SpanKey]] = []
        exact_f1s, overlap_f1s, secs_list = [], [], []
        llm.USAGE.clear()
        for _ in range(repeats):
            t0 = time.perf_counter()
            res = extractor.extract(doc_id, elements)
            secs_list.append(time.perf_counter() - t0)
            run_sets.append(mention_keys(res.mentions))
            sc = ner_eval.summary(ner_eval.match_mentions(res.mentions, g_spans))
            exact_f1s.append(sc["exact_f1"])
            overlap_f1s.append(sc["overlap_f1"])
        usage = llm.usage_metrics()
        metrics = {
            "pairwise_jaccard": pairwise_jaccard(run_sets),
            "all_runs_stability": all_runs_stability(run_sets),
            "exact_f1_mean": sum(exact_f1s) / len(exact_f1s),
            "exact_f1_min": min(exact_f1s),
            "exact_f1_max": max(exact_f1s),
            "overlap_f1_mean": sum(overlap_f1s) / len(overlap_f1s),
            "seconds_per_run": sum(secs_list) / len(secs_list),
            "cost_usd": usage.get("usage_cost_usd", 0.0),
            "calls": usage.get("usage_calls", 0.0),
        }
        providers_seen = {
            k.removeprefix("usage_provider_"): int(v)
            for k, v in usage.items()
            if k.startswith("usage_provider_")
        }
        out[name] = metrics
        print(
            f"  {name:15} Jaccard {metrics['pairwise_jaccard']:.3f} · "
            f"all-{repeats} {metrics['all_runs_stability']:.3f} · "
            f"exact F1 {metrics['exact_f1_mean']:.3f} "
            f"({metrics['exact_f1_min']:.3f}–{metrics['exact_f1_max']:.3f}) · "
            f"overlap F1 {metrics['overlap_f1_mean']:.3f} · "
            f"{metrics['seconds_per_run']:.1f}s/run · ${metrics['cost_usd']:.4f} · "
            f"providers {providers_seen}",
            flush=True,
        )
        if not no_mlflow:
            _log_mlflow(
                "ner_stability",
                f"{doc_id} · {name}",
                {
                    "doc_id": doc_id,
                    "setting": name,
                    "repeats": repeats,
                    "providers": ",".join(opts["providers"]) or "any",
                    "reasoning_effort": opts["reasoning_effort"],
                },
                metrics | usage,
            )
    return out


# --- Part B1: Independent 3-model NER silver set ---------------------------------------------


def build_silver_doc(
    doc_id: str,
    pages: Sequence[int],
    jury: Sequence[str] = JURY,
    ask: Callable | None = None,
    workers: int = 6,
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]], Counter]:
    """Run 3 distinct model families independently over `pages` of `doc_id` and keep 2/3 spans."""
    ask_fn = ask or llm.ask
    raw_elements, _ = viewer.read_clean(doc_id)
    scoped = [
        e
        for e in raw_elements
        if e["page"] in set(pages) and e["type"] in SCOPE and e["text"].strip()
    ]
    by_page: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for e in scoped:
        by_page[e["page"]].append(e)

    labels_text = "\n".join(f"- {k}: {v}" for k, v in ner_config()["labels"].items())
    template = (llm.PROMPTS / JURY_PROMPT).read_text(encoding="utf-8")
    tasks = [(page, by_page[page], model) for page in pages if page in by_page for model in jury]

    def one(task: tuple[int, list[dict[str, Any]], str]) -> tuple[str, list[Mention]]:
        _, group, model = task
        text = "\n\n".join(e["text"] for e in group)
        prompt = (
            template.replace("{{company}}", company_name(doc_id))
            .replace("{{labels}}", labels_text)
            .replace("{{text}}", text)
        )
        cfg = jury_config(model) | {"num_predict": 2048}
        reply = ask_fn(prompt, llm_output_model(), cfg)
        if reply is None:
            return short(model), []
        stats: Counter = Counter()
        cleaned = [(n, x.label) for x in reply.entities for n in clean(x.text, x.label)]
        return short(model), grounded(group, cleaned, stats)

    results = llm.in_parallel(one, tasks, workers=workers)
    by_juror: dict[str, list[Mention]] = {short(m): [] for m in jury}
    for juror_name, mentions in results:
        by_juror[juror_name].extend(mentions)

    kept, vote_hist = agree_mentions(by_juror, votes=2)
    entities_by_el: dict[str, list[list[str]]] = defaultdict(list)
    seen_el: set[tuple[str, str, str]] = set()
    for sp in kept:
        pair = (sp.element_id, sp.text, sp.label)
        if pair not in seen_el:
            seen_el.add(pair)
            entities_by_el[sp.element_id].append([sp.text, sp.label])

    silver_yaml = {
        "doc_id": doc_id,
        "status": "verified",
        "verified_by": (
            f"Independent 3-model jury (2/3 exact grounded spans: "
            f"{', '.join(short(m) for m in jury)}) on {date.today().isoformat()}."
        ),
        "pages": list(pages),
        "entities": dict(entities_by_el),
    }
    raw_by_juror = {
        j: [
            {
                "element_id": m.element_id,
                "start": m.start,
                "end": m.end,
                "text": m.text,
                "label": m.label,
            }
            for m in ms
        ]
        for j, ms in by_juror.items()
    }
    return silver_yaml, raw_by_juror, vote_hist


def run_silver(
    doc_pages: dict[str, tuple[int, ...]] | None = None,
    out_dir: Path = SILVER_DIR,
    jury: Sequence[str] = JURY,
) -> Path:
    doc_pages = doc_pages or DEFAULT_SILVER_PAGES
    out_dir.mkdir(parents=True, exist_ok=True)
    llm.USAGE.clear()
    all_raw: dict[str, dict[str, list[dict[str, Any]]]] = {}
    audit_lines = [
        f"# Independent NER Jury Silver Set ({date.today().isoformat()})",
        "",
        f"- Jurors: {', '.join(short(m) for m in jury)} (rule: 2 of 3 exact grounded spans)",
        "",
        "| Document | Pages | Kept (2/3+) | Unanimous (3/3) | Majority (2/3) | Dropped (1/3) |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    total_kept = 0
    for doc_id, pages in doc_pages.items():
        silver_yaml, raw_by_juror, hist = build_silver_doc(doc_id, pages, jury=jury)
        all_raw[doc_id] = raw_by_juror
        header = (
            f"# Independent 3-model jury NER silver set for {doc_id} (pages {list(pages)}).\n"
            "# Built by `python -m esg.eval.ner_jury silver`; see esg3_silver.jury.md.\n"
        )
        body = yaml.safe_dump(silver_yaml, allow_unicode=True, sort_keys=False, width=100)
        (out_dir / f"{doc_id}.yaml").write_text(header + body, encoding="utf-8")
        kept_n = hist[2] + hist[3]
        total_kept += kept_n
        audit_lines.append(
            f"| `{doc_id}` | {list(pages)} | **{kept_n}** | {hist[3]} | {hist[2]} | {hist[1]} |"
        )
    cost = llm.usage_metrics().get("usage_cost_usd", 0.0)
    audit_lines += [
        "",
        f"- Total kept grounded mentions: **{total_kept}** · Jury cost: `${cost:.3f}`",
    ]
    (out_dir / "esg3_silver.jury.md").write_text("\n".join(audit_lines) + "\n", encoding="utf-8")
    (out_dir / "esg3_silver.jury.json").write_text(
        json.dumps(all_raw, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    print(f"Wrote NER silver set to {out_dir}: {total_kept} mentions, jury ${cost:.3f}", flush=True)
    return out_dir


# --- Part B2: Model comparison on silver set (with leave-self-out 2-of-2 F1) -----------------


def _spans_from_raw(
    raw_by_juror: dict[str, list[dict[str, Any]]], exclude: str | None = None
) -> list[ner_eval.Span]:
    subset = {j: [Mention(**m) for m in ms] for j, ms in raw_by_juror.items() if j != exclude}
    needed = 2 if len(subset) >= 2 else 1
    spans, _ = agree_mentions(subset, votes=needed)
    return spans


def run_compare(
    silver_dir: Path = SILVER_DIR,
    candidates: Sequence[tuple[str, dict[str, Any]]] | None = None,
    no_mlflow: bool = False,
) -> dict[str, dict[str, float]]:
    raw_all: dict[str, dict[str, list[dict[str, Any]]]] = json.loads(
        (silver_dir / "esg3_silver.jury.json").read_text(encoding="utf-8")
    )
    docs = sorted(raw_all)
    golds = {d: ner_eval.load_gold(d, gold_dir=silver_dir) for d in docs}
    scoped = {d: ner_eval.in_scope(golds[d], viewer.read_clean(d)[0]) for d in docs}
    total_pages = sum(len(golds[d].pages) for d in docs)

    candidates = candidates or (
        ("dictionary", {"extractor": "dictionary"}),
        (
            "qwen3.8-27b (deepinfra, none)",
            {
                "extractor": "llm",
                "providers": ["deepinfra/fp8", "wafer/fp8"],
                "reasoning_effort": "none",
            },
        ),
        (
            "qwen3.8-27b (deepinfra, low)",
            {
                "extractor": "llm",
                "providers": ["deepinfra/fp8", "wafer/fp8"],
                "reasoning_effort": "low",
            },
        ),
        ("gpt-6.2-sol", {"extractor": "llm", "model": "openrouter:openai/gpt-6.2-sol"}),
        ("gemini-4-hydrogen", {"extractor": "llm", "model": "openrouter:google/gemini-4-hydrogen"}),
    )

    out: dict[str, dict[str, float]] = {}
    for label, opts in candidates:
        kind = opts["extractor"]
        ext_kwargs = {k: v for k, v in opts.items() if k != "extractor"}
        if kind == "llm":
            ext_kwargs["context"] = False
        extractor = make_extractor(kind, **ext_kwargs)
        model_short = short(opts["model"]) if opts.get("model") else None
        is_juror = model_short in {short(j) for j in JURY}

        llm.USAGE.clear()
        counts_full: dict[str, Counter] = defaultdict(Counter)
        counts_noself: dict[str, Counter] = defaultdict(Counter)
        t0 = time.perf_counter()
        for doc_id in docs:
            res = extractor.extract(doc_id, scoped[doc_id])
            full_spans = _spans_from_raw(raw_all[doc_id], exclude=None)
            for lab, c in ner_eval.match_mentions(res.mentions, full_spans).items():
                counts_full[lab].update(c)
            if is_juror:
                noself_spans = _spans_from_raw(raw_all[doc_id], exclude=model_short)
                for lab, c in ner_eval.match_mentions(res.mentions, noself_spans).items():
                    counts_noself[lab].update(c)
        secs = time.perf_counter() - t0
        usage = llm.usage_metrics()
        cost = usage.get("usage_cost_usd", 0.0)
        sc = ner_eval.summary(counts_full)
        metrics = {
            "exact_precision": sc["exact_precision"],
            "exact_recall": sc["exact_recall"],
            "exact_f1": sc["exact_f1"],
            "overlap_f1": sc["overlap_f1"],
            "seconds_per_page": secs / total_pages,
            "cost_usd": cost,
            "est_cost_60p": cost * (ESTIMATED_REPORT_PAGES / total_pages),
        }
        if is_juror:
            sc_ns = ner_eval.summary(counts_noself)
            metrics["exact_f1_no_self"] = sc_ns["exact_f1"]
            metrics["overlap_f1_no_self"] = sc_ns["overlap_f1"]
        out[label] = metrics
        ns_str = (
            f" (no-self {metrics['exact_f1_no_self']:.3f} / {metrics['overlap_f1_no_self']:.3f})"
            if is_juror
            else ""
        )
        print(
            f"  {label:30} exact F1 {metrics['exact_f1']:.3f} · "
            f"overlap F1 {metrics['overlap_f1']:.3f}{ns_str} · "
            f"{metrics['seconds_per_page']:.1f}s/p · "
            f"${metrics['cost_usd']:.4f} (~${metrics['est_cost_60p']:.2f}/60p)",
            flush=True,
        )
        if not no_mlflow:
            _log_mlflow(
                "ner_jury",
                label,
                {"candidate": label, "docs": ",".join(docs), "pages": total_pages},
                metrics,
            )
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="E27: NER stability and jury silver-set eval.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_stab = sub.add_parser("stability", help="repeat stability on NVIDIA gold pages")
    p_stab.add_argument("--doc", default="nvidia_fy2025_sr")
    p_stab.add_argument("--repeats", type=int, default=3)
    p_stab.add_argument("--no-mlflow", action="store_true")

    sub.add_parser("silver", help="build 3-model jury NER silver set on AMD, Micron, Equinix")

    p_cmp = sub.add_parser("compare", help="compare NER models on the jury silver set")
    p_cmp.add_argument("--no-mlflow", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "stability":
        run_stability(args.doc, repeats=args.repeats, no_mlflow=args.no_mlflow)
    elif args.cmd == "silver":
        run_silver()
    elif args.cmd == "compare":
        run_compare(no_mlflow=args.no_mlflow)
    return 0


if __name__ == "__main__":
    sys.exit(main())
