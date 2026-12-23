"""POST /api/feedback: a reader's mark on an answer (T175)."""

from pathlib import Path

from fastapi.testclient import TestClient

from esg.api import app as api
from esg.qa import feedback

MARK = {
    "verdict": "wrong", "question": "and in 2024?", "answer": "The report does not say.",
    "understood_as": "What were NVIDIA's Scope 1 emissions in FY24?", "found": False,
    "doc_ids": ["nvidia_fy2025_sr"], "sources": [{"doc_id": "nvidia_fy2025_sr", "page": 29}],
    "conversation_id": "0b6f6c1e-5f2a-4c1e-9a77-1d2e3f4a5b6c", "note": "  p. 29 gives it  ",
}  # fmt: skip


def test_a_mark_is_kept_with_its_answer_and_sources(tmp_path: Path) -> None:
    path = tmp_path / "feedback.sqlite"
    client = TestClient(api.create_app(api.Settings(tmp_path / "esg.db", feedback=path)))
    assert client.post("/api/feedback", json=MARK).json() == {"id": 1}
    kept = feedback.marks(path)[0]
    assert (kept["verdict"], kept["note"], kept["conversation_id"]) == (
        "wrong", "p. 29 gives it", MARK["conversation_id"],
    )  # fmt: skip
    assert kept["sources"] == MARK["sources"]


def test_a_mark_must_be_right_or_wrong_and_name_a_report(tmp_path: Path) -> None:
    client = TestClient(api.create_app(api.Settings(feedback=tmp_path / "f.sqlite")))
    assert client.post("/api/feedback", json=MARK | {"verdict": "maybe"}).status_code == 422
    assert client.post("/api/feedback", json=MARK | {"doc_ids": []}).status_code == 422
    assert client.post("/api/feedback", json=MARK | {"note": "x" * 1001}).status_code == 422
    assert not (tmp_path / "f.sqlite").exists()
