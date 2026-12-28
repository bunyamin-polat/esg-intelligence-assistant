"""The query graph: facts from SQLite, the number check and one retry, with a stubbed model and
a small database; no network."""

import json
from dataclasses import asdict
from pathlib import Path

import pytest
from pydantic import ValidationError

from esg.extraction.records import Observation
from esg.indexing.chunks import Chunk
from esg.qa import graph, verify
from esg.storage.build_db import build
from esg.storage.queries import metric_series

DOCS = ["nvidia_fy2025_sr", "amazon_fy2025_sr"]


def kpi(doc_id, year, value, unit, value_std, cell, page=29, flags=(), footnote=None,
        metric="scope1"):  # fmt: skip
    return Observation(doc_id=doc_id, metric=metric, fiscal_year=year, value=value, unit=unit,
                       value_std=value_std, page=page, element_id="#/tables/11", row=3,
                       col=2026 - year, bbox=None, cell_text=cell, label="Scope 1",
                       method="llm_mapper", flags=flags, footnote=footnote)  # fmt: skip


@pytest.fixture
def db(tmp_path: Path) -> Path:
    records = [
        kpi("nvidia_fy2025_sr", 2024, 11896, "MT CO2e", 11896, "11,896"),
        kpi("nvidia_fy2025_sr", 2025, 12952, "MT CO2e", 12952, "12,952 1", footnote="1"),
        kpi("amazon_fy2025_sr", 2024, 15.13, "MMT CO2e", 15130000, "15.13", page=46),
        kpi("amazon_fy2025_sr", 2025, 15.37, "MMT CO2e", 15370000, "15.37", page=46),
        kpi(
            "amazon_fy2025_sr",
            2025,
            99,
            "MMT CO2e",
            99000000,
            "99",
            page=91,
            flags=("conflicting_values",),
        ),  # fmt: skip
    ]
    kpi_dir = tmp_path / "kpi"
    kpi_dir.mkdir()
    for doc in DOCS:
        lines = "".join(json.dumps(asdict(r)) + "\n" for r in records if r.doc_id == doc)
        (kpi_dir / f"{doc}.jsonl").write_text(lines)
    path = tmp_path / "esg.db"
    build(path, kpi_dir, tmp_path / "entities", tmp_path / "summaries")
    return path


NO_TARGETS = {"target_topics": [], "target_statuses": []}
COMPARE = {"intent": "compare", "metrics": ["scope1"], "companies": [], "years": []} | NO_TARGETS


def test_a_flagged_repeat_of_a_year_gives_way_to_the_clean_value(db: Path) -> None:
    series = metric_series(db, "amazon_fy2025_sr", "scope1")
    assert series[2025]["value"] == 15.37 and series[2025]["page"] == 46


def test_a_comparison_gets_values_changes_a_ranking_and_a_sum(db: Path) -> None:
    texts = [f.text for f in graph.gather_facts(COMPARE, DOCS, db)]
    assert texts[1].startswith("[F2] Scope 1 emissions, NVIDIA 2025: 12,952 MT CO2e")
    assert "(= 15,370,000 tCO2e) · Amazon, 2025 Sustainability Report, p. 46" in texts[4]
    assert "NVIDIA 2024 to 2025: +8.9% (11,896 to 12,952 MT CO2e)" in texts[2]
    assert "Amazon 15,370,000 tCO2e (2025) > NVIDIA 12,952 tCO2e (2025)" in texts[6]
    assert "15,382,952 tCO2e (15.38 million)" in texts[7]
    assert "Amazon +1.6% (2024 to 2025)" in texts[8]


