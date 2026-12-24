"""Stage `summarize`: reading pages, the number and page checks, merging targets, and both
methods end to end with a stubbed model."""

import json
import re
from collections import Counter

from esg.summarization import summaries as stage

DOC = "nvidia_fy2025_sr"
ELEMENTS = [
    {"element_id": "#/texts/1", "page": 11, "type": "section_header", "text": "## Emissions"},
    {"element_id": "#/texts/2", "page": 11, "type": "text",
     "text": "Scope 1 emissions were 12,952 MT CO2e in FY25."},
    {"element_id": "#/texts/3", "page": 11, "type": "figure_text", "text": "0% 20% 40%"},
    {"element_id": "#/texts/4", "page": 12, "type": "list_item",
     "text": "- To reduce absolute scope 1 and 2 emissions 50% by FY30"},
    {"element_id": "#/texts/5", "page": 13, "type": "text",
     "text": "We engaged suppliers comprising over 80% of category 1 emissions."},
]  # fmt: skip
PAGES = stage.page_texts(ELEMENTS)
TARGET = {"topic": "climate", "goal": "Reduce absolute scope 1 and 2 emissions 50%",
          "target_value": "50%", "base_year": "", "target_year": "FY30",
          "status": "not_stated", "progress": "", "pages": [12]}  # fmt: skip


def settings(method: str) -> dict:
    return stage.config() | {"method": method, "batch_words": 20}


def test_a_summary_reads_text_and_tables_but_not_figure_labels() -> None:
    assert list(PAGES) == [11, 12, 13]
    assert PAGES[11] == "## Emissions\nScope 1 emissions were 12,952 MT CO2e in FY25."


def test_pages_are_read_in_batches_of_consecutive_pages() -> None:
    pages = {1: "a " * 10, 2: "b " * 10, 3: "c " * 50, 4: "d"}
    assert stage.batches(pages, 25) == [[1, 2], [3], [4]]


def test_numbers_are_compared_without_thousands_separators_or_page_references() -> None:
    assert stage.numbers("36,000 employees in FY25, 2.5% turnover") == ["36000", "2025", "2.5"]
    assert stage.plain("Scope 1 was 12,952 MT (p. 29)") == "Scope 1 was 12,952 MT"
    assert stage.plain("Turnover was 2.5% [p. 5, 6, 16].") == "Turnover was 2.5%."
    assert stage.plain("Stays (FY25) and (Scope 3)") == "Stays (FY25) and (Scope 3)"
    assert stage.unverified("12952 MT in FY25, up 9%", PAGES[11]) == ["9"]


def test_a_fiscal_year_label_is_checked_as_its_year() -> None:
    assert stage.unverified("78,000 volunteer hours in FY25", "In fiscal year 2025, 78,000") == []
    assert stage.unverified("In fiscal year 2025", "FY 25 highlights") == []
    assert stage.unverified("Down 9% in FY2024", "FY24: down 9%") == []
    assert stage.unverified("Down 9% in FY24", "In fiscal year 2025, down 9%") == ["2024"]
    assert stage.numbers("FY25-26 and SFY25") == ["2025", "26", "25"]  # a label, not a word


def test_a_bullet_keeps_only_pages_it_may_cite_and_lists_numbers_not_on_them() -> None:
    stats: Counter = Counter()
    bullet = {"text": "Scope 1 was 12,952 MT CO2e in FY25, 50% below FY23 (p. 11).",
              "pages": [11, 40]}  # fmt: skip
    checked = stage.check_bullet(bullet, PAGES, {11, 12}, stats)
    assert checked == {
        "text": "Scope 1 was 12,952 MT CO2e in FY25, 50% below FY23.",
        "pages": [11],
        "unverified": ["50", "2023"],
    }
    assert stats["bullet_page_not_read"] == 1
    assert stage.check_bullet({"text": "x", "pages": [40]}, PAGES, {11}, stats) is None
    assert stats["bullet_without_page"] == 1


def test_a_target_stated_on_two_pages_is_one_target() -> None:
    stats: Counter = Counter()
    first = stage.check_target(TARGET, PAGES, {12}, stats)
    again = TARGET | {"goal": "Halve scope 1 and 2", "status": "new", "pages": [11]}
    second = stage.check_target(again, PAGES, {11}, stats)
    other = stage.check_target(TARGET | {"target_year": "FY40", "pages": [11]}, PAGES, {11}, stats)
    merged = stage.merge_targets([second, first, other], PAGES)
    assert len(merged) == 2
    assert merged[0]["pages"] == [11, 12] and merged[0]["status"] == "new"
    assert merged[0]["goal"] == TARGET["goal"]  # the longer wording
    assert second["unverified"] == ["50", "2030"]  # page 11 states neither ...
    assert merged[0]["unverified"] == []  # ... page 12, which the merged target cites, does
    assert merged[1]["unverified"] == ["50", "2040"]  # "scope 1 and 2" is on page 11


