"""Uploading a PDF through the API: inspect, confirm, build in the background; no models run."""

import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from esg.api import app as api
from esg.api import library

DETAILS = {
    "company_name": "Acme AG", "fiscal_year": 2024, "period_start": "2024-01-01",
    "period_end": "2024-12-31", "report_title": "Acme Sustainability Report 2024",
    "report_type": "sustainability", "coverage": ["E", "S"],
}  # fmt: skip


class Settings(api.Settings):
    """Everything under tmp; building a report only records the stages."""

    def __init__(self, tmp: Path) -> None:
        super().__init__(
            db_path=tmp / "esg.db", chunk_dir=tmp / "chunks", processed=tmp / "processed",
            uploads=tmp / "uploads", raw_root=tmp / "raw", registry=tmp / "registry.csv",
        )  # fmt: skip
        self.built: list[str] = []
        self.release = threading.Event()
        self.release.set()
        self.key = True

    def has_key(self) -> bool:
        return self.key

    def stage_names(self, gates: bool = False) -> list[str]:
        return (
            ["download", "register", "validate", "parse", "build_db"]
            if gates
            else ["parse", "build_db"]
        )

    def run_document(self, doc_id: str, gates: bool, on_stage) -> None:
        self.release.wait(5)
        for name in self.stage_names(gates):
            on_stage(name, "running")
            on_stage(name, "done")
        self.built.append(doc_id)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path)


@pytest.fixture
def client(settings: Settings) -> TestClient:
    return TestClient(api.create_app(settings))


def finished(client: TestClient, doc_id: str) -> dict:
    for _ in range(200):
        job = client.get(f"/api/jobs/{doc_id}").json()
        if job["state"] not in ("queued", "running"):
            return job
        time.sleep(0.01)
    raise AssertionError("the job did not finish")


def test_a_new_report_is_inspected_added_and_built(client, settings, make_pdf) -> None:
    pdf = make_pdf("acme.pdf", ["Acme AG Sustainability Report 2024", "Scope 1"]).read_bytes()
    seen = client.post("/api/uploads", content=pdf, headers={"Content-Type": "application/pdf"})
    assert seen.status_code == 200
    body = seen.json()
    assert body["duplicate"] is None and body["pages"] == 2
    assert body["guess"]["fiscal_year"] == 2024 and body["guess"]["company_name"] == ""

    added = client.post(f"/api/uploads/{body['upload_id']}", json=DETAILS)
    assert added.status_code == 202
    assert added.json()["doc_id"] == "acme_fy2024_upload"
    job = finished(client, "acme_fy2024_upload")
    assert job["state"] == "done"
    assert [(s["name"], s["state"]) for s in job["stages"]] == [
        ("parse", "done"),
        ("build_db", "done"),
    ]
    assert settings.built == ["acme_fy2024_upload"]

    reports = {r["doc_id"]: r for r in client.get("/api/reports").json()}
    acme = reports["acme_fy2024_upload"]
    assert (acme["source"], acme["company_name"], acme["coverage"]) == (
        "upload",
        "Acme AG",
        ["E", "S"],
    )
    assert acme["pages"] == 2
    assert client.get("/api/reports/acme_fy2024_upload/pages/1").status_code == 200

    again = client.post("/api/uploads", content=pdf).json()
    assert again["duplicate"]["doc_id"] == "acme_fy2024_upload"
    assert not list((settings.uploads / "incoming").glob("*.pdf"))  # nothing left waiting


def test_rejects_files_and_details_it_cannot_use(client, make_pdf) -> None:
    not_pdf = client.post("/api/uploads", content=b"hello")
    assert (not_pdf.status_code, not_pdf.json()["detail"]) == (422, "not a PDF file")
    assert client.post("/api/uploads/" + "a" * 64, json=DETAILS).status_code == 404
    pdf = make_pdf("acme.pdf", ["Acme AG Report 2024"]).read_bytes()
    upload_id = client.post("/api/uploads", content=pdf).json()["upload_id"]
    backwards = DETAILS | {"period_start": "2025-01-01"}
    assert client.post(f"/api/uploads/{upload_id}", json=backwards).status_code == 422
    assert (
        client.post(f"/api/uploads/{upload_id}", json=DETAILS | {"coverage": []}).status_code == 422
    )


def test_a_report_added_again_while_it_is_built_is_one_job(client, settings, make_pdf) -> None:
    pdf = make_pdf("acme.pdf", ["Acme AG Report 2024"]).read_bytes()
    upload_id = client.post("/api/uploads", content=pdf).json()["upload_id"]
    settings.release.clear()
    assert client.post(f"/api/uploads/{upload_id}", json=DETAILS).status_code == 202
    again = client.post("/api/reports/acme_fy2024_upload/process")
    assert again.status_code == 202 and again.json()["state"] in ("queued", "running")
    settings.release.set()
    assert finished(client, "acme_fy2024_upload")["state"] == "done"
    assert client.post("/api/reports/acme_fy2024_upload/process").status_code == 202
    assert client.get("/api/jobs/nobody_fy2025_sr").status_code == 404


