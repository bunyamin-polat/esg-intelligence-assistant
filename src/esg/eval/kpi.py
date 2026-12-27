"""Score a KPI extraction method against a gold file in eval/kpi/ (experiments E1-E4).

Run with `make eval-kpi` (the dev gold files, the rules baseline) or, for one method and report,
`uv run python -m esg.eval.kpi --method rules --docs nvidia_fy2025_sr`.

A fact is a metric, a fiscal year and a value in the metric's standard unit. A predicted fact is
correct when the gold set has that metric and year with the same value; the same fact found in
two tables counts once.

- precision: correct facts / predicted facts; recall: gold facts found / gold facts
- errors: wrong_value (metric and year in gold, other value), no_unit (no unit found, so no
  standard value), extra (metric and year not in gold), missing (gold fact not found)
- ungrounded: predicted values that the cited cell does not hold; zero for the rules by
  construction, the measure that matters once an LLM writes values. A share code computed from
  numbers of employees (`computed_share`) is not one: its cell holds the number of women
- out_of_scope: predictions on pages a gold file does not cover (its `pages`), not scored;
  methods only see the tables on those pages anyway, so an LLM is not asked in vain
- variant: values on a company-specific boundary (Alphabet's "Ambition-based"), not scored
- gold facts of metrics the schema no longer has (Scope 3 categories, intensities, data-centre
  metrics, D102; water, waste and the board, D152) are not scored, so the gold files stay as
  they were checked
- flagged_errors / flagged_correct: how many wrong and how many correct facts the plausibility
  checks (`esg.extraction.checks`) flag, to see whether the flags point at the errors

Every run is logged to MLflow (experiment `kpi-extraction`) with a fact-by-fact comparison.
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

import yaml

from esg import llm, paths, viewer
from esg.eval import gate, runs
from esg.extraction import checks, mapper, rules
from esg.extraction.records import Observation
from esg.extraction.schema import Schema, load_schema
from esg.extraction.values import parse_value
from esg.ingestion.manifest import load_reports

GOLD_DIR = paths.EVAL / "kpi"
# environment: the tables of emissions and energy (E1-E24); social: the tables of the social
# metrics (E33), whose pages the first set does not cover
SETS = {"environment": GOLD_DIR, "social": paths.EVAL / "kpi_social"}
EXPERIMENT = "kpi-extraction"
Method = Callable[..., list[Observation]]  # (doc_id, elements, schema, stats, pages)
METHODS: dict[str, Method] = {
    rules.METHOD: rules.extract,
    mapper.MAPPER: partial(mapper.extract, mapper.MAPPER),
}


# Metrics the schema had until D102 kept it to ten core metrics and D152 to seven KPIs. Gold files
# still hold them as they were checked; they are not scored. Any other key a gold file names is an
# error.
FORMER_METRICS = frozenset(
    {
        "ghg_intensity_revenue", "carbon_removal_contracted", "cfe_share", "pue",
        "energy_intensity_revenue", "water_discharge", "wue", "recycled_content_share",
        *(f"scope3_cat{n}" for n in range(1, 16)),
        "water_withdrawal", "water_consumption", "waste_generated", "waste_diversion_rate",
        "women_board_share",
    }
)  # fmt: skip


def of_set(metric: str, name: str, schema: Schema) -> bool:
    """Whether a gold set lists a metric's values: a page can hold metrics of both sets."""
    return (schema.metrics[metric].topic == "social") == (name == "social")


def is_former_metric(metric: str) -> bool:
    return metric in FORMER_METRICS


@dataclass(frozen=True)
class Gold:
    doc_id: str
    status: str
    facts: dict[tuple[str, int], float]  # (metric, fiscal year) -> value in the standard unit
    labels: dict[tuple[str, int], tuple[int, str]]  # -> page and row label, for the report
    pages: frozenset[int] | None = None  # pages the gold set covers; None: the whole report


def gold_docs(
    split: str, gold_dir: Path = GOLD_DIR, corpus: Collection[str] | None = None
) -> list[str]:
    """Gold files of a split: "dev" sets the methods are developed on, "test" sets held out
    for the final measurement (a file without `split` is dev), or "all". With `corpus`, only
    the files of those reports: Alphabet's set stays as checked but left the corpus (D99)."""
    docs = []
    for path in sorted(gold_dir.glob("*.yaml")):
        if corpus is not None and path.stem not in corpus:
            continue
        file_split = yaml.safe_load(path.read_text(encoding="utf-8")).get("split", "dev")
        if split in ("all", file_split):
            docs.append(path.stem)
    return docs