def test_shares_change_in_points_and_are_never_added_up(tmp_path: Path) -> None:
    share = "renewable_electricity_share"
    (tmp_path / "kpi").mkdir()
    for doc, (before, now) in zip(DOCS, [(50, 58), (90, 100)], strict=True):
        rows = [kpi(doc, 2024, before, "%", before, f"{before}%", metric=share),
                kpi(doc, 2025, now, "%", now, str(now), metric=share)]  # fmt: skip
        lines = "".join(json.dumps(asdict(r)) + "\n" for r in rows)
        (tmp_path / "kpi" / f"{doc}.jsonl").write_text(lines)
    path = tmp_path / "esg.db"
    build(path, tmp_path / "kpi", tmp_path / "entities", tmp_path / "summaries")
    texts = [f.text for f in graph.gather_facts(COMPARE | {"metrics": [share]}, DOCS, path)]
    assert "NVIDIA 2024: 50% ·" in texts[0] and "NVIDIA 2025: 58 % ·" in texts[1]
    assert "2024 to 2025: +8.0 percentage points (50% to 58 %)" in texts[2]
    assert "Amazon +10.0 percentage points (2024 to 2025) > NVIDIA +8.0" in texts[-1]
    assert not any("Sum of" in t or "% %" in t for t in texts)


def test_rates_are_ranked_and_never_added_up(tmp_path: Path) -> None:
    (tmp_path / "kpi").mkdir()
    for doc, value in zip(DOCS, (0.08, 0.06), strict=True):
        row = kpi(doc, 2025, value, "per 200,000 hours", value, str(value), metric="injury_rate")
        (tmp_path / "kpi" / f"{doc}.jsonl").write_text(json.dumps(asdict(row)) + "\n")
    path = tmp_path / "esg.db"
    build(path, tmp_path / "kpi", tmp_path / "entities", tmp_path / "summaries")
    texts = [f.text for f in graph.gather_facts(COMPARE | {"metrics": ["injury_rate"]}, DOCS, path)]
    assert "NVIDIA 2025: 0.08 per 200,000 hours ·" in texts[0]
    assert "NVIDIA 0.08 per 200,000 hours (2025) > Amazon 0.06" in texts[-1]
    assert not any("Sum of" in t for t in texts)


def test_a_flagged_value_carries_its_caution_into_every_fact_made_from_it(tmp_path: Path) -> None:
    unstated = ("method_not_stated",)
    rows = [kpi("nvidia_fy2025_sr", 2025, 100, "MT CO2e", 100, "100", metric="scope2_market"),
            *(kpi("amazon_fy2025_sr", y, 3, "MMT CO2e", 3e6, "3", flags=unstated,
                  metric="scope2_market") for y in (2024, 2025))]  # fmt: skip
    (tmp_path / "kpi").mkdir()
    for doc in DOCS:
        lines = "".join(json.dumps(asdict(r)) + "\n" for r in rows if r.doc_id == doc)
        (tmp_path / "kpi" / f"{doc}.jsonl").write_text(lines)
    path = tmp_path / "esg.db"
    build(path, tmp_path / "kpi", tmp_path / "entities", tmp_path / "summaries")
    facts = graph.gather_facts(COMPARE | {"metrics": ["scope2_market"]}, DOCS, path)
    by_id = {f.fact_id: f for f in facts}
    amazon = by_id["fact:amazon_fy2025_sr:scope2_market:2025"]
    assert "caution: the table does not say whether" in amazon.text
    assert amazon.text.endswith("Amazon, 2025 Sustainability Report, p. 29")  # source last
    assert by_id["fact:nvidia_fy2025_sr:scope2_market:2025"].warnings == ()
    said = "The table does not say whether this is market- or location-based"
    assert graph.cautions([by_id["ranking:scope2_market"]]) == [f"Amazon 2025: {said}"]
    assert graph.cautions(facts) == [f"Amazon 2024, 2025: {said}"]


def test_a_year_a_report_does_not_give_is_stated_as_missing(db: Path) -> None:
    route = COMPARE | {"intent": "metric", "years": [2018]}
    texts = [f.text for f in graph.gather_facts(route, DOCS, db)]
    assert texts == [
        "[F1] Scope 1 emissions, NVIDIA 2018: not given; its reports' tables cover 2024 to 2025.",
        "[F2] Scope 1 emissions, Amazon 2018: not given; its reports' tables cover 2024 to 2025.",
    ]


