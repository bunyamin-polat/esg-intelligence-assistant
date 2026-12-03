"""NER gold sets (eval/ner/<doc_id>.yaml): the entities and relations a person found on some
pages of a report, by the rules in eval/ner/GUIDELINES.md.

A gold file names each entity by its text within an element; `gold_spans()` turns that into
character spans against the clean output. Every whole-word occurrence of the text in the element
is a mention, except one inside a longer annotated name, so the file stays short and readable.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, field_validator

from esg import paths

GOLD_DIR = paths.EVAL / "ner"

Label = Literal[
    "person",
    "role",
    "organization",
    "location",
    "standard",
    "certification",
    "initiative",
    "product",
    "material",
    "technology",
]
RelationType = Literal[
    "has_role", "member_of", "certified_as", "reports_under", "assured_by", "partners_with"
]
LABELS: tuple[str, ...] = Label.__args__  # type: ignore[attr-defined]
RELATIONS: tuple[str, ...] = RelationType.__args__  # type: ignore[attr-defined]


class Relation(BaseModel):
    model_config = ConfigDict(frozen=True)

    element_id: str
    head: tuple[str, ...]  # accepted names; "company" is the reporting company
    relation: RelationType
    tail: tuple[str, ...]


class NERGold(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    doc_id: str
    status: Literal["draft", "verified"]
    verified_by: str | None = None
    pages: tuple[int, ...]
    entities: dict[str, tuple[tuple[str, Label], ...]] = {}
    relations: tuple[Relation, ...] = ()

    @field_validator("relations", mode="before")
    @classmethod
    def read_relations(cls, rows: list) -> list[dict]:
        def names(x: str | list[str]) -> tuple[str, ...]:
            return tuple(x) if isinstance(x, list) else (x,)

        return [
            {"element_id": e, "head": names(h), "relation": r, "tail": names(t)}
            for e, h, r, t in rows
        ]


@dataclass(frozen=True)
class Span:
    element_id: str
    page: int
    start: int
    end: int
    text: str
    label: str


def load_gold(doc_id: str, gold_dir: Path = GOLD_DIR) -> NERGold:
    raw = yaml.safe_load((gold_dir / f"{doc_id}.yaml").read_text(encoding="utf-8"))
    return NERGold.model_validate(raw)


def occurrences(text: str, name: str) -> list[int]:
    """Start offsets of `name` in `text` as a whole word (no letter or digit on either side)."""
    pattern = re.compile(rf"(?<![\w]){re.escape(name)}(?![\w])")
    return [m.start() for m in pattern.finditer(text)]


def gold_spans(gold: NERGold, elements: Sequence[dict]) -> list[Span]:
    """The gold mentions as character spans in the clean elements, in reading order."""
    by_id = {e["element_id"]: e for e in elements}
    spans: list[Span] = []
    for element_id, names in gold.entities.items():
        element = by_id.get(element_id)
        if element is None:
            raise ValueError(f"{gold.doc_id}: no element {element_id}")
        found = []
        for name, label in names:
            starts = occurrences(element["text"], name)
            if not starts:
                raise ValueError(f"{gold.doc_id} {element_id}: {name!r} is not in the text")
            found += [(s, s + len(name), name, label) for s in starts]
        for start, end, name, label in found:  # drop a mention inside a longer one
            inside = any(s <= start and end <= e and (e - s) > (end - start) for s, e, *_ in found)
            if not inside:
                spans.append(Span(element_id, element["page"], start, end, name, label))
    order = {e["element_id"]: i for i, e in enumerate(elements)}
    return sorted(set(spans), key=lambda s: (order[s.element_id], s.start))