def load_gold(doc_id: str, schema: Schema, gold_dir: Path = GOLD_DIR) -> Gold:
    raw = yaml.safe_load((gold_dir / f"{doc_id}.yaml").read_text(encoding="utf-8"))
    facts, labels = {}, {}
    for obs in raw["observations"]:
        if is_former_metric(obs["metric"]):
            continue
        key = (obs["metric"], obs["fiscal_year"])
        facts[key] = schema.to_standard(obs["value"], obs["unit"], obs["metric"])
        labels[key] = (obs["page"], obs["label"])
    pages = frozenset(raw["pages"]) if raw.get("pages") else None
    return Gold(doc_id, raw["status"], facts, labels, pages)


@dataclass
class Score:
    n_gold: int
    correct: int = 0
    wrong_value: int = 0
    no_unit: int = 0
    extra: int = 0
    missing: int = 0
    ungrounded: int = 0
    out_of_scope: int = 0  # predictions on pages the gold set does not cover, not scored
    variant: int = 0  # values on a company-specific boundary, not compared (D49)
    flagged_errors: int = 0  # wrong, unit-less or extra facts the checks flag
    flagged_correct: int = 0  # correct facts the checks flag (false alarms)
    rows: list[dict[str, Any]] = field(default_factory=list)

    @property
    def n_predicted(self) -> int:
        return self.correct + self.wrong_value + self.no_unit + self.extra

    @property
    def precision(self) -> float:
        return self.correct / self.n_predicted if self.n_predicted else 0.0

    @property
    def recall(self) -> float:
        return (self.n_gold - self.missing) / self.n_gold if self.n_gold else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if p + r else 0.0

    def metrics(self) -> dict[str, float]:
        names = ["precision", "recall", "f1", "n_gold", "n_predicted", "correct", "wrong_value"]
        names += ["no_unit", "extra", "missing", "ungrounded", "out_of_scope", "variant"]
        names += ["flagged_errors", "flagged_correct"]
        return {name: float(getattr(self, name)) for name in names}


def same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-9)


def score(predicted: list[Observation], gold: Gold) -> Score:
    result = Score(n_gold=len(gold.facts))
    facts: dict[tuple[str, int, float | None], Observation] = {}
    for obs in predicted:
        if gold.pages is not None and obs.page not in gold.pages:
            result.out_of_scope += 1
            continue
        if obs.boundary != "ghg_protocol":
            result.variant += 1
            continue
        facts.setdefault((obs.metric, obs.fiscal_year, obs.value_std), obs)
    found: set[tuple[str, int]] = set()
    for (metric, year, value), obs in facts.items():
        key = (metric, year)
        if value is None:
            status = "no_unit"
        elif key not in gold.facts:
            status = "extra"
        elif same(value, gold.facts[key]):
            status = "correct"
            found.add(key)
        else:
            status = "wrong_value"
        setattr(result, status, getattr(result, status) + 1)
        if obs.flags and status == "correct":
            result.flagged_correct += 1
        elif obs.flags:
            result.flagged_errors += 1
        cell = parse_value(obs.cell_text)
        computed = checks.COMPUTED in obs.flags  # its cell holds one of the numbers behind it
        if not computed and (cell is None or not same(cell.value, obs.value)):
            result.ungrounded += 1
        result.rows.append(
            {
                "status": status,
                "metric": metric,
                "fiscal_year": year,
                "predicted": value,
                "gold": gold.facts.get(key),
                "page": obs.page,
                "label": obs.label,
                "cell_text": obs.cell_text,
                "flags": list(obs.flags),
            }
        )
    for key in sorted(set(gold.facts) - found):
        result.missing += 1
        page, label = gold.labels[key]
        result.rows.append(
            {
                "status": "missing",
                "metric": key[0],
                "fiscal_year": key[1],
                "predicted": None,
                "gold": gold.facts[key],
                "page": page,
                "label": label,
                "cell_text": None,
            }
        )
    return result


