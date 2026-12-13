"""Experiment E22: follow-up questions written to stand on their own (esg.qa.followup).

For each case of eval/qa_followup.yaml the configured model writes the newest question out from
the conversation. A `standalone` case must come back unchanged (checked by code). A `follow_up`
case is judged by a jury of three model families (GPT, Gemini, Claude): right when two of three
agree that the written question asks what the asker meant, names what it refers to and adds
nothing. Logged to MLflow (experiment qa-followup).

    uv run python -m esg.eval.followup
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from esg import paths
from esg.eval.summary import JURY, jury_config, short
from esg.extraction import llm
from esg.qa import followup
from esg.qa.followup import Turn

CASES = paths.EVAL / "qa_followup.yaml"
EXPERIMENT = "qa-followup"
JUDGE_PROMPT = "followup_judge_v1.md"

Ask = Callable[[str, type[BaseModel], dict[str, Any]], Any]


class Verdict(BaseModel):
    verdict: Literal["right", "wrong"]
    reason: str


def load_cases(path: Path = CASES) -> list[dict[str, Any]]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]


def history_of(case: dict[str, Any]) -> list[Turn]:
    return [Turn(t["question"], t["answer"]) for t in case["history"]]


def same(a: str, b: str) -> bool:
    return " ".join(a.split()) == " ".join(b.split())


def judge(case: dict[str, Any], written: str, juror: str, ask: Ask) -> Verdict | None:
    text = (llm.PROMPTS / JUDGE_PROMPT).read_text(encoding="utf-8")
    fills = {
        "reports": followup.reports_text(case["scope"]),
        "history": followup.history_text(history_of(case)),
        "question": case["question"],
        "rewritten": written,
    }
    for key, value in fills.items():
        text = text.replace("{{" + key + "}}", value)
    return ask(text, Verdict, jury_config(juror))


def score(case: dict[str, Any], written: str, ask: Ask) -> tuple[bool, list[str]]:
    """Whether the written question is right, and each juror's verdict and reason."""
    if case["kind"] == "standalone":
        unchanged = same(written, case["question"])
        return unchanged, ["unchanged" if unchanged else "changed"]
    notes, right = [], 0
    for juror in JURY:
        verdict = judge(case, written, juror, ask)
        if verdict is None:
            notes.append(f"{short(juror)}: no verdict")
            continue
        right += verdict.verdict == "right"
        notes.append(f"{short(juror)}: {verdict.verdict} ({verdict.reason})")
    return right >= 2, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score follow-up questions written out (E22).")
    parser.add_argument("--no-mlflow", action="store_true", help="print only, log no run")
    args = parser.parse_args(argv)
    cases = load_cases()
    llm.USAGE.clear()
    start = time.perf_counter()
    results: dict[str, list[bool]] = {"follow_up": [], "standalone": []}
    for case in cases:
        written = followup.standalone(case["question"], history_of(case), case["scope"])
        ok, notes = score(case, written, llm.ask)
        results[case["kind"]].append(ok)
        print(f"{case['id']} {'✓' if ok else '✗'} {case['question']!r} -> {written!r}")
        for note in notes:
            print(f"    {note}")
    seconds = time.perf_counter() - start
    usage = llm.usage_metrics()
    rates = {kind: sum(oks) / len(oks) for kind, oks in results.items() if oks}
    print(
        f"follow-ups right {sum(results['follow_up'])}/{len(results['follow_up'])},"
        f" standalone unchanged {sum(results['standalone'])}/{len(results['standalone'])},"
        f" {seconds:.0f} s, ${usage.get('usage_cost_usd', 0):.3f} (model and jury)"
    )
    if not args.no_mlflow:
        import mlflow  # imported here: only logged runs need it

        default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
        mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
        mlflow.set_experiment(EXPERIMENT)
        config = llm.model_config("qa_followup")
        with mlflow.start_run(run_name=config["prompt"]):
            mlflow.log_params({f"model_{k}": v for k, v in config.items()} | {"cases": len(cases)})
            mlflow.log_metrics({f"{kind}_right": rate for kind, rate in rates.items()} | usage)
    return 0


if __name__ == "__main__":
    sys.exit(main())
