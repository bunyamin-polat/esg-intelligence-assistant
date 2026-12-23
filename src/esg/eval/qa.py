"""QA gold sets (eval/qa/<doc_id>.yaml): questions about a report, the reference answer and where
it stands in the report. They score retrieval (is the evidence among the retrieved chunks?) and
answers (right number, right page, abstains when the report does not say).

A question may carry a paraphrase: the same question asked without the report's wording, to
test retrieval on how users ask rather than on words copied from the answer.

Evidence is a list of groups, written "page element_id" as in the clean output. Every group is
needed to answer; any location within a group is enough, because reports often state a fact
twice (a highlights page and a section).

Each question records where it comes from (`origin`):
- hand: drafted from the report and checked by hand against the PDF;
- kpi_gold: a value or change computed by code from the hand-checked KPI gold set (eval/kpi);
- jury: drafted from the report by a model and accepted by two of three reviewing models from
  other families (python -m esg.eval.review, in the `v0.10.0` tag); nobody checked it by hand.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from esg import paths

GOLD_DIR = paths.EVAL / "qa"

QuestionType = Literal[
    "numeric_metric", "numeric_table", "trend", "target", "entity", "narrative", "multi_hop",
    "unanswerable",
]  # fmt: skip
NUMERIC = ("numeric_metric", "numeric_table", "trend")  # trend: the change in %, signed
# hand: checked by hand · kpi_gold: from the hand-checked KPI gold sets · jury: drafted by a model,
# accepted by a jury · kpi_store: values from the KPI store, each confirmed on its page by a jury
Origin = Literal["hand", "kpi_gold", "jury", "kpi_store"]
ORIGINS: tuple[str, ...] = ("hand", "kpi_gold", "jury", "kpi_store")


class Location(BaseModel):
    model_config = ConfigDict(frozen=True)

    page: int
    element_id: str


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    type: QuestionType
    origin: Origin = "hand"
    question: str
    paraphrase: str | None = None  # the same question in a user's words, not the report's
    answer: str | None
    value: float | None = None
    unit: str | None = None
    key_facts: tuple[str, ...] = ()
    evidence: tuple[tuple[Location, ...], ...]

    @field_validator("evidence", mode="before")
    @classmethod
    def read_locations(cls, groups: list[list[str]]) -> list[list[Location]]:
        out = []
        for group in groups:
            locations = []
            for text in group:
                page, _, element_id = str(text).partition(" ")
                if not page.isdigit() or not element_id.startswith("#/"):
                    raise ValueError(f"{text!r} is not 'page element_id'")
                locations.append(Location(page=int(page), element_id=element_id))
            out.append(locations)
        return out

    @model_validator(mode="after")
    def consistent(self) -> Question:
        if self.type == "unanswerable":
            if self.answer is not None or self.evidence:
                raise ValueError(f"{self.id}: an unanswerable question has no answer or evidence")
        elif self.answer is None or not self.evidence or not all(self.evidence):
            raise ValueError(f"{self.id}: an answerable question needs an answer and evidence")
        if self.type in NUMERIC and self.value is None:
            raise ValueError(f"{self.id}: a numeric question needs a value")
        return self


class QAGold(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    doc_id: str
    status: Literal["draft", "verified"]
    verified_by: str | None = None
    questions: tuple[Question, ...]

    @model_validator(mode="after")
    def unique_ids(self) -> QAGold:
        ids = [q.id for q in self.questions]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{self.doc_id}: question ids repeat")
        return self


def load_gold(doc_id: str, gold_dir: Path = GOLD_DIR, origins: tuple[str, ...] = ORIGINS) -> QAGold:
    """A report's gold questions, only those of the given origins."""
    raw = yaml.safe_load((gold_dir / f"{doc_id}.yaml").read_text(encoding="utf-8"))
    gold = QAGold.model_validate(raw)
    kept = tuple(q for q in gold.questions if q.origin in origins)
    return gold.model_copy(update={"questions": kept})
