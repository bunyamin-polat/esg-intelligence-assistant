"""Entity and relation extractors compared in experiment E7, behind one interface:
`extract(doc_id, elements)` returns the mentions (character spans with a label) and the
relations found in each element.

- dictionary: lists and patterns of known standards, certifications, initiatives, places and
  company suffixes. The baseline.
- gliner: GLiNER 2.5, a small encoder that finds spans for described labels, and relations.
- relex: GLiNER-Relex, an encoder for entities and relations together.
- nuextract: NuExtract3 (Ollama), a 4B model trained to fill a JSON template from text.
- llm: a general LLM (Ollama) with the annotation rules in a prompt and a JSON schema.

The generative candidates (nuextract, llm) return names, not positions: a name is kept only
where it occurs in the paragraph as written ("grounded"), so a model cannot add an entity the
text does not contain. Relation heads that mean the reporting company ("We", "NVIDIA") become
"company", as in the gold sets.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cache
from typing import Any, Literal

import yaml
from pydantic import BaseModel, create_model

from esg import paths
from esg.ner.spans import locate

CONFIG = paths.ROOT / "configs" / "ner.yaml"
EXTRACTORS = ("dictionary", "gliner", "relex", "nuextract", "llm")


@dataclass(frozen=True)
class Mention:
    element_id: str
    start: int
    end: int
    text: str
    label: str


@dataclass(frozen=True)
class Relation:
    element_id: str
    head: str
    relation: str
    tail: str


@dataclass
class Result:
    mentions: list[Mention] = field(default_factory=list)
    relations: list[Relation] = field(default_factory=list)
    stats: Counter = field(default_factory=Counter)


@cache
def config() -> dict[str, Any]:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


def head_name(text: str) -> str:
    """'company' for the reporting company's own words, else the name as written."""
    words = {w.casefold() for w in config()["company_words"]}
    return "company" if text.strip().casefold() in words else text.strip()


def grounded(element: dict, names: Sequence[tuple[str, str]], stats: Counter) -> list[Mention]:
    spans, missing = locate(element["text"], names)
    stats["ungrounded"] += missing
    return [Mention(element["element_id"], s, e, n, lab) for s, e, n, lab in spans]


# --- baseline --------------------------------------------------------------------------------
KNOWN = {
    "standard": [
        "Global Reporting Initiative",
        "GRI",
        "Sustainability Accounting Standards Board",
        "SASB",
        "Task Force for Climate-Related Financial Disclosures",
        "Task Force on Climate-related Financial Disclosures",
        "TCFD",
        "GHG Protocol",
        "CDP",
        "International Financial Reporting Standards",
        "IFRS",
        "UN SDG",
        "United Nations Sustainable Development Goals",
        "RBA Code of Conduct",
    ],
    "certification": ["LEED Platinum", "LEED Gold", "LEED Silver", "LEED", "ENERGY STAR", "FSC"],
    "initiative": [
        "Science Based Targets initiative",
        "SBTi",
        "RE100",
        "UN Global Compact",
        "Race to Zero",
        "Responsible Business Alliance",
        "RBA",
        "Responsible Minerals Initiative",
        "RMI",
        "Responsible Labor Initiative",
        "RLI",
    ],
    "location": [
        "Asia-Pacific",
        "Asia Pacific",
        "APAC",
        "Southeast Asia",
        "Africa",
        "Europe",
        "Australia",
        "China",
        "India",
        "Japan",
        "Taiwan",
        "Korea",
        "Vietnam",
        "Bangladesh",
        "Pakistan",
        "Cambodia",
        "Indonesia",
        "United States",
        "U.S.",
        "Israel",
    ],
}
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
            for m in ISO.finditer(text):  # "certified to ISO 14001" is held, otherwise followed
                held = "certif" in text[max(0, m.start() - 60) : m.start()].lower()
                names.append((m.group(), "certification" if held else "standard"))
            names += [(m.group(), "organization") for m in ORGANIZATION.finditer(text)]
            spans, _ = locate(text, names)
            result.mentions += [Mention(e["element_id"], s, en, n, lab) for s, en, n, lab in spans]
        return result


# --- encoders --------------------------------------------------------------------------------
class GlinerExtractor:
    name = "gliner"

    def __init__(self) -> None:
        from gliner2 import AutoExtractor  # the `ner` dependency group

        settings = config()["models"]["gliner"]
        self.model = AutoExtractor.from_pretrained(settings["name"])
        self.threshold = settings["threshold"]

    def extract(self, doc_id: str, elements: Sequence[dict]) -> Result:
        labels = config()["labels"]
        relations = {name: phrase for name, phrase in config()["relations"].items()}
        result = Result()
        for e in elements:
            found = self.model.extract_entities(
                e["text"], labels, threshold=self.threshold, include_spans=True
            )["entities"]
            for label, items in found.items():
                for item in items:
                    result.mentions.append(
                        Mention(e["element_id"], item["start"], item["end"], item["text"], label)
                    )
            pairs = self.model.extract_relations(
                e["text"], list(relations.values()), threshold=self.threshold
            )["relation_extraction"]
            by_phrase = {phrase: name for name, phrase in relations.items()}
            for phrase, items in pairs.items():
                for head, tail in items:
                    result.relations.append(
                        Relation(e["element_id"], head_name(head), by_phrase[phrase], tail)
                    )
        return result


