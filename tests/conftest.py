from collections.abc import Callable
from pathlib import Path

import pytest
from fpdf import FPDF

MakePdf = Callable[..., Path]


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
