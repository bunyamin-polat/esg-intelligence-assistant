"""The API serving the built web app, as in the Docker image."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from esg.api import app as api


@pytest.fixture
def client(tmp_path: Path) -> TestClient:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<div id=root></div>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("not for the web", encoding="utf-8")
    settings = api.Settings(tmp_path / "esg.db", tmp_path / "chunks", web_dist=dist)
    return TestClient(api.create_app(settings))


def test_serves_the_app_and_its_files(client) -> None:
    assert client.get("/").text == "<div id=root></div>"
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.get("/reports/nvidia_fy2025_sr").text == "<div id=root></div>"  # a screen


def test_the_api_comes_first(client) -> None:
    assert client.get("/api/health").json() == {"status": "ok"}
    assert client.get("/api/nothing").status_code == 404


def test_serves_nothing_outside_the_app(client) -> None:
    assert "not for the web" not in client.get("/..%2Fsecret.txt").text


def test_needs_a_built_app(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="no built web app"):
        api.create_app(api.Settings(tmp_path / "esg.db", tmp_path, web_dist=tmp_path / "none"))