class FakeModel:
    """Answers by the output schema's name, and records each prompt."""

    def __init__(self, answers: dict[str, list[dict]]) -> None:
        self.answers = answers
        self.prompts: list[tuple[str, str]] = []

    def __call__(self, prompt, output, config):
        self.prompts.append((output.__name__, prompt))
        queue = self.answers[output.__name__]
        return output.model_validate(queue.pop(0)) if queue else None


def test_map_reduce_takes_notes_per_batch_and_writes_each_topic_from_them() -> None:
    model = FakeModel({
        "Notes": [
            {"notes": [{"topic": "climate", "text": "Scope 1 was 12,952 MT CO2e.", "page": 11},
                       {"topic": "water", "text": "Off-batch note.", "page": 13}],
             "targets": []},
            {"notes": [], "targets": [TARGET]},
            {"notes": [{"topic": "supply_chain", "text": "Over 80% engaged.", "page": 13}],
             "targets": []},
        ],
        "Section": [
            {"state": [{"text": "Scope 1 was 12,952 MT CO2e in FY25.", "pages": [11]}],
             "targets": [{"text": "Halve scope 1 and 2 by FY30.", "pages": [12, 13]}]},
            {"state": [{"text": "Suppliers over 80% engaged.", "pages": [11]}], "targets": []},
        ],
    })  # fmt: skip
    summary, stats = stage.summarize(DOC, ELEMENTS, settings("map_reduce"), model)
    assert [name for name, _ in model.prompts] == ["Notes"] * 3 + ["Section"] * 2
    assert "[p. 11]" in model.prompts[0][1] and "[p. 12]" not in model.prompts[0][1]
    assert stats["note_page_not_read"] == 1  # page 13 was not in the first batch
    (climate,) = summary["topics"]  # supply chain's one bullet cited a page none of its notes did
    assert climate["title"] == "Climate and emissions"
    assert climate["targets"] == [
        {"text": "Halve scope 1 and 2 by FY30.", "pages": [12], "unverified": []}
    ]
    assert stats["bullet_without_page"] == 1 and stats["bullet_page_not_read"] == 2
    assert summary["targets"][0]["target_year"] == "FY30"


def test_whole_writes_the_summary_in_one_call_in_the_template_order() -> None:
    bullet = {"text": "Scope 1 was 12,952 MT CO2e.", "pages": [11]}
    model = FakeModel({
        "Summary": [{
            "sections": [
                {"topic": "supply_chain", "state": [{"text": "Over 80%.", "pages": [13]}],
                 "targets": []},
                {"topic": "climate", "state": [bullet], "targets": []},
                {"topic": "climate", "state": [bullet], "targets": []},
                {"topic": "water", "state": [{"text": "None cited.", "pages": [99]}],
                 "targets": []},
            ],
            "targets": [TARGET, TARGET | {"pages": [11]}],
        }],
    })  # fmt: skip
    summary, stats = stage.summarize(DOC, ELEMENTS, settings("whole"), model)
    assert len(model.prompts) == 1 and "[p. 13]" in model.prompts[0][1]
    assert [t["topic"] for t in summary["topics"]] == ["climate", "supply_chain"]
    assert stats["topic_repeated"] == 1 and stats["bullet_without_page"] == 1
    assert [t["pages"] for t in summary["targets"]] == [[11, 12]]


def test_an_unparsed_answer_leaves_its_part_out() -> None:
    model = FakeModel({"Summary": []})
    summary, stats = stage.summarize(DOC, ELEMENTS, settings("whole"), model)
    assert summary["topics"] == [] and stats["invalid_output"] == 1


def test_an_answer_that_does_not_parse_is_asked_once_more_a_little_warmer() -> None:
    """T186: a batch looping on spaces to its bound at temperature 0 answers at 0.3."""
    note = {"notes": [{"topic": "climate", "text": "Scope 1 was 12,952 MT CO2e.", "page": 11}],
            "targets": []}  # fmt: skip
    section = {"state": [{"text": "Scope 1 was 12,952 MT CO2e in FY25.", "pages": [11]}],
               "targets": []}  # fmt: skip
    temperatures = []

    def model(prompt, output, config):
        temperatures.append((output.__name__, config["temperature"]))
        if config["temperature"] == 0:
            return None if output.__name__ == "Notes" else output.model_validate(section)
        return output.model_validate(note)

    summary, stats = stage.summarize(DOC, ELEMENTS, settings("map_reduce") | {"batch_words": 999},
                                     model)  # fmt: skip
    assert temperatures[:2] == [("Notes", 0), ("Notes", stage.RETRY_TEMPERATURE)]
    assert stats["asked_warmer"] == 1 and stats["invalid_output"] == 0
    assert summary["topics"][0]["state"][0]["text"] == "Scope 1 was 12,952 MT CO2e in FY25."
    assert ("Section", stage.RETRY_TEMPERATURE) not in temperatures  # it parsed: not asked again


