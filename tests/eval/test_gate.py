"""The quality gate's limits and their check."""

from pathlib import Path

from esg.eval.gate import failures, limits


def test_the_configured_limits_cover_both_wordings_of_both_evaluations() -> None:
    for section in ("retrieval", "qa"):
        for wording in ("question", "paraphrase"):
            assert limits(section, wording), (section, wording)


def test_a_mean_below_a_floor_or_above_a_ceiling_fails() -> None:
    bounds = {"correctness": {"min": 0.95}, "false_abstention": {"max": 0.05}}
    assert failures({"correctness": 1.0, "false_abstention": 0.0}, bounds) == []
    assert failures({"correctness": 0.9, "false_abstention": 0.1}, bounds) == [
        "correctness 0.900 < 0.95",
        "false_abstention 0.100 > 0.05",
    ]
    assert failures({}, {"correctness": {"min": 0.95}}) == ["correctness missing"]


def test_limits_read_a_given_file(tmp_path: Path) -> None:
    path = tmp_path / "t.yaml"
    path.write_text("qa:\n  question:\n    correctness: {min: 0.5}\n", encoding="utf-8")
    assert limits("qa", "question", path) == {"correctness": {"min": 0.5}}
    assert limits("qa", "paraphrase", path) == {}
