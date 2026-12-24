"""GET /api/judged: the answers and summary bullets the jury judged (T180)."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from esg.api import app as api


def test_the_recorded_judgements_are_served_as_written(tmp_path: Path) -> None:
    judged = tmp_path / "judged"
    judged.mkdir()
    answers = {"runs": [{"id": "aaaaaaaa", "name": "pilot · chain · qwen"}],
               "answers": [{"run": "aaaaaaaa", "id": "q01", "jurors": {}}]}  # fmt: skip
    (judged / "answers.json").write_text(json.dumps(answers))
    client = TestClient(api.create_app(api.Settings(tmp_path / "esg.db", judged=judged)))
    body = client.get("/api/judged").json()
    assert body["answers"] == answers
    assert body["summary"] == {"runs": [], "bullets": []}  # its file is missing
    assert body["app"] == []  # no answer was put to the jury in the app


def test_without_a_record_the_lists_are_empty(tmp_path: Path) -> None:
    client = TestClient(api.create_app(api.Settings(judged=tmp_path / "none")))
    assert client.get("/api/judged").json() == {
        "answers": {"runs": [], "answers": []},
        "summary": {"runs": [], "bullets": []},
        "app": [],
    }
