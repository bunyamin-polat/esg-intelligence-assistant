"""The jury check of a set's reference facts: what the jury reads and when a question passes;
no network."""

from esg.eval import reference_jury as rj
from esg.eval.reference_jury import Check, Verdict


def verdict(*verdicts: str, answers: bool = True) -> Verdict:
    return Verdict(checks=[Check(fact=f"f{i}", verdict=v) for i, v in enumerate(verdicts)],
                   answers_question=answers)  # fmt: skip


def test_the_facts_a_correct_answer_needs_are_listed_for_the_jury() -> None:
    q = {"key_facts": ["Micron", "75%"], "any_of_facts": [["U.S.", "United States"]],
         "amounts": [[62033, 62033000]], "changes": [-34.4]}  # fmt: skip
    assert rj.facts_of(q) == ["Micron", "75%", "one of: U.S. / United States",
                              "the value 62033 (or 6.2033e+07)", "a change of -34.4%"]  # fmt: skip


def test_evidence_groups_and_pages_are_flattened_once() -> None:
    q = {"evidence": [["a 1 #/texts/1", "a 2 #/texts/2"], ["a 1 #/texts/1"]]}
    assert rj.places(q) == ["a 1 #/texts/1", "a 2 #/texts/2"]
    assert rj.places({"evidence": ["nvidia_fy2025_sr 29"]}) == ["nvidia_fy2025_sr 29"]


def test_a_question_passes_when_two_jurors_find_every_fact() -> None:
    assert rj.passes([verdict("supported", "supported")] * 2 + [verdict("not_found")]) == 2
    assert rj.passes([verdict("supported", "contradicted")] * 3) == 0
    hints = [verdict("supported", answers=False)] * 3  # a retrieval set's facts are no answer
    assert rj.passes(hints) == 0 and rj.passes(hints, hints=True) == 3


def test_the_jury_reads_a_page_or_one_element(monkeypatch) -> None:
    elements = [{"page": 3, "element_id": "#/texts/1", "text": "Scope 1 was 12,952."},
                {"page": 3, "element_id": "#/texts/2", "text": "SBTi aligned."}]  # fmt: skip
    monkeypatch.setattr(rj.viewer, "read_clean", lambda doc: (elements, []))
    page = rj.evidence_text(["d 3"], {})
    assert "12,952" in page and "SBTi" in page
    one = rj.evidence_text(["d 3 #/texts/2"], {})
    assert "SBTi" in one and "12,952" not in one
