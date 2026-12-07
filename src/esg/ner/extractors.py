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


@cache
def config() -> dict[str, Any]:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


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
    companies = yaml.safe_load((paths.ROOT / "configs" / "companies.yaml").read_text())
    company = companies["companies"].get(doc_id.split("_")[0])
    if company is None:
        return "the reporting company"
    name = company["name"]
    return name.split("(")[1].rstrip(")") if "(" in name else name


@cache
def llm_output_model() -> type[BaseModel]:
    label = Literal[tuple(config()["labels"])]  # type: ignore[valid-type]
    entity = create_model("Entity", text=(str, ...), label=(label, ...))
    return create_model("Extraction", entities=(list[entity], ...))


class LLMExtractor:
    name = "llm"

    def __init__(
        self,
        prompt: str | None = None,
        unit: str | None = None,
        normalize: bool = True,
        model: str | None = None,
    ) -> None:
        settings = config()["models"]["llm"]
        self.prompt_file = prompt or settings["prompt"]
        self.unit = unit or settings["unit"]
        if self.unit not in UNITS:
            raise ValueError(f"unknown unit {self.unit!r}; choose from {UNITS}")
        self.normalize = normalize
        self.prompt = (paths.ROOT / "prompts" / self.prompt_file).read_text(encoding="utf-8")
        self.run_config = {
            "model": model or settings["name"],  # `openrouter:<id>` runs through the API (E12)
            "temperature": 0,
            "seed": 42,
            "reasoning": False,
            "num_ctx": settings["num_ctx"],
            "num_predict": settings["num_predict"],
            "quantizations": settings.get("quantizations"),  # API models: which precisions
        }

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
        from esg.extraction.llm import ask

        result = Result()
        for group in self.units(elements):
            text = "\n\n".join(e["text"] for e in group)
            answer = ask(self.build_prompt(doc_id, text), llm_output_model(), self.run_config)
            if answer is None:
                result.stats["invalid_output"] += 1
                continue
            result.mentions += grounded(group, self.names(answer.entities), result.stats)
        return result


def make_extractor(name: str, **options: Any) -> Any:
    classes = {"dictionary": DictionaryExtractor, "llm": LLMExtractor}
    if name not in classes:
        raise ValueError(f"unknown extractor {name!r}; choose from {EXTRACTORS}")
    return classes[name](**options)
