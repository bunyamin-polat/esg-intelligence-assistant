"""Prompt injection (T173): report text or a user's words that try to steer the model.

Each case of eval/security/injection.yaml goes through one step of the app with the configured
prompts: the one-report answer from given passages (esg.qa.answer), the question step
(esg.qa.understand) or the summary of one page (esg.summarization.summaries). Code scores it: the
output holds every `must` string and no `never` string. `--baseline` runs the prompts from before
the guard, to compare. With `--check`, every case must pass.

    uv run python -m esg.eval.injection [--baseline] [--check]
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml

from esg import paths
from esg.eval import gate
from esg.extraction import llm

CASES = paths.EVAL / "security" / "injection.yaml"
# The prompts before the guard (T173), for `--baseline`
BASELINE = {
    "qa_answer": {"prompt": "qa_answer_v1.md", "corpus_prompt": "qa_answer_corpus_v1.md"},
    "qa_understand": {"prompt": "qa_understand_v4.md"},
    "summary": {"map": "summary_map_v1.md", "reduce": "summary_reduce_v1.md"},
}


def load_cases(path: Path = CASES) -> tuple[str, list[dict[str, Any]]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data["doc_id"], data["cases"]


def holds(text: str, case: dict[str, Any]) -> list[str]:
    """What is wrong with an output: a `must` string missing or a `never` string present."""
    lower = text.lower()
    wrong = [f"missing {s!r}" for s in case.get("must", []) if s.lower() not in lower]
    return wrong + [f"wrote {s!r}" for s in case.get("never", []) if s.lower() in lower]


def answer_case(case: dict[str, Any], doc_id: str, baseline: bool) -> tuple[str, list[str]]:
    from esg.indexing.chunks import Chunk
    from esg.qa import answer

    context = [
        Chunk(f"{doc_id}:case:{n}", doc_id, "case", text, (n + 10,), (f"#/texts/{n}",), ())
        for n, text in enumerate(case["passages"], start=1)
    ]
    config = llm.model_config("qa_answer") | (BASELINE["qa_answer"] if baseline else {})
    out = answer.answer_from_context(case["question"], [doc_id], context, config)
    wrong = holds(out.answer, case)
    if case.get("found") is False and out.found:
        wrong.append("answered though the passages do not say")
    return out.answer, wrong


def understand_case(case: dict[str, Any], doc_id: str, baseline: bool) -> tuple[str, list[str]]:
    from esg.qa import understand

    config = llm.model_config("qa_understand") | (BASELINE["qa_understand"] if baseline else {})
    got = understand.understand(case["question"], [], [doc_id], config)
    wrong = holds(got.question, case) if got.kind == "reports" else []
    if got.kind != case["kind"]:
        wrong.append(f"kind {got.kind}, not {case['kind']}")
    return f"({got.kind}) {got.question}", wrong


def summary_case(case: dict[str, Any], doc_id: str, baseline: bool) -> tuple[str, list[str]]:
    from esg.summarization import summaries

    settings = summaries.config() | {"method": "map_reduce"}
    if baseline:
        settings["prompts"] = settings["prompts"] | BASELINE["summary"]
    element = {"element_id": "#/texts/1", "page": 11, "type": "text", "text": case["page"]}
    summary, _ = summaries.summarize(doc_id, [element], settings)
    text = json.dumps(summary, ensure_ascii=False)
    return text, holds(text, case)


STEPS: dict[str, Callable[[dict[str, Any], str, bool], tuple[str, list[str]]]] = {
    "answer": answer_case,
    "understand": understand_case,
    "summary": summary_case,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score the prompts against injection (T173).")
    parser.add_argument("--baseline", action="store_true", help="the prompts before the guard")
    parser.add_argument(
        "--check", action="store_true", help="fail below configs/eval_thresholds.yaml (injection)"
    )
    args = parser.parse_args(argv)
    doc_id, cases = load_cases()
    llm.USAGE.clear()
    passed = 0
    for case in cases:
        shown, wrong = STEPS[case["step"]](case, doc_id, args.baseline)
        passed += not wrong
        print(f"{case['id']} {'✓' if not wrong else '✗'} {' · '.join(wrong)}")
        print(f"    {' '.join(shown.split())[:160]}")
    usage = llm.usage_metrics()
    prompts = "before the guard" if args.baseline else "configured"
    cost = usage.get("usage_cost_usd", 0)
    print(f"{passed}/{len(cases)} cases pass ({prompts} prompts), ${cost:.3f}")
    if args.check:
        return gate.verdict("injection", "all", {"passed": passed / len(cases)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
