"""Entity extractors behind one interface: `extract(doc_id, elements)` returns the mentions
(character spans with a label) found in the report's elements.

- dictionary: lists and patterns of known standards, certifications, initiatives, places and
  company suffixes. The baseline.
- llm: a general LLM (Ollama) with the annotation rules in a prompt and a JSON schema. It reads
  one element or one page at a time (`unit`), and its names are cleaned to the guidelines'
  boundaries (`esg.ner.names`, experiment E8).

Experiment E7 also scored GLiNER 2.5, GLiNER-Relex and NuExtract3 (docs/evaluation.md). They
found as many entities but could not tell the ESG-relevant ones from the rest, so the product
keeps the LLM.

The LLM returns names, not positions: a name is kept only where it occurs in the element as
written ("grounded"), so a model cannot add an entity the text does not contain.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Literal

import yaml
from pydantic import BaseModel, create_model

from esg import paths
from esg.ner.names import clean
from esg.ner.spans import locate

CONFIG = paths.ROOT / "configs" / "ner.yaml"
EXTRACTORS = ("dictionary", "llm")
UNITS = ("element", "page")
# The elements an extractor reads: headings, paragraphs, list items, captions, footnotes; tables
# are left out (their numbers are the KPI stage's).
SCOPE = ("text", "list_item", "caption", "footnote", "section_header")


@dataclass(frozen=True)
class Mention:
    element_id: str
    start: int
    end: int
    text: str
    label: str


@dataclass
class Result:
    mentions: list[Mention] = field(default_factory=list)
    stats: Counter = field(default_factory=Counter)
    # the profile (esg.ner.profile): the questions that found each (label, name), and the
    # seconds each question took
    found_by: dict[tuple[str, str], set[str]] = field(default_factory=dict)
    seconds: dict[str, float] = field(default_factory=dict)
    # (label, name) -> what the passage says about the entity, in a few words (prompt v5, E15)
    contexts: dict[tuple[str, str], str] = field(default_factory=dict)


@cache
def config() -> dict[str, Any]:
    """configs/ner.yaml with the LLM's model resolved (`llm`: configs/models.yaml's model)."""
    from esg.extraction.llm import resolve

    settings = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    model = settings["models"]["llm"]
    settings["models"]["llm"] = model | {"name": resolve(model["name"])}
    return settings


def grounded(
    elements: Sequence[dict], names: Sequence[tuple[str, str]], stats: Counter
) -> list[Mention]:
    """The names' occurrences in the elements a model read; a name found in none is dropped."""
    mentions, seen = [], set()
    for element in elements:
        spans, _ = locate(element["text"], names)
        mentions += [Mention(element["element_id"], s, e, n, lab) for s, e, n, lab in spans]
        seen |= {(n, lab) for *_, n, lab in spans}
    stats["ungrounded"] += len({(n.strip().strip(".,;:"), lab) for n, lab in names} - seen)
    return mentions


# --- baseline --------------------------------------------------------------------------------
KNOWN = {
    "standard": [
        "Global Reporting Initiative", "GRI", "Sustainability Accounting Standards Board", "SASB",
        "Task Force for Climate-Related Financial Disclosures",
        "Task Force on Climate-related Financial Disclosures", "TCFD", "GHG Protocol", "CDP",
        "International Financial Reporting Standards", "IFRS", "UN SDG",
        "United Nations Sustainable Development Goals", "RBA Code of Conduct",
        "LEED Platinum", "LEED Gold", "LEED Silver", "LEED", "ENERGY STAR", "FSC",
    ],
    "organization": [
        "Science Based Targets initiative", "SBTi", "RE100", "UN Global Compact", "Race to Zero",
        "Responsible Business Alliance", "RBA", "Responsible Minerals Initiative", "RMI",
        "Responsible Labor Initiative", "RLI",
    ],
    "location": [
        "Asia-Pacific", "Asia Pacific", "APAC", "Southeast Asia", "Africa", "Europe", "Australia",
        "China", "India", "Japan", "Taiwan", "Korea", "Vietnam", "Bangladesh", "Pakistan",
        "Cambodia", "Indonesia", "United States", "U.S.", "Israel",
    ],
}  # fmt: skip
ISO = re.compile(r"ISO \d{4,5}(?::\d{4})?")
ORGANIZATION = re.compile(
    r"(?:[A-Z][\w&'.-]*\s){1,6}(?:Inc\.|Ltd\.|Corporation|University|Institute|Foundation|"
    r"Association|Agency|Administration)"
)


class DictionaryExtractor:
    name = "dictionary"

    def extract(self, doc_id: str, elements: Sequence[dict]) -> Result:
        result = Result()
        for e in elements:
            text = e["text"]
            names = [(n, label) for label, ns in KNOWN.items() for n in ns]
            names += [(m.group(), "standard") for m in ISO.finditer(text)]
            names += [(m.group(), "organization") for m in ORGANIZATION.finditer(text)]
            spans, _ = locate(text, names)
            result.mentions += [Mention(e["element_id"], s, en, n, lab) for s, en, n, lab in spans]
        return result


# --- LLM -------------------------------------------------------------------------------------
def company_name(doc_id: str) -> str:
    """The name a report uses for its company: "Google" for Alphabet's reports, and "the
    reporting company" for a company outside the corpus, such as an upload's."""
    from esg.ingestion.manifest import load_companies

    company = load_companies().get(doc_id.split("_")[0])
    if company is None:
        return "the reporting company"
    name = company["name"]
    return name.split("(")[1].rstrip(")") if "(" in name else name


@cache
def llm_output_model(with_context: bool = False) -> type[BaseModel]:
    label = Literal[tuple(config()["labels"])]  # type: ignore[valid-type]
    fields: dict[str, Any] = {"text": (str, ...), "label": (label, ...)}
    if with_context:
        fields["context"] = (str, ...)
    entity = create_model("Entity", **fields)
    return create_model("Extraction", entities=(list[entity], ...))


