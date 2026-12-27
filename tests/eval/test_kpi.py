from dataclasses import replace

import pytest

from esg import llm
from esg.eval.kpi import Gold, gold_docs, load_gold, method_options, method_params, score
from esg.extraction import mapper, rules
from esg.extraction.records import Observation
from esg.extraction.schema import load_schema

GOLD = Gold(
    doc_id="r",
    status="draft",
    facts={("scope1", 2025): 12952.0, ("scope1", 2024): 11896.0, ("scope3", 2025): 6912577.0},
    labels={
        ("scope1", 2025): (29, "Scope 1"),
        ("scope1", 2024): (29, "Scope 1"),
        ("scope3", 2025): (29, "Scope 3"),
    },
)


def obs(metric: str, year: int, value: float, unit: str | None = "MT CO2e", **kw) -> Observation:
    fields = dict(
        doc_id="r",
        metric=metric,
        fiscal_year=year,
        value=value,
        unit=unit,
        value_std=None if unit is None else value,
        page=29,
        element_id="#/tables/1",
        row=3,
        col=1,
        bbox=None,
        cell_text=f"{value:,.0f}",
        label=metric,
        method="test",
    )
    return Observation(**(fields | kw))


def test_counts_each_kind_of_result_once_per_fact() -> None:
    correct = obs("scope1", 2025, 12952)
    predicted = [
        correct,
        replace(correct, page=31, row=9),  # the same fact in a second table: counted once
        obs("scope1", 2024, 11000),  # wrong value
        obs("scope3", 2025, 6912577, unit=None),  # no unit, so no standard value
        obs("scope2_market", 2025, 0),  # not in gold
    ]
    result = score(predicted, GOLD)
    assert (result.correct, result.wrong_value, result.no_unit, result.extra) == (1, 1, 1, 1)
    assert result.missing == 2  # scope1 2024 (wrong) and scope3 2025 (no unit) not found
    assert result.n_predicted == 4
    assert result.precision == pytest.approx(1 / 4)
    assert result.recall == pytest.approx(1 / 3)
    assert result.f1 == pytest.approx(2 * (1 / 4) * (1 / 3) / (1 / 4 + 1 / 3))
    assert result.ungrounded == 0
    assert {row["status"] for row in result.rows} == {
        "correct",
        "wrong_value",
        "no_unit",
        "extra",
        "missing",
    }


def test_a_value_the_cited_cell_does_not_hold_is_ungrounded() -> None:
    made_up = obs("scope1", 2025, 12952, cell_text="11,896")
    assert score([made_up], GOLD).ungrounded == 1


def test_a_computed_share_is_no_ungrounded_value() -> None:
    share = obs("scope1", 2025, 12952, cell_text="7,253", flags=("computed_share",))
    assert score([share], GOLD).ungrounded == 0


def test_predictions_outside_the_gold_pages_are_not_scored() -> None:
    gold = replace(GOLD, pages=frozenset({29}))
    result = score([obs("scope1", 2025, 12952), obs("scope2_market", 2025, 0, page=91)], gold)
    assert (result.correct, result.extra, result.out_of_scope) == (1, 0, 1)


def test_loads_the_pilot_gold_in_standard_units() -> None:
    gold = load_gold("nvidia_fy2025_sr", load_schema())
    assert len(gold.facts) == 21  # the core metrics of the 66 (D102, D152)
    assert gold.facts[("scope1", 2025)] == 12952
    assert ("water_withdrawal", 2025) not in gold.facts  # left the schema: kept, not scored
    assert gold.labels[("scope1", 2025)] == (29, "Scope 1")
    assert gold.pages is None  # the pilot gold covers every data table
    assert load_gold("alphabet_fy2025_upload", load_schema()).pages == {90}


def test_values_on_a_company_specific_boundary_are_not_scored() -> None:
    ambition = obs("scope3", 2025, 11572000, boundary="company_specific")
    result = score([ambition, obs("scope1", 2025, 12952)], GOLD)
    assert (result.correct, result.wrong_value, result.variant) == (1, 0, 1)


def test_pooled_scores_add_the_counts_of_every_gold_file() -> None:
    from esg.eval.kpi import Score, pooled

    a = Score(n_gold=66, correct=57, wrong_value=6, no_unit=6, missing=9)
    b = Score(n_gold=91, correct=91)
    precision, recall, f1 = pooled([a, b])
    assert precision == pytest.approx(148 / 160)
    assert recall == pytest.approx(148 / 157)
    assert f1 == pytest.approx(2 * precision * recall / (precision + recall))


def test_the_gate_checks_pooled_scores_and_counts_values_no_cell_holds() -> None:
    from esg.eval.kpi import Score, gate_metrics

    whole, half = Score(n_gold=4, correct=4), Score(n_gold=2, correct=1, missing=1, ungrounded=1)
    metrics = gate_metrics([whole, half])
    assert metrics["recall"] == pytest.approx(5 / 6) and metrics["ungrounded"] == 1.0
    assert set(metrics) == {"precision", "recall", "f1", "ungrounded"}


def test_gold_files_are_split_into_dev_and_held_out_test(tmp_path) -> None:
    (tmp_path / "a.yaml").write_text("doc_id: a\n", encoding="utf-8")  # no split: dev
    (tmp_path / "b.yaml").write_text("doc_id: b\nsplit: test\n", encoding="utf-8")
    assert gold_docs("dev", tmp_path) == ["a"]
    assert gold_docs("test", tmp_path) == ["b"]
    assert gold_docs("all", tmp_path) == ["a", "b"]


def test_flags_are_counted_on_errors_and_on_correct_facts() -> None:
    flagged_right = replace(obs("scope1", 2025, 12952), flags=("large_change",))
    flagged_wrong = replace(obs("scope1", 2024, 11000), flags=("total_mismatch",))
    result = score([flagged_right, flagged_wrong, obs("scope3", 2025, 6912577)], GOLD)
    assert (result.flagged_correct, result.flagged_errors) == (1, 1)


def test_an_llm_run_records_the_model_it_used() -> None:
    default = method_options(mapper.MAPPER, None, False, False)
    chosen = method_options(mapper.MAPPER, None, False, False, model="gpt-oss:20b")
    assert default["model"] == llm.model_config()["model"]
    assert method_params(mapper.MAPPER, chosen)["model"] == "gpt-oss:20b"
    assert method_options(rules.METHOD, None, False, False, model="gpt-oss:20b") == {}


def test_only_gold_files_of_reports_in_the_corpus_are_scored_by_default(tmp_path) -> None:
    for doc in ("nvidia_fy2025_sr", "alphabet_fy2025_upload"):
        (tmp_path / f"{doc}.yaml").write_text(f"doc_id: {doc}\n", encoding="utf-8")
    assert gold_docs("dev", tmp_path, corpus={"nvidia_fy2025_sr"}) == ["nvidia_fy2025_sr"]
