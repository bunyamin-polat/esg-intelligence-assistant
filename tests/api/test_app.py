"""The web UI's backend over a small database: reports, compare, pages and ask; no network."""

import json
from dataclasses import asdict
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from esg.api import app as api
from esg.api import library
from esg.extraction.records import Observation
from esg.indexing.chunks import Chunk
from esg.qa import jury
from esg.qa.graph import Fact, GraphAnswer
from esg.storage.build_db import build

NVIDIA, AMD = "nvidia_fy2025_sr", "amd_fy2025_crr"
SHARE = "renewable_electricity_share"


def kpi(doc_id, year, value, unit, value_std, cell, page, flags=(), metric="scope1"):
    return Observation(doc_id=doc_id, metric=metric, fiscal_year=year, value=value, unit=unit,
                       value_std=value_std, page=page, element_id="#/tables/11", row=3,
                       col=2026 - year, bbox=(300.0, 120.0, 340.0, 130.0), cell_text=cell,
                       label="Scope 1", method="llm_mapper", flags=flags)  # fmt: skip


class Settings(api.Settings):
    def __init__(self, tmp: Path, pdf: Path) -> None:
        super().__init__(tmp / "esg.db", tmp / "chunks")
        self.pdf = pdf

    def pdf_of(self, doc_id: str) -> Path | None:
        return self.pdf


NOTE = "No KPIs read: 3 table cells write decimals with a comma"


class Unsearched:
    """The retriever of a test whose search steps are stubbed: the API hands it on, so the
    question never loads the machine's own index (T165)."""


TEXT = {"intent": "text", "metrics": [], "companies": [], "years": [],
        "target_topics": [], "target_statuses": []}  # fmt: skip


@pytest.fixture(autouse=True)
def nothing_in_the_database(monkeypatch) -> None:
    """The router finds no value to read, so one report is answered from its passages."""
    monkeypatch.setattr("esg.llm.ask", lambda prompt, output, config: output.model_validate(TEXT))


@pytest.fixture
def client(tmp_path: Path, make_pdf) -> TestClient:
    kpi_dir = tmp_path / "kpi"
    kpi_dir.mkdir()
    records = {
        NVIDIA: [kpi(NVIDIA, 2024, 11896, "MT CO2e", 11896, "11,896", 29),
                 kpi(NVIDIA, 2025, 12952, "MT CO2e", 12952, "12,952", 29),
                 kpi(NVIDIA, 2024, 76, "%", 76, "76%", 30, metric=SHARE),
                 kpi(NVIDIA, 2025, 100, "%", 100, "100%", 30, metric=SHARE)],
        AMD: [kpi(AMD, 2024, 15.13, "MMT CO2e", 15130000, "15.13", 46),
                 kpi(AMD, 2025, 15.37, "MMT CO2e", 15370000, "15.37", 46),
                 kpi(AMD, 2025, 99, "MMT CO2e", 99000000, "99", 91,
                     flags=("conflicting_values",)),
                 kpi(AMD, 2025, 3.74, "MMT CO2e", 3740000, "3.74", 46,
                     flags=("method_not_stated",), metric="scope2_market")],
        "nvidia_fy2024_sr": [kpi("nvidia_fy2024_sr", 2024, 14390, "MT CO2e", 14390, "14,390", 29)],
    }  # fmt: skip
    for doc_id, rows in records.items():
        lines = "".join(json.dumps(asdict(r)) + "\n" for r in rows)
        (kpi_dir / f"{doc_id}.jsonl").write_text(lines)
    (kpi_dir / "micron_fy2025_sr.jsonl").write_text("")
    (kpi_dir / "micron_fy2025_sr.meta.json").write_text(json.dumps({"note": NOTE}))
    build(tmp_path / "esg.db", kpi_dir, tmp_path / "entities", tmp_path / "summaries")
    chunks = tmp_path / "chunks"
    chunks.mkdir()
    (chunks / f"{NVIDIA}.jsonl").write_text("{}\n")
    pdf = make_pdf("report.pdf", ["Scope 1: 12,952", "page two"])
    return TestClient(api.create_app(Settings(tmp_path, pdf)))


