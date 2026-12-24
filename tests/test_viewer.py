import json
from pathlib import Path

from PIL import Image

from esg import viewer


def test_render_page_matches_the_page_size_at_the_given_scale(make_pdf) -> None:
    pdf = make_pdf("r.pdf", ["first page", "second page"])
    assert viewer.page_count(pdf) == 2
    image = viewer.render_page(pdf, 2, scale=2.0)
    width, height = image.size  # fpdf2's default A4 page is 595.3 x 841.9 pt
    assert abs(width - 2 * 595.3) <= 2 and abs(height - 2 * 841.9) <= 2


def test_draw_highlights_tints_the_box_and_marks_the_selection_in_red() -> None:
    white = Image.new("RGB", (200, 100), "white")
    tinted = viewer.draw_highlights(white, [viewer.Box([20, 20, 60, 40], "table")], scale=1.0)
    red, green, blue = tinted.getpixel((40, 30))
    assert green > red and green > blue and min(red, blue) > 150  # light, translucent green
    assert tinted.getpixel((150, 80)) == (255, 255, 255)
    marked = viewer.draw_highlights(white, [viewer.Box([20, 20, 60, 40], "table", True)], 1.0)
    red, green, blue = marked.getpixel((17, 30))  # the frame, 3 pt outside the box
    assert red > 150 and green < 120 and blue < 120
    assert white.getpixel((40, 30)) == (255, 255, 255)  # the input image is left unchanged


def test_reads_the_clean_outputs(tmp_path: Path) -> None:
    (tmp_path / "a.jsonl").write_text(json.dumps({"type": "text"}) + "\n", encoding="utf-8")
    (tmp_path / "a.figures.jsonl").write_text("", encoding="utf-8")
    (tmp_path / "b.jsonl").write_text("", encoding="utf-8")
    assert viewer.read_clean("a", tmp_path) == ([{"type": "text"}], [])
    assert viewer.read_clean("b", tmp_path) == ([], [])  # no figures file


def test_pages_are_rendered_one_at_a_time_across_threads(make_pdf) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from esg.pdf_lock import PDFIUM

    pdf = make_pdf("t.pdf", ["a page"])
    held = []
    real = viewer.pdfium.PdfDocument

    def opened(path):
        held.append(PDFIUM.locked())  # pdfium is not thread-safe: every call holds the lock
        return real(path)

    viewer.pdfium.PdfDocument = opened  # type: ignore[assignment]
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            sizes = list(pool.map(lambda _: viewer.render_page(pdf, 1, 1.0).size, range(16)))
    finally:
        viewer.pdfium.PdfDocument = real
    assert len(set(sizes)) == 1 and len(held) == 16 and all(held)
