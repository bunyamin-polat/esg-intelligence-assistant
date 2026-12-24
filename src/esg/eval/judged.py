"""Answers and summary bullets a jury of three model families judged, kept in eval/judged/ so the
app can show them without the MLflow store (T180).

    uv run python -m esg.eval.judged   # write eval/judged/ from the MLflow store

answers.json holds every answer the answer-quality runs (E19, MLflow experiment qa_quality) had
judged: the question, the reference answer of its set, the answer, and each juror's verdict on
each claim of the answer with its reason. summary.json holds every summary bullet the summary
runs (E11, E31, MLflow experiment summary) had judged, with each juror's verdict. Both are a
record of those runs, made with the prompts of their day: the app answers with later prompt
versions. Without the MLflow store (a fresh clone) the command leaves the files as they are.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from esg import paths
from esg.eval.registry import store_path

OUT = paths.EVAL / "judged"
ANSWERS = "qa_quality"
SUMMARY = "summary"
# the reference set of each answer run's `dataset`
SETS = {
    "pilot": paths.EVAL / "qa" / "nvidia_fy2025_sr.yaml",
    "esg5": paths.EVAL / "qa_corpus" / "esg5.yaml",
}
ANSWER_METRICS = ("correctness", "false_abstention", "answer_faithful", "claim_faithfulness",
                  "answer_relevancy", "unanimous_faith")  # fmt: skip
SUMMARY_METRICS = ("bullets", "support", "at_least_partly", "targets_f1")


@dataclass
class Run:
    id: str
    name: str
    started: int  # ms since the epoch
    artifacts: Path | None  # None when the store keeps them elsewhere than on this disk
    params: dict[str, str]
    metrics: dict[str, float]

    @property
    def day(self) -> str:
        return datetime.fromtimestamp(self.started / 1000, UTC).date().isoformat()

    def artifact(self, name: str) -> Any | None:
        """The run's JSON artifact `name`; None when it was not logged or is not on this disk."""
        path = self.artifacts / name if self.artifacts else None
        if path is None or not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


def local(uri: str, root: Path = paths.ROOT) -> Path | None:
    if uri.startswith("file://"):
        return Path(uri.removeprefix("file://"))
    if "://" in uri or uri.startswith("mlflow-artifacts:"):
        return None
    return root / uri


def runs(con: sqlite3.Connection, experiment: str) -> list[Run]:
    """The experiment's active runs, oldest first."""
    rows = con.execute(
        "select r.run_uuid, r.name, r.start_time, r.artifact_uri from runs r join experiments e"
        " on e.experiment_id = r.experiment_id where e.name = ? and r.lifecycle_stage = 'active'"
        " order by r.start_time",
        (experiment,),
    ).fetchall()

    def pairs(table: str, run: str) -> list[tuple[str, Any]]:
        return con.execute(f"select key, value from {table} where run_uuid = ?", (run,)).fetchall()

    found = []
    for run, name, started, uri in rows:
        params, metrics = dict(pairs("params", run)), dict(pairs("latest_metrics", run))
        found.append(Run(run, name, started, local(uri), params, metrics))
    return found


