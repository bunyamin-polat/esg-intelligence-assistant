"""The quality gate's limits and their check."""

from pathlib import Path

import pytest

from esg.eval.gate import failures, limits, verdict


def test_the_configured_limits_cover_both_wordings_of_both_evaluations() -> None:
    for section in ("retrieval", "qa"):
        for wording in ("question", "paraphrase"):
            assert limits(section, wording), (section, wording)


@pytest.mark.parametrize(
    ("section", "key"),
    [("kpi", "all"), ("search", "reports25_own"), ("search", "reports25_across"),
     ("summary", "nvidia_fy2025_sr"), ("ner", "llm"), ("understand", "code"),
     ("understand", "all"), ("injection", "all")],
)  # fmt: skip
def test_every_check_of_make_eval_has_limits(section: str, key: str) -> None:
    assert limits(section, key), (section, key)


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


def test_a_verdict_fails_a_metric_out_of_bounds_and_a_check_without_limits(
    tmp_path, capsys
) -> None:
    path = tmp_path / "t.yaml"
    path.write_text(
        "kpi:\n  all:\n    f1: {min: 0.9}\n    ungrounded: {max: 0}\n", encoding="utf-8"
    )
    assert verdict("kpi", "all", {"f1": 0.95, "ungrounded": 0.0}, path) == 0
    assert "gate kpi.all passed: f1 0.950, ungrounded 0.000" in capsys.readouterr().out
    assert verdict("kpi", "all", {"f1": 0.95, "ungrounded": 2.0}, path) == 1
    assert "ungrounded 2.000 > 0" in capsys.readouterr().err
    assert verdict("kpi", "dev", {"f1": 1.0}, path) == 1  # no limits: no pass
    assert "no limits" in capsys.readouterr().err