class RelexExtractor:
    name = "relex"

    def __init__(self) -> None:
        from gliner import GLiNER  # the `ner` dependency group

        settings = config()["models"]["relex"]
        self.model = GLiNER.from_pretrained(settings["name"])
        self.settings = settings

    def extract(self, doc_id: str, elements: Sequence[dict]) -> Result:
        labels = config()["labels"]
        by_phrase = {phrase: name for name, phrase in config()["relations"].items()}
        result = Result()
        texts = [e["text"] for e in elements]
        entities, relations = self.model.inference(
            texts=texts,
            labels=labels,
            relations=list(by_phrase),
            threshold=self.settings["threshold"],
            relation_threshold=self.settings["relation_threshold"],
            return_relations=True,
        )
        for e, ents, rels in zip(elements, entities, relations, strict=True):
            result.mentions += [
                Mention(e["element_id"], x["start"], x["end"], x["text"], x["label"]) for x in ents
            ]
            result.relations += [
                Relation(
                    e["element_id"],
                    head_name(r["head"]["text"]),
                    by_phrase[r["relation"]],
                    r["tail"]["text"],
                )
                for r in rels
                if r["relation"] in by_phrase
            ]
        return result


# --- generative models -----------------------------------------------------------------------
def company_name(doc_id: str) -> str:
    companies = yaml.safe_load((paths.ROOT / "configs" / "companies.yaml").read_text())
    name = companies["companies"][doc_id.split("_")[0]]["name"]
    return name.split(" (")[0] if "(" not in name else name.split("(")[1].rstrip(")")


class NuExtractExtractor:
    name = "nuextract"

    def __init__(self) -> None:
        import ollama

        self.client = ollama.Client()
        self.settings = config()["models"]["nuextract"]

    def template(self) -> dict[str, Any]:
        out: dict[str, Any] = {label: ["verbatim-string"] for label in config()["labels"]}
        out["relations"] = [
            {
                "head": "verbatim-string",
                "relation": list(config()["relations"]),
                "tail": "verbatim-string",
            }
        ]
        return out

    def ask(self, text: str) -> dict[str, Any] | None:
        prompt = f"# Template:\n{json.dumps(self.template(), indent=2)}\n# Context:\n{text}"
        reply = self.client.chat(
            model=self.settings["name"],
            messages=[{"role": "user", "content": prompt}],
            options={"temperature": 0, "seed": 42, "num_ctx": self.settings["num_ctx"]},
            think=False,
        )
        try:
            return json.loads(reply.message.content)
        except json.JSONDecodeError:
            return None

    def extract(self, doc_id: str, elements: Sequence[dict]) -> Result:
        result = Result()
        for e in elements:
            answer = self.ask(e["text"])
            if answer is None:
                result.stats["invalid_output"] += 1
                continue
            names = [
                (n, label)
                for label in config()["labels"]
                for n in answer.get(label) or []
                if isinstance(n, str)
            ]
            result.mentions += grounded(e, names, result.stats)
            result.relations += relations_from(e, answer.get("relations") or [], result.stats)
        return result


def relations_from(element: dict, rows: Sequence[Any], stats: Counter) -> list[Relation]:
    """Relations whose tail, and head unless it is the company, appear in the element."""
    out = []
    for row in rows:
        row = row if isinstance(row, dict) else row.model_dump()
        head, relation, tail = row.get("head"), row.get("relation"), row.get("tail")
        if not (head and tail and relation in config()["relations"]):
            continue
        head = head_name(head)
        names = [tail] if head == "company" else [head, tail]
        if any(locate(element["text"], [(n, "")])[1] for n in names):
            stats["ungrounded_relations"] += 1
            continue
        out.append(Relation(element["element_id"], head, relation, tail.strip()))
    return out


@cache
def llm_output_model() -> type[BaseModel]:
    label = Literal[tuple(config()["labels"])]  # type: ignore[valid-type]
    relation = Literal[tuple(config()["relations"])]  # type: ignore[valid-type]
    entity = create_model("Entity", text=(str, ...), label=(label, ...))
    relation_row = create_model(
        "RelationRow", head=(str, ...), relation=(relation, ...), tail=(str, ...)
    )
    return create_model(
        "Extraction", entities=(list[entity], ...), relations=(list[relation_row], ...)
    )


class LLMExtractor:
    name = "llm"

    def __init__(self) -> None:
        settings = config()["models"]["llm"]
        self.prompt = (paths.ROOT / "prompts" / settings["prompt"]).read_text(encoding="utf-8")
        self.run_config = {
            "model": settings["name"],
            "temperature": 0,
            "seed": 42,
            "reasoning": False,
            "num_ctx": settings["num_ctx"],
        }

    def build_prompt(self, doc_id: str, text: str) -> str:
        labels = "\n".join(f"- {name}: {desc}" for name, desc in config()["labels"].items())
        fills = {"company": company_name(doc_id), "labels": labels, "text": text}
        prompt = self.prompt
        for key, value in fills.items():
            prompt = prompt.replace("{{" + key + "}}", value)
        return prompt

    def extract(self, doc_id: str, elements: Sequence[dict]) -> Result:
        from esg.extraction.llm import ask

        result = Result()
        for e in elements:
            answer = ask(self.build_prompt(doc_id, e["text"]), llm_output_model(), self.run_config)
            if answer is None:
                result.stats["invalid_output"] += 1
                continue
            names = [(x.text, x.label) for x in answer.entities]
            result.mentions += grounded(e, names, result.stats)
            result.relations += relations_from(e, answer.relations, result.stats)
        return result


def make_extractor(name: str) -> Any:
    classes = {
        "dictionary": DictionaryExtractor,
        "gliner": GlinerExtractor,
        "relex": RelexExtractor,
        "nuextract": NuExtractExtractor,
        "llm": LLMExtractor,
    }
    if name not in classes:
        raise ValueError(f"unknown extractor {name!r}; choose from {EXTRACTORS}")
    return classes[name]()