def target(topic: str, goal: str, status: str, year: str = "FY30", pages=(12,), unverified=()):
    return {"topic": topic, "goal": goal, "target_value": "50%", "base_year": "FY23",
            "target_year": year, "status": status, "progress": "", "pages": list(pages),
            "unverified": list(unverified)}  # fmt: skip


@pytest.fixture
def with_targets(tmp_path: Path) -> Path:
    (tmp_path / "kpi").mkdir()
    summaries = tmp_path / "summaries"
    summaries.mkdir()
    listed = {
        "nvidia_fy2024_sr": [target("climate", "An older report's goal", "on_track")],
        "nvidia_fy2025_sr": [target("climate", "Halve Scope 1 and 2", "new", pages=(12, 39)),
                             target("water", "Reuse water", "not_met", "FY25")],
        "amazon_fy2025_sr": [target("climate", "Net zero", "not_stated", "2040", (7,), ("99",))],
    }  # fmt: skip
    for doc, targets in listed.items():
        body = {"doc_id": doc, "topics": [], "targets": targets}
        (summaries / f"{doc}.json").write_text(json.dumps(body))
        (summaries / f"{doc}.meta.json").write_text(json.dumps({"method": "m", "model": "x"}))
    path = tmp_path / "esg.db"
    build(path, tmp_path / "kpi", tmp_path / "entities", summaries)
    return path


THREE = ["nvidia_fy2024_sr", *DOCS]
TEXT = COMPARE | {"intent": "text", "metrics": []}


def test_a_question_about_targets_gets_each_companys_latest(with_targets: Path) -> None:
    facts = graph.gather_facts(TEXT | {"target_topics": ["climate"]}, THREE, with_targets)
    assert [f.text for f in facts] == [
        "[F1] Target, NVIDIA: Halve Scope 1 and 2 · level 50% · base year FY23 · by FY30"
        " · status new · NVIDIA, FY25 Sustainability Report, pp. 12, 39",
        "[F2] Target, Amazon: Net zero · level 50% · base year FY23 · by 2040 · status not stated"
        " · caution: 99 not found on the cited page · Amazon, 2025 Sustainability Report, p. 7",
    ]
    assert facts[0].doc_id == "nvidia_fy2025_sr" and facts[0].pages == (12, 39)
    assert graph.cautions(facts) == ["Amazon 2025: 99 not found on the cited page"]


def test_a_status_asked_for_and_a_company_without_such_a_target(with_targets: Path) -> None:
    route = TEXT | {"target_topics": ["climate", "water"], "target_statuses": ["not_met"]}
    texts = [f.text for f in graph.gather_facts(route, THREE, with_targets)]
    assert "Reuse water" in texts[0] and len(texts) == 2
    assert (
        "Amazon: no target with status not met listed on climate and emissions, water" in texts[1]
    )


def test_a_question_can_need_values_and_targets(with_targets: Path) -> None:
    route = COMPARE | {"companies": ["amazon"], "target_topics": ["climate"]}
    texts = [f.text for f in graph.gather_facts(route, THREE, with_targets)]
    assert "no value in its reports' KPI tables" in texts[0] and "[F2] Target, Amazon" in texts[1]


def test_more_targets_than_fit_are_counted(with_targets: Path, monkeypatch) -> None:
    monkeypatch.setattr(graph, "TARGETS_A_COMPANY", 1)
    route = TEXT | {"companies": ["nvidia"], "target_topics": ["climate", "water"]}
    texts = [f.text for f in graph.gather_facts(route, THREE, with_targets)]
    assert len(texts) == 2 and "NVIDIA: 1 more targets listed on" in texts[1]


