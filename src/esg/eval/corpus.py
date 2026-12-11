"""Questions across reports (eval/qa_corpus/<name>.yaml), and how answers to them are scored
(`python -m esg.eval.corpus`).

A set names the reports it covers (`scope`); its questions compare companies, follow one
company across years, or add values up. Their answers come from the hand-checked KPI gold sets
(eval/kpi): code computes the changes, unit conversions and sums, so no model drafted them.
Evidence is written "doc_id page element_id".

An answer is scored on what a correct one must contain:
- key_facts: strings it must hold, such as the company that ranks first;
- changes: changes in %, each found in the answer within half a percentage point;
- amounts: values, each group found within 0.5 % in any of its forms: as the report writes it
  or in metric tons (15.37 MMT CO2e or 15,370,000 t), or a sum (15,469,052 or 15.47 million).

`cells` are the values as the reports write them; they tell the right table row from the others
when checking whether the evidence reached the model.

Correctness is the share of these found; an unanswerable question is right when the answer
abstains. Runs are logged to MLflow (experiment `qa_corpus`).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from esg import paths
from esg.eval.answers import CHANGE_TOLERANCE, TOLERANCE, numbers_in, supported
from esg.eval.qa import Origin
from esg.extraction import llm

CORPUS_DIR = paths.EVAL / "qa_corpus"
EXPERIMENT = "qa_corpus"
CorpusType = Literal["compare", "trend", "total", "unanswerable"]
COLUMNS = ("correctness", "false_abstention", "citation_recall", "numeric_faithfulness",
           "context_recall", "seconds")  # fmt: skip


class Place(BaseModel):
    model_config = ConfigDict(frozen=True)

    doc_id: str
    page: int
    element_id: str


class CorpusQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    type: CorpusType
    origin: Origin = "kpi_gold"
    question: str
    paraphrase: str | None = None
    answer: str | None
    key_facts: tuple[str, ...] = ()
    cells: tuple[str, ...] = ()  # the values as written, to recognise the evidence's table rows
    changes: tuple[float, ...] = ()  # in %, signed
    amounts: tuple[tuple[float, ...], ...] = ()  # each: the same value in its accepted forms
    evidence: tuple[tuple[Place, ...], ...]

    @field_validator("evidence", mode="before")
    @classmethod
    def read_places(cls, groups: list[list[str]]) -> list[list[Place]]:
        out = []
        for group in groups:
            places = []
            for text in group:
                doc_id, page, element_id = (str(text).split(" ") + ["", ""])[:3]
                if not page.isdigit() or not element_id.startswith("#/"):
                    raise ValueError(f"{text!r} is not 'doc_id page element_id'")
                places.append(Place(doc_id=doc_id, page=int(page), element_id=element_id))
            out.append(places)
        return out

    @model_validator(mode="after")
    def consistent(self) -> CorpusQuestion:
        checks = self.key_facts or self.changes or self.amounts
        if self.type == "unanswerable":
            if self.answer is not None or self.evidence or checks:
                raise ValueError(f"{self.id}: an unanswerable question has no answer or checks")
        elif self.answer is None or not self.evidence or not checks:
            raise ValueError(f"{self.id}: an answerable question needs an answer, evidence and"
                             " something to check")  # fmt: skip
        return self


class CorpusGold(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    scope: tuple[str, ...]
    status: Literal["draft", "verified"]
    questions: tuple[CorpusQuestion, ...]

    @model_validator(mode="after")
    def evidence_in_scope(self) -> CorpusGold:
        for q in self.questions:
            outside = {p.doc_id for g in q.evidence for p in g} - set(self.scope)
            if outside:
                raise ValueError(f"{q.id}: evidence outside the scope: {sorted(outside)}")
        return self


def load_corpus(name: str, corpus_dir: Path = CORPUS_DIR) -> CorpusGold:
    raw = yaml.safe_load((corpus_dir / f"{name}.yaml").read_text(encoding="utf-8"))
    return CorpusGold.model_validate(raw)


# --- Scoring ----------------------------------------------------------------------------------


def checks(q: CorpusQuestion, text: str) -> list[bool]:
    """Whether the answer holds each key fact, change and amount the question asks for."""
    lower = text.lower()
    stated = [float(n.replace(",", "")) for n in numbers_in(text)]
    found = [f.lower() in lower for f in q.key_facts]
    found += [any(abs(abs(x) - abs(c)) <= CHANGE_TOLERANCE for x in stated) for c in q.changes]
    found += [
        any(abs(x - a) <= TOLERANCE * abs(a) for a in group for x in stated) for group in q.amounts
    ]
    return found


def holds(chunk: Any, group: Sequence[Place], key_facts: Sequence[str]) -> bool:
    """Whether a chunk holds one place of an evidence group; a table row also needs a key fact."""
    if not any(p.doc_id == chunk.doc_id and p.element_id in chunk.element_ids for p in group):
        return False
    return chunk.row is None or not key_facts or any(f in chunk.text for f in key_facts)


def covered(chunks: Sequence[Any], q: CorpusQuestion) -> float:
    facts = q.cells or q.key_facts
    return sum(any(holds(c, g, facts) for c in chunks) for g in q.evidence) / len(q.evidence)


def score(q: CorpusQuestion, a: Any, chunks: Mapping[str, Any]) -> dict[str, Any]:
    """The metrics of one answer (esg.qa.answer.Answer or the graph's) to one question. The
    graph's answer also brings its own `sources` (chunks and the facts it read from SQLite)."""
    row: dict[str, Any] = {"seconds": float(a.seconds), "valid": a.valid, "found": a.found}
    chunks = {**chunks, **getattr(a, "sources", {})}
    if q.type == "unanswerable":
        row["correctness"] = 0.0 if a.found else 1.0
        return row
    row["false_abstention"] = 0.0 if a.found else 1.0
    row["context_recall"] = covered([chunks[i] for i in a.context if i in chunks], q)
    row["citation_recall"] = covered([chunks[i] for i in a.citations if i in chunks], q)
    found = checks(q, a.answer) if a.found else []
    row["correctness"] = sum(found) / len(found) if found else 0.0
    numbers = numbers_in(a.answer)
    if numbers:
        row["numeric_faithfulness"] = sum(supported(n, a.context_text) for n in numbers) / len(
            numbers
        )
    return row


def aggregate(rows: Sequence[dict[str, Any]]) -> dict[str, float]:
    means = {}
    for column in COLUMNS:
        values = [r[column] for r in rows if column in r]
        if values:
            means[column] = sum(values) / len(values)
    return means


Ask = Callable[[str], Any]


def run(gold: CorpusGold, ask: Ask, chunks: Mapping[str, Any], wording: str) -> list[dict]:
    """One row per question: the answer and its metrics. Questions without a paraphrase are
    asked as written in both wordings."""
    rows = []
    for q in gold.questions:
        text = q.paraphrase if wording == "paraphrase" and q.paraphrase else q.question
        a = ask(text)
        row = {"id": q.id, "type": q.type, "question": text, "answer": a.answer,
               "citations": list(a.citations), "route": getattr(a, "route", None),
               "verified": getattr(a, "verified", None)} | score(q, a, chunks)  # fmt: skip
        print(f"  {q.id} {q.type:12} correct {row['correctness']:.2f} · {a.seconds:5.1f} s",
              flush=True)  # fmt: skip
        rows.append(row)
    return rows


def log_to_mlflow(params: dict[str, Any], metrics: dict[str, float], rows: list[dict]) -> None:
    import mlflow  # slow to import; only needed when a run is logged

    default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
    mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
    mlflow.set_experiment(EXPERIMENT)
    with mlflow.start_run(run_name=f"{params['system']} · {params['set']} · {params['wording']}"):
        mlflow.log_params(params | {"package_version": version("esg-intelligence-assistant")})
        mlflow.log_metrics(metrics)
        mlflow.log_dict({"questions": rows}, "answers.json")


SYSTEMS = ("chain", "graph")


def system(name: str, scope: Sequence[str], chunks: Sequence[Any], retriever: Any):
    """The question answerer to score, its settings and its prompts: the Phase 4 chain
    (esg.qa.answer) or the query graph (esg.qa.graph)."""
    from functools import partial

    if name == "graph":
        from esg.qa import graph

        settings = graph.config()
        ask = partial(graph.answer_question, doc_ids=list(scope), chunks=chunks,
                      retriever=retriever, settings=settings)  # fmt: skip
        return ask, settings, f"{settings['router_prompt']},{settings['prompt']}"
    from esg.qa.answer import answer_question

    settings = llm.model_config("qa_answer")
    ask = partial(answer_question, doc_id=list(scope), chunks=chunks, retriever=retriever,
                  config=settings)  # fmt: skip
    return ask, settings, settings["corpus_prompt"]


def main(argv: list[str] | None = None) -> int:
    from esg.indexing.index import load_chunks, load_retriever

    parser = argparse.ArgumentParser(description="Score answers to questions across reports.")
    parser.add_argument("--set", default="fy2025", help="a file in eval/qa_corpus/")
    parser.add_argument("--system", nargs="+", choices=SYSTEMS, default=list(SYSTEMS))
    parser.add_argument(
        "--wording", nargs="+", choices=["question", "paraphrase"], default=["question"]
    )
    parser.add_argument("--runs", type=int, default=1, help="repeats (API runs vary)")
    parser.add_argument("--trace", action="store_true", help="trace each run in MLflow")
    parser.add_argument("--no-mlflow", action="store_true", help="print only, log no run")
    parser.add_argument(
        "--check", action="store_true", help="fail below configs/eval_thresholds.yaml (qa_corpus)"
    )
    args = parser.parse_args(argv)
    from esg.eval.gate import failures, limits

    problems: list[str] = []
    gold = load_corpus(args.set)
    chunks = load_chunks(gold.scope)
    missing = sorted(set(gold.scope) - {c.doc_id for c in chunks})
    if missing:
        print(f"not indexed: {', '.join(missing)}; run `make pipeline` first", file=sys.stderr)
        return 1
    retriever = load_retriever(gold.scope)
    if args.trace:
        import mlflow

        mlflow.set_tracking_uri(
            os.environ.get("MLFLOW_TRACKING_URI", f"sqlite:///{paths.ROOT / 'mlflow.db'}")
        )
        mlflow.set_experiment(EXPERIMENT)
        mlflow.langchain.autolog()  # each graph run and its model calls become a trace
    by_id = {c.chunk_id: c for c in chunks}
    for name in args.system:
        ask, settings, prompts = system(name, gold.scope, chunks, retriever)
        for wording in args.wording:
            for i in range(args.runs):
                print(f"{gold.name} · {name} · {wording} · run {i + 1}")
                llm.USAGE.clear()
                rows = run(gold, lambda text, ask=ask: ask(text), by_id, wording)
                means = aggregate(rows)
                print("  " + " · ".join(f"{k} {v:.3f}" for k, v in means.items()), flush=True)
                if args.check:
                    problems += failures(means, limits("qa_corpus", wording))
                if not args.no_mlflow:
                    params = {"system": name, "set": gold.name, "wording": wording,
                              "scope": ",".join(gold.scope), "model": settings["model"],
                              "prompt": prompts, "n_questions": len(rows),
                              "run": i + 1}  # fmt: skip
                    log_to_mlflow(params, means | llm.usage_metrics(), rows)
    if problems:
        print("quality gate failed: " + "; ".join(problems), file=sys.stderr)
        return 1
    if args.check:
        print("quality gate passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