def test_the_catalogue_lists_every_report_with_what_is_processed(client) -> None:
    reports = {r["doc_id"]: r for r in client.get("/api/reports").json()}
    assert len(reports) == 15 and {r["company"] for r in reports.values()} == {
        "nvidia", "amd", "micron",
    }  # fmt: skip
    assert reports[NVIDIA]["kpis"] == 4 and reports[NVIDIA]["indexed"]
    assert reports[NVIDIA]["coverage"] == ["E", "S", "G"]
    assert reports["micron_fy2025_sr"]["kpis"] == 0 and not reports["micron_fy2025_sr"]["indexed"]
    assert reports["micron_fy2025_sr"]["kpi_note"] == NOTE and reports[NVIDIA]["kpi_note"] is None
    assert reports[AMD]["period_end"] == "2025-12-27"


def test_a_report_kept_for_the_tests_is_not_in_the_app(client) -> None:
    doc = "amazon_fy2025_sr"  # in data/manifest.csv with `use` test
    assert client.get(f"/api/reports/{doc}").status_code == 404
    assert client.get("/api/compare", params={"metric": "scope1", "docs": [doc]}).status_code == 404
    asked = client.post("/api/ask", json={"question": "Scope 1?", "doc_ids": [doc]})
    assert asked.status_code == 404


def test_a_report_gives_its_kpis_with_the_year_before(client) -> None:
    report = client.get(f"/api/reports/{NVIDIA}").json()
    scope1, share = report["kpis_latest"]
    assert (scope1["value"], scope1["previous"], scope1["page"]) == (12952, 11896, 29)
    assert round(scope1["change_pct"], 1) == 8.9 and scope1["written"] == "12,952"
    assert scope1["change_pp"] is None
    assert (share["change_pct"], share["change_pp"]) == (None, 24)  # a share changes in points
    assert report["summary"] is None and report["standards"] == []
    assert client.get("/api/reports/nobody_fy2025_sr").status_code == 404


def test_compare_gives_each_report_its_series_in_the_standard_unit(client) -> None:
    out = client.get("/api/compare", params={"metric": "scope1", "docs": [NVIDIA, AMD]}).json()
    assert out["unit"] == "tCO2e"
    nvidia, amd = out["series"]
    assert [v["year"] for v in nvidia["values"]] == [2024, 2025]
    assert amd["values"][-1]["value_std"] == 15370000  # the flagged repeat gives way
    bad = client.get("/api/compare", params={"metric": "nope", "docs": [NVIDIA]})
    assert bad.status_code == 404


def test_a_flagged_value_keeps_its_warning_on_compare_and_the_overview(client) -> None:
    only = client.get("/api/compare", params={"metric": "scope2_market", "docs": [AMD]}).json()
    said = ["The table does not say whether this is market- or location-based"]
    assert only["series"][0]["values"][0]["warnings"] == said
    latest = client.get(f"/api/reports/{AMD}").json()["kpis_latest"]
    assert {k["metric"]: k["warnings"] for k in latest} == {"scope1": [], "scope2_market": said}


def test_a_page_comes_back_as_png_with_its_boxes(client) -> None:
    page = client.get(f"/api/reports/{NVIDIA}/pages/1", params={"box": ["10,10,60,30"]})
    assert page.status_code == 200 and page.headers["content-type"] == "image/png"
    assert page.content.startswith(b"\x89PNG")
    assert client.get(f"/api/reports/{NVIDIA}/pages/1", params={"box": ["1,2"]}).status_code == 422
    assert client.get(f"/api/reports/{NVIDIA}/pages/0").status_code == 404