def test_building_a_report_empties_the_cached_indexes(monkeypatch) -> None:
    import esg.pipeline

    cleared = []
    monkeypatch.setattr(esg.pipeline, "run_document", lambda doc_id, on_stage, gates: None)
    monkeypatch.setattr(library.index_of, "cache_clear", lambda: cleared.append(True))
    api.Settings().run_document("nvidia_fy2022_upload", False, lambda name, state: None)
    assert cleared == [True]  # the next question builds the index again, with the new report


def test_an_upload_can_be_taken_out_of_the_library_again(client, settings, make_pdf,
                                                          monkeypatch) -> None:  # fmt: skip
    from esg.indexing import index
    from esg.ingestion import remove
    from esg.storage import build_db

    pdf = make_pdf("acme.pdf", ["Acme AG Sustainability Report 2024", "Scope 1"]).read_bytes()
    upload_id = client.post("/api/uploads", content=pdf).json()["upload_id"]
    client.post(f"/api/uploads/{upload_id}", json=DETAILS)
    finished(client, "acme_fy2024_upload")
    built = settings.uploads.parent / "kpi"
    built.mkdir()
    (built / "acme_fy2024_upload.jsonl").write_text("{}\n")

    class Store:
        def get(self, where, include):
            return {"ids": ["acme_fy2024_upload:section:0"]}

        def delete(self, ids):
            pass

    rebuilt = []
    monkeypatch.setattr(remove, "stage_folders", lambda: [built])
    monkeypatch.setattr(index, "store", lambda: Store())
    monkeypatch.setattr(build_db, "build", lambda db_path: rebuilt.append(db_path))
    out = client.delete("/api/reports/acme_fy2024_upload").json()
    assert out == {"doc_id": "acme_fy2024_upload", "whole": True, "files": 1, "vectors": 1}
    assert rebuilt == [settings.db_path]
    assert "acme_fy2024_upload" not in {r["doc_id"] for r in client.get("/api/reports").json()}
    assert not list(settings.raw_root.rglob("acme_fy2024_upload.pdf"))
    assert client.delete("/api/reports/acme_fy2024_upload").status_code == 404


def test_nothing_is_taken_out_while_a_report_is_being_built(client, settings, make_pdf) -> None:
    pdf = make_pdf("acme.pdf", ["Acme AG Sustainability Report 2024", "Scope 1"]).read_bytes()
    upload_id = client.post("/api/uploads", content=pdf).json()["upload_id"]
    settings.release.clear()  # the build waits
    client.post(f"/api/uploads/{upload_id}", json=DETAILS)
    refused = client.delete("/api/reports/nvidia_fy2025_sr")
    assert refused.status_code == 409 and "acme_fy2024_upload" in refused.json()["detail"]
    settings.release.set()
    finished(client, "acme_fy2024_upload")


def test_a_catalogue_report_not_downloaded_yet_is_downloaded_first(client, settings) -> None:
    settings.release.clear()
    first = client.post("/api/reports/nvidia_fy2025_sr/process")
    assert first.status_code == 202
    assert [s["name"] for s in first.json()["stages"]][:3] == ["download", "register", "validate"]
    second = client.post("/api/reports/nvidia_fy2024_sr/process").json()
    jobs = client.get("/api/jobs").json()
    assert [j["doc_id"] for j in jobs] == ["nvidia_fy2025_sr", "nvidia_fy2024_sr"]
    assert second["state"] == "queued"

    refused = client.delete("/api/reports/nvidia_fy2023_crr")
    assert refused.status_code == 409  # nothing is taken out while builds wait

    assert client.delete("/api/jobs/nvidia_fy2024_sr").json()["state"] == "cancelled"
    assert client.delete("/api/jobs/nvidia_fy2025_sr").status_code == 409  # being built
    assert client.delete("/api/jobs/nvidia_fy2023_crr").status_code == 404
    settings.release.set()
    assert finished(client, "nvidia_fy2025_sr")["state"] == "done"
    assert settings.built == ["nvidia_fy2025_sr"]


def test_nothing_is_built_without_a_key(client, settings, make_pdf) -> None:
    settings.key = False
    assert client.get("/api/status").json() == {"key": False}
    refused = client.post("/api/reports/nvidia_fy2025_sr/process")
    assert refused.status_code == 409 and "OPENROUTER_API_KEY" in refused.json()["detail"]
    pdf = make_pdf("acme.pdf", ["Acme AG Report 2024"]).read_bytes()
    upload_id = client.post("/api/uploads", content=pdf).json()["upload_id"]
    assert client.post(f"/api/uploads/{upload_id}", json=DETAILS).status_code == 409
    assert client.get("/api/jobs").json() == []
    settings.key = True
    assert client.get("/api/status").json() == {"key": True}


def test_an_upload_without_its_pdf_cannot_be_built(client, settings, make_pdf) -> None:
    pdf = make_pdf("acme.pdf", ["Acme AG Report 2024"]).read_bytes()
    upload_id = client.post("/api/uploads", content=pdf).json()["upload_id"]
    client.post(f"/api/uploads/{upload_id}", json=DETAILS)
    finished(client, "acme_fy2024_upload")
    next(settings.raw_root.rglob("acme_fy2024_upload.pdf")).unlink()
    refused = client.post("/api/reports/acme_fy2024_upload/process")
    assert refused.status_code == 409 and "upload it again" in refused.json()["detail"]
