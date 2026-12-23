"""Experiments E22 and E23: every question understood before it is answered (esg.qa.understand).

For each case of eval/qa_understand.yaml the configured model reads the newest question:

- follow_up, vague, everyday, long: written as the reports can answer it; judged by a jury of
  three model families (GPT, Gemini, Claude), right when two of three agree that it asks what
  the asker meant, in the reports' terms, names what it refers to and adds nothing;
- standalone: already clear; must come back word for word, as a question about the reports;
- off_topic: must be found off topic.

The last two are checked by code. Logged to MLflow (experiment qa-understand).

    uv run python -m esg.eval.understand
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from esg import paths
from esg.eval import gate
from esg.eval.summary import JURY, jury_config, short
from esg.extraction import llm
from esg.qa import understand
from esg.qa.understand import Turn, Understood

CASES = paths.EVAL / "qa_understand.yaml"
EXPERIMENT = "qa-understand"
JUDGE_PROMPT = "understand_judge_v1.md"
BY_CODE = ("standalone", "off_topic")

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
        "reports": understand.reports_text(case["scope"]),
        "history": understand.history_text(history_of(case)),
        "question": " ".join(case["question"].split()),
        "rewritten": written,
    }
    for key, value in fills.items():
        text = text.replace("{{" + key + "}}", value)
    return ask(text, Verdict, jury_config(juror))


def score(case: dict[str, Any], got: Understood, ask: Ask) -> tuple[bool, list[str]]:
    """Whether the question was understood right, and why."""
    if case["kind"] == "off_topic":
        return got.kind == "off_topic", [got.kind]
    if got.kind == "off_topic":
        return False, ["found off topic, but it is about the reports"]
    if case["kind"] == "standalone":
        unchanged = same(got.question, case["question"])
        return unchanged, ["unchanged" if unchanged else "changed"]
    notes, right = [], 0
    for juror in JURY:
        verdict = judge(case, got.question, juror, ask)
        if verdict is None:
            notes.append(f"{short(juror)}: no verdict")
            continue
        right += verdict.verdict == "right"
        notes.append(f"{short(juror)}: {verdict.verdict} ({verdict.reason})")
    return right >= 2, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score questions as they are understood (E23).")
    parser.add_argument("--prompt", help="a prompt file in prompts/ (default: configs)")
    parser.add_argument("--no-mlflow", action="store_true", help="print only, log no run")
    parser.add_argument(
        "--code-only", action="store_true",
        help="only the cases code checks (standalone, off topic): no jury, a few cents",
    )  # fmt: skip
    parser.add_argument(
        "--check", action="store_true", help="fail below configs/eval_thresholds.yaml (understand)"
    )
    args = parser.parse_args(argv)
    config = llm.model_config("qa_understand") | ({"prompt": args.prompt} if args.prompt else {})
    cases = [c for c in load_cases() if not args.code_only or c["kind"] in BY_CODE]
    llm.USAGE.clear()
    start = time.perf_counter()
    results: dict[str, list[bool]] = defaultdict(list)
    for case in cases:
        got = understand.understand(case["question"], history_of(case), case["scope"], config)
        ok, notes = score(case, got, llm.ask)
        results[case["kind"]].append(ok)
        shown = "(off topic)" if got.kind == "off_topic" else repr(got.question)
        asked = " ".join(case["question"].split())
        print(f"{case['id']} {'✓' if ok else '✗'} {asked!r} -> {shown}")
        for note in notes:
            print(f"    {note}")
    seconds = time.perf_counter() - start
    usage = llm.usage_metrics()
    print(" · ".join(f"{kind} {sum(oks)}/{len(oks)}" for kind, oks in results.items()))
    print(f"{seconds:.0f} s, ${usage.get('usage_cost_usd', 0):.3f} (model and jury)")
    if not args.no_mlflow:
        import mlflow  # imported here: only logged runs need it

        default = f"sqlite:///{paths.ROOT / 'mlflow.db'}"
        mlflow.set_tracking_uri(os.environ.get("MLFLOW_TRACKING_URI", default))
        mlflow.set_experiment(EXPERIMENT)
        with mlflow.start_run(run_name=config["prompt"]):
            mlflow.log_params({f"model_{k}": v for k, v in config.items()} | {"cases": len(cases)})
            rates = {f"{kind}_right": sum(oks) / len(oks) for kind, oks in results.items()}
            mlflow.log_metrics(rates | usage)
    if args.check:
        rates = {f"{kind}_right": sum(oks) / len(oks) for kind, oks in results.items()}
        return gate.verdict("understand", "code" if args.code_only else "all", rates)
    return 0


if __name__ == "__main__":
    sys.exit(main())
