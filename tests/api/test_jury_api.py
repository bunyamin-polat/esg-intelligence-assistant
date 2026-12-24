"""POST /api/answers/{id}/jury: ask the jury about an answer of the app (T180)."""

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from esg.api import app as api
from esg.extraction import llm
from esg.qa import jury


class Settings(api.Settings):
    def __init__(self, tmp: Path, key: bool) -> None:
        super().__init__(tmp / "esg.db", jury=tmp / "jury.sqlite")
        self.key = key

    def has_key(self) -> bool:
        return self.key


def judged(prompt: str, output: type, config: dict[str, Any]) -> jury.Judgment:
    judged.calls += 1  # type: ignore[attr-defined]
    return jury.Judgment(claims=[], faithfulness="supported", relevancy="relevant")


def test_the_jury_is_asked_once_and_its_verdict_kept(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(tmp_path, key=True)
    answer_id = jury.keep("Scope 1?", "12,952 MT CO2e.", True, ["nvidia_fy2025_sr"], "chain",
                          "[C1] Scope 1: 12,952", settings.jury)  # fmt: skip
    judged.calls = 0  # type: ignore[attr-defined]
    monkeypatch.setattr(llm, "ask", judged)
    client = TestClient(api.create_app(settings))
    first = client.post(f"/api/answers/{answer_id}/jury").json()
    assert first["faithfulness"] == "supported" and first["complete"] and not first["cached"]
    assert set(first["jurors"]) == {"gpt-6.2-sol", "gemini-4-hydrogen", "claude-sonnet-5.5"}
    settings.key = False  # a kept verdict needs no key and calls no model
    again = client.post(f"/api/answers/{answer_id}/jury").json()
    assert again["cached"] and again["jurors"] == first["jurors"]
    assert judged.calls == 3  # type: ignore[attr-defined]
    (listed,) = client.get("/api/judged").json()["app"]  # on the Evaluation page
    assert listed["answer_id"] == answer_id and listed["faithfulness"] == "supported"


def test_an_unknown_answer_or_a_missing_key_is_refused(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(tmp_path, key=False)
    monkeypatch.setattr(llm, "ask", judged)
    client = TestClient(api.create_app(settings))
    assert client.post("/api/answers/0123abcd/jury").status_code == 404
    answer_id = jury.keep("q?", "a", True, ["nvidia_fy2025_sr"], "chain", "ctx", settings.jury)
    refused = client.post(f"/api/answers/{answer_id}/jury")
    assert refused.status_code == 409 and "OPENROUTER_API_KEY" in refused.json()["detail"]
