"""Unit tests for E26 SQLite tools, enriched workflow, and bounded LangGraph agent (offline)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from esg.eval import agent as eval_agent
from esg.indexing.chunks import Chunk
from esg.qa import agent as qa_agent
from esg.qa import tools
from esg.qa.answer import AnswerOutput


def _make_db(tmp_path: Path) -> Path:
    db = tmp_path / "esg.db"
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE documents (
            doc_id TEXT PRIMARY KEY, company TEXT, coverage_fiscal_year INTEGER
        );
        CREATE TABLE metric_observations (
            id INTEGER PRIMARY KEY, doc_id TEXT, metric TEXT, fiscal_year INTEGER,
            value REAL, unit TEXT, value_std REAL, unit_std TEXT, page INTEGER,
            element_id TEXT, row INTEGER, col INTEGER, bbox TEXT, cell_text TEXT,
            footnote TEXT, label TEXT, boundary TEXT, flags TEXT, combined_with TEXT,
            role TEXT
        );
        CREATE TABLE targets (
            id INTEGER PRIMARY KEY, doc_id TEXT, topic TEXT, goal TEXT,
            target_value TEXT, base_year TEXT, target_year TEXT, status TEXT, pages TEXT
        );
        CREATE TABLE entities (
            id INTEGER PRIMARY KEY, doc_id TEXT, label TEXT, name TEXT,
            aliases TEXT, pages TEXT, context TEXT
        );
        """
    )
    con.executemany(
        "INSERT INTO documents VALUES (?, ?, ?)",
        [("amazon_fy2025_sr", "amazon", 2025), ("nvidia_fy2025_sr", "nvidia", 2025)],
    )
    con.executemany(
        "INSERT INTO metric_observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            (
                1,
                "amazon_fy2025_sr",
                "scope1",
                2025,
                15.37,
                "MMT CO2e",
                15370000.0,
                "tCO2e",
                46,
                "#/tables/1",
                1,
                1,
                "[]",
                "15.37",
                None,
                "Scope 1",
                "ghg_protocol",
                "[]",
                "[]",
                "kpi",
            ),
            (
                2,
                "nvidia_fy2025_sr",
                "scope1",
                2025,
                12952.0,
                "MT CO2e",
                12952.0,
                "tCO2e",
                29,
                "#/tables/2",
                1,
                1,
                "[]",
                "12,952",
                None,
                "Scope 1",
                "ghg_protocol",
                "[]",
                "[]",
                "kpi",
            ),
        ],
    )
    con.executemany(
        "INSERT INTO targets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                1,
                "amazon_fy2025_sr",
                "climate",
                "Net-zero carbon emissions by 2040",
                "net-zero",
                "",
                "2040",
                "on_track",
                "[2, 5]",
            ),
            (
                2,
                "amazon_fy2025_sr",
                "nature",
                "100% deforestation-free soy",
                "100%",
                "",
                "",
                "not_met",
                "[25]",
            ),
            (
                3,
                "nvidia_fy2025_sr",
                "climate",
                "Reduce Scope 1 and 2 50% by FY30",
                "50%",
                "FY23",
                "FY30",
                "new",
                "[12]",
            ),
        ],
    )
    con.executemany(
        "INSERT INTO entities VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (
                1,
                "nvidia_fy2025_sr",
                "organization",
                "Science Based Targets initiative",
                json.dumps(["SBTi"]),
                "[12]",
                "validated targets",
            ),
        ],
    )
    con.commit()
    con.close()
    return db


class _DummyRetriever:
    def search(self, question: str, k: int) -> list[str]:
        return []


def test_query_targets_and_entities_return_grounded_facts(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    docs = ["amazon_fy2025_sr", "nvidia_fy2025_sr"]

    not_met = tools.query_targets(docs, status="not_met", db_path=db)
    assert len(not_met) == 1
    assert "soy" in not_met[0].text
    assert not_met[0].pages == (25,)

    sbti = tools.query_entities(docs, ["SBTi"], db_path=db)
    assert len(sbti) == 2  # summary + NVIDIA entity row
    assert "found in NVIDIA" in sbti[0].text
    assert "not found in Amazon" in sbti[0].text


def test_bounded_agent_executes_two_hop_plan_and_respects_max_steps(tmp_path: Path) -> None:
    db = _make_db(tmp_path)
    docs = ["amazon_fy2025_sr", "nvidia_fy2025_sr"]
    chunks: list[Chunk] = []

    step_calls = [
        qa_agent.AgentStepOutput(
            done=False,
            calls=[qa_agent.ToolCallSpec(tool="get_kpis", metrics=["scope1"], intent="compare")],
        ),
        qa_agent.AgentStepOutput(
            done=False,
            calls=[
                qa_agent.ToolCallSpec(tool="get_targets", companies=["amazon"], topics=["climate"])
            ],
        ),
        qa_agent.AgentStepOutput(done=True, calls=[]),
    ]
    plan_idx = 0

    def fake_ask(prompt: str, schema: type, cfg: dict[str, Any]) -> Any:
        nonlocal plan_idx
        if schema is qa_agent.AgentStepOutput:
            out = step_calls[plan_idx]
            plan_idx += 1
            return out
        assert "15.37" in prompt
        assert "2040" in prompt
        return AnswerOutput(
            answer=(
                "Amazon had the highest Scope 1 emissions at 15.37 MMT CO2e in 2025, "
                "and its net-zero target year is 2040."
            ),
            found=True,
            citations=["F1", "F4"],
        )

    ans = qa_agent.answer_agent(
        "Which company had the highest Scope 1 emissions, and what is its net-zero target year?",
        docs,
        chunks,
        _DummyRetriever(),
        db_path=db,
        ask=fake_ask,
        max_steps=3,
    )
    assert ans.found is True
    assert ans.verified is True
    assert ans.route["tool_steps"] == 2
    assert ans.route["tool_calls"] == 2
    assert "2040" in ans.answer


def test_multihop_benchmark_yaml_validates_and_scores() -> None:
    bench = eval_agent.load_multihop("esg5_multihop")
    assert len(bench.questions) == 15
    q_m06 = next(q for q in bench.questions if q.id == "m06")
    fake_ans = eval_agent.graph.GraphAnswer(
        question=q_m06.question,
        answer=(
            "Amazon had the highest Scope 1 emissions at 15.37 MMT CO2e "
            "and targets net-zero by 2040."
        ),
        found=True,
        value=None,
        unit=None,
        citations=(),
        context=(),
        context_text="Amazon 15.37 MMT CO2e, net-zero 2040",
        seconds=2.5,
        route={"tool_steps": 2, "tool_calls": 2},
        verified=True,
    )
    sc = eval_agent.score_multihop(q_m06, fake_ans)
    assert sc["correctness"] == pytest.approx(1.0)
    assert sc["numeric_faithfulness"] == pytest.approx(1.0)
