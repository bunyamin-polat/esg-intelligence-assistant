"""The ESG profile: questions from the config, retrieved passages, grounded names; the model
and the retriever are stubbed."""

import pytest

from esg.indexing.chunks import Chunk
from esg.ner import profile
from esg.ner.extractors import config as ner_config

ELEMENTS = [
    {"element_id": "#/texts/1", "page": 3, "type": "text",
     "text": "We report under the GRI Standards and SASB."},
    {"element_id": "#/texts/2", "page": 7, "type": "text",
     "text": "Our Santa Clara campus is certified to ISO 14001 and LEED Gold."},
    {"element_id": "#/texts/3", "page": 9, "type": "list_item",
     "text": "- Member of the Responsible Business Alliance (RBA)."},
]  # fmt: skip


def chunk(n: int, element: dict) -> Chunk:
    return Chunk(f"d:section:{n}", "d", "section", element["text"], (element["page"],),
                 (element["element_id"],), ())  # fmt: skip


CHUNKS = [chunk(i, e) for i, e in enumerate(ELEMENTS)]


class Retriever:
    """Ranks the chunk whose text shares the most words with the question first."""

    def search(self, question: str, k: int) -> list[str]:
        words = set(question.lower().split())
        ranked = sorted(CHUNKS, key=lambda c: -len(words & set(c.text.lower().split())))
        return [c.chunk_id for c in ranked][:k]


def test_the_questions_use_known_labels_and_unique_ids() -> None:
    questions = profile.config()["questions"]
    assert len({q["id"] for q in questions}) == len(questions)
    assert all(set(q["labels"]) <= set(ner_config()["labels"]) for q in questions)
    assert {q["pillar"] for q in questions} <= {"E", "S", "G", "all"}


def test_names_answering_the_questions_become_grounded_mentions(monkeypatch) -> None:
    replies = {
        "reporting_standards": [("GRI", "standard"), ("SASB", "standard"), ("TCFD", "standard")],
        "certifications": [("ISO 14001", "certification"), ("LEED Gold", "certification")],
        "supply_chain_initiatives": [("the Responsible Business Alliance (RBA)", "initiative")],
    }
    asked = []

    def ask(prompt, output, config):
        question = next(q for q in profile.config()["questions"] if " ".join(q["text"].split())
                        in prompt)  # fmt: skip
        asked.append(question["id"])
        found = replies.get(question["id"], [])
        return output(entities=[{"text": t, "label": label} for t, label in found])

    monkeypatch.setattr(profile, "config", lambda: profile.yaml.safe_load(
        profile.CONFIG.read_text()) | {"budget_words": 12})  # fmt: skip
    result = profile.ProfileExtractor(ask=ask).extract("nvidia_fy2025_sr", CHUNKS, Retriever(),
                                                       ELEMENTS)  # fmt: skip
    assert len(asked) == len(profile.config()["questions"])
    found = {(m.text, m.label, m.element_id) for m in result.mentions}
    assert found == {
        ("GRI", "standard", "#/texts/1"),
        ("SASB", "standard", "#/texts/1"),
        ("ISO 14001", "certification", "#/texts/2"),
        ("LEED Gold", "certification", "#/texts/2"),
        ("Responsible Business Alliance", "initiative", "#/texts/3"),
        ("RBA", "initiative", "#/texts/3"),
    }
    assert result.stats["ungrounded"] == 1  # TCFD is not in the passages
    assert result.found_by[("standard", "GRI")] == {"reporting_standards"}
    assert set(result.seconds) == set(asked)


def test_a_label_the_question_does_not_allow_is_rejected() -> None:
    model = profile.output_model(("standard",))
    with pytest.raises(ValueError):
        model(entities=[{"text": "GRI", "label": "organization"}])