def test_ask_answers_with_its_sources_and_refuses_unindexed_reports(client, monkeypatch) -> None:
    fact = Fact("fact:x", "[F1] Scope 1, NVIDIA FY2025: 12,952 MT CO2e", NVIDIA, ("#/tables/11",),
                (29,), 3, ((29, (300.0, 120.0, 340.0, 130.0)),),
                (("NVIDIA", 2025, "Another table gives a different value"),))  # fmt: skip
    chunk = Chunk("c1", NVIDIA, "section", "Scope 1: 12,952", (29,), ("#/tables/11",),
                  ((29, (1.0, 2.0, 3.0, 4.0)),))  # fmt: skip
    answer = GraphAnswer("q", "12,952 MT CO2e.", True, None, None, ("fact:x", "c1"),
                         ("fact:x", "c1"), "ctx", 2.5, route={"intent": "metric"},
                         sources={"fact:x": fact, "c1": chunk})  # fmt: skip
    from esg.qa import answer as chain
    from esg.qa import understand
    from esg.qa.understand import Understood

    monkeypatch.setattr(library, "index_of", lambda docs, chunk_dir: ([chunk], Unsearched()))
    monkeypatch.setattr(understand, "understand", lambda q, history, docs: Understood(q))
    monkeypatch.setattr(chain, "build_context", lambda *args: [chunk])
    monkeypatch.setattr(chain, "answer_from_context", lambda *a, **k: answer)
    out = client.post("/api/ask", json={"question": "Scope 1?", "doc_ids": [NVIDIA]}).json()
    assert out["system"] == "graph" and out["verified"]
    fact_out, passage = out["citations"]
    assert fact_out["kind"] == "fact" and fact_out["text"].startswith("Scope 1, NVIDIA")
    assert fact_out["boxes"] == [{"page": 29, "bbox": [300.0, 120.0, 340.0, 130.0]}]
    assert passage["kind"] == "passage" and passage["pages"] == [29]
    kept = jury.kept(out["answer_id"])  # kept with what it was given, for the jury
    assert kept is not None and (kept.context, kept.system) == ("ctx", "graph")
    assert kept.doc_ids == (NVIDIA,)
    assert out["cautions"] == ["NVIDIA 2025: Another table gives a different value"]
    refused = client.post("/api/ask", json={"question": "Scope 1?", "doc_ids": [AMD]})
    assert refused.status_code == 409
    assert client.post("/api/ask", json={"question": "", "doc_ids": [NVIDIA]}).status_code == 422


def test_a_question_may_ask_over_the_whole_library(client) -> None:
    docs = [f"nobody_fy{y}_sr" for y in range(2000, 2060)]
    out = client.post("/api/ask", json={"question": "Scope 1?", "doc_ids": docs})
    assert out.status_code == 404  # looked up one by one, not refused for their number


def test_a_question_is_answered_as_it_was_understood(client, monkeypatch) -> None:
    from esg.qa import answer as chain
    from esg.qa import understand
    from esg.qa.understand import Understood

    asked = {}

    def read(question, history, doc_ids):
        asked["history"] = history
        if "Python" in question:
            return Understood(question, "off_topic")
        return Understood("What were NVIDIA's Scope 1 emissions in 2025?" if history else question)

    def answer(question, docs, context, config, ask):
        asked["question"] = question
        return GraphAnswer(question, "12,952 MT CO2e.", True, None, None, (), (), "", 1.0)

    monkeypatch.setattr(library, "index_of", lambda docs, chunk_dir: ([], Unsearched()))
    monkeypatch.setattr(understand, "understand", read)
    monkeypatch.setattr(chain, "build_context", lambda *args: [])
    monkeypatch.setattr(chain, "answer_from_context", answer)
    turn = {"question": "NVIDIA's Scope 1?", "answer": "12,952 MT CO2e in FY25."}
    body = {"question": "and this year?", "doc_ids": [NVIDIA], "history": [turn]}
    out = client.post("/api/ask", json=body).json()
    assert out["understood_as"] == "What were NVIDIA's Scope 1 emissions in 2025?"
    assert asked["question"] == out["understood_as"] and not out["off_topic"]
    assert asked["history"][0].question == "NVIDIA's Scope 1?"
    alone = client.post("/api/ask", json={"question": "Scope 1?", "doc_ids": [NVIDIA]}).json()
    assert alone["understood_as"] is None  # asked as written
    asked.clear()
    code = {"question": "Write Python code to sort a list", "doc_ids": [NVIDIA]}
    off = client.post("/api/ask", json=code).json()
    assert off["off_topic"] and not off["found"] and off["citations"] == []
    assert off["answer_id"] is None  # nothing for a jury to judge
    assert "question" not in asked  # nothing was looked up


