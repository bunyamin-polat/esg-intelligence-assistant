"""A reader's marks on the answers (T175)."""

from pathlib import Path

from esg.qa import feedback


def test_a_mark_is_kept_and_a_wrong_answer_becomes_a_candidate_question(tmp_path: Path) -> None:
    path = tmp_path / "feedback.sqlite"
    assert feedback.marks(path) == [] and feedback.candidates(path) == []
    right = feedback.Mark("right", "Scope 1?", "12,952 MT CO2e", ["nvidia_fy2025_sr"])
    wrong = feedback.Mark(
        "wrong", "and the year before?", "The report does not say.", ["nvidia_fy2025_sr"],
        sources=[{"doc_id": "nvidia_fy2025_sr", "page": 29}], found=False,
        understood_as="What were NVIDIA's Scope 1 emissions in FY24?", note="p. 29 gives 11,896",
    )  # fmt: skip
    assert feedback.record(right, path) == 1 and feedback.record(wrong, path) == 2
    kept = feedback.marks(path)
    assert [m["verdict"] for m in kept] == ["right", "wrong"]
    assert (
        kept[1]["sources"] == [{"doc_id": "nvidia_fy2025_sr", "page": 29}] and kept[1]["found"] == 0
    )
    assert feedback.candidates(path) == [{
        "id": "fb2", "question": "What were NVIDIA's Scope 1 emissions in FY24?",
        "scope": ["nvidia_fy2025_sr"], "wrong_answer": "The report does not say.",
        "note": "p. 29 gives 11,896", "sources": [{"doc_id": "nvidia_fy2025_sr", "page": 29}],
        "status": "candidate",
    }]  # fmt: skip