def test_a_question_is_routed_to_a_kpi_and_never_to_a_check() -> None:
    fields = {"intent": "metric", "companies": [], "years": [], "target_topics": [],
              "target_statuses": []}  # fmt: skip
    route = graph.route_model(["nvidia_fy2025_sr"])
    assert route(metrics=["scope2_market"], **fields).metrics == ["scope2_market"]
    with pytest.raises(ValidationError):
        route(metrics=["scope2_location"], **fields)  # read as a check, answered from passages


def test_a_text_question_gets_no_facts(db: Path) -> None:
    assert graph.gather_facts(COMPARE | {"intent": "text"}, DOCS, db) == []


CHUNKS = [Chunk("nvidia_fy2025_sr:section:0", "nvidia_fy2025_sr", "section",
                "We cut emissions.", (11,), ("#/texts/1",), ())]  # fmt: skip


class Retriever:
    def search(self, question, k):
        return [CHUNKS[0].chunk_id]


class Model:
    """Routes as told and answers in turn from `answers`, recording the answer prompts."""

    def __init__(self, route: dict, answers: list[dict]) -> None:
        self.route, self.answers, self.prompts = route, answers, []

    def __call__(self, prompt, output, config):
        if output.__name__ == "Route":
            return output.model_validate(self.route)
        self.prompts.append(prompt)
        return output.model_validate(self.answers.pop(0))


def test_an_unverified_number_gets_one_retry(db: Path) -> None:
    model = Model(COMPARE, [
        {"answer": "Amazon emits most: about 16,000,000 t.", "found": True, "citations": ["F7"]},
        {"answer": "Amazon: 15.37 MMT CO2e (F5), NVIDIA 12,952 MT CO2e.", "found": True,
         "citations": ["F5", "F2", "C1"]},
    ])  # fmt: skip
    out = graph.answer_question("Who emits most?", DOCS, CHUNKS, Retriever(), db, ask=model)
    assert out.attempts == 2 and out.verified and out.unverified == ()
    assert "16000000" in model.prompts[1] and "## Your last answer" in model.prompts[1]
    assert out.citations == ("fact:amazon_fy2025_sr:scope1:2025",
                             "fact:nvidia_fy2025_sr:scope1:2025", CHUNKS[0].chunk_id)  # fmt: skip
    assert out.route["intent"] == "compare" and "[C1] (NVIDIA, FY25" in model.prompts[0]
    assert out.answer == "Amazon: 15.37 MMT CO2e, NVIDIA 12,952 MT CO2e."  # no "(F5)"


def test_values_of_the_text_are_ranked_again_in_one_unit(db: Path) -> None:
    water = [
        Chunk(
            "w",
            "nvidia_fy2025_sr",
            "section",
            "Water: 409,814 m³ (NVIDIA), 62,033 thousand m³ (Micron)",
            (31,),
            ("#/t",),
            (),
        )
    ]
    text = COMPARE | {"intent": "text", "metrics": []}
    values = "409,814 m³ (NVIDIA) and 62,033 thousand m³ (Micron)"
    wrong = {"answer": f"NVIDIA withdrew the most: {values}.", "found": True, "citations": ["C1"]}
    right = {"answer": f"Micron withdrew the most, 62,033,000 m³: {values}.", "found": True,
             "citations": ["C1"]}  # fmt: skip

    class Water:
        def search(self, question, k):
            return ["w"]

    model = Model(text, [wrong, right])
    out = graph.answer_question("Who withdrew the most?", DOCS, water, Water(), db, ask=model)
    assert "62,033 thousand m³ = 62,033,000 m3" in model.prompts[1]
    assert out.answer.startswith("Micron") and out.attempts == 2
    assert out.verified and out.unverified == ()  # the value code converted counts as given