def test_an_answer_that_never_parses_is_asked_with_each_seed_and_counted_once() -> None:
    calls = []

    def model(prompt, output, config):
        calls.append((config["temperature"], config["seed"]))

    summary, stats = stage.summarize(DOC, ELEMENTS, settings("whole"), model)
    warm = stage.RETRY_TEMPERATURE
    assert calls == [(0, 42), (warm, 43), (warm, 44)] and stats["invalid_output"] == 1
    assert summary["topics"] == [] and stats["asked_warmer"] == 2


def test_a_report_is_summarized_once_until_its_inputs_change(tmp_path, monkeypatch) -> None:
    clean = tmp_path / "clean"
    clean.mkdir()
    lines = "".join(json.dumps(e) + "\n" for e in ELEMENTS)
    (clean / f"{DOC}.jsonl").write_text(lines, encoding="utf-8")
    model = FakeModel({"Summary": [{"sections": [], "targets": [TARGET]}]})
    monkeypatch.setattr(stage.llm, "ask", model)
    summary, meta = stage.summarize_report(DOC, clean, settings("whole"))
    assert meta["n_targets"] == 1 and meta["method"] == "whole"
    out = tmp_path / "summaries"
    stage.write_outputs(DOC, summary, meta, out)
    assert stage.read_summary(DOC, out)["targets"][0]["goal"] == TARGET["goal"]
    assert stage.is_up_to_date(DOC, out, clean)
    (clean / f"{DOC}.jsonl").write_text(lines + "\n", encoding="utf-8")
    assert not stage.is_up_to_date(DOC, out, clean)


def test_batches_and_topics_written_in_parallel_give_the_same_summary(monkeypatch) -> None:
    def ask(prompt, output, config):  # answers from the prompt, whatever order the calls run in
        if output.__name__ == "Notes":
            read = [int(p) for p in re.findall(r"\[p\. (\d+)\]", prompt)]
            topic = "climate" if 11 in read or 12 in read else "supply_chain"
            return output(notes=[{"topic": topic, "text": f"Note on page {p}.", "page": p}
                                 for p in read], targets=[])  # fmt: skip
        cited = sorted({int(p) for p in re.findall(r"\(p\. (\d+)\)", prompt)})
        return output(state=[{"text": f"From pages {cited}.", "pages": cited}], targets=[])

    def run(workers: str) -> tuple:
        monkeypatch.setenv("ESG_LLM_PARALLEL_CALLS", workers)
        summary, stats = stage.summarize(DOC, ELEMENTS, settings("map_reduce"), ask)
        return summary, stats

    sequential, parallel = run("1"), run("4")
    assert sequential == parallel
    assert parallel[0]["topics"] and parallel[1]["calls"] == sequential[1]["calls"] > 1


def test_the_call_pins_providers_and_thinking_only_when_the_config_names_them() -> None:
    pins = ("providers", "reasoning_effort")
    model = {k: v for k, v in stage.config()["model"].items() if k not in pins}
    plain = stage.run_config(settings("map_reduce") | {"model": model})
    assert "providers" not in plain and "reasoning_effort" not in plain  # the API default

    pinned = stage.run_config(settings("map_reduce"))  # configs/summary.yaml names them (E31)
    assert pinned["providers"] == ["deepinfra/fp8", "wafer/fp8"]
    assert pinned["reasoning_effort"] == "none"


def test_a_source_that_groups_thousands_with_spaces_writes_the_number() -> None:
    source = "Energy consumption (gigajoules) 82 779 476 80 131 120 76 824 313"
    assert stage.unverified("Energy use was 76,824,313 GJ in 2023.", source) == ["2023"]


def test_a_changed_number_check_runs_again_without_the_model(tmp_path, monkeypatch) -> None:
    clean = tmp_path / "clean"
    clean.mkdir()
    (clean / f"{DOC}.jsonl").write_text("".join(json.dumps(e) + "\n" for e in ELEMENTS))
    model = FakeModel({"Summary": [{"sections": [], "targets": [TARGET]}]})
    monkeypatch.setattr(stage.llm, "ask", model)
    summary, meta = stage.summarize_report(DOC, clean, settings("whole"))
    out = tmp_path / "summaries"
    summary["targets"][0]["unverified"] = ["50"]  # as an older check found it
    stage.write_outputs(DOC, summary, meta, out)
    assert stage.is_up_to_date(DOC, out, clean) and stage.is_checked(DOC, out)

    def no_model(*args, **kwargs):
        raise AssertionError("the model was asked")

    monkeypatch.setattr(stage.llm, "ask", no_model)
    monkeypatch.setattr(stage.check, "fingerprint", lambda: "a newer check")
    assert not stage.is_checked(DOC, out)
    assert stage.main(["--docs", DOC], out_dir=out, clean_dir=clean) == 0
    stored = stage.read_summary(DOC, out)
    assert stored["targets"][0]["unverified"] == []  # page 12 writes 50 and FY30
    assert stored["targets"][0]["goal"] == TARGET["goal"]  # the model's text is kept
    assert stage.is_checked(DOC, out)
    assert stage.main(["--docs", DOC], out_dir=out, clean_dir=clean) == 0  # now up to date
