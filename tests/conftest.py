import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fpdf import FPDF

MakePdf = Callable[..., Path]


@pytest.fixture(autouse=True)
def calls_one_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Model calls run one at a time in every test, whatever params.yaml says, so a stub sees
    them in order; tests of parallel calls set ESG_LLM_PARALLEL_CALLS themselves."""
    monkeypatch.setenv("ESG_LLM_PARALLEL_CALLS", "1")


@pytest.fixture
def make_pdf(tmp_path: Path) -> MakePdf:
    """Factory writing a small text PDF: make_pdf("name.pdf", ["page 1 text", ...])."""

    def _make(name: str, pages: list[str], title: str = "") -> Path:
        pdf = FPDF()
        pdf.set_font("helvetica", size=12)
        if title:
            pdf.set_title(title)
        for text in pages:
            pdf.add_page()
            pdf.multi_cell(0, 10, text)
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        pdf.output(str(path))
        return path

    return _make


@pytest.fixture(autouse=True)
def stage_locks_in_tmp(tmp_path_factory: pytest.TempPathFactory, monkeypatch) -> None:
    """Stages take their lock under a temporary folder, not under data/."""
    monkeypatch.setattr("esg.stages.LOCKS", tmp_path_factory.mktemp("locks"))


@pytest.fixture(autouse=True)
def no_app_uploads(tmp_path_factory: pytest.TempPathFactory, monkeypatch) -> None:
    """Tests see the curated catalogue only, never the reports uploaded through the app."""
    empty = tmp_path_factory.mktemp("uploads")
    monkeypatch.setattr("esg.paths.UPLOADS", empty)
    monkeypatch.setattr("esg.paths.UPLOAD_MANIFEST", empty / "manifest.csv")
    monkeypatch.setattr("esg.paths.UPLOAD_COMPANIES", empty / "companies.yaml")


@pytest.fixture(autouse=True)
def answers_kept_apart(tmp_path_factory: pytest.TempPathFactory, monkeypatch) -> None:
    """Each test keeps its answers in its own cache, never in data/app (esg.qa.cache)."""
    monkeypatch.setattr("esg.qa.cache.PATH", tmp_path_factory.mktemp("answers") / "answers.sqlite")


@pytest.fixture(autouse=True)
def jury_kept_apart(tmp_path_factory: pytest.TempPathFactory, monkeypatch) -> None:
    """Each test keeps the answers for the jury in its own file, never in data/app (esg.qa.jury)."""
    monkeypatch.setattr("esg.qa.jury.PATH", tmp_path_factory.mktemp("jury") / "jury.sqlite")


@pytest.fixture(autouse=True)
def no_hosted_reranker(monkeypatch: pytest.MonkeyPatch) -> None:
    """Searches in tests use the first stage alone, whatever configs/models.yaml names, so no test
    calls a rerank API; tests of reranking name their reranker themselves."""
    from esg.indexing import rerank

    monkeypatch.setitem(rerank.SETTINGS, "model", "none")


LOCAL = ("127.0.0.1", "::1", "localhost")


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests stay off the network: one that would call a model, an embedding or a download fails
    here, whatever data and keys the machine holds, instead of spending (T165)."""
    connect = socket.socket.connect

    def local_only(sock: socket.socket, address: Any) -> Any:
        if isinstance(address, tuple) and address[0] not in LOCAL:
            raise RuntimeError(f"a test tried to reach {address[0]}: tests stay off the network")
        return connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)