def words(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def references(sets: dict[str, Path] = SETS) -> dict[tuple[str, str], tuple[str, str]]:
    """(set, question id) -> (question, reference answer), for every set on disk."""
    found = {}
    for name, path in sets.items():
        if not path.exists():
            continue
        for q in yaml.safe_load(path.read_text(encoding="utf-8"))["questions"]:
            found[(name, q["id"])] = (words(q["question"]), words(str(q.get("answer", ""))))
    return found


def jurors(verdicts: Any) -> dict[str, dict[str, Any]]:
    """Each juror's verdict, leaving out a juror whose call failed."""
    return {j: v for j, v in (verdicts or {}).items() if isinstance(v, dict)}


def answer_runs(con: sqlite3.Connection, sets: dict[str, Path] = SETS) -> dict[str, Any]:
    refs = references(sets)
    kept, answers, skipped, unmatched = [], [], [], 0
    for run in runs(con, ANSWERS):
        logged = run.artifact("quality.json")
        if logged is None:
            skipped.append(run.name)
            continue
        p = run.params
        kept.append({
            "id": run.id[:8], "name": run.name, "day": run.day, "set": p.get("dataset"),
            "system": p.get("system"), "model": p.get("model"),
            "prompts": [x for x in p.get("prompt", "").split(",") if x],
            "self_juror": None if p.get("self_juror", "none") == "none" else p["self_juror"],
            "metrics": {m: run.metrics[m] for m in ANSWER_METRICS if m in run.metrics},
        })  # fmt: skip
        for q in logged["questions"]:
            question, reference = refs.get((p.get("dataset", ""), q["id"]), ("", ""))
            same = question == words(q["question"])  # the set may have changed since the run
            unmatched += not same
            answers.append({
                "run": run.id[:8], "id": q["id"], "type": q.get("type"),
                "question": q["question"], "reference": reference if same else None,
                "answer": q.get("answer", ""), "found": q.get("found"),
                "correctness": q.get("correctness"),
                "faithfulness": q.get("faithfulness_verdict"),
                "relevancy": q.get("relevancy_verdict"),
                "jurors": {
                    j: {"faithfulness": v.get("faithfulness"), "relevancy": v.get("relevancy"),
                        "problem": v.get("problem", ""), "claims": v.get("claims", [])}
                    for j, v in jurors(q.get("verdicts")).items()
                },
            })  # fmt: skip
    return {"runs": kept, "answers": answers, "skipped": skipped, "unmatched": unmatched}


def summary_runs(con: sqlite3.Connection) -> dict[str, Any]:
    from esg.eval.summary import majority

    kept, bullets, skipped = [], [], []
    for run in runs(con, SUMMARY):
        logged = run.artifact("verdicts.json")
        if logged is None:  # a run whose bullets were not judged
            continue
        p = run.params
        kept.append({
            "id": run.id[:8], "name": run.name, "day": run.day, "doc_id": p.get("doc_id"),
            "method": p.get("method"), "model": p.get("model"),
            "prompts": [x for x in p.get("prompts", "").split(",") if x],
            "metrics": {m: run.metrics[m] for m in SUMMARY_METRICS if m in run.metrics},
        })  # fmt: skip
        for b in logged["bullets"]:
            said = jurors(b.get("verdicts"))
            bullets.append({
                "run": run.id[:8], "topic": b.get("topic"), "kind": b.get("kind"),
                "text": b.get("text", ""), "pages": b.get("pages", []),
                "verdict": majority(said) if said else None,
                "jurors": {j: {"verdict": v.get("verdict"), "problem": v.get("problem", "")}
                           for j, v in said.items()},
            })  # fmt: skip
    return {"runs": kept, "bullets": bullets, "skipped": skipped}


def write(found: dict[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {k: v for k, v in found.items() if k not in ("skipped", "unmatched")}
    path.write_text(json.dumps(body, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def load(directory: Path = OUT) -> dict[str, Any]:
    """The recorded judgements; empty lists for a file that is missing or unreadable."""

    def read(name: str, keys: tuple[str, str]) -> dict[str, Any]:
        try:
            found = json.loads((directory / name).read_text(encoding="utf-8"))
            return {k: list(found[k]) for k in keys}
        except (OSError, ValueError, KeyError, TypeError):
            return {k: [] for k in keys}

    return {"answers": read("answers.json", ("runs", "answers")),
            "summary": read("summary.json", ("runs", "bullets"))}  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--store", type=Path, default=None, help="the MLflow store (mlflow.db)")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    db = args.store or store_path()
    if not db.exists():
        print(f"no MLflow store at {db}: {args.out} is left as it is")
        return 0
    with closing(sqlite3.connect(db)) as con:
        answers = answer_runs(con)
        summary = summary_runs(con)
    write(answers, args.out / "answers.json")
    write(summary, args.out / "summary.json")
    print(
        f"{len(answers['answers'])} answers of {len(answers['runs'])} runs "
        f"({answers['unmatched']} without a matching reference), "
        f"{len(summary['bullets'])} bullets of {len(summary['runs'])} runs -> {args.out}"
    )
    for name in answers["skipped"] + summary["skipped"]:
        print(f"  skipped {name}: its artifact is not on this disk", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
