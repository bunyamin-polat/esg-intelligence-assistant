"""Gold review: the answer schema, and the report that puts the points both reviewers raised
first; no model runs."""

import pytest

from esg.eval import review

A, B = "openrouter:openai/gpt-6.2-astra", "openrouter:google/gemini-4-argon"


def finding(reviewer: str, item: str, kind: str = "wrong_label", **fields) -> dict:
    return {"set": "ner", "doc_id": "nvidia_fy2025_sr", "where": "page 19",
            "element_id": "#/texts/490", "item": item, "kind": kind, "suggestion": "location",
            "reason": "a region", "reviewer": reviewer} | fields  # fmt: skip


def test_a_point_both_reviewers_raise_comes_first() -> None:
    text = review.report(
        [
            finding(A, "Asia-Pacific"),
            finding(B, "asia-pacific ", kind="wrong_boundary"),  # same point, other words
            finding(B, "CoWoS", kind="not_an_entity"),
            finding(A, "", kind="unparsed"),
        ],
        (A, B),
    )
    both, one = text.split("## Raised by one reviewer")
    assert "## Raised by both reviewers (1)" in both and "`Asia-Pacific`" in both
    assert "(1)" in one and "`CoWoS`" in one
    assert "1 answers did not parse" in text


def test_qa_points_meet_on_the_question() -> None:
    a = finding(A, "the answer", kind="wrong_answer", set="qa", where="q07", element_id="")
    b = finding(B, "another wording", kind="incomplete_answer", set="qa", where="q07",
                element_id="")  # fmt: skip
    assert review.key(a) == review.key(b)


def test_a_reviewer_may_only_name_the_kinds_of_its_set() -> None:
    model = review.output_model("kpi")
    ok = {"kind": "wrong_value", "item": "scope1 2025", "element_id": "", "suggestion": "1",
          "reason": "r"}  # fmt: skip
    assert model(findings=[ok]).findings[0].kind == "wrong_value"
    with pytest.raises(ValueError):
        model(findings=[ok | {"kind": "wrong_label"}])


def test_an_unparsed_answer_is_kept_as_such() -> None:
    item = review.Item("qa", "nvidia_fy2025_sr", "q01", "prompt")
    [found] = review.review(item, A, ask=lambda prompt, output, config: None)
    assert found["kind"] == "unparsed"
