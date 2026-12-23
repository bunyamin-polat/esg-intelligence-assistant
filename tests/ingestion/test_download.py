from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from esg.ingestion.download import DownloadError, download_pdf, is_pdf_file

PDF_BYTES = b"%PDF-1.7\n% test file\n"
URL = "https://reports.example.com/report.pdf"


def client_returning(*responses: httpx.Response) -> tuple[httpx.Client, list[int]]:
    """Client that answers with `responses` in order and records each request."""
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return responses[min(len(calls), len(responses)) - 1]

    return httpx.Client(transport=httpx.MockTransport(handler)), calls


no_sleep: Callable[[float], None] = lambda _seconds: None  # noqa: E731


def test_downloads_a_pdf(tmp_path: Path) -> None:
    client, calls = client_returning(httpx.Response(200, content=PDF_BYTES))
    dest = tmp_path / "official" / "report.pdf"
    download_pdf(client, URL, dest, sleep=no_sleep)
    assert dest.read_bytes() == PDF_BYTES
    assert not (tmp_path / "official" / "report.pdf.part").exists()
    assert len(calls) == 1


def test_retries_server_errors_then_succeeds(tmp_path: Path) -> None:
    client, calls = client_returning(
        httpx.Response(503), httpx.Response(503), httpx.Response(200, content=PDF_BYTES)
    )
    download_pdf(client, URL, tmp_path / "report.pdf", sleep=no_sleep)
    assert len(calls) == 3


def test_gives_up_after_the_retry_budget(tmp_path: Path) -> None:
    client, calls = client_returning(httpx.Response(500))
    with pytest.raises(DownloadError, match="after 3 attempts"):
        download_pdf(client, URL, tmp_path / "report.pdf", sleep=no_sleep)
    assert len(calls) == 3


def test_client_errors_fail_without_retry(tmp_path: Path) -> None:
    client, calls = client_returning(httpx.Response(404))
    with pytest.raises(DownloadError, match="HTTP 404"):
        download_pdf(client, URL, tmp_path / "report.pdf", sleep=no_sleep)
    assert len(calls) == 1


def test_rejects_responses_that_are_not_pdfs(tmp_path: Path) -> None:
    client, _ = client_returning(httpx.Response(200, content=b"<html>Search</html>"))
    dest = tmp_path / "report.pdf"
    with pytest.raises(DownloadError, match="did not return a PDF"):
        download_pdf(client, URL, dest, sleep=no_sleep)
    assert not dest.exists()
    assert not dest.with_name("report.pdf.part").exists()


def test_is_pdf_file(tmp_path: Path) -> None:
    pdf, html = tmp_path / "a.pdf", tmp_path / "b.pdf"
    pdf.write_bytes(PDF_BYTES)
    html.write_bytes(b"<html>")
    assert is_pdf_file(pdf)
    assert not is_pdf_file(html)
    assert not is_pdf_file(tmp_path / "missing.pdf")


def test_downloads_only_the_named_reports(tmp_path: Path, monkeypatch) -> None:
    from esg import paths
    from esg.ingestion import download
    from esg.ingestion.manifest import load_manifest

    monkeypatch.setattr(paths, "RAW", tmp_path)
    fetched: list[str] = []
    monkeypatch.setattr(
        download, "download_pdf", lambda client, url, dest: fetched.append(dest.name)
    )
    reports = load_manifest()  # the real catalogue, none of it on disk under tmp_path
    monkeypatch.setattr(download, "load_manifest", lambda: reports)
    assert download.main(["--docs", "nvidia_fy2025_sr"]) == 0
    assert fetched == ["nvidia_fy2025_sr.pdf"]
    assert download.main(["--docs", "nvidia_fy2099_sr"]) == 1  # not in the catalogue
