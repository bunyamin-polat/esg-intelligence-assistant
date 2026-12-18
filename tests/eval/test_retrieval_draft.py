import random

import pytest

from esg.eval import retrieval_draft as rd
from esg.indexing.chunks import Chunk

DOC = "amd_fy2023_crr"
WORDS = " ".join(["word"] * 50)
TWO, TABLE = ("#/texts/1", "#/texts/2"), ("#/tables/4",)


def chunk(n: int, text: str, page: int = 10, row: int | None = None, elements=("#/texts/1",)):
    return Chunk(f"{DOC}:section:{n}", DOC, "section", text, (page,), elements, (), row)


TEXT = chunk(1, f"Climate. We cut Scope 1 by 42% against 2019. {WORDS}", elements=TWO)
ROW = chunk(2, "Scope 1 (MT CO2e): 2023 12,952; 2022 11,896", page=40, row=3, elements=TABLE)
CHUNKS = [
    chunk(0, f"Cover. {WORDS}", page=1),  # opening pages
    TEXT,
    chunk(3, "Too short.", page=12),
    chunk(4, f"GRI 305-1 GRI 305-2 SASB TC-SC-110a.1 {WORDS}", page=90),  # an index of disclosures
    ROW,
    chunk(5, "Notes: see below", page=41, row=1),  # a row without a number
]
ELEMENTS = [
    {"element_id": "#/texts/1", "page": 10, "text": "Climate"},
    {"element_id": "#/texts/2", "page": 10, "text": "We cut Scope 1 by 42% against 2019."},
    {"element_id": "#/tables/4", "page": 40, "text": "| Scope 1 | 12,952 | 11,896 |"},
]


def test_questions_come_from_text_past_the_opening_pages_and_from_rows_with_numbers() -> None:
    assert rd.candidates(CHUNKS, "text", random.Random(0)) == [TEXT]
    assert rd.candidates(CHUNKS, "row", random.Random(0)) == [ROW]


@pytest.mark.parametrize(
    ("facts", "kept"),
    [
        (["42%", "2019"], True),
        (["42 %"], False),  # not as written
        ([], False),
        (["42%", "2019", "Scope 1", "cut"], False),  # at most three
    ],
)
def test_a_draft_is_kept_only_when_its_facts_stand_in_the_chunk(facts, kept) -> None:
    draft = rd.Draft(usable=True, type="target", question="q?", paraphrase="p?", key_facts=facts)
    assert rd.checked(draft, TEXT) is kept


def test_evidence_is_the_elements_that_hold_a_fact() -> None:
    elements = {e["element_id"]: e for e in ELEMENTS}
    assert rd.evidence(TEXT, ["42%"], elements) == [f"{DOC} 10 #/texts/2"]
    assert rd.evidence(TEXT, ["absent"], elements) == [f"{DOC} 10 #/texts/1", f"{DOC} 10 #/texts/2"]


def test_a_report_gives_its_questions_with_their_scope(monkeypatch) -> None:
    monkeypatch.setattr(rd.index, "load_chunks", lambda docs: CHUNKS)
    monkeypatch.setattr(rd.viewer, "read_clean", lambda doc_id: (ELEMENTS, []))
    prompts = []

    def ask(prompt, output, config):
        prompts.append(prompt)
        if "2023 12,952; 2022" in prompt:
            return rd.Draft(
                usable=True,
                type="numeric_table",
                question="AMD Scope 1 in 2023?",
                paraphrase="AMD direct emissions 2023?",
                key_facts=["12,952"],
            )
        return rd.Draft(usable=True, type="target", question="AMD's Scope 1 cut?",
                        paraphrase="How much less does AMD emit?", key_facts=["42%"])  # fmt: skip

    report = next(r for r in rd.load_reports() if r.doc_id == DOC)
    made = rd.draft_report(DOC, report, ask, {})
    assert [q["type"] for q in made] == ["target", "numeric_table"]  # one text chunk qualifies
    assert made[0]["scope"] == [DOC] and made[0]["evidence"] == [[f"{DOC} 10 #/texts/2"]]
    assert made[1]["evidence"] == [[f"{DOC} 40 #/tables/4"]]
    assert "AMD" in prompts[0] and "fiscal year 2023" in prompts[0]