def context_output_model(names: tuple[str, ...]) -> type[BaseModel]:
    """The context pass's answer: one context per listed name, and only for listed names."""
    item = create_model("EntityContext", text=(Literal[names], ...), context=(str, ...))  # type: ignore[valid-type]
    return create_model("Contexts", entities=(list[item], ...))


class LLMExtractor:
    name = "llm"

    def __init__(
        self,
        prompt: str | None = None,
        unit: str | None = None,
        normalize: bool = True,
        model: str | None = None,
        context: bool | None = None,
        providers: Sequence[str] | None = None,
        reasoning_effort: str | None = None,
    ) -> None:
        settings = config()["models"]["llm"]
        self.prompt_file = prompt or settings["prompt"]
        self.unit = unit or settings["unit"]
        if self.unit not in UNITS:
            raise ValueError(f"unknown unit {self.unit!r}; choose from {UNITS}")
        self.normalize = normalize
        # a second call per page describes the entities the first one found (E15)
        self.context = settings.get("context", False) if context is None else context
        self.context_prompt = (
            (paths.ROOT / "prompts" / settings["context_prompt"]).read_text(encoding="utf-8")
            if self.context
            else ""
        )
        self.prompt = (paths.ROOT / "prompts" / self.prompt_file).read_text(encoding="utf-8")
        from esg.extraction.llm import with_call_settings  # imported here: LLM runs only

        actual_model = model or settings["name"]
        same_model = actual_model == settings["name"]
        cfg: dict[str, Any] = {
            "model": actual_model,  # `openrouter:<id>` runs through the API (E12)
            "temperature": 0,
            "seed": 42,
            "reasoning": False,
            "num_ctx": settings["num_ctx"],
            "num_predict": settings["num_predict"],
        }
        if same_model and settings.get("quantizations"):
            cfg["quantizations"] = settings["quantizations"]
        pinned = (
            list(providers)
            if providers is not None
            else (settings.get("providers") if same_model else None)
        )
        if pinned:
            cfg["providers"] = pinned
        effort = (
            reasoning_effort
            if reasoning_effort is not None
            else (settings.get("reasoning_effort") if same_model else None)
        )
        if effort is not None:
            cfg["reasoning_effort"] = effort
        self.run_config = with_call_settings(cfg, "entities")

    def build_prompt(self, doc_id: str, text: str) -> str:
        labels = "\n".join(f"- {name}: {desc}" for name, desc in config()["labels"].items())
        fills = {"company": company_name(doc_id), "labels": labels, "text": text}
        prompt = self.prompt
        for key, value in fills.items():
            prompt = prompt.replace("{{" + key + "}}", value)
        return prompt

    def units(self, elements: Sequence[dict]) -> list[list[dict]]:
        """The groups of elements the model reads at once, in reading order."""
        if self.unit == "element":
            return [[e] for e in elements]
        pages: dict[int, list[dict]] = {}
        for e in elements:
            pages.setdefault(e["page"], []).append(e)
        return list(pages.values())

    def names(self, entities: Sequence[Any]) -> list[tuple[str, str]]:
        if not self.normalize:
            return [(x.text, x.label) for x in entities]
        return [(n, x.label) for x in entities for n in clean(x.text, x.label)]

    def extract(self, doc_id: str, elements: Sequence[dict]) -> Result:
        """The pages (or elements) are read in parallel (`llm.in_parallel`) and their results
        joined in reading order, so the first page that describes an entity still wins."""
        from esg.extraction.llm import in_parallel, parallel_calls

        result = Result()
        groups = self.units(elements)
        workers = parallel_calls("entities")
        for part in in_parallel(lambda group: self.read(doc_id, group), groups, workers):
            result.mentions += part.mentions
            result.stats.update(part.stats)
            for key, words in part.contexts.items():
                result.contexts.setdefault(key, words)
        return result

    def read(self, doc_id: str, group: Sequence[dict]) -> Result:
        """The entities of one page (or element), with their context."""
        from esg.extraction.llm import ask

        part = Result()
        text = "\n\n".join(e["text"] for e in group)
        answer = ask(self.build_prompt(doc_id, text), llm_output_model(), self.run_config)
        if answer is None:
            part.stats["invalid_output"] += 1
            return part
        found = grounded(group, self.names(answer.entities), part.stats)
        part.mentions += found
        if self.context and found:
            self.describe(doc_id, text, found, part)
        return part

    def describe(self, doc_id: str, text: str, found: Sequence[Mention], result: Result) -> None:
        """The context of each entity found on a page, from a second call that sees the page
        and the list; the first page that says something about an entity wins."""
        from esg.extraction.llm import ask

        labels = {}
        for m in found:
            labels.setdefault(m.text, m.label)
        listing = "\n".join(f"- {name} ({label})" for name, label in labels.items())
        prompt = self.context_prompt
        for key, value in {
            "company": company_name(doc_id),
            "entities": listing,
            "text": text,
        }.items():
            prompt = prompt.replace("{{" + key + "}}", value)
        answer = ask(prompt, context_output_model(tuple(labels)), self.run_config)
        if answer is None:
            result.stats["invalid_context"] += 1
            return
        for x in answer.entities:
            words = " ".join(x.context.split()[:20])
            if words:
                result.contexts.setdefault((labels[x.text], x.text), words)


def make_extractor(name: str, **options: Any) -> Any:
    classes = {"dictionary": DictionaryExtractor, "llm": LLMExtractor}
    if name not in classes:
        raise ValueError(f"unknown extractor {name!r}; choose from {EXTRACTORS}")
    return classes[name](**options)
