"""ESG profile (Phase 5, experiment E9): a report's key entities, found by asking it fixed
questions (configs/profile.yaml) instead of reading every page as in E7 and E8.

For each question:
1. the hybrid retriever ranks the report's chunks and the best ones within `budget_words` are
   given to the model, as for a QA answer (esg.qa.answer.build_context);
2. the LLM lists the entities in them that answer the question, with the labels the question
   allows (prompts/profile_v1.md, a JSON schema);
3. code cleans each name (esg.ner.names) and keeps it only where it occurs in the elements of
   the passages, as written; every such occurrence is a mention.

The model reads about 11 short contexts per report instead of every page, so a report takes
minutes. What a question's passages do not hold is not found: the profile lists what a report
says about its standards, certifications, initiatives, partners and people, not every name in it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from functools import cache
from typing import Any, Literal

import yaml
from pydantic import BaseModel, create_model

from esg import paths
from esg.indexing.chunks import Chunk
from esg.ner.extractors import Result, company_name, grounded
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
        """The mentions of the entities that answer the questions. `found_by` names, for each
        (label, name), the questions that found it; `seconds` per question."""
        from esg.qa.answer import build_context, passages

        by_id = {e["element_id"]: e for e in elements}
        result = Result()
        seen: set = set()
        for question in self.questions:
            start = time.perf_counter()
            context = build_context(question["text"], chunks, retriever, "retrieved", self.budget)
            text, _ = passages(context)
            output = output_model(tuple(question["labels"]))
            answer = self.ask(self.build_prompt(doc_id, question, text), output, self.run_config)
            result.seconds[question["id"]] = round(time.perf_counter() - start, 1)
            if answer is None:
                result.stats["invalid_output"] += 1
                continue
            names = [(n, x.label) for x in answer.entities for n in clean(x.text, x.label)]
            read = [by_id[i] for c in context for i in c.element_ids if i in by_id]
            read = list({e["element_id"]: e for e in read}.values())
            for m in grounded(read, names, result.stats):
                result.found_by.setdefault((m.label, m.text), set()).add(question["id"])
                if m not in seen:  # two questions may find the same mention
                    seen.add(m)
                    result.mentions.append(m)
        return result
