"""ESG profile (Phase 5, experiment E9): a report's key entities, found by asking it fixed
questions (configs/profile.yaml) instead of reading every page as in E7 and E8.

For each question:
1. the hybrid retriever ranks the report's chunks and the best ones within `budget_words` are
   given to the model, as for a QA answer (esg.qa.answer.build_context);
2. the LLM lists the entities in them that answer the question, with the labels the question
   allows (prompts/profile_v1.md, a JSON schema);
3. code cleans each name (esg.ner.names) and keeps it only where it occurs in the elements of
   the passages, as written.

Then, for the whole report:
4. a name that questions gave different labels keeps one: the label most questions gave, and on
   a tie the label of the question listed first;
5. every whole-word occurrence of a kept name in the report's headings, paragraphs, lists,
   captions and footnotes (and in the passages read) is a mention, so the entity table lists
   every page that names it.

The model reads about a dozen short contexts per report instead of every page, so a report takes
minutes. What a question's passages do not hold is not found: the profile lists what a report
says about its standards, certifications, initiatives, partners and people, not every name in it.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Callable, Sequence
from functools import cache
from typing import Any, Literal

import yaml
from pydantic import BaseModel, create_model

from esg import paths
from esg.indexing.chunks import Chunk
from esg.ner.extractors import SCOPE, Result, company_name, grounded
from esg.ner.extractors import config as ner_config
from esg.ner.names import clean

CONFIG = paths.ROOT / "configs" / "profile.yaml"


@cache
def config() -> dict[str, Any]:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


@cache
def output_model(labels: tuple[str, ...]) -> type[BaseModel]:
    entity = create_model("Entity", text=(str, ...), label=(Literal[labels], ...))  # type: ignore[valid-type]
    return create_model("ProfileAnswer", entities=(list[entity], ...))


class ProfileExtractor:
    name = "profile"

    def __init__(self, ask: Callable[[str, type[BaseModel], dict], BaseModel | None] | None = None):
        if ask is None:
            from esg.extraction.llm import ask
        self.ask = ask
        settings = config()
        self.prompt_file = settings["prompt"]
        self.prompt = (paths.ROOT / "prompts" / self.prompt_file).read_text(encoding="utf-8")
        self.questions = settings["questions"]
        self.budget = settings["budget_words"]
        self.run_config = {
            "model": settings["model"]["name"],
            "temperature": 0,
            "seed": 42,
            "reasoning": False,
            "num_ctx": settings["model"]["num_ctx"],
            "num_predict": settings["model"]["num_predict"],
        }

    def build_prompt(self, doc_id: str, question: dict, passages_text: str) -> str:
        descriptions = ner_config()["labels"]
        labels = "\n".join(f"- {label}: {descriptions[label]}" for label in question["labels"])
        fills = {
            "company": company_name(doc_id),
            "question": " ".join(question["text"].split()),
            "labels": labels,
            "passages": passages_text,
        }
        prompt = self.prompt
        for key, value in fills.items():
            prompt = prompt.replace("{{" + key + "}}", value)
        return prompt

    def extract(
        self, doc_id: str, chunks: Sequence[Chunk], retriever: Any, elements: Sequence[dict]
    ) -> Result:
        """The mentions of the entities that answer the questions, anywhere in the report.
        `found_by` names, for each (label, name), the questions that found it; `seconds` the
        time of each question."""
        from esg.qa.answer import build_context, passages

        by_id = {e["element_id"]: e for e in elements}
        result = Result()
        votes: dict[str, Counter] = {}  # name -> labels the questions gave it
        first: dict[tuple[str, str], int] = {}  # (name, label) -> first question that gave it
        questions: dict[str, set[str]] = {}  # name -> questions that found it
        read_ids: dict[str, None] = {}  # elements the model read, in order
        for n, question in enumerate(self.questions):
            start = time.perf_counter()
            context = build_context(question["text"], chunks, retriever, "retrieved", self.budget)
            text, _ = passages(context)
            output = output_model(tuple(question["labels"]))
            answer = self.ask(self.build_prompt(doc_id, question, text), output, self.run_config)
            result.seconds[question["id"]] = round(time.perf_counter() - start, 1)
            if answer is None:
                result.stats["invalid_output"] += 1
                continue
            names = [(x, e.label) for e in answer.entities for x in clean(e.text, e.label)]
            read = [by_id[i] for c in context for i in c.element_ids if i in by_id]
            read_ids |= dict.fromkeys(e["element_id"] for e in read)
            verified = {(m.text, m.label) for m in grounded(read, names, result.stats)}
            for name, label in verified:
                votes.setdefault(name, Counter())[label] += 1
                first.setdefault((name, label), n)
                questions.setdefault(name, set()).add(question["id"])
        kept = [(name, one_label(name, labels, first)) for name, labels in votes.items()]
        result.stats["relabelled"] = sum(len(labels) > 1 for labels in votes.values())
        searched = [e for e in elements if e["type"] in SCOPE and e["text"].strip()]
        searched += [by_id[i] for i in read_ids if by_id[i]["type"] not in SCOPE]
        result.mentions = grounded(searched, kept, Counter())
        result.found_by = {(label, name): questions[name] for name, label in kept}
        return result


def one_label(name: str, labels: Counter, first: dict[tuple[str, str], int]) -> str:
    """The label most questions gave a name; on a tie, the one given by the earliest question."""
    return min(labels, key=lambda label: (-labels[label], first[(name, label)]))