def test_a_ranking_brings_the_values_it_ranks_as_sources(db: Path) -> None:
    said = {"answer": "Amazon emits most.", "found": True, "citations": ["F7"]}
    out = graph.answer_question("Who?", DOCS, CHUNKS, Retriever(), db, ask=Model(COMPARE, [said]))
    assert out.citations == ("ranking:scope1", "fact:nvidia_fy2025_sr:scope1:2025",
                             "fact:amazon_fy2025_sr:scope1:2025")  # fmt: skip


def test_an_answer_still_wrong_after_the_retry_is_marked(db: Path) -> None:
    wrong = {"answer": "About 16,000,000 t.", "found": True, "citations": ["F7"]}
    out = graph.answer_question("Who?", DOCS, CHUNKS, Retriever(), db,
                                ask=Model(COMPARE, [wrong, dict(wrong)]))  # fmt: skip
    assert out.attempts == 2 and not out.verified and out.unverified == ("16000000",)
    assert out.found and out.answer == "About 16,000,000 t."


def test_answering_again_and_retrying_a_call_are_set_apart(db: Path) -> None:
    wrong = {"answer": "About 16,000,000 t.", "found": True, "citations": ["F7"]}
    settings = graph.config() | {"answer_again": 0}
    out = graph.answer_question("Who?", DOCS, CHUNKS, Retriever(), db, settings,
                                ask=Model(COMPARE, [wrong]))  # fmt: skip
    assert out.attempts == 1 and settings["retries"] == 1


def test_a_change_runs_from_the_earlier_year_whatever_the_order_asked(db: Path) -> None:
    route = COMPARE | {"intent": "trend", "years": [2025, 2024], "companies": ["nvidia"]}
    texts = [f.text for f in graph.gather_facts(route, DOCS, db)]
    assert "NVIDIA 2024 to 2025: +8.9% (11,896 to 12,952 MT CO2e)" in texts[2]


def test_a_report_period_in_the_answer_counts_as_read(db: Path) -> None:
    said = {"answer": "NVIDIA's FY2025 runs from 2024-01-29 to 2025-01-26: 12,952 MT CO2e.",
            "found": True, "citations": ["F2"]}  # fmt: skip
    out = graph.answer_question("When?", DOCS, CHUNKS, Retriever(), db, ask=Model(COMPARE, [said]))
    assert out.verified and out.attempts == 1


def test_a_cut_off_answer_gets_one_retry(db: Path) -> None:
    model = Model(COMPARE, [
        {"answer": "Yes. NVIDIA states in its report that it", "found": True, "citations": ["C1"]},
        {"answer": "Yes. NVIDIA keeps matching 100%.", "found": True, "citations": ["C1"]},
    ])  # fmt: skip
    out = graph.answer_question("Will it keep it?", DOCS, CHUNKS, Retriever(), db, ask=model)
    assert out.attempts == 2 and out.answer == "Yes. NVIDIA keeps matching 100%."
    assert "stops mid-sentence" in model.prompts[1]


def test_two_reports_of_a_company_make_one_series(tmp_path: Path) -> None:
    records = [  # NVIDIA's FY25 report restated its FY24 Scope 1 (D95)
        kpi("nvidia_fy2024_sr", 2024, 14390, "MT CO2e", 14390, "14,390"),
        kpi("nvidia_fy2025_sr", 2024, 11896, "MT CO2e", 11896, "11,896"),
        kpi("nvidia_fy2025_sr", 2025, 12952, "MT CO2e", 12952, "12,952"),
        kpi("amazon_fy2025_sr", 2024, 15.13, "MMT CO2e", 15130000, "15.13", page=46),
    ]
    kpi_dir = tmp_path / "kpi"
    kpi_dir.mkdir()
    for doc in {r.doc_id for r in records}:
        lines = "".join(json.dumps(asdict(r)) + "\n" for r in records if r.doc_id == doc)
        (kpi_dir / f"{doc}.jsonl").write_text(lines)
    path = tmp_path / "esg.db"
    build(path, kpi_dir, tmp_path / "entities", tmp_path / "summaries")
    docs = ["nvidia_fy2024_sr", "nvidia_fy2025_sr", "amazon_fy2025_sr"]
    route = COMPARE | {"intent": "metric", "years": [2024]}
    texts = [f.text for f in graph.gather_facts(route, docs, path)]
    nvidia = next(t for t in texts if "NVIDIA 2024" in t)
    assert "NVIDIA 2024: 11,896 MT CO2e" in nvidia  # the newest report's value
    assert "· NVIDIA, FY25 Sustainability Report, p. 29" in nvidia
    assert "restated: NVIDIA, FY24 Sustainability Report gave 14,390 (p. 29)" in nvidia
    ranking = next(t for t in texts if "Ranking by" in t)
    assert ranking.count("NVIDIA") == 1  # one company, though two of its reports are in scope
    total = next(t for t in texts if "Sum of" in t)
    assert "26,026" not in total and "15,141,896" in total  # 15,130,000 + 11,896, not + 14,390