def test_the_stream_sends_each_step_then_the_answer(client, monkeypatch) -> None:
    import json

    from esg.qa import answer as chain
    from esg.qa import understand
    from esg.qa.understand import Understood

    chunk = Chunk("c1", NVIDIA, "section", "Scope 1: 12,952", (29,), ("#/tables/11",),
                  ((29, (1.0, 2.0, 3.0, 4.0)),))  # fmt: skip
    answer = GraphAnswer("q", "12,952 MT CO2e.", True, None, None, ("c1",), ("c1",), "ctx", 0.5,
                         sources={"c1": chunk})  # fmt: skip
    monkeypatch.setattr(library, "index_of", lambda docs, chunk_dir: ([chunk], Unsearched()))
    monkeypatch.setattr(understand, "understand", lambda q, history, docs: Understood(q))
    monkeypatch.setattr(chain, "build_context", lambda *args: [chunk])
    monkeypatch.setattr(chain, "answer_from_context", lambda *a, **k: answer)
    body = {"question": "Scope 1?", "doc_ids": [NVIDIA]}
    with client.stream("POST", "/api/ask/stream", json=body) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = [line for line in response.iter_lines() if line.startswith("data: ")]
    events = [json.loads(line.removeprefix("data: ")) for line in lines]
    steps = [e["step"] for e in events if e["type"] == "step"]
    assert steps[0] == "understand" and steps[-3:] == ["facts", "answer", "verify"]
    last = events[-1]
    assert last["type"] == "answer" and last["answer"] == "12,952 MT CO2e."
    assert last["citations"][0]["pages"] == [29] and last["understood_as"] is None
    refused = client.post("/api/ask/stream", json={"question": "Scope 1?", "doc_ids": [AMD]})
    assert refused.status_code == 409  # before any event


def test_a_failure_in_the_stream_is_sent_as_an_error(client, monkeypatch) -> None:
    from esg.qa import understand

    def down(*args):
        raise RuntimeError("the model is down")

    monkeypatch.setattr(library, "index_of", lambda docs, chunk_dir: ([], Unsearched()))
    monkeypatch.setattr(understand, "understand", down)
    body = {"question": "Scope 1?", "doc_ids": [NVIDIA]}
    text = client.post("/api/ask/stream", json=body).text
    assert '"type": "error"' in text and "the model is down" in text


def test_the_server_keeps_a_conversation_by_its_id(client, monkeypatch, tmp_path) -> None:
    from esg.qa import answer as chain
    from esg.qa import memory, understand
    from esg.qa.understand import Understood

    monkeypatch.setattr(memory, "PATH", tmp_path / "conversations.sqlite")
    heard = []

    def read(question, history, doc_ids):
        heard.append([t.question for t in history])
        return Understood(question)

    monkeypatch.setattr(library, "index_of", lambda docs, chunk_dir: ([], Unsearched()))
    monkeypatch.setattr(understand, "understand", read)
    monkeypatch.setattr(chain, "build_context", lambda *args: [])
    monkeypatch.setattr(chain, "answer_from_context", lambda question, *args, **kwargs: GraphAnswer(
        question, f"About {question}", True, None, None, (), (), "", 0.1))  # fmt: skip
    body = {"question": "Scope 1?", "doc_ids": [NVIDIA], "conversation_id": "c0ffee-1234"}
    client.post("/api/ask", json=body)
    client.post("/api/ask", json=body | {"question": "And in 2024?"})  # no history sent
    assert heard == [[], ["Scope 1?"]]
    kept = client.get("/api/conversations/c0ffee-1234").json()
    assert [t["question"] for t in kept["turns"]] == ["Scope 1?", "And in 2024?"]
    assert kept["turns"][1]["answer"] == "About And in 2024?"
    assert client.get("/api/conversations/unknown-0000").json()["turns"] == []
    bad = client.post("/api/ask", json=body | {"conversation_id": "../../etc"})
    assert bad.status_code == 422


def test_the_metrics_say_which_reports_give_a_value(client) -> None:
    metrics = {m["key"]: m for m in client.get("/api/metrics").json()}
    assert metrics["scope1"]["unit"] == "tCO2e" and "docs_with_values" not in metrics["scope1"]
    covered = {
        m["key"]: m for m in client.get("/api/metrics", params={"docs": [NVIDIA, AMD]}).json()
    }
    assert covered["scope1"]["docs_with_values"] == [AMD, NVIDIA]
    assert covered["scope3"]["docs_with_values"] == []


def test_two_reports_of_a_company_make_one_series(client) -> None:
    docs = [NVIDIA, "nvidia_fy2024_sr", AMD]
    out = client.get("/api/compare", params={"metric": "scope1", "docs": docs}).json()
    nvidia = next(s for s in out["series"] if s["company"] == "nvidia")
    assert len(out["series"]) == 2 and nvidia["doc_ids"] == [NVIDIA, "nvidia_fy2024_sr"]
    fy24 = next(v for v in nvidia["values"] if v["year"] == 2024)
    assert (fy24["value_std"], fy24["doc_id"], fy24["report_year"]) == (11896, NVIDIA, 2025)
    assert fy24["restated"] == [{"doc_id": "nvidia_fy2024_sr", "value_std": 14390,
                                 "written": "14,390", "page": 29, "report_year": 2024}]  # fmt: skip