def log_to_mlflow(
    result: Score,
    method: str,
    gold: Gold,
    schema: Schema,
    seconds: float,
    stats: Counter,
    params: dict[str, Any],
) -> str:
    about = {
        "method": method,
        "doc_id": gold.doc_id,
        "gold_status": gold.status,
        "schema_version": schema.version,
    }
    metrics = result.metrics() | {"seconds": seconds} | dict(stats) | llm.usage_metrics()
    name = f"{method} · {gold.doc_id}"
    files = {"comparison.json": {"rows": result.rows}}
    return runs.log(EXPERIMENT, name, about | params, metrics, files)


def method_options(
    method: str,
    prompt: str | None,
    all_rows: bool,
    pdf_fallback: bool,
    model: str | None = None,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Keyword options of an LLM method: the model, the prompt file, the one-row rule, the PDF
    fallback, and role settings that override configs/models.yaml (E21)."""
    if method != mapper.MAPPER:
        return {}
    config = llm.model_config()
    return {
        "model": model or config["model"],
        "prompt": mapper.prompt_file(method, config, prompt),
        "one_row": False if all_rows else config.get("one_row_per_metric", True),
        "pdf_fallback": pdf_fallback or config.get("pdf_fallback", False),
    } | ({"overrides": overrides} if overrides else {})


def method_params(method: str, options: dict[str, Any]) -> dict[str, Any]:
    """What MLflow records about a method: its options, and for an LLM the model settings."""
    if not options:
        return {}
    config = llm.model_config() | options.get("overrides", {})
    settings = {f"model_{k}": v for k, v in config.items() if k not in ("model", "prompts")}
    named = {k: v for k, v in options.items() if k != "overrides"}  # options name the model
    return named | settings


def stability(runs: list[list[set[tuple]]]) -> float:
    """How alike repeated runs are: per gold file, the values every run gave over the values
    any run gave, pooled over the files (1.0: every run gave the same values)."""
    if len(runs) < 2:
        return 1.0
    every = sum(len(set.intersection(*files)) for files in zip(*runs, strict=True))
    some = sum(len(set.union(*files)) for files in zip(*runs, strict=True))
    return every / some if some else 1.0


def values_of(observations: list[Any]) -> set[tuple]:
    return {(o.metric, o.fiscal_year, o.boundary, round(o.value, 6)) for o in observations}


def pooled(results: list[Score]) -> tuple[float, float, float]:
    """Precision, recall and F1 over several gold files, from their summed counts."""
    total = Score(n_gold=sum(r.n_gold for r in results))
    for name in ("correct", "wrong_value", "no_unit", "extra", "missing"):
        setattr(total, name, sum(getattr(r, name) for r in results))
    return total.precision, total.recall, total.f1


def gate_metrics(results: list[Score]) -> dict[str, float]:
    """What the gate checks over several gold files: pooled precision, recall and F1, and the
    values the cited cells do not hold (none may be)."""
    precision, recall, f1 = pooled(results)
    ungrounded = float(sum(r.ungrounded for r in results))
    return {"precision": precision, "recall": recall, "f1": f1, "ungrounded": ungrounded}


def report(result: Score, gold: Gold, method: str, seconds: float) -> str:
    lines = [
        f"{gold.doc_id} · {method} · gold {gold.status} · {seconds:.2f} s",
        f"  precision {result.precision:.3f} · recall {result.recall:.3f} · F1 {result.f1:.3f}",
        f"  gold {result.n_gold} · predicted {result.n_predicted} · correct {result.correct}"
        f" · wrong value {result.wrong_value} · no unit {result.no_unit}"
        f" · extra {result.extra} · missing {result.missing} · ungrounded {result.ungrounded}"
        f" · out of scope {result.out_of_scope} · variant {result.variant}",
        f"  checks: flagged errors {result.flagged_errors} of"
        f" {result.n_predicted - result.correct} · flagged correct {result.flagged_correct}",
    ]
    for row in result.rows:
        if row["status"] != "correct":
            lines.append(
                f"  {row['status']:<11} p.{row['page']} {row['metric']} {row['fiscal_year']}:"
                f" predicted {row['predicted']}, gold {row['gold']} ({row['label']!r})"
                + (f" flags {row['flags']}" if row.get("flags") else "")
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score a KPI extraction method.")
    parser.add_argument("--method", choices=sorted(METHODS), default=rules.METHOD)
    parser.add_argument("--docs", nargs="+", metavar="DOC_ID", help="default: the split's files")
    parser.add_argument(
        "--split", choices=["dev", "test", "all"], default="dev", help="gold files (default dev)"
    )
    parser.add_argument(
        "--set", choices=sorted(SETS), default="environment", help="which metrics' gold files"
    )
    parser.add_argument("--no-mlflow", action="store_true", help="print only, log no run")
    parser.add_argument("--prompt", help="LLM methods: a prompt file in prompts/ (experiment E2)")
    parser.add_argument(
        "--all-rows", action="store_true", help="LLM mapper: switch the one-row rule off"
    )
    parser.add_argument(
        "--pdf-fallback", action="store_true", help="LLM methods: rebuild tables from the PDF (E4)"
    )
    parser.add_argument(
        "--model",
        help="LLM methods: an Ollama model, or openrouter:<id> for an API model (E3, E12)",
    )
    parser.add_argument("--repeats", type=int, default=1, help="run N times (default 1)")
    parser.add_argument(
        "--providers", nargs="+", metavar="SLUG", help="API: only these providers, in order (E21)"
    )
    parser.add_argument(
        "--reasoning-effort", help="API: the reasoning effort, `none` to switch it off (E21)"
    )
    parser.add_argument("--votes", type=int, help="LLM mapper: ask each table N times (E21)")
    parser.add_argument(
        "--check", action="store_true", help="fail below configs/eval_thresholds.yaml (kpi)"
    )
    args = parser.parse_args(argv)
    overrides = {
        k: v
        for k, v in (
            ("providers", args.providers),
            ("reasoning_effort", args.reasoning_effort),
            ("votes", args.votes),
        )
        if v is not None
    }
    schema = load_schema()
    gold_dir = SETS[args.set]
    corpus = {r.doc_id for r in load_reports()}
    docs = args.docs or gold_docs(args.split, gold_dir, corpus)
    options = method_options(
        args.method, args.prompt, args.all_rows, args.pdf_fallback, args.model, overrides
    )
    params = method_params(args.method, options)
    golds, elements = {}, {}
    for doc_id in docs:
        golds[doc_id] = load_gold(doc_id, schema, gold_dir)
        elements[doc_id], _ = viewer.read_clean(doc_id)
        if not elements[doc_id]:
            print(f"{doc_id}: no clean output; run the pipeline first", file=sys.stderr)
            return 1
    f1s, repeated = [], []
    for repeat in range(args.repeats):
        results, given = [], []
        for doc_id in docs:
            gold = golds[doc_id]
            stats: Counter[str] = Counter()
            llm.USAGE.clear()
            start = time.perf_counter()
            predicted = METHODS[args.method](
                doc_id, elements[doc_id], schema, stats, gold.pages, **options
            )
            seconds = time.perf_counter() - start
            predicted = [o for o in predicted if of_set(o.metric, args.set, schema)]
            result = score(checks.check(predicted, schema), gold)
            results.append(result)
            given.append(values_of(predicted))
            print(report(result, gold, args.method, seconds))
            if stats:
                print(f"  {dict(stats)}")
            if not args.no_mlflow:
                run_params = params | {"repeat": repeat}
                run_id = log_to_mlflow(
                    result, args.method, gold, schema, seconds, stats, run_params
                )
                print(f"  MLflow run {run_id} (experiment {EXPERIMENT}, `make mlflow` to browse)")
        precision, recall, f1 = pooled(results)
        f1s.append(f1)
        repeated.append(given)
        print(
            f"run {repeat + 1}/{args.repeats} · all gold files:"
            f" P {precision:.3f} · R {recall:.3f} · F1 {f1:.3f}"
        )
    if args.check:  # the last run, each gold file above as its slice
        key = args.split if args.set == "environment" else args.set
        return gate.verdict("kpi", key, gate_metrics(results))
    if args.repeats > 1:
        mean = sum(f1s) / len(f1s)
        print(
            f"F1 over {args.repeats} runs:"
            f" mean {mean:.3f} · min {min(f1s):.3f} · max {max(f1s):.3f}"
            f" · values given by every run {stability(repeated):.3f}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