def test_an_answer_may_write_a_number_the_source_groups_with_spaces() -> None:
    source = "Total waste 1 811 947 1 564 810"
    assert verify.unsupported("Waste fell to 1,564,810 t.", source, "Waste?") == []


ONE = ["nvidia_fy2025_sr"]


def test_a_kpi_question_over_one_report_is_answered_from_the_database(db: Path) -> None:
    said = {"answer": "Up 8.9%, from 11,896 to 12,952 MT CO2e.", "found": True, "citations": ["F3"]}
    trend = COMPARE | {"intent": "trend", "years": [2024, 2025]}
    out = graph.answer_question("How did it change?", ONE, CHUNKS, Retriever(), db,
                                ask=Model(trend, [said]))  # fmt: skip
    assert out.verified  # and the two values the change was computed from are sources too
    assert out.citations == ("change:nvidia:scope1:2024:2025", "fact:nvidia_fy2025_sr:scope1:2024",
                             "fact:nvidia_fy2025_sr:scope1:2025")  # fmt: skip


def test_when_the_values_do_not_answer_one_report_its_passages_may(db: Path) -> None:
    """A metric near a KPI, such as an intensity, can be routed to the KPI."""
    none = {"answer": "The reports do not say.", "found": False, "citations": []}
    text = {"answer": "It fell by 64.8%.", "found": True, "citations": ["C1"]}
    out = graph.answer_question("Energy per revenue?", ONE, CHUNKS, Retriever(), db,
                                ask=Model(COMPARE, [none, text]))  # fmt: skip
    assert out.answer == "It fell by 64.8%." and out.citations == (CHUNKS[0].chunk_id,)
    assert out.unverified == ("64.8",)  # worked out by the model: still marked
    out = graph.answer_question("Scope 1?", ONE, CHUNKS, Retriever(), db,
                                ask=Model(COMPARE, [none, dict(none)]))  # fmt: skip
    assert not out.found


def test_a_trend_between_two_years_gives_the_years_between(tmp_path: Path) -> None:
    (tmp_path / "kpi").mkdir()
    rows = [kpi(ONE[0], y, v, "MT CO2e", v, str(v)) for y, v in ((2023, 1), (2024, 5), (2025, 3))]
    lines = "".join(json.dumps(asdict(r)) + "\n" for r in rows)
    (tmp_path / "kpi" / f"{ONE[0]}.jsonl").write_text(lines)
    path = tmp_path / "esg.db"
    build(path, tmp_path / "kpi", tmp_path / "entities", tmp_path / "summaries")
    route = COMPARE | {"intent": "trend", "years": [2023, 2025]}
    texts = [f.text for f in graph.gather_facts(route, ONE, path)]
    assert ["2023:" in texts[0], "2024:" in texts[1], "2025:" in texts[2]] == [True] * 3
    assert "2023 to 2025: +200.0%" in texts[3]
